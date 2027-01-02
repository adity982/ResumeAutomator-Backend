"""Refresh shared postings and rank them for one user with visible reasons."""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
import re
from threading import Lock

import httpx
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import defer

from .. import models
from ..database import SessionLocal
from . import job_boards, openings

logger = logging.getLogger("resume_automator.feed")
REFRESH_EVERY = dt.timedelta(hours=6)
RETRY_AFTER = dt.timedelta(hours=1)
LEASE = dt.timedelta(minutes=10)
TRUST_FOR = dt.timedelta(days=7)
KEEP_CLOSED = dt.timedelta(days=180)
_running = Lock()


def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def utc(value: dt.datetime | None) -> dt.datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=dt.timezone.utc) if value.tzinfo is None else value.astimezone(dt.timezone.utc)


def fingerprint(posting: dict) -> str:
    return hashlib.sha256(f"{posting['title']}|{posting['location']}".lower().encode()).hexdigest()


def register_boards(db) -> None:
    known = {key for (key,) in db.query(models.JobBoardSync.key)}
    for key in job_boards.BOARDS.keys() - known:
        db.add(models.JobBoardSync(key=key, status="pending", next_due_at=now_utc(), error=""))
    try:
        db.commit()
    except IntegrityError:  # Another process registered them first.
        db.rollback()


def has_due_boards(db) -> bool:
    known = db.query(models.JobBoardSync).filter(models.JobBoardSync.key.in_(job_boards.BOARDS))
    return known.count() < len(job_boards.BOARDS) or known.filter(models.JobBoardSync.next_due_at <= now_utc()).first() is not None


def claim_board(db) -> str | None:
    """Atomically lease one due board, so parallel API instances never fetch it twice."""
    for (key,) in db.query(models.JobBoardSync.key).filter(models.JobBoardSync.key.in_(job_boards.BOARDS), models.JobBoardSync.next_due_at <= now_utc()).order_by(models.JobBoardSync.next_due_at, models.JobBoardSync.key).all():
        moment = now_utc()
        claimed = db.query(models.JobBoardSync).filter(models.JobBoardSync.key == key, models.JobBoardSync.next_due_at <= moment).update({"status": "running", "next_due_at": moment + LEASE}, synchronize_session=False)
        db.commit()
        if claimed:
            return key
    return None


def store_board(db, key: str, postings: list[dict]) -> None:
    moment = now_utc()
    # A board's first load is a backlog, not news: date it by publication, so it is not labelled new.
    first_load = not db.query(models.JobBoardSync.key).filter(models.JobBoardSync.key == key, models.JobBoardSync.last_success_at.isnot(None)).first()
    existing = {row.external_id: row for row in db.query(models.JobPosting).options(defer(models.JobPosting.description)).filter_by(board_key=key)}
    current = {posting["external_id"] for posting in postings}
    seen = set()
    for posting in postings:
        if posting["external_id"] in seen:
            continue
        seen.add(posting["external_id"])
        row = existing.get(posting["external_id"])
        if row is None:
            row = models.JobPosting(board_key=key, external_id=posting["external_id"], company=job_boards.BOARDS[key], first_seen_at=(posting["posted_at"] or moment) if first_load else moment, content_hash="")
            db.add(row)
        if row.content_hash != posting["content_hash"] or row.closed_at is not None:
            for name in ("title", "location", "cities", "remote", "in_india", "url", "content_hash"):
                setattr(row, name, posting[name])
            for name, value in job_boards.details(posting).items():
                setattr(row, name, value)
            # "Databricks" in a Databricks posting names the employer, not a requirement.
            row.skills = [skill for skill in row.skills if skill != row.company]
            row.fingerprint = fingerprint(posting)
        row.posted_at, row.last_seen_at, row.closed_at = posting["posted_at"], moment, None
        # Same title and location, new ID, after the earlier listing disappeared.
        # Listings that are open together may be separate vacancies, so they do not count.
        if row.id is None:
            earlier = [utc(old.reposted_from) or utc(old.posted_at) or utc(old.first_seen_at) for old in existing.values()
                       if old.fingerprint == row.fingerprint and (old.closed_at is not None or old.external_id not in current)]
            if earlier:
                row.reposted_from = min(earlier)
    for row in existing.values():
        if row.external_id not in seen and row.closed_at is None:
            row.closed_at, row.description, row.content_hash = moment, "", ""
    db.query(models.JobPosting).filter(models.JobPosting.board_key == key, models.JobPosting.closed_at < moment - KEEP_CLOSED).delete(synchronize_session=False)


def refresh(session_factory=SessionLocal, fetch=job_boards.fetch_board, limit: int | None = None) -> dict:
    """Process due boards one at a time. A failed board keeps its previous postings."""
    result = {"updated": 0, "failed": 0}
    if not _running.acquire(blocking=False):
        return result
    try:
        with session_factory() as db:
            register_boards(db)
        headers = {"User-Agent": "ResumeAutomator/1.0 (public job board reader)", "Accept": "application/json"}
        with httpx.Client(timeout=httpx.Timeout(30, connect=8), headers=headers, follow_redirects=False) as client:
            while limit is None or sum(result.values()) < limit:
                with session_factory() as db:
                    key = claim_board(db)
                if key is None:
                    return result
                error = ""
                try:
                    postings = fetch(key, client)
                    with session_factory() as db:
                        store_board(db, key, postings)
                        db.commit()
                except job_boards.BoardError as exc:
                    error = str(exc)[:240]
                except Exception:
                    logger.exception("feed_board_failed key=%s", key)
                    error = "The board could not be processed."
                with session_factory() as db:
                    values = {"status": "failed" if error else "ready", "error": error, "next_due_at": now_utc() + (RETRY_AFTER if error else REFRESH_EVERY)}
                    if not error:
                        values["last_success_at"] = now_utc()
                    db.query(models.JobBoardSync).filter_by(key=key).update(values)
                    db.commit()
                result["failed" if error else "updated"] += 1
        return result
    finally:
        _running.release()


def sync_status(db) -> dict:
    rows = db.query(models.JobBoardSync).filter(models.JobBoardSync.key.in_(job_boards.BOARDS)).all()
    successes = [utc(row.last_success_at) for row in rows if row.last_success_at]
    return {
        "refreshing": _running.locked() or any(row.status == "running" and utc(row.next_due_at) > now_utc() for row in rows),
        "boards_total": len(job_boards.BOARDS),
        "boards_checked": len(successes),
        "boards_failing": sum(row.status == "failed" for row in rows),
        "last_checked_at": max(successes) if successes else None,
    }


def user_proof(db, uid: str, listed: list[str]) -> dict[str, dict]:
    """Where each skill is shown. Reviewed project evidence outranks a self-listed skill."""
    proof: dict[str, dict] = {}

    def add(text, kind, label, url=""):
        for skill in job_boards.find_skills(text):
            proof.setdefault(skill, {"kind": kind, "label": label, "url": url})

    chunks = db.query(models.EvidenceChunk.approved_statement, models.EvidenceChunk.source_url, models.PortfolioSource.repository).join(models.PortfolioSource, models.PortfolioSource.id == models.EvidenceChunk.source_id).filter(models.EvidenceChunk.user_uid == uid, models.PortfolioSource.user_uid == uid, models.EvidenceChunk.review_status == "approved", models.PortfolioSource.status == "ready").order_by(models.EvidenceChunk.id).limit(500)
    for statement, url, repository in chunks:
        add(statement, "project", repository, url)
    for item in db.query(models.CareerEvidence).filter_by(user_uid=uid, verified=True).order_by(models.CareerEvidence.id).limit(200):
        add(" , ".join([item.title, item.statement, *(item.tags or [])]), "achievement", item.title)
    resume = db.query(models.DocumentVersion).filter_by(user_uid=uid, kind="resume").order_by(models.DocumentVersion.approved.desc(), models.DocumentVersion.id.desc()).first()
    if resume:
        add(resume.content, "resume", resume.title)
    for skill in listed:
        proof.setdefault(job_boards.canonical_skill(skill), {"kind": "listed", "label": "Your feed settings", "url": ""})
    return proof


def _title_test(wanted: str):
    # Short words such as "ai" or "ui" must start a word, or they match "maintenance" and "building".
    words = [re.compile((r"(?<![a-z])" if len(word) <= 3 else "") + re.escape(word)) for word in wanted.lower().split()]
    return lambda title: all(word.search(title) for word in words)


def _wanted(posting, prefs: dict, title_tests: list) -> bool:
    cities = set(prefs["locations"])
    here = posting.in_india and (not cities or not posting.cities or bool(cities & set(posting.cities)))
    if posting.remote:
        if not (prefs["include_remote"] or (here and posting.cities)):
            return False
    elif not here:
        return False
    levels = {"entry": {"intern", "entry", "unknown"}, "mid": {"entry", "mid", "unknown"}, "any": None}[prefs["experience"]]
    if levels is not None and posting.level not in levels:
        return False
    title = posting.title.lower()
    return not title_tests or any(test(title) for test in title_tests)


def judge(posting, shown: list[dict], age: int | None, first_listed_days: int | None, experience: str) -> dict | None:
    """Suggest where to spend effort. Every input is returned as a reason, so the user can disagree."""
    if not posting.skills:
        return None  # Nothing to compare; a guess would look like advice.
    total, have = len(posting.skills), len(shown)
    proven = sum(entry["kind"] != "listed" for entry in shown)
    reasons, poor, weak = [], 0, 0

    def add(good: bool, text: str) -> None:
        reasons.append({"good": good, "text": text})

    noun = "skill" if total == 1 else "skills"
    if have == 0:
        poor += 1
        add(False, f"None of the {total} {noun} it mentions are in your evidence or list" if total > 1 else "The one skill it mentions is not in your evidence or list")
    else:
        good = have / total >= 0.5
        weak += not good
        add(good, f"You have {have} of the {total} {noun} it mentions")
        if proven == 0:
            weak += 1
            add(False, "None of those have proof in your workspace yet")
    if age is None:
        weak += 1
        add(False, "The posting date is unknown")
    elif age > 60:
        poor += 1
        add(False, f"Posted {age} days ago")
    else:
        weak += age > 21
        add(age <= 21, "Posted today" if age == 0 else f"Posted {age} day{'s' if age > 1 else ''} ago")
    if first_listed_days is not None:
        if first_listed_days > 90:
            poor += 1
        else:
            weak += 1
        add(False, f"Reposted, first listed {first_listed_days} days ago")
    comfortable = {"entry": 1, "mid": 4, "any": None}[experience]
    if posting.min_years is not None and comfortable is not None and posting.min_years > comfortable:
        weak += 1
        add(False, f"Asks for {posting.min_years}+ years")
    if posting.remote and not posting.in_india:
        weak += 1
        add(False, "It does not say whether it accepts India")
    return {"call": "skip" if poor else "stretch" if weak else "apply", "reasons": reasons}


CALLS = ("apply", "stretch", "skip")


def build_feed(db, uid: str, prefs: dict, caught_up_at, sort: str, limit: int, offset: int, call: str = "") -> dict:
    moment = now_utc()
    actions = {posting_id: (state, job_id) for posting_id, state, job_id in db.query(models.FeedAction.posting_id, models.FeedAction.state, models.FeedAction.saved_job_id).filter_by(user_uid=uid)}
    proof = user_proof(db, uid, prefs["skills"])
    title_tests = [_title_test(wanted) for wanted in prefs["titles"]]
    since = utc(caught_up_at)
    rows, too_old, hidden = [], 0, 0
    for posting in openings.current(db, moment - TRUST_FOR):
        if not _wanted(posting, prefs, title_tests):
            continue
        state, saved_job_id = actions.get(posting.id, ("", None))
        if state == "hidden":
            hidden += 1
            continue
        posted = posting.posted_at
        age = max(0, (moment - posted).days) if posted else None
        if prefs["max_age_days"] and age is not None and age > prefs["max_age_days"]:
            too_old += 1
            continue
        shown = [{"skill": skill, **proof[skill]} for skill in posting.skills if skill in proof]
        coverage = len(shown) / max(len(posting.skills), 3)
        rank = 60 * coverage + (max(0, 40 - age) if age is not None else 0) - (20 if posting.reposted_from else 0) - (30 if posting.remote and not posting.in_india else 0)
        reposted = posting.reposted_from
        verdict = judge(posting, shown, age, max(0, (moment - reposted).days) if reposted else None, prefs["experience"]) if proof else None
        rows.append((rank, posting, verdict, age, shown, saved_job_id if state == "saved" else None))
    new_count = sum(bool(since and row[1].first_seen_at > since) for row in rows)
    calls = {name: sum(bool(row[2]) and row[2]["call"] == name for row in rows) for name in CALLS}
    if call:
        rows = [row for row in rows if row[2] and row[2]["call"] == call]
    # A role called "skip" never outranks one worth applying to.
    tier = {"apply": 2, "stretch": 1, "skip": 0}
    oldest = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
    key = (lambda row: (row[1].posted_at or oldest, row[1].id)) if sort == "newest" else (lambda row: (tier[row[2]["call"]] if row[2] else 1, row[0], row[1].posted_at or oldest, row[1].id))
    rows.sort(key=key, reverse=True)
    # Only the requested page is described in full; the rest were needed just for counts and order.
    items = [{
        "verdict": verdict,
        "id": posting.id, "title": posting.title, "company": posting.company, "location": posting.location, "url": posting.url,
        "remote_unconfirmed": posting.remote and not posting.in_india, "level": posting.level, "min_years": posting.min_years,
        "posted_at": posting.posted_at, "age_days": age, "reposted_from": posting.reposted_from, "last_seen_at": posting.last_seen_at,
        "is_new": bool(since and posting.first_seen_at > since),
        "shown_skills": shown, "missing_skills": [skill for skill in posting.skills if skill not in proof], "saved_job_id": saved_job_id,
    } for _, posting, verdict, age, shown, saved_job_id in rows[offset:offset + limit]]
    return {
        "items": items, "total": len(rows),
        "new_count": new_count, "calls": calls, "too_old_count": too_old, "hidden_count": hidden,
        "known_skills": sorted(proof), "generated_at": moment,
    }
