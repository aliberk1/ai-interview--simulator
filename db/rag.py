import hashlib
import logging
import math
import re
import uuid
from typing import Any, Dict, List, Optional
import httpx
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from config import settings
from db.models import DocumentChunk
from db.session import is_db_online

logger = logging.getLogger(__name__)

# PostgreSQL / Docker çevrimdışı olduğunda (örn. yerel test veya CI ortamında)
# pgvector semantik arama ve kayıt işlemlerinin kesintisiz çalışmasını sağlayan bellek içi yedek depo
_IN_MEMORY_CHUNKS: List[DocumentChunk] = []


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
    if not _has_valid_openai_key():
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
    if not _has_valid_gemini_key():
        return None
    model_name = settings.GEMINI_EMBEDDING_MODEL
    if not model_name.startswith("models/"):
        full_model = f"models/{model_name}"
    else:
        full_model = model_name

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/{full_model}"
        f":batchEmbedContents?key={settings.GEMINI_API_KEY}"
    )
    requests_payload = [
        {
            "model": full_model,
            "content": {"parts": [{"text": t or " "}]},
        }
        for t in texts
    ]
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(url, json={"requests": requests_payload})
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
    except Exception as exc:
        logger.warning(
            "Gemini Embedding API çağrısı başarısız oldu, deterministik fallback kullanılıyor: %s",
            exc,
        )
    return None


async def generate_embeddings_batch(texts: List[str]) -> List[List[float]]:
    """
    Metin listesi için asenkron toplu (batch) vektör embedding üretir.
    Yapılandırmaya göre OpenAI (`text-embedding-3-small`) veya Google Gemini (`text-embedding-004`)
    API'sini çağırır; anahtarlar boşsa veya API hata döndürürse deterministik L2-normalize
    feature-hashing vektörü (`_generate_deterministic_embedding`) döndürür.
    """
    if not texts:
        return []

    dim = settings.EMBEDDING_DIMENSION
    provider = (settings.EMBEDDING_PROVIDER or settings.LLM_PROVIDER or "openai").lower().strip()

    if provider != "mock":
        if provider == "gemini" and _has_valid_gemini_key():
            gem_res = await _generate_gemini_embeddings_batch(texts, dim)
            if gem_res is not None:
                return gem_res
            if _has_valid_openai_key():
                oai_res = await _generate_openai_embeddings_batch(texts, dim)
                if oai_res is not None:
                    return oai_res
        else:
            if _has_valid_openai_key():
                oai_res = await _generate_openai_embeddings_batch(texts, dim)
                if oai_res is not None:
                    return oai_res
            if _has_valid_gemini_key():
                gem_res = await _generate_gemini_embeddings_batch(texts, dim)
                if gem_res is not None:
                    return gem_res

    return [_generate_deterministic_embedding(t, dim) for t in texts]


async def generate_query_embedding(text: str) -> List[float]:
    """
    Tekil metin/sorgu için asenkron vektör embedding üretir.
    """
    batch = await generate_embeddings_batch([text])
    return batch[0] if batch else _generate_deterministic_embedding(text, settings.EMBEDDING_DIMENSION)


async def store_document_chunk(
    db: AsyncSession,
    content: str,
    embedding: Optional[List[float]] = None,
    session_id: Optional[uuid.UUID] = None,
    source_type: str = "resume",
    metadata_json: Optional[Dict[str, Any]] = None,
) -> DocumentChunk:
    """Yeni bir doküman parçasını (chunk) vektör gömmesiyle birlikte pgvector tablosuna kaydeder."""
    if embedding is None:
        embedding = await generate_query_embedding(content)

    chunk = DocumentChunk(
        id=uuid.uuid4(),
        session_id=session_id,
        source_type=source_type,
        content=content,
        metadata_json=metadata_json or {},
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
) -> List[DocumentChunk]:
    """
    Birden fazla doküman parçasını (örn. PDF özgeçmişten ayrıştırılan semantik chunk'ları)
    toplu embedding üreterek tek bir asenkron transaction içinde `pgvector` tablosuna kaydeder.
    """
    if not chunks:
        return []

    contents = [str(c.get("content", "")).strip() for c in chunks]
    embeddings = await generate_embeddings_batch(contents)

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
        metadata = chunk_data.get("metadata_json") or chunk_data.get("metadata") or {}
        db_obj = DocumentChunk(
            id=uuid.uuid4(),
            session_id=session_id,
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
) -> List[Dict[str, Any]]:
    """
    Oturuma ait pgvector tablosundaki kayıtlı tüm chunk'ları (vektör dizisi hariç) döndürür.
    """
    stmt = select(DocumentChunk).where(DocumentChunk.session_id == session_id)
    if source_type is not None:
        stmt = stmt.where(DocumentChunk.source_type == source_type)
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
    ]
    return [
        {
            "id": str(chunk.id),
            "session_id": str(chunk.session_id) if chunk.session_id else None,
            "source_type": chunk.source_type,
            "content": chunk.content,
            "metadata_json": chunk.metadata_json or {},
            "created_at": chunk.created_at.isoformat() if chunk.created_at else None,
        }
        for chunk in mem_rows
    ]


async def retrieve_relevant_chunks(
    db: AsyncSession,
    query_embedding: List[float],
    session_id: Optional[uuid.UUID] = None,
    source_type: Optional[str] = None,
    section: Optional[str] = None,
    top_k: int = 4,
    max_cosine_distance: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """
    pgvector cosine_distance operatörünü kullanarak en alakalı doküman parçalarını
    asenkron olarak sorgular ve benzerlik skoruyla birlikte döndürür.
    """
    distance_expr = DocumentChunk.embedding.cosine_distance(query_embedding).label(
        "distance"
    )

    stmt = select(DocumentChunk, distance_expr)

    if session_id is not None:
        stmt = stmt.where(
            (DocumentChunk.session_id == session_id)
            | (DocumentChunk.session_id.is_(None))
        )

    if source_type is not None:
        stmt = stmt.where(DocumentChunk.source_type == source_type)

    if section is not None:
        stmt = stmt.where(DocumentChunk.metadata_json["section"].astext == section)

    if max_cosine_distance is not None:
        stmt = stmt.where(distance_expr <= max_cosine_distance)

    stmt = stmt.order_by(distance_expr.asc()).limit(top_k)

    if is_db_online():
        try:
            result = await db.execute(stmt)
            rows = result.all()
            items: List[Dict[str, Any]] = []
            for chunk, distance in rows:
                dist_val = float(distance)
                meta = chunk.metadata_json or {}
                items.append(
                    {
                        "id": str(chunk.id),
                        "content": chunk.content,
                        "source_type": chunk.source_type,
                        "section": meta.get("section", "General"),
                        "metadata": meta,
                        "cosine_distance": round(dist_val, 6),
                        "similarity_score": round(max(0.0, 1.0 - dist_val), 6),
                    }
                )
            if items:
                return items
        except Exception as exc:
            logger.warning(
                "pgvector RAG sorgusu bellek içi vektör indeksinden çalıştırılıyor: %s",
                exc,
            )

    # Bellek içi pgvector cosine_distance yedek hesaplaması
    candidates: List[Dict[str, Any]] = []
    for chunk in _IN_MEMORY_CHUNKS:
        if session_id is not None and chunk.session_id not in (session_id, None):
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

        candidates.append(
            {
                "id": str(chunk.id),
                "content": chunk.content,
                "source_type": chunk.source_type,
                "section": chunk_section,
                "metadata": meta,
                "cosine_distance": round(dist_val, 6),
                "similarity_score": round(max(0.0, 1.0 - dist_val), 6),
            }
        )

    candidates.sort(key=lambda x: x["cosine_distance"])
    return candidates[:top_k]
