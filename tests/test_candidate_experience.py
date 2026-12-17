import httpx

from main import app
from services.analytics_service import compute_overview_analytics
from services.evaluation_service import generate_interview_evaluation
from services.session_manager import session_manager


async def test_warmup_is_ungraded_and_excluded_from_scorecard():
    sid = "sess-warmup-p10"
    ctx = await session_manager.get_or_create_session(
        session_id=sid, candidate_name="Deniz Kaya", role_title="Backend Engineer"
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        g = await client.get(f"/api/v1/interviews/{sid}/warmup")
        assert g.status_code == 200
        assert g.json()["scored"] is False
        assert g.json()["duration_seconds"] == 30

        done = await client.post(
            f"/api/v1/interviews/{sid}/warmup",
            json={"skipped": False, "duration_seconds": 28},
        )
        assert done.status_code == 200
        assert done.json()["scored"] is False
        assert done.json()["completed"] is True

    # Isınma sorusu mesaj geçmişine ve Scorecard puanına eklenmez
    assert ctx.state.get("messages") == []
    report = await generate_interview_evaluation(ctx.state)
    assert report["overall_score"] >= 0


async def test_technical_issue_report_and_csat_analytics():
    sid = "sess-csat-p10"
    await session_manager.get_or_create_session(
        session_id=sid, candidate_name="Ece Demir", role_title="Frontend Engineer"
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        iss = await client.post(
            f"/api/v1/interviews/{sid}/technical-issue",
            json={
                "category": "audio",
                "description": "Mikrofon sesi kesiliyor, yeniden hak talep ediyorum.",
                "retake_requested": True,
                "diagnostics": {"browser": "Chrome", "ws_connected": True},
            },
        )
        assert iss.status_code == 201
        assert iss.json()["retake_requested"] is True

        listed = await client.get(f"/api/v1/interviews/{sid}/technical-issues")
        assert listed.status_code == 200
        assert listed.json()["retake_requested"] is True
        assert listed.json()["total"] == 1

        bad_csat = await client.post(
            f"/api/v1/interviews/{sid}/csat",
            json={"rating": 6, "feedback": "Geçersiz"},
        )
        assert bad_csat.status_code == 422

        ok_csat = await client.post(
            f"/api/v1/interviews/{sid}/csat",
            json={"rating": 5, "feedback": "Akıcı ve profesyonel bir deneyimdi."},
        )
        assert ok_csat.status_code == 201
        assert ok_csat.json()["rating"] == 5

    rec = await session_manager.restore_session_history(sid)
    overview = compute_overview_analytics([rec], {sid: rec})
    assert overview["kpis"]["avg_csat_rating"] == 5.0
    assert overview["kpis"]["csat_responses_count"] == 1
