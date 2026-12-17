import asyncio
from uuid import uuid4

from langchain_core.messages import HumanMessage

from tests.test_interrupt_flow import MockAsyncWebSocket
from routers import ws_interview as ws
from agents.graph import _build_interviewer_system_prompt, _generate_context_aware_fallback_response
from services.evaluation_service import generate_interview_evaluation


async def test_board_to_prompt_and_scorecard(monkeypatch):
    done = asyncio.Event()
    captured = {}

    async def fake_turn(ctx, user_text, **kwargs):
        captured.update(ctx.state)
        captured["messages"] = [HumanMessage(content=user_text)]
        done.set()

    monkeypatch.setattr(ws, "_stream_interviewer_turn", fake_turn)
    socket = MockAsyncWebSocket()
    task = asyncio.create_task(ws.interview_websocket_endpoint(socket, str(uuid4())))
    try:
        assert (await socket.client_receive_json())["type"] == "session_connected"
        board = dict(nodes=["Queue", "Worker"], edges=[["Queue", "unknown"]])
        await socket.client_send_json(dict(type="whiteboard_submission", diagram=board))
        assert (await socket.client_receive_json())["type"] == "error"
        board["edges"] = [["Queue", "Worker"]]
        await socket.client_send_json(dict(type="whiteboard_submission", diagram=board))
        await asyncio.wait_for(done.wait(), 3)
        prompt = _build_interviewer_system_prompt(captured, "technical_deep_dive")
        assert "Queue → Worker" in prompt and "backpressure" in prompt
        assert "Worker" in _generate_context_aware_fallback_response(
            captured, "technical_deep_dive"
        )
        report = await generate_interview_evaluation(captured)
        assert "Queue → Worker" in report["markdown_report"]
    finally:
        await socket.client_close()
        await task
