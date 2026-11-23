-- PostgreSQL + pgvector başlangıç eklentileri
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- Bu dosya yeni veritabanında tablolar oluşmadan da çalışır. Mevcut tabloları
-- yükseltirken indeksleri ekler; yeni tablolar için ORM create_all aynı işi yapar.
DO $$
BEGIN
    IF to_regclass('public.document_chunks') IS NOT NULL THEN
        CREATE INDEX IF NOT EXISTS ix_document_chunks_embedding_hnsw
            ON public.document_chunks USING hnsw (embedding vector_cosine_ops);
        CREATE INDEX IF NOT EXISTS ix_document_chunks_content_fts
            ON public.document_chunks USING gin (to_tsvector('simple'::regconfig, content));
    END IF;
END;
$$;
