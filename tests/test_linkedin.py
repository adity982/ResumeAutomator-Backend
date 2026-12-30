import dataclasses
from urllib.parse import urlsplit, parse_qs
import httpx
import pytest
from app.routers import linkedin
from app.database import SessionLocal
from app.portfolio_models import LinkedInAuthorization, LinkedInProfile

@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setattr(linkedin, 'settings', dataclasses.replace(linkedin.settings,linkedin_client_id='test-client',linkedin_client_secret='test-secret',linkedin_redirect_uri='https://api.example/api/v1/connections/linkedin/callback',linkedin_frontend_origin='https://app.example',app_env='test'))

def test_configuration_gate_and_auth(client,auth_headers):
    assert client.get('/api/v1/connections/linkedin').status_code==401
    assert client.post('/api/v1/connections/linkedin/start',headers=auth_headers).status_code==503

def test_owner_bound_single_use_state_and_basic_profile(client,auth_headers,configured,monkeypatch):
    started=client.post('/api/v1/connections/linkedin/start',headers=auth_headers).json()
    query=parse_qs(urlsplit(started['authorization_url']).query)
    assert query['scope']==['openid profile']
    state=started['state']; calls=[]; original=httpx.Client
    def handler(request):
        calls.append(request.url.host)
        if request.method=='POST':
            assert b'test-secret' in request.content
            return httpx.Response(200,json={'access_token':'temporary-token'})
        assert request.url==httpx.URL('https://api.linkedin.com/v2/userinfo')
        assert request.headers['authorization']=='Bearer temporary-token'
        return httpx.Response(200,json={'sub':'linkedin-person','name':'Example Member','email':'not-retained@example.com'})
    monkeypatch.setattr(linkedin.httpx,'Client',lambda **kw: original(transport=httpx.MockTransport(handler)))
    payload={'code':'provider-code','state':state}
    other={'Authorization':'Bearer dev:other:other@example.com'}
    assert client.post('/api/v1/connections/linkedin/complete',headers=other,json=payload).status_code==409
    assert calls==[]
    result=client.post('/api/v1/connections/linkedin/complete',headers=auth_headers,json=payload)
    assert result.status_code==200 and result.json()['name']=='Example Member'
    assert client.post('/api/v1/connections/linkedin/complete',headers=auth_headers,json=payload).status_code==409
    assert client.get('/api/v1/connections/linkedin',headers=other).json()['connected'] is False
    with SessionLocal() as db:
        row=db.get(LinkedInProfile,'user-1')
        assert row.subject=='linkedin-person'
        assert set(LinkedInProfile.__table__.columns.keys())=={'user_uid','subject','name','connected_at'}
        assert db.query(LinkedInAuthorization).count()==0
    assert client.delete('/api/v1/connections/linkedin',headers=auth_headers).status_code==204
    assert client.get('/api/v1/connections/linkedin',headers=auth_headers).json()['connected'] is False

def test_callback_is_fixed_no_store_and_does_not_exchange(client,configured):
    response=client.get('/api/v1/connections/linkedin/callback?code=test-code&state='+'s'*32,follow_redirects=False)
    assert response.status_code==303
    assert response.headers['location'].startswith('https://app.example/#/evidence?')
    assert response.headers['cache-control']=='no-store'

def test_provider_error_consumes_state_and_leaks_no_response(client,auth_headers,configured,monkeypatch):
    state=client.post('/api/v1/connections/linkedin/start',headers=auth_headers).json()['state']
    original=httpx.Client
    monkeypatch.setattr(linkedin.httpx,'Client',lambda **kw: original(transport=httpx.MockTransport(lambda r:httpx.Response(400,text='secret-provider-detail'))))
    payload={'code':'bad-code','state':state}
    response=client.post('/api/v1/connections/linkedin/complete',headers=auth_headers,json=payload)
    assert response.status_code==502 and 'secret-provider-detail' not in response.text
    assert client.post('/api/v1/connections/linkedin/complete',headers=auth_headers,json=payload).status_code==409
