# Days 1–3: isolated local release lab

This is a zero-hosting-spend rehearsal, not a production deployment. It uses a separate PostgreSQL 18 cluster, pgvector, the actual local FastEmbed model, a separate worker and the full frontend. The existing Render service and public Vercel demo are unchanged. Development identities are explicitly not evidence that Firebase sign-in has passed.

## Prepare on Windows

Install the project Python dependencies from `requirements-dev.txt` and `requirements-rag.txt` in its virtual environment. PostgreSQL 18 and Microsoft's C++ build tools must already be available. Build the official pgvector source following its Windows instructions; do **not** run its global install target for this lab.

The implementation was exercised with PostgreSQL 18.4, Microsoft Build Tools 18 and pgvector 0.8.7 at source commit `f37c13f68b57d2c3472b2214fbcff699d6d34876`. `scripts/local_release.py` copies the built DLL and extension SQL into `.local-release/`, and PostgreSQL 18's `extension_control_path` loads this private copy. No system-wide extension files or existing Windows database services are changed.

```text
python scripts/local_release.py prepare --extension-source PATH_TO_BUILT_PGVECTOR
python scripts/local_release.py serve
```

The cluster listens only on `127.0.0.1:55439`, with generated passwords. The API listens only on `127.0.0.1:8012`; the worker is a separate process. Ctrl+C in `serve` stops its supervised processes. The private cluster remains available for recovery testing. No reset/drop-original-data command is provided.

For the sibling frontend, set these process-local variables and run Vite on `127.0.0.1:5178`: `VITE_API_BASE_URL=http://127.0.0.1:8012/api/v1`, `VITE_DEMO_MODE=false`, `VITE_FIREBASE_API_KEY=` and `VITE_DEV_AUTH_TOKEN=dev:local-user:local@example.com`. The API allows that exact frontend origin. These are local-only development settings; never use development authentication for a public deployment.

## Exercise the real repository

Keep the provided job snapshot and contact-redacted resume in private files under `.local-release/`. The Stripe snapshot used here was supplied by the user; vacancy status has not been independently verified. The earlier GE HealthCare URL says its role is filled.

```text
python scripts/check_local_journey.py --repository https://github.com/adity982/taskflow --job-file PRIVATE_JOB_FILE --resume-file PRIVATE_RESUME_FILE
```

The helper calls the real local API and public GitHub importer. It waits for the separate worker, checks persisted 384-dimensional normalized learned vectors and executes a pgvector cosine-distance query. It checks cross-identity reads, excludes unreviewed code from resume claims, saves an unapproved draft, generates a PDF preview and recovers workspace text. Its report contains counts, public citation links and hashes, not resume bodies. Distances show query execution; they are not a relevance benchmark or hiring prediction.

The user's stated use of AI/MCP tools is recorded without assuming implementation ownership. Evidence remains observed until specific contributions and exact wording are reviewed. The helper does not perform human approval or use real Firebase accounts. Run it only in this dedicated acceptance lab, before human review; it can create additional test job/document versions.

## Test and recover

```text
python scripts/local_release.py test
python scripts/local_release.py snapshot
```

`test` creates a separate disposable test database, with synthetic fixtures. It never runs table-dropping test fixtures against the resume workspace.

`snapshot` dumps the actual local workspace into custom PostgreSQL format and restores it into a newly named database. It compares every public table's row count and canonical row-content hash using the application role, then checks the restored vector operator. A temporary API on loopback port 8013 must recover the saved workspace and keep a second development identity separate. The original database is not overwritten. Quiesce application edits/imports during this check. Hash comparison occurs before API probes add usage counters. A local restore is not proof of a cloud production backup or a provider rollback.

Credentials, database files, dump files, JUnit results, documents and logs are all in git-ignored `.local-release/`. Dumps are local private working files, not encrypted managed backups. Do not upload this directory as CI artifacts. Share only an explicitly sanitized summary.

## Problems fixed during rehearsal

- Production now rejects the SQLite default before startup; a healthy ephemeral database is not an acceptable production release.
- Deployment probes check authenticated workspace/source/queue routes as well as revision, vectors and CORS, and can write a sanitized report.
- Embedding calls use configurable bounded batches (`EMBEDDING_BATCH_SIZE=8`, valid range 1–64), rather than the model library's large default. Both document and query paths use the limit. Resource observations belong to the test report; no hosting capacity guarantee is implied.
- Windows `pg_ctl` startup output goes to a private file, avoiding a detached server keeping captured pipes open. Application processes start only after the expected migration is present.
- Worker lease timestamps are converted to UTC instead of relabelled as UTC. PostgreSQL sessions in India time previously left imports running without saving their results; SQLite's naive UTC timestamps hid this bug. The native PostgreSQL regression command explicitly exercises `Asia/Kolkata` sessions.

## Gates before public full-workspace release

### Real Google sign-in rehearsal

Put the existing Firebase web app's six public browser settings in the ignored `.local-release/firebase-client.json`: `VITE_FIREBASE_API_KEY`, `VITE_FIREBASE_AUTH_DOMAIN`, `VITE_FIREBASE_PROJECT_ID`, `VITE_FIREBASE_STORAGE_BUCKET`, `VITE_FIREBASE_MESSAGING_SENDER_ID`, and `VITE_FIREBASE_APP_ID`. Do not use a service-account key or admin credentials. Sensitive provider environment values cannot necessarily be read back; the existing built browser client can contain these intentionally public settings.

Run `python scripts/local_release.py serve-firebase` alongside the local worker. This opens an additional API on loopback 8014 and frontend at `http://localhost:5179/`, with development tokens explicitly disabled in that frontend. Sign in manually as account A, save a private target/workspace, sign out and sign in as B to verify it is absent, then return to A and recover it. Record real results separately from development-identity tests. Google must already allow the local domain; this helper does not change provider allowlists. Ctrl+C stops its two supervised processes.

After stopping API/worker supervisors, `python scripts/local_release.py stop-database` stops only the isolated cluster. Private job and resume text is read explicitly as UTF-8 so Windows code-page defaults cannot corrupt saved snapshots.

An authorized hosting architecture/budget, operator data decision, real Firebase sign-in and two-account isolation, reviewed contributions and an approved end-user document, operational backup/restore, worker/load checks and provider rollback evidence are still required. The user's $0 local-only decision does not authorize paid provisioning or a new production release.

References: https://github.com/pgvector/pgvector#windows and https://www.postgresql.org/docs/18/runtime-config-client.html
