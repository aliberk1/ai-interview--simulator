"""Herkese açık şirket kariyer başvuru sayfası ve tek tıkla mülakata geçiş uç noktaları (P-03)."""

from __future__ import annotations

import secrets
import uuid
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db_session
from services import retention_service
from services.branding_service import (
    branding_service,
    render_public_apply_html,
    slugify_text,
)
from services.job_service import job_service
from services.preset_and_jd_service import extract_tech_keywords_extended
from services.resume_service import extract_text_from_pdf_bytes
from services.session_manager import session_manager

router = APIRouter(tags=["public-career-apply"])


async def _resolve_org_and_job(
    org_slug: str,
    job_slug: str,
    db: AsyncSession,
) -> tuple[Dict[str, Any], Dict[str, Any]]:
    org = await branding_service.resolve_org_by_slug(org_slug, db=db)
    if org is None:
        raise HTTPException(status_code=404, detail="Şirket kariyer sayfası bulunamadı.")
    jobs = await job_service.list_jobs(org_id=org["id"], db=db)
    target = (job_slug or "").strip().lower()
    matched = None
    for j in jobs:
        if (
            str(j.get("id") or "").lower() == target
            or slugify_text(str(j.get("title") or "")) == target
        ):
            matched = j
            break
    if matched is None:
        raise HTTPException(status_code=404, detail="Açık pozisyon bulunamadı.")
    return org, matched


@router.get(
    "/apply/{org_slug}/{job_slug}",
    response_class=HTMLResponse,
    include_in_schema=False,
)
async def serve_public_apply_page(
    org_slug: str,
    job_slug: str,
    db: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    org, job = await _resolve_org_and_job(org_slug, job_slug, db=db)
    branding = await branding_service.get_branding(
        org["id"], org_slug=org["slug"], company_name=org["name"], db=db
    )
    return HTMLResponse(
        content=render_public_apply_html(org["slug"], job_slug, branding, job),
        status_code=200,
    )


@router.post(
    "/api/v1/public/apply/{org_slug}/{job_slug}",
    status_code=status.HTTP_201_CREATED,
    summary="Herkese açık kariyer linkinden başvuru alır, CV ayrıştırır ve otomatik mülakat oturumu başlatır (P-03)",
)
async def submit_public_career_application(
    org_slug: str,
    job_slug: str,
    candidate_name: str = Form(..., min_length=2, max_length=255),
    candidate_email: str = Form(..., min_length=5, max_length=255),
    consent: bool = Form(default=False),
    cv_file: Optional[UploadFile] = File(default=None),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    if not consent:
        raise HTTPException(
            status_code=422,
            detail="Mülakata başlamak için KVKK/GDPR açık rıza onayı zorunludur.",
        )
    org, job = await _resolve_org_and_job(org_slug, job_slug, db=db)
    branding = await branding_service.get_branding(
        org["id"], org_slug=org["slug"], company_name=org["name"], db=db
    )

    cv_text = ""
    detected_skills = []
    if cv_file is not None and cv_file.filename:
        raw = await cv_file.read()
        if raw:
            try:
                pages = await extract_text_from_pdf_bytes(raw)
                cv_text = "\n".join(p.text for p in pages if getattr(p, "text", "").strip())
                detected_skills = extract_tech_keywords_extended(cv_text) if cv_text else []
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

    session_id = str(uuid.uuid4())
    deletion_token = secrets.token_urlsafe(32)
    profile: Dict[str, Any] = {
        "source": "public_apply",
        "org_id": org["id"],
        "org_slug": org["slug"],
        "job_id": job["id"],
        "candidate_email": candidate_email.strip().lower(),
        "interview_preset": job.get("interview_preset") or "backend_senior",
        "interviewer_persona": job.get("interviewer_persona") or "standard",
        "interview_language": job.get("interview_language") or "tr",
        "detected_skills": detected_skills,
        "branding": branding,
    }
    profile.update(retention_service.consent_record(deletion_token))
    if cv_text:
        profile["cv_summary_excerpt"] = cv_text[:800]

    await session_manager.get_or_create_session(
        session_id=session_id,
        candidate_name=candidate_name.strip(),
        role_title=str(job.get("title") or "Açık Pozisyon"),
        candidate_profile=profile,
        org_id=org["id"],
    )
    await session_manager.persist_session_snapshot(session_id)

    application = await job_service.add_candidate(
        job["id"],
        org_id=org["id"],
        full_name=candidate_name.strip(),
        email=candidate_email.strip().lower(),
        source="public_apply",
        detected_skills=detected_skills,
        cv_filename=cv_file.filename if cv_file and cv_file.filename else None,
        cv_summary=cv_text[:800] if cv_text else None,
        notes=f"Public Apply ({org['slug']}/{job_slug})",
        db=db,
    )

    return {
        "session_id": session_id,
        "application_id": application["id"],
        "deletion_token": deletion_token,
        "websocket_url": f"/ws/interview/{session_id}",
        "redirect_url": f"/?session_id={session_id}&org={org['slug']}",
        "detected_skills": detected_skills,
        "branding": branding,
    }
