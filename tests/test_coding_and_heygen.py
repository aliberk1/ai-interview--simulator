import asyncio
import sys
import uuid
from pathlib import Path
from typing import Any, Dict

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from db.session import close_db, init_db
from routers.interview import interview_websocket_endpoint
from services.media_service import media_service
from services.session_manager import session_manager
from tests.test_interrupt_flow import MockAsyncWebSocket


async def run_coding_and_heygen_tests() -> None:
    await init_db()
    session_id = str(uuid.uuid4())
    ctx = await session_manager.get_or_create_session(
        session_id=session_id,
        candidate_name="Kerem Demir",
        role_title="Senior Backend Engineer",
    )

    # 1. HeyGen WebRTC yaşam döngüsü (new -> start -> ice -> stop) doğrulaması
    new_res = await media_service.create_heygen_streaming_session()
    assert new_res.get("heygen_session_id"), "heygen_session_id üretilemedi!"
    h_sid = new_res["heygen_session_id"]

    start_res = await media_service.start_heygen_streaming_session(
        heygen_session_id=h_sid,
        sdp_answer={"type": "answer", "sdp": "v=0\r\n"},
    )
    assert "status" in start_res

    ice_res = await media_service.submit_heygen_ice_candidate(
        heygen_session_id=h_sid,
        candidate={"candidate": "candidate:1 1 UDP 2122252543 127.0.0.1 54321 typ host"},
    )
    assert "status" in ice_res

    stop_res = await media_service.close_heygen_streaming_session(heygen_session_id=h_sid)
    assert "status" in stop_res

    # 2. Canlı Kodlama / Mimari Gönderimi (WebSocket code_submission -> LangGraph Code Review)
    mock_ws = MockAsyncWebSocket()
    ws_task = asyncio.create_task(
        interview_websocket_endpoint(websocket=mock_ws, session_id=session_id),
        name=f"ws-code-test-{session_id}",
    )

    try:
        connected = await mock_ws.client_receive_json(timeout=5.0)
        assert connected["type"] == "session_connected"

        sample_code = (
            "async def rate_limit_allow(redis_client, key: str, limit: int) -> bool:\n"
            "    count = await redis_client.incr(key)\n"
            "    if count == 1:\n"
            "        await redis_client.expire(key, 60)\n"
            "    return count <= limit\n"
        )
        await mock_ws.client_send_json(
            {
                "type": "code_submission",
                "language": "python",
                "code": sample_code,
                "notes": "Redis sabit pencere (fixed window) hız sınırlayıcı",
            }
        )

        ack_msg: Dict[str, Any] = {}
        turn_complete: Dict[str, Any] = {}
        while not turn_complete:
            msg = await mock_ws.client_receive_json(timeout=15.0)
            if msg.get("type") == "code_submission_ack":
                ack_msg = msg
            elif msg.get("type") == "interviewer_turn_complete":
                turn_complete = msg

        assert ack_msg.get("language") == "python"
        assert ack_msg.get("line_count") == 5
        latest_sub = (ctx.state.get("candidate_profile") or {}).get("latest_code_submission")
        assert latest_sub is not None and "rate_limit_allow" in latest_sub["code"]
        response_text = turn_complete.get("text") or ""
        assert "python" in response_text.lower() or "karmaşıklık" in response_text.lower()

    finally:
        await mock_ws.client_close()
        try:
            await asyncio.wait_for(ws_task, timeout=5.0)
        except Exception:
            ws_task.cancel()
        await media_service.close()
        await close_db()


def test_coding_and_heygen_webrtc() -> None:
    asyncio.run(run_coding_and_heygen_tests())


if __name__ == "__main__":
    print("=" * 84)
    print("MİLESTONE 5 — CANLI KODLAMA & HEYGEN WEBRTC SİNYALİZASYON TESTLERİ")
    print("=" * 84)
    test_coding_and_heygen_webrtc()
    print("  [PASS] HeyGen WebRTC (new/start/ice/stop) + WebSocket code_submission inceleme akışı")
    print("=" * 84)
    print("[SONUÇ: MİLESTONE 5 TÜM TESTLER BAŞARILI]")
    print("=" * 84)
