import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncGenerator, Dict
from fastapi import FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from config import settings
from db.session import check_db_health, close_db, init_db
from routers.interview import interview_websocket_endpoint, router as interview_router
from services.media_service import media_service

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
    Başlangıçta PostgreSQL + pgvector tablolarını hazırlar, kapanışta
    veritabanı ve harici HTTP (ElevenLabs/HeyGen) bağlantı havuzlarını kapatır.
    """
    logger.info("%s başlatılıyor (env=%s)...", settings.APP_NAME, settings.APP_ENV)
    await init_db()
    try:
        yield
    finally:
        await media_service.close()
        await close_db()
        logger.info("%s güvenli bir şekilde kapatıldı.", settings.APP_NAME)


app = FastAPI(
    title=settings.APP_NAME,
    version="0.1.0",
    description=(
        "LangGraph, FastAPI, WebRTC/WebSocket ve pgvector tabanlı, "
        "söz kesilebilir (interruptible) otonom mülakat simülatörü çekirdek servisi."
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

# REST ve /api/v1/interviews/... router entegrasyonu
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
    """Uygulamanın ve temel bileşenlerin çalışma durumunu döndürür."""
    db_healthy = await check_db_health()
    return {
        "status": "ok" if db_healthy else "degraded",
        "service": settings.APP_NAME,
        "environment": settings.APP_ENV,
        "database": {
            "connected": db_healthy,
            "pgvector_enabled": db_healthy,
        },
        "features": {
            "langgraph": True,
            "pgvector_rag": True,
            "interruptible_websocket": True,
            "external_tts_provider": "ElevenLabs",
            "external_avatar_provider": "HeyGen",
        },
    }
