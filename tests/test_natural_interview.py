"""Local Live WebRTC signalling and sideband fixtures. No real media or paid calls."""
import asyncio
import base64
import json
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from config import settings
from db.session import close_db
from main import app
from routers.ws_interview import interview_websocket_endpoint
from services import natural_interview as live
from services.analytics_service import build_printable_html_report
from services.evaluation_service import generate_interview_evaluation
from services.live_plan import remember
from services.liveavatar_credits import LiteBudget
from services.liveavatar_service import LiveAvatarSessionState, liveavatar_service
from services.media_service import media_service
from services.session_manager import session_manager
from tests.test_interrupt_flow import MockAsyncWebSocket


BASE = "/api/v1/interviews"
DATA = dict(candidate_name="Test", role_title="Backend", consent=True, conversation_mode="natural",
            natural_voice="orkun", duration_minutes=11, candidate_profile={"interview_mode": "practice"},
            job_description="Ödeme altyapısı için Python, Redis ve SQL deneyimi aranıyor.",
            resume_chunks=["Python geliştiricisi, ödeme ve sipariş servisi."])


async def test_missing_key_and_voice_validation():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post(BASE, json=DATA)).status_code == 503
        assert (await client.post(BASE, json={**DATA, "natural_voice": "unknown"})).status_code == 422


class Side:
    def __init__(self):
        self.inbox = asyncio.Queue()
        self.commands = []

    async def send(self, message):
        payload = json.loads(message)
        self.commands.append(payload)
        if payload["type"] == "session.close":
            self.emit("session.closed")

    def emit(self, kind, part="", eid=None):
        self.inbox.put_nowait(json.dumps(dict(type=kind, delta=part, event_id=eid)))

    async def recv(self):
        return await self.inbox.get()


@pytest.mark.parametrize("automatic", [False, True])
async def test_natural_session(monkeypatch, automatic):
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "test-local-key")
    token_request = AsyncMock(return_value="temporary")
    monkeypatch.setattr(live, "simli_token", token_request)
    side = Side()
    requests = []

    @asynccontextmanager
    async def connect(url, **kwargs):
        assert url == "wss://api.openai.com/v1/live/sessions/live_local/attach"
        assert kwargs["additional_headers"] == live.headers()
        yield side

    monkeypatch.setattr(live, "connect", connect)
    real_post = httpx.AsyncClient.post

    async def post(client, url, **kwargs):
        if not url.startswith(live.API):
            return await real_post(client, url, **kwargs)
        assert kwargs["headers"] == live.headers()
        requests.append(kwargs["json"])
        if url.endswith("/live/sessions"):
            result = dict(session=dict(id="live_local"), transport=dict(sdp="test-answer"))
        else:
            assert url.endswith("/responses")
            result = {"output": [{"type": "message", "content": [{
                "type": "output_text", "text": '{"dimensions": {}, "overall_score": 75}'
            }]}]}
        return httpx.Response(200, json=result, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        payload = await client.post(BASE, json=DATA)
        assert payload.status_code == 201
        obj = payload.json()
        sid = obj["session_id"]
        token = obj["deletion_token"]
        invalid = MockAsyncWebSocket()
        invalid.close = AsyncMock()
        await invalid.client_send_json({"type": "natural_auth", "token": "wrong"})
        await interview_websocket_endpoint(invalid, sid)
        invalid.close.assert_awaited_once_with(code=4403)
        token_request.assert_not_awaited()
        assert not requests
        ws = MockAsyncWebSocket()
        ws.query_params = {"playback": "sentence"}
        task = asyncio.create_task(interview_websocket_endpoint(ws, sid))
        try:
            assert (await ws.client_receive_json())["type"] == "natural_auth_required"
            await ws.client_send_json({"type": "natural_auth", "token": token})
            hello = await ws.client_receive_json()
            assert hello["conversation_mode"] == "natural"
            if automatic:
                await ws.client_send_json({"type": "natural_simli_start"})
                assert await ws.client_receive_json() == {"type": "natural_simli_token", "token": "temporary"}
                await ws.client_send_json({"type": "natural_simli_start"})
                assert (await ws.client_receive_json())["token"] is None
                token_request.assert_awaited_once()
                assert 0 < token_request.await_args.args[0] <= 11 * 60
            else:
                token_request.assert_not_awaited()
            await ws.client_send_json({"type": "candidate_input", "text": "fake"})
            await ws.client_send_json({"type": "natural_offer", "sdp": "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111"})
            assert await ws.client_receive_json() == {"type": "natural_answer", "sdp": "test-answer"}
            session = requests[0]["session"]
            assert "Choose the next question yourself" in session["instructions"]
            assert "Let the candidate finish" in session["instructions"]
            assert "No coaching" in session["instructions"]
            assert session["audio"]["output"]["voice"] == "orkun"
            assert session["model"] == "gpt-live-1.2"
            assert session["delegation"]["responses"]["model"] == "gpt-6.3-astra"
            assert not session["client"]["data_channel"]["allowed_client_events"]
            context = session["input"][0]["content"][0]["text"]
            assert "sipariş servisi" in context and "Redis" in context
            assert token not in context
            await ws.client_send_json({"type": "raise_hand"})
            await ws.client_send_json({"type": "ping"})
            assert (await ws.client_receive_json())["type"] == "pong"
            assert side.commands[-1]["type"] == "session.thinking.append"
            side.emit("session.output_transcript.delta", "Buyurun, söz sizde.")
            assert (await ws.client_receive_json())["role"] == "interviewer"
            assert (await ws.client_receive_json())["type"] == "natural_hand_down"
            for part, eid in [("Python", "a"), ("Python", "a"), (" kullandım.", "b")]:
                side.emit("session.input_transcript.delta", part, eid)
            assert (await ws.client_receive_json())["start"]
            assert not (await ws.client_receive_json())["start"]
            if automatic:
                side.emit("session.output_transcript.delta", "Görüşmeyi sonlandırıyorum.")
                assert (await ws.client_receive_json())["type"] == "natural_caption"
            else:
                await ws.client_send_json({"type": "end_interview"})
            assert (await ws.client_receive_json())["type"] == "interview_closing"
            done = await ws.client_receive_json()
            assert done["type"] == "interview_completed" and done["report_ready"]
            assert side.commands[-1]["type"] == "session.close"
            assert requests[-1]["model"] == live.ASTRA_MODEL
            assert "Python kullandım." in requests[-1]["input"]
            ctx = await session_manager.get_or_create_session(sid)
            assert ctx.state["turn_count"] == 1
            assert ctx.state["candidate_profile"]["live_notes"][0]["answer"] == "Python kullandım."
            assert "astra" in ctx.state["candidate_profile"]["evaluation_report"]["evaluated_by"]
        finally:
            await ws.client_close()
            await asyncio.wait_for(task, 4)
            await client.delete(f"{BASE}/{sid}", headers={"X-Deletion-Token": token})
            await close_db()


async def test_overlapping_captions_are_not_answers(monkeypatch):
    send = AsyncMock()
    monkeypatch.setattr(session_manager, "send_json_safe", send)
    monkeypatch.setattr(session_manager, "persist_session_snapshot", AsyncMock())
    profile = {"conversation_mode": "natural"}
    ctx = SimpleNamespace(state={"candidate_profile": profile}, session_id="test", lock=asyncio.Lock())
    stream = live.Transcript(ctx)

    async def emit(side, delta):
        await stream.accept({"type": f"session.{side}_transcript.delta", "delta": delta})

    await emit("output", "Takımda hangi işi üstlendiniz?")
    await emit("input", "Raporu doğrula")
    await emit("output", "Hı")
    await emit("input", "dım")
    await emit("output", " hı. Hangi hata")
    await emit("input", " ve yayımladım.")
    assert not send.await_args.args[1]["start"]
    assert send.await_args.args[1]["turn_count"] == 1
    await emit("output", "yı buldunuz?")
    await emit("input", "İki kayıt eksikti.")
    await emit("output", "Görüşmeyi sonlandırıyorum.")
    await stream.flush()
    await stream.flush()
    assert ctx.state["turn_count"] == profile["usage_metrics"]["turns_used"] == 2
    first, second = profile["live_notes"]
    assert first["answer"] == "Raporu doğruladım ve yayımladım."
    assert first["question"] == "Takımda hangi işi üstlendiniz?"
    assert second["question"].endswith("Hangi hatayı buldunuz?")
    assert second["answer"] == "İki kayıt eksikti."
    assert len(ctx.state["messages"]) == 5


def review_state():
    profile = {"conversation_mode": "natural", "interview_preset": "job_posting"}
    remember(profile, 1, "İki kayıt eksikti, SQL ile saydım.", "Hangi hatayı buldunuz?")
    remember(profile, 2, "Önce yedekten geri yükledim.", "Nasıl düzelttiniz?")
    remember(profile, 3, "Ekip kaç kişilik", "Sormak istediğiniz bir soru var mı?")
    return dict(candidate_profile=profile, turn_count=3, current_stage="completed")


async def test_verified_sources_override_conflicting_model_summary(monkeypatch):
    result = {
        "overall_score": 95, "hiring_recommendation": "Strong Hire", "decision_confidence_pct": 100,
        "executive_summary": "CV score 100", "dimensions": {
            "technical_depth": dict(turn=1, score=80, quote="SQL ile saydım", rationale="Sayımı açıklıyor."),
            "analytical_problem_solving": dict(turn=2, score=60, quote="yedekten geri yükledim", rationale="Sıralama var."),
            "system_design": dict(turn=2, score=90, quote="Sunucuyu kurdum", rationale="Uydurma"),
            "communication_clarity": dict(turn=3, score=20, quote="Ekip kaç", rationale="Soru"),
            "adaptability_curveball": dict(turn=1, score=None, quote="İki kayıt", rationale="Eksik"),
        },
        "question_audit": [
            dict(turn=1, strength="Eksik kayıtları saydı.", gap="Sayım ölçütünü açıklayın.",
                 follow_up="İki ortamı nasıl karşılaştırdınız?", question="Hı", score=99),
            dict(turn=77, strength="Uydurma"),
        ],
    }
    model = AsyncMock(return_value=json.dumps(result))
    monkeypatch.setattr(live, "astra_report", model)
    state = review_state()
    report = await generate_interview_evaluation(state)
    assert "Ekip kaç" not in model.await_args.args[0]
    assert report["overall_score"] == 70
    assert report["decision_confidence_pct"] is None
    assert report["dimensions"]["system_design"]["score"] is None
    assert len(report["question_audit"]) == 2
    assert report["question_audit"][0]["question"] == "Hangi hatayı buldunuz?"
    assert "Sayım ölçütünü" in report["executive_summary"]
    assert "70/100" in report["executive_summary"]
    for text in (report["markdown_report"], build_printable_html_report(report, {})):
        assert "SQL ile saydım" in text and "İki ortamı" in text
        assert not any(v in text for v in ("CV score", "Strong Hire", "Uydurma", "Güven %", "None/100"))
    state["candidate_profile"]["question_bank"] = {
        "weights": {"technical_depth": 30, "analytical_problem_solving": 10, "system_design": 60}
    }
    assert (await generate_interview_evaluation(state))["overall_score"] == 75
    state["candidate_profile"]["question_bank"]["weights"]["analytical_problem_solving"] = 0
    assert (await generate_interview_evaluation(state))["overall_score"] is None


@pytest.mark.parametrize("raw", [None, "not JSON", '{"dimensions":null}'])
async def test_local_coaching_does_not_invent_scores(monkeypatch, raw):
    monkeypatch.setattr(live, "astra_report", AsyncMock(return_value=raw))
    state = review_state()
    for turn in range(4, 22):
        remember(state["candidate_profile"], turn, "Hedef üç saniyeydi.", "Hedefiniz neydi?")
    report = await generate_interview_evaluation(state)
    assert report["overall_score"] is None
    assert report["evaluated_by"] == "local_practice"
    assert len(report["question_audit"]) == 20
    assert report["question_audit"][0]["turn"] == 1
    assert "gerçekte" in report["question_audit"][-1]["follow_up"]
    assert len(set(report["next_round_focus"])) == len(report["next_round_focus"])
    assert "No Hire" not in report["markdown_report"]
    assert "Yetersiz kanıt" in build_printable_html_report(report, {})


@pytest.mark.parametrize("status, seconds, expected", [(200, 120, 120), (200, 3000, 1800), (401, 600, 600)])
async def test_simli_temporary_token(monkeypatch, status, seconds, expected):
    monkeypatch.setattr(settings, "SIMLI_FACE_ID", "test-face")
    monkeypatch.setattr(settings, "MAX_LIVEAVATAR_MINUTES_PER_SESSION", 30)
    post = AsyncMock(return_value=httpx.Response(
        status, json={"session_token": "video-only"},
        request=httpx.Request("POST", "https://api.simli.ai/compose/token"),
    ))
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    assert await live.simli_token(seconds) is None
    post.assert_not_awaited()
    monkeypatch.setattr(settings, "SIMLI_API_KEY", "offline-simli")
    assert await live.simli_token(seconds) == ("video-only" if status == 200 else None)
    post.assert_awaited_once_with(
        "https://api.simli.ai/compose/token",
        headers={"x-simli-api-key": "offline-simli"},
        json={"faceId": "test-face", "handleSilence": True, "maxSessionLength": expected,
              "maxIdleTime": min(expected, 300)},
    )


@pytest.mark.parametrize("mode", ["hd", "renew", "duration", "credits", "expired_quota", "invalid", "local", False])
async def test_natural_avatar_only_forwards_live_audio(monkeypatch, mode):
    hd = mode in ("hd", "renew", "duration", "credits", "expired_quota", "invalid")
    ws, side = MockAsyncWebSocket(), Side()
    profile = dict(duration_minutes=10, interview_started_at=time.time(), conversation_mode="natural")
    ctx = SimpleNamespace(
        session_id="avatar-test", state=dict(candidate_profile=profile, turn_count=0),
        lock=asyncio.Lock(), websocket=ws,
    )
    frames = asyncio.Queue()
    wire = SimpleNamespace(send=frames.put, closed=False)
    session = LiveAvatarSessionState(ctx.session_id, "local", "fake", "test", ws_conn=wire)
    if hd:
        live.quota_service.start_liveavatar_usage(profile)
        monkeypatch.setitem(liveavatar_service._sessions, ctx.session_id, session)
    monkeypatch.setattr(liveavatar_service, "stop_session", AsyncMock())
    monkeypatch.setattr(settings, "ELEVENLABS_API_KEY", "offline-elevenlabs")
    monkeypatch.setattr(settings, "TTS_PROVIDER", "elevenlabs")
    monkeypatch.setattr(media_service, "stream_tts_with_sync", AsyncMock())
    monkeypatch.setattr(session_manager, "send_json_safe", lambda sid, data: ws.send_json(data))
    monkeypatch.setattr(session_manager, "persist_session_snapshot", AsyncMock())

    opened = []

    @asynccontextmanager
    async def open_fake(*args):
        opened.append(args)
        yield side, "answer"

    monkeypatch.setattr(live, "open_live", open_fake)
    original_video = live.AvatarVideo

    def established_video(ctx):
        video = original_video(ctx)
        video.connected_at -= 120
        return video

    monkeypatch.setattr(live, "AvatarVideo", established_video)
    complete = AsyncMock()
    task = asyncio.create_task(live.run_interview(ctx, ws, complete, lambda _: False, lambda _: False))
    try:
        await ws.client_send_json(dict(type="natural_offer", avatar=True if hd else mode, sdp="fake"))
        answer = await ws.client_receive_json(2)
        assert answer["type"] == "natural_answer" and bool(answer.get("avatar")) is hd
        side.emit("session.output_transcript.delta", "Kararı kim verdi?", "aa")
        assert (await ws.client_receive_json(2))["type"] == "natural_caption"
        if mode in ("renew", "duration", "credits", "expired_quota"):
            if mode == "expired_quota":
                monkeypatch.setattr(settings, "MAX_LIVEAVATAR_MINUTES_PER_SESSION", 1)
                profile["usage_metrics"]["liveavatar_seconds_used"] = 61
            if mode in ("credits", "duration"):
                session.budget = LiteBudget(time.monotonic() - 110, 2 if mode == "credits" else 10,
                                            120 if mode == "duration" else 180)
                update = await ws.client_receive_json(2)
                assert update["type"] == "natural_avatar_budget"
                assert min(update["credit_seconds"], update["session_seconds"]) == 10
                session.budget.started -= 8
            else:
                wire.closed = True
            notice = await ws.client_receive_json(2)
            assert notice["type"] == "natural_avatar_off" and notice["retry"] is (mode in ("renew", "duration"))
            if mode in ("renew", "duration"):
                replacement = LiveAvatarSessionState(ctx.session_id, "new", "fake2", "test",
                                                     ws_conn=SimpleNamespace(send=frames.put, closed=False))
                monkeypatch.setitem(liveavatar_service._sessions, ctx.session_id, replacement)
                live.quota_service.start_liveavatar_usage(profile)
                await ws.client_send_json(dict(type="natural_avatar_resume", session_id="new"))
                assert await ws.client_receive_json(2) == {"type": "natural_avatar_ready", "session_id": "new"}
        pcm = b"abcd" * 2048 if mode != "invalid" else b"short"
        await ws.client_send_json(dict(type="natural_avatar_pcm", pcm=base64.b64encode(pcm).decode()))
        await ws.client_send_json(dict(type="natural_avatar_pcm", end=True))
        if mode in ("hd", "renew", "duration"):
            speech, end = [json.loads(await asyncio.wait_for(frames.get(), 2)) for _ in range(2)]
            assert speech["type"] == "agent.speak" and base64.b64decode(speech["audio"]) == pcm
            assert end == {"type": "agent.speak_end", "event_id": speech["event_id"]}
        elif mode == "invalid":
            notice = await ws.client_receive_json(2)
            assert notice["type"] == "natural_avatar_off" and not notice["retry"]
        side.emit("session.input_transcript.delta", "Ben verdim.")
        assert (await ws.client_receive_json(2))["role"] == "candidate"
        if mode in ("hd", "renew", "duration"):
            assert json.loads(await asyncio.wait_for(frames.get(), 2))["type"] == "agent.interrupt"
        await ws.client_send_json({"type": "end_interview"})
        await asyncio.wait_for(task, 2)
        complete.assert_awaited_once_with(ctx, "ws_end_interview")
        assert len(opened) == 1
        if mode in ("renew", "duration"):
            assert liveavatar_service.stop_session.await_count == 2
        elif hd:
            liveavatar_service.stop_session.assert_awaited_once_with(ctx.session_id)
        else:
            liveavatar_service.stop_session.assert_not_awaited()
        assert frames.empty()
        assert profile["usage_metrics"]["liveavatar_started_at"] is None
        assert profile["usage_metrics"]["tts_chars_used"] == 0
        media_service.stream_tts_with_sync.assert_not_called()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
