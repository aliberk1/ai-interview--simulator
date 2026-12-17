import httpx

from main import app
from services.email_service import email_service
from services.job_service import job_service


async def test_ats_pipeline_stage_bulk_csv_and_decision_emails():
    job_service.reset_in_memory_state()
    email_service.reset_in_memory_state()

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        job_res = await client.post(
            "/api/v1/jobs",
            json={
                "title": "Staff Backend Engineer",
                "description": "Distributed systems, PostgreSQL, FastAPI",
            },
        )
        assert job_res.status_code == 201
        job = job_res.json()

        a1_res = await client.post(
            f"/api/v1/jobs/{job['id']}/candidates",
            json={"full_name": "Deniz Kaya", "email": "deniz@example.com", "stage": "interviewed"},
        )
        assert a1_res.status_code == 201
        a1 = a1_res.json()

        a2_res = await client.post(
            f"/api/v1/jobs/{job['id']}/candidates",
            json={"full_name": "Ece Demir", "email": "ece@example.com", "stage": "interviewed"},
        )
        assert a2_res.status_code == 201
        a2 = a2_res.json()

        # Tekli aşama güncelleme
        st = await client.patch(
            f"/api/v1/applications/{a1['id']}/stage",
            json={"stage": "shortlisted", "notes": "Sistem tasarımı çok güçlü"},
        )
        assert st.status_code == 200
        assert st.json()["stage"] == "shortlisted"

        # Kanban görünümü
        pipe = await client.get("/api/v1/applications/pipeline", params={"job_id": job["id"]})
        assert pipe.status_code == 200
        body = pipe.json()
        assert body["total"] == 2
        assert len(body["columns"]["shortlisted"]) == 1
        assert len(body["columns"]["new"]) == 1

        # 2. tur davet maili önizleme ve gönderim
        prev = await client.post(
            f"/api/v1/applications/{a1['id']}/decision-email",
            json={
                "decision": "second_round",
                "preview_only": True,
                "next_step_url": "https://cal.example.test/round2",
            },
        )
        assert prev.status_code == 200
        assert prev.json()["preview_only"] is True
        assert "2. Tur" in prev.json()["subject"]

        sent_r2 = await client.post(
            f"/api/v1/applications/{a1['id']}/decision-email",
            json={
                "decision": "second_round",
                "preview_only": False,
                "subject": prev.json()["subject"],
                "body": prev.json()["body"],
            },
        )
        assert sent_r2.status_code == 200
        assert sent_r2.json()["sent"] is True
        assert sent_r2.json()["application"]["stage"] == "second_round"

        # Yapıcı ret maili gönderimi
        sent_rej = await client.post(
            f"/api/v1/applications/{a2['id']}/decision-email",
            json={
                "decision": "reject",
                "preview_only": False,
                "constructive_feedback": "SQL indeksleme konusunu biraz daha derinleştirebilirsiniz.",
            },
        )
        assert sent_rej.status_code == 200
        assert sent_rej.json()["application"]["stage"] == "rejected"
        assert "SQL indeksleme" in sent_rej.json()["body"]

        # Toplu aşama güncelleme
        bulk = await client.post(
            "/api/v1/applications/bulk-stage",
            json={"application_ids": [a1["id"], a2["id"]], "stage": "in_review"},
        )
        assert bulk.status_code == 200
        assert bulk.json()["updated_count"] == 2

        # CSV dışa aktarma
        csv_res = await client.get("/api/v1/applications/export", params={"job_id": job["id"]})
        assert csv_res.status_code == 200
        assert "text/csv" in csv_res.headers["content-type"]
        assert "Deniz Kaya" in csv_res.text and "Ece Demir" in csv_res.text
