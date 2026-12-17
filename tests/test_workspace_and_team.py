"""P-01: Multi-tenant şirket çalışma alanı (Organization), ekip daveti/RBAC,
e-posta doğrulama ve şifre sıfırlama akışı regresyon test paketi."""

from __future__ import annotations

import asyncio
import sys
import uuid
from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import update

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from db.models import (
    DocumentChunk,
    InterviewInvite,
    InterviewSession,
    Organization,
    OrganizationInvite,
    OrganizationMember,
    PasswordResetToken,
    User,
    utc_now,
)
from db.session import AsyncSessionLocal
from main import app
from services.auth_service import _hash_token, auth_service, decode_access_token


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_workspace_and_password_reset_orm_schema() -> None:
    org_cols = set(Organization.__table__.columns.keys())
    assert {"id", "name", "slug", "plan", "created_by_user_id", "created_at", "updated_at"} <= org_cols

    member_cols = set(OrganizationMember.__table__.columns.keys())
    assert {"id", "org_id", "user_id", "role", "invited_by_user_id", "created_at"} <= member_cols

    org_inv_cols = set(OrganizationInvite.__table__.columns.keys())
    assert {"id", "org_id", "email", "role", "token", "expires_at", "accepted_at"} <= org_inv_cols

    reset_cols = set(PasswordResetToken.__table__.columns.keys())
    assert {"id", "user_id", "token_hash", "expires_at", "used_at", "created_at"} <= reset_cols

    user_cols = set(User.__table__.columns.keys())
    assert {"is_email_verified", "email_verification_token", "email_verified_at"} <= user_cols

    assert "org_id" in InterviewSession.__table__.columns
    assert "org_id" in InterviewInvite.__table__.columns
    assert "org_id" in DocumentChunk.__table__.columns


def test_email_verification_and_password_reset_lifecycle() -> None:
    auth_service.reset_in_memory_state()
    client = TestClient(app)
    email = f"founder-{uuid.uuid4().hex[:8]}@acme.io"

    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "InitialPassword123!",
            "role": "recruiter",
            "full_name": "Deniz Kurucu",
            "organization_name": "Acme Teknoloji",
        },
    )
    assert reg.status_code == 201, reg.text
    reg_body = reg.json()
    assert reg_body["user"]["is_email_verified"] is False
    assert reg_body["organization"]["name"] == "Acme Teknoloji"
    assert reg_body["organization"]["plan"] == "starter"
    assert reg_body["organization"]["role"] == "admin"
    verification_token = reg_body["verification_token"]
    assert verification_token

    # JWT içinde org_id ve org_role yer almalı
    claims = decode_access_token(reg_body["access_token"])
    assert claims["org_id"] == reg_body["organization"]["id"]
    assert claims["org_role"] == "admin"

    # E-posta doğrulama
    ver = client.post("/api/v1/auth/verify-email", json={"token": verification_token})
    assert ver.status_code == 200, ver.text
    assert ver.json()["verified"] is True
    assert ver.json()["user"]["is_email_verified"] is True

    # Aynı doğrulama jetonu tekrar kullanılamaz
    ver_again = client.post("/api/v1/auth/verify-email", json={"token": verification_token})
    assert ver_again.status_code == 404

    # /auth/me doğrulanmış e-posta ve organizasyonu döndürmeli
    me = client.get("/api/v1/auth/me", headers=_auth_header(reg_body["access_token"]))
    assert me.status_code == 200
    assert me.json()["is_email_verified"] is True
    assert me.json()["organization"]["id"] == reg_body["organization"]["id"]

    # Bilinmeyen e-posta için forgot-password hesap varlığını sızdırmadan 200 dönmeli
    ghost = client.post(
        "/api/v1/auth/forgot-password",
        json={"email": f"nonexistent-{uuid.uuid4().hex[:6]}@acme.io"},
    )
    assert ghost.status_code == 200
    assert "reset_token" not in ghost.json()

    # Kayıtlı e-posta için şifre sıfırlama akışı
    forgot = client.post("/api/v1/auth/forgot-password", json={"email": email})
    assert forgot.status_code == 200
    reset_token = forgot.json()["reset_token"]
    assert reset_token

    reset_ok = client.post(
        "/api/v1/auth/reset-password",
        json={"token": reset_token, "new_password": "BrandNewPassword456!"},
    )
    assert reset_ok.status_code == 200
    assert reset_ok.json()["reset"] is True

    # Eski şifre reddedilmeli, yeni şifre giriş yapabilmeli
    old_login = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "InitialPassword123!"},
    )
    assert old_login.status_code == 401

    new_login = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "BrandNewPassword456!"},
    )
    assert new_login.status_code == 200
    assert new_login.json()["organization"]["id"] == reg_body["organization"]["id"]

    # Kullanılmış sıfırlama jetonu tekrar kullanıldığında 410 Gone
    reuse = client.post(
        "/api/v1/auth/reset-password",
        json={"token": reset_token, "new_password": "AnotherPassword789!"},
    )
    assert reuse.status_code == 410

    # Süresi dolmuş sıfırlama jetonu -> 410 Gone
    forgot2 = client.post("/api/v1/auth/forgot-password", json={"email": email})
    exp_token = forgot2.json()["reset_token"]
    exp_hash = _hash_token(exp_token)
    expired_at = utc_now() - timedelta(minutes=5)
    if exp_hash in auth_service._password_reset_tokens:
        auth_service._password_reset_tokens[exp_hash]["expires_at"] = expired_at
    else:

        async def expire_db_reset_token() -> None:
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    update(PasswordResetToken)
                    .where(PasswordResetToken.token_hash == exp_hash)
                    .values(expires_at=expired_at)
                )
                assert result.rowcount == 1
                await db.commit()

        asyncio.run(expire_db_reset_token())

    exp_res = client.post(
        "/api/v1/auth/reset-password",
        json={"token": exp_token, "new_password": "ExpiredAttemptPassword9!"},
    )
    assert exp_res.status_code == 410


def test_multi_tenant_org_isolation_across_sessions_reports_rag_and_invites() -> None:
    auth_service.reset_in_memory_state()
    client = TestClient(app)

    # Şirket A ve Şirket B oluştur
    org_a = client.post(
        "/api/v1/auth/register",
        json={
            "email": f"admin-a-{uuid.uuid4().hex[:6]}@alpha.io",
            "password": "AlphaPassword123!",
            "role": "recruiter",
            "organization_name": "Alpha Corp",
        },
    ).json()
    org_b = client.post(
        "/api/v1/auth/register",
        json={
            "email": f"admin-b-{uuid.uuid4().hex[:6]}@beta.io",
            "password": "BetaPassword123!",
            "role": "recruiter",
            "organization_name": "Beta Corp",
        },
    ).json()
    token_a = org_a["access_token"]
    token_b = org_b["access_token"]
    assert org_a["organization"]["id"] != org_b["organization"]["id"]

    # Şirket A bir oturum, doküman ve aday daveti oluşturur
    sess_a = client.post(
        "/api/v1/interviews",
        json={"consent": True, "candidate_name": "Alpha Adayı", "role_title": "Staff Backend Engineer"},
        headers=_auth_header(token_a),
    )
    assert sess_a.status_code == 201
    sid_a = sess_a.json()["session_id"]

    doc_a = client.post(
        f"/api/v1/interviews/{sid_a}/documents",
        json={"source_type": "resume", "content": "Alpha gizli aday deneyimi Kubernetes ve gRPC"},
        headers=_auth_header(token_a),
    )
    assert doc_a.status_code == 201

    inv_a = client.post(
        "/api/v1/invites",
        json={"session_id": sid_a, "candidate_name": "Alpha Adayı"},
        headers=_auth_header(token_a),
    )
    assert inv_a.status_code == 201
    assert inv_a.json()["org_id"] == org_a["organization"]["id"]

    # Şirket B kendi oturumunu ve davetini oluşturur
    sess_b = client.post(
        "/api/v1/interviews",
        json={"consent": True, "candidate_name": "Beta Adayı", "role_title": "Frontend Lead"},
        headers=_auth_header(token_b),
    )
    assert sess_b.status_code == 201
    sid_b = sess_b.json()["session_id"]

    inv_b = client.post(
        "/api/v1/invites",
        json={"session_id": sid_b, "candidate_name": "Beta Adayı"},
        headers=_auth_header(token_b),
    )
    assert inv_b.status_code == 201

    # Liste izolasyonu: A yalnızca A'yı, B yalnızca B'yi görür
    list_a = client.get("/api/v1/interviews", headers=_auth_header(token_a)).json()
    list_b = client.get("/api/v1/interviews", headers=_auth_header(token_b)).json()
    ids_a = {s["session_id"] for s in list_a["sessions"]}
    ids_b = {s["session_id"] for s in list_b["sessions"]}
    assert sid_a in ids_a and sid_b not in ids_a
    assert sid_b in ids_b and sid_a not in ids_b

    # Analitik overview izolasyonu
    ana_b = client.get("/api/v1/interviews/analytics/overview", headers=_auth_header(token_b)).json()
    ana_b_ids = {s["session_id"] for s in ana_b["score_trend"]}
    assert ana_b["kpis"]["total_sessions"] == 1
    assert sid_b in ana_b_ids and sid_a not in ana_b_ids

    # Aday davet listesi izolasyonu
    invites_b = client.get("/api/v1/invites", headers=_auth_header(token_b)).json()
    assert all(i["session_id"] != sid_a for i in invites_b["invites"])
    assert any(i["session_id"] == sid_b for i in invites_b["invites"])

    # Doğrudan çapraz şirket (cross-tenant) erişimleri 403 Forbidden ile engellenmeli
    assert client.get(f"/api/v1/interviews/{sid_a}/history", headers=_auth_header(token_b)).status_code == 403
    assert client.get(f"/api/v1/interviews/{sid_a}/state", headers=_auth_header(token_b)).status_code == 403
    assert client.get(f"/api/v1/interviews/{sid_a}/report", headers=_auth_header(token_b)).status_code == 403
    assert client.get(f"/api/v1/interviews/{sid_a}/analytics", headers=_auth_header(token_b)).status_code == 403
    assert client.get(f"/api/v1/interviews/{sid_a}/replay", headers=_auth_header(token_b)).status_code == 403
    assert client.get(f"/api/v1/interviews/{sid_a}/documents", headers=_auth_header(token_b)).status_code == 403
    assert (
        client.post(
            f"/api/v1/interviews/{sid_a}/rag/search",
            json={"query": "Kubernetes"},
            headers=_auth_header(token_b),
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/interviews/{sid_a}/job-description",
            json={"job_description": "Requirements: Python, FastAPI, PostgreSQL"},
            headers=_auth_header(token_b),
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/invites",
            json={"session_id": sid_a, "candidate_name": "Yetkisiz"},
            headers=_auth_header(token_b),
        ).status_code
        == 403
    )


def test_team_invitations_org_rbac_and_workspace_switching() -> None:
    auth_service.reset_in_memory_state()
    client = TestClient(app)

    admin_email = f"owner-{uuid.uuid4().hex[:6]}@studio.io"
    admin = client.post(
        "/api/v1/auth/register",
        json={
            "email": admin_email,
            "password": "OwnerPassword123!",
            "role": "recruiter",
            "full_name": "Selin Admin",
            "organization_name": "Studio Labs",
        },
    ).json()
    admin_token = admin["access_token"]
    org_id = admin["organization"]["id"]

    # Admin şirkete ait bir oturum oluşturur
    sess = client.post(
        "/api/v1/interviews",
        json={"consent": True, "candidate_name": "Paylaşılan Aday", "role_title": "AI Engineer"},
        headers=_auth_header(admin_token),
    ).json()
    shared_sid = sess["session_id"]

    # Admin bir viewer ve bir recruiter davet eder
    viewer_email = f"viewer-{uuid.uuid4().hex[:6]}@studio.io"
    inv_viewer = client.post(
        "/api/v1/orgs/members/invite",
        json={"email": viewer_email, "role": "viewer"},
        headers=_auth_header(admin_token),
    )
    assert inv_viewer.status_code == 201, inv_viewer.text
    viewer_invite_token = inv_viewer.json()["token"]

    rec_email = f"rec-{uuid.uuid4().hex[:6]}@studio.io"
    inv_rec = client.post(
        "/api/v1/orgs/members/invite",
        json={"email": rec_email, "role": "recruiter"},
        headers=_auth_header(admin_token),
    )
    assert inv_rec.status_code == 201
    rec_invite_token = inv_rec.json()["token"]

    # Viewer daveti kabul ederek yeni hesap açar
    viewer_acc = client.post(
        "/api/v1/orgs/invites/accept",
        json={
            "token": viewer_invite_token,
            "password": "ViewerPassword123!",
            "full_name": "Emre Viewer",
        },
    )
    assert viewer_acc.status_code == 200, viewer_acc.text
    viewer_token = viewer_acc.json()["access_token"]
    viewer_user_id = viewer_acc.json()["user"]["id"]
    assert viewer_acc.json()["organization"]["id"] == org_id
    assert viewer_acc.json()["role"] == "viewer"

    # Viewer şirket oturumunu görebilir ama yeni üye davet edemez (403)
    viewer_sessions = client.get("/api/v1/interviews", headers=_auth_header(viewer_token)).json()
    assert any(s["session_id"] == shared_sid for s in viewer_sessions["sessions"])

    viewer_invite_attempt = client.post(
        "/api/v1/orgs/members/invite",
        json={"email": "someone@studio.io", "role": "viewer"},
        headers=_auth_header(viewer_token),
    )
    assert viewer_invite_attempt.status_code == 403

    # Recruiter kayıt sırasında team_invite_token kullanarak şirkete katılır
    rec_reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": rec_email,
            "password": "RecruiterPassword123!",
            "role": "recruiter",
            "full_name": "Kaan Recruiter",
            "team_invite_token": rec_invite_token,
        },
    )
    assert rec_reg.status_code == 201, rec_reg.text
    rec_token = rec_reg.json()["access_token"]
    assert rec_reg.json()["organization"]["id"] == org_id
    assert rec_reg.json()["organization"]["role"] == "recruiter"

    # Recruiter başka bir hiring_manager davet edebilir, ama admin davet edemez (403)
    hm_invite = client.post(
        "/api/v1/orgs/members/invite",
        json={"email": f"hm-{uuid.uuid4().hex[:6]}@studio.io", "role": "hiring_manager"},
        headers=_auth_header(rec_token),
    )
    assert hm_invite.status_code == 201

    rec_admin_invite = client.post(
        "/api/v1/orgs/members/invite",
        json={"email": "boss@studio.io", "role": "admin"},
        headers=_auth_header(rec_token),
    )
    assert rec_admin_invite.status_code == 403

    # Üye listesi ve rol güncelleme / çıkarma (yalnızca admin)
    members_res = client.get("/api/v1/orgs/members", headers=_auth_header(admin_token))
    assert members_res.status_code == 200
    assert len(members_res.json()["members"]) == 3
    assert len(members_res.json()["pending_invites"]) == 1

    # Son admin kendisini düşüremez veya çıkaramaz
    demote_last = client.patch(
        f"/api/v1/orgs/members/{admin['user']['id']}",
        json={"role": "viewer"},
        headers=_auth_header(admin_token),
    )
    assert demote_last.status_code == 400

    # Admin, viewer'ı hiring_manager yapabilir ve ardından çıkarabilir
    promote = client.patch(
        f"/api/v1/orgs/members/{viewer_user_id}",
        json={"role": "hiring_manager"},
        headers=_auth_header(admin_token),
    )
    assert promote.status_code == 200
    assert promote.json()["role"] == "hiring_manager"

    removed = client.delete(
        f"/api/v1/orgs/members/{viewer_user_id}",
        headers=_auth_header(admin_token),
    )
    assert removed.status_code == 200

    # Yeni çalışma alanı oluşturma ve çalışma alanları arası geçiş
    second_org = client.post(
        "/api/v1/orgs",
        json={"name": "Studio Ventures", "plan": "pro"},
        headers=_auth_header(admin_token),
    )
    assert second_org.status_code == 201
    second_org_id = second_org.json()["organization"]["id"]
    second_token = second_org.json()["access_token"]

    # İkinci çalışma alanında birinci şirketin oturumu görünmez
    sec_list = client.get("/api/v1/interviews", headers=_auth_header(second_token)).json()
    assert all(s["session_id"] != shared_sid for s in sec_list["sessions"])

    # Birinci çalışma alanına geri geçiş
    switched = client.post(
        "/api/v1/orgs/switch",
        json={"org_id": org_id},
        headers=_auth_header(second_token),
    )
    assert switched.status_code == 200
    assert switched.json()["organization"]["id"] == org_id
    assert switched.json()["organization"]["id"] != second_org_id


def test_auth_and_team_ui_assets_are_served() -> None:
    client = TestClient(app)
    html = client.get("/").text
    assert 'id="authModal"' in html
    assert 'id="teamModal"' in html
    assert 'id="authForgotForm"' in html
    assert 'id="teamInviteForm"' in html

    js_res = client.get("/frontend/js/auth_workspace.js")
    assert js_res.status_code == 200
    assert "initAuthWorkspace" in js_res.text
