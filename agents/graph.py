import asyncio
import logging
import uuid
from typing import Any, Dict, List, Literal, Optional
import httpx
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from agents.state import InterviewStage, InterviewState
from config import settings
from db.rag import generate_query_embedding, retrieve_relevant_chunks
from db.session import AsyncSessionLocal
from services.media_service import media_service

logger = logging.getLogger(__name__)


def _has_valid_openai_key() -> bool:
    key = (settings.OPENAI_API_KEY or "").strip()
    return bool(key) and key != "your-openai-api-key-here"


def _has_valid_gemini_key() -> bool:
    key = (settings.GEMINI_API_KEY or "").strip()
    return bool(key) and key != "your-gemini-api-key-here"


def _extract_latest_user_utterance(state: InterviewState) -> str:
    """Durum içerisinden adayın son mesajını veya söz keserken araya girdiği cümleyi döndürür."""
    explicit_utterance = (state.get("interrupted_user_utterance") or "").strip()
    if explicit_utterance:
        return explicit_utterance

    messages = state.get("messages", [])
    for msg in reversed(messages):
        if isinstance(msg, HumanMessage) and isinstance(msg.content, str):
            text = msg.content.strip()
            if text:
                return text
    return ""


def route_entry_node(
    state: InterviewState,
) -> Literal["interrupt_handler_node", "context_retrieval_node"]:
    """
    START noktasından koşullu yönlendirici (Conditional Edge):
    - Eğer `is_interrupted=True` ise önce Düğüm 3 (`interrupt_handler_node`) çalışır,
      ardından `context_retrieval_node` -> `interviewer_llm_node` akışına devam eder.
    - Eğer `is_interrupted=False` ise doğrudan Düğüm 1 (`context_retrieval_node`) çalışır.
    """
    if state.get("is_interrupted", False):
        return "interrupt_handler_node"
    return "context_retrieval_node"


async def interrupt_handler_node(state: InterviewState) -> Dict[str, Any]:
    """
    Düğüm 3: Interrupt Handler (Söz Kesme Yönetimi)
    WebRTC/WebSocket üzerinden adayın söz kestiği (`is_interrupted=True`) sinyali geldiği anda
    tetiklenen kurtarma düğümü:
    1. Aktif harici ses/video akışının (`media_service.interrupt_heygen_avatar`) durdurulduğundan emin olur.
    2. Mülakatçının yarıda kalan cümlesini (`interrupted_partial_response`) ve adayın araya girdiği
       cümleyi (`interrupted_user_utterance` veya son `HumanMessage`) kurtarma bağlamı olarak birleştirir.
    3. Mesaj geçmişine (`messages`) LLM'i yeni duruma yönlendiren yapılandırılmış kurtarma bağlamını ekler.
    """
    session_id = str(state.get("session_id") or "")
    interruption_count = state.get("interruption_count", 0) + 1
    partial_response = (
        state.get("interrupted_partial_response")
        or state.get("last_interviewer_response")
        or ""
    ).strip()
    user_utterance = _extract_latest_user_utterance(state)

    if session_id:
        await media_service.interrupt_heygen_avatar(session_id)

    logger.info(
        "[Session %s] Interrupt Handler tetiklendi (Kesilme #%d). Yarıda kalan: '%s' | Adayın araya girişi: '%s'",
        session_id,
        interruption_count,
        partial_response[:100],
        user_utterance[:100],
    )

    recovery_note_parts = [
        "[SİSTEM KURTARMA NOTU - SÖZ KESME (INTERRUPT)]",
        f"- Kesilme Sayısı: {interruption_count}",
    ]
    if partial_response:
        recovery_note_parts.append(
            f"- Mülakatçının Yarıda Kalan Cümlesi: \"{partial_response}\""
        )
    if user_utterance:
        recovery_note_parts.append(
            f"- Adayın Söz Keserek Araya Girdiği Cümle: \"{user_utterance}\""
        )
    recovery_note_parts.append(
        "- YÖNERGE: Yarım kalan cümleni tekrar etme. Adayın araya girdiği noktaya doğal ve akıcı "
        "bir şekilde uyum sağla, söylediğine doğrudan geri bildirim ver ve mülakatı bu yeni bağlamdan sürdür."
    )

    new_messages: List[AnyMessage] = [
        SystemMessage(content="\n".join(recovery_note_parts))
    ]

    # Eğer adayın araya girdiği cümle henüz son HumanMessage olarak eklenmemişse mesaj geçmişine ekle
    messages = state.get("messages", [])
    last_human_text = ""
    for msg in reversed(messages):
        if isinstance(msg, HumanMessage) and isinstance(msg.content, str):
            last_human_text = msg.content.strip()
            break

    if user_utterance and user_utterance != last_human_text:
        new_messages.append(HumanMessage(content=user_utterance))

    candidate_profile = dict(state.get("candidate_profile") or {})
    candidate_profile["last_interruption_recovery"] = {
        "interruption_count": interruption_count,
        "interrupted_partial_response": partial_response,
        "interrupted_user_utterance": user_utterance,
    }

    return {
        "interruption_count": interruption_count,
        "messages": new_messages,
        "candidate_profile": candidate_profile,
    }


async def context_retrieval_node(state: InterviewState) -> Dict[str, Any]:
    """
    Düğüm 1: Context Retrieval (Bağlam Getirme)
    Soru veya geri bildirim üretilmeden önce adayın son mesajını (veya söz kesme cümlesini + mülakat aşamasını)
    sorgu olarak kullanarak `pgvector` veritabanından adayın CV'sindeki en alakalı parçaları asenkron çeker
    ve `candidate_profile` ile `rag_context` durumunu zenginleştirir.
    """
    latest_user_text = _extract_latest_user_utterance(state)
    current_stage = state.get("current_stage", InterviewStage.INTRODUCTION.value)
    role_title = state.get("role_title", "Senior Backend Developer")

    candidate_profile = dict(state.get("candidate_profile") or {})
    existing_skills: List[str] = list(candidate_profile.get("detected_skills") or [])

    query_parts = [p for p in [latest_user_text, role_title, current_stage] if p]
    if existing_skills:
        query_parts.append(" ".join(existing_skills[:6]))
    search_query = " | ".join(query_parts).strip()

    if not search_query:
        return {"rag_context": [], "candidate_profile": candidate_profile}

    session_uuid: Optional[uuid.UUID] = None
    raw_session_id = state.get("session_id")
    if raw_session_id:
        try:
            session_uuid = uuid.UUID(str(raw_session_id))
        except ValueError:
            session_uuid = None

    query_embedding = await generate_query_embedding(search_query)

    chunks: List[Dict[str, Any]] = []
    try:
        async with AsyncSessionLocal() as db:
            chunks = await retrieve_relevant_chunks(
                db=db,
                query_embedding=query_embedding,
                session_id=session_uuid,
                top_k=4,
            )
    except Exception as exc:
        logger.warning(
            "[Session %s] pgvector RAG sorgusu sırasında hata (bellek içi profil kullanılacak): %s",
            raw_session_id,
            exc,
        )

    context_texts: List[str] = []
    retrieved_competencies: List[str] = list(existing_skills)
    retrieved_chunk_summaries: List[Dict[str, Any]] = []

    for c in chunks:
        content = (c.get("content") or "").strip()
        if not content:
            continue
        meta = c.get("metadata") or {}
        section = c.get("section") or meta.get("section") or "General"
        score = c.get("similarity_score")
        keywords = meta.get("detected_keywords") or []
        for kw in keywords:
            if isinstance(kw, str) and kw not in retrieved_competencies:
                retrieved_competencies.append(kw)

        if not content.startswith("[Bölüm:"):
            score_str = f" | Skor: {score:.2f}" if isinstance(score, (int, float)) else ""
            formatted_chunk = f"[Bölüm: {section}{score_str}] {content}"
        else:
            formatted_chunk = content

        context_texts.append(formatted_chunk)
        retrieved_chunk_summaries.append(
            {
                "id": c.get("id"),
                "section": section,
                "similarity_score": score,
                "detected_keywords": keywords,
                "content": content,
            }
        )

    candidate_profile["detected_skills"] = retrieved_competencies
    candidate_profile["retrieved_competencies"] = retrieved_competencies
    candidate_profile["retrieved_chunks"] = retrieved_chunk_summaries
    candidate_profile["active_rag_context"] = context_texts
    candidate_profile["active_topic_context"] = latest_user_text or current_stage

    return {
        "rag_context": context_texts,
        "candidate_profile": candidate_profile,
    }


def _determine_next_stage(current_stage: str, turn_count: int) -> str:
    """Tur sayısına göre mülakat aşamasını ilerletir."""
    stages = [
        InterviewStage.INTRODUCTION.value,
        InterviewStage.BACKGROUND.value,
        InterviewStage.TECHNICAL_DEEP_DIVE.value,
        InterviewStage.BEHAVIORAL.value,
        InterviewStage.CANDIDATE_QUESTIONS.value,
        InterviewStage.WRAP_UP.value,
    ]
    if turn_count <= 1:
        return InterviewStage.INTRODUCTION.value
    idx = min(turn_count // 2, len(stages) - 1)
    if current_stage in stages:
        current_idx = stages.index(current_stage)
        return stages[max(current_idx, idx)]
    return stages[idx]


def _build_interviewer_system_prompt(
    state: InterviewState,
    next_stage: str,
) -> str:
    """
    Interviewer LLM düğümü için adayın CV/RAG yetkinliklerini, mülakat aşamasını
    ve söz kesme (interrupt) kurtarma talimatlarını içeren kapsamlı System Prompt üretir.
    """
    candidate_name = state.get("candidate_name", "Aday")
    role_title = state.get("role_title", "Senior Backend Developer")
    candidate_profile = state.get("candidate_profile") or {}
    rag_context = state.get("rag_context") or []
    was_interrupted = state.get("is_interrupted", False)
    partial_response = state.get("interrupted_partial_response") or ""
    user_utterance = _extract_latest_user_utterance(state)

    skills = candidate_profile.get("detected_skills") or candidate_profile.get("retrieved_competencies") or []
    sections = candidate_profile.get("detected_sections") or []

    skills_str = ", ".join(skills[:15]) if skills else "Henüz spesifik yetkinlik tespit edilmedi"
    sections_str = ", ".join(sections) if sections else "Genel Özgeçmiş"
    rag_block = (
        "\n".join(f"  {idx + 1}. {chunk}" for idx, chunk in enumerate(rag_context))
        if rag_context
        else "  (Bu tur için pgvector'den eşleşen spesifik CV parçası bulunamadı.)"
    )

    interrupt_directive = ""
    if was_interrupted:
        interrupt_directive = (
            "\n[KRİTİK SÖZ KESME (BARGE-IN) DURUMU]:\n"
            f"- Sen konuşurken aday sözünü kesti. Yarıda kalan cümlen: \"{partial_response}\"\n"
            f"- Adayın araya girerek söylediği ifade: \"{user_utterance}\"\n"
            "- TALİMAT: Kesinlikle yarım kalan cümleni baştan tekrar etme! Adayın araya girdiği "
            "konuya doğal bir şekilde hak vererek veya doğrudan yanıtlayarak bağlan, ardından "
            "CV bağlamındaki teknik detaylarla uyumlu yeni soruna geç.\n"
        )

    return (
        f"Sen '{role_title}' pozisyonu için teknik mülakat yapan kıdemli, profesyonel ve "
        f"empatik bir yapay zeka mülakatçısısın.\n\n"
        f"[ADAY & OTURUM BİLGİLERİ]:\n"
        f"- Aday Adı: {candidate_name}\n"
        f"- Başvurulan Rol: {role_title}\n"
        f"- Mevcut Mülakat Aşaması: {next_stage}\n"
        f"- Adayın Tespit Edilen Teknik Yetkinlikleri: {skills_str}\n"
        f"- CV Bölümleri: {sections_str}\n\n"
        f"[PGVECTOR RAG - ADAYIN ÖZGEÇMİŞİNDEN ÇEKİLEN İLGİLİ PARÇALAR]:\n"
        f"{rag_block}\n"
        f"{interrupt_directive}\n"
        "[YANIT KURALLARI]:\n"
        "1. Yanıtların doğrudan seslendirileceği (ElevenLabs TTS & HeyGen Avatar) için akıcı, doğal "
        "konuşma dilinde, Türkçe ve 2-4 cümleyi geçmeyecek şekilde özlü olsun.\n"
        "2. Adayın son söylediğine kısa ve yapıcı bir geri bildirim ver.\n"
        "3. Sorularını genel geçer kalıplar yerine yukarıdaki PGVECTOR RAG CV parçalarındaki ve "
        "adayın teknik yetkinliklerindeki somut projelere/teknolojilere dayandır."
    )


async def _call_external_llm(
    system_prompt: str,
    messages: List[AnyMessage],
) -> Optional[str]:
    """
    Yapılandırılmışsa OpenAI (`gpt-4o-mini` vb.) veya Google Gemini (`gemini-2.5-flash` vb.)
    API'sini `httpx.AsyncClient` ile tamamen asenkron olarak çağırır.
    Anahtar yoksa veya hata oluşursa `None` döndürerek bağlam-duyarlı yerel üretece (fallback) geçer.
    """
    provider = (settings.LLM_PROVIDER or "openai").lower().strip()

    chat_messages: List[Dict[str, str]] = [{"role": "system", "content": system_prompt}]
    for msg in messages[-10:]:
        content = msg.content if isinstance(msg.content, str) else str(msg.content)
        if not content.strip():
            continue
        if isinstance(msg, HumanMessage):
            chat_messages.append({"role": "user", "content": content})
        elif isinstance(msg, AIMessage):
            chat_messages.append({"role": "assistant", "content": content})
        elif isinstance(msg, SystemMessage):
            chat_messages.append({"role": "system", "content": content})

    # 1. OpenAI (veya OpenAI uyumlu endpoint)
    if (provider == "openai" and _has_valid_openai_key()) or (
        _has_valid_openai_key() and not _has_valid_gemini_key()
    ):
        url = f"{settings.OPENAI_BASE_URL.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": settings.OPENAI_MODEL,
            "messages": chat_messages,
            "temperature": 0.6,
            "max_tokens": 300,
        }
        try:
            async with httpx.AsyncClient(timeout=25.0) as client:
                resp = await client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
                choices = data.get("choices") or []
                if choices:
                    text = (choices[0].get("message", {}).get("content") or "").strip()
                    if text:
                        return text
        except Exception as exc:
            logger.warning("OpenAI LLM çağrısı başarısız oldu, fallback devreye giriyor: %s", exc)

    # 2. Google Gemini (OpenAI uyumlu endpoint veya REST generateContent)
    if _has_valid_gemini_key():
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{settings.GEMINI_MODEL}:generateContent?key={settings.GEMINI_API_KEY}"
        )
        contents = []
        for m in chat_messages:
            if m["role"] == "system":
                continue
            role = "user" if m["role"] == "user" else "model"
            contents.append({"role": role, "parts": [{"text": m["content"]}]})
        if not contents:
            contents.append({"role": "user", "parts": [{"text": "Mülakata başlayalım."}]})

        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "generationConfig": {"temperature": 0.6, "maxOutputTokens": 300},
        }
        try:
            async with httpx.AsyncClient(timeout=25.0) as client:
                resp = await client.post(url, json=payload)
                resp.raise_for_status()
                data = resp.json()
                candidates = data.get("candidates") or []
                if candidates:
                    parts = candidates[0].get("content", {}).get("parts") or []
                    if parts and "text" in parts[0]:
                        text = parts[0]["text"].strip()
                        if text:
                            return text
        except Exception as exc:
            logger.warning("Gemini LLM çağrısı başarısız oldu, fallback devreye giriyor: %s", exc)

    return None


def _generate_context_aware_fallback_response(
    state: InterviewState,
    current_stage: str,
) -> str:
    """
    Harici LLM API anahtarı bulunmadığında RAG bağlamını (`rag_context`),
    adayın tespit edilen yetkinliklerini (`candidate_profile['detected_skills']`) ve
    söz kesme (`is_interrupted`) durumunu dinamik olarak kullanan akıllı yanıt üreteci.
    """
    candidate_name = state.get("candidate_name", "Aday")
    role_title = state.get("role_title", "Senior Backend Developer")
    was_interrupted = state.get("is_interrupted", False)
    partial_response = (state.get("interrupted_partial_response") or "").strip()
    rag_context = state.get("rag_context") or []
    candidate_profile = state.get("candidate_profile") or {}
    skills: List[str] = list(candidate_profile.get("detected_skills") or [])
    last_candidate_input = _extract_latest_user_utterance(state)

    if was_interrupted:
        if last_candidate_input:
            prefix = (
                f"Tabii, sözünüzü bölmeyeyim; özellikle '{last_candidate_input[:75]}' "
                "noktasına değinmeniz çok iyi oldu. "
            )
        elif partial_response:
            prefix = "Tabii, az önceki cümlemi geçip doğrudan sizin değindiğiniz noktadan devam edelim. "
        else:
            prefix = "Tabii, sözünüzü bölmeyeyim, buyurun sizin bıraktığınız yerden ilerleyelim. "
    else:
        prefix = ""

    skill_highlight = (
        f" özellikle {', '.join(skills[:3])} yetkinlikleriniz"
        if skills
        else ""
    )

    rag_snippet = ""
    if rag_context:
        clean_chunk = rag_context[0]
        if "]" in clean_chunk:
            clean_chunk = clean_chunk.split("]", 1)[-1].strip()
        rag_snippet = f" Özgeçmişinizdeki '{clean_chunk[:85]}...' detayına dayanarak;"

    if current_stage == InterviewStage.INTRODUCTION.value:
        return (
            f"{prefix}Merhaba {candidate_name}, {role_title} pozisyonu mülakatımıza hoş geldiniz."
            f"{rag_snippet} Kısaca kendinizden,{skill_highlight} ve son projelerinizdeki mimari "
            "sorumluluklarınızdan bahseder misiniz?"
        )
    if current_stage == InterviewStage.BACKGROUND.value:
        return (
            f"{prefix}Paylaştığınız deneyim için teşekkürler.{rag_snippet} "
            f"Geçmiş çalışmalarınızda{skill_highlight} kullanırken karşılaştığınız en kritik "
            "performans veya ölçeklenebilirlik darboğazı neydi ve nasıl çözdünüz?"
        )
    if current_stage == InterviewStage.TECHNICAL_DEEP_DIVE.value:
        target_tech = skills[0] if skills else "asenkron mikroservis"
        return (
            f"{prefix}Teknik yaklaşımınız gayet net.{rag_snippet} Peki yüksek eşzamanlılık "
            f"(concurrency) gerektiren {target_tech} mimarilerinde durum yönetimi (state management) "
            "ve hata toleransını nasıl kurguluyorsunuz?"
        )
    if current_stage == InterviewStage.BEHAVIORAL.value:
        return (
            f"{prefix}Çok değerli bir mühendislik yaklaşımı.{rag_snippet} Ekip içinde kritik bir "
            "mimari karar alınırken teknik fikir ayrılığı yaşadığınız bir durumu ve süreci nasıl "
            "yönettiğinizi anlatabilir misiniz?"
        )
    if current_stage == InterviewStage.CANDIDATE_QUESTIONS.value:
        return (
            f"{prefix}Detaylı yanıtlarınız için teşekkür ederim. {role_title} pozisyonumuz veya "
            "mühendislik kültürümüz hakkında sizin bana sormak istediğiniz bir soru var mı?"
        )
    return (
        f"{prefix}Katılımınız ve paylaşımlarınız için çok teşekkürler {candidate_name}. "
        "Mülakat değerlendirme sürecimiz tamamlandı, en kısa sürede size geri dönüş yapacağız."
    )


async def interviewer_llm_node(state: InterviewState) -> Dict[str, Any]:
    """
    Düğüm 2: Interviewer LLM (Mülakatçı Karar & Yanıt Düğümü)
    - `context_retrieval_node` tarafından zenginleştirilen `rag_context` ve `candidate_profile`
      bilgilerini ve varsa `interrupt_handler_node` kurtarma bağlamını alır.
    - OpenAI veya Gemini modelini asenkron çağırır; yapılandırılmamışsa bağlam-duyarlı
      dinamik yanıt üretecini kullanır.
    - `messages` listesine yeni `AIMessage` ekler ve `is_interrupted` bayrağını sıfırlar.
    """
    await asyncio.sleep(0.02)

    turn_count = state.get("turn_count", 0) + 1
    current_stage = _determine_next_stage(
        state.get("current_stage", InterviewStage.INTRODUCTION.value),
        turn_count,
    )

    system_prompt = _build_interviewer_system_prompt(state, current_stage)
    messages = list(state.get("messages", []))

    response_text = await _call_external_llm(
        system_prompt=system_prompt,
        messages=messages,
    )
    if not response_text:
        response_text = _generate_context_aware_fallback_response(
            state=state,
            current_stage=current_stage,
        )

    ai_message = AIMessage(content=response_text)

    return {
        "messages": [ai_message],
        "current_stage": current_stage,
        "last_interviewer_response": response_text,
        "is_interrupted": False,
        "interrupted_partial_response": None,
        "interrupted_user_utterance": None,
        "turn_count": turn_count,
    }


# Geriye dönük uyumluluk için alias tanımları
handle_interruption_node = interrupt_handler_node
retrieve_rag_context_node = context_retrieval_node
generate_interviewer_response_node = interviewer_llm_node


def build_interview_graph():
    """
    3 çekirdek düğümlü (`context_retrieval_node`, `interviewer_llm_node`, `interrupt_handler_node`)
    ve koşullu kenarlı (`add_conditional_edges`) LangGraph StateGraph iş akışını derler.
    """
    workflow = StateGraph(InterviewState)

    workflow.add_node("context_retrieval_node", context_retrieval_node)
    workflow.add_node("interviewer_llm_node", interviewer_llm_node)
    workflow.add_node("interrupt_handler_node", interrupt_handler_node)

    # START noktasından `is_interrupted` durumuna göre koşullu yönlendirme
    workflow.add_conditional_edges(
        START,
        route_entry_node,
        {
            "interrupt_handler_node": "interrupt_handler_node",
            "context_retrieval_node": "context_retrieval_node",
        },
    )

    # Söz kesme kurtarma düğümünden sonra yeni aday girdisi için RAG bağlamı çekilir ve LLM yanıt üretir
    workflow.add_edge("interrupt_handler_node", "context_retrieval_node")
    workflow.add_edge("context_retrieval_node", "interviewer_llm_node")
    workflow.add_edge("interviewer_llm_node", END)

    return workflow.compile()


interview_graph = build_interview_graph()


async def run_interview_turn(
    state: InterviewState,
    user_input: str,
    is_interrupted: bool = False,
    interrupted_partial_response: Optional[str] = None,
) -> InterviewState:
    """
    Kullanıcıdan gelen yeni metin girdisiyle (veya söz kesme kurtarma tetiklemesiyle)
    LangGraph durumunu günceller ve mülakatçının yeni yanıtını asenkron olarak üretir.
    """
    cleaned_input = (user_input or "").strip()
    incoming_messages: List[AnyMessage] = (
        [HumanMessage(content=cleaned_input)] if cleaned_input else []
    )

    effective_is_interrupted = bool(is_interrupted or state.get("is_interrupted", False))
    effective_partial = (
        interrupted_partial_response
        if interrupted_partial_response is not None
        else state.get("interrupted_partial_response")
    )

    turn_input: InterviewState = {
        **state,
        "messages": incoming_messages,
        "is_interrupted": effective_is_interrupted,
        "interrupted_partial_response": effective_partial,
        "interrupted_user_utterance": cleaned_input if effective_is_interrupted else None,
    }
    updated_state = await interview_graph.ainvoke(turn_input)
    return InterviewState(**updated_state)
