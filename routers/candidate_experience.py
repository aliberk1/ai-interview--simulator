"""Aday ısınma sorusu (Warm-Up), teknik sorun bildirimi / yeniden hak talebi ve 5 yıldızlı CSAT anketi uç noktaları (P-10)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db_session
from services.notification_service import notification_service
from services.session_manager import session_manager

router = APIRouter(prefix="/api/v1/interviews", tags=["candidate-experience"])

_WARMUP_PROMPTS = {
    "tr": "Puanlanmayan ısınma sorusu (30 sn): Son dönemde severek kullandığınız bir aracı veya yeni öğrendiğiniz bir konuyu kısaca paylaşır mısınız?",
    "en": "Ungraded warm-up prompt (30s): Briefly share a tool you enjoyed using recently or something new you learned.",
}


class WarmupCompleteRequest(BaseModel):
    skipped: bool = False
    duration_seconds: int = Field(default=30, ge=0, le=120)


class TechnicalIssueRequest(BaseModel):
    category: Literal["audio", "camera", "network", "avatar", "other"] = "audio"
    description: str = Field(..., min_length=3, max_length=2000)
    retake_requested: bool = True
    diagnostics: Dict[str, Any] = Field(default_factory=dict)


class CsatSubmitRequest(BaseModel):
    rating: int = Field(..., ge=1, le=5)
    feedback: Optional[str] = Field(default=None, max_length=2000)


@router.get(
    "/{session_id}/warmup",
    summary="Puanlamaya dahil edilmeyen opsiyonel 30 saniyelik ısınma sorusunu döndürür (P-10)",
)
async def get_session_warmup(session_id: str) -> Dict[str, Any]:
    ctx = await session_manager.get_or_create_session(session_id)
    prof = dict(ctx.state.get("candidate_profile") or {})
    lang = "en" if prof.get("interview_language") == "en" else "tr"
    step = prof.get("warmup_step") if isinstance(prof.get("warmup_step"), dict) else None
    return {
        "session_id": session_id,
        "scored": False,
        "duration_seconds": 30,
        "language": lang,
        "prompt": _WARMUP_PROMPTS[lang],
        "completed": bool(step and step.get("completed")),
        "skipped": bool(step and step.get("skipped")),
    }


@router.post(
    "/{session_id}/warmup",
    summary="Puanlanmayan ısınma sorusunun tamamlandığını veya atlandığını kaydeder (P-10)",
)
async def complete_session_warmup(
    session_id: str,
    payload: WarmupCompleteRequest = WarmupCompleteRequest(),
) -> Dict[str, Any]:
    ctx = await session_manager.get_or_create_session(session_id)
    now = datetime.now(timezone.utc).isoformat()
    record = {
        "scored": False,
        "completed": not payload.skipped,
        "skipped": payload.skipped,
        "duration_seconds": payload.duration_seconds,
        "recorded_at": now,
    }
    async with ctx.lock:
        prof = dict(ctx.state.get("candidate_profile") or {})
        prof["warmup_step"] = record
        ctx.state["candidate_profile"] = prof
    await session_manager.persist_session_snapshot(session_id)
    return {"session_id": session_id, **record}


@router.post(
    "/{session_id}/technical-issue",
    status_code=status.HTTP_201_CREATED,
    summary="Oda içinden teknik sorun ve yeniden mülakat hakkı talebi kaydeder, İK'ya bildirim iletir (P-10)",
)
async def report_technical_issue(
    session_id: str,
    payload: TechnicalIssueRequest,
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    ctx = await session_manager.get_or_create_session(session_id)
    now = datetime.now(timezone.utc).isoformat()
    issue = {
        "id": f"iss_{uuid.uuid4().hex[:12]}",
        "session_id": session_id,
        "category": payload.category,
        "description": payload.description.strip(),
        "retake_requested": payload.retake_requested,
        "diagnostics": dict(payload.diagnostics or {}),
        "reported_at": now,
    }
    async with ctx.lock:
        prof = dict(ctx.state.get("candidate_profile") or {})
        issues: List[Dict[str, Any]] = list(prof.get("technical_issues") or [])
        issues.append(issue)
        prof["technical_issues"] = issues[-20:]
        if payload.retake_requested:
            prof["retake_requested"] = True
        ctx.state["candidate_profile"] = prof
    await session_manager.persist_session_snapshot(session_id)

    try:
        await notification_service.notify_technical_issue(
            session_id=session_id,
            candidate_name=str(ctx.state.get("candidate_name") or "Aday"),
            role_title=str(ctx.state.get("role_title") or "Pozisyon"),
            issue_type=payload.category,
            description=payload.description.strip(),
            org_id=ctx.org_id,
            device_info=payload.diagnostics or None,
            db=db,
        )
    except Exception:
        pass
    return issue


@router.get(
    "/{session_id}/technical-issues",
    summary="Oturuma ait teknik sorun ve yeniden hak taleplerini listeler (P-10)",
)
async def list_session_technical_issues(session_id: str) -> Dict[str, Any]:
    restored = await session_manager.restore_session_history(session_id)
    prof = dict((restored or {}).get("candidate_profile") or {})
    issues = list(prof.get("technical_issues") or [])
    return {
        "session_id": session_id,
        "retake_requested": bool(prof.get("retake_requested", False)),
        "issues": issues,
        "total": len(issues),
    }


@router.post(
    "/{session_id}/csat",
    status_code=status.HTTP_201_CREATED,
    summary="Mülakat sonu 5 yıldızlı aday memnuniyeti (CSAT) anketini kaydeder (P-10)",
)
async def submit_session_csat(
    session_id: str,
    payload: CsatSubmitRequest,
) -> Dict[str, Any]:
    ctx = await session_manager.get_or_create_session(session_id)
    now = datetime.now(timezone.utc).isoformat()
    csat = {
        "rating": int(payload.rating),
        "feedback": (payload.feedback or "").strip(),
        "submitted_at": now,
    }
    async with ctx.lock:
        prof = dict(ctx.state.get("candidate_profile") or {})
        prof["csat_feedback"] = csat
        ctx.state["candidate_profile"] = prof
    await session_manager.persist_session_snapshot(session_id)
    return {"session_id": session_id, "recorded": True, **csat}
