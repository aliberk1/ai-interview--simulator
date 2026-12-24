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


async def test_natural_affect_telemetry_ingested_and_acked(monkeypatch):
    ws = MockAsyncWebSocket()
    profile = dict(duration_minutes=10, interview_started_at=time.time(), conversation_mode="natural")
    ctx = SimpleNamespace(
        session_id="affect-natural-test",
        state=dict(candidate_profile=profile, turn_count=2, current_stage="technical_deep_dive"),
        lock=asyncio.Lock(),
        websocket=ws,
    )
    monkeypatch.setattr(session_manager, "send_json_safe", lambda sid, data: ws.send_json(data))
    complete = AsyncMock()
    task = asyncio.create_task(live.run_interview(ctx, ws, complete, lambda _: False, lambda _: False))
    try:
        await ws.client_send_json({
            "type": "affect_telemetry",
            "face_detected": True,
            "dominant_emotion": "stressed_tense",
            "confidence_score": 48,
            "stress_score": 74,
            "engagement_score": 66,
            "eye_contact_pct": 58,
            "smile_score": 10,
            "brow_tension": 64,
            "head_stability": 75,
            "blink_rate_per_min": 28.0,
            "micro_expressions": ["brow_furrow", "lip_press"],
            "timestamp_ms": 1735000000000,
        })
        ack = await ws.client_receive_json(2)
        assert ack["type"] == "affect_telemetry_ack"
        assert ack["session_id"] == "affect-natural-test"
        assert ack["dominant_emotion"] == "stressed_tense"
        assert ack["stress_score"] == 74
        assert ack["confidence_score"] == 48
        assert ack["eye_contact_pct"] == 58
        assert ack["samples_total"] == 1

        stored = ctx.state["candidate_profile"]["affect_telemetry"]
        assert stored["facial_samples_total"] == 1
        assert stored["camera_active_samples"] == 1
        assert stored["latest"]["turn"] == 2
        assert stored["latest"]["stage"] == "technical_deep_dive"
        assert len(stored["stress_spikes"]) == 1

        await ws.client_send_json({"type": "end_interview"})
        await asyncio.wait_for(task, 2)
        complete.assert_awaited_once_with(ctx, "ws_end_interview")
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_natural_stress_cue_presses_without_backing_off(monkeypatch):
    from services.affect_service import build_natural_affect_cue

    ws, side = MockAsyncWebSocket(), Side()
    profile = dict(duration_minutes=10, interview_started_at=time.time(), conversation_mode="natural")
    ctx = SimpleNamespace(
        session_id="affect-cue-test",
        state=dict(
            candidate_profile=profile,
            turn_count=1,
            current_stage="technical_deep_dive",
            last_interviewer_response="Bir serviste aynı isteğin tekrar işlenmesini nasıl önlersiniz?",
        ),
        lock=asyncio.Lock(),
        websocket=ws,
    )
    monkeypatch.setattr(session_manager, "send_json_safe", lambda sid, data: ws.send_json(data))
    monkeypatch.setattr(session_manager, "persist_session_snapshot", AsyncMock())

    @asynccontextmanager
    async def open_fake(*args):
        yield side, "answer"

    monkeypatch.setattr(live, "open_live", open_fake)
    complete = AsyncMock()
    task = asyncio.create_task(live.run_interview(ctx, ws, complete, lambda _: False, lambda _: False))
    try:
        # Sistem talimatında geri adım atmama kuralı bulunmalı
        cfg = live.session_config({"role_title": "Backend", "candidate_profile": profile, "messages": []}, "Python")
        assert "Do NOT" in cfg["instructions"] or "do NOT immediately back off" in cfg["instructions"]
        assert "NOT to back off" in cfg["delegation"]["responses"]["instructions"]

        await ws.client_send_json(dict(type="natural_offer", sdp="fake"))
        assert (await ws.client_receive_json(2))["type"] == "natural_answer"

        # 1) Yüz stres zirvesi -> GPT-Live'a baskı/derinleştirme cue'su ve istemciye natural_affect_cue
        await ws.client_send_json({
            "type": "affect_telemetry",
            "face_detected": True,
            "dominant_emotion": "stressed_tense",
            "confidence_score": 42,
            "stress_score": 74,
            "engagement_score": 60,
            "eye_contact_pct": 44,
            "timestamp_ms": 1735000001000,
        })
        assert (await ws.client_receive_json(2))["type"] == "affect_telemetry_ack"
        cue_msg = await ws.client_receive_json(2)
        assert cue_msg["type"] == "natural_affect_cue"
        assert cue_msg["mode"] == "probe_pressure"
        assert cue_msg["stress_score"] == 74
        assert side.commands[-1]["type"] == "session.thinking.append"
        assert "Do NOT back off" in side.commands[-1]["content"]
        assert len(ctx.state["candidate_profile"]["affect_cues"]) == 1

        # 2) Cooldown içinde gelen ikinci yüz paketi spam cue üretmemeli
        await ws.client_send_json({
            "type": "affect_telemetry",
            "face_detected": True,
            "dominant_emotion": "stressed_tense",
            "confidence_score": 40,
            "stress_score": 76,
            "eye_contact_pct": 42,
            "timestamp_ms": 1735000003000,
        })
        assert (await ws.client_receive_json(2))["type"] == "affect_telemetry_ack"
        assert len(ctx.state["candidate_profile"]["affect_cues"]) == 1

        # 3) Açık stres/bilmiyorum yanıtı -> turn_snapshot içinde yüksek stresle kaydedilmeli
        side.emit("session.input_transcript.delta", "Ben hala çok stresliyim, bunu cevaplayamam şu anda.", "c1")
        assert (await ws.client_receive_json(2))["type"] == "natural_caption"
        await ws.client_send_json({"type": "end_interview"})
        await asyncio.wait_for(task, 2)

        snaps = ctx.state["candidate_profile"]["affect_telemetry"]["turn_snapshots"]
        assert len(snaps) == 1
        assert snaps[0]["explicit_stress_detected"] is True
        assert snaps[0]["stress_score"] >= 70
        assert "tekrar işlenmesini" in snaps[0]["question_preview"]

        # 4) Yüksek özgüven + düşük stres + somut yanıt -> zorluk artırma cue'su
        esc = build_natural_affect_cue(
            user_text="Öncelikle idempotency anahtarı ile Redis kilidi kurarım çünkü aynı isteğin iki kez yazılmasını önler, risk ve maliyet dengesini ölçerek tasarladım.",
            latest_sample={"face_detected": True, "confidence_score": 84, "stress_score": 20, "dominant_emotion": "confident_calm", "eye_contact_pct": 85},
        )
        assert esc is not None and esc["mode"] == "escalate_depth"
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_open_live_retries_transient_attach_status(monkeypatch):
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "test-local-key")
    monkeypatch.setattr(live, "list_session_document_chunks", AsyncMock(return_value=[]))
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())

    async def fake_post(client, url, **kwargs):
        return httpx.Response(
            201,
            json={"session": {"id": "live_retry"}, "transport": {"sdp": "sdp-ok"}},
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    attempts = 0
    side = Side()

    class TransientStatus(Exception):
        def __init__(self, status_code):
            self.response = SimpleNamespace(status_code=status_code)

    @asynccontextmanager
    async def flaky_connect(url, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise TransientStatus(404)
        yield side

    monkeypatch.setattr(live, "connect", flaky_connect)
    ctx = SimpleNamespace(
        session_id="00000000-0000-0000-0000-000000000001",
        org_id=None,
        state={"role_title": "Backend", "candidate_profile": {}, "messages": []},
    )
    async with live.open_live(ctx, "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111", True) as (conn, sdp):
        assert conn is side
        assert sdp == "sdp-ok"
    assert attempts == 2


def test_live_situation_engine_handles_cheating_nonsense_trolling_and_multiface():
    from services.affect_service import evaluate_live_situation, evaluate_vision_observation

    # 1) Açık kopya / başkasının yanıtlaması itirafı -> ŞANS VERMEDEN 1. seferde sonlandırma!
    _, dec_cheat = evaluate_live_situation(
        user_text="Arkadaşım benim yerime konuşuyor, şu an kopya çektim ben.",
        situation_state={},
    )
    assert dec_cheat is not None and dec_cheat["mode"] == "integrity_terminate" and dec_cheat["terminate"] is True
    assert dec_cheat["terminate_reason"] == "integrity_violation"
    assert "ZERO TOLERANCE" in dec_cheat["cue_text"]

    # 1b) Belirsiz "iki kişiyiz" -> 1. seferde sert uyarı, 2. seferde sonlandırma
    sit, dec1 = evaluate_live_situation(user_text="İki kişiyiz mülakatta.", situation_state={})
    assert dec1 is not None and dec1["mode"] == "integrity_warning" and dec1["terminate"] is False
    sit, dec2 = evaluate_live_situation(user_text="İki kişiyiz devam edeceğiz.", situation_state=sit)
    assert dec2 is not None and dec2["mode"] == "integrity_terminate" and dec2["terminate"] is True

    # 1c) OpenAI Vision gözlemcisi: saç çekme/gerginlik -> probe_pressure; telefon -> 1. uyarı, 2. sonlandırma
    v_state, v_stress = evaluate_vision_observation(
        {"visible": True, "people_count": 1, "phone_or_external_screen": False, "reading_notes_or_cheating": False,
         "body_language_state": "distressed", "visual_stress_score": 76, "visual_observation_tr": "Aday saçlarını çekip ellerini başına götürüyor."},
        situation_state={},
        question_preview="Redis kilitleme nasıl çalışır?",
    )
    assert v_stress is not None and v_stress["mode"] == "probe_pressure" and v_stress["terminate"] is False
    v_state, v_phone1 = evaluate_vision_observation(
        {"visible": True, "people_count": 1, "phone_or_external_screen": True, "reading_notes_or_cheating": False,
         "body_language_state": "distracted", "visual_stress_score": 52, "visual_observation_tr": "Aday elinde telefon ekranına bakıyor."},
        situation_state=v_state,
    )
    assert v_phone1 is not None and v_phone1["mode"] == "integrity_warning" and v_phone1["terminate"] is False
    v_state, v_phone2 = evaluate_vision_observation(
        {"visible": True, "people_count": 1, "phone_or_external_screen": True, "reading_notes_or_cheating": True,
         "body_language_state": "distracted", "visual_stress_score": 60, "visual_observation_tr": "Aday telefondan okumaya devam ediyor."},
        situation_state=v_state,
    )
    assert v_phone2 is not None and v_phone2["mode"] == "integrity_terminate" and v_phone2["terminate"] is True

    # 2) Kamerada 2 ardışık çoklu yüz -> kural ihlali uyarısı
    cam_state = {}
    multi_sample = {"face_detected": True, "face_count": 2, "multiple_faces": True, "stress_score": 40, "confidence_score": 60}
    cam_state, d_first = evaluate_live_situation(user_text=None, latest_sample=multi_sample, situation_state=cam_state)
    assert d_first is None  # tek karelik parazit engeli
    cam_state, d_second = evaluate_live_situation(user_text=None, latest_sample=multi_sample, situation_state=cam_state)
    assert d_second is not None and d_second["mode"] == "integrity_warning"

    # 3) Teknik saçmalama / ChatGPT'ye sığınma -> doğrudan yüzleştirme (reality_check)
    _, rc = evaluate_live_situation(
        user_text="404 alınca internet bağlantıma bakardım, sonra ChatGPT'ye sordum.",
        situation_state={},
    )
    assert rc is not None and rc["mode"] == "reality_check" and rc["terminate"] is False

    # 4) Lakayıtlık / sabotaj eskalasyonu -> önce sert reset, sonra erken sonlandırma
    troll_state = {}
    troll_state, t1 = evaluate_live_situation(user_text="Yoktu ya", situation_state=troll_state)
    assert t1 is not None and t1["mode"] == "authority_reset" and t1["terminate"] is False
    troll_state, t2 = evaluate_live_situation(user_text="Mülakat seyirden çıktı ya", situation_state=troll_state)
    assert t2 is not None and t2["mode"] == "authority_reset" and t2["terminate"] is False
    troll_state, t3 = evaluate_live_situation(user_text="Boşver ne diyeyim saçma sapan", situation_state=troll_state)
    assert t3 is not None and t3["mode"] == "disengaged_terminate" and t3["terminate"] is True

    # 5) Spam engeli: düşük baz + hafif stres (58) yüz-only cue tetiklemez; gerçek sıçrama (76) tetikler
    base_store = {"samples": [{"face_detected": True, "stress_score": 48} for _ in range(6)]}
    _, mild = evaluate_live_situation(
        user_text=None,
        affect_store=base_store,
        latest_sample={"face_detected": True, "stress_score": 58, "confidence_score": 55, "dominant_emotion": "stressed_tense"},
        situation_state={},
    )
    assert mild is None
    _, spike = evaluate_live_situation(
        user_text=None,
        affect_store=base_store,
        latest_sample={"face_detected": True, "stress_score": 76, "confidence_score": 40, "dominant_emotion": "stressed_tense"},
        situation_state={},
    )
    assert spike is not None and spike["mode"] == "probe_pressure"

    # 6) Aynı konuda 2 baskı turundan sonra 3. turda sonsuz döngü yerine pivot_with_note
    p_state = {}
    for expected in ("probe_pressure", "probe_pressure", "pivot_with_note"):
        p_state, p_dec = evaluate_live_situation(
            user_text="Bunu şu an hatırlamıyorum, emin değilim ve biraz zorlandım açıkçası.",
            question_preview="Redis kilitleme nasıl çalışır?",
            situation_state=p_state,
        )
        assert p_dec is not None and p_dec["mode"] == expected


async def test_natural_report_includes_affect_topic_stress_and_integrity(monkeypatch):
    from services.affect_service import ingest_facial_telemetry, record_turn_affect_snapshot

    profile = {
        "conversation_mode": "natural",
        "interview_preset": "backend_senior",
        "interviewer_persona_name": "Teknik lider",
        "completion_trigger": "integrity_violation",
        "integrity_events": [{"turn": 2, "reason_tr": "Kopya/ikinci kişi tespit edildi"}],
    }
    store = ingest_facial_telemetry(
        None,
        {
            "face_detected": True,
            "face_count": 2,
            "multiple_faces": True,
            "dominant_emotion": "stressed_tense",
            "confidence_score": 40,
            "stress_score": 78,
            "engagement_score": 55,
            "eye_contact_pct": 42,
            "timestamp_ms": 1735000001000,
        },
        current_turn=1,
        current_stage="technical_deep_dive",
    )
    store = ingest_facial_telemetry(
        store,
        {
            "face_detected": True,
            "face_count": 2,
            "multiple_faces": True,
            "dominant_emotion": "stressed_tense",
            "confidence_score": 42,
            "stress_score": 74,
            "engagement_score": 58,
            "eye_contact_pct": 46,
            "timestamp_ms": 1735000003000,
        },
        current_turn=2,
        current_stage="technical_deep_dive",
    )
    store, _ = record_turn_affect_snapshot(
        store,
        user_text="İki kayıt eksikti, SQL ile saydım.",
        turn_count=1,
        stage="technical_deep_dive",
        question_preview="Hangi hatayı buldunuz?",
        response_latency_sec=5.2,
    )
    store, _ = record_turn_affect_snapshot(
        store,
        user_text="Önce yedekten geri yükledim.",
        turn_count=2,
        stage="technical_deep_dive",
        question_preview="Nasıl düzelttiniz?",
        response_latency_sec=2.1,
    )
    profile["affect_telemetry"] = store
    remember(profile, 1, "İki kayıt eksikti, SQL ile saydım.", "Hangi hatayı buldunuz?")
    remember(profile, 2, "Önce yedekten geri yükledim.", "Nasıl düzelttiniz?")

    model_payload = {
        "executive_summary": "Aday veri tutarsızlığını tespit etti ancak kural ihlali nedeniyle süreç sonlandırıldı.",
        "dimensions": {
            "technical_depth": {"turn": 1, "score": 80, "quote": "SQL ile saydım", "rationale": "Doğrudan SQL doğrulaması yaptı."},
            "analytical_problem_solving": {"turn": 2, "score": 60, "quote": "yedekten geri yükledim", "rationale": "Önce kurtarma adımı seçti."},
        },
        "green_flags": ["Doğrudan veri kontrolü yaptı."],
        "red_flags": ["Kural ihlali gözlendi."],
        "topic_stress_map": [
            {"topic": "Veri Tutarsızlığı & SQL", "turns": [1], "stress_level": "Yüksek", "observation": "İlk soruda stres zirvesi yaşandı."}
        ],
        "question_audit": [
            {"turn": 1, "topic": "SQL Doğrulama", "score": 78, "verdict": "Güçlü", "strength": "Somut ölçüm", "gap": "Kök neden eksik", "follow_up": "Kök nedeni nasıl izlediniz?"},
            {"turn": 2, "topic": "Kurtarma", "score": 60, "verdict": "Yeterli", "strength": "Yedek planı", "gap": "Veri kaybı ölçülmedi", "follow_up": ""},
        ],
        "next_round_focus": ["Kural ihlali nedeniyle ilerletilmemeli."],
    }
    monkeypatch.setattr(live, "astra_report", AsyncMock(return_value=json.dumps(model_payload)))
    report = await generate_interview_evaluation(
        dict(session_id="rep-test", candidate_name="Aday", role_title="Backend", candidate_profile=profile, turn_count=2, current_stage="completed")
    )
    assert report["affect_summary"] is not None
    assert report["affect_summary"]["peak_stress_score"] >= 74
    assert report["dimensions"]["emotional_composure"]["score"] is not None
    assert len(report["topic_stress_map"]) == 1
    assert len(report["integrity_incidents"]) >= 2
    assert "Kural İhlali" in report["hiring_recommendation"]
    assert report["decision_stamp"]["code"] == "reject_integrity"
    # Kesin kural ihlalinde (integrity_violation) genel skor en fazla 15 ile sınırlandırılmalı
    assert report["overall_score"] is not None and report["overall_score"] <= 15
    assert report["question_audit"][0]["stress_score"] is not None
    html = build_printable_html_report(report, {})
    assert "Konu Bazlı Stres Haritası" in html
    assert "Oturum Bütünlüğü" in html
    assert "Bu Karar Neden Verildi?" in html

    # Tekil bütünlük uyarısında (erken sonlandırma yoksa) -18 ceza & 32 tavan uygulanmalı
    profile["completion_trigger"] = "interview_finished"
    report_warn = await generate_interview_evaluation(
        dict(session_id="rep-warn", candidate_name="Aday", role_title="Backend", candidate_profile=profile, turn_count=2, current_stage="completed")
    )
    assert report_warn["overall_score"] is not None and report_warn["overall_score"] <= 32
    assert "Kural İhlali" in report_warn["hiring_recommendation"]

    # Zayıf teknik puan (<45) yüksek stres kontrolü ile yukarı şişirilmemeli
    profile_clean = {
        "conversation_mode": "natural",
        "interview_preset": "backend_senior",
        "interviewer_persona_name": "Teknik lider",
    }
    remember(profile_clean, 1, "Sadece kategori seçtik.", "Algoritma neydi?")
    remember(profile_clean, 2, "Ekibi koordine ettim.", "Teknik kararınız neydi?")
    weak_payload = {
        "executive_summary": "Teknik derinlik yetersiz.",
        "decision_rationale": ["Kişisel mühendislik katkısı kanıtlanamadı."],
        "dimensions": {
            "technical_depth": {"turn": 1, "score": 28, "quote": "kategori seçtik", "rationale": "Yüzeysel."},
            "analytical_problem_solving": {"turn": 2, "score": 32, "quote": "Ekibi koordine", "rationale": "Teknik yok."},
            "emotional_composure": {"turn": 1, "score": 88, "quote": "kategori seçtik", "rationale": "Sakin."},
        },
        "question_audit": [],
    }
    monkeypatch.setattr(live, "astra_report", AsyncMock(return_value=json.dumps(weak_payload)))
    report_weak = await generate_interview_evaluation(
        dict(session_id="rep-weak", candidate_name="Aday", role_title="Backend", candidate_profile=profile_clean, turn_count=2, current_stage="completed")
    )
    assert report_weak["overall_score"] == 30  # 88'lik sakinlik 30'luk teknik puanı yukarı çekemedi!
    assert report_weak["decision_stamp"]["code"] == "reject"
