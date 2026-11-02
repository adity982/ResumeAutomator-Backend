"""Official basic-profile OAuth. Provider tokens never leave the exchange request."""
import datetime as dt
import hashlib
import secrets
from urllib.parse import urlencode, urlsplit
import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.orm import Session
from ..config import settings
from ..auth import get_current_user
from ..database import get_db
from ..deps import ensure_user
from ..portfolio_models import LinkedInAuthorization, LinkedInProfile

router = APIRouter(prefix="/api/v1/connections/linkedin", tags=["connections"])
NOTICE = "Basic profile only (name). Employment and certifications require separate approved API access or your export. This does not verify identity or employment."

def configured():
    return bool(settings.linkedin_client_id and settings.linkedin_client_secret and settings.linkedin_redirect_uri and settings.linkedin_frontend_origin)

def validate_config():
    if not configured(): raise HTTPException(503, "LinkedIn developer app is not configured. PDF/CSV imports remain available.")
    for value in [settings.linkedin_redirect_uri, settings.linkedin_frontend_origin]:
        url = urlsplit(value)
        if url.username or url.password or url.query or url.fragment or not url.hostname:
            raise HTTPException(503, "Invalid LinkedIn callback configuration.")
        if url.scheme != "https" and not (settings.app_env != "production" and url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1"}):
            raise HTTPException(503, "Invalid LinkedIn callback configuration.")
    origin = urlsplit(settings.linkedin_frontend_origin)
    if origin.path not in {"", "/"}: raise HTTPException(503, "Use a frontend origin without a path.")
    if settings.app_env == "production" and settings.linkedin_frontend_origin.rstrip("/") not in settings.cors_origins:
        raise HTTPException(503, "LinkedIn return origin must match a configured frontend origin.")

class Complete(BaseModel):
    code: str = Field(min_length=1, max_length=2048)
    state: str = Field(min_length=32, max_length=128)

@router.get("")
def status(db: Session = Depends(get_db), auth=Depends(get_current_user)):
    row=db.get(LinkedInProfile, auth.uid)
    return {"configured":configured(), "connected":bool(row), "name":row.name if row else None, "connected_at":row.connected_at if row else None, "notice":NOTICE}

@router.post("/start")
def start(db: Session = Depends(get_db), auth=Depends(get_current_user)):
    validate_config(); ensure_user(db, auth)
    now=dt.datetime.now(dt.timezone.utc); state=secrets.token_urlsafe(32)
    db.execute(delete(LinkedInAuthorization).where((LinkedInAuthorization.user_uid==auth.uid) | (LinkedInAuthorization.expires_at<=now)))
    db.add(LinkedInAuthorization(state_hash=hashlib.sha256(state.encode()).hexdigest(),user_uid=auth.uid,expires_at=now+dt.timedelta(minutes=10)));db.commit()
    return {"authorization_url":"https://www.linkedin.com/oauth/v2/authorization?"+urlencode({"response_type":"code","client_id":settings.linkedin_client_id,"redirect_uri":settings.linkedin_redirect_uri,"state":state,"scope":"openid profile"}), "state":state}

@router.get("/callback")
def callback(code: str = Query(default="",max_length=2048), state: str = Query(default="",max_length=128), error: str = Query(default="",max_length=100)):
    validate_config()
    params={"linkedin_error":"cancelled"} if error or not code or not state else {"linkedin_code":code,"linkedin_state":state}
    return RedirectResponse(settings.linkedin_frontend_origin.rstrip("/")+"/#/evidence?"+urlencode(params),status_code=303,headers={"Cache-Control":"no-store","Referrer-Policy":"no-referrer"})

@router.post("/complete")
def complete(payload: Complete, db: Session = Depends(get_db), auth=Depends(get_current_user)):
    validate_config()
    consumed=db.execute(delete(LinkedInAuthorization).where(LinkedInAuthorization.state_hash==hashlib.sha256(payload.state.encode()).hexdigest(), LinkedInAuthorization.user_uid==auth.uid, LinkedInAuthorization.expires_at>dt.datetime.now(dt.timezone.utc)).returning(LinkedInAuthorization.user_uid)).scalar_one_or_none(); db.commit()
    if not consumed: raise HTTPException(409,"LinkedIn authorization expired, was used, or belongs to another account. Connect again.")
    try:
        with httpx.Client(timeout=15,follow_redirects=False,trust_env=False) as client:
            response=client.post("https://www.linkedin.com/oauth/v2/accessToken",data={"grant_type":"authorization_code","code":payload.code,"redirect_uri":settings.linkedin_redirect_uri,"client_id":settings.linkedin_client_id,"client_secret":settings.linkedin_client_secret})
            if response.status_code!=200 or len(response.content)>32000: raise ValueError()
            token=response.json().get("access_token")
            if not isinstance(token,str) or not token or len(token)>16000: raise ValueError()
            response=client.get("https://api.linkedin.com/v2/userinfo",headers={"Authorization":"Bearer "+token})
            if response.status_code!=200 or len(response.content)>32000: raise ValueError()
            data=response.json()
        subject,name=data.get("sub"),data.get("name")
        if not isinstance(subject,str) or not subject or len(subject)>255 or not isinstance(name,str) or not name.strip():raise ValueError()
    except (httpx.HTTPError,ValueError,TypeError):
        raise HTTPException(502,"LinkedIn authorization could not complete. Check the app product/scopes and reconnect; no provider credentials were saved.")
    row=db.get(LinkedInProfile,auth.uid)
    if row is None: row=LinkedInProfile(user_uid=auth.uid);db.add(row)
    row.subject=subject;row.name=name[:240];row.connected_at=dt.datetime.now(dt.timezone.utc);db.commit()
    return {"connected":True,"name":row.name,"notice":NOTICE}

@router.delete("",status_code=204)
def disconnect(db: Session = Depends(get_db), auth=Depends(get_current_user)):
    db.execute(delete(LinkedInAuthorization).where(LinkedInAuthorization.user_uid==auth.uid));db.execute(delete(LinkedInProfile).where(LinkedInProfile.user_uid==auth.uid));db.commit()
    return Response(status_code=204)
