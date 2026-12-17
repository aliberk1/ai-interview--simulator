"""E-posta Otomasyon Motoru (SMTP TLS, Resend, SendGrid, yerel Outbox/Mock),
şirket bazlı gönderen ayarları, HTML şablon motoru, 24s/2s hatırlatma zamanlayıcısı ve EmailLog servisi (P-05)."""

from __future__ import annotations

import asyncio
import base64
import html
import logging
import re
import secrets
import smtplib
import uuid
from datetime import datetime, timedelta, timezone
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any, Dict, List, Optional, Tuple

import httpx
from fastapi import status
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
from db.models import EmailLog, EmailTemplate, InterviewInvite, OrgEmailSettings, utc_now
from db.session import AsyncSessionLocal, is_db_online

logger = logging.getLogger(__name__)

VALID_EMAIL_PROVIDERS = frozenset({"mock", "outbox", "smtp", "resend", "sendgrid"})
VALID_TEMPLATE_KEYS = frozenset(
    {
        "interview_invite",
        "reminder_24h",
        "reminder_2h",
        "interview_thank_you",
        "interview_scheduled",
        "interview_cancelled",
        "schedule_reminder_15m",
        "ats_second_round",
        "ats_rejection",
        "recruiter_score_summary",
        "technical_issue_alert",
    }
)
_GLOBAL_ORG_KEY = "__global__"

# 1x1 şeffaf GIF baytları (açılma takibi / tracking pixel için)
TRANSPARENT_GIF_BYTES = (
    b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04"
    b"\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
)

DEFAULT_EMAIL_TEMPLATES: Dict[str, Dict[str, str]] = {
    "interview_invite": {
        "name": "Mülakat Davet Maili",
        "subject": "{{sirket_adi}} — {{pozisyon}} Pozisyonu İçin AI Mülakat Davetiniz",
        "html_body": (
            "<div style='font-family:Inter,Arial,sans-serif;max-width:600px;margin:0 auto;"
            "background:#0f172a;color:#f8fafc;padding:28px;border-radius:16px'>"
            "<h2 style='margin:0 0 12px;color:#38bdf8'>Merhaba {{aday_adi}},</h2>"
            "<p style='line-height:1.6;color:#cbd5e1'><strong>{{sirket_adi}}</strong> bünyesindeki "
            "<strong>{{pozisyon}}</strong> pozisyonu için ön görüşme mülakatına davet edildiniz.</p>"
            "<p style='margin:22px 0'>"
            "<a href='{{link}}' style='display:inline-block;padding:12px 22px;background:#4f46e5;"
            "color:#ffffff;text-decoration:none;border-radius:10px;font-weight:600'>"
            "Mülakata Başla</a></p>"
            "<p style='font-size:13px;color:#94a3b8'>Son geçerlilik tarihi: <strong>{{son_tarih}}</strong>. "
            "Bu bağlantı tek kullanımlıktır.</p>"
            "</div>"
        ),
    },
    "reminder_24h": {
        "name": "24 Saat Önce Hatırlatma",
        "subject": "Hatırlatma (24 Saat): {{pozisyon}} Mülakat Davetiniz",
        "html_body": (
            "<div style='font-family:Inter,Arial,sans-serif;max-width:600px;margin:0 auto;"
            "background:#0f172a;color:#f8fafc;padding:28px;border-radius:16px'>"
            "<h2 style='margin:0 0 12px;color:#fbbf24'>Merhaba {{aday_adi}},</h2>"
            "<p style='line-height:1.6;color:#cbd5e1'><strong>{{sirket_adi}}</strong> — "
            "<strong>{{pozisyon}}</strong> pozisyonu için mülakat davetinizin süresinin dolmasına "
            "24 saatten az kaldı.</p>"
            "<p style='margin:22px 0'>"
            "<a href='{{link}}' style='display:inline-block;padding:12px 22px;background:#d97706;"
            "color:#ffffff;text-decoration:none;border-radius:10px;font-weight:600'>"
            "Mülakatı Tamamla</a></p>"
            "<p style='font-size:13px;color:#94a3b8'>Son tarih: <strong>{{son_tarih}}</strong></p>"
            "</div>"
        ),
    },
    "reminder_2h": {
        "name": "2 Saat Önce Son Hatırlatma",
        "subject": "Son Hatırlatma (2 Saat): {{pozisyon}} Mülakatınız",
        "html_body": (
            "<div style='font-family:Inter,Arial,sans-serif;max-width:600px;margin:0 auto;"
            "background:#0f172a;color:#f8fafc;padding:28px;border-radius:16px'>"
            "<h2 style='margin:0 0 12px;color:#fb7185'>Son Çağrı: {{aday_adi}}</h2>"
            "<p style='line-height:1.6;color:#cbd5e1'><strong>{{pozisyon}}</strong> mülakat bağlantınızın "
            "süresi yakında doluyor (<strong>{{son_tarih}}</strong>).</p>"
            "<p style='margin:22px 0'>"
            "<a href='{{link}}' style='display:inline-block;padding:12px 22px;background:#e11d48;"
            "color:#ffffff;text-decoration:none;border-radius:10px;font-weight:600'>"
            "Hemen Katıl</a></p>"
            "</div>"
        ),
    },
    "interview_thank_you": {
        "name": "Mülakat Sonu Teşekkür Maili",
        "subject": "Teşekkürler {{aday_adi}} — {{pozisyon}} Mülakatınız Tamamlandı",
        "html_body": (
            "<div style='font-family:Inter,Arial,sans-serif;max-width:600px;margin:0 auto;"
            "background:#0f172a;color:#f8fafc;padding:28px;border-radius:16px'>"
            "<h2 style='margin:0 0 12px;color:#34d399'>Katılımınız İçin Teşekkürler, {{aday_adi}}</h2>"
            "<p style='line-height:1.6;color:#cbd5e1'><strong>{{sirket_adi}}</strong> — "
            "<strong>{{pozisyon}}</strong> pozisyonu için mülakatınızı başarıyla tamamladınız. "
            "İşe alım ekibimiz değerlendirmeyi tamamladıktan sonra size geri dönüş yapacaktır.</p>"
            "</div>"
        ),
    },
    "interview_scheduled": {
        "name": "Takvim & Toplantı Daveti (.ics)",
        "subject": "Takvim Daveti: {{pozisyon}} Mülakatı ({{son_tarih}})",
        "html_body": (
            "<div style='font-family:Inter,Arial,sans-serif;max-width:600px;margin:0 auto;"
            "background:#0f172a;color:#f8fafc;padding:28px;border-radius:16px'>"
            "<h2 style='margin:0 0 12px;color:#38bdf8'>Mülakatınız Planlandı — {{aday_adi}}</h2>"
            "<p style='line-height:1.6;color:#cbd5e1'><strong>{{sirket_adi}}</strong> — "
            "<strong>{{pozisyon}}</strong> mülakatınız <strong>{{son_tarih}}</strong> tarihinde "
            "gerçekleşmek üzere takvime eklendi. Ekteki <code>.ics</code> dosyasını açarak "
            "takviminize tek tıkla ekleyebilirsiniz.</p>"
            "<p style='margin:22px 0'>"
            "<a href='{{link}}' style='display:inline-block;padding:12px 22px;background:#4f46e5;"
            "color:#ffffff;text-decoration:none;border-radius:10px;font-weight:600'>"
            "Mülakat Bağlantısını Aç</a></p>"
            "</div>"
        ),
    },
    "interview_cancelled": {
        "name": "Mülakat Randevu İptali (.ics)",
        "subject": "İptal Edildi: {{pozisyon}} Mülakat Randevusu",
        "html_body": (
            "<div style='font-family:Inter,Arial,sans-serif;max-width:600px;margin:0 auto;"
            "background:#0f172a;color:#f8fafc;padding:28px;border-radius:16px'>"
            "<h2 style='margin:0 0 12px;color:#fb7185'>Mülakat Randevusu İptal Edildi</h2>"
            "<p style='line-height:1.6;color:#cbd5e1'>Merhaba {{aday_adi}}, "
            "<strong>{{pozisyon}}</strong> pozisyonu için <strong>{{son_tarih}}</strong> tarihli "
            "randevunuz iptal edilmiştir. Dilerseniz davet bağlantınızdan yeni bir saat seçebilirsiniz.</p>"
            "</div>"
        ),
    },
    "schedule_reminder_15m": {
        "name": "Başlangıçtan 15 Dk Önce Hatırlatma",
        "subject": "15 Dakika Kaldı: {{pozisyon}} Mülakatınız Başlıyor",
        "html_body": (
            "<div style='font-family:Inter,Arial,sans-serif;max-width:600px;margin:0 auto;"
            "background:#0f172a;color:#f8fafc;padding:28px;border-radius:16px'>"
            "<h2 style='margin:0 0 12px;color:#34d399'>Hazır mısınız, {{aday_adi}}?</h2>"
            "<p style='line-height:1.6;color:#cbd5e1'><strong>{{sirket_adi}}</strong> — "
            "<strong>{{pozisyon}}</strong> mülakatınız 15 dakika içinde "
            "(<strong>{{son_tarih}}</strong>) başlıyor.</p>"
            "<p style='margin:22px 0'>"
            "<a href='{{link}}' style='display:inline-block;padding:12px 22px;background:#10b981;"
            "color:#ffffff;text-decoration:none;border-radius:10px;font-weight:600'>"
            "Mülakat Odasına Katıl</a></p>"
            "</div>"
        ),
    },
    "ats_second_round": {
        "name": "2. Tur Görüşme Daveti",
        "subject": "{{pozisyon}} — 2. Tur Görüşme Daveti",
        "html_body": "<p>Merhaba {{aday_adi}}, 2. tur görüşmesine davetlisiniz.</p>",
    },
    "ats_rejection": {
        "name": "Yapıcı Geri Bildirimli Ret Maili",
        "subject": "{{pozisyon}} — Başvurunuz Hakkında Geri Bildirim",
        "html_body": "<p>Merhaba {{aday_adi}}, başvurunuz ve zamanınız için teşekkür ederiz.</p>",
    },
    "recruiter_score_summary": {
        "name": "İK & Yönetici Skor Özeti Bildirimi",
        "subject": "Mülakat Tamamlandı: {{aday_adi}} ({{pozisyon}}) — {{skor}}/100 · {{tavsiye}}",
        "html_body": (
            "<div style='font-family:Inter,Arial,sans-serif;max-width:620px;margin:0 auto;"
            "background:#0f172a;color:#f8fafc;padding:28px;border-radius:16px'>"
            "<h2 style='margin:0 0 8px;color:#38bdf8'>Yeni Mülakat Değerlendirmesi Hazır</h2>"
            "<p style='margin:0 0 18px;color:#94a3b8;font-size:13px'>{{sirket_adi}} · {{pozisyon}}</p>"
            "<div style='background:#1e293b;border-radius:12px;padding:16px;margin-bottom:18px'>"
            "<p style='margin:0 0 6px'><strong>Aday:</strong> {{aday_adi}}</p>"
            "<p style='margin:0 0 6px'><strong>Genel Skor:</strong> "
            "<span style='color:#34d399;font-weight:700'>{{skor}} / 100</span></p>"
            "<p style='margin:0 0 6px'><strong>İşe Alım Tavsiyesi:</strong> "
            "<span style='color:#fbbf24;font-weight:700'>{{tavsiye}}</span></p>"
            "<p style='margin:8px 0 0;color:#cbd5e1;font-size:13px'>{{ozet}}</p>"
            "</div>"
            "<p style='margin:22px 0'>"
            "<a href='{{link}}' style='display:inline-block;padding:12px 22px;background:#4f46e5;"
            "color:#ffffff;text-decoration:none;border-radius:10px;font-weight:600'>"
            "Değerlendirme Raporunu Aç</a></p>"
            "</div>"
        ),
    },
    "technical_issue_alert": {
        "name": "Aday Teknik Sorun Bildirimi (İK)",
        "subject": "⚠️ Teknik Sorun Bildirildi: {{aday_adi}} — {{pozisyon}} ({{sorun_tipi}})",
        "html_body": (
            "<div style='font-family:Inter,Arial,sans-serif;max-width:620px;margin:0 auto;"
            "background:#0f172a;color:#f8fafc;padding:28px;border-radius:16px'>"
            "<h2 style='margin:0 0 8px;color:#fb7185'>Aday Teknik Sorun Bildirdi</h2>"
            "<p style='margin:0 0 16px;color:#94a3b8;font-size:13px'>{{sirket_adi}} · {{pozisyon}}</p>"
            "<div style='background:#1e293b;border-left:4px solid #f43f5e;border-radius:10px;padding:16px;margin-bottom:18px'>"
            "<p style='margin:0 0 6px'><strong>Aday:</strong> {{aday_adi}}</p>"
            "<p style='margin:0 0 6px'><strong>Sorun Türü:</strong> {{sorun_tipi}}</p>"
            "<p style='margin:8px 0 0;color:#cbd5e1;font-size:13px'>{{detay}}</p>"
            "</div>"
            "<p style='margin:20px 0'>"
            "<a href='{{link}}' style='display:inline-block;padding:10px 20px;background:#e11d48;"
            "color:#ffffff;text-decoration:none;border-radius:10px;font-weight:600'>"
            "Oturumu İncele</a></p>"
            "</div>"
        ),
    },
}

_VAR_TOKEN_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")
_TAG_STRIP_RE = re.compile(r"<[^>]+>")


class EmailError(Exception):
    """E-posta yapılandırma, şablon veya gönderim hatası."""

    def __init__(self, status_code: int, detail: str, code: str = "email_error") -> None:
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


def _mask_secret(secret: Optional[str]) -> Optional[str]:
    if not secret:
        return None
    if len(secret) <= 4:
        return "****"
    return f"{secret[:2]}{'*' * min(12, len(secret) - 4)}{secret[-2:]}"


def _build_variable_map(variables: Dict[str, Any]) -> Dict[str, str]:
    aday_adi = str(variables.get("aday_adi") or variables.get("candidate_name") or "Aday")
    pozisyon = str(
        variables.get("pozisyon") or variables.get("role_title") or "Senior Backend Developer"
    )
    link = str(variables.get("link") or variables.get("invite_url") or "#")
    son_tarih = str(variables.get("son_tarih") or variables.get("deadline") or "72 saat içinde")
    sirket_adi = str(
        variables.get("sirket_adi") or variables.get("company_name") or settings.APP_NAME
    )
    merged = {str(k): str(v) for k, v in variables.items() if v is not None}
    merged.update(
        {
            "aday_adi": aday_adi,
            "candidate_name": aday_adi,
            "pozisyon": pozisyon,
            "role_title": pozisyon,
            "link": link,
            "invite_url": link,
            "son_tarih": son_tarih,
            "deadline": son_tarih,
            "sirket_adi": sirket_adi,
            "company_name": sirket_adi,
        }
    )
    return merged


def render_email_template(
    subject_template: str,
    html_template: str,
    variables: Dict[str, Any],
    *,
    tracking_id: Optional[str] = None,
) -> Tuple[str, str, str]:
    """`{{aday_adi}}`, `{{pozisyon}}`, `{{link}}`, `{{son_tarih}}` değişkenlerini güvenli biçimde işler."""
    vmap = _build_variable_map(variables)

    def _replace_subject(match: re.Match[str]) -> str:
        key = match.group(1)
        return vmap.get(key, match.group(0))

    def _replace_html(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in vmap:
            return match.group(0)
        raw_val = vmap[key]
        if key in {"link", "invite_url"}:
            return html.escape(raw_val, quote=True)
        return html.escape(raw_val, quote=True)

    rendered_subject = _VAR_TOKEN_RE.sub(_replace_subject, subject_template or "").strip()
    rendered_html = _VAR_TOKEN_RE.sub(_replace_html, html_template or "")

    if tracking_id:
        base = (settings.INVITE_BASE_URL or "").strip().rstrip("/")
        pixel_url = f"{base}/api/v1/emails/track/{tracking_id}.gif"
        rendered_html += (
            f'<img src="{html.escape(pixel_url, quote=True)}" '
            'width="1" height="1" alt="" style="display:none" />'
        )

    plain_text = re.sub(r"\s+", " ", _TAG_STRIP_RE.sub(" ", rendered_html)).strip()
    return rendered_subject, rendered_html, plain_text


def _send_via_smtp_sync(
    *,
    host: str,
    port: int,
    username: Optional[str],
    password: Optional[str],
    use_tls: bool,
    from_email: str,
    from_name: str,
    reply_to: Optional[str],
    to_email: str,
    subject: str,
    plain_body: str,
    html_body: str,
    attachments: Optional[List[Dict[str, str]]] = None,
) -> None:
    root = MIMEMultipart("mixed")
    root["Subject"] = subject
    root["From"] = f"{from_name} <{from_email}>" if from_name else from_email
    root["To"] = to_email
    if reply_to:
        root["Reply-To"] = reply_to

    alt = MIMEMultipart("alternative")
    alt.attach(MIMEText(plain_body, "plain", "utf-8"))
    alt.attach(MIMEText(html_body, "html", "utf-8"))
    root.attach(alt)

    for att in attachments or []:
        ctype = att.get("content_type", "application/octet-stream")
        maintype, _, subtype = ctype.split(";")[0].partition("/")
        part = MIMEBase(maintype or "application", subtype or "octet-stream")
        raw_content = att.get("content", "")
        part.set_payload(raw_content.encode("utf-8") if isinstance(raw_content, str) else raw_content)
        encoders.encode_base64(part)
        filename = att.get("filename", "attachment.ics")
        part.add_header("Content-Disposition", "attachment", filename=filename)
        if "method=" in ctype:
            part.add_header("Content-Type", ctype)
        root.attach(part)

    with smtplib.SMTP(host, port, timeout=15) as server:
        server.ehlo()
        if use_tls:
            server.starttls()
            server.ehlo()
        if username and password:
            server.login(username, password)
        server.sendmail(from_email, [to_email], root.as_string())


async def _send_via_resend(
    *,
    api_key: str,
    from_email: str,
    from_name: str,
    reply_to: Optional[str],
    to_email: str,
    subject: str,
    html_body: str,
    attachments: Optional[List[Dict[str, str]]] = None,
) -> None:
    payload: Dict[str, Any] = {
        "from": f"{from_name} <{from_email}>" if from_name else from_email,
        "to": [to_email],
        "subject": subject,
        "html": html_body,
    }
    if reply_to:
        payload["reply_to"] = reply_to
    if attachments:
        payload["attachments"] = [
            {
                "filename": att.get("filename", "invite.ics"),
                "content": base64.b64encode(str(att.get("content", "")).encode("utf-8")).decode(
                    "ascii"
                ),
            }
            for att in attachments
        ]
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://api.resend.com/emails",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=payload,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"Resend API HTTP {resp.status_code}: {resp.text[:240]}")


async def _send_via_sendgrid(
    *,
    api_key: str,
    from_email: str,
    from_name: str,
    reply_to: Optional[str],
    to_email: str,
    subject: str,
    plain_body: str,
    html_body: str,
    attachments: Optional[List[Dict[str, str]]] = None,
) -> None:
    payload: Dict[str, Any] = {
        "personalizations": [{"to": [{"email": to_email}]}],
        "from": {"email": from_email, "name": from_name or from_email},
        "subject": subject,
        "content": [
            {"type": "text/plain", "value": plain_body},
            {"type": "text/html", "value": html_body},
        ],
    }
    if reply_to:
        payload["reply_to"] = {"email": reply_to}
    if attachments:
        payload["attachments"] = [
            {
                "filename": att.get("filename", "invite.ics"),
                "type": att.get("content_type", "text/calendar"),
                "content": base64.b64encode(str(att.get("content", "")).encode("utf-8")).decode(
                    "ascii"
                ),
            }
            for att in attachments
        ]
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://api.sendgrid.com/v3/mail/send",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json=payload,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"SendGrid API HTTP {resp.status_code}: {resp.text[:240]}")


class EmailService:
    """Multi-tenant e-posta gönderici, şablon yöneticisi, log takipçisi ve hatırlatma zamanlayıcısı."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._settings_by_org: Dict[str, Dict[str, Any]] = {}
        self._templates_by_org: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self._logs: List[Dict[str, Any]] = []
        self._outbox: List[Dict[str, Any]] = []
        self._scheduler_task: Optional[asyncio.Task[Any]] = None

    def reset_in_memory_state(self) -> None:
        self._settings_by_org.clear()
        self._templates_by_org.clear()
        self._logs.clear()
        self._outbox.clear()

    def _default_settings_dict(self, org_id: Optional[str]) -> Dict[str, Any]:
        default_provider = (settings.EMAIL_PROVIDER or "mock").strip().lower()
        if default_provider not in VALID_EMAIL_PROVIDERS:
            default_provider = "mock"
        api_key = settings.RESEND_API_KEY or settings.SENDGRID_API_KEY or None
        return {
            "org_id": org_id,
            "provider": default_provider,
            "from_email": settings.EMAIL_FROM_ADDRESS,
            "from_name": settings.EMAIL_FROM_NAME,
            "reply_to": None,
            "smtp_host": settings.SMTP_HOST or None,
            "smtp_port": int(settings.SMTP_PORT),
            "smtp_username": settings.SMTP_USERNAME or None,
            "smtp_password": settings.SMTP_PASSWORD or None,
            "smtp_use_tls": bool(settings.SMTP_USE_TLS),
            "api_key": api_key,
        }

    def _format_settings_public(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "org_id": raw.get("org_id"),
            "provider": raw.get("provider", "mock"),
            "from_email": raw.get("from_email") or settings.EMAIL_FROM_ADDRESS,
            "from_name": raw.get("from_name") or settings.EMAIL_FROM_NAME,
            "reply_to": raw.get("reply_to"),
            "smtp_host": raw.get("smtp_host"),
            "smtp_port": int(raw.get("smtp_port") or 587),
            "smtp_username": raw.get("smtp_username"),
            "smtp_password_masked": _mask_secret(raw.get("smtp_password")),
            "has_smtp_password": bool(raw.get("smtp_password")),
            "smtp_use_tls": bool(raw.get("smtp_use_tls", True)),
            "api_key_masked": _mask_secret(raw.get("api_key")),
            "has_api_key": bool(raw.get("api_key")),
        }

    async def _get_raw_settings(
        self,
        org_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        org_key = str(org_id).strip() if org_id else _GLOBAL_ORG_KEY
        org_uuid = _try_uuid(org_id)

        if db is not None and is_db_online():
            try:
                stmt = (
                    select(OrgEmailSettings).where(OrgEmailSettings.org_id == org_uuid)
                    if org_uuid is not None
                    else select(OrgEmailSettings).where(OrgEmailSettings.org_id.is_(None))
                )
                row = (await db.execute(stmt)).scalar_one_or_none()
                if row is not None:
                    return {
                        "org_id": str(row.org_id) if row.org_id else None,
                        "provider": row.provider,
                        "from_email": row.from_email,
                        "from_name": row.from_name,
                        "reply_to": row.reply_to,
                        "smtp_host": row.smtp_host,
                        "smtp_port": row.smtp_port,
                        "smtp_username": row.smtp_username,
                        "smtp_password": row.smtp_password,
                        "smtp_use_tls": row.smtp_use_tls,
                        "api_key": row.api_key,
                    }
            except Exception as exc:
                logger.warning("E-posta ayarları DB okuma atlandı: %s", exc)

        async with self._lock:
            stored = self._settings_by_org.get(org_key)
            if stored is not None:
                return dict(stored)
        return self._default_settings_dict(org_id)

    async def get_org_settings(
        self,
        org_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        raw = await self._get_raw_settings(org_id=org_id, db=db)
        return self._format_settings_public(raw)

    async def update_org_settings(
        self,
        *,
        org_id: Optional[str] = None,
        updates: Dict[str, Any],
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        current = await self._get_raw_settings(org_id=org_id, db=db)
        merged = dict(current)

        if "provider" in updates and updates["provider"] is not None:
            prov = str(updates["provider"]).strip().lower()
            if prov not in VALID_EMAIL_PROVIDERS:
                raise EmailError(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Geçersiz e-posta sağlayıcısı: {prov}",
                )
            merged["provider"] = prov

        for field in (
            "from_email",
            "from_name",
            "reply_to",
            "smtp_host",
            "smtp_port",
            "smtp_username",
            "smtp_password",
            "smtp_use_tls",
            "api_key",
        ):
            if field in updates and updates[field] is not None:
                val = updates[field]
                if isinstance(val, str):
                    val = val.strip()
                    if field in {"smtp_password", "api_key"} and val == "":
                        continue
                    merged[field] = val or None
                else:
                    merged[field] = val

        org_key = str(org_id).strip() if org_id else _GLOBAL_ORG_KEY
        org_uuid = _try_uuid(org_id)
        now = utc_now()

        if db is not None and is_db_online():
            try:
                stmt = (
                    select(OrgEmailSettings).where(OrgEmailSettings.org_id == org_uuid)
                    if org_uuid is not None
                    else select(OrgEmailSettings).where(OrgEmailSettings.org_id.is_(None))
                )
                row = (await db.execute(stmt)).scalar_one_or_none()
                if row is None:
                    row = OrgEmailSettings(
                        id=uuid.uuid4(),
                        org_id=org_uuid,
                        provider=merged["provider"],
                        from_email=merged["from_email"] or settings.EMAIL_FROM_ADDRESS,
                        from_name=merged["from_name"] or settings.EMAIL_FROM_NAME,
                        reply_to=merged.get("reply_to"),
                        smtp_host=merged.get("smtp_host"),
                        smtp_port=int(merged.get("smtp_port") or 587),
                        smtp_username=merged.get("smtp_username"),
                        smtp_password=merged.get("smtp_password"),
                        smtp_use_tls=bool(merged.get("smtp_use_tls", True)),
                        api_key=merged.get("api_key"),
                        created_at=now,
                        updated_at=now,
                    )
                    db.add(row)
                else:
                    row.provider = merged["provider"]
                    row.from_email = merged["from_email"] or settings.EMAIL_FROM_ADDRESS
                    row.from_name = merged["from_name"] or settings.EMAIL_FROM_NAME
                    row.reply_to = merged.get("reply_to")
                    row.smtp_host = merged.get("smtp_host")
                    row.smtp_port = int(merged.get("smtp_port") or 587)
                    row.smtp_username = merged.get("smtp_username")
                    row.smtp_password = merged.get("smtp_password")
                    row.smtp_use_tls = bool(merged.get("smtp_use_tls", True))
                    row.api_key = merged.get("api_key")
                    row.updated_at = now
                await db.commit()
                return self._format_settings_public(merged)
            except Exception as exc:
                logger.warning("E-posta ayarları DB kaydı atlandı: %s", exc)
                try:
                    await db.rollback()
                except Exception:
                    pass

        async with self._lock:
            self._settings_by_org[org_key] = merged
        return self._format_settings_public(merged)

    async def get_template(
        self,
        template_key: str,
        *,
        org_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        key = (template_key or "").strip().lower()
        if key not in VALID_TEMPLATE_KEYS:
            raise EmailError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Bilinmeyen e-posta şablonu: {template_key}",
            )
        default_tpl = DEFAULT_EMAIL_TEMPLATES[key]
        org_key = str(org_id).strip() if org_id else _GLOBAL_ORG_KEY
        org_uuid = _try_uuid(org_id)

        if db is not None and is_db_online():
            try:
                stmt = select(EmailTemplate).where(
                    EmailTemplate.template_key == key,
                    EmailTemplate.org_id == org_uuid
                    if org_uuid is not None
                    else EmailTemplate.org_id.is_(None),
                )
                row = (await db.execute(stmt)).scalar_one_or_none()
                if row is not None:
                    return {
                        "template_key": row.template_key,
                        "name": row.name,
                        "subject": row.subject,
                        "html_body": row.html_body,
                        "is_active": row.is_active,
                        "is_custom": True,
                        "org_id": str(row.org_id) if row.org_id else None,
                    }
            except Exception as exc:
                logger.warning("Şablon DB okuma atlandı: %s", exc)

        async with self._lock:
            custom = self._templates_by_org.get((org_key, key))
        if custom is not None:
            return {**custom, "is_custom": True}

        return {
            "template_key": key,
            "name": default_tpl["name"],
            "subject": default_tpl["subject"],
            "html_body": default_tpl["html_body"],
            "is_active": True,
            "is_custom": False,
            "org_id": org_id,
        }

    async def list_templates(
        self,
        *,
        org_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for key in ("interview_invite", "reminder_24h", "reminder_2h", "interview_thank_you"):
            out.append(await self.get_template(key, org_id=org_id, db=db))
        return out

    async def upsert_template(
        self,
        template_key: str,
        *,
        org_id: Optional[str] = None,
        name: Optional[str] = None,
        subject: str,
        html_body: str,
        is_active: bool = True,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        key = (template_key or "").strip().lower()
        if key not in VALID_TEMPLATE_KEYS:
            raise EmailError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Bilinmeyen e-posta şablonu: {template_key}",
            )
        clean_name = (name or DEFAULT_EMAIL_TEMPLATES[key]["name"]).strip()
        clean_subject = (subject or "").strip()
        clean_html = (html_body or "").strip()
        if not clean_subject or not clean_html:
            raise EmailError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Şablon konusu ve HTML içeriği boş olamaz.",
            )

        org_key = str(org_id).strip() if org_id else _GLOBAL_ORG_KEY
        org_uuid = _try_uuid(org_id)
        now = utc_now()

        if db is not None and is_db_online():
            try:
                stmt = select(EmailTemplate).where(
                    EmailTemplate.template_key == key,
                    EmailTemplate.org_id == org_uuid
                    if org_uuid is not None
                    else EmailTemplate.org_id.is_(None),
                )
                row = (await db.execute(stmt)).scalar_one_or_none()
                if row is None:
                    row = EmailTemplate(
                        id=uuid.uuid4(),
                        org_id=org_uuid,
                        template_key=key,
                        name=clean_name,
                        subject=clean_subject,
                        html_body=clean_html,
                        is_active=bool(is_active),
                        created_at=now,
                        updated_at=now,
                    )
                    db.add(row)
                else:
                    row.name = clean_name
                    row.subject = clean_subject
                    row.html_body = clean_html
                    row.is_active = bool(is_active)
                    row.updated_at = now
                await db.commit()
                return {
                    "template_key": key,
                    "name": clean_name,
                    "subject": clean_subject,
                    "html_body": clean_html,
                    "is_active": bool(is_active),
                    "is_custom": True,
                    "org_id": str(org_uuid) if org_uuid else None,
                }
            except Exception as exc:
                logger.warning("Şablon DB kaydı atlandı: %s", exc)
                try:
                    await db.rollback()
                except Exception:
                    pass

        rec = {
            "template_key": key,
            "name": clean_name,
            "subject": clean_subject,
            "html_body": clean_html,
            "is_active": bool(is_active),
            "org_id": org_id,
        }
        async with self._lock:
            self._templates_by_org[(org_key, key)] = rec
        return {**rec, "is_custom": True}

    async def send_templated_email(
        self,
        *,
        template_key: str,
        recipient_email: str,
        recipient_name: Optional[str] = None,
        variables: Optional[Dict[str, Any]] = None,
        org_id: Optional[str] = None,
        session_id: Optional[str] = None,
        invite_token: Optional[str] = None,
        attachments: Optional[List[Dict[str, str]]] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        clean_recipient = (recipient_email or "").strip().lower()
        if not clean_recipient or "@" not in clean_recipient:
            raise EmailError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Geçerli bir alıcı e-posta adresi gereklidir.",
            )

        cfg = await self._get_raw_settings(org_id=org_id, db=db)
        tpl = await self.get_template(template_key, org_id=org_id, db=db)
        tracking_id = secrets.token_urlsafe(18)

        vars_payload = dict(variables or {})
        if recipient_name and "aday_adi" not in vars_payload:
            vars_payload["aday_adi"] = recipient_name
        if cfg.get("from_name") and "sirket_adi" not in vars_payload:
            vars_payload["sirket_adi"] = cfg["from_name"]

        subject, rendered_html, plain_text = render_email_template(
            tpl["subject"],
            tpl["html_body"],
            vars_payload,
            tracking_id=tracking_id,
        )

        provider = (cfg.get("provider") or "mock").strip().lower()
        from_email = cfg.get("from_email") or settings.EMAIL_FROM_ADDRESS
        from_name = cfg.get("from_name") or settings.EMAIL_FROM_NAME
        reply_to = cfg.get("reply_to")

        delivery_status = "sent"
        error_message: Optional[str] = None

        try:
            if provider == "smtp":
                if not cfg.get("smtp_host"):
                    raise RuntimeError("SMTP sunucu adresi (smtp_host) tanımlı değil.")
                await asyncio.to_thread(
                    _send_via_smtp_sync,
                    host=str(cfg["smtp_host"]),
                    port=int(cfg.get("smtp_port") or 587),
                    username=cfg.get("smtp_username"),
                    password=cfg.get("smtp_password"),
                    use_tls=bool(cfg.get("smtp_use_tls", True)),
                    from_email=from_email,
                    from_name=from_name,
                    reply_to=reply_to,
                    to_email=clean_recipient,
                    subject=subject,
                    plain_body=plain_text,
                    html_body=rendered_html,
                    attachments=attachments,
                )
            elif provider == "resend":
                api_key = cfg.get("api_key") or settings.RESEND_API_KEY
                if not api_key:
                    raise RuntimeError("Resend API anahtarı (api_key) tanımlı değil.")
                await _send_via_resend(
                    api_key=api_key,
                    from_email=from_email,
                    from_name=from_name,
                    reply_to=reply_to,
                    to_email=clean_recipient,
                    subject=subject,
                    html_body=rendered_html,
                    attachments=attachments,
                )
            elif provider == "sendgrid":
                api_key = cfg.get("api_key") or settings.SENDGRID_API_KEY
                if not api_key:
                    raise RuntimeError("SendGrid API anahtarı (api_key) tanımlı değil.")
                await _send_via_sendgrid(
                    api_key=api_key,
                    from_email=from_email,
                    from_name=from_name,
                    reply_to=reply_to,
                    to_email=clean_recipient,
                    subject=subject,
                    plain_body=plain_text,
                    html_body=rendered_html,
                    attachments=attachments,
                )
            else:
                # Yerel geliştirme & test için mock / outbox sürücüsü
                async with self._lock:
                    self._outbox.append(
                        {
                            "to": clean_recipient,
                            "from": from_email,
                            "subject": subject,
                            "html": rendered_html,
                            "text": plain_text,
                            "template_key": tpl["template_key"],
                            "tracking_id": tracking_id,
                            "org_id": org_id,
                            "attachments": list(attachments or []),
                        }
                    )
        except Exception as exc:
            delivery_status = "failed"
            error_message = str(exc)
            logger.warning(
                "E-posta gönderimi başarısız (provider=%s, to=%s): %s",
                provider,
                clean_recipient,
                exc,
            )

        now = utc_now()
        log_id = uuid.uuid4()
        org_uuid = _try_uuid(org_id)
        sess_uuid = _try_uuid(session_id)

        log_dict: Dict[str, Any] = {
            "id": str(log_id),
            "org_id": str(org_uuid) if org_uuid else None,
            "session_id": str(sess_uuid) if sess_uuid else None,
            "invite_token": invite_token,
            "template_key": tpl["template_key"],
            "recipient_email": clean_recipient,
            "recipient_name": recipient_name,
            "from_email": from_email,
            "subject": subject,
            "rendered_html": rendered_html,
            "provider": provider,
            "status": delivery_status,
            "error_message": error_message,
            "tracking_id": tracking_id,
            "opened_at": None,
            "sent_at": now.isoformat(),
        }

        stored_in_db = False
        if db is not None and is_db_online():
            try:
                db.add(
                    EmailLog(
                        id=log_id,
                        org_id=org_uuid,
                        session_id=sess_uuid,
                        invite_token=invite_token,
                        template_key=tpl["template_key"],
                        recipient_email=clean_recipient,
                        recipient_name=recipient_name,
                        from_email=from_email,
                        subject=subject,
                        rendered_html=rendered_html,
                        provider=provider,
                        status=delivery_status,
                        error_message=error_message,
                        tracking_id=tracking_id,
                        opened_at=None,
                        sent_at=now,
                        created_at=now,
                    )
                )
                await db.commit()
                stored_in_db = True
            except Exception as exc:
                logger.warning("EmailLog DB kaydı atlandı: %s", exc)
                try:
                    await db.rollback()
                except Exception:
                    pass

        if not stored_in_db:
            async with self._lock:
                self._logs.append(log_dict)
        return log_dict

    async def has_email_log(
        self,
        *,
        template_key: str,
        invite_token: Optional[str] = None,
        session_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> bool:
        if db is not None and is_db_online():
            try:
                stmt = select(EmailLog.id).where(EmailLog.template_key == template_key)
                if invite_token:
                    stmt = stmt.where(EmailLog.invite_token == invite_token)
                if session_id:
                    sid = _try_uuid(session_id)
                    if sid is not None:
                        stmt = stmt.where(EmailLog.session_id == sid)
                if (await db.execute(stmt.limit(1))).scalar_one_or_none() is not None:
                    return True
            except Exception:
                pass

        async with self._lock:
            for item in self._logs:
                if item["template_key"] != template_key:
                    continue
                if invite_token and item.get("invite_token") != invite_token:
                    continue
                if session_id and item.get("session_id") != str(session_id):
                    continue
                return True
        return False

    async def list_logs(
        self,
        *,
        org_id: Optional[str] = None,
        template_key: Optional[str] = None,
        limit: int = 50,
        db: Optional[AsyncSession] = None,
    ) -> List[Dict[str, Any]]:
        target_org = str(org_id).strip() if org_id else None

        if db is not None and is_db_online():
            try:
                stmt = select(EmailLog)
                if target_org:
                    stmt = stmt.where(EmailLog.org_id == uuid.UUID(target_org))
                if template_key:
                    stmt = stmt.where(EmailLog.template_key == template_key)
                stmt = stmt.order_by(desc(EmailLog.sent_at)).limit(limit)
                rows = (await db.execute(stmt)).scalars().all()
                return [
                    {
                        "id": str(r.id),
                        "org_id": str(r.org_id) if r.org_id else None,
                        "session_id": str(r.session_id) if r.session_id else None,
                        "invite_token": r.invite_token,
                        "template_key": r.template_key,
                        "recipient_email": r.recipient_email,
                        "recipient_name": r.recipient_name,
                        "from_email": r.from_email,
                        "subject": r.subject,
                        "provider": r.provider,
                        "status": r.status,
                        "error_message": r.error_message,
                        "tracking_id": r.tracking_id,
                        "opened_at": _ensure_utc(r.opened_at).isoformat() if r.opened_at else None,
                        "sent_at": _ensure_utc(r.sent_at).isoformat() if r.sent_at else None,
                    }
                    for r in rows
                ]
            except Exception as exc:
                logger.warning("EmailLog DB listeleme atlandı: %s", exc)

        async with self._lock:
            items = list(self._logs)
        if target_org:
            items = [i for i in items if str(i.get("org_id") or "") == target_org]
        if template_key:
            items = [i for i in items if i.get("template_key") == template_key]
        items.sort(key=lambda i: i.get("sent_at") or "", reverse=True)
        return [
            {k: v for k, v in item.items() if k != "rendered_html"}
            for item in items[:limit]
        ]

    async def mark_opened(
        self,
        tracking_id: str,
        *,
        db: Optional[AsyncSession] = None,
    ) -> bool:
        clean_tid = (tracking_id or "").strip()
        if not clean_tid:
            return False
        now = utc_now()

        if db is not None and is_db_online():
            try:
                row = (
                    await db.execute(select(EmailLog).where(EmailLog.tracking_id == clean_tid))
                ).scalar_one_or_none()
                if row is not None:
                    row.status = "opened"
                    if row.opened_at is None:
                        row.opened_at = now
                    await db.commit()
                    return True
            except Exception:
                try:
                    await db.rollback()
                except Exception:
                    pass

        async with self._lock:
            for item in self._logs:
                if item.get("tracking_id") == clean_tid:
                    item["status"] = "opened"
                    if item.get("opened_at") is None:
                        item["opened_at"] = now.isoformat()
                    return True
        return False

    async def send_interview_thank_you_if_needed(
        self,
        *,
        session_id: str,
        candidate_name: str,
        candidate_email: Optional[str],
        role_title: str,
        org_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Optional[Dict[str, Any]]:
        if not candidate_email or "@" not in candidate_email:
            return None
        already_sent = await self.has_email_log(
            template_key="interview_thank_you",
            session_id=session_id,
            db=db,
        )
        if already_sent:
            return None
        return await self.send_templated_email(
            template_key="interview_thank_you",
            recipient_email=candidate_email,
            recipient_name=candidate_name,
            variables={
                "aday_adi": candidate_name,
                "pozisyon": role_title,
            },
            org_id=org_id,
            session_id=session_id,
            db=db,
        )

    async def process_due_reminders(
        self,
        *,
        now: Optional[datetime] = None,
        org_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        """Süresi dolmamış ve kullanılmamış aday davetleri için 24 saat ve 2 saat hatırlatma maillerini gönderir."""
        current_time = _ensure_utc(now) or utc_now()
        target_org = str(org_id).strip() if org_id else None
        candidates_to_check: List[Dict[str, Any]] = []

        if db is not None and is_db_online():
            try:
                stmt = select(InterviewInvite).where(
                    InterviewInvite.used_at.is_(None),
                    InterviewInvite.candidate_email.is_not(None),
                    InterviewInvite.expires_at > current_time,
                )
                if target_org:
                    stmt = stmt.where(InterviewInvite.org_id == uuid.UUID(target_org))
                rows = (await db.execute(stmt)).scalars().all()
                for r in rows:
                    candidates_to_check.append(
                        {
                            "token": r.token,
                            "session_id": str(r.session_id),
                            "org_id": str(r.org_id) if r.org_id else None,
                            "candidate_name": r.candidate_name or "Aday",
                            "candidate_email": r.candidate_email,
                            "role_title": r.role_title or "Senior Backend Developer",
                            "expires_at": _ensure_utc(r.expires_at),
                        }
                    )
            except Exception as exc:
                logger.warning("Hatırlatma DB sorgusu atlandı: %s", exc)

        if not candidates_to_check:
            from services.auth_service import auth_service

            for rec in list(auth_service._invites_by_token.values()):
                if rec.get("used_at") is not None or not rec.get("candidate_email"):
                    continue
                exp = _ensure_utc(rec.get("expires_at"))
                if exp is None or exp <= current_time:
                    continue
                if target_org and str(rec.get("org_id") or "") != target_org:
                    continue
                candidates_to_check.append(
                    {
                        "token": rec["token"],
                        "session_id": rec["session_id"],
                        "org_id": rec.get("org_id"),
                        "candidate_name": rec.get("candidate_name") or "Aday",
                        "candidate_email": rec.get("candidate_email"),
                        "role_title": rec.get("role_title") or "Senior Backend Developer",
                        "expires_at": exp,
                    }
                )

        sent_24h = 0
        sent_2h = 0
        dispatched: List[Dict[str, Any]] = []

        base = (settings.INVITE_BASE_URL or "").strip().rstrip("/")
        for inv in candidates_to_check:
            exp = inv["expires_at"]
            if exp is None:
                continue
            remaining = exp - current_time
            template_to_send: Optional[str] = None
            if timedelta(seconds=0) < remaining <= timedelta(hours=2):
                template_to_send = "reminder_2h"
            elif timedelta(hours=2) < remaining <= timedelta(hours=24):
                template_to_send = "reminder_24h"
            if template_to_send is None:
                continue

            already = await self.has_email_log(
                template_key=template_to_send,
                invite_token=inv["token"],
                db=db,
            )
            if already:
                continue

            link_url = f"{base}/api/v1/invites/{inv['token']}" if base else f"/api/v1/invites/{inv['token']}"
            log_entry = await self.send_templated_email(
                template_key=template_to_send,
                recipient_email=inv["candidate_email"],
                recipient_name=inv["candidate_name"],
                variables={
                    "aday_adi": inv["candidate_name"],
                    "pozisyon": inv["role_title"],
                    "link": link_url,
                    "son_tarih": exp.strftime("%d.%m.%Y %H:%M UTC"),
                },
                org_id=inv.get("org_id"),
                session_id=inv["session_id"],
                invite_token=inv["token"],
                db=db,
            )
            dispatched.append(log_entry)
            if template_to_send == "reminder_24h":
                sent_24h += 1
            else:
                sent_2h += 1

        sent_15m = 0
        try:
            from services.calendar_service import calendar_service

            rem_15 = await calendar_service.process_due_15m_reminders(
                now=current_time,
                org_id=org_id,
                db=db,
            )
            sent_15m = int(rem_15.get("sent_15m") or 0)
        except Exception as exc:
            logger.debug("15 dk randevu hatırlatma kontrolü atlandı: %s", exc)

        return {
            "checked_invites": len(candidates_to_check),
            "sent_24h": sent_24h,
            "sent_2h": sent_2h,
            "sent_15m": sent_15m,
            "total_sent": len(dispatched) + sent_15m,
        }

    def start_reminder_scheduler(self) -> None:
        if (
            not settings.EMAIL_REMINDER_SCHEDULER_ENABLED
            or settings.APP_ENV == "test"
            or (self._scheduler_task is not None and not self._scheduler_task.done())
        ):
            return

        async def _loop() -> None:
            interval = max(30, int(settings.EMAIL_REMINDER_INTERVAL_SECONDS))
            while True:
                try:
                    await asyncio.sleep(interval)
                    if is_db_online():
                        async with AsyncSessionLocal() as db:
                            await self.process_due_reminders(db=db)
                    else:
                        await self.process_due_reminders()
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    logger.warning("Hatırlatma zamanlayıcısı döngü hatası: %s", exc)

        self._scheduler_task = asyncio.create_task(_loop(), name="email-reminder-scheduler")

    async def stop_reminder_scheduler(self) -> None:
        task = self._scheduler_task
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._scheduler_task = None


email_service = EmailService()
