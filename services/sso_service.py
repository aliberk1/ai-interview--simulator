"""Google Workspace ve Microsoft 365 OAuth2 / OIDC kurumsal SSO yardımcıları (P-02)."""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional
from urllib.parse import urlencode

import httpx
import jwt

from config import settings

CONSUMER_EMAIL_DOMAINS = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "outlook.com",
        "hotmail.com",
        "live.com",
        "msn.com",
        "yahoo.com",
        "icloud.com",
        "proton.me",
        "protonmail.com",
    }
)


class SSOError(Exception):
    def __init__(self, detail: str, status_code: int = 400) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def _provider_config(provider: str) -> Dict[str, str]:
    p = (provider or "").strip().lower()
    if p == "google":
        return {
            "provider": "google",
            "client_id": settings.GOOGLE_CLIENT_ID.strip(),
            "client_secret": settings.GOOGLE_CLIENT_SECRET.strip(),
            "auth_url": "https://accounts.google.com/o/oauth2/v2/auth",
            "token_url": "https://oauth2.googleapis.com/token",
            "userinfo_url": "https://openidconnect.googleapis.com/v1/userinfo",
            "scope": "openid email profile",
        }
    if p == "microsoft":
        tenant = (settings.MICROSOFT_TENANT_ID or "common").strip() or "common"
        return {
            "provider": "microsoft",
            "client_id": settings.MICROSOFT_CLIENT_ID.strip(),
            "client_secret": settings.MICROSOFT_CLIENT_SECRET.strip(),
            "auth_url": f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize",
            "token_url": f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
            "userinfo_url": "https://graph.microsoft.com/oidc/userinfo",
            "scope": "openid email profile",
        }
    raise SSOError("Desteklenmeyen SSO sağlayıcısı. 'google' veya 'microsoft' kullanın.", 400)


def resolve_redirect_uri(provider: str, fallback_base_url: str = "") -> str:
    base = (settings.OAUTH_REDIRECT_BASE_URL or fallback_base_url or "http://127.0.0.1:8000").rstrip("/")
    return f"{base}/api/v1/auth/oauth/{provider}/callback"


def create_state_token(provider: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "purpose": "oauth_state",
        "provider": provider,
        "nonce": secrets.token_urlsafe(12),
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=10)).timestamp()),
    }
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def verify_state_token(state: str, expected_provider: str) -> Dict[str, Any]:
    try:
        payload = jwt.decode(
            state,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
    except jwt.PyJWTError as exc:
        raise SSOError("OAuth state doğrulaması başarısız veya süresi dolmuş.", 400) from exc
    if payload.get("purpose") != "oauth_state" or payload.get("provider") != expected_provider:
        raise SSOError("OAuth state sağlayıcı ile uyuşmuyor.", 400)
    return payload


def build_authorize_payload(
    provider: str,
    fallback_base_url: str = "",
) -> Dict[str, Any]:
    cfg = _provider_config(provider)
    if not cfg["client_id"]:
        raise SSOError(
            f"{cfg['provider'].title()} SSO henüz yapılandırılmadı (CLIENT_ID eksik).",
            503,
        )
    redirect_uri = resolve_redirect_uri(cfg["provider"], fallback_base_url=fallback_base_url)
    state = create_state_token(cfg["provider"])
    query = urlencode(
        {
            "client_id": cfg["client_id"],
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": cfg["scope"],
            "state": state,
            "prompt": "select_account",
        }
    )
    return {
        "provider": cfg["provider"],
        "authorization_url": f"{cfg['auth_url']}?{query}",
        "state": state,
        "redirect_uri": redirect_uri,
    }


def extract_corporate_domain(email: str) -> Optional[str]:
    cleaned = (email or "").strip().lower()
    if "@" not in cleaned:
        return None
    domain = cleaned.rsplit("@", 1)[1].strip()
    if not domain or "." not in domain or domain in CONSUMER_EMAIL_DOMAINS:
        return None
    return domain


async def exchange_code_for_profile(
    provider: str,
    code: str,
    redirect_uri: str,
    transport: Any = None,
) -> Dict[str, Any]:
    cfg = _provider_config(provider)
    if not cfg["client_id"] or not cfg["client_secret"]:
        raise SSOError(
            f"{cfg['provider'].title()} SSO istemci bilgileri eksik.",
            503,
        )
    client_kwargs: Dict[str, Any] = {"timeout": 15.0}
    if transport is not None:
        client_kwargs["transport"] = transport
    async with httpx.AsyncClient(**client_kwargs) as client:
        token_resp = await client.post(
            cfg["token_url"],
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": cfg["client_id"],
                "client_secret": cfg["client_secret"],
            },
            headers={"Accept": "application/json"},
        )
        if token_resp.status_code >= 400:
            raise SSOError("SSO sağlayıcısından erişim jetonu alınamadı.", 502)
        token_data = token_resp.json()
        access_token = (token_data.get("access_token") or "").strip()
        if not access_token:
            raise SSOError("SSO yanıtında access_token bulunamadı.", 502)

        userinfo_resp = await client.get(
            cfg["userinfo_url"],
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if userinfo_resp.status_code >= 400:
            raise SSOError("SSO kullanıcı profili alınamadı.", 502)
        profile = userinfo_resp.json()

    email = (profile.get("email") or profile.get("preferred_username") or "").strip().lower()
    if not email or "@" not in email:
        raise SSOError("SSO profili geçerli bir e-posta adresi içermiyor.", 400)
    full_name = (
        profile.get("name")
        or " ".join(
            p for p in [profile.get("given_name"), profile.get("family_name")] if p
        ).strip()
        or email.split("@", 1)[0]
    )
    return {
        "provider": cfg["provider"],
        "sub": str(profile.get("sub") or ""),
        "email": email,
        "full_name": full_name,
        "email_verified": bool(profile.get("email_verified", True)),
    }
