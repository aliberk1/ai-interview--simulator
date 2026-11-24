"""T-07 Testleri — Kullanıcı Girişi (Auth/RBAC), JWT Koruması & Tek Kullanımlık Aday Davet Linki."""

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

from config import settings
from db.models import InterviewInvite, User, utc_now
from db.session import AsyncSessionLocal
from main import app
from services.auth_service import (
    AuthError,
    auth_service,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_orm_models_have_required_columns() -> None:
    user_cols = set(User.__table__.columns.keys())
    assert {"id", "email", "password_hash", "role"}.issubset(user_cols)

    invite_cols = set(InterviewInvite.__table__.columns.keys())
    assert {"token", "session_id", "expires_at", "used_at"}.issubset(invite_cols)


def test_password_hashing_and_jwt_primitives() -> None:
    pw = "StrongPass!2026"
    h1 = hash_password(pw)
    h2 = hash_password(pw)

    assert h1.startswith("$2")
    assert h1 != h2, "bcrypt her çağrıda benzersiz salt üretmelidir."
    assert verify_password(pw, h1) is True
    assert verify_password("WrongPassword!", h1) is False

    token, expires_in = create_access_token(
        user_id="user-123",
        email="ik@sirket.com",
        role="recruiter",
        expires_minutes=15,
    )
    assert expires_in == 900
    claims = decode_access_token(token)
    assert claims["id"] == "user-123"
    assert claims["email"] == "ik@sirket.com"
    assert claims["role"] == "recruiter"

    expired_token, _ = create_access_token(
        user_id="user-123",
        email="ik@sirket.com",
        role="recruiter",
        expires_minutes=-1,
    )
    try:
        decode_access_token(expired_token)
        raise AssertionError("Süresi dolmuş JWT reddedilmeliydi.")
    except AuthError as exc:
        assert exc.status_code == 401
        assert exc.code == "token_expired"


def test_register_login_and_me_flow() -> None:
    auth_service.reset_in_memory_state()
    client = TestClient(app)

    rec_email = f"recruiter-{uuid.uuid4().hex[:8]}@company.io"
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": rec_email,
            "password": "RecruiterPass!99",
            "role": "recruiter",
            "full_name": "Selin Aksoy",
        },
    )
    assert reg.status_code == 201, reg.text
    reg_body = reg.json()
    assert reg_body["token_type"] == "bearer"
    assert reg_body["user"]["email"] == rec_email
    assert reg_body["user"]["role"] == "recruiter"
    assert "password_hash" not in reg_body["user"]

    # Aynı e-posta ile ikinci kayıt reddedilmeli (409)
    dup = client.post(
        "/api/v1/auth/register",
        json={
            "email": rec_email.upper(),
            "password": "RecruiterPass!99",
            "role": "recruiter",
        },
    )
    assert dup.status_code == 409

    # Hatalı şifre -> 401
    bad_login = client.post(
        "/api/v1/auth/login",
        json={"email": rec_email, "password": "wrong-password"},
    )
    assert bad_login.status_code == 401

    # Doğru şifre -> 200 + JWT
    login = client.post(
        "/api/v1/auth/login",
        json={"email": rec_email, "password": "RecruiterPass!99"},
    )
    assert login.status_code == 200
    token = login.json()["access_token"]

    # /auth/me jetonsuz -> 401, jetonlu -> 200
    assert client.get("/api/v1/auth/me").status_code == 401
    me = client.get("/api/v1/auth/me", headers=_auth_header(token))
    assert me.status_code == 200
    assert me.json()["email"] == rec_email
    assert me.json()["role"] == "recruiter"


def test_invite_rbac_single_use_and_expiry() -> None:
    auth_service.reset_in_memory_state()
    client = TestClient(app)

    rec_token = client.post(
        "/api/v1/auth/register",
        json={
            "email": f"hr-{uuid.uuid4().hex[:8]}@company.io",
            "password": "HrPassword!42",
            "role": "recruiter",
        },
    ).json()["access_token"]

    cand_token = client.post(
        "/api/v1/auth/register",
        json={
            "email": f"cand-{uuid.uuid4().hex[:8]}@example.com",
            "password": "CandPassword!42",
            "role": "candidate",
        },
    ).json()["access_token"]

    # Yetkisiz davet üretimi -> 401
    assert client.post("/api/v1/invites", json={}).status_code == 401

    # Candidate rolü davet üretemez -> 403
    forbidden = client.post(
        "/api/v1/invites",
        json={"candidate_name": "Deniz Arslan"},
        headers=_auth_header(cand_token),
    )
    assert forbidden.status_code == 403

    # Recruiter davet üretir -> 201
    created = client.post(
        "/api/v1/invites",
        json={
            "candidate_name": "Deniz Arslan",
            "candidate_email": "deniz@example.com",
            "role_title": "Staff Backend Engineer",
            "expires_in_hours": 24,
        },
        headers=_auth_header(rec_token),
    )
    assert created.status_code == 201, created.text
    inv = created.json()
    invite_token = inv["token"]
    session_id = inv["session_id"]
    assert invite_token
    assert inv["used_at"] is None
    assert inv["invite_url"].endswith(f"/api/v1/invites/{invite_token}")

    # Recruiter davetleri listeleyebilir, candidate 403 alır
    assert client.get("/api/v1/invites", headers=_auth_header(cand_token)).status_code == 403
    listed = client.get("/api/v1/invites", headers=_auth_header(rec_token))
    assert listed.status_code == 200
    assert any(item["token"] == invite_token for item in listed.json()["invites"])

    # Bilinmeyen token -> 404
    assert client.get("/api/v1/invites/nonexistent-token-xyz").status_code == 404

    # Ön kontrol (consume=false) linki tüketmeden doğrular
    peek = client.get(f"/api/v1/invites/{invite_token}?consume=false")
    assert peek.status_code == 200
    assert peek.json()["consumed"] is False
    assert peek.json()["used_at"] is None

    # İlk gerçek kullanım -> 200, tek kullanımlık olarak tüketilir ve aday JWT'si döner
    redeemed = client.get(f"/api/v1/invites/{invite_token}")
    assert redeemed.status_code == 200, redeemed.text
    red_body = redeemed.json()
    assert red_body["valid"] is True
    assert red_body["consumed"] is True
    assert red_body["used_at"] is not None
    assert red_body["session_id"] == session_id
    assert red_body["role"] == "candidate"
    assert red_body["websocket_url"] == f"/ws/interview/{session_id}"
    decoded = decode_access_token(red_body["access_token"])
    assert decoded["role"] == "candidate"
    assert decoded["session_id"] == session_id

    # Aynı davet linkine ikinci istek -> 410 Gone
    reused = client.get(f"/api/v1/invites/{invite_token}")
    assert reused.status_code == 410

    # Süresi geçmiş davet linki -> 410 Gone
    exp_created = client.post(
        "/api/v1/invites",
        json={"candidate_name": "Süresi Dolmuş Aday", "expires_in_hours": 1},
        headers=_auth_header(rec_token),
    ).json()
    exp_token = exp_created["token"]
    expired_at = utc_now() - timedelta(minutes=5)
    if exp_token in auth_service._invites_by_token:
        auth_service._invites_by_token[exp_token]["expires_at"] = expired_at
    else:

        async def expire_db_invite() -> None:
            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    update(InterviewInvite)
                    .where(InterviewInvite.token == exp_token)
                    .values(expires_at=expired_at)
                )
                assert result.rowcount == 1
                await db.commit()

        asyncio.run(expire_db_invite())
    assert client.get(f"/api/v1/invites/{exp_token}").status_code == 410


def test_optional_and_enforced_jwt_protection_on_admin_analytics_endpoints() -> None:
    auth_service.reset_in_memory_state()
    client = TestClient(app)
    orig_auth_required = settings.AUTH_REQUIRED

    try:
        # 1) Varsayılan mod (AUTH_REQUIRED=False): mevcut uç noktalar kırılmadan çalışır
        settings.AUTH_REQUIRED = False
        assert client.get("/api/v1/interviews/analytics/overview").status_code == 200
        assert client.get("/api/v1/interviews").status_code == 200

        # 2) Korumalı mod (AUTH_REQUIRED=True): JWT + RBAC zorunlu
        settings.AUTH_REQUIRED = True

        rec_token = client.post(
            "/api/v1/auth/register",
            json={
                "email": f"admin-{uuid.uuid4().hex[:8]}@company.io",
                "password": "AdminPassword!77",
                "role": "recruiter",
            },
        ).json()["access_token"]

        invite = client.post(
            "/api/v1/invites",
            json={"candidate_name": "Mert Demir", "role_title": "AI Engineer"},
            headers=_auth_header(rec_token),
        ).json()
        sid = invite["session_id"]
        cand_jwt = client.get(f"/api/v1/invites/{invite['token']}").json()["access_token"]

        # Kimliksiz istekler -> 401
        assert client.get("/api/v1/interviews/analytics/overview").status_code == 401
        assert client.get("/api/v1/interviews").status_code == 401
        assert client.get(f"/api/v1/interviews/{sid}/analytics").status_code == 401
        assert client.get(f"/api/v1/interviews/{sid}/report/export?format=json").status_code == 401
        assert client.get(f"/api/v1/interviews/{sid}/replay").status_code == 401
        assert client.get(f"/api/v1/interviews/{sid}/state").status_code == 401

        # Candidate JWT admin/analitik uç noktalarına erişemez -> 403
        assert (
            client.get(
                "/api/v1/interviews/analytics/overview", headers=_auth_header(cand_jwt)
            ).status_code
            == 403
        )
        assert client.get("/api/v1/interviews", headers=_auth_header(cand_jwt)).status_code == 403
        assert (
            client.get(
                f"/api/v1/interviews/{sid}/analytics", headers=_auth_header(cand_jwt)
            ).status_code
            == 403
        )
        assert (
            client.get(
                f"/api/v1/interviews/{sid}/report/export?format=json",
                headers=_auth_header(cand_jwt),
            ).status_code
            == 403
        )
        assert (
            client.get(
                f"/api/v1/interviews/{sid}/replay", headers=_auth_header(cand_jwt)
            ).status_code
            == 403
        )

        # Candidate JWT kendi mülakat durumuna erişebilir -> 200
        assert (
            client.get(
                f"/api/v1/interviews/{sid}/state", headers=_auth_header(cand_jwt)
            ).status_code
            == 200
        )

        # Recruiter JWT tüm admin/analitik/rapor/replay uç noktalarına erişebilir -> 200
        assert (
            client.get(
                "/api/v1/interviews/analytics/overview", headers=_auth_header(rec_token)
            ).status_code
            == 200
        )
        assert client.get("/api/v1/interviews", headers=_auth_header(rec_token)).status_code == 200
        assert (
            client.get(
                f"/api/v1/interviews/{sid}/analytics", headers=_auth_header(rec_token)
            ).status_code
            == 200
        )
        assert (
            client.get(
                f"/api/v1/interviews/{sid}/report/export?format=json",
                headers=_auth_header(rec_token),
            ).status_code
            == 200
        )
        assert (
            client.get(
                f"/api/v1/interviews/{sid}/replay", headers=_auth_header(rec_token)
            ).status_code
            == 200
        )
        # /health herkese açık kalmalı
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["features"]["auth_rbac"]["required"] is True
    finally:
        settings.AUTH_REQUIRED = orig_auth_required


if __name__ == "__main__":
    print("=" * 84)
    print("T-07 — AUTH / RBAC & TEK KULLANIMLIK ADAY DAVET LİNKİ TESTLERİ")
    print("=" * 84)
    test_orm_models_have_required_columns()
    print("  [PASS] User ve InterviewInvite ORM şemaları doğrulandı")
    test_password_hashing_and_jwt_primitives()
    print("  [PASS] bcrypt şifre hashleme ve JWT üretimi/doğrulaması/süre sonu")
    test_register_login_and_me_flow()
    print("  [PASS] /auth/register, /auth/login, /auth/me akışı")
    test_invite_rbac_single_use_and_expiry()
    print("  [PASS] /invites RBAC, tek kullanımlık tüketim (410) ve süre dolumu (410)")
    test_optional_and_enforced_jwt_protection_on_admin_analytics_endpoints()
    print("  [PASS] AUTH_REQUIRED=false uyumluluğu ve AUTH_REQUIRED=true RBAC koruması")
    print("=" * 84)
    print("[SONUÇ: T-07 TÜM TESTLER BAŞARILI]")
    print("=" * 84)
