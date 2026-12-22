import logging
import secrets
import time
import uuid
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Response, UploadFile, status
from services import retention_service
from services import practice_jobs
from config import settings
from services.audit_service import audit_service
from services.storage_service import storage_service
from sqlalchemy.ext.asyncio import AsyncSession
from db.models import InterviewSession
from db.rag import store_document_chunks_batch
from db.session import get_db_session
from services.auth_service import (
    ensure_session_org_access,
    get_current_user_optional,
    require_authenticated_if_auth_enabled,
    require_recruiter_if_auth_enabled,
    require_recruiter,
)
from services.adaptive_engine import apply_manual_difficulty_config, create_initial_adaptive_metrics
from services.preset_and_jd_service import analyze_job_description, chunk_job_description_text, compute_cv_jd_gap_analysis, extract_tech_keywords_extended, get_preset_and_persona_catalog, resolve_interview_preset, resolve_interviewer_persona
from services.session_manager import session_manager
from services import question_bank_service as banks
from db.models import QuestionBank
from schemas.interview import CreateInterviewRequest, CreateInterviewResponse, DifficultyConfigRequest, InterviewConfigRequest, JobDescriptionRequest

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/interviews", tags=["interviews"])


@router.get("/practice-jobs", dependencies=[Depends(require_authenticated_if_auth_enabled)])
async def list_practice_jobs():
    """Mülakat provası için herkese açık yazılım ilanlarını getir."""
    return await practice_jobs.catalog()


@router.get("/question-banks")
async def list_banks(db: AsyncSession = Depends(get_db_session), user=Depends(require_recruiter)):
    return [banks.snapshot(bank) for bank in await db.scalars(banks.scoped(user))]


@router.post("/question-banks")
async def save_bank(payload: banks.BankInput, bank_id: Optional[uuid.UUID] = None,
                    db: AsyncSession = Depends(get_db_session), user=Depends(require_recruiter)):
    if bank_id:
        bank = await banks.lookup(db, user, bank_id)
        for key, value in payload.model_dump().items():
            setattr(bank, key, value)
    else:
        if not user.get("org_id"):
            raise HTTPException(403, "Şirket üyeliği gerekli.")
        bank = QuestionBank(org_id=uuid.UUID(str(user["org_id"])), **payload.model_dump())
        db.add(bank)
    await db.commit()
    await db.refresh(bank)
    return banks.snapshot(bank)


@router.delete("/question-banks")
async def delete_bank(bank_id: uuid.UUID, db: AsyncSession = Depends(get_db_session), user=Depends(require_recruiter)):
    bank = await banks.lookup(db, user, bank_id)
    await db.delete(bank)
    await db.commit()
    return {"deleted": str(bank_id)}


@router.post(
    "",
    response_model=CreateInterviewResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Yeni bir otonom mülakat oturumu başlatır",
)
async def create_interview_session(
    payload: CreateInterviewRequest,
    db: AsyncSession = Depends(get_db_session),
    current_user: Optional[Dict[str, Any]] = Depends(require_authenticated_if_auth_enabled),
) -> CreateInterviewResponse:
    """
    Yeni bir mülakat oturumu oluşturur, LangGraph başlangıç durumunu hazırlar
    ve varsa özgeçmiş parçalarını pgvector'e kaydeder.
    """
    if payload.conversation_mode == "natural" and not settings.has_openai_key:
        raise HTTPException(503, "Doğal mülakat için sunucuda OPENAI_API_KEY tanımlanmalı.")
    invite_id = current_user.get("session_id") if isinstance(current_user, dict) else None
    if invite_id:
        invited = await session_manager.restore_session_history(invite_id)
        if not invited or invited.get("org_id") != current_user.get("org_id"):
            raise HTTPException(403, "Davet oturumu doğrulanamadı.")
        payload = payload.model_copy(update={
            "candidate_name": invited["candidate_name"], "role_title": invited["role_title"],
        })
    session_uuid = uuid.UUID(invite_id) if invite_id else uuid.uuid4()
    session_id = str(session_uuid)
    caller_org_id = (
        str(current_user.get("org_id")).strip()
        if isinstance(current_user, dict) and current_user.get("org_id")
        else None
    )
    caller_org_uuid: Optional[uuid.UUID] = None
    if caller_org_id:
        try:
            caller_org_uuid = uuid.UUID(caller_org_id)
        except ValueError:
            caller_org_uuid = None

    profile_payload: Dict[str, Any] = dict(payload.candidate_profile or {})
    for key in ("org_id", "evaluation_report", "completed_at", "completion_trigger"):
        profile_payload.pop(key, None)
    if invite_id:
        profile_payload["interview_mode"] = "assessment"
    elif profile_payload.get("interview_mode") == "practice":
        caller_org_id = caller_org_uuid = None
    deletion_token = secrets.token_urlsafe(32)
    profile_payload.update(retention_service.consent_record(deletion_token))
    profile_payload.pop("interview_started_at", None)
    profile_payload.pop("duration_minutes", None)
    minutes = payload.duration_minutes or payload.live_minutes
    if payload.duration_minutes or "live_minutes" in payload.model_fields_set or payload.conversation_mode == "natural":
        profile_payload.update(duration_minutes=minutes, interview_started_at=time.time())
    profile_payload["interview_language"] = payload.interview_language
    for internal_key in list(profile_payload):
        if internal_key.startswith("live_"):
            profile_payload.pop(internal_key)
    profile_payload["live_minutes"] = minutes
    profile_payload["conversation_mode"] = payload.conversation_mode
    profile_payload["natural_voice"] = payload.natural_voice
    profile_payload.pop("question_bank", None)
    if payload.question_bank_id:
        bank = await banks.lookup(db, current_user, payload.question_bank_id)
        if bank.role_title.casefold() != payload.role_title.strip().casefold():
            raise HTTPException(422, "Soru bankası pozisyona uygun değil.")
        profile_payload["question_bank"] = banks.snapshot(bank)
    if caller_org_id:
        profile_payload["org_id"] = caller_org_id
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
        org_id=caller_org_id,
    )

    if invite_id:
        async with ctx.lock:
            if ctx.state.get("current_stage") == "completed" or ctx.state.get("turn_count") or ctx.state["candidate_profile"].get("consent_at"):
                raise HTTPException(409, "Bu davetle görüşme zaten başlatıldı.")
            ctx.state["candidate_profile"].update(profile_payload)
            ctx.state["candidate_name"] = payload.candidate_name
            ctx.state["role_title"] = payload.role_title

    try:
        db_session = InterviewSession(
            id=session_uuid,
            org_id=caller_org_uuid,
            candidate_name=payload.candidate_name,
            role_title=payload.role_title,
            current_stage=ctx.state.get("current_stage", "introduction"),
            state_snapshot={
                "candidate_profile": profile_payload,
                "turn_count": 0,
            },
        )
        if invite_id:
            await db.merge(db_session)
        else:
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
                org_id=caller_org_uuid,
            )

    if jd_chunks_payload:
        await store_document_chunks_batch(
            db=db,
            chunks=jd_chunks_payload,
            session_id=session_uuid,
            source_type="job_description",
            replace_existing_source=True,
            org_id=caller_org_uuid,
        )

    await session_manager.persist_session_snapshot(session_id=session_id)

    return CreateInterviewResponse(
        session_id=session_id,
        candidate_name=payload.candidate_name,
        role_title=payload.role_title,
        current_stage=ctx.state.get("current_stage", "introduction"),
        websocket_url=f"/ws/interview/{session_id}",
        deletion_token=deletion_token,
        interview_language=payload.interview_language,
        interview_preset=preset["id"],
        interviewer_persona=persona["id"],
        jd_gap_analysis=jd_gap_analysis,
    )


@router.get(
    "",
    summary="Geçmiş ve aktif mülakat oturumlarını listeler (org_id izole)",
)
async def list_interview_sessions(
    limit: int = Query(default=20, ge=1, le=100),
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
) -> Dict[str, Any]:
    org_id = current_user.get("org_id") if isinstance(current_user, dict) else None
    sessions = await session_manager.list_sessions(limit=limit, org_id=org_id)
    return {
        "total": len(sessions),
        "sessions": sessions,
    }


@router.get(
    "/{session_id}/history",
    summary="Kayıtlı bir mülakat oturumunu ve tüm diyalog geçmişini geri yükler",
)
async def get_interview_history(
    session_id: str,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
) -> Dict[str, Any]:
    await ensure_session_org_access(session_id, current_user)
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
)
async def get_interview_state(
    session_id: str,
    current_user: Optional[Dict[str, Any]] = Depends(require_authenticated_if_auth_enabled),
) -> Dict[str, Any]:
    await ensure_session_org_access(session_id, current_user)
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


@router.get(
    "/presets",
    summary="Rol/mülakat şablonları (Backend, System Design, Full-Stack, AI/LLM, Behavioral) ve mülakatçı kişilik modları kataloğunu döndürür",
)
async def list_interview_presets() -> Dict[str, Any]:
    return get_preset_and_persona_catalog()


@router.post(
    "/{session_id}/config",
    summary="Aktif mülakat oturumunun rol şablonunu ve mülakatçı kişilik/baskı modunu canlı günceller",
)
async def update_session_interview_config(
    session_id: str,
    payload: InterviewConfigRequest,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
) -> Dict[str, Any]:
    await ensure_session_org_access(session_id, current_user)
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
)
async def upload_session_job_description(
    session_id: str,
    payload: JobDescriptionRequest,
    db: AsyncSession = Depends(get_db_session),
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
) -> Dict[str, Any]:
    try:
        session_uuid = uuid.UUID(session_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Geçersiz session_id UUID formatı.",
        ) from exc

    effective_org_id = await ensure_session_org_access(session_id, current_user)
    org_uuid: Optional[uuid.UUID] = None
    if effective_org_id:
        try:
            org_uuid = uuid.UUID(effective_org_id)
        except ValueError:
            org_uuid = None

    ctx = await session_manager.get_or_create_session(
        session_id=session_id,
        org_id=effective_org_id,
    )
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
            org_id=org_uuid,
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
async def get_session_gap_analysis(
    session_id: str,
    current_user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
) -> Dict[str, Any]:
    await ensure_session_org_access(session_id, current_user)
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
async def get_session_adaptive_progress(
    session_id: str,
    current_user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
) -> Dict[str, Any]:
    await ensure_session_org_access(session_id, current_user)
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
)
async def update_session_difficulty(
    session_id: str,
    payload: DifficultyConfigRequest,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
) -> Dict[str, Any]:
    await ensure_session_org_access(session_id, current_user)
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


@router.post(
    "/{session_id}/turns/{turn_index}/recording",
    status_code=status.HTTP_201_CREATED,
    summary="Tur bazlı aday ses/video kaydını yerel disk veya S3/MinIO deposuna yükler (T-12)",
)
async def upload_turn_recording(
    session_id: str,
    turn_index: int,
    file: UploadFile = File(...),
    started_at_ms: Optional[int] = Form(default=None),
    duration_ms: Optional[int] = Form(default=None),
    current_user: Optional[Dict[str, Any]] = Depends(require_authenticated_if_auth_enabled),
) -> Dict[str, Any]:
    await ensure_session_org_access(session_id, current_user)
    raw = await file.read()
    try:
        meta = storage_service.save_turn_recording(
            session_id=session_id,
            turn_index=turn_index,
            data=raw,
            content_type=file.content_type or "audio/webm",
            started_at_ms=started_at_ms,
            duration_ms=duration_ms,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    ctx = session_manager._sessions.get(session_id)
    if ctx is not None:
        async with ctx.lock:
            prof = dict(ctx.state.get("candidate_profile") or {})
            recs = dict(prof.get("turn_recordings") or {})
            recs[str(turn_index)] = meta
            prof["turn_recordings"] = recs
            ctx.state["candidate_profile"] = prof
    return meta


@router.get(
    "/{session_id}/turns/{turn_index}/recording",
    summary="Kaydedilmiş tur ses/video dosyasını Replay oynatıcı için stream eder (T-12)",
)
async def stream_turn_recording(
    session_id: str,
    turn_index: int,
    current_user: Optional[Dict[str, Any]] = Depends(require_authenticated_if_auth_enabled),
) -> Response:
    await ensure_session_org_access(session_id, current_user)
    try:
        loaded = storage_service.load_turn_recording(session_id=session_id, turn_index=turn_index)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if loaded is None:
        raise HTTPException(status_code=404, detail="Bu tur için ses kaydı bulunamadı.")
    caller = current_user if isinstance(current_user, dict) else {}
    await audit_service.record_event(
        action="view_recording",
        resource_type="turn_recording",
        resource_id=f"{session_id}:{turn_index}",
        actor_email=str(caller.get("email") or "anonymous@local"),
        actor_role=str(caller.get("role") or "recruiter"),
        org_id=caller.get("org_id"),
    )
    data, meta = loaded
    return Response(
        content=data,
        media_type=meta.get("content_type") or "audio/webm",
        headers={"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=300"},
    )


@router.delete("/{session_id}")
async def delete_interview(
    session_id: uuid.UUID,
    deletion_token: str = Header(..., alias="X-Deletion-Token", min_length=32, max_length=128),
    db: AsyncSession = Depends(get_db_session),
):
    await retention_service.delete_interview(db, session_id, deletion_token)
    storage_service.delete_session_recordings(str(session_id))
    await audit_service.record_event(
        action="delete_session",
        resource_type="interview_session",
        resource_id=str(session_id),
        actor_email="candidate@self-service",
        actor_role="candidate",
        db=db,
    )
    return {"deleted": str(session_id)}
