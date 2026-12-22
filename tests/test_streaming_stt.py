import asyncio
import json
from contextlib import asynccontextmanager

from services import stt_stream_service as stt


async def test_live_segments(monkeypatch):
    monkeypatch.setattr(stt.settings, "STT_PROVIDER", "deepgram")
    monkeypatch.setattr(stt.settings, "DEEPGRAM_API_KEY", "a" * 40)
    sent = asyncio.Event()
    done = asyncio.Event()
    events = []

    class Socket:
        async def send(self, pcm):
            assert pcm == b"12"
            sent.set()

        async def __aiter__(self):
            await sent.wait()
            for text, final, end in [
                ("mer", False, False),
                ("merhaba", True, False),
                ("dünya", True, True),
            ]:
                yield json.dumps(
                    dict(
                        type="Results",
                        channel=dict(alternatives=[dict(transcript=text)]),
                        is_final=final,
                        speech_final=end,
                    )
                )
            await asyncio.Event().wait()

    @asynccontextmanager
    async def connect(url, **kwargs):
        assert "interim_results=true" in url and "sample_rate=48000" in url
        assert "endpointing=400" in url
        assert stt.settings.DEEPGRAM_API_KEY not in url
        assert kwargs["additional_headers"]["Authorization"].startswith("Token ")
        yield Socket()

    async def emit(e):
        events.append(e)
        if e["is_final"]:
            done.set()

    monkeypatch.setattr(stt, "connect", connect)
    stream = stt.SpeechStream(emit)
    await stream.feed(b"12", 48000)
    try:
        await asyncio.wait_for(done.wait(), 1)
    finally:
        await stream.close()
    assert [e["transcript"] for e in events] == ["mer", "merhaba", "merhaba dünya"]
    assert sum(e["is_final"] for e in events) == 1
    assert stream.task is None


async def test_no_key_falls_back(monkeypatch):
    monkeypatch.setattr(stt.settings, "DEEPGRAM_API_KEY", "")
    events = []

    async def emit(e):
        events.append(e)

    stream = stt.SpeechStream(emit)
    await stream.feed(b"12", 48000)
    await stream.feed(b"12", 48000)
    assert events == [{"type": "stt_stream_unavailable"}]
    assert stream.task is None
