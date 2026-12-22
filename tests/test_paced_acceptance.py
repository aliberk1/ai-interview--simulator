"""Paced interview acceptance using the application API and a local PostgreSQL."""

import asyncio
from contextlib import asynccontextmanager

import httpx
import pytest

from db.session import check_db_health, close_db
from main import app
from routers import ws_interview
from routers.ws_interview import interview_websocket_endpoint
from services.session_manager import session_manager
from tests.test_interrupt_flow import MockAsyncWebSocket
from tests.test_live_plan import INTERVIEW_CASES


@asynccontextmanager
async def connection(sid):
    ws = MockAsyncWebSocket()
    ws.query_params = {"playback": "sentence"}
    task = asyncio.create_task(interview_websocket_endpoint(ws, sid))
    try:
        hello = await ws.client_receive_json()
        assert hello["type"] == "session_connected"
        yield ws, hello
    finally:
        await ws.client_close()
        await asyncio.wait_for(task, 5)


async def play(ws, *, raise_hand=False):
    sentences = {}
    while True:
        event = await ws.client_receive_json()
        kind = event["type"]
        assert kind not in ("error", "warning"), event
        if kind == "interviewer_text_start":
            tid = event["turn_id"]
            assert tid not in sentences
            sentences[tid] = event["text"]
            if raise_hand and len(sentences) == 1:
                await ws.client_send_json({"type": "raise_hand", "turn_id": tid})
        elif kind == "interviewer_sentence_complete":
            assert event["turn_id"] == tid
            await ws.client_send_json({"type": "playback_state", "turn_id": tid, "status": "ended"})
        elif kind == "floor_open":
            assert event["turn_id"] == tid
            return sentences


def forget(sid):
    # Force the next request to use the stored snapshot, including after deletion.
    session_manager._sessions.pop(sid, None)
    session_manager._session_archive.pop(sid, None)


@pytest.fixture
async def interview():
    if not await check_db_health():
        pytest.skip("Requires local PostgreSQL with pgvector")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        created = await client.post(
            "/api/v1/interviews",
            json={
                "candidate_name": "Test Aday",
                "role_title": "Backend",
                "consent": True,
                "candidate_profile": {"interview_mode": "practice"},
                "resume_chunks": [
                    "Python ile sipariş servisinde çalışan backend geliştirici. PostgreSQL kullandı."
                ],
            },
        )
        assert created.status_code == 201
        sid = created.json()["session_id"]
        url = f"/api/v1/interviews/{sid}"
        token = {"X-Deletion-Token": created.json()["deletion_token"]}
        try:
            yield client, sid, url, token
        finally:
            try:
                deleted = await client.delete(url, headers=token)
                assert deleted.status_code == 200
                forget(sid)
                assert (await client.get(url + "/history")).status_code == 404
            finally:
                await close_db()


async def complete(ws):
    await ws.client_send_json({"type": "end_interview"})
    assert (await ws.client_receive_json())["type"] == "interview_closing"
    done = await ws.client_receive_json()
    assert done["type"] == "interview_completed" and done["report_ready"]
    return done


@pytest.mark.asyncio
@pytest.mark.parametrize("corrected", [False, True])
async def test_voice_draft_only_plays_after_matching_final(interview, monkeypatch, corrected):
    from importlib import import_module

    graph = import_module("agents.graph")
    monkeypatch.setattr(graph.settings, "LLM_PROVIDER", "gemini")
    _, sid, _, _ = interview
    preview = "Ödeme sorgularında Redis kullandık"
    final = "Ödeme sorgularında PostgreSQL kullandık" if corrected else preview
    calls = []
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def tokens(system_prompt, messages, **kwargs):
        text = messages[-1].content
        calls.append(text)
        started.set()
        if corrected and text == preview:
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()
        yield ("PostgreSQL sorgusunu nasıl ölçtünüz?" if "PostgreSQL" in text else
               "Redis kullanımını nasıl değerlendirdiniz?")

    async def unexpected_director(**kwargs):
        raise AssertionError("Voice must not wait for a second model call")

    monkeypatch.setattr(graph, "plan_next_interview_move", unexpected_director)
    monkeypatch.setattr(graph, "stream_external_llm_tokens", tokens)
    async with connection(sid) as (ws, hello):
        turn = hello["floor_turn"]
        await ws.client_send_json(dict(type="speech_preview", transcript="Eski", turn_id="stale"))
        await ws.client_send_json(dict(type="speech_preview", transcript=preview, turn_id=turn))
        await asyncio.wait_for(started.wait(), 3)
        await ws.client_send_json(dict(type="ping"))
        assert (await ws.client_receive_json())["type"] == "pong"
        ctx = await session_manager.get_or_create_session(sid)
        assert not ctx.state["candidate_profile"].get("live_notes")
        assert not ctx.state.get("turn_count")
        await ws.client_send_json(dict(type="audio_chunk", is_final=True, transcript=final, turn_id=turn))
        response = await play(ws)
        assert ("PostgreSQL" if corrected else "Redis") in " ".join(response.values())
        assert calls == ([preview, final] if corrected else [preview])
        assert stopped.is_set() == corrected
        assert ctx.state["turn_count"] == 1
        assert [n["answer"] for n in ctx.state["candidate_profile"]["live_notes"]] == [final]
        await complete(ws)


async def test_voice_model_timeout_uses_follow_up(monkeypatch):
    async def slow(**kwargs):
        await asyncio.Event().wait()
        yield "Geç yanıt"

    monkeypatch.setattr(ws_interview, "stream_interviewer_sentences", slow)
    state = dict(director_plan={}, candidate_profile={
        "live_notes": [dict(question="Ne yaptınız?", answer="Ödeme sorgularını hızlandırdık.")]
    })
    parts = [s async for s in ws_interview._voice_sentences(
        state, "", "background", asyncio.Event(), None, 0,
    )]
    assert len(parts) == 1 and "hangi ölçümle" in parts[0]


@pytest.mark.asyncio
async def test_paced_resume_complete_and_delete(interview):
    client, sid, url, token = interview
    async with connection(sid) as (ws, hello):
        assert hello["turn_count"] == 0
        await ws.client_send_json(
            {"type": "candidate_input", "text": "Performansı yüzde 40 artırdık."}
        )
        first = await play(ws, raise_hand=True)
        assert len(first) == 2
        assert list(first.values())[-1] == "Buyurun, söz sizde."
        assert (await client.delete(url, headers=token)).status_code == 409

    forget(sid)
    async with connection(sid) as (ws, hello):
        assert hello["turn_count"] == 1
        assert hello["floor_turn"] == list(first)[-1]
        await ws.client_send_json(
            {
                "type": "audio_chunk",
                "is_final": True,
                "turn_id": hello["floor_turn"],
                "transcript": "P95 ile ölçtük.",
            }
        )
        second = await play(ws)
        assert first.keys().isdisjoint(second)
        done = await complete(ws)

    forget(sid)
    history = (await client.get(url + "/history")).json()
    assert history["current_stage"] == "completed"
    assert history["turn_count"] == 2
    profile = history["candidate_profile"]
    assert profile["evaluation_report"]["overall_score"] == done["overall_score"]
    assert "40" in profile["live_notes"][0]["answer"]
    assert profile["live_notes"][0]["sources"]["measurement"] == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "label,answer,expected,topic", INTERVIEW_CASES, ids=[c[0] for c in INTERVIEW_CASES]
)
async def test_interview_evidence_over_websocket(interview, label, answer, expected, topic):
    client, sid, url, _ = interview
    async with connection(sid) as (ws, _hello):
        if label == "baskı":
            await ws.client_send_json({"type": "live_pressure", "level": 5, "opt_in": True})
            assert (await ws.client_receive_json())["level"] == 5
        await ws.client_send_json({"type": "candidate_input", "text": "Merhaba"})
        await play(ws)
        await ws.client_send_json({"type": "candidate_input", "text": answer})
        response = await play(ws)
        assert 1 <= len(response) <= 2
        follow_up = " ".join(response.values())
        assert expected in follow_up
        await complete(ws)

    forget(sid)
    record = (await client.get(url + "/history")).json()
    assert record["last_interviewer_response"] == follow_up
    report = record["candidate_profile"]["evaluation_report"]
    evidence = report["live_evidence"][topic][0]
    assert evidence["turn"] == 2
    print(label, follow_up, topic, evidence["turn"])
