"""
Aşama 9 Testleri — Adaptif Zorluk Motoru & Canlı Mülakat İlerleme/Süre Paneli.

Doğrulananlar:
1. Başlangıç zorluğu çıkarımı (Junior / Mid / Senior / Staff + FAANG Bar-Raiser).
2. Güçlü teknik yanıtlarda otomatik zorluk yükselmesi (Mid -> Senior -> Staff) ve
   yüzeysel/kısa yanıtlarda dengelenme (Senior -> Mid -> Junior).
3. Manuel zorluk kilidi (`difficulty_mode="manual"`) aktifken otomatik sapma olmaması.
4. Konu kapsamı (Topic Coverage) ve 6 aşamalı ilerleme çizelgesi güncellemesi.
5. LangGraph System Prompt & çevrimdışı fallback yanıtlarına aktif zorluğun yansıması.
6. WebSocket `adaptive_progress_update` + `set_difficulty_config`, REST `/progress` &
   `/difficulty` ve Evaluation Scorecard `adaptive_summary` + Markdown doğrulaması.
"""

import asyncio
import sys
import uuid
from pathlib import Path
from typing import Any, Dict

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from langchain_core.messages import AIMessage, HumanMessage

from agents.graph import (
    _build_interviewer_system_prompt,
    _generate_context_aware_fallback_response,
)
from agents.state import InterviewStage, create_initial_state
from config import settings
from db import rag
from db.session import close_db, init_db
from routers.interview import (
    DifficultyConfigRequest,
    get_session_adaptive_progress,
    interview_websocket_endpoint,
    update_session_difficulty,
)
from services.adaptive_engine import (
    apply_manual_difficulty_config,
    create_initial_adaptive_metrics,
    evaluate_candidate_turn_and_adapt,
    infer_initial_difficulty,
)
from services.evaluation_service import generate_interview_evaluation
from tests.test_interrupt_flow import MockAsyncWebSocket


async def run_stage9_tests() -> None:
    orig_emb = settings.EMBEDDING_PROVIDER
    orig_llm = settings.LLM_PROVIDER
    settings.EMBEDDING_PROVIDER = "local"
    settings.LLM_PROVIDER = "mock"
    rag.reset_embedding_runtime_caches()

    try:
        # ---------------------------------------------------------------------
        # 1. Başlangıç Zorluğu Çıkarımı
        # ---------------------------------------------------------------------
        assert infer_initial_difficulty("Junior Python Developer") == "junior"
        assert infer_initial_difficulty("Backend Developer", preset_id="frontend_fullstack") == "mid"
        assert infer_initial_difficulty("Backend Developer", persona_id="faang_bar_raiser") == "senior"
        assert infer_initial_difficulty("Senior Backend Engineer") == "senior"
        assert infer_initial_difficulty("Staff System Architect") == "staff"

        # ---------------------------------------------------------------------
        # 2. Otomatik Zorluk Yükselmesi (Mid -> Senior -> Staff) & Konu Kapsamı
        # ---------------------------------------------------------------------
        m = create_initial_adaptive_metrics(
            role_title="Backend Developer",
            preset_id="frontend_fullstack",
            persona_id="standard",
        )
        assert m["difficulty_level"] == "mid"

        strong_answer_1 = (
            "FastAPI ve PostgreSQL pgvector ile HNSW indeks kullanarak p99 latency değerini "
            "450ms'den 38ms'ye düşürdük; Redis cache ve idempotent Kafka consumer ile 5000 qps "
            "altında backpressure ve race condition sorunlarını çözdük."
        )
        m = evaluate_candidate_turn_and_adapt(
            user_text=strong_answer_1,
            existing_metrics=m,
            current_stage=InterviewStage.TECHNICAL_DEEP_DIVE.value,
            turn_count=1,
            cv_skills=["FastAPI", "PostgreSQL", "pgvector", "Redis", "Kafka"],
        )
        assert m["last_turn_depth_score"] >= 86, f"Güçlü yanıt skoru düşük: {m['last_turn_depth_score']}"
        assert m["difficulty_level"] == "senior", f"Senior'a çıkması bekleniyordu: {m}"
        assert "API & Backend" in m["covered_topics"]
        assert "Veri & Depolama" in m["covered_topics"]
        assert "Ölçek & Dağıtık Sistem" in m["covered_topics"]
        assert m["coverage_percent"] >= 50

        strong_answer_2 = (
            "Multi-region mimaride CAP trade-off gereği eventual consistency seçtik, sharding "
            "ve Prometheus/OpenTelemetry metrikleriyle %99.95 SLO hata bütçesini koruduk."
        )
        m = evaluate_candidate_turn_and_adapt(
            user_text=strong_answer_2,
            existing_metrics=m,
            current_stage=InterviewStage.TECHNICAL_DEEP_DIVE.value,
            turn_count=2,
        )
        assert m["difficulty_level"] == "staff", f"Staff'a çıkması bekleniyordu: {m}"
        assert len(m["difficulty_history"]) == 2

        # ---------------------------------------------------------------------
        # 3. Yüzeysel Yanıtlarda Dengelenme (Staff -> Senior) & Manuel Kilit
        # ---------------------------------------------------------------------
        m = evaluate_candidate_turn_and_adapt(
            user_text="Bilmiyorum, emin değilim.",
            existing_metrics=m,
            current_stage=InterviewStage.TECHNICAL_DEEP_DIVE.value,
            turn_count=3,
        )
        assert m["last_turn_depth_score"] <= 28
        assert m["difficulty_level"] == "senior", f"Düşmesi bekleniyordu: {m}"

        # Manuel kilit: junior'a kilitle -> çok güçlü yanıt gelse bile junior kalmalı
        m_locked = apply_manual_difficulty_config(
            m, difficulty_mode="manual", difficulty_level="junior"
        )
        assert m_locked["difficulty_mode"] == "manual"
        assert m_locked["difficulty_level"] == "junior"
        m_after = evaluate_candidate_turn_and_adapt(
            user_text=strong_answer_1,
            existing_metrics=m_locked,
            current_stage=InterviewStage.TECHNICAL_DEEP_DIVE.value,
            turn_count=4,
        )
        assert m_after["difficulty_level"] == "junior", "Manuel kilit bozuldu!"

        # ---------------------------------------------------------------------
        # 4. LangGraph System Prompt & Fallback + Scorecard Entegrasyonu
        # ---------------------------------------------------------------------
        staff_metrics = apply_manual_difficulty_config(
            m, difficulty_mode="manual", difficulty_level="staff"
        )
        state = create_initial_state(
            session_id="adapt-test-1",
            candidate_name="Mert Arslan",
            role_title="Staff Backend Engineer",
            candidate_profile={
                "detected_skills": ["Python", "FastAPI", "Kafka"],
                "adaptive_metrics": staff_metrics,
            },
        )
        prompt = _build_interviewer_system_prompt(
            state, InterviewStage.TECHNICAL_DEEP_DIVE.value
        )
        assert "ADAPTİF ZORLUK & CANLI DERİNLİK KALİBRASYONU" in prompt
        assert "STAFF / PRINCIPAL" in prompt

        fallback = _generate_context_aware_fallback_response(
            state, InterviewStage.TECHNICAL_DEEP_DIVE.value
        )
        assert "Staff" in fallback and "SLO" in fallback

        state["messages"] = [
            HumanMessage(content=strong_answer_1),
            AIMessage(content=fallback),
        ]
        state["turn_count"] = 2
        report = await generate_interview_evaluation(state)
        assert report["adaptive_summary"] is not None
        assert report["adaptive_summary"]["final_difficulty_level"] == "staff"
        assert "Adaptif Zorluk & Konu Kapsamı Özeti" in report["markdown_report"]

        # ---------------------------------------------------------------------
        # 5. WebSocket adaptive_progress_update + set_difficulty_config + REST
        # ---------------------------------------------------------------------
        await init_db()
        ws_sid = str(uuid.uuid4())
        mock_ws = MockAsyncWebSocket()
        ws_task = asyncio.create_task(
            interview_websocket_endpoint(websocket=mock_ws, session_id=ws_sid)
        )
        try:
            connected = await mock_ws.client_receive_json(timeout=5.0)
            assert connected["type"] == "session_connected"

            # Aday yanıt gönder -> adaptive_progress_update olayı gelmeli
            await mock_ws.client_send_json(
                {"type": "candidate_input", "text": strong_answer_1}
            )
            seen_adaptive = False
            while True:
                ev: Dict[str, Any] = await mock_ws.client_receive_json(timeout=15.0)
                if ev.get("type") == "adaptive_progress_update":
                    seen_adaptive = True
                    assert ev["adaptive_metrics"]["last_turn_depth_score"] >= 80
                elif ev.get("type") == "interviewer_turn_complete":
                    break
            assert seen_adaptive, "adaptive_progress_update WS olayı alınamadı!"

            # Canlı WS set_difficulty_config
            await mock_ws.client_send_json(
                {
                    "type": "set_difficulty_config",
                    "difficulty_mode": "manual",
                    "difficulty_level": "staff",
                }
            )
            upd_ev = await mock_ws.client_receive_json(timeout=5.0)
            assert upd_ev["type"] == "adaptive_progress_update"
            assert upd_ev["adaptive_metrics"]["difficulty_level"] == "staff"
            assert upd_ev["adaptive_metrics"]["difficulty_mode"] == "manual"

            # REST /progress & /difficulty
            prog = await get_session_adaptive_progress(ws_sid)
            assert prog["adaptive_metrics"]["difficulty_level"] == "staff"

            rest_diff = await update_session_difficulty(
                session_id=ws_sid,
                payload=DifficultyConfigRequest(difficulty_mode="auto"),
            )
            assert rest_diff["adaptive_metrics"]["difficulty_mode"] == "auto"
        finally:
            await mock_ws.client_close()
            try:
                await asyncio.wait_for(ws_task, timeout=5.0)
            except Exception:
                ws_task.cancel()
    finally:
        settings.EMBEDDING_PROVIDER = orig_emb
        settings.LLM_PROVIDER = orig_llm
        rag.reset_embedding_runtime_caches()
        await close_db()


def test_adaptive_difficulty() -> None:
    asyncio.run(run_stage9_tests())


if __name__ == "__main__":
    print("=" * 84)
    print("AŞAMA 9 — ADAPTİF ZORLUK MOTORU & CANLI İLERLEME PANELİ TESTLERİ")
    print("=" * 84)
    test_adaptive_difficulty()
    print("  [PASS] Başlangıç zorluğu çıkarımı + Mid -> Senior -> Staff adaptif geçişi")
    print("  [PASS] Yüzeysel yanıtta dengelenme + manuel zorluk kilidi koruması")
    print("  [PASS] Konu kapsamı, 6 aşamalı ilerleme, System Prompt & Scorecard özeti")
    print("  [PASS] WS adaptive_progress_update + set_difficulty_config + REST /progress & /difficulty")
    print("=" * 84)
    print("[SONUÇ: AŞAMA 9 TÜM TESTLER BAŞARILI]")
    print("=" * 84)


def test_duration_budgets_and_boundaries():
    from services.adaptive_engine import time_budget, STAGE_MINUTES

    assert time_budget({}) is None
    for minutes in (3, 11, 15, 30, 45, 120):
        profile = dict(duration_minutes=minutes, interview_started_at=100)
        now = 100
        for stage in STAGE_MINUTES:
            budget = time_budget(profile, now)
            assert budget["stage"] == stage
            assert budget["remaining"] == 100 + minutes * 60 - now
            now += budget["stage_remaining"]
        assert now == 100 + minutes * 60
        assert time_budget(profile, now + 30)["remaining"] == 0


def test_stage_warning(monkeypatch):
    from services import adaptive_engine
    from agents.graph import _build_interviewer_system_prompt

    monkeypatch.setattr(adaptive_engine.time, "time", lambda: 1000)
    state = {"candidate_profile": {"duration_minutes": 30, "interview_started_at": 900}}
    prompt = _build_interviewer_system_prompt(state, "introduction")
    assert "1700 saniye" in prompt
    assert "background aşamasına doğal geçiş" in prompt
