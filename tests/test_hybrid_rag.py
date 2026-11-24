"""HNSW/GIN indexes and hybrid retrieval for exact technical terms and semantics."""

import asyncio
import sys
import uuid
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from sqlalchemy import delete, text

from config import settings
from db import rag
from db.models import DocumentChunk
from db.session import AsyncSessionLocal, close_db, init_db, is_db_online
from routers.interview import RagSearchRequest, search_session_rag_chunks


async def run_hybrid_rag_test() -> None:
    previous_provider = settings.EMBEDDING_PROVIDER
    settings.EMBEDDING_PROVIDER = "local"
    source_type = f"hybrid_test_{uuid.uuid4().hex}"
    dimension = settings.EMBEDDING_DIMENSION
    semantic_vector = [1.0] + [0.0] * (dimension - 1)
    keyword_vector = [0.0, 1.0] + [0.0] * (dimension - 2)

    try:
        model_indexes = {index.name for index in DocumentChunk.__table__.indexes}
        assert {"ix_document_chunks_embedding_hnsw", "ix_document_chunks_content_fts"} <= model_indexes
        await init_db()
        assert is_db_online(), "PostgreSQL/pgvector gerekli: docker compose up -d"

        async with AsyncSessionLocal() as db:
            index_rows = await db.execute(
                text(
                    "SELECT indexname, indexdef FROM pg_indexes "
                    "WHERE schemaname = 'public' AND tablename = 'document_chunks' "
                    "AND indexname IN ('ix_document_chunks_embedding_hnsw', "
                    "'ix_document_chunks_content_fts')"
                )
            )
            indexes = dict(index_rows.all())
            assert "USING hnsw" in indexes["ix_document_chunks_embedding_hnsw"]
            assert "vector_cosine_ops" in indexes["ix_document_chunks_embedding_hnsw"]
            assert "USING gin" in indexes["ix_document_chunks_content_fts"]
            assert "to_tsvector" in indexes["ix_document_chunks_content_fts"]

            for content, embedding in (
                ("gRPC streaming service contract", keyword_vector),
                ("k8s cluster orchestration", keyword_vector),
                ("REST request interface and API architecture", semantic_vector),
                ("Hash lookup has O(1) average complexity", keyword_vector),
            ):
                await rag.store_document_chunk(
                    db=db,
                    content=content,
                    embedding=embedding,
                    source_type=source_type,
                    metadata_json={"section": "Skills"},
                )

            stored_chunks = [
                chunk for chunk in rag._IN_MEMORY_CHUNKS if chunk.source_type == source_type
            ]
            rag._IN_MEMORY_CHUNKS[:] = [
                chunk for chunk in rag._IN_MEMORY_CHUNKS if chunk.source_type != source_type
            ]

            for query, expected in (
                ("gRPC", "gRPC streaming"),
                ("k8s", "k8s cluster"),
                ("O(1)", "O(1) average"),
                ("unrelated semantic question", "REST request interface"),
            ):
                results = await rag.retrieve_relevant_chunks(
                    db=db,
                    query_embedding=semantic_vector,
                    query_text=query,
                    source_type=source_type,
                    section="Skills",
                    top_k=3,
                )
                assert results and expected in results[0]["content"], (query, results)
                assert results[0]["rrf_score"] > 0

            limited = await rag.retrieve_relevant_chunks(
                db=db,
                query_embedding=semantic_vector,
                query_text="gRPC",
                source_type=source_type,
                top_k=4,
                max_cosine_distance=0.1,
            )
            assert limited and all(row["cosine_distance"] <= 0.1 for row in limited)
            assert all("gRPC" not in row["content"] for row in limited)

            api_result = await search_session_rag_chunks(
                str(uuid.uuid4()),
                RagSearchRequest(query="gRPC", source_type=source_type),
                db,
            )
            assert "gRPC" in api_result["results"][0]["content"]

            # The same lexical + vector ranking must work without a DB session.
            rag._IN_MEMORY_CHUNKS.extend(stored_chunks)
            fallback = await rag.retrieve_relevant_chunks(
                db=None,  # type: ignore[arg-type]
                query_embedding=semantic_vector,
                query_text="gRPC",
                source_type=source_type,
                top_k=1,
            )
            assert fallback and "gRPC" in fallback[0]["content"]

            semantic_fallback = await rag.retrieve_relevant_chunks(
                db=None,  # type: ignore[arg-type]
                query_embedding=semantic_vector,
                query_text="unrelated semantic question",
                source_type=source_type,
                top_k=1,
            )
            assert semantic_fallback and "REST request interface" in semantic_fallback[0]["content"]

    finally:
        if is_db_online():
            async with AsyncSessionLocal() as cleanup_db:
                await cleanup_db.execute(
                    delete(DocumentChunk).where(DocumentChunk.source_type == source_type)
                )
                await cleanup_db.commit()
        rag._IN_MEMORY_CHUNKS[:] = [
            chunk for chunk in rag._IN_MEMORY_CHUNKS if chunk.source_type != source_type
        ]
        settings.EMBEDDING_PROVIDER = previous_provider
        await close_db()


def test_hybrid_rag() -> None:
    asyncio.run(run_hybrid_rag_test())


if __name__ == "__main__":
    test_hybrid_rag()
    print("[PASS] HNSW + GIN indexes and PostgreSQL/in-memory hybrid RAG")
