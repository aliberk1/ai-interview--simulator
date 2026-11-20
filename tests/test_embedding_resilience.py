"""
RAG Embedding Dayanıklılık Testleri:
1. Yerel sağlayıcı modları (`local`, `deterministic`, `deterministic_ngram`, `mock`):
   API anahtarları tanımlı olsa bile 0 HTTP isteği ile 0ms yerel L2-normalize vektör üretimi.
2. HTTP 429 Kota Soğuma (Cooldown) Koruması:
   Gemini / OpenAI embedding 429 döndüğünde sağlayıcı cooldown'a girer, takip eden çağrılar
   tekrar 429'a çarpmadan doğrudan yedek sağlayıcıya veya deterministik fallback'e geçer.
3. LRU Sorgu Embedding Önbelleği:
   Tekrarlayan sorgular 0 ek HTTP çağrısıyla önbellekten döner; `max_size` aşımında LRU
   çıkarma çalışır; 429 cooldown bittiğinde geçici fallback kaydı uzak sağlayıcıyla tazelenir.
4. `store_document_chunks_batch` & `retrieve_relevant_chunks`:
   Metadata içine `embedding_provider` etiketi yazılır ve semantik eşleştirme tutarlı çalışır.
5. `/health` uç noktası yerel embedding modunu ve çalışma zamanı cooldown/cache durumunu raporlar.
"""

import asyncio
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import patch

import httpx

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from config import settings
from db import rag
from main import health_check


class _MockEmbeddingHTTPClient:
    """Test senaryoları için yapılandırılabilir httpx.AsyncClient taklidi."""

    def __init__(self, handler: Any) -> None:
        self._handler = handler

    async def __aenter__(self) -> "_MockEmbeddingHTTPClient":
        return self

    async def __aexit__(self, *args: Any) -> bool:
        return False

    async def post(
        self,
        url: str,
        headers: Dict[str, str] | None = None,
        json: Any = None,
        **kwargs: Any,
    ) -> httpx.Response:
        return self._handler(url, headers or {}, json)


async def test_local_embedding_providers_make_zero_http_calls() -> None:
    rag.reset_embedding_runtime_caches()
    calls: List[str] = []

    def _fail_if_called(url: str, headers: Dict[str, str], body: Any) -> httpx.Response:
        calls.append(url)
        raise AssertionError(f"Yerel embedding modunda HTTP çağrısı yapılmamalı: {url}")

    orig_emb_provider = settings.EMBEDDING_PROVIDER
    orig_gem_key = settings.GEMINI_API_KEY
    orig_oai_key = settings.OPENAI_API_KEY
    try:
        settings.GEMINI_API_KEY = "AIzaSyFAKE_TEST_KEY_LOCAL"
        settings.OPENAI_API_KEY = "sk-fake-test-key-local"

        with patch.object(
            rag.httpx,
            "AsyncClient",
            side_effect=lambda *a, **kw: _MockEmbeddingHTTPClient(_fail_if_called),
        ):
            for mode in ("local", "deterministic", "deterministic_ngram", "mock"):
                settings.EMBEDDING_PROVIDER = mode
                vecs, used = await rag.generate_embeddings_batch_with_provider(
                    ["FastAPI async pgvector RAG"]
                )
                assert used == "deterministic", f"{mode} -> deterministic bekleniyordu, gelen: {used}"
                assert len(vecs) == 1 and len(vecs[0]) == settings.EMBEDDING_DIMENSION
                q_vec, q_used = await rag.generate_query_embedding_with_provider(
                    "FastAPI pgvector mimarisi"
                )
                assert q_used == "deterministic"
                assert len(q_vec) == settings.EMBEDDING_DIMENSION

        assert calls == [], f"Beklenmeyen HTTP çağrıları: {calls}"
        print("  [PASS] Yerel embedding modları (local/deterministic/mock) 0 HTTP isteği ile çalışıyor")
    finally:
        settings.EMBEDDING_PROVIDER = orig_emb_provider
        settings.GEMINI_API_KEY = orig_gem_key
        settings.OPENAI_API_KEY = orig_oai_key
        rag.reset_embedding_runtime_caches()


async def test_rate_limit_429_cooldown_and_recovery() -> None:
    rag.reset_embedding_runtime_caches()
    call_urls: List[str] = []
    mode_flag = {"status": 429}

    def _handler(url: str, headers: Dict[str, str], body: Any) -> httpx.Response:
        call_urls.append(url)
        req = httpx.Request("POST", url, headers=headers)
        if mode_flag["status"] == 429:
            return httpx.Response(status_code=429, headers={"Retry-After": "45"}, request=req)
        return httpx.Response(
            status_code=200,
            json={"embeddings": [{"values": [0.25] * settings.EMBEDDING_DIMENSION}]},
            request=req,
        )

    orig_emb_provider = settings.EMBEDDING_PROVIDER
    orig_gem_key = settings.GEMINI_API_KEY
    orig_oai_key = settings.OPENAI_API_KEY
    try:
        settings.EMBEDDING_PROVIDER = "gemini"
        settings.GEMINI_API_KEY = "AIzaSyFAKE_TEST_KEY_429"
        settings.OPENAI_API_KEY = ""

        with patch.object(
            rag.httpx,
            "AsyncClient",
            side_effect=lambda *a, **kw: _MockEmbeddingHTTPClient(_handler),
        ):
            # 1. çağrı -> 429 alır, cooldown başlar, deterministic fallback döner
            vec1, used1 = await rag.generate_query_embedding_with_provider("Kafka event driven")
            assert used1 == "deterministic"
            assert len(vec1) == settings.EMBEDDING_DIMENSION
            assert len(call_urls) == 1
            assert rag._is_provider_in_cooldown("gemini") is True

            # 2. farklı sorgu -> cooldown aktif olduğu için 0 yeni HTTP çağrısı
            vec2, used2 = await rag.generate_query_embedding_with_provider("Kubernetes autoscaling")
            assert used2 == "deterministic"
            assert len(vec2) == settings.EMBEDDING_DIMENSION
            assert len(call_urls) == 1, f"Cooldown sırasında Gemini tekrar çağrıldı: {call_urls}"

            # 3. aynı 1. sorgu -> cooldown sürerken önbellekten 0 HTTP çağrısı
            _, used1_again = await rag.generate_query_embedding_with_provider("Kafka   event driven")
            assert used1_again == "deterministic"
            assert len(call_urls) == 1

            # 4. Cooldown süresi dolduğunda + API 200 döndüğünde geçici fallback tazelenmeli
            rag._PROVIDER_COOLDOWN_UNTIL["gemini"] = 0.0
            mode_flag["status"] = 200
            _, used1_recovered = await rag.generate_query_embedding_with_provider("Kafka event driven")
            assert used1_recovered == "gemini"
            assert len(call_urls) == 2

            # 5. Artık canlı "gemini" sonucu önbellekte -> tekrar çağrı 0 HTTP isteği
            _, used1_cached = await rag.generate_query_embedding_with_provider("Kafka event driven")
            assert used1_cached == "gemini"
            assert len(call_urls) == 2

        print("  [PASS] HTTP 429 cooldown + Retry-After + cooldown sonrası otomatik toparlanma doğrulandı")
    finally:
        settings.EMBEDDING_PROVIDER = orig_emb_provider
        settings.GEMINI_API_KEY = orig_gem_key
        settings.OPENAI_API_KEY = orig_oai_key
        rag.reset_embedding_runtime_caches()


async def test_cross_provider_fallback_on_429_and_lru_eviction() -> None:
    rag.reset_embedding_runtime_caches()
    calls: List[str] = []

    def _handler(url: str, headers: Dict[str, str], body: Any) -> httpx.Response:
        calls.append(url)
        req = httpx.Request("POST", url, headers=headers)
        if "generativelanguage.googleapis.com" in url:
            return httpx.Response(status_code=429, request=req)
        return httpx.Response(
            status_code=200,
            json={"data": [{"index": 0, "embedding": [0.5] * settings.EMBEDDING_DIMENSION}]},
            request=req,
        )

    orig_emb_provider = settings.EMBEDDING_PROVIDER
    orig_gem_key = settings.GEMINI_API_KEY
    orig_oai_key = settings.OPENAI_API_KEY
    orig_cache_max = rag._QUERY_EMBEDDING_CACHE_MAX
    try:
        settings.EMBEDDING_PROVIDER = "gemini"
        settings.GEMINI_API_KEY = "AIzaSyFAKE_TEST_KEY_CROSS"
        settings.OPENAI_API_KEY = "sk-fake-openai-cross-fallback"
        rag._QUERY_EMBEDDING_CACHE_MAX = 2

        with patch.object(
            rag.httpx,
            "AsyncClient",
            side_effect=lambda *a, **kw: _MockEmbeddingHTTPClient(_handler),
        ):
            # Gemini 429 -> OpenAI yedeğine düşer
            _, used_a = await rag.generate_query_embedding_with_provider("sorgu A")
            assert used_a == "openai"
            assert len(calls) == 2  # 1x Gemini (429) + 1x OpenAI (200)

            # Gemini cooldown'da olduğu için sadece OpenAI çağrılır
            _, used_b = await rag.generate_query_embedding_with_provider("sorgu B")
            assert used_b == "openai"
            assert len(calls) == 3

            # LRU önbellek boyutu 2 -> "sorgu A" hâlâ önbellekte, hit olmalı
            _, used_a_hit = await rag.generate_query_embedding_with_provider("sorgu A")
            assert used_a_hit == "openai"
            assert len(calls) == 3

            # "sorgu C" eklenince en eski ("sorgu B") çıkarılmalı
            _, used_c = await rag.generate_query_embedding_with_provider("sorgu C")
            assert used_c == "openai"
            assert len(calls) == 4
            assert len(rag._QUERY_EMBEDDING_CACHE) == 2

            # "sorgu B" artık miss olmalı -> 1 yeni OpenAI çağrısı
            _, used_b_miss = await rag.generate_query_embedding_with_provider("sorgu B")
            assert used_b_miss == "openai"
            assert len(calls) == 5

        print("  [PASS] 429 çapraz sağlayıcı (Gemini -> OpenAI) yedeği ve LRU önbellek tahliyesi doğrulandı")
    finally:
        rag._QUERY_EMBEDDING_CACHE_MAX = orig_cache_max
        settings.EMBEDDING_PROVIDER = orig_emb_provider
        settings.GEMINI_API_KEY = orig_gem_key
        settings.OPENAI_API_KEY = orig_oai_key
        rag.reset_embedding_runtime_caches()


async def test_store_metadata_and_health_reporting() -> None:
    rag.reset_embedding_runtime_caches()
    orig_emb_provider = settings.EMBEDDING_PROVIDER
    session_uuid = uuid.uuid4()
    try:
        settings.EMBEDDING_PROVIDER = "local"
        stored = await rag.store_document_chunks_batch(
            db=None,  # type: ignore[arg-type]
            chunks=[
                {
                    "content": "FastAPI, asyncio ve PostgreSQL pgvector ile düşük gecikmeli RAG mimarisi",
                    "metadata_json": {"section": "Experience"},
                },
                {
                    "content": "React, TailwindCSS ve WebRTC ile canlı ses/video istemci arayüzü",
                    "metadata_json": {"section": "Projects"},
                },
            ],
            session_id=session_uuid,
            source_type="resume",
        )
        assert len(stored) == 2
        assert all(
            (obj.metadata_json or {}).get("embedding_provider") == "deterministic"
            for obj in stored
        )

        q_vec = await rag.generate_query_embedding("pgvector FastAPI RAG")
        matches = await rag.retrieve_relevant_chunks(
            db=None,  # type: ignore[arg-type]
            query_embedding=q_vec,
            session_id=session_uuid,
            source_type="resume",
            top_k=2,
        )
        assert len(matches) == 2
        assert "pgvector" in matches[0]["content"].lower()

        health = await health_check()
        emb_health = health["providers"]["embedding"]
        assert emb_health["mode"] == "local_deterministic"
        assert emb_health["active_provider"] == "deterministic_ngram"
        assert emb_health["cache_size"] >= 1
        assert emb_health["provider_cooldowns_sec"] == {}
        print("  [PASS] Chunk embedding_provider metadata kaydı, RAG araması ve /health raporlaması doğrulandı")
    finally:
        rag._IN_MEMORY_CHUNKS[:] = [
            c for c in rag._IN_MEMORY_CHUNKS if c.session_id != session_uuid
        ]
        settings.EMBEDDING_PROVIDER = orig_emb_provider
        rag.reset_embedding_runtime_caches()


async def main() -> None:
    print("=" * 84)
    print("RAG EMBEDDING DAYANIKLILIK — 429 COOLDOWN, LRU ÖNBELLEK & YEREL MOD TESTLERİ")
    print("=" * 84)
    await test_local_embedding_providers_make_zero_http_calls()
    await test_rate_limit_429_cooldown_and_recovery()
    await test_cross_provider_fallback_on_429_and_lru_eviction()
    await test_store_metadata_and_health_reporting()
    print("=" * 84)
    print("[SONUÇ: TÜM EMBEDDING DAYANIKLILIK TESTLERİ BAŞARILI]")
    print("=" * 84)


if __name__ == "__main__":
    asyncio.run(main())
