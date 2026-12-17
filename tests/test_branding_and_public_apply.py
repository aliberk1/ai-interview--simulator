import io

import httpx

from main import app
from services.auth_service import auth_service
from services.branding_service import branding_service
from services.job_service import job_service


def _make_pdf_bytes(text: str) -> bytes:
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("ascii")
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        f"5 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream\nendobj\n",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(out.tell())
        out.write(obj)
    xref = out.tell()
    out.write(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.write(f"{off:010d} 00000 n \n".encode("ascii"))
    out.write(f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii"))
    return out.getvalue()


async def test_org_branding_and_public_career_apply():
    auth_service.reset_in_memory_state()
    job_service.reset_in_memory_state()
    branding_service.reset()

    import uuid

    suffix = uuid.uuid4().hex[:6]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        reg = await client.post(
            "/api/v1/auth/register",
            json={
                "email": f"hr-{suffix}@novatech.io",
                "password": "Password123!",
                "role": "recruiter",
                "full_name": "HR Lead",
                "organization_name": f"NovaTech {suffix}",
            },
        )
        assert reg.status_code == 201
        reg_body = reg.json()
        org = reg_body["organization"]
        headers = {"Authorization": f"Bearer {reg_body['access_token']}"}

        job_res = await client.post(
            "/api/v1/jobs",
            headers=headers,
            json={
                "title": "Senior Backend Developer",
                "description": "Python FastAPI PostgreSQL microservices role",
            },
        )
        assert job_res.status_code == 201
        job = job_res.json()

        bad = await client.put(
            "/api/v1/orgs/branding",
            headers=headers,
            json={"brand_color": "not-a-color"},
        )
        assert bad.status_code == 422

        upd = await client.put(
            "/api/v1/orgs/branding",
            headers=headers,
            json={
                "logo_url": "https://cdn.novatech.io/logo.png",
                "brand_color": "#0ea5e9",
                "welcome_message": "NovaTech AI Mülakat Portalına Hoş Geldiniz!",
                "company_name": "NovaTech",
            },
        )
        assert upd.status_code == 200
        assert upd.json()["brand_color"] == "#0ea5e9"

        pub_brand = await client.get(f"/api/v1/orgs/public/{org['slug']}/branding")
        assert pub_brand.status_code == 200
        assert pub_brand.json()["logo_url"] == "https://cdn.novatech.io/logo.png"

        page = await client.get(f"/apply/{org['slug']}/senior-backend-developer")
        assert page.status_code == 200
        assert "NovaTech AI Mülakat Portalına Hoş Geldiniz!" in page.text
        assert "#0ea5e9" in page.text
        assert "https://cdn.novatech.io/logo.png" in page.text

        # Rıza olmadan başvuru reddedilir
        no_consent = await client.post(
            f"/api/v1/public/apply/{org['slug']}/senior-backend-developer",
            data={"candidate_name": "Deniz Kaya", "candidate_email": "deniz@test.io", "consent": "false"},
        )
        assert no_consent.status_code == 422

        # Geçerli PDF CV ile herkese açık başvuru -> oturum + aday kaydı açılır
        pdf_bytes = _make_pdf_bytes("Deniz Kaya Senior Python FastAPI PostgreSQL Redis Docker")
        applied = await client.post(
            f"/api/v1/public/apply/{org['slug']}/senior-backend-developer",
            data={"candidate_name": "Deniz Kaya", "candidate_email": "deniz@test.io", "consent": "true"},
            files={"cv_file": ("deniz.pdf", pdf_bytes, "application/pdf")},
        )
        assert applied.status_code == 201
        body = applied.json()
        assert body["session_id"]
        assert body["application_id"]
        assert body["deletion_token"]
        assert "Python" in body["detected_skills"]
        assert f"org={org['slug']}" in body["redirect_url"]
        assert job["id"]
