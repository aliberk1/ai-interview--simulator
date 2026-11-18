import asyncio
import base64
import logging
from typing import Any, AsyncGenerator, Dict, Optional
import httpx
from config import settings

logger = logging.getLogger(__name__)


class ExternalMediaService:
    """
    Deepgram Nova-2 & OpenAI Whisper (STT), ElevenLabs (TTS ses sentezi) ve
    HeyGen (gerçek zamanlı video/avatar akışı) harici API'leri ile
    httpx.AsyncClient üzerinden haberleşen asenkron ve söz kesilebilir (interruptible)
    medya servisi.
    Anahtarlar boş olduğunda veya harici API hata döndürdüğünde kesinlikle çökmez;
    otomatik olarak mock/fallback akışına geçer.
    Yerel model eğitimi veya XTTSv2/RVC içermez.
    """

    def __init__(self) -> None:
        self._client: Optional[httpx.AsyncClient] = None

    async def get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(30.0, connect=10.0)
            )
        return self._client

    async def close(self) -> None:
        """Paylaşılan httpx.AsyncClient bağlantısını kapatır."""
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    # =========================================================================
    # STT (Speech-to-Text): Deepgram Nova-2 & OpenAI Whisper & Mock Fallback
    # =========================================================================

    async def _transcribe_with_deepgram(
        self,
        audio_bytes: bytes,
        mime_type: str = "audio/webm",
        language: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Deepgram Nova-2 `/listen` REST API üzerinden asenkron STT dönüşümü yapar."""
        if not settings.has_deepgram_key or not audio_bytes:
            return None

        lang = (language or settings.DEEPGRAM_LANGUAGE or "tr").strip()
        base_url = settings.DEEPGRAM_BASE_URL.rstrip("/")
        url = (
            f"{base_url}/listen"
            f"?model={settings.DEEPGRAM_MODEL}"
            f"&language={lang}"
            f"&smart_format=true&punctuate=true"
        )
        headers = {
            "Authorization": f"Token {settings.DEEPGRAM_API_KEY}",
            "Content-Type": mime_type or "audio/webm",
        }

        client = await self.get_client()
        try:
            response = await client.post(url, headers=headers, content=audio_bytes)
            response.raise_for_status()
            data = response.json()
            channels = data.get("results", {}).get("channels", [])
            if channels:
                alternatives = channels[0].get("alternatives", [])
                if alternatives:
                    transcript = (alternatives[0].get("transcript") or "").strip()
                    confidence = float(alternatives[0].get("confidence") or 0.0)
                    return {
                        "text": transcript,
                        "confidence": round(confidence, 4),
                        "provider": "deepgram",
                        "model": settings.DEEPGRAM_MODEL,
                        "language": lang,
                        "is_mock": False,
                    }
        except asyncio.CancelledError:
            logger.info("Deepgram STT isteği iptal edildi (CancelledError).")
            raise
        except Exception as exc:
            logger.warning(
                "Deepgram Nova-2 STT çağrısı başarısız oldu, fallback STT'ye geçiliyor: %s",
                exc,
            )
        return None

    async def _transcribe_with_whisper(
        self,
        audio_bytes: bytes,
        mime_type: str = "audio/webm",
        language: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """OpenAI Whisper `/audio/transcriptions` REST API üzerinden asenkron STT dönüşümü yapar."""
        if not settings.has_openai_key or not audio_bytes:
            return None

        lang = (language or settings.STT_LANGUAGE or "tr").strip()
        ext = "webm"
        if "wav" in (mime_type or "").lower():
            ext = "wav"
        elif "mp3" in (mime_type or "").lower() or "mpeg" in (mime_type or "").lower():
            ext = "mp3"
        elif "ogg" in (mime_type or "").lower():
            ext = "ogg"
        elif "mp4" in (mime_type or "").lower() or "m4a" in (mime_type or "").lower():
            ext = "m4a"

        url = f"{settings.OPENAI_BASE_URL.rstrip('/')}/audio/transcriptions"
        headers = {
            "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
        }
        files = {
            "file": (f"speech.{ext}", audio_bytes, mime_type or "audio/webm"),
        }
        form_data = {
            "model": settings.OPENAI_WHISPER_MODEL,
            "language": lang,
        }

        client = await self.get_client()
        try:
            response = await client.post(
                url, headers=headers, data=form_data, files=files
            )
            response.raise_for_status()
            data = response.json()
            transcript = (data.get("text") or "").strip()
            return {
                "text": transcript,
                "confidence": 1.0 if transcript else 0.0,
                "provider": "openai_whisper",
                "model": settings.OPENAI_WHISPER_MODEL,
                "language": lang,
                "is_mock": False,
            }
        except asyncio.CancelledError:
            logger.info("OpenAI Whisper STT isteği iptal edildi (CancelledError).")
            raise
        except Exception as exc:
            logger.warning(
                "OpenAI Whisper STT çağrısı başarısız oldu, fallback STT'ye geçiliyor: %s",
                exc,
            )
        return None

    async def transcribe_audio_stt(
        self,
        audio_bytes: bytes,
        mime_type: str = "audio/webm",
        language: Optional[str] = None,
        fallback_transcript: Optional[str] = None,
        cancel_event: Optional[asyncio.Event] = None,
    ) -> Dict[str, Any]:
        """
        Gelen ses baytlarını yapılandırılan STT sağlayıcısı (Deepgram Nova-2 veya OpenAI Whisper)
        ile metne dönüştürür.
        Anahtarlar boşsa veya harici API hata verirse kesinlikle exception fırlatmaz;
        güvenli mock/fallback sonucu döndürür.
        """
        if cancel_event and cancel_event.is_set():
            return {
                "text": (fallback_transcript or "").strip(),
                "confidence": 0.0,
                "provider": "cancelled",
                "is_mock": True,
            }

        provider = (settings.STT_PROVIDER or "deepgram").lower().strip()
        lang = (language or settings.STT_LANGUAGE or "tr").strip()

        if provider != "mock" and audio_bytes:
            # 1. Öncelik: Deepgram Nova-2
            if provider == "deepgram" and settings.has_deepgram_key:
                res = await self._transcribe_with_deepgram(
                    audio_bytes=audio_bytes,
                    mime_type=mime_type,
                    language=lang,
                )
                if res is not None:
                    return res
                # Deepgram hata verdiyse ve OpenAI anahtarı varsa Whisper yedek olarak denenir
                if settings.has_openai_key:
                    whisper_res = await self._transcribe_with_whisper(
                        audio_bytes=audio_bytes,
                        mime_type=mime_type,
                        language=lang,
                    )
                    if whisper_res is not None:
                        return whisper_res

            # 2. Öncelik: OpenAI Whisper (provider=="whisper" veya Deepgram anahtarı olmayıp OpenAI anahtarı varsa)
            elif (provider == "whisper" and settings.has_openai_key) or (
                not settings.has_deepgram_key and settings.has_openai_key
            ):
                whisper_res = await self._transcribe_with_whisper(
                    audio_bytes=audio_bytes,
                    mime_type=mime_type,
                    language=lang,
                )
                if whisper_res is not None:
                    return whisper_res
                if settings.has_deepgram_key:
                    dg_res = await self._transcribe_with_deepgram(
                        audio_bytes=audio_bytes,
                        mime_type=mime_type,
                        language=lang,
                    )
                    if dg_res is not None:
                        return dg_res

        # 3. Güvenli Mock / Fallback STT
        clean_fallback = (fallback_transcript or "").strip()
        return {
            "text": clean_fallback,
            "confidence": 1.0 if clean_fallback else 0.0,
            "provider": "mock_fallback",
            "model": "mock-stt-v1",
            "language": lang,
            "bytes_processed": len(audio_bytes) if audio_bytes else 0,
            "is_mock": True,
        }

    # =========================================================================
    # TTS (Text-to-Speech): ElevenLabs Streaming & Güvenli Mock Fallback
    # =========================================================================

    async def _stream_mock_tts(
        self,
        text: str,
        cancel_event: Optional[asyncio.Event] = None,
    ) -> AsyncGenerator[bytes, None]:
        """
        ElevenLabs API anahtarı boş olduğunda veya API hatası oluştuğunda devreye giren
        söz kesilebilir (interruptible) kelime bazlı sahte (mock) TTS ses akışı.
        """
        words = (text or "").split()
        for word in words:
            if cancel_event and cancel_event.is_set():
                logger.info("ElevenLabs simülasyon TTS akışı interrupt ile durduruldu.")
                break
            await asyncio.sleep(0.06)
            yield f"AUDIO_PCM:{word}".encode("utf-8")

    async def stream_elevenlabs_tts(
        self,
        text: str,
        voice_id: Optional[str] = None,
        cancel_event: Optional[asyncio.Event] = None,
    ) -> AsyncGenerator[bytes, None]:
        """
        ElevenLabs Streaming TTS API üzerinden metni ses paketlerine (chunk) dönüştürür.
        `cancel_event` tetiklendiğinde veya `asyncio.CancelledError` geldiğinde
        HTTP akışı anında kesilir (interruptible).
        Anahtar boşsa veya API hata döndürürse (`httpx.HTTPError` vb.) asla çökmez;
        otomatik olarak `_stream_mock_tts` akışına düşer.
        """
        resolved_voice_id = voice_id or settings.ELEVENLABS_VOICE_ID
        provider = (settings.TTS_PROVIDER or "elevenlabs").lower().strip()

        if provider == "mock" or not settings.has_elevenlabs_key:
            async for mock_chunk in self._stream_mock_tts(
                text=text, cancel_event=cancel_event
            ):
                yield mock_chunk
            return

        url = f"{settings.ELEVENLABS_BASE_URL.rstrip('/')}/text-to-speech/{resolved_voice_id}/stream"
        headers = {
            "xi-api-key": settings.ELEVENLABS_API_KEY,
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
        }
        payload = {
            "text": text,
            "model_id": settings.ELEVENLABS_MODEL_ID,
            "voice_settings": {
                "stability": 0.5,
                "similarity_boost": 0.75,
            },
        }

        client = await self.get_client()
        yielded_any = False
        try:
            async with client.stream(
                "POST", url, headers=headers, json=payload
            ) as response:
                response.raise_for_status()
                async for chunk in response.aiter_bytes(chunk_size=4096):
                    if cancel_event and cancel_event.is_set():
                        logger.info("ElevenLabs HTTP TTS akışı kullanıcı tarafından kesildi.")
                        break
                    if chunk:
                        yielded_any = True
                        yield chunk
        except asyncio.CancelledError:
            logger.info("ElevenLabs TTS görevi (Task) iptal edildi (CancelledError).")
            raise
        except Exception as exc:
            logger.warning(
                "ElevenLabs API hatası (%s), otomatik olarak mock TTS fallback akışına geçiliyor.",
                exc,
            )
            if not yielded_any and not (cancel_event and cancel_event.is_set()):
                async for mock_chunk in self._stream_mock_tts(
                    text=text, cancel_event=cancel_event
                ):
                    yield mock_chunk

    # =========================================================================
    # Avatar / Video Stream: HeyGen & Güvenli Mock Fallback
    # =========================================================================

    async def trigger_heygen_avatar_task(
        self,
        session_id: str,
        text: str,
        cancel_event: Optional[asyncio.Event] = None,
    ) -> Dict[str, Any]:
        """
        HeyGen Streaming Avatar API'sine konuşma metnini iletir.
        Kullanıcı araya girdiğinde (`cancel_event`) isteği iptal eder.
        Anahtar boşsa veya API hata döndürürse simulated/fallback yanıt döndürür.
        """
        if cancel_event and cancel_event.is_set():
            return {"status": "cancelled", "session_id": session_id}

        if not settings.has_heygen_key:
            await asyncio.sleep(0.03)
            return {
                "status": "simulated",
                "provider": "heygen",
                "session_id": session_id,
                "avatar_id": settings.HEYGEN_AVATAR_ID,
                "task_text_preview": text[:60],
                "is_mock": True,
            }

        url = f"{settings.HEYGEN_BASE_URL.rstrip('/')}/streaming.task"
        headers = {
            "X-Api-Key": settings.HEYGEN_API_KEY,
            "Content-Type": "application/json",
        }
        payload = {
            "session_id": session_id,
            "text": text,
            "task_type": "repeat",
        }

        client = await self.get_client()
        try:
            response = await client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            return response.json()
        except asyncio.CancelledError:
            logger.info("HeyGen avatar görevi iptal edildi (session=%s).", session_id)
            raise
        except Exception as exc:
            logger.warning(
                "HeyGen API hatası (%s), simulated avatar fallback yanıtı döndürülüyor.",
                exc,
            )
            return {
                "status": "simulated",
                "provider": "heygen_fallback",
                "session_id": session_id,
                "avatar_id": settings.HEYGEN_AVATAR_ID,
                "task_text_preview": text[:60],
                "fallback_reason": str(exc),
                "is_mock": True,
            }

    async def interrupt_heygen_avatar(self, heygen_session_id: str) -> Dict[str, Any]:
        """
        Mülakatçının sözü kesildiğinde HeyGen üzerindeki aktif video/avatar konuşmasını
        durdurmak için `streaming.interrupt` uç noktasını çağırır.
        """
        if not settings.has_heygen_key:
            return {
                "status": "interrupted_simulated",
                "heygen_session_id": heygen_session_id,
                "is_mock": True,
            }

        url = f"{settings.HEYGEN_BASE_URL.rstrip('/')}/streaming.interrupt"
        headers = {
            "X-Api-Key": settings.HEYGEN_API_KEY,
            "Content-Type": "application/json",
        }
        payload = {"session_id": heygen_session_id}

        client = await self.get_client()
        try:
            response = await client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            return response.json()
        except Exception as exc:
            logger.warning("HeyGen interrupt çağrısı başarısız oldu (fallback): %s", exc)
            return {
                "status": "interrupted_simulated",
                "heygen_session_id": heygen_session_id,
                "detail": str(exc),
                "is_mock": True,
            }

    @staticmethod
    def encode_audio_chunk_base64(chunk: bytes) -> str:
        """WebSocket JSON mesajlarında taşımak için ses baytlarını base64'e kodlar."""
        return base64.b64encode(chunk).decode("ascii")


media_service = ExternalMediaService()
