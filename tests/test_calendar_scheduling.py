"""P-06: Mülakat Planlama, RFC 5545 `.ics` Takvim Daveti (REQUEST / RESCHEDULE / CANCEL),
Google Calendar / Outlook Linkleri ve 15 Dakika Önce Hatırlatma regresyon test paketi."""

from __future__ import annotations

import sys
import uuid
from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from db.models import InterviewSchedule, utc_now
from main import app
from services.auth_service import auth_service
from services.calendar_service import build_calendar_links, calendar_service, generate_ics_event
from services.email_service import email_service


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


def test_interview_schedule_orm_schema() -> None:
    cols = set(InterviewSchedule.__table__.columns.keys())
    assert {
        "id",
        "org_id",
        "session_id",
        "invite_token",
        "ics_uid",
        "sequence",
        "status",
        "scheduled_start",
        "scheduled_end",
        "duration_minutes",
        "timezone",
        "meeting_url",
        "reminder_15m_sent_at",
    } <= cols


def test_rfc5545_ics_generation_and_calendar_links() -> None:
    start = utc_now() + timedelta(days=2)
    end = start + timedelta(minutes=45)

    ics_req = generate_ics_event(
        uid="interview-123@ai-interview.local",
        summary="AI Mülakat: Backend Lead",
        description="Mülakat bağlantısı: https://app.example.com/?invite=tok1",
        start_utc=start,
        end_utc=end,
        location="https://app.example.com/?invite=tok1",
        organizer_email="kariyer@acme.io",
        attendees=[
            {"email": "aday@example.com", "name": "Ayşe Kaya"},
            {"email": "hr@acme.io", "name": "Acme HR"},
        ],
        method="REQUEST",
        sequence=0,
    )
    assert "BEGIN:VCALENDAR\r\n" in ics_req
    assert "METHOD:REQUEST\r\n" in ics_req
    assert "STATUS:CONFIRMED\r\n" in ics_req
    assert "SEQUENCE:0\r\n" in ics_req
    assert "BEGIN:VALARM\r\n" in ics_req
    assert "TRIGGER:-PT15M\r\n" in ics_req
    assert "END:VCALENDAR\r\n" in ics_req

    ics_cancel = generate_ics_event(
        uid="interview-123@ai-interview.local",
        summary="AI Mülakat: Backend Lead",
        description="İptal",
        start_utc=start,
        end_utc=end,
        location="https://app.example.com/?invite=tok1",
        organizer_email="kariyer@acme.io",
        method="CANCEL",
        sequence=2,
    )
    assert "METHOD:CANCEL\r\n" in ics_cancel
    assert "STATUS:CANCELLED\r\n" in ics_cancel
    assert "SEQUENCE:2\r\n" in ics_cancel
    assert "BEGIN:VALARM" not in ics_cancel

    links = build_calendar_links(
        title="AI Mülakat: Backend Lead",
        description="Detaylar",
        location="https://app.example.com/?invite=tok1",
        start_utc=start,
        end_utc=end,
        timezone_name="Europe/Istanbul",
        invite_token="tok1",
    )
    assert links["google_calendar_url"].startswith("https://calendar.google.com/calendar/render?")
    assert links["outlook_calendar_url"].startswith(
        "https://outlook.live.com/calendar/0/deeplink/compose?"
    )
    assert links["ics_download_url"].endswith("/api/v1/invites/tok1/calendar.ics")


def test_schedule_reschedule_cancel_ics_email_and_15m_reminder() -> None:
    auth_service.reset_in_memory_state()
    email_service.reset_in_memory_state()
    calendar_service.reset_in_memory_state()
    client = TestClient(app)

    org_a = _register_company(client, "Calendar Alpha")
    org_b = _register_company(client, "Calendar Beta")
    token_a = org_a["access_token"]
    token_b = org_b["access_token"]

    inv = client.post(
        "/api/v1/invites",
        json={
            "candidate_name": "Emre Planlı",
            "candidate_email": "emre.planli@example.com",
            "role_title": "Staff Backend Engineer",
            "expires_in_hours": 72,
        },
        headers=_auth_header(token_a),
    )
    assert inv.status_code == 201
    invite_token = inv.json()["token"]

    # Geçersiz timezone -> 422, geçmiş tarih -> 422
    bad_tz = client.post(
        f"/api/v1/invites/{invite_token}/schedule",
        json={
            "scheduled_start": (utc_now() + timedelta(days=1)).isoformat(),
            "timezone": "Mars/Olympus",
        },
    )
    assert bad_tz.status_code == 422

    past_dt = client.post(
        f"/api/v1/invites/{invite_token}/schedule",
        json={
            "scheduled_start": (utc_now() - timedelta(hours=2)).isoformat(),
            "timezone": "Europe/Istanbul",
        },
    )
    assert past_dt.status_code == 422

    # 1) İlk planlama -> .ics ekli mail hem adaya hem İK'ya gider
    slot_1 = (utc_now() + timedelta(hours=24)).replace(microsecond=0).isoformat()
    sched1 = client.post(
        f"/api/v1/invites/{invite_token}/schedule",
        json={
            "scheduled_start": slot_1,
            "timezone": "Europe/Istanbul",
            "duration_minutes": 45,
        },
    )
    assert sched1.status_code == 200, sched1.text
    body1 = sched1.json()
    assert body1["schedule"]["status"] == "scheduled"
    assert body1["schedule"]["sequence"] == 0
    assert "METHOD:REQUEST" in body1["ics_content"]
    assert "google.com" in body1["google_calendar_url"]
    assert "outlook.live.com" in body1["outlook_calendar_url"]
    assert len(body1["email_deliveries"]) == 2  # Aday + İK

    # Mock outbox'ta `.ics` eki doğrulanmalı
    scheduled_outbox = [
        m for m in email_service._outbox if m["template_key"] == "interview_scheduled"
    ]
    assert len(scheduled_outbox) == 2
    assert all(
        m["attachments"] and "BEGIN:VCALENDAR" in m["attachments"][0]["content"]
        for m in scheduled_outbox
    )

    # Doğrudan .ics indirme uç noktası
    ics_dl = client.get(f"/api/v1/invites/{invite_token}/calendar.ics")
    assert ics_dl.status_code == 200
    assert "text/calendar" in ics_dl.headers["content-type"]
    assert "METHOD:REQUEST" in ics_dl.text

    # Şirket A randevuyu görür, Şirket B göremez (org_id izolasyonu)
    list_a = client.get("/api/v1/schedules", headers=_auth_header(token_a)).json()
    list_b = client.get("/api/v1/schedules", headers=_auth_header(token_b)).json()
    assert any(s["invite_token"] == invite_token for s in list_a["schedules"])
    assert all(s["invite_token"] != invite_token for s in list_b["schedules"])

    # 2) Yeniden planlama (başlangıçtan 10 dk sonrasına çek -> SEQUENCE=1 + 15 dk hatırlatma tetiklenebilir)
    slot_2 = (utc_now() + timedelta(minutes=10)).replace(microsecond=0).isoformat()
    sched2 = client.post(
        f"/api/v1/invites/{invite_token}/schedule",
        json={
            "scheduled_start": slot_2,
            "timezone": "UTC",
            "duration_minutes": 30,
        },
    )
    assert sched2.status_code == 200
    assert sched2.json()["schedule"]["status"] == "rescheduled"
    assert sched2.json()["schedule"]["sequence"] == 1
    assert "SEQUENCE:1" in sched2.json()["ics_content"]

    # 3) Başlangıçtan 15 dk önce hatırlatma tetikleyici (idempotent)
    rem1 = client.post("/api/v1/schedules/reminders/run", headers=_auth_header(token_a))
    assert rem1.status_code == 200
    assert rem1.json()["sent_15m"] == 1

    rem2 = client.post("/api/v1/schedules/reminders/run", headers=_auth_header(token_a))
    assert rem2.status_code == 200
    assert rem2.json()["sent_15m"] == 0

    # 4) Randevu iptali -> METHOD:CANCEL + SEQUENCE:2 + iptal .ics maili
    cancel_res = client.delete(f"/api/v1/invites/{invite_token}/schedule")
    assert cancel_res.status_code == 200
    assert cancel_res.json()["cancelled"] is True
    assert cancel_res.json()["schedule"]["status"] == "cancelled"
    assert cancel_res.json()["schedule"]["sequence"] == 2
    assert "METHOD:CANCEL" in cancel_res.json()["ics_content"]
    assert "STATUS:CANCELLED" in cancel_res.json()["ics_content"]

    # Tüketilmiş davet linki planlanamaz -> 410 Gone
    redeem_res = client.get(f"/api/v1/invites/{invite_token}")
    assert redeem_res.status_code == 200
    used_attempt = client.post(
        f"/api/v1/invites/{invite_token}/schedule",
        json={"scheduled_start": (utc_now() + timedelta(days=1)).isoformat()},
    )
    assert used_attempt.status_code == 410


def test_calendar_scheduling_ui_assets_are_served() -> None:
    client = TestClient(app)
    html = client.get("/").text
    assert 'id="startSessionBtn"' in html
    assert 'id="scheduleLaterBtn"' in html
    assert 'id="scheduleModal"' in html
    assert 'id="scheduleInterviewForm"' in html

    js_res = client.get("/frontend/js/calendar_schedule.js")
    assert js_res.status_code == 200
    assert "initCalendarScheduling" in js_res.text
