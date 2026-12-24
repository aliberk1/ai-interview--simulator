"""
Dinamik Mülakat Direktörü, Gerçek Zamanlı Yüz/Multimodal Duygu Analizi,
Kısa İnsan Diyaloğu ve 8 Boyutlu Değerlendirme Dosyası Testleri.
"""

import asyncio
import json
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
    run_interview_turn,
)
from agents.state import InterviewStage, create_initial_state
from config import settings
from db import rag
from db.session import close_db, init_db
from routers.interview import (
    export_interview_report,
    interview_websocket_endpoint,
)
from services.affect_service import (
    get_live_affect_brief,
    ingest_facial_telemetry,
    record_turn_affect_snapshot,
    summarize_session_affect,
)
from services.evaluation_service import generate_interview_evaluation
from services.interview_director import plan_director_move_deterministic
from services.session_manager import session_manager
from tests.test_interrupt_flow import MockAsyncWebSocket


async def run_dynamic_director_and_affect_tests() -> None:
    orig_emb = settings.EMBEDDING_PROVIDER
    orig_llm = settings.LLM_PROVIDER
    settings.EMBEDDING_PROVIDER = "local"
    settings.LLM_PROVIDER = "mock"
    rag.reset_embedding_runtime_caches()

    try:
        # ---------------------------------------------------------------------
        # 1. Yüz İfadesi Telemetrisi + Multimodal Füzyon + Stres Zirvesi
        # ---------------------------------------------------------------------
        store = None
        store = ingest_facial_telemetry(
            store,
            {
                "face_detected": True,
                "dominant_emotion": "confident_calm",
                "confidence_score": 82,
                "stress_score": 22,
                "engagement_score": 84,
                "eye_contact_pct": 86,
                "smile_score": 35,
                "micro_expressions": ["natural_smile"],
                "timestamp_ms": 10000,
            },
            current_turn=1,
            current_stage="introduction",
        )
        store = ingest_facial_telemetry(
            store,
            {
                "face_detected": True,
                "dominant_emotion": "stressed_tense",
                "confidence_score": 44,
                "stress_score": 74,
                "engagement_score": 68,
                "eye_contact_pct": 42,
                "brow_tension": 72,
                "micro_expressions": ["brow_furrow", "lip_press", "gaze_aversion"],
                "timestamp_ms": 20000,
            },
            current_turn=3,
            current_stage="scenario_simulation",
        )
        assert store["camera_active_samples"] == 2
        assert len(store["stress_spikes"]) == 1
        assert store["stress_spikes"][0]["stress_score"] == 74

        store, snap = record_turn_affect_snapshot(
            store,
            user_text="Şey yani emin değilim ama adım adım tahmin etmeye çalışayım.",
            turn_count=3,
            stage="scenario_simulation",
            tactical_move="analytical_estimation",
            question_preview="Tahmin sorusu",
            rms_energy=0.03,
        )
        assert snap["has_facial_data"] is True
        assert snap["filler_count"] >= 2
        assert snap["hedging_detected"] is True

        summary = summarize_session_affect({"affect_telemetry": store})
        assert summary is not None
        assert summary["has_facial_data"] is True
        assert summary["peak_stress_score"] == 74
        assert summary["avg_eye_contact_pct"] is not None
        assert len(summary["stress_correlations"]) >= 1

        # ---------------------------------------------------------------------
        # 2. Dinamik Direktör: Stres Empatisi, Uzatma Toparlama ve Senaryo Çeşitliliği
        # ---------------------------------------------------------------------
        stressed_profile = {
            "interview_preset": "dynamic_human",
            "interviewer_persona": "standard",
            "affect_telemetry": store,
        }
        brief = get_live_affect_brief(stressed_profile)
        assert brief["high_stress"] is True

        emp_plan = plan_director_move_deterministic(
            current_stage=InterviewStage.TECHNICAL_DEEP_DIVE.value,
            next_turn_count=3,
            user_text="Bilmiyorum, biraz takıldım.",
            candidate_profile=stressed_profile,
            role_title="Senior Backend Engineer",
        )
        assert emp_plan["tactical_move"] == "empathy_reframe"
        assert emp_plan["should_reference_cv"] is False

        rambling_text = " ".join(["sistem", "mimari", "aslında", "yani", "detay"] * 25)
        calm_store = ingest_facial_telemetry(
            None,
            {
                "face_detected": True,
                "dominant_emotion": "confident_calm",
                "confidence_score": 80,
                "stress_score": 20,
                "eye_contact_pct": 85,
                "timestamp_ms": 30000,
            },
        )
        redirect_plan = plan_director_move_deterministic(
            current_stage=InterviewStage.BACKGROUND.value,
            next_turn_count=4,
            user_text=rambling_text,
            candidate_profile={
                "interview_preset": "dynamic_human",
                "interviewer_persona": "standard",
                "affect_telemetry": calm_store,
            },
            role_title="Senior Backend Engineer",
        )
        assert redirect_plan["tactical_move"] == "redirect_concise"

        # Çok turlu dinamik akış: sabit CV sorularına saplanmadan farklı senaryolara geçmeli
        state = create_initial_state(
            session_id="dyn-flow-test",
            candidate_name="Kerem Aydın",
            role_title="Senior Software Engineer",
            candidate_profile={
                "interview_preset": "dynamic_human",
                "interviewer_persona": "standard",
                "detected_skills": ["Python", "FastAPI", "PostgreSQL"],
                "affect_telemetry": calm_store,
            },
        )
        sample_answers = [
            "Merhaba, hazırım. Son dönemde yüksek trafikli ödeme servisleri üzerinde çalışıyorum.",
            "PostgreSQL indeks stratejisini yeniden tasarlayıp p99 gecikmeyi 320ms'den 45ms'ye düşürdük.",
            "Önce nüfusu ve günlük sipariş oranını varsayım olarak alırım, sonra araç başına kapasiteye bölerim.",
            "Varsayımımı hafta içi ve hafta sonu pik trafiği için %30 marj ekleyerek kalibre ederim.",
            "Önce ödeme hatasını izole edip circuit breaker açarım, ürün yöneticisine 5 dakikalık net durum veririm.",
        ]
        seen_moves = []
        for ans in sample_answers:
            state = await run_interview_turn(state, ans)
            plan = state.get("director_plan") or {}
            seen_moves.append(plan.get("tactical_move"))
            # Kısa insan diyaloğu kontrolü (aşırı uzun oyalayıcı cevap olmamalı)
            reply_words = len((state.get("last_interviewer_response") or "").split())
            assert reply_words <= 48, f"Mülakatçı yanıtı çok uzun ({reply_words} kelime): {state['last_interviewer_response']}"

        assert len(set(seen_moves)) >= 3, f"Direktör yeterince dinamik çeşitlilik üretmedi: {seen_moves}"
        assert any(
            m in ("analytical_estimation", "hypothetical_curveball", "situational_roleplay")
            for m in seen_moves
        ), f"CV dışı dinamik senaryo hamlesi üretilmedi: {seen_moves}"

        # System Prompt kısalık kuralları ve duygu enjeksiyonu doğrulaması
        prompt = _build_interviewer_system_prompt(state, state["current_stage"])
        assert "EN FAZLA 2 KISA CÜMLE" in prompt
        assert "TEK TUR = TEK NET SORU" in prompt
        assert "MÜLAKAT DİREKTÖRÜ" in prompt
        assert "CANLI YÜZ & DUYGU SİNYALİ" in prompt

        # ---------------------------------------------------------------------
        # 3. 8 Boyutlu Değerlendirme Dosyası: Kalibrasyon (Güçlü vs Zayıf Aday)
        # ---------------------------------------------------------------------
        strong_report = await generate_interview_evaluation(state)
        assert len(strong_report["dimensions"]) == 8
        for key in (
            "technical_depth",
            "system_design",
            "analytical_problem_solving",
            "communication_clarity",
            "adaptability_curveball",
            "emotional_composure",
            "resume_consistency",
            "barge_in_composure",
        ):
            assert key in strong_report["dimensions"]
        assert strong_report["affect_summary"] is not None
        assert strong_report["director_summary"] is not None
        assert len(strong_report["question_audit"]) >= 4
        # A live simulation reports observed performance, not inferred seniority or hiring confidence.
        assert strong_report["estimated_seniority"] is None
        assert strong_report["decision_confidence_pct"] is None
        measured = [d["score"] for d in strong_report["dimensions"].values() if d["sources"]]
        assert strong_report["overall_score"] == round(sum(measured) / len(measured))
        assert "Güven: %" not in strong_report["markdown_report"]
        assert "Multimodal Duygu, Yüz İfadesi & Beden Dili Analizi" in strong_report["markdown_report"]
        assert "Soru-Soru Denetim Matrisi" in strong_report["markdown_report"]

        # Zayıf/kaçamak aday gerçekten düşük puan + kırmızı bayrak almalı
        weak_state = create_initial_state(
            session_id="weak-cand-test",
            candidate_name="Test Aday",
            role_title="Senior Backend Engineer",
            candidate_profile={"affect_telemetry": store},
        )
        weak_state["turn_count"] = 3
        weak_state["messages"] = [
            AIMessage(content="Yüksek trafikte veritabanı kilidini nasıl çözersin?"),
            HumanMessage(content="Bilmiyorum, emin değilim."),
            AIMessage(content="Bir tahmin sorusu deneyelim, nasıl yaklaşırsın?"),
            HumanMessage(content="Fikrim yok, pas geçebilir miyiz?"),
            AIMessage(content="Peki kriz anında ilk ne yaparsın?"),
            HumanMessage(content="Hatırlamıyorum."),
        ]
        weak_report = await generate_interview_evaluation(weak_state)
        assert weak_report["overall_score"] < 58, f"Zayıf aday puanı şişirilmiş: {weak_report['overall_score']}"
        assert weak_report["hiring_recommendation"] == "No Hire"
        assert len(weak_report["red_flags"]) >= 1

        # ---------------------------------------------------------------------
        # 4. WebSocket affect_telemetry + director_plan + Export Doğrulaması
        # ---------------------------------------------------------------------
        await init_db()
        ws_sid = str(uuid.uuid4())
        mock_ws = MockAsyncWebSocket()
        ws_task = asyncio.create_task(
            interview_websocket_endpoint(websocket=mock_ws, session_id=ws_sid)
        )
        try:
            conn = await mock_ws.client_receive_json(timeout=5.0)
            assert conn["type"] == "session_connected"

            await mock_ws.client_send_json(
                {
                    "type": "affect_telemetry",
                    "face_detected": True,
                    "dominant_emotion": "focused_thinking",
                    "confidence_score": 76,
                    "stress_score": 32,
                    "engagement_score": 82,
                    "eye_contact_pct": 84,
                    "micro_expressions": ["brow_furrow"],
                }
            )
            ack = await mock_ws.client_receive_json(timeout=5.0)
            assert ack["type"] == "affect_telemetry_ack"
            assert ack["dominant_emotion"] == "focused_thinking"
            assert ack["samples_total"] == 1

            await mock_ws.client_send_json(
                {
                    "type": "candidate_input",
                    "text": "Merhaba, Python ve dağıtık sistemlerde p99 gecikmeyi %60 düşürdüm.",
                }
            )
            saw_director_plan = False
            while True:
                ev: Dict[str, Any] = await mock_ws.client_receive_json(timeout=15.0)
                if ev.get("type") == "adaptive_progress_update" and ev.get("director_plan"):
                    saw_director_plan = True
                elif ev.get("type") == "interviewer_turn_complete":
                    break
            assert saw_director_plan, "WebSocket adaptive_progress_update içinde director_plan gelmedi!"

            # JSON & HTML export yeni alanları içermeli
            json_resp = await export_interview_report(session_id=ws_sid, format="json")
            parsed_json = json.loads(json_resp.body.decode("utf-8"))
            assert parsed_json["schema_version"] == "1.1"
            assert parsed_json["affect_summary"]["has_facial_data"] is True
            assert len(parsed_json["scorecard"]["dimensions"]) == 8

            html_resp = await export_interview_report(session_id=ws_sid, format="html")
            html_text = html_resp.body.decode("utf-8")
            assert "Multimodal Yüz İfadesi & Duygu Analizi" in html_text
            assert "Soru-Soru Denetim Matrisi" in html_text
        finally:
            await mock_ws.client_close()
            try:
                await asyncio.wait_for(ws_task, timeout=5.0)
            except Exception:
                ws_task.cancel()
            session_manager._sessions.pop(ws_sid, None)
            session_manager._session_archive.pop(ws_sid, None)
    finally:
        settings.EMBEDDING_PROVIDER = orig_emb
        settings.LLM_PROVIDER = orig_llm
        rag.reset_embedding_runtime_caches()
        await close_db()


def test_dynamic_director_and_affect() -> None:
    asyncio.run(run_dynamic_director_and_affect_tests())
