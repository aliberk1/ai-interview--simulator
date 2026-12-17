import uuid

import httpx

from main import app
from services.audit_service import audit_service
from services.auth_service import auth_service
from services.replay_coaching_service import build_session_replay_payload
from services.session_manager import session_manager


async def test_transparent_integrity_signals_and_audit_log_isolation():
    audit_service.reset()
    auth_service.reset_in_memory_state()
    suffix = uuid.uuid4().hex[:6]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        reg_a = await client.post(
            "/api/v1/auth/register",
            json={
                "email": f"auditor-{suffix}@alpha.io",
                "password": "Password123!",
                "role": "recruiter",
                "full_name": "Alpha Auditor",
                "organization_name": f"Alpha Corp {suffix}",
            },
        )
        assert reg_a.status_code == 201
        org_a = reg_a.json()["organization"]
        tok_a = reg_a.json()["access_token"]

        reg_b = await client.post(
            "/api/v1/auth/register",
            json={
                "email": f"auditor-{suffix}@beta.io",
                "password": "Password123!",
                "role": "recruiter",
                "full_name": "Beta Auditor",
                "organization_name": f"Beta Corp {suffix}",
            },
        )
        assert reg_b.status_code == 201
        tok_b = reg_b.json()["access_token"]

        sid = f"sess-proctor-{suffix}"
        await session_manager.get_or_create_session(
            session_id=sid,
            candidate_name="Deniz Kaya",
            role_title="Backend Engineer",
            org_id=org_a["id"],
        )

        # 1) Şeffaf dürüstlük sinyalleri (sekme değişimi + toplu yapıştırma)
        s1 = await client.post(
            f"/api/v1/interviews/{sid}/integrity-signals",
            json={"type": "tab_away", "duration_ms": 4500},
        )
        assert s1.status_code == 201
        s2 = await client.post(
            f"/api/v1/interviews/{sid}/integrity-signals",
            json={"type": "code_bulk_paste", "char_count": 180},
        )
        assert s2.status_code == 201
        summary = s2.json()["summary"]
        assert summary["tab_switches"] == 1
        assert summary["total_away_seconds"] == 4.5
        assert summary["bulk_paste_count"] == 1
        assert summary["total_pasted_chars"] == 180

        # 2) Rapor görüntüleme ve dışa aktarma -> Scorecard'da dürüstlük sinyalleri + AuditLog kaydı
        rep = await client.get(
            f"/api/v1/interviews/{sid}/report",
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert rep.status_code == 200
        assert rep.json()["integrity_signals"]["tab_switches"] == 1

        exp = await client.get(
            f"/api/v1/interviews/{sid}/report/export",
            params={"format": "json"},
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert exp.status_code == 200

        # Replay payload'da dürüstlük sinyalleri özeti yer alır
        restored = await session_manager.restore_session_history(sid)
        replay = build_session_replay_payload(restored)
        assert replay["integrity_signals"]["bulk_paste_count"] == 1

        # 3) Kurumsal denetim izi (AuditLog) Alpha tarafından görülür, Beta'ya izole edilir
        logs_a = await client.get(
            "/api/v1/audit-logs",
            params={"resource_id": sid},
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert logs_a.status_code == 200
        actions = {row["action"] for row in logs_a.json()["logs"]}
        assert {"view_report", "export_report"}.issubset(actions)
        assert all(row["actor_email"] == f"auditor-{suffix}@alpha.io" for row in logs_a.json()["logs"])

        logs_b = await client.get(
            "/api/v1/audit-logs",
            params={"resource_id": sid},
            headers={"Authorization": f"Bearer {tok_b}"},
        )
        assert logs_b.status_code == 200
        assert logs_b.json()["total"] == 0
