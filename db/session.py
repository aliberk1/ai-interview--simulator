import logging
from typing import AsyncGenerator
from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.pool import NullPool
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from config import settings
from db.models import Base

logger = logging.getLogger(__name__)

_DB_ONLINE: bool = False


def is_db_online() -> bool:
    """Veritabanı bağlantısının aktif olup olmadığını döndürür."""
    return _DB_ONLINE


def build_database_url() -> str:
    """DATABASE_URL tanımlıysa onu, değilse POSTGRES_* bileşenlerinden asyncpg URL'sini üretir."""
    if settings.DATABASE_URL:
        return settings.DATABASE_URL
    return URL.create(
        "postgresql+asyncpg",
        username=settings.POSTGRES_USER,
        password=settings.POSTGRES_PASSWORD,
        host=settings.POSTGRES_HOST,
        port=settings.POSTGRES_PORT,
        database=settings.POSTGRES_DB,
    ).render_as_string(hide_password=False)


_pool_options = (
    {"poolclass": NullPool}
    if settings.APP_ENV == "test"
    else {
        "pool_size": settings.DB_POOL_SIZE,
        "max_overflow": settings.DB_MAX_OVERFLOW,
        "pool_timeout": settings.DB_POOL_TIMEOUT,
        "pool_recycle": settings.DB_POOL_RECYCLE,
    }
)

engine: AsyncEngine = create_async_engine(
    build_database_url(),
    echo=settings.DB_ECHO,
    pool_pre_ping=True,
    **_pool_options,
    connect_args={
        "server_settings": {
            "application_name": "ai_interview_simulator",
        },
        "command_timeout": 60,
    },
    future=True,
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def init_db() -> None:
    """Geliştirmede şemayı oluşturur; üretimde migration sonrası bağlantıyı doğrular."""
    global _DB_ONLINE
    try:
        if settings.APP_ENV == "production":
            if not await check_db_health():
                raise RuntimeError("PostgreSQL/pgvector is unavailable after migration")
            return
        async with engine.begin() as conn:
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            await conn.execute(text('CREATE EXTENSION IF NOT EXISTS "uuid-ossp"'))
            await conn.run_sync(Base.metadata.create_all)
            # create_all mevcut tablolara sonradan eklenen indeksleri kurmaz.
            await conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_document_chunks_embedding_hnsw "
                    "ON document_chunks USING hnsw (embedding vector_cosine_ops)"
                )
            )
            await conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_document_chunks_content_fts "
                    "ON document_chunks USING gin (to_tsvector('simple'::regconfig, content))"
                )
            )
        _DB_ONLINE = True
        logger.info(
            "Veritabanı (%s:%s/%s) ve pgvector eklentisi başarıyla başlatıldı.",
            settings.POSTGRES_HOST,
            settings.POSTGRES_PORT,
            settings.POSTGRES_DB,
        )
    except Exception as exc:
        _DB_ONLINE = False
        logger.warning(
            "Veritabanı başlatılırken bağlantı kurulamadı (`docker compose up -d` çalıştığından emin olun): %s",
            exc,
        )
        if settings.APP_ENV == "production":
            raise


async def check_db_health() -> bool:
    """Veritabanı bağlantısının ve pgvector eklentisinin aktif olup olmadığını kontrol eder."""
    global _DB_ONLINE
    try:
        async with engine.connect() as conn:
            result = await conn.execute(
                text("SELECT extname FROM pg_extension WHERE extname = 'vector'")
            )
            _DB_ONLINE = result.scalar_one_or_none() == "vector"
            return _DB_ONLINE
    except Exception:
        _DB_ONLINE = False
        return False


async def close_db() -> None:
    """Veritabanı bağlantı havuzunu güvenli bir şekilde kapatır."""
    await engine.dispose()
    logger.info("Veritabanı bağlantıları kapatıldı.")


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency injection için asenkron veritabanı oturumu sağlar."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
