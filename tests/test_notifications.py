"""P-07: İK & Yönetici Anlık Bildirimleri (E-posta Skor Özeti + Slack Block Kit +
Microsoft Teams Adaptive Card), şirket bildirim kuralları ve mülakat tamamlanma otomasyonu testleri."""

from __future__ import annotations

import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Tuple

from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from db.models import NotificationLog, OrgNotificationSettings
from main import app
from services.auth_service import auth_service
from services.email_service import email_service
from services.notification_service import (
    build_slack_scorecard_payload,
    build_slack_technical_issue_payload,
    build_teams_scorecard_payload,
    build_teams_technical_issue_payload,
    evaluate_notification_rules,
    notification_service,
)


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


def test_notification_orm_schema() -> None:
    settings_cols = set(OrgNotificationSettings.__table__.columns.keys())
    assert {
        "id",
        "org_id",
        "enabled",
        "notify_on_interview_complete",
        "notify_on_technical_issue",
        "min_score_threshold",
        "email_recipients",
        "slack_webhook_url",
        "slack_channel",
        "teams_webhook_url",
        "rules",
    } <= settings_cols

    log_cols = set(NotificationLog.__table__.columns.keys())
    assert {
        "id",
        "org_id",
        "session_id",
        "event_type",
        "channel",
        "rule_id",
        "rule_name",
        "target",
        "status",
        "http_status",
        "payload_preview",
        "error_message",
        "sent_at",
    } <= log_cols


def test_slack_block_kit_and_teams_adaptive_card_builders() -> None:
    sample_report = {
        "overall_score": 89,
        "hiring_recommendation": "Strong Hire",
        "executive_summary": "Aday dağıtık sistemler ve PostgreSQL indekslemede çok güçlüydü.",
        "dimensions": {
            "technical_depth": {"score": 92},
            "system_design": {"score": 88},
            "communication_clarity": {"score": 86},
            "resume_consistency": {"score": 90},
            "barge_in_composure": {"score": 89},
        },
    }
    report_url = "https://app.acme.io/api/v1/interviews/sess-1/report/export?format=html"

    slack_card = build_slack_scorecard_payload(
        candidate_name="Elif Yılmaz",
        role_title="Senior Backend Engineer",
        report=sample_report,
        report_url=report_url,
        company_name="Acme Corp",
        channel="#hiring-alerts",
        rule_name="Skor >= 80 Uyarısı",
    )
    assert slack_card["channel"] == "#hiring-alerts"
    assert "Elif Yılmaz" in slack_card["text"]
    assert "89/100" in slack_card["text"]
    block_types = [b["type"] for b in slack_card["blocks"]]
    assert "header" in block_types
    assert "section" in block_types
    assert "actions" in block_types
    action_block = next(b for b in slack_card["blocks"] if b["type"] == "actions")
    assert action_block["elements"][0]["url"] == report_url

    teams_card = build_teams_scorecard_payload(
        candidate_name="Elif Yılmaz",
        role_title="Senior Backend Engineer",
        report=sample_report,
        report_url=report_url,
        company_name="Acme Corp",
        rule_name="Skor >= 80 Uyarısı",
    )
    assert teams_card["type"] == "message"
    attachment = teams_card["attachments"][0]
    assert attachment["contentType"] == "application/vnd.microsoft.card.adaptive"
    adaptive = attachment["content"]
    assert adaptive["type"] == "AdaptiveCard"
    assert adaptive["version"] == "1.4"
    assert adaptive["actions"][0]["type"] == "Action.OpenUrl"
    assert adaptive["actions"][0]["url"] == report_url
    fact_set = next(item for item in adaptive["body"] if item["type"] == "FactSet")
    fact_map = {f["title"]: f["value"] for f in fact_set["facts"]}
    assert fact_map["Genel Skor"] == "89 / 100"
    assert "Strong Hire" in fact_map["İşe Alım Tavsiyesi"]

    slack_issue = build_slack_technical_issue_payload(
        candidate_name="Elif Yılmaz",
        role_title="Senior Backend Engineer",
        issue_type="microphone_error",
        description="Tarayıcı mikrofon izni kesildi.",
        session_url="https://app.acme.io/?session=sess-1",
        company_name="Acme Corp",
        channel="#hr-ops",
    )
    assert slack_issue["channel"] == "#hr-ops"
    assert "microphone_error" in slack_issue["text"]

    teams_issue = build_teams_technical_issue_payload(
        candidate_name="Elif Yılmaz",
        role_title="Senior Backend Engineer",
        issue_type="microphone_error",
        description="Tarayıcı mikrofon izni kesildi.",
        session_url="https://app.acme.io/?session=sess-1",
        company_name="Acme Corp",
    )
    assert teams_issue["attachments"][0]["content"]["type"] == "AdaptiveCard"


def test_notification_rule_engine_thresholds_and_events() -> None:
    org_settings = {
        "enabled": True,
        "notify_on_interview_complete": True,
        "notify_on_technical_issue": True,
        "min_score_threshold": 0,
        "email_recipients": ["ik@acme.io"],
        "slack_webhook_url": "https://hooks.slack.com/services/T1/B1/SECRET",
        "slack_channel": "#general-hiring",
        "teams_webhook_url": "https://outlook.office.com/webhook/T1/SECRET",
        "rules": [
            {
                "id": "r-high-score",
                "name": "Skor >= 80 ise #hiring-alerts kanalına at",
                "event_type": "interview_completed",
                "min_score": 80,
                "max_score": None,
                "recommendations": [],
                "channels": ["slack", "teams"],
                "slack_channel": "#hiring-alerts",
                "email_recipients": [],
                "enabled": True,
            },
            {
                "id": "r-tech-hr",
                "name": "Teknik sorun bildirildiğinde İK'ya mail at",
                "event_type": "technical_issue",
                "min_score": None,
                "max_score": None,
                "recommendations": [],
                "channels": ["email"],
                "email_recipients": ["destek-ik@acme.io"],
                "enabled": True,
            },
        ],
    }

    # Skor 65 -> Skor >= 80 kuralı tetiklenmemeli
    low_actions = evaluate_notification_rules(
        org_settings=org_settings,
        event_type="interview_completed",
        score=65,
        recommendation="Lean Hire",
    )
    assert low_actions == []

    # Skor 84 -> Slack (#hiring-alerts) ve Teams aksiyonları tetiklenmeli
    high_actions = evaluate_notification_rules(
        org_settings=org_settings,
        event_type="interview_completed",
        score=84,
        recommendation="Hire",
    )
    assert len(high_actions) == 2
    channels = {a["channel"] for a in high_actions}
    assert channels == {"slack", "teams"}
    slack_act = next(a for a in high_actions if a["channel"] == "slack")
    assert slack_act["slack_channel"] == "#hiring-alerts"

    # Teknik sorun -> yalnızca İK destek e-postası tetiklenmeli
    issue_actions = evaluate_notification_rules(
        org_settings=org_settings,
        event_type="technical_issue",
    )
    assert len(issue_actions) == 1
    assert issue_actions[0]["channel"] == "email"
    assert issue_actions[0]["target"] == "destek-ik@acme.io"


def test_end_to_end_notifications_complete_technical_issue_and_org_isolation() -> None:
    captured_webhooks: List[Tuple[str, Dict[str, Any]]] = []

    async def _fake_webhook_poster(url: str, payload: Dict[str, Any]) -> Tuple[int, str]:
        captured_webhooks.append((url, payload))
        return 200, "ok"

    notification_service.reset_in_memory_state()
    notification_service.set_webhook_poster(_fake_webhook_poster)
    email_service.reset_in_memory_state()
    auth_service.reset_in_memory_state()

    try:
        with TestClient(app) as client:
            acme = _register_company(client, "Acme Alerts")
            beta = _register_company(client, "Beta Isolated")
            acme_headers = _auth_header(acme["access_token"])
            beta_headers = _auth_header(beta["access_token"])

            # 1) Şirket bildirim ayarlarını kaydet (E-posta + Slack + MS Teams)
            put_res = client.put(
                "/api/v1/notifications/settings",
                headers=acme_headers,
                json={
                    "enabled": True,
                    "notify_on_interview_complete": True,
                    "notify_on_technical_issue": True,
                    "email_recipients": ["ik@acmealerts.io", "cto@acmealerts.io"],
                    "slack_webhook_url": "https://hooks.slack.com/services/T111/B222/XYZ999",
                    "slack_channel": "#hiring-alerts",
                    "teams_webhook_url": "https://outlook.office.com/webhook/teams-acme-secret",
                },
            )
            assert put_res.status_code == 200, put_res.text
            cfg = put_res.json()
            assert cfg["has_slack_webhook"] is True
            assert cfg["has_teams_webhook"] is True
            # Webhook gizli değerleri yanıt içinde maskeli olmalı
            assert "XYZ999" not in str(cfg["slack_webhook_url"]) or "..." in str(
                cfg["slack_webhook_url"]
            )

            # 2) İki özel kural ekle: Mülakat tamamlanma (Skor >= 0 -> email+slack+teams) ve Teknik Sorun (-> email)
            r1 = client.post(
                "/api/v1/notifications/rules",
                headers=acme_headers,
                json={
                    "name": "Mülakat Tamamlanma Kartı",
                    "event_type": "interview_completed",
                    "min_score": 0,
                    "channels": ["email", "slack", "teams"],
                    "slack_channel": "#hiring-alerts",
                },
            )
            assert r1.status_code == 201, r1.text
            rule_1_id = r1.json()["rule"]["id"]

            r2 = client.post(
                "/api/v1/notifications/rules",
                headers=acme_headers,
                json={
                    "name": "Teknik Sorun İK E-postası",
                    "event_type": "technical_issue",
                    "channels": ["email"],
                    "email_recipients": ["teknik-destek@acmealerts.io"],
                },
            )
            assert r2.status_code == 201, r2.text

            # 3) Test bildirimi (Slack + Teams)
            test_slack = client.post(
                "/api/v1/notifications/test",
                headers=acme_headers,
                json={"channel": "slack", "event_type": "interview_completed", "sample_score": 91},
            )
            assert test_slack.status_code == 200, test_slack.text
            assert test_slack.json()["sent"] is True

            test_teams = client.post(
                "/api/v1/notifications/test",
                headers=acme_headers,
                json={"channel": "teams", "event_type": "interview_completed", "sample_score": 86},
            )
            assert test_teams.status_code == 200, test_teams.text
            assert test_teams.json()["sent"] is True

            # 4) Yeni mülakat oturumu oluştur ve tamamla -> Otomatik Scorecard + Anlık Bildirimler
            captured_webhooks.clear()
            sess_res = client.post(
                "/api/v1/interviews",
                headers=acme_headers,
                json={"consent": True,
                    "candidate_name": "Deniz Arslan",
                    "role_title": "Principal Backend Engineer",
                    "candidate_profile": {"candidate_email": "deniz@example.com"},
                },
            )
            assert sess_res.status_code == 201, sess_res.text
            session_id = sess_res.json()["session_id"]

            complete_res = client.post(
                f"/api/v1/interviews/{session_id}/complete",
                headers=acme_headers,
                json={"trigger_source": "test_suite"},
            )
            assert complete_res.status_code == 200, complete_res.text
            comp_data = complete_res.json()
            assert comp_data["status"] == "completed"
            assert "overall_score" in comp_data["report"]
            assert "hiring_recommendation" in comp_data["report"]
            notif_summary = comp_data["notifications"]
            # 2 email (ik + cto) + 1 slack + 1 teams = 4 teslimat
            assert notif_summary["dispatched_count"] == 4
            assert notif_summary["skipped_duplicate"] is False
            assert len(captured_webhooks) == 2
            slack_sent = next(p for u, p in captured_webhooks if "slack.com" in u)
            teams_sent = next(p for u, p in captured_webhooks if "office.com" in u)
            assert slack_sent["channel"] == "#hiring-alerts"
            assert any(b["type"] == "actions" for b in slack_sent["blocks"])
            assert teams_sent["attachments"][0]["content"]["type"] == "AdaptiveCard"

            # 5) İdempotency: Aynı oturum tekrar complete edilirse yinelenen bildirim gönderilmemeli
            second_complete = client.post(
                f"/api/v1/interviews/{session_id}/complete",
                headers=acme_headers,
                json={"trigger_source": "duplicate_check"},
            )
            assert second_complete.status_code == 200
            assert second_complete.json()["notifications"]["skipped_duplicate"] is True
            assert second_complete.json()["notifications"]["dispatched_count"] == 0

            # 6) Teknik sorun bildirimi -> İK destek e-postası tetiklenmeli
            issue_res = client.post(
                f"/api/v1/interviews/{session_id}/technical-issue",
                headers=acme_headers,
                json={
                    "issue_type": "camera_blocked",
                    "description": "Kamera erişimi reddedildi, mülakat kesintiye uğradı.",
                    "device_info": {"browser": "Chrome 130"},
                },
            )
            assert issue_res.status_code == 200, issue_res.text
            issue_data = issue_res.json()
            assert issue_data["notifications"]["dispatched_count"] == 1
            assert issue_data["notifications"]["deliveries"][0]["channel"] == "email"
            assert issue_data["notifications"]["deliveries"][0]["target"] == "teknik-destek@acmealerts.io"

            # 7) Bildirim geçmişi & Çok kiracılı (multi-tenant) izolasyon kontrolü
            acme_logs = client.get("/api/v1/notifications/logs", headers=acme_headers)
            assert acme_logs.status_code == 200
            assert acme_logs.json()["total"] >= 7

            beta_logs = client.get("/api/v1/notifications/logs", headers=beta_headers)
            assert beta_logs.status_code == 200
            assert beta_logs.json()["total"] == 0

            beta_settings = client.get("/api/v1/notifications/settings", headers=beta_headers)
            assert beta_settings.status_code == 200
            assert beta_settings.json()["has_slack_webhook"] is False
            assert beta_settings.json()["rules"] == []

            # 8) Kural silme
            del_res = client.delete(
                f"/api/v1/notifications/rules/{rule_1_id}", headers=acme_headers
            )
            assert del_res.status_code == 200, del_res.text
            assert all(r["id"] != rule_1_id for r in del_res.json()["settings"]["rules"])

            # 9) WebSocket üzerinden end_interview & report_technical_issue
            ws_sess = client.post(
                "/api/v1/interviews",
                headers=acme_headers,
                json={"consent": True, "candidate_name": "Caner Demir", "role_title": "Staff SRE"},
            ).json()["session_id"]
            with client.websocket_connect(f"/ws/interview/{ws_sess}") as ws:
                hello = ws.receive_json()
                assert hello["type"] == "session_connected"

                ws.send_json(
                    {
                        "type": "report_technical_issue",
                        "issue_type": "audio_drop",
                        "description": "Ses kesintisi yaşandı.",
                    }
                )
                ack = ws.receive_json()
                assert ack["type"] == "technical_issue_ack"
                assert ack["dispatched_notifications"] == 1

                ws.send_json({"type": "end_interview"})
                done_evt = ws.receive_json()
                assert done_evt["type"] == "interview_completed"
                assert "overall_score" in done_evt
    finally:
        notification_service.set_webhook_poster(None)


def test_notifications_ui_assets_present() -> None:
    index_html = (ROOT_DIR / "frontend" / "index.html").read_text(encoding="utf-8")
    notif_js = (ROOT_DIR / "frontend" / "js" / "notifications_panel.js").read_text(encoding="utf-8")
    assert 'id="openNotificationsModalBtn"' in index_html
    assert 'id="notificationsModal"' in index_html
    assert 'role="dialog"' in index_html
    assert "/api/v1/notifications/settings" in notif_js
    assert "/api/v1/notifications/rules" in notif_js
    assert "/api/v1/notifications/test" in notif_js
    assert "/api/v1/notifications/logs" in notif_js
