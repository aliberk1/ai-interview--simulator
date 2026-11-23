"""Kimlik doğrulama (register/login/me) ve tek kullanımlık aday davet linki REST uç noktaları."""

from __future__ import annotations

from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db_session
from services.auth_service import (
    AuthError,
    auth_service,
    create_access_token,
    get_current_user,
    require_recruiter,
)

router = APIRouter(prefix="/api/v1", tags=["auth-and-invites"])


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=255)
    password: str = Field(..., min_length=6, max_length=72)
    role: Literal["recruiter", "candidate"] = Field(
        default="candidate",
        description="Kullanıcı rolü: 'recruiter' (İK/Yönetici) veya 'candidate' (Aday).",
    )
    full_name: Optional[str] = Field(default=None, max_length=255)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=255)
    password: str = Field(..., min_length=1, max_length=72)


class UserPublicResponse(BaseModel):
    id: str
    email: str
    role: str
    full_name: Optional[str] = None
    is_active: bool = True
    created_at: Optional[str] = None


class AuthTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserPublicResponse


class CreateInviteRequest(BaseModel):
    session_id: Optional[str] = Field(
        default=None,
        description="Var olan mülakat oturumu UUID'si. Boş bırakılırsa otomatik yeni oturum oluşturulur.",
    )
    candidate_name: Optional[str] = Field(default=None, max_length=255)
    candidate_email: Optional[str] = Field(default=None, max_length=255)
    role_title: Optional[str] = Field(default=None, max_length=255)
    expires_in_hours: Optional[float] = Field(
        default=None,
        gt=0,
        le=720,
        description="Davet linkinin geçerlilik süresi (saat). Varsayılan: INVITE_DEFAULT_TTL_HOURS.",
    )


def _to_http_exception(exc: AuthError) -> HTTPException:
    headers = (
        {"WWW-Authenticate": "Bearer"} if exc.status_code == status.HTTP_401_UNAUTHORIZED else None
    )
    return HTTPException(
        status_code=exc.status_code,
        detail=exc.detail,
        headers=headers,
    )


@router.post(
    "/auth/register",
    response_model=AuthTokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Yeni kullanıcı (`recruiter` veya `candidate`) kaydeder ve JWT döndürür",
)
async def register_user(
    payload: RegisterRequest,
    db: AsyncSession = Depends(get_db_session),
) -> AuthTokenResponse:
    try:
        user = await auth_service.register_user(
            email=payload.email,
            password=payload.password,
            role=payload.role,
            full_name=payload.full_name,
            db=db,
        )
    except AuthError as exc:
        raise _to_http_exception(exc) from exc

    access_token, expires_in = create_access_token(
        user_id=user["id"],
        email=user["email"],
        role=user["role"],
    )
    return AuthTokenResponse(
        access_token=access_token,
        expires_in=expires_in,
        user=UserPublicResponse(**user),
    )


@router.post(
    "/auth/login",
    response_model=AuthTokenResponse,
    summary="E-posta ve şifre ile giriş yaparak JWT erişim jetonu döndürür",
)
async def login_user(
    payload: LoginRequest,
    db: AsyncSession = Depends(get_db_session),
) -> AuthTokenResponse:
    try:
        user = await auth_service.authenticate_user(
            email=payload.email,
            password=payload.password,
            db=db,
        )
    except AuthError as exc:
        raise _to_http_exception(exc) from exc

    access_token, expires_in = create_access_token(
        user_id=user["id"],
        email=user["email"],
        role=user["role"],
    )
    return AuthTokenResponse(
        access_token=access_token,
        expires_in=expires_in,
        user=UserPublicResponse(**user),
    )


@router.get(
    "/auth/me",
    summary="Aktif JWT sahibinin profil ve rol bilgisini döndürür",
)
async def get_authenticated_me(
    current_user: Dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    stored = await auth_service.get_user_by_id(current_user["id"], db=db)
    return {
        "id": current_user["id"],
        "email": (stored or {}).get("email") or current_user.get("email") or "",
        "role": current_user["role"],
        "full_name": (stored or {}).get("full_name"),
        "session_id": current_user.get("session_id"),
    }


@router.post(
    "/invites",
    status_code=status.HTTP_201_CREATED,
    summary="İK (recruiter) için süreli ve tek kullanımlık aday davet linki üretir",
)
async def create_candidate_invite(
    payload: CreateInviteRequest,
    current_user: Dict[str, Any] = Depends(require_recruiter),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        return await auth_service.create_invite(
            session_id=payload.session_id,
            candidate_name=payload.candidate_name,
            candidate_email=payload.candidate_email,
            role_title=payload.role_title,
            expires_in_hours=payload.expires_in_hours,
            created_by_user_id=current_user["id"],
            db=db,
        )
    except AuthError as exc:
        raise _to_http_exception(exc) from exc


@router.get(
    "/invites",
    summary="Üretilmiş aday davet linklerini listeler (yalnızca recruiter)",
)
async def list_candidate_invites(
    session_id: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    _current_user: Dict[str, Any] = Depends(require_recruiter),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    invites = await auth_service.list_invites(session_id=session_id, limit=limit, db=db)
    return {
        "total": len(invites),
        "invites": invites,
    }


@router.get(
    "/invites/{token}",
    summary="Tek kullanımlık aday davet linkini doğrular, tüketir ve aday oturum jetonu döndürür",
)
async def resolve_candidate_invite(
    token: str,
    consume: bool = Query(
        default=True,
        description="True ise link tek kullanımlık olarak tüketilir (`used_at` işlenir).",
    ),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        return await auth_service.redeem_invite(token=token, consume=consume, db=db)
    except AuthError as exc:
        raise _to_http_exception(exc) from exc
