import asyncio
from unittest.mock import AsyncMock
from uuid import uuid4

from services.session_manager import ConnectionSessionManager
from routers import ws_interview
from tests.test_interrupt_flow import MockAsyncWebSocket


async def test_resume_state_and_ignore_old_disconnect(monkeypatch):
    manager = ConnectionSessionManager()
    monkeypatch.setattr(ws_interview, "session_manager", manager)
    sid = str(uuid4())
    ctx = await manager.get_or_create_session(sid)
    ctx.state.update(turn_count=7, current_stage="behavioral")
    ctx.state["candidate_profile"]["adaptive_metrics"] = {"difficulty_level": "senior"}
    old = MockAsyncWebSocket()
    old.close = AsyncMock()
    await manager.connect_websocket(sid, old)
    socket = MockAsyncWebSocket()
    task = asyncio.create_task(ws_interview.interview_websocket_endpoint(socket, sid))
    try:
        event = await socket.client_receive_json()
        assert event["turn_count"] == 7 and event["current_stage"] == "behavioral"
        assert event["adaptive_metrics"]["difficulty_level"] == "senior"
        assert "voice_id" in event["voice_config"]
        await manager.disconnect_websocket(sid, old)
        assert ctx.websocket is socket
        old.close.assert_awaited_once_with(code=4001)
        pending = asyncio.create_task(asyncio.sleep(60))
        ctx.active_response_task = pending
    finally:
        await socket.client_close()
        await task
    assert ctx.websocket is None and pending.cancelled()
