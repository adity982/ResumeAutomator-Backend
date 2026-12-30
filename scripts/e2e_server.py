"""Dedicated local test server. Always uses a named SQLite test database."""
import hashlib
import os
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[1]
os.chdir(root)
sys.path.insert(0, str(root))
os.environ.update(APP_ENV="test", AUTH_MODE="development", DATABASE_URL="sqlite:///./e2e.db", EMBEDDING_PROVIDER="lexical", FEED_SYNC_ENABLED="false", RATE_LIMIT_PER_MINUTE="1000", CORS_ORIGINS="http://127.0.0.1:5174,http://localhost:5174")

from alembic import command
from alembic.config import Config
command.upgrade(Config(str(root / "alembic.ini")), "head")
from app import models
from app.database import SessionLocal
with SessionLocal() as db:
    if not db.get(models.User, 'local-user'):
        db.add(models.User(uid='local-user', email='local@example.com'))
        db.commit()
    if not db.query(models.PortfolioSource).filter_by(user_uid='local-user', repository='sample/api-service').first():
        source = models.PortfolioSource(user_uid='local-user', repository='sample/api-service', commit_sha='1' * 40, source_url='https://github.com/sample/api-service', description='Synthetic end-to-end test evidence, not a real repository.', is_fork=False, status='ready', relationship='personal', contribution='Synthetic fixture: implemented the test API service.', files=[])
        db.add(source)
        db.flush()
        content = 'Implemented Python FastAPI APIs with PostgreSQL persistence and request validation tests.'
        db.add(models.EvidenceChunk(user_uid='local-user', source_id=source.id, path='api.py', start_line=1, end_line=1, content=content, content_hash=hashlib.sha256(content.encode()).hexdigest(), source_url='https://github.com/sample/api-service/blob/' + '1' * 40 + '/api.py#L1', kind='implementation', review_status='approved', approved_statement=content, embedding_version='none'))
        db.commit()
import datetime as dt
from app.services import feed
now = dt.datetime.now(dt.timezone.utc)
with SessionLocal() as db:
    feed.register_boards(db)
    rows = []
    for number, (title, days) in enumerate([("Backend Engineer", 2), ("Platform Developer", 6), ("Data Engineer", 120)], 1):
        rows.append({"external_id": f"e2e-{number}", "title": title, "location": "Bengaluru, India", "cities": ["Bengaluru"], "remote": False, "in_india": True, "url": f"https://example.com/jobs/{number}", "content_hash": str(number) * 64, "posted_at": now - dt.timedelta(days=days), "body": "<p>Synthetic test posting. Build Python and FastAPI services with PostgreSQL and Kafka. 1+ years of experience.</p>"})
    # Senior roles stay out of the default feed, but give role matching enough postings to compare.
    rows += [{**rows[0], "external_id": f"e2e-senior-{number}", "title": f"Senior Backend Developer {number}", "url": f"https://example.com/jobs/senior-{number}", "content_hash": f"s{number}" * 32} for number in range(1, 6)]
    feed.store_board(db, "greenhouse:groww", rows)
    db.commit()
import uvicorn
uvicorn.run('main:app', host='127.0.0.1', port=8011)
