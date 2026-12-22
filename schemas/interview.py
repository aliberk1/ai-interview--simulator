from uuid import UUID
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class CreateInterviewRequest(BaseModel):
    consent: Literal[True]
    conversation_mode: Literal["standard", "natural"] = "standard"
    natural_voice: Literal["yaz", "orkun", "marin"] = "yaz"
    duration_minutes: Optional[int] = Field(default=None, ge=3, le=120)
    interview_language: Literal["tr", "en"] = "tr"
    question_bank_id: Optional[UUID] = None
    live_minutes: int = Field(default=30, ge=3, le=120)
    candidate_name: str = Field(..., min_length=1, max_length=255)
    role_title: str = Field(default="Senior Backend Developer", max_length=255)
    interview_preset: Optional[str] = Field(
        default=None,
        description="Rol/Mülakat şablonu ID (backend_senior, system_design, frontend_fullstack, ai_ml_engineer, behavioral_leadership).",
    )
    interviewer_persona: Optional[str] = Field(
        default=None,
        description="Mülakatçı kişilik/baskı modu (supportive, standard, faang_bar_raiser).",
    )
    job_description: Optional[str] = Field(
        default=None,
        description="Opsiyonel İş İlanı (JD) metni; pgvector'e gömülür ve CV boşluk analizini besler.",
    )
    candidate_profile: Optional[Dict[str, Any]] = Field(default_factory=dict)
    resume_chunks: Optional[List[str]] = Field(
        default=None,
        description="Adayın özgeçmiş metin parçaları (pgvector RAG için).",
    )


class CreateInterviewResponse(BaseModel):
    deletion_token: str
    interview_language: Literal["tr", "en"] = "tr"
    session_id: str
    candidate_name: str
    role_title: str
    current_stage: str
    websocket_url: str
    interview_preset: str = "backend_senior"
    interviewer_persona: str = "standard"
    jd_gap_analysis: Optional[Dict[str, Any]] = None


class ResumeChunkPreview(BaseModel):
    id: Optional[str] = None
    chunk_index: int
    section: str
    page_number: int
    char_count: int
    detected_keywords: List[str] = Field(default_factory=list)
    content_preview: str


class ResumeUploadResponse(BaseModel):
    session_id: str
    filename: str
    page_count: int
    chunks_stored: int
    detected_sections: List[str]
    detected_skills: List[str]
    candidate_profile_updated: bool
    chunk_previews: List[ResumeChunkPreview]
    jd_gap_analysis: Optional[Dict[str, Any]] = None


class IngestDocumentRequest(BaseModel):
    source_type: str = Field(default="resume", max_length=64)
    content: str = Field(..., min_length=1)
    metadata: Optional[Dict[str, Any]] = Field(default_factory=dict)


class InterviewConfigRequest(BaseModel):
    interview_preset: Optional[str] = Field(default=None)
    interviewer_persona: Optional[str] = Field(default=None)
    role_title: Optional[str] = Field(default=None, max_length=255)


class JobDescriptionRequest(BaseModel):
    job_description: str = Field(..., min_length=10, description="İş ilanı metni")
    title: Optional[str] = Field(default=None, max_length=255)
    replace_existing: bool = Field(default=True)


class DifficultyConfigRequest(BaseModel):
    difficulty_mode: Optional[str] = Field(default=None, description="'auto' veya 'manual'")
    difficulty_level: Optional[str] = Field(
        default=None, description="'junior', 'mid', 'senior' veya 'staff'"
    )


class CodeRunRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=20000)
    language: str = Field(default="python", max_length=32)
    challenge_id: Optional[str] = Field(default=None, max_length=128)
    timeout_seconds: float = Field(default=3.0, ge=0.5, le=8.0)


class ReplayCoachRequest(BaseModel):
    turn_index: Optional[int] = Field(
        default=None,
        ge=1,
        description="Belirtilirse yalnızca o tur için, boşsa tüm oturum turları için koçluk üretir.",
    )
    force_refresh: bool = Field(default=False)


class RagSearchRequest(BaseModel):
    query: str = Field(..., min_length=1, description="Özgeçmiş/doküman içinde aranacak hibrit sorgu.")
    top_k: int = Field(default=4, ge=1, le=20)
    source_type: Optional[str] = Field(default="resume")
    section: Optional[str] = Field(
        default=None,
        description="Opsiyonel bölüm filtresi (örn. Experience, Skills, Projects, Education).",
    )
    max_cosine_distance: Optional[float] = Field(default=None, ge=0.0, le=2.0)


class HeyGenStartRequest(BaseModel):
    heygen_session_id: str = Field(..., min_length=1)
    sdp: Dict[str, Any] = Field(...)


class HeyGenIceRequest(BaseModel):
    heygen_session_id: str = Field(..., min_length=1)
    candidate: Dict[str, Any] = Field(...)


class HeyGenStopRequest(BaseModel):
    heygen_session_id: str = Field(..., min_length=1)


class LiveAvatarStartRequest(BaseModel):
    avatar_id: Optional[str] = Field(default=None)
    avatar_name: Optional[str] = Field(default=None)
    avatar_gender: Optional[str] = Field(default=None)
    voice_mode: Optional[str] = Field(default=None)
    voice_id: Optional[str] = Field(default=None)
    mode: Optional[str] = Field(default=None)
    is_sandbox: Optional[bool] = Field(default=None)


class VoiceConfigRequest(BaseModel):
    voice_mode: Optional[str] = Field(default="auto", description="'auto' veya 'manual'")
    voice_id: Optional[str] = Field(default=None, description="Manuel modda kullanılacak ElevenLabs Voice ID")
    avatar_id: Optional[str] = Field(default=None)
    avatar_name: Optional[str] = Field(default=None)
    avatar_gender: Optional[str] = Field(default=None)
