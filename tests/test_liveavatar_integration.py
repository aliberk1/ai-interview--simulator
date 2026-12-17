import asyncio
import base64
import json
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import Settings, settings
from db.session import close_db, init_db
from routers.interview import interview_websocket_endpoint
from services.liveavatar_service import LiveAvatarService, liveavatar_service
from services.media_service import TTSStreamChunk, media_service
from tests.test_interrupt_flow import MockAsyncWebSocket


class FakeLiveAvatarWS:
    """LiveAvatar LITE WebSocket sunucusunu taklit eden sahte WS istemcisi."""

    def __init__(self, server_events: List[Dict[str, Any]]) -> None:
        self.sent_frames: List[Dict[str, Any]] = []
        self._incoming: asyncio.Queue[Any] = asyncio.Queue()
        for ev in server_events:
            self._incoming.put_nowait(json.dumps(ev))
        self.closed = False

    async def send(self, data: str) -> None:
        self.sent_frames.append(json.loads(data))

    async def close(self) -> None:
        self.closed = True
        await self._incoming.put(None)

    def __aiter__(self):
        return self

    async def __anext__(self) -> str:
        item = await self._incoming.get()
        if item is None or self.closed:
            raise StopAsyncIteration
        return item


class FakeHTTPResponse:
    def __init__(self, status_code: int, body: Dict[str, Any]) -> None:
        self.status_code = status_code
        self._body = body
        self.text = json.dumps(body)

    def json(self) -> Dict[str, Any]:
        return self._body

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            req = httpx.Request("POST", "https://api.liveavatar.com/v1/test")
            resp = httpx.Response(self.status_code, request=req, text=self.text)
            raise httpx.HTTPStatusError("mock error", request=req, response=resp)


class FakeLiveAvatarHTTPClient:
    def __init__(self) -> None:
        self.calls: List[str] = []
        self.is_closed = False

    async def get(self, url: str, headers: Dict[str, str] = None, params: Dict[str, Any] = None):
        self.calls.append(f"GET {url}")
        return FakeHTTPResponse(
            200,
            {
                "code": 1000,
                "data": {
                    "results": [
                        {
                            "id": "av_interviewer_pro_01",
                            "name": "Wayne (Tech Lead)",
                            "preview_url": "https://cdn.example.com/wayne.png",
                            "gender": "male",
                        }
                    ]
                },
            },
        )

    async def post(self, url: str, headers: Dict[str, str] = None, json: Dict[str, Any] = None):
        self.calls.append(f"POST {url}")
        if url.endswith("/sessions/token"):
            assert headers and headers.get("X-API-KEY") == "la_test_real_key_123"
            assert json and json.get("mode") == "LITE"
            assert json.get("avatar_id") == "av_interviewer_pro_01"
            return FakeHTTPResponse(
                200,
                {
                    "code": 1000,
                    "data": {
                        "session_id": "la-sess-999",
                        "session_token": "la_tok_abc123",
                    },
                },
            )
        if url.endswith("/sessions/start"):
            assert headers and headers.get("Authorization") == "Bearer la_tok_abc123"
            return FakeHTTPResponse(
                200,
                {
                    "code": 1000,
                    "data": {
                        "session_id": "la-sess-999",
                        "livekit_url": "wss://livekit.liveavatar.test",
                        "livekit_client_token": "lk_client_jwt_xyz",
                        "ws_url": "wss://ws.liveavatar.test/stream",
                    },
                },
            )
        if url.endswith("/sessions/stop"):
            assert headers and headers.get("Authorization") == "Bearer la_tok_abc123"
            return FakeHTTPResponse(200, {"code": 1000, "message": "stopped"})
        return FakeHTTPResponse(404, {"detail": "not found"})

    async def aclose(self) -> None:
        self.is_closed = True


async def run_liveavatar_tests() -> None:
    # 1. Config key önceliği ve placeholder reddi
    s_empty = Settings(
        _env_file=None,
        LIVEAVATAR_API_KEY="your-liveavatar-api-key-here",
        HEYGEN_API_KEY="",
    )
    assert not s_empty.has_liveavatar_key

    s_la = Settings(
        _env_file=None,
        LIVEAVATAR_API_KEY="la_live_abc",
        HEYGEN_API_KEY="hg_legacy_xyz",
    )
    assert s_la.has_liveavatar_key
    assert s_la.effective_liveavatar_key == "la_live_abc"

    s_fallback = Settings(
        _env_file=None,
        LIVEAVATAR_API_KEY="",
        HEYGEN_API_KEY="hg_legacy_xyz",
    )
    assert s_fallback.has_liveavatar_key
    assert s_fallback.effective_liveavatar_key == "hg_legacy_xyz"

    # 2. Tam LiveAvatar LITE yaşam döngüsü (list -> token -> start -> PCM speak -> interrupt -> stop)
    orig_la_key = settings.LIVEAVATAR_API_KEY
    orig_hg_key = settings.HEYGEN_API_KEY
    orig_la_av = settings.LIVEAVATAR_AVATAR_ID

    import services.liveavatar_service as la_mod
    orig_ws_connect = la_mod.websockets.connect

    received_events: List[Dict[str, Any]] = []

    async def _on_event(sid: str, ev: Dict[str, Any]) -> None:
        received_events.append({"sid": sid, **ev})

    try:
        settings.LIVEAVATAR_API_KEY = ""
        settings.HEYGEN_API_KEY = ""
        svc = LiveAvatarService()
        mock_list = await svc.list_avatars()
        assert mock_list["is_mock"] is True
        mock_start = await svc.start_session("sess-mock-1")
        assert mock_start["is_mock"] is True

        # Gerçek anahtar + mock HTTP/WS ile LITE testi
        settings.LIVEAVATAR_API_KEY = "la_test_real_key_123"
        settings.LIVEAVATAR_AVATAR_ID = ""
        fake_http = FakeLiveAvatarHTTPClient()
        fake_ws = FakeLiveAvatarWS(
            server_events=[
                {"type": "agent.speak_started", "source_event_id": "turn-1"},
                {"type": "agent.speak_ended", "source_event_id": "turn-1"},
            ]
        )

        async def _fake_connect(url: str, **kwargs):
            assert url == "wss://ws.liveavatar.test/stream"
            return fake_ws

        la_mod.websockets.connect = _fake_connect
        svc._client = fake_http  # type: ignore[assignment]

        interview_sid = str(uuid.uuid4())
        started = await svc.start_session(
            interview_session_id=interview_sid,
            event_callback=_on_event,
        )
        assert started["status"] == "started"
        assert started["is_mock"] is False
        assert started["avatar_id"] == "av_interviewer_pro_01"
        assert started["livekit_url"] == "wss://livekit.liveavatar.test"
        assert started["livekit_client_token"] == "lk_client_jwt_xyz"
        assert svc.has_active_session(interview_sid) is True

        # 50,000 bayt PCM -> 3 kareye (24k + 24k + 2k) bölünerek agent.speak gönderilmeli
        pcm_payload = b"\x01\x02" * 25000
        ok_send = await svc.send_audio_chunk(interview_sid, pcm_payload, event_id="turn-1")
        assert ok_send is True
        speak_frames = [f for f in fake_ws.sent_frames if f.get("type") == "agent.speak"]
        assert len(speak_frames) == 3, f"Beklenen 3 kare, gelen: {len(speak_frames)}"
        assert sum(len(base64.b64decode(f["audio"])) for f in speak_frames) == len(pcm_payload)

        ok_end = await svc.end_speak(interview_sid, event_id="turn-1")
        assert ok_end is True
        assert any(f.get("type") == "agent.speak_end" for f in fake_ws.sent_frames)

        int_res = await svc.interrupt_avatar(interview_sid)
        assert int_res["status"] == "interrupted"
        assert any(f.get("type") == "agent.interrupt" for f in fake_ws.sent_frames)

        # Arka plan WS okuyucu olaylarını bekle
        await asyncio.sleep(0.05)
        ev_types = [e.get("type") for e in received_events]
        assert "agent.speak_started" in ev_types
        assert "agent.speak_ended" in ev_types

        stopped = await svc.stop_session(interview_sid)
        assert stopped["status"] == "stopped"
        assert stopped["api_stopped"] is True
        assert fake_ws.closed is True
        assert not svc.has_active_session(interview_sid)
        assert any(c.endswith("/sessions/stop") for c in fake_http.calls)

        # 2b. Eşzamanlı oturum limiti & kredi sızıntısı koruması:
        # Yeni bir oturum (sid_b) başlatıldığında açık olan eski oturum (sid_a) otomatik kapatılmalı
        sid_a = str(uuid.uuid4())
        sid_b = str(uuid.uuid4())
        ws_a = FakeLiveAvatarWS(server_events=[])
        ws_b = FakeLiveAvatarWS(server_events=[])
        ws_iter = iter([ws_a, ws_b])

        async def _fake_connect_seq(url: str, **kwargs):
            return next(ws_iter)

        la_mod.websockets.connect = _fake_connect_seq
        stop_calls_before = sum(1 for c in fake_http.calls if c.endswith("/sessions/stop"))
        await svc.start_session(interview_session_id=sid_a)
        assert svc.has_active_session(sid_a) is True
        await svc.start_session(interview_session_id=sid_b)
        assert not svc.has_active_session(sid_a), "Yeni oturum açıldığında önceki LiveAvatar oturumu kapatılmalı"
        assert ws_a.closed is True
        assert svc.has_active_session(sid_b) is True
        stop_calls_after = sum(1 for c in fake_http.calls if c.endswith("/sessions/stop"))
        assert stop_calls_after == stop_calls_before + 1
        await svc.stop_session(sid_b)
        assert not svc.has_active_session(sid_b)

        # 2c. Kredi yetersiz (HTTP 403 / code 4033) -> otomatik ücretsiz Sandbox HD (Wayne) fallback testi
        class CreditExhaustedThenSandboxClient(FakeLiveAvatarHTTPClient):
            async def post(self, url: str, headers: Dict[str, str] = None, json: Dict[str, Any] = None):
                self.calls.append(f"POST {url}")
                if url.endswith("/sessions/token"):
                    is_sb = bool((json or {}).get("is_sandbox"))
                    tok = "la_tok_sandbox" if is_sb else "la_tok_prod"
                    return FakeHTTPResponse(
                        200,
                        {"code": 1000, "data": {"session_id": "la-sb-1", "session_token": tok}},
                    )
                if url.endswith("/sessions/start"):
                    if headers and headers.get("Authorization") == "Bearer la_tok_prod":
                        return FakeHTTPResponse(
                            403,
                            {"code": 4033, "data": None, "message": "Insufficient credits for session"},
                        )
                    return FakeHTTPResponse(
                        201,
                        {
                            "code": 1000,
                            "data": {
                                "session_id": "la-sb-1",
                                "livekit_url": "wss://livekit.sandbox.test",
                                "livekit_client_token": "lk_sb_jwt",
                                "ws_url": "wss://ws.liveavatar.test/stream",
                            },
                        },
                    )
                if url.endswith("/sessions/stop"):
                    return FakeHTTPResponse(200, {"code": 1000, "message": "stopped"})
                return FakeHTTPResponse(404, {"detail": "not found"})

        sb_ws = FakeLiveAvatarWS(server_events=[])

        async def _fake_connect_sb(url: str, **kwargs):
            return sb_ws

        la_mod.websockets.connect = _fake_connect_sb
        svc._client = CreditExhaustedThenSandboxClient()  # type: ignore[assignment]
        sid_sb = str(uuid.uuid4())
        sb_res = await svc.start_session(interview_session_id=sid_sb, is_sandbox=False)
        assert sb_res["status"] == "started", f"Sandbox fallback başarısız: {sb_res}"
        assert sb_res["is_mock"] is False
        assert sb_res["is_sandbox"] is True
        assert sb_res["sandbox_fallback"] is True
        assert sb_res["avatar_id"] == la_mod.SANDBOX_FALLBACK_AVATAR_ID
        assert sb_res["livekit_url"] == "wss://livekit.sandbox.test"
        await svc.stop_session(sid_sb)
        svc._client = fake_http  # type: ignore[assignment]

        # 3. ElevenLabs pcm_24000 -> HTTP 403 durumunda otomatik mp3_44100_128 fallback testi
        orig_el_key = settings.ELEVENLABS_API_KEY
        orig_tts_prov = settings.TTS_PROVIDER
        orig_stream_fn = media_service._stream_elevenlabs_with_timestamps
        attempted_formats: List[str] = []

        async def _fake_elevenlabs_ts(text, resolved_voice_id, cancel_event=None, output_format="mp3_44100_128", language=None):
            assert language == "en"
            attempted_formats.append(output_format)
            if output_format == "pcm_24000":
                req = httpx.Request("POST", "https://api.elevenlabs.io/v1/tts")
                resp = httpx.Response(403, request=req, text="PCM requires paid tier")
                raise httpx.HTTPStatusError("403 forbidden", request=req, response=resp)
            yield TTSStreamChunk(
                audio_bytes=b"FAKE_MP3_BYTES",
                mime_type="audio/mpeg",
                chunk_index=0,
                is_mock=False,
                sync_source="elevenlabs_alignment",
                word_timings=[{"index": 0, "word": "Merhaba", "start_ms": 0, "end_ms": 420}],
                spoken_progress="Merhaba",
            )

        try:
            settings.ELEVENLABS_API_KEY = "el_test_key_valid"
            settings.TTS_PROVIDER = "elevenlabs"
            media_service._stream_elevenlabs_with_timestamps = _fake_elevenlabs_ts  # type: ignore[method-assign]

            chunks = []
            async for ch in media_service.stream_tts_with_sync(
                text="Hello", output_format="pcm_24000", language="en"
            ):
                chunks.append(ch)
            assert attempted_formats == ["pcm_24000", "mp3_44100_128"]
            assert len(chunks) == 1 and chunks[0].mime_type == "audio/mpeg"
        finally:
            settings.ELEVENLABS_API_KEY = orig_el_key
            settings.TTS_PROVIDER = orig_tts_prov
            media_service._stream_elevenlabs_with_timestamps = orig_stream_fn  # type: ignore[method-assign]

        # 4. WebSocket üzerinden liveavatar_pcm_push + liveavatar_interrupt + kapanışta otomatik stop testi
        await init_db()
        ws_sid = str(uuid.uuid4())
        fake_http_ws = FakeLiveAvatarHTTPClient()
        fake_ws_2 = FakeLiveAvatarWS(server_events=[])

        async def _fake_connect_2(url: str, **kwargs):
            return fake_ws_2

        la_mod.websockets.connect = _fake_connect_2
        liveavatar_service._client = fake_http_ws  # type: ignore[assignment]
        await liveavatar_service.start_session(interview_session_id=ws_sid)
        assert liveavatar_service.has_active_session(ws_sid) is True

        mock_ws = MockAsyncWebSocket()
        ws_task = asyncio.create_task(
            interview_websocket_endpoint(websocket=mock_ws, session_id=ws_sid)
        )
        try:
            connected = await mock_ws.client_receive_json(timeout=5.0)
            assert connected["type"] == "session_connected"

            pcm_b64 = base64.b64encode(b"\x10\x20" * 1000).decode("ascii")
            await mock_ws.client_send_json(
                {
                    "type": "liveavatar_pcm_push",
                    "turn_id": "turn-7",
                    "audio_base64": pcm_b64,
                    "is_final": True,
                }
            )
            pcm_ack = await mock_ws.client_receive_json(timeout=5.0)
            assert pcm_ack["type"] == "liveavatar_pcm_ack"
            assert pcm_ack["bytes_forwarded"] == 2000
            assert pcm_ack["is_final"] is True

            await mock_ws.client_send_json({"type": "liveavatar_interrupt"})
            int_ack = await mock_ws.client_receive_json(timeout=5.0)
            assert int_ack["type"] == "liveavatar_interrupt_ack"
            assert int_ack["status"] == "interrupted"
        finally:
            await mock_ws.client_close()
            try:
                await asyncio.wait_for(ws_task, timeout=5.0)
            except Exception:
                ws_task.cancel()

        # WebSocket kapandığında LiveAvatar oturumu kredi koruması için otomatik durdurulmuş olmalı!
        assert not liveavatar_service.has_active_session(ws_sid)
        assert any(c.endswith("/sessions/stop") for c in fake_http_ws.calls)

    finally:
        la_mod.websockets.connect = orig_ws_connect
        settings.LIVEAVATAR_API_KEY = orig_la_key
        settings.HEYGEN_API_KEY = orig_hg_key
        settings.LIVEAVATAR_AVATAR_ID = orig_la_av
        liveavatar_service._client = None
        await media_service.close()
        await close_db()


def test_liveavatar_integration() -> None:
    asyncio.run(run_liveavatar_tests())


if __name__ == "__main__":
    print("=" * 84)
    print("HEYGEN LIVEAVATAR (LITE MODE + LIVEKIT + PCM 24KHZ) ENTEGRASYON TESTLERİ")
    print("=" * 84)
    test_liveavatar_integration()
    print("  [PASS] Config önceliği + LITE token/start/PCM speak/interrupt/stop + 403 MP3 fallback + WS disconnect kredi koruması")
    print("=" * 84)
    print("[SONUÇ: LIVEAVATAR ENTEGRASYON TESTLERİ BAŞARILI]")
    print("=" * 84)
