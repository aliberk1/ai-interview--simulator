import asyncio
import base64
import sys
import uuid
from pathlib import Path
from typing import Any, Dict

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from db.session import close_db, init_db
from routers.interview import interview_websocket_endpoint
from services.media_service import media_service, normalize_technical_transcript
from services.session_manager import session_manager
from tests.test_interrupt_flow import MockAsyncWebSocket


def test_normalize_technical_transcript_turkish_mixed_terms() -> None:
    """Türkçe STT çıktısındaki bozulmuş yazılım/AI terimlerinin normalize edildiğini doğrular."""
    raw = (
        "Son mikro servis projesinde fast api, pg vektör, lang graph, "
        "web rtc, kübernetis ve rabbit m q kullandık; payton tarafında async i o ile çalıştık."
    )
    normalized = normalize_technical_transcript(raw)
    for expected in (
        "mikroservis",
        "FastAPI",
        "pgvector",
        "LangGraph",
        "WebRTC",
        "Kubernetes",
        "RabbitMQ",
        "Python",
        "Asyncio",
    ):
        assert expected in normalized, f"'{expected}' normalize edilemedi! Çıktı: {normalized}"


async def run_hybrid_stt_ws_normalization_test() -> None:
    """
    WebSocket üzerinden `use_server_stt=True` ile gelen tam ses + fallback transkriptin
    sunucu STT hattından geçip teknik terim normalizasyonuyla `stt_transcript_result`
    döndürdüğünü ve LangGraph akışını başlattığını doğrular.
    """
    await init_db()
    session_id = str(uuid.uuid4())
    ctx = await session_manager.get_or_create_session(
        session_id=session_id,
        candidate_name="Deniz Kaya",
        role_title="Senior Backend & AI Engineer",
    )

    mock_ws = MockAsyncWebSocket()
    ws_task = asyncio.create_task(
        interview_websocket_endpoint(websocket=mock_ws, session_id=session_id),
        name=f"ws-stt-test-{session_id}",
    )

    try:
        connected = await mock_ws.client_receive_json(timeout=5.0)
        assert connected["type"] == "session_connected"

        fake_webm_b64 = base64.b64encode(b"WEBM_MOCK_AUDIO_UTTERANCE_BYTES").decode("ascii")
        await mock_ws.client_send_json(
            {
                "type": "audio_chunk",
                "audio_base64": fake_webm_b64,
                "mime_type": "audio/webm",
                "use_server_stt": True,
                "is_final": True,
                "transcript": "Projemde fast api ve pg vektör ile lang graph kurduk.",
                "fallback_transcript": "Projemde fast api ve pg vektör ile lang graph kurduk.",
            }
        )

        stt_msg: Dict[str, Any] = {}
        turn_complete: Dict[str, Any] = {}
        while not turn_complete:
            msg = await mock_ws.client_receive_json(timeout=15.0)
            if msg.get("type") == "stt_transcript_result":
                stt_msg = msg
            elif msg.get("type") == "interviewer_turn_complete":
                turn_complete = msg

        assert stt_msg, "stt_transcript_result mesajı alınamadı!"
        assert "FastAPI" in stt_msg["transcript"]
        assert "pgvector" in stt_msg["transcript"]
        assert "LangGraph" in stt_msg["transcript"]
        assert ctx.state.get("turn_count", 0) >= 1

    finally:
        await mock_ws.client_close()
        try:
            await asyncio.wait_for(ws_task, timeout=5.0)
        except Exception:
            ws_task.cancel()
        await media_service.close()
        await close_db()


def test_hybrid_stt_ws_normalization() -> None:
    asyncio.run(run_hybrid_stt_ws_normalization_test())


if __name__ == "__main__":
    print("=" * 84)
    print("MİLESTONE 2 — AKILLI VAD & HİBRİT SUNUCU STT TESTLERİ")
    print("=" * 84)
    test_normalize_technical_transcript_turkish_mixed_terms()
    print("  [PASS] normalize_technical_transcript: Türkçe-İngilizce teknik terim düzeltme")
    test_hybrid_stt_ws_normalization()
    print("  [PASS] WebSocket Hibrit Sunucu STT + stt_transcript_result akışı")
    print("=" * 84)
    print("[SONUÇ: MİLESTONE 2 TÜM TESTLER BAŞARILI]")
    print("=" * 84)
