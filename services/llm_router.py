"""Shared provider routing. Cooldowns are local to this worker."""

import json
import math
import time

import httpx

from config import settings, _is_valid_api_key
from services import observability

_until: dict[str, float] = {}


def cooldowns():
    now = time.monotonic()
    return {name: math.ceil(end - now) for name, end in _until.items() if end > now}


def available():
    primary = settings.LLM_PROVIDER.lower().strip()
    if primary == "mock":
        return []
    order = settings.LLM_FALLBACK_ORDER.strip() or f"{primary},gemini,openai,groq"
    keys = {
        "gemini": settings.has_gemini_key,
        "openai": settings.has_openai_key,
        "groq": _is_valid_api_key(settings.GROQ_API_KEY),
    }
    blocked = cooldowns()
    names = dict.fromkeys(item.strip().lower() for item in order.split(","))
    return [name for name in names if keys.get(name) and name not in blocked]


def _request(name, messages, temperature, json_mode, streaming):
    limit = 2400 if json_mode else 260
    if name == "gemini":
        method = "streamGenerateContent?alt=sse" if streaming else "generateContent"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.GEMINI_MODEL}:{method}"
        config = dict(
            temperature=temperature, maxOutputTokens=limit, thinkingConfig={"thinkingBudget": 0}
        )
        if json_mode:
            config["responseMimeType"] = "application/json"
        contents = [
            {
                "role": "model" if m["role"] == "assistant" else "user",
                "parts": [{"text": m["content"]}],
            }
            for m in messages
            if m["role"] != "system"
        ]
        payload = dict(
            contents=contents or [{"role": "user", "parts": [{"text": "Mülakata başlayalım."}]}],
            generationConfig=config,
        )
        system = [{"text": m["content"]} for m in messages if m["role"] == "system"]
        if system:
            payload["systemInstruction"] = {"parts": system}
        return url, {"x-goog-api-key": settings.GEMINI_API_KEY}, payload

    if name == "groq":
        base, key, model = (
            "https://api.groq.com/openai/v1",
            settings.GROQ_API_KEY,
            settings.GROQ_MODEL,
        )
    else:
        base, key, model = (
            settings.OPENAI_BASE_URL.rstrip("/"),
            settings.OPENAI_API_KEY,
            settings.OPENAI_MODEL,
        )
    payload = dict(
        model=model, messages=messages, temperature=temperature, max_tokens=limit, stream=streaming
    )
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    return base + "/chat/completions", {"Authorization": f"Bearer {key}"}, payload


def _text(name, data, streaming):
    if name == "gemini":
        candidates = data.get("candidates") or [{}]
        parts = candidates[0].get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in parts if not p.get("thought"))
    choice = (data.get("choices") or [{}])[0]
    return choice.get("delta" if streaming else "message", {}).get("content") or ""


def _failure(name, exc):
    observability.llm_errors += 1
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        if status == 429 or 500 <= status < 600:
            _until[name] = time.monotonic() + max(0, settings.LLM_COOLDOWN_SECONDS)


_ERRORS = (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, AttributeError)


async def complete(messages, temperature=0.65, json_mode=False):
    for name in available():
        url, headers, payload = _request(name, messages, temperature, json_mode, False)
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post(url, headers=headers, json=payload)
                response.raise_for_status()
                text = _text(name, response.json(), False).strip()
                if text and (not json_mode or isinstance(json.loads(text), dict)):
                    return name, text
        except _ERRORS as exc:
            _failure(name, exc)
    return None, None


async def stream(messages, cancel_event=None):
    for name in available():
        if cancel_event and cancel_event.is_set():
            return
        url, headers, payload = _request(name, messages, 0.65, False, True)
        emitted = False
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(30, connect=10)) as client:
                async with client.stream("POST", url, headers=headers, json=payload) as response:
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        if cancel_event and cancel_event.is_set():
                            return
                        if not line.startswith("data:"):
                            continue
                        raw = line[5:].strip()
                        if raw == "[DONE]":
                            break
                        token = _text(name, json.loads(raw), True)
                        if token and (emitted or token.strip()):
                            emitted = True
                            yield token
        except _ERRORS as exc:
            _failure(name, exc)
        # Never splice two answers after speech has already started.
        if emitted:
            return
