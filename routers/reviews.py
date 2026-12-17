"""Ekip içi yorumlar, insan puanı (Human-in-the-Loop) ve hesapsız paylaşılabilir rapor linki REST/HTML uç noktaları (P-09)."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db_session
from services.auth_service import ensure_session_org_access, require_recruiter_if_auth_enabled
from services.review_service import (
    VALID_SHARE_SECTIONS,
    ReviewError,
    render_shared_report_html,
    review_service,
)

router = APIRouter(tags=["team-reviews-and-share"])


class CreateCommentRequest(BaseModel):
    body: str = Field(..., min_length=1, max_length=2000)
    turn_index: Optional[int] = Field(default=None, ge=1, le=500)


class HumanEvaluationRequest(BaseModel):
    human_score: int = Field(..., ge=0, le=100)
    decision_override: Literal["Strong Hire", "Hire", "Lean Hire", "No Hire"]
    rationale: str = Field(default="", max_length=3000)


class CreateShareLinkRequest(BaseModel):
    allowed_sections: List[
        Literal["summary", "dimensions", "strengths", "human_evaluation", "comments"]
    ] = Field(default_factory=lambda: list(VALID_SHARE_SECTIONS))
    expires_in_hours: float = Field(default=72.0, gt=0, le=720)
    pin: Optional[str] = Field(default=None, max_length=32)


def _actor_info(current_user: Optional[Dict[str, Any]]) -> tuple[str, str, Optional[str]]:
    if isinstance(current_user, dict):
        email = str(current_user.get("email") or "reviewer@local")
        name = str(current_user.get("full_name") or email.split("@", 1)[0])
        org_id = str(current_user["org_id"]) if current_user.get("org_id") else None
        return email, name, org_id
    return "reviewer@local", "Teknik Lider", None


@router.get(
    "/api/v1/interviews/{session_id}/reviews",
    summary="Oturum için ekip yorumlarını ve insan değerlendirme puanını döndürür (P-09)",
)
async def get_session_reviews(
    session_id: str,
    turn_index: Optional[int] = Query(default=None),
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    await ensure_session_org_access(session_id, current_user)
    return {
        "session_id": session_id,
        "comments": await review_service.list_comments(session_id, turn_index=turn_index, db=db),
        "human_evaluation": await review_service.get_human_evaluation(session_id, db=db),
    }


@router.post(
    "/api/v1/interviews/{session_id}/comments",
    status_code=status.HTTP_201_CREATED,
    summary="Replay veya Scorecard üzerinde tur indeksli ekip yorumu (@mention destekli) ekler (P-09)",
)
async def add_session_review_comment(
    session_id: str,
    payload: CreateCommentRequest,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    await ensure_session_org_access(session_id, current_user)
    email, name, org_id = _actor_info(current_user)
    try:
        return await review_service.add_comment(
            session_id=session_id,
            body=payload.body,
            author_email=email,
            author_name=name,
            turn_index=payload.turn_index,
            org_id=org_id,
            db=db,
        )
    except ReviewError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.put(
    "/api/v1/interviews/{session_id}/human-evaluation",
    summary="AI puanının yanına insan değerlendirme puanı ve karar düzeltmesi ekler (P-09)",
)
async def save_human_evaluation(
    session_id: str,
    payload: HumanEvaluationRequest,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    await ensure_session_org_access(session_id, current_user)
    email, name, org_id = _actor_info(current_user)
    try:
        return await review_service.upsert_human_evaluation(
            session_id=session_id,
            human_score=payload.human_score,
            decision_override=payload.decision_override,
            rationale=payload.rationale,
            reviewer_email=email,
            reviewer_name=name,
            org_id=org_id,
            db=db,
        )
    except ReviewError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.post(
    "/api/v1/interviews/{session_id}/share-link",
    status_code=status.HTTP_201_CREATED,
    summary="Süreli ve opsiyonel PIN korumalı salt-okunur rapor paylaşım linki üretir (P-09)",
)
async def create_shareable_report_link(
    session_id: str,
    payload: CreateShareLinkRequest = CreateShareLinkRequest(),
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    await ensure_session_org_access(session_id, current_user)
    email, _, org_id = _actor_info(current_user)
    try:
        return await review_service.create_shared_link(
            session_id=session_id,
            allowed_sections=list(payload.allowed_sections),
            expires_in_hours=payload.expires_in_hours,
            pin=payload.pin,
            created_by_email=email,
            org_id=org_id,
            db=db,
        )
    except ReviewError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.get(
    "/api/v1/share/report/{token}",
    summary="Hesapsız salt-okunur paylaşılan raporu JSON olarak döndürür (P-09)",
)
async def get_shared_report_json(
    token: str,
    pin: Optional[str] = Query(default=None),
    pin_header: Optional[str] = Header(default=None, alias="X-Report-Pin"),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        return await review_service.resolve_shared_report(
            token, pin=pin_header or pin, db=db
        )
    except ReviewError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@router.get(
    "/share/report/{token}",
    response_class=HTMLResponse,
    include_in_schema=False,
)
async def serve_shared_report_page(
    token: str,
    pin: Optional[str] = Query(default=None),
    db: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    try:
        payload = await review_service.resolve_shared_report(token, pin=pin, db=db)
    except ReviewError as exc:
        if exc.status_code == 401:
            return HTMLResponse(
                content="""<!DOCTYPE html><html lang="tr"><head><meta charset="utf-8"><title>PIN Gerekli</title></head>
                <body style="font-family:system-ui;background:#0b1120;color:#e2e8f0;padding:32px">
                <h1>PIN Korumalı Rapor</h1><form method="get"><input type="password" name="pin" required placeholder="PIN" />
                <button type="submit">Raporu Aç</button></form></body></html>""",
                status_code=401,
            )
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return HTMLResponse(content=render_shared_report_html(payload), status_code=200)
