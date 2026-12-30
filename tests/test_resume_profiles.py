import fitz
import pytest
from app.services.documents import create_pdf, InvalidDocument
from app.services.ai import tailor
from app.routers.profiles import csv_preview

def test_resume_one_page_preserves_selectable_text():
    text = "ADITYA DATTA\nEXPERIENCE\nEngineer | Example | 2026\n- Built Python APIs.\nEDUCATION\nComputer Science degree"
    with fitz.open(stream=create_pdf(text, "standard", "resume"), filetype="pdf") as pdf:
        assert len(pdf) == 1
        assert "Built Python APIs." in pdf[0].get_text()

def test_resume_overflow_does_not_silently_truncate():
    with pytest.raises(InvalidDocument, match="Nothing was cut"):
        create_pdf("\n".join(["Long experience line " * 15] * 90), "standard", "resume")
    with fitz.open(stream=create_pdf("line\n" * 100, "standard", "cover_letter"), filetype="pdf") as pdf:
        assert len(pdf) > 1

def test_tailor_selects_within_entry_without_inventing():
    text = "NAME\nEXPERIENCE\nEngineer | A | 2025\n- Organized meetings.\n- Built Python APIs.\n- Tested SQL transactions.\nEDUCATION\nCS degree"
    result = tailor(text, "Python SQL APIs required", [])
    assert result.tailored.index("Built Python") < result.tailored.index("Tested SQL")
    assert "Organized" not in result.tailored
    assert "Engineer | A | 2025" in result.tailored
    assert "Organized" in " ".join(result.warnings)
    assert "Rust" not in result.tailored

def test_linkedin_csv_preview_quotes_dates_and_unverified():
    rows = csv_preview('Name,Authority,Started On,Finished On\n"Cloud, Associate",Issuer,2025,2028\n')
    assert rows[0]["statement"] == "Cloud, Associate | Issuer | 2025 | 2028"
    assert rows[0]["verified"] is False
    with pytest.raises(ValueError): csv_preview("Wrong,Columns\na,b")

def test_profile_preview_requires_auth_and_no_arbitrary_url(client, auth_headers):
    assert client.post("/api/v1/profiles/preview", json={"platform":"codeforces","handle":"tourist"}).status_code == 401
    assert client.post("/api/v1/profiles/preview", headers=auth_headers, json={"platform":"codeforces","handle":"http://127.0.0.1"}).status_code == 422

def test_unreviewed_and_other_users_profile_evidence_rejected(client, auth_headers):
    item = client.post("/api/v1/evidence",headers=auth_headers,json={"category":"certification","title":"Cloud","statement":"Cloud credential from issuer","verified":False}).json()
    payload={"resume_text":"Candidate with experience building Python APIs.","jd_text":"Seeking Python developer with tested API experience.","career_evidence_ids":[item['id']]}
    assert client.post('/api/v1/ai/tailor',headers=auth_headers,json=payload).status_code == 409
    other={'Authorization':'Bearer dev:user-2:other@example.com'}
    assert client.post('/api/v1/ai/tailor',headers=other,json=payload).status_code == 404
    client.patch(f"/api/v1/evidence/{item['id']}",headers=auth_headers,json={"verified":True})
    result=client.post('/api/v1/ai/tailor',headers=auth_headers,json=payload).json()
    assert 'CERTIFICATIONS' in result['tailored']
    assert 'Cloud credential from issuer' in result['tailored']


def test_project_selection_keeps_headers_and_skill_order():
    text = "NAME\nTECHNICAL SKILLS\nLanguages: Ruby, Python, Java\nPROJECTS\nWeather | React\n- Built weather UI.\nAPI | Python\n- Built Python API.\nData | SQL\n- Tested SQL data.\nEDUCATION\nDegree"
    result = tailor(text, "Python SQL backend API", [])
    assert "Languages: Python, Ruby, Java" in result.tailored
    assert "Weather | React" not in result.tailored
    assert "API | Python\n- Built Python API." in result.tailored
    assert "EDUCATION\nDegree" in result.tailored


def test_codeforces_preview_uses_fixed_api_and_starts_unverified(client, auth_headers, monkeypatch):
    import httpx
    from app.routers import profiles
    original = httpx.Client
    def handler(request):
        assert request.url.host == "codeforces.com"
        assert request.url.path == "/api/user.info"
        return httpx.Response(200,json={"status":"OK","result":[{"handle":"example","rating":1200,"maxRating":1400}]})
    monkeypatch.setattr(profiles.httpx,'Client',lambda **kwargs: original(transport=httpx.MockTransport(handler)))
    response=client.post('/api/v1/profiles/preview',headers=auth_headers,json={"platform":"codeforces","handle":"example"})
    assert response.status_code == 200
    row=response.json()['items'][0]
    assert '1200' in row['statement'] and '1400' in row['statement']
    assert row['verified'] is False


def test_unrated_codeforces_profile_is_not_a_connection_failure(client, auth_headers, monkeypatch):
    import httpx
    from app.routers import profiles
    original = httpx.Client
    monkeypatch.setattr(profiles.httpx, 'Client', lambda **kw: original(transport=httpx.MockTransport(lambda request: httpx.Response(200,json={"status":"OK","result":[{"handle":"unrated"}]}))))
    response = client.post('/api/v1/profiles/preview',headers=auth_headers,json={"platform":"codeforces","handle":"unrated"})
    assert response.status_code == 200
    assert response.json()['items'] == []
    assert 'no rated contest history' in response.json()['notice']


def test_linkedin_pdf_preview_rejects_invalid_file_and_requires_auth(client, auth_headers):
    assert client.post('/api/v1/profiles/linkedin/pdf',files={'file':('profile.pdf',b'not a pdf','application/pdf')}).status_code == 401
    assert client.post('/api/v1/profiles/linkedin/pdf',headers=auth_headers,files={'file':('profile.pdf',b'not a pdf','application/pdf')}).status_code == 422


def test_linkedin_pdf_import_excludes_contact_and_handles_footer_block():
    from app.routers.profiles import linkedin_pdf_candidates
    doc=fitz.open(); page=doc.new_page(width=612,height=792)
    page.insert_text((22,60),'Contact')
    page.insert_text((22,80),'private@example.com')
    page.insert_text((22,260),'Certifications')
    page.insert_text((22,283),'Cloud Associate')
    page.insert_text((224,100),'Experience')
    page.insert_text((224,130),'Example Corp')
    page.insert_text((224,150),'Backend Engineer')
    page.insert_text((224,170),'May 2024 - July 2024')
    page.insert_text((224,190),'Built tested APIs.')
    rows=linkedin_pdf_candidates(doc.tobytes()); doc.close()
    assert len(rows)==2
    assert all(not row['verified'] for row in rows)
    assert 'private@example.com' not in str(rows)
    assert any('Backend Engineer' in row['statement'] for row in rows)


def test_limited_pilot_rejects_repository_queue_without_worker(client, auth_headers, monkeypatch):
    from app.routers import portfolio
    from types import SimpleNamespace
    monkeypatch.setattr(portfolio,'settings',SimpleNamespace(repository_imports_enabled=False))
    response=client.post('/api/v1/sources/preview',headers=auth_headers,json={'url':'https://github.com/adity982/taskflow'})
    assert response.status_code == 503
    assert 'limited hosted pilot' in response.json()['error']['message']
    response=client.post('/api/v1/sources/1/import',headers=auth_headers,json={'paths':['README.md'],'relationship':'personal','contribution':'Implemented the example workflow'})
    assert response.status_code == 503

