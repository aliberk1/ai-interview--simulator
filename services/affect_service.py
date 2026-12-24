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
    "face_occluded": "Yüze/saça dokunma veya görüş engeli",
    "multiple_faces": "Kamerada birden fazla yüz tespit edildi",
}

_TURKISH_FILLER_REGEX = re.compile(
    r"\b(?:şey|ıı+|ee+|aa+|yani|hani|işte|falan|filan|açıkçası|aslında|um+|uh+|like)\b",
    re.IGNORECASE,
)

_HEDGING_PATTERNS = (
    "bilmiyorum",
    "bilemiyorum",
    "emin değilim",
    "sanırım",
    "galiba",
    "tam hatırlamıyorum",
    "hatırlamıyorum",
    "belki",
    "olabilir ama",
    "fikrim yok",
    "zor bir soru",
    "kararsızım",
    "aklıma gelmiyor",
    "aklıma bir şey gelmiyor",
    "ne diyeceğim",
    "cevaplayamam",
    "not sure",
    "don't know",
    "maybe",
    "i guess",
)

_STRESS_OR_FREEZE_PATTERNS = (
    "stresli",
    "stres oldum",
    "gerildim",
    "gerginim",
    "heyecanlandım",
    "kilitlendim",
    "cevaplayamam",
    "aklıma gelmiyor",
    "aklıma bir şey gelmiyor",
    "ne diyeceğim",
    "panik",
    "zorlandım",
    "bunu geçelim",
    "pas geç",
    "stressed",
    "nervous",
    "anxious",
    "can't answer",
    "blanking",
)

_EVASION_PATTERNS = (
    "bilmiyorum",
    "bilemiyorum",
    "fikrim yok",
    "hatırlamıyorum",
    "cevaplayamam",
    "aklıma gelmiyor",
    "aklıma bir şey gelmiyor",
    "ne diyeceğim",
    "bunu geçelim",
    "pas geç",
    "don't know",
    "can't answer",
    "no idea",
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
    try:
        face_count = max(0, min(5, int(payload.get("face_count") or (1 if face_detected else 0))))
    except (TypeError, ValueError):
        face_count = 1 if face_detected else 0
    multiple_faces = bool(payload.get("multiple_faces")) or face_count > 1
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
        "face_count": face_count,
        "multiple_faces": multiple_faces,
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
    if multiple_faces:
        store["multiple_faces_samples"] = int(store.get("multiple_faces_samples") or 0) + 1
    store["last_updated_ms"] = ts_ms
    return store


def analyze_text_delivery_signals(
    user_text: str,
    *,
    rms_energy: Optional[float] = None,
    response_latency_sec: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Adayın metin/transkript yanıtından konuşma teslimatı sinyallerini çıkarır:
    dolgu kelimeler, tereddüt/hedging, açık stres/kilitlenme, yanıt gecikmesi,
    aşırı uzatma (rambling), kararlılık ve yapılandırma.
    """
    cleaned = (user_text or "").strip()
    words = cleaned.split()
    word_count = len(words)
    low = cleaned.replace("İ", "i").lower()

    fillers = _TURKISH_FILLER_REGEX.findall(cleaned)
    filler_count = len(fillers)
    filler_ratio = round(filler_count / max(1, word_count), 3) if word_count > 0 else 0.0

    hedging_hits = [p for p in _HEDGING_PATTERNS if p in low]
    stress_hits = [p for p in _STRESS_OR_FREEZE_PATTERNS if p in low]
    evasion_hits = [p for p in _EVASION_PATTERNS if p in low]
    assertive_hits = [p for p in _ASSERTIVE_PATTERNS if p in low]

    hedging_detected = bool(hedging_hits)
    explicit_stress_detected = bool(stress_hits)
    evasion_detected = bool(evasion_hits)
    rambling_detected = word_count >= 115 or (word_count >= 80 and filler_count >= 4)
    very_short = 0 < word_count <= 5

    latency_val: Optional[float] = None
    slow_response = False
    if isinstance(response_latency_sec, (int, float)) and 0 <= response_latency_sec <= 120:
        latency_val = round(float(response_latency_sec), 1)
        slow_response = latency_val >= 4.5

    # Metin tabanlı özgüven ve stres tahmini (kamera yoksa fallback, varsa füzyon girdisi)
    text_confidence = 62
    text_stress = 32
    if assertive_hits:
        text_confidence += min(22, len(assertive_hits) * 7)
        text_stress -= min(10, len(assertive_hits) * 3)
    if hedging_hits:
        text_confidence -= min(28, len(hedging_hits) * 12)
        text_stress += min(26, len(hedging_hits) * 11)
    if explicit_stress_detected:
        text_confidence = min(text_confidence - 16, 42)
        text_stress = max(text_stress + 24, 72)
    elif evasion_detected:
        text_confidence = min(text_confidence - 12, 46)
        text_stress = max(text_stress + 16, 62)
    if slow_response and latency_val is not None:
        latency_boost = 18 if latency_val >= 7.0 else 11
        text_stress += latency_boost
        text_confidence -= 10 if latency_val >= 7.0 else 6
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
    text_stress = _clamp_int(text_stress, 10, 95, 32)

    if explicit_stress_detected or text_stress >= 60:
        inferred_emotion = "stressed_tense"
    elif (hedging_detected or evasion_detected) and text_stress >= 50:
        inferred_emotion = "confused_uncertain"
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
        "explicit_stress_detected": explicit_stress_detected,
        "explicit_stress_hits": stress_hits[:4],
        "evasion_detected": evasion_detected,
        "evasion_hits": evasion_hits[:4],
        "response_latency_sec": latency_val,
        "slow_response": slow_response,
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
    response_latency_sec: Optional[float] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """
    Aday bir turu tamamladığında son yüz telemetrisi penceresi ile metin/ses
    teslimat sinyallerini birleştirip (Multimodal Fusion) tur bazlı anlık görüntü kaydeder.
    """
    store = dict(existing_store) if isinstance(existing_store, dict) else create_empty_affect_store()
    samples: List[Dict[str, Any]] = list(store.get("samples") or [])
    snapshots: List[Dict[str, Any]] = list(store.get("turn_snapshots") or [])

    delivery = analyze_text_delivery_signals(
        user_text,
        rms_energy=rms_energy,
        response_latency_sec=response_latency_sec,
    )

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

        # %62 yüz + %38 konuşma/metin ağırlıklı multimodal füzyon; açık stres/kaçınma bastırılmaz
        fused_conf = _clamp_int(avg_face_conf * 0.62 + delivery["text_confidence"] * 0.38)
        fused_stress = _clamp_int(avg_face_stress * 0.62 + delivery["text_stress"] * 0.38)
        if delivery["explicit_stress_detected"] or delivery["evasion_detected"]:
            fused_stress = max(fused_stress, delivery["text_stress"])
            fused_conf = min(fused_conf, delivery["text_confidence"] + 6)
        peak_stress = max(peak_stress, fused_stress)
        fused_eng = _clamp_int(avg_face_eng)
        fused_eye = _clamp_int(avg_eye)

        # Baskın duygu (yüz örneklerinde en sık görülen; açık stres/yüksek füzyon stresi öncelikli)
        emo_counts: Dict[str, int] = {}
        micro_counts: Dict[str, int] = {}
        for s in recent_face:
            e = s.get("dominant_emotion") or "neutral"
            emo_counts[e] = emo_counts.get(e, 0) + 1
            for m in s.get("micro_expressions") or []:
                micro_counts[m] = micro_counts.get(m, 0) + 1
        dominant = max(emo_counts.items(), key=lambda kv: kv[1])[0]
        if delivery["explicit_stress_detected"] or fused_stress >= 62:
            dominant = "stressed_tense"
        elif delivery["evasion_detected"] and dominant in ("neutral", "confident_calm"):
            dominant = "confused_uncertain"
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
    if delivery["explicit_stress_detected"]:
        notes.append("Aday açıkça stres/zorlanma ifade etti")
    elif delivery["evasion_detected"]:
        notes.append("Bilmiyorum/kaçınma yanıtı gözlendi")
    elif delivery["hedging_detected"]:
        notes.append("Tereddüt/belirsizlik ifadeleri gözlendi")
    if delivery["slow_response"] and delivery["response_latency_sec"] is not None:
        notes.append(f"Yanıta başlama gecikmesi ({delivery['response_latency_sec']} sn)")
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
        "explicit_stress_detected": delivery["explicit_stress_detected"],
        "evasion_detected": delivery["evasion_detected"],
        "response_latency_sec": delivery["response_latency_sec"],
        "rambling_detected": delivery["rambling_detected"],
        "summary_note": "; ".join(notes),
    }

    snapshots.append(snapshot)
    store["turn_snapshots"] = snapshots[-40:]
    return store, snapshot


_EXPLICIT_CHEATING_PATTERNS = (
    "kopya çek",
    "kopya ver",
    "arkadaşım benim yerime",
    "yerime konuş",
    "ikimiz de yanıt",
    "ikimiz yanıt",
    "başkası yanıtlıyor",
    "başkası söylüyor",
    "chatgpt'den bak",
    "chatgpt den bak",
    "chatgpt'ye bak",
    "yapay zekadan bak",
    "ekrandan okuyorum",
    "telefondan bakıyorum",
    "i cheated",
    "cheating",
    "someone else is answering",
    "friend is answering",
)

_INTEGRITY_WARNING_PATTERNS = (
    "iki kişiyiz",
    "two of us",
)

_DISENGAGED_OR_TROLL_PATTERNS = (
    "seyirden çıktı",
    "dalga geç",
    "ne diyeyim",
    "oğlum",
    "kanka",
    "moruk",
    "boşver",
    "salla gitsin",
    "umurumda değil",
    "canım sıkıldı",
    "mülakatı nasıl sonlandırmıyorsun",
    "saçma sapan",
    "yoktu ya",
    "değildim ya",
    "hiçbir şey yapmadım",
)

_REALITY_CHECK_PATTERNS = (
    "chatgpt'ye sordum",
    "chatgpt ye sordum",
    "gpt'ye sordum",
    "internetime bakar",
    "internet bağlantıma bakar",
    "karardan sorumlu değildim",
    "hiç karar almadım",
    "ben frontend",
    "sadece frontend",
    "hayal ediyorum",
    "uydurdum",
    "asked chatgpt",
)


def evaluate_live_situation(
    *,
    user_text: Optional[str] = None,
    affect_store: Optional[Dict[str, Any]] = None,
    latest_sample: Optional[Dict[str, Any]] = None,
    situation_state: Optional[Dict[str, Any]] = None,
    response_latency_sec: Optional[float] = None,
    question_preview: Optional[str] = None,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """
    Canlı görüşmede konuşma içeriği, çoklu yüz/usulsüzlük, lakayıtlık,
    bariz teknik çelişki ve gerçek stres durumlarını sınıflandırır.
    Aynı mesajı spam etmeden durum makinesi (state machine) ile eskalasyon yönetir.
    """
    state = dict(situation_state) if isinstance(situation_state, dict) else {}
    integrity_strikes = int(state.get("integrity_strikes") or 0)
    disengaged_strikes = int(state.get("disengaged_strikes") or 0)
    topic_probes = int(state.get("topic_probes") or 0)
    last_topic_key = str(state.get("last_topic_key") or "")
    multi_face_streak = int(state.get("multi_face_streak") or 0)

    store = affect_store if isinstance(affect_store, dict) else {}
    sample = latest_sample if isinstance(latest_sample, dict) else store.get("latest")
    has_face = isinstance(sample, dict) and bool(sample.get("face_detected"))
    face_stress = int(sample.get("stress_score") or 0) if has_face else 0
    face_conf = int(sample.get("confidence_score") or 60) if has_face else 60
    face_emo = str(sample.get("dominant_emotion") or "neutral") if has_face else "neutral"

    # Kişisel baz stres tahmini (ilk 6–15 geçerli yüz örneğinin ortalaması)
    face_samples = [
        s for s in (store.get("samples") or [])
        if isinstance(s, dict) and s.get("face_detected")
    ]
    baseline_samples = face_samples[:12] if len(face_samples) >= 4 else face_samples
    baseline_stress = (
        sum(int(s.get("stress_score") or 30) for s in baseline_samples) / len(baseline_samples)
        if baseline_samples
        else 32.0
    )

    cleaned = (user_text or "").strip()
    low = cleaned.replace("İ", "i").lower()
    topic_key = (question_preview or "").strip().lower()[:60]
    if topic_key and topic_key != last_topic_key:
        topic_probes = 0
        last_topic_key = topic_key

    # 1) Kamerada çoklu yüz takibi (en az 2 ardışık örnekte gerçek uyarı)
    camera_multi_face = isinstance(sample, dict) and bool(sample.get("multiple_faces"))
    if user_text is None:
        if camera_multi_face:
            multi_face_streak += 1
        else:
            multi_face_streak = 0
    state["multi_face_streak"] = multi_face_streak

    # 2) Kopya / İkinci Kişi / Usulsüzlük (en yüksek öncelik)
    explicit_cheating_hit = bool(cleaned) and any(p in low for p in _EXPLICIT_CHEATING_PATTERNS)
    soft_integrity_hit = bool(cleaned) and any(p in low for p in _INTEGRITY_WARNING_PATTERNS)
    camera_integrity_hit = user_text is None and multi_face_streak == 2
    if explicit_cheating_hit or soft_integrity_hit or camera_integrity_hit:
        integrity_strikes += 1
        state.update(
            integrity_strikes=integrity_strikes,
            disengaged_strikes=disengaged_strikes,
            topic_probes=topic_probes,
            last_topic_key=last_topic_key,
        )
        source_detail = (
            "kamerada ikinci yüz algılandı"
            if camera_integrity_hit and not (explicit_cheating_hit or soft_integrity_hit)
            else "aday açıkça kopya çektiğini veya başkasının/dış kaynağın yanıtladığını beyan etti"
            if explicit_cheating_hit
            else "aday odada ikinci bir kişi bulunduğunu belirtti"
        )
        # Açık kopya/dış yardım itirafında ŞANS VERMEDEN ilk seferde anında sonlandır!
        if explicit_cheating_hit or integrity_strikes >= 2:
            return state, {
                "mode": "integrity_terminate",
                "terminate": True,
                "terminate_reason": "integrity_violation",
                "label_tr": "Kural İhlali · Görüşme Sonlandırılıyor",
                "reason_tr": f"Kesin usulsüzlük ({source_detail}) — şans verilmeden görüşme sonlandırıldı.",
                "stress_score": max(face_stress, 65),
                "confidence_score": min(face_conf, 35),
                "emotion": "stressed_tense",
                "emotion_label_tr": "Kural İhlali",
                "cue_text": (
                    f"[CRITICAL INTERVIEW RULE VIOLATION - TERMINATE IMMEDIATELY] {source_detail}. "
                    "ZERO TOLERANCE: Do NOT give a second chance, do NOT praise their honesty, "
                    "do NOT apologize, and do NOT ask another question. "
                    "State in 1 firm, unambiguous sentence that individual evaluation rules were violated "
                    "so you are terminating the interview immediately and recording this incident for HR. "
                    "End strictly with 'Görüşmeyi sonlandırıyorum.' (or 'This concludes our interview.' in English)."
                ),
            }
        return state, {
            "mode": "integrity_warning",
            "terminate": False,
            "label_tr": "Kural İhlali Uyarısı (1/2)",
            "reason_tr": f"Usulsüzlük sinyali ({source_detail}) — sert ve net kırmızı çizgi uyarısı gönderildi.",
            "stress_score": max(face_stress, 60),
            "confidence_score": min(face_conf, 40),
            "emotion": "stressed_tense",
            "emotion_label_tr": "Kural İhlali Uyarısı",
            "cue_text": (
                f"[CRITICAL INTERVIEW RULE VIOLATION - WARNING 1/2] {source_detail}. "
                "Stop the current technical question immediately. Do NOT thank them for honesty, "
                "do NOT say 'Bunu açıkça belirtmeniz önemli', and do NOT soften this. "
                "Speak with firm human authority in 1-2 short, blunt sentences: state clearly that "
                "this is an individual hiring interview, cheating or a second person is strictly forbidden, "
                "and if it continues you will end the interview immediately. Ask plainly if they are continuing alone now."
            ),
        }

    # 3) Lakayıtlık / Ciddiyetsizlik / Sabotaj (yalnızca aday konuşması olduğunda)
    if cleaned:
        words = cleaned.split()
        is_troll_phrase = any(p in low for p in _DISENGAGED_OR_TROLL_PATTERNS)
        is_brushoff = len(words) <= 4 and any(
            k in low for k in ("yok", "bilmiyorum", "hayır", "fark etmez", "geç", "ne diyeyim")
        )
        if is_troll_phrase or is_brushoff:
            disengaged_strikes += 1
        elif len(words) >= 12 and not any(p in low for p in _EVASION_PATTERNS):
            disengaged_strikes = max(0, disengaged_strikes - 1)

        if is_troll_phrase or disengaged_strikes >= 2:
            state.update(
                integrity_strikes=integrity_strikes,
                disengaged_strikes=disengaged_strikes,
                topic_probes=topic_probes,
                last_topic_key=last_topic_key,
            )
            if disengaged_strikes >= 3:
                return state, {
                    "mode": "disengaged_terminate",
                    "terminate": True,
                    "terminate_reason": "insufficient_engagement",
                    "label_tr": "Ciddiyetsizlik · Erken Sonlandırma",
                    "reason_tr": "Üst üste ciddiyetsiz/boş yanıtlar — mülakat gerçekçi biçimde erken sonlandırıldı.",
                    "stress_score": face_stress,
                    "confidence_score": min(face_conf, 35),
                    "emotion": face_emo,
                    "emotion_label_tr": "Yetersiz Katılım",
                    "cue_text": (
                        "[LIVE AUTHORITY CUE - CONCLUDE EARLY] The candidate repeatedly gave dismissive, "
                        "unserious, or empty answers even after pushback. Act like a real senior hiring manager "
                        "who respects their time: state calmly and firmly in 1-2 sentences that there is not enough "
                        "substantive basis to continue evaluating for this role, and conclude now with "
                        "'Görüşmeyi sonlandırıyorum.' (or 'This concludes our interview.' in English)."
                    ),
                }
            return state, {
                "mode": "authority_reset",
                "terminate": False,
                "label_tr": "Ciddiyet & Çerçeve Hatırlatma",
                "reason_tr": "Lakayıt/geçiştirici yanıt algılandı — doğrudan ve otoriter insan tepkisi yönlendirildi.",
                "stress_score": face_stress,
                "confidence_score": min(face_conf, 45),
                "emotion": face_emo,
                "emotion_label_tr": "Ciddiyet Uyarısı",
                "cue_text": (
                    "[LIVE AUTHORITY CUE - FIRM RESET] The candidate is giving dismissive, casual, or empty answers. "
                    "Do NOT react like a soft, polite bot. Do NOT start with 'Peki' or 'O zaman' and smoothly move on. "
                    "Pause and push back like a real, experienced interviewer in 1-2 candid, direct sentences: "
                    "point out plainly that these answers do not match a serious hiring interview for this role, "
                    "and ask directly whether they have real hands-on work to discuss or want to end here."
                ),
            }

        # 4) Bariz teknik saçmalama / rol uyumsuzluğu / dış araca sığınma -> doğrudan yüzleştirme
        if any(p in low for p in _REALITY_CHECK_PATTERNS):
            state.update(
                integrity_strikes=integrity_strikes,
                disengaged_strikes=disengaged_strikes,
                topic_probes=topic_probes,
                last_topic_key=last_topic_key,
            )
            return state, {
                "mode": "reality_check",
                "terminate": False,
                "label_tr": "Doğrudan Yüzleştirme",
                "reason_tr": "Tutarsız/rol dışı iddia algılandı — gerçek mühendis refleksiyle doğrudan itiraz yönlendirildi.",
                "stress_score": max(face_stress, 45),
                "confidence_score": min(face_conf, 48),
                "emotion": face_emo,
                "emotion_label_tr": "Tutarsızlık / Yüzleştirme",
                "cue_text": (
                    "[LIVE PUSHBACK CUE - CHALLENGE THE CLAIM] The candidate's last answer is illogical, off-role, "
                    "or deflects personal ownership (e.g., relying blindly on ChatGPT, confusing a basic concept like 404 "
                    "with internet connectivity, or denying any relevant role work). "
                    "Do NOT politely brush past it! React like a sharp human engineer in 1-2 crisp, skeptical sentences: "
                    "directly call out why that answer does not add up for this role and press them to explain their own concrete reasoning."
                ),
            }

    # 5) Stres / Tereddüt / Zorluk Artırma (Spam önlemeli!)
    if user_text is None:
        # Yüz-only tetiklemede spam engeli: baz çizgisine göre belirgin sıçrama (+14) ve yüksek stres (>=64)
        significant_spike = has_face and face_stress >= 64 and (face_stress - baseline_stress >= 14 or face_stress >= 74)
        if not significant_spike:
            state.update(
                integrity_strikes=integrity_strikes,
                disengaged_strikes=disengaged_strikes,
                topic_probes=topic_probes,
                last_topic_key=last_topic_key,
            )
            return state, None

    cue_decision = build_natural_affect_cue(
        user_text=user_text,
        latest_sample=sample,
        response_latency_sec=response_latency_sec,
        question_preview=question_preview,
    )
    if cue_decision and cue_decision["mode"] == "probe_pressure":
        topic_probes += 1
        if topic_probes >= 3:
            # Aynı konuda 2 kez üstüne gidildi; sonsuz döngüye girmeden net not düşüp yeni konuya geç
            topic_probes = 0
            cue_decision = {
                **cue_decision,
                "mode": "pivot_with_note",
                "label_tr": "Eksik Not Edildi · Konu Değişimi",
                "reason_tr": "Aynı konuda 2 takip turunda da somut yanıt alınamadı — netçe not edilip yeni yetkinliğe geçiliyor.",
                "cue_text": (
                    "[LIVE DIRECTOR CUE - CLOSE PROBE & PIVOT] You already pressed twice on this topic and the candidate "
                    "could not provide concrete evidence. Do NOT loop forever and do NOT flatter them. "
                    "Acknowledge plainly in half a sentence ('Bu alanda deneyiminizin sınırlı olduğunu not ediyorum') "
                    "and move decisively to a different core requirement of the role."
                ),
            }

    state.update(
        integrity_strikes=integrity_strikes,
        disengaged_strikes=disengaged_strikes,
        topic_probes=topic_probes,
        last_topic_key=last_topic_key,
    )
    return state, cue_decision


def evaluate_vision_observation(
    observation: Dict[str, Any],
    *,
    situation_state: Optional[Dict[str, Any]] = None,
    question_preview: Optional[str] = None,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """
    OpenAI Vision'dan gelen gerçek kamera gözlemini (beden dili, saç/kafa tutma,
    telefon, başka ekrandan okuma, ikinci kişi) konuşan GPT-Live için aksiyona dönüştürür.
    """
    state = dict(situation_state) if isinstance(situation_state, dict) else {}
    vision_strikes = int(state.get("vision_integrity_strikes") or 0)
    integrity_strikes = int(state.get("integrity_strikes") or 0)

    if not isinstance(observation, dict) or not observation.get("visible", True):
        return state, None

    people_count = int(observation.get("people_count") or 1)
    phone = bool(observation.get("phone_or_external_screen"))
    reading = bool(observation.get("reading_notes_or_cheating"))
    body_state = str(observation.get("body_language_state") or "calm").strip().lower()
    stress = _clamp_int(observation.get("visual_stress_score"), 0, 100, 30)
    obs_tr = str(observation.get("visual_observation_tr") or "").strip()[:220]

    # 1) Görsel kural ihlali (telefon / kopya / ikinci kişi)
    if phone or reading or people_count >= 2:
        vision_strikes += 1
        integrity_strikes += 1
        state["vision_integrity_strikes"] = vision_strikes
        state["integrity_strikes"] = integrity_strikes
        reasons: List[str] = []
        if phone:
            reasons.append("elinde telefon / harici ekran kullanımı")
        if reading:
            reasons.append("ekran dışı nottan/kopyadan okuma")
        if people_count >= 2:
            reasons.append(f"kamerada {people_count} kişi görünmesi")
        detail = ", ".join(reasons) + (f" ({obs_tr})" if obs_tr else "")
        if vision_strikes >= 2 or integrity_strikes >= 2:
            return state, {
                "mode": "integrity_terminate",
                "terminate": True,
                "terminate_reason": "integrity_violation",
                "label_tr": "Görsel Kural İhlali · Sonlandırılıyor",
                "reason_tr": f"Kamerada tekrarlanan usulsüzlük: {detail}.",
                "stress_score": max(stress, 65),
                "confidence_score": 32,
                "emotion": "stressed_tense",
                "emotion_label_tr": "Görsel Kural İhlali",
                "cue_text": (
                    f"[CRITICAL VISUAL RULE VIOLATION - TERMINATE IMMEDIATELY] Live visual check confirmed "
                    f"repeated rule violation: {detail}. Address what you saw directly in 1 firm sentence, "
                    "state that individual interview rules were breached and the incident is logged for HR, "
                    "and end strictly with 'Görüşmeyi sonlandırıyorum.' (or 'This concludes our interview.' in English)."
                ),
            }
        return state, {
            "mode": "integrity_warning",
            "terminate": False,
            "label_tr": "Görsel Kural İhlali Uyarısı",
            "reason_tr": f"Kamerada tespit: {detail}.",
            "stress_score": max(stress, 60),
            "confidence_score": 40,
            "emotion": "stressed_tense",
            "emotion_label_tr": "Görsel Uyarı",
            "cue_text": (
                f"[CRITICAL VISUAL RULE VIOLATION - ADDRESS NOW] You just visibly noticed in the candidate's video: "
                f"{detail}. Stop and confront this directly and firmly like a real interviewer in 1-2 short sentences "
                "(e.g., ask them to put the phone away / confirm no second person is assisting) and warn clearly that "
                "a repeat will end the interview immediately."
            ),
        }

    # 2) Gerçek beden dili stresi (saç çekme, kafayı ellerinin arasına alma, huzursuz kıpırdanma, belirgin kaygı)
    if stress >= 60 or body_state in ("stressed", "distressed", "fidgeting"):
        topic_snip = (question_preview or "").strip()[:110]
        topic_ctx = f" Current topic: '{topic_snip}'." if topic_snip else ""
        return state, {
            "mode": "probe_pressure",
            "terminate": False,
            "label_tr": "Görsel Beden Dili · Baskı Takibi",
            "reason_tr": obs_tr or f"Görsel beden dilinde gerginlik/huzursuzluk ({stress}/100) algılandı.",
            "stress_score": stress,
            "confidence_score": _clamp_int(100 - stress * 0.75, 22, 85, 45),
            "emotion": "stressed_tense",
            "emotion_label_tr": "Gergin / Stresli (Görsel)",
            "cue_text": (
                f"[Live visual observation] You can see the candidate's live body language: {obs_tr or body_state} "
                f"(visual stress={stress}/100).{topic_ctx} Do NOT mention cameras, video analysis, or scores. "
                "Do NOT back off or comfort them—stay calm, sharp, and firm, and keep pressing on this exact topic "
                "with a concrete practical follow-up to test composure under pressure."
            ),
        }

    return state, None


def build_natural_affect_cue(
    *,
    user_text: Optional[str] = None,
    latest_sample: Optional[Dict[str, Any]] = None,
    response_latency_sec: Optional[float] = None,
    question_preview: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Canlı GPT-Live görüşmesi için anlık yüz/stres/konuşma sinyallerinden
    taktiksel yönlendirme kararı üretir.

    Strateji:
    - Aday streslendiğinde, bilmediğini söylediğinde veya zorlandığında geri adım atma;
      sakin ama kararlı biçimde aynı konunun üstüne giderek stres kontrolünü ölç.
    - Aday çok rahat, özgüvenli ve somut yanıt verdiğinde teknik derinliği/kısıtı artır.
    """
    delivery = (
        analyze_text_delivery_signals(user_text, response_latency_sec=response_latency_sec)
        if user_text and user_text.strip()
        else None
    )
    has_face = isinstance(latest_sample, dict) and bool(latest_sample.get("face_detected"))
    face_stress = int(latest_sample.get("stress_score") or 0) if has_face else 0
    face_conf = int(latest_sample.get("confidence_score") or 60) if has_face else 60
    face_eye = int(latest_sample.get("eye_contact_pct") or 70) if has_face else None
    face_emo = str(latest_sample.get("dominant_emotion") or "neutral") if has_face else "neutral"

    if delivery is not None:
        stress = (
            _clamp_int(face_stress * 0.55 + delivery["text_stress"] * 0.45)
            if has_face
            else delivery["text_stress"]
        )
        if delivery["explicit_stress_detected"] or delivery["evasion_detected"]:
            stress = max(stress, delivery["text_stress"])
        conf = (
            _clamp_int(face_conf * 0.55 + delivery["text_confidence"] * 0.45)
            if has_face
            else delivery["text_confidence"]
        )
        emotion = (
            "stressed_tense"
            if (delivery["explicit_stress_detected"] or stress >= 56)
            else (
                "confused_uncertain"
                if (delivery["evasion_detected"] or (delivery["hedging_detected"] and stress >= 48))
                else (face_emo if has_face else delivery["inferred_emotion"])
            )
        )
    elif has_face:
        stress = face_stress
        conf = face_conf
        emotion = face_emo
    else:
        return None

    reasons: List[str] = []
    if delivery and delivery["explicit_stress_detected"]:
        reasons.append("açık stres/kilitlenme ifadesi")
    if delivery and delivery["evasion_detected"]:
        reasons.append("bilmiyorum/kaçınma yanıtı")
    elif delivery and delivery["hedging_detected"]:
        reasons.append("tereddüt ifadeleri")
    if delivery and delivery["slow_response"] and delivery["response_latency_sec"] is not None:
        reasons.append(f"{delivery['response_latency_sec']} sn yanıt gecikmesi")
    if has_face and face_stress >= 54:
        reasons.append(f"yüz gerginliği ({face_stress}/100)")
    if isinstance(face_eye, int) and face_eye < 45:
        reasons.append(f"düşük göz teması (%{face_eye})")

    topic_snip = (question_preview or "").strip()[:120]
    topic_ctx = f" Topic under discussion: '{topic_snip}'." if topic_snip else ""

    needs_pressure = (
        (delivery is not None and (delivery["explicit_stress_detected"] or delivery["evasion_detected"]))
        or (delivery is not None and stress >= 56)
        or (delivery is not None and delivery["slow_response"] and delivery["hedging_detected"])
        or (delivery is None and has_face and (face_stress >= 58 or face_emo in ("stressed_tense", "confused_uncertain")))
    )
    if needs_pressure:
        signal_summary = ", ".join(reasons) or f"stres {stress}/100"
        cue_text = (
            f"[Live behavioral cue] Candidate shows elevated stress/uncertainty "
            f"(stress={stress}/100, confidence={conf}/100, signals: {signal_summary}).{topic_ctx} "
            "Do NOT back off, comfort excessively, or switch to an unrelated topic. "
            "Stay calm, professional, and firm: press on this same topic with one concrete, narrower "
            "follow-up or practical scenario ('even if you are unsure, walk me through your first step') "
            "to evaluate reasoning and composure under pressure. "
            "Never mention cameras, facial analysis, or stress scores."
        )
        return {
            "mode": "probe_pressure",
            "label_tr": "Baskı Altında Derinleştirme",
            "reason_tr": f"{signal_summary.capitalize()} — geri adım atmadan aynı konuda somut takip yönlendirildi.",
            "stress_score": stress,
            "confidence_score": conf,
            "emotion": emotion,
            "emotion_label_tr": EMOTION_LABELS_TR.get(emotion, "Gergin / Stresli"),
            "cue_text": cue_text,
        }

    if (
        delivery is not None
        and conf >= 76
        and stress <= 34
        and not delivery["hedging_detected"]
        and not delivery["evasion_detected"]
        and delivery["word_count"] >= 12
    ):
        cue_text = (
            f"[Live behavioral cue] Candidate answered smoothly and confidently "
            f"(confidence={conf}/100, stress={stress}/100).{topic_ctx} "
            "Raise the technical bar slightly: ask one sharper follow-up introducing a real constraint, "
            "failure mode, or trade-off. Never mention tracking or scores."
        )
        return {
            "mode": "escalate_depth",
            "label_tr": "Zorluk & Derinlik Artırma",
            "reason_tr": f"Yüksek özgüven ({conf}/100) ve düşük stres ({stress}/100) — daha keskin kısıt/trade-off istendi.",
            "stress_score": stress,
            "confidence_score": conf,
            "emotion": emotion,
            "emotion_label_tr": EMOTION_LABELS_TR.get(emotion, "Özgüvenli & Sakin"),
            "cue_text": cue_text,
        }

    return None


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
    evasion_turns = sum(1 for s in snapshots if s.get("evasion_detected"))
    explicit_stress_turns = sum(1 for s in snapshots if s.get("explicit_stress_detected"))
    latencies = [
        float(s["response_latency_sec"])
        for s in snapshots
        if isinstance(s.get("response_latency_sec"), (int, float))
    ]
    avg_latency: Optional[float] = (
        round(sum(latencies) / len(latencies), 1) if latencies else None
    )
    multiple_faces_samples = int(store.get("multiple_faces_samples") or 0)

    # Duygusal Denge & Stres Kontrolü Bileşik Skoru (0-100)
    # Zirve stres ve kaçınma/açık stres turları skoru gerçekçi biçimde aşağı çeker
    composure_score = int(
        round(
            avg_conf * 0.36
            + (100 - avg_stress) * 0.32
            + (100 - peak_stress) * 0.14
            + avg_eng * 0.10
            + ((avg_eye if isinstance(avg_eye, int) else 70) * 0.08)
        )
    )
    if peak_stress >= 85:
        composure_score -= 10
    elif peak_stress >= 72:
        composure_score -= 5
    if explicit_stress_turns >= 1:
        composure_score -= min(18, explicit_stress_turns * 8)
    if evasion_turns >= 2:
        composure_score -= min(14, evasion_turns * 5)
    if hedging_turns >= 3:
        composure_score -= 6
    if rambling_turns >= 2:
        composure_score -= 5
    composure_score = _clamp_int(composure_score, 12, 98, 60)

    # Konu / soru bazlı stres haritası
    topic_stress_breakdown: List[Dict[str, Any]] = []
    for snap in snapshots:
        q_raw = str(snap.get("question_preview") or "").strip()
        topic_title = (q_raw[:88] + "…") if len(q_raw) > 88 else (q_raw or f"Tur #{snap.get('turn', 0)}")
        s_val = int(snap.get("stress_score") or 0)
        p_val = int(snap.get("peak_stress_score") or s_val)
        if snap.get("explicit_stress_detected"):
            reaction = "Açık stres / kilitlenme ifade etti"
        elif snap.get("evasion_detected"):
            reaction = "Sorudan kaçındı / bilmediğini belirtti"
        elif s_val >= 60:
            reaction = "Yüksek baskı altında gerginlik gösterdi"
        elif s_val <= 36 and int(snap.get("confidence_score") or 0) >= 68:
            reaction = "Rahat ve özgüvenli yanıtladı"
        else:
            reaction = "Dengeli seyretti"
        topic_stress_breakdown.append(
            {
                "turn": int(snap.get("turn") or 0),
                "topic": topic_title,
                "stress_score": s_val,
                "peak_stress_score": p_val,
                "confidence_score": int(snap.get("confidence_score") or 60),
                "eye_contact_pct": snap.get("eye_contact_pct"),
                "emotion_label_tr": snap.get("emotion_label_tr") or "Nötr / Dengeli",
                "response_latency_sec": snap.get("response_latency_sec"),
                "reaction": reaction,
            }
        )
    topic_stress_breakdown.sort(key=lambda item: item["peak_stress_score"], reverse=True)

    # Stres toparlanma gözlemi (zirve sonrası sonraki turlarda stres düştü mü?)
    stress_recovery_note = ""
    if len(snapshots) >= 3:
        peak_idx = max(range(len(snapshots)), key=lambda i: int(snapshots[i].get("stress_score") or 0))
        peak_val = int(snapshots[peak_idx].get("stress_score") or 0)
        if peak_val >= 55 and peak_idx < len(snapshots) - 1:
            after_vals = [int(s.get("stress_score") or 0) for s in snapshots[peak_idx + 1 :]]
            after_avg = sum(after_vals) / len(after_vals)
            if peak_val - after_avg >= 12:
                stress_recovery_note = (
                    f"Tur #{snapshots[peak_idx]['turn']} stres zirvesinden ({peak_val}/100) sonra "
                    f"sonraki turlarda ortalama {int(round(after_avg))}/100 seviyesine toparlandı."
                )
            else:
                stress_recovery_note = (
                    f"Tur #{snapshots[peak_idx]['turn']} stres zirvesinden ({peak_val}/100) sonra "
                    f"gerginlik sonraki turlarda da yüksek seyretti (ort. {int(round(after_avg))}/100)."
                )

    # En yüksek stres yaşanan tur korelasyonu
    stress_correlations: List[str] = []
    if snapshots:
        highest_stress_snap = max(snapshots, key=lambda s: int(s.get("stress_score") or 0))
        if int(highest_stress_snap.get("stress_score") or 0) >= 52:
            q_snip = (highest_stress_snap.get("question_preview") or "").strip()[:75]
            move_tag = q_snip or highest_stress_snap.get("tactical_move") or highest_stress_snap.get("stage")
            stress_correlations.append(
                f"Tur #{highest_stress_snap['turn']} (“{move_tag}”) sırasında stres zirvesi "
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
        elif avg_stress >= 55:
            insights.append(f"Yüz analizinde belirgin gerginlik/stres sinyalleri tespit edildi (ort. {avg_stress}/100, zirve {peak_stress}/100).")
    else:
        insights.append("Kamera yüz verisi aktif olmadığı için analiz ses/metin teslimatı üzerinden yürütüldü.")

    if stress_recovery_note:
        insights.append(stress_recovery_note)
    if avg_latency is not None and avg_latency >= 4.0:
        insights.append(f"Sorulara ortalama başlama gecikmesi {avg_latency} sn olarak ölçüldü.")
    if multiple_faces_samples >= 2:
        insights.append(f"Kamerada {multiple_faces_samples} örnekte birden fazla yüz tespit edildi (oturum bütünlüğü riski).")
    if total_fillers >= 6:
        insights.append(f"Yanıtlarda toplam {total_fillers} dolgu kelime ('şey', 'yani', 'ııı' vb.) tespit edildi; duraksama kontrolü geliştirilebilir.")
    if rambling_turns >= 1:
        insights.append(f"{rambling_turns} turda yanıt gereğinden fazla uzayıp odak dağıldı; daha öz ve yapılandırılmış ifade önerilir.")

    return {
        "has_facial_data": has_facial_data,
        "facial_samples_count": len(face_samples),
        "turn_snapshots_count": len(snapshots),
        "multiple_faces_samples": multiple_faces_samples,
        "dominant_emotion": dominant_overall,
        "dominant_emotion_label_tr": EMOTION_LABELS_TR.get(dominant_overall, "Nötr / Dengeli"),
        "composure_score": composure_score,
        "avg_confidence_score": avg_conf,
        "avg_stress_score": avg_stress,
        "peak_stress_score": _clamp_int(peak_stress),
        "avg_engagement_score": avg_eng,
        "avg_eye_contact_pct": avg_eye,
        "avg_smile_score": avg_smile,
        "avg_response_latency_sec": avg_latency,
        "total_filler_words": total_fillers,
        "hedging_turns": hedging_turns,
        "rambling_turns": rambling_turns,
        "emotion_distribution": emotion_distribution,
        "stress_correlations": stress_correlations[:4],
        "stress_recovery_note": stress_recovery_note,
        "topic_stress_breakdown": topic_stress_breakdown[:8],
        "behavioral_insights": insights[:6],
        "turn_timeline": snapshots[-20:],
    }
