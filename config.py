from functools import lru_cache
from typing import List
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Uygulama ortam değişkenleri ve yapılandırma ayarları."""

    # Uygulama Ayarları
    APP_NAME: str = "Autonomous AI Interview Simulator"
    APP_ENV: str = "development"
    CORS_ORIGINS: List[str] = ["*"]

    # Veritabanı Ayarları (PostgreSQL + asyncpg + pgvector)
    POSTGRES_USER: str = "postgres"
    POSTGRES_PASSWORD: str = "postgres"
    POSTGRES_HOST: str = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_DB: str = "interview_simulator"
    DATABASE_URL: str = (
        "postgresql+asyncpg://postgres:postgres@localhost:5432/interview_simulator"
    )
    DB_ECHO: bool = False
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    DB_POOL_TIMEOUT: int = 30
    DB_POOL_RECYCLE: int = 1800

    # OpenAI / Gemini / LLM & Embedding Ayarları
    LLM_PROVIDER: str = "openai"
    OPENAI_API_KEY: str = ""
    OPENAI_MODEL: str = "gpt-4o-mini"
    OPENAI_EMBEDDING_MODEL: str = "text-embedding-3-small"
    OPENAI_BASE_URL: str = "https://api.openai.com/v1"
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-2.5-flash"
    EMBEDDING_DIMENSION: int = 1536

    # Özgeçmiş (PDF/CV) Yükleme & RAG Chunking Ayarları
    CHUNK_SIZE: int = 800
    CHUNK_OVERLAP: int = 150
    MAX_RESUME_FILE_SIZE_MB: int = 10

    # ElevenLabs TTS API Ayarları
    ELEVENLABS_API_KEY: str = ""
    ELEVENLABS_VOICE_ID: str = "21m00Tcm4TlvDq8ikWAM"
    ELEVENLABS_MODEL_ID: str = "eleven_turbo_v2_5"
    ELEVENLABS_BASE_URL: str = "https://api.elevenlabs.io/v1"

    # HeyGen Video/Avatar Stream API Ayarları
    HEYGEN_API_KEY: str = ""
    HEYGEN_AVATAR_ID: str = "default_avatar_id"
    HEYGEN_BASE_URL: str = "https://api.heygen.com/v1"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
