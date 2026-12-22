import asyncio
import base64
import re
import logging
import time
from copy import deepcopy
from typing import Any, Dict, List, Optional, Tuple
from fastapi import APIRouter, File, Form, UploadFile, WebSocket, WebSocketDisconnect
from agents.graph import finalize_interviewer_turn_state, prepare_turn_context, stream_interviewer_sentences
from config import settings
from services import observability, quota_service
from services.whiteboard import describe
from services.adaptive_engine import apply_manual_difficulty_config, time_budget
from services.affect_service import get_live_affect_brief, ingest_facial_telemetry
from services.code_sandbox_service import execute_code_sandboxed
from services.liveavatar_service import liveavatar_service
from services.live_plan import recovery_question
from services.media_service import media_service
from services import stt_stream_service
from services import natural_interview
from services.notification_service import notification_service
from services.preset_and_jd_service import resolve_interview_preset, resolve_interviewer_persona
from services.session_manager import ActiveSessionContext, session_manager

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/interviews", tags=["interviews"])


@router.post(
    "/{session_id}/stt/transcribe",
    summary="Ses dosyası veya base64 ses verisini Deepgram Nova-2 / OpenAI Whisper / Mock STT ile metne çevirir",
)
async def transcribe_session_audio_stt(
    session_id: str,
    file: Optional[UploadFile] = File(
        default=None, description="Yüklenecek ses dosyası (webm, wav, mp3, ogg vb.)"
    ),
    audio_base64: Optional[str] = Form(
        default=None, description="Alternatif olarak base64 kodlanmış ses verisi"
    ),
    mime_type: str = Form(default="audio/webm"),
    language: Optional[str] = Form(default=None),
    fallback_transcript: Optional[str] = Form(default=None),
) -> Dict[str, Any]:
    """
    Ses verisini (`UploadFile` veya `audio_base64`) asenkron olarak
    `media_service.transcribe_audio_stt` üzerinden metne dönüştürür.
    Deepgram veya OpenAI API anahtarı boşsa ya da hata verirse çökmeden mock fallback döndürür.
    """
    audio_bytes = b""
    resolved_mime = mime_type

    if file is not None:
        audio_bytes = await file.read()
        if file.content_type:
            resolved_mime = file.content_type
    elif audio_base64:
        try:
            clean_b64 = audio_base64.split(",", 1)[-1].strip()
            audio_bytes = base64.b64decode(clean_b64)
        except Exception as exc:
            logger.warning("Base64 ses çözme uyarısı (fallback devam ediyor): %s", exc)
            audio_bytes = b""

    result = await media_service.transcribe_audio_stt(
        audio_bytes=audio_bytes,
        mime_type=resolved_mime,
        language=language,
        fallback_transcript=fallback_transcript,
    )
    return {
        "session_id": session_id,
        **result,
    }


def _direct_abuse(text: str) -> bool:
    # Do not classify quoted examples or reports of abuse as insults.
    return bool(re.fullmatch(
        r"(?:(?:sen|siz|you(?:'re| are)?)\s+)?(?:bir |an? )?"
        r"(?:aptal|salak|gerizek[aâ]lı|geri zek[aâ]lı|şerefsiz|ahmak|idiot|moron)"
        r"(?:s[ıiuü]n[ıiuü]z|s[ıiuü]n)?(?:\s+(?:sen|siz))?|siktir git|fuck you|fuck off",
        text.strip(" \t\n.,!?"), re.I,
    ))


def _closing(text: str) -> bool:
    return bool(re.search(
        r"(?:görüşme(?:yi|mizi)|mülakat(?:ı|ımızı))\s+(?:(?:burada|şimdi|bu noktada)\s+)?"
        r"(?:sonlandırıyorum|sonlandırıyoruz|bitiriyorum|tamamlıyoruz|tamamlıyorum|bitiriyoruz)\b"
        r"|(?:görüşme(?:miz)?|mülakat(?:ımız)?) (?:burada )?(?:sona erdi|tamamlandı|bitti)\b"
        r"|(?:this concludes (?:our|the) interview|i(?: am|'m) ending (?:this|the) interview)\b",
        text, re.I,
    ))


async def _complete(ctx, reason):
    async with ctx.completion_lock:
        profile = ctx.state["candidate_profile"]
        ready = bool(profile.get("completed_at") and profile.get("evaluation_report"))
        ctx.state["current_stage"] = "completed"
        if not ready:
            if ctx.paced:
                await session_manager.send_json_safe(ctx.session_id, {"type": "interview_closing", "company": bool(ctx.org_id)})
            try:
                result = await notification_service.complete_interview_and_notify(
                    session_id=ctx.session_id, trigger_source=reason, force_regenerate=True,
                    panel_only=True,
                )
                ready = bool(result["report"])
            except Exception:
                logger.exception("Görüşme raporu hazırlanamadı")
                await session_manager.persist_session_snapshot(ctx.session_id)
        await session_manager.send_json_safe(ctx.session_id, {
            "type": "interview_completed", "session_id": ctx.session_id, "report_ready": ready,
            "overall_score": (ctx.state["candidate_profile"].get("evaluation_report") or {}).get("overall_score"),
            "panel_ready": bool(ready and ctx.org_id),
        })


VOICE_THINK_SECONDS = 2.0


async def _draft_reply(snapshot, text):
    """Only produce text on a private snapshot. No playback, reports or session writes."""
    try:
        state, prompt, stage, _ = await prepare_turn_context(snapshot, text, voice=True)
        if stage == "wrap_up" or state["director_plan"].get("live_question"):
            return None
        sentences = [s async for s in stream_interviewer_sentences(
            prepared_state=state, system_prompt=prompt, next_stage=stage,
        )]
        return stage, sentences
    except Exception:
        logger.debug("Sesli taslak hazırlanamadı", exc_info=True)
        return None


class _SpeechPreview:
    """At most one speculative reply per connection, with bounded work per turn."""
    def __init__(self):
        self.task = None
        self.text = ""
        self.turn = None
        self.count = 0

    def cancel(self):
        if self.task is not None:
            self.task.cancel()
            self.task = None
        self.text = ""

    def update(self, ctx, message):
        if not ctx.paced or message.get("turn_id") != ctx.current_turn_id:
            return
        if self.turn != ctx.current_turn_id:
            self.cancel()
            self.turn, self.count = ctx.current_turn_id, 0
        raw = message.get("transcript")
        if not isinstance(raw, str) or len(raw) > 4000:
            return
        text = media_service.normalize_technical_transcript(raw).strip()
        if text == self.text:
            return
        self.cancel()
        if not text or self.count >= 3 or _direct_abuse(text):
            return
        profile = ctx.state["candidate_profile"]
        if not quota_service.check_session_quota(profile, turn_count=ctx.state.get("turn_count", 0))["allowed"]:
            return
        self.text = text
        self.count += 1
        self.task = asyncio.create_task(_draft_reply(deepcopy(ctx.state), text))

    def take(self, turn, text):
        if turn != self.turn or text != self.text:
            self.cancel()
            return None
        task, self.task = self.task, None
        self.text = ""
        return task


async def _voice_sentences(state, prompt, stage, cancel_event, draft, deadline):
    """Reuse only the exact final transcript. Bound model time, never wait to fill the budget."""
    plan = state["director_plan"]
    if draft is not None and not plan.get("live_question"):
        remaining = max(0, deadline - time.perf_counter())
        done, _ = await asyncio.wait({draft}, timeout=remaining)
        if not done:
            draft.cancel()
            yield recovery_question(state["candidate_profile"], plan)
            return
        result = draft.result()
        if result and result[0] == stage and result[1]:
            for part in result[1]:
                yield part
            return
    stream = stream_interviewer_sentences(
        prepared_state=state, system_prompt=prompt, next_stage=stage, cancel_event=cancel_event,
    )
    try:
        while True:
            yield await asyncio.wait_for(anext(stream), max(0.01, deadline - time.perf_counter()))
    except StopAsyncIteration:
        return
    except asyncio.TimeoutError:
        if not cancel_event.is_set():
            yield recovery_question(state["candidate_profile"], plan)
    finally:
        await stream.aclose()


async def _stream_interviewer_turn(
    ctx: ActiveSessionContext,
    user_text: str,
    *,
    long_answer: bool = False,
    voice: bool = False,
    draft: Optional[asyncio.Task] = None,
) -> None:
    """Play each sentence to completion before granting the floor or closing the interview."""
    ctx.raised_hand = ctx.can_raise = False
    terminal = handing_over = False
    session_id = ctx.session_id
    turn_id = ctx.next_turn_id()
    observability.turn_id.set(turn_id)
    observability.session_id.set(session_id)
    turn_started_perf = time.perf_counter()
    heygen_task: Optional[asyncio.Task[Any]] = None
    producer_task: Optional[asyncio.Task[Any]] = None

    try:
        async with ctx.lock:
            prepared_state, system_prompt, current_stage, next_turn_count = (
                await prepare_turn_context(
                    state=ctx.state,
                    user_input=user_text,
                    is_interrupted=False,
                    interrupted_partial_response=None,
                    voice=voice,
                )
            )
            # Ara RAG durumunu hemen oturuma yansıt
            ctx.state = prepared_state

        prof_prepared = prepared_state.get("candidate_profile") or {}
        prof_check = dict(ctx.state.get("candidate_profile") or {})
        quota_status = quota_service.check_session_quota(
            prof_check, turn_count=int(ctx.state.get("turn_count") or 0)
        )
        if not quota_status["allowed"]:
            await session_manager.send_json_safe(
                session_id,
                {
                    "type": "quota_exceeded",
                    "session_id": session_id,
                    "exceeded": quota_status["exceeded"],
                    "usage": quota_status["usage"],
                    "detail": "Oturum süre veya tur kotasına ulaşıldı. Raporunuzu oluşturabilirsiniz.",
                },
            )
            return
        if quota_status["warnings"]:
            await session_manager.send_json_safe(
                session_id,
                {
                    "type": "quota_warning",
                    "session_id": session_id,
                    "warnings": quota_status["warnings"],
                    "usage": quota_status["usage"],
                },
            )
        async with ctx.lock:
            prof_u = dict(ctx.state.get("candidate_profile") or {})
            quota_service.record_turn(prof_u)
            ctx.state["candidate_profile"] = prof_u

        adaptive_snapshot = prof_prepared.get("adaptive_metrics")
        director_plan_snapshot = prepared_state.get("director_plan") or prof_prepared.get("last_director_plan")
        affect_brief_snapshot = get_live_affect_brief(prof_prepared)
        if isinstance(adaptive_snapshot, dict):
            await session_manager.send_json_safe(
                session_id,
                {
                    "type": "adaptive_progress_update",
                    "session_id": session_id,
                    "turn_id": turn_id,
                    "current_stage": current_stage,
                    "turn_count": next_turn_count,
                    "adaptive_metrics": adaptive_snapshot,
                    "director_plan": director_plan_snapshot,
                    "affect_brief": affect_brief_snapshot,
                },
            )

        english = prof_prepared.get("interview_language") == "en"
        if long_answer:
            system_prompt += (
                "\nAcknowledge one detail from the answer briefly and move to a single follow-up."
                if english else
                "\nYanıttaki bir ayrıntıya kısaca değinip tek takip sorusuna geç. Süreyi eleştirme."
            )
        abuse = _direct_abuse(user_text)
        terminal = abuse or current_stage in ("wrap_up", "completed")
        sentence_queue: asyncio.Queue[Optional[Tuple[int, str]]] = asyncio.Queue()

        async def _produce_sentences() -> None:
            sent_idx = 0
            try:
                if terminal:
                    if abuse:
                        farewell = ("I am ending this interview due to the insulting language." if english
                                    else "Hakaret içeren ifade nedeniyle görüşmeyi sonlandırıyorum.")
                    else:
                        farewell = ("Thank you for your time. This concludes our interview." if english
                                    else "Vakit ayırdığınız için teşekkür ederim. Görüşmeyi sonlandırıyorum.")
                    await sentence_queue.put((0, farewell))
                    return
                if voice:
                    sentences = _voice_sentences(
                        prepared_state, system_prompt, current_stage, ctx.cancel_event,
                        draft, turn_started_perf + VOICE_THINK_SECONDS,
                    )
                else:
                    sentences = stream_interviewer_sentences(
                        prepared_state=prepared_state, system_prompt=system_prompt,
                        next_stage=current_stage, cancel_event=ctx.cancel_event,
                    )
                async for sentence in sentences:
                    if ctx.cancel_event.is_set():
                        break
                    clean_sentence = (sentence or "").strip()
                    if clean_sentence:
                        await sentence_queue.put((sent_idx, clean_sentence))
                        sent_idx += 1
            finally:
                await sentence_queue.put(None)

        producer_task = asyncio.create_task(
            _produce_sentences(), name=f"llm-sentence-producer-{session_id}-{turn_id}"
        )

        sentences_received: List[str] = []
        all_word_timings: List[Dict[str, Any]] = []
        sync_source = "mock_tts"
        is_mock_stream = True
        heygen_has_live_stream = False
        liveavatar_active = liveavatar_service.has_active_session(session_id)
        resolved_voice_info = ctx.resolve_effective_voice_info()
        active_voice_id = resolved_voice_info["voice_id"]
        liveavatar_direct_pcm_sent = False
        liveavatar_client_pcm_bridge_used = False
        global_chunk_index = 0
        cumulative_word_offset = 0
        cumulative_time_offset_ms = 0
        ttfb_ms: Optional[int] = None

        while True:
            if ctx.raised_hand and not terminal:
                handing_over = True
                item = (len(sentences_received), "Please, go ahead." if english else "Buyurun, söz sizde.")
            else:
                item = await sentence_queue.get()
            if item is None or ctx.cancel_event.is_set():
                break

            sentence_idx, sentence_text = item
            terminal = terminal or _closing(sentence_text)
            if ctx.paced:
                if sentences_received:
                    turn_id = ctx.next_turn_id()
                ctx.playback_done.clear()
                ctx.is_client_playing_audio = True
                ctx.can_raise = not terminal and not handing_over
                cumulative_word_offset = cumulative_time_offset_ms = global_chunk_index = 0
                all_word_timings = []
                liveavatar_direct_pcm_sent = liveavatar_client_pcm_bridge_used = False
            sentences_received.append(sentence_text)
            full_text_so_far = sentence_text if ctx.paced else " ".join(sentences_received)
            ctx.current_turn_full_text = full_text_so_far
            sentence_words = sentence_text.split()
            all_words_so_far = full_text_so_far.split()
            word_weights_so_far = media_service.compute_word_weights(full_text_so_far)

            if sentence_idx == 0 or ctx.paced:
                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "interviewer_text_start",
                        "session_id": session_id,
                        "turn_id": turn_id,
                        "stage": current_stage,
                        "text": full_text_so_far,
                        "words": all_words_so_far,
                        "word_weights": word_weights_so_far,
                        "closing": terminal,
                        "handover": handing_over,
                        "streaming_sentences": True,
                        "liveavatar_active": liveavatar_active,
                        "voice_id": active_voice_id,
                        "voice_name": resolved_voice_info["voice_name"],
                        "voice_mode": resolved_voice_info["voice_mode"],
                        "turn_count": next_turn_count,
                        "adaptive_metrics": adaptive_snapshot,
                        "director_plan": director_plan_snapshot,
                    },
                )

                # LiveAvatar LITE aktifse doğrudan PCM WebSocket akışı kullanılır;
                # aksi halde yalnızca gerçekten başlatılmış legacy HeyGen WebRTC oturumu varsa çağrılır
                if liveavatar_active:
                    la_sess = liveavatar_service.get_session(session_id)
                    heygen_info = {
                        "status": "streaming_lite",
                        "provider": "liveavatar",
                        "session_id": la_sess.liveavatar_session_id if la_sess else session_id,
                        "avatar_id": la_sess.avatar_id if la_sess else "",
                        "mode": la_sess.mode if la_sess else "LITE",
                        "is_mock": False,
                    }
                    heygen_has_live_stream = True
                else:
                    legacy_heygen_sid = (ctx.state.get("candidate_profile") or {}).get(
                        "heygen_session_id"
                    )
                    if (
                        settings.has_heygen_key
                        and legacy_heygen_sid
                        and not str(legacy_heygen_sid).startswith("sim-heygen-")
                    ):
                        heygen_task = asyncio.create_task(
                            media_service.trigger_heygen_avatar_task(
                                session_id=str(legacy_heygen_sid),
                                text=sentence_text,
                                cancel_event=ctx.cancel_event,
                            ),
                            name=f"heygen-sync-{session_id}-{turn_id}",
                        )
                        heygen_info = await heygen_task
                        heygen_task = None
                        heygen_has_live_stream = not bool(heygen_info.get("is_mock", True))
                    else:
                        heygen_info = {
                            "status": "local_svg_lip_sync",
                            "provider": "local_svg",
                            "session_id": session_id,
                            "is_mock": True,
                        }
                        heygen_has_live_stream = False

                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "avatar_stream_sync",
                        "session_id": session_id,
                        "turn_id": turn_id,
                        "heygen": heygen_info,
                        "heygen_has_live_stream": heygen_has_live_stream,
                        "liveavatar_active": liveavatar_active,
                    },
                )
            else:
                # 2. ve sonraki cümleler geldikçe istemci zaman çizelgesini kesintisiz genişlet
                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "interviewer_text_append",
                        "session_id": session_id,
                        "turn_id": turn_id,
                        "sentence_index": sentence_idx,
                        "sentence_text": sentence_text,
                        "text": full_text_so_far,
                        "words": all_words_so_far,
                        "word_weights": word_weights_so_far,
                    },
                )
                if heygen_has_live_stream and not liveavatar_active:
                    legacy_heygen_sid = (ctx.state.get("candidate_profile") or {}).get(
                        "heygen_session_id"
                    )
                    if legacy_heygen_sid and not str(legacy_heygen_sid).startswith("sim-heygen-"):
                        heygen_task = asyncio.create_task(
                            media_service.trigger_heygen_avatar_task(
                                session_id=str(legacy_heygen_sid),
                                text=sentence_text,
                                cancel_event=ctx.cancel_event,
                            ),
                            name=f"heygen-sync-{session_id}-{turn_id}-s{sentence_idx}",
                        )
                        await heygen_task
                        heygen_task = None

            # Bu cümle için ElevenLabs zaman damgalı TTS akışını üret ve monotonik ofsetle birleştir
            sentence_max_end_ms = cumulative_time_offset_ms
            sentence_words_emitted = 0
            requested_tts_format = "pcm_24000" if liveavatar_active else "mp3_44100_128"
            tts_quota = quota_service.check_session_quota(
                ctx.state.get("candidate_profile") or {},
                turn_count=int(ctx.state.get("turn_count") or 0),
                adding_tts_chars=len(sentence_text),
            )
            if "max_tts_chars" in tts_quota["exceeded"]:
                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "quota_warning",
                        "session_id": session_id,
                        "warnings": ["max_tts_chars"],
                        "usage": tts_quota["usage"],
                        "detail": "TTS karakter kotası dolduğu için yanıt yalnızca metin olarak devam ediyor.",
                    },
                )
                continue
            async with ctx.lock:
                prof_tts = dict(ctx.state.get("candidate_profile") or {})
                quota_service.record_tts_chars(prof_tts, len(sentence_text))
                ctx.state["candidate_profile"] = prof_tts

            async for tts_chunk in media_service.stream_tts_with_sync(
                text=sentence_text,
                voice_id=active_voice_id,
                cancel_event=ctx.cancel_event,
                output_format=requested_tts_format,
                language=(ctx.state.get("candidate_profile") or {}).get("interview_language", "tr"),
            ):
                if ctx.cancel_event.is_set():
                    break

                if ttfb_ms is None:
                    ttfb_ms = int(round((time.perf_counter() - turn_started_perf) * 1000))
                    observability.last_ttfb = ttfb_ms
                    logger.info("tts", extra={"event": "tts_first_byte", "latency_ms": ttfb_ms})

                sync_source = tts_chunk.sync_source
                is_mock_stream = tts_chunk.is_mock

                adjusted_timings: List[Dict[str, Any]] = []
                for wt in tts_chunk.word_timings:
                    adj_start = int(wt["start_ms"]) + cumulative_time_offset_ms
                    adj_end = int(wt["end_ms"]) + cumulative_time_offset_ms
                    adj_idx = int(wt["index"]) + cumulative_word_offset
                    adjusted = {
                        "index": adj_idx,
                        "word": wt["word"],
                        "start_ms": adj_start,
                        "end_ms": max(adj_start + 40, adj_end),
                    }
                    adjusted_timings.append(adjusted)
                    all_word_timings.append(adjusted)
                    sentence_max_end_ms = max(sentence_max_end_ms, adjusted["end_ms"])
                    sentence_words_emitted += 1

                # Kümülatif spoken_progress (önceki cümleler + bu cümlenin söylenen kısmı)
                prev_prefix = " ".join(sentences_received[:-1]).strip()
                chunk_progress = (tts_chunk.spoken_progress or "").strip()
                combined_progress = (
                    f"{prev_prefix} {chunk_progress}".strip()
                    if prev_prefix and chunk_progress
                    else (chunk_progress or prev_prefix)
                )
                if combined_progress and not ctx.client_spoken_text:
                    ctx.partial_spoken_text = combined_progress

                routed_to_liveavatar = False
                needs_client_pcm_bridge = False

                if liveavatar_active and not tts_chunk.is_mock:
                    if tts_chunk.mime_type.startswith("audio/pcm"):
                        if tts_chunk.audio_bytes:
                            sent_ok = await liveavatar_service.send_audio_chunk(
                                interview_session_id=session_id,
                                pcm_bytes=tts_chunk.audio_bytes,
                                event_id=turn_id,
                            )
                            if sent_ok:
                                liveavatar_direct_pcm_sent = True
                                routed_to_liveavatar = True
                        else:
                            routed_to_liveavatar = liveavatar_direct_pcm_sent
                    else:
                        # ElevenLabs MP3 fallback (ör. Free/Starter plan): tarayıcı Web Audio 24kHz PCM'e çevirip iletecek
                        needs_client_pcm_bridge = True
                        liveavatar_client_pcm_bridge_used = True

                audio_b64 = (
                    ""
                    if routed_to_liveavatar
                    else (
                        media_service.encode_audio_chunk_base64(tts_chunk.audio_bytes)
                        if tts_chunk.audio_bytes
                        else ""
                    )
                )

                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "tts_audio_chunk",
                        "session_id": session_id,
                        "turn_id": turn_id,
                        "sentence_index": sentence_idx,
                        "chunk_index": global_chunk_index,
                        "audio_base64": audio_b64,
                        "audio_mime_type": tts_chunk.mime_type,
                        "is_mock": tts_chunk.is_mock,
                        "sync_source": "liveavatar_pcm_sync" if routed_to_liveavatar else tts_chunk.sync_source,
                        "routed_to_liveavatar": routed_to_liveavatar,
                        "liveavatar_client_pcm_bridge": needs_client_pcm_bridge,
                        "word_timings": adjusted_timings,
                        "spoken_progress": combined_progress or ctx.partial_spoken_text,
                        "ttfb_ms": ttfb_ms if global_chunk_index == 0 else None,
                    },
                )
                global_chunk_index += 1

            # Sonraki cümle için kümülatif kelime ve zaman ofsetlerini ilerlet
            cumulative_word_offset += max(len(sentence_words), sentence_words_emitted)
            if sentence_max_end_ms > cumulative_time_offset_ms:
                cumulative_time_offset_ms = sentence_max_end_ms + 90
            else:
                sent_weights = media_service.compute_word_weights(sentence_text)
                est_sent_ms = sent_weights[-1]["estimated_end_ms"] if sent_weights else 600
                cumulative_time_offset_ms += est_sent_ms + 90

            if ctx.paced:
                if liveavatar_direct_pcm_sent:
                    await liveavatar_service.end_speak(interview_session_id=session_id, event_id=turn_id)
                await session_manager.send_json_safe(session_id, {
                    "type": "interviewer_sentence_complete", "turn_id": turn_id,
                    "text": sentence_text, "word_timings": all_word_timings,
                    "total_duration_ms": cumulative_time_offset_ms,
                    "routed_to_liveavatar": liveavatar_direct_pcm_sent,
                    "liveavatar_client_pcm_bridge": liveavatar_client_pcm_bridge_used,
                })
                try:
                    await asyncio.wait_for(ctx.playback_done.wait(), max(30, cumulative_time_offset_ms / 1000 + 15))
                except asyncio.TimeoutError:
                    if not terminal:
                        raise RuntimeError("Ses oynatma onayı alınamadı.")
                ctx.can_raise = ctx.is_client_playing_audio = False
            if terminal or handing_over:
                producer_task.cancel()
                await asyncio.gather(producer_task, return_exceptions=True)
                break

        if producer_task is not None and not producer_task.done():
            await producer_task
        producer_task = None

        if not ctx.cancel_event.is_set():
            if liveavatar_direct_pcm_sent and not ctx.paced:
                await liveavatar_service.end_speak(
                    interview_session_id=session_id,
                    event_id=turn_id,
                )

            full_response_text = " ".join(sentences_received).strip()
            final_words = full_response_text.split()
            final_word_weights = media_service.compute_word_weights(full_response_text)
            total_duration_ms = (
                all_word_timings[-1]["end_ms"]
                if all_word_timings
                else (final_word_weights[-1]["estimated_end_ms"] if final_word_weights else 0)
            )

            async with ctx.lock:
                prepared_state["candidate_profile"]["live_pressure"] = ctx.state["candidate_profile"].get("live_pressure", 2)
                ctx.state = finalize_interviewer_turn_state(
                    prepared_state=prepared_state,
                    full_response_text=full_response_text,
                    next_stage=current_stage,
                    turn_count=next_turn_count,
                )
                prof_tel = dict(ctx.state.get("candidate_profile") or {})
                tel_list = list(prof_tel.get("turn_telemetry") or [])
                adapt_snap = prof_tel.get("adaptive_metrics") or {}
                tel_list.append(
                    {
                        "turn_id": turn_id,
                        "turn_count": next_turn_count,
                        "stage": current_stage,
                        "ttfb_ms": ttfb_ms or 0,
                        "total_duration_ms": total_duration_ms,
                        "sentences_count": len(sentences_received),
                        "was_interrupted": False,
                        "hand_raised": handing_over,
                        "voice_name": resolved_voice_info["voice_name"],
                        "difficulty_level": adapt_snap.get("difficulty_level"),
                        "depth_score": adapt_snap.get("last_turn_depth_score"),
                        "tactical_move": (
                            director_plan_snapshot.get("tactical_move")
                            if isinstance(director_plan_snapshot, dict)
                            else None
                        ),
                        "scenario_type": (
                            director_plan_snapshot.get("scenario_type")
                            if isinstance(director_plan_snapshot, dict)
                            else None
                        ),
                    }
                )
                prof_tel["turn_telemetry"] = tel_list[-50:]
                ctx.state["candidate_profile"] = prof_tel
            ctx.current_turn_full_text = full_response_text

            # Oturum durumunu ve tur kaydını asenkron olarak veritabanı/arşive kaydet
            await session_manager.persist_session_snapshot(
                session_id=session_id,
                user_text=user_text,
                interviewer_text=full_response_text,
                was_interrupted=False,
                interrupted_partial=None,
            )

            await session_manager.send_json_safe(
                session_id,
                {
                    "played": ctx.paced,
                    "closing": terminal,
                    "type": "interviewer_turn_complete",
                    "session_id": session_id,
                    "turn_id": turn_id,
                    "stage": current_stage,
                    "text": full_response_text,
                    "words": final_words,
                    "sync_source": "liveavatar_pcm_sync" if liveavatar_direct_pcm_sent else sync_source,
                    "is_mock": is_mock_stream,
                    "routed_to_liveavatar": liveavatar_direct_pcm_sent,
                    "liveavatar_client_pcm_bridge": liveavatar_client_pcm_bridge_used,
                    "word_timings": all_word_timings,
                    "word_weights": final_word_weights,
                    "total_duration_ms": total_duration_ms,
                    "sentences_count": len(sentences_received),
                    "ttfb_ms": ttfb_ms or 0,
                    "voice_id": active_voice_id,
                    "voice_name": resolved_voice_info["voice_name"],
                    "voice_mode": resolved_voice_info["voice_mode"],
                },
            )

            if terminal:
                await asyncio.shield(_complete(ctx, "conduct" if abuse else "interview_finished"))
            elif ctx.paced:
                await session_manager.send_json_safe(session_id, {
                    "type": "floor_open", "turn_id": turn_id, "handover": handing_over,
                })

    except asyncio.CancelledError:
        if producer_task is not None and not producer_task.done():
            producer_task.cancel()
        if heygen_task is not None and not heygen_task.done():
            heygen_task.cancel()
        if terminal and ctx.state.get("current_stage") != "completed":
            await _complete(ctx, "closing_disconnected")
        raise
    except Exception as exc:
        if producer_task is not None and not producer_task.done():
            producer_task.cancel()
        if heygen_task is not None and not heygen_task.done():
            heygen_task.cancel()
        ctx.is_client_playing_audio = ctx.can_raise = False
        logger.exception("[Session %s] Yanıt akışı sırasında hata: %s", session_id, exc)
        if terminal:
            await _complete(ctx, "closing_error")
            return
        await session_manager.send_json_safe(
            session_id,
            {
                "type": "error",
                "session_id": session_id,
                "turn_id": turn_id,
                "detail": str(exc),
            },
        )


    finally:
        if draft is not None and not draft.done():
            draft.cancel()


@router.websocket("/ws/interview/{session_id}")
async def interview_websocket_endpoint(
    websocket: WebSocket,
    session_id: str,
) -> None:
    """Only accept candidate audio while the floor belongs to the candidate."""
    ctx = await session_manager.connect_websocket(session_id, websocket)
    if ctx is None:
        return
    preview = _SpeechPreview()
    ctx.paced = getattr(websocket, "query_params", {}).get("playback") == "sentence"
    ctx.raised_hand = ctx.can_raise = False
    interview_language = (ctx.state.get("candidate_profile") or {}).get("interview_language", "tr")
    speech = stt_stream_service.SpeechStream(
        lambda event: session_manager.send_json_safe(session_id, {**event, "turn_id": ctx.current_turn_id}),
        language=interview_language,
    )

    await session_manager.send_json_safe(
        session_id,
        {
            "type": "session_connected",
            "conversation_mode": ctx.state["candidate_profile"].get("conversation_mode", "standard"),
            "natural_voice": ctx.state["candidate_profile"].get("natural_voice"),
            "floor_turn": ctx.current_turn_id,
            "turn_count": ctx.state.get("turn_count", 0),
            "adaptive_metrics": (ctx.state.get("candidate_profile") or {}).get("adaptive_metrics"),
            "voice_config": ctx.resolve_effective_voice_info(),
            "time_budget": time_budget(ctx.state.get("candidate_profile") or {}),
            "interview_language": interview_language,
            "streaming_stt": stt_stream_service.enabled(),
            "session_id": session_id,
            "current_stage": ctx.state.get("current_stage", "introduction"),
        },
    )

    try:
        if ctx.state.get("current_stage") == "completed":
            await _complete(ctx, "resume_completed")
            return
        if ctx.state["candidate_profile"].get("conversation_mode") == "natural":
            await natural_interview.run_interview(ctx, websocket, _complete, _closing, _direct_abuse)
            return
        while True:
            message = await websocket.receive_json()
            if ctx.websocket is not websocket:
                break
            msg_type = message.get("type", "")
            if ctx.state.get("current_stage") == "completed":
                continue
            if msg_type == "speech_preview":
                if not session_manager.is_interviewer_speaking(session_id):
                    preview.update(ctx, message)
                continue
            if msg_type in {"end_interview", "candidate_input", "whiteboard_submission", "code_submission",
                            "live_pressure", "set_interview_config", "set_difficulty_config"}:
                preview.cancel()
            if msg_type == "raise_hand":
                if ctx.can_raise and message.get("turn_id") == ctx.current_turn_id:
                    ctx.raised_hand = True
                continue
            if msg_type in ("candidate_input", "whiteboard_submission", "audio_chunk", "code_submission"):
                if session_manager.is_interviewer_speaking(session_id):
                    continue
                if msg_type == "audio_chunk" and ctx.paced and message.get("turn_id") != ctx.current_turn_id:
                    continue
                if msg_type != "audio_chunk" or message.get("is_final"):
                    await speech.close()
            if msg_type == "stt_stream_stop":
                await speech.close()
                continue
            if msg_type == "audio_chunk" and message.get("streaming_stt"):
                try:
                    encoded = message.get("audio_base64", "")
                    pcm = base64.b64decode(encoded, validate=True) if len(encoded) <= 90000 else b""
                except (ValueError, TypeError):
                    pcm = b""
                await speech.feed(pcm, message.get("sample_rate"))
                continue
            if msg_type == "live_pressure":
                level = message.get("level")
                if type(level) is not int or not 1 <= level <= 5:
                    continue
                if level == 5 and message.get("opt_in") is not True:
                    continue
                async with ctx.lock:
                    ctx.state["candidate_profile"]["live_pressure"] = level
                await session_manager.send_json_safe(session_id, {"type":"live_pressure","level":level})
                continue
            if msg_type == "playback_state":
                if ctx.paced:
                    if not message.get("turn_id") or message["turn_id"] != ctx.current_turn_id:
                        continue
                    if message.get("status") == "ended":
                        ctx.playback_done.set()
                session_manager.update_client_playback_state(
                    session_id=session_id,
                    turn_id=message.get("turn_id"),
                    status=str(message.get("status") or ""),
                    playback_ms=message.get("playback_ms"),
                    spoken_text=message.get("spoken_text"),
                )

            elif msg_type in ("candidate_input", "whiteboard_submission"):
                user_text = str(message.get("text") or "").strip()
                if msg_type == "whiteboard_submission":
                    try:
                        summary = describe(message.get("diagram"))
                    except ValueError:
                        await session_manager.send_json_safe(session_id, {
                            "type": "error", "detail": "Geçersiz mimari bağlantısı veya bileşen."
                        })
                        continue
                    async with ctx.lock:
                        profile = dict(ctx.state.get("candidate_profile") or {})
                        profile["whiteboard"] = message["diagram"]
                        profile["architecture_summary"] = summary
                        profile.pop("evaluation_report", None)
                        ctx.state["candidate_profile"] = profile
                    user_text = "[SİSTEM TASARIMI] " + summary
                if not user_text:
                    continue

                event_id = message.get("event_id")
                if isinstance(event_id, str) and 0 < len(event_id) <= 100:
                    profile = ctx.state["candidate_profile"]
                    events = profile.get("live_events", [])
                    if event_id in events:
                        continue
                    profile["live_events"] = (events + [event_id])[-256:]

                await session_manager.start_response_task(session_id, _stream_interviewer_turn(ctx, user_text))

            elif msg_type == "audio_chunk":
                transcript = media_service.normalize_technical_transcript(
                    message.get("transcript") or ""
                )
                is_final = bool(message.get("is_final", False))
                rms_energy = float(message.get("rms_energy") or 0.0)
                audio_b64 = (message.get("audio_base64") or "").strip()
                mime_type = (message.get("mime_type") or "audio/webm").strip()
                use_server_stt = bool(message.get("use_server_stt", False))
                stt_result_meta: Optional[Dict[str, Any]] = None

                # Eğer is_final=True olup tarayıcı STT transcript göndermediyse veya use_server_stt=True ise
                # sunucu tarafı Whisper / Deepgram / Mock Fallback STT servisini çalıştır
                if audio_b64 and ((is_final and not transcript) or use_server_stt):
                    try:
                        clean_b64 = audio_b64.split(",", 1)[-1].strip()
                        raw_audio_bytes = base64.b64decode(clean_b64)
                    except Exception as exc:
                        logger.warning(
                            "[Session %s] audio_chunk base64 decode uyarısı: %s",
                            session_id,
                            exc,
                        )
                        raw_audio_bytes = b""

                    stt_result_meta = await media_service.transcribe_audio_stt(
                        audio_bytes=raw_audio_bytes,
                        mime_type=mime_type,
                        language=(ctx.state.get("candidate_profile") or {}).get("interview_language") or message.get("language"),
                        fallback_transcript=transcript or message.get("fallback_transcript"),
                        cancel_event=ctx.cancel_event,
                    )
                    stt_text = (stt_result_meta.get("text") or "").strip()
                    if stt_text:
                        transcript = stt_text

                if is_final and transcript:
                    async with ctx.lock:
                        prof_rms = dict(ctx.state.get("candidate_profile") or {})
                        prof_rms["last_turn_rms"] = round(rms_energy, 4)
                        ctx.state["candidate_profile"] = prof_rms
                    if stt_result_meta is not None:
                        await session_manager.send_json_safe(
                            session_id,
                            {
                                "type": "stt_transcript_result",
                                "session_id": session_id,
                                "transcript": transcript,
                                "provider": stt_result_meta.get("provider"),
                                "is_mock": stt_result_meta.get("is_mock", True),
                            },
                        )

                    long_answer = message.get("long_answer") is True
                    if long_answer:
                        preview.cancel()
                    draft = preview.take(ctx.current_turn_id, transcript)
                    await session_manager.start_response_task(
                        session_id, _stream_interviewer_turn(
                            ctx, transcript, long_answer=long_answer, voice=True, draft=draft,
                        )
                    )
                else:
                    await session_manager.send_json_safe(session_id, {"type": "audio_chunk_ack", "empty": True})

            elif msg_type == "code_submission":
                code_text = (message.get("code") or "").strip()
                language = (message.get("language") or "python").strip()
                notes = (message.get("notes") or "").strip()
                challenge_id = (message.get("challenge_id") or "").strip() or None
                should_run_tests = bool(message.get("run_tests", bool(challenge_id)))
                execution_result = message.get("execution_result")
                if not code_text:
                    continue

                if (
                    should_run_tests
                    and not isinstance(execution_result, dict)
                    and language.lower() in ("python", "py", "javascript", "js", "typescript", "ts")
                ):
                    execution_result = await execute_code_sandboxed(
                        code=code_text,
                        language=language,
                        challenge_id=challenge_id,
                    )
                    await session_manager.send_json_safe(
                        session_id,
                        {
                            "type": "code_execution_result",
                            "session_id": session_id,
                            **execution_result,
                        },
                    )

                submission = {
                    "language": language,
                    "code": code_text,
                    "notes": notes,
                    "challenge_id": challenge_id,
                    "line_count": len(code_text.splitlines()),
                    "execution_result": execution_result if isinstance(execution_result, dict) else None,
                }
                async with ctx.lock:
                    profile = dict(ctx.state.get("candidate_profile") or {})
                    history_list = list(profile.get("code_submissions") or [])
                    history_list.append(submission)
                    profile["latest_code_submission"] = submission
                    profile["code_submissions"] = history_list[-10:]
                    if isinstance(execution_result, dict):
                        profile["latest_code_execution"] = execution_result
                    ctx.state["candidate_profile"] = profile

                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "code_submission_ack",
                        "session_id": session_id,
                        "language": language,
                        "challenge_id": challenge_id,
                        "line_count": submission["line_count"],
                        "execution_summary": (
                            execution_result.get("summary")
                            if isinstance(execution_result, dict)
                            else None
                        ),
                    },
                )

                exec_summary_line = (
                    f"\n[SANDBOX TEST SONUCU]: {execution_result.get('summary')}"
                    if isinstance(execution_result, dict) and execution_result.get("summary")
                    else ""
                )
                code_prompt = (
                    f"[CANLI KOD GÖNDERİMİ - {language} | {submission['line_count']} satır]\n"
                    f"{code_text[:1500]}"
                    + (f"\nNot: {notes}" if notes else "")
                    + exec_summary_line
                )
                coro = _stream_interviewer_turn(
                    ctx=ctx,
                    user_text=code_prompt,
                )
                await session_manager.start_response_task(session_id, coro)

            elif msg_type == "liveavatar_pcm_push":
                # İstemci Web Audio köprüsünün MP3'ten dönüştürdüğü 24kHz 16-bit mono PCM verisini LiveAvatar'a ilet
                pcm_b64 = (message.get("audio_base64") or "").strip()
                ev_id = message.get("turn_id") or ctx.current_turn_id
                if ctx.paced and (ev_id != ctx.current_turn_id or not session_manager.is_interviewer_speaking(session_id)):
                    continue
                is_final_pcm = bool(message.get("is_final", False))
                pushed_bytes = 0
                if pcm_b64 and liveavatar_service.has_active_session(session_id):
                    try:
                        pcm_raw = base64.b64decode(pcm_b64)
                        pushed_bytes = len(pcm_raw)
                        if pcm_raw:
                            await liveavatar_service.send_audio_chunk(
                                interview_session_id=session_id,
                                pcm_bytes=pcm_raw,
                                event_id=ev_id,
                            )
                    except Exception as pcm_exc:
                        logger.warning(
                            "[Session %s] liveavatar_pcm_push decode hatası: %s",
                            session_id,
                            pcm_exc,
                        )
                if is_final_pcm and liveavatar_service.has_active_session(session_id):
                    await liveavatar_service.end_speak(
                        interview_session_id=session_id,
                        event_id=ev_id,
                    )
                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "liveavatar_pcm_ack",
                        "session_id": session_id,
                        "turn_id": ev_id,
                        "bytes_forwarded": pushed_bytes,
                        "is_final": is_final_pcm,
                    },
                )

            elif msg_type == "set_voice_config":
                req_avatar_id = message.get("avatar_id")
                req_avatar_name = message.get("avatar_name")
                req_avatar_gender = message.get("avatar_gender")
                if req_avatar_id and not (req_avatar_name or "").strip():
                    meta = liveavatar_service.get_avatar_metadata(
                        avatar_id=str(req_avatar_id),
                        fallback_name=req_avatar_name,
                        fallback_gender=req_avatar_gender,
                    )
                    req_avatar_name = meta["name"] or req_avatar_name
                    req_avatar_gender = meta["gender"] if meta["gender"] != "unknown" else req_avatar_gender

                async with ctx.lock:
                    resolved = ctx.apply_voice_config(
                        voice_mode=message.get("voice_mode"),
                        voice_id=message.get("voice_id"),
                        avatar_id=req_avatar_id,
                        avatar_name=req_avatar_name,
                        avatar_gender=req_avatar_gender,
                    )
                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "voice_config_updated",
                        "session_id": session_id,
                        **resolved,
                    },
                )

            elif msg_type == "set_interview_config":
                async with ctx.lock:
                    profile = dict(ctx.state.get("candidate_profile") or {})
                    preset = resolve_interview_preset(
                        message.get("interview_preset") or profile.get("interview_preset")
                    )
                    persona = resolve_interviewer_persona(
                        message.get("interviewer_persona") or profile.get("interviewer_persona")
                    )
                    profile["interview_preset"] = preset["id"]
                    profile["interview_preset_name"] = preset["name"]
                    profile["interviewer_persona"] = persona["id"]
                    profile["interviewer_persona_name"] = persona["name"]
                    ctx.state["candidate_profile"] = profile
                    if message.get("role_title") and str(message.get("role_title")).strip():
                        ctx.state["role_title"] = str(message.get("role_title")).strip()
                await session_manager.persist_session_snapshot(session_id=session_id)
                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "interview_config_updated",
                        "session_id": session_id,
                        "role_title": ctx.state.get("role_title", preset["default_role_title"]),
                        "interview_preset": preset["id"],
                        "interview_preset_name": preset["name"],
                        "interviewer_persona": persona["id"],
                        "interviewer_persona_name": persona["name"],
                        "persona_badge": persona["badge"],
                    },
                )

            elif msg_type == "set_difficulty_config":
                async with ctx.lock:
                    profile = dict(ctx.state.get("candidate_profile") or {})
                    updated = apply_manual_difficulty_config(
                        profile.get("adaptive_metrics"),
                        difficulty_mode=message.get("difficulty_mode"),
                        difficulty_level=message.get("difficulty_level"),
                        role_title=ctx.state.get("role_title"),
                        preset_id=profile.get("interview_preset"),
                        persona_id=profile.get("interviewer_persona"),
                        current_stage=ctx.state.get("current_stage", "introduction"),
                        turn_count=int(ctx.state.get("turn_count") or 0),
                    )
                    profile["adaptive_metrics"] = updated
                    ctx.state["candidate_profile"] = profile
                await session_manager.persist_session_snapshot(session_id=session_id)
                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "adaptive_progress_update",
                        "session_id": session_id,
                        "current_stage": ctx.state.get("current_stage", "introduction"),
                        "turn_count": int(ctx.state.get("turn_count") or 0),
                        "adaptive_metrics": updated,
                    },
                )

            elif msg_type == "end_interview":
                if session_manager.is_interviewer_speaking(session_id):
                    await session_manager.cancel_active_response(
                        session_id=session_id, reason="interview_ended"
                    )
                if ctx.state.get("current_stage") != "completed":
                    await _complete(ctx, "ws_end_interview")

            elif msg_type == "report_technical_issue":
                issue_type = str(message.get("issue_type") or "audio_video").strip()
                description = str(
                    message.get("description") or "Aday teknik sorun bildirdi."
                ).strip()
                profile_now = ctx.state.get("candidate_profile") or {}
                tech_res = await notification_service.notify_technical_issue(
                    session_id=session_id,
                    candidate_name=str(ctx.state.get("candidate_name") or "Aday"),
                    role_title=str(ctx.state.get("role_title") or "Senior Backend Developer"),
                    issue_type=issue_type,
                    description=description,
                    org_id=ctx.org_id or profile_now.get("org_id"),
                    device_info=message.get("device_info")
                    if isinstance(message.get("device_info"), dict)
                    else None,
                )
                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "technical_issue_ack",
                        "session_id": session_id,
                        "issue_type": issue_type,
                        "dispatched_notifications": tech_res.get("dispatched_count", 0),
                    },
                )

            elif msg_type == "affect_telemetry":
                async with ctx.lock:
                    prof_aff = dict(ctx.state.get("candidate_profile") or {})
                    updated_store = ingest_facial_telemetry(
                        prof_aff.get("affect_telemetry"),
                        message,
                        current_turn=int(ctx.state.get("turn_count") or 0),
                        current_stage=str(ctx.state.get("current_stage") or "introduction"),
                    )
                    prof_aff["affect_telemetry"] = updated_store
                    ctx.state["candidate_profile"] = prof_aff
                    latest_sample = updated_store.get("latest") or {}
                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "affect_telemetry_ack",
                        "session_id": session_id,
                        "dominant_emotion": latest_sample.get("dominant_emotion"),
                        "emotion_label_tr": latest_sample.get("emotion_label_tr"),
                        "confidence_score": latest_sample.get("confidence_score"),
                        "stress_score": latest_sample.get("stress_score"),
                        "eye_contact_pct": latest_sample.get("eye_contact_pct"),
                        "samples_total": updated_store.get("facial_samples_total", 0),
                    },
                )

            elif msg_type == "webrtc_signal":
                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "webrtc_signal_ack",
                        "session_id": session_id,
                        "signal_type": message.get("signal_type", "ice_or_sdp"),
                    },
                )

            elif msg_type == "ping":
                await session_manager.send_json_safe(
                    session_id, {"type": "pong", "session_id": session_id}
                )

            else:
                await session_manager.send_json_safe(
                    session_id,
                    {
                        "type": "warning",
                        "session_id": session_id,
                        "detail": f"Bilinmeyen mesaj tipi: {msg_type}",
                    },
                )

    except WebSocketDisconnect:
        logger.info("İstemci WebSocket bağlantısını kapattı: session_id=%s", session_id)
    except Exception as exc:
        logger.exception("WebSocket döngüsünde beklenmeyen hata: %s", exc)
    finally:
        preview.cancel()
        await speech.close()
        await session_manager.disconnect_websocket(session_id, websocket)
