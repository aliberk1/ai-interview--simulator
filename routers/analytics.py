import logging
import uuid
from typing import Any, Dict, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from db.models import InterviewSession
from db.session import get_db_session
from services.auth_service import ensure_session_org_access, require_recruiter_if_auth_enabled
from services.analytics_service import build_printable_html_report, build_structured_json_export, compute_overview_analytics, compute_session_analytics
from services.evaluation_service import generate_interview_evaluation
from services.replay_coaching_service import build_session_replay_payload, generate_full_session_coaching, generate_turn_coaching
from services.session_manager import session_manager
from schemas.interview import ReplayCoachRequest

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/interviews", tags=["interviews"])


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

    return report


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
    summary="Tek bir mülakat oturumunun TTFB (min/avg/p95), barge-in oranı, derinlik yörüngesi ve replay zaman çizelgesini döndürür",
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
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
) -> Any:
    await ensure_session_org_access(session_id, current_user)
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
