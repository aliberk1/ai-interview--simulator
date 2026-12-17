import httpx

from config import settings
from main import app
from services import quota_service
from services.analytics_service import compute_overview_analytics, compute_session_analytics


def test_session_quota_limits_and_cost_estimate(monkeypatch):
    monkeypatch.setattr(settings, "MAX_SESSION_DURATION_MINUTES", 30)
    monkeypatch.setattr(settings, "MAX_TURNS_PER_SESSION", 5)
    monkeypatch.setattr(settings, "MAX_TTS_CHARS_PER_SESSION", 100)
    monkeypatch.setattr(settings, "MAX_LIVEAVATAR_MINUTES_PER_SESSION", 2)

    profile = {}
    quota_service.record_turn(profile, now=1000.0)
    quota_service.record_tts_chars(profile, 60, now=1010.0)
    quota_service.start_liveavatar_usage(profile, now=1010.0)
    quota_service.stop_liveavatar_usage(profile, now=1070.0)

    ok = quota_service.check_session_quota(profile, adding_tts_chars=20, now=1200.0)
    assert ok["allowed"] is True
    assert ok["usage"]["liveavatar_minutes"] == 1.0
    assert ok["usage"]["estimated_cost_usd"] > 0

    tts_over = quota_service.check_session_quota(profile, adding_tts_chars=50, now=1200.0)
    assert tts_over["allowed"] is False
    assert "max_tts_chars" in tts_over["exceeded"]

    dur_over = quota_service.check_session_quota(profile, now=1000.0 + 31 * 60)
    assert dur_over["allowed"] is False
    assert "max_session_duration" in dur_over["exceeded"]

    turns_over = quota_service.check_session_quota(profile, turn_count=5, now=1200.0)
    assert turns_over["allowed"] is False
    assert "max_turns" in turns_over["exceeded"]

    quota_service.start_liveavatar_usage(profile, now=1100.0)
    quota_service.stop_liveavatar_usage(profile, now=1190.0)
    avatar_over = quota_service.check_session_quota(profile, starting_liveavatar=True, now=1200.0)
    assert avatar_over["allowed"] is False
    assert "max_liveavatar_minutes" in avatar_over["exceeded"]


def test_analytics_includes_usage_and_cost_summary():
    profile = {}
    quota_service.record_turn(profile, now=1000.0)
    quota_service.record_tts_chars(profile, 500, now=1005.0)
    quota_service.start_liveavatar_usage(profile, now=1005.0)
    quota_service.stop_liveavatar_usage(profile, now=1065.0)

    rec = {
        "session_id": "s-cost-1",
        "candidate_name": "Deniz",
        "role_title": "Backend",
        "turn_count": 4,
        "interruption_count": 1,
        "candidate_profile": profile,
        "messages": [],
    }
    single = compute_session_analytics(rec)
    assert single["usage_summary"]["tts_chars_used"] == 500
    assert single["usage_summary"]["liveavatar_minutes"] == 1.0
    assert single["usage_summary"]["estimated_cost_usd"] > 0

    overview = compute_overview_analytics([rec], {"s-cost-1": rec})
    assert overview["kpis"]["total_tts_chars"] == 500
    assert overview["kpis"]["total_liveavatar_minutes"] == 1.0
    assert overview["kpis"]["total_estimated_cost_usd"] == single["usage_summary"]["estimated_cost_usd"]


async def test_ip_rate_limit_middleware_blocks_excess_api_requests(monkeypatch):
    quota_service.rate_limiter.reset()
    monkeypatch.setattr(settings, "RATE_LIMIT_REQUESTS_PER_MINUTE", 2)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r1 = await client.get("/api/v1/interviews/presets")
            r2 = await client.get("/api/v1/interviews/presets")
            r3 = await client.get("/api/v1/interviews/presets")
            health = await client.get("/health")
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r3.status_code == 429
        assert int(r3.headers["retry-after"]) >= 1
        assert health.status_code == 200
    finally:
        quota_service.rate_limiter.reset()
