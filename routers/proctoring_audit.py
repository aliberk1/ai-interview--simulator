"""Şeffaf dürüstlük sinyalleri ve kurumsal denetim izi (AuditLog) REST uç noktaları (P-11)."""

from __future__ import annotations

from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db_session
from services.audit_service import (
    audit_service,
    record_integrity_signal,
    summarize_integrity_signals,
)
from services.auth_service import ensure_session_org_access, require_recruiter_if_auth_enabled
from services.session_manager import session_manager

router = APIRouter(tags=["proctoring-and-audit"])


class IntegritySignalRequest(BaseModel):
    type: Literal["tab_away", "code_bulk_paste"]
    duration_ms: Optional[int] = Field(default=None, ge=0, le=3_600_000)
    char_count: Optional[int] = Field(default=None, ge=0, le=200_000)
    detail: Optional[str] = Field(default=None, max_length=240)


@router.post(
    "/api/v1/interviews/{session_id}/integrity-signals",
    status_code=status.HTTP_201_CREATED,
    summary="Adayı engellemeden sekme ayrılma süresi veya kod editörüne toplu yapıştırma sinyalini kaydeder (P-11)",
)
async def ingest_integrity_signal(
    session_id: str,
    payload: IntegritySignalRequest,
) -> Dict[str, Any]:
    ctx = await session_manager.get_or_create_session(session_id)
    async with ctx.lock:
        prof = dict(ctx.state.get("candidate_profile") or {})
        try:
            event = record_integrity_signal(
                prof,
                signal_type=payload.type,
                duration_ms=payload.duration_ms,
                char_count=payload.char_count,
                detail=payload.detail,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        ctx.state["candidate_profile"] = prof
        summary = summarize_integrity_signals(prof)
    await session_manager.persist_session_snapshot(session_id)
    return {"session_id": session_id, "event": event, "summary": summary}


@router.get(
    "/api/v1/interviews/{session_id}/integrity-signals",
    summary="Oturum için şeffaf dürüstlük sinyalleri özetini döndürür (P-11)",
)
async def get_session_integrity_signals(
    session_id: str,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
) -> Dict[str, Any]:
    await ensure_session_org_access(session_id, current_user)
    restored = await session_manager.restore_session_history(session_id)
    prof = dict((restored or {}).get("candidate_profile") or {})
    return {"session_id": session_id, **summarize_integrity_signals(prof)}


@router.get(
    "/api/v1/audit-logs",
    summary="Kurumsal KVKK denetimleri için görüntüleme, dışa aktarma ve silme izlerini listeler (P-11)",
)
async def get_audit_logs(
    action: Optional[str] = Query(default=None),
    resource_id: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    org_id = str(current_user["org_id"]) if isinstance(current_user, dict) and current_user.get("org_id") else None
    logs = await audit_service.list_logs(
        org_id=org_id,
        action=action,
        resource_id=resource_id,
        limit=limit,
        db=db,
    )
    return {"org_id": org_id, "total": len(logs), "logs": logs}
