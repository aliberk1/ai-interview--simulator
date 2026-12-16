"""
Multimodal Duygu, Yüz İfadesi (MediaPipe FaceLandmarker) & Konuşma Teslimatı Analiz Servisi.

Tarayıcıdan gerçek zamanlı akan yüz blendshape / göz teması / baş pozu telemetrisini,
adayın konuşma teslimatı (dolgu kelimeler, tereddüt, uzunluk/dağılma, ses enerjisi) ile
birleştirerek:
1. Mülakat Direktörü ve LLM'e anlık insani bağlam (`get_live_affect_brief`) sağlar.
2. Her turu o anki yüz/stres/özgüven durumuyla eşleştirir (`record_turn_affect_snapshot`).
3. Mülakat sonu değerlendirme raporu için kanıta dayalı duygusal & davranışsal özet
   (`summarize_session_affect`) üretir.
"""

from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional, Tuple


EMOTION_LABELS_TR: Dict[str, str] = {
    "confident_calm": "Özgüvenli & Sakin",
    "focused_thinking": "Odaklı & Düşünceli",
    "positive_engaged": "Pozitif & İlgili",
    "stressed_tense": "Gergin / Stresli",
    "confused_uncertain": "Kararsız / Şaşkın",
    "distracted": "Odak Dağınık",
    "neutral": "Nötr / Dengeli",
}

_MICRO_EXPRESSION_LABELS_TR: Dict[str, str] = {
    "brow_furrow": "Kaş çatma (derin düşünme/gerginlik)",
    "brow_raise": "Kaş kaldırma (şaşkınlık/ilgi)",
    "lip_press": "Dudak sıkma (baskı/tereddüt)",
    "jaw_tension": "Çene gerginliği",
    "natural_smile": "Doğal gülümseme",
    "gaze_aversion": "Göz temasından kaçınma",
    "frequent_blink": "Sık göz kırpma (stres belirtisi)",
    "head_nod": "Onaylayıcı baş hareketi",
    "looking_away": "Ekrandan uzağa bakma",
}

_TURKISH_FILLER_REGEX = re.compile(
    r"\b(?:şey|ıı+|ee+|aa+|yani|hani|işte|falan|filan|açıkçası|aslında|um+|uh+|like)\b",
    re.IGNORECASE,
)

_HEDGING_PATTERNS = (
    "bilmiyorum",
    "emin değilim",
    "sanırım",
    "galiba",
    "tam hatırlamıyorum",
    "belki",
    "olabilir ama",
    "fikrim yok",
    "zor bir soru",
    "kararsızım",
    "not sure",
    "don't know",
    "maybe",
    "i guess",
)

_ASSERTIVE_PATTERNS = (
    "çünkü",
    "varsayım",
    "adım adım",
    "öncelikle",
    "ikinci olarak",
    "ölçtük",
    "karar verdim",
    "tasarladım",
    "yaklaşık",
    "hesaplayalım",
    "trade-off",
    "ödünleşim",
    "sonuç olarak",
    "risk",
    "öncelik",
)


def _clamp_int(val: Any, low: int = 0, high: int = 100, default: int = 50) -> int:
    try:
        num = int(round(float(val)))
        return max(low, min(high, num))
    except (TypeError, ValueError):
        return default


def create_empty_affect_store() -> Dict[str, Any]:
    return {
        "samples": [],
        "latest": None,
        "turn_snapshots": [],
        "stress_spikes": [],
        "facial_samples_total": 0,
        "camera_active_samples": 0,
        "last_updated_ms": 0,
    }


def ingest_facial_telemetry(
    existing_store: Optional[Dict[str, Any]],
    payload: Dict[str, Any],
    *,
    current_turn: int = 0,
    current_stage: str = "introduction",
) -> Dict[str, Any]:
    """
    Tarayıcıdan (MediaPipe FaceLandmarker) gelen tek bir yüz/duygu telemetri paketini
    doğrular, normalize eder ve oturum hafızasına ekler.
    """
    store = dict(existing_store) if isinstance(existing_store, dict) else create_empty_affect_store()
    samples: List[Dict[str, Any]] = list(store.get("samples") or [])
    spikes: List[Dict[str, Any]] = list(store.get("stress_spikes") or [])

    raw_emotion = str(payload.get("dominant_emotion") or "neutral").strip().lower()
    if raw_emotion not in EMOTION_LABELS_TR:
        raw_emotion = "neutral"

    face_detected = bool(payload.get("face_detected", False))
    confidence = _clamp_int(payload.get("confidence_score"), 0, 100, 60)
    stress = _clamp_int(payload.get("stress_score"), 0, 100, 28)
    engagement = _clamp_int(payload.get("engagement_score"), 0, 100, 68)
    eye_contact = _clamp_int(payload.get("eye_contact_pct"), 0, 100, 72)
    smile = _clamp_int(payload.get("smile_score"), 0, 100, 20)
    brow_tension = _clamp_int(payload.get("brow_tension"), 0, 100, 20)
    head_stability = _clamp_int(payload.get("head_stability"), 0, 100, 78)
    try:
        blink_rate = round(max(0.0, min(60.0, float(payload.get("blink_rate_per_min") or 15.0))), 1)
    except (TypeError, ValueError):
        blink_rate = 15.0

    raw_micros = payload.get("micro_expressions") or []
    micro_expressions = [
        str(m).strip().lower()
        for m in raw_micros
        if isinstance(m, str) and m.strip()
    ][:6]

    ts_ms = int(payload.get("timestamp_ms") or int(time.time() * 1000))
    sample: Dict[str, Any] = {
        "timestamp_ms": ts_ms,
        "turn": int(current_turn),
        "stage": str(current_stage or "introduction"),
        "face_detected": face_detected,
        "source": str(payload.get("source") or "mediapipe_face_landmarker"),
        "dominant_emotion": raw_emotion,
        "emotion_label_tr": EMOTION_LABELS_TR[raw_emotion],
        "confidence_score": confidence,
        "stress_score": stress,
        "engagement_score": engagement,
        "eye_contact_pct": eye_contact,
        "smile_score": smile,
        "brow_tension": brow_tension,
        "head_stability": head_stability,
        "blink_rate_per_min": blink_rate,
        "micro_expressions": micro_expressions,
    }

    prev_stress_vals = [
        s["stress_score"]
        for s in samples[-12:]
        if isinstance(s, dict) and s.get("face_detected")
    ]
    baseline_stress = (
        sum(prev_stress_vals) / len(prev_stress_vals) if prev_stress_vals else 35.0
    )

    samples.append(sample)
    samples = samples[-160:]

    if face_detected and (stress >= 66 or (stress - baseline_stress >= 20 and stress >= 55)):
        last_spike_ts = spikes[-1]["timestamp_ms"] if spikes else 0
        if ts_ms - last_spike_ts >= 6000:
            spikes.append(
                {
                    "timestamp_ms": ts_ms,
                    "turn": int(current_turn),
                    "stage": str(current_stage or "introduction"),
                    "stress_score": stress,
                    "eye_contact_pct": eye_contact,
                    "dominant_emotion": raw_emotion,
                    "emotion_label_tr": EMOTION_LABELS_TR[raw_emotion],
                    "micro_expressions": micro_expressions[:3],
                }
            )
            spikes = spikes[-20:]

    store["samples"] = samples
    store["latest"] = sample
    store["stress_spikes"] = spikes
    store["facial_samples_total"] = int(store.get("facial_samples_total") or 0) + 1
    if face_detected:
        store["camera_active_samples"] = int(store.get("camera_active_samples") or 0) + 1
    store["last_updated_ms"] = ts_ms
    return store


def analyze_text_delivery_signals(
    user_text: str,
    *,
    rms_energy: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Adayın metin/transkript yanıtından konuşma teslimatı sinyallerini çıkarır:
    dolgu kelimeler, tereddüt/hedging, aşırı uzatma (rambling), kararlılık ve yapılandırma.
    """
    cleaned = (user_text or "").strip()
    words = cleaned.split()
    word_count = len(words)
    low = cleaned.lower()

    fillers = _TURKISH_FILLER_REGEX.findall(cleaned)
    filler_count = len(fillers)
    filler_ratio = round(filler_count / max(1, word_count), 3) if word_count > 0 else 0.0

    hedging_hits = [p for p in _HEDGING_PATTERNS if p in low]
    assertive_hits = [p for p in _ASSERTIVE_PATTERNS if p in low]

    hedging_detected = bool(hedging_hits)
    rambling_detected = word_count >= 115 or (word_count >= 80 and filler_count >= 4)
    very_short = 0 < word_count <= 5

    # Metin tabanlı özgüven ve stres tahmini (kamera yoksa fallback, varsa füzyon girdisi)
    text_confidence = 62
    text_stress = 32
    if assertive_hits:
        text_confidence += min(22, len(assertive_hits) * 7)
        text_stress -= min(10, len(assertive_hits) * 3)
    if hedging_hits:
        text_confidence -= min(28, len(hedging_hits) * 12)
        text_stress += min(24, len(hedging_hits) * 10)
    if filler_ratio >= 0.08:
        text_confidence -= 10
        text_stress += 12
    if very_short:
        text_confidence -= 8
        text_stress += 6
    if rambling_detected:
        text_confidence -= 6
        text_stress += 8

    if isinstance(rms_energy, (int, float)) and rms_energy > 0:
        if rms_energy < 0.018:
            text_confidence -= 5
        elif rms_energy > 0.045:
            text_confidence += 4

    text_confidence = _clamp_int(text_confidence, 15, 96, 60)
    text_stress = _clamp_int(text_stress, 10, 92, 32)

    if hedging_detected and text_stress >= 52:
        inferred_emotion = "confused_uncertain"
    elif text_stress >= 60:
        inferred_emotion = "stressed_tense"
    elif text_confidence >= 74:
        inferred_emotion = "confident_calm"
    elif assertive_hits:
        inferred_emotion = "focused_thinking"
    else:
        inferred_emotion = "neutral"

    return {
        "word_count": word_count,
        "filler_count": filler_count,
        "filler_ratio": filler_ratio,
        "hedging_detected": hedging_detected,
        "hedging_hits": hedging_hits[:4],
        "assertive_hits": assertive_hits[:5],
        "rambling_detected": rambling_detected,
        "very_short": very_short,
        "text_confidence": text_confidence,
        "text_stress": text_stress,
        "inferred_emotion": inferred_emotion,
    }


def record_turn_affect_snapshot(
    existing_store: Optional[Dict[str, Any]],
    *,
    user_text: str,
    turn_count: int,
    stage: str,
    tactical_move: Optional[str] = None,
    question_preview: Optional[str] = None,
    rms_energy: Optional[float] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """
    Aday bir turu tamamladığında son yüz telemetrisi penceresi ile metin/ses
    teslimat sinyallerini birleştirip (Multimodal Fusion) tur bazlı anlık görüntü kaydeder.
    """
    store = dict(existing_store) if isinstance(existing_store, dict) else create_empty_affect_store()
    samples: List[Dict[str, Any]] = list(store.get("samples") or [])
    snapshots: List[Dict[str, Any]] = list(store.get("turn_snapshots") or [])

    delivery = analyze_text_delivery_signals(user_text, rms_energy=rms_energy)

    # Son 8-10 yüz örneğini (yaklaşık son 12-18 saniye) veya aktif turun örneklerini al
    recent_face = [
        s for s in samples[-10:]
        if isinstance(s, dict) and s.get("face_detected")
    ]
    has_facial = len(recent_face) > 0

    if has_facial:
        avg_face_conf = sum(s["confidence_score"] for s in recent_face) / len(recent_face)
        avg_face_stress = sum(s["stress_score"] for s in recent_face) / len(recent_face)
        avg_face_eng = sum(s["engagement_score"] for s in recent_face) / len(recent_face)
        avg_eye = sum(s["eye_contact_pct"] for s in recent_face) / len(recent_face)
        avg_smile = sum(s["smile_score"] for s in recent_face) / len(recent_face)
        peak_stress = max(s["stress_score"] for s in recent_face)

        # %68 yüz + %32 konuşma/metin ağırlıklı multimodal füzyon
        fused_conf = _clamp_int(avg_face_conf * 0.68 + delivery["text_confidence"] * 0.32)
        fused_stress = _clamp_int(avg_face_stress * 0.68 + delivery["text_stress"] * 0.32)
        fused_eng = _clamp_int(avg_face_eng)
        fused_eye = _clamp_int(avg_eye)

        # Baskın duygu (yüz örneklerinde en sık görülen)
        emo_counts: Dict[str, int] = {}
        micro_counts: Dict[str, int] = {}
        for s in recent_face:
            e = s.get("dominant_emotion") or "neutral"
            emo_counts[e] = emo_counts.get(e, 0) + 1
            for m in s.get("micro_expressions") or []:
                micro_counts[m] = micro_counts.get(m, 0) + 1
        dominant = max(emo_counts.items(), key=lambda kv: kv[1])[0]
        top_micros = [k for k, _ in sorted(micro_counts.items(), key=lambda kv: kv[1], reverse=True)[:3]]
        modality = "multimodal_face_and_speech"
    else:
        fused_conf = delivery["text_confidence"]
        fused_stress = delivery["text_stress"]
        fused_eng = _clamp_int(72 if delivery["word_count"] >= 12 else 52)
        fused_eye = None
        avg_smile = 0.0
        peak_stress = fused_stress
        dominant = delivery["inferred_emotion"]
        top_micros = []
        modality = "speech_and_text_only"

    notes: List[str] = []
    if has_facial:
        notes.append(
            f"Yüz analizi: {EMOTION_LABELS_TR.get(dominant, dominant)} "
            f"(özgüven {fused_conf}/100, stres {fused_stress}/100, göz teması %{fused_eye})"
        )
        if top_micros:
            tr_micros = [_MICRO_EXPRESSION_LABELS_TR.get(m, m) for m in top_micros[:2]]
            notes.append(f"Mikro ifadeler: {', '.join(tr_micros)}")
    else:
        notes.append(
            f"Konuşma/metin analizi: {EMOTION_LABELS_TR.get(dominant, dominant)} "
            f"(özgüven {fused_conf}/100, stres {fused_stress}/100)"
        )
    if delivery["hedging_detected"]:
        notes.append("Tereddüt/belirsizlik ifadeleri gözlendi")
    if delivery["rambling_detected"]:
        notes.append(f"Yanıt uzun/dağınık ({delivery['word_count']} kelime)")
    elif delivery["very_short"]:
        notes.append(f"Çok kısa yanıt ({delivery['word_count']} kelime)")
    if delivery["filler_count"] >= 3:
        notes.append(f"{delivery['filler_count']} dolgu kelime kullanıldı")

    snapshot: Dict[str, Any] = {
        "turn": int(turn_count),
        "stage": str(stage or "introduction"),
        "tactical_move": tactical_move or "",
        "question_preview": (question_preview or "")[:160],
        "modality": modality,
        "has_facial_data": has_facial,
        "facial_samples_count": len(recent_face),
        "dominant_emotion": dominant,
        "emotion_label_tr": EMOTION_LABELS_TR.get(dominant, "Nötr / Dengeli"),
        "confidence_score": fused_conf,
        "stress_score": fused_stress,
        "peak_stress_score": _clamp_int(peak_stress),
        "engagement_score": fused_eng,
        "eye_contact_pct": fused_eye,
        "smile_score": _clamp_int(avg_smile) if has_facial else None,
        "micro_expressions": top_micros,
        "word_count": delivery["word_count"],
        "filler_count": delivery["filler_count"],
        "hedging_detected": delivery["hedging_detected"],
        "rambling_detected": delivery["rambling_detected"],
        "summary_note": "; ".join(notes),
    }

    snapshots.append(snapshot)
    store["turn_snapshots"] = snapshots[-40:]
    return store, snapshot


def get_live_affect_brief(candidate_profile: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Interview Director ve System Prompt için adayın canlı duygusal/yüzsel durumunu
    kısa, aksiyon alınabilir bir özet olarak döndürür.
    """
    profile = candidate_profile or {}
    store = profile.get("affect_telemetry") or {}
    latest = store.get("latest") if isinstance(store, dict) else None
    snapshots = list(store.get("turn_snapshots") or []) if isinstance(store, dict) else []
    latest_snap = snapshots[-1] if snapshots else None

    has_camera_face = bool(
        (isinstance(latest, dict) and latest.get("face_detected"))
        or (isinstance(latest_snap, dict) and latest_snap.get("has_facial_data"))
    )

    if isinstance(latest, dict) and latest.get("face_detected"):
        emotion = latest.get("dominant_emotion", "neutral")
        label = latest.get("emotion_label_tr") or EMOTION_LABELS_TR.get(emotion, "Nötr")
        conf = int(latest.get("confidence_score") or 60)
        stress = int(latest.get("stress_score") or 30)
        eye = int(latest.get("eye_contact_pct") or 70)
        eng = int(latest.get("engagement_score") or 70)
        micros = list(latest.get("micro_expressions") or [])
    elif isinstance(latest_snap, dict):
        emotion = latest_snap.get("dominant_emotion", "neutral")
        label = latest_snap.get("emotion_label_tr") or EMOTION_LABELS_TR.get(emotion, "Nötr")
        conf = int(latest_snap.get("confidence_score") or 60)
        stress = int(latest_snap.get("stress_score") or 30)
        eye = latest_snap.get("eye_contact_pct")
        eng = int(latest_snap.get("engagement_score") or 65)
        micros = list(latest_snap.get("micro_expressions") or [])
    else:
        return {
            "has_signal": False,
            "has_facial_data": False,
            "dominant_emotion": "neutral",
            "emotion_label_tr": "Henüz sinyal yok",
            "confidence_score": 60,
            "stress_score": 30,
            "eye_contact_pct": None,
            "engagement_score": 65,
            "high_stress": False,
            "low_eye_contact": False,
            "rambling": False,
            "prompt_line": "",
        }

    high_stress = stress >= 64 or emotion in ("stressed_tense", "confused_uncertain")
    low_eye = isinstance(eye, int) and eye < 45
    rambling = bool(isinstance(latest_snap, dict) and latest_snap.get("rambling_detected"))

    micro_str = ""
    if micros:
        micro_str = f" | Mikro ifadeler: {', '.join(_MICRO_EXPRESSION_LABELS_TR.get(m, m) for m in micros[:2])}"
    eye_str = f", Göz teması: %{eye}" if isinstance(eye, int) else ""

    source_tag = "Kamera Yüz + Ses" if has_camera_face else "Ses/Metin"
    prompt_line = (
        f"[{source_tag}] Durum: {label} | Özgüven: {conf}/100, Stres: {stress}/100"
        f"{eye_str}, Odak: {eng}/100{micro_str}."
    )

    return {
        "has_signal": True,
        "has_facial_data": has_camera_face,
        "dominant_emotion": emotion,
        "emotion_label_tr": label,
        "confidence_score": conf,
        "stress_score": stress,
        "eye_contact_pct": eye,
        "engagement_score": eng,
        "high_stress": high_stress,
        "low_eye_contact": low_eye,
        "rambling": rambling,
        "micro_expressions": micros,
        "prompt_line": prompt_line,
    }


def summarize_session_affect(candidate_profile: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """
    Tüm mülakat boyunca toplanan yüz ifadesi, göz teması, stres zirveleri ve
    konuşma teslimatı verilerini detaylı rapor için özetler.
    """
    profile = candidate_profile or {}
    store = profile.get("affect_telemetry") or {}
    if not isinstance(store, dict):
        return None

    samples: List[Dict[str, Any]] = [
        s for s in (store.get("samples") or []) if isinstance(s, dict)
    ]
    face_samples = [s for s in samples if s.get("face_detected")]
    snapshots: List[Dict[str, Any]] = [
        s for s in (store.get("turn_snapshots") or []) if isinstance(s, dict)
    ]
    spikes: List[Dict[str, Any]] = list(store.get("stress_spikes") or [])

    if not face_samples and not snapshots:
        return None

    has_facial_data = len(face_samples) > 0
    if has_facial_data:
        avg_conf = _clamp_int(sum(s["confidence_score"] for s in face_samples) / len(face_samples))
        avg_stress = _clamp_int(sum(s["stress_score"] for s in face_samples) / len(face_samples))
        avg_eng = _clamp_int(sum(s["engagement_score"] for s in face_samples) / len(face_samples))
        avg_eye: Optional[int] = _clamp_int(
            sum(s["eye_contact_pct"] for s in face_samples) / len(face_samples)
        )
        avg_smile: Optional[int] = _clamp_int(
            sum(s["smile_score"] for s in face_samples) / len(face_samples)
        )
        peak_stress = max(s["stress_score"] for s in face_samples)
        source_samples = face_samples
    else:
        avg_conf = _clamp_int(sum(s["confidence_score"] for s in snapshots) / len(snapshots))
        avg_stress = _clamp_int(sum(s["stress_score"] for s in snapshots) / len(snapshots))
        avg_eng = _clamp_int(sum(s["engagement_score"] for s in snapshots) / len(snapshots))
        avg_eye = None
        avg_smile = None
        peak_stress = max(s.get("peak_stress_score", s["stress_score"]) for s in snapshots)
        source_samples = snapshots

    # Duygu dağılımı (%)
    counts: Dict[str, int] = {}
    for s in source_samples:
        e = str(s.get("dominant_emotion") or "neutral")
        counts[e] = counts.get(e, 0) + 1
    total_n = max(1, len(source_samples))
    emotion_distribution = [
        {
            "emotion": emo,
            "label_tr": EMOTION_LABELS_TR.get(emo, emo),
            "percent": int(round((cnt / total_n) * 100)),
            "count": cnt,
        }
        for emo, cnt in sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
    ]
    dominant_overall = emotion_distribution[0]["emotion"] if emotion_distribution else "neutral"

    # Konuşma teslimat istatistikleri
    total_fillers = sum(int(s.get("filler_count") or 0) for s in snapshots)
    hedging_turns = sum(1 for s in snapshots if s.get("hedging_detected"))
    rambling_turns = sum(1 for s in snapshots if s.get("rambling_detected"))

    # Duygusal Denge & Özgüven Bileşik Skoru (0-100)
    composure_score = int(
        round(
            avg_conf * 0.42
            + (100 - avg_stress) * 0.30
            + avg_eng * 0.16
            + ((avg_eye if isinstance(avg_eye, int) else 70) * 0.12)
        )
    )
    if hedging_turns >= 3:
        composure_score -= 6
    if rambling_turns >= 2:
        composure_score -= 5
    composure_score = _clamp_int(composure_score, 20, 98, 65)

    # En yüksek stres yaşanan tur korelasyonu
    stress_correlations: List[str] = []
    if snapshots:
        highest_stress_snap = max(snapshots, key=lambda s: int(s.get("stress_score") or 0))
        if int(highest_stress_snap.get("stress_score") or 0) >= 52:
            move_tag = highest_stress_snap.get("tactical_move") or highest_stress_snap.get("stage")
            stress_correlations.append(
                f"Tur #{highest_stress_snap['turn']} ({move_tag}) sırasında stres zirvesi "
                f"({highest_stress_snap['stress_score']}/100, {highest_stress_snap['emotion_label_tr']}) gözlendi."
            )
    for sp in spikes[:3]:
        line = (
            f"Tur #{sp.get('turn', 0)} ({sp.get('stage', '-')}) anında ani gerginlik artışı: "
            f"stres {sp.get('stress_score', 0)}/100, göz teması %{sp.get('eye_contact_pct', 0)}."
        )
        if line not in stress_correlations:
            stress_correlations.append(line)

    # Davranışsal içgörüler
    insights: List[str] = []
    if has_facial_data:
        if isinstance(avg_eye, int) and avg_eye >= 72:
            insights.append(f"Kamera ile güçlü ve istikrarlı göz teması korundu (ortalama %{avg_eye}).")
        elif isinstance(avg_eye, int) and avg_eye < 50:
            insights.append(f"Göz teması mülakat boyunca dalgalı/düşük kaldı (ortalama %{avg_eye}); zorlu sorularda ekrandan uzaklaşma gözlendi.")
        if avg_stress <= 38 and avg_conf >= 68:
            insights.append("Yüz ifadeleri baskı altında soğukkanlı ve özgüvenli bir duruş sergiledi.")
        elif avg_stress >= 60:
            insights.append(f"Yüz analizinde belirgin gerginlik/stres sinyalleri tespit edildi (ort. {avg_stress}/100, zirve {peak_stress}/100).")
    else:
        insights.append("Kamera yüz verisi aktif olmadığı için analiz ses/metin teslimatı üzerinden yürütüldü.")

    if total_fillers >= 6:
        insights.append(f"Yanıtlarda toplam {total_fillers} dolgu kelime ('şey', 'yani', 'ııı' vb.) tespit edildi; duraksama kontrolü geliştirilebilir.")
    if rambling_turns >= 1:
        insights.append(f"{rambling_turns} turda yanıt gereğinden fazla uzayıp odak dağıldı; daha öz ve yapılandırılmış ifade önerilir.")

    return {
        "has_facial_data": has_facial_data,
        "facial_samples_count": len(face_samples),
        "turn_snapshots_count": len(snapshots),
        "dominant_emotion": dominant_overall,
        "dominant_emotion_label_tr": EMOTION_LABELS_TR.get(dominant_overall, "Nötr / Dengeli"),
        "composure_score": composure_score,
        "avg_confidence_score": avg_conf,
        "avg_stress_score": avg_stress,
        "peak_stress_score": _clamp_int(peak_stress),
        "avg_engagement_score": avg_eng,
        "avg_eye_contact_pct": avg_eye,
        "avg_smile_score": avg_smile,
        "total_filler_words": total_fillers,
        "hedging_turns": hedging_turns,
        "rambling_turns": rambling_turns,
        "emotion_distribution": emotion_distribution,
        "stress_correlations": stress_correlations[:4],
        "behavioral_insights": insights[:5],
        "turn_timeline": snapshots[-20:],
    }
