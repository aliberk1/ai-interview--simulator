import httpx

from main import app
from services.webhook_service import (
    WebhookService,
    verify_signature,
    webhook_service,
)


def test_org_usage_plan_limits_and_remaining_credits():
    svc = WebhookService()
    usage = svc.compute_org_usage(
        org_id="org-1",
        plan="starter",
        sessions=[
            {"overall_score": 84, "turn_count": 6, "liveavatar_minutes": 12.5},
            {"overall_score": 78, "turn_count": 5, "liveavatar_minutes": 7.5},
        ],
        active_jobs_count=2,
    )
    assert usage["plan"]["id"] == "starter"
    assert usage["completed_interviews_this_month"] == 2
    assert usage["remaining_interview_credits"] == 23
    assert usage["avatar_minutes_used"] == 20.0
    assert usage["remaining_avatar_minutes"] == 40.0
    assert usage["active_jobs_count"] == 2
    assert usage["active_jobs_limit"] == 3

    svc.set_org_plan("org-1", "pro")
    pro_usage = svc.compute_org_usage(
        org_id="org-1",
        plan="starter",
        sessions=[{"overall_score": 84, "turn_count": 6, "liveavatar_minutes": 10.0}],
        active_jobs_count=4,
    )
    assert pro_usage["plan"]["id"] == "pro"
    assert pro_usage["remaining_interview_credits"] == 199
    assert pro_usage["active_jobs_limit"] == 25


async def test_hmac_signed_webhook_delivery_with_retry():
    svc = WebhookService()
    ep = svc.add_endpoint(
        org_id="org-1",
        url="https://ats.example.test/hook",
        events=["interview.completed", "report.ready", "candidate.shortlisted"],
        secret="top-secret-key",
    )

    attempts = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(
            {
                "sig": request.headers.get("X-Webhook-Signature"),
                "event": request.headers.get("X-Webhook-Event"),
                "body": request.content,
            }
        )
        if len(attempts) == 1:
            return httpx.Response(502, text="bad gateway")
        return httpx.Response(200, json={"ok": True})

    transport = httpx.MockTransport(handler)
    results = await svc.dispatch_event(
        org_id="org-1",
        event_type="interview.completed",
        payload={"session_id": "s-1", "overall_score": 91},
        max_retries=3,
        backoff_base=0.0,
        transport=transport,
    )
    assert len(results) == 1
    rec = results[0]
    assert rec["delivered"] is True
    assert rec["attempts"] == 2
    assert rec["status_code"] == 200
    assert len(attempts) == 2
    assert attempts[1]["event"] == "interview.completed"
    assert verify_signature("top-secret-key", attempts[1]["body"], attempts[1]["sig"]) is True
    assert verify_signature("wrong-secret", attempts[1]["body"], attempts[1]["sig"]) is False

    deliveries = svc.list_deliveries("org-1")
    assert len(deliveries) == 1
    assert deliveries[0]["endpoint_id"] == ep["id"]


async def test_usage_and_webhook_rest_endpoints():
    webhook_service.reset()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        usage_res = await client.get("/api/v1/orgs/usage")
        assert usage_res.status_code == 200
        assert usage_res.json()["plan"]["id"] == "starter"

        plan_res = await client.patch("/api/v1/orgs/plan", json={"plan": "enterprise"})
        assert plan_res.status_code == 200
        assert plan_res.json()["plan"]["id"] == "enterprise"

        create_res = await client.post(
            "/api/v1/orgs/webhooks",
            json={
                "name": "Greenhouse",
                "url": "https://greenhouse.example.test/webhook",
                "events": ["interview.completed", "candidate.shortlisted"],
            },
        )
        assert create_res.status_code == 201
        wh_id = create_res.json()["id"]

        list_res = await client.get("/api/v1/orgs/webhooks")
        assert list_res.status_code == 200
        assert any(ep["id"] == wh_id for ep in list_res.json()["webhooks"])

        del_res = await client.delete(f"/api/v1/orgs/webhooks/{wh_id}")
        assert del_res.status_code == 200
        assert del_res.json()["deleted"] is True
