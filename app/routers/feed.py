from __future__ import annotations

import datetime as dt
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from .. import models, schemas
from ..auth import get_current_user
from ..config import settings
from ..database import get_db
from ..deps import ensure_user
from ..services import feed, job_boards
from .core import create_job

router = APIRouter(prefix="/api/v1/feed", tags=["feed"])


class Preferences(BaseModel):
    titles: list[str] = Field(default_factory=list, max_length=10)
    skills: list[str] = Field(default_factory=list, max_length=40)
    locations: list[str] = Field(default_factory=list, max_length=10)
    include_remote: bool = True
    experience: Literal["entry", "mid", "any"] = "entry"
    max_age_days: Literal[0, 7, 30, 90] = 30

    @field_validator("titles", "skills")
    @classmethod
    def clean(cls, values):
        cleaned = list(dict.fromkeys(" ".join(value.split()) for value in values if value.strip()))
        if any(len(value) > 80 for value in cleaned):
            raise ValueError("Each entry must be 80 characters or fewer.")
        return cleaned

    @field_validator("locations")
    @classmethod
    def known_city(cls, values):
        if set(values) - job_boards.CITIES.keys():
            raise ValueError("Choose cities from the list.")
        return values


def _posting(db: Session, posting_id: int) -> models.JobPosting:
    posting = db.get(models.JobPosting, posting_id)
    if posting is None:
        raise HTTPException(404, "Job not found.")
    return posting


def _action(db: Session, uid: str, posting_id: int) -> models.FeedAction | None:
    return db.query(models.FeedAction).filter_by(user_uid=uid, posting_id=posting_id).first()


def _lock_user(db: Session, auth: schemas.AuthUser) -> None:
    ensure_user(db, auth)
    db.query(models.User).filter_by(uid=auth.uid).with_for_update().one()


@router.get("")
def read_feed(sort: Literal["best", "newest"] = "best", call: Literal["", "apply", "stretch", "skip"] = "", limit: int = Query(20, ge=1, le=50), offset: int = Query(0, ge=0), db: Session = Depends(get_db), auth: schemas.AuthUser = Depends(get_current_user)):
    saved = db.get(models.FeedPreference, auth.uid)
    prefs = Preferences(**(saved.data if saved else {})).model_dump()
    result = feed.build_feed(db, auth.uid, prefs, saved.caught_up_at if saved else None, sort, limit, offset, call)
    return {**result, "preferences": prefs, "configured": saved is not None, "cities": list(job_boards.CITIES), "sync": {**feed.sync_status(db), "enabled": settings.feed_sync_enabled}}


@router.post("/refresh", status_code=202)
def refresh_feed(background: BackgroundTasks, db: Session = Depends(get_db), auth: schemas.AuthUser = Depends(get_current_user)):
    """Only boards that are due are fetched, so repeated calls cost nothing."""
    started = settings.feed_sync_enabled and feed.has_due_boards(db)
    if started:
        background.add_task(feed.refresh)
    return {"started": started}


@router.put("/preferences")
def save_preferences(payload: Preferences, db: Session = Depends(get_db), auth: schemas.AuthUser = Depends(get_current_user)):
    _lock_user(db, auth)
    saved = db.get(models.FeedPreference, auth.uid)
    if saved is None:
        saved = models.FeedPreference(user_uid=auth.uid, caught_up_at=feed.now_utc())
        db.add(saved)
    saved.data = payload.model_dump()
    db.commit()
    return payload


class CaughtUp(BaseModel):
    through: dt.datetime


@router.post("/caught-up", status_code=204)
def caught_up(payload: CaughtUp, db: Session = Depends(get_db), auth: schemas.AuthUser = Depends(get_current_user)):
    """Clear the New labels only up to what the user had loaded."""
    _lock_user(db, auth)
    saved = db.get(models.FeedPreference, auth.uid)
    if saved is None:
        saved = models.FeedPreference(user_uid=auth.uid, data=Preferences().model_dump())
        db.add(saved)
    saved.caught_up_at = min(feed.utc(payload.through), feed.now_utc())
    db.commit()
    return Response(status_code=204)


@router.get("/{posting_id}")
def read_posting(posting_id: int, db: Session = Depends(get_db), auth: schemas.AuthUser = Depends(get_current_user)):
    posting = _posting(db, posting_id)
    return {"id": posting.id, "description": posting.description, "open": posting.closed_at is None}


@router.post("/{posting_id}/save", response_model=schemas.JobRead)
def save_posting(posting_id: int, db: Session = Depends(get_db), auth: schemas.AuthUser = Depends(get_current_user)):
    posting = _posting(db, posting_id)
    _lock_user(db, auth)
    action = _action(db, auth.uid, posting_id)
    if action and action.state == "saved" and action.saved_job_id:
        return db.get(models.SavedJob, action.saved_job_id)
    if posting.closed_at is not None or len(posting.description) < 30:
        raise HTTPException(409, "The employer no longer lists this job, or gave no description.")
    if action is None:
        action = models.FeedAction(user_uid=auth.uid, posting_id=posting_id)
        db.add(action)
    action.state = "saved"
    job = create_job(schemas.JobCreate(title=posting.title, company=posting.company, location=posting.location, source_url=posting.url, description=posting.description, extraction_method="scrape"), db, auth)
    action.saved_job_id = job.id
    db.commit()
    db.refresh(job)
    return job


@router.post("/{posting_id}/hide", status_code=204)
def hide_posting(posting_id: int, db: Session = Depends(get_db), auth: schemas.AuthUser = Depends(get_current_user)):
    _posting(db, posting_id)
    _lock_user(db, auth)
    action = _action(db, auth.uid, posting_id)
    if action is None:
        action = models.FeedAction(user_uid=auth.uid, posting_id=posting_id)
        db.add(action)
    action.state = "hidden"
    db.commit()
    return Response(status_code=204)


@router.delete("/{posting_id}/hide", status_code=204)
def unhide_posting(posting_id: int, db: Session = Depends(get_db), auth: schemas.AuthUser = Depends(get_current_user)):
    action = _action(db, auth.uid, posting_id)
    if action and action.state == "hidden":
        if action.saved_job_id:
            action.state = "saved"
        else:
            db.delete(action)
        db.commit()
    return Response(status_code=204)


@router.delete("/hidden/all", status_code=204)
def unhide_all(db: Session = Depends(get_db), auth: schemas.AuthUser = Depends(get_current_user)):
    for action in db.query(models.FeedAction).filter_by(user_uid=auth.uid, state="hidden"):
        if action.saved_job_id:
            action.state = "saved"
        else:
            db.delete(action)
    db.commit()
    return Response(status_code=204)
