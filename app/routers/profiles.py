"""Preview user-owned exports and public competitive profile snapshots."""
import csv
import datetime as dt
import io
import re
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, File, UploadFile
from ..services.documents import parse_pdf, InvalidDocument
import fitz
from pydantic import BaseModel, Field
from ..auth import get_current_user

router = APIRouter(prefix="/api/v1/profiles", tags=["profile evidence"])

class ProfilePreview(BaseModel):
    platform: Literal["linkedin", "codeforces", "leetcode", "codechef", "atcoder"]
    handle: str = Field(default="", max_length=100)
    csv_text: str = Field(default="", max_length=100_000)

def csv_preview(text):
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    headers = set(reader.fieldnames or [])
    certification = {"Name", "Authority"}.issubset(headers)
    position = {"Company Name", "Title"}.issubset(headers)
    if not certification and not position:
        raise ValueError("Paste LinkedIn Certifications.csv (Name, Authority) or Positions.csv (Company Name, Title), including the header row.")
    result = []
    for row in reader:
        if len(result) >= 100:
            raise ValueError("Import at most 100 rows per preview.")
        if certification:
            title, issuer = row.get("Name", "").strip(), row.get("Authority", "").strip()
            fields = [title, issuer, row.get("Started On", ""), row.get("Finished On", "")]
        else:
            title, issuer = row.get("Title", "").strip(), row.get("Company Name", "").strip()
            fields = [title, issuer, row.get("Started On", ""), row.get("Finished On", ""), row.get("Description", "")]
        if not title or not issuer:
            continue
        statement = " | ".join(v.strip() for v in fields if v and v.strip())
        if len(statement) > 4000:
            raise ValueError("A row exceeds the 4,000-character review limit. Shorten it before importing.")
        result.append({"category": "certification" if certification else "achievement", "title": title[:240], "statement": statement, "source": "User-provided LinkedIn data export", "tags": ["linkedin"], "verified": False})
    if not result:
        raise ValueError("No complete records found in this export.")
    return result

@router.post("/preview")
def preview(payload: ProfilePreview, auth=Depends(get_current_user)):
    if payload.platform == "linkedin":
        try:
            return {"items": csv_preview(payload.csv_text), "notice": "Preview only. Export contents and account ownership are not independently verified. Review each fact before saving."}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    handle = payload.handle.strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", handle):
        raise HTTPException(422, "Use a profile handle, not a URL or password.")
    roots = {"codeforces": "https://codeforces.com/profile/", "leetcode": "https://leetcode.com/u/", "codechef": "https://www.codechef.com/users/", "atcoder": "https://atcoder.jp/users/"}
    url = roots[payload.platform] + handle
    if payload.platform != "codeforces":
        return {"items": [], "profile_url": url, "notice": "Profile link prepared. Automatic stats sync is unavailable for this provider. Add your exact achievement and source in the evidence form, then review it; no stats were inferred."}
    try:
        with httpx.Client(timeout=10, follow_redirects=False, trust_env=False) as client:
            response = client.get("https://codeforces.com/api/user.info", params={"handles": handle})
            response.raise_for_status()
            body = response.json()
        if body.get("status") != "OK" or len(body.get("result", [])) != 1:
            raise ValueError("Profile unavailable")
        user = body["result"][0]
        rating, maximum = user.get("rating"), user.get("maxRating")
        if not isinstance(rating, int) or not isinstance(maximum, int):
            return {"items": [], "profile_url": url, "notice": "Profile found, but no rated contest history is available. No rating or resume achievement was invented. You can add a specific sourced coding contribution manually."}
        stamp = dt.datetime.now(dt.timezone.utc).date().isoformat()
        return {"items": [{"category": "achievement", "title": "Codeforces contest rating", "statement": f"Codeforces {user['handle']}: rating {rating}, maximum rating {maximum} (snapshot {stamp}).", "source": url, "tags": ["codeforces", "algorithms"], "verified": False}], "notice": "Public API snapshot; handle ownership is not verified. Confirm this is your profile before saving."}
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise HTTPException(502, "Codeforces profile could not be read or has no rated history. No evidence was saved; retry later or add a sourced statement manually.")


def linkedin_pdf_candidates(content):
    parse_pdf(content)  # Enforce shared byte/page/encryption/selectable-text limits.
    with fitz.open(stream=content, filetype="pdf") as document:
        first = document[0]
        sidebar = [b[4].strip() for b in first.get_text("blocks") if b[0] < first.rect.width * 0.32 and b[1] < first.rect.height - 45 and b[4].strip()]
        main = []
        for page in document:
            # Filter individual lines: footer blocks can share an employer header.
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    if line["bbox"][0] >= page.rect.width * 0.32 and line["bbox"][1] < page.rect.height - 45:
                        value = "".join(span["text"] for span in line["spans"]).strip()
                        if value:
                            main.append(value)
    rows = []
    source = "User-provided LinkedIn Profile PDF"
    if "Certifications" in sidebar:
        for value in sidebar[sidebar.index("Certifications") + 1:]:
            if value in {"Honors-Awards", "Honors & Awards", "Languages", "Publications", "Patents"}: break
            statement = " ".join(value.split())
            if len(statement) >= 3:
                rows.append({"category":"certification", "title":statement[:240], "statement":"Listed certification: " + statement, "source":source, "tags":["linkedin", "pdf"], "verified":False})
    lines = [" ".join(line.split()) for block in main for line in block.splitlines() if line.strip()]
    if "Experience" in lines:
        lines = lines[lines.index("Experience") + 1:]
        if "Education" in lines: lines = lines[:lines.index("Education")]
        months = "January|February|March|April|May|June|July|August|September|October|November|December"
        dates = [i for i,line in enumerate(lines) if re.match(r"^(?:" + months + r") \d{4}", line)]
        for n,i in enumerate(dates):
            if i < 2: continue
            end = dates[n+1] - 2 if n + 1 < len(dates) else len(lines)
            company, role = lines[i-2:i]
            statement = " | ".join([company, role, lines[i], " ".join(lines[i+1:end])]).strip(" |")
            if len(statement) > 10000:
                raise InvalidDocument("An experience entry exceeds the review limit. Use the CSV importer for this file.")
            rows.append({"category":"achievement", "title":(company + " — " + role)[:240], "statement":statement, "source":source, "tags":["linkedin", "experience", "pdf"], "verified":False})
    if not rows:
        raise InvalidDocument("No supported LinkedIn PDF sections found. Use Positions.csv / Certifications.csv or add facts manually.")
    if len(rows) > 100:
        raise InvalidDocument("Too many profile entries; import a smaller export.")
    return rows

@router.post("/linkedin/pdf")
async def preview_linkedin_pdf(file: UploadFile = File(...), auth=Depends(get_current_user)):
    from ..config import settings
    content = await file.read(settings.max_upload_bytes + 1)
    try:
        items = linkedin_pdf_candidates(content)
    except InvalidDocument as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"items":items, "notice":"Preview from your LinkedIn PDF, not a verified credential or employment record. Check employer/title boundaries, dates, issuer and metrics against your resume. Contact details and summary claims are not imported. Save selected entries as drafts before review."}
