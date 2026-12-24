"""LiveAvatar account balances and the active LITE session's estimated time."""
import asyncio
import math
import time
from dataclasses import dataclass

import httpx

from config import settings


async def read_credits(client, base_url, key):
    """A failed read is unknown, never an empty account. No credentials in errors."""
    try:
        result = await client.get(
            f"{base_url}/users/credits", headers={"X-API-KEY": key}, timeout=4,
        )
        result.raise_for_status()
        value = result.json()["data"]["credits_left"]
        if isinstance(value, bool):
            return None
        credits = float(value)
        return credits if math.isfinite(credits * 60) and credits >= 0 else None
    except (httpx.HTTPError, KeyError, ValueError, TypeError, OverflowError):
        return None


@dataclass
class LiteBudget:
    started: float
    credits: float | None
    duration: int | None
    sandbox: bool = False

    def remaining(self, now):
        elapsed = max(0, now - self.started)
        # LITE consumes one credit per streamed minute, including listening time.
        credit = None if self.sandbox or self.credits is None else max(0, math.ceil(self.credits * 60 - elapsed))
        session = None if self.duration is None else max(0, math.ceil(self.duration - elapsed))
        return credit, session

    @classmethod
    def start(cls, credits, duration, sandbox):
        try:
            seconds = int(duration)
        except (TypeError, ValueError, OverflowError):
            seconds = 0
        return cls(time.monotonic(), credits, seconds if seconds > 0 else None, sandbox)


async def report():
    keys = settings.liveavatar_keys
    if not keys:
        print("LiveAvatar anahtarı bulunamadı.")
        return
    async with httpx.AsyncClient() as client:
        base = settings.LIVEAVATAR_BASE_URL.rstrip("/")
        balances = await asyncio.gather(*(read_credits(client, base, key) for key in keys))
    print("LiveAvatar LITE - Ayrı hesap bakiyeleri")
    for i, value in enumerate(balances, 1):
        if value is None:
            print(f"Anahtar {i}   Bakiye okunamadı")
        else:
            minutes, seconds = divmod(int(value * 60), 60)
            print(f"Anahtar {i}   {value:g} kredi   ~{minutes} dk {seconds:02} sn")
    print("Tek oturumun süre sınırı ayrıca uygulanır.")
