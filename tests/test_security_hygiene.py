"""
Güvenlik Hijyeni & API Anahtarı Log Sızıntısı Koruma Testleri.

Doğrulananlar:
1. Gemini LLM (standart & SSE streaming), Gemini Embedding ve Evaluation servisleri
   API anahtarını URL query parametresi (?key= / &key=) yerine `x-goog-api-key`
   HTTP başlığıyla gönderir.
2. HTTP 403 / 500 hatası oluştuğunda log kayıtlarına gizli API anahtarı sızmaz.
3. LiveAvatar `_redact_url_query` yardımcısı WebSocket URL'lerindeki query
   parametrelerini (token vb.) loglamadan önce temizler.
"""

import asyncio
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import patch

import httpx

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from langchain_core.messages import HumanMessage

from agents.graph import _call_external_llm, stream_external_llm_tokens
from agents.state import create_initial_state
from config import settings
from db.rag import _generate_gemini_embeddings_batch
from services.evaluation_service import _try_llm_evaluation
from services.liveavatar_service import _redact_url_query

FAKE_SECRET_KEY = "AIzaSyFAKE_SUPER_SECRET_TEST_KEY_987654321"


class _LogCaptureHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.messages: List[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(self.format(record))


async def test_gemini_uses_header_and_never_leaks_key_in_url_or_logs() -> None:
    captured_requests: List[Dict[str, Any]] = []

    class _FakeStreamCtx:
        def __init__(self, url: str, headers: Dict[str, str]) -> None:
            self._url = url
            self._headers = headers

        async def __aenter__(self) -> httpx.Response:
            req = httpx.Request("POST", self._url, headers=self._headers)
            return httpx.Response(status_code=403, request=req)

        async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
            return False

    class _FakeAsyncClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def __aenter__(self) -> "_FakeAsyncClient":
            return self

        async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
            return False

        async def post(
            self,
            url: str,
            headers: Dict[str, str] | None = None,
            json: Any = None,
            **kwargs: Any,
        ) -> httpx.Response:
            captured_requests.append({"method": "POST", "url": url, "headers": dict(headers or {})})
            req = httpx.Request("POST", url, headers=headers)
            return httpx.Response(status_code=403, request=req)

        def stream(
            self,
            method: str,
            url: str,
            headers: Dict[str, str] | None = None,
            json: Any = None,
            **kwargs: Any,
        ) -> _FakeStreamCtx:
            captured_requests.append({"method": method, "url": url, "headers": dict(headers or {})})
            return _FakeStreamCtx(url, dict(headers or {}))

    log_handler = _LogCaptureHandler()
    root_logger = logging.getLogger()
    root_logger.addHandler(log_handler)

    orig_gemini_key = settings.GEMINI_API_KEY
    orig_openai_key = settings.OPENAI_API_KEY
    orig_llm_provider = settings.LLM_PROVIDER
    orig_emb_provider = settings.EMBEDDING_PROVIDER

    try:
        settings.GEMINI_API_KEY = FAKE_SECRET_KEY
        settings.OPENAI_API_KEY = ""
        settings.LLM_PROVIDER = "gemini"
        settings.EMBEDDING_PROVIDER = "gemini"

        with (
            patch("agents.graph.httpx.AsyncClient", _FakeAsyncClient),
            patch("db.rag.httpx.AsyncClient", _FakeAsyncClient),
            patch("services.evaluation_service.httpx.AsyncClient", _FakeAsyncClient),
        ):
            # 1. Standart Gemini LLM çağrısı
            res1 = await _call_external_llm(
                system_prompt="Sistem",
                messages=[HumanMessage(content="Merhaba")],
            )
            assert res1 is None

            # 2. Streaming Gemini LLM çağrısı
            chunks = []
            async for tok in stream_external_llm_tokens(
                system_prompt="Sistem",
                messages=[HumanMessage(content="Merhaba")],
            ):
                chunks.append(tok)
            assert chunks == []

            # 3. Gemini Embedding çağrısı
            emb = await _generate_gemini_embeddings_batch(["FastAPI ve pgvector"], dim=1536)
            assert emb is None

            # 4. Evaluation LLM çağrısı
            state = create_initial_state(session_id="sec-test-1")
            state["messages"] = [HumanMessage(content="FastAPI ve pgvector kullandım.")]
            ev = await _try_llm_evaluation(state)
            assert ev is None

        assert len(captured_requests) == 4, (
            f"4 Gemini çağrısı bekleniyordu, yakalanan: {len(captured_requests)}"
        )

        for req in captured_requests:
            url = req["url"]
            headers = req["headers"]
            assert "key=" not in url, f"API anahtarı URL query parametresinde bulundu: {url}"
            assert FAKE_SECRET_KEY not in url, f"Gizli anahtar URL içinde sızdı: {url}"
            assert headers.get("x-goog-api-key") == FAKE_SECRET_KEY, (
                f"x-goog-api-key başlığı eksik veya hatalı: {headers}"
            )

        leaked_logs = [m for m in log_handler.messages if FAKE_SECRET_KEY in m]
        assert not leaked_logs, f"Gizli API anahtarı loglara sızdı: {leaked_logs}"
        print("  [PASS] 4 Gemini uç noktası x-goog-api-key başlığı kullanıyor ve log sızıntısı yok")
    finally:
        root_logger.removeHandler(log_handler)
        settings.GEMINI_API_KEY = orig_gemini_key
        settings.OPENAI_API_KEY = orig_openai_key
        settings.LLM_PROVIDER = orig_llm_provider
        settings.EMBEDDING_PROVIDER = orig_emb_provider


def test_liveavatar_ws_url_redaction() -> None:
    raw = "wss://ws.liveavatar.com/v1/lite/stream?token=eyJhbGciOiJIUzI1NiJ9.secret&session_id=abc"
    redacted = _redact_url_query(raw)
    assert "secret" not in redacted
    assert "token=" not in redacted
    assert redacted == "wss://ws.liveavatar.com/v1/lite/stream?[REDACTED]"

    plain = "wss://ws.liveavatar.com/v1/lite/stream"
    assert _redact_url_query(plain) == plain
    print("  [PASS] LiveAvatar _redact_url_query query/token parametrelerini maskeliyor")


async def main() -> None:
    print("=" * 84)
    print("GÜVENLİK HİJYENİ — API ANAHTARI & LOG SIZINTISI KORUMA TESTLERİ")
    print("=" * 84)
    await test_gemini_uses_header_and_never_leaks_key_in_url_or_logs()
    test_liveavatar_ws_url_redaction()
    print("=" * 84)
    print("[SONUÇ: TÜM GÜVENLİK HİJYENİ TESTLERİ BAŞARILI]")
    print("=" * 84)


if __name__ == "__main__":
    asyncio.run(main())
