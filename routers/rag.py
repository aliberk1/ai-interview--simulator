import logging
import uuid
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from config import settings
from db.models import InterviewSession
from db.rag import generate_query_embedding, list_session_document_chunks, retrieve_relevant_chunks, store_document_chunk, store_document_chunks_batch
from db.session import get_db_session
from services.auth_service import ensure_session_org_access, get_current_user_optional
from services.preset_and_jd_service import compute_cv_jd_gap_analysis, extract_tech_keywords_extended
from services.resume_service import chunk_resume_text, extract_candidate_highlights, extract_text_from_pdf_bytes
from services.session_manager import session_manager
from schemas.interview import IngestDocumentRequest, RagSearchRequest, ResumeChunkPreview, ResumeUploadResponse

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/interviews", tags=["interviews"])


def _parse_org_uuid(raw_org_id: Optional[str]) -> Optional[uuid.UUID]:
    if not raw_org_id:
        return None
    try:
        return uuid.UUID(str(raw_org_id))
    except ValueError:
        return None


@router.post(
    "/{session_id}/documents",
    status_code=status.HTTP_201_CREATED,
    summary="Mülakat oturumu için pgvector RAG doküman parçası ekler",
)
async def add_session_document(
    session_id: str,
    payload: IngestDocumentRequest,
    db: AsyncSession = Depends(get_db_session),
    current_user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
) -> Dict[str, Any]:
    try:
        session_uuid = uuid.UUID(session_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Geçersiz session_id UUID formatı.",
        ) from exc

    effective_org_id = await ensure_session_org_access(session_id, current_user)
    chunk = await store_document_chunk(
        db=db,
        content=payload.content,
        session_id=session_uuid,
        source_type=payload.source_type,
        metadata_json=payload.metadata,
        org_id=_parse_org_uuid(effective_org_id),
    )
    return {
        "id": str(chunk.id),
        "session_id": session_id,
        "source_type": chunk.source_type,
    }


@router.get(
    "/{session_id}/documents",
    summary="Oturuma ait pgvector tablosundaki tüm doküman/CV parçalarını listeler",
)
async def get_session_documents(
    session_id: str,
    source_type: Optional[str] = Query(default=None),
    db: AsyncSession = Depends(get_db_session),
    current_user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
) -> Dict[str, Any]:
    try:
        session_uuid = uuid.UUID(session_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Geçersiz session_id UUID formatı.",
        ) from exc

    effective_org_id = await ensure_session_org_access(session_id, current_user)
    chunks = await list_session_document_chunks(
        db=db,
        session_id=session_uuid,
        source_type=source_type,
        org_id=_parse_org_uuid(effective_org_id),
    )
    return {
        "session_id": session_id,
        "total_chunks": len(chunks),
        "chunks": chunks,
    }


@router.post(
    "/{session_id}/resume/upload",
    response_model=ResumeUploadResponse,
    status_code=status.HTTP_201_CREATED,
    summary="PDF formatında özgeçmiş (CV) yükler, anlamlı parçalara böler ve pgvector'e kaydeder",
)
async def upload_candidate_resume_pdf(
    session_id: str,
    file: UploadFile = File(..., description="Yüklenecek PDF özgeçmiş dosyası"),
    chunk_size: int = Form(default=settings.CHUNK_SIZE, ge=150, le=4000),
    chunk_overlap: int = Form(default=settings.CHUNK_OVERLAP, ge=0, le=1000),
    replace_existing: bool = Form(default=True),
    db: AsyncSession = Depends(get_db_session),
    current_user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
) -> ResumeUploadResponse:
    """
    Adayın PDF özgeçmişini asenkron olarak okur, bölüm başlıklarına (`Experience`, `Skills`, `Projects`, `Education`)
    duyarlı semantik parçalara (`ResumeChunk`) ayırır, vektör embedding'lerini üreterek `pgvector` veritabanına
    toplu (`batch`) kaydeder ve LangGraph `candidate_profile` durumunu günceller.
    """
    try:
        session_uuid = uuid.UUID(session_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Geçersiz session_id UUID formatı.",
        ) from exc

    effective_org_id = await ensure_session_org_access(session_id, current_user)
    org_uuid = _parse_org_uuid(effective_org_id)

    filename = (file.filename or "resume.pdf").strip()
    content_type = (file.content_type or "").lower()
    if not filename.lower().endswith(".pdf") and content_type not in (
        "application/pdf",
        "application/x-pdf",
        "binary/octet-stream",
        "application/octet-stream",
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Sadece PDF (.pdf) formatındaki özgeçmiş dosyaları desteklenmektedir.",
        )

    max_bytes = settings.MAX_RESUME_FILE_SIZE_MB * 1024 * 1024
    pdf_bytes = await file.read(max_bytes + 1)
    if len(pdf_bytes) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"PDF dosya boyutu maksimum sınırı ({settings.MAX_RESUME_FILE_SIZE_MB} MB) aşıyor.",
        )

    try:
        pages = await extract_text_from_pdf_bytes(pdf_bytes)
        resume_chunks = await chunk_resume_text(
            pages=pages,
            filename=filename,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.exception("PDF ayrıştırma hatası: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"PDF özgeçmiş işlenirken hata oluştu: {exc}",
        ) from exc

    if not resume_chunks:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="PDF içerisinden anlamlı metin parçası (chunk) üretilemedi.",
        )

    highlights = extract_candidate_highlights(
        pages=pages,
        chunks=resume_chunks,
        filename=filename,
    )

    # Aktif bellek içi LangGraph oturumunun candidate_profile durumunu zenginleştir
    ctx = await session_manager.get_or_create_session(
        session_id=session_id,
        org_id=effective_org_id,
    )
    recomputed_gap: Optional[Dict[str, Any]] = None
    full_cv_text = "\n".join(p.text for p in pages)
    extended_cv_skills = extract_tech_keywords_extended(full_cv_text)
    merged_skills = list(highlights["detected_skills"])
    for sk in extended_cv_skills:
        if sk.lower() not in {s.lower() for s in merged_skills}:
            merged_skills.append(sk)
    highlights["detected_skills"] = merged_skills

    async with ctx.lock:
        existing_profile = dict(ctx.state.get("candidate_profile") or {})
        existing_profile.update(highlights)
        jd_analysis = existing_profile.get("jd_analysis")
        if isinstance(jd_analysis, dict) and jd_analysis.get("raw_text"):
            recomputed_gap = compute_cv_jd_gap_analysis(
                cv_skills=merged_skills,
                jd_analysis=jd_analysis,
                cv_text_hints=full_cv_text,
            )
            existing_profile["jd_gap_analysis"] = recomputed_gap
        ctx.state["candidate_profile"] = existing_profile

    stored_records = []
    try:
        # Oturum kaydı veritabanında yoksa FK hatası almamak için oluştur veya güncelle
        stmt = select(InterviewSession).where(InterviewSession.id == session_uuid)
        result = await db.execute(stmt)
        db_session = result.scalar_one_or_none()
        if db_session is None:
            db_session = InterviewSession(
                id=session_uuid,
                org_id=org_uuid,
                candidate_name=ctx.state.get("candidate_name", "Aday"),
                role_title=ctx.state.get("role_title", "Senior Backend Developer"),
                current_stage=ctx.state.get("current_stage", "introduction"),
                state_snapshot={
                    "candidate_profile": ctx.state.get("candidate_profile", {}),
                    "turn_count": ctx.state.get("turn_count", 0),
                },
            )
            db.add(db_session)
            await db.flush()
        else:
            if org_uuid is not None and db_session.org_id is None:
                db_session.org_id = org_uuid
            snapshot = dict(db_session.state_snapshot or {})
            snapshot["candidate_profile"] = ctx.state.get("candidate_profile", {})
            db_session.state_snapshot = snapshot

        stored_records = await store_document_chunks_batch(
            db=db,
            chunks=[c.to_dict() for c in resume_chunks],
            session_id=session_uuid,
            source_type="resume",
            replace_existing_source=replace_existing,
            org_id=org_uuid,
        )
    except Exception as exc:
        logger.warning(
            "pgvector veritabanına toplu özgeçmiş kaydı yapılamadı (bellek içi profil güncellendi): %s",
            exc,
        )

    previews: List[ResumeChunkPreview] = []
    for idx, r_chunk in enumerate(resume_chunks[:10]):
        db_id = str(stored_records[idx].id) if idx < len(stored_records) else None
        previews.append(
            ResumeChunkPreview(
                id=db_id,
                chunk_index=r_chunk.chunk_index,
                section=r_chunk.section,
                page_number=r_chunk.page_number,
                char_count=len(r_chunk.raw_text),
                detected_keywords=r_chunk.metadata_json.get("detected_keywords", []),
                content_preview=r_chunk.content[:240],
            )
        )

    if recomputed_gap is not None:
        await session_manager.send_json_safe(
            session_id,
            {
                "type": "jd_gap_updated",
                "session_id": session_id,
                "gap_analysis": recomputed_gap,
            },
        )
    await session_manager.persist_session_snapshot(session_id=session_id)

    return ResumeUploadResponse(
        session_id=session_id,
        filename=filename,
        page_count=len(pages),
        chunks_stored=len(stored_records) if stored_records else len(resume_chunks),
        detected_sections=highlights["detected_sections"],
        detected_skills=highlights["detected_skills"],
        candidate_profile_updated=True,
        chunk_previews=previews,
        jd_gap_analysis=recomputed_gap,
    )


@router.post(
    "/{session_id}/rag/search",
    summary="Yüklenen özgeçmiş ve dokümanlarda hibrit vektör ve tam metin araması yapar",
)
async def search_session_rag_chunks(
    session_id: str,
    payload: RagSearchRequest,
    db: AsyncSession = Depends(get_db_session),
    current_user: Optional[Dict[str, Any]] = Depends(get_current_user_optional),
) -> Dict[str, Any]:
    try:
        session_uuid = uuid.UUID(session_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Geçersiz session_id UUID formatı.",
        ) from exc

    effective_org_id = await ensure_session_org_access(session_id, current_user)
    query_embedding = await generate_query_embedding(payload.query)
    matches = await retrieve_relevant_chunks(
        db=db,
        query_embedding=query_embedding,
        query_text=payload.query,
        session_id=session_uuid,
        source_type=payload.source_type,
        section=payload.section,
        top_k=payload.top_k,
        max_cosine_distance=payload.max_cosine_distance,
        org_id=_parse_org_uuid(effective_org_id),
    )

    return {
        "session_id": session_id,
        "query": payload.query,
        "top_k": payload.top_k,
        "source_type": payload.source_type,
        "section": payload.section,
        "results_count": len(matches),
        "results": matches,
    }
