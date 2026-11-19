import asyncio
import sys
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from langchain_core.messages import AIMessage, HumanMessage

from agents.state import create_initial_state
from services.evaluation_service import generate_interview_evaluation


async def run_evaluation_report_tests() -> None:
    session_id = str(uuid.uuid4())
    state = create_initial_state(
        session_id=session_id,
        candidate_name="Deniz Kaya",
        role_title="Senior Backend & AI Engineer",
        candidate_profile={
            "detected_skills": ["Python", "FastAPI", "LangGraph", "pgvector", "RabbitMQ", "Kubernetes"],
            "retrieved_competencies": ["FastAPI", "pgvector", "RabbitMQ"],
        },
    )
    state["turn_count"] = 3
    state["interruption_count"] = 1
    state["current_stage"] = "technical_deep_dive"
    state["messages"] = [
        HumanMessage(
            content="Merhaba, 7 yıldır Python, FastAPI ve asyncio ile yüksek eşzamanlı mikroservis sistemleri geliştiriyorum."
        ),
        AIMessage(content="Harika! RabbitMQ ve pgvector mimarinizde darboğazı nasıl çözdünüz?"),
        HumanMessage(
            content="Kubernetes üzerinde çalışan servislerde RabbitMQ kuyruk gecikmesini ve PostgreSQL pgvector indeks optimizasyonunu yaparak latency değerini %75 düşürdük."
        ),
        AIMessage(content="Çok iyi. LangGraph durum yönetiminde söz kesme akışını nasıl kurguladınız?"),
        HumanMessage(
            content="WebRTC ve WebSocket üzerinden akıllı VAD ile aktif asyncio görevini iptal edip idempotent kurtarma düğümünü tetikledik."
        ),
    ]

    report = await generate_interview_evaluation(state)

    assert 0 <= report["overall_score"] <= 100
    assert report["overall_score"] >= 70, f"Güçlü teknik aday yüksek puan almalıdır: {report['overall_score']}"
    assert report["hiring_recommendation"] in ("Strong Hire", "Hire", "Lean Hire", "No Hire")

    dims = report["dimensions"]
    for key in (
        "technical_depth",
        "system_design",
        "communication_clarity",
        "resume_consistency",
        "barge_in_composure",
    ):
        assert key in dims, f"Eksik değerlendirme boyutu: {key}"
        assert 0 <= dims[key]["score"] <= 100
        assert dims[key]["rationale"]

    assert len(report["strengths"]) >= 1
    assert len(report["improvement_areas"]) >= 1
    assert len(report["evidence_quotes"]) >= 1
    assert "# Teknik Mülakat Değerlendirme Raporu" in report["markdown_report"]
    assert "Deniz Kaya" in report["markdown_report"]


def test_evaluation_report_generation() -> None:
    asyncio.run(run_evaluation_report_tests())


if __name__ == "__main__":
    print("=" * 84)
    print("MİLESTONE 3 — MÜLAKAT SONU OTONOM DEĞERLENDİRME RAPORU (SCORECARD) TESTLERİ")
    print("=" * 84)
    test_evaluation_report_generation()
    print("  [PASS] 5 boyutlu Scorecard, CV-RAG tutarlılığı, kanıt alıntıları ve Markdown çıktısı")
    print("=" * 84)
    print("[SONUÇ: MİLESTONE 3 TÜM TESTLER BAŞARILI]")
    print("=" * 84)
