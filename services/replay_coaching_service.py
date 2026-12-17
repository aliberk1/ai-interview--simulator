"""
Aşama 12 — Mülakat Tekrar Oynatma (Session Replay) & Yapay Zeka Koçluk Geri Bildirimi Servisi.

Her tur için adayın verdiği yanıtı, o turdaki derinlik skorunu, TTFB/söz kesme telemetrisini,
CV yetkinliklerini ve varsa JD boşluklarını harmanlayarak "Bu soruya daha güçlü nasıl yanıt
verilebilirdi?" sorusuna somut koçluk ve yeniden yazılmış örnek yanıt üretir.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx

from config import settings
from services.adaptive_engine import evaluate_candidate_turn_and_adapt

logger = logging.getLogger(__name__)


def _extract_turn_pairs(record: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Oturumdaki mesaj listesini, tur telemetrisini ve adaptif derinlik geçmişini
    1-tabanlı Replay Turlarına (`turns`) dönüştürür.
    """
    messages: List[Dict[str, Any]] = list(record.get("messages") or [])
    profile: Dict[str, Any] = dict(record.get("candidate_profile") or {})
    telemetry: List[Dict[str, Any]] = list(profile.get("turn_telemetry") or [])
    adaptive: Dict[str, Any] = dict(profile.get("adaptive_metrics") or {})
    depth_history: List[Dict[str, Any]] = list(adaptive.get("difficulty_history") or [])
    cached_coaching: Dict[str, Any] = dict(profile.get("turn_coaching") or {})
    cv_skills: List[str] = list(profile.get("detected_skills") or [])
    jd_gap: Dict[str, Any] = dict(profile.get("jd_gap_analysis") or {})

    telemetry_by_turn = {
        int(t.get("turn_count") or idx + 1): t for idx, t in enumerate(telemetry)
    }
    depth_by_turn = {
        int(d.get("turn") or idx + 1): d for idx, d in enumerate(depth_history)
    }

    turns: List[Dict[str, Any]] = []
    last_interviewer_q = (
        f"Merhaba {record.get('candidate_name', 'Aday')}, "
        f"{record.get('role_title', 'pozisyon')} mülakatına hoş geldiniz. "
        "Kısaca kendinizden ve son teknik deneyimlerinizden bahseder misiniz?"
    )

    i = 0
    turn_idx = 0
    while i < len(messages):
        msg = messages[i]
        role = msg.get("role")
        content = str(msg.get("content") or "").strip()
        if not content:
            i += 1
            continue

        if role == "interviewer":
            last_interviewer_q = content
            i += 1
            continue

        if role == "candidate":
            turn_idx += 1
            followup = ""
            if i + 1 < len(messages) and messages[i + 1].get("role") == "interviewer":
                followup = str(messages[i + 1].get("content") or "").strip()
                i += 2
            else:
                i += 1

            t_meta = telemetry_by_turn.get(turn_idx) or {}
            d_meta = depth_by_turn.get(turn_idx) or {}

            depth_score = d_meta.get("depth_score")
            signal_label = d_meta.get("signal_label")
            diff_level = d_meta.get("level") or t_meta.get("difficulty_level") or adaptive.get("difficulty_level") or "mid"

            # Eğer canlı derinlik geçmişi yoksa hafif yerel analizle hesapla
            if not isinstance(depth_score, (int, float)):
                quick = evaluate_candidate_turn_and_adapt(
                    user_text=content,
                    existing_metrics=None,
                    role_title=record.get("role_title"),
                    preset_id=profile.get("interview_preset"),
                    persona_id=profile.get("interviewer_persona"),
                    current_stage=str(t_meta.get("stage") or record.get("current_stage") or "technical_deep_dive"),
                    turn_count=turn_idx,
                    cv_skills=cv_skills,
                    jd_missing_skills=list(jd_gap.get("missing_must_have_skills") or []),
                )
                depth_score = int(quick.get("last_turn_depth_score") or 50)
                signal_label = quick.get("last_signal_label") or "solid"
            else:
                depth_score = int(depth_score)
                signal_label = signal_label or (
                    "strong" if depth_score >= 72 else ("solid" if depth_score >= 48 else "shallow")
                )

            coaching_obj = cached_coaching.get(str(turn_idx))
            turns.append(
                {
                    "turn_index": turn_idx,
                    "stage": t_meta.get("stage") or record.get("current_stage") or "technical_deep_dive",
                    "difficulty_level": diff_level,
                    "depth_score": depth_score,
                    "signal_label": signal_label,
                    "ttfb_ms": int(t_meta.get("ttfb_ms") or 0),
                    "duration_ms": int(t_meta.get("total_duration_ms") or 0),
                    "was_interrupted": bool(t_meta.get("was_interrupted", False)),
                    "voice_name": t_meta.get("voice_name") or profile.get("voice_name") or "",
                    "interviewer_question": last_interviewer_q,
                    "candidate_answer": content,
                    "candidate_word_count": len(content.split()),
                    "interviewer_followup": followup,
                    "has_cached_coaching": isinstance(coaching_obj, dict),
                    "coaching": coaching_obj if isinstance(coaching_obj, dict) else None,
                }
            )
            if followup:
                last_interviewer_q = followup
        else:
            i += 1

    return turns


def build_session_replay_payload(record: Dict[str, Any]) -> Dict[str, Any]:
    """Oturum için tam Replay zaman çizelgesi ve özet odak istatistiklerini döndürür."""
    turns = _extract_turn_pairs(record)
    depths = [t["depth_score"] for t in turns]
    avg_depth = int(round(sum(depths) / len(depths))) if depths else 0

    weakest_turn = min(turns, key=lambda x: x["depth_score"]) if turns else None
    strongest_turn = max(turns, key=lambda x: x["depth_score"]) if turns else None
    interrupted_count = sum(1 for t in turns if t["was_interrupted"])
    focus_turns = [
        t["turn_index"]
        for t in turns
        if t["depth_score"] < 65 or t["was_interrupted"]
    ]

    profile = dict(record.get("candidate_profile") or {})
    return {
        "session_id": record.get("session_id"),
        "candidate_name": record.get("candidate_name", "Aday"),
        "role_title": record.get("role_title", "Senior Backend Developer"),
        "current_stage": record.get("current_stage", "introduction"),
        "interview_preset": profile.get("interview_preset", "backend_senior"),
        "interviewer_persona": profile.get("interviewer_persona", "standard"),
        "replay_summary": {
            "total_turns": len(turns),
            "avg_depth_score": avg_depth,
            "weakest_turn_index": weakest_turn["turn_index"] if weakest_turn else None,
            "strongest_turn_index": strongest_turn["turn_index"] if strongest_turn else None,
            "interrupted_turns_count": interrupted_count,
            "recommended_focus_turns": focus_turns,
        },
        "turns": turns,
    }


def _heuristic_turn_coaching(
    turn: Dict[str, Any],
    record: Dict[str, Any],
) -> Dict[str, Any]:
    """Harici LLM yoksa veya hata verirse kanıta dayalı, somut Türkçe koçluk üretir."""
    answer = turn["candidate_answer"]
    low = answer.lower()
    words = answer.split()
    depth = int(turn["depth_score"])
    profile = dict(record.get("candidate_profile") or {})
    if profile.get("interview_language") == "en":
        return dict(
            turn_index=turn["turn_index"], stage=turn["stage"], difficulty_level=turn["difficulty_level"],
            depth_score=depth, verdict="Practice feedback",
            what_worked=["You gave a concrete number."] if any(c.isdigit() for c in answer) else [],
            missed_opportunities=["Check that your answer explains your own decision and its impact."],
            stronger_answer_rewrite="I chose [approach] because [constraint]. I verified the result using [evidence].",
            follow_up_drill_question="Which alternative did you consider and why did you rule it out?",
            evaluated_by="heuristic_coach_engine", generated_at=datetime.now(timezone.utc).isoformat(),
        )
    cv_skills = list(profile.get("detected_skills") or [])
    jd_gap = dict(profile.get("jd_gap_analysis") or {})
    missing_jd = list(jd_gap.get("missing_must_have_skills") or [])

    has_metric = bool(
        re.search(
            r"(?:%\s*\d+|\b\d+(?:[.,]\d+)?\s*(?:ms|sn|s|%|x|kat|k|m|qps|rps|gb|mb)\b)",
            answer,
            re.IGNORECASE,
        )
    )
    has_tradeoff = any(
        w in low
        for w in ("trade-off", "tradeoff", "ödünleşim", "dezavantaj", "alternatif", "yerine", "maliyet", "consistency")
    )
    used_skills = [s for s in cv_skills if s.lower() in low]

    if depth >= 75:
        verdict = "Güçlü Yanıt"
    elif depth >= 50:
        verdict = "Geliştirilebilir"
    else:
        verdict = "Kritik Fırsat"

    what_worked: List[str] = []
    if used_skills:
        what_worked.append(
            f"CV'nizdeki somut teknolojilere doğrudan atıf yaptınız ({', '.join(used_skills[:4])})."
        )
    if has_metric:
        what_worked.append("Ölçülebilir sayısal metrik kullanarak etkinizi somutlaştırdınız.")
    if has_tradeoff:
        what_worked.append("Mimari alternatif ve trade-off perspektifini yanıta yansıttınız.")
    if len(words) >= 15 and not what_worked:
        what_worked.append("Soruya doğrudan ve bağlama uygun bir çerçeveyle yanıt verdiniz.")
    if not what_worked:
        what_worked.append("Konuşma akışını koruyarak temel bir başlangıç noktası sundunuz.")

    missed: List[str] = []
    if not has_metric:
        missed.append(
            "Ölçülebilir bir üretim metriği (ör. p99 gecikme düşüşü, QPS kapasitesi veya hata oranı azalması) eklenmemiş."
        )
    if not has_tradeoff:
        missed.append(
            "Seçilen çözümün neden alternatiflere tercih edildiği ve olası darboğaz/trade-off noktaları belirtilmemiş."
        )
    if len(words) < 16:
        missed.append(
            "Yanıt çok kısa kalmış; STAR (Durum-Görev-Aksiyon-Sonuç) veya mimari bileşen akışıyla biraz daha derinleştirilebilir."
        )
    if missing_jd:
        missed.append(
            f"İş ilanında kritik görünen '{missing_jd[0]}' perspektifine köprü kurularak boşluk kapatılabilirdi."
        )
    if turn.get("was_interrupted"):
        missed.append(
            "Söz kesme (barge-in) anında ana mesajı ilk 1 cümlede özetlemek akışı daha da netleştirir."
        )
    if not missed:
        missed.append(
            "Üretim gözlemlenebilirliği (alerting/SLO) ve uç durum (failure mode) senaryosu eklenerek Staff düzeyine taşınabilir."
        )

    primary_tech = used_skills[0] if used_skills else (cv_skills[0] if cv_skills else "asenkron mikroservis")
    secondary_tech = (
        missing_jd[0]
        if missing_jd
        else (used_skills[1] if len(used_skills) > 1 else "Redis / PostgreSQL")
    )
    stronger_rewrite = (
        f"\"{primary_tech} tabanlı üretim servisimizde artan trafikte p99 gecikmenin 420ms'ye çıkması üzerine "
        f"darboğazı profiling ile tespit ettim. Alternatif olarak dikey ölçekleme yerine {secondary_tech} destekli "
        f"asenkron önbellekleme ve idempotent yeniden deneme (retry) katmanı kurdum; bu trade-off ile veri tazeliği "
        f"penceresini 5 saniye tutarak gecikmeyi 45ms'ye indirip %99.95 SLO hedefini koruduk.\""
    )

    drill_q = (
        f"Peki bu {primary_tech} çözümünüzde trafik aniden 10 katına çıktığında veya {secondary_tech} "
        f"katmanı yanıt vermediğinde sistem nasıl degrade olur ve veri kaybını nasıl önlersiniz?"
    )

    return {
        "turn_index": turn["turn_index"],
        "stage": turn["stage"],
        "difficulty_level": turn["difficulty_level"],
        "depth_score": depth,
        "verdict": verdict,
        "what_worked": what_worked[:3],
        "missed_opportunities": missed[:3],
        "stronger_answer_rewrite": stronger_rewrite,
        "follow_up_drill_question": drill_q,
        "evaluated_by": "heuristic_coach_engine",
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


async def _try_llm_turn_coaching(
    turn: Dict[str, Any],
    record: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    provider = (settings.LLM_PROVIDER or "openai").lower().strip()
    if provider == "mock" or not (settings.has_openai_key or settings.has_gemini_key):
        return None

    profile = dict(record.get("candidate_profile") or {})
    skills = list(profile.get("detected_skills") or [])
    jd_gap = dict(profile.get("jd_gap_analysis") or {})
    missing_jd = list(jd_gap.get("missing_must_have_skills") or [])

    prompt = (
        "Sen kıdemli bir teknik mülakat koçusun. Aşağıdaki tek mülakat turunu inceleyip "
        "YALNIZCA geçerli bir JSON nesnesi döndür:\n"
        "{\n"
        '  "verdict": "Güçlü Yanıt"|"Geliştirilebilir"|"Kritik Fırsat",\n'
        '  "what_worked": ["2-3 somut güçlü nokta (Türkçe)"],\n'
        '  "missed_opportunities": ["2-3 somut eksik/fırsat (Türkçe)"],\n'
        '  "stronger_answer_rewrite": "Adayın aynı soruya verebileceği 3-4 cümlelik çok daha güçlü, metrik ve trade-off içeren Türkçe örnek yanıt",\n'
        '  "follow_up_drill_question": "Adayın pratik etmesi gereken 1 takip sorusu (Türkçe)"\n'
        "}\n\n"
        f"Pozisyon: {record.get('role_title')} | Aşama: {turn['stage']} | Zorluk: {turn['difficulty_level']} | Derinlik: {turn['depth_score']}/100\n"
        f"Aday CV Yetkinlikleri: {', '.join(skills[:10])}\n"
        f"JD Kritik Eksikler: {', '.join(missing_jd[:5]) or 'Yok'}\n"
        f"Mülakatçı Sorusu: {turn['interviewer_question']}\n"
        f"Adayın Gerçek Yanıtı: {turn['candidate_answer']}"
    )

    if profile.get("interview_language") == "en":
        prompt += (
            "\nWrite every explanation, verdict and recommendation in English only. "
            "Preserve JSON keys, machine-readable identifiers and verbatim evidence."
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
                "temperature": 0.3,
                "response_format": {"type": "json_object"},
            }
            async with httpx.AsyncClient(timeout=20.0) as client:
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
                    "temperature": 0.3,
                    "responseMimeType": "application/json",
                    "thinkingConfig": {"thinkingBudget": 0},
                },
            }
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                raw_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
    except Exception as exc:
        logger.warning("LLM tur koçluğu başarısız, deterministik koç motoruna geçiliyor: %s", exc)
        return None

    if not raw_text:
        return None

    try:
        cleaned = re.sub(r"^```json\s*|\s*```$", "", raw_text.strip())
        parsed = json.loads(cleaned)
        if not isinstance(parsed, dict) or not parsed.get("stronger_answer_rewrite"):
            return None
        return {
            "turn_index": turn["turn_index"],
            "stage": turn["stage"],
            "difficulty_level": turn["difficulty_level"],
            "depth_score": turn["depth_score"],
            "verdict": parsed.get("verdict") or ("Needs work" if profile.get("interview_language") == "en" else "Geliştirilebilir"),
            "what_worked": list(parsed.get("what_worked") or [])[:3],
            "missed_opportunities": list(parsed.get("missed_opportunities") or [])[:3],
            "stronger_answer_rewrite": str(parsed.get("stronger_answer_rewrite") or "").strip(),
            "follow_up_drill_question": str(parsed.get("follow_up_drill_question") or "").strip(),
            "evaluated_by": f"llm_{provider}",
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
    except Exception as exc:
        logger.warning("LLM koçluk JSON ayrıştırma uyarısı: %s", exc)
        return None


async def generate_turn_coaching(
    record: Dict[str, Any],
    turn_index: int,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """Belirtilen tek tur için koçluk geri bildirimi üretir (önbellekli)."""
    replay = build_session_replay_payload(record)
    turns = replay["turns"]
    target = next((t for t in turns if t["turn_index"] == turn_index), None)
    if target is None:
        raise ValueError(f"Tur #{turn_index} bu oturumda bulunamadı (toplam {len(turns)} tur).")

    if not force_refresh and isinstance(target.get("coaching"), dict):
        return target["coaching"]

    llm_res = await _try_llm_turn_coaching(target, record)
    if llm_res is not None:
        return llm_res
    return _heuristic_turn_coaching(target, record)


async def generate_full_session_coaching(
    record: Dict[str, Any],
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """Oturumdaki tüm turlar için koçluk ve önceliklendirilmiş 3 maddelik aksiyon planı üretir."""
    replay = build_session_replay_payload(record)
    turns = replay["turns"]
    coaching_by_turn: Dict[str, Dict[str, Any]] = {}

    for t in turns:
        idx = t["turn_index"]
        if not force_refresh and isinstance(t.get("coaching"), dict):
            coaching_by_turn[str(idx)] = t["coaching"]
        else:
            llm_res = await _try_llm_turn_coaching(t, record)
            coaching_by_turn[str(idx)] = (
                llm_res if llm_res is not None else _heuristic_turn_coaching(t, record)
            )

    # En düşük derinlikli turlardan 3 maddelik aksiyon planı çıkar
    sorted_turns = sorted(turns, key=lambda x: x["depth_score"])
    action_plan: List[str] = []
    for t in sorted_turns[:3]:
        c = coaching_by_turn.get(str(t["turn_index"])) or {}
        missed_list = c.get("missed_opportunities") or []
        if (record.get("candidate_profile") or {}).get("interview_language") == "en":
            gap = missed_list[0] if missed_list else "Describe one measurable outcome."
            action_plan.append(f"Turn {t['turn_index']} — {gap}")
            continue
        top_gap = missed_list[0] if missed_list else "Metrik ve mimari trade-off ekleyin."
        action_plan.append(
            f"Tur #{t['turn_index']} ({t['stage']}, derinlik {t['depth_score']}/100): {top_gap}"
        )

    return {
        "session_id": record.get("session_id"),
        "total_coached_turns": len(coaching_by_turn),
        "turn_coaching": coaching_by_turn,
        "action_plan": action_plan,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
