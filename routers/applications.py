"""Mini-ATS Aday Süreç Panosu (Kanban), toplu aşama güncelleme, CSV dışa aktarma ve 2. tur / yapıcı ret maili REST uç noktaları (P-08)."""

from __future__ import annotations

import csv
import io
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db_session
from services.auth_service import require_recruiter_if_auth_enabled
from services.email_service import EmailError, email_service
from services.job_service import JobError, job_service
from services.webhook_service import webhook_service

router = APIRouter(prefix="/api/v1/applications", tags=["ats-pipeline"])

PIPELINE_STAGE_LABELS = {
    "new": "Yeni",
    "invited": "Davet Edildi",
    "interviewed": "Tamamlandı",
    "in_review": "İncelemede",
    "shortlisted": "Kısa Liste",
    "second_round": "2. Tur",
    "rejected": "Elendi",
    "hired": "İşe Alındı",
}


class StageUpdateRequest(BaseModel):
    stage: Literal[
        "new",
        "invited",
        "interviewed",
        "in_review",
        "shortlisted",
        "second_round",
        "rejected",
        "hired",
    ]
    notes: Optional[str] = Field(default=None, max_length=2000)


class BulkStageUpdateRequest(BaseModel):
    application_ids: List[str] = Field(..., min_length=1, max_length=200)
    stage: Literal[
        "new",
        "invited",
        "interviewed",
        "in_review",
        "shortlisted",
        "second_round",
        "rejected",
        "hired",
    ]


class DecisionEmailRequest(BaseModel):
    decision: Literal["second_round", "reject"]
    preview_only: bool = Field(default=False)
    subject: Optional[str] = Field(default=None, max_length=255)
    body: Optional[str] = Field(default=None, max_length=6000)
    constructive_feedback: Optional[str] = Field(default=None, max_length=2000)
    next_step_url: Optional[str] = Field(default=None, max_length=512)


def _extract_org_id(current_user: Optional[Dict[str, Any]]) -> Optional[str]:
    if isinstance(current_user, dict) and current_user.get("org_id"):
        return str(current_user["org_id"]).strip()
    return None


def _ensure_write_org_role(current_user: Optional[Dict[str, Any]]) -> None:
    if isinstance(current_user, dict) and current_user.get("org_role") == "viewer":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Salt okunur ('viewer') rolü aday süreç aşamalarını değiştiremez.",
        )


def _csv_safe(value: Any) -> str:
    text = str(value if value is not None else "")
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def _build_decision_copy(
    app_rec: Dict[str, Any],
    job_title: str,
    decision: str,
    constructive_feedback: Optional[str] = None,
    next_step_url: Optional[str] = None,
) -> tuple[str, str]:
    name = app_rec.get("full_name") or "Aday"
    if decision == "second_round":
        subject = f"{job_title} — 2. Tur Görüşme Daveti"
        link_line = (
            f"\nUygun zaman diliminizi şu bağlantıdan seçebilirsiniz: {next_step_url}\n"
            if next_step_url
            else "\nUygun zaman aralığınızı bu e-postayı yanıtlayarak paylaşabilirsiniz.\n"
        )
        body = (
            f"Merhaba {name},\n\n"
            f"{job_title} pozisyonu için gerçekleştirdiğiniz ön görüşmedeki performansınızdan çok memnun kaldık. "
            f"Sizi teknik ekibimizle yapacağımız 2. tur görüşmesine davet etmek istiyoruz.{link_line}\n"
            "Başarılar dileriz."
        )
        return subject, body

    subject = f"{job_title} — Başvurunuz Hakkında Geri Bildirim"
    feedback_block = (
        f"\nÖne çıkan geri bildirim notumuz:\n{constructive_feedback.strip()}\n"
        if (constructive_feedback or "").strip()
        else "\nGörüşmedeki yaklaşımınız ve teknik katkılarınız için teşekkür ederiz; özellikle sistem tasarımı ve ölçülebilir sonuç örneklerini derinleştirmek sonraki fırsatlar için güçlü bir adım olacaktır.\n"
    )
    body = (
        f"Merhaba {name},\n\n"
        f"{job_title} pozisyonuna ayırdığınız zaman için teşekkür ederiz. "
        f"Bu turda farklı profildeki adaylarla ilerleme kararı aldık.{feedback_block}\n"
        "Gelecekteki açık pozisyonlarımızda tekrar değerlendirmekten mutluluk duyarız."
    )
    return subject, body


@router.get(
    "/pipeline",
    summary="Mini-ATS Kanban / Tablo görünümü için aday başvurularını aşamalara göre döndürür (P-08)",
)
async def get_ats_pipeline(
    job_id: Optional[str] = Query(default=None),
    stage: Optional[str] = Query(default=None),
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        data = await job_service.list_pipeline_applications(
            org_id=_extract_org_id(current_user),
            job_id=job_id,
            stage=stage,
            db=db,
        )
    except JobError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    data["stage_labels"] = PIPELINE_STAGE_LABELS
    return data


@router.patch(
    "/{application_id}/stage",
    summary="Tek bir adayın ATS süreç aşamasını günceller (P-08)",
)
async def update_application_stage(
    application_id: str,
    payload: StageUpdateRequest,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    _ensure_write_org_role(current_user)
    org_id = _extract_org_id(current_user)
    try:
        updated = await job_service.update_application_stage(
            application_id=application_id,
            stage=payload.stage,
            notes=payload.notes,
            org_id=org_id,
            db=db,
        )
    except JobError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    if payload.stage == "shortlisted" and org_id:
        await webhook_service.dispatch_event(
            org_id=org_id,
            event_type="candidate.shortlisted",
            payload={
                "application_id": updated["id"],
                "job_id": updated["job_id"],
                "candidate_name": updated["full_name"],
                "email": updated["email"],
            },
        )
    return updated


@router.post(
    "/bulk-stage",
    summary="Seçili birden fazla adayın süreç aşamasını toplu günceller (P-08)",
)
async def bulk_update_application_stage(
    payload: BulkStageUpdateRequest,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    _ensure_write_org_role(current_user)
    try:
        return await job_service.bulk_update_application_stages(
            application_ids=payload.application_ids,
            stage=payload.stage,
            org_id=_extract_org_id(current_user),
            db=db,
        )
    except JobError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post(
    "/{application_id}/decision-email",
    summary="2. tur daveti veya yapıcı geri bildirimli ret e-postasını önizler veya gönderir (P-08)",
)
async def send_or_preview_decision_email(
    application_id: str,
    payload: DecisionEmailRequest,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    _ensure_write_org_role(current_user)
    org_id = _extract_org_id(current_user)
    try:
        app_rec = await job_service.get_application_by_id(
            application_id=application_id, org_id=org_id, db=db
        )
    except JobError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    job_title = app_rec.get("job_title") or "Açık Pozisyon"
    default_subject, default_body = _build_decision_copy(
        app_rec,
        job_title=job_title,
        decision=payload.decision,
        constructive_feedback=payload.constructive_feedback,
        next_step_url=payload.next_step_url,
    )
    final_subject = (payload.subject or "").strip() or default_subject
    final_body = (payload.body or "").strip() or default_body
    target_stage = "second_round" if payload.decision == "second_round" else "rejected"

    if payload.preview_only:
        return {
            "preview_only": True,
            "application_id": app_rec["id"],
            "recipient_email": app_rec["email"],
            "recipient_name": app_rec["full_name"],
            "decision": payload.decision,
            "target_stage": target_stage,
            "subject": final_subject,
            "body": final_body,
        }

    template_key = "ats_second_round" if payload.decision == "second_round" else "ats_rejection"
    try:
        await email_service.upsert_template(
            template_key,
            subject=final_subject,
            html_body="<p>" + final_body.replace("\n", "<br>") + "</p>",
            org_id=org_id,
            db=db,
        )
        delivery = await email_service.send_templated_email(
            template_key=template_key,
            recipient_email=app_rec["email"],
            recipient_name=app_rec["full_name"],
            variables={"aday_adi": app_rec["full_name"], "pozisyon": job_title},
            org_id=org_id,
            session_id=app_rec.get("session_id"),
            db=db,
        )
    except EmailError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    updated_app = await job_service.update_application_stage(
        application_id=application_id,
        stage=target_stage,
        org_id=org_id,
        db=db,
    )
    return {
        "preview_only": False,
        "sent": True,
        "application": updated_app,
        "subject": final_subject,
        "body": final_body,
        "email_log": delivery,
    }


@router.get(
    "/export",
    summary="Filtrelenmiş aday süreç listesini CSV olarak dışa aktarır (P-08)",
)
async def export_applications_csv(
    job_id: Optional[str] = Query(default=None),
    stage: Optional[str] = Query(default=None),
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Response:
    try:
        data = await job_service.list_pipeline_applications(
            org_id=_extract_org_id(current_user),
            job_id=job_id,
            stage=stage,
            db=db,
        )
    except JobError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["application_id", "job_title", "full_name", "email", "stage", "match_score", "source", "notes"]
    )
    for item in data["items"]:
        writer.writerow(
            [
                _csv_safe(item.get("id")),
                _csv_safe(item.get("job_title")),
                _csv_safe(item.get("full_name")),
                _csv_safe(item.get("email")),
                _csv_safe(item.get("stage")),
                _csv_safe(item.get("match_score")),
                _csv_safe(item.get("source")),
                _csv_safe(item.get("notes")),
            ]
        )
    content = "\ufeff" + buf.getvalue()
    return Response(
        content=content.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="candidates-pipeline.csv"'},
    )
