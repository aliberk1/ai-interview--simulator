"""
Aşama 9 — Adaptif Zorluk Motoru (Adaptive Difficulty Engine) & Canlı Mülakat İlerleme Takibi.

Her aday turunda (<1ms, 0 harici API çağrısı) yanıtın teknik derinliğini, mimari/ölçek
sinyallerini, ölçülebilir metrik kullanımını ve konu kapsamını analiz eder; hysteresis
kurallarıyla zorluk seviyesini (`junior` -> `mid` -> `senior` -> `staff`) otomatik kalibre eder.
"""

from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional, Tuple

from agents.state import InterviewStage

DIFFICULTY_ORDER: List[str] = ["junior", "mid", "senior", "staff"]

DIFFICULTY_LEVELS: Dict[str, Dict[str, Any]] = {
    "junior": {
        "id": "junior",
        "rank": 1,
        "label": "Junior / Temel",
        "badge": "🟢 Junior",
        "prompt_directive": (
            "ZORLUK SEVİYESİ (JUNIOR / TEMEL): Temel mühendislik kavramlarını, veri yapılarını ve "
            "temiz kod/API temellerini yokla; soruları anlaşılır tut ve aday zorlanırsa yönlendirici çerçeve sun."
        ),
    },
    "mid": {
        "id": "mid",
        "rank": 2,
        "label": "Mid-Level",
        "badge": "🔵 Mid-Level",
        "prompt_directive": (
            "ZORLUK SEVİYESİ (MID-LEVEL): Gerçek üretim geliştirme deneyimine, hata yönetimine, "
            "temel performans optimizasyonuna ve test/bakım pratiğine odaklanan sorular sor."
        ),
    },
    "senior": {
        "id": "senior",
        "rank": 3,
        "label": "Senior",
        "badge": "🟣 Senior",
        "prompt_directive": (
            "ZORLUK SEVİYESİ (SENIOR): Mimari ödünleşimleri (trade-off), eşzamanlılık (concurrency), "
            "veritabanı/önbellek darboğazlarını, hata toleransını ve ölçülebilir üretim metriklerini derinlemesine sorgula."
        ),
    },
    "staff": {
        "id": "staff",
        "rank": 4,
        "label": "Staff / Principal",
        "badge": "🔥 Staff / Principal",
        "prompt_directive": (
            "ZORLUK SEVİYESİ (STAFF / PRINCIPAL): Çok bölgeli yüksek ölçek (10x trafik), CAP/tutarlılık "
            "sınırları, SLO/SLA hata bütçeleri, maliyet-gecikme optimizasyonu ve organizasyonel mimari kararları sorgula."
        ),
    },
}

STAGE_SEQUENCE: List[Tuple[str, str]] = [
    (InterviewStage.INTRODUCTION.value, "Giriş"),
    (InterviewStage.BACKGROUND.value, "Deneyim"),
    (InterviewStage.TECHNICAL_DEEP_DIVE.value, "Teknik"),
    (InterviewStage.BEHAVIORAL.value, "Davranış"),
    (InterviewStage.CANDIDATE_QUESTIONS.value, "Soru-Cevap"),
    (InterviewStage.WRAP_UP.value, "Kapanış"),
]

# Teknik & mimari derinlik sinyalleri
_CORE_TECH_TERMS = {
    "python", "fastapi", "django", "asyncio", "async", "coroutine", "thread",
    "postgresql", "postgres", "pgvector", "sql", "nosql", "index", "indeks",
    "transaction", "acid", "redis", "cache", "önbellek", "kafka", "rabbitmq",
    "docker", "kubernetes", "k8s", "grpc", "graphql", "rest", "websocket", "webrtc",
    "react", "typescript", "javascript", "node", "next.js", "langgraph", "rag",
    "embedding", "llm", "pytorch", "vector", "vektör", "pytest", "ci/cd",
}

_ARCHITECTURAL_DEEP_TERMS = {
    "trade-off", "tradeoff", "ödünleşim", "sharding", "replication", "partition",
    "backpressure", "idempotent", "idempotency", "circuit breaker", "retry",
    "dead letter", "dlq", "rate limit", "rate limiting", "load balancer",
    "p99", "p95", "latency", "gecikme", "throughput", "qps", "rps", "sla", "slo",
    "observability", "gözlemlenebilirlik", "opentelemetry", "prometheus", "grafana",
    "consistency", "eventual", "cap", "concurrency", "eşzamanlılık", "lock",
    "deadlock", "race condition", "bottleneck", "darboğaz", "profiling", "benchmark",
    "big-o", "o(n)", "o(log", "o(1)", "zero-downtime", "canary", "rollback",
    "hallucination", "eval", "precision", "recall", "hnsw", "ivfflat",
}

_UNCERTAINTY_PATTERNS = (
    "bilmiyorum",
    "emin değilim",
    "hatırlamıyorum",
    "deneyimim yok",
    "hiç kullanmadım",
    "fikrim yok",
    "pas geçebilir",
    "don't know",
    "not sure",
    "no experience",
)

# Konu kapsamı (Topic Coverage) kategorileri
TOPIC_PILLARS: List[Tuple[str, Tuple[str, ...]]] = [
    (
        "API & Backend",
        ("fastapi", "rest", "grpc", "graphql", "api", "endpoint", "async", "asyncio", "websocket", "webrtc", "http", "backend"),
    ),
    (
        "Veri & Depolama",
        ("postgres", "postgresql", "pgvector", "sql", "nosql", "redis", "mongodb", "index", "indeks", "transaction", "sharding", "cache", "önbellek"),
    ),
    (
        "Ölçek & Dağıtık Sistem",
        ("kafka", "rabbitmq", "kuyruk", "queue", "kubernetes", "k8s", "docker", "mikroservis", "microservices", "load balancer", "backpressure", "idempotent", "rate limit", "ölçek", "scale", "distributed"),
    ),
    (
        "AI / RAG & LLM",
        ("llm", "rag", "langgraph", "langchain", "embedding", "vektör", "vector", "prompt", "agent", "ajan", "pytorch", "openai", "gemini", "halüsinasyon", "hallucination"),
    ),
    (
        "Gözlemlenebilirlik & Güvenlik",
        ("prometheus", "grafana", "opentelemetry", "log", "metric", "metrik", "p99", "latency", "gecikme", "oauth", "jwt", "güvenlik", "security", "test", "pytest", "ci/cd", "benchmark"),
    ),
    (
        "Liderlik & STAR",
        ("ekip", "takım", "team", "karar", "çatışma", "mentor", "lider", "lead", "stakeholder", "paydaş", "sonuç", "result", "sorumluluk", "post-mortem"),
    ),
]

_METRIC_REGEX = re.compile(
    r"(?:%\s*\d+(?:[.,]\d+)?|\b\d+(?:[.,]\d+)?\s*(?:ms|sn|s|%|x|kat|k|m|gb|mb|tb|qps|rps|req/s|tps)\b)",
    re.IGNORECASE,
)


def resolve_difficulty_level(level_id: Optional[str]) -> Dict[str, Any]:
    key = (level_id or "mid").strip().lower()
    return DIFFICULTY_LEVELS.get(key, DIFFICULTY_LEVELS["mid"])


def infer_initial_difficulty(
    role_title: Optional[str] = None,
    preset_id: Optional[str] = None,
    persona_id: Optional[str] = None,
) -> str:
    """Pozisyon başlığı, rol şablonu ve kişilik modundan başlangıç zorluğunu çıkarır."""
    role_low = (role_title or "").lower()
    preset_low = (preset_id or "").lower()
    persona_low = (persona_id or "").lower()

    if any(k in role_low for k in ("staff", "principal", "architect", "distinguished")):
        level = "staff"
    elif any(
        k in role_low
        for k in ("junior", "intern", "stajyer", "entry", "jr", "new grad", "yeni mezun")
    ):
        level = "junior"
    elif any(k in role_low for k in ("senior", "sr", "lead", "kıdemli")) or preset_low in (
        "backend_senior",
        "system_design",
    ):
        level = "senior"
    else:
        level = "mid"

    if persona_low == "faang_bar_raiser" and level == "mid":
        level = "senior"
    return level


# Relative minutes, scaled to the duration selected in the lobby.
STAGE_MINUTES = {
    "introduction": 3, "background": 8, "technical_deep_dive": 14,
    "behavioral": 7, "candidate_questions": 3, "wrap_up": 2,
}


def time_budget(profile, now=None):
    minutes = profile.get("duration_minutes")
    start = profile.get("interview_started_at")
    if not isinstance(minutes, int) or not 3 <= minutes <= 120 or not isinstance(start, (int, float)):
        return None
    total = minutes * 60
    elapsed = max(0, int((time.time() if now is None else now) - start))
    cumulative = 0
    stages = list(STAGE_MINUTES)
    for i, stage in enumerate(stages):
        cumulative += STAGE_MINUTES[stage]
        boundary = round(total * cumulative / sum(STAGE_MINUTES.values()))
        if elapsed < boundary or stage == "wrap_up":
            return dict(
                stage=stage, next_stage=stages[min(i + 1, len(stages) - 1)],
                remaining=max(0, total - elapsed), stage_remaining=max(0, boundary - elapsed),
            )


def build_stage_progress(current_stage: str, turn_count: int) -> Dict[str, Any]:
    """6 aşamalı mülakat zaman çizelgesi ve ilerleme yüzdesini döndürür."""
    stage_ids = [s[0] for s in STAGE_SEQUENCE]
    if current_stage == InterviewStage.SCENARIO_SIMULATION.value:
        active_idx = 2  # Teknik / Senaryo derinleşmesi ile hizala
    else:
        active_idx = stage_ids.index(current_stage) if current_stage in stage_ids else 0
    steps = []
    for idx, (sid, label) in enumerate(STAGE_SEQUENCE):
        if idx < active_idx:
            status_val = "completed"
        elif idx == active_idx:
            status_val = "active"
        else:
            status_val = "upcoming"
        steps.append({"id": sid, "label": label, "status": status_val})

    progress_pct = int(round(((active_idx + (1 if turn_count > 0 else 0.25)) / len(STAGE_SEQUENCE)) * 100))
    progress_pct = max(5, min(100, progress_pct))
    return {
        "current_stage": current_stage,
        "current_index": active_idx,
        "total_stages": len(STAGE_SEQUENCE),
        "progress_percent": progress_pct,
        "steps": steps,
    }


def _detect_topics(text: str, has_code: bool = False) -> List[str]:
    low = (text or "").lower()
    found: List[str] = []
    for pillar_name, keywords in TOPIC_PILLARS:
        if any(kw in low for kw in keywords):
            found.append(pillar_name)
    if has_code and "API & Backend" not in found:
        found.append("Kodlama & Algoritma")
    return found


def create_initial_adaptive_metrics(
    role_title: Optional[str] = None,
    preset_id: Optional[str] = None,
    persona_id: Optional[str] = None,
    current_stage: str = InterviewStage.INTRODUCTION.value,
    turn_count: int = 0,
    difficulty_mode: str = "auto",
    explicit_level: Optional[str] = None,
) -> Dict[str, Any]:
    mode = "manual" if (difficulty_mode or "").lower() == "manual" else "auto"
    level_id = (
        resolve_difficulty_level(explicit_level)["id"]
        if (mode == "manual" and explicit_level)
        else infer_initial_difficulty(role_title, preset_id, persona_id)
    )
    meta = resolve_difficulty_level(level_id)
    return {
        "difficulty_mode": mode,
        "difficulty_level": meta["id"],
        "difficulty_rank": meta["rank"],
        "difficulty_label": meta["label"],
        "difficulty_badge": meta["badge"],
        "last_turn_depth_score": 0,
        "avg_depth_score": 0,
        "last_signal_label": "initial",
        "strong_streak": 0,
        "weak_streak": 0,
        "adaptation_reason": f"Başlangıç zorluğu {meta['label']} olarak ayarlandı.",
        "covered_topics": [],
        "uncovered_topics": [p[0] for p in TOPIC_PILLARS],
        "coverage_percent": 0,
        "difficulty_history": [],
        "stage_progress": build_stage_progress(current_stage, turn_count),
    }


def evaluate_candidate_turn_and_adapt(
    user_text: str,
    existing_metrics: Optional[Dict[str, Any]],
    *,
    role_title: Optional[str] = None,
    preset_id: Optional[str] = None,
    persona_id: Optional[str] = None,
    current_stage: str = InterviewStage.INTRODUCTION.value,
    turn_count: int = 1,
    has_code_submission: bool = False,
    cv_skills: Optional[List[str]] = None,
    jd_missing_skills: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Adayın son yanıtını <1ms içinde değerlendirip derinlik skorunu, konu kapsamını
    ve (otomatik moddaysa) adaptif zorluk geçişini hesaplar.
    """
    metrics = dict(
        existing_metrics
        if isinstance(existing_metrics, dict) and existing_metrics.get("difficulty_level")
        else create_initial_adaptive_metrics(
            role_title=role_title,
            preset_id=preset_id,
            persona_id=persona_id,
            current_stage=current_stage,
            turn_count=turn_count,
        )
    )

    cleaned = (user_text or "").strip()
    if not cleaned:
        metrics["stage_progress"] = build_stage_progress(current_stage, turn_count)
        return metrics

    low = cleaned.lower()
    words = cleaned.split()
    word_count = len(words)

    core_hits = sorted({t for t in _CORE_TECH_TERMS if t in low})
    deep_hits = sorted({t for t in _ARCHITECTURAL_DEEP_TERMS if t in low})
    metric_hits = _METRIC_REGEX.findall(cleaned)
    uncertainty_hit = any(p in low for p in _UNCERTAINTY_PATTERNS)

    cv_overlap = 0
    for sk in cv_skills or []:
        if sk and sk.lower() in low:
            cv_overlap += 1

    jd_gap_addressed = [
        sk for sk in (jd_missing_skills or []) if sk and sk.lower() in low
    ]

    # Derinlik skoru (0-100)
    score = 34
    if word_count <= 4:
        score -= 12
    elif word_count <= 10:
        score += 4
    elif word_count <= 45:
        score += 14
    else:
        score += 18

    score += min(24, len(core_hits) * 6)
    score += min(36, len(deep_hits) * 9)
    score += min(12, len(metric_hits) * 6)
    score += min(8, cv_overlap * 4)
    score += min(10, len(jd_gap_addressed) * 5)
    if has_code_submission:
        score += 12
    if uncertainty_hit:
        score -= 22

    depth_score = max(10, min(100, int(round(score))))
    if depth_score >= 72:
        signal_label = "strong"
    elif depth_score >= 48:
        signal_label = "solid"
    else:
        signal_label = "shallow"

    # Konu kapsamı güncelleme
    covered = list(metrics.get("covered_topics") or [])
    for topic in _detect_topics(cleaned, has_code=has_code_submission):
        if topic not in covered:
            covered.append(topic)
    all_pillar_names = [p[0] for p in TOPIC_PILLARS]
    uncovered = [p for p in all_pillar_names if p not in covered]
    covered_standard_count = len([t for t in covered if t in all_pillar_names])
    coverage_pct = int(round((covered_standard_count / max(1, len(all_pillar_names))) * 100))

    # Hysteresis tabanlı zorluk adaptasyonu
    prev_level = resolve_difficulty_level(metrics.get("difficulty_level"))["id"]
    prev_idx = DIFFICULTY_ORDER.index(prev_level)
    mode = metrics.get("difficulty_mode") or "auto"

    strong_streak = int(metrics.get("strong_streak") or 0)
    weak_streak = int(metrics.get("weak_streak") or 0)

    if signal_label == "strong":
        strong_streak += 1
        weak_streak = 0
    elif signal_label == "shallow":
        weak_streak += 1
        strong_streak = 0
    else:
        strong_streak = 0
        weak_streak = 0

    new_idx = prev_idx
    reason = f"Zorluk {DIFFICULTY_LEVELS[prev_level]['label']} seviyesinde sabit tutuldu (derinlik {depth_score}/100)."

    if mode == "manual":
        reason = f"Manuel zorluk kilidi aktif: {DIFFICULTY_LEVELS[prev_level]['label']} (son tur derinlik {depth_score}/100)."
    else:
        if (strong_streak >= 2 or depth_score >= 86) and prev_idx < len(DIFFICULTY_ORDER) - 1:
            new_idx = prev_idx + 1
            strong_streak = 0
            new_label = DIFFICULTY_LEVELS[DIFFICULTY_ORDER[new_idx]]["label"]
            old_label = DIFFICULTY_LEVELS[prev_level]["label"]
            reason = (
                f"Yüksek teknik derinlik ({depth_score}/100) üzerine zorluk "
                f"{old_label} → {new_label} seviyesine yükseltildi."
            )
        elif (weak_streak >= 2 or depth_score <= 28) and prev_idx > 0:
            new_idx = prev_idx - 1
            weak_streak = 0
            new_label = DIFFICULTY_LEVELS[DIFFICULTY_ORDER[new_idx]]["label"]
            old_label = DIFFICULTY_LEVELS[prev_level]["label"]
            reason = (
                f"Kısa/yüzeysel yanıt sinyali ({depth_score}/100) üzerine zorluk "
                f"{old_label} → {new_label} seviyesine dengelendi."
            )

    new_level_id = DIFFICULTY_ORDER[new_idx]
    new_meta = DIFFICULTY_LEVELS[new_level_id]

    history: List[Dict[str, Any]] = list(metrics.get("difficulty_history") or [])
    history.append(
        {
            "turn": int(turn_count),
            "level": new_level_id,
            "depth_score": depth_score,
            "signal_label": signal_label,
            "core_hits": core_hits[:5],
            "deep_hits": deep_hits[:5],
            "reason": reason,
        }
    )
    history = history[-25:]
    avg_depth = int(round(sum(h["depth_score"] for h in history) / max(1, len(history))))

    return {
        "difficulty_mode": mode,
        "difficulty_level": new_meta["id"],
        "difficulty_rank": new_meta["rank"],
        "difficulty_label": new_meta["label"],
        "difficulty_badge": new_meta["badge"],
        "last_turn_depth_score": depth_score,
        "avg_depth_score": avg_depth,
        "last_signal_label": signal_label,
        "strong_streak": strong_streak,
        "weak_streak": weak_streak,
        "adaptation_reason": reason,
        "covered_topics": covered,
        "uncovered_topics": uncovered,
        "coverage_percent": coverage_pct,
        "difficulty_history": history,
        "stage_progress": build_stage_progress(current_stage, turn_count),
    }


def apply_manual_difficulty_config(
    existing_metrics: Optional[Dict[str, Any]],
    *,
    difficulty_mode: Optional[str] = None,
    difficulty_level: Optional[str] = None,
    role_title: Optional[str] = None,
    preset_id: Optional[str] = None,
    persona_id: Optional[str] = None,
    current_stage: str = InterviewStage.INTRODUCTION.value,
    turn_count: int = 0,
) -> Dict[str, Any]:
    """Kullanıcının manuel zorluk kilidi veya otomatik adaptif moda geçişini uygular."""
    metrics = dict(
        existing_metrics
        if isinstance(existing_metrics, dict) and existing_metrics.get("difficulty_level")
        else create_initial_adaptive_metrics(
            role_title=role_title,
            preset_id=preset_id,
            persona_id=persona_id,
            current_stage=current_stage,
            turn_count=turn_count,
        )
    )
    req_mode = (difficulty_mode or "").strip().lower()
    if req_mode in ("auto", "manual"):
        metrics["difficulty_mode"] = req_mode
    elif difficulty_level:
        metrics["difficulty_mode"] = "manual"

    if difficulty_level and difficulty_level.strip().lower() in DIFFICULTY_LEVELS:
        meta = resolve_difficulty_level(difficulty_level)
        metrics["difficulty_level"] = meta["id"]
        metrics["difficulty_rank"] = meta["rank"]
        metrics["difficulty_label"] = meta["label"]
        metrics["difficulty_badge"] = meta["badge"]

    if metrics["difficulty_mode"] == "manual":
        metrics["adaptation_reason"] = (
            f"Zorluk kullanıcı tarafından {metrics['difficulty_label']} seviyesine kilitlendi."
        )
    else:
        metrics["adaptation_reason"] = (
            f"Otomatik adaptif zorluk aktif (mevcut: {metrics['difficulty_label']})."
        )

    metrics["stage_progress"] = build_stage_progress(current_stage, turn_count)
    return metrics
