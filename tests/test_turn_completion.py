import asyncio
import uuid

import httpx
import pytest

from main import app
from routers import ws_interview as ws_api
from services.auth_service import create_access_token
from services.session_manager import session_manager
from tests.test_interrupt_flow import MockAsyncWebSocket


def headers(org, sid=None):
    token, _ = create_access_token(
        user_id=str(uuid.uuid4()), email="test@example.invalid",
        org_id=org, role="candidate" if sid else "recruiter",
        extra_claims={"session_id": sid} if sid else None,
    )
    return {"Authorization": "Bearer " + token}


@pytest.mark.asyncio
@pytest.mark.parametrize("abuse", [False, True])
async def test_spoken_close_and_panel(monkeypatch, abuse):
    sid, org = str(uuid.uuid4()), str(uuid.uuid4())
    ctx = await session_manager.get_or_create_session(
        sid, candidate_name="Test", role_title="Developer", org_id=org,
    )

    async def closing(**kwargs):
        yield "Görüşmeyi burada sonlandırıyorum."
        yield "Başka bir sorum var."

    monkeypatch.setattr(ws_api, "stream_interviewer_sentences", closing)
    ws = MockAsyncWebSocket()
    ws.query_params = {"playback": "sentence"}
    task = asyncio.create_task(ws_api.interview_websocket_endpoint(ws, sid))

    async def receive(kind):
        while True:
            event = await ws.client_receive_json()
            assert event["type"] not in {"error", "floor_open"}
            if event["type"] == kind:
                return event

    try:
        await receive("session_connected")
        await ws.client_send_json({"type": "candidate_input", "text": "Sen aptalsın!" if abuse else "Hazırım."})
        start = await receive("interviewer_text_start")
        assert start["closing"] and ("Hakaret" in start["text"]) == abuse
        await receive("interviewer_sentence_complete")
        assert ctx.state["current_stage"] != "completed"
        await ws.client_send_json({"type": "raise_hand", "turn_id": start["turn_id"]})
        await ws.client_send_json({"type": "playback_state", "status": "ended", "turn_id": start["turn_id"]})
        done = await receive("interview_completed")
        assert done["report_ready"] and done["panel_ready"]
        await ws.client_send_json({"type": "candidate_input", "text": "yankı"})
        assert ctx.state["current_stage"] == "completed"
        assert ctx.state["last_interviewer_response"] == start["text"]
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            root = "/api/v1/interviews"
            overview = root + "/analytics/overview"
            report = root + "/" + sid + "/report"
            assert sid in (await client.get(overview, headers=headers(org))).text
            result = await client.get(report, headers=headers(org))
            assert result.json()["overall_score"] == done["overall_score"]
            for auth in (headers(str(uuid.uuid4())), {}, headers(org, sid)):
                assert sid not in (await client.get(overview, headers=auth)).text
                assert (await client.get(report, headers=auth)).status_code in (401, 403)
        assert ctx.state["turn_count"] == 1
    finally:
        await ws.client_close()
        await asyncio.wait_for(task, 5)
        session_manager._sessions.pop(sid, None)
        session_manager._session_archive.pop(sid, None)


def test_quoted_insult_is_not_direct_abuse():
    assert not ws_api._direct_abuse("Bana aptal dedi, sakin kaldım.")

@pytest.mark.asyncio
async def test_invite_uses_original_employer_session():
    org = str(uuid.uuid4())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        result = await client.post("/api/v1/invites", headers=headers(org), json={
            "candidate_name": "Davet Test", "role_title": "Developer",
        })
        assert result.status_code == 201
        invite = result.json()
        token = invite["token"]
        assert invite["invite_url"].endswith("/?invite=" + token)
        access = (await client.get("/api/v1/invites/" + token)).json()
        auth = {"Authorization": "Bearer " + access["access_token"]}
        payload = {"candidate_name": "Other", "role_title": "Other", "consent": True,
                   "candidate_profile": {"org_id": str(uuid.uuid4()), "interview_mode": "practice"}}
        created = await client.post("/api/v1/interviews", headers=auth, json=payload)
        assert created.status_code == 201
        sid = created.json()["session_id"]
        assert sid == access["session_id"]
        ctx = session_manager._sessions[sid]
        assert ctx.org_id == org and ctx.state["candidate_name"] == "Davet Test"
        assert ctx.state["candidate_profile"]["interview_mode"] == "assessment"
        again = await client.post("/api/v1/interviews", headers=auth, json=payload)
        assert again.status_code == 409
        session_manager._sessions.pop(sid, None)
        session_manager._session_archive.pop(sid, None)


@pytest.mark.asyncio
async def test_short_sentences_are_separate_and_limit_is_two():
    from agents.graph import stream_interviewer_sentences
    state = {"director_plan": {"live_question": "Teşekkürler. Sonuç neydi? Ek soru?"}}
    parts = [part async for part in stream_interviewer_sentences(state, "", "behavioral")]
    assert parts == ["Teşekkürler.", "Sonuç neydi?"]


@pytest.mark.asyncio
async def test_completed_reconnect_does_not_generate_again():
    sid = str(uuid.uuid4())
    ctx = await session_manager.get_or_create_session(sid)
    ctx.state["current_stage"] = "completed"
    ctx.state["candidate_profile"].update(completed_at="done", evaluation_report={"overall_score": 72})
    ws = MockAsyncWebSocket()
    ws.query_params = {"playback": "sentence"}
    await ws_api.interview_websocket_endpoint(ws, sid)
    assert [e["type"] for e in ws.sent_history] == ["session_connected", "interview_completed"]
    assert ws.sent_history[-1]["overall_score"] == 72
    assert not ws.sent_history[-1]["panel_ready"]
    session_manager._sessions.pop(sid, None)
    session_manager._session_archive.pop(sid, None)
