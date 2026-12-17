from datetime import datetime, timedelta, timezone
import uuid

import httpx

from main import app
from services.review_service import review_service
from services.session_manager import session_manager


async def test_team_comments_human_override_and_shareable_report():
    review_service.reset()
    sid = f"sess-review-{uuid.uuid4().hex[:8]}"
    ctx = await session_manager.get_or_create_session(
        session_id=sid, candidate_name="Deniz Kaya", role_title="Senior Backend"
    )
    ctx.state["candidate_profile"]["evaluation_report"] = {
        "overall_score": 82,
        "hiring_recommendation": "Hire",
        "executive_summary": "Güçlü teknik temel.",
        "dimensions": {"technical_depth": {"score": 85}},
        "strengths": ["PostgreSQL"],
        "improvement_areas": ["Tracing"],
    }
    await session_manager.persist_session_snapshot(sid)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # Tur indeksli yorum + @mention
        c_res = await client.post(
            f"/api/v1/interviews/{sid}/comments",
            json={"turn_index": 2, "body": "@cto Redis mimarisi açıklaması çok netti."},
        )
        assert c_res.status_code == 201
        assert c_res.json()["mentions"] == ["cto"]
        assert c_res.json()["turn_index"] == 2

        # İnsan puanı ve karar düzeltmesi
        h_res = await client.put(
            f"/api/v1/interviews/{sid}/human-evaluation",
            json={
                "human_score": 90,
                "decision_override": "Strong Hire",
                "rationale": "Canlı sistem tasarımında beklenenden güçlü performans.",
            },
        )
        assert h_res.status_code == 200
        assert h_res.json()["human_score"] == 90

        # PIN korumalı ve sadece seçili bölümleri içeren paylaşım linki
        share_res = await client.post(
            f"/api/v1/interviews/{sid}/share-link",
            json={
                "allowed_sections": ["summary", "human_evaluation", "comments"],
                "expires_in_hours": 24,
                "pin": "4321",
            },
        )
        assert share_res.status_code == 201
        token = share_res.json()["token"]
        assert share_res.json()["pin_protected"] is True

        # PIN olmadan 401, yanlış PIN ile 403
        no_pin = await client.get(f"/api/v1/share/report/{token}")
        assert no_pin.status_code == 401
        bad_pin = await client.get(f"/api/v1/share/report/{token}", params={"pin": "0000"})
        assert bad_pin.status_code == 403

        # Doğru PIN ile yalnızca seçili bölümler döner (dimensions gizli!)
        ok_json = await client.get(f"/api/v1/share/report/{token}", params={"pin": "4321"})
        assert ok_json.status_code == 200
        data = ok_json.json()
        assert data["summary"]["overall_score"] == 82
        assert data["human_evaluation"]["decision_override"] == "Strong Hire"
        assert len(data["comments"]) == 1
        assert "dimensions" not in data

        ok_html = await client.get(f"/share/report/{token}", params={"pin": "4321"})
        assert ok_html.status_code == 200
        assert "Strong Hire" in ok_html.text
        assert "Redis mimarisi" in ok_html.text

        # Süresi dolmuş link 410 döner
        review_service._share_links[token]["expires_at"] = (
            datetime.now(timezone.utc) - timedelta(minutes=1)
        ).isoformat()
        expired = await client.get(f"/api/v1/share/report/{token}", params={"pin": "4321"})
        assert expired.status_code == 410
