"""Mülakat Planlama & RFC 5545 `.ics` Takvim Daveti (REQUEST / RESCHEDULE / CANCEL)
ve Google Calendar / Outlook tek tık ekleme servisi (P-06)."""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import status
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from db.models import InterviewInvite, InterviewSchedule, User, utc_now
from db.session import is_db_online
from services.auth_service import AuthError, auth_service, normalize_email
from services.email_service import email_service

logger = logging.getLogger(__name__)


class CalendarError(Exception):
    """Mülakat planlama veya `.ics` takvim üretim hatası."""

    def __init__(self, status_code: int, detail: str, code: str = "calendar_error") -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.code = code


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _try_uuid(raw: Optional[str]) -> Optional[uuid.UUID]:
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw).strip())
    except ValueError:
        return None


_FALLBACK_IANA_OFFSETS: Dict[str, timedelta] = {
    "UTC": timedelta(hours=0),
    "Etc/UTC": timedelta(hours=0),
    "Europe/Istanbul": timedelta(hours=3),
    "Europe/London": timedelta(hours=0),
    "Europe/Berlin": timedelta(hours=1),
    "Europe/Paris": timedelta(hours=1),
    "Europe/Amsterdam": timedelta(hours=1),
    "America/New_York": timedelta(hours=-5),
    "America/Chicago": timedelta(hours=-6),
    "America/Los_Angeles": timedelta(hours=-8),
    "Asia/Dubai": timedelta(hours=4),
    "Asia/Tokyo": timedelta(hours=9),
}


def _resolve_timezone(tz_name: str) -> tuple[Any, str]:
    cleaned = (tz_name or "Europe/Istanbul").strip()
    try:
        tz = ZoneInfo(cleaned)
        return tz, tz.key
    except (ZoneInfoNotFoundError, KeyError, ValueError) as exc:
        if cleaned in _FALLBACK_IANA_OFFSETS:
            return timezone(_FALLBACK_IANA_OFFSETS[cleaned], name=cleaned), cleaned
        raise CalendarError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Geçersiz IANA saat dilimi: '{cleaned}' (ör. 'Europe/Istanbul', 'UTC').",
            code="invalid_timezone",
        ) from exc


def _escape_ics_text(value: str) -> str:
    return (
        (value or "")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def _fold_ics_line(line: str) -> str:
    """RFC 5545 75-octet satır katlama (folding) kuralını uygular."""
    encoded = line.encode("utf-8")
    if len(encoded) <= 75:
        return line
    chunks: List[str] = []
    current = ""
    for ch in line:
        candidate = current + ch
        limit = 75 if not chunks else 74
        if len(candidate.encode("utf-8")) > limit:
            chunks.append(current)
            current = ch
        else:
            current = candidate
    if current:
        chunks.append(current)
    return "\r\n ".join(chunks)


def _fmt_ics_utc(dt: datetime) -> str:
    utc_dt = _ensure_utc(dt) or utc_now()
    return utc_dt.strftime("%Y%m%dT%H%M%SZ")


def generate_ics_event(
    *,
    uid: str,
    summary: str,
    description: str,
    start_utc: datetime,
    end_utc: datetime,
    location: str,
    organizer_email: str,
    organizer_name: str = "AI Mülakat Ekibi",
    attendees: Optional[List[Dict[str, str]]] = None,
    method: str = "REQUEST",
    sequence: int = 0,
    dtstamp: Optional[datetime] = None,
) -> str:
    """RFC 5545 uyumlu `.ics` toplantı daveti (`METHOD:REQUEST` veya `METHOD:CANCEL`) üretir."""
    norm_method = "CANCEL" if (method or "").upper() == "CANCEL" else "REQUEST"
    event_status = "CANCELLED" if norm_method == "CANCEL" else "CONFIRMED"
    stamp = _fmt_ics_utc(dtstamp or utc_now())

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//AI Interview Simulator//Scheduling Engine//TR",
        "CALSCALE:GREGORIAN",
        f"METHOD:{norm_method}",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{stamp}",
        f"DTSTART:{_fmt_ics_utc(start_utc)}",
        f"DTEND:{_fmt_ics_utc(end_utc)}",
        f"SEQUENCE:{int(sequence)}",
        f"STATUS:{event_status}",
        f"SUMMARY:{_escape_ics_text(summary)}",
        f"DESCRIPTION:{_escape_ics_text(description)}",
        f"LOCATION:{_escape_ics_text(location)}",
        f"URL:{location}",
        f"ORGANIZER;CN={_escape_ics_text(organizer_name)}:mailto:{organizer_email}",
    ]

    seen_emails: set[str] = set()
    for att in attendees or []:
        att_email = (att.get("email") or "").strip().lower()
        if not att_email or att_email in seen_emails:
            continue
        seen_emails.add(att_email)
        att_name = _escape_ics_text(att.get("name") or att_email)
        lines.append(
            f"ATTENDEE;CN={att_name};ROLE=REQ-PARTICIPANT;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:{att_email}"
        )

    if norm_method == "REQUEST":
        lines.extend(
            [
                "BEGIN:VALARM",
                "TRIGGER:-PT15M",
                "ACTION:DISPLAY",
                f"DESCRIPTION:{_escape_ics_text(summary + ' 15 dakika içinde başlıyor.')}",
                "END:VALARM",
            ]
        )

    lines.extend(["END:VEVENT", "END:VCALENDAR"])
    return "\r\n".join(_fold_ics_line(line) for line in lines) + "\r\n"


def build_calendar_links(
    *,
    title: str,
    description: str,
    location: str,
    start_utc: datetime,
    end_utc: datetime,
    timezone_name: str,
    invite_token: str,
) -> Dict[str, str]:
    """Google Calendar, Outlook Web ve doğrudan `.ics` indirme linklerini üretir."""
    start_ics = _fmt_ics_utc(start_utc)
    end_ics = _fmt_ics_utc(end_utc)
    google_params = urlencode(
        {
            "action": "TEMPLATE",
            "text": title,
            "dates": f"{start_ics}/{end_ics}",
            "details": description,
            "location": location,
            "ctz": timezone_name,
        }
    )
    outlook_params = urlencode(
        {
            "path": "/calendar/action/compose",
            "rru": "addevent",
            "subject": title,
            "startdt": (_ensure_utc(start_utc) or utc_now()).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "enddt": (_ensure_utc(end_utc) or utc_now()).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "body": description,
            "location": location,
        }
    )
    base = (settings.INVITE_BASE_URL or "").strip().rstrip("/")
    ics_path = f"/api/v1/invites/{invite_token}/calendar.ics"
    return {
        "google_calendar_url": f"https://calendar.google.com/calendar/render?{google_params}",
        "outlook_calendar_url": f"https://outlook.live.com/calendar/0/deeplink/compose?{outlook_params}",
        "ics_download_url": f"{base}{ics_path}" if base else ics_path,
    }


def _build_meeting_url(invite_token: str) -> str:
    base = (settings.INVITE_BASE_URL or "").strip().rstrip("/")
    path = f"/?invite={invite_token}"
    return f"{base}{path}" if base else f"https://app.ai-interview.local{path}"


def _format_local_datetime(dt_utc: datetime, timezone_name: str) -> str:
    try:
        tz_obj, tz_label = _resolve_timezone(timezone_name)
        local_dt = (_ensure_utc(dt_utc) or utc_now()).astimezone(tz_obj)
        return f"{local_dt.strftime('%d.%m.%Y %H:%M')} ({tz_label})"
    except Exception:
        return (_ensure_utc(dt_utc) or utc_now()).strftime("%d.%m.%Y %H:%M UTC")


def _row_to_schedule_dict(row: InterviewSchedule) -> Dict[str, Any]:
    return {
        "id": str(row.id),
        "org_id": str(row.org_id) if row.org_id else None,
        "session_id": str(row.session_id),
        "invite_token": row.invite_token,
        "ics_uid": row.ics_uid,
        "sequence": int(row.sequence),
        "status": row.status,
        "candidate_name": row.candidate_name,
        "candidate_email": row.candidate_email,
        "organizer_email": row.organizer_email,
        "role_title": row.role_title,
        "scheduled_start": _ensure_utc(row.scheduled_start),
        "scheduled_end": _ensure_utc(row.scheduled_end),
        "duration_minutes": int(row.duration_minutes),
        "timezone": row.timezone,
        "meeting_url": row.meeting_url,
        "reminder_15m_sent_at": _ensure_utc(row.reminder_15m_sent_at),
        "created_at": _ensure_utc(row.created_at),
        "updated_at": _ensure_utc(row.updated_at),
    }


def _format_schedule_public(rec: Dict[str, Any]) -> Dict[str, Any]:
    start_dt = _ensure_utc(rec["scheduled_start"]) or utc_now()
    end_dt = _ensure_utc(rec["scheduled_end"]) or (start_dt + timedelta(minutes=30))
    return {
        "id": str(rec["id"]),
        "org_id": str(rec["org_id"]) if rec.get("org_id") else None,
        "session_id": str(rec["session_id"]),
        "invite_token": rec["invite_token"],
        "ics_uid": rec["ics_uid"],
        "sequence": int(rec["sequence"]),
        "status": rec["status"],
        "candidate_name": rec["candidate_name"],
        "candidate_email": rec.get("candidate_email"),
        "organizer_email": rec.get("organizer_email"),
        "role_title": rec["role_title"],
        "scheduled_start": start_dt.isoformat(),
        "scheduled_end": end_dt.isoformat(),
        "scheduled_local_display": _format_local_datetime(start_dt, rec["timezone"]),
        "duration_minutes": int(rec["duration_minutes"]),
        "timezone": rec["timezone"],
        "meeting_url": rec["meeting_url"],
        "reminder_15m_sent_at": (
            _ensure_utc(rec["reminder_15m_sent_at"]).isoformat()
            if rec.get("reminder_15m_sent_at")
            else None
        ),
        "created_at": _ensure_utc(rec["created_at"]).isoformat() if rec.get("created_at") else None,
        "updated_at": _ensure_utc(rec["updated_at"]).isoformat() if rec.get("updated_at") else None,
    }


class CalendarService:
    """PostgreSQL + bellek içi yedekli mülakat planlama, `.ics` davet ve 15 dk hatırlatma servisi."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._schedules_by_token: Dict[str, Dict[str, Any]] = {}

    def reset_in_memory_state(self) -> None:
        self._schedules_by_token.clear()

    async def _load_invite_for_scheduling(
        self,
        token: str,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        clean_token = (token or "").strip()
        if not clean_token:
            raise CalendarError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Davet jetonu bulunamadı.",
            )
        now = utc_now()

        if db is not None and is_db_online():
            try:
                row = (
                    await db.execute(
                        select(InterviewInvite).where(InterviewInvite.token == clean_token)
                    )
                ).scalar_one_or_none()
                if row is not None:
                    if row.used_at is not None:
                        raise CalendarError(
                            status_code=status.HTTP_410_GONE,
                            detail="Bu davet linki daha önce kullanıldığı için yeniden planlanamaz.",
                        )
                    exp = _ensure_utc(row.expires_at)
                    if exp is not None and exp <= now:
                        raise CalendarError(
                            status_code=status.HTTP_410_GONE,
                            detail="Bu davet linkinin süresi dolmuş.",
                        )
                    organizer_email: Optional[str] = None
                    if row.created_by_user_id is not None:
                        u_row = (
                            await db.execute(select(User).where(User.id == row.created_by_user_id))
                        ).scalar_one_or_none()
                        if u_row is not None:
                            organizer_email = u_row.email
                    return {
                        "token": row.token,
                        "session_id": str(row.session_id),
                        "org_id": str(row.org_id) if row.org_id else None,
                        "candidate_name": row.candidate_name or "Davetli Aday",
                        "candidate_email": row.candidate_email,
                        "organizer_email": organizer_email,
                        "role_title": row.role_title or "Senior Backend Developer",
                        "expires_at": exp,
                    }
            except CalendarError:
                raise
            except Exception as exc:
                logger.warning("Planlama davet DB okuma atlandı: %s", exc)

        rec = auth_service._invites_by_token.get(clean_token)
        if rec is None:
            raise CalendarError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Davet linki bulunamadı veya geçersiz.",
            )
        if rec.get("used_at") is not None:
            raise CalendarError(
                status_code=status.HTTP_410_GONE,
                detail="Bu davet linki daha önce kullanıldığı için yeniden planlanamaz.",
            )
        exp = _ensure_utc(rec.get("expires_at"))
        if exp is not None and exp <= now:
            raise CalendarError(
                status_code=status.HTTP_410_GONE,
                detail="Bu davet linkinin süresi dolmuş.",
            )
        organizer_email = None
        creator_id = rec.get("created_by_user_id")
        if creator_id:
            creator = await auth_service.get_user_by_id(creator_id, db=db)
            if creator:
                organizer_email = creator.get("email")
        return {
            "token": rec["token"],
            "session_id": rec["session_id"],
            "org_id": rec.get("org_id"),
            "candidate_name": rec.get("candidate_name") or "Davetli Aday",
            "candidate_email": rec.get("candidate_email"),
            "organizer_email": organizer_email,
            "role_title": rec.get("role_title") or "Senior Backend Developer",
            "expires_at": exp,
        }

    async def _load_existing_schedule(
        self,
        token: str,
        db: Optional[AsyncSession] = None,
    ) -> Optional[Dict[str, Any]]:
        if db is not None and is_db_online():
            try:
                row = (
                    await db.execute(
                        select(InterviewSchedule).where(InterviewSchedule.invite_token == token)
                    )
                ).scalar_one_or_none()
                if row is not None:
                    return _row_to_schedule_dict(row)
            except Exception:
                pass
        async with self._lock:
            rec = self._schedules_by_token.get(token)
            return dict(rec) if rec is not None else None

    def _build_ics_and_links(self, rec: Dict[str, Any], *, method: str) -> Dict[str, Any]:
        summary = f"AI Mülakat: {rec['role_title']} — {rec['candidate_name']}"
        local_str = _format_local_datetime(rec["scheduled_start"], rec["timezone"])
        description = (
            f"Aday: {rec['candidate_name']}\n"
            f"Pozisyon: {rec['role_title']}\n"
            f"Tarih/Saat: {local_str}\n"
            f"Mülakat Linki: {rec['meeting_url']}"
        )
        org_email = rec.get("organizer_email") or settings.EMAIL_FROM_ADDRESS
        attendees: List[Dict[str, str]] = []
        if rec.get("candidate_email"):
            attendees.append({"email": rec["candidate_email"], "name": rec["candidate_name"]})
        if rec.get("organizer_email"):
            attendees.append({"email": rec["organizer_email"], "name": "İK / Mülakat Sahibi"})

        ics_content = generate_ics_event(
            uid=rec["ics_uid"],
            summary=summary,
            description=description,
            start_utc=rec["scheduled_start"],
            end_utc=rec["scheduled_end"],
            location=rec["meeting_url"],
            organizer_email=org_email,
            attendees=attendees,
            method=method,
            sequence=rec["sequence"],
        )
        links = build_calendar_links(
            title=summary,
            description=description,
            location=rec["meeting_url"],
            start_utc=rec["scheduled_start"],
            end_utc=rec["scheduled_end"],
            timezone_name=rec["timezone"],
            invite_token=rec["invite_token"],
        )
        return {"ics_content": ics_content, **links}

    async def schedule_invite(
        self,
        *,
        token: str,
        scheduled_start: str,
        timezone_name: str = "Europe/Istanbul",
        duration_minutes: int = 30,
        candidate_email: Optional[str] = None,
        candidate_name: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        invite = await self._load_invite_for_scheduling(token, db=db)
        tz_info, tz_key = _resolve_timezone(timezone_name)

        try:
            raw_str = (scheduled_start or "").strip().replace("Z", "+00:00")
            parsed_dt = datetime.fromisoformat(raw_str)
        except ValueError as exc:
            raise CalendarError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Geçersiz ISO-8601 tarih/saat formatı (ör. '2026-12-01T14:00:00').",
                code="invalid_datetime",
            ) from exc

        if parsed_dt.tzinfo is None:
            parsed_dt = parsed_dt.replace(tzinfo=tz_info)
        start_utc = parsed_dt.astimezone(timezone.utc)
        now = utc_now()
        if start_utc <= now - timedelta(minutes=1):
            raise CalendarError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Mülakat başlangıç zamanı gelecekte bir tarih olmalıdır.",
                code="schedule_in_past",
            )

        dur = int(duration_minutes)
        if dur < 10 or dur > 180:
            raise CalendarError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Mülakat süresi 10 ile 180 dakika arasında olmalıdır.",
            )
        end_utc = start_utc + timedelta(minutes=dur)

        effective_cand_email = invite.get("candidate_email")
        if candidate_email:
            try:
                effective_cand_email = normalize_email(candidate_email)
            except AuthError as exc:
                raise CalendarError(
                    status_code=exc.status_code, detail=exc.detail, code=exc.code
                ) from exc
        effective_cand_name = (candidate_name or "").strip() or invite["candidate_name"]

        existing = await self._load_existing_schedule(invite["token"], db=db)
        is_reschedule = existing is not None
        schedule_id = existing["id"] if existing else str(uuid.uuid4())
        ics_uid = (
            existing["ics_uid"]
            if existing
            else f"interview-{invite['session_id']}@ai-interview.local"
        )
        sequence = (int(existing["sequence"]) + 1) if existing else 0
        status_val = "rescheduled" if is_reschedule else "scheduled"
        meeting_url = _build_meeting_url(invite["token"])

        rec: Dict[str, Any] = {
            "id": schedule_id,
            "org_id": invite.get("org_id"),
            "session_id": invite["session_id"],
            "invite_token": invite["token"],
            "ics_uid": ics_uid,
            "sequence": sequence,
            "status": status_val,
            "candidate_name": effective_cand_name,
            "candidate_email": effective_cand_email,
            "organizer_email": invite.get("organizer_email"),
            "role_title": invite["role_title"],
            "scheduled_start": start_utc,
            "scheduled_end": end_utc,
            "duration_minutes": dur,
            "timezone": tz_key,
            "meeting_url": meeting_url,
            "reminder_15m_sent_at": None,
            "created_at": existing["created_at"] if existing else now,
            "updated_at": now,
        }

        stored_in_db = False
        if db is not None and is_db_online():
            try:
                row = (
                    await db.execute(
                        select(InterviewSchedule).where(
                            InterviewSchedule.invite_token == invite["token"]
                        )
                    )
                ).scalar_one_or_none()
                if row is None:
                    row = InterviewSchedule(
                        id=uuid.UUID(schedule_id),
                        org_id=_try_uuid(invite.get("org_id")),
                        session_id=uuid.UUID(invite["session_id"]),
                        invite_token=invite["token"],
                        ics_uid=ics_uid,
                        sequence=sequence,
                        status=status_val,
                        candidate_name=effective_cand_name,
                        candidate_email=effective_cand_email,
                        organizer_email=invite.get("organizer_email"),
                        role_title=invite["role_title"],
                        scheduled_start=start_utc,
                        scheduled_end=end_utc,
                        duration_minutes=dur,
                        timezone=tz_key,
                        meeting_url=meeting_url,
                        reminder_15m_sent_at=None,
                        created_at=now,
                        updated_at=now,
                    )
                    db.add(row)
                else:
                    row.sequence = sequence
                    row.status = status_val
                    row.candidate_name = effective_cand_name
                    row.candidate_email = effective_cand_email
                    row.scheduled_start = start_utc
                    row.scheduled_end = end_utc
                    row.duration_minutes = dur
                    row.timezone = tz_key
                    row.reminder_15m_sent_at = None
                    row.updated_at = now
                await db.commit()
                stored_in_db = True
            except Exception as exc:
                logger.warning("Planlama DB kaydı atlandı: %s", exc)
                try:
                    await db.rollback()
                except Exception:
                    pass

        if not stored_in_db:
            async with self._lock:
                self._schedules_by_token[invite["token"]] = rec

        cal_bundle = self._build_ics_and_links(rec, method="REQUEST")
        ics_attachment = {
            "filename": "interview-invite.ics",
            "content": cal_bundle["ics_content"],
            "content_type": "text/calendar; method=REQUEST; charset=utf-8",
        }
        local_display = _format_local_datetime(start_utc, tz_key)

        recipients: List[Dict[str, str]] = []
        if effective_cand_email:
            recipients.append({"email": effective_cand_email, "name": effective_cand_name})
        if invite.get("organizer_email") and invite["organizer_email"] != effective_cand_email:
            recipients.append({"email": invite["organizer_email"], "name": "İK / Mülakat Sahibi"})

        deliveries: List[Dict[str, Any]] = []
        for target in recipients:
            log_item = await email_service.send_templated_email(
                template_key="interview_scheduled",
                recipient_email=target["email"],
                recipient_name=target["name"],
                variables={
                    "aday_adi": effective_cand_name,
                    "pozisyon": invite["role_title"],
                    "link": meeting_url,
                    "son_tarih": local_display,
                },
                org_id=invite.get("org_id"),
                session_id=invite["session_id"],
                invite_token=invite["token"],
                attachments=[ics_attachment],
                db=db,
            )
            deliveries.append(
                {
                    "recipient_email": target["email"],
                    "status": log_item["status"],
                    "log_id": log_item["id"],
                }
            )

        return {
            "schedule": _format_schedule_public(rec),
            "ics_content": cal_bundle["ics_content"],
            "google_calendar_url": cal_bundle["google_calendar_url"],
            "outlook_calendar_url": cal_bundle["outlook_calendar_url"],
            "ics_download_url": cal_bundle["ics_download_url"],
            "email_deliveries": deliveries,
        }

    async def get_schedule(
        self,
        token: str,
        *,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        rec = await self._load_existing_schedule(token, db=db)
        if rec is None:
            raise CalendarError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Bu davet linki için planlanmış bir randevu bulunamadı.",
            )
        method = "CANCEL" if rec["status"] == "cancelled" else "REQUEST"
        cal_bundle = self._build_ics_and_links(rec, method=method)
        return {
            "schedule": _format_schedule_public(rec),
            "ics_content": cal_bundle["ics_content"],
            "google_calendar_url": cal_bundle["google_calendar_url"],
            "outlook_calendar_url": cal_bundle["outlook_calendar_url"],
            "ics_download_url": cal_bundle["ics_download_url"],
        }

    async def cancel_schedule(
        self,
        token: str,
        *,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        existing = await self._load_existing_schedule(token, db=db)
        if existing is None:
            raise CalendarError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="İptal edilecek planlanmış randevu bulunamadı.",
            )
        now = utc_now()
        new_seq = int(existing["sequence"]) + 1
        existing["sequence"] = new_seq
        existing["status"] = "cancelled"
        existing["updated_at"] = now

        if db is not None and is_db_online():
            try:
                row = (
                    await db.execute(
                        select(InterviewSchedule).where(InterviewSchedule.invite_token == token)
                    )
                ).scalar_one_or_none()
                if row is not None:
                    row.sequence = new_seq
                    row.status = "cancelled"
                    row.updated_at = now
                    await db.commit()
            except Exception as exc:
                logger.warning("Randevu iptali DB güncellemesi atlandı: %s", exc)
                try:
                    await db.rollback()
                except Exception:
                    pass

        async with self._lock:
            if token in self._schedules_by_token:
                self._schedules_by_token[token] = dict(existing)

        cal_bundle = self._build_ics_and_links(existing, method="CANCEL")
        cancel_att = {
            "filename": "interview-cancel.ics",
            "content": cal_bundle["ics_content"],
            "content_type": "text/calendar; method=CANCEL; charset=utf-8",
        }
        local_display = _format_local_datetime(existing["scheduled_start"], existing["timezone"])

        recipients: List[str] = []
        if existing.get("candidate_email"):
            recipients.append(existing["candidate_email"])
        if existing.get("organizer_email") and existing["organizer_email"] not in recipients:
            recipients.append(existing["organizer_email"])

        for rcpt in recipients:
            await email_service.send_templated_email(
                template_key="interview_cancelled",
                recipient_email=rcpt,
                recipient_name=existing["candidate_name"],
                variables={
                    "aday_adi": existing["candidate_name"],
                    "pozisyon": existing["role_title"],
                    "link": existing["meeting_url"],
                    "son_tarih": local_display,
                },
                org_id=existing.get("org_id"),
                session_id=existing["session_id"],
                invite_token=existing["invite_token"],
                attachments=[cancel_att],
                db=db,
            )

        return {
            "cancelled": True,
            "schedule": _format_schedule_public(existing),
            "ics_content": cal_bundle["ics_content"],
        }

    async def list_schedules(
        self,
        *,
        org_id: Optional[str] = None,
        limit: int = 50,
        db: Optional[AsyncSession] = None,
    ) -> List[Dict[str, Any]]:
        target_org = str(org_id).strip() if org_id else None

        if db is not None and is_db_online():
            try:
                stmt = select(InterviewSchedule)
                if target_org:
                    stmt = stmt.where(InterviewSchedule.org_id == uuid.UUID(target_org))
                stmt = stmt.order_by(desc(InterviewSchedule.scheduled_start)).limit(limit)
                rows = (await db.execute(stmt)).scalars().all()
                return [_format_schedule_public(_row_to_schedule_dict(r)) for r in rows]
            except Exception as exc:
                logger.warning("Randevu listesi DB okuma atlandı: %s", exc)

        async with self._lock:
            items = list(self._schedules_by_token.values())
        if target_org:
            items = [i for i in items if str(i.get("org_id") or "") == target_org]
        items.sort(key=lambda i: i["scheduled_start"], reverse=True)
        return [_format_schedule_public(i) for i in items[:limit]]

    async def process_due_15m_reminders(
        self,
        *,
        now: Optional[datetime] = None,
        org_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        """Başlangıcına <= 15 dakika kalan aktif planlı mülakatlar için hatırlatma gönderir (idempotent)."""
        current_time = _ensure_utc(now) or utc_now()
        window_end = current_time + timedelta(minutes=15)
        target_org = str(org_id).strip() if org_id else None

        due_records: List[Dict[str, Any]] = []
        using_db = False

        if db is not None and is_db_online():
            try:
                stmt = select(InterviewSchedule).where(
                    InterviewSchedule.status.in_(["scheduled", "rescheduled"]),
                    InterviewSchedule.reminder_15m_sent_at.is_(None),
                    InterviewSchedule.scheduled_start > current_time,
                    InterviewSchedule.scheduled_start <= window_end,
                )
                if target_org:
                    stmt = stmt.where(InterviewSchedule.org_id == uuid.UUID(target_org))
                rows = (await db.execute(stmt)).scalars().all()
                for row in rows:
                    due_records.append(_row_to_schedule_dict(row))
                using_db = True
            except Exception as exc:
                logger.warning("15 dk hatırlatma DB sorgusu atlandı: %s", exc)

        if not using_db:
            async with self._lock:
                for rec in self._schedules_by_token.values():
                    if rec["status"] not in {"scheduled", "rescheduled"}:
                        continue
                    if rec.get("reminder_15m_sent_at") is not None:
                        continue
                    if target_org and str(rec.get("org_id") or "") != target_org:
                        continue
                    start_dt = _ensure_utc(rec["scheduled_start"])
                    if start_dt and current_time < start_dt <= window_end:
                        due_records.append(dict(rec))

        sent_count = 0
        for rec in due_records:
            if not rec.get("candidate_email"):
                continue
            local_display = _format_local_datetime(rec["scheduled_start"], rec["timezone"])
            await email_service.send_templated_email(
                template_key="schedule_reminder_15m",
                recipient_email=rec["candidate_email"],
                recipient_name=rec["candidate_name"],
                variables={
                    "aday_adi": rec["candidate_name"],
                    "pozisyon": rec["role_title"],
                    "link": rec["meeting_url"],
                    "son_tarih": local_display,
                },
                org_id=rec.get("org_id"),
                session_id=rec["session_id"],
                invite_token=rec["invite_token"],
                db=db,
            )
            sent_count += 1
            if using_db and db is not None:
                row = (
                    await db.execute(
                        select(InterviewSchedule).where(
                            InterviewSchedule.invite_token == rec["invite_token"]
                        )
                    )
                ).scalar_one_or_none()
                if row is not None:
                    row.reminder_15m_sent_at = current_time
                    await db.commit()
            else:
                async with self._lock:
                    if rec["invite_token"] in self._schedules_by_token:
                        self._schedules_by_token[rec["invite_token"]][
                            "reminder_15m_sent_at"
                        ] = current_time

        return {
            "checked_schedules": len(due_records),
            "sent_15m": sent_count,
        }


calendar_service = CalendarService()
