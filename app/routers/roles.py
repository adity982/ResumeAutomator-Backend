"""Public resume-to-roles matching. Nothing sent here is stored or logged."""
from __future__ import annotations

from threading import BoundedSemaphore
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..services import feed, job_boards, role_match
from ..services.documents import InvalidDocument, parse_pdf

router = APIRouter(prefix="/api/v1/roles", tags=["roles"])
# Anyone can upload here, so PDF work is capped to keep the rest of the API responsive.
_parsing = BoundedSemaphore(2)


class MatchRequest(BaseModel):
    skills: list[str] = Field(min_length=1, max_length=80)
    experience: Literal["entry", "mid", "any"] = "entry"

    @field_validator("skills")
    @classmethod
    def clean(cls, values):
        if any(len(value) > 80 for value in values):
            raise ValueError("Each skill must be 80 characters or fewer.")
        cleaned = list(dict.fromkeys(job_boards.canonical_skill(value) for value in values if value.strip()))
        if not cleaned:
            raise ValueError("Add at least one skill.")
        return cleaned


@router.post("/resume-skills")
def resume_skills(file: UploadFile = File(...)):
    """Return only the skills found. The document and its text are discarded with the request."""
    if file.content_type not in {"application/pdf", "application/x-pdf", "application/octet-stream"}:
        raise HTTPException(415, "Only PDF uploads are supported.")
    if not _parsing.acquire(timeout=10):
        raise HTTPException(503, "Several resumes are being read right now. Try again in a moment.", headers={"Retry-After": "10"})
    try:
        parsed = parse_pdf(file.file.read(settings.max_upload_bytes + 1))
    except InvalidDocument as exc:
        raise HTTPException(400, str(exc)) from exc
    finally:
        _parsing.release()
    return {"skills": job_boards.find_skills(parsed["raw_content"])}


@router.post("/match")
def match_roles(payload: MatchRequest, background: BackgroundTasks, db: Session = Depends(get_db)):
    result = role_match.rank_roles(db, payload.skills, payload.experience)
    # Visitors may be the first traffic in days. Only boards that are due are fetched.
    if settings.feed_sync_enabled and feed.has_due_boards(db):
        background.add_task(feed.refresh)
    return {**result, "skills": payload.skills, "last_checked_at": feed.sync_status(db)["last_checked_at"]}
