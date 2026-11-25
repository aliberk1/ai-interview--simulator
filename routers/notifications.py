"""İK & Yönetici Anlık Bildirimleri (E-posta Skor Özeti + Slack Block Kit + Microsoft Teams Adaptive Card)
ayarları, kural motoru ve teslimat günlüğü REST uç noktaları (P-07)."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db_session
from services.auth_service import require_recruiter_if_auth_enabled
from services.notification_service import NotificationError, notification_service

router = APIRouter(prefix="/api/v1/notifications", tags=["notifications"])


class NotificationRulePayload(BaseModel):
    id: Optional[str] = Field(default=None, max_length=64)
    name: str = Field(..., min_length=2, max_length=255)
    event_type: Literal["interview_completed", "technical_issue", "all"] = Field(
        default="interview_completed"
    )
    min_score: Optional[int] = Field(default=None, ge=0, le=100)
    max_score: Optional[int] = Field(default=None, ge=0, le=100)
    recommendations: List[str] = Field(default_factory=list)
    channels: List[Literal["email", "slack", "teams"]] = Field(
        default_factory=lambda: ["email"]
    )
    slack_channel: Optional[str] = Field(default=None, max_length=128)
    slack_webhook_url: Optional[str] = Field(default=None, max_length=512)
    teams_webhook_url: Optional[str] = Field(default=None, max_length=512)
    email_recipients: List[str] = Field(default_factory=list)
    enabled: bool = Field(default=True)


class UpdateNotificationSettingsRequest(BaseModel):
    enabled: Optional[bool] = None
    notify_on_interview_complete: Optional[bool] = None
    notify_on_technical_issue: Optional[bool] = None
    min_score_threshold: Optional[int] = Field(default=None, ge=0, le=100)
    email_recipients: Optional[List[str]] = None
    slack_webhook_url: Optional[str] = Field(default=None, max_length=512)
    slack_channel: Optional[str] = Field(default=None, max_length=128)
    teams_webhook_url: Optional[str] = Field(default=None, max_length=512)
    clear_slack_webhook: bool = False
    clear_teams_webhook: bool = False
    rules: Optional[List[NotificationRulePayload]] = None


class TestNotificationRequest(BaseModel):
    channel: Literal["email", "slack", "teams"] = Field(default="slack")
    event_type: Literal["interview_completed", "technical_issue"] = Field(
        default="interview_completed"
    )
    target_email: Optional[str] = Field(default=None, max_length=255)
    slack_webhook_url: Optional[str] = Field(default=None, max_length=512)
    slack_channel: Optional[str] = Field(default=None, max_length=128)
    teams_webhook_url: Optional[str] = Field(default=None, max_length=512)
    sample_score: int = Field(default=88, ge=0, le=100)


def _to_http_exc(exc: NotificationError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


def _extract_org_id(current_user: Optional[Dict[str, Any]]) -> Optional[str]:
    if isinstance(current_user, dict) and current_user.get("org_id"):
        return str(current_user["org_id"]).strip()
    return None


def _ensure_write_org_role(current_user: Optional[Dict[str, Any]]) -> None:
    if isinstance(current_user, dict) and current_user.get("org_role") == "viewer":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Salt okunur ('viewer') rolü bildirim ayarlarını veya kurallarını değiştiremez.",
        )


@router.get(
    "/settings",
    summary="Aktif şirketin bildirim kanalları (E-posta/Slack/Teams) ve kural motoru ayarlarını döndürür",
)
async def get_notification_settings(
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    return await notification_service.get_settings(
        org_id=_extract_org_id(current_user),
        db=db,
    )


@router.put(
    "/settings",
    summary="Aktif şirketin bildirim ayarlarını, Slack/Teams webhook adreslerini ve kurallarını günceller",
)
async def update_notification_settings(
    payload: UpdateNotificationSettingsRequest,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    _ensure_write_org_role(current_user)
    try:
        return await notification_service.update_settings(
            org_id=_extract_org_id(current_user),
            enabled=payload.enabled,
            notify_on_interview_complete=payload.notify_on_interview_complete,
            notify_on_technical_issue=payload.notify_on_technical_issue,
            min_score_threshold=payload.min_score_threshold,
            email_recipients=payload.email_recipients,
            slack_webhook_url=payload.slack_webhook_url,
            slack_channel=payload.slack_channel,
            teams_webhook_url=payload.teams_webhook_url,
            clear_slack_webhook=payload.clear_slack_webhook,
            clear_teams_webhook=payload.clear_teams_webhook,
            rules=[r.model_dump() for r in payload.rules] if payload.rules is not None else None,
            db=db,
        )
    except NotificationError as exc:
        raise _to_http_exc(exc) from exc


@router.post(
    "/rules",
    status_code=status.HTTP_201_CREATED,
    summary="Aktif şirket için yeni bir bildirim kuralı ekler (örn. Skor >= 80 ise #hiring-alerts)",
)
async def create_notification_rule(
    payload: NotificationRulePayload,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    _ensure_write_org_role(current_user)
    try:
        return await notification_service.add_rule(
            payload.model_dump(),
            org_id=_extract_org_id(current_user),
            db=db,
        )
    except NotificationError as exc:
        raise _to_http_exc(exc) from exc


@router.delete(
    "/rules/{rule_id}",
    summary="Aktif şirkete ait bir bildirim kuralını siler",
)
async def delete_notification_rule(
    rule_id: str,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    _ensure_write_org_role(current_user)
    try:
        return await notification_service.delete_rule(
            rule_id,
            org_id=_extract_org_id(current_user),
            db=db,
        )
    except NotificationError as exc:
        raise _to_http_exc(exc) from exc


@router.post(
    "/test",
    summary="Seçili kanalda (E-posta / Slack / MS Teams) örnek skor veya teknik sorun kartıyla test bildirimi yollar",
)
async def send_test_notification(
    payload: TestNotificationRequest,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    _ensure_write_org_role(current_user)
    try:
        return await notification_service.send_test_notification(
            channel=payload.channel,
            event_type=payload.event_type,
            org_id=_extract_org_id(current_user),
            target_email=payload.target_email,
            slack_webhook_url=payload.slack_webhook_url,
            slack_channel=payload.slack_channel,
            teams_webhook_url=payload.teams_webhook_url,
            sample_score=payload.sample_score,
            db=db,
        )
    except NotificationError as exc:
        raise _to_http_exc(exc) from exc


@router.get(
    "/logs",
    summary="Aktif şirketin bildirim gönderim geçmişini (E-posta / Slack / MS Teams) listeler",
)
async def list_notification_logs(
    event_type: Optional[str] = Query(default=None),
    channel: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    logs = await notification_service.list_logs(
        org_id=_extract_org_id(current_user),
        event_type=event_type,
        channel=channel,
        limit=limit,
        db=db,
    )
    return {"total": len(logs), "logs": logs}
