from collections import OrderedDict
import hashlib
import logging
import math
import re
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple
import httpx
from sqlalchemy import case, delete, func, literal_column, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from config import settings
from db.models import DocumentChunk
from db.session import is_db_online

logger = logging.getLogger(__name__)

# PostgreSQL / Docker çevrimdışı olduğunda (örn. yerel test veya CI ortamında)
# pgvector semantik arama ve kayıt işlemlerinin kesintisiz çalışmasını sağlayan bellek içi yedek depo
_IN_MEMORY_CHUNKS: List[DocumentChunk] = []

_LOCAL_EMBEDDING_PROVIDERS = {"mock", "local", "deterministic", "deterministic_ngram"}
_PROVIDER_COOLDOWN_SECONDS = 60.0
_PROVIDER_COOLDOWN_UNTIL: Dict[str, float] = {}
_QUERY_EMBEDDING_CACHE_MAX = 128
_QUERY_EMBEDDING_CACHE: "OrderedDict[Tuple[str, int, str], Tuple[List[float], str]]" = OrderedDict()


def reset_embedding_runtime_caches() -> None:
    """Testler için embedding sorgu önbelleğini ve 429 kota soğuma (cooldown) zamanlayıcılarını sıfırlar."""
    _PROVIDER_COOLDOWN_UNTIL.clear()
    _QUERY_EMBEDDING_CACHE.clear()


def is_local_embedding_provider(provider_name: Optional[str] = None) -> bool:
    """Verilen veya yapılandırılmış embedding sağlayıcısının yerel (deterministik) modda olup olmadığını döndürür."""
    raw = provider_name if provider_name is not None else settings.EMBEDDING_PROVIDER
    return (raw or "").lower().strip() in _LOCAL_EMBEDDING_PROVIDERS


def _get_provider_cooldown_remaining(provider_name: str) -> float:
    until = _PROVIDER_COOLDOWN_UNTIL.get(provider_name, 0.0)
    return max(0.0, until - time.monotonic())


def _is_provider_in_cooldown(provider_name: str) -> bool:
    return _get_provider_cooldown_remaining(provider_name) > 0.0


def _mark_provider_rate_limited(
    provider_name: str, cooldown_seconds: Optional[float] = None
) -> float:
    duration = (
        _PROVIDER_COOLDOWN_SECONDS
        if cooldown_seconds is None
        else max(1.0, min(300.0, float(cooldown_seconds)))
    )
    _PROVIDER_COOLDOWN_UNTIL[provider_name] = time.monotonic() + duration
    return duration


def _parse_retry_after_seconds(response: httpx.Response) -> Optional[float]:
    raw = response.headers.get("Retry-After")
    if not raw:
        return None
    try:
        return float(raw.strip())
    except ValueError:
        return None


def get_embedding_runtime_status() -> Dict[str, Any]:
    """Embedding önbelleği ve 429 kota soğuma (cooldown) durumunu döndürür."""
    cooldowns: Dict[str, float] = {}
    for prov in ("gemini", "openai"):
        rem = _get_provider_cooldown_remaining(prov)
        if rem > 0.0:
            cooldowns[prov] = round(rem, 1)
    return {
        "local_mode": is_local_embedding_provider(),
        "cache_size": len(_QUERY_EMBEDDING_CACHE),
        "cache_max_size": _QUERY_EMBEDDING_CACHE_MAX,
        "provider_cooldowns_sec": cooldowns,
    }


def _cosine_distance(vec_a: List[float], vec_b: List[float]) -> float:
    """İki vektör arasındaki kosinüs uzaklığını (1 - cosine_similarity) hesaplar."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 1.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 1.0
    similarity = max(-1.0, min(1.0, dot / (norm_a * norm_b)))
    return 1.0 - similarity


def _has_valid_openai_key() -> bool:
    """OpenAI API anahtarının gerçek bir anahtar olup olmadığını kontrol eder."""
    return settings.has_openai_key


def _has_valid_gemini_key() -> bool:
    """Google Gemini API anahtarının gerçek bir anahtar olup olmadığını kontrol eder."""
    return settings.has_gemini_key


def _adapt_embedding_dimension(vec: List[float], target_dim: int) -> List[float]:
    """
    Farklı boyutlu embedding vektörlerini (örn. Gemini 768 boyut) hedef pgvector
    boyutuna (örn. 1536) L2-normunu koruyarak uyarlar veya kırpar.
    """
    if not vec:
        return [0.0] * target_dim
    if len(vec) == target_dim:
        return vec
    if len(vec) > target_dim:
        trimmed = vec[:target_dim]
    else:
        trimmed = list(vec) + [0.0] * (target_dim - len(vec))
    norm = math.sqrt(sum(v * v for v in trimmed)) or 1.0
    return [v / norm for v in trimmed]


def _generate_deterministic_embedding(text: str, dim: int) -> List[float]:
    """
    Harici OpenAI API anahtarı bulunmadığında veya çevrimdışı modda
    kelime ve karakter 3-gram (feature hashing) tabanlı deterministik L2-normalize
    birim vektör üretir. Bu sayede benzer kelimeleri içeren sorgular ve CV parçaları
    arasında kosinüs benzerliği (cosine similarity) anlamlı çalışmaya devam eder.
    """
    vec = [0.0] * dim
    cleaned = (text or "").lower().strip()
    if not cleaned:
        vec[0] = 1.0
        return vec

    tokens = re.findall(r"\w+", cleaned)
    features: List[str] = []
    for tok in tokens:
        features.append(f"w:{tok}")
        if len(tok) >= 3:
            for i in range(len(tok) - 2):
                features.append(f"g:{tok[i : i + 3]}")

    if not features:
        features = [cleaned]

    for feat in features:
        digest = hashlib.md5(feat.encode("utf-8")).digest()
        idx1 = int.from_bytes(digest[0:4], "little") % dim
        sign1 = 1.0 if (digest[4] & 1) == 0 else -1.0
        idx2 = int.from_bytes(digest[8:12], "little") % dim
        sign2 = 1.0 if (digest[12] & 1) == 0 else -1.0
        vec[idx1] += sign1
        vec[idx2] += sign2 * 0.5

    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


async def _generate_openai_embeddings_batch(
    texts: List[str], dim: int
) -> Optional[List[List[float]]]:
    """OpenAI `/embeddings` uç noktasından toplu vektör üretir."""
    if not _has_valid_openai_key() or _is_provider_in_cooldown("openai"):
        return None
    url = f"{settings.OPENAI_BASE_URL.rstrip('/')}/embeddings"
    headers = {
        "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
        "Content-Type": "application/json",
    }
    payload: Dict[str, Any] = {
        "model": settings.OPENAI_EMBEDDING_MODEL,
        "input": texts,
        "dimensions": dim,
    }
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            data = response.json()
            items = sorted(data.get("data", []), key=lambda x: x.get("index", 0))
            embeddings = [
                _adapt_embedding_dimension(item["embedding"], dim)
                for item in items
                if "embedding" in item
            ]
            if len(embeddings) == len(texts):
                return embeddings
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 429:
            cooldown = _mark_provider_rate_limited(
                "openai", _parse_retry_after_seconds(exc.response)
            )
            logger.warning(
                "OpenAI Embedding API 429 kota sınırına ulaştı; %.0fs soğuma (cooldown) başlatıldı, fallback kullanılıyor.",
                cooldown,
            )
        else:
            logger.warning(
                "OpenAI Embedding API çağrısı başarısız oldu, fallback kontrol ediliyor: %s",
                exc,
            )
    except Exception as exc:
        logger.warning(
            "OpenAI Embedding API çağrısı başarısız oldu, fallback kontrol ediliyor: %s",
            exc,
        )
    return None


async def _generate_gemini_embeddings_batch(
    texts: List[str], dim: int
) -> Optional[List[List[float]]]:
    """Google Gemini `batchEmbedContents` uç noktasından toplu vektör üretir."""
    if not _has_valid_gemini_key() or _is_provider_in_cooldown("gemini"):
        return None
    model_name = (settings.GEMINI_EMBEDDING_MODEL or "gemini-embedding-001").strip()
    if model_name in ("text-embedding-004", "models/text-embedding-004"):
        # Eski text-embedding-004 modeli API'den kaldırıldığı için otomatik güncelle
        model_name = "gemini-embedding-001"
    if not model_name.startswith("models/"):
        full_model = f"models/{model_name}"
    else:
        full_model = model_name

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/{full_model}"
        f":batchEmbedContents"
    )
    headers = {
        "x-goog-api-key": settings.GEMINI_API_KEY,
        "Content-Type": "application/json",
    }
    requests_payload = [
        {
            "model": full_model,
            "content": {"parts": [{"text": t or " "}]},
            "outputDimensionality": dim,
        }
        for t in texts
    ]
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(
                url, headers=headers, json={"requests": requests_payload}
            )
            response.raise_for_status()
            data = response.json()
            raw_embeddings = data.get("embeddings") or []
            embeddings = [
                _adapt_embedding_dimension(item.get("values", []), dim)
                for item in raw_embeddings
                if item.get("values")
            ]
            if len(embeddings) == len(texts):
                return embeddings
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 429:
            cooldown = _mark_provider_rate_limited(
                "gemini", _parse_retry_after_seconds(exc.response)
            )
            logger.warning(
                "Gemini Embedding API 429 kota sınırına ulaştı; %.0fs soğuma (cooldown) başlatıldı, deterministik fallback kullanılıyor.",
                cooldown,
            )
        else:
            logger.warning(
                "Gemini Embedding API çağrısı başarısız oldu, deterministik fallback kullanılıyor: %s",
                exc,
            )
    except Exception as exc:
        logger.warning(
            "Gemini Embedding API çağrısı başarısız oldu, deterministik fallback kullanılıyor: %s",
            exc,
        )
    return None


async def generate_embeddings_batch_with_provider(
    texts: List[str],
    preferred_provider: Optional[str] = None,
) -> Tuple[List[List[float]], str]:
    """
    Metin listesi için asenkron toplu (batch) vektör embedding ve fiilen kullanılan
    sağlayıcı adını (`gemini`, `openai`, `deterministic`) birlikte döndürür.

    - `EMBEDDING_PROVIDER` yerel modlardan biri (`mock`, `local`, `deterministic`,
      `deterministic_ngram`) ise harici API çağrısı yapmadan 0ms deterministik vektör üretir.
    - Uzak sağlayıcı HTTP 429 döndürdüyse soğuma (cooldown) süresince tekrar çağrılmaz.
    """
    if not texts:
        return [], "none"

    dim = settings.EMBEDDING_DIMENSION
    provider = (
        preferred_provider or settings.EMBEDDING_PROVIDER or settings.LLM_PROVIDER or "openai"
    ).lower().strip()

    if provider not in _LOCAL_EMBEDDING_PROVIDERS:
        if provider == "gemini":
            if _has_valid_gemini_key() and not _is_provider_in_cooldown("gemini"):
                gem_res = await _generate_gemini_embeddings_batch(texts, dim)
                if gem_res is not None:
                    return gem_res, "gemini"
            if _has_valid_openai_key() and not _is_provider_in_cooldown("openai"):
                oai_res = await _generate_openai_embeddings_batch(texts, dim)
                if oai_res is not None:
                    return oai_res, "openai"
        else:
            if _has_valid_openai_key() and not _is_provider_in_cooldown("openai"):
                oai_res = await _generate_openai_embeddings_batch(texts, dim)
                if oai_res is not None:
                    return oai_res, "openai"
            if _has_valid_gemini_key() and not _is_provider_in_cooldown("gemini"):
                gem_res = await _generate_gemini_embeddings_batch(texts, dim)
                if gem_res is not None:
                    return gem_res, "gemini"

    return [_generate_deterministic_embedding(t, dim) for t in texts], "deterministic"


async def generate_embeddings_batch(
    texts: List[str],
    preferred_provider: Optional[str] = None,
) -> List[List[float]]:
    """
    Metin listesi için asenkron toplu (batch) vektör embedding üretir.
    Yapılandırmaya göre OpenAI (`text-embedding-3-small`) veya Google Gemini (`gemini-embedding-001`)
    API'sini çağırır; yerel modda, 429 soğuma süresinde veya API hatasında deterministik L2-normalize
    feature-hashing vektörü (`_generate_deterministic_embedding`) döndürür.
    """
    vectors, _ = await generate_embeddings_batch_with_provider(
        texts, preferred_provider=preferred_provider
    )
    return vectors


async def generate_query_embedding_with_provider(
    text: str,
    preferred_provider: Optional[str] = None,
) -> Tuple[List[float], str]:
    """
    Tekil metin/sorgu için LRU önbellekli asenkron vektör embedding ve kullanılan sağlayıcıyı döndürür.
    Aynı sorgu tekrar geldiğinde harici API'ye gitmeden önbellekten 0ms'de yanıt verir.
    """
    dim = settings.EMBEDDING_DIMENSION
    provider_key = (
        preferred_provider or settings.EMBEDDING_PROVIDER or settings.LLM_PROVIDER or "openai"
    ).lower().strip()
    norm_text = " ".join((text or "").strip().split())
    cache_key = (norm_text, dim, provider_key)

    cached = _QUERY_EMBEDDING_CACHE.get(cache_key)
    if cached is not None:
        cached_vec, cached_provider = cached
        remote_expected = provider_key not in _LOCAL_EMBEDDING_PROVIDERS
        can_retry_remote = (
            remote_expected
            and cached_provider == "deterministic"
            and (
                (
                    provider_key == "gemini"
                    and _has_valid_gemini_key()
                    and not _is_provider_in_cooldown("gemini")
                )
                or (
                    provider_key != "gemini"
                    and _has_valid_openai_key()
                    and not _is_provider_in_cooldown("openai")
                )
            )
        )
        if not can_retry_remote:
            _QUERY_EMBEDDING_CACHE.move_to_end(cache_key)
            return list(cached_vec), cached_provider

    batch, used_provider = await generate_embeddings_batch_with_provider(
        [text], preferred_provider=preferred_provider
    )
    vec = batch[0] if batch else _generate_deterministic_embedding(text, dim)

    _QUERY_EMBEDDING_CACHE[cache_key] = (list(vec), used_provider)
    _QUERY_EMBEDDING_CACHE.move_to_end(cache_key)
    while len(_QUERY_EMBEDDING_CACHE) > _QUERY_EMBEDDING_CACHE_MAX:
        _QUERY_EMBEDDING_CACHE.popitem(last=False)

    return list(vec), used_provider


async def generate_query_embedding(
    text: str,
    preferred_provider: Optional[str] = None,
) -> List[float]:
    """
    Tekil metin/sorgu için LRU önbellekli asenkron vektör embedding üretir.
    """
    vec, _ = await generate_query_embedding_with_provider(
        text, preferred_provider=preferred_provider
    )
    return vec


async def store_document_chunk(
    db: AsyncSession,
    content: str,
    embedding: Optional[List[float]] = None,
    session_id: Optional[uuid.UUID] = None,
    source_type: str = "resume",
    metadata_json: Optional[Dict[str, Any]] = None,
    org_id: Optional[uuid.UUID] = None,
) -> DocumentChunk:
    """Yeni bir doküman parçasını (chunk) vektör gömmesiyle birlikte pgvector tablosuna kaydeder."""
    meta = dict(metadata_json or {})
    if embedding is None:
        embedding, used_provider = await generate_query_embedding_with_provider(content)
        meta.setdefault("embedding_provider", used_provider)

    chunk = DocumentChunk(
        id=uuid.uuid4(),
        session_id=session_id,
        org_id=org_id,
        source_type=source_type,
        content=content,
        metadata_json=meta,
        embedding=embedding,
    )
    _IN_MEMORY_CHUNKS.append(chunk)
    if is_db_online():
        try:
            db.add(chunk)
            await db.commit()
            await db.refresh(chunk)
        except Exception as exc:
            logger.warning(
                "pgvector tekil kayıt veritabanına yazılamadı, bellek içi vektör deposu kullanılıyor: %s",
                exc,
            )
    return chunk


async def store_document_chunks_batch(
    db: AsyncSession,
    chunks: List[Dict[str, Any]],
    session_id: Optional[uuid.UUID] = None,
    source_type: str = "resume",
    replace_existing_source: bool = True,
    org_id: Optional[uuid.UUID] = None,
) -> List[DocumentChunk]:
    """
    Birden fazla doküman parçasını (örn. PDF özgeçmişten ayrıştırılan semantik chunk'ları)
    toplu embedding üreterek tek bir asenkron transaction içinde `pgvector` tablosuna kaydeder.
    """
    if not chunks:
        return []

    contents = [str(c.get("content", "")).strip() for c in chunks]
    embeddings, used_provider = await generate_embeddings_batch_with_provider(contents)

    if replace_existing_source and session_id is not None:
        _IN_MEMORY_CHUNKS[:] = [
            c
            for c in _IN_MEMORY_CHUNKS
            if not (c.session_id == session_id and c.source_type == source_type)
        ]

    db_objects: List[DocumentChunk] = []
    for chunk_data, emb in zip(chunks, embeddings):
        content_str = str(chunk_data.get("content", "")).strip()
        if not content_str:
            continue
        metadata = dict(
            chunk_data.get("metadata_json") or chunk_data.get("metadata") or {}
        )
        metadata.setdefault("embedding_provider", used_provider)
        db_obj = DocumentChunk(
            id=uuid.uuid4(),
            session_id=session_id,
            org_id=org_id,
            source_type=source_type,
            content=content_str,
            metadata_json=metadata,
            embedding=emb,
        )
        db_objects.append(db_obj)
        _IN_MEMORY_CHUNKS.append(db_obj)

    if is_db_online():
        try:
            if replace_existing_source and session_id is not None:
                await db.execute(
                    delete(DocumentChunk).where(
                        DocumentChunk.session_id == session_id,
                        DocumentChunk.source_type == source_type,
                    )
                )
            db.add_all(db_objects)
            await db.commit()
            for obj in db_objects:
                await db.refresh(obj)
        except Exception as exc:
            logger.warning(
                "pgvector toplu kayıt veritabanına yazılamadı, bellek içi vektör deposu (%d chunk) aktif: %s",
                len(db_objects),
                exc,
            )

    return db_objects


async def list_session_document_chunks(
    db: AsyncSession,
    session_id: uuid.UUID,
    source_type: Optional[str] = None,
    org_id: Optional[uuid.UUID] = None,
) -> List[Dict[str, Any]]:
    """
    Oturuma ait pgvector tablosundaki kayıtlı tüm chunk'ları (vektör dizisi hariç) döndürür.
    """
    stmt = select(DocumentChunk).where(DocumentChunk.session_id == session_id)
    if source_type is not None:
        stmt = stmt.where(DocumentChunk.source_type == source_type)
    if org_id is not None:
        stmt = stmt.where(DocumentChunk.org_id == org_id)
    stmt = stmt.order_by(DocumentChunk.created_at.asc())

    if is_db_online():
        try:
            result = await db.execute(stmt)
            rows = result.scalars().all()
            if rows:
                return [
                    {
                        "id": str(chunk.id),
                        "session_id": str(chunk.session_id) if chunk.session_id else None,
                        "org_id": str(chunk.org_id) if chunk.org_id else None,
                        "source_type": chunk.source_type,
                        "content": chunk.content,
                        "metadata_json": chunk.metadata_json or {},
                        "created_at": chunk.created_at.isoformat() if chunk.created_at else None,
                    }
                    for chunk in rows
                ]
        except Exception as exc:
            logger.warning(
                "pgvector chunk listeleme bellek içi depodan yanıtlanıyor: %s", exc
            )

    mem_rows = [
        c
        for c in _IN_MEMORY_CHUNKS
        if c.session_id == session_id
        and (source_type is None or c.source_type == source_type)
        and (org_id is None or c.org_id == org_id)
    ]
    return [
        {
            "id": str(chunk.id),
            "session_id": str(chunk.session_id) if chunk.session_id else None,
            "org_id": str(chunk.org_id) if chunk.org_id else None,
            "source_type": chunk.source_type,
            "content": chunk.content,
            "metadata_json": chunk.metadata_json or {},
            "created_at": chunk.created_at.isoformat() if chunk.created_at else None,
        }
        for chunk in mem_rows
    ]


def _rag_result(chunk: DocumentChunk, distance: float) -> Dict[str, Any]:
    meta = chunk.metadata_json or {}
    return {
        "id": str(chunk.id),
        "content": chunk.content,
        "source_type": chunk.source_type,
        "section": meta.get("section", "General"),
        "metadata": meta,
        "cosine_distance": round(distance, 6),
        "similarity_score": round(max(0.0, 1.0 - distance), 6),
    }


def _keyword_score(content: str, query_text: str, query_terms: set[str]) -> float:
    content_lower = content.casefold()
    content_terms = set(re.findall(r"\w+", content_lower))
    overlap = len(query_terms & content_terms) / len(query_terms) if query_terms else 0.0
    exact_phrase = 1.0 if query_text.casefold() in content_lower else 0.0
    return overlap + exact_phrase


def _fuse_rag_results(
    vector_rows: List[Tuple[DocumentChunk, float]],
    lexical_rows: List[Tuple[DocumentChunk, float]],
    top_k: int,
) -> List[Dict[str, Any]]:
    """Weighted reciprocal rank fusion; exact terms receive stronger lexical weight."""
    results: Dict[str, Dict[str, Any]] = {}
    scores: Dict[str, float] = {}
    for rows, weight in ((vector_rows, 1.0), (lexical_rows, 2.0)):
        for rank, (chunk, distance) in enumerate(rows, start=1):
            key = str(chunk.id)
            results.setdefault(key, _rag_result(chunk, distance))
            scores[key] = scores.get(key, 0.0) + weight / (60 + rank)
    ranked = sorted(results, key=lambda key: (-scores[key], results[key]["cosine_distance"], key))
    return [{**results[key], "rrf_score": round(scores[key], 8)} for key in ranked[:top_k]]


async def retrieve_relevant_chunks(
    db: AsyncSession,
    query_embedding: List[float],
    session_id: Optional[uuid.UUID] = None,
    source_type: Optional[str] = None,
    section: Optional[str] = None,
    top_k: int = 4,
    max_cosine_distance: Optional[float] = None,
    query_text: Optional[str] = None,
    org_id: Optional[uuid.UUID] = None,
) -> List[Dict[str, Any]]:
    """
    Vektör ve tam metin adaylarını RRF ile birleştirir. Sorgu metni verilmezse
    eski vektör sıralamasını korur.
    """
    if top_k <= 0:
        return []
    query_text = (query_text or "").strip()
    query_terms = set(re.findall(r"\w+", query_text.casefold()))
    candidate_limit = max(20, top_k * 5) if query_text else top_k
    distance_expr = DocumentChunk.embedding.cosine_distance(query_embedding).label(
        "distance"
    )
    filters = []
    if session_id is not None:
        filters.append(
            (DocumentChunk.session_id == session_id)
            | (DocumentChunk.session_id.is_(None))
        )
    if org_id is not None:
        filters.append(DocumentChunk.org_id == org_id)
    if source_type is not None:
        filters.append(DocumentChunk.source_type == source_type)
    if section is not None:
        filters.append(DocumentChunk.metadata_json["section"].astext == section)
    if max_cosine_distance is not None:
        filters.append(distance_expr <= max_cosine_distance)

    vector_stmt = (
        select(DocumentChunk, distance_expr)
        .where(*filters)
        .order_by(distance_expr.asc())
        .limit(candidate_limit)
    )

    if is_db_online() and db is not None:
        try:
            result = await db.execute(vector_stmt)
            vector_rows = [(chunk, float(distance)) for chunk, distance in result.all()]
            lexical_rows: List[Tuple[DocumentChunk, float]] = []
            if query_terms:
                config = literal_column("'simple'::regconfig")
                search_vector = func.to_tsvector(config, DocumentChunk.content)
                search_query = func.websearch_to_tsquery(config, " OR ".join(sorted(query_terms)))
                exact_match = func.strpos(func.lower(DocumentChunk.content), query_text.lower()) > 0
                lexical_score = (
                    func.ts_rank(search_vector, search_query)
                    + case((exact_match, 1.0), else_=0.0)
                ).label("lexical_score")
                lexical_stmt = (
                    select(DocumentChunk, distance_expr, lexical_score)
                    .where(*filters)
                    .where(or_(search_vector.op("@@")(search_query), exact_match))
                    .order_by(lexical_score.desc(), distance_expr.asc())
                    .limit(candidate_limit)
                )
                try:
                    lexical_result = await db.execute(lexical_stmt)
                    lexical_rows = [
                        (chunk, float(distance)) for chunk, distance, _ in lexical_result.all()
                    ]
                except Exception as exc:
                    logger.warning("PostgreSQL tam metin RAG sorgusu başarısız; vektör sonuçları kullanılıyor: %s", exc)
            if vector_rows or lexical_rows:
                if query_text:
                    return _fuse_rag_results(vector_rows, lexical_rows, top_k)
                return [_rag_result(chunk, distance) for chunk, distance in vector_rows[:top_k]]
        except Exception as exc:
            logger.warning(
                "pgvector RAG sorgusu bellek içi indeksten çalıştırılıyor: %s",
                exc,
            )

    # Veritabanı çevrimdışıysa aynı filtreleme ve RRF sıralamasını bellekte uygula.
    vector_rows = []
    lexical_candidates: List[Tuple[DocumentChunk, float, float]] = []
    for chunk in _IN_MEMORY_CHUNKS:
        if session_id is not None and chunk.session_id not in (session_id, None):
            continue
        if org_id is not None and chunk.org_id != org_id:
            continue
        if source_type is not None and chunk.source_type != source_type:
            continue
        meta = chunk.metadata_json or {}
        chunk_section = meta.get("section", "General")
        if section is not None and chunk_section != section:
            continue

        dist_val = _cosine_distance(list(chunk.embedding or []), query_embedding)
        if max_cosine_distance is not None and dist_val > max_cosine_distance:
            continue
        vector_rows.append((chunk, dist_val))
        if query_terms:
            score = _keyword_score(chunk.content, query_text, query_terms)
            if score > 0:
                lexical_candidates.append((chunk, dist_val, score))

    vector_rows.sort(key=lambda row: (row[1], str(row[0].id)))
    if not query_text:
        return [_rag_result(chunk, distance) for chunk, distance in vector_rows[:top_k]]
    lexical_candidates.sort(key=lambda row: (-row[2], row[1], str(row[0].id)))
    lexical_rows = [(chunk, distance) for chunk, distance, _ in lexical_candidates[:candidate_limit]]
    return _fuse_rag_results(vector_rows[:candidate_limit], lexical_rows, top_k)
