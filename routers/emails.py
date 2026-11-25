"""E-posta Otomasyonu (SMTP/Resend/SendGrid ayarları, HTML Şablon Editörü, Test Maili,
24s/2s Hatırlatma Tetikleyici, Gönderim Geçmişi ve Açılma Takibi) REST uç noktaları (P-05)."""

from __future__ import annotations

from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db_session
from services.auth_service import require_recruiter_if_auth_enabled
from services.email_service import (
    TRANSPARENT_GIF_BYTES,
    EmailError,
    email_service,
    render_email_template,
)

router = APIRouter(prefix="/api/v1/emails", tags=["email-automation"])


class UpdateEmailSettingsRequest(BaseModel):
    provider: Optional[Literal["mock", "outbox", "smtp", "resend", "sendgrid"]] = None
    from_email: Optional[str] = Field(default=None, min_length=5, max_length=255)
    from_name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    reply_to: Optional[str] = Field(default=None, max_length=255)
    smtp_host: Optional[str] = Field(default=None, max_length=255)
    smtp_port: Optional[int] = Field(default=None, ge=1, le=65535)
    smtp_username: Optional[str] = Field(default=None, max_length=255)
    smtp_password: Optional[str] = Field(default=None, max_length=255)
    smtp_use_tls: Optional[bool] = None
    api_key: Optional[str] = Field(default=None, max_length=255)


class UpsertEmailTemplateRequest(BaseModel):
    name: Optional[str] = Field(default=None, max_length=255)
    subject: str = Field(..., min_length=2, max_length=255)
    html_body: str = Field(..., min_length=5)
    is_active: bool = Field(default=True)


class PreviewEmailTemplateRequest(BaseModel):
    subject: Optional[str] = Field(default=None, max_length=255)
    html_body: Optional[str] = None
    variables: Dict[str, Any] = Field(default_factory=dict)


class SendTestEmailRequest(BaseModel):
    to_email: str = Field(..., min_length=5, max_length=255)
    template_key: Literal[
        "interview_invite",
        "reminder_24h",
        "reminder_2h",
        "interview_thank_you",
        "recruiter_score_summary",
        "technical_issue_alert",
    ] = Field(default="interview_invite")
    candidate_name: str = Field(default="Test Adayı", max_length=255)
    role_title: str = Field(default="Senior Backend Engineer", max_length=255)


def _to_http_exc(exc: EmailError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


def _extract_org_id(current_user: Optional[Dict[str, Any]]) -> Optional[str]:
    if isinstance(current_user, dict) and current_user.get("org_id"):
        return str(current_user["org_id"]).strip()
    return None


def _ensure_write_org_role(current_user: Optional[Dict[str, Any]]) -> None:
    if isinstance(current_user, dict) and current_user.get("org_role") == "viewer":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Salt okunur ('viewer') rolü e-posta ayarlarını veya şablonları değiştiremez.",
        )


@router.get(
    "/settings",
    summary="Aktif şirketin SMTP / Resend / SendGrid ve gönderen e-posta ayarlarını döndürür",
)
async def get_email_settings(
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    return await email_service.get_org_settings(org_id=_extract_org_id(current_user), db=db)


@router.put(
    "/settings",
    summary="Şirket bazlı SMTP / Resend / SendGrid ve gönderen ayarlarını günceller",
)
async def update_email_settings(
    payload: UpdateEmailSettingsRequest,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    _ensure_write_org_role(current_user)
    try:
        return await email_service.update_org_settings(
            org_id=_extract_org_id(current_user),
            updates=payload.model_dump(exclude_unset=True),
            db=db,
        )
    except EmailError as exc:
        raise _to_http_exc(exc) from exc


@router.get(
    "/templates",
    summary="Tüm e-posta şablonlarını (davet, 24s hatırlatma, 2s hatırlatma, teşekkür) listeler",
)
async def list_email_templates(
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    templates = await email_service.list_templates(org_id=_extract_org_id(current_user), db=db)
    return {
        "total": len(templates),
        "supported_variables": [
            "{{aday_adi}}",
            "{{pozisyon}}",
            "{{link}}",
            "{{son_tarih}}",
            "{{sirket_adi}}",
        ],
        "templates": templates,
    }


@router.put(
    "/templates/{template_key}",
    summary="Belirli bir e-posta şablonunu şirket için özelleştirir",
)
async def update_email_template(
    template_key: str,
    payload: UpsertEmailTemplateRequest,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    _ensure_write_org_role(current_user)
    try:
        return await email_service.upsert_template(
            template_key,
            org_id=_extract_org_id(current_user),
            name=payload.name,
            subject=payload.subject,
            html_body=payload.html_body,
            is_active=payload.is_active,
            db=db,
        )
    except EmailError as exc:
        raise _to_http_exc(exc) from exc


@router.post(
    "/templates/{template_key}/preview",
    summary="E-posta şablonunu örnek değişkenlerle canlı HTML olarak önizler",
)
async def preview_email_template(
    template_key: str,
    payload: PreviewEmailTemplateRequest = PreviewEmailTemplateRequest(),
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        tpl = await email_service.get_template(
            template_key, org_id=_extract_org_id(current_user), db=db
        )
    except EmailError as exc:
        raise _to_http_exc(exc) from exc

    subject_src = payload.subject if payload.subject is not None else tpl["subject"]
    html_src = payload.html_body if payload.html_body is not None else tpl["html_body"]
    sample_vars = {
        "aday_adi": "Ayşe Yılmaz",
        "pozisyon": "Senior Backend Engineer",
        "link": "https://app.ai-interview.example/invite/demo-token",
        "son_tarih": "27.11.2026 18:00 UTC",
        "sirket_adi": "Acme Teknoloji",
        **payload.variables,
    }
    subject, rendered_html, plain_text = render_email_template(
        subject_src,
        html_src,
        sample_vars,
    )
    return {
        "template_key": tpl["template_key"],
        "subject": subject,
        "rendered_html": rendered_html,
        "plain_text": plain_text,
    }


@router.post(
    "/test",
    summary="Aktif şirket ayarları ve seçili şablonla test e-postası gönderir",
)
async def send_test_email(
    payload: SendTestEmailRequest,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    _ensure_write_org_role(current_user)
    try:
        log = await email_service.send_templated_email(
            template_key=payload.template_key,
            recipient_email=payload.to_email,
            recipient_name=payload.candidate_name,
            variables={
                "aday_adi": payload.candidate_name,
                "pozisyon": payload.role_title,
                "link": "https://app.ai-interview.example/invite/test-preview",
                "son_tarih": "48 saat içinde",
            },
            org_id=_extract_org_id(current_user),
            db=db,
        )
    except EmailError as exc:
        raise _to_http_exc(exc) from exc
    return {"sent": log["status"] == "sent", "log": log}


@router.get(
    "/logs",
    summary="Aktif şirketin e-posta gönderim geçmişini (EmailLog: gönderildi / hata / açıldı) listeler",
)
async def list_email_logs(
    template_key: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    logs = await email_service.list_logs(
        org_id=_extract_org_id(current_user),
        template_key=template_key,
        limit=limit,
        db=db,
    )
    return {"total": len(logs), "logs": logs}


@router.post(
    "/reminders/run",
    summary="Süresi dolmamış aday davetleri için 24 saat ve 2 saat hatırlatma maillerini tetikler",
)
async def run_due_email_reminders(
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    _ensure_write_org_role(current_user)
    return await email_service.process_due_reminders(
        org_id=_extract_org_id(current_user),
        db=db,
    )


@router.get(
    "/track/{tracking_id}.gif",
    include_in_schema=False,
)
async def track_email_open(
    tracking_id: str,
    db: AsyncSession = Depends(get_db_session),
) -> Response:
    await email_service.mark_opened(tracking_id, db=db)
    return Response(
        content=TRANSPARENT_GIF_BYTES,
        media_type="image/gif",
        headers={"Cache-Control": "no-store, max-age=0"},
    )
