"""Kimlik doğrulama (JWT), şifre hashleme (bcrypt), RBAC ve tek kullanımlık aday davet servisi."""

from __future__ import annotations

import asyncio
import logging
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

import bcrypt
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import desc, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from db.models import InterviewInvite, InterviewSession, User, utc_now
from db.session import is_db_online
from services.session_manager import session_manager

logger = logging.getLogger(__name__)

VALID_ROLES = frozenset({"recruiter", "candidate"})
MIN_PASSWORD_LENGTH = 6
MAX_PASSWORD_BYTES = 72
BCRYPT_ROUNDS = 12

_bearer_scheme = HTTPBearer(auto_error=False)


class AuthError(Exception):
    """Kimlik doğrulama, yetkilendirme veya davet linki hatası."""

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
) -> Dict[str, Any]:
    return {
        "id": str(user_id),
        "email": email,
        "role": role,
        "full_name": full_name,
        "is_active": is_active,
        "created_at": _ensure_utc(created_at).isoformat() if created_at else None,
    }


def _build_invite_url(token: str) -> str:
    base = (settings.INVITE_BASE_URL or "").strip().rstrip("/")
    path = f"/api/v1/invites/{token}"
    return f"{base}{path}" if base else path


class AuthService:
    """Kullanıcı kaydı, giriş doğrulama ve tek kullanımlık mülakat davet linki yöneticisi.

    PostgreSQL aktif olduğunda `users` ve `interview_invites` tablolarını kullanır;
    çevrimdışı geliştirme ve test ortamında otomatik olarak bellek içi depoya düşer.
    """

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._users_by_email: Dict[str, Dict[str, Any]] = {}
        self._users_by_id: Dict[str, Dict[str, Any]] = {}
        self._invites_by_token: Dict[str, Dict[str, Any]] = {}

    def reset_in_memory_state(self) -> None:
        """Test izolasyonu için bellek içi kullanıcı ve davet depolarını temizler."""
        self._users_by_email.clear()
        self._users_by_id.clear()
        self._invites_by_token.clear()

    async def register_user(
        self,
        *,
        email: str,
        password: str,
        role: str = "candidate",
        full_name: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        norm_email = normalize_email(email)
        norm_role = normalize_role(role)
        pw_hash = hash_password(password)
        clean_name = (full_name or "").strip() or None
        now = utc_now()

        if db is not None and is_db_online():
            try:
                existing = await db.execute(select(User).where(User.email == norm_email))
                if existing.scalar_one_or_none() is not None:
                    raise AuthError(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Bu e-posta adresiyle kayıtlı bir kullanıcı zaten var.",
                        code="email_already_registered",
                    )
                user_row = User(
                    id=uuid.uuid4(),
                    email=norm_email,
                    password_hash=pw_hash,
                    role=norm_role,
                    full_name=clean_name,
                    is_active=True,
                    created_at=now,
                    updated_at=now,
                )
                db.add(user_row)
                await db.commit()
                await db.refresh(user_row)
                return _format_user_public(
                    user_id=str(user_row.id),
                    email=user_row.email,
                    role=user_row.role,
                    full_name=user_row.full_name,
                    is_active=user_row.is_active,
                    created_at=user_row.created_at,
                )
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
            user_id = str(uuid.uuid4())
            record = {
                "id": user_id,
                "email": norm_email,
                "password_hash": pw_hash,
                "role": norm_role,
                "full_name": clean_name,
                "is_active": True,
                "created_at": now,
            }
            self._users_by_email[norm_email] = record
            self._users_by_id[user_id] = record
            return _format_user_public(
                user_id=user_id,
                email=norm_email,
                role=norm_role,
                full_name=clean_name,
                is_active=True,
                created_at=now,
            )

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
        return _format_user_public(
            user_id=user_record["id"],
            email=user_record["email"],
            role=user_record["role"],
            full_name=user_record.get("full_name"),
            is_active=user_record.get("is_active", True),
            created_at=user_record["created_at"],
        )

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
                created_at=rec["created_at"],
            )

    async def create_invite(
        self,
        *,
        session_id: Optional[str] = None,
        candidate_name: Optional[str] = None,
        candidate_email: Optional[str] = None,
        role_title: Optional[str] = None,
        expires_in_hours: Optional[float] = None,
        created_by_user_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        clean_cand_name = (candidate_name or "").strip() or "Davetli Aday"
        clean_role_title = (role_title or "").strip() or "Senior Backend Developer"
        clean_cand_email = normalize_email(candidate_email) if candidate_email else None

        if session_id:
            try:
                session_uuid = uuid.UUID(str(session_id).strip())
            except ValueError as exc:
                raise AuthError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="Geçersiz session_id UUID formatı.",
                    code="invalid_session_id",
                ) from exc
        else:
            session_uuid = uuid.uuid4()

        session_id_str = str(session_uuid)
        ctx = await session_manager.get_or_create_session(
            session_id=session_id_str,
            candidate_name=clean_cand_name,
            role_title=clean_role_title,
        )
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

        creator_uuid: Optional[uuid.UUID] = None
        if created_by_user_id:
            try:
                creator_uuid = uuid.UUID(str(created_by_user_id))
            except ValueError:
                creator_uuid = None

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
                            candidate_name=effective_candidate_name,
                            role_title=effective_role_title,
                            current_stage=str(ctx.state.get("current_stage") or "introduction"),
                            state_snapshot={"turn_count": 0},
                        )
                    )
                    await db.flush()

                invite_row = InterviewInvite(
                    id=uuid.uuid4(),
                    token=token,
                    session_id=session_uuid,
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
                    "created_by_user_id": str(creator_uuid) if creator_uuid else None,
                    "candidate_email": clean_cand_email,
                    "candidate_name": effective_candidate_name,
                    "role_title": effective_role_title,
                    "expires_at": expires_at,
                    "used_at": None,
                    "created_at": now,
                }

        return {
            "token": token,
            "invite_url": _build_invite_url(token),
            "session_id": session_id_str,
            "candidate_name": effective_candidate_name,
            "candidate_email": clean_cand_email,
            "role_title": effective_role_title,
            "expires_at": expires_at.isoformat(),
            "used_at": None,
            "is_used": False,
            "is_expired": False,
            "created_at": now.isoformat(),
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
        )

        access_token, expires_in = create_access_token(
            user_id=f"invite:{clean_token[:12]}",
            email=invite_data.get("candidate_email") or "",
            role="candidate",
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
        limit: int = 50,
        db: Optional[AsyncSession] = None,
    ) -> List[Dict[str, Any]]:
        now = utc_now()
        results: List[Dict[str, Any]] = []

        if db is not None and is_db_online():
            try:
                stmt = (
                    select(InterviewInvite).order_by(desc(InterviewInvite.created_at)).limit(limit)
                )
                if session_id:
                    stmt = stmt.where(InterviewInvite.session_id == uuid.UUID(str(session_id)))
                res = await db.execute(stmt)
                for row in res.scalars().all():
                    exp_utc = _ensure_utc(row.expires_at)
                    used_utc = _ensure_utc(row.used_at)
                    results.append(
                        {
                            "token": row.token,
                            "invite_url": _build_invite_url(row.token),
                            "session_id": str(row.session_id),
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
        records.sort(key=lambda r: r["created_at"], reverse=True)
        for rec in records[:limit]:
            exp_utc = _ensure_utc(rec["expires_at"])
            used_utc = _ensure_utc(rec.get("used_at"))
            results.append(
                {
                    "token": rec["token"],
                    "invite_url": _build_invite_url(rec["token"]),
                    "session_id": rec["session_id"],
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
