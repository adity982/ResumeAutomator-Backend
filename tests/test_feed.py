import datetime as dt

import httpx
import pytest

from app import models
from app.database import SessionLocal
from app.services import feed, job_boards

OTHER = {"Authorization": "Bearer dev:other:other@example.com"}
BOARD = "greenhouse:groww"


def ago(days):
    return dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)


def greenhouse(id=1, title="Backend Engineer", location="Bengaluru, India", days=2, body="Python and PostgreSQL services. 1+ years of experience."):
    return {"id": id, "title": title, "location": {"name": location}, "absolute_url": f"https://boards.example/{id}", "first_published": ago(days).isoformat(), "updated_at": ago(0).isoformat(), "content": f"&lt;p&gt;{body}&lt;/p&gt;"}


def store(*jobs, board=BOARD, first_load=False):
    with SessionLocal() as db:
        if not first_load:
            db.merge(models.JobBoardSync(key=board, status="ready", next_due_at=ago(-1), last_success_at=ago(1), error=""))
            db.commit()
        feed.store_board(db, board, job_boards.parse_board("greenhouse", {"jobs": list(jobs)}))
        db.commit()


def read(client, headers, query=""):
    response = client.get("/api/v1/feed" + query, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def test_providers_use_publication_date_and_full_requirements():
    row = job_boards.parse_board("greenhouse", {"jobs": [greenhouse(days=100)]})[0]
    assert (dt.datetime.now(dt.timezone.utc) - row["posted_at"]).days == 100
    assert job_boards.details(row)["description"] == "Python and PostgreSQL services. 1+ years of experience."
    unknown = greenhouse()
    unknown["first_published"] = None
    assert job_boards.parse_board("greenhouse", {"jobs": [unknown]})[0]["posted_at"] is None
    lever = job_boards.parse_board("lever", [{"id": "a", "text": "Software Engineer", "categories": {"location": "multiple"}, "country": "IN", "createdAt": 1795675777902, "hostedUrl": "https://jobs.example/a", "description": "<p>About us</p>", "lists": [{"text": "Needs", "content": "<li>Kafka</li>"}]}])[0]
    assert lever["in_india"] and lever["posted_at"].year == 2026 and job_boards.details(lever)["skills"] == ["Kafka"]
    ashby = {"id": "b", "title": "SDE 2", "location": "Pune", "publishedAt": "2026-12-21T10:58:29.159+00:00", "jobUrl": "https://jobs.example/b", "descriptionHtml": "<p>Rust</p>"}
    assert len(job_boards.parse_board("ashby", {"jobs": [ashby, {**ashby, "isListed": False}]})) == 1
    with pytest.raises(job_boards.BoardError):
        job_boards.parse_board("greenhouse", {"unexpected": 1})


@pytest.mark.parametrize("location,india,remote", [("Indianapolis, Indiana", False, False), ("Remote - US", False, False), ("Remote", False, True), ("Remote - Worldwide", False, True), ("Remote, India", True, True), ("Hybrid in Bangalore", True, False), ("San Francisco (Remote)", False, False)])
def test_location_rules(location, india, remote):
    result = job_boards.place(location)
    assert (result["in_india"], result["remote"]) == (india, remote)


@pytest.mark.parametrize("title,text,level", [("Software Engineer", "5+ years of experience and 2+ years of experience with Go", "senior"), ("Software Engineer", "Over 30 years of investing experience. 1-3 years of experience required", "entry"), ("Software Engineer 2", "2+ years of experience", "mid"), ("Intermediate Software Engineer", "2+ years of experience", "mid"), ("Engineering Intern", "", "intern"), ("Senior Developer", "", "senior"), ("Developer", "Founded 10 years ago", "unknown")])
def test_level_rules(title, text, level):
    assert job_boards.level_for(title, job_boards.required_years(text)) == level


def test_skills_ignore_ordinary_words():
    assert job_boards.find_skills("We go to market. Let us go, then rest.") == []
    assert job_boards.find_skills("JavaScript only") == ["JavaScript"]
    assert "Go" in job_boards.find_skills("Python, Go, or Java")
    assert job_boards.canonical_skill("postgres") == "PostgreSQL" and job_boards.canonical_skill("golang") == "Go" and job_boards.canonical_skill("COBOL") == "COBOL"


@pytest.mark.parametrize("text,skills", [
    ("Python, R, SQL", ["Python", "SQL", "R"]), ("R&D team. Asha R leads it.", []), ("C/C++ firmware", ["C++", "C"]), ("Java, C, Python", ["Python", "Java", "C"]), ("Plan B or C. Series C funding.", []), ("C#", ["C#"]),
    ("Excel, SQL", ["SQL", "Excel"]), ("You will excel at this. Excel in your role.", []), ("HTML5 and CSS3", ["HTML/CSS"]), ("Payment rails across countries", []), ("Ruby on Rails", ["Ruby", "Ruby on Rails"]),
    ("Backed by Salesforce Ventures", []), ("Salesforce Developer", ["Salesforce"]), ("ASP.NET", [".NET"]), ("GitHub Actions", ["GitHub Actions"]), ("Express delivery", []),
])
def test_new_skills_and_their_lookalikes(text, skills):
    assert job_boards.find_skills(text) == skills


def test_every_skill_can_be_typed_and_grouped_by_its_own_name():
    assert all(pattern == pattern.lower() for pattern in job_boards._SKILLS.values())  # They are matched against lowercased text.
    for name in job_boards._SKILL_PATTERNS:
        assert job_boards.canonical_skill(name) == name and job_boards.canonical_skill(name.lower()) in (name, name.lower()), name
    assert [job_boards.canonical_skill(value) for value in ("c", "r", "excel", "SQL Server", "html")] == ["C", "R", "Excel", "SQL Server", "HTML/CSS"]


def test_a_change_to_the_skills_rereads_unchanged_postings(monkeypatch):
    job = greenhouse(body="Python and Helm.")
    store(job)
    with SessionLocal() as db:
        db.query(models.JobPosting).update({"skills": ["Python"]})
        db.commit()
    store(job)  # Same skills version, so the posting is not parsed again.
    with SessionLocal() as db:
        assert db.query(models.JobPosting).one().skills == ["Python"]
    monkeypatch.setattr(job_boards, "_SKILLS_VERSION", "next")
    store(job)
    with SessionLocal() as db:
        row = db.query(models.JobPosting).one()
        assert row.skills == ["Python", "Helm"] and row.reposted_from is None


def test_an_employer_name_is_not_a_requirement():
    store(greenhouse(body="Databricks builds on Python."), board="greenhouse:databricks")
    with SessionLocal() as db:
        assert db.query(models.JobPosting).one().skills == ["Python"]


def test_closing_reopening_and_reposting():
    store(greenhouse(1, days=60), greenhouse(2, days=60))
    with SessionLocal() as db:
        assert all(row.reposted_from is None for row in db.query(models.JobPosting))  # Two simultaneous vacancies.
    store(greenhouse(3, days=1))
    with SessionLocal() as db:
        rows = {row.external_id: row for row in db.query(models.JobPosting)}
        assert rows["1"].closed_at and rows["1"].description == ""
        assert (feed.now_utc() - feed.utc(rows["3"].reposted_from)).days == 60
    store(greenhouse(1, days=60))
    with SessionLocal() as db:
        row = db.query(models.JobPosting).filter_by(external_id="1").one()
        assert row.closed_at is None and "Python" in row.description


def test_failed_board_keeps_postings_and_boards_are_leased(monkeypatch):
    monkeypatch.setattr(job_boards, "BOARDS", {BOARD: "Groww", "lever:cred": "CRED"})
    calls = []

    def fetch(key, client):
        calls.append(key)
        if key == "lever:cred":
            raise job_boards.BoardError("The board returned HTTP 503.")
        return job_boards.parse_board("greenhouse", {"jobs": [greenhouse()]})

    assert feed.refresh(fetch=fetch) == {"updated": 1, "failed": 1}
    assert feed.refresh(fetch=fetch) == {"updated": 0, "failed": 0} and len(calls) == 2
    with SessionLocal() as db:
        db.query(models.JobBoardSync).update({"next_due_at": ago(1)})
        db.commit()

    def down(key, client):
        raise job_boards.BoardError("down")

    assert feed.refresh(fetch=down)["failed"] == 2
    with SessionLocal() as db:
        assert db.query(models.JobPosting).one().closed_at is None
        assert feed.sync_status(db)["boards_failing"] == 2 and not feed.sync_status(db)["refreshing"]


def test_fetch_reports_provider_errors_and_size_limit(monkeypatch):
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(302, headers={"location": "http://127.0.0.1/"})))
    with pytest.raises(job_boards.BoardError, match="302"):
        job_boards.fetch_board(BOARD, client)
    monkeypatch.setattr(job_boards, "MAX_BYTES", 5)
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"jobs": []})))
    with pytest.raises(job_boards.BoardError, match="too large"):
        job_boards.fetch_board(BOARD, client)


def test_feed_filters_and_explains_matches(client, auth_headers):
    store(greenhouse(1), greenhouse(2, "Platform Engineer", "Pune, India", 5, "Kafka. 2+ years of experience."), greenhouse(3, "Senior Engineer"), greenhouse(4, "Data Engineer", days=45), greenhouse(5, "SDE", "Remote", body="Python"))
    assert client.get("/api/v1/feed").status_code == 401
    client.post("/api/v1/evidence", headers=auth_headers, json={"category": "achievement", "title": "Orders API", "statement": "Built the orders service in Python.", "verified": True, "tags": []})
    prefs = {"skills": ["postgres"], "locations": [], "include_remote": True, "experience": "entry", "max_age_days": 30, "titles": []}
    assert client.put("/api/v1/feed/preferences", headers=auth_headers, json=prefs).status_code == 200
    result = read(client, auth_headers)
    assert [item["title"] for item in result["items"]][0] == "Backend Engineer"
    assert result["total"] == 3 and result["too_old_count"] == 1
    proof = {item["skill"]: item["kind"] for item in result["items"][0]["shown_skills"]}
    assert proof == {"Python": "achievement", "PostgreSQL": "listed"}
    assert next(item for item in result["items"] if item["title"] == "SDE")["remote_unconfirmed"] is True
    assert next(item for item in result["items"] if item["title"] == "Platform Engineer")["missing_skills"] == ["Kafka"]
    client.put("/api/v1/feed/preferences", headers=auth_headers, json={**prefs, "locations": ["Pune"], "include_remote": False})
    assert [item["title"] for item in read(client, auth_headers)["items"]] == ["Platform Engineer"]
    assert client.put("/api/v1/feed/preferences", headers=auth_headers, json={**prefs, "locations": ["Atlantis"]}).status_code == 422
    other = read(client, OTHER)
    assert other["configured"] is False and other["known_skills"] == []


def test_new_labels_clear_only_through_loaded_time(client, auth_headers):
    client.put("/api/v1/feed/preferences", headers=auth_headers, json={})
    with SessionLocal() as db:
        db.query(models.FeedPreference).update({"caught_up_at": ago(1)})
        db.commit()
    store(greenhouse(1))
    loaded = read(client, auth_headers)
    assert loaded["new_count"] == 1
    store(greenhouse(1), greenhouse(2, "Platform Engineer"))
    with SessionLocal() as db:  # Explicit times: Windows clock ticks are too coarse to order these.
        db.query(models.JobPosting).filter_by(external_id="2").update({"first_seen_at": feed.now_utc() + dt.timedelta(seconds=5)})
        db.commit()
    assert client.post("/api/v1/feed/caught-up", headers=auth_headers, json={"through": loaded["generated_at"]}).status_code == 204
    assert [item["title"] for item in read(client, auth_headers)["items"] if item["is_new"]] == ["Platform Engineer"]


def test_first_board_load_is_not_labelled_new(client, auth_headers):
    client.put("/api/v1/feed/preferences", headers=auth_headers, json={})
    store(greenhouse(1, days=2), first_load=True)
    result = read(client, auth_headers)
    assert result["total"] == 1 and result["new_count"] == 0


def test_save_hide_and_undo_are_private_and_idempotent(client, auth_headers):
    store(greenhouse(1), greenhouse(2, "Platform Engineer"))
    first, second = [item["id"] for item in sorted(read(client, auth_headers)["items"], key=lambda item: item["id"])]
    job = client.post(f"/api/v1/feed/{first}/save", headers=auth_headers).json()
    assert job["title"] == "Backend Engineer" and job["company"] == "Groww" and "Python" in job["description"]
    assert client.post(f"/api/v1/feed/{first}/save", headers=auth_headers).json()["id"] == job["id"]
    assert len(client.get("/api/v1/jobs", headers=auth_headers).json()) == 1
    assert client.post(f"/api/v1/feed/{second}/hide", headers=auth_headers).status_code == 204
    result = read(client, auth_headers)
    assert result["total"] == 1 and result["hidden_count"] == 1 and result["items"][0]["saved_job_id"] == job["id"]
    assert read(client, OTHER)["total"] == 2
    client.delete(f"/api/v1/feed/{second}/hide", headers=auth_headers)
    assert read(client, auth_headers)["total"] == 2
    client.post(f"/api/v1/feed/{first}/hide", headers=auth_headers)
    client.delete("/api/v1/feed/hidden/all", headers=auth_headers)
    assert next(item for item in read(client, auth_headers)["items"] if item["id"] == first)["saved_job_id"] == job["id"]
    client.delete(f"/api/v1/jobs/{job['id']}", headers=auth_headers)
    assert next(item for item in read(client, auth_headers)["items"] if item["id"] == first)["saved_job_id"] is None
    assert client.post(f"/api/v1/feed/{first}/save", headers=auth_headers).status_code == 200
    export = client.get("/api/v1/account/export", headers=auth_headers).json()
    assert len(export["feed_actions"]) == 1 and "feed_preferences" in export
    store()
    assert client.post(f"/api/v1/feed/{second}/save", headers=auth_headers).status_code == 409
    assert client.post("/api/v1/feed/9999/hide", headers=auth_headers).status_code == 404
    assert client.delete("/api/v1/account", headers=auth_headers).status_code == 204
    with SessionLocal() as db:
        assert db.query(models.FeedAction).count() == 0 and db.query(models.JobPosting).count() == 2


def test_unconfirmed_postings_drop_out_and_refresh_can_be_disabled(client, auth_headers):
    store(greenhouse(1))
    with SessionLocal() as db:
        db.query(models.JobPosting).update({"last_seen_at": ago(8)})
        db.commit()
    result = read(client, auth_headers)
    assert result["total"] == 0 and result["sync"]["enabled"] is False
    assert client.post("/api/v1/feed/refresh", headers=auth_headers).json() == {"started": False}


@pytest.mark.parametrize("kinds,skills,age,reposted,years,call", [
    (["project", "resume"], 3, 2, None, 1, "apply"),
    (["listed", "listed"], 3, 2, None, None, "stretch"),  # Matches, but nothing backs them up.
    (["project"], 3, 2, None, None, "stretch"),
    (["project", "resume"], 3, None, None, None, "stretch"),
    (["project", "resume"], 3, 2, None, 3, "stretch"),
    (["project", "resume"], 3, 2, 30, None, "stretch"),
    (["project", "resume"], 3, 2, 200, None, "skip"),
    (["project", "resume"], 3, 90, None, None, "skip"),
    ([], 3, 2, None, None, "skip"),
])
def test_verdict_rules(kinds, skills, age, reposted, years, call):
    posting = models.JobPosting(skills=["a", "b", "c"][:skills], min_years=years, remote=False, in_india=True)
    result = feed.judge(posting, [{"skill": "x", "kind": kind} for kind in kinds], age, reposted, "entry")
    assert result["call"] == call
    assert all(reason["good"] for reason in result["reasons"]) == (call == "apply")


def test_verdicts_need_skills_and_can_filter(client, auth_headers):
    store(greenhouse(1), greenhouse(2, "Platform Engineer", body="Kafka"), greenhouse(3, "Developer", body="A friendly team"))
    assert all(item["verdict"] is None for item in read(client, auth_headers)["items"])
    client.post("/api/v1/evidence", headers=auth_headers, json={"category": "achievement", "title": "Orders API", "statement": "Built it in Python.", "verified": True, "tags": []})
    result = read(client, auth_headers)
    assert result["calls"] == {"apply": 1, "stretch": 0, "skip": 1} and result["total"] == 3
    assert [item["verdict"] and item["verdict"]["call"] for item in result["items"]] == ["apply", None, "skip"]
    only = read(client, auth_headers, "?call=apply")
    assert only["total"] == 1 and only["items"][0]["title"] == "Backend Engineer" and only["calls"] == result["calls"]
    assert client.get("/api/v1/feed?call=maybe", headers=auth_headers).status_code == 422
