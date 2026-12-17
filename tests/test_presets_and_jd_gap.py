"""
Aşama 8 Testleri — İş İlanı (JD) ↔ CV Boşluk Analizi & Rol/Kişilik Şablonları.

Doğrulananlar:
1. GET /presets: 5 rol şablonu (Backend, System Design, Full-Stack, AI/LLM, Behavioral)
   ve 3 mülakatçı kişilik modu (Destekleyici, Standart, FAANG Bar-Raiser) kataloğu.
2. İş İlanı (JD) ayrıştırma: must_have vs nice_to_have sınıflandırması ve alias çözümü
   (K8s -> Kubernetes, Postgres -> PostgreSQL vb.).
3. CV ↔ JD Boşluk Analizi: ağırlıklı uyum skoru, örtüşen/eksik yetkinlikler ve hedefli
   yoklama soruları; CV yüklendikten sonra otomatik yeniden hesaplama.
4. pgvector depolama: `source_type="job_description"` + `source_type="resume"` birlikte
   kayıt ve semantik RAG sorgusu.
5. LangGraph System Prompt & çevrimdışı fallback: seçili şablon, FAANG/Destekleyici
   kişilik yönergesi ve eksik JD yetkinliklerinin mülakatçı sorularına yansıması.
6. WebSocket `set_interview_config` canlı güncelleme + Evaluation Scorecard JD özeti.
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
    CreateInterviewRequest,
    InterviewConfigRequest,
    JobDescriptionRequest,
    create_interview_session,
    get_session_gap_analysis,
    interview_websocket_endpoint,
    list_interview_presets,
    update_session_interview_config,
    upload_session_job_description,
)
from services.evaluation_service import generate_interview_evaluation
from services.preset_and_jd_service import (
    analyze_job_description,
    compute_cv_jd_gap_analysis,
)
from tests.test_interrupt_flow import MockAsyncWebSocket

SAMPLE_JD = """
Senior Backend & AI Platform Engineer
Requirements:
- Strong experience in Python, FastAPI, Postgres and pgvector
- Event-driven microservices with Kafka, Redis and K8s
- Production CI/CD and Docker pipelines
Nice to have:
- Terraform, Grafana and LangGraph experience
"""


async def run_stage8_tests() -> None:
    orig_emb_provider = settings.EMBEDDING_PROVIDER
    orig_llm_provider = settings.LLM_PROVIDER
    settings.EMBEDDING_PROVIDER = "local"
    settings.LLM_PROVIDER = "mock"
    rag.reset_embedding_runtime_caches()

    try:
        # ---------------------------------------------------------------------
        # 1. Rol Şablonu & Kişilik Kataloğu
        # ---------------------------------------------------------------------
        catalog = await list_interview_presets()
        preset_ids = {p["id"] for p in catalog["presets"]}
        persona_ids = {p["id"] for p in catalog["personas"]}
        assert {
            "backend_senior",
            "system_design",
            "frontend_fullstack",
            "ai_ml_engineer",
            "behavioral_leadership",
        }.issubset(preset_ids)
        assert {"supportive", "standard", "faang_bar_raiser", "skeptic", "reserved", "challenger", "technical", "founder", "corporate", "detail", "negotiator"} == persona_ids

        # ---------------------------------------------------------------------
        # 2. JD Analizi (must-have vs nice-to-have + alias) & CV ↔ JD Boşluk Analizi
        # ---------------------------------------------------------------------
        jd_analysis = analyze_job_description(SAMPLE_JD, title="Senior Backend & AI Platform Engineer")
        assert "PostgreSQL" in jd_analysis["must_have_skills"], jd_analysis["must_have_skills"]
        assert "Kubernetes" in jd_analysis["must_have_skills"], jd_analysis["must_have_skills"]
        assert "Kafka" in jd_analysis["must_have_skills"]
        assert "Terraform" in jd_analysis["nice_to_have_skills"]
        assert "Grafana" in jd_analysis["nice_to_have_skills"]
        assert "Terraform" not in jd_analysis["must_have_skills"]

        cv_skills = ["Python", "FastAPI", "PostgreSQL", "pgvector", "Redis", "Docker", "LangGraph"]
        gap = compute_cv_jd_gap_analysis(cv_skills=cv_skills, jd_analysis=jd_analysis)
        assert gap["has_jd"] is True and gap["has_cv"] is True
        assert "Python" in gap["matched_skills"]
        assert "LangGraph" in gap["matched_skills"]
        assert "Kafka" in gap["missing_must_have_skills"]
        assert "Kubernetes" in gap["missing_must_have_skills"]
        assert "Terraform" in gap["missing_nice_to_have_skills"]
        assert 40 <= gap["match_score"] <= 90, f"Beklenen aralık dışı skor: {gap['match_score']}"
        assert len(gap["probe_questions"]) >= 2

        # ---------------------------------------------------------------------
        # 3. REST: Oturum Oluşturma (preset + persona + JD) & pgvector JD chunk
        # ---------------------------------------------------------------------
        await init_db()
        created = await create_interview_session(
            payload=CreateInterviewRequest(
                consent=True,
                candidate_name="Elif Yılmaz",
                role_title="Senior Backend & AI Engineer",
                interview_preset="system_design",
                interviewer_persona="faang_bar_raiser",
                job_description=SAMPLE_JD,
                resume_chunks=[
                    "[Bölüm: Experience] Python, FastAPI, PostgreSQL, pgvector ve Redis ile yüksek trafikli RAG servisleri geliştirdim."
                ],
            ),
            db=None,  # type: ignore[arg-type]
        )
        sid = created.session_id
        assert created.interview_preset == "system_design"
        assert created.interviewer_persona == "faang_bar_raiser"
        assert created.jd_gap_analysis is not None
        assert "Kafka" in created.jd_gap_analysis["missing_must_have_skills"]

        # pgvector içinde hem resume hem job_description chunk'ları aranabilir olmalı
        q_vec = await rag.generate_query_embedding("Kafka Kubernetes CI/CD")
        jd_matches = await rag.retrieve_relevant_chunks(
            db=None,  # type: ignore[arg-type]
            query_embedding=q_vec,
            session_id=uuid.UUID(sid),
            source_type="job_description",
            top_k=3,
        )
        assert len(jd_matches) >= 1, "job_description chunk pgvector'de bulunamadı!"

        # REST /{session_id}/gap-analysis & /{session_id}/job-description & /{session_id}/config
        gap_resp = await get_session_gap_analysis(sid)
        assert gap_resp["has_jd"] is True
        assert gap_resp["gap_analysis"]["match_score"] == created.jd_gap_analysis["match_score"]

        upd_jd = await upload_session_job_description(
            session_id=sid,
            payload=JobDescriptionRequest(
                job_description="Requirements: Python, FastAPI, PostgreSQL, Redis, GraphQL, Kubernetes",
                title="Staff Backend Engineer",
            ),
            db=None,  # type: ignore[arg-type]
        )
        assert upd_jd["chunks_stored"] >= 1
        assert "GraphQL" in upd_jd["gap_analysis"]["missing_must_have_skills"]

        upd_cfg = await update_session_interview_config(
            session_id=sid,
            payload=InterviewConfigRequest(
                interview_preset="behavioral_leadership",
                interviewer_persona="supportive",
            ),
        )
        assert upd_cfg["interview_preset"] == "behavioral_leadership"
        assert upd_cfg["interviewer_persona"] == "supportive"

        # ---------------------------------------------------------------------
        # 4. LangGraph System Prompt & Fallback Yanıt Doğrulaması
        # ---------------------------------------------------------------------
        state = create_initial_state(
            session_id=sid,
            candidate_name="Elif Yılmaz",
            role_title="Staff Backend Engineer",
            candidate_profile={
                "detected_skills": cv_skills,
                "interview_preset": "system_design",
                "interviewer_persona": "faang_bar_raiser",
                "jd_gap_analysis": gap,
            },
        )
        prompt = _build_interviewer_system_prompt(
            state, InterviewStage.TECHNICAL_DEEP_DIVE.value
        )
        assert "System Design" in prompt
        assert "FAANG BAR-RAISER" in prompt
        assert "İŞ İLANI (JD) ↔ CV BOŞLUK ANALİZİ" in prompt
        assert "Kafka" in prompt

        bg_fallback = _generate_context_aware_fallback_response(
            state, InterviewStage.BACKGROUND.value
        )
        assert "Doğrudan ve ölçülebilir" in bg_fallback
        assert "Kafka" in bg_fallback or "Kubernetes" in bg_fallback

        # Supportive Behavioral fallback
        state_beh = create_initial_state(
            session_id="beh-test",
            candidate_name="Elif Yılmaz",
            role_title="Engineering Lead",
            candidate_profile={
                "detected_skills": ["Python"],
                "interview_preset": "behavioral_leadership",
                "interviewer_persona": "supportive",
            },
        )
        beh_fallback = _generate_context_aware_fallback_response(
            state_beh, InterviewStage.BACKGROUND.value
        )
        assert "STAR" in beh_fallback
        assert "Harika bir paylaşım" in beh_fallback

        # ---------------------------------------------------------------------
        # 5. WebSocket set_interview_config Canlı Güncelleme
        # ---------------------------------------------------------------------
        ws_sid = str(uuid.uuid4())
        mock_ws = MockAsyncWebSocket()
        ws_task = asyncio.create_task(
            interview_websocket_endpoint(websocket=mock_ws, session_id=ws_sid)
        )
        try:
            connected = await mock_ws.client_receive_json(timeout=5.0)
            assert connected["type"] == "session_connected"

            await mock_ws.client_send_json(
                {
                    "type": "set_interview_config",
                    "interview_preset": "ai_ml_engineer",
                    "interviewer_persona": "faang_bar_raiser",
                }
            )
            cfg_ev: Dict[str, Any] = await mock_ws.client_receive_json(timeout=5.0)
            assert cfg_ev["type"] == "interview_config_updated"
            assert cfg_ev["interview_preset"] == "ai_ml_engineer"
            assert cfg_ev["interviewer_persona"] == "faang_bar_raiser"
        finally:
            await mock_ws.client_close()
            try:
                await asyncio.wait_for(ws_task, timeout=5.0)
            except Exception:
                ws_task.cancel()

        # ---------------------------------------------------------------------
        # 6. Değerlendirme Raporu (Scorecard) JD & Preset Entegrasyonu
        # ---------------------------------------------------------------------
        state["messages"] = [
            HumanMessage(content="FastAPI, pgvector ve Redis kullanarak asenkron RAG sistemi kurdum."),
            AIMessage(content="Kafka tarafındaki deneyiminiz nedir?"),
            HumanMessage(content="Kafka ile event-driven pipeline ve idempotent consumer yazdım."),
        ]
        state["turn_count"] = 2
        report = await generate_interview_evaluation(state)
        assert report["interview_preset"] == "system_design"
        assert report["interviewer_persona"] == "faang_bar_raiser"
        assert report["jd_gap_analysis"] is not None
        assert "İş İlanı (JD) ↔ CV Boşluk Analizi" in report["markdown_report"]
        assert "FAANG Bar-Raiser" in report["markdown_report"]

    finally:
        settings.EMBEDDING_PROVIDER = orig_emb_provider
        settings.LLM_PROVIDER = orig_llm_provider
        rag.reset_embedding_runtime_caches()
        await close_db()


def test_presets_and_jd_gap() -> None:
    asyncio.run(run_stage8_tests())


if __name__ == "__main__":
    print("=" * 84)
    print("AŞAMA 8 — İŞ İLANI (JD) ↔ CV BOŞLUK ANALİZİ & ROL/KİŞİLİK ŞABLONLARI TESTLERİ")
    print("=" * 84)
    test_presets_and_jd_gap()
    print("  [PASS] 5 rol şablonu & 3 kişilik modu kataloğu doğrulandı")
    print("  [PASS] JD must-have/nice-to-have ayrıştırma, alias çözümleme ve CV boşluk skoru")
    print("  [PASS] pgvector job_description kayıt/arama + REST /presets, /config, /job-description, /gap-analysis")
    print("  [PASS] LangGraph System Prompt, fallback yanıtları, WS set_interview_config ve Scorecard JD özeti")
    print("=" * 84)
    print("[SONUÇ: AŞAMA 8 TÜM TESTLER BAŞARILI]")
    print("=" * 84)
