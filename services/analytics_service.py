"""
Aşama 11 — Mülakat Analitik Panosu & Gelişmiş JSON / Markdown / Yazdırılabilir HTML-PDF Raporlama Servisi.
"""

from __future__ import annotations

import html
import math
from datetime import datetime, timezone
from typing import Any, Dict, List
from services.quota_service import get_usage_summary


_DIMENSION_LABELS = [
    ("technical_depth", "Teknik Derinlik & Pratik Hakimiyet"),
    ("system_design", "Sistem Tasarımı & Mimari Ödünleşim"),
    ("analytical_problem_solving", "Analitik Düşünme & Problem Parçalama"),
    ("communication_clarity", "İletişim Netliği & Yapılandırma"),
    ("adaptability_curveball", "Beklenmedik Senaryo & Kriz Adaptasyonu"),
    ("emotional_composure", "Duygusal Denge, Yüz İfadesi & Özgüven"),
    ("resume_consistency", "CV–Yanıt Tutarlılığı (RAG)"),
    ("barge_in_composure", "Diyalog Ritmi"),
]


def _percentile(sorted_vals: List[float], p: float) -> int:
    if not sorted_vals:
        return 0
    idx = min(len(sorted_vals) - 1, max(0, int(math.ceil((p / 100.0) * len(sorted_vals))) - 1))
    return int(round(sorted_vals[idx]))


def compute_session_analytics(record: Dict[str, Any]) -> Dict[str, Any]:
    """
    Tek bir mülakat oturumu için TTFB gecikme istatistikleri, barge-in oranı,
    adaptif derinlik eğrisi ve tur bazlı oynatma (replay) zaman çizelgesi üretir.
    """
    profile = dict(record.get("candidate_profile") or {})
    telemetry: List[Dict[str, Any]] = list(profile.get("turn_telemetry") or [])
    adaptive = profile.get("adaptive_metrics") or {}
    jd_gap = profile.get("jd_gap_analysis") or {}
    code_exec = profile.get("latest_code_execution") or (
        (profile.get("latest_code_submission") or {}).get("execution_result")
        if isinstance(profile.get("latest_code_submission"), dict)
        else None
    )
    eval_report = profile.get("evaluation_report") or {}

    ttfb_values = sorted(
        float(t["ttfb_ms"])
        for t in telemetry
        if isinstance(t.get("ttfb_ms"), (int, float)) and t["ttfb_ms"] > 0
    )
    ttfb_stats = {
        "samples_count": len(ttfb_values),
        "avg_ms": int(round(sum(ttfb_values) / len(ttfb_values))) if ttfb_values else 0,
        "min_ms": int(round(ttfb_values[0])) if ttfb_values else 0,
        "p95_ms": _percentile(ttfb_values, 95.0) if ttfb_values else 0,
        "max_ms": int(round(ttfb_values[-1])) if ttfb_values else 0,
    }

    turn_count = int(record.get("turn_count") or 0)
    interruption_count = int(record.get("interruption_count") or 0)
    barge_in_rate = (
        round((interruption_count / max(1, turn_count)) * 100.0, 1)
        if turn_count > 0
        else 0.0
    )

    depth_history = list(adaptive.get("difficulty_history") or [])
    depth_progression = [
        {
            "turn": int(item.get("turn") or idx + 1),
            "level": item.get("level") or "mid",
            "depth_score": int(item.get("depth_score") or 0),
            "signal_label": item.get("signal_label") or "solid",
        }
        for idx, item in enumerate(depth_history)
    ]

    # Tur bazlı replay zaman çizelgesi (mesajlar + telemetri birleşimi)
    messages = list(record.get("messages") or [])
    telemetry_by_turn = {
        int(t.get("turn_count") or idx + 1): t for idx, t in enumerate(telemetry)
    }
    depth_by_turn = {d["turn"]: d for d in depth_progression}

    replay_timeline: List[Dict[str, Any]] = []
    interviewer_turn_idx = 0
    for msg in messages:
        role = msg.get("role") or "candidate"
        content = str(msg.get("content") or "").strip()
        if not content:
            continue
        entry: Dict[str, Any] = {
            "role": role,
            "content": content,
            "word_count": len(content.split()),
        }
        if role == "interviewer":
            interviewer_turn_idx += 1
            t_meta = telemetry_by_turn.get(interviewer_turn_idx) or {}
            d_meta = depth_by_turn.get(interviewer_turn_idx) or {}
            entry["turn"] = interviewer_turn_idx
            entry["stage"] = t_meta.get("stage") or record.get("current_stage")
            entry["ttfb_ms"] = t_meta.get("ttfb_ms")
            entry["duration_ms"] = t_meta.get("total_duration_ms")
            entry["was_interrupted"] = bool(t_meta.get("was_interrupted", False))
            entry["difficulty_level"] = d_meta.get("level") or t_meta.get("difficulty_level")
            entry["depth_score"] = d_meta.get("depth_score")
        replay_timeline.append(entry)

    return {
        "session_id": record.get("session_id"),
        "candidate_name": record.get("candidate_name", "Aday"),
        "role_title": record.get("role_title", "Senior Backend Developer"),
        "current_stage": record.get("current_stage", "introduction"),
        "interview_preset": profile.get("interview_preset", "backend_senior"),
        "interviewer_persona": profile.get("interviewer_persona", "standard"),
        "turn_count": turn_count,
        "ttfb_stats": ttfb_stats,
        "barge_in_stats": {
            "interruption_count": interruption_count,
            "interruption_rate_pct": barge_in_rate,
        },
        "adaptive_summary": {
            "difficulty_level": adaptive.get("difficulty_level", "mid"),
            "difficulty_label": adaptive.get("difficulty_label", "Mid-Level"),
            "avg_depth_score": int(adaptive.get("avg_depth_score") or 0),
            "coverage_percent": int(adaptive.get("coverage_percent") or 0),
            "covered_topics": list(adaptive.get("covered_topics") or []),
        },
        "depth_progression": depth_progression,
        "jd_match_score": (
            int(jd_gap.get("match_score") or 0)
            if isinstance(jd_gap, dict) and jd_gap.get("has_jd")
            else None
        ),
        "code_execution_summary": (
            {
                "status": code_exec.get("status"),
                "tests_passed": int(code_exec.get("tests_passed") or 0),
                "tests_total": int(code_exec.get("tests_total") or 0),
                "duration_ms": int(code_exec.get("duration_ms") or 0),
                "challenge_title": code_exec.get("challenge_title"),
            }
            if isinstance(code_exec, dict) and code_exec.get("status")
            else None
        ),
        "overall_score": (
            eval_report.get("overall_score") if isinstance(eval_report, dict) else record.get("overall_score")
        ),
        "hiring_recommendation": (
            eval_report.get("hiring_recommendation")
            if isinstance(eval_report, dict)
            else record.get("hiring_recommendation")
        ),
        "usage_summary": get_usage_summary(profile, turn_count=turn_count),
        "csat_feedback": profile.get("csat_feedback"),
        "technical_issues_count": len(profile.get("technical_issues") or []),
        "turn_telemetry": telemetry[-25:],
        "replay_timeline": replay_timeline[-40:],
    }


def compute_overview_analytics(
    sessions: List[Dict[str, Any]],
    detailed_records: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Tüm geçmiş ve aktif oturumlar genelinde KPI özetleri, 5 boyutlu ortalama yetkinlikler,
    işe alım dağılımı ve çoklu oturum kıyaslama trendini hesaplar.
    """
    total_sessions = len(sessions)
    scores: List[int] = []
    ttfb_all: List[int] = []
    depths_all: List[int] = []
    jd_matches: List[int] = []
    total_turns = 0
    total_interruptions = 0
    total_tts_chars = 0
    total_liveavatar_minutes = 0.0
    total_estimated_cost_usd = 0.0
    csat_ratings: List[int] = []

    rec_dist: Dict[str, int] = {
        "Strong Hire": 0,
        "Hire": 0,
        "Lean Hire": 0,
        "No Hire": 0,
    }
    dim_buckets: Dict[str, List[int]] = {k: [] for k, _ in _DIMENSION_LABELS}
    preset_buckets: Dict[str, Dict[str, Any]] = {}
    score_trend: List[Dict[str, Any]] = []

    for s in sessions:
        sid = s["session_id"]
        rec = detailed_records.get(sid) or {}
        prof = dict(rec.get("candidate_profile") or {})
        eval_rep = prof.get("evaluation_report") or {}
        adaptive = prof.get("adaptive_metrics") or {}
        telemetry = list(prof.get("turn_telemetry") or [])
        jd_gap = prof.get("jd_gap_analysis") or {}

        turns = int(s.get("turn_count") or 0)
        interrupts = int(s.get("interruption_count") or 0)
        total_turns += turns
        total_interruptions += interrupts
        usage = get_usage_summary(prof, turn_count=turns)
        total_tts_chars += int(usage["tts_chars_used"])
        total_liveavatar_minutes += float(usage["liveavatar_minutes"])
        total_estimated_cost_usd += float(usage["estimated_cost_usd"])
        csat_obj = prof.get("csat_feedback")
        if isinstance(csat_obj, dict) and isinstance(csat_obj.get("rating"), (int, float)):
            csat_ratings.append(int(csat_obj["rating"]))

        overall = s.get("overall_score")
        if isinstance(overall, (int, float)):
            scores.append(int(overall))

        hiring_rec = s.get("hiring_recommendation")
        if isinstance(hiring_rec, str) and hiring_rec in rec_dist:
            rec_dist[hiring_rec] += 1

        if isinstance(eval_rep, dict):
            dims = eval_rep.get("dimensions") or {}
            for dim_key, _ in _DIMENSION_LABELS:
                d_obj = dims.get(dim_key)
                if isinstance(d_obj, dict) and isinstance(d_obj.get("score"), (int, float)):
                    dim_buckets[dim_key].append(int(d_obj["score"]))

        sess_ttfb_vals = [
            int(t["ttfb_ms"])
            for t in telemetry
            if isinstance(t.get("ttfb_ms"), (int, float)) and t["ttfb_ms"] > 0
        ]
        sess_avg_ttfb = (
            int(round(sum(sess_ttfb_vals) / len(sess_ttfb_vals)))
            if sess_ttfb_vals
            else (int(s["avg_ttfb_ms"]) if isinstance(s.get("avg_ttfb_ms"), (int, float)) and s["avg_ttfb_ms"] > 0 else 0)
        )
        if sess_avg_ttfb > 0:
            ttfb_all.append(sess_avg_ttfb)

        sess_depth = int(
            adaptive.get("avg_depth_score") or s.get("avg_depth_score") or 0
        )
        if sess_depth > 0:
            depths_all.append(sess_depth)

        sess_jd = (
            int(jd_gap.get("match_score"))
            if isinstance(jd_gap, dict) and jd_gap.get("has_jd") and isinstance(jd_gap.get("match_score"), (int, float))
            else (int(s["jd_match_score"]) if isinstance(s.get("jd_match_score"), (int, float)) else None)
        )
        if sess_jd is not None:
            jd_matches.append(sess_jd)

        preset_id = str(prof.get("interview_preset") or s.get("interview_preset") or "backend_senior")
        if preset_id not in preset_buckets:
            preset_buckets[preset_id] = {"preset_id": preset_id, "count": 0, "scores": []}
        preset_buckets[preset_id]["count"] += 1
        if isinstance(overall, (int, float)):
            preset_buckets[preset_id]["scores"].append(int(overall))

        score_trend.append(
            {
                "session_id": sid,
                "candidate_name": s.get("candidate_name", "Aday"),
                "role_title": s.get("role_title", "-"),
                "current_stage": s.get("current_stage", "introduction"),
                "interview_preset": preset_id,
                "final_difficulty_level": adaptive.get("difficulty_level") or s.get("final_difficulty_level") or "mid",
                "overall_score": int(overall) if isinstance(overall, (int, float)) else None,
                "hiring_recommendation": hiring_rec,
                "turn_count": turns,
                "interruption_count": interrupts,
                "avg_ttfb_ms": sess_avg_ttfb,
                "avg_depth_score": sess_depth,
                "jd_match_score": sess_jd,
                "tts_chars_used": int(usage["tts_chars_used"]),
                "liveavatar_minutes": float(usage["liveavatar_minutes"]),
                "estimated_cost_usd": float(usage["estimated_cost_usd"]),
                "updated_at": s.get("updated_at", ""),
            }
        )

    dimension_averages = {
        key: {
            "label": label,
            "avg_score": int(round(sum(dim_buckets[key]) / len(dim_buckets[key])))
            if dim_buckets[key]
            else 0,
            "samples": len(dim_buckets[key]),
        }
        for key, label in _DIMENSION_LABELS
    }

    preset_breakdown = [
        {
            "preset_id": b["preset_id"],
            "sessions_count": b["count"],
            "avg_score": int(round(sum(b["scores"]) / len(b["scores"]))) if b["scores"] else None,
        }
        for b in preset_buckets.values()
    ]
    preset_breakdown.sort(key=lambda x: x["sessions_count"], reverse=True)

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "kpis": {
            "total_sessions": total_sessions,
            "evaluated_sessions": len(scores),
            "avg_overall_score": int(round(sum(scores) / len(scores))) if scores else 0,
            "best_score": max(scores) if scores else 0,
            "total_turns": total_turns,
            "total_interruptions": total_interruptions,
            "avg_ttfb_ms": int(round(sum(ttfb_all) / len(ttfb_all))) if ttfb_all else 0,
            "avg_depth_score": int(round(sum(depths_all) / len(depths_all))) if depths_all else 0,
            "avg_jd_match_score": int(round(sum(jd_matches) / len(jd_matches))) if jd_matches else None,
            "total_tts_chars": total_tts_chars,
            "total_liveavatar_minutes": round(total_liveavatar_minutes, 2),
            "total_estimated_cost_usd": round(total_estimated_cost_usd, 4),
            "avg_cost_per_session_usd": round(total_estimated_cost_usd / total_sessions, 4)
            if total_sessions
            else 0.0,
            "avg_csat_rating": round(sum(csat_ratings) / len(csat_ratings), 2)
            if csat_ratings
            else None,
            "csat_responses_count": len(csat_ratings),
        },
        "recommendation_distribution": rec_dist,
        "dimension_averages": dimension_averages,
        "preset_breakdown": preset_breakdown,
        "score_trend": score_trend,
    }


def build_structured_json_export(
    report: Dict[str, Any],
    session_analytics: Dict[str, Any],
    session_record: Dict[str, Any],
) -> Dict[str, Any]:
    """Rapor, telemetri, adaptif yörünge, JD boşluk analizi ve transkripti içeren yapısal JSON paketi."""
    return {
        "schema_version": "1.1",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "session": {
            "session_id": report.get("session_id") or session_record.get("session_id"),
            "candidate_name": report.get("candidate_name") or session_record.get("candidate_name"),
            "role_title": report.get("role_title") or session_record.get("role_title"),
            "current_stage": report.get("current_stage"),
            "turn_count": report.get("turn_count", 0),
            "interruption_count": report.get("interruption_count", 0),
            "interview_preset": report.get("interview_preset"),
            "interviewer_persona": report.get("interviewer_persona"),
        },
        "scorecard": {
            "overall_score": report.get("overall_score", 0),
            "hiring_recommendation": report.get("hiring_recommendation"),
            "estimated_seniority": report.get("estimated_seniority"),
            "decision_confidence_pct": report.get("decision_confidence_pct"),
            "executive_summary": report.get("executive_summary"),
            "dimensions": report.get("dimensions", {}),
            "strengths": report.get("strengths", []),
            "improvement_areas": report.get("improvement_areas", []),
            "green_flags": report.get("green_flags", []),
            "red_flags": report.get("red_flags", []),
            "next_round_focus": report.get("next_round_focus", []),
            "question_audit": report.get("question_audit", []),
            "evidence_quotes": report.get("evidence_quotes", []),
            "evaluated_by": report.get("evaluated_by"),
            "generated_at": report.get("generated_at"),
        },
        "affect_summary": report.get("affect_summary"),
        "director_summary": report.get("director_summary"),
        "jd_gap_analysis": report.get("jd_gap_analysis"),
        "adaptive_summary": report.get("adaptive_summary"),
        "code_execution_summary": report.get("code_execution_summary"),
        "telemetry_analytics": {
            "ttfb_stats": session_analytics.get("ttfb_stats"),
            "barge_in_stats": session_analytics.get("barge_in_stats"),
            "depth_progression": session_analytics.get("depth_progression", []),
        },
        "transcript": session_record.get("messages", []),
    }


def build_printable_html_report(
    report: Dict[str, Any],
    session_analytics: Dict[str, Any],
) -> str:
    """
    Tarayıcıdan doğrudan temiz PDF olarak kaydedilebilen (`window.print()`) kendi içinde
    tamamlanmış profesyonel HTML değerlendirme raporu üretir.
    """
    esc = html.escape
    cand = esc(str(report.get("candidate_name") or "Aday"))
    role = esc(str(report.get("role_title") or "-"))
    sid = esc(str(report.get("session_id") or "-"))
    overall = f"{int(report['overall_score'])} / 100" if report.get("overall_score") is not None else "Yetersiz kanıt"
    rec = esc(str(report.get("hiring_recommendation") or "-"))
    preset_label = esc(str(report.get("interview_preset_name") or "Standart"))
    persona_label = esc(str(report.get("interviewer_persona_name") or "Standart"))
    summary = esc(str(report.get("executive_summary") or ""))

    dims = report.get("dimensions") or {}
    dim_rows = []
    for key, label in _DIMENSION_LABELS:
        d = dims.get(key) or {}
        if d.get("score") is None:
            dim_rows.append(f"<tr><td>{esc(label)}</td><td colspan='3'>Ölçülmedi</td></tr>")
            continue
        sc = max(0, min(100, int(d.get("score") or 0)))
        rat = esc(str(d.get("rationale") or "-"))
        for source in (d.get("sources") or [])[:2]:
            rat += f"<br/>Tur {esc(str(source['turn']))} · “{esc(source['quote'])}”"
        dim_rows.append(
            f"<tr><td><strong>{esc(label)}</strong></td>"
            f"<td style='width:140px'><div class='bar'><div class='fill' style='width:{sc}%'></div></div></td>"
            f"<td style='text-align:center;font-weight:700'>{sc}/100</td>"
            f"<td>{rat}</td></tr>"
        )

    strengths_li = "".join(f"<li>{esc(str(s))}</li>" for s in (report.get("strengths") or []))
    improve_li = "".join(f"<li>{esc(str(s))}</li>" for s in (report.get("improvement_areas") or []))

    ttfb = session_analytics.get("ttfb_stats") or {}
    jd_gap = report.get("jd_gap_analysis") or {}
    adaptive = report.get("adaptive_summary") or {}
    code_exec = report.get("code_execution_summary") or {}
    affect = report.get("affect_summary") or {}
    green_flags = report.get("green_flags") or []
    red_flags = report.get("red_flags") or []
    q_audit = report.get("question_audit") or []
    next_focus = report.get("next_round_focus") or []
    seniority = esc(str(report.get("estimated_seniority") or "-"))
    confidence = report.get("decision_confidence_pct")
    confidence_line = f"{seniority} • Güven %{int(confidence)}" if confidence is not None else ""

    extra_sections: List[str] = []
    stamp = report.get("decision_stamp") or {}
    stamp_label = esc(str(stamp.get("label") or report.get("hiring_recommendation") or "-"))
    stamp_headline = esc(str(stamp.get("headline") or ""))
    stamp_tone = str(stamp.get("tone") or "slate")
    stamp_colors = {
        "emerald": ("#065f46", "#ecfdf5", "#10b981"),
        "cyan": ("#155e75", "#ecfeff", "#06b6d4"),
        "amber": ("#92400e", "#fffbeb", "#f59e0b"),
        "rose": ("#9f1239", "#fff1f2", "#f43f5e"),
        "red": ("#991b1b", "#fef2f2", "#dc2626"),
        "slate": ("#334155", "#f8fafc", "#64748b"),
    }
    st_fg, st_bg, st_bd = stamp_colors.get(stamp_tone, stamp_colors["slate"])
    stamp_reasons_li = "".join(f"<li>{esc(str(r))}</li>" for r in (stamp.get("reasons") or []))
    stamp_block = (
        f"<section style='border:2px dashed {st_bd};background:{st_bg};border-radius:12px;padding:14px 16px;margin:14px 0'>"
        f"<div style='font-size:11px;font-weight:700;text-transform:uppercase;color:{st_fg};letter-spacing:0.06em'>Nihai İK Karar Damgası</div>"
        f"<div style='display:inline-block;margin-top:6px;padding:6px 14px;border:2px solid {st_bd};border-radius:8px;font-size:18px;font-weight:900;text-transform:uppercase;color:{st_fg};letter-spacing:0.05em'>{stamp_label}</div>"
        + (f"<p style='margin:8px 0 6px;color:#0f172a;font-weight:600'>{stamp_headline}</p>" if stamp_headline else "")
        + (f"<div style='font-size:12px;font-weight:700;color:{st_fg};margin-top:8px'>Bu Karar Neden Verildi?</div><ul style='margin:4px 0 0'>{stamp_reasons_li}</ul>" if stamp_reasons_li else "")
        + "</section>"
    )
    integrity_incidents = report.get("integrity_incidents") or []
    if integrity_incidents:
        inc_li = "".join(f"<li>{esc(str(i))}</li>" for i in integrity_incidents)
        extra_sections.append(
            f"<section style='border-left:4px solid #dc2626;padding-left:12px'>"
            f"<h2 style='color:#991b1b'>Oturum Bütünlüğü & Kural İhlalleri</h2><ul>{inc_li}</ul></section>"
        )
    if isinstance(affect, dict) and affect.get("dominant_emotion"):
        eye_val = (
            f"%{int(affect['avg_eye_contact_pct'])}"
            if affect.get("avg_eye_contact_pct") is not None
            else "—"
        )
        dist_pills = " • ".join(
            f"{esc(str(d.get('label_tr') or d.get('emotion')))}: %{int(d.get('percent') or 0)}"
            for d in (affect.get("emotion_distribution") or [])[:4]
        )
        corr_li = "".join(f"<li>{esc(str(c))}</li>" for c in (affect.get("stress_correlations") or []))
        ins_li = "".join(f"<li>{esc(str(i))}</li>" for i in (affect.get("behavioral_insights") or []))
        topic_map = report.get("topic_stress_map") or affect.get("topic_stress_breakdown") or []
        topic_rows = ""
        if topic_map:
            t_tr = "".join(
                f"<tr><td><strong>{esc(str(tm.get('topic') or '-'))}</strong></td>"
                f"<td style='text-align:center'>{esc(str(tm.get('stress_level') or '-'))} "
                f"({esc(str(tm.get('peak_stress') or tm.get('peak_stress_score') or tm.get('stress_score') or '—'))}/100)</td>"
                f"<td>{esc(str(tm.get('observation') or tm.get('reaction') or '-'))}</td></tr>"
                for tm in topic_map[:6]
                if isinstance(tm, dict)
            )
            topic_rows = (
                f"<h3>Konu Bazlı Stres Haritası</h3>"
                f"<table><thead><tr><th>Konu</th><th>Stres Düzeyi</th><th>Baskı Altında Tepki</th></tr></thead>"
                f"<tbody>{t_tr}</tbody></table>"
            )
        extra_sections.append(
            f"<section><h2>Multimodal Yüz İfadesi & Duygu Analizi</h2>"
            f"<p><strong>Baskın Duygu:</strong> {esc(str(affect.get('dominant_emotion_label_tr') or '-'))} • "
            f"<strong>Stres Kontrolü:</strong> {int(affect.get('composure_score') or 0)}/100 • "
            f"<strong>Özgüven:</strong> {int(affect.get('avg_confidence_score') or 0)}/100 • "
            f"<strong>Stres:</strong> {int(affect.get('avg_stress_score') or 0)}/100 (Zirve {int(affect.get('peak_stress_score') or 0)}) • "
            f"<strong>Göz Teması:</strong> {eye_val}</p>"
            + (f"<p><strong>Duygu Dağılımı:</strong> {dist_pills}</p>" if dist_pills else "")
            + topic_rows
            + (f"<ul>{corr_li}{ins_li}</ul>" if (corr_li or ins_li) else "")
            + "</section>"
        )

    if green_flags or red_flags:
        gf_li = "".join(f"<li>{esc(str(g))}</li>" for g in green_flags) or "<li>—</li>"
        rf_li = "".join(f"<li>{esc(str(r))}</li>" for r in red_flags) or "<li>Kritik risk tespit edilmedi.</li>"
        extra_sections.append(
            f"<div class='two-col'>"
            f"<section><h2>Yeşil Bayraklar</h2><ul>{gf_li}</ul></section>"
            f"<section><h2>Kırmızı Bayraklar / Riskler</h2><ul>{rf_li}</ul></section>"
            f"</div>"
        )

    if q_audit:
        qa_rows = []
        for qa in q_audit:
            if not isinstance(qa, dict):
                continue
            obs = "<br/>".join(esc(str(qa[k])) for k in ("question", "candidate_answer_excerpt", "strength", "gap", "follow_up") if qa.get(k))
            qa_score = f"{int(qa['score'])}/100" if qa.get("score") is not None else "—"
            if qa.get("stress_score") is not None and int(qa["stress_score"]) >= 50:
                emo_lbl = f" · {esc(str(qa['emotion_label_tr']))}" if qa.get("emotion_label_tr") else ""
                obs += f"<br/><small style='color:#9f1239'>Stres: {int(qa['stress_score'])}/100{emo_lbl}</small>"
            qa_rows.append(
                f"<tr><td style='text-align:center'>#{esc(str(qa.get('turn', '-')))}</td>"
                f"<td>{esc(str(qa.get('scenario_type') or '-'))}</td>"
                f"<td style='text-align:center;font-weight:700'>{qa_score}<br/><small>{esc(str(qa.get('verdict') or '-'))}</small></td>"
                f"<td>{obs}</td></tr>"
            )
        extra_sections.append(
            f"<section><h2>Soru-Soru Denetim Matrisi</h2>"
            f"<table><thead><tr><th>Tur</th><th>Konu</th><th>Skor</th><th>Soru, Yanıt & Değerlendirme</th></tr></thead>"
            f"<tbody>{''.join(qa_rows)}</tbody></table></section>"
        )

    if next_focus:
        nf_li = "".join(f"<li>{esc(str(n))}</li>" for n in next_focus)
        extra_sections.append(f"<section><h2>Sonraki Tur Önerileri</h2><ul>{nf_li}</ul></section>")
    if isinstance(jd_gap, dict) and jd_gap.get("has_jd"):
        matched = esc(", ".join(jd_gap.get("matched_skills") or []) or "-")
        missing = esc(", ".join(jd_gap.get("missing_must_have_skills") or []) or "Kritik eksik yok")
        extra_sections.append(
            f"<section><h2>İş İlanı (JD) ↔ CV Boşluk Analizi</h2>"
            f"<p><strong>Uyum Skoru:</strong> %{int(jd_gap.get('match_score') or 0)} ({esc(str(jd_gap.get('match_level') or '-'))})</p>"
            f"<p><strong>Örtüşen Yetkinlikler:</strong> {matched}</p>"
            f"<p><strong>Kritik Eksikler:</strong> {missing}</p></section>"
        )

    if isinstance(adaptive, dict) and adaptive.get("final_difficulty_level"):
        topics = esc(", ".join(adaptive.get("covered_topics") or []) or "-")
        extra_sections.append(
            f"<section><h2>Adaptif Zorluk & Konu Kapsamı</h2>"
            f"<p><strong>Final Seviye:</strong> {esc(str(adaptive.get('final_difficulty_label') or adaptive.get('final_difficulty_level')))} • "
            f"<strong>Ort. Derinlik:</strong> {int(adaptive.get('avg_depth_score') or 0)}/100 • "
            f"<strong>Konu Kapsamı:</strong> %{int(adaptive.get('coverage_percent') or 0)} ({topics})</p></section>"
        )

    if isinstance(code_exec, dict) and code_exec.get("status"):
        extra_sections.append(
            f"<section><h2>Canlı Kodlama Sandbox Sonucu</h2>"
            f"<p><strong>Görev:</strong> {esc(str(code_exec.get('challenge_title') or 'Serbest Kod'))} ({esc(str(code_exec.get('language') or 'python'))}) • "
            f"<strong>Sonuç:</strong> {esc(str(code_exec.get('summary') or code_exec.get('status')))}</p></section>"
        )

    return f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="UTF-8" />
<title>Mülakat Değerlendirme Raporu — {cand}</title>
<style>
  body {{ font-family: 'Segoe UI', Inter, Arial, sans-serif; color: #0f172a; background: #fff; margin: 28px auto; max-width: 860px; line-height: 1.5; font-size: 13px; }}
  header {{ display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 2px solid #1e293b; padding-bottom: 14px; margin-bottom: 18px; }}
  h1 {{ font-size: 20px; margin: 0 0 4px 0; color: #0f172a; }}
  h2 {{ font-size: 14px; text-transform: uppercase; letter-spacing: 0.04em; color: #312e81; border-bottom: 1px solid #cbd5e1; padding-bottom: 4px; margin-top: 20px; }}
  .meta {{ font-size: 12px; color: #475569; }}
  .score-box {{ text-align: right; background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 10px; padding: 10px 16px; }}
  .score-num {{ font-size: 26px; font-weight: 800; color: #1e1b4b; }}
  .rec-pill {{ display: inline-block; margin-top: 4px; padding: 2px 10px; border-radius: 999px; background: #e0e7ff; color: #312e81; font-weight: 700; font-size: 12px; }}
  .kpi-row {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin: 14px 0; }}
  .kpi {{ background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 8px 10px; }}
  .kpi-label {{ font-size: 11px; color: #64748b; }}
  .kpi-val {{ font-size: 15px; font-weight: 700; color: #0f172a; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 8px; }}
  th, td {{ border: 1px solid #e2e8f0; padding: 8px; text-align: left; vertical-align: top; }}
  th {{ background: #f1f5f9; font-size: 12px; }}
  .bar {{ width: 100%; height: 8px; background: #e2e8f0; border-radius: 999px; overflow: hidden; }}
  .fill {{ height: 100%; background: #4f46e5; }}
  .two-col {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }}
  ul {{ margin: 6px 0; padding-left: 18px; }}
  blockquote {{ margin: 6px 0; padding: 6px 12px; border-left: 3px solid #4f46e5; background: #f8fafc; color: #334155; font-style: italic; }}
  .no-print {{ margin-bottom: 14px; text-align: right; }}
  .print-btn {{ background: #4f46e5; color: #fff; border: none; border-radius: 8px; padding: 7px 14px; font-weight: 600; cursor: pointer; }}
  @media print {{ .no-print {{ display: none; }} body {{ margin: 0; max-width: none; }} }}
</style>
</head>
<body>
  <div class="no-print"><button class="print-btn" onclick="window.print()">🖨️ PDF Olarak Kaydet / Yazdır</button></div>
  <header>
    <div>
      <h1>Teknik Mülakat Değerlendirme Raporu</h1>
      <div class="meta"><strong>Aday:</strong> {cand} • <strong>Pozisyon:</strong> {role}</div>
      <div class="meta"><strong>Şablon / Kişilik:</strong> {preset_label} • {persona_label}</div>
      <div class="meta"><strong>Oturum ID:</strong> <code>{sid}</code></div>
    </div>
    <div class="score-box">
      <div class="score-num">{overall}</div>
      <div class="rec-pill">{rec}</div>
      <div class="meta" style="margin-top:4px">{confidence_line}</div>
    </div>
  </header>

  {stamp_block}

  <div class="kpi-row">
    <div class="kpi"><div class="kpi-label">Toplam Tur</div><div class="kpi-val">{int(report.get('turn_count') or 0)}</div></div>
    {f"<div class='kpi'><div class='kpi-label'>Stres Kontrolü</div><div class='kpi-val'>{int(affect.get('composure_score') or 0)}/100</div></div><div class='kpi'><div class='kpi-label'>Ort. / Zirve Stres</div><div class='kpi-val'>{int(affect.get('avg_stress_score') or 0)} / {int(affect.get('peak_stress_score') or 0)}</div></div>" if isinstance(affect, dict) and affect.get('dominant_emotion') else f"<div class='kpi'><div class='kpi-label'>Ort. TTFB Gecikmesi</div><div class='kpi-val'>{int(ttfb.get('avg_ms') or 0)} ms</div></div><div class='kpi'><div class='kpi-label'>P95 TTFB</div><div class='kpi-val'>{int(ttfb.get('p95_ms') or 0)} ms</div></div>"}
  </div>

  <section>
    <h2>Yönetici Özeti</h2>
    <p>{summary}</p>
  </section>

  <section>
    <h2>8 Boyutlu Yetkinlik Rubriği</h2>
    <table>
      <thead><tr><th>Boyut</th><th>Grafik</th><th>Puan</th><th>Değerlendirme</th></tr></thead>
      <tbody>{''.join(dim_rows)}</tbody>
    </table>
  </section>

  <div class="two-col">
    <section><h2>Güçlü Yönler</h2><ul>{strengths_li}</ul></section>
    <section><h2>Gelişim Alanları</h2><ul>{improve_li}</ul></section>
  </div>

  {''.join(extra_sections)}
</body>
</html>
"""
