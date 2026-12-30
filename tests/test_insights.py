import datetime as dt

from app import models
from app.database import SessionLocal
from app.services import insights
from tests.test_feed import OTHER, ago, greenhouse, read, store


def apply(client, headers, days=30, url="", stages=(), **extra):
    item = client.post("/api/v1/applications", headers=headers, json={"company": "Test", "role": "Developer", "stage": "applied", "source_url": url, **extra}).json()
    with SessionLocal() as db:
        db.query(models.ApplicationEvent).filter_by(application_id=item["id"]).update({"created_at": ago(days)})
        db.commit()
    for change in stages:
        assert client.patch(f"/api/v1/applications/{item['id']}", headers=headers, json=change).status_code == 200
    return item


def groups(client, headers):
    result = client.get("/api/v1/analytics/insights", headers=headers).json()
    return result, {group["key"]: {row["label"]: row for row in group["rows"]} for group in result["groups"]}


def test_small_groups_waiting_and_withdrawn_are_not_misread(client, auth_headers):
    assert client.get("/api/v1/analytics/insights").status_code == 401
    linkedin = "https://www.linkedin.com/jobs/1"
    for _ in range(4):
        apply(client, auth_headers, url=linkedin)
    # Interviewed, then rejected: the interview still counts.
    apply(client, auth_headers, url=linkedin, stages=[{"stage": "interview"}, {"stage": "closed", "outcome": "rejected"}])
    apply(client, auth_headers, days=2, url=linkedin)
    apply(client, auth_headers, url="https://in.naukri.com/2", stages=[{"stage": "interview"}])
    apply(client, auth_headers, url=linkedin, stages=[{"stage": "closed", "outcome": "withdrawn"}])
    client.post("/api/v1/applications", headers=auth_headers, json={"company": "Test", "role": "Developer"})
    result, found = groups(client, auth_headers)
    assert (result["applied"], result["interviews"], result["waiting"]) == (7, 2, 1)
    assert found["source"]["LinkedIn"] == {"label": "LinkedIn", "decided": 5, "interviews": 1, "waiting": 1, "rate": 20}
    assert found["source"]["Naukri"]["rate"] is None
    assert found["resume"]["No resume attached"]["decided"] == 6 and found["age"] == {}
    assert groups(client, OTHER)[0]["applied"] == 0


def test_feed_jobs_report_posting_age(client, auth_headers):
    store(greenhouse(1, days=3))
    job = client.post(f"/api/v1/feed/{read(client, auth_headers)['items'][0]['id']}/save", headers=auth_headers).json()
    apply(client, auth_headers, days=0, url=job["source_url"], job_id=job["id"])
    _, found = groups(client, auth_headers)
    assert found["source"]["Today feed"]["waiting"] == 1 and found["age"]["Within a week of posting"]["waiting"] == 1


def test_labels():
    assert insights.source_label("https://notlinkedin.com/x", False) == "notlinkedin.com"
    assert insights.source_label("https://[bad", False) == "No link recorded"
    now = dt.datetime.now(dt.timezone.utc)
    assert insights.age_label(now, ago(40)) == "More than 30 days after posting" and insights.age_label(now, None) is None
