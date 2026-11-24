"""Mülakat Planlama, RFC 5545 `.ics` Takvim Daveti ve 15 Dk Hatırlatma REST uç noktaları (P-06)."""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db_session
from services.auth_service import require_recruiter_if_auth_enabled
from services.calendar_service import CalendarError, calendar_service

router = APIRouter(prefix="/api/v1", tags=["calendar-scheduling"])


class ScheduleInviteRequest(BaseModel):
    scheduled_start: str = Field(
        ...,
        description="ISO-8601 başlangıç tarih/saati (ör. '2026-12-01T14:00:00' veya '...+03:00').",
    )
    timezone: str = Field(
        default="Europe/Istanbul",
        max_length=64,
        description="IANA saat dilimi (ör. 'Europe/Istanbul', 'UTC', 'Europe/London').",
    )
    duration_minutes: int = Field(default=30, ge=10, le=180)
    candidate_email: Optional[str] = Field(default=None, max_length=255)
    candidate_name: Optional[str] = Field(default=None, max_length=255)


def _to_http_exc(exc: CalendarError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


def _extract_org_id(current_user: Optional[Dict[str, Any]]) -> Optional[str]:
    if isinstance(current_user, dict) and current_user.get("org_id"):
        return str(current_user["org_id"]).strip()
    return None


@router.post(
    "/invites/{token}/schedule",
    summary="Adayın mülakatı seçtiği tarih/saat/saat dilimine planlar ve .ics davet maili gönderir",
)
async def schedule_candidate_invite(
    token: str,
    payload: ScheduleInviteRequest,
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        return await calendar_service.schedule_invite(
            token=token,
            scheduled_start=payload.scheduled_start,
            timezone_name=payload.timezone,
            duration_minutes=payload.duration_minutes,
            candidate_email=payload.candidate_email,
            candidate_name=payload.candidate_name,
            db=db,
        )
    except CalendarError as exc:
        raise _to_http_exc(exc) from exc


@router.get(
    "/invites/{token}/schedule",
    summary="Davet linkine bağlı mevcut planlanmış mülakat randevusunu ve takvim linklerini döndürür",
)
async def get_candidate_schedule(
    token: str,
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        return await calendar_service.get_schedule(token=token, db=db)
    except CalendarError as exc:
        raise _to_http_exc(exc) from exc


@router.delete(
    "/invites/{token}/schedule",
    summary="Planlanmış mülakat randevusunu iptal eder ve METHOD:CANCEL .ics maili gönderir",
)
async def cancel_candidate_schedule(
    token: str,
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        return await calendar_service.cancel_schedule(token=token, db=db)
    except CalendarError as exc:
        raise _to_http_exc(exc) from exc


@router.get(
    "/invites/{token}/calendar.ics",
    summary="Planlanmış mülakat için RFC 5545 uyumlu `.ics` takvim dosyasını indirir",
)
async def download_schedule_ics(
    token: str,
    db: AsyncSession = Depends(get_db_session),
) -> Response:
    try:
        bundle = await calendar_service.get_schedule(token=token, db=db)
    except CalendarError as exc:
        raise _to_http_exc(exc) from exc

    method = "CANCEL" if bundle["schedule"]["status"] == "cancelled" else "REQUEST"
    return Response(
        content=bundle["ics_content"],
        media_type=f"text/calendar; method={method}; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="interview-invite.ics"',
        },
    )


@router.get(
    "/schedules",
    summary="Aktif şirkete ait planlanmış mülakat randevularını listeler",
)
async def list_scheduled_interviews(
    limit: int = Query(default=50, ge=1, le=200),
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    schedules = await calendar_service.list_schedules(
        org_id=_extract_org_id(current_user),
        limit=limit,
        db=db,
    )
    return {"total": len(schedules), "schedules": schedules}


@router.post(
    "/schedules/reminders/run",
    summary="Başlangıcına 15 dakika veya daha az kalan planlı mülakatlar için hatırlatma mailini tetikler",
)
async def run_schedule_15m_reminders(
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    return await calendar_service.process_due_15m_reminders(
        org_id=_extract_org_id(current_user),
        db=db,
    )
