"""
Dinamik İnsan Mülakatı Direktörü (Interview Director / Orchestrator).

Sabit `turn_count // 2` akışı ve "sadece CV'den teknik soru sor" kalıbı yerine:
Her turda konuşmanın gidişatını, adayın az önce söylediğini, canlı yüz/duygu
sinyallerini, cevap derinliğini ve henüz test edilmemiş düşünme boyutlarını
değerlendirerek gerçek bir insan mülakatçı gibi o anın en anlamlı hamlesini seçer.

Önemli Tasarım İlkesi:
- Hiçbir soru veya senaryo kalıba zorlanmaz (her mülakatta aynı klişe sorulmaz).
- Direktör bağlama göre organik olarak: derinleştirme, CV doğrulama, doğaçlama
  analitik/tahmin sorusu, beklenmedik kısıt (curveball), canlı durum/kriz rol
  yapma, davranışsal karar alma, empatik çerçeveleme veya kısa toparlama seçer.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

import httpx
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage

from agents.state import InterviewStage
from config import settings
from services.affect_service import get_live_affect_brief

logger = logging.getLogger(__name__)


TACTICAL_MOVES: Dict[str, Dict[str, Any]] = {
    "warm_opening": {
        "id": "warm_opening",
        "label_tr": "Doğal Açılış",
        "scenario_type": "Açılış & Tanışma",
        "should_reference_cv": False,
        "directive": (
            "HAMLE (DOĞAL AÇILIŞ): İki insanın samimi ama profesyonel bir sohbete başlaması gibi "
            "kısa karşıla. CV'yi madde madde okuma; adayın bugün neler üzerine çalıştığını veya "
            "bu role neden heyecan duyduğunu tek, kısa bir soruyla aç."
        ),
    },
    "probe_deeper": {
        "id": "probe_deeper",
        "label_tr": "Derinleştirme",
        "scenario_type": "Takip & Derinleştirme",
        "should_reference_cv": False,
        "directive": (
            "HAMLE (DERİNLEŞTİRME): Adayın az önce söylediği en ilginç veya en muğlak noktayı yakala. "
            "Yeni konuya atlama! 'Tam olarak senin aldığın karar neydi?', 'Neden diğer yolu seçmedin?' "
            "veya 'Orada neyin ters gideceğini düşündün?' gibi tek keskin takip sorusu sor."
        ),
    },
    "cv_cross_exam": {
        "id": "cv_cross_exam",
        "label_tr": "CV / İlan Çapraz Sorgu",
        "scenario_type": "Deneyim Doğrulama",
        "should_reference_cv": True,
        "directive": (
            "HAMLE (DENEYİM DOĞRULAMA): CV'deki somut bir proje/teknoloji veya ilandaki eksik bir "
            "alanla doğal bir köprü kur. Robotik 'Özgeçmişinizdeki X detayına dayanarak' deme; "
            "doğrudan o deneyimin pratik bir zorluğunu kısa ve net sor."
        ),
    },
    "analytical_estimation": {
        "id": "analytical_estimation",
        "label_tr": "Analitik Tahmin & Parçalama",
        "scenario_type": "Analitik & Belirsizlik Altında Düşünme",
        "should_reference_cv": False,
        "directive": (
            "HAMLE (ANALİTİK TAHMİN / PROBLEM PARÇALAMA): CV'yi ve ezber teknik soruları bir anlığına "
            "bırak. Adayın bilinmeyen bir problemi nasıl parçaladığını, varsayım kurup mantık yürüttüğünü "
            "ölçen özgün, kısa ve gerçek hayattan veya pozisyonla ilgili bir tahmin/analitik problem sor "
            "(örn. büyüklük sırası tahmini, kaynak/kapasite hesabı veya sezgisel bir günlük hayat/ürün "
            "problemi). Kesin sayı değil düşünme şeklini merak ettiğini doğal hissettir."
        ),
    },
    "hypothetical_curveball": {
        "id": "hypothetical_curveball",
        "label_tr": "Beklenmedik Senaryo (Curveball)",
        "scenario_type": "Beklenmedik Kısıt & Lateral Düşünme",
        "should_reference_cv": False,
        "directive": (
            "HAMLE (BEKLENMEDİK KISIT / CURVEBALL): Sohbetteki mevcut çözüme veya pozisyonun doğasına "
            "beklenmedik bir kısıt/değişken ekle ('Ya bütçe/ekip yarıya inse?', 'Ya internet bağlantısı "
            "hiç olmasaydı?', 'Ya bunu yarın sabaha kadar tek başına çıkarman gerekse?'). "
            "Adayın ezber dışı esnekliğini ve önceliklendirmesini tek kısa soruyla sına."
        ),
    },
    "situational_roleplay": {
        "id": "situational_roleplay",
        "label_tr": "Canlı Senaryo / Rol Yapma",
        "scenario_type": "Canlı Kriz & Paydaş Senaryosu",
        "should_reference_cv": False,
        "directive": (
            "HAMLE (CANLI SENARYO / ROL YAPMA): Kısa, gerçekçi bir an kurgula ve doğrudan rolün içinden "
            "veya olay anından konuş (ör. canlı sistemde beklenmedik kriz, ısrarcı bir ürün yöneticisi, "
            "çelişen öncelikler veya agresif teslim tarihi). Adaydan teorik değil, 'şu an ilk 5 dakikada "
            "ne yaparsın / bana ne dersin?' şeklinde canlı tepki iste."
        ),
    },
    "behavioral_judgment": {
        "id": "behavioral_judgment",
        "label_tr": "İnsani Karar & İşbirliği",
        "scenario_type": "Davranışsal & Muhakeme",
        "should_reference_cv": False,
        "directive": (
            "HAMLE (DAVRANIŞSAL MUHAKEME): Teknik jargondan çıkıp insan/ekip boyutuna geç. "
            "Hata yaptığında nasıl toparladığını, haklı olduğuna inandığı bir konuda ekibi nasıl "
            "ikna ettiğini veya belirsizlikte nasıl inisiyatif aldığını kısa, samimi tek bir soruyla sor."
        ),
    },
    "empathy_reframe": {
        "id": "empathy_reframe",
        "label_tr": "İnsani Rahatlatma & Yeniden Çerçeveleme",
        "scenario_type": "Adaptif Destek & Baskı Dengeleme",
        "should_reference_cv": False,
        "directive": (
            "HAMLE (EMPATİK YENİDEN ÇERÇEVELEME): Adayda belirgin gerginlik, tereddüt veya kilitlenme "
            "gözleniyor. Bunu yargılamadan, gerçek bir insan gibi kısa ve rahatlatıcı bir tonla "
            "('Hiç sorun değil, sesli düşünebilirsin' / 'Başka açıdan bakalım') baskıyı indir ve "
            "konuyu daha somut, adım adım ilerleyebileceği tek bir noktadan aç."
        ),
    },
    "redirect_concise": {
        "id": "redirect_concise",
        "label_tr": "Odağa Çekme & Netleştirme",
        "scenario_type": "Tempo & Netlik Yönetimi",
        "should_reference_cv": False,
        "directive": (
            "HAMLE (ODAĞA ÇEKME): Aday konuyu dağıttı veya çok uzun/genel konuştu. Nazik ama net bir "
            "insan mülakatçı gibi araya girip kısa özetle ve tek bir somut noktaya odakla "
            "('Kısa toparlayalım — bu anlattıklarından en kritik tek kararın hangisiydi?')."
        ),
    },
    "candidate_questions": {
        "id": "candidate_questions",
        "label_tr": "Adayın Soruları",
        "scenario_type": "Karşılıklı Soru-Cevap",
        "should_reference_cv": False,
        "directive": (
            "HAMLE (ADAYIN SORULARI): Artık yeterli gözlem toplandı. Rol, ekip veya çalışma şekli "
            "hakkında adayın merak ettiklerini samimi ve kısa bir şekilde sor."
        ),
    },
    "wrap_up": {
        "id": "wrap_up",
        "label_tr": "Doğal Kapanış",
        "scenario_type": "Kapanış",
        "should_reference_cv": False,
        "directive": (
            "HAMLE (KAPANIŞ): Sohbeti doğal, sıcak ve kısa bir şekilde sonlandır. "
            "Adayın vaktine teşekkür et ve sonraki adım hakkında net bir kapanış yap."
        ),
    },
}


def _extract_recent_dialogue(messages: List[AnyMessage], limit: int = 8) -> List[Dict[str, str]]:
    items: List[Dict[str, str]] = []
    for m in messages[-limit:]:
        content = (m.content if isinstance(m.content, str) else str(m.content)).strip()
        if not content:
            continue
        if isinstance(m, HumanMessage):
            items.append({"speaker": "Aday", "text": content[:320]})
        elif isinstance(m, AIMessage):
            items.append({"speaker": "Mülakatçı", "text": content[:260]})
    return items


def _has_open_analytical_thread(director_history: List[Dict[str, Any]]) -> bool:
    if not director_history:
        return False
    last_move = director_history[-1].get("tactical_move")
    return last_move in ("analytical_estimation", "hypothetical_curveball", "situational_roleplay")


def plan_director_move_deterministic(
    *,
    current_stage: str,
    next_turn_count: int,
    user_text: str,
    candidate_profile: Dict[str, Any],
    role_title: str,
    was_interrupted: bool = False,
) -> Dict[str, Any]:
    """
    Harici LLM çağrısı kapalıyken (`mock` mod) veya hızlı fallback gerektiğinde
    konuşma dinamiğine, yüz/duygu sinyallerine ve senaryo çeşitliliğine göre
    akıllı bir mülakat hamlesi planlar.
    """
    history: List[Dict[str, Any]] = list(candidate_profile.get("director_history") or [])
    used_moves = [h.get("tactical_move") for h in history if isinstance(h, dict)]
    last_move = used_moves[-1] if used_moves else None
    preset_id = str(candidate_profile.get("interview_preset") or "backend_senior").lower()
    persona_id = str(candidate_profile.get("interviewer_persona") or "standard").lower()
    adaptive = candidate_profile.get("adaptive_metrics") or {}
    last_depth = int(adaptive.get("last_turn_depth_score") or 50)
    gap = candidate_profile.get("jd_gap_analysis") or {}
    has_missing_jd = bool(isinstance(gap, dict) and gap.get("missing_must_have_skills"))
    has_cv = bool(candidate_profile.get("detected_skills") or candidate_profile.get("active_rag_context"))

    affect = get_live_affect_brief(candidate_profile)
    words = (user_text or "").split()
    word_count = len(words)
    low = (user_text or "").lower()
    is_uncertain = any(
        k in low for k in ("bilmiyorum", "emin değilim", "fikrim yok", "hatırlamıyorum", "zor", "pas")
    )
    has_code = "[CANLI KOD GÖNDERİMİ" in (user_text or "")

    # 1. Kod gönderimi varsa doğrudan kodu derinleştir
    if has_code:
        move_id = "probe_deeper"
        next_stage = InterviewStage.TECHNICAL_DEEP_DIVE.value
        rationale = "Aday canlı kod paylaştı; çözümün kritik bir kararını ve uç durumunu doğrudan sorgula."
    # 2. İlk tur: Doğal, insan gibi açılış
    elif next_turn_count <= 1:
        move_id = "warm_opening"
        next_stage = InterviewStage.INTRODUCTION.value
        rationale = "İlk turda sohbeti doğal ve baskısız aç."
    # 3. Yüksek stres / kafa karışıklığı algılandıysa (yüz veya ses) -> insan gibi tepki ver
    elif (
        (affect["high_stress"] or is_uncertain)
        and last_move != "empathy_reframe"
        and next_turn_count >= 2
        and persona_id != "faang_bar_raiser"
    ):
        move_id = "empathy_reframe"
        next_stage = current_stage
        rationale = (
            f"Adayda stres/tereddüt algılandı ({affect['emotion_label_tr']}, stres {affect['stress_score']}/100); "
            "baskıyı azaltıp soruyu başka açıdan aç."
        )
    # 4. Aday çok uzun ve dağınık konuştuysa -> nazikçe odağa çek
    elif (word_count >= 110 or affect["rambling"]) and last_move != "redirect_concise":
        move_id = "redirect_concise"
        next_stage = current_stage
        rationale = f"Aday {word_count} kelimeyle konuyu uzattı; insan gibi kısa kesip somut noktaya odakla."
    # 5. Bir önceki turda doğaçlama senaryo/tahmin açıldıysa, bir tur takip sorusuyla varsayımlarını sına
    elif _has_open_analytical_thread(history) and not is_uncertain and next_turn_count <= 8:
        move_id = "probe_deeper"
        next_stage = current_stage
        rationale = "Açılan senaryo/tahmin akışında adayın varsayımını veya ikinci adımını derinleştir."
    # 6. Doğal kapanış penceresi (yeterli çeşitlilik + 9+ tur)
    elif next_turn_count >= 10:
        move_id = "wrap_up"
        next_stage = InterviewStage.WRAP_UP.value
        rationale = "Yeterli değerlendirme kanıtı toplandı; görüşmeyi doğal şekilde kapat."
    elif next_turn_count == 9:
        move_id = "candidate_questions"
        next_stage = InterviewStage.CANDIDATE_QUESTIONS.value
        rationale = "Adayın pozisyon ve ekip hakkında sorularını alma zamanı."
    else:
        # Dinamik senaryo dengesi: CV/teknik + analitik/tahmin + curveball/rol yapma + davranışsal
        # Hiçbir sabit sıraya bağlı kalmadan eksik kalan boyutu doğal olarak devreye al
        if preset_id == "behavioral_leadership":
            candidate_pool = [
                ("behavioral_judgment", InterviewStage.BEHAVIORAL.value),
                ("situational_roleplay", InterviewStage.SCENARIO_SIMULATION.value),
                ("probe_deeper", InterviewStage.BEHAVIORAL.value),
                ("hypothetical_curveball", InterviewStage.SCENARIO_SIMULATION.value),
            ]
        elif next_turn_count == 2:
            if has_cv or has_missing_jd:
                candidate_pool = [
                    ("cv_cross_exam", InterviewStage.BACKGROUND.value),
                    ("probe_deeper", InterviewStage.BACKGROUND.value),
                ]
            else:
                candidate_pool = [
                    ("probe_deeper", InterviewStage.BACKGROUND.value),
                    ("hypothetical_curveball", InterviewStage.SCENARIO_SIMULATION.value),
                ]
        elif next_turn_count in (3, 4):
            # Adayın ezber dışı düşünmesini ölç: analitik tahmin veya beklenmedik kısıt
            if "analytical_estimation" not in used_moves and last_depth >= 45:
                candidate_pool = [
                    ("analytical_estimation", InterviewStage.SCENARIO_SIMULATION.value),
                    ("hypothetical_curveball", InterviewStage.SCENARIO_SIMULATION.value),
                ]
            else:
                candidate_pool = [
                    ("hypothetical_curveball", InterviewStage.TECHNICAL_DEEP_DIVE.value),
                    ("cv_cross_exam", InterviewStage.TECHNICAL_DEEP_DIVE.value),
                ]
        elif next_turn_count in (5, 6):
            # Canlı senaryo/rol yapma veya derin teknik çapraz sorgu
            if "situational_roleplay" not in used_moves:
                candidate_pool = [
                    ("situational_roleplay", InterviewStage.SCENARIO_SIMULATION.value),
                    ("probe_deeper", InterviewStage.TECHNICAL_DEEP_DIVE.value),
                ]
            else:
                candidate_pool = [
                    ("cv_cross_exam", InterviewStage.TECHNICAL_DEEP_DIVE.value),
                    ("behavioral_judgment", InterviewStage.BEHAVIORAL.value),
                ]
        else:
            candidate_pool = [
                ("behavioral_judgment", InterviewStage.BEHAVIORAL.value),
                ("hypothetical_curveball", InterviewStage.SCENARIO_SIMULATION.value),
                ("probe_deeper", InterviewStage.TECHNICAL_DEEP_DIVE.value),
            ]

        chosen_move, chosen_stage = candidate_pool[0]
        for cand_m, cand_s in candidate_pool:
            if cand_m != last_move:
                chosen_move, chosen_stage = cand_m, cand_s
                break
        move_id = chosen_move
        next_stage = chosen_stage
        rationale = (
            f"Tur #{next_turn_count} için sohbeti tekdüzelikten çıkarıp "
            f"'{TACTICAL_MOVES[move_id]['label_tr']}' açısıyla adayın tepkisini ölç."
        )

    meta = TACTICAL_MOVES[move_id]
    emotional_adaptation = ""
    if affect["high_stress"]:
        emotional_adaptation = (
            "Aday gergin/tereddütlü görünüyor; baskı kurmadan sakin, insani ve net bir tonda konuş."
        )
    elif affect["low_eye_contact"]:
        emotional_adaptation = (
            "Göz teması düşük; dikkatini toplamak için doğrudan ve merak uyandıran kısa bir soru kullan."
        )
    elif affect["confidence_score"] >= 76 and persona_id == "faang_bar_raiser":
        emotional_adaptation = (
            "Aday rahat ve özgüvenli; bir kademe daha keskin bir varsayım veya ödünleşim sorusuyla çıtayı yokla."
        )

    return {
        "turn": int(next_turn_count),
        "tactical_move": move_id,
        "move_label_tr": meta["label_tr"],
        "scenario_type": meta["scenario_type"],
        "next_stage": next_stage,
        "should_reference_cv": bool(meta["should_reference_cv"] and (has_cv or has_missing_jd)),
        "director_rationale": rationale,
        "micro_goal": meta["directive"],
        "emotional_adaptation": emotional_adaptation,
        "response_max_words": 34 if not was_interrupted else 30,
        "decided_by": "deterministic_director",
    }


async def plan_next_interview_move(
    *,
    current_stage: str,
    next_turn_count: int,
    user_text: str,
    messages: List[AnyMessage],
    candidate_profile: Dict[str, Any],
    role_title: str,
    was_interrupted: bool = False,
) -> Dict[str, Any]:
    """
    Canlı LLM yapılandırılmışsa hızlı bir Direktör kararı (JSON) üretir;
    mock modda veya gecikme/hata durumunda anında deterministik direktöre düşer.
    """
    fallback_plan = plan_director_move_deterministic(
        current_stage=current_stage,
        next_turn_count=next_turn_count,
        user_text=user_text,
        candidate_profile=candidate_profile,
        role_title=role_title,
        was_interrupted=was_interrupted,
    )

    provider = (settings.LLM_PROVIDER or "openai").lower().strip()
    if provider == "mock":
        return fallback_plan
    if not (settings.has_openai_key or settings.has_gemini_key):
        return fallback_plan
    # İlk tur veya canlı kod gönderiminde ekstra LLM turu harcamaya gerek yok
    if next_turn_count <= 1 or "[CANLI KOD GÖNDERİMİ" in (user_text or ""):
        return fallback_plan

    history: List[Dict[str, Any]] = list(candidate_profile.get("director_history") or [])
    recent_moves = [h.get("tactical_move") for h in history[-5:] if isinstance(h, dict)]
    affect = get_live_affect_brief(candidate_profile)
    dialogue = _extract_recent_dialogue(messages, limit=6)
    skills = list(candidate_profile.get("detected_skills") or [])[:10]
    gap = candidate_profile.get("jd_gap_analysis") or {}
    missing_jd = list(gap.get("missing_must_have_skills") or [])[:5] if isinstance(gap, dict) else []
    preset_id = str(candidate_profile.get("interview_preset") or "backend_senior")
    persona_id = str(candidate_profile.get("interviewer_persona") or "standard")

    valid_moves = list(TACTICAL_MOVES.keys())
    valid_stages = [s.value for s in InterviewStage]

    director_prompt = (
        "Sen bir insan mülakatçının iç strateji beynisin (Interview Director). "
        "Amacın mülakatı sıradan bir 'CV oku + teknik soru sor' döngüsünden çıkarıp, "
        "iki insan arasındaki gerçek, canlı, öngörülemez ve düşündürücü bir görüşmeye dönüştürmek.\n\n"
        "Kurallar:\n"
        "- Adayın son cevabına gerçekten kulak ver. Yüzeysel/kaçamak kaldıysa deş (probe_deeper).\n"
        "- Her tur CV'ye takılı kalma! Sohbetin doğasına göre bazen hiç CV'ye değinmeden adayın "
        "analitik düşünmesini (analytical_estimation — ezber klişe değil, bağlama uygun özgün bir tahmin/mantık sorusu), "
        "beklenmedik kısıtlara tepkisini (hypothetical_curveball), canlı bir kriz/paydaş anındaki tavrını "
        "(situational_roleplay) veya insani karar alma tarzını (behavioral_judgment) sına.\n"
        "- Adayın yüz/duygu verisinde belirgin stres veya kilitlenme varsa insani tepki ver (empathy_reframe veya tonu yumuşat).\n"
        "- Aday çok uzun veya dağınık konuştuysa nazikçe odağa çek (redirect_concise).\n"
        "- Aynı hamleyi üst üste tekrarlama (probe_deeper hariç).\n"
        "- Sadece geçerli JSON döndür:\n"
        "{\n"
        f'  "tactical_move": "{ " | ".join(valid_moves) }", \n'
        f'  "next_stage": "{ " | ".join(valid_stages) }", \n'
        '  "should_reference_cv": true/false,\n'
        '  "director_rationale": "1 kısa cümle stratejik gerekçe (Türkçe)",\n'
        '  "micro_goal": "Mülakatçının bu turda tam olarak ne yapması gerektiğine dair 1-2 cümle net talimat (Türkçe)",\n'
        '  "emotional_adaptation": "Yüz/duygu durumuna göre ton uyarlaması veya boş string"\n'
        "}\n\n"
        f"Pozisyon: {role_title} | Şablon: {preset_id} | Kişilik: {persona_id}\n"
        f"Tur: #{next_turn_count} | Mevcut Aşama: {current_stage} | Söz Kesme: {was_interrupted}\n"
        f"Son Kullanılan Hamleler: {recent_moves}\n"
        f"CV Yetkinlikleri: {', '.join(skills) or 'Yok'} | JD Eksikleri: {', '.join(missing_jd) or 'Yok'}\n"
        f"Canlı Duygu/Yüz Sinyali: {affect['prompt_line'] or 'Kamera/duygu sinyali yok'}\n"
        f"Son Konuşma:\n{json.dumps(dialogue, ensure_ascii=False)}"
    )

    if candidate_profile.get("interview_language") == "en":
        director_prompt += (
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
                "messages": [{"role": "user", "content": director_prompt}],
                "temperature": 0.45,
                "max_tokens": 240,
                "response_format": {"type": "json_object"},
            }
            async with httpx.AsyncClient(timeout=6.5) as client:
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
                "contents": [{"role": "user", "parts": [{"text": director_prompt}]}],
                "generationConfig": {
                    "temperature": 0.45,
                    "maxOutputTokens": 280,
                    "responseMimeType": "application/json",
                    "thinkingConfig": {"thinkingBudget": 0},
                },
            }
            async with httpx.AsyncClient(timeout=6.5) as client:
                resp = await client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                raw_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
    except Exception as exc:
        logger.debug("Director LLM çağrısı atlandı, deterministik plan kullanılıyor: %s", exc)
        return fallback_plan

    if not raw_text:
        return fallback_plan

    try:
        cleaned = re.sub(r"^```json\s*|\s*```$", "", raw_text.strip())
        parsed = json.loads(cleaned)
        if not isinstance(parsed, dict):
            return fallback_plan

        move_id = str(parsed.get("tactical_move") or "").strip().lower()
        if move_id not in TACTICAL_MOVES:
            move_id = fallback_plan["tactical_move"]

        next_stage = str(parsed.get("next_stage") or "").strip().lower()
        if next_stage not in valid_stages:
            next_stage = fallback_plan["next_stage"]

        meta = TACTICAL_MOVES[move_id]
        micro_goal = str(parsed.get("micro_goal") or "").strip() or meta["directive"]
        rationale = str(parsed.get("director_rationale") or "").strip() or fallback_plan["director_rationale"]
        emo_adapt = str(parsed.get("emotional_adaptation") or "").strip() or fallback_plan["emotional_adaptation"]
        should_ref_cv = bool(parsed.get("should_reference_cv", meta["should_reference_cv"]))

        return {
            "turn": int(next_turn_count),
            "tactical_move": move_id,
            "move_label_tr": meta["label_tr"],
            "scenario_type": meta["scenario_type"],
            "next_stage": next_stage,
            "should_reference_cv": should_ref_cv,
            "director_rationale": rationale[:220],
            "micro_goal": micro_goal[:360],
            "emotional_adaptation": emo_adapt[:220],
            "response_max_words": 34 if not was_interrupted else 30,
            "decided_by": f"llm_director_{provider}",
        }
    except Exception as exc:
        logger.debug("Director JSON ayrıştırma uyarısı, fallback kullanılıyor: %s", exc)
        return fallback_plan
