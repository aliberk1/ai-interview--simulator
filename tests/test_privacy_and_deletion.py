from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from schemas.interview import CreateInterviewRequest
from services import retention_service as service


def test_no_default_consent():
    for values in [{}, {"consent": False}]:
        with pytest.raises(ValidationError):
            CreateInterviewRequest(candidate_name="Test", **values)
    assert CreateInterviewRequest(candidate_name="Test", consent=True).consent
    assert service.consent_record("test")["consent_at"]


async def test_delete_and_retention(monkeypatch):
    sid = uuid4()
    now = datetime.now(timezone.utc)
    db = AsyncMock()
    profile = service.consent_record("test-token")
    row = SimpleNamespace(state_snapshot={"candidate_profile": profile}, created_at=now)
    db.scalar.return_value = row
    chunks = [SimpleNamespace(session_id=sid), SimpleNamespace(session_id=uuid4())]
    monkeypatch.setattr(service.rag, "_IN_MEMORY_CHUNKS", chunks)
    monkeypatch.setattr(service.session_manager, "_session_archive", {str(sid): {}})
    with pytest.raises(HTTPException):
        await service.delete_interview(db, sid, "wrong")
    db.execute.assert_not_awaited()
    await service.delete_interview(db, sid, "test-token")
    db.commit.assert_awaited_once()
    assert str(sid) not in service.session_manager._session_archive
    assert len(chunks) == 1 and chunks[0].session_id != sid
    monkeypatch.setattr(service.settings, "DATA_RETENTION_DAYS", 30)
    db.scalars.return_value = [sid]
    assert await service.cleanup_expired(db, now) == 0
    row.created_at = now - timedelta(days=31)
    assert await service.cleanup_expired(db, now) == 1
