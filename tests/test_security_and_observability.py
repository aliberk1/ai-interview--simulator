import io
import json
import logging
import uuid

import httpx
import pytest
from pypdf import PdfWriter

from main import app
from services import observability as obs, resume_service
from services.session_manager import session_manager
from services.liveavatar_service import liveavatar_service


@pytest.mark.parametrize(
    "origin",
    [
        "*",
        "http://example.org",
        "https://*.example.org",
        "https://example.org/path",
        "https://user@example.org",
        "https://example.org?x",
        "https://a..org",
        "https://a.org:0",
    ],
)
def test_origins(origin):
    with pytest.raises(ValueError):
        obs.validate_origins([origin])
    obs.validate_origins(["https://interview.example.org", "https://admin.example.org:8443"])


async def test_pdf_guards(monkeypatch):
    with pytest.raises(ValueError, match="imza"):
        await resume_service.extract_text_from_pdf_bytes(b"not a PDF")
    monkeypatch.setattr(resume_service.settings, "MAX_RESUME_FILE_SIZE_MB", 1)
    with pytest.raises(ValueError, match="boyut"):
        await resume_service.extract_text_from_pdf_bytes(b"%PDF-" + bytes(1024 * 1024))
    writer = PdfWriter()
    for i in range(51):
        writer.add_blank_page(width=100, height=100)
    buf = io.BytesIO()
    writer.write(buf)
    with pytest.raises(ValueError, match="50"):
        await resume_service.extract_text_from_pdf_bytes(buf.getvalue())


async def test_headers_log_and_metrics(monkeypatch):
    monkeypatch.setattr(obs, "llm_errors", 3)
    monkeypatch.setattr(obs, "last_ttfb", 125)
    monkeypatch.setattr(session_manager, "_sessions", {})
    monkeypatch.setattr(liveavatar_service, "_sessions", {})
    logs = io.StringIO()
    handler = logging.StreamHandler(logs)
    handler.setFormatter(obs.ProductionFormatter())
    obs.logger.addHandler(handler)
    monkeypatch.setattr(obs.logger, "level", logging.INFO)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=obs.Requests(app)), base_url="http://local"
        ) as client:
            result = await client.get("/metrics?secret=should-not-appear")
        assert result.status_code == 200
        assert result.headers["x-frame-options"] == "DENY"
        assert result.headers["x-content-type-options"] == "nosniff"
        assert result.headers["referrer-policy"] == "no-referrer"
        assert "frame-ancestors 'none'" in result.headers["content-security-policy"]
        uuid.UUID(result.headers["x-request-id"])
        assert "active_ws_sessions 0" in result.text
        assert "liveavatar_active_sessions 0" in result.text
        assert "tts_ttfb_ms 125" in result.text
        assert "llm_errors_total 3" in result.text
        assert "should-not-appear" not in logs.getvalue()
        record = json.loads(logs.getvalue())
        assert record["request_id"] == result.headers["x-request-id"]
        assert record["latency_ms"] >= 0 and "session_id" in record and "turn_id" in record
        assert obs.request_id.get() is None
    finally:
        obs.logger.removeHandler(handler)
