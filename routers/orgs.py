"""Çok kiracılı (multi-tenant) şirket çalışma alanı (Organization) ve ekip yönetimi REST uç noktaları."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db_session
from services.auth_service import (
    AuthError,
    auth_service,
    create_access_token,
    get_current_user,
    get_current_user_optional,
    require_recruiter_if_auth_enabled,
)
from services.branding_service import branding_service
from services.job_service import job_service
from services.quota_service import get_usage_summary
from services.session_manager import session_manager
from services.webhook_service import SUPPORTED_WEBHOOK_EVENTS, webhook_service

router = APIRouter(prefix="/api/v1/orgs", tags=["organizations-and-team"])


class CreateOrganizationRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=255)
    slug: Optional[str] = Field(default=None, max_length=128)
    plan: Literal["starter", "pro", "enterprise"] = Field(default="starter")


class SwitchOrganizationRequest(BaseModel):
    org_id: str = Field(..., min_length=8, max_length=64)


class InviteOrgMemberRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=255)
    role: Literal["admin", "recruiter", "hiring_manager", "viewer"] = Field(default="recruiter")
    expires_in_hours: Optional[float] = Field(default=None, gt=0, le=720)


class AcceptOrgInviteRequest(BaseModel):
    token: str = Field(..., min_length=8, max_length=255)
    password: Optional[str] = Field(default=None, min_length=6, max_length=72)
    full_name: Optional[str] = Field(default=None, max_length=255)


class UpdateMemberRoleRequest(BaseModel):
    role: Literal["admin", "recruiter", "hiring_manager", "viewer"]


class UpdateOrgPlanRequest(BaseModel):
    plan: Literal["starter", "pro", "enterprise"]


class CreateWebhookEndpointRequest(BaseModel):
    name: Optional[str] = Field(default="ATS Webhook", max_length=120)
    url: str = Field(..., min_length=8, max_length=512)
    events: List[Literal["interview.completed", "report.ready", "candidate.shortlisted"]] = Field(
        default_factory=lambda: list(SUPPORTED_WEBHOOK_EVENTS)
    )
    secret: Optional[str] = Field(default=None, max_length=128)


class UpdateBrandingRequest(BaseModel):
    logo_url: Optional[str] = Field(default=None, max_length=512)
    brand_color: Optional[str] = Field(default=None, max_length=16)
    welcome_message: Optional[str] = Field(default=None, max_length=500)
    company_name: Optional[str] = Field(default=None, max_length=120)


def _to_http_exception(exc: AuthError) -> HTTPException:
    headers = (
        {"WWW-Authenticate": "Bearer"} if exc.status_code == status.HTTP_401_UNAUTHORIZED else None
    )
    return HTTPException(status_code=exc.status_code, detail=exc.detail, headers=headers)


async def _resolve_active_org_id(
    current_user: Dict[str, Any],
    db: AsyncSession,
) -> str:
    org_id = current_user.get("org_id")
    if org_id:
        membership = await auth_service.get_user_org_membership(org_id, current_user["id"], db=db)
        if membership is not None:
            return org_id
    orgs = await auth_service.list_user_organizations(current_user["id"], db=db)
    if not orgs:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Bağlı olduğunuz bir şirket çalışma alanı bulunamadı.",
        )
    return orgs[0]["id"]


@router.get(
    "/me",
    summary="Kullanıcının üye olduğu tüm organizasyonları ve aktif çalışma alanını döndürür",
)
async def get_my_organizations(
    current_user: Dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    orgs = await auth_service.list_user_organizations(current_user["id"], db=db)
    active_org_id = current_user.get("org_id")
    active = next((o for o in orgs if o["id"] == active_org_id), None) or (
        orgs[0] if orgs else None
    )
    return {
        "active_organization": active,
        "organizations": orgs,
        "total": len(orgs),
    }


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Yeni bir şirket çalışma alanı (Organization) oluşturur ve yeni kapsamlı JWT döndürür",
)
async def create_organization(
    payload: CreateOrganizationRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        org = await auth_service.create_organization(
            name=payload.name,
            slug=payload.slug,
            plan=payload.plan,
            owner_user_id=current_user["id"],
            db=db,
        )
    except AuthError as exc:
        raise _to_http_exception(exc) from exc

    access_token, expires_in = create_access_token(
        user_id=current_user["id"],
        email=current_user.get("email") or "",
        role="recruiter",
        org_id=org["id"],
        org_role="admin",
    )
    return {
        "organization": org,
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": expires_in,
    }


@router.post(
    "/switch",
    summary="Kullanıcının üye olduğu başka bir çalışma alanına geçerek yeni JWT döndürür",
)
async def switch_organization(
    payload: SwitchOrganizationRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    membership = await auth_service.get_user_org_membership(
        payload.org_id, current_user["id"], db=db
    )
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bu organizasyona üyeliğiniz bulunmamaktadır.",
        )
    org = await auth_service.get_organization(payload.org_id, db=db)
    if org is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organizasyon bulunamadı.",
        )
    org["role"] = membership["role"]
    access_token, expires_in = create_access_token(
        user_id=current_user["id"],
        email=current_user.get("email") or "",
        role=current_user["role"],
        org_id=org["id"],
        org_role=membership["role"],
    )
    return {
        "organization": org,
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": expires_in,
    }


@router.get(
    "/members",
    summary="Aktif çalışma alanının ekip üyelerini ve bekleyen davetlerini listeler",
)
async def list_organization_members(
    current_user: Dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    org_id = await _resolve_active_org_id(current_user, db=db)
    try:
        return await auth_service.list_org_members(org_id=org_id, db=db)
    except AuthError as exc:
        raise _to_http_exception(exc) from exc


@router.post(
    "/members/invite",
    status_code=status.HTTP_201_CREATED,
    summary="Aktif şirket çalışma alanına yeni ekip üyesi davet eder (`admin` veya `recruiter`)",
)
async def invite_organization_member(
    payload: InviteOrgMemberRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    org_id = await _resolve_active_org_id(current_user, db=db)
    try:
        return await auth_service.invite_org_member(
            org_id=org_id,
            inviter_user_id=current_user["id"],
            inviter_org_role=current_user.get("org_role"),
            email=payload.email,
            role=payload.role,
            expires_in_hours=payload.expires_in_hours,
            db=db,
        )
    except AuthError as exc:
        raise _to_http_exception(exc) from exc


@router.post(
    "/invites/accept",
    summary="Ekip davet jetonunu kabul eder (mevcut oturumla veya yeni şifre belirleyerek)",
)
async def accept_organization_invite(
    payload: AcceptOrgInviteRequest,
    current_user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        return await auth_service.accept_org_invite(
            token=payload.token,
            current_user=current_user,
            password=payload.password,
            full_name=payload.full_name,
            db=db,
        )
    except AuthError as exc:
        raise _to_http_exception(exc) from exc


@router.patch(
    "/members/{user_id}",
    summary="Ekip üyesinin organizasyon rolünü günceller (yalnızca `admin`)",
)
async def update_organization_member_role(
    user_id: str,
    payload: UpdateMemberRoleRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    org_id = await _resolve_active_org_id(current_user, db=db)
    try:
        return await auth_service.update_org_member_role(
            org_id=org_id,
            actor_user_id=current_user["id"],
            target_user_id=user_id,
            new_role=payload.role,
            db=db,
        )
    except AuthError as exc:
        raise _to_http_exception(exc) from exc


@router.delete(
    "/members/{user_id}",
    summary="Ekip üyesini organizasyondan çıkarır (yalnızca `admin`)",
)
async def remove_organization_member(
    user_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    org_id = await _resolve_active_org_id(current_user, db=db)
    try:
        return await auth_service.remove_org_member(
            org_id=org_id,
            actor_user_id=current_user["id"],
            target_user_id=user_id,
            db=db,
        )
    except AuthError as exc:
        raise _to_http_exception(exc) from exc


def _resolve_optional_org(current_user: Optional[Dict[str, Any]]) -> tuple[str, str]:
    if isinstance(current_user, dict) and current_user.get("org_id"):
        return str(current_user["org_id"]), str(current_user.get("plan") or "starter")
    return "default-workspace", "starter"


@router.get(
    "/usage",
    summary="Şirket paket/kullanım özeti, aylık mülakat ve avatar kredi kalanları (P-12)",
)
async def get_organization_usage(
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    org_id, fallback_plan = _resolve_optional_org(current_user)
    if isinstance(current_user, dict) and current_user.get("id"):
        orgs = await auth_service.list_user_organizations(current_user["id"], db=db)
        matched = next((o for o in orgs if o["id"] == org_id), None)
        if matched and matched.get("plan"):
            fallback_plan = str(matched["plan"])
    session_org = org_id if org_id != "default-workspace" else None
    detailed = await session_manager.get_all_session_records(limit=200, org_id=session_org)
    enriched = []
    for rec in detailed.values():
        usage = get_usage_summary(
            dict(rec.get("candidate_profile") or {}),
            turn_count=int(rec.get("turn_count") or 0),
        )
        enriched.append({**rec, "liveavatar_minutes": usage["liveavatar_minutes"]})
    jobs_res = await job_service.list_jobs(org_id=session_org, db=db)
    active_jobs = sum(1 for j in jobs_res if j.get("status", "active") == "active")
    return webhook_service.compute_org_usage(
        org_id=org_id,
        plan=fallback_plan,
        sessions=enriched,
        active_jobs_count=active_jobs,
    )


@router.patch(
    "/plan",
    summary="Şirket aboneliğini Starter / Pro / Enterprise olarak günceller (P-12)",
)
async def update_organization_plan(
    payload: UpdateOrgPlanRequest,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
) -> Dict[str, Any]:
    if isinstance(current_user, dict) and current_user.get("org_role") not in (None, "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Plan değişikliği yalnızca şirket yöneticileri (admin) tarafından yapılabilir.",
        )
    org_id, _ = _resolve_optional_org(current_user)
    plan_info = webhook_service.set_org_plan(org_id, payload.plan)
    return {"org_id": org_id, "plan": plan_info}


@router.get(
    "/webhooks",
    summary="Aktif şirketin dış ATS Webhook uç noktalarını ve son teslimat kayıtlarını listeler (P-12)",
)
async def list_organization_webhooks(
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
) -> Dict[str, Any]:
    org_id, _ = _resolve_optional_org(current_user)
    return {
        "org_id": org_id,
        "supported_events": list(SUPPORTED_WEBHOOK_EVENTS),
        "webhooks": webhook_service.list_endpoints(org_id),
        "deliveries": webhook_service.list_deliveries(org_id, limit=30),
    }


@router.post(
    "/webhooks",
    status_code=status.HTTP_201_CREATED,
    summary="Yeni bir HMAC-SHA256 imzalı dış ATS Webhook uç noktası ekler (P-12)",
)
async def create_organization_webhook(
    payload: CreateWebhookEndpointRequest,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
) -> Dict[str, Any]:
    if isinstance(current_user, dict) and current_user.get("org_role") == "viewer":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Salt okunur rol webhook ekleyemez.",
        )
    org_id, _ = _resolve_optional_org(current_user)
    try:
        ep = webhook_service.add_endpoint(
            org_id=org_id,
            url=payload.url,
            events=list(payload.events),
            secret=payload.secret,
            name=payload.name,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ep


@router.delete(
    "/webhooks/{webhook_id}",
    summary="Kayıtlı bir ATS Webhook uç noktasını siler (P-12)",
)
async def delete_organization_webhook(
    webhook_id: str,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
) -> Dict[str, Any]:
    org_id, _ = _resolve_optional_org(current_user)
    if not webhook_service.delete_endpoint(org_id, webhook_id):
        raise HTTPException(status_code=404, detail="Webhook kaydı bulunamadı.")
    return {"deleted": True, "webhook_id": webhook_id}


@router.post(
    "/webhooks/{webhook_id}/test",
    summary="Seçili ATS Webhook uç noktasına imzalı test olayı gönderir (P-12)",
)
async def test_organization_webhook(
    webhook_id: str,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
) -> Dict[str, Any]:
    org_id, _ = _resolve_optional_org(current_user)
    try:
        return await webhook_service.send_test_event(org_id=org_id, endpoint_id=webhook_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get(
    "/webhooks/deliveries",
    summary="Şirketin son ATS Webhook teslimat günlüklerini döndürür (P-12)",
)
async def list_webhook_deliveries(
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
) -> Dict[str, Any]:
    org_id, _ = _resolve_optional_org(current_user)
    return {"org_id": org_id, "deliveries": webhook_service.list_deliveries(org_id, limit=50)}


@router.get(
    "/branding",
    summary="Aktif şirketin White-Label logo, marka rengi ve karşılama mesajı ayarlarını döndürür (P-03)",
)
async def get_organization_branding(
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    org_id, _ = _resolve_optional_org(current_user)
    return await branding_service.get_branding(org_id, db=db)


@router.put(
    "/branding",
    summary="Aktif şirketin White-Label logo, marka rengi ve karşılama mesajını günceller (P-03)",
)
async def update_organization_branding(
    payload: UpdateBrandingRequest,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    if isinstance(current_user, dict) and current_user.get("org_role") == "viewer":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Salt okunur rol marka ayarlarını değiştiremez.",
        )
    org_id, _ = _resolve_optional_org(current_user)
    try:
        return await branding_service.update_branding(
            org_id,
            logo_url=payload.logo_url,
            brand_color=payload.brand_color,
            welcome_message=payload.welcome_message,
            company_name=payload.company_name,
            db=db,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get(
    "/public/{org_slug}/branding",
    summary="Aday ekranları için şirket slug'ına göre herkese açık marka bilgilerini döndürür (P-03)",
)
async def get_public_organization_branding(
    org_slug: str,
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    org = await branding_service.resolve_org_by_slug(org_slug, db=db)
    if org is None:
        raise HTTPException(status_code=404, detail="Şirket markalama kaydı bulunamadı.")
    return await branding_service.get_branding(
        org["id"], org_slug=org["slug"], company_name=org["name"], db=db
    )
