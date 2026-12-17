"""Kimlik doğrulama (register/login/me/verify-email/password-reset) ve tek kullanımlık aday davet linki REST uç noktaları."""

from __future__ import annotations

from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from db.session import get_db_session
from services import sso_service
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
    organization_name: Optional[str] = Field(
        default=None,
        max_length=255,
        description="İK/kurumsal hesap kaydında oluşturulacak şirket çalışma alanı adı.",
    )
    org_slug: Optional[str] = Field(default=None, max_length=128)
    plan: Literal["starter", "pro", "enterprise"] = Field(default="starter")
    team_invite_token: Optional[str] = Field(
        default=None,
        max_length=128,
        description="Mevcut bir şirkete ekip üyesi olarak katılmak için davet jetonu.",
    )


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=255)
    password: str = Field(..., min_length=1, max_length=72)


class VerifyEmailRequest(BaseModel):
    token: str = Field(..., min_length=8, max_length=255)


class ForgotPasswordRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=255)


class ResetPasswordRequest(BaseModel):
    token: str = Field(..., min_length=8, max_length=255)
    new_password: str = Field(..., min_length=6, max_length=72)


class UserPublicResponse(BaseModel):
    id: str
    email: str
    role: str
    full_name: Optional[str] = None
    is_active: bool = True
    is_email_verified: bool = False
    email_verified_at: Optional[str] = None
    org_id: Optional[str] = None
    org_role: Optional[str] = None
    created_at: Optional[str] = None


class OrganizationSummaryResponse(BaseModel):
    id: str
    name: str
    slug: str
    plan: str
    role: Optional[str] = None
    created_at: Optional[str] = None


class AuthTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserPublicResponse
    organization: Optional[OrganizationSummaryResponse] = None
    verification_token: Optional[str] = None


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
    summary="Yeni kullanıcı (`recruiter` veya `candidate`) ve opsiyonel şirket çalışma alanı kaydeder, JWT döndürür",
)
async def register_user(
    payload: RegisterRequest,
    db: AsyncSession = Depends(get_db_session),
) -> AuthTokenResponse:
    try:
        registered = await auth_service.register_user(
            email=payload.email,
            password=payload.password,
            role=payload.role,
            full_name=payload.full_name,
            organization_name=payload.organization_name,
            org_slug=payload.org_slug,
            plan=payload.plan,
            team_invite_token=payload.team_invite_token,
            db=db,
        )
    except AuthError as exc:
        raise _to_http_exception(exc) from exc

    org_data = registered.get("organization")
    verification_token = (
        registered.get("email_verification_token") if settings.APP_ENV != "production" else None
    )
    user_clean = {
        k: v
        for k, v in registered.items()
        if k not in {"organization", "email_verification_token"}
    }

    access_token, expires_in = create_access_token(
        user_id=user_clean["id"],
        email=user_clean["email"],
        role=user_clean["role"],
        org_id=user_clean.get("org_id"),
        org_role=user_clean.get("org_role"),
    )
    return AuthTokenResponse(
        access_token=access_token,
        expires_in=expires_in,
        user=UserPublicResponse(**user_clean),
        organization=OrganizationSummaryResponse(**org_data) if org_data else None,
        verification_token=verification_token,
    )


@router.post(
    "/auth/login",
    response_model=AuthTokenResponse,
    summary="E-posta ve şifre ile giriş yaparak organizasyon kapsamlı JWT erişim jetonu döndürür",
)
async def login_user(
    payload: LoginRequest,
    db: AsyncSession = Depends(get_db_session),
) -> AuthTokenResponse:
    try:
        authenticated = await auth_service.authenticate_user(
            email=payload.email,
            password=payload.password,
            db=db,
        )
    except AuthError as exc:
        raise _to_http_exception(exc) from exc

    org_data = authenticated.get("organization")
    user_clean = {k: v for k, v in authenticated.items() if k != "organization"}

    access_token, expires_in = create_access_token(
        user_id=user_clean["id"],
        email=user_clean["email"],
        role=user_clean["role"],
        org_id=user_clean.get("org_id"),
        org_role=user_clean.get("org_role"),
    )
    return AuthTokenResponse(
        access_token=access_token,
        expires_in=expires_in,
        user=UserPublicResponse(**user_clean),
        organization=OrganizationSummaryResponse(**org_data) if org_data else None,
    )


@router.get(
    "/auth/me",
    summary="Aktif JWT sahibinin profil, rol ve organizasyon bilgilerini döndürür",
)
async def get_authenticated_me(
    current_user: Dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    stored = await auth_service.get_user_by_id(current_user["id"], db=db)
    orgs = await auth_service.list_user_organizations(current_user["id"], db=db)
    active_org_id = current_user.get("org_id")
    active_org = next((o for o in orgs if o["id"] == active_org_id), None) or (
        orgs[0] if orgs else None
    )
    return {
        "id": current_user["id"],
        "email": (stored or {}).get("email") or current_user.get("email") or "",
        "role": current_user["role"],
        "full_name": (stored or {}).get("full_name"),
        "is_email_verified": bool((stored or {}).get("is_email_verified", False)),
        "email_verified_at": (stored or {}).get("email_verified_at"),
        "org_id": active_org["id"] if active_org else active_org_id,
        "org_role": active_org["role"] if active_org else current_user.get("org_role"),
        "organization": active_org,
        "organizations": orgs,
        "session_id": current_user.get("session_id"),
    }


@router.post(
    "/auth/verify-email",
    summary="E-posta doğrulama jetonunu doğrular ve kullanıcı hesabını onaylar",
)
async def verify_user_email(
    payload: VerifyEmailRequest,
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        user = await auth_service.verify_email(token=payload.token, db=db)
    except AuthError as exc:
        raise _to_http_exception(exc) from exc
    return {
        "verified": True,
        "email": user["email"],
        "user": user,
    }


@router.post(
    "/auth/resend-verification",
    summary="Oturum açmış doğrulanmamış kullanıcı için yeni e-posta doğrulama jetonu üretir",
)
async def resend_verification_email(
    current_user: Dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        res = await auth_service.resend_email_verification(user_id=current_user["id"], db=db)
    except AuthError as exc:
        raise _to_http_exception(exc) from exc
    out: Dict[str, Any] = {
        "already_verified": res["already_verified"],
        "email": res["email"],
        "message": (
            "E-posta adresiniz zaten doğrulanmış."
            if res["already_verified"]
            else "Yeni doğrulama bağlantısı hazırlandı."
        ),
    }
    if settings.APP_ENV != "production" and res.get("verification_token"):
        out["verification_token"] = res["verification_token"]
    return out


@router.post(
    "/auth/forgot-password",
    summary="E-posta adresi için tek kullanımlık ve süreli şifre sıfırlama jetonu üretir",
)
async def forgot_password(
    payload: ForgotPasswordRequest,
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        reset_info = await auth_service.request_password_reset(email=payload.email, db=db)
    except AuthError as exc:
        raise _to_http_exception(exc) from exc

    response: Dict[str, Any] = {
        "sent": True,
        "message": "Eğer bu e-posta adresi sistemde kayıtlıysa şifre sıfırlama talimatları oluşturuldu.",
    }
    if settings.APP_ENV != "production" and reset_info is not None:
        response["reset_token"] = reset_info["token"]
        response["expires_at"] = reset_info["expires_at"]
    return response


@router.post(
    "/auth/reset-password",
    summary="Tek kullanımlık şifre sıfırlama jetonu ile kullanıcı şifresini günceller",
)
async def reset_password(
    payload: ResetPasswordRequest,
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        result = await auth_service.reset_password(
            token=payload.token,
            new_password=payload.new_password,
            db=db,
        )
    except AuthError as exc:
        raise _to_http_exception(exc) from exc
    return {
        "reset": result["reset"],
        "message": "Şifreniz başarıyla güncellendi. Yeni şifrenizle giriş yapabilirsiniz.",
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
            org_id=current_user.get("org_id"),
            db=db,
        )
    except AuthError as exc:
        raise _to_http_exception(exc) from exc


@router.get(
    "/invites",
    summary="Üretilmiş aday davet linklerini listeler (yalnızca recruiter, org_id izole)",
)
async def list_candidate_invites(
    session_id: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    current_user: Dict[str, Any] = Depends(require_recruiter),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    invites = await auth_service.list_invites(
        session_id=session_id,
        org_id=current_user.get("org_id"),
        limit=limit,
        db=db,
    )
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


@router.get(
    "/auth/oauth/{provider}",
    summary="Google Workspace veya Microsoft 365 OAuth2/OIDC SSO akışını başlatır (P-02)",
)
async def start_oauth_sso(
    provider: Literal["google", "microsoft"],
    request: Request,
    redirect: bool = Query(default=False),
) -> Any:
    base_url = str(request.base_url).rstrip("/")
    try:
        payload = sso_service.build_authorize_payload(provider, fallback_base_url=base_url)
    except sso_service.SSOError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    if redirect:
        return RedirectResponse(url=payload["authorization_url"], status_code=302)
    return payload


@router.get(
    "/auth/oauth/{provider}/callback",
    summary="Google / Microsoft OAuth2 callback kodunu doğrular, kullanıcıyı şirkete bağlar ve JWT döndürür (P-02)",
)
async def oauth_sso_callback(
    provider: Literal["google", "microsoft"],
    request: Request,
    code: str = Query(..., min_length=2),
    state: str = Query(..., min_length=8),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        sso_service.verify_state_token(state=state, expected_provider=provider)
        redirect_uri = sso_service.resolve_redirect_uri(
            provider, fallback_base_url=str(request.base_url).rstrip("/")
        )
        profile = await sso_service.exchange_code_for_profile(
            provider=provider,
            code=code,
            redirect_uri=redirect_uri,
        )
        provisioned = await auth_service.login_or_provision_sso_user(
            email=profile["email"],
            full_name=profile["full_name"],
            provider=provider,
            db=db,
        )
    except sso_service.SSOError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except AuthError as exc:
        raise _to_http_exception(exc) from exc

    user = provisioned["user"]
    active_org = provisioned["organization"]
    access_token, expires_in = create_access_token(
        user_id=user["id"],
        email=user["email"],
        role=user["role"],
        org_id=active_org["id"] if active_org else None,
        org_role=active_org.get("role") if active_org else None,
    )
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": expires_in,
        "provider": provider,
        "user": user,
        "organization": active_org,
        "organizations": provisioned["organizations"],
        "created": provisioned["created"],
        "matched_existing_org": provisioned["matched_existing_org"],
    }
