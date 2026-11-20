"""
Aşama 12 Testleri — Session Replay Studio & Yapay Zeka Tur Bazlı Koçluk Geri Bildirimi.

Doğrulananlar:
1. GET /{session_id}/replay: tur bazlı soru-cevap eşleştirmesi, derinlik, TTFB, barge-in
   işareti, en zayıf/en güçlü tur ve odak önerileri.
2. POST /{session_id}/replay/coach (tek tur): "Bu soruya daha güçlü nasıl yanıt verilebilirdi?"
   koçluğu (what_worked, missed_opportunities, stronger_answer_rewrite, follow_up_drill_question)
   ve oturum önbelleğine yazılması.
3. POST /{session_id}/replay/coach (tüm oturum): tüm turların koçlanması ve 3 maddelik
   öncelikli aksiyon planı.
4. Güvenlik hijyeni: Gemini LLM koçluk çağrısı API anahtarını URL query yerine
   `x-goog-api-key` başlığıyla gönderir.
5. RAM tahliyesi sonrası geçmiş oturum Replay erişimi (`restore_session_history`).
"""

import asyncio
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import patch

import httpx
from langchain_core.messages import AIMessage, HumanMessage

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from config import settings
from db import rag
from db.session import close_db, init_db
from routers.interview import (
    ReplayCoachRequest,
    coach_session_replay,
    get_session_replay,
)
from services.replay_coaching_service import _try_llm_turn_coaching, build_session_replay_payload
from services.session_manager import session_manager


async def run_stage12_tests() -> None:
    orig_emb = settings.EMBEDDING_PROVIDER
    orig_llm = settings.LLM_PROVIDER
    orig_gem_key = settings.GEMINI_API_KEY
    orig_oai_key = settings.OPENAI_API_KEY
    settings.EMBEDDING_PROVIDER = "local"
    settings.LLM_PROVIDER = "mock"
    rag.reset_embedding_runtime_caches()

    await init_db()
    sid = str(uuid.uuid4())

    try:
        # ---------------------------------------------------------------------
        # 1. Çok turlu oturum kurulumu (1 zayıf + 1 güçlü barge-in turu)
        # ---------------------------------------------------------------------
        ctx = await session_manager.get_or_create_session(
            session_id=sid,
            candidate_name="Selin Aydın",
            role_title="Senior Backend Engineer",
            candidate_profile={
                "interview_preset": "backend_senior",
                "interviewer_persona": "standard",
                "detected_skills": ["Python", "FastAPI", "PostgreSQL", "Redis"],
                "jd_gap_analysis": {
                    "has_jd": True,
                    "match_score": 70,
                    "match_level": "İyi Uyum",
                    "matched_skills": ["Python", "FastAPI", "PostgreSQL"],
                    "missing_must_have_skills": ["Kafka", "Kubernetes"],
                    "summary": "Kafka ve Kubernetes eksik.",
                },
                "turn_telemetry": [
                    {"turn_count": 1, "stage": "introduction", "ttfb_ms": 290, "total_duration_ms": 1800, "was_interrupted": False},
                    {"turn_count": 2, "stage": "technical_deep_dive", "ttfb_ms": 410, "total_duration_ms": 2600, "was_interrupted": True},
                ],
                "adaptive_metrics": {
                    "difficulty_level": "senior",
                    "difficulty_label": "Senior",
                    "avg_depth_score": 64,
                    "difficulty_history": [
                        {"turn": 1, "level": "mid", "depth_score": 40, "signal_label": "shallow"},
                        {"turn": 2, "level": "senior", "depth_score": 88, "signal_label": "strong"},
                    ],
                },
            },
        )
        ctx.state["messages"] = [
            HumanMessage(content="Python biliyorum, biraz API yazdım."),
            AIMessage(content="Yüksek trafikli servislerde önbellekleme ve gecikmeyi nasıl yönetiyorsunuz?"),
            HumanMessage(
                content=(
                    "FastAPI ve PostgreSQL indeks optimizasyonu ile p99 latency'yi 350ms'den 42ms'ye düşürdüm; "
                    "Redis cache trade-off'u olarak 10s TTL ve idempotent retry uyguladık."
                )
            ),
            AIMessage(content="Çok net bir mimari örnek, teşekkürler."),
        ]
        ctx.state["turn_count"] = 2
        ctx.state["interruption_count"] = 1
        ctx.state["current_stage"] = "technical_deep_dive"
        await session_manager.persist_session_snapshot(session_id=sid)

        # ---------------------------------------------------------------------
        # 2. GET /{session_id}/replay
        # ---------------------------------------------------------------------
        replay = await get_session_replay(sid)
        assert replay["replay_summary"]["total_turns"] == 2
        assert replay["replay_summary"]["weakest_turn_index"] == 1
        assert replay["replay_summary"]["strongest_turn_index"] == 2
        assert replay["replay_summary"]["interrupted_turns_count"] == 1
        assert 1 in replay["replay_summary"]["recommended_focus_turns"]
        assert replay["turns"][0]["depth_score"] == 40
        assert replay["turns"][1]["was_interrupted"] is True
        assert replay["turns"][1]["ttfb_ms"] == 410

        # ---------------------------------------------------------------------
        # 3. POST /{session_id}/replay/coach (Tek Tur + Önbellek + Tüm Oturum)
        # ---------------------------------------------------------------------
        single_res = await coach_session_replay(
            session_id=sid,
            payload=ReplayCoachRequest(turn_index=1),
        )
        assert single_res["mode"] == "single_turn"
        c1 = single_res["coaching"]
        assert c1["turn_index"] == 1
        assert c1["verdict"] == "Kritik Fırsat"
        assert len(c1["missed_opportunities"]) >= 2
        assert len(c1["stronger_answer_rewrite"]) > 40
        assert c1["follow_up_drill_question"]

        # Replay yeniden çağrıldığında 1. turda önbellekli koçluk görünmeli
        replay_after = await get_session_replay(sid)
        assert replay_after["turns"][0]["has_cached_coaching"] is True
        assert replay_after["turns"][0]["coaching"]["verdict"] == "Kritik Fırsat"

        # Tüm oturum koçluğu + 3 maddelik aksiyon planı
        full_res = await coach_session_replay(
            session_id=sid,
            payload=ReplayCoachRequest(turn_index=None),
        )
        assert full_res["mode"] == "full_session"
        assert full_res["total_coached_turns"] == 2
        assert "1" in full_res["turn_coaching"] and "2" in full_res["turn_coaching"]
        assert full_res["turn_coaching"]["2"]["verdict"] == "Güçlü Yanıt"
        assert len(full_res["action_plan"]) >= 1

        # ---------------------------------------------------------------------
        # 4. RAM temizliği sonrası arşivden Replay geri yükleme
        # ---------------------------------------------------------------------
        session_manager._sessions.pop(sid, None)
        restored_replay = await get_session_replay(sid)
        assert restored_replay["replay_summary"]["total_turns"] == 2
        assert restored_replay["turns"][1]["has_cached_coaching"] is True

        # ---------------------------------------------------------------------
        # 5. Güvenlik Hijyeni: Gemini Koçluk çağrısı x-goog-api-key kullanmalı
        # ---------------------------------------------------------------------
        captured: List[Dict[str, Any]] = []
        fake_key = "AIzaSyFAKE_COACH_SECRET_12345"

        class _FakeClient:
            def __init__(self, *a: Any, **kw: Any) -> None:
                pass

            async def __aenter__(self) -> "_FakeClient":
                return self

            async def __aexit__(self, *a: Any) -> bool:
                return False

            async def post(self, url: str, headers: Dict[str, str] | None = None, json: Any = None):
                captured.append({"url": url, "headers": dict(headers or {})})
                req = httpx.Request("POST", url, headers=headers)
                return httpx.Response(status_code=403, request=req)

        settings.LLM_PROVIDER = "gemini"
        settings.GEMINI_API_KEY = fake_key
        settings.OPENAI_API_KEY = ""
        with patch("services.replay_coaching_service.httpx.AsyncClient", _FakeClient):
            rec = session_manager._session_archive[sid]
            pl = build_session_replay_payload(rec)
            llm_out = await _try_llm_turn_coaching(pl["turns"][0], rec)
            assert llm_out is None
        assert len(captured) == 1
        assert "key=" not in captured[0]["url"]
        assert fake_key not in captured[0]["url"]
        assert captured[0]["headers"].get("x-goog-api-key") == fake_key

    finally:
        session_manager._sessions.pop(sid, None)
        session_manager._session_archive.pop(sid, None)
        settings.EMBEDDING_PROVIDER = orig_emb
        settings.LLM_PROVIDER = orig_llm
        settings.GEMINI_API_KEY = orig_gem_key
        settings.OPENAI_API_KEY = orig_oai_key
        rag.reset_embedding_runtime_caches()
        await close_db()


def test_replay_and_coaching() -> None:
    asyncio.run(run_stage12_tests())


if __name__ == "__main__":
    print("=" * 84)
    print("AŞAMA 12 — SESSION REPLAY STUDIO & YAPAY ZEKA KOÇLUK TESTLERİ")
    print("=" * 84)
    test_replay_and_coaching()
    print("  [PASS] Replay zaman çizelgesi (derinlik, TTFB, barge-in, zayıf/güçlü tur tespiti)")
    print("  [PASS] Tek tur & tüm oturum AI koçluğu, yeniden yazılmış güçlü yanıt ve önbellekleme")
    print("  [PASS] RAM tahliyesi sonrası arşiv Replay + Gemini x-goog-api-key güvenlik hijyeni")
    print("=" * 84)
    print("[SONUÇ: AŞAMA 12 TÜM TESTLER BAŞARILI]")
    print("=" * 84)
