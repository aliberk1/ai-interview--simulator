"""İK & Yönetici Anlık Bildirim Servisi (P-07):
- E-posta Skor Özeti ve Teknik Sorun Bildirimleri (`email_service` üzerinden)
- Slack Incoming Webhook (Block Kit kartları)
- Microsoft Teams Incoming Webhook (Adaptive Card v1.4)
- Şirket bazlı kural motoru (örn. Skor >= 80 -> #hiring-alerts, Teknik Sorun -> İK mail)
- Mülakat tamamlandığında otomatik Scorecard üretimi ve idempotent bildirim tetikleyici
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import httpx
from fastapi import status
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from db.models import (
    InterviewSession,
    NotificationLog,
    Organization,
    OrgNotificationSettings,
    utc_now,
)
from db.session import AsyncSessionLocal, is_db_online
from services.email_service import email_service
from services.evaluation_service import generate_interview_evaluation

logger = logging.getLogger(__name__)

VALID_NOTIFICATION_CHANNELS = frozenset({"email", "slack", "teams"})
VALID_EVENT_TYPES = frozenset({"interview_completed", "technical_issue", "all"})
_GLOBAL_ORG_KEY = "__global__"

WebhookPoster = Callable[[str, Dict[str, Any]], Awaitable[Tuple[int, str]]]


class NotificationError(Exception):
    """Bildirim yapılandırma, kural veya gönderim hatası."""

    def __init__(self, status_code: int, detail: str, code: str = "notification_error") -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.code = code


def _try_uuid(raw: Optional[str]) -> Optional[uuid.UUID]:
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw).strip())
    except ValueError:
        return None


def _mask_webhook_url(url: Optional[str]) -> Optional[str]:
    if not url:
        return None
    cleaned = url.strip()
    if len(cleaned) <= 18:
        return "****"
    return f"{cleaned[:22]}...{cleaned[-6:]}"


def _validate_webhook_url(url: Optional[str], provider_label: str) -> Optional[str]:
    if url is None:
        return None
    cleaned = url.strip()
    if not cleaned:
        return None
    if cleaned.startswith("mock://"):
        return cleaned
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise NotificationError(
            status.HTTP_400_BAD_REQUEST,
            f"Geçersiz {provider_label} webhook URL formatı (https://... veya mock://... bekleniyor).",
            code="invalid_webhook_url",
        )
    return cleaned


def _normalize_email_list(raw: Optional[List[str]]) -> List[str]:
    seen = set()
    cleaned: List[str] = []
    for item in raw or []:
        addr = str(item or "").strip().lower()
        if not addr or "@" not in addr or addr in seen:
            continue
        seen.add(addr)
        cleaned.append(addr)
    return cleaned


def build_report_link(session_id: str) -> str:
    """Doğrudan yazdırılabilir değerlendirme raporu bağlantısını oluşturur."""
    base = (settings.INVITE_BASE_URL or "http://127.0.0.1:8000").strip().rstrip("/")
    return f"{base}/api/v1/interviews/{session_id}/report/export?format=html"


def build_session_link(session_id: str) -> str:
    """Oturum önizleme/analitik bağlantısını oluşturur."""
    base = (settings.INVITE_BASE_URL or "http://127.0.0.1:8000").strip().rstrip("/")
    return f"{base}/?session={session_id}"


def _recommendation_emoji(recommendation: str) -> str:
    rec = (recommendation or "").strip().lower()
    if "strong" in rec:
        return "🌟"
    if rec == "hire":
        return "✅"
    if "lean" in rec:
        return "🟡"
    return "🔴"


def _format_dimensions_summary(report: Dict[str, Any]) -> str:
    dims = report.get("dimensions") or {}
    labels = [
        ("technical_depth", "Teknik Derinlik"),
        ("system_design", "Sistem Tasarımı"),
        ("communication_clarity", "İletişim"),
        ("resume_consistency", "CV Tutarlılığı"),
        ("barge_in_composure", "Baskı Yönetimi"),
    ]
    parts: List[str] = []
    for key, label in labels:
        entry = dims.get(key)
        if isinstance(entry, dict) and entry.get("score") is not None:
            parts.append(f"{label}: {entry.get('score')}/100")
    return " · ".join(parts) if parts else "5 boyutlu değerlendirme hazır"


def build_slack_scorecard_payload(
    *,
    candidate_name: str,
    role_title: str,
    report: Dict[str, Any],
    report_url: str,
    company_name: Optional[str] = None,
    channel: Optional[str] = None,
    rule_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Slack Incoming Webhook için zengin Block Kit mülakat değerlendirme kartı üretir."""
    score = f"{int(report['overall_score'])} / 100" if report.get("overall_score") is not None else "Yetersiz kanıt"
    recommendation = str(report.get("hiring_recommendation") or "Değerlendirildi")
    summary = str(report.get("executive_summary") or "Otomatik değerlendirme raporu üretildi.")
    dim_summary = _format_dimensions_summary(report)
    emoji = _recommendation_emoji(recommendation)
    org_label = company_name or settings.APP_NAME

    blocks: List[Dict[str, Any]] = [
        {
            "type": "header",
            "text": {
                "type": "plain_text",
                "text": f"{emoji} Mülakat Tamamlandı: {candidate_name}",
                "emoji": True,
            },
        },
        {
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*Pozisyon:*\n{role_title}"},
                {"type": "mrkdwn", "text": f"*Genel Skor:*\n*{score}*"},
                {"type": "mrkdwn", "text": f"*İşe Alım Tavsiyesi:*\n{emoji} *{recommendation}*"},
                {"type": "mrkdwn", "text": f"*Şirket:*\n{org_label}"},
            ],
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"*Yetkinlik Özeti:*\n{dim_summary}\n\n*Yönetici Özeti:*\n{summary[:420]}",
            },
        },
        {
            "type": "actions",
            "elements": [
                {
                    "type": "button",
                    "style": "primary",
                    "text": {"type": "plain_text", "text": "📊 Raporu Aç", "emoji": True},
                    "url": report_url,
                }
            ],
        },
    ]

    if rule_name:
        blocks.append(
            {
                "type": "context",
                "elements": [{"type": "mrkdwn", "text": f"⚡ Kural: *{rule_name}*"}],
            }
        )

    payload: Dict[str, Any] = {
        "text": f"{candidate_name} ({role_title}) mülakatı tamamlandı — Skor: {score.replace(' / ', '/')} ({recommendation})",
        "blocks": blocks,
    }
    if channel and channel.strip():
        payload["channel"] = channel.strip()
    return payload


def build_slack_technical_issue_payload(
    *,
    candidate_name: str,
    role_title: str,
    issue_type: str,
    description: str,
    session_url: str,
    company_name: Optional[str] = None,
    channel: Optional[str] = None,
    rule_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Slack Incoming Webhook için aday teknik sorun uyarı kartı üretir."""
    org_label = company_name or settings.APP_NAME
    blocks: List[Dict[str, Any]] = [
        {
            "type": "header",
            "text": {
                "type": "plain_text",
                "text": f"⚠️ Teknik Sorun Bildirildi: {candidate_name}",
                "emoji": True,
            },
        },
        {
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*Aday:*\n{candidate_name}"},
                {"type": "mrkdwn", "text": f"*Pozisyon:*\n{role_title}"},
                {"type": "mrkdwn", "text": f"*Sorun Türü:*\n`{issue_type}`"},
                {"type": "mrkdwn", "text": f"*Şirket:*\n{org_label}"},
            ],
        },
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": f"*Açıklama:*\n{description[:500]}"},
        },
        {
            "type": "actions",
            "elements": [
                {
                    "type": "button",
                    "style": "danger",
                    "text": {"type": "plain_text", "text": "🔎 Oturumu İncele", "emoji": True},
                    "url": session_url,
                }
            ],
        },
    ]
    if rule_name:
        blocks.append(
            {
                "type": "context",
                "elements": [{"type": "mrkdwn", "text": f"⚡ Kural: *{rule_name}*"}],
            }
        )
    payload: Dict[str, Any] = {
        "text": f"⚠️ Teknik Sorun ({issue_type}): {candidate_name} — {role_title}",
        "blocks": blocks,
    }
    if channel and channel.strip():
        payload["channel"] = channel.strip()
    return payload


def build_teams_scorecard_payload(
    *,
    candidate_name: str,
    role_title: str,
    report: Dict[str, Any],
    report_url: str,
    company_name: Optional[str] = None,
    rule_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Microsoft Teams Incoming Webhook için Adaptive Card v1.4 değerlendirme kartı üretir."""
    score = f"{int(report['overall_score'])} / 100" if report.get("overall_score") is not None else "Yetersiz kanıt"
    recommendation = str(report.get("hiring_recommendation") or "Değerlendirildi")
    summary = str(report.get("executive_summary") or "Otomatik değerlendirme raporu üretildi.")
    dim_summary = _format_dimensions_summary(report)
    emoji = _recommendation_emoji(recommendation)
    org_label = company_name or settings.APP_NAME

    facts = [
        {"title": "Aday", "value": candidate_name},
        {"title": "Pozisyon", "value": role_title},
        {"title": "Genel Skor", "value": score},
        {"title": "İşe Alım Tavsiyesi", "value": f"{emoji} {recommendation}"},
        {"title": "Yetkinlikler", "value": dim_summary},
    ]
    if rule_name:
        facts.append({"title": "Tetikleyen Kural", "value": rule_name})

    card_content: Dict[str, Any] = {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard",
        "version": "1.4",
        "body": [
            {
                "type": "TextBlock",
                "size": "Medium",
                "weight": "Bolder",
                "color": "Accent",
                "text": f"{emoji} Mülakat Tamamlandı — {candidate_name}",
                "wrap": True,
            },
            {
                "type": "TextBlock",
                "isSubtle": True,
                "spacing": "None",
                "text": f"{org_label} · {role_title}",
                "wrap": True,
            },
            {"type": "FactSet", "facts": facts},
            {
                "type": "TextBlock",
                "text": summary[:450],
                "wrap": True,
                "spacing": "Medium",
            },
        ],
        "actions": [
            {
                "type": "Action.OpenUrl",
                "title": "Değerlendirme Raporunu Aç",
                "url": report_url,
            }
        ],
    }

    return {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "contentUrl": None,
                "content": card_content,
            }
        ],
    }


def build_teams_technical_issue_payload(
    *,
    candidate_name: str,
    role_title: str,
    issue_type: str,
    description: str,
    session_url: str,
    company_name: Optional[str] = None,
    rule_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Microsoft Teams Incoming Webhook için teknik sorun Adaptive Card v1.4 payload'ı üretir."""
    org_label = company_name or settings.APP_NAME
    facts = [
        {"title": "Aday", "value": candidate_name},
        {"title": "Pozisyon", "value": role_title},
        {"title": "Sorun Türü", "value": issue_type},
        {"title": "Şirket", "value": org_label},
    ]
    if rule_name:
        facts.append({"title": "Tetikleyen Kural", "value": rule_name})

    card_content: Dict[str, Any] = {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard",
        "version": "1.4",
        "body": [
            {
                "type": "TextBlock",
                "size": "Medium",
                "weight": "Bolder",
                "color": "Attention",
                "text": f"⚠️ Aday Teknik Sorun Bildirdi — {candidate_name}",
                "wrap": True,
            },
            {"type": "FactSet", "facts": facts},
            {
                "type": "TextBlock",
                "text": description[:500],
                "wrap": True,
                "spacing": "Medium",
            },
        ],
        "actions": [
            {
                "type": "Action.OpenUrl",
                "title": "Oturumu İncele",
                "url": session_url,
            }
        ],
    }

    return {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "contentUrl": None,
                "content": card_content,
            }
        ],
    }


def normalize_notification_rule(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Bir bildirim kuralını doğrular ve standart yapıya dönüştürür."""
    if not isinstance(raw, dict):
        raise NotificationError(
            status.HTTP_400_BAD_REQUEST,
            "Bildirim kuralı nesne (dict) olmalıdır.",
            code="invalid_rule",
        )
    rule_id = str(raw.get("id") or f"rule-{uuid.uuid4().hex[:8]}").strip()
    name = str(raw.get("name") or "Özel Bildirim Kuralı").strip()[:255]
    event_type = str(raw.get("event_type") or "interview_completed").strip().lower()
    if event_type not in VALID_EVENT_TYPES:
        raise NotificationError(
            status.HTTP_400_BAD_REQUEST,
            f"Geçersiz event_type: '{event_type}'. Desteklenenler: {sorted(VALID_EVENT_TYPES)}",
            code="invalid_event_type",
        )

    raw_channels = raw.get("channels") or ["email"]
    channels: List[str] = []
    for ch in raw_channels:
        c = str(ch or "").strip().lower()
        if c not in VALID_NOTIFICATION_CHANNELS:
            raise NotificationError(
                status.HTTP_400_BAD_REQUEST,
                f"Geçersiz bildirim kanalı: '{c}'. Desteklenenler: email, slack, teams.",
                code="invalid_channel",
            )
        if c not in channels:
            channels.append(c)
    if not channels:
        channels = ["email"]

    min_score = raw.get("min_score")
    if min_score is not None:
        min_score = max(0, min(100, int(min_score)))
    max_score = raw.get("max_score")
    if max_score is not None:
        max_score = max(0, min(100, int(max_score)))
    if min_score is not None and max_score is not None and min_score > max_score:
        raise NotificationError(
            status.HTTP_400_BAD_REQUEST,
            "min_score değeri max_score değerinden büyük olamaz.",
            code="invalid_score_bounds",
        )

    recommendations = [
        str(r).strip() for r in (raw.get("recommendations") or []) if str(r or "").strip()
    ]
    slack_webhook_url = _validate_webhook_url(raw.get("slack_webhook_url"), "Slack")
    teams_webhook_url = _validate_webhook_url(raw.get("teams_webhook_url"), "Microsoft Teams")
    slack_channel = str(raw.get("slack_channel") or "").strip() or None
    email_recipients = _normalize_email_list(raw.get("email_recipients"))

    return {
        "id": rule_id,
        "name": name,
        "event_type": event_type,
        "min_score": min_score,
        "max_score": max_score,
        "recommendations": recommendations,
        "channels": channels,
        "slack_channel": slack_channel,
        "slack_webhook_url": slack_webhook_url,
        "teams_webhook_url": teams_webhook_url,
        "email_recipients": email_recipients,
        "enabled": bool(raw.get("enabled", True)),
    }


def evaluate_notification_rules(
    *,
    org_settings: Dict[str, Any],
    event_type: str,
    score: Optional[int] = None,
    recommendation: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Şirket bildirim ayarları ve özel kurallarına göre eşleşen gönderim aksiyonlarını döndürür."""
    if not org_settings.get("enabled", True):
        return []
    if event_type == "interview_completed" and not org_settings.get(
        "notify_on_interview_complete", True
    ):
        return []
    if event_type == "technical_issue" and not org_settings.get(
        "notify_on_technical_issue", True
    ):
        return []

    default_emails = _normalize_email_list(org_settings.get("email_recipients"))
    default_slack_url = org_settings.get("slack_webhook_url") or None
    default_slack_channel = org_settings.get("slack_channel") or None
    default_teams_url = org_settings.get("teams_webhook_url") or None
    rules = list(org_settings.get("rules") or [])

    actions: List[Dict[str, Any]] = []
    seen_targets = set()

    def _add_action(
        *,
        rule_id: Optional[str],
        rule_name: str,
        channel: str,
        target: str,
        slack_channel: Optional[str] = None,
    ) -> None:
        dedup_key = (channel, target, slack_channel or "")
        if dedup_key in seen_targets:
            return
        seen_targets.add(dedup_key)
        actions.append(
            {
                "rule_id": rule_id,
                "rule_name": rule_name,
                "channel": channel,
                "target": target,
                "slack_channel": slack_channel,
            }
        )

    matching_event_rules = [
        r for r in rules if r.get("enabled", True) and r.get("event_type") in {event_type, "all"}
    ]

    if matching_event_rules:
        for rule in matching_event_rules:
            if event_type == "interview_completed":
                min_sc = rule.get("min_score")
                max_sc = rule.get("max_score")
                if min_sc is not None and (score is None or score < int(min_sc)):
                    continue
                if max_sc is not None and (score is None or score > int(max_sc)):
                    continue
                recs = [str(x).strip().lower() for x in (rule.get("recommendations") or [])]
                if recs and (recommendation or "").strip().lower() not in recs:
                    continue

            r_id = rule.get("id")
            r_name = str(rule.get("name") or "Bildirim Kuralı")
            r_channels = list(rule.get("channels") or [])

            for ch in r_channels:
                if ch == "email":
                    recipients = _normalize_email_list(rule.get("email_recipients")) or default_emails
                    for addr in recipients:
                        _add_action(rule_id=r_id, rule_name=r_name, channel="email", target=addr)
                elif ch == "slack":
                    webhook = rule.get("slack_webhook_url") or default_slack_url
                    if webhook:
                        _add_action(
                            rule_id=r_id,
                            rule_name=r_name,
                            channel="slack",
                            target=webhook,
                            slack_channel=rule.get("slack_channel") or default_slack_channel,
                        )
                elif ch == "teams":
                    webhook = rule.get("teams_webhook_url") or default_teams_url
                    if webhook:
                        _add_action(rule_id=r_id, rule_name=r_name, channel="teams", target=webhook)
        return actions

    # Özel kural tanımlanmadıysa şirket varsayılan eşik ve kanallarına göre tetikle
    if event_type == "interview_completed":
        threshold = int(org_settings.get("min_score_threshold") or 0)
        if score is not None and score < threshold:
            return []

    default_label = (
        "Varsayılan Mülakat Tamamlanma Bildirimi"
        if event_type == "interview_completed"
        else "Varsayılan Teknik Sorun Bildirimi"
    )
    for addr in default_emails:
        _add_action(rule_id=None, rule_name=default_label, channel="email", target=addr)
    if default_slack_url:
        _add_action(
            rule_id=None,
            rule_name=default_label,
            channel="slack",
            target=default_slack_url,
            slack_channel=default_slack_channel,
        )
    if default_teams_url:
        _add_action(rule_id=None, rule_name=default_label, channel="teams", target=default_teams_url)
    return actions


async def _default_post_webhook(url: str, payload: Dict[str, Any]) -> Tuple[int, str]:
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            url,
            json=payload,
            headers={"Content-Type": "application/json"},
        )
        return resp.status_code, (resp.text or "")[:300]


class NotificationService:
    """İK & Yönetici anlık bildirim ayarları, kural motoru ve teslimat günlüğü servisi (P-07)."""

    def __init__(self) -> None:
        self._mem_settings: Dict[str, Dict[str, Any]] = {}
        self._mem_logs: List[Dict[str, Any]] = []
        self._notified_sessions: set[str] = set()
        self._webhook_poster: WebhookPoster = _default_post_webhook

    def set_webhook_poster(self, poster: Optional[WebhookPoster]) -> None:
        """Testlerde harici HTTP çağrısı olmadan webhook gönderimini doğrulamak için hook."""
        self._webhook_poster = poster or _default_post_webhook

    def reset_in_memory_state(self) -> None:
        self._mem_settings.clear()
        self._mem_logs.clear()
        self._notified_sessions.clear()
        self._webhook_poster = _default_post_webhook

    def reset_memory_state(self) -> None:
        self.reset_in_memory_state()

    @staticmethod
    def _org_key(org_id: Optional[str]) -> str:
        return str(org_id).strip() if org_id else _GLOBAL_ORG_KEY

    @staticmethod
    def _default_settings_dict(org_id: Optional[str] = None) -> Dict[str, Any]:
        return {
            "org_id": org_id,
            "enabled": True,
            "notify_on_interview_complete": True,
            "notify_on_technical_issue": True,
            "min_score_threshold": 0,
            "email_recipients": [],
            "slack_webhook_url": None,
            "slack_channel": "#hiring-alerts",
            "teams_webhook_url": None,
            "rules": [],
            "updated_at": utc_now().isoformat(),
        }

    @staticmethod
    def _serialize_settings(
        raw: Dict[str, Any], *, include_secrets: bool = False
    ) -> Dict[str, Any]:
        rules_out: List[Dict[str, Any]] = []
        for rule in raw.get("rules") or []:
            r_copy = dict(rule)
            if not include_secrets:
                r_copy["has_slack_webhook"] = bool(r_copy.get("slack_webhook_url"))
                r_copy["has_teams_webhook"] = bool(r_copy.get("teams_webhook_url"))
                r_copy["slack_webhook_url"] = _mask_webhook_url(r_copy.get("slack_webhook_url"))
                r_copy["teams_webhook_url"] = _mask_webhook_url(r_copy.get("teams_webhook_url"))
            rules_out.append(r_copy)

        out = {
            "org_id": raw.get("org_id"),
            "enabled": bool(raw.get("enabled", True)),
            "notify_on_interview_complete": bool(raw.get("notify_on_interview_complete", True)),
            "notify_on_technical_issue": bool(raw.get("notify_on_technical_issue", True)),
            "min_score_threshold": int(raw.get("min_score_threshold") or 0),
            "email_recipients": list(raw.get("email_recipients") or []),
            "slack_channel": raw.get("slack_channel") or "#hiring-alerts",
            "has_slack_webhook": bool(raw.get("slack_webhook_url")),
            "has_teams_webhook": bool(raw.get("teams_webhook_url")),
            "rules": rules_out,
            "updated_at": raw.get("updated_at"),
        }
        if include_secrets:
            out["slack_webhook_url"] = raw.get("slack_webhook_url")
            out["teams_webhook_url"] = raw.get("teams_webhook_url")
        else:
            out["slack_webhook_url"] = _mask_webhook_url(raw.get("slack_webhook_url"))
            out["teams_webhook_url"] = _mask_webhook_url(raw.get("teams_webhook_url"))
        return out

    async def _resolve_org_name(
        self, org_id: Optional[str], db: Optional[AsyncSession] = None
    ) -> str:
        org_uuid = _try_uuid(org_id)
        if org_uuid and is_db_online():
            try:
                if db is not None:
                    res = await db.execute(select(Organization).where(Organization.id == org_uuid))
                    row = res.scalar_one_or_none()
                    if row is not None and row.name:
                        return row.name
                else:
                    async with AsyncSessionLocal() as sess:
                        res = await sess.execute(
                            select(Organization).where(Organization.id == org_uuid)
                        )
                        row = res.scalar_one_or_none()
                        if row is not None and row.name:
                            return row.name
            except Exception:
                pass
        return settings.APP_NAME

    async def get_settings(
        self,
        org_id: Optional[str] = None,
        *,
        db: Optional[AsyncSession] = None,
        include_secrets: bool = False,
    ) -> Dict[str, Any]:
        org_key = self._org_key(org_id)
        org_uuid = _try_uuid(org_id)

        if is_db_online():
            try:
                async def _query(sess: AsyncSession) -> Optional[OrgNotificationSettings]:
                    if org_uuid is not None:
                        stmt = select(OrgNotificationSettings).where(
                            OrgNotificationSettings.org_id == org_uuid
                        )
                    else:
                        stmt = select(OrgNotificationSettings).where(
                            OrgNotificationSettings.org_id.is_(None)
                        )
                    res = await sess.execute(stmt)
                    return res.scalar_one_or_none()

                row = await _query(db) if db is not None else None
                if db is None:
                    async with AsyncSessionLocal() as sess:
                        row = await _query(sess)

                if row is not None:
                    data = {
                        "org_id": str(row.org_id) if row.org_id else None,
                        "enabled": row.enabled,
                        "notify_on_interview_complete": row.notify_on_interview_complete,
                        "notify_on_technical_issue": row.notify_on_technical_issue,
                        "min_score_threshold": row.min_score_threshold,
                        "email_recipients": list(row.email_recipients or []),
                        "slack_webhook_url": row.slack_webhook_url,
                        "slack_channel": row.slack_channel,
                        "teams_webhook_url": row.teams_webhook_url,
                        "rules": list(row.rules or []),
                        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
                    }
                    self._mem_settings[org_key] = data
                    return self._serialize_settings(data, include_secrets=include_secrets)
            except Exception as exc:
                if db is not None:
                    try:
                        await db.rollback()
                    except Exception:
                        pass
                logger.warning("OrgNotificationSettings DB okuma atlandı: %s", exc)

        data = self._mem_settings.get(org_key) or self._default_settings_dict(org_id)
        return self._serialize_settings(data, include_secrets=include_secrets)

    async def update_settings(
        self,
        *,
        org_id: Optional[str] = None,
        enabled: Optional[bool] = None,
        notify_on_interview_complete: Optional[bool] = None,
        notify_on_technical_issue: Optional[bool] = None,
        min_score_threshold: Optional[int] = None,
        email_recipients: Optional[List[str]] = None,
        slack_webhook_url: Optional[str] = None,
        slack_channel: Optional[str] = None,
        teams_webhook_url: Optional[str] = None,
        rules: Optional[List[Dict[str, Any]]] = None,
        clear_slack_webhook: bool = False,
        clear_teams_webhook: bool = False,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        current = await self.get_settings(org_id=org_id, db=db, include_secrets=True)
        org_key = self._org_key(org_id)
        org_uuid = _try_uuid(org_id)

        updated = dict(current)
        if enabled is not None:
            updated["enabled"] = bool(enabled)
        if notify_on_interview_complete is not None:
            updated["notify_on_interview_complete"] = bool(notify_on_interview_complete)
        if notify_on_technical_issue is not None:
            updated["notify_on_technical_issue"] = bool(notify_on_technical_issue)
        if min_score_threshold is not None:
            updated["min_score_threshold"] = max(0, min(100, int(min_score_threshold)))
        if email_recipients is not None:
            updated["email_recipients"] = _normalize_email_list(email_recipients)
        if clear_slack_webhook:
            updated["slack_webhook_url"] = None
        elif slack_webhook_url is not None and slack_webhook_url.strip():
            updated["slack_webhook_url"] = _validate_webhook_url(slack_webhook_url, "Slack")
        if slack_channel is not None:
            updated["slack_channel"] = slack_channel.strip() or "#hiring-alerts"
        if clear_teams_webhook:
            updated["teams_webhook_url"] = None
        elif teams_webhook_url is not None and teams_webhook_url.strip():
            updated["teams_webhook_url"] = _validate_webhook_url(
                teams_webhook_url, "Microsoft Teams"
            )
        if rules is not None:
            existing_rules_by_id = {
                str(r.get("id")): r for r in (current.get("rules") or []) if r.get("id")
            }
            normalized_rules: List[Dict[str, Any]] = []
            for raw_rule in rules:
                merged_rule = dict(raw_rule)
                old = existing_rules_by_id.get(str(merged_rule.get("id") or ""))
                # Maskeli gönderilen webhook URL'leri mevcut gizli değerle koru
                if old:
                    if isinstance(merged_rule.get("slack_webhook_url"), str) and "..." in merged_rule[
                        "slack_webhook_url"
                    ]:
                        merged_rule["slack_webhook_url"] = old.get("slack_webhook_url")
                    if isinstance(merged_rule.get("teams_webhook_url"), str) and "..." in merged_rule[
                        "teams_webhook_url"
                    ]:
                        merged_rule["teams_webhook_url"] = old.get("teams_webhook_url")
                normalized_rules.append(normalize_notification_rule(merged_rule))
            updated["rules"] = normalized_rules

        updated["org_id"] = org_id
        updated["updated_at"] = utc_now().isoformat()
        self._mem_settings[org_key] = updated

        if is_db_online():
            try:
                async def _persist(sess: AsyncSession) -> None:
                    if org_uuid is not None:
                        stmt = select(OrgNotificationSettings).where(
                            OrgNotificationSettings.org_id == org_uuid
                        )
                    else:
                        stmt = select(OrgNotificationSettings).where(
                            OrgNotificationSettings.org_id.is_(None)
                        )
                    res = await sess.execute(stmt)
                    row = res.scalar_one_or_none()
                    if row is None:
                        row = OrgNotificationSettings(org_id=org_uuid)
                        sess.add(row)
                    row.enabled = updated["enabled"]
                    row.notify_on_interview_complete = updated["notify_on_interview_complete"]
                    row.notify_on_technical_issue = updated["notify_on_technical_issue"]
                    row.min_score_threshold = updated["min_score_threshold"]
                    row.email_recipients = updated["email_recipients"]
                    row.slack_webhook_url = updated["slack_webhook_url"]
                    row.slack_channel = updated["slack_channel"]
                    row.teams_webhook_url = updated["teams_webhook_url"]
                    row.rules = updated["rules"]
                    row.updated_at = utc_now()
                    await sess.commit()

                if db is not None:
                    await _persist(db)
                else:
                    async with AsyncSessionLocal() as sess:
                        await _persist(sess)
            except Exception as exc:
                if db is not None:
                    try:
                        await db.rollback()
                    except Exception:
                        pass
                logger.warning("OrgNotificationSettings DB kaydı atlandı: %s", exc)

        return self._serialize_settings(updated, include_secrets=False)

    async def add_rule(
        self,
        rule_payload: Dict[str, Any],
        *,
        org_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        current = await self.get_settings(org_id=org_id, db=db, include_secrets=True)
        normalized = normalize_notification_rule(rule_payload)
        rules = [r for r in (current.get("rules") or []) if r.get("id") != normalized["id"]]
        rules.append(normalized)
        settings_out = await self.update_settings(org_id=org_id, rules=rules, db=db)
        matched = next(
            (r for r in settings_out["rules"] if r.get("id") == normalized["id"]), normalized
        )
        return {"rule": matched, "settings": settings_out}

    async def delete_rule(
        self,
        rule_id: str,
        *,
        org_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        current = await self.get_settings(org_id=org_id, db=db, include_secrets=True)
        existing_rules = list(current.get("rules") or [])
        remaining = [r for r in existing_rules if str(r.get("id")) != str(rule_id)]
        if len(remaining) == len(existing_rules):
            raise NotificationError(
                status.HTTP_404_NOT_FOUND,
                f"'{rule_id}' kimlikli bildirim kuralı bulunamadı.",
                code="rule_not_found",
            )
        settings_out = await self.update_settings(org_id=org_id, rules=remaining, db=db)
        return {"deleted_rule_id": rule_id, "settings": settings_out}

    async def _record_log(
        self,
        *,
        org_id: Optional[str],
        session_id: Optional[str],
        event_type: str,
        channel: str,
        rule_id: Optional[str],
        rule_name: Optional[str],
        target: str,
        delivery_status: str,
        http_status: Optional[int] = None,
        payload_preview: Optional[Dict[str, Any]] = None,
        error_message: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        now = utc_now()
        log_id = uuid.uuid4()
        masked_target = (
            _mask_webhook_url(target) if channel in {"slack", "teams"} else target
        ) or target

        record: Dict[str, Any] = {
            "id": str(log_id),
            "org_id": org_id,
            "session_id": session_id,
            "event_type": event_type,
            "channel": channel,
            "rule_id": rule_id,
            "rule_name": rule_name,
            "target": masked_target,
            "status": delivery_status,
            "http_status": http_status,
            "payload_preview": payload_preview or {},
            "error_message": error_message,
            "sent_at": now.isoformat(),
        }
        self._mem_logs.insert(0, record)
        self._mem_logs = self._mem_logs[:500]

        if is_db_online():
            try:
                row = NotificationLog(
                    id=log_id,
                    org_id=_try_uuid(org_id),
                    session_id=_try_uuid(session_id),
                    event_type=event_type,
                    channel=channel,
                    rule_id=rule_id,
                    rule_name=rule_name,
                    target=masked_target,
                    status=delivery_status,
                    http_status=http_status,
                    payload_preview=payload_preview or {},
                    error_message=error_message,
                    sent_at=now,
                    created_at=now,
                )
                if db is not None:
                    db.add(row)
                    await db.commit()
                else:
                    async with AsyncSessionLocal() as sess:
                        sess.add(row)
                        await sess.commit()
            except Exception as exc:
                if db is not None:
                    try:
                        await db.rollback()
                    except Exception:
                        pass
                logger.warning("NotificationLog DB kaydı atlandı: %s", exc)
        return record

    async def list_logs(
        self,
        *,
        org_id: Optional[str] = None,
        event_type: Optional[str] = None,
        channel: Optional[str] = None,
        limit: int = 50,
        db: Optional[AsyncSession] = None,
    ) -> List[Dict[str, Any]]:
        org_uuid = _try_uuid(org_id)
        if is_db_online():
            try:
                async def _query(sess: AsyncSession) -> List[NotificationLog]:
                    stmt = select(NotificationLog).order_by(desc(NotificationLog.sent_at)).limit(limit)
                    if org_uuid is not None:
                        stmt = stmt.where(NotificationLog.org_id == org_uuid)
                    if event_type:
                        stmt = stmt.where(NotificationLog.event_type == event_type)
                    if channel:
                        stmt = stmt.where(NotificationLog.channel == channel)
                    res = await sess.execute(stmt)
                    return list(res.scalars().all())

                rows = await _query(db) if db is not None else []
                if db is None:
                    async with AsyncSessionLocal() as sess:
                        rows = await _query(sess)

                db_items = [
                    {
                        "id": str(r.id),
                        "org_id": str(r.org_id) if r.org_id else None,
                        "session_id": str(r.session_id) if r.session_id else None,
                        "event_type": r.event_type,
                        "channel": r.channel,
                        "rule_id": r.rule_id,
                        "rule_name": r.rule_name,
                        "target": r.target,
                        "status": r.status,
                        "http_status": r.http_status,
                        "payload_preview": r.payload_preview or {},
                        "error_message": r.error_message,
                        "sent_at": r.sent_at.isoformat() if r.sent_at else None,
                    }
                    for r in rows
                ]
                seen_ids = {item["id"] for item in db_items}
                merged = list(db_items)
                for mem in self._mem_logs:
                    if mem.get("id") in seen_ids:
                        continue
                    if org_id and mem.get("org_id") != org_id:
                        continue
                    if event_type and mem.get("event_type") != event_type:
                        continue
                    if channel and mem.get("channel") != channel:
                        continue
                    merged.append(mem)
                merged.sort(key=lambda x: str(x.get("sent_at") or ""), reverse=True)
                return merged[:limit]
            except Exception as exc:
                if db is not None:
                    try:
                        await db.rollback()
                    except Exception:
                        pass
                logger.warning("NotificationLog DB okuma atlandı: %s", exc)

        filtered = self._mem_logs
        if org_id:
            filtered = [r for r in filtered if r.get("org_id") == org_id]
        if event_type:
            filtered = [r for r in filtered if r.get("event_type") == event_type]
        if channel:
            filtered = [r for r in filtered if r.get("channel") == channel]
        return filtered[:limit]

    async def _deliver_webhook(
        self,
        *,
        channel: str,
        webhook_url: str,
        payload: Dict[str, Any],
        org_id: Optional[str],
        session_id: Optional[str],
        event_type: str,
        rule_id: Optional[str],
        rule_name: Optional[str],
        slack_channel: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        target_label = (
            f"{slack_channel} ({_mask_webhook_url(webhook_url)})"
            if channel == "slack" and slack_channel
            else webhook_url
        )

        if webhook_url.startswith("mock://") or "://mock." in webhook_url:
            return await self._record_log(
                org_id=org_id,
                session_id=session_id,
                event_type=event_type,
                channel=channel,
                rule_id=rule_id,
                rule_name=rule_name,
                target=target_label,
                delivery_status="mock_sent",
                http_status=200,
                payload_preview=payload,
                db=db,
            )

        try:
            http_code, resp_text = await self._webhook_poster(webhook_url, payload)
            ok = 200 <= http_code < 300
            return await self._record_log(
                org_id=org_id,
                session_id=session_id,
                event_type=event_type,
                channel=channel,
                rule_id=rule_id,
                rule_name=rule_name,
                target=target_label,
                delivery_status="sent" if ok else "failed",
                http_status=http_code,
                payload_preview=payload,
                error_message=None if ok else f"HTTP {http_code}: {resp_text}",
                db=db,
            )
        except Exception as exc:
            logger.warning("%s webhook gönderim hatası: %s", channel, exc)
            return await self._record_log(
                org_id=org_id,
                session_id=session_id,
                event_type=event_type,
                channel=channel,
                rule_id=rule_id,
                rule_name=rule_name,
                target=target_label,
                delivery_status="failed",
                http_status=None,
                payload_preview=payload,
                error_message=str(exc),
                db=db,
            )

    async def notify_interview_completed(
        self,
        *,
        session_id: str,
        candidate_name: str,
        role_title: str,
        report: Dict[str, Any],
        org_id: Optional[str] = None,
        company_name: Optional[str] = None,
        db: Optional[AsyncSession] = None,
        force: bool = False,
    ) -> Dict[str, Any]:
        """Mülakat tamamlandığında şirket kurallarına göre E-posta, Slack ve Teams bildirimlerini yollar."""
        if not force and session_id in self._notified_sessions:
            return {
                "session_id": session_id,
                "event_type": "interview_completed",
                "skipped_duplicate": True,
                "dispatched_count": 0,
                "deliveries": [],
            }

        org_cfg = await self.get_settings(org_id=org_id, db=db, include_secrets=True)
        score = report.get("overall_score")
        recommendation = str(report.get("hiring_recommendation") or "Değerlendirildi")
        summary = str(report.get("executive_summary") or "Otomatik değerlendirme raporu hazırlandı.")
        report_url = build_report_link(session_id)
        resolved_company = company_name or await self._resolve_org_name(org_id, db=db)

        actions = evaluate_notification_rules(
            org_settings=org_cfg,
            event_type="interview_completed",
            score=score,
            recommendation=recommendation,
        )

        deliveries: List[Dict[str, Any]] = []
        for action in actions:
            ch = action["channel"]
            if ch == "email":
                email_log = await email_service.send_templated_email(
                    template_key="recruiter_score_summary",
                    recipient_email=action["target"],
                    recipient_name="İK / Teknik Yönetici",
                    variables={
                        "aday_adi": candidate_name,
                        "pozisyon": role_title,
                        "skor": str(score) if score is not None else "—",
                        "tavsiye": recommendation,
                        "ozet": summary[:420],
                        "link": report_url,
                        "sirket_adi": resolved_company,
                    },
                    org_id=org_id,
                    session_id=session_id,
                    db=db,
                )
                nlog = await self._record_log(
                    org_id=org_id,
                    session_id=session_id,
                    event_type="interview_completed",
                    channel="email",
                    rule_id=action["rule_id"],
                    rule_name=action["rule_name"],
                    target=action["target"],
                    delivery_status="sent" if email_log.get("status") == "sent" else "failed",
                    payload_preview={
                        "subject": email_log.get("subject"),
                        "score": score,
                        "recommendation": recommendation,
                        "report_url": report_url,
                    },
                    error_message=email_log.get("error_message"),
                    db=db,
                )
                deliveries.append(nlog)
            elif ch == "slack":
                payload = build_slack_scorecard_payload(
                    candidate_name=candidate_name,
                    role_title=role_title,
                    report=report,
                    report_url=report_url,
                    company_name=resolved_company,
                    channel=action.get("slack_channel"),
                    rule_name=action["rule_name"],
                )
                nlog = await self._deliver_webhook(
                    channel="slack",
                    webhook_url=action["target"],
                    payload=payload,
                    org_id=org_id,
                    session_id=session_id,
                    event_type="interview_completed",
                    rule_id=action["rule_id"],
                    rule_name=action["rule_name"],
                    slack_channel=action.get("slack_channel"),
                    db=db,
                )
                deliveries.append(nlog)
            elif ch == "teams":
                payload = build_teams_scorecard_payload(
                    candidate_name=candidate_name,
                    role_title=role_title,
                    report=report,
                    report_url=report_url,
                    company_name=resolved_company,
                    rule_name=action["rule_name"],
                )
                nlog = await self._deliver_webhook(
                    channel="teams",
                    webhook_url=action["target"],
                    payload=payload,
                    org_id=org_id,
                    session_id=session_id,
                    event_type="interview_completed",
                    rule_id=action["rule_id"],
                    rule_name=action["rule_name"],
                    db=db,
                )
                deliveries.append(nlog)

        if deliveries:
            self._notified_sessions.add(session_id)

        return {
            "session_id": session_id,
            "event_type": "interview_completed",
            "skipped_duplicate": False,
            "score": score,
            "recommendation": recommendation,
            "report_url": report_url,
            "dispatched_count": len(deliveries),
            "deliveries": deliveries,
        }

    async def notify_technical_issue(
        self,
        *,
        session_id: str,
        candidate_name: str,
        role_title: str,
        issue_type: str,
        description: str,
        org_id: Optional[str] = None,
        company_name: Optional[str] = None,
        device_info: Optional[Dict[str, Any]] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        """Aday teknik sorun bildirdiğinde şirket kurallarına göre İK'ya anlık uyarı gönderir."""
        org_cfg = await self.get_settings(org_id=org_id, db=db, include_secrets=True)
        resolved_company = company_name or await self._resolve_org_name(org_id, db=db)
        session_url = build_session_link(session_id)
        full_detail = description.strip()
        if device_info:
            full_detail = f"{full_detail} | Cihaz: {device_info}"

        actions = evaluate_notification_rules(
            org_settings=org_cfg,
            event_type="technical_issue",
        )

        deliveries: List[Dict[str, Any]] = []
        for action in actions:
            ch = action["channel"]
            if ch == "email":
                email_log = await email_service.send_templated_email(
                    template_key="technical_issue_alert",
                    recipient_email=action["target"],
                    recipient_name="İK Destek Ekibi",
                    variables={
                        "aday_adi": candidate_name,
                        "pozisyon": role_title,
                        "sorun_tipi": issue_type,
                        "detay": full_detail[:500],
                        "link": session_url,
                        "sirket_adi": resolved_company,
                    },
                    org_id=org_id,
                    session_id=session_id,
                    db=db,
                )
                nlog = await self._record_log(
                    org_id=org_id,
                    session_id=session_id,
                    event_type="technical_issue",
                    channel="email",
                    rule_id=action["rule_id"],
                    rule_name=action["rule_name"],
                    target=action["target"],
                    delivery_status="sent" if email_log.get("status") == "sent" else "failed",
                    payload_preview={
                        "subject": email_log.get("subject"),
                        "issue_type": issue_type,
                        "description": full_detail[:300],
                    },
                    error_message=email_log.get("error_message"),
                    db=db,
                )
                deliveries.append(nlog)
            elif ch == "slack":
                payload = build_slack_technical_issue_payload(
                    candidate_name=candidate_name,
                    role_title=role_title,
                    issue_type=issue_type,
                    description=full_detail,
                    session_url=session_url,
                    company_name=resolved_company,
                    channel=action.get("slack_channel"),
                    rule_name=action["rule_name"],
                )
                nlog = await self._deliver_webhook(
                    channel="slack",
                    webhook_url=action["target"],
                    payload=payload,
                    org_id=org_id,
                    session_id=session_id,
                    event_type="technical_issue",
                    rule_id=action["rule_id"],
                    rule_name=action["rule_name"],
                    slack_channel=action.get("slack_channel"),
                    db=db,
                )
                deliveries.append(nlog)
            elif ch == "teams":
                payload = build_teams_technical_issue_payload(
                    candidate_name=candidate_name,
                    role_title=role_title,
                    issue_type=issue_type,
                    description=full_detail,
                    session_url=session_url,
                    company_name=resolved_company,
                    rule_name=action["rule_name"],
                )
                nlog = await self._deliver_webhook(
                    channel="teams",
                    webhook_url=action["target"],
                    payload=payload,
                    org_id=org_id,
                    session_id=session_id,
                    event_type="technical_issue",
                    rule_id=action["rule_id"],
                    rule_name=action["rule_name"],
                    db=db,
                )
                deliveries.append(nlog)

        return {
            "session_id": session_id,
            "event_type": "technical_issue",
            "issue_type": issue_type,
            "dispatched_count": len(deliveries),
            "deliveries": deliveries,
        }

    async def send_test_notification(
        self,
        *,
        channel: str,
        event_type: str = "interview_completed",
        org_id: Optional[str] = None,
        target_email: Optional[str] = None,
        slack_webhook_url: Optional[str] = None,
        slack_channel: Optional[str] = None,
        teams_webhook_url: Optional[str] = None,
        sample_score: int = 88,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        """Seçili kanalda (email / slack / teams) örnek kart veya mail göndererek testi doğrular."""
        ch = channel.strip().lower()
        if ch not in VALID_NOTIFICATION_CHANNELS:
            raise NotificationError(
                status.HTTP_400_BAD_REQUEST,
                "Test kanalı 'email', 'slack' veya 'teams' olmalıdır.",
                code="invalid_channel",
            )

        org_cfg = await self.get_settings(org_id=org_id, db=db, include_secrets=True)
        resolved_company = await self._resolve_org_name(org_id, db=db)
        sample_session_id = str(uuid.uuid4())
        report_url = build_report_link(sample_session_id)
        session_url = build_session_link(sample_session_id)
        sample_rec = (
            "Strong Hire"
            if sample_score >= 85
            else ("Hire" if sample_score >= 72 else ("Lean Hire" if sample_score >= 58 else "No Hire"))
        )
        sample_report = {
            "overall_score": sample_score,
            "hiring_recommendation": sample_rec,
            "executive_summary": (
                "Aday dağıtık sistem mimarisi, PostgreSQL indeksleme ve eşzamanlılık konularında "
                "güçlü pratik derinlik sergiledi."
            ),
            "dimensions": {
                "technical_depth": {"score": min(100, sample_score + 2)},
                "system_design": {"score": sample_score},
                "communication_clarity": {"score": max(0, sample_score - 3)},
                "resume_consistency": {"score": sample_score},
                "barge_in_composure": {"score": min(100, sample_score + 1)},
            },
        }

        if ch == "email":
            recipient = (
                (target_email or "").strip().lower()
                or (org_cfg.get("email_recipients") or [None])[0]
            )
            if not recipient:
                raise NotificationError(
                    status.HTTP_400_BAD_REQUEST,
                    "Test e-postası için alıcı adresi girin veya şirket ayarlarında varsayılan alıcı tanımlayın.",
                    code="missing_email_recipient",
                )
            if event_type == "technical_issue":
                email_log = await email_service.send_templated_email(
                    template_key="technical_issue_alert",
                    recipient_email=recipient,
                    recipient_name="Test İK Alıcısı",
                    variables={
                        "aday_adi": "Test Adayı",
                        "pozisyon": "Senior Backend Engineer",
                        "sorun_tipi": "microphone_disconnected",
                        "detay": "Test teknik sorun uyarısı: Mikrofon bağlantısı koptu.",
                        "link": session_url,
                        "sirket_adi": resolved_company,
                    },
                    org_id=org_id,
                    db=db,
                )
            else:
                email_log = await email_service.send_templated_email(
                    template_key="recruiter_score_summary",
                    recipient_email=recipient,
                    recipient_name="Test İK Alıcısı",
                    variables={
                        "aday_adi": "Test Adayı",
                        "pozisyon": "Senior Backend Engineer",
                        "skor": str(sample_score),
                        "tavsiye": sample_rec,
                        "ozet": sample_report["executive_summary"],
                        "link": report_url,
                        "sirket_adi": resolved_company,
                    },
                    org_id=org_id,
                    db=db,
                )
            log = await self._record_log(
                org_id=org_id,
                session_id=None,
                event_type="test_notification",
                channel="email",
                rule_id=None,
                rule_name="Test Bildirimi",
                target=recipient,
                delivery_status="sent" if email_log.get("status") == "sent" else "failed",
                payload_preview={
                    "subject": email_log.get("subject"),
                    "event_type": event_type,
                    "score": sample_score,
                },
                error_message=email_log.get("error_message"),
                db=db,
            )
            return {"sent": log["status"] in {"sent", "mock_sent"}, "log": log}

        if ch == "slack":
            webhook = _validate_webhook_url(slack_webhook_url, "Slack") or org_cfg.get(
                "slack_webhook_url"
            )
            if not webhook:
                webhook = "mock://slack.local/test"
            target_chan = slack_channel or org_cfg.get("slack_channel") or "#hiring-alerts"
            payload = (
                build_slack_technical_issue_payload(
                    candidate_name="Test Adayı",
                    role_title="Senior Backend Engineer",
                    issue_type="microphone_disconnected",
                    description="Test teknik sorun bildirimi: Aday ses cihazı koptu.",
                    session_url=session_url,
                    company_name=resolved_company,
                    channel=target_chan,
                    rule_name="Test Bildirimi",
                )
                if event_type == "technical_issue"
                else build_slack_scorecard_payload(
                    candidate_name="Test Adayı",
                    role_title="Senior Backend Engineer",
                    report=sample_report,
                    report_url=report_url,
                    company_name=resolved_company,
                    channel=target_chan,
                    rule_name="Test Bildirimi",
                )
            )
            log = await self._deliver_webhook(
                channel="slack",
                webhook_url=webhook,
                payload=payload,
                org_id=org_id,
                session_id=None,
                event_type="test_notification",
                rule_id=None,
                rule_name="Test Bildirimi",
                slack_channel=target_chan,
                db=db,
            )
            return {"sent": log["status"] in {"sent", "mock_sent"}, "log": log}

        webhook = _validate_webhook_url(teams_webhook_url, "Microsoft Teams") or org_cfg.get(
            "teams_webhook_url"
        )
        if not webhook:
            webhook = "mock://teams.local/test"
        payload = (
            build_teams_technical_issue_payload(
                candidate_name="Test Adayı",
                role_title="Senior Backend Engineer",
                issue_type="microphone_disconnected",
                description="Test teknik sorun bildirimi: Aday ses cihazı koptu.",
                session_url=session_url,
                company_name=resolved_company,
                rule_name="Test Bildirimi",
            )
            if event_type == "technical_issue"
            else build_teams_scorecard_payload(
                candidate_name="Test Adayı",
                role_title="Senior Backend Engineer",
                report=sample_report,
                report_url=report_url,
                company_name=resolved_company,
                rule_name="Test Bildirimi",
            )
        )
        log = await self._deliver_webhook(
            channel="teams",
            webhook_url=webhook,
            payload=payload,
            org_id=org_id,
            session_id=None,
            event_type="test_notification",
            rule_id=None,
            rule_name="Test Bildirimi",
            db=db,
        )
        return {"sent": log["status"] in {"sent", "mock_sent"}, "log": log}

    async def complete_interview_and_notify(
        self,
        *,
        session_id: str,
        db: Optional[AsyncSession] = None,
        trigger_source: str = "manual",
        panel_only: bool = False,
        force_regenerate: bool = False,
        force_notify: bool = False,
    ) -> Dict[str, Any]:
        """Mülakat oturumunu tamamlandı olarak işaretler, otomatik Scorecard üretir ve bildirimleri tetikler."""
        from services.session_manager import session_manager

        ctx = await session_manager.get_or_create_session(session_id=session_id)
        existing_report = (ctx.state.get("candidate_profile") or {}).get("evaluation_report")
        if isinstance(existing_report, dict) and existing_report.get("dimensions") and not force_regenerate:
            report = existing_report
        else:
            report = await generate_interview_evaluation(ctx.state)

        now_iso = utc_now().isoformat()
        async with ctx.lock:
            ctx.state["current_stage"] = "completed"
            profile = dict(ctx.state.get("candidate_profile") or {})
            profile["evaluation_report"] = report
            profile["completed_at"] = profile.get("completed_at") or now_iso
            profile["completion_trigger"] = trigger_source
            ctx.state["candidate_profile"] = profile

        await session_manager.persist_session_snapshot(session_id=session_id)

        # DB oturumunu kapat ve raporu kalıcı kaydet
        if is_db_online():
            try:
                session_uuid = _try_uuid(session_id)
                if session_uuid is not None:
                    async def _update_db(sess: AsyncSession) -> None:
                        res = await sess.execute(
                            select(InterviewSession).where(InterviewSession.id == session_uuid)
                        )
                        db_session = res.scalar_one_or_none()
                        if db_session is not None:
                            snapshot = dict(db_session.state_snapshot or {})
                            snapshot["evaluation_report"] = report
                            snapshot["completed_at"] = now_iso
                            snapshot["turn_count"] = ctx.state.get("turn_count", 0)
                            db_session.state_snapshot = snapshot
                            db_session.current_stage = "completed"
                            db_session.is_active = False
                            await sess.commit()

                    if db is not None:
                        await _update_db(db)
                    else:
                        async with AsyncSessionLocal() as sess:
                            await _update_db(sess)
            except Exception as exc:
                if db is not None:
                    try:
                        await db.rollback()
                    except Exception:
                        pass
                logger.debug("Tamamlanan oturum DB güncellemesi atlandı: %s", exc)

        profile_now = ctx.state.get("candidate_profile") or {}
        effective_org_id = ctx.org_id or profile_now.get("org_id")
        candidate_name = str(ctx.state.get("candidate_name") or "Aday")
        role_title = str(ctx.state.get("role_title") or "Senior Backend Developer")

        # Automatic voice completion only publishes the stored scorecard in the workspace.
        if panel_only:
            return {
                "session_id": session_id,
                "status": "completed",
                "completed_at": profile_now["completed_at"],
                "report": report,
                "panel_ready": bool(ctx.org_id),
                "notifications": {"dispatched_count": 0},
            }

        # Aday teşekkür maili (idempotent)
        cand_email = profile_now.get("candidate_email")
        if cand_email:
            try:
                await email_service.send_interview_thank_you_if_needed(
                    session_id=session_id,
                    candidate_name=candidate_name,
                    candidate_email=str(cand_email),
                    role_title=role_title,
                    org_id=effective_org_id,
                    db=db,
                )
            except Exception as exc:
                logger.debug("Otomatik teşekkür maili atlandı: %s", exc)

        # İK & Yönetici bildirimleri (E-posta Skor Özeti + Slack Block Kit + MS Teams Adaptive Card)
        notifications = await self.notify_interview_completed(
            session_id=session_id,
            candidate_name=candidate_name,
            role_title=role_title,
            report=report,
            org_id=effective_org_id,
            db=db,
            force=force_notify,
        )

        return {
            "session_id": session_id,
            "status": "completed",
            "trigger_source": trigger_source,
            "completed_at": profile_now.get("completed_at") or now_iso,
            "report": report,
            "notifications": notifications,
        }


notification_service = NotificationService()
