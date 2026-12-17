import uuid

import httpx

from config import settings
from main import app
from services import sso_service
from services.auth_service import auth_service


async def test_google_and_microsoft_sso_flow_and_domain_org_matching(monkeypatch):
    auth_service.reset_in_memory_state()
    suffix = uuid.uuid4().hex[:6]
    corp_domain = f"acme{suffix}.io"
    alice_email = f"alice@{corp_domain}"
    bob_email = f"bob@{corp_domain}"
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "google-client-123")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "google-secret-456")
    monkeypatch.setattr(settings, "MICROSOFT_CLIENT_ID", "ms-client-789")
    monkeypatch.setattr(settings, "MICROSOFT_CLIENT_SECRET", "ms-secret-012")
    monkeypatch.setattr(settings, "OAUTH_REDIRECT_BASE_URL", "https://app.example.test")

    async def fake_exchange(provider, code, redirect_uri, transport=None):
        if code == "code-alice":
            return {
                "provider": provider,
                "sub": "sub-alice",
                "email": alice_email,
                "full_name": "Alice Acme",
                "email_verified": True,
            }
        if code == "code-bob":
            return {
                "provider": provider,
                "sub": "sub-bob",
                "email": bob_email,
                "full_name": "Bob Acme",
                "email_verified": True,
            }
        return {
            "provider": provider,
            "sub": "sub-gmail",
            "email": "solo@gmail.com",
            "full_name": "Solo User",
            "email_verified": True,
        }

    monkeypatch.setattr(sso_service, "exchange_code_for_profile", fake_exchange)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        g_start = await client.get("/api/v1/auth/oauth/google")
        assert g_start.status_code == 200
        g_data = g_start.json()
        assert "accounts.google.com" in g_data["authorization_url"]
        assert g_data["state"]

        # İlk kurumsal giriş: yeni workspace açılır
        cb_alice = await client.get(
            "/api/v1/auth/oauth/google/callback",
            params={"code": "code-alice", "state": g_data["state"]},
        )
        assert cb_alice.status_code == 200
        alice_body = cb_alice.json()
        assert alice_body["created"] is True
        assert alice_body["matched_existing_org"] is False
        assert alice_body["organization"]["name"].lower().startswith("acme")
        acme_org_id = alice_body["organization"]["id"]

        # Microsoft SSO ile aynı kurumsal domainden ikinci kullanıcı -> aynı şirkete bağlanır
        m_start = await client.get("/api/v1/auth/oauth/microsoft")
        assert m_start.status_code == 200
        m_state = m_start.json()["state"]
        assert "login.microsoftonline.com" in m_start.json()["authorization_url"]

        cb_bob = await client.get(
            "/api/v1/auth/oauth/microsoft/callback",
            params={"code": "code-bob", "state": m_state},
        )
        assert cb_bob.status_code == 200
        bob_body = cb_bob.json()
        assert bob_body["created"] is True
        assert bob_body["matched_existing_org"] is True
        assert bob_body["organization"]["id"] == acme_org_id

        # JWT geçerliliği (/auth/me)
        me = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {bob_body['access_token']}"},
        )
        assert me.status_code == 200
        assert me.json()["email"] == bob_email
        assert me.json()["org_id"] == acme_org_id

        # Yanlış/sağlayıcı uyumsuz state reddedilir
        bad_state = await client.get(
            "/api/v1/auth/oauth/google/callback",
            params={"code": "code-alice", "state": m_state},
        )
        assert bad_state.status_code == 400


async def test_oidc_token_exchange_with_mock_http_transport(monkeypatch):
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "cid")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "csec")

    def handler(request: httpx.Request) -> httpx.Response:
        if "oauth2.googleapis.com/token" in str(request.url):
            return httpx.Response(200, json={"access_token": "tok-xyz"})
        if "userinfo" in str(request.url):
            assert request.headers["Authorization"] == "Bearer tok-xyz"
            return httpx.Response(
                200,
                json={"sub": "u-1", "email": "dev@corp.dev", "name": "Dev Corp", "email_verified": True},
            )
        return httpx.Response(404)

    profile = await sso_service.exchange_code_for_profile(
        provider="google",
        code="auth-code",
        redirect_uri="https://app.example.test/api/v1/auth/oauth/google/callback",
        transport=httpx.MockTransport(handler),
    )
    assert profile["email"] == "dev@corp.dev"
    assert profile["full_name"] == "Dev Corp"
