"""İş İlanı / Pozisyon Yönetimi ve Toplu Aday İçe Aktarma (CSV/Excel + Çoklu CV) REST uç noktaları (P-04)."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional, Tuple

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from db.session import get_db_session
from services.auth_service import require_recruiter_if_auth_enabled
from services.job_service import JobError, job_service

router = APIRouter(prefix="/api/v1/jobs", tags=["jobs-and-candidates"])


class CreateJobPostingRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=255)
    description: str = Field(..., min_length=10)
    department: Optional[str] = Field(default=None, max_length=128)
    location: Optional[str] = Field(default=None, max_length=128)
    status: Literal["draft", "active", "paused", "closed"] = Field(default="active")
    interview_preset: str = Field(default="backend_senior", max_length=64)
    interviewer_persona: str = Field(default="standard", max_length=64)
    language: Literal["tr", "en"] = Field(default="tr")
    duration_minutes: int = Field(default=30, ge=5, le=180)
    coding_enabled: bool = Field(default=True)
    passing_score: int = Field(default=70, ge=0, le=100)
    mandatory_questions: List[str] = Field(default_factory=list)
    required_skills: List[str] = Field(default_factory=list)


class UpdateJobPostingRequest(BaseModel):
    title: Optional[str] = Field(default=None, min_length=2, max_length=255)
    description: Optional[str] = Field(default=None, min_length=10)
    department: Optional[str] = Field(default=None, max_length=128)
    location: Optional[str] = Field(default=None, max_length=128)
    status: Optional[Literal["draft", "active", "paused", "closed"]] = None
    interview_preset: Optional[str] = Field(default=None, max_length=64)
    interviewer_persona: Optional[str] = Field(default=None, max_length=64)
    language: Optional[Literal["tr", "en"]] = None
    duration_minutes: Optional[int] = Field(default=None, ge=5, le=180)
    coding_enabled: Optional[bool] = None
    passing_score: Optional[int] = Field(default=None, ge=0, le=100)
    mandatory_questions: Optional[List[str]] = None
    required_skills: Optional[List[str]] = None


class AddCandidateRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=255)
    email: str = Field(..., min_length=5, max_length=255)
    phone: Optional[str] = Field(default=None, max_length=64)
    detected_skills: List[str] = Field(default_factory=list)
    notes: Optional[str] = Field(default=None, max_length=2000)


class UpdateCandidateRequest(BaseModel):
    stage: Optional[
        Literal["new", "invited", "interviewed", "shortlisted", "rejected", "hired"]
    ] = None
    notes: Optional[str] = Field(default=None, max_length=2000)


class CandidateInviteRequest(BaseModel):
    expires_in_hours: Optional[float] = Field(default=None, gt=0, le=720)


def _to_http_exc(exc: JobError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.detail)


def _extract_org_id(current_user: Optional[Dict[str, Any]]) -> Optional[str]:
    if isinstance(current_user, dict) and current_user.get("org_id"):
        return str(current_user["org_id"]).strip()
    return None


def _ensure_write_org_role(current_user: Optional[Dict[str, Any]]) -> None:
    if isinstance(current_user, dict) and current_user.get("org_role") == "viewer":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Salt okunur ('viewer') rolü ilan veya aday kaydı değiştiremez.",
        )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Yeni bir iş ilanı / pozisyon ve mülakat kuralları oluşturur",
)
async def create_job_posting(
    payload: CreateJobPostingRequest,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    _ensure_write_org_role(current_user)
    try:
        return await job_service.create_job(
            title=payload.title,
            description=payload.description,
            department=payload.department,
            location=payload.location,
            status_value=payload.status,
            interview_preset=payload.interview_preset,
            interviewer_persona=payload.interviewer_persona,
            language=payload.language,
            duration_minutes=payload.duration_minutes,
            coding_enabled=payload.coding_enabled,
            passing_score=payload.passing_score,
            mandatory_questions=payload.mandatory_questions,
            required_skills=payload.required_skills,
            org_id=_extract_org_id(current_user),
            created_by_user_id=current_user.get("id") if isinstance(current_user, dict) else None,
            db=db,
        )
    except JobError as exc:
        raise _to_http_exc(exc) from exc


@router.get(
    "",
    summary="Aktif şirkete ait iş ilanlarını ve aday istatistiklerini listeler",
)
async def list_job_postings(
    status_filter: Optional[str] = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        jobs = await job_service.list_jobs(
            org_id=_extract_org_id(current_user),
            status_filter=status_filter,
            limit=limit,
            db=db,
        )
    except JobError as exc:
        raise _to_http_exc(exc) from exc
    return {"total": len(jobs), "jobs": jobs}


@router.get(
    "/{job_id}",
    summary="Belirli bir iş ilanının detaylarını ve kurallarını döndürür",
)
async def get_job_posting(
    job_id: str,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        return await job_service.get_job(
            job_id,
            org_id=_extract_org_id(current_user),
            db=db,
        )
    except JobError as exc:
        raise _to_http_exc(exc) from exc


@router.patch(
    "/{job_id}",
    summary="İş ilanının bilgilerini ve mülakat kurallarını günceller",
)
async def update_job_posting(
    job_id: str,
    payload: UpdateJobPostingRequest,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    _ensure_write_org_role(current_user)
    try:
        return await job_service.update_job(
            job_id,
            org_id=_extract_org_id(current_user),
            updates=payload.model_dump(exclude_unset=True),
            db=db,
        )
    except JobError as exc:
        raise _to_http_exc(exc) from exc


@router.delete(
    "/{job_id}",
    summary="İş ilanını ve bağlı aday havuzunu siler",
)
async def delete_job_posting(
    job_id: str,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    _ensure_write_org_role(current_user)
    try:
        return await job_service.delete_job(
            job_id,
            org_id=_extract_org_id(current_user),
            db=db,
        )
    except JobError as exc:
        raise _to_http_exc(exc) from exc


@router.get(
    "/{job_id}/candidates",
    summary="Pozisyonun aday havuzunu listeler (aşama ve arama filtreli)",
)
async def list_job_candidates(
    job_id: str,
    stage: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    try:
        candidates = await job_service.list_candidates(
            job_id,
            org_id=_extract_org_id(current_user),
            stage=stage,
            search=search,
            limit=limit,
            db=db,
        )
    except JobError as exc:
        raise _to_http_exc(exc) from exc
    return {"job_id": job_id, "total": len(candidates), "candidates": candidates}


@router.post(
    "/{job_id}/candidates",
    status_code=status.HTTP_201_CREATED,
    summary="Pozisyonun aday havuzuna tekil aday ekler",
)
async def add_job_candidate(
    job_id: str,
    payload: AddCandidateRequest,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    _ensure_write_org_role(current_user)
    try:
        return await job_service.add_candidate(
            job_id,
            full_name=payload.full_name,
            email=payload.email,
            phone=payload.phone,
            source="manual",
            detected_skills=payload.detected_skills,
            notes=payload.notes,
            org_id=_extract_org_id(current_user),
            db=db,
        )
    except JobError as exc:
        raise _to_http_exc(exc) from exc


@router.patch(
    "/{job_id}/candidates/{candidate_id}",
    summary="Aday başvurusunun aşamasını (`stage`) veya notlarını günceller",
)
async def update_job_candidate(
    job_id: str,
    candidate_id: str,
    payload: UpdateCandidateRequest,
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    _ensure_write_org_role(current_user)
    try:
        return await job_service.update_candidate(
            job_id,
            candidate_id,
            org_id=_extract_org_id(current_user),
            stage=payload.stage,
            notes=payload.notes,
            db=db,
        )
    except JobError as exc:
        raise _to_http_exc(exc) from exc


@router.post(
    "/{job_id}/candidates/import-csv",
    summary="CSV, TSV veya Excel (.xlsx) dosyası ile toplu aday içe aktarır",
)
async def import_job_candidates_csv(
    job_id: str,
    file: UploadFile = File(..., description="Aday listesi (.csv, .tsv veya .xlsx)"),
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    _ensure_write_org_role(current_user)
    filename = (file.filename or "candidates.csv").strip()
    if not filename.lower().endswith((".csv", ".tsv", ".xlsx")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Yalnızca .csv, .tsv veya .xlsx dosyaları desteklenmektedir.",
        )
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Yüklenen dosya boş.",
        )
    try:
        return await job_service.import_candidates_csv(
            job_id,
            file_bytes=raw_bytes,
            filename=filename,
            org_id=_extract_org_id(current_user),
            db=db,
        )
    except JobError as exc:
        raise _to_http_exc(exc) from exc


@router.post(
    "/{job_id}/candidates/upload-cvs",
    summary="Çoklu PDF özgeçmiş yükleyerek ad/e-posta/yetkinlik/uyum puanı ayrıştırır ve pozisyona bağlar",
)
async def upload_job_candidate_cvs(
    job_id: str,
    files: List[UploadFile] = File(..., description="Bir veya daha fazla PDF özgeçmiş dosyası"),
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    _ensure_write_org_role(current_user)
    if not files:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="En az bir PDF özgeçmiş dosyası seçmelisiniz.",
        )
    file_payloads: List[Tuple[str, bytes]] = []
    for f in files:
        file_payloads.append((f.filename or "resume.pdf", await f.read()))
    try:
        return await job_service.upload_bulk_cvs(
            job_id,
            files=file_payloads,
            org_id=_extract_org_id(current_user),
            db=db,
        )
    except JobError as exc:
        raise _to_http_exc(exc) from exc


@router.post(
    "/{job_id}/candidates/{candidate_id}/invite",
    status_code=status.HTTP_201_CREATED,
    summary="Pozisyondaki aday için ilan kurallarına bağlı tek kullanımlık mülakat davet linki üretir",
)
async def invite_job_candidate(
    job_id: str,
    candidate_id: str,
    payload: CandidateInviteRequest = CandidateInviteRequest(),
    current_user: Optional[Dict[str, Any]] = Depends(require_recruiter_if_auth_enabled),
    db: AsyncSession = Depends(get_db_session),
) -> Dict[str, Any]:
    _ensure_write_org_role(current_user)
    try:
        return await job_service.invite_candidate_for_job(
            job_id,
            candidate_id,
            org_id=_extract_org_id(current_user),
            created_by_user_id=current_user.get("id") if isinstance(current_user, dict) else None,
            expires_in_hours=payload.expires_in_hours,
            db=db,
        )
    except JobError as exc:
        raise _to_http_exc(exc) from exc
