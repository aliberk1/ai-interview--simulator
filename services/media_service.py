import asyncio
import base64
import logging
from typing import Any, AsyncGenerator, Dict, Optional
import httpx
from config import settings

logger = logging.getLogger(__name__)


class ExternalMediaService:
    """
    ElevenLabs (TTS ses sentezi) ve HeyGen (gerçek zamanlı video/avatar akışı)
    harici API'leri ile httpx.AsyncClient üzerinden haberleşen asenkron ve
    söz kesilebilir (interruptible) medya servisi.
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
        """
        resolved_voice_id = voice_id or settings.ELEVENLABS_VOICE_ID

        # API anahtarı yapılandırılmamışsa geliştirme/simülasyon akışı üretir
        if (
            not settings.ELEVENLABS_API_KEY
            or settings.ELEVENLABS_API_KEY == "your-elevenlabs-api-key-here"
        ):
            words = text.split()
            for word in words:
                if cancel_event and cancel_event.is_set():
                    logger.info("ElevenLabs simülasyon TTS akışı interrupt ile durduruldu.")
                    break
                await asyncio.sleep(0.06)
                yield f"AUDIO_PCM:{word}".encode("utf-8")
            return

        url = f"{settings.ELEVENLABS_BASE_URL}/text-to-speech/{resolved_voice_id}/stream"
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
                        yield chunk
        except asyncio.CancelledError:
            logger.info("ElevenLabs TTS görevi (Task) iptal edildi (CancelledError).")
            raise
        except httpx.HTTPError as exc:
            logger.error("ElevenLabs API hatası: %s", exc)
            raise

    async def trigger_heygen_avatar_task(
        self,
        session_id: str,
        text: str,
        cancel_event: Optional[asyncio.Event] = None,
    ) -> Dict[str, Any]:
        """
        HeyGen Streaming Avatar API'sine konuşma metnini iletir.
        Kullanıcı araya girdiğinde (`cancel_event`) isteği iptal eder.
        """
        if cancel_event and cancel_event.is_set():
            return {"status": "cancelled", "session_id": session_id}

        if (
            not settings.HEYGEN_API_KEY
            or settings.HEYGEN_API_KEY == "your-heygen-api-key-here"
        ):
            await asyncio.sleep(0.03)
            return {
                "status": "simulated",
                "provider": "heygen",
                "session_id": session_id,
                "avatar_id": settings.HEYGEN_AVATAR_ID,
                "task_text_preview": text[:60],
            }

        url = f"{settings.HEYGEN_BASE_URL}/streaming.task"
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
        except httpx.HTTPError as exc:
            logger.error("HeyGen API hatası: %s", exc)
            return {"status": "error", "detail": str(exc)}

    async def interrupt_heygen_avatar(self, heygen_session_id: str) -> Dict[str, Any]:
        """
        Mülakatçının sözü kesildiğinde HeyGen üzerindeki aktif video/avatar konuşmasını
        durdurmak için `streaming.interrupt` uç noktasını çağırır.
        """
        if (
            not settings.HEYGEN_API_KEY
            or settings.HEYGEN_API_KEY == "your-heygen-api-key-here"
        ):
            return {
                "status": "interrupted_simulated",
                "heygen_session_id": heygen_session_id,
            }

        url = f"{settings.HEYGEN_BASE_URL}/streaming.interrupt"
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
        except httpx.HTTPError as exc:
            logger.warning("HeyGen interrupt çağrısı başarısız oldu: %s", exc)
            return {"status": "error", "detail": str(exc)}

    @staticmethod
    def encode_audio_chunk_base64(chunk: bytes) -> str:
        """WebSocket JSON mesajlarında taşımak için ses baytlarını base64'e kodlar."""
        return base64.b64encode(chunk).decode("ascii")


media_service = ExternalMediaService()
