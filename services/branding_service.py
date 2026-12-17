"""Şirket markalaması (White-Label logo/renk/karşılama) ve herkese açık kariyer başvuru yardımcıları (P-03)."""

from __future__ import annotations

import html
import re
import uuid
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import Organization
from db.session import is_db_online
from services.auth_service import auth_service

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_SLUG_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

DEFAULT_BRAND_COLOR = "#4f46e5"


def slugify_text(text: str) -> str:
    tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosucgiosu")
    norm = (text or "").translate(tr_map).lower().strip()
    slug = _SLUG_NON_ALNUM_RE.sub("-", norm).strip("-")
    return slug or "pozisyon"


def validate_brand_color(color: Optional[str]) -> str:
    cleaned = (color or DEFAULT_BRAND_COLOR).strip()
    if not _HEX_COLOR_RE.match(cleaned):
        raise ValueError("Geçerli bir 6 haneli HEX marka rengi girin (örn. #4f46e5).")
    return cleaned.lower()


def validate_logo_url(url: Optional[str]) -> str:
    cleaned = (url or "").strip()
    if not cleaned:
        return ""
    if cleaned.startswith("/frontend/"):
        return cleaned
    parts = urlsplit(cleaned)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("Logo URL adresi geçerli bir http://, https:// veya /frontend/ yolu olmalıdır.")
    return cleaned


class BrandingService:
    def __init__(self) -> None:
        self._branding_by_org: Dict[str, Dict[str, Any]] = {}

    def reset(self) -> None:
        self._branding_by_org.clear()

    def _default_record(
        self,
        org_id: str,
        org_slug: str = "",
        company_name: str = "Prova",
    ) -> Dict[str, Any]:
        return {
            "org_id": org_id,
            "org_slug": org_slug or "workspace",
            "company_name": company_name or "Prova",
            "logo_url": "",
            "brand_color": DEFAULT_BRAND_COLOR,
            "welcome_message": "Rolünü ve görüşme tarzını seç, pratiğe başla.",
        }

    async def get_branding(
        self,
        org_id: str,
        *,
        org_slug: str = "",
        company_name: str = "",
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        if org_id in self._branding_by_org:
            rec = dict(self._branding_by_org[org_id])
            if org_slug and not rec.get("org_slug"):
                rec["org_slug"] = org_slug
            if company_name and not rec.get("company_name"):
                rec["company_name"] = company_name
            return rec

        if db is not None and is_db_online():
            try:
                oid = uuid.UUID(str(org_id))
                org = (
                    await db.execute(select(Organization).where(Organization.id == oid))
                ).scalar_one_or_none()
                if org is not None:
                    base = self._default_record(str(org.id), org.slug, org.name)
                    saved = (org.settings_json or {}).get("branding")
                    if isinstance(saved, dict):
                        base.update({k: v for k, v in saved.items() if v is not None})
                    return base
            except Exception:
                pass

        mem_org = auth_service._orgs_by_id.get(str(org_id))
        return self._default_record(
            org_id=str(org_id),
            org_slug=org_slug or (mem_org.get("slug") if mem_org else ""),
            company_name=company_name or (mem_org.get("name") if mem_org else "Prova"),
        )

    async def update_branding(
        self,
        org_id: str,
        *,
        logo_url: Optional[str] = None,
        brand_color: Optional[str] = None,
        welcome_message: Optional[str] = None,
        company_name: Optional[str] = None,
        org_slug: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        current = await self.get_branding(org_id, db=db)
        if logo_url is not None:
            current["logo_url"] = validate_logo_url(logo_url)
        if brand_color is not None:
            current["brand_color"] = validate_brand_color(brand_color)
        if welcome_message is not None:
            current["welcome_message"] = welcome_message.strip()[:500]
        if company_name is not None and company_name.strip():
            current["company_name"] = company_name.strip()[:120]
        if org_slug is not None and org_slug.strip():
            current["org_slug"] = org_slug.strip()[:120]

        self._branding_by_org[str(org_id)] = dict(current)

        if db is not None and is_db_online():
            try:
                oid = uuid.UUID(str(org_id))
                org = (
                    await db.execute(select(Organization).where(Organization.id == oid))
                ).scalar_one_or_none()
                if org is not None:
                    settings_obj = dict(org.settings_json or {})
                    settings_obj["branding"] = {
                        "logo_url": current["logo_url"],
                        "brand_color": current["brand_color"],
                        "welcome_message": current["welcome_message"],
                        "company_name": current["company_name"],
                    }
                    org.settings_json = settings_obj
                    await db.commit()
            except Exception:
                pass

        return current

    async def resolve_org_by_slug(
        self, org_slug: str, db: Optional[AsyncSession] = None
    ) -> Optional[Dict[str, Any]]:
        target = (org_slug or "").strip().lower()
        if not target:
            return None
        if db is not None and is_db_online():
            try:
                org = (
                    await db.execute(select(Organization).where(Organization.slug == target))
                ).scalar_one_or_none()
                if org is not None:
                    return {"id": str(org.id), "slug": org.slug, "name": org.name}
            except Exception:
                pass
        org_id = auth_service._orgs_by_slug.get(target)
        if org_id and org_id in auth_service._orgs_by_id:
            mem = auth_service._orgs_by_id[org_id]
            return {"id": str(mem["id"]), "slug": mem["slug"], "name": mem["name"]}
        for oid, rec in self._branding_by_org.items():
            if str(rec.get("org_slug") or "").lower() == target:
                return {"id": oid, "slug": rec["org_slug"], "name": rec.get("company_name") or target}
        return None


def render_public_apply_html(
    org_slug: str,
    job_slug: str,
    branding: Dict[str, Any],
    job: Dict[str, Any],
) -> str:
    company = html.escape(str(branding.get("company_name") or org_slug))
    color = html.escape(str(branding.get("brand_color") or DEFAULT_BRAND_COLOR))
    welcome = html.escape(str(branding.get("welcome_message") or ""))
    logo_url = str(branding.get("logo_url") or "").strip()
    logo_html = (
        f'<img src="{html.escape(logo_url)}" alt="{company}" style="height:40px;max-width:160px;object-fit:contain;border-radius:8px">'
        if logo_url
        else ""
    )
    job_title = html.escape(str(job.get("title") or "Açık Pozisyon"))
    job_desc = html.escape(str(job.get("description") or "")[:1200])
    api_path = f"/api/v1/public/apply/{html.escape(org_slug)}/{html.escape(job_slug)}"

    return f"""<!DOCTYPE html>
<html lang="tr">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{job_title} · {company}</title>
  <style>
    :root {{ --brand: {color}; }}
    body {{ margin:0; font-family:system-ui,-apple-system,sans-serif; background:#0b1120; color:#e2e8f0; display:flex; justify-content:center; padding:32px 16px; }}
    main {{ width:100%; max-width:600px; background:#0f172a; border:1px solid #1e293b; border-radius:16px; padding:28px; }}
    header {{ display:flex; align-items:center; gap:12px; border-bottom:1px solid #1e293b; padding-bottom:16px; margin-bottom:20px; }}
    h1 {{ margin:0; font-size:1.35rem; }}
    .badge {{ display:inline-block; background:var(--brand); color:#fff; padding:4px 10px; border-radius:999px; font-size:12px; font-weight:600; }}
    label {{ display:block; margin-top:14px; font-size:13px; color:#cbd5e1; }}
    input[type=text], input[type=email], input[type=file] {{ width:100%; box-sizing:border-box; margin-top:6px; padding:10px 12px; border-radius:10px; border:1px solid #334155; background:#020617; color:#f8fafc; }}
    button {{ margin-top:20px; width:100%; padding:12px; border:0; border-radius:12px; background:var(--brand); color:#fff; font-weight:700; font-size:15px; cursor:pointer; }}
    #status {{ margin-top:12px; font-size:13px; color:#94a3b8; }}
  </style>
</head>
<body>
  <main>
    <header>
      {logo_html}
      <div>
        <div class="badge">{company}</div>
        <h1>{job_title}</h1>
      </div>
    </header>
    <p>{welcome}</p>
    <p style="font-size:13px;color:#94a3b8;white-space:pre-wrap">{job_desc}</p>
    <form id="applyForm">
      <label>Ad Soyad<input type="text" name="candidate_name" required placeholder="Deniz Kaya" /></label>
      <label>E-posta<input type="email" name="candidate_email" required placeholder="deniz@example.com" /></label>
      <label>Özgeçmiş (PDF, opsiyonel)<input type="file" name="cv_file" accept="application/pdf,.pdf" /></label>
      <label style="display:flex;gap:8px;align-items:flex-start"><input type="checkbox" name="consent" value="true" required /> <span>Başvuru ve AI mülakat değerlendirmesi kapsamında verilerimin işlenmesine açık rıza veriyorum.</span></label>
      <button type="submit">Başvur ve Mülakata Başla</button>
      <div id="status" role="status"></div>
    </form>
  </main>
  <script>
    document.getElementById('applyForm').addEventListener('submit', async (e) => {{
      e.preventDefault();
      const statusEl = document.getElementById('status');
      statusEl.textContent = 'Başvurunuz hazırlanıyor...';
      const fd = new FormData(e.currentTarget);
      const res = await fetch('{api_path}', {{ method: 'POST', body: fd }});
      const data = await res.json();
      if (!res.ok) {{ statusEl.textContent = data.detail || 'Başvuru başarısız oldu.'; return; }}
      sessionStorage.setItem('eraseInterview', JSON.stringify([data.session_id, data.deletion_token]));
      window.location.href = data.redirect_url;
    }});
  </script>
</body>
</html>"""


branding_service = BrandingService()
