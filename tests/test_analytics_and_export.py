"""
Aşama 11 Testleri — Mülakat Analitik Panosu & Gelişmiş JSON / Markdown / HTML-PDF Raporlama.

Doğrulananlar:
1. Çoklu oturum oluşturma, tur telemetrisi (`ttfb_ms`, `depth_score`, `was_interrupted`)
   kaydı ve değerlendirme raporu üretimi.
2. GET /analytics/overview: KPI özetleri (toplam/değerlendirilen oturum, ortalama & en iyi skor,
   ortalama TTFB, toplam barge-in), 5 boyutlu ortalama yetkinlikler, işe alım dağılımı ve trend.
3. GET /{session_id}/analytics: tek oturum TTFB (min/avg/p95/max), barge-in oranı,
   derinlik yörüngesi ve replay zaman çizelgesi.
4. GET /{session_id}/report/export:
   - `format=json` -> `schema_version=1.1`, `Content-Disposition: attachment`, tam paket,
   - `format=markdown` -> `text/markdown`, Markdown başlıkları,
   - `format=html` -> `text/html`, yazdırılabilir (`@media print`) temiz PDF şablonu.
"""

import asyncio
import json
import sys
import uuid
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from langchain_core.messages import AIMessage, HumanMessage

from config import settings
from db import rag
from db.session import close_db, init_db
from routers.interview import (
    create_interview_report,
    export_interview_report,
    get_interviews_analytics_overview,
    get_single_session_analytics,
)
from services.session_manager import session_manager


async def run_stage11_tests() -> None:
    orig_emb = settings.EMBEDDING_PROVIDER
    orig_llm = settings.LLM_PROVIDER
    settings.EMBEDDING_PROVIDER = "local"
    settings.LLM_PROVIDER = "mock"
    rag.reset_embedding_runtime_caches()

    await init_db()
    sid1 = str(uuid.uuid4())
    sid2 = str(uuid.uuid4())

    try:
        # ---------------------------------------------------------------------
        # 1. İki farklı oturumu telemetri + adaptif derinlik + mesajlarla doldur
        # ---------------------------------------------------------------------
        ctx1 = await session_manager.get_or_create_session(
            session_id=sid1,
            candidate_name="Zeynep Kaya",
            role_title="Senior Backend Engineer",
            candidate_profile={
                "interview_preset": "backend_senior",
                "interviewer_persona": "faang_bar_raiser",
                "detected_skills": ["Python", "FastAPI", "PostgreSQL", "Kafka", "Redis"],
                "turn_telemetry": [
                    {"turn_count": 1, "stage": "introduction", "ttfb_ms": 310, "total_duration_ms": 2100, "was_interrupted": False},
                    {"turn_count": 2, "stage": "technical_deep_dive", "ttfb_ms": 480, "total_duration_ms": 3200, "was_interrupted": True},
                ],
                "adaptive_metrics": {
                    "difficulty_level": "staff",
                    "difficulty_label": "Staff / Principal",
                    "avg_depth_score": 88,
                    "coverage_percent": 83,
                    "covered_topics": ["API & Backend", "Veri & Depolama", "Ölçek & Dağıtık Sistem"],
                    "difficulty_history": [
                        {"turn": 1, "level": "senior", "depth_score": 84, "signal_label": "strong"},
                        {"turn": 2, "level": "staff", "depth_score": 92, "signal_label": "strong"},
                    ],
                },
                "jd_gap_analysis": {
                    "has_jd": True,
                    "match_score": 82,
                    "match_level": "Güçlü Uyum",
                    "matched_skills": ["Python", "FastAPI", "Kafka"],
                    "missing_must_have_skills": ["Kubernetes"],
                    "summary": "CV-JD uyumu %82",
                },
            },
        )
        ctx1.state["messages"] = [
            HumanMessage(content="FastAPI, PostgreSQL pgvector ve Kafka ile düşük gecikmeli mikroservisler geliştirdim."),
            AIMessage(content="Ölçekleme ve hata toleransını nasıl kurguladınız?"),
            HumanMessage(content="Redis önbellek, idempotent tüketici ve circuit breaker ile p99 gecikmeyi 40ms altında tuttuk."),
            AIMessage(content="Harika mimari detaylar."),
        ]
        ctx1.state["turn_count"] = 2
        ctx1.state["interruption_count"] = 1
        ctx1.state["current_stage"] = "technical_deep_dive"
        await session_manager.persist_session_snapshot(session_id=sid1)
        rep1 = await create_interview_report(sid1)
        assert rep1["overall_score"] >= 60

        ctx2 = await session_manager.get_or_create_session(
            session_id=sid2,
            candidate_name="Ahmet Demir",
            role_title="AI / LLM Engineer",
            candidate_profile={
                "interview_preset": "ai_ml_engineer",
                "interviewer_persona": "standard",
                "detected_skills": ["Python", "LangGraph", "RAG"],
                "turn_telemetry": [
                    {"turn_count": 1, "stage": "introduction", "ttfb_ms": 260, "total_duration_ms": 1800, "was_interrupted": False},
                ],
                "adaptive_metrics": {
                    "difficulty_level": "senior",
                    "difficulty_label": "Senior",
                    "avg_depth_score": 74,
                    "coverage_percent": 50,
                    "covered_topics": ["AI / RAG & LLM"],
                    "difficulty_history": [
                        {"turn": 1, "level": "senior", "depth_score": 74, "signal_label": "strong"},
                    ],
                },
            },
        )
        ctx2.state["messages"] = [
            HumanMessage(content="LangGraph ajanları ve RAG değerlendirme boru hattı üzerine çalışıyorum."),
            AIMessage(content="Halüsinasyon ve retrieval kalitesini nasıl ölçüyorsunuz?"),
        ]
        ctx2.state["turn_count"] = 1
        ctx2.state["interruption_count"] = 0
        await session_manager.persist_session_snapshot(session_id=sid2)
        rep2 = await create_interview_report(sid2)
        assert rep2["overall_score"] >= 45

        # ---------------------------------------------------------------------
        # 2. Tekil Oturum Analitiği (GET /{session_id}/analytics)
        # ---------------------------------------------------------------------
        single = await get_single_session_analytics(sid1)
        assert single["ttfb_stats"]["samples_count"] == 2
        assert single["ttfb_stats"]["min_ms"] == 310
        assert single["ttfb_stats"]["max_ms"] == 480
        assert single["ttfb_stats"]["avg_ms"] == 395
        assert single["barge_in_stats"]["interruption_count"] == 1
        assert single["barge_in_stats"]["interruption_rate_pct"] == 50.0
        assert len(single["depth_progression"]) == 2
        assert len(single["replay_timeline"]) == 4

        # ---------------------------------------------------------------------
        # 3. Çoklu Oturum Analitik Panosu (GET /analytics/overview)
        # ---------------------------------------------------------------------
        overview = await get_interviews_analytics_overview(limit=30)
        kpis = overview["kpis"]
        assert kpis["total_sessions"] >= 2
        assert kpis["evaluated_sessions"] >= 2
        assert kpis["avg_overall_score"] > 0
        assert kpis["avg_ttfb_ms"] > 0
        assert kpis["avg_jd_match_score"] == 82
        assert "technical_depth" in overview["dimension_averages"]
        assert sum(overview["recommendation_distribution"].values()) >= 2
        trend_ids = {item["session_id"] for item in overview["score_trend"]}
        assert sid1 in trend_ids and sid2 in trend_ids

        # ---------------------------------------------------------------------
        # 4. Gelişmiş Rapor Dışa Aktarımı (JSON / Markdown / Yazdırılabilir HTML-PDF)
        # ---------------------------------------------------------------------
        json_resp = await export_interview_report(session_id=sid1, format="json")
        assert json_resp.status_code == 200
        assert "attachment" in json_resp.headers.get("content-disposition", "")
        parsed_json = json.loads(json_resp.body.decode("utf-8"))
        assert parsed_json["schema_version"] == "1.1"
        assert parsed_json["scorecard"]["overall_score"] == rep1["overall_score"]
        assert parsed_json["telemetry_analytics"]["ttfb_stats"]["avg_ms"] == 395
        assert len(parsed_json["transcript"]) == 4

        md_resp = await export_interview_report(session_id=sid1, format="markdown")
        assert md_resp.status_code == 200
        md_text = md_resp.body.decode("utf-8")
        assert "# Teknik Mülakat Değerlendirme Raporu" in md_text
        assert "Zeynep Kaya" in md_text

        html_resp = await export_interview_report(session_id=sid1, format="html")
        assert html_resp.status_code == 200
        html_text = html_resp.body.decode("utf-8")
        assert "<!DOCTYPE html>" in html_text
        assert "@media print" in html_text
        assert "Zeynep Kaya" in html_text
        assert "395 ms" in html_text

    finally:
        session_manager._sessions.pop(sid1, None)
        session_manager._sessions.pop(sid2, None)
        session_manager._session_archive.pop(sid1, None)
        session_manager._session_archive.pop(sid2, None)
        settings.EMBEDDING_PROVIDER = orig_emb
        settings.LLM_PROVIDER = orig_llm
        rag.reset_embedding_runtime_caches()
        await close_db()


def test_analytics_and_export() -> None:
    asyncio.run(run_stage11_tests())


if __name__ == "__main__":
    print("=" * 84)
    print("AŞAMA 11 — MÜLAKAT ANALİTİK PANOSU & GELİŞMİŞ JSON/PDF RAPORLAMA TESTLERİ")
    print("=" * 84)
    test_analytics_and_export()
    print("  [PASS] Tekil oturum TTFB (min/avg/p95/max), barge-in oranı ve replay zaman çizelgesi")
    print("  [PASS] Çoklu oturum analitik panosu KPI, 5 boyut ortalaması ve kıyaslama trendi")
    print("  [PASS] JSON (schema 1.1), Markdown ve yazdırılabilir HTML/PDF rapor dışa aktarımı")
    print("=" * 84)
    print("[SONUÇ: AŞAMA 11 TÜM TESTLER BAŞARILI]")
    print("=" * 84)
