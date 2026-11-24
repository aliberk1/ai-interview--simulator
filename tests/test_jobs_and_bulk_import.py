"""P-04: İş İlanı / Pozisyon Yönetimi, Tekil/CSV/Excel Toplu Aday İçe Aktarma,
Çoklu PDF CV Ayrıştırma ve Multi-Tenant İzolasyon regresyon test paketi."""

from __future__ import annotations

import io
import sys
import uuid
import zipfile
from pathlib import Path
from typing import List

from fastapi.testclient import TestClient

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from db.models import CandidateApplication, JobPosting
from main import app
from services.auth_service import auth_service
from services.job_service import job_service


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _build_minimal_pdf(lines: List[str]) -> bytes:
    """pypdf tarafından güvenle okunabilen yalın tek sayfalık PDF üretir."""
    escaped = [
        line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        for line in lines
    ]
    text_cmds = ["BT", "/F1 12 Tf", "50 760 Td", "16 TL"]
    for idx, line in enumerate(escaped):
        if idx == 0:
            text_cmds.append(f"({line}) Tj")
        else:
            text_cmds.append(f"T* ({line}) Tj")
    text_cmds.append("ET")
    stream_bytes = "\n".join(text_cmds).encode("latin-1", errors="ignore")

    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"\nendstream\nendobj\n"
        ),
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(out.tell())
        out.write(obj)
    xref_pos = out.tell()
    out.write(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    out.write(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.write(f"{off:010d} 00000 n \n".encode("ascii"))
    out.write(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return out.getvalue()


def _build_minimal_xlsx(rows: List[List[str]]) -> bytes:
    """Harici kütüphane olmadan geçerli bir `.xlsx` dosyası üretir."""
    buf = io.BytesIO()
    row_xml_parts: List[str] = []
    for r_idx, row in enumerate(rows, start=1):
        cells = "".join(
            f'<c t="inlineStr"><is><t>{val}</t></is></c>' for val in row
        )
        row_xml_parts.append(f'<row r="{r_idx}">{cells}</row>')
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{''.join(row_xml_parts)}</sheetData></worksheet>"
    )
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml.encode("utf-8"))
    return buf.getvalue()


def _register_company(client: TestClient, name: str) -> dict:
    res = client.post(
        "/api/v1/auth/register",
        json={
            "email": f"hr-{uuid.uuid4().hex[:8]}@{name.lower().replace(' ', '')}.io",
            "password": "StrongPassword123!",
            "role": "recruiter",
            "full_name": f"{name} HR",
            "organization_name": name,
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def test_job_posting_and_candidate_application_orm_schema() -> None:
    job_cols = set(JobPosting.__table__.columns.keys())
    assert {
        "id",
        "org_id",
        "title",
        "description",
        "status",
        "interview_preset",
        "interviewer_persona",
        "language",
        "duration_minutes",
        "coding_enabled",
        "passing_score",
        "mandatory_questions",
        "required_skills",
    } <= job_cols

    cand_cols = set(CandidateApplication.__table__.columns.keys())
    assert {
        "id",
        "job_id",
        "org_id",
        "session_id",
        "full_name",
        "email",
        "source",
        "stage",
        "detected_skills",
        "cv_match_score",
    } <= cand_cols
    constraint_names = {c.name for c in CandidateApplication.__table__.constraints if c.name}
    assert "uq_candidate_applications_job_email" in constraint_names


def test_job_crud_single_candidate_and_invite_flow() -> None:
    auth_service.reset_in_memory_state()
    job_service.reset_in_memory_state()
    client = TestClient(app)

    org = _register_company(client, "Acme Tech")
    token = org["access_token"]

    # İlan oluşturma
    create_res = client.post(
        "/api/v1/jobs",
        json={
            "title": "Senior Backend Engineer",
            "department": "Platform",
            "location": "Istanbul / Remote",
            "description": (
                "Requirements: Python, FastAPI, PostgreSQL, Redis, Docker, Kubernetes. "
                "Nice to have: LangGraph, pgvector."
            ),
            "language": "tr",
            "duration_minutes": 45,
            "coding_enabled": True,
            "passing_score": 75,
            "mandatory_questions": [
                "Yüksek trafikli PostgreSQL tablolarında indeksleme stratejinizi anlatın."
            ],
        },
        headers=_auth_header(token),
    )
    assert create_res.status_code == 201, create_res.text
    job = create_res.json()
    job_id = job["id"]
    assert job["org_id"] == org["organization"]["id"]
    assert job["duration_minutes"] == 45
    assert job["passing_score"] == 75
    assert "Python" in job["required_skills"]
    assert len(job["mandatory_questions"]) == 1

    # Güncelleme
    upd_res = client.patch(
        f"/api/v1/jobs/{job_id}",
        json={"passing_score": 80, "status": "paused"},
        headers=_auth_header(token),
    )
    assert upd_res.status_code == 200
    assert upd_res.json()["passing_score"] == 80
    assert upd_res.json()["status"] == "paused"

    # Tekil aday ekleme
    cand_res = client.post(
        f"/api/v1/jobs/{job_id}/candidates",
        json={
            "full_name": "Zeynep Kaya",
            "email": "zeynep.kaya@example.com",
            "phone": "+90 555 111 2233",
            "detected_skills": ["Python", "FastAPI", "PostgreSQL", "Docker"],
            "notes": "Güçlü backend geçmişi",
        },
        headers=_auth_header(token),
    )
    assert cand_res.status_code == 201, cand_res.text
    cand = cand_res.json()
    assert cand["source"] == "manual"
    assert cand["stage"] == "new"
    assert isinstance(cand["cv_match_score"], int) and cand["cv_match_score"] > 0

    # Aynı e-posta ile mükerrer ekleme -> 409 Conflict
    dup_res = client.post(
        f"/api/v1/jobs/{job_id}/candidates",
        json={"full_name": "Zeynep K.", "email": "ZEYNEP.KAYA@example.com"},
        headers=_auth_header(token),
    )
    assert dup_res.status_code == 409

    # Aday için tek kullanımlık mülakat davet linki üret
    inv_res = client.post(
        f"/api/v1/jobs/{job_id}/candidates/{cand['id']}/invite",
        json={"expires_in_hours": 48},
        headers=_auth_header(token),
    )
    assert inv_res.status_code == 201, inv_res.text
    inv_body = inv_res.json()
    assert inv_body["candidate"]["stage"] == "invited"
    assert inv_body["candidate"]["session_id"] == inv_body["invite"]["session_id"]
    assert inv_body["invite"]["token"]

    # Aday aşaması güncelleme
    stage_res = client.patch(
        f"/api/v1/jobs/{job_id}/candidates/{cand['id']}",
        json={"stage": "shortlisted", "notes": "Teknik puanı yüksek"},
        headers=_auth_header(token),
    )
    assert stage_res.status_code == 200
    assert stage_res.json()["stage"] == "shortlisted"

    # Silme
    del_res = client.delete(f"/api/v1/jobs/{job_id}", headers=_auth_header(token))
    assert del_res.status_code == 200
    assert client.get(f"/api/v1/jobs/{job_id}", headers=_auth_header(token)).status_code == 404


def test_bulk_csv_xlsx_and_multi_pdf_cv_import() -> None:
    auth_service.reset_in_memory_state()
    job_service.reset_in_memory_state()
    client = TestClient(app)

    org = _register_company(client, "Nova Hiring")
    token = org["access_token"]

    job = client.post(
        "/api/v1/jobs",
        json={
            "title": "AI & Backend Systems Engineer",
            "description": "Requirements: Python, FastAPI, PostgreSQL, Docker, Kubernetes, LangGraph.",
        },
        headers=_auth_header(token),
    ).json()
    job_id = job["id"]

    # 1) Türkçe Excel noktalı virgül + UTF-8 BOM CSV toplu yükleme (mükerrer ve hatalı satır dahil)
    csv_text = (
        "\ufeffAd Soyad;E-posta;Telefon;Yetkinlikler;Notlar\n"
        "Ali Veli;ali.veli@example.com;+905321234567;Python, FastAPI, Docker;Referanslı\n"
        "Ayşe Demir;ayse.demir@example.com;+905331234567;PostgreSQL, Kubernetes;\n"
        "Ali Tekrar;ali.veli@example.com;;Python;Duplicate olmalı\n"
        "Eksik Mail;;+905301112233;Python;Geçersiz satır\n"
    ).encode("utf-8")

    csv_res = client.post(
        f"/api/v1/jobs/{job_id}/candidates/import-csv",
        files={"file": ("adaylar.csv", csv_text, "text/csv")},
        headers=_auth_header(token),
    )
    assert csv_res.status_code == 200, csv_res.text
    csv_body = csv_res.json()
    assert csv_body["total_rows"] == 4
    assert csv_body["imported_count"] == 2
    assert csv_body["skipped_duplicates"] == 1
    assert csv_body["invalid_rows"] == 1

    # 2) Excel (.xlsx) toplu yükleme
    xlsx_bytes = _build_minimal_xlsx(
        [
            ["full_name", "email", "skills"],
            ["Caner Yilmaz", "caner.yilmaz@example.com", "Python, FastAPI, LangGraph"],
        ]
    )
    xlsx_res = client.post(
        f"/api/v1/jobs/{job_id}/candidates/import-csv",
        files={
            "file": (
                "candidates.xlsx",
                xlsx_bytes,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
        headers=_auth_header(token),
    )
    assert xlsx_res.status_code == 200, xlsx_res.text
    assert xlsx_res.json()["imported_count"] == 1

    # 3) Çoklu PDF CV yükleme ile otomatik ad, e-posta, yetkinlik ve uyum puanı ayrıştırma
    pdf1 = _build_minimal_pdf(
        [
            "Mehmet Arslan",
            "mehmet.arslan@devmail.com | +90 532 999 8877",
            "Skills",
            "Python, FastAPI, PostgreSQL, Docker, Kubernetes, LangGraph",
            "Experience",
            "Senior Backend Engineer building distributed APIs",
        ]
    )
    pdf2 = _build_minimal_pdf(
        [
            "Elif Sahin",
            "elif.sahin@devmail.com",
            "Skills",
            "Python, FastAPI, Redis, PostgreSQL",
        ]
    )
    cv_res = client.post(
        f"/api/v1/jobs/{job_id}/candidates/upload-cvs",
        files=[
            ("files", ("Mehmet_Arslan_CV.pdf", pdf1, "application/pdf")),
            ("files", ("Elif_Sahin_CV.pdf", pdf2, "application/pdf")),
        ],
        headers=_auth_header(token),
    )
    assert cv_res.status_code == 200, cv_res.text
    cv_body = cv_res.json()
    assert cv_body["processed_count"] == 2
    assert cv_body["imported_count"] == 2
    assert cv_body["failed_count"] == 0

    by_email = {c["email"]: c for c in cv_body["candidates"]}
    assert "mehmet.arslan@devmail.com" in by_email
    assert by_email["mehmet.arslan@devmail.com"]["full_name"] == "Mehmet Arslan"
    assert "FastAPI" in by_email["mehmet.arslan@devmail.com"]["detected_skills"]
    assert by_email["mehmet.arslan@devmail.com"]["cv_match_score"] is not None
    assert by_email["mehmet.arslan@devmail.com"]["source"] == "cv_upload"
    assert "elif.sahin@devmail.com" in by_email

    # Toplam havuz: 2 CSV + 1 XLSX + 2 PDF = 5 aday
    pool = client.get(f"/api/v1/jobs/{job_id}/candidates", headers=_auth_header(token)).json()
    assert pool["total"] == 5


def test_jobs_multi_tenant_isolation_and_viewer_rbac() -> None:
    auth_service.reset_in_memory_state()
    job_service.reset_in_memory_state()
    client = TestClient(app)

    org_a = _register_company(client, "Alpha Jobs")
    org_b = _register_company(client, "Beta Jobs")
    token_a = org_a["access_token"]
    token_b = org_b["access_token"]

    job_a = client.post(
        "/api/v1/jobs",
        json={
            "title": "Alpha Gizli Pozisyon",
            "description": "Requirements: Python, FastAPI, PostgreSQL.",
        },
        headers=_auth_header(token_a),
    ).json()
    job_a_id = job_a["id"]

    # Şirket B, Şirket A'nın ilanını listeleyemez veya doğrudan erişemez
    list_b = client.get("/api/v1/jobs", headers=_auth_header(token_b)).json()
    assert all(j["id"] != job_a_id for j in list_b["jobs"])
    assert client.get(f"/api/v1/jobs/{job_a_id}", headers=_auth_header(token_b)).status_code == 403
    assert (
        client.get(f"/api/v1/jobs/{job_a_id}/candidates", headers=_auth_header(token_b)).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/v1/jobs/{job_a_id}",
            json={"title": "Hack"},
            headers=_auth_header(token_b),
        ).status_code
        == 403
    )
    assert client.delete(f"/api/v1/jobs/{job_a_id}", headers=_auth_header(token_b)).status_code == 403

    # Viewer rolündeki ekip üyesi ilanları görebilir ama yeni ilan açamaz (403)
    viewer_email = f"viewer-{uuid.uuid4().hex[:6]}@alphajobs.io"
    inv = client.post(
        "/api/v1/orgs/members/invite",
        json={"email": viewer_email, "role": "viewer"},
        headers=_auth_header(token_a),
    ).json()
    viewer = client.post(
        "/api/v1/orgs/invites/accept",
        json={"token": inv["token"], "password": "ViewerPassword123!"},
    ).json()
    viewer_token = viewer["access_token"]

    assert client.get(f"/api/v1/jobs/{job_a_id}", headers=_auth_header(viewer_token)).status_code == 200
    assert (
        client.post(
            "/api/v1/jobs",
            json={"title": "Yetkisiz", "description": "Requirements: Python, FastAPI."},
            headers=_auth_header(viewer_token),
        ).status_code
        == 403
    )


def test_jobs_panel_ui_assets_are_served() -> None:
    client = TestClient(app)
    html = client.get("/").text
    assert 'id="jobsModal"' in html
    assert 'id="jobWizardForm"' in html
    assert 'id="jobCsvUploadInput"' in html
    assert 'id="jobMultiCvInput"' in html

    js_res = client.get("/frontend/js/jobs_panel.js")
    assert js_res.status_code == 200
    assert "initJobsPanel" in js_res.text
