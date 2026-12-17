"""Interview retention. Never run cleanup implicitly during application startup."""

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import delete, select

from config import settings
from db.models import InterviewSession
from db import rag
from services.session_manager import session_manager


def consent_record(token):
    return dict(
        consent_at=datetime.now(timezone.utc).isoformat(),
        consent_version="v1",
        deletion_digest=hashlib.sha256(token.encode()).hexdigest(),
    )


async def delete_interview(db, session_id, token):
    return await _erase(db, session_id, token=token)


async def _erase(db, session_id, *, token=None, cutoff=None):
    sid = str(session_id)
    async with session_manager._global_lock:
        ctx = session_manager._sessions.get(sid)
        row = await db.scalar(
            select(InterviewSession).where(InterviewSession.id == session_id).with_for_update()
        )
        if cutoff is not None:
            if not row or row.created_at >= cutoff:
                return False
        else:
            profile = ((row.state_snapshot or {}).get("candidate_profile") or {}) if row else {}
            if (
                not row
                or not token
                or not secrets.compare_digest(
                    str(profile.get("deletion_digest", "")),
                    hashlib.sha256(token.encode()).hexdigest(),
                )
            ):
                raise HTTPException(404, "Oturum bulunamadı.")
        if ctx and (
            ctx.websocket or (ctx.active_response_task and not ctx.active_response_task.done())
        ):
            if cutoff is not None:
                return False
            raise HTTPException(409, "Önce görüşmeden çıkın.")
        # Session-owned documents, turns and invitations cascade in PostgreSQL.
        await db.execute(delete(InterviewSession).where(InterviewSession.id == session_id))
        await db.commit()
        rag._IN_MEMORY_CHUNKS[:] = [c for c in rag._IN_MEMORY_CHUNKS if c.session_id != session_id]
        session_manager._sessions.pop(sid, None)
        session_manager._session_archive.pop(sid, None)
        return True


async def cleanup_expired(db, now=None):
    days = settings.DATA_RETENTION_DAYS
    if days <= 0:
        return 0
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    ids = list(
        await db.scalars(select(InterviewSession.id).where(InterviewSession.created_at < cutoff))
    )
    count = 0
    for session_id in ids:
        if await _erase(db, session_id, cutoff=cutoff):
            count += 1
        else:
            await db.rollback()
    return count
