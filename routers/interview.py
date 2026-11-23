import asyncio
import base64
import logging
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from agents.graph import (
    finalize_interviewer_turn_state,
    prepare_turn_context,
    stream_interviewer_sentences,
)
from config import settings
from db.models import InterviewSession
from db.rag import (
    generate_query_embedding,
    list_session_document_chunks,
    retrieve_relevant_chunks,
    store_document_chunk,
    store_document_chunks_batch,
)
from db.session import get_db_session
from services.adaptive_engine import (
    apply_manual_difficulty_config,
    create_initial_adaptive_metrics,
)
from services.analytics_service import (
    build_printable_html_report,
    build_structured_json_export,
    compute_overview_analytics,
    compute_session_analytics,
)
from services.auth_service import (
    require_authenticated_if_auth_enabled,
    require_recruiter_if_auth_enabled,
)
from services.code_sandbox_service import (
    execute_code_sandboxed,
    list_coding_challenges,
)
from services.evaluation_service import generate_interview_evaluation
from services.liveavatar_service import liveavatar_service
from services.media_service import get_voice_catalog, media_service
from services.preset_and_jd_service import (
    analyze_job_description,
    chunk_job_description_text,
    compute_cv_jd_gap_analysis,
    extract_tech_keywords_extended,
    get_preset_and_persona_catalog,
    resolve_interview_preset,
    resolve_interviewer_persona,
)
from services.replay_coaching_service import (
    build_session_replay_payload,
    generate_full_session_coaching,
    generate_turn_coaching,
)
from services.resume_service import (
    chunk_resume_text,
    extract_candidate_highlights,
    extract_text_from_pdf_bytes,
)
from services.session_manager import ActiveSessionContext, session_manager

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/interviews", tags=["interviews"])


class CreateInterviewRequest(BaseModel):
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


@router.post(
    "/{session_id}/stt/transcribe",
    summary="Ses dosyası veya base64 ses verisini Deepgram Nova-2 / OpenAI Whisper / Mock STT ile metne çevirir",
)
async def transcribe_session_audio_stt(
    session_id: str,
    file: Optional[UploadFile] = File(
        default=None, description="Yüklenecek ses dosyası (webm, wav, mp3, ogg vb.)"
    ),
    audio_base64: Optional[str] = Form(
        default=None, description="Alternatif olarak base64 kodlanmış ses verisi"
    ),
    mime_type: str = Form(default="audio/webm"),
    language: Optional[str] = Form(default=None),
    fallback_transcript: Optional[str] = Form(default=None),
) -> Dict[str, Any]:
    """
    Ses verisini (`UploadFile` veya `audio_base64`) asenkron olarak
    `media_service.transcribe_audio_stt` üzerinden metne dönüştürür.
    Deepgram veya OpenAI API anahtarı boşsa ya da hata verirse çökmeden mock fallback döndürür.
    """
    audio_bytes = b""
    resolved_mime = mime_type

    if file is not None:
        audio_bytes = await file.read()
        if file.content_type:
            resolved_mime = file.content_type
    elif audio_base64:
        try:
            clean_b64 = audio_base64.split(",", 1)[-1].strip()
            audio_bytes = base64.b64decode(clean_b64)
        except Exception as exc:
            logger.warning("Base64 ses çözme uyarısı (fallback devam ediyor): %s", exc)
            audio_bytes = b""

    result = await media_service.transcribe_audio_stt(
        audio_bytes=audio_bytes,
        mime_type=resolved_mime,
        language=language,
        fallback_transcript=fallback_transcript,
    )
    return {
        "session_id": session_id,
        **result,
    }


@router.post(
    "",
    response_model=CreateInterviewResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Yeni bir otonom mülakat oturumu başlatır",
    dependencies=[Depends(require_authenticated_if_auth_enabled)],
)
async def create_interview_session(
    payload: CreateInterviewRequest,
    db: AsyncSession = Depends(get_db_session),
) -> CreateInterviewResponse:
    """
    Yeni bir mülakat oturumu oluşturur, LangGraph başlangıç durumunu hazırlar
    ve varsa özgeçmiş parçalarını pgvector'e kaydeder.
    """
    session_uuid = uuid.uuid4()
    session_id = str(session_uuid)

    profile_payload: Dict[str, Any] = dict(payload.candidate_profile or {})
    preset = resolve_interview_preset(
        payload.interview_preset or profile_payload.get("interview_preset")
    )
    persona = resolve_interviewer_persona(
        payload.interviewer_persona or profile_payload.get("interviewer_persona")
    )
    profile_payload["interview_preset"] = preset["id"]
    profile_payload["interview_preset_name"] = preset["name"]
    profile_payload["interviewer_persona"] = persona["id"]
    profile_payload["interviewer_persona_name"] = persona["name"]
    profile_payload["adaptive_metrics"] = create_initial_adaptive_metrics(
        role_title=payload.role_title,
        preset_id=preset["id"],
        persona_id=persona["id"],
        difficulty_mode=str(profile_payload.get("difficulty_mode") or "auto"),
        explicit_level=profile_payload.get("difficulty_level"),
    )

    if payload.resume_chunks:
        initial_cv_skills = extract_tech_keywords_extended("\n".join(payload.resume_chunks))
        existing_skills = list(profile_payload.get("detected_skills") or [])
        for sk in initial_cv_skills:
            if sk.lower() not in {s.lower() for s in existing_skills}:
                existing_skills.append(sk)
        if existing_skills:
            profile_payload["detected_skills"] = existing_skills

    jd_text = (payload.job_description or profile_payload.get("job_description_text") or "").strip()
    jd_gap_analysis: Optional[Dict[str, Any]] = None
    jd_chunks_payload: List[Dict[str, Any]] = []
    if jd_text:
        jd_analysis = analyze_job_description(jd_text, title=payload.role_title)
        jd_gap_analysis = compute_cv_jd_gap_analysis(
            cv_skills=list(profile_payload.get("detected_skills") or []),
            jd_analysis=jd_analysis,
            cv_text_hints="\n".join(payload.resume_chunks or []),
        )
        profile_payload["job_description_text"] = jd_analysis["raw_text"]
        profile_payload["jd_analysis"] = jd_analysis
        profile_payload["jd_gap_analysis"] = jd_gap_analysis
        jd_chunks_payload = chunk_job_description_text(jd_text, title=payload.role_title)

    ctx = await session_manager.get_or_create_session(
        session_id=session_id,
        candidate_name=payload.candidate_name,
        role_title=payload.role_title,
        candidate_profile=profile_payload,
    )

    try:
        db_session = InterviewSession(
            id=session_uuid,
            candidate_name=payload.candidate_name,
            role_title=payload.role_title,
            current_stage=ctx.state.get("current_stage", "introduction"),
            state_snapshot={
                "candidate_profile": profile_payload,
                "turn_count": 0,
            },
        )
        db.add(db_session)
        await db.commit()
    except Exception as exc:
        logger.warning(
            "Veritabanı oturum kaydı atlandı (bellek içi oturum aktif): %s", exc
        )

    if payload.resume_chunks:
        batch_payload = [
            {
                "content": chunk_text.strip(),
                "metadata_json": {
                    "section": "General",
                    "chunk_index": idx,
                    "source": "initial_payload",
                },
            }
            for idx, chunk_text in enumerate(payload.resume_chunks)
            if chunk_text and chunk_text.strip()
        ]
        if batch_payload:
            await store_document_chunks_batch(
                db=db,
                chunks=batch_payload,
                session_id=session_uuid,
                source_type="resume",
                replace_existing_source=False,
            )

    if jd_chunks_payload:
        await store_document_chunks_batch(
            db=db,
            chunks=jd_chunks_payload,
            session_id=session_uuid,
            source_type="job_description",
            replace_existing_source=True,
        )

    await session_manager.persist_session_snapshot(session_id=session_id)

    return CreateInterviewResponse(
        session_id=session_id,
        candidate_name=payload.candidate_name,
        role_title=payload.role_title,
        current_stage=ctx.state.get("current_stage", "introduction"),
        websocket_url=f"/ws/interview/{session_id}",
        interview_preset=preset["id"],
        interviewer_persona=persona["id"],
        jd_gap_analysis=jd_gap_analysis,
    )


@router.get(
    "",
    summary="Geçmiş ve aktif mülakat oturumlarını listeler",
    dependencies=[Depends(require_recruiter_if_auth_enabled)],
)
async def list_interview_sessions(
    limit: int = Query(default=20, ge=1, le=100),
) -> Dict[str, Any]:
    sessions = await session_manager.list_sessions(limit=limit)
    return {
        "total": len(sessions),
        "sessions": sessions,
    }


@router.get(
    "/{session_id}/history",
    summary="Kayıtlı bir mülakat oturumunu ve tüm diyalog geçmişini geri yükler",
    dependencies=[Depends(require_recruiter_if_auth_enabled)],
)
async def get_interview_history(session_id: str) -> Dict[str, Any]:
    restored = await session_manager.restore_session_history(session_id=session_id)
    if restored is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Belirtilen session_id için kayıtlı mülakat oturumu bulunamadı.",
        )
    return restored


@router.get(
    "/{session_id}/state",
    summary="Aktif mülakat oturumunun güncel LangGraph durumunu döndürür",
    dependencies=[Depends(require_authenticated_if_auth_enabled)],
)
async def get_interview_state(session_id: str) -> Dict[str, Any]:
    ctx = await session_manager.get_or_create_session(session_id=session_id)
    state = ctx.state
    return {
        "session_id": session_id,
        "candidate_name": state.get("candidate_name"),
        "role_title": state.get("role_title"),
        "current_stage": state.get("current_stage"),
        "is_interrupted": state.get("is_interrupted", False),
        "interrupted_partial_response": state.get("interrupted_partial_response"),
        "interruption_count": state.get("interruption_count", 0),
        "turn_count": state.get("turn_count", 0),
        "last_interviewer_response": state.get("last_interviewer_response", ""),
        "candidate_profile": state.get("candidate_profile", {}),
        "rag_context": state.get("rag_context", []),
        "message_count": len(state.get("messages", [])),
    }


@router.post(
    "/{session_id}/report",
    summary="Mülakat oturumu için 5 boyutlu otonom değerlendirme & puanlama raporu (Scorecard) üretir",
    dependencies=[Depends(require_recruiter_if_auth_enabled)],
)
async def create_interview_report(
    session_id: str,
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    ctx = await session_manager.get_or_create_session(session_id=session_id)
    report = await generate_interview_evaluation(ctx.state)

    async with ctx.lock:
        profile = dict(ctx.state.get("candidate_profile") or {})
        profile["evaluation_report"] = report
        ctx.state["candidate_profile"] = profile

    await session_manager.persist_session_snapshot(session_id=session_id)

    # Veritabanı aktifse değerlendirme raporunu state_snapshot içine kaydet
    try:
        session_uuid = uuid.UUID(session_id)
        stmt = select(InterviewSession).where(InterviewSession.id == session_uuid)
        res = await db.execute(stmt)
        db_session = res.scalar_one_or_none()
        if db_session is not None:
            snapshot = dict(db_session.state_snapshot or {})
            snapshot["evaluation_report"] = report
            snapshot["turn_count"] = ctx.state.get("turn_count", 0)
            db_session.state_snapshot = snapshot
            db_session.current_stage = ctx.state.get("current_stage", db_session.current_stage)
            await db.commit()
    except Exception as exc:
        logger.debug("Değerlendirme raporu DB kaydı atlandı (bellek içi önbellek aktif): %s", exc)

    return report


@router.get(
    "/{session_id}/report",
    summary="Mülakat değerlendirme raporunu döndürür (yoksa otomatik üretir)",
    dependencies=[Depends(require_recruiter_if_auth_enabled)],
)
async def get_interview_report(
    session_id: str,
    regenerate: bool = Query(default=False),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    ctx = await session_manager.get_or_create_session(session_id=session_id)
    existing = (ctx.state.get("candidate_profile") or {}).get("evaluation_report")
    if existing and not regenerate:
        return existing
    return await create_interview_report(session_id=session_id, db=db)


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


async def _forward_liveavatar_event_to_ws(
    interview_session_id: str, event: Dict[str, Any]
) -> None:
    """LiveAvatar LITE WebSocket olaylarını (speak_started/ended/interrupted) tarayıcıya aktarır."""
    ctx = session_manager._sessions.get(interview_session_id)
    ev_type = str(event.get("type") or event.get("event_type") or "").strip()
    if not ev_type:
        return
    await session_manager.send_json_safe(
        interview_session_id,
        {
            "type": "liveavatar_event",
            "session_id": interview_session_id,
            "turn_id": ctx.current_turn_id if ctx else None,
            "event_type": ev_type,
            "event_id": event.get("event_id") or event.get("source_event_id"),
            "state": event.get("state"),
        },
    )


@router.get(
    "/presets",
    summary="Rol/mülakat şablonları (Backend, System Design, Full-Stack, AI/LLM, Behavioral) ve mülakatçı kişilik modları kataloğunu döndürür",
)
async def list_interview_presets() -> Dict[str, Any]:
    return get_preset_and_persona_catalog()


@router.post(
    "/{session_id}/config",
    summary="Aktif mülakat oturumunun rol şablonunu ve mülakatçı kişilik/baskı modunu canlı günceller",
    dependencies=[Depends(require_recruiter_if_auth_enabled)],
)
async def update_session_interview_config(
    session_id: str,
    payload: InterviewConfigRequest,
) -> Dict[str, Any]:
    ctx = await session_manager.get_or_create_session(session_id=session_id)
    async with ctx.lock:
        profile = dict(ctx.state.get("candidate_profile") or {})
        preset = resolve_interview_preset(
            payload.interview_preset or profile.get("interview_preset")
        )
        persona = resolve_interviewer_persona(
            payload.interviewer_persona or profile.get("interviewer_persona")
        )
        profile["interview_preset"] = preset["id"]
        profile["interview_preset_name"] = preset["name"]
        profile["interviewer_persona"] = persona["id"]
        profile["interviewer_persona_name"] = persona["name"]
        ctx.state["candidate_profile"] = profile
        if payload.role_title and payload.role_title.strip():
            ctx.state["role_title"] = payload.role_title.strip()

    await session_manager.persist_session_snapshot(session_id=session_id)
    result = {
        "session_id": session_id,
        "role_title": ctx.state.get("role_title", preset["default_role_title"]),
        "interview_preset": preset["id"],
        "interview_preset_name": preset["name"],
        "interviewer_persona": persona["id"],
        "interviewer_persona_name": persona["name"],
        "persona_badge": persona["badge"],
    }
    await session_manager.send_json_safe(
        session_id,
        {"type": "interview_config_updated", **result},
    )
    return result


@router.post(
    "/{session_id}/job-description",
    summary="Oturuma İş İlanı (JD) ekler, pgvector'e gömer ve CV ↔ JD boşluk analizini hesaplar",
    dependencies=[Depends(require_recruiter_if_auth_enabled)],
)
async def upload_session_job_description(
    session_id: str,
    payload: JobDescriptionRequest,
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        session_uuid = uuid.UUID(session_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Geçersiz session_id UUID formatı.",
        ) from exc

    ctx = await session_manager.get_or_create_session(session_id=session_id)
    jd_title = (payload.title or ctx.state.get("role_title") or "İş İlanı").strip()
    jd_analysis = analyze_job_description(payload.job_description, title=jd_title)
    jd_chunks = chunk_job_description_text(payload.job_description, title=jd_title)

    stored_records = []
    if jd_chunks:
        stored_records = await store_document_chunks_batch(
            db=db,
            chunks=jd_chunks,
            session_id=session_uuid,
            source_type="job_description",
            replace_existing_source=payload.replace_existing,
        )

    async with ctx.lock:
        profile = dict(ctx.state.get("candidate_profile") or {})
        cv_skills = list(
            profile.get("detected_skills")
            or profile.get("retrieved_competencies")
            or []
        )
        cv_hint = str(profile.get("summary_preview") or "")
        gap_analysis = compute_cv_jd_gap_analysis(
            cv_skills=cv_skills,
            jd_analysis=jd_analysis,
            cv_text_hints=cv_hint,
        )
        profile["job_description_text"] = jd_analysis["raw_text"]
        profile["jd_analysis"] = jd_analysis
        profile["jd_gap_analysis"] = gap_analysis
        ctx.state["candidate_profile"] = profile

    await session_manager.persist_session_snapshot(session_id=session_id)
    response_body = {
        "session_id": session_id,
        "chunks_stored": len(stored_records) if stored_records else len(jd_chunks),
        "jd_analysis": jd_analysis,
        "gap_analysis": gap_analysis,
    }
    await session_manager.send_json_safe(
        session_id,
        {
            "type": "jd_gap_updated",
            "session_id": session_id,
            "gap_analysis": gap_analysis,
            "chunks_stored": response_body["chunks_stored"],
        },
    )
    return response_body


@router.get(
    "/{session_id}/gap-analysis",
    summary="Oturum için güncel CV ↔ İş İlanı (JD) boşluk analizini döndürür",
)
async def get_session_gap_analysis(session_id: str) -> Dict[str, Any]:
    ctx = await session_manager.get_or_create_session(session_id=session_id)
    profile = ctx.state.get("candidate_profile") or {}
    jd_analysis = profile.get("jd_analysis")
    if isinstance(jd_analysis, dict) and jd_analysis.get("raw_text"):
        cv_skills = list(
            profile.get("detected_skills")
            or profile.get("retrieved_competencies")
            or []
        )
        gap = compute_cv_jd_gap_analysis(
            cv_skills=cv_skills,
            jd_analysis=jd_analysis,
            cv_text_hints=str(profile.get("summary_preview") or ""),
        )
        profile["jd_gap_analysis"] = gap
        return {
            "session_id": session_id,
            "has_jd": True,
            "jd_analysis": jd_analysis,
            "gap_analysis": gap,
        }
    return {
        "session_id": session_id,
        "has_jd": False,
        "jd_analysis": None,
        "gap_analysis": {
            "has_jd": False,
            "has_cv": bool(profile.get("detected_skills")),
            "match_score": 0,
            "match_level": "İlan Bekleniyor",
            "matched_skills": [],
            "missing_must_have_skills": [],
            "missing_nice_to_have_skills": [],
            "extra_cv_skills": list(profile.get("detected_skills") or [])[:12],
            "probe_questions": [],
            "summary": "Boşluk analizi için oturuma bir İş İlanı (JD) metni ekleyin.",
        },
    }


@router.get(
    "/{session_id}/progress",
    summary="Oturumun canlı adaptif zorluk, aşama ilerlemesi ve konu kapsamı özetini döndürür",
)
async def get_session_adaptive_progress(session_id: str) -> Dict[str, Any]:
    ctx = await session_manager.get_or_create_session(session_id=session_id)
    profile = ctx.state.get("candidate_profile") or {}
    adaptive = profile.get("adaptive_metrics") or create_initial_adaptive_metrics(
        role_title=ctx.state.get("role_title"),
        preset_id=profile.get("interview_preset"),
        persona_id=profile.get("interviewer_persona"),
        current_stage=ctx.state.get("current_stage", "introduction"),
        turn_count=int(ctx.state.get("turn_count") or 0),
    )
    return {
        "session_id": session_id,
        "current_stage": ctx.state.get("current_stage", "introduction"),
        "turn_count": int(ctx.state.get("turn_count") or 0),
        "adaptive_metrics": adaptive,
    }


@router.post(
    "/{session_id}/difficulty",
    summary="Aktif oturumun zorluk modunu (auto/manual) veya zorluk seviyesini canlı günceller",
    dependencies=[Depends(require_recruiter_if_auth_enabled)],
)
async def update_session_difficulty(
    session_id: str,
    payload: DifficultyConfigRequest,
) -> Dict[str, Any]:
    ctx = await session_manager.get_or_create_session(session_id=session_id)
    async with ctx.lock:
        profile = dict(ctx.state.get("candidate_profile") or {})
        updated = apply_manual_difficulty_config(
            profile.get("adaptive_metrics"),
            difficulty_mode=payload.difficulty_mode,
            difficulty_level=payload.difficulty_level,
            role_title=ctx.state.get("role_title"),
            preset_id=profile.get("interview_preset"),
            persona_id=profile.get("interviewer_persona"),
            current_stage=ctx.state.get("current_stage", "introduction"),
            turn_count=int(ctx.state.get("turn_count") or 0),
        )
        profile["adaptive_metrics"] = updated
        ctx.state["candidate_profile"] = profile

    await session_manager.persist_session_snapshot(session_id=session_id)
    await session_manager.send_json_safe(
        session_id,
        {
            "type": "adaptive_progress_update",
            "session_id": session_id,
            "current_stage": ctx.state.get("current_stage", "introduction"),
            "turn_count": int(ctx.state.get("turn_count") or 0),
            "adaptive_metrics": updated,
        },
    )
    return {
        "session_id": session_id,
        "adaptive_metrics": updated,
    }


@router.get(
    "/analytics/overview",
    summary="Tüm geçmiş ve aktif mülakat oturumlarının KPI, 5 boyutlu ortalama, TTFB ve kıyaslama analitiğini döndürür",
    dependencies=[Depends(require_recruiter_if_auth_enabled)],
)
async def get_interviews_analytics_overview(
    limit: int = Query(default=30, ge=1, le=100),
) -> Dict[str, Any]:
    sessions = await session_manager.list_sessions(limit=limit)
    detailed = await session_manager.get_all_session_records(limit=limit)
    return compute_overview_analytics(sessions=sessions, detailed_records=detailed)


@router.get(
    "/{session_id}/analytics",
    summary="Tek bir mülakat oturumunun TTFB (min/avg/p95), barge-in oranı, derinlik yörüngesi ve replay zaman çizelgesini döndürür",
    dependencies=[Depends(require_recruiter_if_auth_enabled)],
)
async def get_single_session_analytics(session_id: str) -> Dict[str, Any]:
    record = await session_manager.restore_session_history(session_id)
    if record is None:
        ctx = await session_manager.get_or_create_session(session_id=session_id)
        record = session_manager._build_snapshot_record(ctx)
    return compute_session_analytics(record)


@router.get(
    "/{session_id}/report/export",
    summary="Mülakat değerlendirme raporunu JSON, Markdown veya yazdırılabilir HTML (PDF) formatında dışa aktarır",
    dependencies=[Depends(require_recruiter_if_auth_enabled)],
)
async def export_interview_report(
    session_id: str,
    format: str = Query(default="json", pattern="^(json|markdown|md|html)$"),
) -> Any:
    ctx = await session_manager.get_or_create_session(session_id=session_id)
    profile = dict(ctx.state.get("candidate_profile") or {})
    report = profile.get("evaluation_report")
    if not isinstance(report, dict) or not report.get("dimensions"):
        report = await generate_interview_evaluation(ctx.state)
        async with ctx.lock:
            prof = dict(ctx.state.get("candidate_profile") or {})
            prof["evaluation_report"] = report
            ctx.state["candidate_profile"] = prof
        await session_manager.persist_session_snapshot(session_id=session_id)

    record = session_manager._build_snapshot_record(ctx)
    session_analytics = compute_session_analytics(record)
    short_id = session_id[:8]
    fmt = format.lower().strip()

    if fmt in ("markdown", "md"):
        md_content = report.get("markdown_report") or ""
        return PlainTextResponse(
            content=md_content,
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="interview-report-{short_id}.md"'
            },
        )

    if fmt == "html":
        html_content = build_printable_html_report(report, session_analytics)
        return HTMLResponse(
            content=html_content,
            headers={
                "Content-Disposition": f'inline; filename="interview-report-{short_id}.html"'
            },
        )

    bundle = build_structured_json_export(report, session_analytics, record)
    return JSONResponse(
        content=bundle,
        headers={
            "Content-Disposition": f'attachment; filename="interview-report-{short_id}.json"'
        },
    )


@router.get(
    "/{session_id}/replay",
    summary="Mülakat oturumunun tur bazlı Tekrar Oynatma (Session Replay) zaman çizelgesini ve önbellekli koçluk kayıtlarını döndürür",
    dependencies=[Depends(require_recruiter_if_auth_enabled)],
)
async def get_session_replay(session_id: str) -> Dict[str, Any]:
    record = await session_manager.restore_session_history(session_id)
    if record is None:
        ctx = await session_manager.get_or_create_session(session_id=session_id)
        record = session_manager._build_snapshot_record(ctx)
    return build_session_replay_payload(record)


@router.post(
    "/{session_id}/replay/coach",
    summary="Belirli bir tur veya tüm oturum için 'Bu soruya daha güçlü nasıl yanıt verilebilirdi?' yapay zeka koçluk geri bildirimi üretir",
    dependencies=[Depends(require_recruiter_if_auth_enabled)],
)
async def coach_session_replay(
    session_id: str,
    payload: ReplayCoachRequest = ReplayCoachRequest(),
) -> Dict[str, Any]:
    record = await session_manager.restore_session_history(session_id)
    ctx = await session_manager.get_or_create_session(session_id=session_id)
    if record is None:
        record = session_manager._build_snapshot_record(ctx)

    if payload.turn_index is not None:
        try:
            coaching = await generate_turn_coaching(
                record=record,
                turn_index=payload.turn_index,
                force_refresh=payload.force_refresh,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
            ) from exc

        async with ctx.lock:
            profile = dict(ctx.state.get("candidate_profile") or {})
            cache_map = dict(profile.get("turn_coaching") or {})
            cache_map[str(payload.turn_index)] = coaching
            profile["turn_coaching"] = cache_map
            ctx.state["candidate_profile"] = profile
        await session_manager.persist_session_snapshot(session_id=session_id)
        return {
            "session_id": session_id,
            "mode": "single_turn",
            "coaching": coaching,
        }

    full_res = await generate_full_session_coaching(
        record=record,
        force_refresh=payload.force_refresh,
    )
    async with ctx.lock:
        profile = dict(ctx.state.get("candidate_profile") or {})
        cache_map = dict(profile.get("turn_coaching") or {})
        cache_map.update(full_res["turn_coaching"])
        profile["turn_coaching"] = cache_map
        profile["coaching_action_plan"] = full_res["action_plan"]
        ctx.state["candidate_profile"] = profile
    await session_manager.persist_session_snapshot(session_id=session_id)
    return {
        "mode": "full_session",
        **full_res,
    }


@router.get(
    "/challenges",
    summary="Canlı kodlama sandbox'ı için hazır teknik görevleri ve Python/JavaScript başlangıç şablonlarını döndürür",
)
async def get_coding_challenges_catalog(
    preset_id: Optional[str] = Query(default=None),
) -> Dict[str, Any]:
    challenges = list_coding_challenges(preset_id=preset_id)
    return {
        "total": len(challenges),
        "challenges": challenges,
    }


@router.post(
    "/{session_id}/code/run",
    summary="Adayın kodunu izole ve zaman aşımı korumalı sandbox'ta çalıştırır, varsa görev birim testlerini koşar",
)
async def run_session_code_sandbox(
    session_id: str,
    payload: CodeRunRequest,
) -> Dict[str, Any]:
    ctx = await session_manager.get_or_create_session(session_id=session_id)
    result = await execute_code_sandboxed(
        code=payload.code,
        language=payload.language,
        challenge_id=payload.challenge_id,
        timeout_seconds=payload.timeout_seconds,
    )
    async with ctx.lock:
        profile = dict(ctx.state.get("candidate_profile") or {})
        profile["latest_code_execution"] = result
        ctx.state["candidate_profile"] = profile

    await session_manager.send_json_safe(
        session_id,
        {
            "type": "code_execution_result",
            "session_id": session_id,
            **result,
        },
    )
    return {
        "session_id": session_id,
        **result,
    }


@router.get(
    "/tts/voices",
    summary="ElevenLabs çok dilli (TR) hazır ses kataloğunu ve otomatik cinsiyet eşleştirme varsayılanlarını döndürür",
)
async def list_tts_voices() -> Dict[str, Any]:
    return get_voice_catalog()


@router.post(
    "/{session_id}/voice",
    summary="Aktif mülakat oturumunun ses tonu ve avatar-ses otomatik eşleştirme ayarını canlı günceller",
)
async def update_session_voice_config(
    session_id: str,
    payload: VoiceConfigRequest,
) -> Dict[str, Any]:
    ctx = await session_manager.get_or_create_session(session_id=session_id)
    avatar_name = payload.avatar_name
    avatar_gender = payload.avatar_gender
    if payload.avatar_id and not (avatar_name or "").strip():
        meta = liveavatar_service.get_avatar_metadata(
            avatar_id=payload.avatar_id,
            fallback_name=avatar_name,
            fallback_gender=avatar_gender,
        )
        avatar_name = meta["name"] or avatar_name
        avatar_gender = meta["gender"] if meta["gender"] != "unknown" else avatar_gender

    async with ctx.lock:
        resolved = ctx.apply_voice_config(
            voice_mode=payload.voice_mode,
            voice_id=payload.voice_id,
            avatar_id=payload.avatar_id,
            avatar_name=avatar_name,
            avatar_gender=avatar_gender,
        )

    await session_manager.send_json_safe(
        session_id,
        {
            "type": "voice_config_updated",
            "session_id": session_id,
            **resolved,
        },
    )
    return {"session_id": session_id, **resolved}


@router.get(
    "/liveavatar/avatars",
    summary="HeyGen LiveAvatar hesabında kullanılabilir avatarları listeler",
)
async def list_liveavatar_avatars(
    page_size: int = Query(default=24, ge=1, le=50),
) -> Dict[str, Any]:
    return await liveavatar_service.list_avatars(page_size=page_size)


@router.post(
    "/{session_id}/avatar/liveavatar/start",
    summary="HeyGen LiveAvatar (LITE Mode + LiveKit) canlı oturumunu başlatır",
)
async def start_liveavatar_session(
    session_id: str,
    payload: Optional[LiveAvatarStartRequest] = None,
) -> Dict[str, Any]:
    ctx = await session_manager.get_or_create_session(session_id=session_id)
    req = payload or LiveAvatarStartRequest()
    result = await liveavatar_service.start_session(
        interview_session_id=session_id,
        avatar_id=req.avatar_id,
        mode=req.mode,
        is_sandbox=req.is_sandbox,
        event_callback=_forward_liveavatar_event_to_ws,
        avatar_name=req.avatar_name,
        avatar_gender=req.avatar_gender,
    )
    async with ctx.lock:
        prof = dict(ctx.state.get("candidate_profile") or {})
        if result.get("liveavatar_session_id"):
            prof["liveavatar_session_id"] = result["liveavatar_session_id"]
        if result.get("avatar_id"):
            prof["liveavatar_avatar_id"] = result.get("avatar_id")
        ctx.state["candidate_profile"] = prof

        resolved_voice = ctx.apply_voice_config(
            voice_mode=req.voice_mode,
            voice_id=req.voice_id,
            avatar_id=result.get("avatar_id") or req.avatar_id,
            avatar_name=result.get("avatar_name") or req.avatar_name,
            avatar_gender=result.get("avatar_gender") or req.avatar_gender,
        )

    await session_manager.send_json_safe(
        session_id,
        {
            "type": "voice_config_updated",
            "session_id": session_id,
            **resolved_voice,
        },
    )

    return {
        "session_id": session_id,
        **result,
        "resolved_voice_id": resolved_voice["voice_id"],
        "resolved_voice_name": resolved_voice["voice_name"],
        "voice_mode": resolved_voice["voice_mode"],
        "avatar_gender": resolved_voice["avatar_gender"],
    }


@router.post(
    "/{session_id}/avatar/liveavatar/stop",
    summary="Aktif HeyGen LiveAvatar oturumunu ve kredi kullanımını güvenli şekilde kapatır",
)
async def stop_liveavatar_session(session_id: str) -> Dict[str, Any]:
    result = await liveavatar_service.stop_session(interview_session_id=session_id)
    return {"session_id": session_id, **result}


@router.post(
    "/{session_id}/avatar/webrtc/new",
    summary="HeyGen Interactive Avatar WebRTC oturumu oluşturur (SDP offer & ICE sunucuları)",
)
async def create_avatar_webrtc_session(
    session_id: str,
    quality: str = Query(default="medium"),
    avatar_id: Optional[str] = Query(default=None),
) -> Dict[str, Any]:
    ctx = await session_manager.get_or_create_session(session_id=session_id)
    result = await media_service.create_heygen_streaming_session(
        quality=quality, avatar_id=avatar_id
    )
    if result.get("heygen_session_id"):
        async with ctx.lock:
            prof = dict(ctx.state.get("candidate_profile") or {})
            prof["heygen_session_id"] = result["heygen_session_id"]
            ctx.state["candidate_profile"] = prof
    return {"session_id": session_id, **result}


@router.post(
    "/{session_id}/avatar/webrtc/start",
    summary="Tarayıcı SDP Answer'ını HeyGen WebRTC oturumuna iletir",
)
async def start_avatar_webrtc_session(
    session_id: str,
    payload: HeyGenStartRequest,
) -> Dict[str, Any]:
    res = await media_service.start_heygen_streaming_session(
        heygen_session_id=payload.heygen_session_id,
        sdp_answer=payload.sdp,
    )
    return {"session_id": session_id, **res}


@router.post(
    "/{session_id}/avatar/webrtc/ice",
    summary="Tarayıcı WebRTC ICE adayını HeyGen'e iletir",
)
async def submit_avatar_webrtc_ice(
    session_id: str,
    payload: HeyGenIceRequest,
) -> Dict[str, Any]:
    res = await media_service.submit_heygen_ice_candidate(
        heygen_session_id=payload.heygen_session_id,
        candidate=payload.candidate,
    )
    return {"session_id": session_id, **res}


@router.post(
    "/{session_id}/avatar/webrtc/stop",
    summary="Aktif HeyGen WebRTC oturumunu kapatır",
)
async def stop_avatar_webrtc_session(
    session_id: str,
    payload: HeyGenStopRequest,
) -> Dict[str, Any]:
    res = await media_service.close_heygen_streaming_session(
        heygen_session_id=payload.heygen_session_id
    )
    return {"session_id": session_id, **res}


@router.post(
    "/{session_id}/documents",
    status_code=status.HTTP_201_CREATED,
    summary="Mülakat oturumu için pgvector RAG doküman parçası ekler",
)
async def add_session_document(
    session_id: str,
    payload: IngestDocumentRequest,
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        session_uuid = uuid.UUID(session_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Geçersiz session_id UUID formatı.",
        ) from exc

    chunk = await store_document_chunk(
        db=db,
        content=payload.content,
        session_id=session_uuid,
        source_type=payload.source_type,
        metadata_json=payload.metadata,
    )
    return {
        "id": str(chunk.id),
        "session_id": session_id,
        "source_type": chunk.source_type,
    }


@router.get(
    "/{session_id}/documents",
    summary="Oturuma ait pgvector tablosundaki tüm doküman/CV parçalarını listeler",
)
async def get_session_documents(
    session_id: str,
    source_type: Optional[str] = Query(default=None),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        session_uuid = uuid.UUID(session_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Geçersiz session_id UUID formatı.",
        ) from exc

    chunks = await list_session_document_chunks(
        db=db,
        session_id=session_uuid,
        source_type=source_type,
    )
    return {
        "session_id": session_id,
        "total_chunks": len(chunks),
        "chunks": chunks,
    }


@router.post(
    "/{session_id}/resume/upload",
    response_model=ResumeUploadResponse,
    status_code=status.HTTP_201_CREATED,
    summary="PDF formatında özgeçmiş (CV) yükler, anlamlı parçalara böler ve pgvector'e kaydeder",
)
async def upload_candidate_resume_pdf(
    session_id: str,
    file: UploadFile = File(..., description="Yüklenecek PDF özgeçmiş dosyası"),
    chunk_size: int = Form(default=settings.CHUNK_SIZE, ge=150, le=4000),
    chunk_overlap: int = Form(default=settings.CHUNK_OVERLAP, ge=0, le=1000),
    replace_existing: bool = Form(default=True),
    db: AsyncSession = Depends(get_db_session),
) -> ResumeUploadResponse:
    """
    Adayın PDF özgeçmişini asenkron olarak okur, bölüm başlıklarına (`Experience`, `Skills`, `Projects`, `Education`)
    duyarlı semantik parçalara (`ResumeChunk`) ayırır, vektör embedding'lerini üreterek `pgvector` veritabanına
    toplu (`batch`) kaydeder ve LangGraph `candidate_profile` durumunu günceller.
    """
    try:
        session_uuid = uuid.UUID(session_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Geçersiz session_id UUID formatı.",
        ) from exc

    filename = (file.filename or "resume.pdf").strip()
    content_type = (file.content_type or "").lower()
    if not filename.lower().endswith(".pdf") and content_type not in (
        "application/pdf",
        "application/x-pdf",
        "binary/octet-stream",
        "application/octet-stream",
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Sadece PDF (.pdf) formatındaki özgeçmiş dosyaları desteklenmektedir.",
        )

    pdf_bytes = await file.read()
    max_bytes = settings.MAX_RESUME_FILE_SIZE_MB * 1024 * 1024
    if len(pdf_bytes) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"PDF dosya boyutu maksimum sınırı ({settings.MAX_RESUME_FILE_SIZE_MB} MB) aşıyor.",
        )

    try:
        pages = await extract_text_from_pdf_bytes(pdf_bytes)
        resume_chunks = await chunk_resume_text(
            pages=pages,
            filename=filename,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.exception("PDF ayrıştırma hatası: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"PDF özgeçmiş işlenirken hata oluştu: {exc}",
        ) from exc

    if not resume_chunks:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="PDF içerisinden anlamlı metin parçası (chunk) üretilemedi.",
        )

    highlights = extract_candidate_highlights(
        pages=pages,
        chunks=resume_chunks,
        filename=filename,
    )

    # Aktif bellek içi LangGraph oturumunun candidate_profile durumunu zenginleştir
    ctx = await session_manager.get_or_create_session(session_id=session_id)
    recomputed_gap: Optional[Dict[str, Any]] = None
    full_cv_text = "\n".join(p.text for p in pages)
    extended_cv_skills = extract_tech_keywords_extended(full_cv_text)
    merged_skills = list(highlights["detected_skills"])
    for sk in extended_cv_skills:
        if sk.lower() not in {s.lower() for s in merged_skills}:
            merged_skills.append(sk)
    highlights["detected_skills"] = merged_skills

    async with ctx.lock:
        existing_profile = dict(ctx.state.get("candidate_profile") or {})
        existing_profile.update(highlights)
        jd_analysis = existing_profile.get("jd_analysis")
        if isinstance(jd_analysis, dict) and jd_analysis.get("raw_text"):
            recomputed_gap = compute_cv_jd_gap_analysis(
                cv_skills=merged_skills,
                jd_analysis=jd_analysis,
                cv_text_hints=full_cv_text,
            )
            existing_profile["jd_gap_analysis"] = recomputed_gap
        ctx.state["candidate_profile"] = existing_profile

    stored_records = []
    try:
        # Oturum kaydı veritabanında yoksa FK hatası almamak için oluştur veya güncelle
        stmt = select(InterviewSession).where(InterviewSession.id == session_uuid)
        result = await db.execute(stmt)
        db_session = result.scalar_one_or_none()
        if db_session is None:
            db_session = InterviewSession(
                id=session_uuid,
                candidate_name=ctx.state.get("candidate_name", "Aday"),
                role_title=ctx.state.get("role_title", "Senior Backend Developer"),
                current_stage=ctx.state.get("current_stage", "introduction"),
                state_snapshot={
                    "candidate_profile": ctx.state.get("candidate_profile", {}),
                    "turn_count": ctx.state.get("turn_count", 0),
                },
            )
            db.add(db_session)
            await db.flush()
        else:
            snapshot = dict(db_session.state_snapshot or {})
            snapshot["candidate_profile"] = ctx.state.get("candidate_profile", {})
            db_session.state_snapshot = snapshot

        stored_records = await store_document_chunks_batch(
            db=db,
            chunks=[c.to_dict() for c in resume_chunks],
            session_id=session_uuid,
            source_type="resume",
            replace_existing_source=replace_existing,
        )
    except Exception as exc:
        logger.warning(
            "pgvector veritabanına toplu özgeçmiş kaydı yapılamadı (bellek içi profil güncellendi): %s",
            exc,
        )

    previews: List[ResumeChunkPreview] = []
    for idx, r_chunk in enumerate(resume_chunks[:10]):
        db_id = str(stored_records[idx].id) if idx < len(stored_records) else None
        previews.append(
            ResumeChunkPreview(
                id=db_id,
                chunk_index=r_chunk.chunk_index,
                section=r_chunk.section,
                page_number=r_chunk.page_number,
                char_count=len(r_chunk.raw_text),
                detected_keywords=r_chunk.metadata_json.get("detected_keywords", []),
                content_preview=r_chunk.content[:240],
            )
        )

    if recomputed_gap is not None:
        await session_manager.send_json_safe(
            session_id,
            {
                "type": "jd_gap_updated",
                "session_id": session_id,
                "gap_analysis": recomputed_gap,
            },
        )
    await session_manager.persist_session_snapshot(session_id=session_id)

    return ResumeUploadResponse(
        session_id=session_id,
        filename=filename,
        page_count=len(pages),
        chunks_stored=len(stored_records) if stored_records else len(resume_chunks),
        detected_sections=highlights["detected_sections"],
        detected_skills=highlights["detected_skills"],
        candidate_profile_updated=True,
        chunk_previews=previews,
        jd_gap_analysis=recomputed_gap,
    )


@router.post(
    "/{session_id}/rag/search",
    summary="Yüklenen özgeçmiş ve dokümanlarda hibrit vektör ve tam metin araması yapar",
)
async def search_session_rag_chunks(
    session_id: str,
    payload: RagSearchRequest,
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        session_uuid = uuid.UUID(session_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Geçersiz session_id UUID formatı.",
        ) from exc

    query_embedding = await generate_query_embedding(payload.query)
    matches = await retrieve_relevant_chunks(
        db=db,
        query_embedding=query_embedding,
        query_text=payload.query,
        session_id=session_uuid,
        source_type=payload.source_type,
        section=payload.section,
        top_k=payload.top_k,
        max_cosine_distance=payload.max_cosine_distance,
    )

    return {
        "session_id": session_id,
        "query": payload.query,
        "top_k": payload.top_k,
        "source_type": payload.source_type,
        "section": payload.section,
        "results_count": len(matches),
        "results": matches,
    }


async def _stream_interviewer_turn(
    ctx: ActiveSessionContext,
    user_text: str,
    was_interrupted: bool,
    partial_previous: Optional[str],
) -> None:
    """
    Ultra-Düşük Gecikmeli Streaming LLM → Cümle Bazlı Paralel TTS Hattı:
    1. `prepare_turn_context` ile LangGraph interrupt kurtarma + pgvector RAG bağlamını hazırlar.
    2. Üretici (Producer) görev LLM'den gelen tokenları `SentenceStreamSplitter` ile cümlelere böler.
    3. Tüketici (Consumer) döngüsü 1. cümle oluştuğu milisaniyede ElevenLabs TTS akışını başlatır,
       2. ve sonraki cümleler LLM'den paralel akarken zaman/kelime ofsetlerini monotonik olarak
       tek bir kesintisiz zaman çizelgesinde birleştirir.
    Kullanıcı söz kestiğinde (`asyncio.CancelledError` veya `cancel_event`) hem LLM hem TTS anında durur.
    """
    session_id = ctx.session_id
    turn_id = ctx.next_turn_id()
    turn_started_perf = time.perf_counter()
    heygen_task: Optional[asyncio.Task[Any]] = None
    producer_task: Optional[asyncio.Task[Any]] = None

    try:
        async with ctx.lock:
            prepared_state, system_prompt, current_stage, next_turn_count = (
                await prepare_turn_context(
                    state=ctx.state,
                    user_input=user_text,
                    is_interrupted=was_interrupted,
                    interrupted_partial_response=partial_previous,
                )
            )
            # Ara RAG ve interrupt recovery durumunu hemen oturuma yansıt
            ctx.state = prepared_state

        adaptive_snapshot = (prepared_state.get("candidate_profile") or {}).get("adaptive_metrics")
        if isinstance(adaptive_snapshot, dict):
            await session_manager.send_json_safe(
                session_id,
                {
                    "type": "adaptive_progress_update",
                    "session_id": session_id,
                    "turn_id": turn_id,
                    "current_stage": current_stage,
                    "turn_count": next_turn_count,
                    "adaptive_metrics": adaptive_snapshot,
                },
            )

        sentence_queue: asyncio.Queue[Optional[Tuple[int, str]]] = asyncio.Queue()

        async def _produce_sentences() -> None:
            sent_idx = 0
            try:
                async for sentence in stream_interviewer_sentences(
                    prepared_state=prepared_state,
                    system_prompt=system_prompt,
                    next_stage=current_stage,
                    cancel_event=ctx.cancel_event,
                ):
                    if ctx.cancel_event.is_set():
                        break
                    clean_sentence = (sentence or "").strip()
                    if clean_sentence:
                        await sentence_queue.put((sent_idx, clean_sentence))
                        sent_idx += 1
            finally:
                await sentence_queue.put(None)

        producer_task = asyncio.create_task(
            _produce_sentences(), name=f"llm-sentence-producer-{session_id}-{turn_id}"
        )

        sentences_received: List[str] = []
        all_word_timings: List[Dict[str, Any]] = []
        sync_source = "mock_tts"
        is_mock_stream = True
        heygen_has_live_stream = False
        liveavatar_active = liveavatar_service.has_active_session(session_id)
        resolved_voice_info = ctx.resolve_effective_voice_info()
        active_voice_id = resolved_voice_info["voice_id"]
        liveavatar_direct_pcm_sent = False
        liveavatar_client_pcm_bridge_used = False
        global_chunk_index = 0
        cumulative_word_offset = 0
        cumulative_time_offset_ms = 0
        ttfb_ms: Optional[int] = None

        while True:
            item = await sentence_queue.get()
            if item is None or ctx.cancel_event.is_set():
                break

            sentence_idx, sentence_text = item
            sentences_received.append(sentence_text)
            full_text_so_far = " ".join(sentences_received)
            ctx.current_turn_full_text = full_text_so_far
            sentence_words = sentence_text.split()
            all_words_so_far = full_text_so_far.split()
            word_weights_so_far = media_service.compute_word_weights(full_text_so_far)

            if sentence_idx == 0:
                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "interviewer_text_start",
                        "session_id": session_id,
                        "turn_id": turn_id,
                        "stage": current_stage,
                        "text": full_text_so_far,
                        "words": all_words_so_far,
                        "word_weights": word_weights_so_far,
                        "streaming_sentences": True,
                        "liveavatar_active": liveavatar_active,
                        "voice_id": active_voice_id,
                        "voice_name": resolved_voice_info["voice_name"],
                        "voice_mode": resolved_voice_info["voice_mode"],
                        "turn_count": next_turn_count,
                        "interruption_count": prepared_state.get("interruption_count", 0),
                        "adaptive_metrics": adaptive_snapshot,
                    },
                )

                # LiveAvatar LITE aktifse doğrudan PCM WebSocket akışı kullanılır;
                # aksi halde yalnızca gerçekten başlatılmış legacy HeyGen WebRTC oturumu varsa çağrılır
                if liveavatar_active:
                    la_sess = liveavatar_service.get_session(session_id)
                    heygen_info = {
                        "status": "streaming_lite",
                        "provider": "liveavatar",
                        "session_id": la_sess.liveavatar_session_id if la_sess else session_id,
                        "avatar_id": la_sess.avatar_id if la_sess else "",
                        "mode": la_sess.mode if la_sess else "LITE",
                        "is_mock": False,
                    }
                    heygen_has_live_stream = True
                else:
                    legacy_heygen_sid = (ctx.state.get("candidate_profile") or {}).get(
                        "heygen_session_id"
                    )
                    if (
                        settings.has_heygen_key
                        and legacy_heygen_sid
                        and not str(legacy_heygen_sid).startswith("sim-heygen-")
                    ):
                        heygen_task = asyncio.create_task(
                            media_service.trigger_heygen_avatar_task(
                                session_id=str(legacy_heygen_sid),
                                text=sentence_text,
                                cancel_event=ctx.cancel_event,
                            ),
                            name=f"heygen-sync-{session_id}-{turn_id}",
                        )
                        heygen_info = await heygen_task
                        heygen_task = None
                        heygen_has_live_stream = not bool(heygen_info.get("is_mock", True))
                    else:
                        heygen_info = {
                            "status": "local_svg_lip_sync",
                            "provider": "local_svg",
                            "session_id": session_id,
                            "is_mock": True,
                        }
                        heygen_has_live_stream = False

                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "avatar_stream_sync",
                        "session_id": session_id,
                        "turn_id": turn_id,
                        "heygen": heygen_info,
                        "heygen_has_live_stream": heygen_has_live_stream,
                        "liveavatar_active": liveavatar_active,
                    },
                )
            else:
                # 2. ve sonraki cümleler geldikçe istemci zaman çizelgesini kesintisiz genişlet
                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "interviewer_text_append",
                        "session_id": session_id,
                        "turn_id": turn_id,
                        "sentence_index": sentence_idx,
                        "sentence_text": sentence_text,
                        "text": full_text_so_far,
                        "words": all_words_so_far,
                        "word_weights": word_weights_so_far,
                    },
                )
                if heygen_has_live_stream and not liveavatar_active:
                    legacy_heygen_sid = (ctx.state.get("candidate_profile") or {}).get(
                        "heygen_session_id"
                    )
                    if legacy_heygen_sid and not str(legacy_heygen_sid).startswith("sim-heygen-"):
                        heygen_task = asyncio.create_task(
                            media_service.trigger_heygen_avatar_task(
                                session_id=str(legacy_heygen_sid),
                                text=sentence_text,
                                cancel_event=ctx.cancel_event,
                            ),
                            name=f"heygen-sync-{session_id}-{turn_id}-s{sentence_idx}",
                        )
                        await heygen_task
                        heygen_task = None

            # Bu cümle için ElevenLabs zaman damgalı TTS akışını üret ve monotonik ofsetle birleştir
            sentence_max_end_ms = cumulative_time_offset_ms
            sentence_words_emitted = 0
            requested_tts_format = "pcm_24000" if liveavatar_active else "mp3_44100_128"

            async for tts_chunk in media_service.stream_tts_with_sync(
                text=sentence_text,
                voice_id=active_voice_id,
                cancel_event=ctx.cancel_event,
                output_format=requested_tts_format,
            ):
                if ctx.cancel_event.is_set():
                    break

                if ttfb_ms is None:
                    ttfb_ms = int(round((time.perf_counter() - turn_started_perf) * 1000))

                sync_source = tts_chunk.sync_source
                is_mock_stream = tts_chunk.is_mock

                adjusted_timings: List[Dict[str, Any]] = []
                for wt in tts_chunk.word_timings:
                    adj_start = int(wt["start_ms"]) + cumulative_time_offset_ms
                    adj_end = int(wt["end_ms"]) + cumulative_time_offset_ms
                    adj_idx = int(wt["index"]) + cumulative_word_offset
                    adjusted = {
                        "index": adj_idx,
                        "word": wt["word"],
                        "start_ms": adj_start,
                        "end_ms": max(adj_start + 40, adj_end),
                    }
                    adjusted_timings.append(adjusted)
                    all_word_timings.append(adjusted)
                    sentence_max_end_ms = max(sentence_max_end_ms, adjusted["end_ms"])
                    sentence_words_emitted += 1

                # Kümülatif spoken_progress (önceki cümleler + bu cümlenin söylenen kısmı)
                prev_prefix = " ".join(sentences_received[:-1]).strip()
                chunk_progress = (tts_chunk.spoken_progress or "").strip()
                combined_progress = (
                    f"{prev_prefix} {chunk_progress}".strip()
                    if prev_prefix and chunk_progress
                    else (chunk_progress or prev_prefix)
                )
                if combined_progress and not ctx.client_spoken_text:
                    ctx.partial_spoken_text = combined_progress

                routed_to_liveavatar = False
                needs_client_pcm_bridge = False

                if liveavatar_active and not tts_chunk.is_mock:
                    if tts_chunk.mime_type.startswith("audio/pcm"):
                        if tts_chunk.audio_bytes:
                            sent_ok = await liveavatar_service.send_audio_chunk(
                                interview_session_id=session_id,
                                pcm_bytes=tts_chunk.audio_bytes,
                                event_id=turn_id,
                            )
                            if sent_ok:
                                liveavatar_direct_pcm_sent = True
                                routed_to_liveavatar = True
                        else:
                            routed_to_liveavatar = liveavatar_direct_pcm_sent
                    else:
                        # ElevenLabs MP3 fallback (ör. Free/Starter plan): tarayıcı Web Audio 24kHz PCM'e çevirip iletecek
                        needs_client_pcm_bridge = True
                        liveavatar_client_pcm_bridge_used = True

                audio_b64 = (
                    ""
                    if routed_to_liveavatar
                    else (
                        media_service.encode_audio_chunk_base64(tts_chunk.audio_bytes)
                        if tts_chunk.audio_bytes
                        else ""
                    )
                )

                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "tts_audio_chunk",
                        "session_id": session_id,
                        "turn_id": turn_id,
                        "sentence_index": sentence_idx,
                        "chunk_index": global_chunk_index,
                        "audio_base64": audio_b64,
                        "audio_mime_type": tts_chunk.mime_type,
                        "is_mock": tts_chunk.is_mock,
                        "sync_source": "liveavatar_pcm_sync" if routed_to_liveavatar else tts_chunk.sync_source,
                        "routed_to_liveavatar": routed_to_liveavatar,
                        "liveavatar_client_pcm_bridge": needs_client_pcm_bridge,
                        "word_timings": adjusted_timings,
                        "spoken_progress": combined_progress or ctx.partial_spoken_text,
                        "ttfb_ms": ttfb_ms if global_chunk_index == 0 else None,
                    },
                )
                global_chunk_index += 1

            # Sonraki cümle için kümülatif kelime ve zaman ofsetlerini ilerlet
            cumulative_word_offset += max(len(sentence_words), sentence_words_emitted)
            if sentence_max_end_ms > cumulative_time_offset_ms:
                cumulative_time_offset_ms = sentence_max_end_ms + 90
            else:
                sent_weights = media_service.compute_word_weights(sentence_text)
                est_sent_ms = sent_weights[-1]["estimated_end_ms"] if sent_weights else 600
                cumulative_time_offset_ms += est_sent_ms + 90

        if producer_task is not None and not producer_task.done():
            await producer_task
        producer_task = None

        if not ctx.cancel_event.is_set():
            if liveavatar_direct_pcm_sent:
                await liveavatar_service.end_speak(
                    interview_session_id=session_id,
                    event_id=turn_id,
                )

            full_response_text = " ".join(sentences_received).strip()
            final_words = full_response_text.split()
            final_word_weights = media_service.compute_word_weights(full_response_text)
            total_duration_ms = (
                all_word_timings[-1]["end_ms"]
                if all_word_timings
                else (final_word_weights[-1]["estimated_end_ms"] if final_word_weights else 0)
            )

            async with ctx.lock:
                ctx.state = finalize_interviewer_turn_state(
                    prepared_state=prepared_state,
                    full_response_text=full_response_text,
                    next_stage=current_stage,
                    turn_count=next_turn_count,
                )
                prof_tel = dict(ctx.state.get("candidate_profile") or {})
                tel_list = list(prof_tel.get("turn_telemetry") or [])
                adapt_snap = prof_tel.get("adaptive_metrics") or {}
                tel_list.append(
                    {
                        "turn_id": turn_id,
                        "turn_count": next_turn_count,
                        "stage": current_stage,
                        "ttfb_ms": ttfb_ms or 0,
                        "total_duration_ms": total_duration_ms,
                        "sentences_count": len(sentences_received),
                        "was_interrupted": bool(was_interrupted),
                        "voice_name": resolved_voice_info["voice_name"],
                        "difficulty_level": adapt_snap.get("difficulty_level"),
                        "depth_score": adapt_snap.get("last_turn_depth_score"),
                    }
                )
                prof_tel["turn_telemetry"] = tel_list[-50:]
                ctx.state["candidate_profile"] = prof_tel
            ctx.current_turn_full_text = full_response_text

            # Oturum durumunu ve tur kaydını asenkron olarak veritabanı/arşive kaydet
            await session_manager.persist_session_snapshot(
                session_id=session_id,
                user_text=user_text,
                interviewer_text=full_response_text,
                was_interrupted=was_interrupted,
                interrupted_partial=partial_previous,
            )

            await session_manager.send_json_safe(
                session_id,
                {
                    "type": "interviewer_turn_complete",
                    "session_id": session_id,
                    "turn_id": turn_id,
                    "stage": current_stage,
                    "text": full_response_text,
                    "words": final_words,
                    "sync_source": "liveavatar_pcm_sync" if liveavatar_direct_pcm_sent else sync_source,
                    "is_mock": is_mock_stream,
                    "routed_to_liveavatar": liveavatar_direct_pcm_sent,
                    "liveavatar_client_pcm_bridge": liveavatar_client_pcm_bridge_used,
                    "word_timings": all_word_timings,
                    "word_weights": final_word_weights,
                    "total_duration_ms": total_duration_ms,
                    "sentences_count": len(sentences_received),
                    "ttfb_ms": ttfb_ms or 0,
                    "voice_id": active_voice_id,
                    "voice_name": resolved_voice_info["voice_name"],
                    "voice_mode": resolved_voice_info["voice_mode"],
                },
            )

    except asyncio.CancelledError:
        if producer_task is not None and not producer_task.done():
            producer_task.cancel()
        if heygen_task is not None and not heygen_task.done():
            heygen_task.cancel()
        await session_manager.send_json_safe(
            session_id,
            {
                "type": "interviewer_interrupted",
                "session_id": session_id,
                "turn_id": turn_id,
                "partial_spoken_text": ctx.client_spoken_text or ctx.partial_spoken_text,
                "playback_ms": ctx.client_playback_ms,
            },
        )
        raise
    except Exception as exc:
        if producer_task is not None and not producer_task.done():
            producer_task.cancel()
        if heygen_task is not None and not heygen_task.done():
            heygen_task.cancel()
        logger.exception("[Session %s] Yanıt akışı sırasında hata: %s", session_id, exc)
        await session_manager.send_json_safe(
            session_id,
            {
                "type": "error",
                "session_id": session_id,
                "turn_id": turn_id,
                "detail": str(exc),
            },
        )


@router.websocket("/ws/interview/{session_id}")
async def interview_websocket_endpoint(
    websocket: WebSocket,
    session_id: str,
) -> None:
    """
    WebRTC/WebSocket üzerinden gelen gerçek zamanlı aday ses/metin, istemci oynatma
    senkronizasyonu (`playback_state`) ve VAD (Voice Activity Detection) sinyallerini
    yöneten, söz kesilme (interruptible / barge-in) destekli asenkron uç nokta.

    Desteklenen istemci mesaj tipleri:
    - `{"type": "interrupt"}` veya `{"type": "vad_speech_start"}`:
      Mülakatçının aktif konuşmasını (TTS & HeyGen) anında keser.
    - `{"type": "playback_state", "turn_id": "...", "status": "playing"|"progress"|"ended", ...}`:
      Tarayıcı Master Audio Clock oynatma konumunu ve gerçekte duyulan son kelimeyi senkronlar.
    - `{"type": "candidate_input", "text": "..."}`:
      Adayın konuşma metnini (STT çıktısı) LangGraph'a iletir; eğer mülakatçı o sırada
      konuşuyorsa önce otomatik olarak sözünü keser ve yeni yanıt görevini başlatır.
    - `{"type": "webrtc_signal", "sdp": "...", "candidate": "..."}`:
      WebRTC sinyalizasyon (SDP/ICE) paketlerini işler ve onaylar.
    """
    ctx = await session_manager.connect_websocket(session_id, websocket)

    await session_manager.send_json_safe(
        session_id,
        {
            "type": "session_connected",
            "session_id": session_id,
            "current_stage": ctx.state.get("current_stage", "introduction"),
        },
    )

    try:
        while True:
            message = await websocket.receive_json()
            msg_type = message.get("type", "")

            if msg_type == "playback_state":
                session_manager.update_client_playback_state(
                    session_id=session_id,
                    turn_id=message.get("turn_id"),
                    status=str(message.get("status") or ""),
                    playback_ms=message.get("playback_ms"),
                    spoken_text=message.get("spoken_text"),
                )

            elif msg_type in ("interrupt", "vad_speech_start"):
                client_spoken = (message.get("client_spoken_text") or "").strip() or None
                playback_ms = message.get("playback_ms")
                partial = await session_manager.cancel_active_response(
                    session_id=session_id,
                    reason=msg_type,
                    client_spoken_text=client_spoken,
                    playback_ms=playback_ms,
                )
                barge_in_text = (message.get("text") or "").strip()

                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "interrupt_acknowledged",
                        "session_id": session_id,
                        "turn_id": ctx.current_turn_id,
                        "interrupted_partial_response": partial,
                        "playback_ms": ctx.client_playback_ms,
                        "barge_in_text": barge_in_text or None,
                    },
                )

                # Eğer söz kesme sinyaliyle birlikte adayın araya girdiği metin de geldiyse
                # doğrudan LangGraph kurtarma akışını (interrupt_handler_node -> context_retrieval_node -> interviewer_llm_node) tetikle
                if barge_in_text:
                    coro = _stream_interviewer_turn(
                        ctx=ctx,
                        user_text=barge_in_text,
                        was_interrupted=True,
                        partial_previous=partial,
                    )
                    await session_manager.start_response_task(session_id, coro)

            elif msg_type == "candidate_input":
                user_text = (message.get("text") or "").strip()
                if not user_text:
                    continue

                client_spoken = (message.get("client_spoken_text") or "").strip() or None
                playback_ms = message.get("playback_ms")
                is_currently_speaking = session_manager.is_interviewer_speaking(session_id)

                partial_prev: Optional[str] = None
                if is_currently_speaking:
                    partial_prev = await session_manager.cancel_active_response(
                        session_id=session_id,
                        reason="barge_in_with_input",
                        client_spoken_text=client_spoken,
                        playback_ms=playback_ms,
                    )

                was_interrupted = bool(
                    is_currently_speaking or ctx.state.get("is_interrupted", False)
                )
                if not partial_prev:
                    partial_prev = client_spoken or ctx.state.get("interrupted_partial_response")

                coro = _stream_interviewer_turn(
                    ctx=ctx,
                    user_text=user_text,
                    was_interrupted=was_interrupted,
                    partial_previous=partial_prev,
                )
                await session_manager.start_response_task(session_id, coro)

            elif msg_type == "audio_chunk":
                transcript = media_service.normalize_technical_transcript(
                    message.get("transcript") or ""
                )
                is_final = bool(message.get("is_final", False))
                vad_triggered = bool(message.get("vad_triggered", False))
                rms_energy = float(message.get("rms_energy") or 0.0)
                audio_b64 = (message.get("audio_base64") or "").strip()
                mime_type = (message.get("mime_type") or "audio/webm").strip()
                use_server_stt = bool(message.get("use_server_stt", False))
                client_spoken = (message.get("client_spoken_text") or "").strip() or None
                playback_ms = message.get("playback_ms")
                stt_result_meta: Optional[Dict[str, Any]] = None

                # Eğer is_final=True olup tarayıcı STT transcript göndermediyse veya use_server_stt=True ise
                # sunucu tarafı Whisper / Deepgram / Mock Fallback STT servisini çalıştır
                if audio_b64 and ((is_final and not transcript) or use_server_stt):
                    try:
                        clean_b64 = audio_b64.split(",", 1)[-1].strip()
                        raw_audio_bytes = base64.b64decode(clean_b64)
                    except Exception as exc:
                        logger.warning(
                            "[Session %s] audio_chunk base64 decode uyarısı: %s",
                            session_id,
                            exc,
                        )
                        raw_audio_bytes = b""

                    stt_result_meta = await media_service.transcribe_audio_stt(
                        audio_bytes=raw_audio_bytes,
                        mime_type=mime_type,
                        language=message.get("language"),
                        fallback_transcript=transcript or message.get("fallback_transcript"),
                        cancel_event=ctx.cancel_event,
                    )
                    stt_text = (stt_result_meta.get("text") or "").strip()
                    if stt_text:
                        transcript = stt_text

                is_currently_speaking = session_manager.is_interviewer_speaking(session_id)

                if is_final and transcript:
                    partial_prev_audio: Optional[str] = None
                    if is_currently_speaking:
                        partial_prev_audio = await session_manager.cancel_active_response(
                            session_id=session_id,
                            reason="audio_chunk_barge_in",
                            client_spoken_text=client_spoken,
                            playback_ms=playback_ms,
                        )
                    was_interrupted = bool(
                        is_currently_speaking or ctx.state.get("is_interrupted", False)
                    )
                    if not partial_prev_audio:
                        partial_prev_audio = (
                            client_spoken or ctx.state.get("interrupted_partial_response")
                        )

                    if stt_result_meta is not None:
                        await session_manager.send_json_safe(
                            session_id,
                            {
                                "type": "stt_transcript_result",
                                "session_id": session_id,
                                "transcript": transcript,
                                "provider": stt_result_meta.get("provider"),
                                "is_mock": stt_result_meta.get("is_mock", True),
                            },
                        )

                    coro = _stream_interviewer_turn(
                        ctx=ctx,
                        user_text=transcript,
                        was_interrupted=was_interrupted,
                        partial_previous=partial_prev_audio,
                    )
                    await session_manager.start_response_task(session_id, coro)
                else:
                    partial_cut: Optional[str] = None
                    if vad_triggered and is_currently_speaking:
                        partial_cut = await session_manager.cancel_active_response(
                            session_id=session_id,
                            reason="audio_chunk_vad",
                            client_spoken_text=client_spoken,
                            playback_ms=playback_ms,
                        )
                        await session_manager.send_json_safe(
                            session_id,
                            {
                                "type": "interrupt_acknowledged",
                                "session_id": session_id,
                                "turn_id": ctx.current_turn_id,
                                "interrupted_partial_response": partial_cut,
                                "playback_ms": ctx.client_playback_ms,
                                "barge_in_text": transcript or None,
                            },
                        )

                    await session_manager.send_json_safe(
                        session_id,
                        {
                            "type": "audio_chunk_ack",
                            "session_id": session_id,
                            "bytes_received": len(audio_b64),
                            "rms_energy": round(rms_energy, 4),
                            "vad_triggered": vad_triggered,
                            "interrupted_partial_response": partial_cut,
                            "stt": stt_result_meta,
                        },
                    )

            elif msg_type == "code_submission":
                code_text = (message.get("code") or "").strip()
                language = (message.get("language") or "python").strip()
                notes = (message.get("notes") or "").strip()
                challenge_id = (message.get("challenge_id") or "").strip() or None
                should_run_tests = bool(message.get("run_tests", bool(challenge_id)))
                execution_result = message.get("execution_result")
                if not code_text:
                    continue

                if (
                    should_run_tests
                    and not isinstance(execution_result, dict)
                    and language.lower() in ("python", "py", "javascript", "js", "typescript", "ts")
                ):
                    execution_result = await execute_code_sandboxed(
                        code=code_text,
                        language=language,
                        challenge_id=challenge_id,
                    )
                    await session_manager.send_json_safe(
                        session_id,
                        {
                            "type": "code_execution_result",
                            "session_id": session_id,
                            **execution_result,
                        },
                    )

                submission = {
                    "language": language,
                    "code": code_text,
                    "notes": notes,
                    "challenge_id": challenge_id,
                    "line_count": len(code_text.splitlines()),
                    "execution_result": execution_result if isinstance(execution_result, dict) else None,
                }
                async with ctx.lock:
                    profile = dict(ctx.state.get("candidate_profile") or {})
                    history_list = list(profile.get("code_submissions") or [])
                    history_list.append(submission)
                    profile["latest_code_submission"] = submission
                    profile["code_submissions"] = history_list[-10:]
                    if isinstance(execution_result, dict):
                        profile["latest_code_execution"] = execution_result
                    ctx.state["candidate_profile"] = profile

                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "code_submission_ack",
                        "session_id": session_id,
                        "language": language,
                        "challenge_id": challenge_id,
                        "line_count": submission["line_count"],
                        "execution_summary": (
                            execution_result.get("summary")
                            if isinstance(execution_result, dict)
                            else None
                        ),
                    },
                )

                is_currently_speaking = session_manager.is_interviewer_speaking(session_id)
                partial_prev_code: Optional[str] = None
                if is_currently_speaking:
                    partial_prev_code = await session_manager.cancel_active_response(
                        session_id=session_id, reason="code_submission_barge_in"
                    )

                exec_summary_line = (
                    f"\n[SANDBOX TEST SONUCU]: {execution_result.get('summary')}"
                    if isinstance(execution_result, dict) and execution_result.get("summary")
                    else ""
                )
                code_prompt = (
                    f"[CANLI KOD GÖNDERİMİ - {language} | {submission['line_count']} satır]\n"
                    f"{code_text[:1500]}"
                    + (f"\nNot: {notes}" if notes else "")
                    + exec_summary_line
                )
                coro = _stream_interviewer_turn(
                    ctx=ctx,
                    user_text=code_prompt,
                    was_interrupted=bool(is_currently_speaking),
                    partial_previous=partial_prev_code,
                )
                await session_manager.start_response_task(session_id, coro)

            elif msg_type == "liveavatar_pcm_push":
                # İstemci Web Audio köprüsünün MP3'ten dönüştürdüğü 24kHz 16-bit mono PCM verisini LiveAvatar'a ilet
                pcm_b64 = (message.get("audio_base64") or "").strip()
                ev_id = (message.get("turn_id") or ctx.current_turn_id or None)
                is_final_pcm = bool(message.get("is_final", False))
                pushed_bytes = 0
                if pcm_b64 and liveavatar_service.has_active_session(session_id):
                    try:
                        pcm_raw = base64.b64decode(pcm_b64)
                        pushed_bytes = len(pcm_raw)
                        if pcm_raw:
                            await liveavatar_service.send_audio_chunk(
                                interview_session_id=session_id,
                                pcm_bytes=pcm_raw,
                                event_id=ev_id,
                            )
                    except Exception as pcm_exc:
                        logger.warning(
                            "[Session %s] liveavatar_pcm_push decode hatası: %s",
                            session_id,
                            pcm_exc,
                        )
                if is_final_pcm and liveavatar_service.has_active_session(session_id):
                    await liveavatar_service.end_speak(
                        interview_session_id=session_id,
                        event_id=ev_id,
                    )
                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "liveavatar_pcm_ack",
                        "session_id": session_id,
                        "turn_id": ev_id,
                        "bytes_forwarded": pushed_bytes,
                        "is_final": is_final_pcm,
                    },
                )

            elif msg_type == "liveavatar_interrupt":
                int_res = await liveavatar_service.interrupt_avatar(session_id)
                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "liveavatar_interrupt_ack",
                        "session_id": session_id,
                        **int_res,
                    },
                )

            elif msg_type == "set_voice_config":
                req_avatar_id = message.get("avatar_id")
                req_avatar_name = message.get("avatar_name")
                req_avatar_gender = message.get("avatar_gender")
                if req_avatar_id and not (req_avatar_name or "").strip():
                    meta = liveavatar_service.get_avatar_metadata(
                        avatar_id=str(req_avatar_id),
                        fallback_name=req_avatar_name,
                        fallback_gender=req_avatar_gender,
                    )
                    req_avatar_name = meta["name"] or req_avatar_name
                    req_avatar_gender = meta["gender"] if meta["gender"] != "unknown" else req_avatar_gender

                async with ctx.lock:
                    resolved = ctx.apply_voice_config(
                        voice_mode=message.get("voice_mode"),
                        voice_id=message.get("voice_id"),
                        avatar_id=req_avatar_id,
                        avatar_name=req_avatar_name,
                        avatar_gender=req_avatar_gender,
                    )
                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "voice_config_updated",
                        "session_id": session_id,
                        **resolved,
                    },
                )

            elif msg_type == "set_interview_config":
                async with ctx.lock:
                    profile = dict(ctx.state.get("candidate_profile") or {})
                    preset = resolve_interview_preset(
                        message.get("interview_preset") or profile.get("interview_preset")
                    )
                    persona = resolve_interviewer_persona(
                        message.get("interviewer_persona") or profile.get("interviewer_persona")
                    )
                    profile["interview_preset"] = preset["id"]
                    profile["interview_preset_name"] = preset["name"]
                    profile["interviewer_persona"] = persona["id"]
                    profile["interviewer_persona_name"] = persona["name"]
                    ctx.state["candidate_profile"] = profile
                    if message.get("role_title") and str(message.get("role_title")).strip():
                        ctx.state["role_title"] = str(message.get("role_title")).strip()
                await session_manager.persist_session_snapshot(session_id=session_id)
                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "interview_config_updated",
                        "session_id": session_id,
                        "role_title": ctx.state.get("role_title", preset["default_role_title"]),
                        "interview_preset": preset["id"],
                        "interview_preset_name": preset["name"],
                        "interviewer_persona": persona["id"],
                        "interviewer_persona_name": persona["name"],
                        "persona_badge": persona["badge"],
                    },
                )

            elif msg_type == "set_difficulty_config":
                async with ctx.lock:
                    profile = dict(ctx.state.get("candidate_profile") or {})
                    updated = apply_manual_difficulty_config(
                        profile.get("adaptive_metrics"),
                        difficulty_mode=message.get("difficulty_mode"),
                        difficulty_level=message.get("difficulty_level"),
                        role_title=ctx.state.get("role_title"),
                        preset_id=profile.get("interview_preset"),
                        persona_id=profile.get("interviewer_persona"),
                        current_stage=ctx.state.get("current_stage", "introduction"),
                        turn_count=int(ctx.state.get("turn_count") or 0),
                    )
                    profile["adaptive_metrics"] = updated
                    ctx.state["candidate_profile"] = profile
                await session_manager.persist_session_snapshot(session_id=session_id)
                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "adaptive_progress_update",
                        "session_id": session_id,
                        "current_stage": ctx.state.get("current_stage", "introduction"),
                        "turn_count": int(ctx.state.get("turn_count") or 0),
                        "adaptive_metrics": updated,
                    },
                )

            elif msg_type == "webrtc_signal":
                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "webrtc_signal_ack",
                        "session_id": session_id,
                        "signal_type": message.get("signal_type", "ice_or_sdp"),
                    },
                )

            elif msg_type == "ping":
                await session_manager.send_json_safe(
                    session_id, {"type": "pong", "session_id": session_id}
                )

            else:
                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "warning",
                        "session_id": session_id,
                        "detail": f"Bilinmeyen mesaj tipi: {msg_type}",
                    },
                )

    except WebSocketDisconnect:
        logger.info("İstemci WebSocket bağlantısını kapattı: session_id=%s", session_id)
    except Exception as exc:
        logger.exception("WebSocket döngüsünde beklenmeyen hata: %s", exc)
    finally:
        await session_manager.disconnect_websocket(session_id)
