"""Ekip içi tur yorumları, insan puanı (Human-in-the-Loop) ve süreli/PIN korumalı paylaşılabilir rapor linkleri (P-09)."""

from __future__ import annotations

import html
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import bcrypt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import HumanEvaluation, ReviewComment, SharedReportLink
from db.session import is_db_online
from services.session_manager import session_manager

_MENTION_RE = re.compile(r"@([a-zA-Z0-9._-]+(?:@[a-zA-Z0-9.-]+)?)")
VALID_DECISIONS = ("Strong Hire", "Hire", "Lean Hire", "No Hire")
VALID_SHARE_SECTIONS = ("summary", "dimensions", "strengths", "human_evaluation", "comments")


class ReviewError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def extract_mentions(text: str) -> List[str]:
    return list(dict.fromkeys(m.group(1) for m in _MENTION_RE.finditer(text or "")))


def _hash_pin(pin: str) -> str:
    return bcrypt.hashpw(pin.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def _verify_pin(pin: str, pin_hash: str) -> bool:
    try:
        return bcrypt.checkpw(pin.encode("utf-8"), pin_hash.encode("utf-8"))
    except Exception:
        return False


def _try_uuid(raw: Optional[str]) -> Optional[uuid.UUID]:
    if not raw:
        return None
    try:
        return uuid.UUID(str(raw).strip())
    except ValueError:
        return None


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


class ReviewService:
    def __init__(self) -> None:
        self._comments: Dict[str, List[Dict[str, Any]]] = {}
        self._evaluations: Dict[str, Dict[str, Any]] = {}
        self._share_links: Dict[str, Dict[str, Any]] = {}

    def reset(self) -> None:
        self._comments.clear()
        self._evaluations.clear()
        self._share_links.clear()

    async def add_comment(
        self,
        *,
        session_id: str,
        body: str,
        author_email: str,
        author_name: str,
        turn_index: Optional[int] = None,
        org_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        clean_body = (body or "").strip()
        if not clean_body:
            raise ReviewError(422, "Yorum metni boş olamaz.")
        mentions = extract_mentions(clean_body)
        now = datetime.now(timezone.utc)
        comment_id = uuid.uuid4()
        rec = {
            "id": str(comment_id),
            "session_id": session_id,
            "org_id": org_id,
            "turn_index": turn_index,
            "author_email": author_email,
            "author_name": author_name,
            "body": clean_body,
            "mentions": mentions,
            "created_at": now.isoformat(),
        }
        self._comments.setdefault(session_id, []).append(rec)
        if db is not None and is_db_online():
            try:
                db.add(
                    ReviewComment(
                        id=comment_id,
                        org_id=_try_uuid(org_id),
                        session_id=session_id,
                        turn_index=turn_index,
                        author_email=author_email,
                        author_name=author_name,
                        body=clean_body,
                        mentions=mentions,
                        created_at=now,
                    )
                )
                await db.commit()
            except Exception:
                pass
        return rec

    async def list_comments(
        self,
        session_id: str,
        *,
        turn_index: Optional[int] = None,
        db: Optional[AsyncSession] = None,
    ) -> List[Dict[str, Any]]:
        if db is not None and is_db_online():
            try:
                stmt = select(ReviewComment).where(ReviewComment.session_id == session_id)
                if turn_index is not None:
                    stmt = stmt.where(ReviewComment.turn_index == turn_index)
                rows = (await db.execute(stmt.order_by(ReviewComment.created_at.asc()))).scalars().all()
                if rows:
                    return [
                        {
                            "id": str(r.id),
                            "session_id": r.session_id,
                            "org_id": str(r.org_id) if r.org_id else None,
                            "turn_index": r.turn_index,
                            "author_email": r.author_email,
                            "author_name": r.author_name,
                            "body": r.body,
                            "mentions": list(r.mentions or []),
                            "created_at": _ensure_utc(r.created_at).isoformat(),
                        }
                        for r in rows
                    ]
            except Exception:
                pass
        items = list(self._comments.get(session_id, []))
        if turn_index is not None:
            items = [c for c in items if c.get("turn_index") == turn_index]
        return items

    async def upsert_human_evaluation(
        self,
        *,
        session_id: str,
        human_score: int,
        decision_override: str,
        rationale: str,
        reviewer_email: str,
        reviewer_name: str,
        org_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        if not 0 <= int(human_score) <= 100:
            raise ReviewError(422, "İnsan değerlendirme puanı 0 ile 100 arasında olmalıdır.")
        if decision_override not in VALID_DECISIONS:
            raise ReviewError(422, f"Geçersiz karar: {', '.join(VALID_DECISIONS)}")
        now = datetime.now(timezone.utc)
        eval_id = uuid.uuid4()
        rec = {
            "id": str(eval_id),
            "session_id": session_id,
            "org_id": org_id,
            "reviewer_email": reviewer_email,
            "reviewer_name": reviewer_name,
            "human_score": int(human_score),
            "decision_override": decision_override,
            "rationale": (rationale or "").strip(),
            "created_at": now.isoformat(),
            "updated_at": now.isoformat(),
        }
        self._evaluations[session_id] = rec
        if db is not None and is_db_online():
            try:
                existing = (
                    await db.execute(
                        select(HumanEvaluation).where(HumanEvaluation.session_id == session_id)
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    existing.human_score = int(human_score)
                    existing.decision_override = decision_override
                    existing.rationale = rec["rationale"]
                    existing.reviewer_email = reviewer_email
                    existing.reviewer_name = reviewer_name
                    existing.updated_at = now
                else:
                    db.add(
                        HumanEvaluation(
                            id=eval_id,
                            org_id=_try_uuid(org_id),
                            session_id=session_id,
                            reviewer_email=reviewer_email,
                            reviewer_name=reviewer_name,
                            human_score=int(human_score),
                            decision_override=decision_override,
                            rationale=rec["rationale"],
                            created_at=now,
                            updated_at=now,
                        )
                    )
                await db.commit()
            except Exception:
                pass
        return rec

    async def get_human_evaluation(
        self, session_id: str, db: Optional[AsyncSession] = None
    ) -> Optional[Dict[str, Any]]:
        if db is not None and is_db_online():
            try:
                row = (
                    await db.execute(
                        select(HumanEvaluation).where(HumanEvaluation.session_id == session_id)
                    )
                ).scalar_one_or_none()
                if row is not None:
                    return {
                        "id": str(row.id),
                        "session_id": row.session_id,
                        "org_id": str(row.org_id) if row.org_id else None,
                        "reviewer_email": row.reviewer_email,
                        "reviewer_name": row.reviewer_name,
                        "human_score": row.human_score,
                        "decision_override": row.decision_override,
                        "rationale": row.rationale,
                        "created_at": _ensure_utc(row.created_at).isoformat(),
                        "updated_at": _ensure_utc(row.updated_at).isoformat(),
                    }
            except Exception:
                pass
        return self._evaluations.get(session_id)

    async def create_shared_link(
        self,
        *,
        session_id: str,
        allowed_sections: Optional[List[str]] = None,
        expires_in_hours: float = 72.0,
        pin: Optional[str] = None,
        created_by_email: Optional[str] = None,
        org_id: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        sections = [
            s for s in (allowed_sections or list(VALID_SHARE_SECTIONS)) if s in VALID_SHARE_SECTIONS
        ]
        if not sections:
            raise ReviewError(422, "En az bir geçerli rapor bölümü seçilmelidir.")
        clean_pin = (pin or "").strip()
        if clean_pin and (len(clean_pin) < 4 or len(clean_pin) > 32):
            raise ReviewError(422, "PIN 4 ile 32 karakter arasında olmalıdır.")
        pin_hash = _hash_pin(clean_pin) if clean_pin else None
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(hours=float(expires_in_hours))
        token = secrets.token_urlsafe(24)
        link_id = uuid.uuid4()
        rec = {
            "id": str(link_id),
            "session_id": session_id,
            "org_id": org_id,
            "token": token,
            "pin_hash": pin_hash,
            "pin_protected": bool(pin_hash),
            "allowed_sections": sections,
            "created_by_email": created_by_email,
            "share_url": f"/share/report/{token}",
            "expires_at": expires_at.isoformat(),
            "created_at": now.isoformat(),
        }
        self._share_links[token] = rec
        if db is not None and is_db_online():
            try:
                db.add(
                    SharedReportLink(
                        id=link_id,
                        org_id=_try_uuid(org_id),
                        session_id=session_id,
                        token=token,
                        pin_hash=pin_hash,
                        allowed_sections=sections,
                        created_by_email=created_by_email,
                        expires_at=expires_at,
                        created_at=now,
                    )
                )
                await db.commit()
            except Exception:
                pass
        return {k: v for k, v in rec.items() if k != "pin_hash"}

    async def _load_link(
        self, token: str, db: Optional[AsyncSession] = None
    ) -> Optional[Dict[str, Any]]:
        if token in self._share_links:
            return self._share_links[token]
        if db is not None and is_db_online():
            try:
                row = (
                    await db.execute(
                        select(SharedReportLink).where(SharedReportLink.token == token)
                    )
                ).scalar_one_or_none()
                if row is not None:
                    return {
                        "id": str(row.id),
                        "session_id": row.session_id,
                        "org_id": str(row.org_id) if row.org_id else None,
                        "token": row.token,
                        "pin_hash": row.pin_hash,
                        "pin_protected": bool(row.pin_hash),
                        "allowed_sections": list(row.allowed_sections or []),
                        "created_by_email": row.created_by_email,
                        "share_url": f"/share/report/{row.token}",
                        "expires_at": _ensure_utc(row.expires_at).isoformat(),
                        "created_at": _ensure_utc(row.created_at).isoformat(),
                    }
            except Exception:
                pass
        return None

    async def resolve_shared_report(
        self,
        token: str,
        *,
        pin: Optional[str] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        link = await self._load_link(token, db=db)
        if link is None:
            raise ReviewError(404, "Paylaşılan rapor bağlantısı bulunamadı.")
        exp = datetime.fromisoformat(link["expires_at"])
        if _ensure_utc(exp) <= datetime.now(timezone.utc):
            raise ReviewError(410, "Bu paylaşım bağlantısının süresi dolmuştur.")
        if link.get("pin_hash"):
            if not (pin or "").strip():
                raise ReviewError(401, "Bu rapor PIN korumalıdır. Erişim için PIN girin.")
            if not _verify_pin(pin.strip(), link["pin_hash"]):
                raise ReviewError(403, "Girilen PIN hatalı.")

        sid = link["session_id"]
        restored = await session_manager.restore_session_history(sid)
        profile = dict((restored or {}).get("candidate_profile") or {})
        report = dict(profile.get("evaluation_report") or {})
        allowed = set(link.get("allowed_sections") or [])

        out: Dict[str, Any] = {
            "session_id": sid,
            "candidate_name": (restored or {}).get("candidate_name", "Aday"),
            "role_title": (restored or {}).get("role_title", "Pozisyon"),
            "allowed_sections": list(link.get("allowed_sections") or []),
            "expires_at": link["expires_at"],
            "read_only": True,
        }
        if "summary" in allowed:
            out["summary"] = {
                "overall_score": report.get("overall_score"),
                "hiring_recommendation": report.get("hiring_recommendation"),
                "executive_summary": report.get("executive_summary"),
            }
        if "dimensions" in allowed:
            out["dimensions"] = report.get("dimensions") or {}
        if "strengths" in allowed:
            out["strengths"] = report.get("strengths") or []
            out["improvement_areas"] = report.get("improvement_areas") or []
        if "human_evaluation" in allowed:
            out["human_evaluation"] = await self.get_human_evaluation(sid, db=db)
        if "comments" in allowed:
            out["comments"] = await self.list_comments(sid, db=db)
        return out


def render_shared_report_html(payload: Dict[str, Any]) -> str:
    candidate = html.escape(str(payload.get("candidate_name") or "Aday"))
    role = html.escape(str(payload.get("role_title") or "Pozisyon"))
    parts = [f"<h1>{candidate} — {role}</h1><p>Salt-okunur paylaşılan mülakat raporu</p>"]
    if "summary" in payload:
        s = payload["summary"] or {}
        score = f"{int(s['overall_score'])}/100" if s.get("overall_score") is not None else "Yetersiz kanıt"
        parts.append(
            f"<section><h2>Özet</h2><p>AI Skor: <strong>{score}</strong> · {html.escape(str(s.get('hiring_recommendation', '-')))}</p><p>{html.escape(str(s.get('executive_summary', '')))}</p></section>"
        )
    if "human_evaluation" in payload and payload["human_evaluation"]:
        h = payload["human_evaluation"]
        parts.append(
            f"<section><h2>İnsan Değerlendirmesi</h2><p>Skor: <strong>{h['human_score']}/100</strong> · Karar: <strong>{html.escape(h['decision_override'])}</strong> ({html.escape(h['reviewer_name'])})</p><p>{html.escape(h['rationale'])}</p></section>"
        )
    if "dimensions" in payload and payload["dimensions"]:
        rows = "".join(
            f"<li>{html.escape(k)}: {html.escape(str((v or {}).get('score', '-')))}/100</li>"
            for k, v in payload["dimensions"].items()
        )
        parts.append(f"<section><h2>Yetkinlik Boyutları</h2><ul>{rows}</ul></section>")
    if "comments" in payload:
        items = "".join(
            f"<li><strong>{html.escape(c['author_name'])}</strong> (Tur {c.get('turn_index') or '-'}): {html.escape(c['body'])}</li>"
            for c in payload["comments"]
        )
        parts.append(f"<section><h2>Ekip Yorumları</h2><ul>{items or '<li>Yorum yok</li>'}</ul></section>")
    return f"""<!DOCTYPE html><html lang="tr"><head><meta charset="utf-8"><title>{candidate} · Paylaşılan Rapor</title>
    <style>body{{font-family:system-ui,sans-serif;background:#0b1120;color:#e2e8f0;max-width:760px;margin:32px auto;padding:0 16px}}section{{background:#0f172a;border:1px solid #1e293b;border-radius:12px;padding:16px;margin-top:16px}}</style>
    </head><body>{''.join(parts)}</body></html>"""


review_service = ReviewService()
