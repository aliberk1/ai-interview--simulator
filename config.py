from functools import lru_cache
from pathlib import Path
from typing import List, Literal
from pydantic_settings import BaseSettings, SettingsConfigDict

_PROJECT_ROOT = Path(__file__).resolve().parent

_PLACEHOLDER_VALUES = {
    "",
    "none",
    "mock",
    "null",
    "your-openai-api-key-here",
    "your-gemini-api-key-here",
    "your-deepgram-api-key-here",
    "your-elevenlabs-api-key-here",
    "your-heygen-api-key-here",
    "your-liveavatar-api-key-here",
}


def _is_valid_api_key(value: str) -> bool:
    """API anahtarının boş veya placeholder değer olup olmadığını kontrol eder."""
    cleaned = (value or "").strip()
    if not cleaned:
        return False
    lower = cleaned.lower()
    if lower in _PLACEHOLDER_VALUES:
        return False
    if lower.startswith("your-") and lower.endswith("-here"):
        return False
    return True


class Settings(BaseSettings):
    """Uygulama ortam değişkenleri ve yapılandırma ayarları."""

    # Uygulama Ayarları
    APP_NAME: str = "Autonomous AI Interview Simulator"
    TAVILY_API_KEY: str = ""
    DATA_RETENTION_DAYS: int = 90
    APP_ENV: str = "development"
    SANDBOX_RUNTIME: Literal["subprocess", "docker"] = "subprocess"
    SANDBOX_STRICT_DOCKER: bool = False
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

    # Çoklu Worker Oturum Yönetimi (Redis Pub/Sub) & Bellek Temizleyici (S-02)
    REDIS_URL: str = ""
    SESSION_IDLE_TTL_MINUTES: int = 45
    SESSION_GC_INTERVAL_SECONDS: int = 60

    # Oturum Maliyet & Süre Kotaları + IP Hız Sınırı (T-14)
    MAX_SESSION_DURATION_MINUTES: int = 60
    MAX_TURNS_PER_SESSION: int = 40
    MAX_TTS_CHARS_PER_SESSION: int = 25000
    MAX_LIVEAVATAR_MINUTES_PER_SESSION: int = 30
    RATE_LIMIT_REQUESTS_PER_MINUTE: int = 180

    # Ses/Video Kayıt Depolama (Yerel Disk & Opsiyonel S3/MinIO — T-12)
    STORAGE_BACKEND: Literal["local", "s3"] = "local"
    RECORDINGS_DIR: str = "./storage/recordings"
    MAX_RECORDING_SIZE_MB: int = 25
    S3_BUCKET: str = ""
    S3_ENDPOINT_URL: str = ""
    S3_ACCESS_KEY_ID: str = ""
    S3_SECRET_ACCESS_KEY: str = ""

    # OpenAI / Gemini / LLM & Embedding Ayarları
    LLM_FALLBACK_ORDER: str = ""
    LLM_COOLDOWN_SECONDS: int = 60
    GROQ_API_KEY: str = ""
    GROQ_MODEL: str = "llama-3.3-70b-versatile"
    LLM_PROVIDER: str = "openai"  # "openai", "gemini", "mock"
    EMBEDDING_PROVIDER: str = "openai"  # "openai", "gemini", "local", "deterministic", "mock"
    OPENAI_API_KEY: str = ""
    OPENAI_MODEL: str = "gpt-4o-mini"
    OPENAI_EMBEDDING_MODEL: str = "text-embedding-3-small"
    OPENAI_BASE_URL: str = "https://api.openai.com/v1"
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-2.5-flash"
    GEMINI_EMBEDDING_MODEL: str = "gemini-embedding-001"
    EMBEDDING_DIMENSION: int = 1536

    # STT (Speech-to-Text — Whisper & Deepgram) Ayarları
    STT_PROVIDER: str = "deepgram"  # "deepgram", "whisper", "mock"
    DEEPGRAM_API_KEY: str = ""
    DEEPGRAM_MODEL: str = "nova-2"
    DEEPGRAM_LANGUAGE: str = "tr"
    DEEPGRAM_BASE_URL: str = "https://api.deepgram.com/v1"
    OPENAI_WHISPER_MODEL: str = "whisper-1"
    STT_LANGUAGE: str = "tr"

    # Özgeçmiş (PDF/CV) Yükleme & RAG Chunking Ayarları
    CHUNK_SIZE: int = 800
    CHUNK_OVERLAP: int = 150
    MAX_RESUME_FILE_SIZE_MB: int = 10

    # TTS & Avatar (ElevenLabs & HeyGen) API Ayarları
    TTS_PROVIDER: str = "elevenlabs"  # "elevenlabs", "openai", "mock"
    ELEVENLABS_API_KEY: str = ""
    ELEVENLABS_VOICE_ID: str = "JBFqnCBsd6RMkjVDRZzb"
    ELEVENLABS_FEMALE_VOICE_ID: str = "EXAVITQu4vr4xnSDxMaL"  # Sarah (Doğal, profesyonel)
    ELEVENLABS_MALE_VOICE_ID: str = "JBFqnCBsd6RMkjVDRZzb"  # George (Otoriter, tok)
    ELEVENLABS_MODEL_ID: str = "eleven_turbo_v2_5"
    ELEVENLABS_BASE_URL: str = "https://api.elevenlabs.io/v1"

    # Simli streaming avatar. The default face is Anna (Trinity-2).
    SIMLI_API_KEY: str = ""
    SIMLI_FACE_ID: str = "14c60d62-6ebf-424d-b626-1f4f91c33b04"

    # LiveAvatar (HeyGen LiveAvatar LITE Mode — api.liveavatar.com)
    LIVEAVATAR_API_KEY: str = ""
    LIVEAVATAR_API_KEY_2: str = ""
    LIVEAVATAR_API_KEY_3: str = ""
    LIVEAVATAR_API_KEY_4: str = ""
    LIVEAVATAR_API_KEY_5: str = ""
    LIVEAVATAR_API_KEY_6: str = ""
    LIVEAVATAR_API_KEY_7: str = ""
    LIVEAVATAR_API_KEY_8: str = ""
    LIVEAVATAR_AVATAR_ID: str = ""
    LIVEAVATAR_BASE_URL: str = "https://api.liveavatar.com/v1"
    LIVEAVATAR_MODE: str = "LITE"
    LIVEAVATAR_IS_SANDBOX: bool = False

    # Legacy HeyGen Streaming Avatar Ayarları (Opsiyonel yedek uyumluluk)
    HEYGEN_API_KEY: str = ""
    HEYGEN_AVATAR_ID: str = "default_avatar_id"
    HEYGEN_BASE_URL: str = "https://api.heygen.com/v1"

    # Kimlik Doğrulama (Auth / RBAC) & Tek Kullanımlık Davet Linki Ayarları
    AUTH_REQUIRED: bool = False
    JWT_SECRET_KEY: str = "dev-insecure-jwt-secret-change-in-production-32b"
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 480
    INVITE_DEFAULT_TTL_HOURS: int = 72
    INVITE_BASE_URL: str = ""
    PASSWORD_RESET_TTL_MINUTES: int = 60
    ORG_INVITE_DEFAULT_TTL_HOURS: int = 168

    # Kurumsal SSO (Google Workspace & Microsoft 365 OAuth2/OIDC — P-02)
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""
    MICROSOFT_CLIENT_ID: str = ""
    MICROSOFT_CLIENT_SECRET: str = ""
    MICROSOFT_TENANT_ID: str = "common"
    OAUTH_REDIRECT_BASE_URL: str = ""

    # E-posta Otomasyonu & SMTP / Resend / SendGrid Ayarları (P-05)
    EMAIL_PROVIDER: str = "mock"  # "mock" | "smtp" | "resend" | "sendgrid"
    EMAIL_FROM_ADDRESS: str = "kariyer@ai-interview.local"
    EMAIL_FROM_NAME: str = "AI Mülakat Ekibi"
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_USE_TLS: bool = True
    RESEND_API_KEY: str = ""
    SENDGRID_API_KEY: str = ""
    EMAIL_REMINDER_SCHEDULER_ENABLED: bool = True
    EMAIL_REMINDER_INTERVAL_SECONDS: int = 300

    model_config = SettingsConfigDict(
        env_file=str(_PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    @property
    def has_openai_key(self) -> bool:
        return _is_valid_api_key(self.OPENAI_API_KEY)

    @property
    def has_gemini_key(self) -> bool:
        return _is_valid_api_key(self.GEMINI_API_KEY)

    @property
    def has_deepgram_key(self) -> bool:
        return _is_valid_api_key(self.DEEPGRAM_API_KEY)

    @property
    def has_elevenlabs_key(self) -> bool:
        return _is_valid_api_key(self.ELEVENLABS_API_KEY)

    @property
    def has_simli_key(self) -> bool:
        return _is_valid_api_key(self.SIMLI_API_KEY)

    @property
    def liveavatar_keys(self) -> tuple[str, ...]:
        """Ordered credentials. Keep the legacy HeyGen fallback only for old deployments."""
        slots = [self.LIVEAVATAR_API_KEY, *(getattr(self, f"LIVEAVATAR_API_KEY_{i}") for i in range(2, 9))]
        keys = tuple(dict.fromkeys(value.strip() for value in slots if _is_valid_api_key(value)))
        if keys:
            return keys
        if _is_valid_api_key(self.HEYGEN_API_KEY):
            return (self.HEYGEN_API_KEY.strip(),)
        return ()

    @property
    def effective_liveavatar_key(self) -> str:
        return next(iter(self.liveavatar_keys), "")

    @property
    def has_liveavatar_key(self) -> bool:
        return bool(self.effective_liveavatar_key)

    @property
    def has_heygen_key(self) -> bool:
        """Yalnızca legacy api.heygen.com (HEYGEN_API_KEY) tanımlıysa True döner."""
        return _is_valid_api_key(self.HEYGEN_API_KEY)


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
