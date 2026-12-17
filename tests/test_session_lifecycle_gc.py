import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from services.session_manager import ConnectionSessionManager, liveavatar_service


class FakeBroker:
    def __init__(self):
        self.kv = {}
        self.subscribers = []

    def client(self):
        broker = self

        class FakePubSub:
            def __init__(self):
                self.queue = asyncio.Queue()

            async def subscribe(self, channel):
                broker.subscribers.append((channel, self.queue))

            async def unsubscribe(self, channel):
                broker.subscribers[:] = [
                    item for item in broker.subscribers if item != (channel, self.queue)
                ]

            async def listen(self):
                while True:
                    yield await self.queue.get()

            async def close(self):
                pass

        class FakeRedisClient:
            async def set(self, key, value, ex=None):
                broker.kv[key] = value

            async def get(self, key):
                return broker.kv.get(key)

            async def delete(self, key):
                broker.kv.pop(key, None)

            async def publish(self, channel, data):
                for ch, q in list(broker.subscribers):
                    if ch == channel:
                        await q.put({"type": "message", "channel": ch, "data": data})

            def pubsub(self):
                return FakePubSub()

            async def aclose(self):
                pass

        return FakeRedisClient()


async def test_gc_sweeper_evicts_idle_sessions_and_cleans_liveavatar(monkeypatch):
    broker = FakeBroker()
    mgr = ConnectionSessionManager(redis_client=broker.client(), redis_url="redis://fake")

    idle_ctx = await mgr.get_or_create_session("idle-sess", candidate_name="Idle Aday")
    active_ctx = await mgr.get_or_create_session("active-sess", candidate_name="Active Aday")

    ws_idle = SimpleNamespace(accept=AsyncMock(), close=AsyncMock())
    await mgr.connect_websocket("idle-sess", ws_idle)
    idle_ctx.touch(now=100.0)
    active_ctx.touch(now=3000.0)

    stopped = []
    monkeypatch.setattr(
        liveavatar_service,
        "get_session",
        lambda sid: SimpleNamespace(session_id=sid) if sid == "idle-sess" else None,
    )
    monkeypatch.setattr(
        liveavatar_service,
        "stop_session",
        AsyncMock(side_effect=lambda sid: stopped.append(sid)),
    )

    evicted = await mgr.sweep_idle_sessions(now=3100.0, ttl_minutes=45)
    assert evicted == ["idle-sess"]
    assert "idle-sess" not in mgr._sessions
    assert "idle-sess" in mgr._session_archive
    assert "active-sess" in mgr._sessions
    assert stopped == ["idle-sess"]
    ws_idle.close.assert_awaited_once()
    assert await mgr.redis_bus.get_session_meta("idle-sess") is None


async def test_cross_worker_redis_metadata_and_interrupt_pubsub():
    broker = FakeBroker()
    worker_a = ConnectionSessionManager(redis_client=broker.client(), redis_url="redis://fake")
    worker_b = ConnectionSessionManager(redis_client=broker.client(), redis_url="redis://fake")

    worker_a.start_lifecycle_tasks()
    worker_b.start_lifecycle_tasks()
    await asyncio.sleep(0.02)

    try:
        ws_b = SimpleNamespace(accept=AsyncMock(), close=AsyncMock())
        ctx_b = await worker_b.connect_websocket("shared-sess", ws_b)
        meta = await worker_a.redis_bus.get_session_meta("shared-sess")
        assert meta is not None
        assert meta["worker_id"] == worker_b.worker_id
        assert meta["has_websocket"] is True

        cancelled = asyncio.Event()

        async def long_stream():
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                cancelled.set()
                raise

        await worker_b.start_response_task("shared-sess", long_stream())
        await worker_a.cancel_active_response(
            "shared-sess",
            reason="user_barge_in",
            client_spoken_text="Yarida kalan cumle",
            playback_ms=1200,
        )
        await asyncio.wait_for(cancelled.wait(), timeout=2.0)
        assert ctx_b.state.get("is_interrupted") is True
        assert ctx_b.state.get("interrupted_partial_response") == "Yarida kalan cumle"
    finally:
        await worker_a.stop_lifecycle_tasks()
        await worker_b.stop_lifecycle_tasks()


async def test_in_memory_fallback_when_redis_url_empty():
    mgr = ConnectionSessionManager(redis_client=None, redis_url="")
    assert mgr.redis_bus.is_active is False
    ctx = await mgr.get_or_create_session("local-only")
    assert ctx.session_id == "local-only"
    assert await mgr.redis_bus.publish_interrupt("local-only") is False
    assert await mgr.redis_bus.get_session_meta("local-only") is None
