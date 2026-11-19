import asyncio
import sys
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from db.session import close_db, init_db
from routers.interview import interview_websocket_endpoint
from services.evaluation_service import generate_interview_evaluation
from services.media_service import media_service
from services.session_manager import session_manager
from tests.test_interrupt_flow import MockAsyncWebSocket


async def run_session_persistence_and_restore_test() -> None:
    await init_db()
    session_id = str(uuid.uuid4())
    ctx = await session_manager.get_or_create_session(
        session_id=session_id,
        candidate_name="Elif Yılmaz",
        role_title="Staff AI Systems Engineer",
    )

    mock_ws = MockAsyncWebSocket()
    ws_task = asyncio.create_task(
        interview_websocket_endpoint(websocket=mock_ws, session_id=session_id),
        name=f"ws-persist-test-{session_id}",
    )

    try:
        connected = await mock_ws.client_receive_json(timeout=5.0)
        assert connected["type"] == "session_connected"

        await mock_ws.client_send_json(
            {
                "type": "candidate_input",
                "text": "Merhaba, dağıtık FastAPI ve pgvector mimarileri üzerine 8 yıldır çalışıyorum.",
            }
        )

        while True:
            msg = await mock_ws.client_receive_json(timeout=15.0)
            if msg.get("type") == "interviewer_turn_complete":
                break

        # Değerlendirme raporu üretip kalıcı hale getir
        report = await generate_interview_evaluation(ctx.state)
        async with ctx.lock:
            prof = dict(ctx.state.get("candidate_profile") or {})
            prof["evaluation_report"] = report
            ctx.state["candidate_profile"] = prof
        await session_manager.persist_session_snapshot(session_id=session_id)

        # Sunucu yeniden başlatma simülasyonu: aktif RAM oturumunu sil
        await mock_ws.client_close()
        try:
            await asyncio.wait_for(ws_task, timeout=5.0)
        except Exception:
            ws_task.cancel()

        session_manager._sessions.pop(session_id, None)
        assert session_id not in session_manager._sessions

        # Oturum listesinde skoruyla birlikte göründüğünü doğrula
        sessions = await session_manager.list_sessions(limit=25)
        matched = [s for s in sessions if s["session_id"] == session_id]
        assert len(matched) == 1, "Kayıtlı oturum list_sessions çıktısında bulunamadı!"
        assert matched[0]["candidate_name"] == "Elif Yılmaz"
        assert matched[0]["overall_score"] == report["overall_score"]

        # Geçmişten tam LangGraph durumunu geri yükle
        restored = await session_manager.restore_session_history(session_id)
        assert restored is not None
        assert restored["candidate_name"] == "Elif Yılmaz"
        assert restored["turn_count"] >= 1
        assert len(restored["messages"]) >= 2
        assert session_id in session_manager._sessions
        assert len(session_manager._sessions[session_id].state.get("messages", [])) >= 2

    finally:
        await media_service.close()
        await close_db()


def test_session_persistence_and_restore() -> None:
    asyncio.run(run_session_persistence_and_restore_test())


if __name__ == "__main__":
    print("=" * 84)
    print("MİLESTONE 4 — OTURUM KALICILIĞI & GEÇMİŞ GERİ YÜKLEME TESTLERİ")
    print("=" * 84)
    test_session_persistence_and_restore()
    print("  [PASS] Oturum kalıcılığı, RAM temizliği sonrası geri yükleme ve skor listeleme")
    print("=" * 84)
    print("[SONUÇ: MİLESTONE 4 TÜM TESTLER BAŞARILI]")
    print("=" * 84)
