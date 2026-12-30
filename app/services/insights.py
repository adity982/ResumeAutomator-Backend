"""Compare which applications reached an interview, without over-reading small samples."""
from __future__ import annotations

import datetime as dt
from urllib.parse import urlsplit

from .. import models
from .feed import now_utc, utc

WAIT = dt.timedelta(days=14)  # A newer application without a result is still waiting, not a miss.
MIN_GROUP = 5  # Below this, show counts only.
SITES = {"linkedin.com": "LinkedIn", "naukri.com": "Naukri", "indeed.com": "Indeed", "instahyre.com": "Instahyre", "wellfound.com": "Wellfound", "foundit.in": "Foundit", "internshala.com": "Internshala", "cutshort.io": "Cutshort", "hirist.tech": "Hirist"}
AGES = ((7, "Within a week of posting"), (30, "8 to 30 days after posting"))


def source_label(url: str, from_feed: bool) -> str:
    if from_feed:
        return "Today feed"
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        host = ""
    for domain, name in SITES.items():
        if host == domain or host.endswith("." + domain):
            return name
    return host.removeprefix("www.") or "No link recorded"


def age_label(applied: dt.datetime, posted: dt.datetime | None) -> str | None:
    if posted is None:
        return None
    days = max(0, (applied - posted).days)
    return next((label for limit, label in AGES if days <= limit), "More than 30 days after posting")


def _group(rows: list[dict], name: str) -> list[dict]:
    groups: dict[str, dict] = {}
    for row in rows:
        if row[name] is None:
            continue
        group = groups.setdefault(row[name], {"label": row[name], "decided": 0, "interviews": 0, "waiting": 0})
        if row["waiting"]:
            group["waiting"] += 1
        else:
            group["decided"] += 1
            group["interviews"] += row["interview"]
    for group in groups.values():
        group["rate"] = round(100 * group["interviews"] / group["decided"]) if group["decided"] >= MIN_GROUP else None
    return sorted(groups.values(), key=lambda group: (group["rate"] is not None, group["rate"] or 0, group["decided"], group["label"]), reverse=True)


def build_insights(db, uid: str) -> dict:
    moment = now_utc()
    applied_at: dict[int, dt.datetime] = {}
    interviewed = set()
    for event in db.query(models.ApplicationEvent).filter_by(user_uid=uid).order_by(models.ApplicationEvent.id):
        if event.to_stage in {"applied", "interview", "offer"}:
            applied_at.setdefault(event.application_id, utc(event.created_at))
        if event.to_stage in {"interview", "offer"}:
            interviewed.add(event.application_id)
    posted = {job_id: utc(value) for job_id, value in db.query(models.FeedAction.saved_job_id, models.JobPosting.posted_at).join(models.JobPosting, models.JobPosting.id == models.FeedAction.posting_id).filter(models.FeedAction.user_uid == uid, models.FeedAction.saved_job_id.isnot(None))}
    resumes = {row.id: f"{row.title}, version {row.version}" for row in db.query(models.DocumentVersion.id, models.DocumentVersion.title, models.DocumentVersion.version).filter_by(user_uid=uid, kind="resume")}
    rows = []
    for item in db.query(models.Application).filter_by(user_uid=uid):
        interview = item.id in interviewed or item.stage in {"interview", "offer"}
        applied = applied_at.get(item.id) or (utc(item.created_at) if interview or item.stage == "applied" else None)
        # Withdrawing says nothing about how the employer responded.
        if applied is None or (item.outcome == "withdrawn" and not interview):
            continue
        rows.append({
            "interview": interview,
            "waiting": not interview and item.stage != "closed" and moment - applied < WAIT,
            "source": source_label(item.source_url, item.job_id in posted),
            "resume": resumes.get(item.resume_document_id, "No resume attached"),
            "age": age_label(applied, posted.get(item.job_id)),
        })
    return {
        "applied": len(rows), "interviews": sum(row["interview"] for row in rows), "waiting": sum(row["waiting"] for row in rows),
        "wait_days": WAIT.days, "min_group": MIN_GROUP,
        "groups": [{"key": key, "rows": _group(rows, key)} for key in ("source", "resume", "age")],
    }
