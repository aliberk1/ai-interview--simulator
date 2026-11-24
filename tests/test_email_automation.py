"""P-05: E-posta Otomasyonu (SMTP TLS / Resend / SendGrid / Mock Outbox),
HTML Şablon Motoru, Otomatik Davet/Hatırlatma/Teşekkür Mailleri ve EmailLog regresyon test paketi."""

from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from db.models import EmailLog, EmailTemplate, OrgEmailSettings
from main import app
from services.auth_service import auth_service
from services.email_service import email_service, render_email_template


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _register_company(client: TestClient, name: str) -> dict:
    res = client.post(
        "/api/v1/auth/register",
        json={
            "email": f"hr-{uuid.uuid4().hex[:8]}@{name.lower().replace(' ', '')}.io",
            "password": "StrongPassword123!",
            "role": "recruiter",
            "full_name": f"{name} HR",
            "organization_name": name,
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def test_email_orm_models_have_required_columns() -> None:
    cfg_cols = set(OrgEmailSettings.__table__.columns.keys())
    assert {
        "id",
        "org_id",
        "provider",
        "from_email",
        "from_name",
        "smtp_host",
        "smtp_port",
        "smtp_use_tls",
        "api_key",
    } <= cfg_cols

    tpl_cols = set(EmailTemplate.__table__.columns.keys())
    assert {"id", "org_id", "template_key", "name", "subject", "html_body", "is_active"} <= tpl_cols

    log_cols = set(EmailLog.__table__.columns.keys())
    assert {
        "id",
        "org_id",
        "session_id",
        "invite_token",
        "template_key",
        "recipient_email",
        "status",
        "tracking_id",
        "opened_at",
        "sent_at",
    } <= log_cols


def test_template_rendering_and_xss_escaping() -> None:
    subj, html_out, plain = render_email_template(
        "Merhaba {{aday_adi}} — {{pozisyon}}",
        "<p>{{aday_adi}}</p><a href='{{link}}'>Katıl</a><span>{{son_tarih}}</span>",
        {
            "aday_adi": "Ayşe <script>alert(1)</script>",
            "pozisyon": "Staff Engineer",
            "link": "https://example.com/invite/abc",
            "son_tarih": "30.11.2026",
        },
        tracking_id="trk123",
    )
    assert "Staff Engineer" in subj
    assert "<script>" not in html_out
    assert "&lt;script&gt;" in html_out
    assert "https://example.com/invite/abc" in html_out
    assert "/api/v1/emails/track/trk123.gif" in html_out
    assert "Staff Engineer" not in plain or "Katıl" in plain


def test_settings_templates_preview_test_mail_and_open_tracking() -> None:
    auth_service.reset_in_memory_state()
    email_service.reset_in_memory_state()
    client = TestClient(app)

    org_a = _register_company(client, "Alpha Mail")
    org_b = _register_company(client, "Beta Mail")
    token_a = org_a["access_token"]
    token_b = org_b["access_token"]

    # Şirket A özel gönderen ve mock/outbox ayarlarını kaydeder
    upd_cfg = client.put(
        "/api/v1/emails/settings",
        json={
            "provider": "mock",
            "from_email": "kariyer@alphamail.io",
            "from_name": "Alpha Kariyer",
            "smtp_host": "smtp.alphamail.io",
            "smtp_port": 587,
            "smtp_password": "super-secret-smtp-password",
            "api_key": "re_secret_key_123456",
        },
        headers=_auth_header(token_a),
    )
    assert upd_cfg.status_code == 200, upd_cfg.text
    cfg_body = upd_cfg.json()
    assert cfg_body["from_email"] == "kariyer@alphamail.io"
    assert cfg_body["has_smtp_password"] is True
    assert "super-secret-smtp-password" not in str(cfg_body)
    assert "re_secret_key_123456" not in str(cfg_body)

    # Özel davet şablonu kaydetme & canlı önizleme
    upd_tpl = client.put(
        "/api/v1/emails/templates/interview_invite",
        json={
            "subject": "Alpha Özel Davet: {{aday_adi}} ({{pozisyon}})",
            "html_body": "<h1>Hoş geldin {{aday_adi}}</h1><p><a href='{{link}}'>Başla</a> ({{son_tarih}})</p>",
        },
        headers=_auth_header(token_a),
    )
    assert upd_tpl.status_code == 200
    assert upd_tpl.json()["is_custom"] is True

    prev = client.post(
        "/api/v1/emails/templates/interview_invite/preview",
        json={"variables": {"aday_adi": "Kerem", "pozisyon": "Backend Lead"}},
        headers=_auth_header(token_a),
    )
    assert prev.status_code == 200
    assert "Alpha Özel Davet: Kerem (Backend Lead)" == prev.json()["subject"]
    assert "Hoş geldin Kerem" in prev.json()["rendered_html"]

    # Test Maili Gönder
    test_res = client.post(
        "/api/v1/emails/test",
        json={
            "to_email": "aday.test@example.com",
            "template_key": "interview_invite",
            "candidate_name": "Selin Test",
            "role_title": "AI Architect",
        },
        headers=_auth_header(token_a),
    )
    assert test_res.status_code == 200
    test_log = test_res.json()["log"]
    assert test_res.json()["sent"] is True
    assert test_log["status"] == "sent"
    assert test_log["from_email"] == "kariyer@alphamail.io"
    tracking_id = test_log["tracking_id"]

    # Açılma takibi (tracking pixel) -> status = "opened"
    pixel_res = client.get(f"/api/v1/emails/track/{tracking_id}.gif")
    assert pixel_res.status_code == 200
    assert pixel_res.headers["content-type"] == "image/gif"

    logs_a = client.get("/api/v1/emails/logs", headers=_auth_header(token_a)).json()
    assert logs_a["total"] >= 1
    assert any(item["tracking_id"] == tracking_id and item["status"] == "opened" for item in logs_a["logs"])

    # Multi-tenant izolasyon: Şirket B, Şirket A'nın mail loglarını ve özel şablonunu görmez
    logs_b = client.get("/api/v1/emails/logs", headers=_auth_header(token_b)).json()
    assert all(item["tracking_id"] != tracking_id for item in logs_b["logs"])
    tpls_b = client.get("/api/v1/emails/templates", headers=_auth_header(token_b)).json()
    invite_tpl_b = next(t for t in tpls_b["templates"] if t["template_key"] == "interview_invite")
    assert invite_tpl_b["is_custom"] is False


def test_automatic_invite_reminders_and_thank_you_triggers() -> None:
    auth_service.reset_in_memory_state()
    email_service.reset_in_memory_state()
    client = TestClient(app)

    org = _register_company(client, "Auto Trigger Corp")
    token = org["access_token"]

    # 1) Aday daveti oluşturulduğunda otomatik `interview_invite` maili gider
    inv_24 = client.post(
        "/api/v1/invites",
        json={
            "candidate_name": "Ege Hatırlatma",
            "candidate_email": "ege.24h@example.com",
            "role_title": "Backend Engineer",
            "expires_in_hours": 12,
        },
        headers=_auth_header(token),
    )
    assert inv_24.status_code == 201, inv_24.text
    inv_24_body = inv_24.json()
    assert inv_24_body["email_status"] == "sent"

    inv_2 = client.post(
        "/api/v1/invites",
        json={
            "candidate_name": "Deniz Acil",
            "candidate_email": "deniz.2h@example.com",
            "role_title": "Data Engineer",
            "expires_in_hours": 1.5,
        },
        headers=_auth_header(token),
    )
    assert inv_2.status_code == 201

    # 2) Hatırlatma zamanlayıcısı 24s ve 2s eşiklerini yakalayıp birer kez gönderir
    rem1 = client.post("/api/v1/emails/reminders/run", headers=_auth_header(token))
    assert rem1.status_code == 200
    assert rem1.json()["sent_24h"] == 1
    assert rem1.json()["sent_2h"] == 1

    # İkinci çalıştırmada idempotent olmalı (aynı hatırlatma tekrar gitmemeli)
    rem2 = client.post("/api/v1/emails/reminders/run", headers=_auth_header(token))
    assert rem2.status_code == 200
    assert rem2.json()["total_sent"] == 0

    # 3) Mülakat değerlendirme raporu üretilince otomatik `interview_thank_you` maili (tek sefer) gider
    sid = inv_24_body["session_id"]
    rep1 = client.post(f"/api/v1/interviews/{sid}/report", headers=_auth_header(token))
    assert rep1.status_code == 200
    rep2 = client.post(f"/api/v1/interviews/{sid}/report", headers=_auth_header(token))
    assert rep2.status_code == 200

    thank_logs = client.get(
        "/api/v1/emails/logs?template_key=interview_thank_you",
        headers=_auth_header(token),
    ).json()
    matching_thanks = [
        item for item in thank_logs["logs"] if item["recipient_email"] == "ege.24h@example.com"
    ]
    assert len(matching_thanks) == 1


def test_smtp_tls_driver_and_failure_logging() -> None:
    email_service.reset_in_memory_state()
    org_id = str(uuid.uuid4())

    asyncio.run(
        email_service.update_org_settings(
            org_id=org_id,
            updates={
                "provider": "smtp",
                "from_email": "kariyer@sirket.com",
                "from_name": "Sirket IK",
                "smtp_host": "smtp.example.com",
                "smtp_port": 587,
                "smtp_username": "kariyer@sirket.com",
                "smtp_password": "app-password",
                "smtp_use_tls": True,
            },
        )
    )

    mock_server = MagicMock()
    mock_smtp_cls = MagicMock()
    mock_smtp_cls.return_value.__enter__.return_value = mock_server

    with patch("services.email_service.smtplib.SMTP", mock_smtp_cls):
        log_ok = asyncio.run(
            email_service.send_templated_email(
                template_key="interview_invite",
                recipient_email="aday@test.com",
                recipient_name="Test Aday",
                org_id=org_id,
            )
        )
    assert log_ok["status"] == "sent"
    mock_server.starttls.assert_called_once()
    mock_server.login.assert_called_once_with("kariyer@sirket.com", "app-password")
    mock_server.sendmail.assert_called_once()

    # SMTP bağlantı hatası durumunda EmailLog status='failed' olarak kaydedilmeli
    with patch("services.email_service.smtplib.SMTP", side_effect=OSError("SMTP unreachable")):
        log_fail = asyncio.run(
            email_service.send_templated_email(
                template_key="interview_invite",
                recipient_email="aday2@test.com",
                org_id=org_id,
            )
        )
    assert log_fail["status"] == "failed"
    assert "SMTP unreachable" in (log_fail["error_message"] or "")


def test_email_panel_ui_assets_are_served() -> None:
    client = TestClient(app)
    html = client.get("/").text
    assert 'id="emailModal"' in html
    assert 'id="emailTemplateForm"' in html
    assert 'id="emailTestSendBtn"' in html
    assert 'id="emailSettingsForm"' in html

    js_res = client.get("/frontend/js/email_panel.js")
    assert js_res.status_code == 200
    assert "initEmailPanel" in js_res.text
