import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, Optional
from fastapi import WebSocket
from agents.state import InterviewState, create_initial_state
from services.media_service import media_service

logger = logging.getLogger(__name__)


@dataclass
class ActiveSessionContext:
    """Tek bir mülakat oturumunun gerçek zamanlı WebSocket, LangGraph ve görev durumu."""

    session_id: str
    websocket: Optional[WebSocket] = None
    state: InterviewState = field(default_factory=dict)
    active_response_task: Optional[asyncio.Task[Any]] = None
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    partial_spoken_text: str = ""
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class ConnectionSessionManager:
    """
    WebRTC/WebSocket bağlantılarını, LangGraph oturum durumlarını ve aktif
    yanıt/TTS akış görevlerini (`asyncio.Task`) yöneten asenkron sınıf.
    Kullanıcı mülakatçının sözünü kestiğinde (`interrupt`) aktif görevi anında iptal eder.
    """

    def __init__(self) -> None:
        self._sessions: Dict[str, ActiveSessionContext] = {}
        self._global_lock = asyncio.Lock()

    async def get_or_create_session(
        self,
        session_id: str,
        candidate_name: str = "Aday",
        role_title: str = "Senior Backend Developer",
        candidate_profile: Optional[Dict[str, Any]] = None,
    ) -> ActiveSessionContext:
        async with self._global_lock:
            if session_id not in self._sessions:
                initial_state = create_initial_state(
                    session_id=session_id,
                    candidate_name=candidate_name,
                    role_title=role_title,
                    candidate_profile=candidate_profile,
                )
                self._sessions[session_id] = ActiveSessionContext(
                    session_id=session_id,
                    state=initial_state,
                )
            return self._sessions[session_id]

    async def connect_websocket(
        self, session_id: str, websocket: WebSocket
    ) -> ActiveSessionContext:
        await websocket.accept()
        ctx = await self.get_or_create_session(session_id)
        ctx.websocket = websocket
        logger.info("WebSocket bağlantısı kabul edildi: session_id=%s", session_id)
        return ctx

    async def disconnect_websocket(self, session_id: str) -> None:
        await self.cancel_active_response(session_id, reason="websocket_disconnected")
        async with self._global_lock:
            ctx = self._sessions.get(session_id)
            if ctx is not None:
                ctx.websocket = None
        logger.info("WebSocket bağlantısı kapatıldı: session_id=%s", session_id)

    async def cancel_active_response(
        self, session_id: str, reason: str = "user_barge_in"
    ) -> Optional[str]:
        """
        Çalışmakta olan LLM / ElevenLabs TTS / HeyGen yanıt görevini (`asyncio.Task`)
        anında iptal eder ve o ana kadar söylenmiş kısmi metni döndürür.
        """
        ctx = self._sessions.get(session_id)
        if ctx is None:
            return None

        ctx.cancel_event.set()
        partial_text = ctx.partial_spoken_text

        task = ctx.active_response_task
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                logger.info(
                    "[Session %s] Aktif mülakatçı yanıt görevi iptal edildi (sebep=%s).",
                    session_id,
                    reason,
                )
            except Exception as exc:
                logger.warning(
                    "[Session %s] Görev iptali sırasında beklenmeyen hata: %s",
                    session_id,
                    exc,
                )
            finally:
                ctx.active_response_task = None

        # HeyGen üzerindeki aktif avatar konuşmasını da asenkron olarak kes
        await media_service.interrupt_heygen_avatar(session_id)

        effective_partial = (
            partial_text
            or ctx.state.get("interrupted_partial_response")
            or ctx.state.get("last_interviewer_response")
            or ""
        )
        if reason != "new_turn_started":
            ctx.state["is_interrupted"] = True
            if effective_partial:
                ctx.state["interrupted_partial_response"] = effective_partial

        return effective_partial or None

    async def start_response_task(
        self,
        session_id: str,
        coro: Any,
    ) -> asyncio.Task[Any]:
        """
        Önceki yanıt görevini (varsa) iptal eder, `cancel_event` bayrağını sıfırlar
        ve yeni yanıt akışını arka planda izlenen bir `asyncio.Task` olarak başlatır.
        """
        await self.cancel_active_response(session_id, reason="new_turn_started")
        ctx = await self.get_or_create_session(session_id)
        ctx.cancel_event.clear()
        ctx.partial_spoken_text = ""

        task = asyncio.create_task(coro, name=f"interview-response-{session_id}")
        ctx.active_response_task = task
        return task

    async def send_json_safe(
        self, session_id: str, payload: Dict[str, Any]
    ) -> bool:
        """Aktif WebSocket bağlantısına güvenli bir şekilde JSON mesajı gönderir."""
        ctx = self._sessions.get(session_id)
        if ctx is None or ctx.websocket is None:
            return False
        try:
            await ctx.websocket.send_json(payload)
            return True
        except Exception as exc:
            logger.warning(
                "[Session %s] WebSocket mesaj gönderimi başarısız: %s",
                session_id,
                exc,
            )
            return False


session_manager = ConnectionSessionManager()
