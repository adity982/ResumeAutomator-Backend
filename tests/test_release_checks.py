import httpx
import pytest
from types import SimpleNamespace

from app.config import Settings
from scripts.check_deployment import run
from app.services import embeddings

REVISION = "a" * 40
ORIGIN = "https://career.example"


def healthy(request):
    if request.method == "OPTIONS":
        headers = {"access-control-allow-origin": ORIGIN} if request.headers["origin"] == ORIGIN else {}
        return httpx.Response(200, headers=headers)
    if request.url.path == "/health/live":
        return httpx.Response(200, json={"status": "ok", "revision": REVISION})
    if request.url.path == "/health/ready":
        return httpx.Response(200, json={"database": "ok"})
    if request.url.path == "/api/v1/capabilities":
        return httpx.Response(200, json={"embedding_provider": "fastembed"})
    return httpx.Response(401)


def test_matching_release_passes_with_read_only_requests():
    methods = []
    def handler(request):
        methods.append(request.method)
        return healthy(request)
    assert run("https://api.example", ORIGIN, REVISION, transport=httpx.MockTransport(handler))["passed"]
    assert set(methods) == {"GET", "OPTIONS"}


def test_old_healthy_backend_is_not_a_compatible_release():
    def old(request):
        if request.url.path in ("/api/v1/workspace", "/api/v1/work-queue", "/api/v1/sources") and request.method == "GET":
            return httpx.Response(404)
        return healthy(request)
    result = run("https://api.example", ORIGIN, REVISION, transport=httpx.MockTransport(old))
    assert result["checks"]["ready"]
    assert not result["passed"] and not result["checks"]["workspace_anonymous_rejected"]


@pytest.mark.parametrize("failure", ["wrong_revision", "dev_auth", "wildcard_cors"])
def test_release_rejects_mismatched_revision_or_access_configuration(failure):
    def handler(request):
        if failure == "wrong_revision" and request.url.path == "/health/live":
            return httpx.Response(200, json={"status": "ok", "revision": "old"})
        if failure == "dev_auth" and "authorization" in request.headers:
            return httpx.Response(200, json={})
        if failure == "wildcard_cors" and request.method == "OPTIONS":
            return httpx.Response(200, headers={"access-control-allow-origin": "*"})
        return healthy(request)
    assert not run("https://api.example", ORIGIN, REVISION, transport=httpx.MockTransport(handler))["passed"]


def test_production_cannot_start_with_ephemeral_sqlite():
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        Settings(app_env="production", auth_mode="firebase", firebase_project_id="release-test", database_url="sqlite:///./resume_app.db").validate()
    Settings(app_env="production", auth_mode="firebase", firebase_project_id="release-test", database_url="postgresql+psycopg://localhost/release-test").validate()


@pytest.mark.parametrize("query", [False, True])
def test_learned_embeddings_use_bounded_batches(monkeypatch, query):
    calls = []
    class Encoder:
        def query_embed(self, texts, *, batch_size):
            calls.append(("query", batch_size))
            return [[1.0] * 384 for _ in texts]

        def passage_embed(self, texts, *, batch_size):
            calls.append(("passage", batch_size))
            return [[1.0] * 384 for _ in texts]
    monkeypatch.setattr(embeddings, "settings", SimpleNamespace(embedding_provider="fastembed", embedding_batch_size=8))
    monkeypatch.setattr(embeddings, "model", lambda: Encoder())
    vectors = embeddings.embed(["bounded model call"], query=query)
    assert calls == [("query" if query else "passage", 8)]
    assert sum(x*x for x in vectors[0]) == pytest.approx(1)


@pytest.mark.parametrize("size", [0, 65])
def test_invalid_embedding_batch_is_rejected(size):
    with pytest.raises(RuntimeError, match="EMBEDDING_BATCH_SIZE"):
        Settings(app_env="development", auth_mode="development", embedding_batch_size=size).validate()
