"""Çok kiracılı (multi-tenant) şirket çalışma alanı (Organization) ve ekip yönetimi REST uç noktaları."""

from __future__ import annotations

from typing import Any, Dict, Literal, Optional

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
)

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
