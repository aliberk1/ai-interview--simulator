"""Local Live WebRTC signalling and sideband fixtures. No real media or paid calls."""
import asyncio
import json
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import httpx
import pytest

from config import settings
from db.session import close_db
from main import app
from routers.ws_interview import interview_websocket_endpoint
from services import natural_interview as live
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
        assert not requests
        ws = MockAsyncWebSocket()
        ws.query_params = {"playback": "sentence"}
        task = asyncio.create_task(interview_websocket_endpoint(ws, sid))
        try:
            assert (await ws.client_receive_json())["type"] == "natural_auth_required"
            await ws.client_send_json({"type": "natural_auth", "token": token})
            hello = await ws.client_receive_json()
            assert hello["conversation_mode"] == "natural"
            await ws.client_send_json({"type": "candidate_input", "text": "fake"})
            await ws.client_send_json({"type": "natural_offer", "sdp": "v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111"})
            assert await ws.client_receive_json() == {"type": "natural_answer", "sdp": "test-answer"}
            session = requests[0]["session"]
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
