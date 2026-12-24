import logging
import uuid
from typing import Any, Dict, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from db.models import InterviewSession, utc_now
from db.session import get_db_session
from services.auth_service import (
    ensure_session_org_access,
    require_authenticated_if_auth_enabled,
    require_recruiter_if_auth_enabled,
    require_recruiter,
)
from services.analytics_service import build_printable_html_report, build_structured_json_export, compute_overview_analytics, compute_session_analytics
from services.audit_service import audit_service
from services.evaluation_service import generate_interview_evaluation
from services.notification_service import notification_service
from services.replay_coaching_service import build_session_replay_payload, generate_full_session_coaching, generate_turn_coaching
from services.session_manager import session_manager
from schemas.interview import ReplayCoachRequest

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/interviews", tags=["interviews"])


@router.get("/compare")
async def compare_candidates(
    ids: str = Query(..., max_length=400),
    current_user: Dict[str, Any] = Depends(require_recruiter),
):
    org = current_user.get("org_id")
    if not org:
        raise HTTPException(403, "Şirket üyeliği gerekli.")
    try:
        selected = list(dict.fromkeys(str(uuid.UUID(s.strip())) for s in ids.split(",")))
    except ValueError:
        raise HTTPException(422, "Geçersiz oturum kimliği.") from None
    if not 2 <= len(selected) <= 10:
        raise HTTPException(422, "2 ile 10 farklı oturum seçin.")
    for sid in selected:
        if str(await session_manager.get_session_org_id(sid)) != str(org):
            raise HTTPException(404, "Oturum bulunamadı.")

    dimensions = ("technical_depth", "system_design", "analytical_problem_solving",
                  "communication_clarity", "adaptability_curveball")
    rows = []
    for sid in selected:
        record = await session_manager.restore_session_history(sid)
        profile = (record or {}).get("candidate_profile") or {}
        if not record or str(record.get("org_id") or profile.get("org_id")) != str(org):
            raise HTTPException(404, "Oturum bulunamadı.")
        report = profile.get("evaluation_report") or {}
        scores = report.get("dimensions") or {}
        jd = report.get("jd_gap_analysis") or profile.get("jd_gap_analysis") or {}
        code = report.get("code_execution_summary") or profile.get("latest_code_execution") or {}
        rows.append({
            "candidate": record.get("candidate_name"), "role": record.get("role_title"),
            **{key: (scores.get(key) or {}).get("score") for key in dimensions},
            "jd_match": jd.get("match_score") if jd.get("has_jd", True) else None,
            "code_status": code.get("status"),
            "tests": f"{code.get('tests_passed', 0)}/{code['tests_total']}" if code.get("tests_total") else None,
        })
    return {"candidates": rows}


class CompleteInterviewRequest(BaseModel):
    trigger_source: str = Field(default="manual", max_length=64)
    force_regenerate: bool = Field(default=False)
    force_notify: bool = Field(default=False)


class TechnicalIssueReportRequest(BaseModel):
    issue_type: Optional[str] = Field(default=None, min_length=2, max_length=64)
    category: Optional[str] = Field(default=None, min_length=2, max_length=64)
    description: str = Field(..., min_length=3, max_length=2000)
    retake_requested: bool = Field(default=True)
    device_info: Optional[Dict[str, Any]] = None
    diagnostics: Optional[Dict[str, Any]] = None


@router.post(
    "/{session_id}/report",
    summary="Mülakat oturumu için 5 boyutlu otonom değerlendirme & puanlama raporu (Scorecard) üretir",
)
async def create_interview_report(
    session_id: str,
    db: AsyncSession = Depends(get_db_session),
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
) -> Dict[str, Any]:
    await ensure_session_org_access(session_id, current_user)
    await session_manager.restore_session_history(session_id)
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

    # Aday e-posta adresi varsa mülakat sonu teşekkür mailini (idempotent) gönder
    try:
        from services.email_service import email_service

        profile_now = ctx.state.get("candidate_profile") or {}
        cand_email = profile_now.get("candidate_email")
        if cand_email:
            await email_service.send_interview_thank_you_if_needed(
                session_id=session_id,
                candidate_name=str(ctx.state.get("candidate_name") or "Aday"),
                candidate_email=str(cand_email),
                role_title=str(ctx.state.get("role_title") or "Senior Backend Developer"),
                org_id=ctx.org_id or profile_now.get("org_id"),
                db=db,
            )
    except Exception as exc:
        logger.debug("Otomatik teşekkür maili atlandı: %s", exc)

    # İK & Yönetici anlık bildirimlerini (E-posta Skor Özeti + Slack + MS Teams) idempotent tetikle
    try:
        profile_now = ctx.state.get("candidate_profile") or {}
        await notification_service.notify_interview_completed(
            session_id=session_id,
            candidate_name=str(ctx.state.get("candidate_name") or "Aday"),
            role_title=str(ctx.state.get("role_title") or "Senior Backend Developer"),
            report=report,
            org_id=ctx.org_id or profile_now.get("org_id"),
            db=db,
        )
    except Exception as exc:
        logger.debug("Otomatik İK/yönetici bildirimi atlandı: %s", exc)

    return report


@router.post(
    "/{session_id}/complete",
    summary="Mülakatı tamamlar, otomatik Scorecard üretir ve İK/Yönetici bildirimlerini (E-posta/Slack/Teams) tetikler",
)
async def complete_interview_session(
    session_id: str,
    payload: CompleteInterviewRequest = CompleteInterviewRequest(),
    db: AsyncSession = Depends(get_db_session),
    current_user: Optional[Dict[str, Any]] = Depends(require_authenticated_if_auth_enabled),
) -> Dict[str, Any]:
    await ensure_session_org_access(session_id, current_user)
    return await notification_service.complete_interview_and_notify(
        session_id=session_id,
        db=db,
        trigger_source=payload.trigger_source,
        force_regenerate=payload.force_regenerate,
        force_notify=payload.force_notify,
    )


@router.post(
    "/{session_id}/technical-issue",
    summary="Mülakat sırasında yaşanan teknik sorunu kaydeder ve İK bildirim kurallarını tetikler",
)
async def report_interview_technical_issue(
    session_id: str,
    payload: TechnicalIssueReportRequest,
    db: AsyncSession = Depends(get_db_session),
    current_user: Optional[Dict[str, Any]] = Depends(require_authenticated_if_auth_enabled),
) -> Dict[str, Any]:
    await ensure_session_org_access(session_id, current_user)
    await session_manager.restore_session_history(session_id)
    ctx = await session_manager.get_or_create_session(session_id=session_id)
    effective_type = (payload.issue_type or payload.category or "audio_video").strip()
    effective_device = payload.device_info or payload.diagnostics or {}
    issue_record = {
        "id": f"iss_{uuid.uuid4().hex[:12]}",
        "issue_type": effective_type,
        "category": effective_type,
        "description": payload.description.strip(),
        "retake_requested": bool(payload.retake_requested),
        "device_info": effective_device,
        "diagnostics": effective_device,
        "reported_at": utc_now().isoformat(),
    }
    async with ctx.lock:
        profile = dict(ctx.state.get("candidate_profile") or {})
        issues = list(profile.get("technical_issues") or [])
        issues.append(issue_record)
        profile["technical_issues"] = issues[-20:]
        if payload.retake_requested:
            profile["retake_requested"] = True
        ctx.state["candidate_profile"] = profile

    await session_manager.persist_session_snapshot(session_id=session_id)
    profile_now = ctx.state.get("candidate_profile") or {}
    notifications = await notification_service.notify_technical_issue(
        session_id=session_id,
        candidate_name=str(ctx.state.get("candidate_name") or "Aday"),
        role_title=str(ctx.state.get("role_title") or "Senior Backend Developer"),
        issue_type=issue_record["issue_type"],
        description=issue_record["description"],
        org_id=ctx.org_id or profile_now.get("org_id"),
        device_info=issue_record["device_info"],
        db=db,
    )
    return {
        "id": issue_record["id"],
        "session_id": session_id,
        "retake_requested": issue_record["retake_requested"],
        "issue": issue_record,
        "notifications": notifications,
    }


@router.get(
    "/{session_id}/report",
    summary="Mülakat değerlendirme raporunu döndürür (yoksa otomatik üretir)",
)
async def get_interview_report(
    session_id: str,
    regenerate: bool = Query(default=False),
    db: AsyncSession = Depends(get_db_session),
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
) -> Dict[str, Any]:
    await ensure_session_org_access(session_id, current_user)
    caller = current_user if isinstance(current_user, dict) else {}
    await audit_service.record_event(
        action="view_report",
        resource_type="interview_report",
        resource_id=session_id,
        actor_email=str(caller.get("email") or "anonymous@local"),
        actor_role=str(caller.get("role") or "recruiter"),
        org_id=caller.get("org_id"),
        db=db if hasattr(db, "add") else None,
    )
    await session_manager.restore_session_history(session_id)
    ctx = await session_manager.get_or_create_session(session_id=session_id)
    existing = (ctx.state.get("candidate_profile") or {}).get("evaluation_report")
    if existing and not regenerate:
        return existing
    return await create_interview_report(session_id=session_id, db=db, current_user=current_user)


@router.get(
    "/analytics/overview",
    summary="Tüm geçmiş ve aktif mülakat oturumlarının KPI, 5 boyutlu ortalama, TTFB ve kıyaslama analitiğini döndürür (org_id izole)",
)
async def get_interviews_analytics_overview(
    limit: int = Query(default=30, ge=1, le=100),
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
) -> Dict[str, Any]:
    org_id = current_user.get("org_id") if isinstance(current_user, dict) else None
    sessions = await session_manager.list_sessions(limit=limit, org_id=org_id)
    detailed = await session_manager.get_all_session_records(limit=limit, org_id=org_id)
    return compute_overview_analytics(sessions=sessions, detailed_records=detailed)


@router.get(
    "/{session_id}/analytics",
    summary="Tek bir mülakat oturumunun TTFB (min/avg/p95), derinlik yörüngesi ve replay zaman çizelgesini döndürür",
)
async def get_single_session_analytics(
    session_id: str,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
) -> Dict[str, Any]:
    await ensure_session_org_access(session_id, current_user)
    record = await session_manager.restore_session_history(session_id)
    if record is None:
        ctx = await session_manager.get_or_create_session(session_id=session_id)
        record = session_manager._build_snapshot_record(ctx)
    return compute_session_analytics(record)


@router.get(
    "/{session_id}/report/export",
    summary="Mülakat değerlendirme raporunu JSON, Markdown veya yazdırılabilir HTML (PDF) formatında dışa aktarır",
)
async def export_interview_report(
    session_id: str,
    format: str = Query(default="json", pattern="^(json|markdown|md|html)$"),
    db: AsyncSession = Depends(get_db_session),
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
) -> Any:
    await ensure_session_org_access(session_id, current_user)
    await session_manager.restore_session_history(session_id)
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
    caller = current_user if isinstance(current_user, dict) else {}
    await audit_service.record_event(
        action="export_report",
        resource_type="interview_report",
        resource_id=session_id,
        actor_email=str(caller.get("email") or "anonymous@local"),
        actor_role=str(caller.get("role") or "recruiter"),
        org_id=caller.get("org_id"),
        metadata={"format": fmt},
        db=db if hasattr(db, "add") else None,
    )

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
)
async def get_session_replay(
    session_id: str,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
) -> Dict[str, Any]:
    await ensure_session_org_access(session_id, current_user)
    record = await session_manager.restore_session_history(session_id)
    if record is None:
        ctx = await session_manager.get_or_create_session(session_id=session_id)
        record = session_manager._build_snapshot_record(ctx)
    return build_session_replay_payload(record)


@router.post(
    "/{session_id}/replay/coach",
    summary="Belirli bir tur veya tüm oturum için 'Bu soruya daha güçlü nasıl yanıt verilebilirdi?' yapay zeka koçluk geri bildirimi üretir",
)
async def coach_session_replay(
    session_id: str,
    payload: ReplayCoachRequest = ReplayCoachRequest(),
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
) -> Dict[str, Any]:
    await ensure_session_org_access(session_id, current_user)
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
