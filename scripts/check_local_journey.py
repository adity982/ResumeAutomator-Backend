"""Exercise only the isolated lab, using real public code and local embeddings.

No cloud model or real Firebase identity is used. User documents stay under the
git-ignored .local-release directory; the report omits document bodies.
"""
import argparse
import hashlib
import json
from pathlib import Path
import os
import sys
import time

import httpx

from local_release import ROOT, STATE, connection, environment, load

sys.path.insert(0, str(ROOT))


def run(repository, job_file, resume_file):
    c = load()
    os.environ.update(environment(c))
    from app.services.embeddings import embed
    owner = {"Authorization": "Bearer dev:local-user:local@example.com"}
    other = {"Authorization": "Bearer dev:release-other:other@example.com"}
    description, resume = job_file.read_text(encoding="utf-8"), resume_file.read_text(encoding="utf-8")
    report = {"scope": "Isolated local PostgreSQL lab", "auth_mode": "development", "firebase_signin_verified": False,
              "job_source": "User-provided Stripe requirements snapshot; live status not verified", "repository": repository,
              "resume_phone_and_email_removed": True, "human_resume_approval": False}
    with httpx.Client(base_url="http://127.0.0.1:8012", timeout=90, trust_env=False) as client:
        def call(method, path, *, headers=owner, **kwargs):
            response = client.request(method, "/api/v1" + path, headers=headers, **kwargs)
            if not response.is_success:
                raise RuntimeError(f"Local acceptance failed at {path}: HTTP {response.status_code}")
            return response
        ready = client.get("/health/ready")
        assert ready.status_code == 200
        assert call("GET", "/capabilities").json()["embedding_provider"] == "fastembed"
        job = call("POST", "/jobs", json={"title": "Software Engineer, New Grad", "company": "Stripe", "description": description}).json()
        source = call("POST", "/sources/preview", json={"url": repository}).json()
        paths = [f["path"] for f in source["files"]]
        assert paths
        started = time.monotonic()
        imported = call("POST", f"/sources/{source['id']}/import", json={"paths": paths, "relationship": "contribution", "contribution": "User reports using GitHub MCP technologies and AI tools. Specific implementation ownership and validation remain unconfirmed."}).json()
        deadline, last = time.monotonic() + 180, None
        while time.monotonic() < deadline:
            tasks = call("GET", "/imports").json()
            task = next(t for t in tasks if t["id"] == imported["id"])
            if task["status"] != last:
                print(json.dumps({"ingestion_status": task["status"]}), flush=True)
                last = task["status"]
            if last == "completed": break
            if last in {"failed", "cancelled"}: raise RuntimeError("Local import did not complete")
            time.sleep(2)
        assert last == "completed", "Separate worker did not finish in the acceptance window"
        report["ingestion_seconds"] = round(time.monotonic() - started, 2)
        report["embedding_batch_size"] = 8
        chunks = call("GET", f"/sources/{source['id']}/evidence").json()
        assert chunks and all(row["review_status"] == "observed" for row in chunks)
        query = embed([description], query=True)[0]
        with connection(c, "resume_local") as db:
            vectors = db.execute("SELECT vector_dims(embedding), vector_norm(embedding) FROM evidence_chunks WHERE source_id=%s", (source["id"],)).fetchall()
            assert vectors and all(dim == 384 and abs(norm - 1) < 0.0001 for dim, norm in vectors)
            nearest = db.execute("SELECT source_url, embedding_version, embedding <=> %s::vector AS distance FROM evidence_chunks WHERE source_id=%s ORDER BY distance LIMIT 3", (json.dumps(query), source["id"])).fetchall()
        assert client.get(f"/api/v1/sources/{source['id']}/evidence", headers=other).status_code == 404
        assert client.get(f"/api/v1/jobs/{job['id']}", headers=other).status_code == 404
        selection = call("POST", f"/jobs/{job['id']}/projects", json={}).json()
        assert selection["bullets"] == [], "Unreviewed repository code must not become approved resume claims"
        draft = call("POST", "/ai/tailor", json={"resume_text": resume, "jd_text": description, "evidence_ids": []}).json()
        content = draft["tailored"]
        assert "Taskflow" not in content or "pending review" in content
        document = call("POST", "/documents", json={"job_id": job["id"], "title": "Stripe local review draft", "original_text": resume, "content": content, "approved": False}).json()
        assert not document["approved"]
        preview = call("POST", "/documents/export", json={"text": content, "format": "pdf", "template": "standard", "doc_type": "resume", "filename_hint": "stripe-local-review"})
        assert preview.content.startswith(b"%PDF")
        (STATE / "stripe-review-preview.pdf").write_bytes(preview.content)
        existing = call("GET", "/workspace").json()
        saved = call("PUT", "/workspace", json={"revision": existing["revision"], "data": {"selected_job_id": job["id"], "resume_text": resume, "jd_text": description, "tailored_text": content, "resume_logical_id": document["logical_id"], "target_title": job["title"], "target_company": "Stripe"}}).json()
        assert call("GET", "/workspace").json()["data"]["tailored_text"] == content
        assert not call("GET", "/workspace", headers=other).json()["data"].get("resume_text")
        report.update({"job_id": job["id"], "source_id": source["id"], "commit": source["commit_sha"], "selected_paths": paths,
                       "chunks": len(chunks), "learned_vectors_verified": len(vectors), "dimensions": 384,
                       "nearest_sources": [{"url": url, "embedding_version": version, "cosine_distance": float(distance)} for url, version, distance in nearest],
                       "separate_worker_completed": True, "cross_identity_access_rejected": True,
                       "unreviewed_claims_excluded": True, "resume_draft_saved": True, "workspace_revision": saved["revision"],
                       "workspace_recovered": True, "document_id": document["id"], "pdf_sha256": hashlib.sha256(preview.content).hexdigest(),
                       "quality_limits": "Vector retrieval execution, not relevance quality or authorship validation. User review, Firebase sign-in and production hosting are still unverified."})
    (STATE / "journey-report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"local_journey_passed": True, "chunks": report["chunks"], "report": ".local-release/journey-report.json", "human_approval_required": True}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--job-file", type=Path, required=True)
    parser.add_argument("--resume-file", type=Path, required=True)
    args = parser.parse_args()
    try:
        run(args.repository, args.job_file, args.resume_file)
    except Exception as exc:
        detail = str(exc) if isinstance(exc, (RuntimeError, AssertionError, KeyError)) else "Inspect the current local acceptance step."
        print(json.dumps({"local_journey_passed": False, "error_type": type(exc).__name__, "detail": detail}), flush=True)
        raise SystemExit(1)
