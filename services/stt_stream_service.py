"""One bounded PCM stream per interview WebSocket."""

import asyncio
import json
from urllib.parse import urlencode

from websockets.asyncio.client import connect
from config import settings


def enabled():
    return settings.STT_PROVIDER.lower() == "deepgram" and settings.has_deepgram_key


class SpeechStream:
    def __init__(self, emit, language=None):
        self.emit = emit
        self.language = language or settings.DEEPGRAM_LANGUAGE
        self.queue = asyncio.Queue(maxsize=32)
        self.task = None
        self.failed = False

    async def feed(self, audio, rate):
        if self.failed:
            return
        if (
            not enabled()
            or rate not in (8000, 16000, 22050, 24000, 32000, 44100, 48000, 88200, 96000)
            or not audio
            or len(audio) > 65536
            or len(audio) % 2
            or self.queue.full()
        ):
            await self.close()
            await self.fallback()
            return
        if self.task is None:
            self.task = asyncio.create_task(self.run(rate))
        self.queue.put_nowait(audio)

    async def fallback(self):
        self.failed = True
        await self.emit({"type": "stt_stream_unavailable"})

    async def send(self, socket):
        while True:
            await socket.send(await self.queue.get())

    async def receive(self, socket):
        segments = []
        async for raw in socket:
            event = json.loads(raw)
            if event.get("type") == "Error":
                return
            if event.get("type") != "Results":
                continue
            choices = event["channel"].get("alternatives") or [{}]
            text = choices[0].get("transcript", "").strip()
            if text and event.get("is_final"):
                segments.append(text)
            final = bool(event.get("speech_final"))
            transcript = " ".join(segments + ([text] if text and not event.get("is_final") else []))
            if transcript:
                await self.emit(
                    dict(type="stt_stream_result", transcript=transcript, is_final=final)
                )
            if final:
                segments.clear()

    async def run(self, rate):
        query = urlencode(
            dict(
                model=settings.DEEPGRAM_MODEL,
                language=self.language,
                encoding="linear16",
                sample_rate=rate,
                channels=1,
                interim_results="true",
                smart_format="true",
                endpointing=650,
            )
        )
        try:
            async with connect(
                "wss://api.deepgram.com/v1/listen?" + query,
                additional_headers={"Authorization": "Token " + settings.DEEPGRAM_API_KEY},
                open_timeout=5,
                close_timeout=1,
            ) as socket:
                tasks = [
                    asyncio.create_task(self.send(socket)),
                    asyncio.create_task(self.receive(socket)),
                ]
                try:
                    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
        except Exception:
            # Do not log credentials or raw provider payloads.
            pass
        await self.fallback()

    async def close(self):
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
        while not self.queue.empty():
            self.queue.get_nowait()
