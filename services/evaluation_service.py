import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx
from langchain_core.messages import AIMessage, HumanMessage

from agents.state import InterviewState
from config import settings
from services.preset_and_jd_service import (
    resolve_interview_preset,
    resolve_interviewer_persona,
)

logger = logging.getLogger(__name__)

_SYSTEM_DESIGN_TERMS = {
    "mikroservis",
    "microservices",
    "ölçeklenebilirlik",
    "scalability",
    "kuyruk",
    "queue",
    "rabbitmq",
    "kafka",
    "redis",
    "cache",
    "önbellek",
    "kubernetes",
    "docker",
    "load balancer",
    "latency",
    "gecikme",
    "asenkron",
    "async",
    "asyncio",
    "concurrency",
    "eşzamanlılık",
    "pgvector",
    "postgresql",
    "index",
    "indeks",
    "webrtc",
    "websocket",
    "event-driven",
    "idempotent",
    "retry",
    "circuit breaker",
    "sharding",
    "replication",
    "darboğaz",
    "bottleneck",
}

_TECHNICAL_DEPTH_TERMS = {
    "fastapi",
    "python",
    "langgraph",
    "langchain",
    "rag",
    "embedding",
    "vektör",
    "vector",
    "cosine",
    "sqlalchemy",
    "asyncpg",
    "pydantic",
    "rest",
    "graphql",
    "grpc",
    "sql",
    "nosql",
    "llm",
    "prompt",
    "stt",
    "tts",
    "vad",
    "benchmark",
    "profiling",
    "memory",
    "cpu",
    "thread",
    "coroutine",
    "transaction",
    "acid",
    "oauth",
    "jwt",
    "ci/cd",
    "test",
    "pytest",
}


def _recommendation_for_score(overall: int) -> str:
    if overall >= 85:
        return "Strong Hire"
    if overall >= 72:
        return "Hire"
    if overall >= 58:
        return "Lean Hire"
    return "No Hire"


def _extract_transcript_pairs(state: InterviewState) -> List[Dict[str, str]]:
    pairs: List[Dict[str, str]] = []
    for msg in state.get("messages", []):
        content = (msg.content if isinstance(msg.content, str) else str(msg.content)).strip()
        if not content:
            continue
        if isinstance(msg, HumanMessage):
            pairs.append({"role": "candidate", "content": content})
        elif isinstance(msg, AIMessage):
            pairs.append({"role": "interviewer", "content": content})
    return pairs


def _build_markdown_report(report: Dict[str, Any]) -> str:
    dims = report.get("dimensions", {})
    lines = [
        f"# Teknik Mülakat Değerlendirme Raporu — {report.get('candidate_name', 'Aday')}",
        "",
        f"- **Pozisyon:** {report.get('role_title', '-')}",
        f"- **Oturum ID:** `{report.get('session_id', '-')}`",
        f"- **Tarih (UTC):** {report.get('generated_at', '-')}",
        f"- **Mülakat Aşaması / Tur:** `{report.get('current_stage', '-')}` ({report.get('turn_count', 0)} tur, {report.get('interruption_count', 0)} söz kesme)",
        f"- **Genel Skor:** **{report.get('overall_score', 0)} / 100**",
        f"- **İşe Alım Önerisi:** **{report.get('hiring_recommendation', '-')}**",
        f"- **Mülakat Şablonu / Kişilik:** {report.get('interview_preset_name', 'Standart')} • {report.get('interviewer_persona_name', 'Standart')}",
        "",
        "## Yönetici Özeti",
        report.get("executive_summary", ""),
        "",
        "## 5 Boyutlu Yetkinlik Puanlaması",
        "",
        "| Boyut | Puan (0-100) | Değerlendirme |",
        "| :--- | :---: | :--- |",
    ]
    dim_labels = [
        ("technical_depth", "Teknik Derinlik"),
        ("system_design", "Sistem Tasarımı & Mimari"),
        ("communication_clarity", "İletişim Netliği"),
        ("resume_consistency", "CV–Yanıt Tutarlılığı (RAG)"),
        ("barge_in_composure", "Söz Kesme & Baskı Yönetimi"),
    ]
    for key, label in dim_labels:
        d = dims.get(key) or {}
        lines.append(f"| {label} | **{d.get('score', 0)}** | {d.get('rationale', '-')} |")

    lines.extend(["", "## Güçlü Yönler"])
    for item in report.get("strengths", []):
        lines.append(f"- {item}")

    lines.extend(["", "## Gelişim Alanları"])
    for item in report.get("improvement_areas", []):
        lines.append(f"- {item}")

    quotes = report.get("evidence_quotes", [])
    if quotes:
        lines.extend(["", "## Diyalogdan Kanıt Alıntıları"])
        for q in quotes:
            lines.append(f"> \"{q}\"")
            lines.append("")

    jd_gap = report.get("jd_gap_analysis") or {}
    if isinstance(jd_gap, dict) and jd_gap.get("has_jd"):
        matched_str = ", ".join(jd_gap.get("matched_skills") or []) or "-"
        missing_str = ", ".join(jd_gap.get("missing_must_have_skills") or []) or "Kritik eksik yok"
        lines.extend(
            [
                "",
                "## İş İlanı (JD) ↔ CV Boşluk Analizi",
                f"- **Uyum Skoru:** **%{jd_gap.get('match_score', 0)}** ({jd_gap.get('match_level', '-')})",
                f"- **Örtüşen Yetkinlikler:** {matched_str}",
                f"- **Kritik Eksikler:** {missing_str}",
                f"- **Özet:** {jd_gap.get('summary', '')}",
            ]
        )

    adaptive_sum = report.get("adaptive_summary") or {}
    if isinstance(adaptive_sum, dict) and adaptive_sum.get("final_difficulty_level"):
        covered_str = ", ".join(adaptive_sum.get("covered_topics") or []) or "-"
        lines.extend(
            [
                "",
                "## Adaptif Zorluk & Konu Kapsamı Özeti",
                f"- **Final Zorluk Seviyesi:** **{adaptive_sum.get('final_difficulty_label', '-')}** (`{adaptive_sum.get('final_difficulty_level')}`)",
                f"- **Ortalama Tur Derinliği:** **{adaptive_sum.get('avg_depth_score', 0)} / 100**",
                f"- **Konu Kapsamı:** **%{adaptive_sum.get('coverage_percent', 0)}** ({covered_str})",
            ]
        )

    code_exec = report.get("code_execution_summary") or {}
    if isinstance(code_exec, dict) and code_exec.get("status"):
        lines.extend(
            [
                "",
                "## Canlı Kodlama Sandbox Sonucu",
                f"- **Görev / Dil:** {code_exec.get('challenge_title') or 'Serbest Kod'} (`{code_exec.get('language', 'python')}`)",
                f"- **Durum:** **{code_exec.get('status')}** — {code_exec.get('summary', '-')}",
            ]
        )

    return "\n".join(lines).strip() + "\n"


def _heuristic_evaluation(state: InterviewState) -> Dict[str, Any]:
    """
    Harici LLM anahtarı olmadığında veya çevrimdışı modda adayın tüm yanıtlarını,
    CV/RAG teknik yetkinlik örtüşmesini, mimari kelime dağarcığını ve söz kesme
    tepkisini kanıta dayalı olarak puanlayan deterministik değerlendirici.
    """
    candidate_name = state.get("candidate_name") or "Aday"
    role_title = state.get("role_title") or "Senior Backend Developer"
    profile = state.get("candidate_profile") or {}
    transcript = _extract_transcript_pairs(state)
    candidate_msgs = [m["content"] for m in transcript if m["role"] == "candidate"]
    combined_lower = " ".join(candidate_msgs).lower()

    total_words = sum(len(m.split()) for m in candidate_msgs)
    avg_words = (total_words / len(candidate_msgs)) if candidate_msgs else 0.0

    # 1. Teknik Derinlik
    tech_hits = sorted({t for t in _TECHNICAL_DEPTH_TERMS if t in combined_lower})
    has_code = bool(profile.get("latest_code_submission"))
    tech_score = min(98, max(35, 46 + len(tech_hits) * 6 + (10 if has_code else 0) + min(12, int(avg_words // 6))))

    # 2. Sistem Tasarımı & Mimari
    design_hits = sorted({t for t in _SYSTEM_DESIGN_TERMS if t in combined_lower})
    design_score = min(98, max(35, 44 + len(design_hits) * 7 + min(12, len(candidate_msgs) * 3)))

    # 3. İletişim Netliği
    if not candidate_msgs:
        comm_score = 40
    elif 10 <= avg_words <= 75:
        comm_score = min(95, 72 + min(18, len(candidate_msgs) * 4))
    elif avg_words > 75:
        comm_score = 78
    else:
        comm_score = 62

    # 4. CV - Yanıt Tutarlılığı (RAG çapraz doğrulaması)
    cv_skills = list(profile.get("detected_skills") or profile.get("retrieved_competencies") or [])
    matched_cv_skills = [s for s in cv_skills if s.lower() in combined_lower]
    if cv_skills:
        overlap_ratio = len(matched_cv_skills) / max(1, min(len(cv_skills), 6))
        rag_score = min(98, int(round(56 + overlap_ratio * 40)))
    else:
        rag_score = 68 if candidate_msgs else 50

    # 5. Söz Kesme & Baskı Yönetimi
    interruption_count = int(state.get("interruption_count") or 0)
    if interruption_count == 0:
        barge_score = 80 if candidate_msgs else 60
        barge_note = "Mülakat boyunca sakin ve akıcı bir konuşma ritmi korundu."
    elif interruption_count <= 3:
        barge_score = min(94, 78 + (6 if avg_words >= 12 else 0))
        barge_note = f"{interruption_count} söz kesme (barge-in) anında konuyu dağıtmadan bağlamı toparladı."
    else:
        barge_score = 68
        barge_note = f"{interruption_count} kez söz kesildi; dinleme ve yanıt sırası yönetimi geliştirilebilir."

    overall = int(
        round(
            tech_score * 0.28
            + design_score * 0.25
            + comm_score * 0.17
            + rag_score * 0.18
            + barge_score * 0.12
        )
    )
    recommendation = _recommendation_for_score(overall)

    strengths: List[str] = []
    if tech_hits:
        strengths.append(
            f"Teknik yanıtlarda somut teknoloji hakimiyeti gözlendi ({', '.join(tech_hits[:6])})."
        )
    if design_hits:
        strengths.append(
            f"Ölçeklenebilirlik ve sistem tasarımı kavramlarına aktif değindi ({', '.join(design_hits[:5])})."
        )
    if matched_cv_skills:
        strengths.append(
            f"Özgeçmişteki yetkinliklerle ({', '.join(matched_cv_skills[:5])}) sözlü yanıtlar tutarlı."
        )
    if has_code:
        strengths.append("Canlı kod/mimari panelinde somut uygulama paylaşımı yaptı.")
    if not strengths:
        strengths.append("Mülakat akışına düzenli katılım gösterdi ve soruları doğrudan yanıtladı.")

    improvements: List[str] = []
    if len(design_hits) < 2:
        improvements.append("Yanıtlarda darboğaz, hata toleransı ve ölçülebilir performans metriklerine daha fazla yer verilebilir.")
    if avg_words < 14:
        improvements.append("Teknik örnekler daha fazla mimari gerekçe ve trade-off açıklamasıyla derinleştirilebilir.")
    if cv_skills and not matched_cv_skills:
        improvements.append("Özgeçmişte yer alan spesifik proje ve teknolojilerden daha somut örnekler paylaşılabilir.")
    if not improvements:
        improvements.append("Üretim ortamı gözlemlenebilirliği (observability) ve uç durum (edge-case) analizleri ek derinlik katabilir.")

    evidence_quotes = [m[:180] for m in candidate_msgs[:3]]

    executive_summary = (
        f"{candidate_name}, '{role_title}' pozisyonu simülasyonunda toplam {len(candidate_msgs)} aday yanıtı "
        f"üzerinden {overall}/100 genel puan alarak '{recommendation}' seviyesinde değerlendirildi. "
        f"Teknik derinlik ({tech_score}) ve sistem tasarımı ({design_score}) boyutları öne çıkarken, "
        f"CV-yanıt tutarlılığı {rag_score}/100 olarak ölçüldü."
    )

    dimensions = {
        "technical_depth": {
            "score": tech_score,
            "rationale": f"Tespit edilen teknik terimler: {', '.join(tech_hits[:5]) or 'Temel düzey'}.",
        },
        "system_design": {
            "score": design_score,
            "rationale": f"Mimari ve ölçekleme odağı: {', '.join(design_hits[:5]) or 'Geliştirilebilir'}.",
        },
        "communication_clarity": {
            "score": comm_score,
            "rationale": f"Ortalama yanıt uzunluğu ~{int(round(avg_words))} kelime; yapılandırılmış anlatım.",
        },
        "resume_consistency": {
            "score": rag_score,
            "rationale": (
                f"CV yetkinlikleriyle örtüşen terimler: {', '.join(matched_cv_skills[:5])}."
                if matched_cv_skills
                else "CV yüklü değilse veya spesifik proje eşleşmesi sınırlıysa taban puan uygulandı."
            ),
        },
        "barge_in_composure": {
            "score": barge_score,
            "rationale": barge_note,
        },
    }

    preset = resolve_interview_preset(profile.get("interview_preset"))
    persona = resolve_interviewer_persona(profile.get("interviewer_persona"))
    jd_gap = profile.get("jd_gap_analysis") or {}
    adaptive_raw = profile.get("adaptive_metrics") or {}
    adaptive_summary = (
        {
            "final_difficulty_level": adaptive_raw.get("difficulty_level"),
            "final_difficulty_label": adaptive_raw.get("difficulty_label"),
            "difficulty_mode": adaptive_raw.get("difficulty_mode", "auto"),
            "avg_depth_score": adaptive_raw.get("avg_depth_score", 0),
            "coverage_percent": adaptive_raw.get("coverage_percent", 0),
            "covered_topics": adaptive_raw.get("covered_topics", []),
            "difficulty_history": adaptive_raw.get("difficulty_history", []),
        }
        if isinstance(adaptive_raw, dict) and adaptive_raw.get("difficulty_level")
        else None
    )

    code_exec_raw = profile.get("latest_code_execution") or (
        (profile.get("latest_code_submission") or {}).get("execution_result")
        if isinstance(profile.get("latest_code_submission"), dict)
        else None
    )
    code_execution_summary = (
        {
            "status": code_exec_raw.get("status"),
            "language": code_exec_raw.get("language"),
            "challenge_id": code_exec_raw.get("challenge_id"),
            "challenge_title": code_exec_raw.get("challenge_title"),
            "tests_passed": code_exec_raw.get("tests_passed", 0),
            "tests_total": code_exec_raw.get("tests_total", 0),
            "duration_ms": code_exec_raw.get("duration_ms", 0),
            "summary": code_exec_raw.get("summary", ""),
        }
        if isinstance(code_exec_raw, dict) and code_exec_raw.get("status")
        else None
    )

    report: Dict[str, Any] = {
        "session_id": str(state.get("session_id") or ""),
        "candidate_name": candidate_name,
        "role_title": role_title,
        "current_stage": state.get("current_stage") or "introduction",
        "turn_count": int(state.get("turn_count") or 0),
        "interruption_count": interruption_count,
        "interview_preset": preset["id"],
        "interview_preset_name": preset["name"],
        "interviewer_persona": persona["id"],
        "interviewer_persona_name": persona["name"],
        "jd_gap_analysis": jd_gap if isinstance(jd_gap, dict) and jd_gap.get("has_jd") else None,
        "adaptive_summary": adaptive_summary,
        "code_execution_summary": code_execution_summary,
        "overall_score": overall,
        "hiring_recommendation": recommendation,
        "executive_summary": executive_summary,
        "dimensions": dimensions,
        "strengths": strengths,
        "improvement_areas": improvements,
        "evidence_quotes": evidence_quotes,
        "evaluated_by": "heuristic_rubric_engine",
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    report["markdown_report"] = _build_markdown_report(report)
    return report


async def _try_llm_evaluation(state: InterviewState) -> Optional[Dict[str, Any]]:
    provider = (settings.LLM_PROVIDER or "openai").lower().strip()
    if provider == "mock":
        return None
    if not (settings.has_openai_key or settings.has_gemini_key):
        return None

    transcript = _extract_transcript_pairs(state)
    if not transcript:
        return None

    profile = state.get("candidate_profile") or {}
    skills = list(profile.get("detected_skills") or profile.get("retrieved_competencies") or [])
    rag_context = state.get("rag_context") or []
    preset = resolve_interview_preset(profile.get("interview_preset"))
    persona = resolve_interviewer_persona(profile.get("interviewer_persona"))
    jd_gap = profile.get("jd_gap_analysis") or {}
    jd_line = (
        f"JD-CV Uyum: %{jd_gap.get('match_score', 0)} | Eksik Zorunlu: {', '.join(jd_gap.get('missing_must_have_skills') or []) or 'Yok'}\n"
        if isinstance(jd_gap, dict) and jd_gap.get("has_jd")
        else ""
    )

    prompt = (
        "Sen kıdemli bir teknik mülakat değerlendirme komitesisin. Aşağıdaki mülakat transkriptini, "
        "adayın CV/RAG yetkinliklerini ve söz kesme sayısını inceleyip YALNIZCA geçerli bir JSON nesnesi döndür.\n"
        "JSON şeması:\n"
        "{\n"
        '  "overall_score": 0-100 int,\n'
        '  "hiring_recommendation": "Strong Hire"|"Hire"|"Lean Hire"|"No Hire",\n'
        '  "executive_summary": "Türkçe 2-3 cümle özet",\n'
        '  "dimensions": {\n'
        '    "technical_depth": {"score": 0-100, "rationale": "Türkçe kısa gerekçe"},\n'
        '    "system_design": {"score": 0-100, "rationale": "Türkçe kısa gerekçe"},\n'
        '    "communication_clarity": {"score": 0-100, "rationale": "Türkçe kısa gerekçe"},\n'
        '    "resume_consistency": {"score": 0-100, "rationale": "Türkçe kısa gerekçe"},\n'
        '    "barge_in_composure": {"score": 0-100, "rationale": "Türkçe kısa gerekçe"}\n'
        "  },\n"
        '  "strengths": ["..."],\n'
        '  "improvement_areas": ["..."],\n'
        '  "evidence_quotes": ["adayın gerçek cümlelerinden kısa alıntılar"]\n'
        "}\n\n"
        f"Aday: {state.get('candidate_name')} | Pozisyon: {state.get('role_title')}\n"
        f"Mülakat Şablonu: {preset['name']} | Kişilik: {persona['name']}\n"
        f"{jd_line}"
        f"CV Yetkinlikleri: {', '.join(skills[:15])}\n"
        f"RAG Parçaları: {' | '.join(rag_context[:3])[:800]}\n"
        f"Söz Kesme Sayısı: {state.get('interruption_count', 0)}\n"
        f"Transkript:\n{json.dumps(transcript[-16:], ensure_ascii=False)}"
    )

    raw_text: Optional[str] = None
    try:
        if (provider == "openai" and settings.has_openai_key) or (
            settings.has_openai_key and not settings.has_gemini_key
        ):
            url = f"{settings.OPENAI_BASE_URL.rstrip('/')}/chat/completions"
            headers = {
                "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
                "Content-Type": "application/json",
            }
            payload = {
                "model": settings.OPENAI_MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.2,
                "response_format": {"type": "json_object"},
            }
            async with httpx.AsyncClient(timeout=25.0) as client:
                resp = await client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                raw_text = resp.json()["choices"][0]["message"]["content"]
        elif settings.has_gemini_key:
            url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{settings.GEMINI_MODEL}:generateContent"
            )
            headers = {
                "x-goog-api-key": settings.GEMINI_API_KEY,
                "Content-Type": "application/json",
            }
            payload = {
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {
                    "temperature": 0.2,
                    "responseMimeType": "application/json",
                    "thinkingConfig": {"thinkingBudget": 0},
                },
            }
            async with httpx.AsyncClient(timeout=25.0) as client:
                resp = await client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                raw_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
    except Exception as exc:
        logger.warning("LLM değerlendirme raporu başarısız, deterministik rubriğe geçiliyor: %s", exc)
        return None

    if not raw_text:
        return None

    try:
        cleaned = re.sub(r"^```json\s*|\s*```$", "", raw_text.strip())
        parsed = json.loads(cleaned)
        if not isinstance(parsed, dict) or "dimensions" not in parsed:
            return None
        overall = int(parsed.get("overall_score", 70))
        parsed["overall_score"] = max(0, min(100, overall))
        parsed["hiring_recommendation"] = (
            parsed.get("hiring_recommendation") or _recommendation_for_score(parsed["overall_score"])
        )
        adaptive_raw = profile.get("adaptive_metrics") or {}
        adaptive_summary = (
            {
                "final_difficulty_level": adaptive_raw.get("difficulty_level"),
                "final_difficulty_label": adaptive_raw.get("difficulty_label"),
                "difficulty_mode": adaptive_raw.get("difficulty_mode", "auto"),
                "avg_depth_score": adaptive_raw.get("avg_depth_score", 0),
                "coverage_percent": adaptive_raw.get("coverage_percent", 0),
                "covered_topics": adaptive_raw.get("covered_topics", []),
                "difficulty_history": adaptive_raw.get("difficulty_history", []),
            }
            if isinstance(adaptive_raw, dict) and adaptive_raw.get("difficulty_level")
            else None
        )
        code_exec_raw = profile.get("latest_code_execution") or (
            (profile.get("latest_code_submission") or {}).get("execution_result")
            if isinstance(profile.get("latest_code_submission"), dict)
            else None
        )
        code_execution_summary = (
            {
                "status": code_exec_raw.get("status"),
                "language": code_exec_raw.get("language"),
                "challenge_id": code_exec_raw.get("challenge_id"),
                "challenge_title": code_exec_raw.get("challenge_title"),
                "tests_passed": code_exec_raw.get("tests_passed", 0),
                "tests_total": code_exec_raw.get("tests_total", 0),
                "duration_ms": code_exec_raw.get("duration_ms", 0),
                "summary": code_exec_raw.get("summary", ""),
            }
            if isinstance(code_exec_raw, dict) and code_exec_raw.get("status")
            else None
        )
        parsed.update(
            {
                "session_id": str(state.get("session_id") or ""),
                "candidate_name": state.get("candidate_name") or "Aday",
                "role_title": state.get("role_title") or "Senior Backend Developer",
                "current_stage": state.get("current_stage") or "introduction",
                "turn_count": int(state.get("turn_count") or 0),
                "interruption_count": int(state.get("interruption_count") or 0),
                "interview_preset": preset["id"],
                "interview_preset_name": preset["name"],
                "interviewer_persona": persona["id"],
                "interviewer_persona_name": persona["name"],
                "jd_gap_analysis": jd_gap if isinstance(jd_gap, dict) and jd_gap.get("has_jd") else None,
                "adaptive_summary": adaptive_summary,
                "code_execution_summary": code_execution_summary,
                "evaluated_by": f"llm_{provider}",
                "generated_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        parsed["markdown_report"] = _build_markdown_report(parsed)
        return parsed
    except Exception as exc:
        logger.warning("LLM değerlendirme JSON ayrıştırma uyarısı: %s", exc)
        return None


async def generate_interview_evaluation(state: InterviewState) -> Dict[str, Any]:
    """
    Mülakat oturumu için 5 boyutlu yapılandırılmış değerlendirme raporu (Scorecard) üretir.
    Canlı LLM varsa yapılandırılmış JSON değerlendirmesi yapar; yoksa kanıta dayalı
    deterministik rubrik motorunu kullanır.
    """
    llm_report = await _try_llm_evaluation(state)
    if llm_report is not None:
        return llm_report
    return _heuristic_evaluation(state)
