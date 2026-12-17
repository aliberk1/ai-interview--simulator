"""Aday ısınma sorusu (Warm-Up), teknik sorun bildirimi / yeniden hak talebi ve 5 yıldızlı CSAT anketi uç noktaları (P-10)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Optional

from fastapi import APIRouter, status
from pydantic import BaseModel, Field

from services.session_manager import session_manager

router = APIRouter(prefix="/api/v1/interviews", tags=["candidate-experience"])

_WARMUP_PROMPTS = {
    "tr": "Puanlanmayan ısınma sorusu (30 sn): Son dönemde severek kullandığınız bir aracı veya yeni öğrendiğiniz bir konuyu kısaca paylaşır mısınız?",
    "en": "Ungraded warm-up prompt (30s): Briefly share a tool you enjoyed using recently or something new you learned.",
}


class WarmupCompleteRequest(BaseModel):
    skipped: bool = False
    duration_seconds: int = Field(default=30, ge=0, le=120)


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
