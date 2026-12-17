"""Şirket paket/kullanım özeti ve HMAC-SHA256 imzalı, retry'lı dış ATS Webhook servisi (P-12)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import secrets
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

import httpx

SUPPORTED_WEBHOOK_EVENTS = (
    "interview.completed",
    "report.ready",
    "candidate.shortlisted",
)

PLAN_CATALOG: Dict[str, Dict[str, Any]] = {
    "starter": {
        "id": "starter",
        "label": "Starter",
        "monthly_interviews": 25,
        "monthly_avatar_minutes": 60,
        "active_jobs_limit": 3,
    },
    "pro": {
        "id": "pro",
        "label": "Pro",
        "monthly_interviews": 200,
        "monthly_avatar_minutes": 600,
        "active_jobs_limit": 25,
    },
    "enterprise": {
        "id": "enterprise",
        "label": "Enterprise",
        "monthly_interviews": 2000,
        "monthly_avatar_minutes": 5000,
        "active_jobs_limit": 250,
    },
}


def sign_payload(secret: str, body_bytes: bytes) -> str:
    digest = hmac.new(secret.encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_signature(secret: str, body_bytes: bytes, signature: str) -> bool:
    expected = sign_payload(secret, body_bytes)
    return hmac.compare_digest(expected, (signature or "").strip())


def _validate_webhook_url(url: str) -> str:
    cleaned = (url or "").strip()
    parts = urlsplit(cleaned)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("Geçerli bir http:// veya https:// Webhook URL adresi girin.")
    return cleaned


class WebhookService:
    def __init__(self) -> None:
        self._endpoints: Dict[str, List[Dict[str, Any]]] = {}
        self._deliveries: Dict[str, List[Dict[str, Any]]] = {}
        self._plans: Dict[str, str] = {}

    def reset(self) -> None:
        self._endpoints.clear()
        self._deliveries.clear()
        self._plans.clear()

    def get_org_plan(self, org_id: str, fallback: str = "starter") -> str:
        plan = self._plans.get(org_id) or fallback or "starter"
        return plan if plan in PLAN_CATALOG else "starter"

    def set_org_plan(self, org_id: str, plan: str) -> Dict[str, Any]:
        norm = (plan or "").strip().lower()
        if norm not in PLAN_CATALOG:
            raise ValueError("Geçersiz plan; starter, pro veya enterprise seçin.")
        self._plans[org_id] = norm
        return PLAN_CATALOG[norm]

    def compute_org_usage(
        self,
        org_id: str,
        plan: str,
        sessions: List[Dict[str, Any]],
        active_jobs_count: int = 0,
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        current_dt = now or datetime.now(timezone.utc)
        month_prefix = current_dt.strftime("%Y-%m")
        plan_info = PLAN_CATALOG[self.get_org_plan(org_id, fallback=plan)]

        completed_this_month = 0
        avatar_minutes_used = 0.0
        for s in sessions:
            updated = str(s.get("updated_at") or "")
            if updated and not updated.startswith(month_prefix):
                continue
            if s.get("overall_score") is not None or int(s.get("turn_count") or 0) > 0:
                completed_this_month += 1
            avatar_minutes_used += float(s.get("liveavatar_minutes") or 0.0)

        avatar_minutes_used = round(avatar_minutes_used, 2)
        remaining_interviews = max(0, plan_info["monthly_interviews"] - completed_this_month)
        remaining_avatar_minutes = round(
            max(0.0, plan_info["monthly_avatar_minutes"] - avatar_minutes_used), 2
        )
        return {
            "org_id": org_id,
            "month": month_prefix,
            "plan": plan_info,
            "completed_interviews_this_month": completed_this_month,
            "remaining_interview_credits": remaining_interviews,
            "avatar_minutes_used": avatar_minutes_used,
            "remaining_avatar_minutes": remaining_avatar_minutes,
            "active_jobs_count": int(active_jobs_count),
            "active_jobs_limit": plan_info["active_jobs_limit"],
            "plans_catalog": list(PLAN_CATALOG.values()),
        }

    def list_endpoints(self, org_id: str) -> List[Dict[str, Any]]:
        return [
            {**ep, "secret_preview": f"{ep['secret'][:6]}..."}
            for ep in self._endpoints.get(org_id, [])
        ]

    def add_endpoint(
        self,
        org_id: str,
        url: str,
        events: Optional[List[str]] = None,
        secret: Optional[str] = None,
        name: Optional[str] = None,
    ) -> Dict[str, Any]:
        clean_url = _validate_webhook_url(url)
        selected = [e for e in (events or list(SUPPORTED_WEBHOOK_EVENTS)) if e in SUPPORTED_WEBHOOK_EVENTS]
        if not selected:
            raise ValueError("En az bir geçerli webhook olayı seçilmelidir.")
        ep = {
            "id": f"wh_{uuid.uuid4().hex[:12]}",
            "org_id": org_id,
            "name": (name or "").strip() or "ATS Webhook",
            "url": clean_url,
            "events": selected,
            "secret": (secret or "").strip() or f"whsec_{secrets.token_hex(16)}",
            "enabled": True,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        self._endpoints.setdefault(org_id, []).append(ep)
        return {**ep, "secret_preview": f"{ep['secret'][:6]}..."}

    def delete_endpoint(self, org_id: str, endpoint_id: str) -> bool:
        items = self._endpoints.get(org_id, [])
        kept = [ep for ep in items if ep["id"] != endpoint_id]
        if len(kept) == len(items):
            return False
        self._endpoints[org_id] = kept
        return True

    def list_deliveries(self, org_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        return list(reversed(self._deliveries.get(org_id, [])[-limit:]))

    async def _deliver_single(
        self,
        endpoint: Dict[str, Any],
        event_type: str,
        payload: Dict[str, Any],
        max_retries: int = 3,
        backoff_base: float = 0.05,
        transport: Any = None,
    ) -> Dict[str, Any]:
        delivery_id = f"dlv_{uuid.uuid4().hex[:12]}"
        timestamp = datetime.now(timezone.utc).isoformat()
        envelope = {
            "id": delivery_id,
            "event": event_type,
            "timestamp": timestamp,
            "data": payload,
        }
        body_bytes = json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        signature = sign_payload(endpoint["secret"], body_bytes)
        headers = {
            "Content-Type": "application/json",
            "X-Webhook-Event": event_type,
            "X-Webhook-Delivery": delivery_id,
            "X-Webhook-Timestamp": timestamp,
            "X-Webhook-Signature": signature,
        }

        status_code: Optional[int] = None
        error_msg: Optional[str] = None
        delivered = False
        attempts = 0

        client_kwargs: Dict[str, Any] = {"timeout": 10.0}
        if transport is not None:
            client_kwargs["transport"] = transport

        async with httpx.AsyncClient(**client_kwargs) as client:
            for attempt in range(1, max(1, max_retries) + 1):
                attempts = attempt
                try:
                    resp = await client.post(endpoint["url"], content=body_bytes, headers=headers)
                    status_code = resp.status_code
                    if 200 <= resp.status_code < 300:
                        delivered = True
                        error_msg = None
                        break
                    error_msg = f"HTTP {resp.status_code}"
                    if resp.status_code < 500 and resp.status_code != 429:
                        break
                except Exception as exc:
                    error_msg = str(exc)[:180]
                if attempt < max_retries and backoff_base > 0:
                    await asyncio.sleep(backoff_base * (2 ** (attempt - 1)))

        record = {
            "delivery_id": delivery_id,
            "endpoint_id": endpoint["id"],
            "url": endpoint["url"],
            "event": event_type,
            "delivered": delivered,
            "status_code": status_code,
            "attempts": attempts,
            "signature": signature,
            "error": error_msg,
            "created_at": timestamp,
        }
        log = self._deliveries.setdefault(endpoint["org_id"], [])
        log.append(record)
        if len(log) > 200:
            del log[:-200]
        return record

    async def dispatch_event(
        self,
        org_id: str,
        event_type: str,
        payload: Dict[str, Any],
        max_retries: int = 3,
        backoff_base: float = 0.05,
        transport: Any = None,
    ) -> List[Dict[str, Any]]:
        if event_type not in SUPPORTED_WEBHOOK_EVENTS:
            return []
        targets = [
            ep
            for ep in self._endpoints.get(org_id, [])
            if ep.get("enabled", True) and event_type in (ep.get("events") or [])
        ]
        results = []
        for ep in targets:
            results.append(
                await self._deliver_single(
                    ep,
                    event_type,
                    payload,
                    max_retries=max_retries,
                    backoff_base=backoff_base,
                    transport=transport,
                )
            )
        return results

    async def send_test_event(
        self,
        org_id: str,
        endpoint_id: str,
        transport: Any = None,
    ) -> Dict[str, Any]:
        ep = next((e for e in self._endpoints.get(org_id, []) if e["id"] == endpoint_id), None)
        if ep is None:
            raise KeyError("Webhook kaydı bulunamadı.")
        event_type = (ep.get("events") or ["interview.completed"])[0]
        return await self._deliver_single(
            ep,
            event_type,
            {
                "test": True,
                "org_id": org_id,
                "candidate_name": "Test Aday",
                "overall_score": 88,
            },
            max_retries=1,
            backoff_base=0.0,
            transport=transport,
        )


webhook_service = WebhookService()
