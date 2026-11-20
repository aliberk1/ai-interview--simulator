import asyncio
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import AsyncMock, patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import Settings, settings
from db import rag
from db.session import close_db, init_db
from routers.interview import (
    VoiceConfigRequest,
    interview_websocket_endpoint,
    list_tts_voices,
    update_session_voice_config,
)
from services.liveavatar_service import LiveAvatarService
from services.media_service import (
    TTSStreamChunk,
    infer_avatar_gender,
    media_service,
    resolve_voice_id_for_avatar,
)
from services.session_manager import session_manager
from tests.test_interrupt_flow import MockAsyncWebSocket


async def run_voice_and_latency_tests() -> None:
    # -------------------------------------------------------------------------
    # 1. Otomatik Avatar ↔ Cinsiyet ↔ Ses Eşleştirme Testleri
    # -------------------------------------------------------------------------
    female_avatars = [
        "Ann Doctor Standing",
        "Judy Teacher Standing",
        "June HR",
        "Elenora IT Sitting",
        "Katya Black Suit",
    ]
    for name in female_avatars:
        assert infer_avatar_gender(name=name) == "female", f"Kadın bekleniyordu: {name}"
        resolved = resolve_voice_id_for_avatar(avatar_name=name, voice_mode="auto")
        assert resolved["voice_id"] == "EXAVITQu4vr4xnSDxMaL", f"Sarah bekleniyordu: {resolved}"
        assert resolved["voice_name"] == "Sarah"
        assert resolved["voice_mode"] == "auto"

    male_avatars = [
        "Bryan Tech Sitting",
        "Dexter Doctor Standing",
        "Shawn Therapist",
        "Silas Customer Support",
        "Wayne Tech Lead",
    ]
    for name in male_avatars:
        assert infer_avatar_gender(name=name) == "male", f"Erkek bekleniyordu: {name}"
        resolved = resolve_voice_id_for_avatar(avatar_name=name, voice_mode="auto")
        assert resolved["voice_id"] == "JBFqnCBsd6RMkjVDRZzb", f"George bekleniyordu: {resolved}"
        assert resolved["voice_name"] == "George"
        assert resolved["voice_mode"] == "auto"

    # Manuel preset ve özel Voice ID geçersiz kılma (override) testi
    manual_jessica = resolve_voice_id_for_avatar(
        avatar_name="Bryan Tech Sitting",
        voice_mode="manual",
        explicit_voice_id="cgSgspJ2msm6clMCkdW9",
    )
    assert manual_jessica["voice_id"] == "cgSgspJ2msm6clMCkdW9"
    assert manual_jessica["voice_name"] == "Jessica"
    assert manual_jessica["voice_mode"] == "manual"

    custom_voice = resolve_voice_id_for_avatar(
        avatar_name="Ann Doctor Standing",
        voice_mode="manual",
        explicit_voice_id="myCustomTrVoiceId999",
    )
    assert custom_voice["voice_id"] == "myCustomTrVoiceId999"
    assert custom_voice["voice_mode"] == "manual"

    # Voice catalog REST handler
    catalog = await list_tts_voices()
    assert len(catalog["voices"]) == 6
    assert catalog["default_female_voice_id"] == "EXAVITQu4vr4xnSDxMaL"
    assert catalog["default_male_voice_id"] == "JBFqnCBsd6RMkjVDRZzb"

    # -------------------------------------------------------------------------
    # 2. Latency Fix #1: Legacy api.heygen.com gereksiz 404 çağrısı OLMAMALI
    # -------------------------------------------------------------------------
    s_liveavatar_only = Settings(
        _env_file=None,
        LIVEAVATAR_API_KEY="la_live_only_key",
        HEYGEN_API_KEY="",
    )
    assert s_liveavatar_only.has_liveavatar_key is True
    assert s_liveavatar_only.has_heygen_key is False, (
        "LIVEAVATAR_API_KEY tek başına has_heygen_key=True yapmamalı!"
    )

    s_legacy_only = Settings(
        _env_file=None,
        LIVEAVATAR_API_KEY="",
        HEYGEN_API_KEY="hg_legacy_key_123",
    )
    assert s_legacy_only.has_heygen_key is True

    # LiveAvatar anahtarı varken ama HEYGEN_API_KEY boşken HTTP post çağrılmamalı
    orig_la_key = settings.LIVEAVATAR_API_KEY
    orig_hg_key = settings.HEYGEN_API_KEY
    try:
        settings.LIVEAVATAR_API_KEY = "la_live_only_key"
        settings.HEYGEN_API_KEY = ""
        with patch.object(media_service, "get_client", new=AsyncMock()) as mock_get_client:
            res_task = await media_service.trigger_heygen_avatar_task("sess-123", "Merhaba")
            res_int = await media_service.interrupt_heygen_avatar("sess-123")
            assert res_task["is_mock"] is True
            assert res_int["is_mock"] is True
            assert mock_get_client.await_count == 0, "Legacy api.heygen.com'a gereksiz istek gitti!"
    finally:
        settings.LIVEAVATAR_API_KEY = orig_la_key
        settings.HEYGEN_API_KEY = orig_hg_key

    # -------------------------------------------------------------------------
    # 3. Latency Fix #2: Gemini Embedding Modeli gemini-embedding-001 + outputDimensionality
    # -------------------------------------------------------------------------
    s_default = Settings(_env_file=None)
    assert s_default.GEMINI_EMBEDDING_MODEL == "gemini-embedding-001"

    captured_urls: List[str] = []
    captured_payloads: List[Dict[str, Any]] = []

    class _FakeResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> Dict[str, Any]:
            return {"embeddings": [{"values": [0.1] * 1536}]}

    class _FakeAsyncClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url: str, headers=None, json=None):
            captured_urls.append(url)
            captured_payloads.append(json)
            return _FakeResp()

    orig_gem_key = settings.GEMINI_API_KEY
    orig_gem_emb = settings.GEMINI_EMBEDDING_MODEL
    try:
        settings.GEMINI_API_KEY = "test_gemini_key_valid"
        # Eski text-embedding-004 kalsa bile otomatik gemini-embedding-001'e yükseltilmeli
        settings.GEMINI_EMBEDDING_MODEL = "text-embedding-004"
        with patch.object(rag.httpx, "AsyncClient", return_value=_FakeAsyncClient()):
            vecs = await rag._generate_gemini_embeddings_batch(["FastAPI async RAG"], dim=1536)
            assert vecs is not None and len(vecs) == 1 and len(vecs[0]) == 1536
            assert "models/gemini-embedding-001:batchEmbedContents" in captured_urls[0]
            assert captured_payloads[0]["requests"][0]["outputDimensionality"] == 1536
    finally:
        settings.GEMINI_API_KEY = orig_gem_key
        settings.GEMINI_EMBEDDING_MODEL = orig_gem_emb

    # -------------------------------------------------------------------------
    # 4. Uçtan Uca WebSocket set_voice_config + TTS voice_id İletimi + REST /voice
    # -------------------------------------------------------------------------
    await init_db()
    ws_sid = str(uuid.uuid4())
    captured_tts_voice_ids: List[str] = []

    orig_stream_tts = media_service.stream_tts_with_sync

    async def _capturing_stream_tts(
        text: str,
        voice_id=None,
        cancel_event=None,
        output_format="mp3_44100_128",
    ):
        captured_tts_voice_ids.append(str(voice_id or ""))
        yield TTSStreamChunk(
            audio_bytes=b"AUDIO_PCM:Merhaba",
            mime_type="audio/x-mock-pcm",
            chunk_index=0,
            is_mock=True,
            sync_source="mock_tts",
            word_timings=[{"index": 0, "word": "Merhaba", "start_ms": 0, "end_ms": 250}],
            spoken_progress="Merhaba",
        )

    mock_ws = MockAsyncWebSocket()
    ws_task = asyncio.create_task(
        interview_websocket_endpoint(websocket=mock_ws, session_id=ws_sid)
    )

    try:
        media_service.stream_tts_with_sync = _capturing_stream_tts  # type: ignore[method-assign]
        connected = await mock_ws.client_receive_json(timeout=5.0)
        assert connected["type"] == "session_connected"

        # A) Kadın avatar (Ann Doctor Standing) seç -> otomatik Sarah (EXAVITQu4vr4xnSDxMaL)
        await mock_ws.client_send_json(
            {
                "type": "set_voice_config",
                "voice_mode": "auto",
                "avatar_name": "Ann Doctor Standing",
            }
        )
        upd1 = await mock_ws.client_receive_json(timeout=5.0)
        assert upd1["type"] == "voice_config_updated"
        assert upd1["voice_id"] == "EXAVITQu4vr4xnSDxMaL"
        assert upd1["voice_name"] == "Sarah"
        assert upd1["avatar_gender"] == "female"

        # Aday mesajı gönder -> TTS'e Sarah'ın ID'si geçmeli
        await mock_ws.client_send_json(
            {"type": "candidate_input", "text": "Merhaba, Python backend geliştiriciyim."}
        )
        turn_start_1: Dict[str, Any] = {}
        while True:
            ev = await mock_ws.client_receive_json(timeout=15.0)
            if ev.get("type") == "interviewer_text_start":
                turn_start_1 = ev
            elif ev.get("type") == "interviewer_turn_complete":
                assert ev["voice_id"] == "EXAVITQu4vr4xnSDxMaL"
                assert ev["voice_name"] == "Sarah"
                break
        assert turn_start_1.get("voice_id") == "EXAVITQu4vr4xnSDxMaL"
        assert "EXAVITQu4vr4xnSDxMaL" in captured_tts_voice_ids

        # B) Canlı ses değişikliği (REST /voice ile özel Voice ID)
        rest_upd = await update_session_voice_config(
            session_id=ws_sid,
            payload=VoiceConfigRequest(
                voice_mode="manual",
                voice_id="nPczCjzI2devNBz1zQrb",  # Brian
            ),
        )
        assert rest_upd["voice_id"] == "nPczCjzI2devNBz1zQrb"
        assert rest_upd["voice_name"] == "Brian"
        assert rest_upd["voice_mode"] == "manual"
        ws_notif = await mock_ws.client_receive_json(timeout=5.0)
        assert ws_notif["type"] == "voice_config_updated"
        assert ws_notif["voice_id"] == "nPczCjzI2devNBz1zQrb"

        # C) Tekrar "auto" + erkek avatar (Bryan Tech Sitting) -> otomatik George
        await mock_ws.client_send_json(
            {
                "type": "set_voice_config",
                "voice_mode": "auto",
                "avatar_name": "Bryan Tech Sitting",
            }
        )
        upd3 = await mock_ws.client_receive_json(timeout=5.0)
        assert upd3["type"] == "voice_config_updated"
        assert upd3["voice_id"] == "JBFqnCBsd6RMkjVDRZzb"
        assert upd3["voice_name"] == "George"
        assert upd3["avatar_gender"] == "male"

    finally:
        media_service.stream_tts_with_sync = orig_stream_tts  # type: ignore[method-assign]
        await mock_ws.client_close()
        try:
            await asyncio.wait_for(ws_task, timeout=5.0)
        except Exception:
            ws_task.cancel()
        await media_service.close()
        await close_db()

    # -------------------------------------------------------------------------
    # 5. LiveAvatar list_avatars gender + recommended_voice_id zenginleştirmesi
    # -------------------------------------------------------------------------
    svc = LiveAvatarService()
    svc._avatar_cache["av_ann_01"] = {
        "avatar_id": "av_ann_01",
        "name": "Ann Doctor Standing",
        "gender": "female",
    }
    meta = svc.get_avatar_metadata("av_ann_01")
    assert meta["name"] == "Ann Doctor Standing"
    assert meta["gender"] == "female"


def test_voice_matching_and_latency_fixes() -> None:
    asyncio.run(run_voice_and_latency_tests())


if __name__ == "__main__":
    print("=" * 84)
    print("OTOMATİK AVATAR-SES EŞLEŞTİRME, CANLI SES SEÇİCİ & GECİKME DÜZELTME TESTLERİ")
    print("=" * 84)
    test_voice_matching_and_latency_fixes()
    print("  [PASS] Otomatik kadın/erkek avatar-ses eşleştirme + manuel/özel Voice ID override")
    print("  [PASS] Legacy api.heygen.com gereksiz 404 çağrısı engellendi")
    print("  [PASS] Gemini embedding modeli gemini-embedding-001 + outputDimensionality doğrulandı")
    print("  [PASS] WebSocket set_voice_config + REST /voice + TTS voice_id aktarımı doğrulandı")
    print("=" * 84)
    print("[SONUÇ: TÜM TESTLER BAŞARILI]")
    print("=" * 84)
