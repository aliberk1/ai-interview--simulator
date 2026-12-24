import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncGenerator, Dict
from fastapi import FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from config import settings
from db.rag import get_embedding_runtime_status, is_local_embedding_provider
from db.session import check_db_health, close_db, init_db
from routers.applications import router as applications_router
from routers.auth import router as auth_router
from routers.calendar import router as calendar_router
from routers.candidate_experience import router as candidate_experience_router
from routers.emails import router as emails_router
from routers.interview import interview_websocket_endpoint, router as interview_router
from routers.jobs import router as jobs_router
from routers.notifications import router as notifications_router
from routers.orgs import router as orgs_router
from routers.proctoring_audit import router as proctoring_audit_router
from routers.public_apply import router as public_apply_router
from routers.reviews import router as reviews_router
from services.email_service import email_service
from services.liveavatar_service import liveavatar_service
from services.media_service import media_service
from services.quota_service import RateLimitMiddleware
from services.session_manager import session_manager
from services import observability
from fastapi.responses import PlainTextResponse

BASE_DIR = Path(__file__).resolve().parent
FRONTEND_DIR = BASE_DIR / "frontend"
FRONTEND_DIR.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """
    FastAPI uygulama yaşam döngüsü (lifespan) yöneticisi.
    Geliştirmede PostgreSQL + pgvector tablolarını hazırlar; üretimde migration
    sonrası veritabanı bağlantısını doğrular. Kapanışta
    veritabanı ve harici HTTP (ElevenLabs/HeyGen) bağlantı havuzlarını kapatır.
    """
    if settings.APP_ENV == "production":
        observability.validate_origins(settings.CORS_ORIGINS)
        observability.configure()
        if not settings.AUTH_REQUIRED:
            raise RuntimeError("AUTH_REQUIRED must be true in production")
        if len(settings.JWT_SECRET_KEY) < 32 or settings.JWT_SECRET_KEY.startswith(
            ("dev-", "replace-")
        ):
            raise RuntimeError("Set a unique JWT_SECRET_KEY of at least 32 characters")
        if settings.POSTGRES_PASSWORD in {"postgres", "replace-with-a-long-random-password"}:
            raise RuntimeError("Set a unique POSTGRES_PASSWORD before production startup")
    logger.info("%s başlatılıyor (env=%s)...", settings.APP_NAME, settings.APP_ENV)
    await init_db()
    email_service.start_reminder_scheduler()
    session_manager.start_lifecycle_tasks()
    try:
        yield
    finally:
        await session_manager.stop_lifecycle_tasks()
        await email_service.stop_reminder_scheduler()
        await liveavatar_service.close_all()
        await media_service.close()
        await close_db()
        logger.info("%s güvenli bir şekilde kapatıldı.", settings.APP_NAME)


app = FastAPI(
    title=settings.APP_NAME,
    version="0.1.0",
    description=(
        "LangGraph, FastAPI, WebRTC/WebSocket ve pgvector tabanlı, "
        "sırayla konuşmaya dayalı otonom mülakat simülatörü çekirdek servisi."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_middleware(RateLimitMiddleware)
if settings.APP_ENV == "production":
    app.add_middleware(observability.Requests)


@app.get("/metrics", include_in_schema=False)
async def metrics():
    return PlainTextResponse(observability.metrics(), media_type="text/plain; version=0.0.4")


# REST ve /api/v1/... router entegrasyonu
app.include_router(auth_router)
app.include_router(orgs_router)
app.include_router(jobs_router)
app.include_router(applications_router)
app.include_router(emails_router)
app.include_router(notifications_router)
app.include_router(calendar_router)
app.include_router(public_apply_router)
app.include_router(reviews_router)
app.include_router(candidate_experience_router)
app.include_router(proctoring_audit_router)
app.include_router(interview_router)

# Frontend statik dosyalarını /frontend altına mount et
app.mount("/frontend", StaticFiles(directory=str(FRONTEND_DIR)), name="frontend")


@app.get("/", include_in_schema=False)
async def serve_frontend_index() -> FileResponse:
    """Ana sayfa (GET /) çağrıldığında doğrudan frontend/index.html arayüzünü sunar."""
    return FileResponse(str(FRONTEND_DIR / "index.html"))


# Doğrudan /ws/interview/{session_id} kök WebSocket rotası
@app.websocket("/ws/interview/{session_id}")
async def root_interview_websocket(websocket: WebSocket, session_id: str) -> None:
    await interview_websocket_endpoint(websocket=websocket, session_id=session_id)


@app.get("/health", tags=["system"], summary="Sistem sağlık kontrolü")
async def health_check() -> Dict[str, Any]:
    """Uygulamanın, veritabanının ve harici sağlayıcıların (live vs mock_fallback) çalışma durumunu döndürür."""
    db_healthy = await check_db_health()

    from services import llm_router

    providers = llm_router.available()
    llm_live = bool(providers)
    llm_active_provider = providers[0] if providers else "context_aware_mock_fallback"

    emb_is_local = is_local_embedding_provider(settings.EMBEDDING_PROVIDER)
    emb_live = (not emb_is_local) and (settings.has_openai_key or settings.has_gemini_key)
    emb_active_provider = (
        "deterministic_ngram"
        if emb_is_local
        else (
            "gemini"
            if (settings.EMBEDDING_PROVIDER.lower() == "gemini" and settings.has_gemini_key)
            else (
                "openai"
                if settings.has_openai_key
                else ("gemini" if settings.has_gemini_key else "deterministic_ngram_fallback")
            )
        )
    )
    emb_runtime = get_embedding_runtime_status()

    stt_live = (settings.STT_PROVIDER.lower() != "mock") and (
        settings.has_deepgram_key or settings.has_openai_key
    )
    stt_active_provider = (
        "deepgram"
        if (settings.STT_PROVIDER.lower() == "deepgram" and settings.has_deepgram_key)
        else (
            "openai_whisper"
            if settings.has_openai_key
            else ("deepgram" if settings.has_deepgram_key else "mock_fallback")
        )
    )

    tts_live = settings.TTS_PROVIDER.lower() != "mock" and settings.has_elevenlabs_key
    avatar_live = settings.has_liveavatar_key or settings.has_heygen_key
    avatar_active_provider = (
        "liveavatar"
        if settings.has_liveavatar_key
        else ("heygen" if settings.has_heygen_key else "simulated_fallback")
    )

    return {
        "status": "ok" if db_healthy else "degraded",
        "service": settings.APP_NAME,
        "environment": settings.APP_ENV,
        "database": {
            "connected": db_healthy,
            "pgvector_enabled": db_healthy,
            "mode": "live" if db_healthy else "in_memory_fallback",
        },
        "providers": {
            "llm": {
                "mode": "live" if llm_live else "mock_fallback",
                "configured_provider": settings.LLM_PROVIDER,
                "active_provider": llm_active_provider,
                "available_providers": providers,
                "provider_cooldowns_sec": llm_router.cooldowns(),
                "openai_configured": settings.has_openai_key,
                "gemini_configured": settings.has_gemini_key,
            },
            "embedding": {
                "mode": "local_deterministic"
                if emb_is_local
                else ("live" if emb_live else "mock_fallback"),
                "configured_provider": settings.EMBEDDING_PROVIDER,
                "active_provider": emb_active_provider,
                "dimension": settings.EMBEDDING_DIMENSION,
                "cache_size": emb_runtime["cache_size"],
                "provider_cooldowns_sec": emb_runtime["provider_cooldowns_sec"],
            },
            "stt": {
                "mode": "live" if stt_live else "mock_fallback",
                "configured_provider": settings.STT_PROVIDER,
                "active_provider": stt_active_provider,
                "deepgram_configured": settings.has_deepgram_key,
                "whisper_configured": settings.has_openai_key,
            },
            "tts": {
                "mode": "live" if tts_live else "mock_fallback",
                "configured_provider": settings.TTS_PROVIDER,
                "active_provider": "elevenlabs" if tts_live else "mock_pcm_fallback",
                "elevenlabs_configured": settings.has_elevenlabs_key,
            },
            "avatar": {
                "mode": "live" if avatar_live else "mock_fallback",
                "active_provider": avatar_active_provider,
                "liveavatar_configured": settings.has_liveavatar_key,
                "simli_configured": settings.has_simli_key,
                "liveavatar_mode": settings.LIVEAVATAR_MODE,
                "heygen_configured": settings.has_heygen_key,
            },
        },
        "features": {
            "langgraph": True,
            "pgvector_rag": True,
            "raise_hand": True,
            "natural_interview": settings.has_openai_key,
            "interviewer_image": (FRONTEND_DIR / "interviewer.png").is_file(),
            "session_bus": {
                "mode": "redis" if session_manager.redis_bus.is_active else "in_memory",
                "idle_ttl_minutes": settings.SESSION_IDLE_TTL_MINUTES,
            },
            "auth_rbac": {
                "required": settings.AUTH_REQUIRED,
                "roles": ["recruiter", "candidate"],
                "invite_links": True,
            },
            "external_stt_providers": ["Deepgram Nova-2", "OpenAI Whisper"],
            "external_tts_provider": "ElevenLabs",
            "external_avatar_provider": "HeyGen LiveAvatar",
        },
    }
