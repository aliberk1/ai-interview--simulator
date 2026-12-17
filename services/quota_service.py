"""Oturum bazlı maliyet/süre kotaları ve IP tabanlı REST hız sınırı (T-14)."""

from __future__ import annotations

import json
import time
from collections import defaultdict, deque
from typing import Any, Deque, Dict, List, Optional

from config import settings

# Tahmini birim maliyet sabitleri (USD) — analitik özet göstergesi içindir
_COST_PER_TURN_USD = 0.0025
_COST_PER_1K_TTS_CHARS_USD = 0.22
_COST_PER_LIVEAVATAR_MIN_USD = 0.12


def _ensure_usage(profile: Dict[str, Any], now: Optional[float] = None) -> Dict[str, Any]:
    ts = time.time() if now is None else float(now)
    usage = profile.get("usage_metrics")
    if not isinstance(usage, dict):
        usage = {}
        profile["usage_metrics"] = usage
    usage.setdefault("started_at_ts", float(profile.get("interview_started_at") or ts))
    usage.setdefault("turns_used", 0)
    usage.setdefault("tts_chars_used", 0)
    usage.setdefault("liveavatar_seconds_used", 0.0)
    usage.setdefault("liveavatar_started_at", None)
    return usage


def record_turn(profile: Dict[str, Any], now: Optional[float] = None) -> Dict[str, Any]:
    usage = _ensure_usage(profile, now=now)
    usage["turns_used"] = int(usage.get("turns_used") or 0) + 1
    return usage


def record_tts_chars(
    profile: Dict[str, Any], chars: int, now: Optional[float] = None
) -> Dict[str, Any]:
    usage = _ensure_usage(profile, now=now)
    usage["tts_chars_used"] = int(usage.get("tts_chars_used") or 0) + max(0, int(chars))
    return usage


def start_liveavatar_usage(profile: Dict[str, Any], now: Optional[float] = None) -> Dict[str, Any]:
    ts = time.time() if now is None else float(now)
    usage = _ensure_usage(profile, now=ts)
    if usage.get("liveavatar_started_at") is None:
        usage["liveavatar_started_at"] = ts
    return usage


def stop_liveavatar_usage(profile: Dict[str, Any], now: Optional[float] = None) -> Dict[str, Any]:
    ts = time.time() if now is None else float(now)
    usage = _ensure_usage(profile, now=ts)
    started = usage.get("liveavatar_started_at")
    if isinstance(started, (int, float)) and ts >= started:
        usage["liveavatar_seconds_used"] = float(usage.get("liveavatar_seconds_used") or 0.0) + (
            ts - float(started)
        )
    usage["liveavatar_started_at"] = None
    return usage


def estimate_cost_usd(turns: int, tts_chars: int, liveavatar_minutes: float) -> float:
    total = (
        max(0, turns) * _COST_PER_TURN_USD
        + (max(0, tts_chars) / 1000.0) * _COST_PER_1K_TTS_CHARS_USD
        + max(0.0, liveavatar_minutes) * _COST_PER_LIVEAVATAR_MIN_USD
    )
    return round(total, 4)


def get_usage_summary(
    profile: Dict[str, Any],
    turn_count: int = 0,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    ts = time.time() if now is None else float(now)
    raw = profile.get("usage_metrics") if isinstance(profile.get("usage_metrics"), dict) else {}
    started = raw.get("started_at_ts") or profile.get("interview_started_at")
    elapsed_minutes = (
        round(max(0.0, ts - float(started)) / 60.0, 2)
        if isinstance(started, (int, float))
        else 0.0
    )
    turns = max(int(raw.get("turns_used") or 0), int(turn_count or 0))
    tts_chars = int(raw.get("tts_chars_used") or 0)
    avatar_sec = float(raw.get("liveavatar_seconds_used") or 0.0)
    active_started = raw.get("liveavatar_started_at")
    if isinstance(active_started, (int, float)) and ts >= active_started:
        avatar_sec += ts - float(active_started)
    avatar_minutes = round(avatar_sec / 60.0, 2)
    return {
        "elapsed_minutes": elapsed_minutes,
        "turns_used": turns,
        "tts_chars_used": tts_chars,
        "liveavatar_minutes": avatar_minutes,
        "estimated_cost_usd": estimate_cost_usd(turns, tts_chars, avatar_minutes),
        "limits": {
            "max_duration_minutes": settings.MAX_SESSION_DURATION_MINUTES,
            "max_turns": settings.MAX_TURNS_PER_SESSION,
            "max_tts_chars": settings.MAX_TTS_CHARS_PER_SESSION,
            "max_liveavatar_minutes": settings.MAX_LIVEAVATAR_MINUTES_PER_SESSION,
        },
    }


def check_session_quota(
    profile: Dict[str, Any],
    turn_count: int = 0,
    adding_tts_chars: int = 0,
    starting_liveavatar: bool = False,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    summary = get_usage_summary(profile, turn_count=turn_count, now=now)
    exceeded: List[str] = []
    warnings: List[str] = []

    max_dur = settings.MAX_SESSION_DURATION_MINUTES
    if max_dur > 0 and summary["elapsed_minutes"] >= max_dur:
        exceeded.append("max_session_duration")
    elif max_dur > 0 and summary["elapsed_minutes"] >= max_dur * 0.85:
        warnings.append("session_duration_near_limit")

    max_turns = settings.MAX_TURNS_PER_SESSION
    if max_turns > 0 and summary["turns_used"] >= max_turns:
        exceeded.append("max_turns")
    elif max_turns > 0 and summary["turns_used"] >= int(max_turns * 0.85):
        warnings.append("turns_near_limit")

    max_tts = settings.MAX_TTS_CHARS_PER_SESSION
    projected_tts = summary["tts_chars_used"] + max(0, int(adding_tts_chars))
    if max_tts > 0 and adding_tts_chars > 0 and projected_tts > max_tts:
        exceeded.append("max_tts_chars")

    max_avatar = settings.MAX_LIVEAVATAR_MINUTES_PER_SESSION
    if max_avatar > 0 and starting_liveavatar and summary["liveavatar_minutes"] >= max_avatar:
        exceeded.append("max_liveavatar_minutes")

    return {
        "allowed": not exceeded,
        "exceeded": exceeded,
        "warnings": warnings,
        "usage": summary,
    }


class SlidingWindowRateLimiter:
    """IP bazlı kayan pencere (60 sn) hız sınırlayıcı."""

    def __init__(self, window_seconds: int = 60) -> None:
        self.window_seconds = window_seconds
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)

    def reset(self) -> None:
        self._hits.clear()

    def check(self, key: str, limit: int, now: Optional[float] = None) -> tuple[bool, int]:
        if limit <= 0:
            return True, 0
        ts = time.monotonic() if now is None else float(now)
        cutoff = ts - self.window_seconds
        bucket = self._hits[key]
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            retry_after = max(1, int(self.window_seconds - (ts - bucket[0])) + 1)
            return False, retry_after
        bucket.append(ts)
        return True, 0


rate_limiter = SlidingWindowRateLimiter()


class RateLimitMiddleware:
    """REST `/api/` uç noktaları için hafif IP bazlı hız sınırlama ASGI middleware'i."""

    def __init__(self, app: Any, limiter: Optional[SlidingWindowRateLimiter] = None) -> None:
        self.app = app
        self.limiter = limiter or rate_limiter

    async def __call__(self, scope: Dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            return await self.app(scope, receive, send)
        path = str(scope.get("path") or "")
        if not path.startswith("/api/"):
            return await self.app(scope, receive, send)

        limit = int(settings.RATE_LIMIT_REQUESTS_PER_MINUTE or 0)
        if limit <= 0:
            return await self.app(scope, receive, send)

        client = scope.get("client")
        client_ip = client[0] if isinstance(client, (list, tuple)) and client else "unknown"
        allowed, retry_after = self.limiter.check(client_ip, limit=limit)
        if not allowed:
            body = json.dumps(
                {
                    "detail": "Çok fazla istek gönderildi. Lütfen kısa süre sonra tekrar deneyin.",
                    "retry_after_seconds": retry_after,
                },
                ensure_ascii=False,
            ).encode("utf-8")
            await send(
                {
                    "type": "http.response.start",
                    "status": 429,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"retry-after", str(retry_after).encode("ascii")),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return

        await self.app(scope, receive, send)
