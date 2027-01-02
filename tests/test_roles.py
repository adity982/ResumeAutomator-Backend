import fitz
import pytest

from app.services import role_match
from tests.test_feed import ago, greenhouse, store  # noqa: F401

BODIES = {
    "Backend Developer": "Java, Python or Go. Spring, PostgreSQL, Docker and AWS.",
    "Android Developer": "Kotlin or Java. Android apps and REST APIs.",
    "Data Analyst": "SQL and Python. Tableau or Power BI dashboards.",
}


def pdf(text):
    document = fitz.open()
    document.new_page().insert_text((50, 80), text)
    return document.tobytes()


def seed(level=" ", days=2):
    jobs = []
    for offset, (title, body) in enumerate(BODIES.items()):
        jobs += [greenhouse(id=offset * 100 + n, title=f"{level}{title} {'ABCDEF'[n]}", body=body, days=days) for n in range(6)]
    store(*jobs)


def match(client, skills, experience="entry"):
    response = client.post("/api/v1/roles/match", json={"skills": skills, "experience": experience})
    assert response.status_code == 200, response.text
    return response.json()


def upload(client, content, kind="application/pdf"):
    return client.post("/api/v1/roles/resume-skills", files={"file": ("cv.pdf", content, kind)})


def test_resume_returns_only_skills_without_signing_in(client):
    response = upload(client, pdf("Asha Rao asha@example.com\nBuilt APIs with Python, Django and PostgreSQL"))
    assert response.status_code == 200
    assert response.json() == {"skills": ["Python", "PostgreSQL", "Django"]}
    assert upload(client, b"plain text, not a document").status_code == 400
    assert upload(client, b"hello", "text/plain").status_code == 415
    # Two failures must not use up the parsing slots.
    assert upload(client, pdf("Built internal tools with Python for finance")).status_code == 200


def test_ranks_the_fitting_role_first_and_links_real_openings(client):
    seed()
    result = match(client, ["Java", "Spring", "PostgreSQL"])
    first = result["roles"][0]
    assert (first["key"], first["open_count"], len(first["openings"])) == ("backend", 6, 3)
    assert first["openings"][0]["url"].startswith("https://") and first["have"] == ["Java", "Spring", "PostgreSQL"]
    assert match(client, ["Power BI", "SQL"])["roles"][0]["key"] == "data-analyst"
    assert match(client, ["Kotlin", "Android"])["roles"][0]["key"] == "mobile"


def test_alternatives_count_as_one_requirement():
    assert role_match.coverage(("Java", "Python", "Go", "AWS", "Docker"), {"Go", "AWS", "Docker"}) == 1
    assert role_match.coverage(("Python",), {"Python"}) == pytest.approx(1 / 3)
    names = [skill for skills in role_match._ALTERNATIVES.values() for skill in skills]
    assert len(names) == len(set(names)) and set(names) <= set(role_match.feed.job_boards._SKILL_PATTERNS)


def test_names_the_must_have_that_lowers_a_score(client):
    seed()
    roles = {role["key"]: role for role in match(client, ["Java", "REST APIs"])["roles"]}
    assert roles["mobile"]["essential_missing"] == ["Android"]


def test_never_lists_a_skill_the_person_has_as_missing(client):
    bodies = ["Python services.", "Java services.", "Java and Kotlin services."] * 4
    store(*[greenhouse(id=n, title=f"Backend Developer {n}", body=body) for n, body in enumerate(bodies)])
    role = match(client, ["Python"])["roles"][0]
    assert role["have"] == ["Python"] and role["missing"] == [{"skill": "Java or Kotlin", "percent": 67}]


def test_counts_only_recent_openings_at_the_chosen_level(client):
    seed(level="Senior ")
    entry = match(client, ["Java"])["roles"][0]
    assert entry["match"] > 0 and entry["open_count"] == 0 and entry["openings"] == []
    assert match(client, ["Java"], "any")["roles"][0]["open_count"] == 6


def test_leaves_out_stale_openings(client):
    seed(days=90)
    assert match(client, ["Java"])["roles"][0]["open_count"] == 0


def test_unknown_skills_and_too_few_postings_claim_nothing(client):
    assert match(client, ["Java"])["roles"] == []
    store(greenhouse(title="Backend Developer", body=BODIES["Backend Developer"]))
    assert match(client, ["Java"])["roles"] == []
    seed()
    assert match(client, ["Pottery"])["roles"] == []
    assert client.post("/api/v1/roles/match", json={"skills": [" "]}).status_code == 422


@pytest.mark.parametrize("title,role", [("Senior ML Engineer", "ml"), ("Software Engineer, Backend", "backend"), ("Full Stack Developer (React)", "full-stack"), ("Software Development Engineer in Test", "qa"), ("Site Reliability Engineer", "devops"), ("Data Analyst", "data-analyst"), ("SDE 1", "software"), ("Maintenance Lead", None)])
def test_role_names(title, role):
    assert role_match.role_for(title) == role


def test_short_feed_titles_match_whole_word_starts(client, auth_headers):
    store(greenhouse(id=1, title="AI Engineer"), greenhouse(id=2, title="Software Engineer, Maintenance"), greenhouse(id=3, title="SDE 1"))
    for titles, expected in ((["AI"], {"AI Engineer"}), (["sde"], {"SDE 1"}), (["Maint"], {"Software Engineer, Maintenance"})):
        client.put("/api/v1/feed/preferences", headers=auth_headers, json={"titles": titles})
        items = client.get("/api/v1/feed", headers=auth_headers).json()["items"]
        assert {item["title"] for item in items} == expected
