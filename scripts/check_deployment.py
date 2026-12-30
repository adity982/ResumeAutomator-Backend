"""Read-only public release probes; never logs credentials or response bodies."""
import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit

import httpx


def run(api, origin, expected_revision, *, transport=None):
    for value in (api, origin):
        parsed = urlsplit(value)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ("", "/"):
            raise ValueError("Use HTTPS origins without embedded credentials, paths, queries or fragments.")
    results = {}
    with httpx.Client(base_url=api.rstrip("/"), timeout=30, follow_redirects=False, transport=transport) as client:
        live = client.get("/health/live")
        results["live"] = live.status_code == 200
        results["expected_revision"] = live.status_code == 200 and live.json().get("revision") == expected_revision
        results["ready"] = client.get("/health/ready").status_code == 200
        capabilities = client.get("/api/v1/capabilities")
        results["vector_enabled"] = capabilities.status_code == 200 and capabilities.json().get("embedding_provider") == "fastembed"
        results["anonymous_rejected"] = client.get("/api/v1/account/export").status_code == 401
        results["development_token_rejected"] = client.get("/api/v1/account/export", headers={"Authorization": "Bearer dev:release-probe:synthetic@example.com"}).status_code == 401
        for name, path in {"workspace": "/api/v1/workspace", "sources": "/api/v1/sources", "work_queue": "/api/v1/work-queue"}.items():
            results[f"{name}_anonymous_rejected"] = client.get(path).status_code == 401
            results[f"{name}_development_token_rejected"] = client.get(path, headers={"Authorization": "Bearer dev:release-probe:synthetic@example.com"}).status_code == 401
        cors = client.options("/api/v1/account/export", headers={"Origin": origin, "Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "authorization"})
        results["frontend_cors"] = cors.status_code == 200 and cors.headers.get("access-control-allow-origin") == origin
        unrelated = client.options("/api/v1/workspace", headers={"Origin": "https://release-probe.invalid", "Access-Control-Request-Method": "GET"})
        results["unrelated_origin_rejected"] = "access-control-allow-origin" not in unrelated.headers
    return {"passed": all(results.values()), "checks": results, "limits": "Read-only probes cannot verify actual sign-in, worker processing or end-user completion. An upstream authentication gateway can return 401 for absent routes; the signed-in journey remains required."}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", required=True)
    parser.add_argument("--frontend", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--report", type=Path, help="Write the sanitized JSON result to this file.")
    args = parser.parse_args()
    try:
        result = run(args.api, args.frontend, args.revision)
    except Exception as exc:
        result = {"passed": False, "error_type": type(exc).__name__}
    print(json.dumps(result, indent=2))
    if args.report:
        args.report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    raise SystemExit(0 if result["passed"] else 1)
