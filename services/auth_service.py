"""Kimlik doğrulama (JWT), şifre hashleme (bcrypt), RBAC, multi-tenant organizasyonlar,
ekip davetleri, e-posta doğrulama, şifre sıfırlama ve tek kullanımlık aday davet servisi."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

import bcrypt
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import asc, delete, desc, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from db.models import (
    InterviewInvite,
    InterviewSession,
    Organization,
    OrganizationInvite,
    OrganizationMember,
    PasswordResetToken,
    User,
    utc_now,
)
from db.session import is_db_online
from services.session_manager import session_manager

logger = logging.getLogger(__name__)

VALID_ROLES = frozenset({"recruiter", "candidate"})
VALID_ORG_ROLES = frozenset({"admin", "recruiter", "hiring_manager", "viewer"})
VALID_PLANS = frozenset({"starter", "pro", "enterprise"})
ORG_INVITE_ALLOWED_ROLES = frozenset({"admin", "recruiter"})
MIN_PASSWORD_LENGTH = 6
MAX_PASSWORD_BYTES = 72
BCRYPT_ROUNDS = 12

_TR_SLUG_MAP = str.maketrans(
    {
        "ç": "c",
        "Ç": "c",
        "ğ": "g",
        "Ğ": "g",
        "ı": "i",
        "İ": "i",
        "ö": "o",
        "Ö": "o",
        "ş": "s",
        "Ş": "s",
        "ü": "u",
        "Ü": "u",
    }
)

_bearer_scheme = HTTPBearer(auto_error=False)


class AuthError(Exception):
    """Kimlik doğrulama, yetkilendirme, organizasyon veya davet linki hatası."""

    def __init__(self, status_code: int, detail: str, code: str = "auth_error") -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.code = code


def normalize_email(email: str) -> str:
    cleaned = (email or "").strip().lower()
    if not cleaned or "@" not in cleaned or "." not in cleaned.split("@", 1)[-1]:
        raise AuthError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Geçerli bir e-posta adresi giriniz.",
            code="invalid_email",
        )
    return cleaned


def normalize_role(role: str) -> str:
    cleaned = (role or "candidate").strip().lower()
    if cleaned not in VALID_ROLES:
        raise AuthError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Geçersiz rol. İzin verilen roller: 'recruiter', 'candidate'.",
            code="invalid_role",
        )
    return cleaned


def normalize_org_role(role: str) -> str:
    cleaned = (role or "recruiter").strip().lower()
    if cleaned not in VALID_ORG_ROLES:
        raise AuthError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "Geçersiz organizasyon rolü. İzin verilen roller: "
                "'admin', 'recruiter', 'hiring_manager', 'viewer'."
            ),
            code="invalid_org_role",
        )
    return cleaned


def normalize_plan(plan: str) -> str:
    cleaned = (plan or "starter").strip().lower()
    if cleaned not in VALID_PLANS:
        raise AuthError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Geçersiz plan. İzin verilen planlar: 'starter', 'pro', 'enterprise'.",
            code="invalid_plan",
        )
    return cleaned


def slugify_org_name(name: str) -> str:
    translated = (name or "").strip().translate(_TR_SLUG_MAP).lower()
    slug = re.sub(r"[^a-z0-9]+", "-", translated).strip("-")
    if not slug:
        slug = f"workspace-{secrets.token_hex(3)}"
    return slug[:96]


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256((raw_token or "").strip().encode("utf-8")).hexdigest()


def hash_password(plain_password: str) -> str:
    """Şifreyi bcrypt ile tuzlayarak güvenli biçimde hashler."""
    if not isinstance(plain_password, str) or len(plain_password) < MIN_PASSWORD_LENGTH:
        raise AuthError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Şifre en az {MIN_PASSWORD_LENGTH} karakter olmalıdır.",
            code="weak_password",
        )
    raw = plain_password.encode("utf-8")
    if len(raw) > MAX_PASSWORD_BYTES:
        raise AuthError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Şifre en fazla {MAX_PASSWORD_BYTES} bayt uzunluğunda olabilir.",
            code="password_too_long",
        )
    salt = bcrypt.gensalt(rounds=BCRYPT_ROUNDS)
    return bcrypt.hashpw(raw, salt).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Düz metin şifreyi kayıtlı bcrypt özetiyle sabit zamanda doğrular."""
    if not plain_password or not password_hash:
        return False
    raw = plain_password.encode("utf-8")
    if len(raw) > MAX_PASSWORD_BYTES:
        return False
    try:
        return bcrypt.checkpw(raw, password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def create_access_token(
    *,
    user_id: str,
    email: str,
    role: str,
    org_id: Optional[str] = None,
    org_role: Optional[str] = None,
    expires_minutes: Optional[int] = None,
    extra_claims: Optional[Dict[str, Any]] = None,
) -> Tuple[str, int]:
    """Kullanıcı veya davetli aday için imzalı JWT erişim jetonu üretir."""
    ttl_minutes = (
        expires_minutes if expires_minutes is not None else settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES
    )
    now = utc_now()
    exp = now + timedelta(minutes=ttl_minutes)
    payload: Dict[str, Any] = {
        "sub": str(user_id),
        "email": email,
        "role": normalize_role(role),
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    if org_id:
        payload["org_id"] = str(org_id)
    if org_role:
        payload["org_role"] = normalize_org_role(org_role)
    if extra_claims:
        payload.update(extra_claims)
    token = jwt.encode(
        payload,
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )
    return token, ttl_minutes * 60


def decode_access_token(token: str) -> Dict[str, Any]:
    """JWT jetonunu doğrular ve çözümlenmiş talepleri (claims) döndürür."""
    cleaned = (token or "").strip()
    if not cleaned:
        raise AuthError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Erişim jetonu (Bearer token) eksik.",
            code="missing_token",
        )
    try:
        payload = jwt.decode(
            cleaned,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Oturum jetonunun süresi dolmuş. Lütfen yeniden giriş yapın.",
            code="token_expired",
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise AuthError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Geçersiz erişim jetonu.",
            code="invalid_token",
        ) from exc

    role = str(payload.get("role") or "").strip().lower()
    sub = str(payload.get("sub") or "").strip()
    if not sub or role not in VALID_ROLES:
        raise AuthError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Jeton içeriği geçersiz veya eksik.",
            code="invalid_token_claims",
        )
    return {
        "id": sub,
        "email": payload.get("email") or "",
        "role": role,
        "org_id": payload.get("org_id"),
        "org_role": payload.get("org_role"),
        "session_id": payload.get("session_id"),
        "invite_token_id": payload.get("invite_token_id"),
        "exp": payload.get("exp"),
        "iat": payload.get("iat"),
    }


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_user_public(
    *,
    user_id: str,
    email: str,
    role: str,
    full_name: Optional[str],
    is_active: bool,
    created_at: datetime,
    is_email_verified: bool = False,
    email_verified_at: Optional[datetime] = None,
    org_id: Optional[str] = None,
    org_role: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "id": str(user_id),
        "email": email,
        "role": role,
        "full_name": full_name,
        "is_active": is_active,
        "is_email_verified": bool(is_email_verified),
        "email_verified_at": _ensure_utc(email_verified_at).isoformat()
        if email_verified_at
        else None,
        "org_id": str(org_id) if org_id else None,
        "org_role": org_role,
        "created_at": _ensure_utc(created_at).isoformat() if created_at else None,
    }


def _format_org_public(
    *,
    org_id: str,
    name: str,
    slug: str,
    plan: str,
    created_at: Optional[datetime] = None,
    role: Optional[str] = None,
) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "id": str(org_id),
        "name": name,
        "slug": slug,
        "plan": plan,
        "created_at": _ensure_utc(created_at).isoformat() if created_at else None,
    }
    if role is not None:
        out["role"] = role
    return out


def _build_invite_url(token: str) -> str:
    base = (settings.INVITE_BASE_URL or "").strip().rstrip("/")
    path = f"/?invite={token}"
    return f"{base}{path}" if base else path


def _build_org_invite_url(token: str) -> str:
    base = (settings.INVITE_BASE_URL or "").strip().rstrip("/")
    path = f"/api/v1/orgs/invites/accept?token={token}"
    return f"{base}{path}" if base else path


def _try_uuid(raw: Optional[str]) -> Optional[uuid.UUID]:
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw).strip())
    except ValueError:
        return None


class AuthService:
    """Kullanıcı kaydı, giriş doğrulama, multi-tenant organizasyon yönetimi,
    ekip daveti, e-posta doğrulama, şifre sıfırlama ve aday davet servisi.

    PostgreSQL aktif olduğunda ORM tablolarını kullanır;
    çevrimdışı geliştirme ve test ortamında otomatik olarak bellek içi depoya düşer.
    """

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._users_by_email: Dict[str, Dict[str, Any]] = {}
        self._users_by_id: Dict[str, Dict[str, Any]] = {}
        self._invites_by_token: Dict[str, Dict[str, Any]] = {}
        self._orgs_by_id: Dict[str, Dict[str, Any]] = {}
        self._orgs_by_slug: Dict[str, str] = {}
        self._org_members: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self._org_invites_by_token: Dict[str, Dict[str, Any]] = {}
        self._password_reset_tokens: Dict[str, Dict[str, Any]] = {}

    def reset_in_memory_state(self) -> None:
        """Test izolasyonu için bellek içi kullanıcı, organizasyon ve davet depolarını temizler."""
        self._users_by_email.clear()
        self._users_by_id.clear()
        self._invites_by_token.clear()
        self._orgs_by_id.clear()
        self._orgs_by_slug.clear()
        self._org_members.clear()
        self._org_invites_by_token.clear()
        self._password_reset_tokens.clear()

    async def _resolve_unique_slug_db(self, db: AsyncSession, base_slug: str) -> str:
        candidate = base_slug
        for attempt in range(8):
            res = await db.execute(select(Organization.id).where(Organization.slug == candidate))
            if res.scalar_one_or_none() is None:
                return candidate
            candidate = f"{base_slug[:86]}-{secrets.token_hex(3 if attempt < 4 else 4)}"
        return f"{base_slug[:80]}-{uuid.uuid4().hex[:8]}"

    def _resolve_unique_slug_memory(self, base_slug: str) -> str:
        candidate = base_slug
        while candidate in self._orgs_by_slug:
            candidate = f"{base_slug[:86]}-{secrets.token_hex(3)}"
        return candidate

    async def _get_primary_membership(
        self,
        user_id: str,
        db: Optional[AsyncSession] = None,
    ) -> Optional[Dict[str, Any]]:
        orgs = await self.list_user_organizations(user_id, db=db)
        return orgs[0] if orgs else None

    async def register_user(
        self,
        *,
        email: str,
        password: str,
        role: str = "candidate",
        full_name: Optional[str] = None,
        organization_name: Optional[str] = None,
        org_slug: Optional[str] = None,
        plan: str = "starter",
        team_invite_token: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        norm_email = normalize_email(email)
        norm_role = normalize_role(role)
        norm_plan = normalize_plan(plan)
        pw_hash = hash_password(password)
        clean_name = (full_name or "").strip() or None
        clean_org_name = (organization_name or "").strip() or None
        clean_team_token = (team_invite_token or "").strip() or None
        verification_token = secrets.token_urlsafe(32)
        now = utc_now()

        if clean_team_token:
            # Ekip davetiyle kayıt olan kullanıcılar kurumsal üye rolü (`recruiter`) alır;
            # organizasyon içi yetkileri `org_role` ile belirlenir.
            norm_role = "recruiter"

        should_create_org = bool(not clean_team_token and (norm_role == "recruiter" or clean_org_name))
        effective_org_name = clean_org_name or (
            f"{clean_name or norm_email.split('@', 1)[0]} Workspace" if should_create_org else None
        )

        if db is not None and is_db_online():
            try:
                existing = await db.execute(select(User).where(User.email == norm_email))
                if existing.scalar_one_or_none() is not None:
                    raise AuthError(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Bu e-posta adresiyle kayıtlı bir kullanıcı zaten var.",
                        code="email_already_registered",
                    )

                invite_row: Optional[OrganizationInvite] = None
                if clean_team_token:
                    inv_res = await db.execute(
                        select(OrganizationInvite).where(
                            OrganizationInvite.token == clean_team_token
                        )
                    )
                    invite_row = inv_res.scalar_one_or_none()
                    if invite_row is None:
                        raise AuthError(
                            status_code=status.HTTP_404_NOT_FOUND,
                            detail="Ekip davet jetonu geçersiz veya bulunamadı.",
                            code="org_invite_not_found",
                        )
                    if invite_row.accepted_at is not None:
                        raise AuthError(
                            status_code=status.HTTP_410_GONE,
                            detail="Bu ekip daveti daha önce kullanılmış.",
                            code="org_invite_already_accepted",
                        )
                    exp_utc = _ensure_utc(invite_row.expires_at)
                    if exp_utc is not None and exp_utc <= now:
                        raise AuthError(
                            status_code=status.HTTP_410_GONE,
                            detail="Bu ekip davetinin süresi dolmuş.",
                            code="org_invite_expired",
                        )
                    if normalize_email(invite_row.email) != norm_email:
                        raise AuthError(
                            status_code=status.HTTP_403_FORBIDDEN,
                            detail="Bu davet farklı bir e-posta adresi için oluşturulmuş.",
                            code="org_invite_email_mismatch",
                        )

                user_row = User(
                    id=uuid.uuid4(),
                    email=norm_email,
                    password_hash=pw_hash,
                    role=norm_role,
                    full_name=clean_name,
                    is_active=True,
                    is_email_verified=False,
                    email_verification_token=verification_token,
                    email_verified_at=None,
                    created_at=now,
                    updated_at=now,
                )
                db.add(user_row)
                await db.flush()

                org_public: Optional[Dict[str, Any]] = None
                org_id_str: Optional[str] = None
                org_role_str: Optional[str] = None

                if invite_row is not None:
                    org_res = await db.execute(
                        select(Organization).where(Organization.id == invite_row.org_id)
                    )
                    org_row = org_res.scalar_one_or_none()
                    if org_row is None:
                        raise AuthError(
                            status_code=status.HTTP_404_NOT_FOUND,
                            detail="Davet edilen organizasyon artık mevcut değil.",
                            code="org_not_found",
                        )
                    member_row = OrganizationMember(
                        id=uuid.uuid4(),
                        org_id=org_row.id,
                        user_id=user_row.id,
                        role=invite_row.role,
                        invited_by_user_id=invite_row.invited_by_user_id,
                        created_at=now,
                        updated_at=now,
                    )
                    invite_row.accepted_at = now
                    db.add(member_row)
                    org_id_str = str(org_row.id)
                    org_role_str = invite_row.role
                    org_public = _format_org_public(
                        org_id=org_id_str,
                        name=org_row.name,
                        slug=org_row.slug,
                        plan=org_row.plan,
                        created_at=org_row.created_at,
                        role=org_role_str,
                    )
                elif should_create_org and effective_org_name:
                    base_slug = slugify_org_name(org_slug or effective_org_name)
                    final_slug = await self._resolve_unique_slug_db(db, base_slug)
                    org_row = Organization(
                        id=uuid.uuid4(),
                        name=effective_org_name,
                        slug=final_slug,
                        plan=norm_plan,
                        created_by_user_id=user_row.id,
                        created_at=now,
                        updated_at=now,
                    )
                    db.add(org_row)
                    await db.flush()
                    member_row = OrganizationMember(
                        id=uuid.uuid4(),
                        org_id=org_row.id,
                        user_id=user_row.id,
                        role="admin",
                        invited_by_user_id=user_row.id,
                        created_at=now,
                        updated_at=now,
                    )
                    db.add(member_row)
                    org_id_str = str(org_row.id)
                    org_role_str = "admin"
                    org_public = _format_org_public(
                        org_id=org_id_str,
                        name=org_row.name,
                        slug=org_row.slug,
                        plan=org_row.plan,
                        created_at=org_row.created_at,
                        role="admin",
                    )

                await db.commit()
                await db.refresh(user_row)
                result = _format_user_public(
                    user_id=str(user_row.id),
                    email=user_row.email,
                    role=user_row.role,
                    full_name=user_row.full_name,
                    is_active=user_row.is_active,
                    is_email_verified=user_row.is_email_verified,
                    email_verified_at=user_row.email_verified_at,
                    org_id=org_id_str,
                    org_role=org_role_str,
                    created_at=user_row.created_at,
                )
                result["organization"] = org_public
                result["email_verification_token"] = verification_token
                return result
            except AuthError:
                raise
            except Exception as exc:
                logger.warning("Kullanıcı DB kaydı atlandı, bellek içi depoya düşülüyor: %s", exc)
                try:
                    await db.rollback()
                except Exception:
                    pass

        async with self._lock:
            if norm_email in self._users_by_email:
                raise AuthError(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Bu e-posta adresiyle kayıtlı bir kullanıcı zaten var.",
                    code="email_already_registered",
                )

            inv_rec: Optional[Dict[str, Any]] = None
            if clean_team_token:
                inv_rec = self._org_invites_by_token.get(clean_team_token)
                if inv_rec is None:
                    raise AuthError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail="Ekip davet jetonu geçersiz veya bulunamadı.",
                        code="org_invite_not_found",
                    )
                if inv_rec.get("accepted_at") is not None:
                    raise AuthError(
                        status_code=status.HTTP_410_GONE,
                        detail="Bu ekip daveti daha önce kullanılmış.",
                        code="org_invite_already_accepted",
                    )
                exp_utc = _ensure_utc(inv_rec.get("expires_at"))
                if exp_utc is not None and exp_utc <= now:
                    raise AuthError(
                        status_code=status.HTTP_410_GONE,
                        detail="Bu ekip davetinin süresi dolmuş.",
                        code="org_invite_expired",
                    )
                if normalize_email(inv_rec["email"]) != norm_email:
                    raise AuthError(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Bu davet farklı bir e-posta adresi için oluşturulmuş.",
                        code="org_invite_email_mismatch",
                    )

            user_id = str(uuid.uuid4())
            record = {
                "id": user_id,
                "email": norm_email,
                "password_hash": pw_hash,
                "role": norm_role,
                "full_name": clean_name,
                "is_active": True,
                "is_email_verified": False,
                "email_verification_token": verification_token,
                "email_verified_at": None,
                "created_at": now,
            }
            self._users_by_email[norm_email] = record
            self._users_by_id[user_id] = record

            org_public = None
            org_id_str = None
            org_role_str = None

            if inv_rec is not None:
                org_rec = self._orgs_by_id.get(inv_rec["org_id"])
                if org_rec is None:
                    raise AuthError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail="Davet edilen organizasyon artık mevcut değil.",
                        code="org_not_found",
                    )
                org_id_str = org_rec["id"]
                org_role_str = inv_rec["role"]
                self._org_members[(org_id_str, user_id)] = {
                    "id": str(uuid.uuid4()),
                    "org_id": org_id_str,
                    "user_id": user_id,
                    "role": org_role_str,
                    "invited_by_user_id": inv_rec.get("invited_by_user_id"),
                    "created_at": now,
                    "updated_at": now,
                }
                inv_rec["accepted_at"] = now
                org_public = _format_org_public(
                    org_id=org_rec["id"],
                    name=org_rec["name"],
                    slug=org_rec["slug"],
                    plan=org_rec["plan"],
                    created_at=org_rec["created_at"],
                    role=org_role_str,
                )
            elif should_create_org and effective_org_name:
                org_id_str = str(uuid.uuid4())
                base_slug = slugify_org_name(org_slug or effective_org_name)
                final_slug = self._resolve_unique_slug_memory(base_slug)
                org_rec = {
                    "id": org_id_str,
                    "name": effective_org_name,
                    "slug": final_slug,
                    "plan": norm_plan,
                    "created_by_user_id": user_id,
                    "created_at": now,
                    "updated_at": now,
                }
                self._orgs_by_id[org_id_str] = org_rec
                self._orgs_by_slug[final_slug] = org_id_str
                org_role_str = "admin"
                self._org_members[(org_id_str, user_id)] = {
                    "id": str(uuid.uuid4()),
                    "org_id": org_id_str,
                    "user_id": user_id,
                    "role": "admin",
                    "invited_by_user_id": user_id,
                    "created_at": now,
                    "updated_at": now,
                }
                org_public = _format_org_public(
                    org_id=org_id_str,
                    name=org_rec["name"],
                    slug=org_rec["slug"],
                    plan=org_rec["plan"],
                    created_at=now,
                    role="admin",
                )

            result = _format_user_public(
                user_id=user_id,
                email=norm_email,
                role=norm_role,
                full_name=clean_name,
                is_active=True,
                is_email_verified=False,
                email_verified_at=None,
                org_id=org_id_str,
                org_role=org_role_str,
                created_at=now,
            )
            result["organization"] = org_public
            result["email_verification_token"] = verification_token
            return result

    async def authenticate_user(
        self,
        *,
        email: str,
        password: str,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        norm_email = normalize_email(email)
        user_record: Optional[Dict[str, Any]] = None

        if db is not None and is_db_online():
            try:
                res = await db.execute(select(User).where(User.email == norm_email))
                row = res.scalar_one_or_none()
                if row is not None:
                    user_record = {
                        "id": str(row.id),
                        "email": row.email,
                        "password_hash": row.password_hash,
                        "role": row.role,
                        "full_name": row.full_name,
                        "is_active": row.is_active,
                        "is_email_verified": row.is_email_verified,
                        "email_verified_at": row.email_verified_at,
                        "created_at": row.created_at,
                    }
            except Exception as exc:
                logger.warning("Kullanıcı DB okuma atlandı, bellek içi depoya bakılıyor: %s", exc)

        if user_record is None:
            async with self._lock:
                user_record = self._users_by_email.get(norm_email)

        if user_record is None or not verify_password(password, user_record["password_hash"]):
            raise AuthError(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="E-posta veya şifre hatalı.",
                code="invalid_credentials",
            )
        if not user_record.get("is_active", True):
            raise AuthError(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Bu kullanıcı hesabı pasif durumda.",
                code="inactive_user",
            )

        primary_org = await self._get_primary_membership(user_record["id"], db=db)
        out = _format_user_public(
            user_id=user_record["id"],
            email=user_record["email"],
            role=user_record["role"],
            full_name=user_record.get("full_name"),
            is_active=user_record.get("is_active", True),
            is_email_verified=user_record.get("is_email_verified", False),
            email_verified_at=user_record.get("email_verified_at"),
            org_id=primary_org["id"] if primary_org else None,
            org_role=primary_org["role"] if primary_org else None,
            created_at=user_record["created_at"],
        )
        out["organization"] = primary_org
        return out

    async def get_user_by_id(
        self,
        user_id: str,
        db: Optional[AsyncSession] = None,
    ) -> Optional[Dict[str, Any]]:
        if db is not None and is_db_online():
            try:
                uid = uuid.UUID(str(user_id))
                res = await db.execute(select(User).where(User.id == uid))
                row = res.scalar_one_or_none()
                if row is not None:
                    return _format_user_public(
                        user_id=str(row.id),
                        email=row.email,
                        role=row.role,
                        full_name=row.full_name,
                        is_active=row.is_active,
                        is_email_verified=row.is_email_verified,
                        email_verified_at=row.email_verified_at,
                        created_at=row.created_at,
                    )
            except Exception:
                pass

        async with self._lock:
            rec = self._users_by_id.get(str(user_id))
            if rec is None:
                return None
            return _format_user_public(
                user_id=rec["id"],
                email=rec["email"],
                role=rec["role"],
                full_name=rec.get("full_name"),
                is_active=rec.get("is_active", True),
                is_email_verified=rec.get("is_email_verified", False),
                email_verified_at=rec.get("email_verified_at"),
                created_at=rec["created_at"],
            )

    # =========================================================================
    # E-POSTA DOĞRULAMA & ŞİFRE SIFIRLAMA (P-01)
    # =========================================================================

    async def verify_email(
        self,
        *,
        token: str,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        clean_token = (token or "").strip()
        if not clean_token:
            raise AuthError(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Doğrulama jetonu boş olamaz.",
                code="missing_verification_token",
            )
        now = utc_now()

        if db is not None and is_db_online():
            try:
                res = await db.execute(
                    select(User).where(User.email_verification_token == clean_token)
                )
                row = res.scalar_one_or_none()
                if row is not None:
                    row.is_email_verified = True
                    row.email_verified_at = now
                    row.email_verification_token = None
                    await db.commit()
                    await db.refresh(row)
                    return _format_user_public(
                        user_id=str(row.id),
                        email=row.email,
                        role=row.role,
                        full_name=row.full_name,
                        is_active=row.is_active,
                        is_email_verified=True,
                        email_verified_at=row.email_verified_at,
                        created_at=row.created_at,
                    )
            except AuthError:
                raise
            except Exception as exc:
                logger.warning("E-posta doğrulama DB güncellemesi atlandı: %s", exc)
                try:
                    await db.rollback()
                except Exception:
                    pass

        async with self._lock:
            for rec in self._users_by_id.values():
                if rec.get("email_verification_token") == clean_token:
                    rec["is_email_verified"] = True
                    rec["email_verified_at"] = now
                    rec["email_verification_token"] = None
                    return _format_user_public(
                        user_id=rec["id"],
                        email=rec["email"],
                        role=rec["role"],
                        full_name=rec.get("full_name"),
                        is_active=rec.get("is_active", True),
                        is_email_verified=True,
                        email_verified_at=now,
                        created_at=rec["created_at"],
                    )

        raise AuthError(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="E-posta doğrulama jetonu geçersiz veya daha önce kullanılmış.",
            code="invalid_verification_token",
        )

    async def resend_email_verification(
        self,
        *,
        user_id: str,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        new_token = secrets.token_urlsafe(32)
        if db is not None and is_db_online():
            try:
                uid = _try_uuid(user_id)
                if uid is not None:
                    res = await db.execute(select(User).where(User.id == uid))
                    row = res.scalar_one_or_none()
                    if row is not None:
                        if row.is_email_verified:
                            return {
                                "already_verified": True,
                                "email": row.email,
                                "verification_token": None,
                            }
                        row.email_verification_token = new_token
                        await db.commit()
                        return {
                            "already_verified": False,
                            "email": row.email,
                            "verification_token": new_token,
                        }
            except Exception as exc:
                logger.warning("Doğrulama jetonu yenileme DB hatası: %s", exc)
                try:
                    await db.rollback()
                except Exception:
                    pass

        async with self._lock:
            rec = self._users_by_id.get(str(user_id))
            if rec is None:
                raise AuthError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Kullanıcı bulunamadı.",
                    code="user_not_found",
                )
            if rec.get("is_email_verified"):
                return {
                    "already_verified": True,
                    "email": rec["email"],
                    "verification_token": None,
                }
            rec["email_verification_token"] = new_token
            return {
                "already_verified": False,
                "email": rec["email"],
                "verification_token": new_token,
            }

    async def request_password_reset(
        self,
        *,
        email: str,
        db: Optional[AsyncSession] = None,
    ) -> Optional[Dict[str, Any]]:
        norm_email = normalize_email(email)
        now = utc_now()
        expires_at = now + timedelta(minutes=settings.PASSWORD_RESET_TTL_MINUTES)
        raw_token = secrets.token_urlsafe(32)
        token_hash = _hash_token(raw_token)

        if db is not None and is_db_online():
            try:
                res = await db.execute(select(User).where(User.email == norm_email))
                user_row = res.scalar_one_or_none()
                if user_row is not None:
                    db.add(
                        PasswordResetToken(
                            id=uuid.uuid4(),
                            user_id=user_row.id,
                            token_hash=token_hash,
                            expires_at=expires_at,
                            used_at=None,
                            created_at=now,
                        )
                    )
                    await db.commit()
                    return {
                        "email": norm_email,
                        "token": raw_token,
                        "expires_at": expires_at.isoformat(),
                    }
            except Exception as exc:
                logger.warning("Şifre sıfırlama DB kaydı atlandı: %s", exc)
                try:
                    await db.rollback()
                except Exception:
                    pass

        async with self._lock:
            rec = self._users_by_email.get(norm_email)
            if rec is None:
                return None
            self._password_reset_tokens[token_hash] = {
                "id": str(uuid.uuid4()),
                "user_id": rec["id"],
                "token_hash": token_hash,
                "expires_at": expires_at,
                "used_at": None,
                "created_at": now,
            }
            return {
                "email": norm_email,
                "token": raw_token,
                "expires_at": expires_at.isoformat(),
            }

    async def reset_password(
        self,
        *,
        token: str,
        new_password: str,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        clean_token = (token or "").strip()
        if not clean_token:
            raise AuthError(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Şifre sıfırlama jetonu boş olamaz.",
                code="missing_reset_token",
            )
        new_hash = hash_password(new_password)
        token_hash = _hash_token(clean_token)
        now = utc_now()

        if db is not None and is_db_online():
            try:
                res = await db.execute(
                    select(PasswordResetToken).where(PasswordResetToken.token_hash == token_hash)
                )
                row = res.scalar_one_or_none()
                if row is not None:
                    if row.used_at is not None:
                        raise AuthError(
                            status_code=status.HTTP_410_GONE,
                            detail="Bu şifre sıfırlama jetonu daha önce kullanılmış.",
                            code="reset_token_already_used",
                        )
                    exp_utc = _ensure_utc(row.expires_at)
                    if exp_utc is not None and exp_utc <= now:
                        raise AuthError(
                            status_code=status.HTTP_410_GONE,
                            detail="Bu şifre sıfırlama jetonunun süresi dolmuş.",
                            code="reset_token_expired",
                        )
                    upd = await db.execute(
                        update(PasswordResetToken)
                        .where(
                            PasswordResetToken.id == row.id,
                            PasswordResetToken.used_at.is_(None),
                        )
                        .values(used_at=now)
                    )
                    if upd.rowcount == 0:
                        raise AuthError(
                            status_code=status.HTTP_410_GONE,
                            detail="Bu şifre sıfırlama jetonu daha önce kullanılmış.",
                            code="reset_token_already_used",
                        )
                    await db.execute(
                        update(User)
                        .where(User.id == row.user_id)
                        .values(password_hash=new_hash, updated_at=now)
                    )
                    await db.commit()
                    return {"reset": True, "user_id": str(row.user_id)}
            except AuthError:
                raise
            except Exception as exc:
                logger.warning("Şifre sıfırlama DB güncellemesi atlandı: %s", exc)
                try:
                    await db.rollback()
                except Exception:
                    pass

        async with self._lock:
            rec = self._password_reset_tokens.get(token_hash)
            if rec is None:
                raise AuthError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Şifre sıfırlama jetonu geçersiz veya bulunamadı.",
                    code="invalid_reset_token",
                )
            if rec.get("used_at") is not None:
                raise AuthError(
                    status_code=status.HTTP_410_GONE,
                    detail="Bu şifre sıfırlama jetonu daha önce kullanılmış.",
                    code="reset_token_already_used",
                )
            exp_utc = _ensure_utc(rec.get("expires_at"))
            if exp_utc is not None and exp_utc <= now:
                raise AuthError(
                    status_code=status.HTTP_410_GONE,
                    detail="Bu şifre sıfırlama jetonunun süresi dolmuş.",
                    code="reset_token_expired",
                )
            user_rec = self._users_by_id.get(rec["user_id"])
            if user_rec is None:
                raise AuthError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Kullanıcı hesabı bulunamadı.",
                    code="user_not_found",
                )
            rec["used_at"] = now
            user_rec["password_hash"] = new_hash
            return {"reset": True, "user_id": user_rec["id"]}

    # =========================================================================
    # MULTI-TENANT ORGANIZASYON & EKİP YÖNETİMİ (P-01)
    # =========================================================================

    async def create_organization(
        self,
        *,
        name: str,
        owner_user_id: str,
        slug: Optional[str] = None,
        plan: str = "starter",
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        clean_name = (name or "").strip()
        if len(clean_name) < 2:
            raise AuthError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Şirket / çalışma alanı adı en az 2 karakter olmalıdır.",
                code="invalid_org_name",
            )
        norm_plan = normalize_plan(plan)
        base_slug = slugify_org_name(slug or clean_name)
        now = utc_now()

        if db is not None and is_db_online():
            try:
                owner_uuid = _try_uuid(owner_user_id)
                if owner_uuid is None:
                    raise AuthError(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Geçersiz kullanıcı kimliği.",
                        code="invalid_user_id",
                    )
                final_slug = await self._resolve_unique_slug_db(db, base_slug)
                org_row = Organization(
                    id=uuid.uuid4(),
                    name=clean_name,
                    slug=final_slug,
                    plan=norm_plan,
                    created_by_user_id=owner_uuid,
                    created_at=now,
                    updated_at=now,
                )
                db.add(org_row)
                await db.flush()
                db.add(
                    OrganizationMember(
                        id=uuid.uuid4(),
                        org_id=org_row.id,
                        user_id=owner_uuid,
                        role="admin",
                        invited_by_user_id=owner_uuid,
                        created_at=now,
                        updated_at=now,
                    )
                )
                await db.commit()
                await db.refresh(org_row)
                return _format_org_public(
                    org_id=str(org_row.id),
                    name=org_row.name,
                    slug=org_row.slug,
                    plan=org_row.plan,
                    created_at=org_row.created_at,
                    role="admin",
                )
            except AuthError:
                raise
            except Exception as exc:
                logger.warning("Organizasyon DB oluşturma atlandı: %s", exc)
                try:
                    await db.rollback()
                except Exception:
                    pass

        async with self._lock:
            org_id_str = str(uuid.uuid4())
            final_slug = self._resolve_unique_slug_memory(base_slug)
            org_rec = {
                "id": org_id_str,
                "name": clean_name,
                "slug": final_slug,
                "plan": norm_plan,
                "created_by_user_id": str(owner_user_id),
                "created_at": now,
                "updated_at": now,
            }
            self._orgs_by_id[org_id_str] = org_rec
            self._orgs_by_slug[final_slug] = org_id_str
            self._org_members[(org_id_str, str(owner_user_id))] = {
                "id": str(uuid.uuid4()),
                "org_id": org_id_str,
                "user_id": str(owner_user_id),
                "role": "admin",
                "invited_by_user_id": str(owner_user_id),
                "created_at": now,
                "updated_at": now,
            }
            return _format_org_public(
                org_id=org_id_str,
                name=clean_name,
                slug=final_slug,
                plan=norm_plan,
                created_at=now,
                role="admin",
            )

    async def list_user_organizations(
        self,
        user_id: str,
        db: Optional[AsyncSession] = None,
    ) -> List[Dict[str, Any]]:
        if db is not None and is_db_online():
            try:
                uid = _try_uuid(user_id)
                if uid is not None:
                    stmt = (
                        select(Organization, OrganizationMember.role)
                        .join(OrganizationMember, OrganizationMember.org_id == Organization.id)
                        .where(OrganizationMember.user_id == uid)
                        .order_by(asc(OrganizationMember.created_at))
                    )
                    rows = (await db.execute(stmt)).all()
                    if rows:
                        return [
                            _format_org_public(
                                org_id=str(org.id),
                                name=org.name,
                                slug=org.slug,
                                plan=org.plan,
                                created_at=org.created_at,
                                role=member_role,
                            )
                            for org, member_role in rows
                        ]
            except Exception as exc:
                logger.warning("Kullanıcı organizasyonları DB okuma atlandı: %s", exc)

        async with self._lock:
            memberships = [
                m for m in self._org_members.values() if m["user_id"] == str(user_id)
            ]
            memberships.sort(key=lambda m: m["created_at"])
            out: List[Dict[str, Any]] = []
            for m in memberships:
                org = self._orgs_by_id.get(m["org_id"])
                if org is not None:
                    out.append(
                        _format_org_public(
                            org_id=org["id"],
                            name=org["name"],
                            slug=org["slug"],
                            plan=org["plan"],
                            created_at=org["created_at"],
                            role=m["role"],
                        )
                    )
            return out

    async def get_organization(
        self,
        org_id: str,
        db: Optional[AsyncSession] = None,
    ) -> Optional[Dict[str, Any]]:
        if db is not None and is_db_online():
            try:
                oid = _try_uuid(org_id)
                if oid is not None:
                    res = await db.execute(select(Organization).where(Organization.id == oid))
                    org = res.scalar_one_or_none()
                    if org is not None:
                        return _format_org_public(
                            org_id=str(org.id),
                            name=org.name,
                            slug=org.slug,
                            plan=org.plan,
                            created_at=org.created_at,
                        )
            except Exception:
                pass

        async with self._lock:
            org = self._orgs_by_id.get(str(org_id))
            if org is None:
                return None
            return _format_org_public(
                org_id=org["id"],
                name=org["name"],
                slug=org["slug"],
                plan=org["plan"],
                created_at=org["created_at"],
            )

    async def get_user_org_membership(
        self,
        org_id: str,
        user_id: str,
        db: Optional[AsyncSession] = None,
    ) -> Optional[Dict[str, Any]]:
        if db is not None and is_db_online():
            try:
                oid = _try_uuid(org_id)
                uid = _try_uuid(user_id)
                if oid is not None and uid is not None:
                    res = await db.execute(
                        select(OrganizationMember).where(
                            OrganizationMember.org_id == oid,
                            OrganizationMember.user_id == uid,
                        )
                    )
                    row = res.scalar_one_or_none()
                    if row is not None:
                        return {
                            "id": str(row.id),
                            "org_id": str(row.org_id),
                            "user_id": str(row.user_id),
                            "role": row.role,
                            "created_at": _ensure_utc(row.created_at).isoformat(),
                        }
            except Exception:
                pass

        async with self._lock:
            rec = self._org_members.get((str(org_id), str(user_id)))
            if rec is None:
                return None
            return {
                "id": rec["id"],
                "org_id": rec["org_id"],
                "user_id": rec["user_id"],
                "role": rec["role"],
                "created_at": _ensure_utc(rec["created_at"]).isoformat(),
            }

    async def invite_org_member(
        self,
        *,
        org_id: str,
        inviter_user_id: str,
        inviter_org_role: Optional[str],
        email: str,
        role: str = "recruiter",
        expires_in_hours: Optional[float] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        norm_email = normalize_email(email)
        target_role = normalize_org_role(role)

        # Organizasyon içi üyelik rolünü doğrulamalıyız
        membership = await self.get_user_org_membership(org_id, inviter_user_id, db=db)
        effective_inviter_role = (membership or {}).get("role") or inviter_org_role
        if effective_inviter_role not in ORG_INVITE_ALLOWED_ROLES:
            raise AuthError(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Ekip üyesi davet etmek için 'admin' veya 'recruiter' rolü gereklidir.",
                code="org_invite_forbidden",
            )
        if target_role == "admin" and effective_inviter_role != "admin":
            raise AuthError(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Yalnızca organizasyon yöneticisi ('admin') yeni yönetici davet edebilir.",
                code="admin_invite_requires_admin",
            )

        ttl_hours = (
            float(expires_in_hours)
            if expires_in_hours is not None
            else float(settings.ORG_INVITE_DEFAULT_TTL_HOURS)
        )
        if ttl_hours <= 0 or ttl_hours > 24 * 30:
            raise AuthError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Davet süresi 0 ile 720 saat arasında olmalıdır.",
                code="invalid_invite_ttl",
            )

        now = utc_now()
        expires_at = now + timedelta(hours=ttl_hours)
        token = secrets.token_urlsafe(32)

        if db is not None and is_db_online():
            try:
                oid = _try_uuid(org_id)
                inviter_uuid = _try_uuid(inviter_user_id)
                if oid is None:
                    raise AuthError(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Geçersiz organizasyon kimliği.",
                        code="invalid_org_id",
                    )
                existing_member_stmt = (
                    select(OrganizationMember.id)
                    .join(User, User.id == OrganizationMember.user_id)
                    .where(
                        OrganizationMember.org_id == oid,
                        User.email == norm_email,
                    )
                )
                if (await db.execute(existing_member_stmt)).scalar_one_or_none() is not None:
                    raise AuthError(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Bu kullanıcı zaten organizasyonun üyesi.",
                        code="already_org_member",
                    )

                org_row = (
                    await db.execute(select(Organization).where(Organization.id == oid))
                ).scalar_one_or_none()
                if org_row is None:
                    raise AuthError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail="Organizasyon bulunamadı.",
                        code="org_not_found",
                    )

                inv_row = OrganizationInvite(
                    id=uuid.uuid4(),
                    org_id=oid,
                    email=norm_email,
                    role=target_role,
                    token=token,
                    invited_by_user_id=inviter_uuid,
                    expires_at=expires_at,
                    accepted_at=None,
                    created_at=now,
                )
                db.add(inv_row)
                await db.commit()
                return {
                    "id": str(inv_row.id),
                    "org_id": str(oid),
                    "organization_name": org_row.name,
                    "email": norm_email,
                    "role": target_role,
                    "token": token,
                    "invite_url": _build_org_invite_url(token),
                    "expires_at": expires_at.isoformat(),
                    "accepted_at": None,
                    "created_at": now.isoformat(),
                }
            except AuthError:
                raise
            except Exception as exc:
                logger.warning("Ekip daveti DB kaydı atlandı: %s", exc)
                try:
                    await db.rollback()
                except Exception:
                    pass

        async with self._lock:
            org_rec = self._orgs_by_id.get(str(org_id))
            if org_rec is None:
                raise AuthError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Organizasyon bulunamadı.",
                    code="org_not_found",
                )
            existing_user = self._users_by_email.get(norm_email)
            if existing_user is not None and (str(org_id), existing_user["id"]) in self._org_members:
                raise AuthError(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Bu kullanıcı zaten organizasyonun üyesi.",
                    code="already_org_member",
                )
            inv_id = str(uuid.uuid4())
            self._org_invites_by_token[token] = {
                "id": inv_id,
                "org_id": str(org_id),
                "email": norm_email,
                "role": target_role,
                "token": token,
                "invited_by_user_id": str(inviter_user_id),
                "expires_at": expires_at,
                "accepted_at": None,
                "created_at": now,
            }
            return {
                "id": inv_id,
                "org_id": str(org_id),
                "organization_name": org_rec["name"],
                "email": norm_email,
                "role": target_role,
                "token": token,
                "invite_url": _build_org_invite_url(token),
                "expires_at": expires_at.isoformat(),
                "accepted_at": None,
                "created_at": now.isoformat(),
            }

    async def accept_org_invite(
        self,
        *,
        token: str,
        current_user: Optional[Dict[str, Any]] = None,
        password: Optional[str] = None,
        full_name: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        clean_token = (token or "").strip()
        if not clean_token:
            raise AuthError(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Ekip davet jetonu boş olamaz.",
                code="missing_org_invite_token",
            )
        now = utc_now()

        # Mevcut oturum açık kullanıcı davet kabul ediyorsa doğrudan üyeliğe ekle
        if current_user is not None:
            user_id = current_user["id"]
            user_email = normalize_email(current_user.get("email") or "")

            if db is not None and is_db_online():
                try:
                    inv_row = (
                        await db.execute(
                            select(OrganizationInvite).where(
                                OrganizationInvite.token == clean_token
                            )
                        )
                    ).scalar_one_or_none()
                    if inv_row is None:
                        raise AuthError(
                            status_code=status.HTTP_404_NOT_FOUND,
                            detail="Ekip davet jetonu bulunamadı.",
                            code="org_invite_not_found",
                        )
                    if inv_row.accepted_at is not None:
                        raise AuthError(
                            status_code=status.HTTP_410_GONE,
                            detail="Bu ekip daveti daha önce kabul edilmiş.",
                            code="org_invite_already_accepted",
                        )
                    exp_utc = _ensure_utc(inv_row.expires_at)
                    if exp_utc is not None and exp_utc <= now:
                        raise AuthError(
                            status_code=status.HTTP_410_GONE,
                            detail="Bu ekip davetinin süresi dolmuş.",
                            code="org_invite_expired",
                        )
                    if normalize_email(inv_row.email) != user_email:
                        raise AuthError(
                            status_code=status.HTTP_403_FORBIDDEN,
                            detail="Bu davet yalnızca davet edilen e-posta hesabı tarafından kabul edilebilir.",
                            code="org_invite_email_mismatch",
                        )

                    uid = _try_uuid(user_id)
                    org_row = (
                        await db.execute(
                            select(Organization).where(Organization.id == inv_row.org_id)
                        )
                    ).scalar_one_or_none()
                    if org_row is None or uid is None:
                        raise AuthError(
                            status_code=status.HTTP_404_NOT_FOUND,
                            detail="Organizasyon veya kullanıcı bulunamadı.",
                            code="org_not_found",
                        )

                    existing_m = (
                        await db.execute(
                            select(OrganizationMember).where(
                                OrganizationMember.org_id == org_row.id,
                                OrganizationMember.user_id == uid,
                            )
                        )
                    ).scalar_one_or_none()
                    if existing_m is None:
                        db.add(
                            OrganizationMember(
                                id=uuid.uuid4(),
                                org_id=org_row.id,
                                user_id=uid,
                                role=inv_row.role,
                                invited_by_user_id=inv_row.invited_by_user_id,
                                created_at=now,
                                updated_at=now,
                            )
                        )
                    else:
                        existing_m.role = inv_row.role
                    inv_row.accepted_at = now

                    user_row = (
                        await db.execute(select(User).where(User.id == uid))
                    ).scalar_one_or_none()
                    if user_row is not None and user_row.role != "recruiter":
                        user_row.role = "recruiter"
                    await db.commit()

                    access_token, expires_in = create_access_token(
                        user_id=user_id,
                        email=user_email,
                        role="recruiter",
                        org_id=str(org_row.id),
                        org_role=inv_row.role,
                    )
                    return {
                        "accepted": True,
                        "access_token": access_token,
                        "token_type": "bearer",
                        "expires_in": expires_in,
                        "organization": _format_org_public(
                            org_id=str(org_row.id),
                            name=org_row.name,
                            slug=org_row.slug,
                            plan=org_row.plan,
                            created_at=org_row.created_at,
                            role=inv_row.role,
                        ),
                        "role": inv_row.role,
                    }
                except AuthError:
                    raise
                except Exception as exc:
                    logger.warning("Ekip daveti kabul DB hatası: %s", exc)
                    try:
                        await db.rollback()
                    except Exception:
                        pass

            async with self._lock:
                inv_rec = self._org_invites_by_token.get(clean_token)
                if inv_rec is None:
                    raise AuthError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail="Ekip davet jetonu bulunamadı.",
                        code="org_invite_not_found",
                    )
                if inv_rec.get("accepted_at") is not None:
                    raise AuthError(
                        status_code=status.HTTP_410_GONE,
                        detail="Bu ekip daveti daha önce kabul edilmiş.",
                        code="org_invite_already_accepted",
                    )
                exp_utc = _ensure_utc(inv_rec.get("expires_at"))
                if exp_utc is not None and exp_utc <= now:
                    raise AuthError(
                        status_code=status.HTTP_410_GONE,
                        detail="Bu ekip davetinin süresi dolmuş.",
                        code="org_invite_expired",
                    )
                if normalize_email(inv_rec["email"]) != user_email:
                    raise AuthError(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Bu davet yalnızca davet edilen e-posta hesabı tarafından kabul edilebilir.",
                        code="org_invite_email_mismatch",
                    )
                org_rec = self._orgs_by_id.get(inv_rec["org_id"])
                if org_rec is None:
                    raise AuthError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail="Organizasyon bulunamadı.",
                        code="org_not_found",
                    )
                self._org_members[(org_rec["id"], user_id)] = {
                    "id": str(uuid.uuid4()),
                    "org_id": org_rec["id"],
                    "user_id": user_id,
                    "role": inv_rec["role"],
                    "invited_by_user_id": inv_rec.get("invited_by_user_id"),
                    "created_at": now,
                    "updated_at": now,
                }
                inv_rec["accepted_at"] = now
                if user_id in self._users_by_id:
                    self._users_by_id[user_id]["role"] = "recruiter"

                access_token, expires_in = create_access_token(
                    user_id=user_id,
                    email=user_email,
                    role="recruiter",
                    org_id=org_rec["id"],
                    org_role=inv_rec["role"],
                )
                return {
                    "accepted": True,
                    "access_token": access_token,
                    "token_type": "bearer",
                    "expires_in": expires_in,
                    "organization": _format_org_public(
                        org_id=org_rec["id"],
                        name=org_rec["name"],
                        slug=org_rec["slug"],
                        plan=org_rec["plan"],
                        created_at=org_rec["created_at"],
                        role=inv_rec["role"],
                    ),
                    "role": inv_rec["role"],
                }

        # Oturum açmamış yeni kullanıcı: davet e-postasını okuyup register_user akışıyla hesabı oluştur
        invite_email: Optional[str] = None
        if db is not None and is_db_online():
            try:
                inv_row = (
                    await db.execute(
                        select(OrganizationInvite).where(OrganizationInvite.token == clean_token)
                    )
                ).scalar_one_or_none()
                if inv_row is not None:
                    invite_email = inv_row.email
            except Exception:
                pass
        if invite_email is None:
            async with self._lock:
                inv_rec = self._org_invites_by_token.get(clean_token)
                if inv_rec is not None:
                    invite_email = inv_rec["email"]

        if not invite_email:
            raise AuthError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Ekip davet jetonu bulunamadı.",
                code="org_invite_not_found",
            )
        if not password:
            raise AuthError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Yeni hesapla daveti kabul etmek için şifre belirlemelisiniz (veya mevcut hesabınızla giriş yapın).",
                code="password_required_for_invite",
            )

        user = await self.register_user(
            email=invite_email,
            password=password,
            role="recruiter",
            full_name=full_name,
            team_invite_token=clean_token,
            db=db,
        )
        access_token, expires_in = create_access_token(
            user_id=user["id"],
            email=user["email"],
            role=user["role"],
            org_id=user.get("org_id"),
            org_role=user.get("org_role"),
        )
        return {
            "accepted": True,
            "access_token": access_token,
            "token_type": "bearer",
            "expires_in": expires_in,
            "user": {k: v for k, v in user.items() if k not in {"organization", "email_verification_token"}},
            "organization": user.get("organization"),
            "role": user.get("org_role"),
        }

    async def list_org_members(
        self,
        *,
        org_id: str,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        now = utc_now()
        org = await self.get_organization(org_id, db=db)
        if org is None:
            raise AuthError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Organizasyon bulunamadı.",
                code="org_not_found",
            )

        members: List[Dict[str, Any]] = []
        pending_invites: List[Dict[str, Any]] = []

        if db is not None and is_db_online():
            try:
                oid = _try_uuid(org_id)
                if oid is not None:
                    m_stmt = (
                        select(OrganizationMember, User)
                        .join(User, User.id == OrganizationMember.user_id)
                        .where(OrganizationMember.org_id == oid)
                        .order_by(asc(OrganizationMember.created_at))
                    )
                    for m_row, u_row in (await db.execute(m_stmt)).all():
                        members.append(
                            {
                                "user_id": str(u_row.id),
                                "email": u_row.email,
                                "full_name": u_row.full_name,
                                "role": m_row.role,
                                "is_email_verified": u_row.is_email_verified,
                                "joined_at": _ensure_utc(m_row.created_at).isoformat(),
                            }
                        )
                    i_stmt = (
                        select(OrganizationInvite)
                        .where(
                            OrganizationInvite.org_id == oid,
                            OrganizationInvite.accepted_at.is_(None),
                        )
                        .order_by(desc(OrganizationInvite.created_at))
                    )
                    for inv in (await db.execute(i_stmt)).scalars().all():
                        exp_utc = _ensure_utc(inv.expires_at)
                        pending_invites.append(
                            {
                                "id": str(inv.id),
                                "email": inv.email,
                                "role": inv.role,
                                "token": inv.token,
                                "invite_url": _build_org_invite_url(inv.token),
                                "expires_at": exp_utc.isoformat() if exp_utc else None,
                                "is_expired": bool(exp_utc is not None and exp_utc <= now),
                                "created_at": _ensure_utc(inv.created_at).isoformat(),
                            }
                        )
                    return {
                        "organization": org,
                        "members": members,
                        "pending_invites": pending_invites,
                    }
            except Exception as exc:
                logger.warning("Organizasyon üyeleri DB okuma atlandı: %s", exc)

        async with self._lock:
            mem_rows = [m for m in self._org_members.values() if m["org_id"] == str(org_id)]
            mem_rows.sort(key=lambda m: m["created_at"])
            for m in mem_rows:
                u = self._users_by_id.get(m["user_id"])
                if u is not None:
                    members.append(
                        {
                            "user_id": u["id"],
                            "email": u["email"],
                            "full_name": u.get("full_name"),
                            "role": m["role"],
                            "is_email_verified": bool(u.get("is_email_verified", False)),
                            "joined_at": _ensure_utc(m["created_at"]).isoformat(),
                        }
                    )
            inv_rows = [
                inv
                for inv in self._org_invites_by_token.values()
                if inv["org_id"] == str(org_id) and inv.get("accepted_at") is None
            ]
            inv_rows.sort(key=lambda inv: inv["created_at"], reverse=True)
            for inv in inv_rows:
                exp_utc = _ensure_utc(inv["expires_at"])
                pending_invites.append(
                    {
                        "id": inv["id"],
                        "email": inv["email"],
                        "role": inv["role"],
                        "token": inv["token"],
                        "invite_url": _build_org_invite_url(inv["token"]),
                        "expires_at": exp_utc.isoformat() if exp_utc else None,
                        "is_expired": bool(exp_utc is not None and exp_utc <= now),
                        "created_at": _ensure_utc(inv["created_at"]).isoformat(),
                    }
                )
        return {
            "organization": org,
            "members": members,
            "pending_invites": pending_invites,
        }

    async def update_org_member_role(
        self,
        *,
        org_id: str,
        actor_user_id: str,
        target_user_id: str,
        new_role: str,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        norm_role = normalize_org_role(new_role)
        actor_membership = await self.get_user_org_membership(org_id, actor_user_id, db=db)
        if not actor_membership or actor_membership["role"] != "admin":
            raise AuthError(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Üye rollerini yalnızca organizasyon yöneticisi ('admin') güncelleyebilir.",
                code="admin_required",
            )

        if db is not None and is_db_online():
            try:
                oid = _try_uuid(org_id)
                t_uid = _try_uuid(target_user_id)
                if oid is None or t_uid is None:
                    raise AuthError(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Geçersiz organizasyon veya kullanıcı kimliği.",
                        code="invalid_id",
                    )
                rows = (
                    await db.execute(
                        select(OrganizationMember).where(OrganizationMember.org_id == oid)
                    )
                ).scalars().all()
                target_row = next((r for r in rows if r.user_id == t_uid), None)
                if target_row is None:
                    raise AuthError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail="Hedef kullanıcı bu organizasyonda bulunamadı.",
                        code="member_not_found",
                    )
                admin_count = sum(1 for r in rows if r.role == "admin")
                if target_row.role == "admin" and norm_role != "admin" and admin_count <= 1:
                    raise AuthError(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Organizasyondaki son yöneticinin rolü düşürülemez.",
                        code="last_admin_protected",
                    )
                target_row.role = norm_role
                target_row.updated_at = utc_now()
                await db.commit()
                return {
                    "org_id": str(oid),
                    "user_id": str(t_uid),
                    "role": norm_role,
                }
            except AuthError:
                raise
            except Exception as exc:
                logger.warning("Üye rol güncelleme DB hatası: %s", exc)
                try:
                    await db.rollback()
                except Exception:
                    pass

        async with self._lock:
            key = (str(org_id), str(target_user_id))
            target = self._org_members.get(key)
            if target is None:
                raise AuthError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Hedef kullanıcı bu organizasyonda bulunamadı.",
                    code="member_not_found",
                )
            admins = [
                m
                for m in self._org_members.values()
                if m["org_id"] == str(org_id) and m["role"] == "admin"
            ]
            if target["role"] == "admin" and norm_role != "admin" and len(admins) <= 1:
                raise AuthError(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Organizasyondaki son yöneticinin rolü düşürülemez.",
                    code="last_admin_protected",
                )
            target["role"] = norm_role
            target["updated_at"] = utc_now()
            return {
                "org_id": str(org_id),
                "user_id": str(target_user_id),
                "role": norm_role,
            }

    async def remove_org_member(
        self,
        *,
        org_id: str,
        actor_user_id: str,
        target_user_id: str,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        actor_membership = await self.get_user_org_membership(org_id, actor_user_id, db=db)
        if not actor_membership or actor_membership["role"] != "admin":
            raise AuthError(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Üye çıkarmak için organizasyon yöneticisi ('admin') rolü gereklidir.",
                code="admin_required",
            )

        if db is not None and is_db_online():
            try:
                oid = _try_uuid(org_id)
                t_uid = _try_uuid(target_user_id)
                if oid is None or t_uid is None:
                    raise AuthError(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Geçersiz organizasyon veya kullanıcı kimliği.",
                        code="invalid_id",
                    )
                rows = (
                    await db.execute(
                        select(OrganizationMember).where(OrganizationMember.org_id == oid)
                    )
                ).scalars().all()
                target_row = next((r for r in rows if r.user_id == t_uid), None)
                if target_row is None:
                    raise AuthError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail="Hedef kullanıcı bu organizasyonda bulunamadı.",
                        code="member_not_found",
                    )
                admin_count = sum(1 for r in rows if r.role == "admin")
                if target_row.role == "admin" and admin_count <= 1:
                    raise AuthError(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Organizasyondaki son yönetici çıkarılamaz.",
                        code="last_admin_protected",
                    )
                await db.execute(
                    delete(OrganizationMember).where(OrganizationMember.id == target_row.id)
                )
                await db.commit()
                return {"removed": True, "org_id": str(oid), "user_id": str(t_uid)}
            except AuthError:
                raise
            except Exception as exc:
                logger.warning("Üye çıkarma DB hatası: %s", exc)
                try:
                    await db.rollback()
                except Exception:
                    pass

        async with self._lock:
            key = (str(org_id), str(target_user_id))
            target = self._org_members.get(key)
            if target is None:
                raise AuthError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Hedef kullanıcı bu organizasyonda bulunamadı.",
                    code="member_not_found",
                )
            admins = [
                m
                for m in self._org_members.values()
                if m["org_id"] == str(org_id) and m["role"] == "admin"
            ]
            if target["role"] == "admin" and len(admins) <= 1:
                raise AuthError(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Organizasyondaki son yönetici çıkarılamaz.",
                    code="last_admin_protected",
                )
            del self._org_members[key]
            return {"removed": True, "org_id": str(org_id), "user_id": str(target_user_id)}

    # =========================================================================
    # TEK KULLANIMLIK ADAY DAVET LİNKLERİ (T-07 + P-01 org_id İZOLASYONU)
    # =========================================================================

    async def create_invite(
        self,
        *,
        session_id: Optional[str] = None,
        candidate_name: Optional[str] = None,
        candidate_email: Optional[str] = None,
        role_title: Optional[str] = None,
        expires_in_hours: Optional[float] = None,
        created_by_user_id: Optional[str] = None,
        org_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        clean_cand_name = (candidate_name or "").strip() or "Davetli Aday"
        clean_role_title = (role_title or "").strip() or "Senior Backend Developer"
        clean_cand_email = normalize_email(candidate_email) if candidate_email else None
        effective_org_id = str(org_id).strip() if org_id else None

        if session_id:
            try:
                session_uuid = uuid.UUID(str(session_id).strip())
            except ValueError as exc:
                raise AuthError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Geçersiz session_id UUID formatı.",
                    code="invalid_session_id",
                ) from exc
            existing_org = await session_manager.get_session_org_id(str(session_uuid))
            if effective_org_id and existing_org and existing_org != effective_org_id:
                raise AuthError(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Başka bir organizasyona ait mülakat oturumu için davet oluşturulamaz.",
                    code="cross_tenant_forbidden",
                )
        else:
            session_uuid = uuid.uuid4()

        session_id_str = str(session_uuid)
        ctx = await session_manager.get_or_create_session(
            session_id=session_id_str,
            candidate_name=clean_cand_name,
            role_title=clean_role_title,
            candidate_profile={"candidate_email": clean_cand_email} if clean_cand_email else None,
            org_id=effective_org_id,
        )
        if clean_cand_email:
            prof = dict(ctx.state.get("candidate_profile") or {})
            prof["candidate_email"] = clean_cand_email
            ctx.state["candidate_profile"] = prof
        effective_candidate_name = str(ctx.state.get("candidate_name") or clean_cand_name)
        effective_role_title = str(ctx.state.get("role_title") or clean_role_title)

        ttl_hours = (
            float(expires_in_hours)
            if expires_in_hours is not None
            else float(settings.INVITE_DEFAULT_TTL_HOURS)
        )
        if ttl_hours <= 0 or ttl_hours > 24 * 30:
            raise AuthError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Davet geçerlilik süresi 0 ile 720 saat arasında olmalıdır.",
                code="invalid_invite_ttl",
            )

        now = utc_now()
        expires_at = now + timedelta(hours=ttl_hours)
        token = secrets.token_urlsafe(32)
        creator_uuid = _try_uuid(created_by_user_id)
        org_uuid = _try_uuid(effective_org_id)

        stored_in_db = False
        if db is not None and is_db_online():
            try:
                sess_res = await db.execute(
                    select(InterviewSession).where(InterviewSession.id == session_uuid)
                )
                if sess_res.scalar_one_or_none() is None:
                    db.add(
                        InterviewSession(
                            id=session_uuid,
                            org_id=org_uuid,
                            candidate_name=effective_candidate_name,
                            role_title=effective_role_title,
                            current_stage=str(ctx.state.get("current_stage") or "introduction"),
                            state_snapshot={
                                "candidate_profile": {"org_id": effective_org_id}
                                if effective_org_id
                                else {},
                                "turn_count": 0,
                            },
                        )
                    )
                    await db.flush()

                invite_row = InterviewInvite(
                    id=uuid.uuid4(),
                    token=token,
                    session_id=session_uuid,
                    org_id=org_uuid,
                    created_by_user_id=creator_uuid,
                    candidate_email=clean_cand_email,
                    candidate_name=effective_candidate_name,
                    role_title=effective_role_title,
                    expires_at=expires_at,
                    used_at=None,
                    created_at=now,
                )
                db.add(invite_row)
                await db.commit()
                stored_in_db = True
            except Exception as exc:
                logger.warning("Davet DB kaydı atlandı, bellek içi depoya düşülüyor: %s", exc)
                try:
                    await db.rollback()
                except Exception:
                    pass

        if not stored_in_db:
            async with self._lock:
                self._invites_by_token[token] = {
                    "id": str(uuid.uuid4()),
                    "token": token,
                    "session_id": session_id_str,
                    "org_id": effective_org_id,
                    "created_by_user_id": str(creator_uuid) if creator_uuid else None,
                    "candidate_email": clean_cand_email,
                    "candidate_name": effective_candidate_name,
                    "role_title": effective_role_title,
                    "expires_at": expires_at,
                    "used_at": None,
                    "created_at": now,
                }

        invite_url = _build_invite_url(token)
        email_delivery: Optional[Dict[str, Any]] = None
        if clean_cand_email:
            try:
                from services.email_service import email_service

                org_info = (
                    await self.get_organization(effective_org_id, db=db)
                    if effective_org_id
                    else None
                )
                email_delivery = await email_service.send_templated_email(
                    template_key="interview_invite",
                    recipient_email=clean_cand_email,
                    recipient_name=effective_candidate_name,
                    variables={
                        "aday_adi": effective_candidate_name,
                        "pozisyon": effective_role_title,
                        "link": invite_url,
                        "son_tarih": expires_at.strftime("%d.%m.%Y %H:%M UTC"),
                        "sirket_adi": (org_info or {}).get("name") or settings.APP_NAME,
                    },
                    org_id=effective_org_id,
                    session_id=session_id_str,
                    invite_token=token,
                    db=db,
                )
            except Exception as exc:
                logger.warning("Otomatik davet maili gönderimi atlandı: %s", exc)

        return {
            "token": token,
            "invite_url": invite_url,
            "session_id": session_id_str,
            "org_id": effective_org_id,
            "candidate_name": effective_candidate_name,
            "candidate_email": clean_cand_email,
            "role_title": effective_role_title,
            "expires_at": expires_at.isoformat(),
            "used_at": None,
            "is_used": False,
            "is_expired": False,
            "created_at": now.isoformat(),
            "email_status": email_delivery.get("status") if email_delivery else None,
            "email_log_id": email_delivery.get("id") if email_delivery else None,
        }

    async def redeem_invite(
        self,
        *,
        token: str,
        consume: bool = True,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        """Tek kullanımlık aday davet linkini doğrular ve varsayılan olarak tüketir (`used_at`)."""
        clean_token = (token or "").strip()
        if not clean_token:
            raise AuthError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Davet linki bulunamadı.",
                code="invite_not_found",
            )

        now = utc_now()
        invite_data: Optional[Dict[str, Any]] = None

        if db is not None and is_db_online():
            try:
                res = await db.execute(
                    select(InterviewInvite).where(InterviewInvite.token == clean_token)
                )
                row = res.scalar_one_or_none()
                if row is not None:
                    exp_utc = _ensure_utc(row.expires_at)
                    if row.used_at is not None:
                        raise AuthError(
                            status_code=status.HTTP_410_GONE,
                            detail="Bu davet linki daha önce kullanılmış.",
                            code="invite_already_used",
                        )
                    if exp_utc is not None and exp_utc <= now:
                        raise AuthError(
                            status_code=status.HTTP_410_GONE,
                            detail="Bu davet linkinin süresi dolmuş.",
                            code="invite_expired",
                        )
                    used_at_val: Optional[datetime] = None
                    if consume:
                        upd = (
                            update(InterviewInvite)
                            .where(
                                InterviewInvite.token == clean_token,
                                InterviewInvite.used_at.is_(None),
                            )
                            .values(used_at=now)
                        )
                        upd_res = await db.execute(upd)
                        await db.commit()
                        if upd_res.rowcount == 0:
                            raise AuthError(
                                status_code=status.HTTP_410_GONE,
                                detail="Bu davet linki daha önce kullanılmış.",
                                code="invite_already_used",
                            )
                        used_at_val = now
                    invite_data = {
                        "token": row.token,
                        "session_id": str(row.session_id),
                        "org_id": str(row.org_id) if row.org_id else None,
                        "candidate_name": row.candidate_name or "Davetli Aday",
                        "candidate_email": row.candidate_email,
                        "role_title": row.role_title or "Senior Backend Developer",
                        "expires_at": exp_utc,
                        "used_at": used_at_val,
                    }
            except AuthError:
                raise
            except Exception as exc:
                logger.warning("Davet DB okuma atlandı, bellek içi depoya bakılıyor: %s", exc)
                try:
                    await db.rollback()
                except Exception:
                    pass

        if invite_data is None:
            async with self._lock:
                rec = self._invites_by_token.get(clean_token)
                if rec is None:
                    raise AuthError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail="Davet linki bulunamadı veya geçersiz.",
                        code="invite_not_found",
                    )
                exp_utc = _ensure_utc(rec["expires_at"])
                if rec.get("used_at") is not None:
                    raise AuthError(
                        status_code=status.HTTP_410_GONE,
                        detail="Bu davet linki daha önce kullanılmış.",
                        code="invite_already_used",
                    )
                if exp_utc is not None and exp_utc <= now:
                    raise AuthError(
                        status_code=status.HTTP_410_GONE,
                        detail="Bu davet linkinin süresi dolmuş.",
                        code="invite_expired",
                    )
                if consume:
                    rec["used_at"] = now
                invite_data = {
                    "token": rec["token"],
                    "session_id": rec["session_id"],
                    "org_id": rec.get("org_id"),
                    "candidate_name": rec.get("candidate_name") or "Davetli Aday",
                    "candidate_email": rec.get("candidate_email"),
                    "role_title": rec.get("role_title") or "Senior Backend Developer",
                    "expires_at": exp_utc,
                    "used_at": rec.get("used_at"),
                }

        session_id = invite_data["session_id"]
        await session_manager.get_or_create_session(
            session_id=session_id,
            candidate_name=invite_data["candidate_name"],
            role_title=invite_data["role_title"],
            org_id=invite_data.get("org_id"),
        )

        access_token, expires_in = create_access_token(
            user_id=f"invite:{clean_token[:12]}",
            email=invite_data.get("candidate_email") or "",
            role="candidate",
            org_id=invite_data.get("org_id"),
            extra_claims={
                "session_id": session_id,
                "invite_token_id": clean_token[:12],
            },
        )

        return {
            "valid": True,
            "consumed": bool(invite_data["used_at"] is not None),
            "token": invite_data["token"],
            "session_id": session_id,
            "org_id": invite_data.get("org_id"),
            "candidate_name": invite_data["candidate_name"],
            "candidate_email": invite_data.get("candidate_email"),
            "role_title": invite_data["role_title"],
            "websocket_url": f"/ws/interview/{session_id}",
            "access_token": access_token,
            "token_type": "bearer",
            "expires_in": expires_in,
            "role": "candidate",
            "expires_at": invite_data["expires_at"].isoformat()
            if invite_data["expires_at"]
            else None,
            "used_at": invite_data["used_at"].isoformat() if invite_data["used_at"] else None,
        }

    async def list_invites(
        self,
        *,
        session_id: Optional[str] = None,
        org_id: Optional[str] = None,
        limit: int = 50,
        db: Optional[AsyncSession] = None,
    ) -> List[Dict[str, Any]]:
        now = utc_now()
        results: List[Dict[str, Any]] = []
        target_org = str(org_id).strip() if org_id else None

        if db is not None and is_db_online():
            try:
                stmt = (
                    select(InterviewInvite).order_by(desc(InterviewInvite.created_at)).limit(limit)
                )
                if session_id:
                    stmt = stmt.where(InterviewInvite.session_id == uuid.UUID(str(session_id)))
                if target_org:
                    stmt = stmt.where(InterviewInvite.org_id == uuid.UUID(target_org))
                res = await db.execute(stmt)
                for row in res.scalars().all():
                    exp_utc = _ensure_utc(row.expires_at)
                    used_utc = _ensure_utc(row.used_at)
                    results.append(
                        {
                            "token": row.token,
                            "invite_url": _build_invite_url(row.token),
                            "session_id": str(row.session_id),
                            "org_id": str(row.org_id) if row.org_id else None,
                            "candidate_name": row.candidate_name,
                            "candidate_email": row.candidate_email,
                            "role_title": row.role_title,
                            "expires_at": exp_utc.isoformat() if exp_utc else None,
                            "used_at": used_utc.isoformat() if used_utc else None,
                            "is_used": used_utc is not None,
                            "is_expired": bool(exp_utc is not None and exp_utc <= now),
                            "created_at": _ensure_utc(row.created_at).isoformat(),
                        }
                    )
                return results
            except Exception as exc:
                logger.warning("Davet listesi DB okuma atlandı: %s", exc)

        async with self._lock:
            records = list(self._invites_by_token.values())
        if session_id:
            records = [r for r in records if r["session_id"] == str(session_id)]
        if target_org:
            records = [r for r in records if str(r.get("org_id") or "") == target_org]
        records.sort(key=lambda r: r["created_at"], reverse=True)
        for rec in records[:limit]:
            exp_utc = _ensure_utc(rec["expires_at"])
            used_utc = _ensure_utc(rec.get("used_at"))
            results.append(
                {
                    "token": rec["token"],
                    "invite_url": _build_invite_url(rec["token"]),
                    "session_id": rec["session_id"],
                    "org_id": rec.get("org_id"),
                    "candidate_name": rec.get("candidate_name"),
                    "candidate_email": rec.get("candidate_email"),
                    "role_title": rec.get("role_title"),
                    "expires_at": exp_utc.isoformat() if exp_utc else None,
                    "used_at": used_utc.isoformat() if used_utc else None,
                    "is_used": used_utc is not None,
                    "is_expired": bool(exp_utc is not None and exp_utc <= now),
                    "created_at": _ensure_utc(rec["created_at"]).isoformat(),
                }
            )
        return results

    async def _find_org_id_by_email_domain(
        self,
        domain: str,
        db: Optional[AsyncSession] = None,
    ) -> Optional[str]:
        norm_domain = (domain or "").strip().lower()
        if not norm_domain:
            return None
        suffix = f"@{norm_domain}"
        if db is not None and is_db_online():
            try:
                stmt = (
                    select(OrganizationMember.org_id)
                    .join(User, User.id == OrganizationMember.user_id)
                    .where(User.email.ilike(f"%{suffix}"))
                    .order_by(OrganizationMember.created_at.asc())
                    .limit(1)
                )
                found_org_id = (await db.execute(stmt)).scalar_one_or_none()
                if found_org_id is not None:
                    return str(found_org_id)
            except Exception as exc:
                logger.warning("SSO domain org arama DB hatası (%s): %s", norm_domain, exc)
        for (oid, uid) in self._org_members.keys():
            u = self._users_by_id.get(uid)
            if u and str(u.get("email") or "").lower().endswith(suffix):
                return oid
        return None

    async def login_or_provision_sso_user(
        self,
        *,
        email: str,
        full_name: Optional[str] = None,
        provider: str = "google",
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        """SSO kullanıcı girişini tamamlar; ilk girişte e-posta alan adına göre şirkete bağlar veya yeni workspace açar."""
        from services.sso_service import extract_corporate_domain

        norm_email = normalize_email(email)
        existing_user = None
        if db is not None and is_db_online():
            try:
                res = await db.execute(select(User).where(User.email == norm_email))
                db_user = res.scalar_one_or_none()
                if db_user is not None:
                    if not db_user.is_email_verified:
                        db_user.is_email_verified = True
                        db_user.email_verified_at = datetime.now(timezone.utc)
                        await db.commit()
                    existing_user = {
                        "id": str(db_user.id),
                        "email": db_user.email,
                        "role": db_user.role,
                        "full_name": db_user.full_name,
                        "is_email_verified": bool(db_user.is_email_verified),
                        "email_verified_at": _ensure_utc(db_user.email_verified_at).isoformat()
                        if db_user.email_verified_at
                        else None,
                    }
            except Exception as exc:
                logger.warning("SSO kullanıcı arama DB hatası (%s): %s", norm_email, exc)
        if existing_user is None and norm_email in self._users_by_email:
            mem = self._users_by_email[norm_email]
            mem["is_email_verified"] = True
            mem.setdefault("email_verified_at", datetime.now(timezone.utc))
            existing_user = {
                "id": mem["id"],
                "email": mem["email"],
                "role": mem["role"],
                "full_name": mem.get("full_name"),
                "is_email_verified": True,
                "email_verified_at": _ensure_utc(mem.get("email_verified_at")).isoformat()
                if mem.get("email_verified_at")
                else None,
            }

        if existing_user is not None:
            orgs = await self.list_user_organizations(existing_user["id"], db=db)
            active_org = orgs[0] if orgs else None
            return {
                "user": existing_user,
                "organization": active_org,
                "organizations": orgs,
                "created": False,
                "matched_existing_org": bool(active_org),
                "provider": provider,
            }

        domain = extract_corporate_domain(norm_email)
        matched_org_id = await self._find_org_id_by_email_domain(domain, db=db) if domain else None
        default_org_name = (
            domain.split(".", 1)[0].replace("-", " ").title()
            if domain
            else f"{(full_name or norm_email.split('@', 1)[0]).strip()} Workspace"
        )
        random_pw = f"Sso!{secrets.token_urlsafe(24)}"

        if matched_org_id:
            registered = await self.register_user(
                email=norm_email,
                password=random_pw,
                role="recruiter",
                full_name=full_name,
                organization_name=None,
                db=db,
            )
            uid = registered["id"]
            if db is not None and is_db_online():
                try:
                    db_user = (
                        await db.execute(select(User).where(User.id == uuid.UUID(uid)))
                    ).scalar_one_or_none()
                    if db_user is not None:
                        db_user.is_email_verified = True
                        db_user.email_verified_at = datetime.now(timezone.utc)
                    db.add(
                        OrganizationMember(
                            id=uuid.uuid4(),
                            org_id=uuid.UUID(matched_org_id),
                            user_id=uuid.UUID(uid),
                            role="recruiter",
                        )
                    )
                    await db.commit()
                except Exception as exc:
                    logger.warning("SSO org üyelik DB kaydı atlandı: %s", exc)
            if uid in self._users_by_id:
                self._users_by_id[uid]["is_email_verified"] = True
                self._org_members[(matched_org_id, uid)] = {
                    "org_id": matched_org_id,
                    "user_id": uid,
                    "role": "recruiter",
                    "created_at": datetime.now(timezone.utc),
                }
            orgs = await self.list_user_organizations(uid, db=db)
            active_org = next((o for o in orgs if o["id"] == matched_org_id), None) or (
                orgs[0] if orgs else None
            )
            registered["is_email_verified"] = True
            return {
                "user": registered,
                "organization": active_org,
                "organizations": orgs,
                "created": True,
                "matched_existing_org": True,
                "provider": provider,
            }

        registered = await self.register_user(
            email=norm_email,
            password=random_pw,
            role="recruiter",
            full_name=full_name,
            organization_name=default_org_name,
            db=db,
        )
        uid = registered["id"]
        if db is not None and is_db_online():
            try:
                db_user = (
                    await db.execute(select(User).where(User.id == uuid.UUID(uid)))
                ).scalar_one_or_none()
                if db_user is not None:
                    db_user.is_email_verified = True
                    db_user.email_verified_at = datetime.now(timezone.utc)
                    await db.commit()
            except Exception:
                pass
        if uid in self._users_by_id:
            self._users_by_id[uid]["is_email_verified"] = True
        registered["is_email_verified"] = True
        orgs = await self.list_user_organizations(uid, db=db)
        active_org = orgs[0] if orgs else None
        return {
            "user": registered,
            "organization": active_org,
            "organizations": orgs,
            "created": True,
            "matched_existing_org": False,
            "provider": provider,
        }


auth_service = AuthService()


def _raise_http_auth_error(exc: AuthError) -> None:
    headers = (
        {"WWW-Authenticate": "Bearer"} if exc.status_code == status.HTTP_401_UNAUTHORIZED else None
    )
    raise HTTPException(
        status_code=exc.status_code,
        detail=exc.detail,
        headers=headers,
    ) from exc


async def get_current_user_optional(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer_scheme),
) -> Optional[Dict[str, Any]]:
    """Bearer jetonu gönderildiyse doğrular; gönderilmediyse `None` döner."""
    if credentials is None or not credentials.credentials:
        return None
    try:
        return decode_access_token(credentials.credentials)
    except AuthError as exc:
        _raise_http_auth_error(exc)


async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer_scheme),
) -> Dict[str, Any]:
    """Geçerli JWT Bearer jetonunu zorunlu tutar."""
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bu işlem için kimlik doğrulama (Bearer token) gereklidir.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        return decode_access_token(credentials.credentials)
    except AuthError as exc:
        _raise_http_auth_error(exc)


async def ensure_session_org_access(
    session_id: str,
    current_user: Optional[Dict[str, Any]],
) -> Optional[str]:
    """Oturuma erişen kullanıcının `org_id` izolasyonunu doğrular; farklı şirkete 403 döner."""
    user = current_user if isinstance(current_user, dict) else None
    caller_org_id = str(user.get("org_id")).strip() if user and user.get("org_id") else None
    session_org_id = await session_manager.get_session_org_id(session_id)

    if caller_org_id and session_org_id and session_org_id != caller_org_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bu mülakat oturumu başka bir şirketin çalışma alanına aittir.",
        )
    if user and user.get("session_id") and user["session_id"] != session_id:
        raise HTTPException(403, "Bu davet yalnızca kendi görüşmesi için geçerli.")
    if session_org_id and not caller_org_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bu mülakat oturumuna erişmek için ilgili organizasyon üyeliği gereklidir.",
        )
    return caller_org_id or session_org_id


def require_roles(
    *allowed_roles: str,
    enforce_always: bool = False,
) -> Callable[..., Any]:
    """RBAC rol denetimi sağlayan FastAPI dependency fabrikası.

    - `enforce_always=True`: `AUTH_REQUIRED` ayarından bağımsız olarak geçerli JWT ve rol zorunlu kılar.
    - `enforce_always=False`: `AUTH_REQUIRED=false` iken kimliksiz isteklere geriye dönük uyumluluk için
      izin verir; ancak bir Bearer jetonu gönderildiyse doğrular ve `AUTH_REQUIRED=true` iken zorunlu kılar.
    """
    allowed = frozenset(normalize_role(r) for r in allowed_roles)

    async def _dependency(
        credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer_scheme),
    ) -> Optional[Dict[str, Any]]:
        if not enforce_always and not settings.AUTH_REQUIRED:
            if credentials is None or not credentials.credentials:
                return None

        if credentials is None or not credentials.credentials:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Bu uç nokta için kimlik doğrulama (Bearer token) gereklidir.",
                headers={"WWW-Authenticate": "Bearer"},
            )

        try:
            user = decode_access_token(credentials.credentials)
        except AuthError as exc:
            _raise_http_auth_error(exc)

        if user["role"] not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"Bu işlem için yetkiniz yok (mevcut rol: '{user['role']}', "
                    f"gerekli: {', '.join(sorted(allowed))})."
                ),
            )
        return user

    return _dependency


require_recruiter = require_roles("recruiter", enforce_always=True)
require_recruiter_if_auth_enabled = require_roles("recruiter", enforce_always=False)
require_authenticated_if_auth_enabled = require_roles(
    "recruiter", "candidate", enforce_always=False
)
