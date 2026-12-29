"""Isolated Windows/PostgreSQL 18 release lab. Never touches provider resources.

Generated credentials, database files, dumps and logs stay in .local-release/.
Development identities are local test identities, not Firebase sign-in proof.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

import httpx

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / ".local-release"
CONFIG = STATE / "private.json"
PGROOT = Path("C:/Program Files/PostgreSQL/18")


def load():
    return json.loads(CONFIG.read_text(encoding="utf-8-sig"))


def environment(c):
    return {**os.environ, "APP_ENV": "development", "AUTH_MODE": "development",
            "DATABASE_URL": f"postgresql+psycopg://resume_app:{c['app_password']}@127.0.0.1:{c['port']}/resume_local",
            "EMBEDDING_PROVIDER": "fastembed", "MODEL_CACHE_DIR": str(ROOT / ".cache/models"),
            "EMBEDDING_BATCH_SIZE": "8",
            "CORS_ORIGINS": "http://127.0.0.1:5178", "RELEASE_SHA": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            "GROQ_API_KEY": "", "GITHUB_PUBLIC_TOKEN": "", "GITHUB_APP_CLIENT_SECRET": "", "RATE_LIMIT_PER_MINUTE": "1000"}


def connection(c, database="postgres", *, application=False):
    return psycopg.connect(host="127.0.0.1", port=c["port"], user="resume_app" if application else "resume_operator", password=c["app_password"] if application else c["admin_password"], dbname=database, autocommit=True, connect_timeout=5)


def stop_process(p):
    if p.poll() is None:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
        else:
            p.terminate()
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            p.kill()


def command(args, *, env=None):
    # pg_ctl's detached Windows server can inherit pipe handles. A file avoids
    # waiting for EOF from the long-lived server after pg_ctl itself exits.
    with (STATE / "private-command.log").open("a") as log:
        subprocess.run([str(x) for x in args], cwd=ROOT, env=env, check=True, stdout=log, stderr=log)


def prepare(extension):
    if not (extension / "vector.dll").is_file():
        raise ValueError("Build the official pgvector DLL first.")
    STATE.mkdir(exist_ok=True)
    if not CONFIG.exists():
        CONFIG.write_text(json.dumps({"port": 55439, "admin_password": secrets.token_hex(24), "app_password": secrets.token_hex(24)}))
        CONFIG.chmod(0o600)
    c = load()
    share, lib = STATE / "share/extension", STATE / "lib"
    share.mkdir(parents=True, exist_ok=True)
    lib.mkdir(exist_ok=True)
    if not (lib / "vector.dll").exists() or (extension / "vector.dll").read_bytes() != (lib / "vector.dll").read_bytes():
        shutil.copy2(extension / "vector.dll", lib / "vector.dll")
    for script in (extension / "sql").glob("vector--*.sql"):
        shutil.copy2(script, share / script.name)
    control = (extension / "vector.control").read_text(encoding="utf-8").replace("$libdir/vector", (lib / "vector").as_posix().replace("'", "''"))
    (share / "vector.control").write_text(control, encoding="utf-8")
    data = STATE / "pgdata"
    if not (data / "PG_VERSION").exists():
        password_file = STATE / "init-password.tmp"
        password_file.write_text(c["admin_password"])
        try:
            command([PGROOT / "bin/initdb.exe", "-D", data, "-U", "resume_operator", "-A", "scram-sha-256", "--pwfile", password_file, "--encoding=UTF8", "--locale=C"])
        finally:
            password_file.unlink(missing_ok=True)
        with (data / "postgresql.conf").open("a") as f:
            f.write(f"\nlisten_addresses='127.0.0.1'\nport={c['port']}\nextension_control_path='{(STATE / 'share').as_posix()};$system'\n")
    status = subprocess.run([str(PGROOT / "bin/pg_ctl.exe"), "status", "-D", str(data)], capture_output=True)
    if status.returncode != 0:
        command([PGROOT / "bin/pg_ctl.exe", "start", "-D", data, "-l", STATE / "postgres.log", "-w"])
    with connection(c) as db:
        if not db.execute("SELECT 1 FROM pg_roles WHERE rolname='resume_app'").fetchone():
            db.execute(sql.SQL("CREATE ROLE resume_app LOGIN PASSWORD {}").format(sql.Literal(c["app_password"])))
        if not db.execute("SELECT 1 FROM pg_database WHERE datname='resume_local'").fetchone():
            db.execute("CREATE DATABASE resume_local OWNER resume_app")
    with connection(c, "resume_local") as db:
        db.execute("CREATE EXTENSION IF NOT EXISTS vector")
        version = db.execute("SELECT extversion FROM pg_extension WHERE extname='vector'").fetchone()[0]
    command([sys.executable, "-m", "alembic", "upgrade", "head"], env=environment(c))
    print(json.dumps({"prepared": True, "pgvector": version, "api": "http://127.0.0.1:8012", "auth": "local development identities; not Firebase"}))


def serve():
    c = load()
    with connection(c, "resume_local") as db:
        if db.execute("SELECT version_num FROM alembic_version").fetchone()[0] != "0007_job_feed":
            raise RuntimeError("Prepare the release schema before starting local services.")
    env = environment(c)
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    processes = []
    try:
        for name, args in [("api", [sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", "8012"]), ("worker", [sys.executable, "-m", "app.worker"])]:
            with (STATE / f"{name}.log").open("a") as log:
                processes.append(subprocess.Popen(args, cwd=ROOT, env=env, stdout=log, stderr=log, creationflags=flags))
        (STATE / "runtime.json").write_text(json.dumps({"api_pid": processes[0].pid, "worker_pid": processes[1].pid, "auth_mode": "development", "api_url": "http://127.0.0.1:8012"}))
        print("Local API and separate FastEmbed worker started on loopback. Ctrl+C stops these two processes.", flush=True)
        while all(p.poll() is None for p in processes):
            time.sleep(1)
        raise RuntimeError("A local process exited; inspect the private local logs.")
    finally:
        for p in processes:
            stop_process(p)


def serve_firebase():
    client_file = STATE / "firebase-client.json"
    client = json.loads(client_file.read_text(encoding="utf-8-sig"))
    names = {"VITE_FIREBASE_API_KEY", "VITE_FIREBASE_AUTH_DOMAIN", "VITE_FIREBASE_PROJECT_ID", "VITE_FIREBASE_STORAGE_BUCKET", "VITE_FIREBASE_MESSAGING_SENDER_ID", "VITE_FIREBASE_APP_ID"}
    if set(client) != names or not all(isinstance(v, str) and v.strip() for v in client.values()):
        raise ValueError("Supply only the six public Firebase browser configuration fields.")
    client = {k: v.strip() for k, v in client.items()}
    env = environment(load())
    env.update(AUTH_MODE="firebase", FIREBASE_PROJECT_ID=client["VITE_FIREBASE_PROJECT_ID"], CORS_ORIGINS="http://localhost:5179,http://127.0.0.1:5179")
    frontend = ROOT.parent / "frontend"
    frontend_env = {**os.environ, **client, "VITE_DEMO_MODE": "false", "VITE_DEV_AUTH_TOKEN": "", "VITE_API_BASE_URL": "http://127.0.0.1:8014/api/v1"}
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    processes = []
    try:
        for name, argv, cwd, child_env in [
            ("firebase-api", [sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", "8014"], ROOT, env),
            ("firebase-frontend", [shutil.which("node"), str(frontend / "node_modules/vite/bin/vite.js"), "--host", "127.0.0.1", "--port", "5179", "--strictPort"], frontend, frontend_env),
        ]:
            with (STATE / f"{name}.log").open("a") as log:
                processes.append(subprocess.Popen(argv, cwd=cwd, env=child_env, stdout=log, stderr=log, creationflags=flags))
        print("Local Firebase acceptance: http://localhost:5179/ . Sign in manually; no passwords or tokens in chat. Existing local worker handles queued imports.", flush=True)
        while all(p.poll() is None for p in processes):
            time.sleep(1)
        raise RuntimeError("A Firebase acceptance process exited; inspect private logs.")
    finally:
        for p in processes:
            stop_process(p)


def fingerprint(c, database):
    with connection(c, database, application=True) as db:
        tables = db.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename").fetchall()
        result = {}
        for (table,) in tables:
            rows = db.execute(sql.SQL("SELECT row_to_json(t)::text FROM {} t").format(sql.Identifier(table))).fetchall()
            canonical = sorted(json.dumps(json.loads(row[0]), sort_keys=True, separators=(",", ":")) for row in rows)
            result[table] = {"rows": len(rows), "sha256": hashlib.sha256("\n".join(canonical).encode()).hexdigest()}
        return result


def snapshot():
    c = load()
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d%H%M%S")
    backup = STATE / f"backup-{stamp}.dump"
    target = "resume_restore_" + stamp
    before = fingerprint(c, "resume_local")
    env = {**os.environ, "PGPASSWORD": c["admin_password"]}
    common = ["-h", "127.0.0.1", "-p", str(c["port"]), "-U", "resume_operator"]
    command([PGROOT / "bin/pg_dump.exe", *common, "-Fc", "-f", backup, "resume_local"], env=env)
    with connection(c) as db:
        db.execute(sql.SQL("CREATE DATABASE {} OWNER resume_app").format(sql.Identifier(target)))
    with connection(c, target) as db:
        db.execute("CREATE EXTENSION vector")
    command([PGROOT / "bin/pg_restore.exe", *common, "--exit-on-error", "--no-owner", "--no-comments", "--role", "resume_app", "-d", target, backup], env=env)
    after = fingerprint(c, target)
    assert before == after, "Restored row counts/content differ; original database remains untouched."
    with connection(c, target, application=True) as db:
        assert db.execute("SELECT '[1,2,3]'::vector <=> '[1,2,3]'::vector").fetchone()[0] == 0
        expected = db.execute("SELECT data FROM workspace_drafts WHERE user_uid='local-user'").fetchone()
        if expected is None:
            raise RuntimeError("Save a local acceptance workspace before testing application recovery.")
    # Prove the restored database can serve the draft through the application,
    # not only through an administrator's SQL connection. The original API stays up.
    restored_env = environment(c)
    restored_env["DATABASE_URL"] = restored_env["DATABASE_URL"].rsplit("/", 1)[0] + "/" + target
    with (STATE / "restore-api.log").open("a") as log:
        process = subprocess.Popen([sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", "8013"], cwd=ROOT, env=restored_env, stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    try:
        with httpx.Client(base_url="http://127.0.0.1:8013", timeout=2, trust_env=False) as client:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError("Restored API failed to start.")
                try:
                    if client.get("/health/ready").status_code == 200:
                        break
                except httpx.RequestError:
                    pass
                time.sleep(0.5)
            else:
                raise RuntimeError("Restored API did not become ready.")
            recovered = client.get("/api/v1/workspace", headers={"Authorization": "Bearer dev:local-user:local@example.com"})
            assert recovered.status_code == 200 and recovered.json()["data"] == expected[0]
            other = client.get("/api/v1/workspace", headers={"Authorization": "Bearer dev:restore-other:other@example.com"})
            assert other.status_code == 200 and not other.json()["data"].get("resume_text")
    finally:
        stop_process(process)
    report = {"scope": "Actual isolated local lab database, not cloud production", "restored": True, "restore_database": target,
              "backup_sha256": hashlib.sha256(backup.read_bytes()).hexdigest(), "tables": after, "pgvector_operator_verified": True,
              "application_role_recovery_verified": True, "restored_api_workspace_recovered": True,
              "restored_api_development_identity_isolation": True, "comparison_point": "Before restored-API probes add usage counters"}
    (STATE / "restore-report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"restored": True, "table_count": len(after), "report": ".local-release/restore-report.json"}))


def regression():
    c = load()
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d%H%M%S")
    database = "resume_tests_" + stamp
    with connection(c) as db:
        db.execute(sql.SQL("CREATE DATABASE {} OWNER resume_app").format(sql.Identifier(database)))
    with connection(c, database) as db:
        db.execute("CREATE EXTENSION vector")
    env = environment(c)
    env["TEST_DATABASE_URL"] = env["DATABASE_URL"].rsplit("/", 1)[0] + "/" + database
    env["CORS_ORIGINS"] = "http://localhost:5173,http://127.0.0.1:5173"
    env["PGOPTIONS"] = "-c timezone=Asia/Kolkata"
    result_file = STATE / f"tests-{stamp}.xml"
    command([sys.executable, "-m", "pytest", "--junitxml", result_file], env=env)
    suite = ET.parse(result_file).getroot().find("testsuite")
    report = {"scope": "Isolated local PostgreSQL 18 test database; synthetic fixtures", "database": database, "session_timezone": "Asia/Kolkata",
              **{key: int(suite.attrib.get(key, 0)) for key in ["tests", "failures", "errors", "skipped"]}}
    (STATE / "postgres-tests-report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "serve", "serve-firebase", "snapshot", "test", "stop-database"])
    parser.add_argument("--extension-source", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "prepare":
            if args.extension_source is None:
                parser.error("prepare requires --extension-source")
            prepare(args.extension_source.resolve())
        elif args.action == "serve":
            serve()
        elif args.action == "serve-firebase":
            serve_firebase()
        elif args.action == "test":
            regression()
        elif args.action == "stop-database":
            command([PGROOT / "bin/pg_ctl.exe", "stop", "-D", STATE / "pgdata", "-m", "fast", "-w"])
        else:
            snapshot()
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        # Connection exceptions may include local credentials. Do not print them.
        print(json.dumps({"passed": False, "error_type": type(exc).__name__, "action": "Inspect local configuration and private logs; no provider resource was changed."}))
        sys.exit(1)
