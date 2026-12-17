"""Şeffaf dürüstlük sinyalleri (yumuşak proctoring) ve kurumsal KVKK denetim izi (AuditLog) servisi (P-11)."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import AuditLog
from db.session import is_db_online

VALID_INTEGRITY_SIGNAL_TYPES = frozenset({"tab_away", "code_bulk_paste"})


def _try_uuid(raw: Optional[str]) -> Optional[uuid.UUID]:
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw).strip())
    except ValueError:
        return None


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def record_integrity_signal(
    profile: Dict[str, Any],
    *,
    signal_type: str,
    duration_ms: Optional[int] = None,
    char_count: Optional[int] = None,
    detail: Optional[str] = None,
) -> Dict[str, Any]:
    if signal_type not in VALID_INTEGRITY_SIGNAL_TYPES:
        raise ValueError("Desteklenmeyen dürüstlük sinyali tipi.")
    event = {
        "id": f"sig_{uuid.uuid4().hex[:10]}",
        "type": signal_type,
        "duration_ms": int(duration_ms) if isinstance(duration_ms, (int, float)) and duration_ms >= 0 else None,
        "char_count": int(char_count) if isinstance(char_count, (int, float)) and char_count >= 0 else None,
        "detail": (detail or "").strip()[:240],
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    events: List[Dict[str, Any]] = list(profile.get("integrity_signals") or [])
    events.append(event)
    profile["integrity_signals"] = events[-100:]
    return event


def summarize_integrity_signals(profile: Dict[str, Any]) -> Dict[str, Any]:
    events = [
        e for e in (profile.get("integrity_signals") or []) if isinstance(e, dict)
    ]
    tab_events = [e for e in events if e.get("type") == "tab_away"]
    paste_events = [e for e in events if e.get("type") == "code_bulk_paste"]
    total_away_ms = sum(int(e.get("duration_ms") or 0) for e in tab_events)
    total_pasted_chars = sum(int(e.get("char_count") or 0) for e in paste_events)
    return {
        "tab_switches": len(tab_events),
        "total_away_seconds": round(total_away_ms / 1000.0, 1),
        "bulk_paste_count": len(paste_events),
        "total_pasted_chars": total_pasted_chars,
        "events": events[-30:],
        "notice": "Bu sinyaller yalnızca bilgilendirme amaçlıdır; otomatik eleme kararı üretmez.",
    }


class AuditService:
    def __init__(self) -> None:
        self._logs: List[Dict[str, Any]] = []

    def reset(self) -> None:
        self._logs.clear()

    async def record_event(
        self,
        *,
        action: str,
        resource_type: str,
        resource_id: str,
        actor_email: str = "system@local",
        actor_role: str = "recruiter",
        org_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        now = datetime.now(timezone.utc)
        log_id = uuid.uuid4()
        entry = {
            "id": str(log_id),
            "org_id": str(org_id) if org_id else None,
            "actor_email": (actor_email or "anonymous@local").strip(),
            "actor_role": (actor_role or "recruiter").strip(),
            "action": action.strip(),
            "resource_type": resource_type.strip(),
            "resource_id": str(resource_id).strip(),
            "metadata": dict(metadata or {}),
            "created_at": now.isoformat(),
        }
        self._logs.append(entry)
        if len(self._logs) > 1000:
            del self._logs[:-1000]

        if db is not None and is_db_online():
            try:
                db.add(
                    AuditLog(
                        id=log_id,
                        org_id=_try_uuid(org_id),
                        actor_email=entry["actor_email"],
                        actor_role=entry["actor_role"],
                        action=entry["action"],
                        resource_type=entry["resource_type"],
                        resource_id=entry["resource_id"],
                        metadata_json=entry["metadata"],
                        created_at=now,
                    )
                )
                await db.commit()
            except Exception:
                pass
        return entry

    async def list_logs(
        self,
        *,
        org_id: Optional[str] = None,
        action: Optional[str] = None,
        resource_id: Optional[str] = None,
        limit: int = 100,
        db: Optional[AsyncSession] = None,
    ) -> List[Dict[str, Any]]:
        if db is not None and is_db_online():
            try:
                stmt = select(AuditLog)
                if org_id:
                    oid = _try_uuid(org_id)
                    if oid is not None:
                        stmt = stmt.where(AuditLog.org_id == oid)
                if action:
                    stmt = stmt.where(AuditLog.action == action)
                if resource_id:
                    stmt = stmt.where(AuditLog.resource_id == str(resource_id))
                rows = (
                    await db.execute(stmt.order_by(desc(AuditLog.created_at)).limit(limit))
                ).scalars().all()
                if rows:
                    return [
                        {
                            "id": str(r.id),
                            "org_id": str(r.org_id) if r.org_id else None,
                            "actor_email": r.actor_email,
                            "actor_role": r.actor_role,
                            "action": r.action,
                            "resource_type": r.resource_type,
                            "resource_id": r.resource_id,
                            "metadata": dict(r.metadata_json or {}),
                            "created_at": _ensure_utc(r.created_at).isoformat(),
                        }
                        for r in rows
                    ]
            except Exception:
                pass

        items = list(reversed(self._logs))
        if org_id:
            items = [x for x in items if str(x.get("org_id") or "") == str(org_id)]
        if action:
            items = [x for x in items if x.get("action") == action]
        if resource_id:
            items = [x for x in items if str(x.get("resource_id")) == str(resource_id)]
        return items[:limit]


audit_service = AuditService()
