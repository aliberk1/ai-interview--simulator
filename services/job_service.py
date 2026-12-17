"""İş İlanı / Pozisyon Yönetimi ve Toplu Aday İçe Aktarma (CSV/Excel + Çoklu CV) servisi (P-04)."""

from __future__ import annotations

import asyncio
import csv
import io
import logging
import re
import uuid
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import status
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import CandidateApplication, JobPosting, utc_now
from db.session import is_db_online
from services.auth_service import AuthError, auth_service, normalize_email
from services.preset_and_jd_service import (
    analyze_job_description,
    compute_cv_jd_gap_analysis,
    extract_tech_keywords_extended,
    resolve_interview_preset,
    resolve_interviewer_persona,
)
from services.resume_service import (
    chunk_resume_text,
    extract_candidate_highlights,
    extract_text_from_pdf_bytes,
)
from services.session_manager import session_manager

logger = logging.getLogger(__name__)

VALID_JOB_STATUSES = frozenset({"draft", "active", "paused", "closed"})
VALID_LANGUAGES = frozenset({"tr", "en"})
VALID_CANDIDATE_STAGES = frozenset(
    {
        "new",
        "invited",
        "interviewed",
        "in_review",
        "shortlisted",
        "second_round",
        "rejected",
        "hired",
    }
)
VALID_CANDIDATE_SOURCES = frozenset({"manual", "csv_import", "cv_upload", "public_apply"})

_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
_PHONE_RE = re.compile(r"(?:\+?\d[\d\s\-()]{8,18}\d)")

_HEADER_ALIASES = {
    "full_name": {
        "full_name",
        "fullname",
        "name",
        "ad",
        "ad soyad",
        "ad_soyad",
        "aday",
        "aday adı",
        "aday adi",
        "candidate_name",
        "candidate",
        "isim",
    },
    "email": {
        "email",
        "e-mail",
        "e-posta",
        "eposta",
        "mail",
        "candidate_email",
        "aday e-posta",
    },
    "phone": {"phone", "telefon", "tel", "gsm", "mobile", "phone_number"},
    "skills": {
        "skills",
        "detected_skills",
        "yetenekler",
        "yetkinlikler",
        "teknolojiler",
        "tech_stack",
    },
    "notes": {"notes", "note", "not", "notlar", "açıklama", "aciklama", "comments"},
}


class JobError(Exception):
    """İş ilanı ve aday havuzu işlemleri için yapılandırılmış hata."""

    def __init__(self, status_code: int, detail: str, code: str = "job_error") -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.code = code


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _try_uuid(raw: Optional[str]) -> Optional[uuid.UUID]:
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw).strip())
    except ValueError:
        return None


def _normalize_job_status(raw: Optional[str]) -> str:
    cleaned = (raw or "active").strip().lower()
    if cleaned not in VALID_JOB_STATUSES:
        raise JobError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Geçersiz ilan durumu. İzin verilenler: {', '.join(sorted(VALID_JOB_STATUSES))}.",
            code="invalid_job_status",
        )
    return cleaned


def _normalize_language(raw: Optional[str]) -> str:
    cleaned = (raw or "tr").strip().lower()
    if cleaned not in VALID_LANGUAGES:
        raise JobError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Geçersiz mülakat dili. İzin verilenler: 'tr', 'en'.",
            code="invalid_language",
        )
    return cleaned


def _normalize_candidate_stage(raw: Optional[str]) -> str:
    cleaned = (raw or "new").strip().lower()
    if cleaned not in VALID_CANDIDATE_STAGES:
        raise JobError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "Geçersiz aday aşaması. İzin verilenler: "
                f"{', '.join(sorted(VALID_CANDIDATE_STAGES))}."
            ),
            code="invalid_candidate_stage",
        )
    return cleaned


def _clean_string_list(items: Optional[List[str]]) -> List[str]:
    out: List[str] = []
    seen: set[str] = set()
    for raw in items or []:
        val = str(raw or "").strip()
        if val and val.lower() not in seen:
            seen.add(val.lower())
            out.append(val)
    return out


def _compute_candidate_match_score(
    job_description: str,
    job_title: str,
    required_skills: List[str],
    candidate_skills: List[str],
    cv_text_hints: str = "",
) -> Optional[int]:
    if not candidate_skills and not cv_text_hints.strip():
        return None
    jd_source = job_description.strip()
    if required_skills:
        jd_source = f"{jd_source}\nRequirements: {', '.join(required_skills)}"
    jd_analysis = analyze_job_description(jd_source, title=job_title)
    gap = compute_cv_jd_gap_analysis(
        cv_skills=candidate_skills,
        jd_analysis=jd_analysis,
        cv_text_hints=cv_text_hints,
    )
    score = gap.get("match_score")
    return int(score) if isinstance(score, (int, float)) else None


def _decode_csv_bytes(raw_bytes: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "utf-16", "cp1254", "latin-1"):
        try:
            return raw_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def _parse_xlsx_rows(raw_bytes: bytes) -> List[List[str]]:
    """Ek bağımlılık gerektirmeden standart `.xlsx` çalışma kitabının ilk sayfasını okur."""
    rows: List[List[str]] = []
    with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
        shared_strings: List[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in ss_root.iter():
                if si.tag.endswith("}si") or si.tag == "si":
                    parts = [
                        t.text or ""
                        for t in si.iter()
                        if t.tag.endswith("}t") or t.tag == "t"
                    ]
                    shared_strings.append("".join(parts))

        sheet_names = sorted(
            name
            for name in zf.namelist()
            if name.startswith("xl/worksheets/sheet") and name.endswith(".xml")
        )
        if not sheet_names:
            raise ValueError("Excel dosyasında çalışma sayfası bulunamadı.")

        sheet_root = ET.fromstring(zf.read(sheet_names[0]))
        for row_el in sheet_root.iter():
            if not (row_el.tag.endswith("}row") or row_el.tag == "row"):
                continue
            row_vals: List[str] = []
            for cell in row_el:
                if not (cell.tag.endswith("}c") or cell.tag == "c"):
                    continue
                cell_type = cell.attrib.get("t", "")
                val_text = ""
                if cell_type == "inlineStr":
                    val_text = "".join(
                        t.text or ""
                        for t in cell.iter()
                        if t.tag.endswith("}t") or t.tag == "t"
                    )
                else:
                    v_el = next(
                        (child for child in cell if child.tag.endswith("}v") or child.tag == "v"),
                        None,
                    )
                    if v_el is not None and v_el.text is not None:
                        if cell_type == "s":
                            idx = int(v_el.text)
                            val_text = shared_strings[idx] if 0 <= idx < len(shared_strings) else ""
                        else:
                            val_text = v_el.text
                row_vals.append(val_text.strip())
            if any(v for v in row_vals):
                rows.append(row_vals)
    return rows


def _parse_tabular_candidates(raw_bytes: bytes, filename: str) -> List[Dict[str, str]]:
    """CSV, TSV veya XLSX dosyasını satır sözlüklerine dönüştürür."""
    lower_name = (filename or "").lower().strip()
    if lower_name.endswith(".xlsx"):
        try:
            raw_rows = _parse_xlsx_rows(raw_bytes)
        except Exception as exc:
            raise JobError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Excel (.xlsx) dosyası ayrıştırılamadı: {exc}",
                code="invalid_xlsx",
            ) from exc
        if len(raw_rows) < 2:
            return []
        headers = raw_rows[0]
        parsed: List[Dict[str, str]] = []
        for row in raw_rows[1:]:
            item = {
                headers[i]: (row[i] if i < len(row) else "")
                for i in range(len(headers))
                if headers[i].strip()
            }
            parsed.append(item)
        return parsed

    text = _decode_csv_bytes(raw_bytes).strip()
    if not text:
        return []
    first_line = text.splitlines()[0]
    delimiter = ","
    if first_line.count(";") > first_line.count(",") and first_line.count(";") >= first_line.count("\t"):
        delimiter = ";"
    elif first_line.count("\t") > first_line.count(","):
        delimiter = "\t"

    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    return [dict(row) for row in reader]


def _map_row_fields(raw_row: Dict[str, Any]) -> Dict[str, Any]:
    mapped: Dict[str, Any] = {
        "full_name": "",
        "email": "",
        "phone": None,
        "skills": [],
        "notes": None,
    }
    for key, value in raw_row.items():
        if key is None:
            continue
        norm_key = str(key).strip().lower()
        clean_val = str(value or "").strip()
        if not clean_val:
            continue
        for canonical, aliases in _HEADER_ALIASES.items():
            if norm_key in aliases:
                if canonical == "skills":
                    parts = [p.strip() for p in re.split(r"[,;|/]+", clean_val) if p.strip()]
                    mapped["skills"] = _clean_string_list(parts)
                else:
                    mapped[canonical] = clean_val
                break
    return mapped


def _infer_candidate_identity_from_cv(
    full_text: str,
    filename: str,
) -> Tuple[str, str, Optional[str]]:
    """PDF özgeçmiş metninden ad-soyad, e-posta ve telefon bilgisini otomatik ayrıştırır."""
    email_match = _EMAIL_RE.search(full_text)
    if email_match:
        email = email_match.group(0).strip().lower()
    else:
        stem = re.sub(r"[^a-z0-9]+", "-", filename.rsplit(".", 1)[0].lower()).strip("-") or "aday"
        email = f"{stem[:32]}-{uuid.uuid4().hex[:6]}@cv-import.local"

    phone_match = _PHONE_RE.search(full_text)
    phone = re.sub(r"\s+", " ", phone_match.group(0)).strip() if phone_match else None

    candidate_name = ""
    skip_words = {
        "cv",
        "resume",
        "özgeçmiş",
        "ozgecmis",
        "curriculum vitae",
        "summary",
        "experience",
        "skills",
        "education",
        "projects",
        "profile",
        "contact",
    }
    for line in full_text.splitlines()[:8]:
        clean = re.sub(r"\s+", " ", line).strip(" -|•:\t")
        if not clean or len(clean) < 3 or len(clean) > 64:
            continue
        if "@" in clean or "http" in clean.lower() or re.search(r"\d{4,}", clean):
            continue
        if clean.lower() in skip_words:
            continue
        words = clean.split()
        if 2 <= len(words) <= 4 and all(re.search(r"[a-zA-ZçğıöşüÇĞİÖŞÜ]", w) for w in words):
            candidate_name = clean
            break

    if not candidate_name:
        base = filename.rsplit(".", 1)[0]
        base = re.sub(r"(?i)(?:^|[\s_\-])(cv|resume|ozgecmis)(?:$|[\s_\-])", " ", base)
        cleaned_file = re.sub(r"[_\-]+", " ", base).strip()
        candidate_name = cleaned_file.title() if len(cleaned_file) >= 2 else email.split("@", 1)[0]

    return candidate_name, email, phone


def _format_job(
    job: Dict[str, Any],
    candidates: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    stage_counts: Dict[str, int] = {st: 0 for st in sorted(VALID_CANDIDATE_STAGES)}
    for cand in candidates or []:
        st = cand.get("stage", "new")
        if st in stage_counts:
            stage_counts[st] += 1
    return {
        "id": str(job["id"]),
        "org_id": str(job["org_id"]) if job.get("org_id") else None,
        "created_by_user_id": str(job["created_by_user_id"])
        if job.get("created_by_user_id")
        else None,
        "title": job["title"],
        "department": job.get("department"),
        "location": job.get("location"),
        "description": job["description"],
        "status": job["status"],
        "interview_preset": job["interview_preset"],
        "interviewer_persona": job["interviewer_persona"],
        "language": job["language"],
        "duration_minutes": int(job["duration_minutes"]),
        "coding_enabled": bool(job["coding_enabled"]),
        "passing_score": int(job["passing_score"]),
        "mandatory_questions": list(job.get("mandatory_questions") or []),
        "required_skills": list(job.get("required_skills") or []),
        "candidate_count": len(candidates) if candidates is not None else int(job.get("candidate_count") or 0),
        "stage_counts": stage_counts,
        "created_at": _ensure_utc(job["created_at"]).isoformat()
        if isinstance(job.get("created_at"), datetime)
        else job.get("created_at"),
        "updated_at": _ensure_utc(job["updated_at"]).isoformat()
        if isinstance(job.get("updated_at"), datetime)
        else job.get("updated_at"),
    }


def _format_candidate(cand: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": str(cand["id"]),
        "job_id": str(cand["job_id"]),
        "org_id": str(cand["org_id"]) if cand.get("org_id") else None,
        "session_id": str(cand["session_id"]) if cand.get("session_id") else None,
        "full_name": cand["full_name"],
        "email": cand["email"],
        "phone": cand.get("phone"),
        "source": cand.get("source", "manual"),
        "stage": cand.get("stage", "new"),
        "detected_skills": list(cand.get("detected_skills") or []),
        "cv_match_score": cand.get("cv_match_score"),
        "cv_filename": cand.get("cv_filename"),
        "cv_summary": cand.get("cv_summary"),
        "notes": cand.get("notes"),
        "created_at": _ensure_utc(cand["created_at"]).isoformat()
        if isinstance(cand.get("created_at"), datetime)
        else cand.get("created_at"),
        "updated_at": _ensure_utc(cand["updated_at"]).isoformat()
        if isinstance(cand.get("updated_at"), datetime)
        else cand.get("updated_at"),
    }


def _row_to_job_dict(row: JobPosting) -> Dict[str, Any]:
    return {
        "id": str(row.id),
        "org_id": str(row.org_id) if row.org_id else None,
        "created_by_user_id": str(row.created_by_user_id) if row.created_by_user_id else None,
        "title": row.title,
        "department": row.department,
        "location": row.location,
        "description": row.description,
        "status": row.status,
        "interview_preset": row.interview_preset,
        "interviewer_persona": row.interviewer_persona,
        "language": row.language,
        "duration_minutes": row.duration_minutes,
        "coding_enabled": row.coding_enabled,
        "passing_score": row.passing_score,
        "mandatory_questions": list(row.mandatory_questions or []),
        "required_skills": list(row.required_skills or []),
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def _row_to_candidate_dict(row: CandidateApplication) -> Dict[str, Any]:
    return {
        "id": str(row.id),
        "job_id": str(row.job_id),
        "org_id": str(row.org_id) if row.org_id else None,
        "session_id": str(row.session_id) if row.session_id else None,
        "full_name": row.full_name,
        "email": row.email,
        "phone": row.phone,
        "source": row.source,
        "stage": row.stage,
        "detected_skills": list(row.detected_skills or []),
        "cv_match_score": row.cv_match_score,
        "cv_filename": row.cv_filename,
        "cv_summary": row.cv_summary,
        "notes": row.notes,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


class JobService:
    """PostgreSQL + bellek içi yedekli, org_id izole iş ilanı ve aday havuzu yöneticisi."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._candidates: Dict[str, Dict[str, Any]] = {}

    def reset_in_memory_state(self) -> None:
        self._jobs.clear()
        self._candidates.clear()

    def _assert_org_access(
        self,
        resource_org_id: Optional[str],
        caller_org_id: Optional[str],
    ) -> None:
        if caller_org_id and resource_org_id and str(resource_org_id) != str(caller_org_id):
            raise JobError(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Bu iş ilanı başka bir şirketin çalışma alanına aittir.",
                code="cross_tenant_job_forbidden",
            )

    async def _load_job_raw(
        self,
        job_id: str,
        *,
        org_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        jid = _try_uuid(job_id)
        if jid is None:
            raise JobError(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Geçersiz job_id UUID formatı.",
                code="invalid_job_id",
            )

        if db is not None and is_db_online():
            try:
                row = (
                    await db.execute(select(JobPosting).where(JobPosting.id == jid))
                ).scalar_one_or_none()
                if row is not None:
                    data = _row_to_job_dict(row)
                    self._assert_org_access(data.get("org_id"), org_id)
                    return data
            except JobError:
                raise
            except Exception as exc:
                logger.warning("İlan DB okuma atlandı: %s", exc)

        async with self._lock:
            rec = self._jobs.get(str(jid))
        if rec is None:
            raise JobError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Belirtilen iş ilanı bulunamadı.",
                code="job_not_found",
            )
        self._assert_org_access(rec.get("org_id"), org_id)
        return dict(rec)

    async def create_job(
        self,
        *,
        title: str,
        description: str,
        department: Optional[str] = None,
        location: Optional[str] = None,
        status_value: str = "active",
        interview_preset: Optional[str] = None,
        interviewer_persona: Optional[str] = None,
        language: str = "tr",
        duration_minutes: int = 30,
        coding_enabled: bool = True,
        passing_score: int = 70,
        mandatory_questions: Optional[List[str]] = None,
        required_skills: Optional[List[str]] = None,
        org_id: Optional[str] = None,
        created_by_user_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        clean_title = (title or "").strip()
        clean_desc = (description or "").strip()
        if len(clean_title) < 2:
            raise JobError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Pozisyon başlığı en az 2 karakter olmalıdır.",
            )
        if len(clean_desc) < 10:
            raise JobError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="İş tanımı en az 10 karakter olmalıdır.",
            )
        norm_status = _normalize_job_status(status_value)
        norm_lang = _normalize_language(language)
        preset = resolve_interview_preset(interview_preset)
        persona = resolve_interviewer_persona(interviewer_persona)
        clean_questions = _clean_string_list(mandatory_questions)
        clean_skills = _clean_string_list(required_skills)
        if not clean_skills:
            jd_info = analyze_job_description(clean_desc, title=clean_title)
            clean_skills = _clean_string_list(
                list(jd_info.get("must_have_skills") or [])
                + list(jd_info.get("nice_to_have_skills") or [])
                + extract_tech_keywords_extended(clean_desc)
            )[:20]

        now = utc_now()
        job_uuid = uuid.uuid4()
        org_uuid = _try_uuid(org_id)
        creator_uuid = _try_uuid(created_by_user_id)

        if db is not None and is_db_online():
            try:
                row = JobPosting(
                    id=job_uuid,
                    org_id=org_uuid,
                    created_by_user_id=creator_uuid,
                    title=clean_title,
                    department=(department or "").strip() or None,
                    location=(location or "").strip() or None,
                    description=clean_desc,
                    status=norm_status,
                    interview_preset=preset["id"],
                    interviewer_persona=persona["id"],
                    language=norm_lang,
                    duration_minutes=int(duration_minutes),
                    coding_enabled=bool(coding_enabled),
                    passing_score=int(passing_score),
                    mandatory_questions=clean_questions,
                    required_skills=clean_skills,
                    created_at=now,
                    updated_at=now,
                )
                db.add(row)
                await db.commit()
                await db.refresh(row)
                return _format_job(_row_to_job_dict(row), candidates=[])
            except Exception as exc:
                logger.warning("İlan DB kaydı atlandı, bellek içi depoya düşülüyor: %s", exc)
                try:
                    await db.rollback()
                except Exception:
                    pass

        rec = {
            "id": str(job_uuid),
            "org_id": str(org_uuid) if org_uuid else None,
            "created_by_user_id": str(creator_uuid) if creator_uuid else None,
            "title": clean_title,
            "department": (department or "").strip() or None,
            "location": (location or "").strip() or None,
            "description": clean_desc,
            "status": norm_status,
            "interview_preset": preset["id"],
            "interviewer_persona": persona["id"],
            "language": norm_lang,
            "duration_minutes": int(duration_minutes),
            "coding_enabled": bool(coding_enabled),
            "passing_score": int(passing_score),
            "mandatory_questions": clean_questions,
            "required_skills": clean_skills,
            "created_at": now,
            "updated_at": now,
        }
        async with self._lock:
            self._jobs[rec["id"]] = rec
        return _format_job(rec, candidates=[])

    async def list_jobs(
        self,
        *,
        org_id: Optional[str] = None,
        status_filter: Optional[str] = None,
        limit: int = 50,
        db: Optional[AsyncSession] = None,
    ) -> List[Dict[str, Any]]:
        target_org = str(org_id).strip() if org_id else None
        norm_status = _normalize_job_status(status_filter) if status_filter else None

        if db is not None and is_db_online():
            try:
                stmt = select(JobPosting)
                if target_org:
                    stmt = stmt.where(JobPosting.org_id == uuid.UUID(target_org))
                if norm_status:
                    stmt = stmt.where(JobPosting.status == norm_status)
                stmt = stmt.order_by(desc(JobPosting.updated_at)).limit(limit)
                rows = (await db.execute(stmt)).scalars().all()
                out: List[Dict[str, Any]] = []
                for row in rows:
                    cands_res = await db.execute(
                        select(CandidateApplication).where(CandidateApplication.job_id == row.id)
                    )
                    cands = [_row_to_candidate_dict(c) for c in cands_res.scalars().all()]
                    out.append(_format_job(_row_to_job_dict(row), candidates=cands))
                return out
            except Exception as exc:
                logger.warning("İlan listesi DB okuma atlandı: %s", exc)

        async with self._lock:
            jobs = list(self._jobs.values())
            all_cands = list(self._candidates.values())

        filtered: List[Dict[str, Any]] = []
        for j in jobs:
            if target_org and str(j.get("org_id") or "") != target_org:
                continue
            if norm_status and j.get("status") != norm_status:
                continue
            j_cands = [c for c in all_cands if c["job_id"] == j["id"]]
            filtered.append(_format_job(j, candidates=j_cands))
        filtered.sort(key=lambda x: x.get("updated_at") or "", reverse=True)
        return filtered[:limit]

    async def get_job(
        self,
        job_id: str,
        *,
        org_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        job = await self._load_job_raw(job_id, org_id=org_id, db=db)
        cands = await self.list_candidates(job_id, org_id=org_id, limit=500, db=db)
        return _format_job(job, candidates=cands)

    async def update_job(
        self,
        job_id: str,
        *,
        org_id: Optional[str] = None,
        updates: Dict[str, Any],
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        existing = await self._load_job_raw(job_id, org_id=org_id, db=db)
        now = utc_now()

        if "status" in updates and updates["status"] is not None:
            updates["status"] = _normalize_job_status(updates["status"])
        if "language" in updates and updates["language"] is not None:
            updates["language"] = _normalize_language(updates["language"])
        if "interview_preset" in updates and updates["interview_preset"] is not None:
            updates["interview_preset"] = resolve_interview_preset(updates["interview_preset"])["id"]
        if "interviewer_persona" in updates and updates["interviewer_persona"] is not None:
            updates["interviewer_persona"] = resolve_interviewer_persona(
                updates["interviewer_persona"]
            )["id"]
        if "mandatory_questions" in updates and updates["mandatory_questions"] is not None:
            updates["mandatory_questions"] = _clean_string_list(updates["mandatory_questions"])
        if "required_skills" in updates and updates["required_skills"] is not None:
            updates["required_skills"] = _clean_string_list(updates["required_skills"])

        if db is not None and is_db_online():
            try:
                jid = uuid.UUID(existing["id"])
                row = (
                    await db.execute(select(JobPosting).where(JobPosting.id == jid))
                ).scalar_one_or_none()
                if row is not None:
                    for key, val in updates.items():
                        if val is not None and hasattr(row, key):
                            setattr(row, key, val)
                    row.updated_at = now
                    await db.commit()
                    await db.refresh(row)
                    cands = await self.list_candidates(job_id, org_id=org_id, limit=500, db=db)
                    return _format_job(_row_to_job_dict(row), candidates=cands)
            except Exception as exc:
                logger.warning("İlan DB güncelleme atlandı: %s", exc)
                try:
                    await db.rollback()
                except Exception:
                    pass

        async with self._lock:
            rec = self._jobs.get(existing["id"])
            if rec is None:
                raise JobError(status_code=status.HTTP_404_NOT_FOUND, detail="İlan bulunamadı.")
            for key, val in updates.items():
                if val is not None and key in rec:
                    rec[key] = val
            rec["updated_at"] = now
            updated_copy = dict(rec)
        cands = await self.list_candidates(job_id, org_id=org_id, limit=500, db=db)
        return _format_job(updated_copy, candidates=cands)

    async def delete_job(
        self,
        job_id: str,
        *,
        org_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        existing = await self._load_job_raw(job_id, org_id=org_id, db=db)

        if db is not None and is_db_online():
            try:
                jid = uuid.UUID(existing["id"])
                row = (
                    await db.execute(select(JobPosting).where(JobPosting.id == jid))
                ).scalar_one_or_none()
                if row is not None:
                    await db.delete(row)
                    await db.commit()
                    return {"deleted": True, "job_id": existing["id"]}
            except Exception as exc:
                logger.warning("İlan DB silme atlandı: %s", exc)
                try:
                    await db.rollback()
                except Exception:
                    pass

        async with self._lock:
            self._jobs.pop(existing["id"], None)
            to_delete = [
                cid for cid, c in self._candidates.items() if c["job_id"] == existing["id"]
            ]
            for cid in to_delete:
                del self._candidates[cid]
        return {"deleted": True, "job_id": existing["id"]}

    async def add_candidate(
        self,
        job_id: str,
        *,
        full_name: str,
        email: str,
        phone: Optional[str] = None,
        source: str = "manual",
        stage: str = "new",
        detected_skills: Optional[List[str]] = None,
        cv_filename: Optional[str] = None,
        cv_summary: Optional[str] = None,
        notes: Optional[str] = None,
        org_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        job = await self._load_job_raw(job_id, org_id=org_id, db=db)
        try:
            norm_email = normalize_email(email)
        except AuthError as exc:
            raise JobError(status_code=exc.status_code, detail=exc.detail, code=exc.code) from exc

        clean_name = (full_name or "").strip()
        if len(clean_name) < 2:
            raise JobError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Aday adı en az 2 karakter olmalıdır.",
            )
        norm_stage = _normalize_candidate_stage(stage)
        norm_source = source if source in VALID_CANDIDATE_SOURCES else "manual"
        clean_skills = _clean_string_list(detected_skills)
        match_score = _compute_candidate_match_score(
            job_description=job["description"],
            job_title=job["title"],
            required_skills=list(job.get("required_skills") or []),
            candidate_skills=clean_skills,
            cv_text_hints=cv_summary or "",
        )
        now = utc_now()
        cand_uuid = uuid.uuid4()
        effective_org = job.get("org_id") or org_id
        job_uuid = uuid.UUID(job["id"])
        org_uuid = _try_uuid(effective_org)

        if db is not None and is_db_online():
            try:
                dup = (
                    await db.execute(
                        select(CandidateApplication.id).where(
                            CandidateApplication.job_id == job_uuid,
                            CandidateApplication.email == norm_email,
                        )
                    )
                ).scalar_one_or_none()
                if dup is not None:
                    raise JobError(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Bu e-posta adresi bu pozisyona zaten eklenmiş.",
                        code="duplicate_candidate",
                    )
                row = CandidateApplication(
                    id=cand_uuid,
                    job_id=job_uuid,
                    org_id=org_uuid,
                    session_id=None,
                    full_name=clean_name,
                    email=norm_email,
                    phone=(phone or "").strip() or None,
                    source=norm_source,
                    stage=norm_stage,
                    detected_skills=clean_skills,
                    cv_match_score=match_score,
                    cv_filename=(cv_filename or "").strip() or None,
                    cv_summary=(cv_summary or "").strip() or None,
                    notes=(notes or "").strip() or None,
                    created_at=now,
                    updated_at=now,
                )
                db.add(row)
                await db.commit()
                await db.refresh(row)
                return _format_candidate(_row_to_candidate_dict(row))
            except JobError:
                raise
            except Exception as exc:
                logger.warning("Aday DB kaydı atlandı: %s", exc)
                try:
                    await db.rollback()
                except Exception:
                    pass

        async with self._lock:
            for existing in self._candidates.values():
                if existing["job_id"] == job["id"] and existing["email"] == norm_email:
                    raise JobError(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Bu e-posta adresi bu pozisyona zaten eklenmiş.",
                        code="duplicate_candidate",
                    )
            rec = {
                "id": str(cand_uuid),
                "job_id": job["id"],
                "org_id": str(org_uuid) if org_uuid else None,
                "session_id": None,
                "full_name": clean_name,
                "email": norm_email,
                "phone": (phone or "").strip() or None,
                "source": norm_source,
                "stage": norm_stage,
                "detected_skills": clean_skills,
                "cv_match_score": match_score,
                "cv_filename": (cv_filename or "").strip() or None,
                "cv_summary": (cv_summary or "").strip() or None,
                "notes": (notes or "").strip() or None,
                "created_at": now,
                "updated_at": now,
            }
            self._candidates[rec["id"]] = rec
        return _format_candidate(rec)

    async def list_candidates(
        self,
        job_id: str,
        *,
        org_id: Optional[str] = None,
        stage: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 200,
        db: Optional[AsyncSession] = None,
    ) -> List[Dict[str, Any]]:
        job = await self._load_job_raw(job_id, org_id=org_id, db=db)
        norm_stage = _normalize_candidate_stage(stage) if stage else None
        q = (search or "").strip().lower()

        if db is not None and is_db_online():
            try:
                stmt = select(CandidateApplication).where(
                    CandidateApplication.job_id == uuid.UUID(job["id"])
                )
                if norm_stage:
                    stmt = stmt.where(CandidateApplication.stage == norm_stage)
                stmt = stmt.order_by(desc(CandidateApplication.created_at)).limit(limit)
                rows = (await db.execute(stmt)).scalars().all()
                items = [_format_candidate(_row_to_candidate_dict(r)) for r in rows]
                if q:
                    items = [
                        c
                        for c in items
                        if q in c["full_name"].lower()
                        or q in c["email"].lower()
                        or any(q in s.lower() for s in c["detected_skills"])
                    ]
                return items
            except Exception as exc:
                logger.warning("Aday listesi DB okuma atlandı: %s", exc)

        async with self._lock:
            cands = [c for c in self._candidates.values() if c["job_id"] == job["id"]]
        if norm_stage:
            cands = [c for c in cands if c["stage"] == norm_stage]
        if q:
            cands = [
                c
                for c in cands
                if q in c["full_name"].lower()
                or q in c["email"].lower()
                or any(q in s.lower() for s in (c.get("detected_skills") or []))
            ]
        cands.sort(key=lambda c: c["created_at"], reverse=True)
        return [_format_candidate(c) for c in cands[:limit]]

    async def update_candidate(
        self,
        job_id: str,
        candidate_id: str,
        *,
        org_id: Optional[str] = None,
        stage: Optional[str] = None,
        notes: Optional[str] = None,
        session_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        job = await self._load_job_raw(job_id, org_id=org_id, db=db)
        cid = _try_uuid(candidate_id)
        if cid is None:
            raise JobError(status_code=status.HTTP_400_BAD_REQUEST, detail="Geçersiz candidate_id.")
        norm_stage = _normalize_candidate_stage(stage) if stage is not None else None
        sess_uuid = _try_uuid(session_id) if session_id is not None else None
        now = utc_now()

        if db is not None and is_db_online():
            try:
                row = (
                    await db.execute(
                        select(CandidateApplication).where(
                            CandidateApplication.id == cid,
                            CandidateApplication.job_id == uuid.UUID(job["id"]),
                        )
                    )
                ).scalar_one_or_none()
                if row is None:
                    raise JobError(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail="Aday başvurusu bulunamadı.",
                    )
                if norm_stage is not None:
                    row.stage = norm_stage
                if notes is not None:
                    row.notes = notes.strip() or None
                if sess_uuid is not None:
                    row.session_id = sess_uuid
                row.updated_at = now
                await db.commit()
                await db.refresh(row)
                return _format_candidate(_row_to_candidate_dict(row))
            except JobError:
                raise
            except Exception as exc:
                logger.warning("Aday DB güncelleme atlandı: %s", exc)
                try:
                    await db.rollback()
                except Exception:
                    pass

        async with self._lock:
            rec = self._candidates.get(str(cid))
            if rec is None or rec["job_id"] != job["id"]:
                raise JobError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Aday başvurusu bulunamadı.",
                )
            if norm_stage is not None:
                rec["stage"] = norm_stage
            if notes is not None:
                rec["notes"] = notes.strip() or None
            if sess_uuid is not None:
                rec["session_id"] = str(sess_uuid)
            rec["updated_at"] = now
            return _format_candidate(rec)

    async def import_candidates_csv(
        self,
        job_id: str,
        *,
        file_bytes: bytes,
        filename: str,
        org_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        job = await self._load_job_raw(job_id, org_id=org_id, db=db)
        rows = _parse_tabular_candidates(file_bytes, filename)
        imported: List[Dict[str, Any]] = []
        errors: List[Dict[str, Any]] = []
        skipped_duplicates = 0

        for idx, raw_row in enumerate(rows, start=2):
            mapped = _map_row_fields(raw_row)
            if not mapped["full_name"] or not mapped["email"]:
                errors.append(
                    {
                        "row": idx,
                        "reason": "Ad Soyad (`full_name`) ve E-posta (`email`) alanları zorunludur.",
                    }
                )
                continue
            try:
                cand = await self.add_candidate(
                    job["id"],
                    full_name=mapped["full_name"],
                    email=mapped["email"],
                    phone=mapped["phone"],
                    source="csv_import",
                    detected_skills=mapped["skills"],
                    notes=mapped["notes"],
                    org_id=org_id,
                    db=db,
                )
                imported.append(cand)
            except JobError as exc:
                if exc.code == "duplicate_candidate":
                    skipped_duplicates += 1
                else:
                    errors.append({"row": idx, "email": mapped["email"], "reason": exc.detail})

        return {
            "job_id": job["id"],
            "filename": filename,
            "total_rows": len(rows),
            "imported_count": len(imported),
            "skipped_duplicates": skipped_duplicates,
            "invalid_rows": len(errors),
            "imported": imported,
            "errors": errors,
        }

    async def upload_bulk_cvs(
        self,
        job_id: str,
        *,
        files: List[Tuple[str, bytes]],
        org_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        job = await self._load_job_raw(job_id, org_id=org_id, db=db)
        imported: List[Dict[str, Any]] = []
        errors: List[Dict[str, Any]] = []
        skipped_duplicates = 0

        for filename, pdf_bytes in files:
            clean_name = (filename or "resume.pdf").strip()
            if not clean_name.lower().endswith(".pdf"):
                errors.append({"filename": clean_name, "reason": "Yalnızca PDF dosyaları desteklenir."})
                continue
            try:
                pages = await extract_text_from_pdf_bytes(pdf_bytes)
                chunks = await chunk_resume_text(pages=pages, filename=clean_name)
                highlights = extract_candidate_highlights(
                    pages=pages,
                    chunks=chunks,
                    filename=clean_name,
                )
                full_text = "\n".join(p.text for p in pages)
                skills = _clean_string_list(
                    list(highlights.get("detected_skills") or [])
                    + extract_tech_keywords_extended(full_text)
                )
                cand_name, cand_email, cand_phone = _infer_candidate_identity_from_cv(
                    full_text, clean_name
                )
                summary = str(highlights.get("summary_preview") or full_text[:400]).strip()
                cand = await self.add_candidate(
                    job["id"],
                    full_name=cand_name,
                    email=cand_email,
                    phone=cand_phone,
                    source="cv_upload",
                    detected_skills=skills,
                    cv_filename=clean_name,
                    cv_summary=summary,
                    org_id=org_id,
                    db=db,
                )
                imported.append(cand)
            except JobError as exc:
                if exc.code == "duplicate_candidate":
                    skipped_duplicates += 1
                else:
                    errors.append({"filename": clean_name, "reason": exc.detail})
            except Exception as exc:
                errors.append({"filename": clean_name, "reason": str(exc)})

        return {
            "job_id": job["id"],
            "processed_count": len(files),
            "imported_count": len(imported),
            "skipped_duplicates": skipped_duplicates,
            "failed_count": len(errors),
            "candidates": imported,
            "errors": errors,
        }

    async def invite_candidate_for_job(
        self,
        job_id: str,
        candidate_id: str,
        *,
        org_id: Optional[str] = None,
        created_by_user_id: Optional[str] = None,
        expires_in_hours: Optional[float] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        job = await self._load_job_raw(job_id, org_id=org_id, db=db)
        cands = await self.list_candidates(job["id"], org_id=org_id, limit=500, db=db)
        candidate = next((c for c in cands if c["id"] == str(candidate_id)), None)
        if candidate is None:
            raise JobError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Bu pozisyonda belirtilen aday bulunamadı.",
                code="candidate_not_found",
            )

        effective_org = job.get("org_id") or org_id
        session_id = candidate.get("session_id") or str(uuid.uuid4())
        profile_payload: Dict[str, Any] = {
            "job_id": job["id"],
            "interview_preset": job["interview_preset"],
            "interviewer_persona": job["interviewer_persona"],
            "interview_language": job["language"],
            "duration_minutes": job["duration_minutes"],
            "coding_enabled": job["coding_enabled"],
            "passing_score": job["passing_score"],
            "mandatory_questions": list(job.get("mandatory_questions") or []),
            "detected_skills": list(candidate.get("detected_skills") or []),
            "job_description_text": job["description"],
        }
        if effective_org:
            profile_payload["org_id"] = effective_org

        await session_manager.get_or_create_session(
            session_id=session_id,
            candidate_name=candidate["full_name"],
            role_title=job["title"],
            candidate_profile=profile_payload,
            org_id=effective_org,
        )

        invite = await auth_service.create_invite(
            session_id=session_id,
            candidate_name=candidate["full_name"],
            candidate_email=candidate["email"],
            role_title=job["title"],
            expires_in_hours=expires_in_hours,
            created_by_user_id=created_by_user_id,
            org_id=effective_org,
            db=db,
        )
        updated_candidate = await self.update_candidate(
            job["id"],
            candidate["id"],
            org_id=org_id,
            stage="invited",
            session_id=session_id,
            db=db,
        )
        return {
            "candidate": updated_candidate,
            "invite": invite,
        }

    async def get_application_by_id(
        self,
        application_id: str,
        *,
        org_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        app_uuid = _try_uuid(application_id)
        if db is not None and is_db_online() and app_uuid is not None:
            try:
                stmt = select(CandidateApplication).where(CandidateApplication.id == app_uuid)
                row = (await db.execute(stmt)).scalar_one_or_none()
                if row is not None:
                    job = await self._load_job_raw(str(row.job_id), org_id=org_id, db=db)
                    return {
                        "id": str(row.id),
                        "job_id": str(row.job_id),
                        "job_title": job["title"],
                        "org_id": str(row.org_id) if row.org_id else job.get("org_id"),
                        "full_name": row.full_name,
                        "email": row.email,
                        "phone": row.phone,
                        "source": row.source,
                        "stage": row.stage,
                        "match_score": getattr(row, "jd_match_score", None),
                        "session_id": str(row.session_id) if row.session_id else None,
                        "notes": row.notes,
                        "updated_at": _ensure_utc(row.updated_at).isoformat() if row.updated_at else None,
                    }
            except JobError:
                raise
            except Exception as exc:
                logger.warning("Başvuru DB okuma hatası (%s): %s", application_id, exc)

        rec = self._candidates.get(str(application_id))
        if rec is None:
            raise JobError(status_code=404, detail="Aday başvurusu bulunamadı.")
        job = await self._load_job_raw(rec["job_id"], org_id=org_id, db=db)
        return {**dict(rec), "job_title": job["title"]}

    async def update_application_stage(
        self,
        application_id: str,
        *,
        stage: str,
        notes: Optional[str] = None,
        org_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        app_rec = await self.get_application_by_id(application_id, org_id=org_id, db=db)
        updated = await self.update_candidate(
            app_rec["job_id"],
            app_rec["id"],
            org_id=org_id,
            stage=stage,
            notes=notes,
            db=db,
        )
        return {**updated, "job_title": app_rec.get("job_title")}

    async def bulk_update_application_stages(
        self,
        application_ids: List[str],
        *,
        stage: str,
        org_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        norm_stage = _normalize_candidate_stage(stage)
        updated_items: List[Dict[str, Any]] = []
        skipped: List[str] = []
        for aid in application_ids:
            try:
                updated_items.append(
                    await self.update_application_stage(
                        aid, stage=norm_stage, org_id=org_id, db=db
                    )
                )
            except JobError:
                skipped.append(aid)
        return {
            "stage": norm_stage,
            "updated_count": len(updated_items),
            "skipped_ids": skipped,
            "applications": updated_items,
        }

    async def list_pipeline_applications(
        self,
        *,
        org_id: Optional[str] = None,
        job_id: Optional[str] = None,
        stage: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        stages_order = [
            "new",
            "invited",
            "interviewed",
            "in_review",
            "shortlisted",
            "second_round",
            "rejected",
            "hired",
        ]
        norm_filter_stage = _normalize_candidate_stage(stage) if stage else None
        jobs = await self.list_jobs(org_id=org_id, db=db)
        if job_id:
            jobs = [j for j in jobs if str(j["id"]) == str(job_id)]
        items: List[Dict[str, Any]] = []
        for job in jobs:
            cands = await self.list_candidates(job["id"], org_id=org_id, db=db)
            for c in cands:
                if norm_filter_stage and c.get("stage") != norm_filter_stage:
                    continue
                items.append({**c, "job_title": job["title"]})
        columns: Dict[str, List[Dict[str, Any]]] = {st: [] for st in stages_order}
        for item in items:
            st = item.get("stage") if item.get("stage") in columns else "new"
            columns[st].append(item)
        return {
            "stages_order": stages_order,
            "columns": columns,
            "items": items,
            "total": len(items),
        }


job_service = JobService()
