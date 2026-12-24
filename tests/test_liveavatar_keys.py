import httpx
import pytest

from config import settings
from services.liveavatar_credits import LiteBudget, read_credits
from services.liveavatar_service import LiveAvatarService


def test_configured_keys_keep_order_and_skip_empty_duplicates(monkeypatch):
    monkeypatch.setattr(settings, "LIVEAVATAR_API_KEY", "your-liveavatar-api-key-here")
    monkeypatch.setattr(settings, "LIVEAVATAR_API_KEY_2", "  second ")
    monkeypatch.setattr(settings, "LIVEAVATAR_API_KEY_3", "second")
    monkeypatch.setattr(settings, "LIVEAVATAR_API_KEY_8", "last")
    monkeypatch.setattr(settings, "HEYGEN_API_KEY", "legacy")
    assert settings.liveavatar_keys == ("second", "last")
    assert settings.effective_liveavatar_key == "second"


async def test_credential_failover_stays_on_working_key(monkeypatch):
    for i in range(1, 9):
        field = "LIVEAVATAR_API_KEY" + (f"_{i}" if i > 1 else "")
        monkeypatch.setattr(settings, field, f"fake-{i}")
    svc = LiveAvatarService()
    used = []

    def request(req):
        key = req.headers["X-API-KEY"]
        used.append(key)
        if key != "fake-8":
            return httpx.Response(401, json={"message": "Invalid API key"})
        return httpx.Response(200, json={"data": {"session_token": "test-token"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(request)) as client:
        for _ in range(2):
            res = await svc._key_request(client.post, "https://test/sessions/token", json={})
            assert res.status_code == 200
    assert used == [f"fake-{i}" for i in range(1, 9)] + ["fake-8"]


@pytest.mark.parametrize("status, code, tries", [
    (401, 4010, ["first", "second"]),
    (403, 4033, ["first", "sandbox"]),
    (403, 4030, ["first"]),
    (429, 4290, ["first"]),
    (500, 5000, ["first"]),
])
async def test_failover_distinguishes_credentials_and_limits(monkeypatch, status, code, tries):
    monkeypatch.setattr(settings, "LIVEAVATAR_API_KEY", "first")
    monkeypatch.setattr(settings, "LIVEAVATAR_API_KEY_2", "second")
    svc = LiveAvatarService()
    calls = []

    def request(req):
        assert req.url.path.endswith("/sessions/token")
        key = req.headers["X-API-KEY"]
        calls.append("sandbox" if b"is_sandbox" in req.content else key)
        return httpx.Response(status, json={"code": code, "message": f"private text {key}"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(request)) as client:
        svc._client = client
        result = await svc.start_session("test", avatar_id="test-avatar", avatar_name="Test", is_sandbox=False)
    assert calls == tries
    assert result["status"] == "error"
    assert "private text" not in result["detail"]
    assert not svc.has_active_session("test")


@pytest.mark.parametrize("value,expected", [
    ("10.0", 10), ("0.25", 0.25), ("0", 0), (None, None), ("NaN", None), (-5, None), (True, None),
])
async def test_credit_read_does_not_treat_unknown_as_empty(value, expected):
    def provider(request):
        assert request.url.path == "/v1/users/credits"
        assert request.headers["X-API-KEY"] == "private"
        return httpx.Response(200, json={"data": {"credits_left": value}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client:
        assert await read_credits(client, "https://test/v1", "private") == expected


def test_lite_stream_time_and_session_duration_are_separate():
    budget = LiteBudget(100, 10, 120)
    assert budget.remaining(100) == (600, 120)
    assert budget.remaining(210) == (490, 10)
    assert budget.remaining(218) == (482, 2)
    assert LiteBudget(100, None, 120).remaining(104) == (None, 116)
    assert LiteBudget(100, 10, 60, sandbox=True).remaining(150) == (None, 10)


async def test_credit_follows_issuing_credential(monkeypatch):
    monkeypatch.setattr(settings, "LIVEAVATAR_API_KEY", "rejected")
    monkeypatch.setattr(settings, "LIVEAVATAR_API_KEY_2", "accepted")
    svc = LiveAvatarService()
    checked = []

    def provider(request):
        if request.url.path.endswith("/sessions/token"):
            if request.headers["X-API-KEY"] == "rejected":
                return httpx.Response(401, json={})
            return httpx.Response(200, json={"data": {"session_token": "fake"}})
        if request.url.path.endswith("/users/credits"):
            checked.append(request.headers["X-API-KEY"])
            return httpx.Response(200, json={"data": {"credits_left": "5.5"}})
        if request.url.path.endswith("/sessions/start"):
            return httpx.Response(201, json={"data": {"session_id": "video", "max_session_duration": 120}})
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client:
        svc._client = client
        result = await svc.start_session("test", avatar_id="test-avatar", avatar_name="Test",
                                         mode="LITE", is_sandbox=False, track_credits=True)
        assert result["status"] == "started"
        budget = svc.get_session("test").budget
        assert checked == ["accepted"]
        assert budget.remaining(budget.started) == (330, 120)
        await svc.stop_session("test")


@pytest.mark.parametrize("manual, expected", [(None, "configured"), ("first", "first")])
async def test_avatar_default_and_manual_selection(monkeypatch, manual, expected):
    monkeypatch.setattr(settings, "LIVEAVATAR_API_KEY", "test-key")
    monkeypatch.setattr(settings, "LIVEAVATAR_AVATAR_ID", "configured")
    svc = LiveAvatarService()
    selected = []

    def provider(request):
        if request.url.path.endswith("/avatars/public"):
            return httpx.Response(200, json={"data": {"results": [
                {"id": "first", "name": "Ann", "gender": "female"},
                {"id": "configured", "name": "Bryan", "gender": "male"},
            ]}})
        if request.url.path.endswith("/sessions/token"):
            import json
            selected.append(json.loads(request.content)["avatar_id"])
            return httpx.Response(200, json={"data": {"session_token": "fake"}})
        if request.url.path.endswith("/sessions/start"):
            return httpx.Response(201, json={"data": {"session_id": "video"}})
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client:
        svc._client = client
        listing = await svc.list_avatars()
        assert listing["default_avatar_id"] == "configured"
        result = await svc.start_session("test", avatar_id=manual, avatar_name="Ann",
                                         avatar_gender="female", mode="LITE", is_sandbox=False)
        assert selected == [expected]
        assert result["avatar_id"] == expected
        assert result["avatar_name"] == ("Ann" if manual else "Bryan")
        assert result["avatar_gender"] == ("female" if manual else "male")
        await svc.stop_session("test")
