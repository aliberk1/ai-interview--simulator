import asyncio
import hashlib
import secrets
from datetime import datetime, timezone
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional
from fastapi import WebSocket, WebSocketDisconnect
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage
from sqlalchemy import desc, select
from agents.state import InterviewState, create_initial_state
from config import settings
from db.models import InterviewSession, InterviewTurn
from db.session import AsyncSessionLocal, is_db_online
from services.liveavatar_service import liveavatar_service
from services.media_service import (
    infer_avatar_gender,
    media_service,
    resolve_voice_id_for_avatar,
)

logger = logging.getLogger(__name__)


def serialize_langgraph_messages(messages: List[AnyMessage]) -> List[Dict[str, str]]:
    """LangChain mesaj nesnelerini JSON-güvenli listeye dönüştürür."""
    out: List[Dict[str, str]] = []
    for msg in messages or []:
        content = (msg.content if isinstance(msg.content, str) else str(msg.content)).strip()
        if not content:
            continue
        if isinstance(msg, HumanMessage):
            role = "candidate"
        elif isinstance(msg, AIMessage):
            role = "interviewer"
        else:
            role = "system"
        out.append({"role": role, "content": content})
    return out


def deserialize_langgraph_messages(serialized: List[Dict[str, Any]]) -> List[AnyMessage]:
    """JSON olarak saklanan mesajları tekrar LangGraph mesaj listesine çevirir."""
    out: List[AnyMessage] = []
    for item in serialized or []:
        role = (item.get("role") or "").lower().strip()
        content = str(item.get("content") or "").strip()
        if not content:
            continue
        if role == "candidate":
            out.append(HumanMessage(content=content))
        elif role == "interviewer":
            out.append(AIMessage(content=content))
        else:
            out.append(SystemMessage(content=content))
    return out


@dataclass
class ActiveSessionContext:
    """Tek bir mülakat oturumunun gerçek zamanlı WebSocket, LangGraph, görev ve A/V/T senkronizasyon durumu."""

    session_id: str
    org_id: Optional[str] = None
    websocket: Optional[WebSocket] = None
    state: InterviewState = field(default_factory=dict)
    active_response_task: Optional[asyncio.Task[Any]] = None
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    partial_spoken_text: str = ""
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    connection_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    # A/V/T (Ses - Görüntü - Yazı) Senkronizasyon & İstemci Oynatma Saati Durumu
    simli_retry_at: float = 0.0
    paced: bool = False
    raised_hand: bool = False
    can_raise: bool = False
    playback_done: asyncio.Event = field(default_factory=asyncio.Event)
    completion_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    turn_counter: int = 0
    current_turn_id: Optional[str] = None
    current_turn_full_text: str = ""
    is_client_playing_audio: bool = False
    client_playback_ms: int = 0
    client_spoken_text: str = ""

    # Otomatik Avatar ↔ ElevenLabs Ses Eşleştirme ve Canlı Ses Seçimi Durumu
    voice_mode: str = "auto"  # "auto" | "manual"
    selected_voice_id: Optional[str] = None
    active_avatar_id: str = ""
    active_avatar_name: str = ""
    active_avatar_gender: str = "unknown"
    last_activity_at: float = field(default_factory=time.monotonic)

    def touch(self, now: Optional[float] = None) -> None:
        self.last_activity_at = time.monotonic() if now is None else float(now)

    def apply_voice_config(
        self,
        voice_mode: Optional[str] = None,
        voice_id: Optional[str] = None,
        avatar_id: Optional[str] = None,
        avatar_name: Optional[str] = None,
        avatar_gender: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Oturumun aktif avatar ve ElevenLabs ses tercihini günceller ve çözümlenen sesi döndürür."""
        if avatar_id is not None:
            self.active_avatar_id = (avatar_id or "").strip()
        if avatar_name is not None:
            self.active_avatar_name = (avatar_name or "").strip()
        if avatar_gender is not None and (avatar_gender or "").strip():
            self.active_avatar_gender = infer_avatar_gender(
                name=self.active_avatar_name,
                explicit_gender=(avatar_gender or "").strip(),
            )
        elif avatar_name is not None:
            self.active_avatar_gender = infer_avatar_gender(name=self.active_avatar_name)

        if voice_mode is not None:
            norm_mode = (voice_mode or "auto").strip().lower()
            self.voice_mode = "manual" if norm_mode == "manual" else "auto"
            if self.voice_mode == "auto":
                self.selected_voice_id = None

        if voice_id is not None:
            clean_vid = (voice_id or "").strip()
            if clean_vid.lower() in ("", "auto"):
                if voice_mode is None:
                    self.voice_mode = "auto"
                self.selected_voice_id = None
            else:
                self.selected_voice_id = clean_vid
                if voice_mode is None:
                    self.voice_mode = "manual"

        resolved = self.resolve_effective_voice_info()
        profile = dict(self.state.get("candidate_profile") or {})
        profile["voice_mode"] = resolved["voice_mode"]
        profile["voice_id"] = resolved["voice_id"]
        profile["voice_name"] = resolved["voice_name"]
        if self.active_avatar_id:
            profile["liveavatar_avatar_id"] = self.active_avatar_id
        if self.active_avatar_name:
            profile["liveavatar_avatar_name"] = self.active_avatar_name
        if resolved["avatar_gender"] != "unknown":
            profile["liveavatar_avatar_gender"] = resolved["avatar_gender"]
        self.state["candidate_profile"] = profile
        return resolved

    def resolve_effective_voice_info(self) -> Dict[str, Any]:
        """Aktif avatar cinsiyeti ve manuel tercihe göre kullanılacak ElevenLabs sesini çözümler."""
        la_sess = liveavatar_service.get_session(self.session_id)
        av_name = (
            self.active_avatar_name
            or (la_sess.avatar_name if la_sess else "")
            or str((self.state.get("candidate_profile") or {}).get("liveavatar_avatar_name") or "")
        )
        av_gender = (
            (self.active_avatar_gender if self.active_avatar_gender != "unknown" else "")
            or (la_sess.avatar_gender if la_sess and la_sess.avatar_gender != "unknown" else "")
            or str((self.state.get("candidate_profile") or {}).get("liveavatar_avatar_gender") or "")
        )
        resolved = resolve_voice_id_for_avatar(
            avatar_name=av_name,
            avatar_gender=av_gender,
            voice_mode=self.voice_mode,
            explicit_voice_id=self.selected_voice_id,
        )
        resolved["avatar_id"] = self.active_avatar_id or (la_sess.avatar_id if la_sess else "")
        resolved["avatar_name"] = av_name
        return resolved

    def next_turn_id(self) -> str:
        """Her mülakatçı yanıtı için monotonik ve benzersiz turn_id üretir."""
        self.turn_counter += 1
        self.current_turn_id = f"turn-{self.turn_counter}"
        self.current_turn_full_text = ""
        self.partial_spoken_text = ""
        self.is_client_playing_audio = False
        self.client_playback_ms = 0
        self.client_spoken_text = ""
        return self.current_turn_id


class RedisSessionBus:
    """Opsiyonel Redis oturum metadata ve cross-worker interrupt Pub/Sub soyutlaması."""

    CHANNEL = "interview:interrupts"
    KEY_PREFIX = "interview:session:"

    def __init__(
        self,
        redis_url: str = "",
        worker_id: Optional[str] = None,
        client: Any = None,
    ) -> None:
        self.redis_url = (redis_url or "").strip()
        self.worker_id = worker_id or uuid.uuid4().hex[:12]
        self._client = client
        self._listener_task: Optional[asyncio.Task[Any]] = None
        self._disabled = False

    @property
    def is_active(self) -> bool:
        return not self._disabled and (self._client is not None or bool(self.redis_url))

    def _get_client(self) -> Any:
        if self._disabled:
            return None
        if self._client is not None:
            return self._client
        if not self.redis_url:
            return None
        try:
            import redis.asyncio as aioredis  # type: ignore[import-not-found]

            self._client = aioredis.from_url(self.redis_url, decode_responses=True)
            return self._client
        except Exception as exc:
            logger.warning("Redis istemcisi başlatılamadı, in-memory fallback aktif: %s", exc)
            self._disabled = True
            return None

    async def set_session_meta(
        self, session_id: str, metadata: Dict[str, Any], ttl_seconds: int
    ) -> bool:
        client = self._get_client()
        if client is None:
            return False
        payload = json.dumps({**metadata, "worker_id": self.worker_id}, ensure_ascii=False)
        try:
            await client.set(f"{self.KEY_PREFIX}{session_id}", payload, ex=max(60, int(ttl_seconds)))
            return True
        except Exception as exc:
            logger.warning("Redis metadata yazma hatası (%s): %s", session_id, exc)
            return False

    async def get_session_meta(self, session_id: str) -> Optional[Dict[str, Any]]:
        client = self._get_client()
        if client is None:
            return None
        try:
            raw = await client.get(f"{self.KEY_PREFIX}{session_id}")
            if not raw:
                return None
            return json.loads(raw)
        except Exception as exc:
            logger.warning("Redis metadata okuma hatası (%s): %s", session_id, exc)
            return None

    async def delete_session_meta(self, session_id: str) -> None:
        client = self._get_client()
        if client is None:
            return
        try:
            await client.delete(f"{self.KEY_PREFIX}{session_id}")
        except Exception as exc:
            logger.warning("Redis metadata silme hatası (%s): %s", session_id, exc)

    async def publish_interrupt(
        self,
        session_id: str,
        reason: str = "session_closed",
        client_spoken_text: Optional[str] = None,
        playback_ms: Optional[int] = None,
    ) -> bool:
        client = self._get_client()
        if client is None:
            return False
        payload = json.dumps(
            {
                "worker_id": self.worker_id,
                "session_id": session_id,
                "reason": reason,
                "client_spoken_text": client_spoken_text,
                "playback_ms": playback_ms,
            },
            ensure_ascii=False,
        )
        try:
            await client.publish(self.CHANNEL, payload)
            return True
        except Exception as exc:
            logger.warning("Redis interrupt yayınlama hatası (%s): %s", session_id, exc)
            return False

    def start_listener(
        self, handler: Callable[[Dict[str, Any]], Awaitable[None]]
    ) -> Optional[asyncio.Task[Any]]:
        client = self._get_client()
        if client is None:
            return None
        if self._listener_task is not None and not self._listener_task.done():
            return self._listener_task

        async def _listen() -> None:
            pubsub = client.pubsub()
            try:
                await pubsub.subscribe(self.CHANNEL)
                async for message in pubsub.listen():
                    if not isinstance(message, dict) or message.get("type") != "message":
                        continue
                    raw = message.get("data")
                    if isinstance(raw, bytes):
                        raw = raw.decode("utf-8", errors="ignore")
                    if not isinstance(raw, str):
                        continue
                    try:
                        data = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(data, dict) or data.get("worker_id") == self.worker_id:
                        continue
                    await handler(data)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Redis Pub/Sub dinleyici durdu (fallback aktif): %s", exc)
            finally:
                try:
                    await pubsub.unsubscribe(self.CHANNEL)
                    await pubsub.close()
                except Exception:
                    pass

        self._listener_task = asyncio.create_task(_listen(), name=f"redis-bus-{self.worker_id}")
        return self._listener_task

    async def close(self) -> None:
        if self._listener_task is not None and not self._listener_task.done():
            self._listener_task.cancel()
            try:
                await self._listener_task
            except asyncio.CancelledError:
                pass
        self._listener_task = None
        if self._client is not None and hasattr(self._client, "aclose"):
            try:
                await self._client.aclose()
            except Exception:
                pass


class ConnectionSessionManager:
    """
    WebRTC/WebSocket bağlantılarını, LangGraph oturum durumlarını ve aktif
    yanıt/TTS akış görevlerini (`asyncio.Task`) yöneten asenkron sınıf.
    Kullanıcı mülakatçının sözünü kestiğinde (`interrupt`) aktif görevi anında iptal eder.
    """

    def __init__(self, redis_client: Any = None, redis_url: Optional[str] = None) -> None:
        self._sessions: Dict[str, ActiveSessionContext] = {}
        self._session_archive: Dict[str, Dict[str, Any]] = {}
        self._global_lock = asyncio.Lock()
        self.worker_id = uuid.uuid4().hex[:12]
        effective_redis_url = settings.REDIS_URL if redis_url is None else redis_url
        self.redis_bus = RedisSessionBus(
            redis_url=effective_redis_url,
            worker_id=self.worker_id,
            client=redis_client,
        )
        self._gc_task: Optional[asyncio.Task[Any]] = None

    async def get_or_create_session(
        self,
        session_id: str,
        candidate_name: str = "Aday",
        role_title: str = "Senior Backend Developer",
        candidate_profile: Optional[Dict[str, Any]] = None,
        org_id: Optional[str] = None,
    ) -> ActiveSessionContext:
        async with self._global_lock:
            prof = dict(candidate_profile or {})
            effective_org_id = (
                str(org_id).strip()
                if org_id
                else (str(prof.get("org_id")).strip() if prof.get("org_id") else None)
            )
            if effective_org_id:
                prof["org_id"] = effective_org_id
            if session_id not in self._sessions:
                prof["interview_language"] = "en" if prof.get("interview_language") == "en" else "tr"
                initial_state = create_initial_state(
                    session_id=session_id,
                    candidate_name=candidate_name,
                    role_title=role_title,
                    candidate_profile=prof or None,
                )
                ctx = ActiveSessionContext(
                    session_id=session_id,
                    org_id=effective_org_id,
                    state=initial_state,
                )
                if any(
                    k in prof
                    for k in (
                        "voice_mode",
                        "voice_id",
                        "liveavatar_avatar_id",
                        "liveavatar_avatar_name",
                        "liveavatar_avatar_gender",
                        "avatar_id",
                        "avatar_name",
                        "avatar_gender",
                    )
                ):
                    ctx.apply_voice_config(
                        voice_mode=prof.get("voice_mode"),
                        voice_id=prof.get("voice_id"),
                        avatar_id=prof.get("liveavatar_avatar_id") or prof.get("avatar_id"),
                        avatar_name=prof.get("liveavatar_avatar_name") or prof.get("avatar_name"),
                        avatar_gender=prof.get("liveavatar_avatar_gender") or prof.get("avatar_gender"),
                    )
                self._sessions[session_id] = ctx
            elif effective_org_id and not self._sessions[session_id].org_id:
                ctx = self._sessions[session_id]
                ctx.org_id = effective_org_id
                existing_prof = dict(ctx.state.get("candidate_profile") or {})
                existing_prof["org_id"] = effective_org_id
                ctx.state["candidate_profile"] = existing_prof
            ctx = self._sessions[session_id]
            ctx.touch()
            return ctx

    async def get_session_org_id(self, session_id: str) -> Optional[str]:
        """Oturumun bağlı olduğu organizasyon ID'sini (varsa) RAM, arşiv veya DB'den döndürür."""
        ctx = self._sessions.get(session_id)
        if ctx is not None:
            if ctx.org_id:
                return str(ctx.org_id)
            prof_org = (ctx.state.get("candidate_profile") or {}).get("org_id")
            if prof_org:
                return str(prof_org)

        archived = self._session_archive.get(session_id)
        if archived is not None:
            if archived.get("org_id"):
                return str(archived["org_id"])
            prof_org = (archived.get("candidate_profile") or {}).get("org_id")
            if prof_org:
                return str(prof_org)

        if is_db_online():
            try:
                session_uuid = uuid.UUID(session_id)
                async with AsyncSessionLocal() as db:
                    res = await db.execute(
                        select(InterviewSession.org_id).where(InterviewSession.id == session_uuid)
                    )
                    db_org_id = res.scalar_one_or_none()
                    if db_org_id is not None:
                        return str(db_org_id)
            except Exception:
                pass
        return None

    async def connect_websocket(
        self, session_id: str, websocket: WebSocket
    ) -> Optional[ActiveSessionContext]:
        await websocket.accept()
        if session_id not in self._sessions:
            await self.restore_session_history(session_id)
        ctx = await self.get_or_create_session(session_id)
        profile = ctx.state["candidate_profile"]
        if profile.get("conversation_mode") == "natural":
            await websocket.send_json({"type": "natural_auth_required"})
            try:
                auth = await asyncio.wait_for(websocket.receive_json(), timeout=8)
            except WebSocketDisconnect:
                return None
            except (asyncio.TimeoutError, ValueError):
                await websocket.close(code=4401)
                return None
            token = auth.get("token") if isinstance(auth, dict) else None
            if not isinstance(token, str) or auth.get("type") != "natural_auth" or not secrets.compare_digest(
                hashlib.sha256(token.encode()).hexdigest(), profile.get("deletion_digest") or ""
            ):
                await websocket.close(code=4403)
                return None
        async with ctx.connection_lock:
            previous = ctx.websocket
            if previous is not None and previous is not websocket:
                await self.cancel_active_response(session_id, reason="websocket_replaced")
                if liveavatar_service.get_session(session_id) is not None:
                    await liveavatar_service.stop_session(session_id)
                try:
                    await previous.close(code=4001)
                except RuntimeError:
                    pass
            ctx.turn_counter = max(ctx.turn_counter, int(ctx.state.get("turn_count") or 0))
            # A single answer may play several sentences, each with its own ID.
            # After a cold restore the logical answer count alone would reuse IDs.
            if not ctx.current_turn_id and ctx.turn_counter:
                history = (ctx.state.get("candidate_profile") or {}).get("turn_telemetry")
                if isinstance(history, list) and history and isinstance(history[-1], dict):
                    last_id = str(history[-1].get("turn_id", ""))
                    number = last_id.removeprefix("turn-")
                    if last_id.startswith("turn-") and number.isdecimal() and len(number) <= 12:
                        ctx.turn_counter = max(ctx.turn_counter, int(number))
                        ctx.current_turn_id = last_id
            ctx.websocket = websocket
            ctx.touch()
        await self._sync_redis_meta(ctx)
        logger.info("WebSocket bağlantısı kabul edildi: session_id=%s", session_id)
        return ctx

    async def disconnect_websocket(self, session_id: str, websocket: Optional[WebSocket] = None) -> None:
        ctx = self._sessions.get(session_id)
        if ctx is None:
            return
        async with ctx.connection_lock:
            if websocket is not None and ctx.websocket is not websocket:
                return
            ctx.websocket = None
            ctx.touch()
            try:
                await self.cancel_active_response(session_id, reason="websocket_disconnected")
            finally:
                if liveavatar_service.get_session(session_id) is not None:
                    await liveavatar_service.stop_session(session_id)
        await self._sync_redis_meta(ctx)
        logger.info("WebSocket bağlantısı kapatıldı: session_id=%s", session_id)

    def is_interviewer_speaking(self, session_id: str) -> bool:
        """
        Mülakatçının şu anda sunucuda akış üretip üretmediğini VEYA istemci tarayıcısında
        ses çalmaya devam edip etmediğini döndürür.
        (Sunucu MP3 paketlerini erken bitirse bile istemci sesi hâlâ çalıyorsa True döner.)
        """
        ctx = self._sessions.get(session_id)
        if ctx is None:
            return False
        server_streaming = (
            ctx.active_response_task is not None
            and not ctx.active_response_task.done()
        )
        return bool(server_streaming or ctx.is_client_playing_audio)

    def update_client_playback_state(
        self,
        session_id: str,
        turn_id: Optional[str],
        status: str,
        playback_ms: Optional[int] = None,
        spoken_text: Optional[str] = None,
    ) -> bool:
        """
        İstemciden (tarayıcı Master Audio Clock) gelen gerçek zamanlı oynatma durumunu işler.
        Eski (stale) `turn_id` paketlerini yok sayar.
        """
        ctx = self._sessions.get(session_id)
        if ctx is None:
            return False

        if turn_id and ctx.current_turn_id and turn_id != ctx.current_turn_id:
            logger.debug(
                "[Session %s] Eski turn_id (%s != %s) playback_state yok sayıldı.",
                session_id,
                turn_id,
                ctx.current_turn_id,
            )
            return False

        normalized_status = (status or "").lower().strip()
        if isinstance(playback_ms, (int, float)) and playback_ms >= 0:
            ctx.client_playback_ms = int(playback_ms)

        clean_spoken = (spoken_text or "").strip()
        if clean_spoken:
            ctx.client_spoken_text = clean_spoken
            ctx.partial_spoken_text = clean_spoken

        if normalized_status in ("playing", "progress", "started"):
            ctx.is_client_playing_audio = True
        elif normalized_status in ("ended", "completed", "interrupted", "stopped", "error"):
            ctx.is_client_playing_audio = False

        ctx.touch()
        return True

    async def cancel_active_response(
        self,
        session_id: str,
        reason: str = "session_closed",
        client_spoken_text: Optional[str] = None,
        playback_ms: Optional[int] = None,
        propagate: bool = True,
    ) -> Optional[str]:
        """
        Çalışmakta olan LLM / ElevenLabs TTS / HeyGen yanıt görevini (`asyncio.Task`)
        veya istemcide sürmekte olan ses oynatımını anında iptal eder ve adayın gerçekten
        duyduğu son kelimeye kadar olan kısmi metni döndürür.
        """
        if propagate and reason not in ("new_turn_started", "remote_interrupt", "gc_eviction"):
            await self.redis_bus.publish_interrupt(
                session_id=session_id,
                reason=reason,
                client_spoken_text=client_spoken_text,
                playback_ms=playback_ms,
            )

        ctx = self._sessions.get(session_id)
        if ctx is None:
            return None

        ctx.touch()
        ctx.cancel_event.set()
        ctx.is_client_playing_audio = False

        if isinstance(playback_ms, (int, float)) and playback_ms >= 0:
            ctx.client_playback_ms = int(playback_ms)

        clean_client_spoken = (client_spoken_text or "").strip()
        if clean_client_spoken:
            ctx.client_spoken_text = clean_client_spoken
            ctx.partial_spoken_text = clean_client_spoken

        # İstemcinin gerçek Master Audio Clock metni her zaman sunucu tamponundan daha doğrudur
        partial_text = clean_client_spoken or ctx.client_spoken_text or ctx.partial_spoken_text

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

        # LiveAvatar (LITE WS) veya gerçekten başlatılmış legacy HeyGen üzerindeki konuşmayı kes
        if liveavatar_service.has_active_session(session_id):
            await liveavatar_service.interrupt_avatar(session_id)
        else:
            legacy_heygen_sid = (ctx.state.get("candidate_profile") or {}).get("heygen_session_id")
            if (
                settings.has_heygen_key
                and legacy_heygen_sid
                and not str(legacy_heygen_sid).startswith("sim-heygen-")
            ):
                await media_service.interrupt_heygen_avatar(str(legacy_heygen_sid))

        effective_partial = (
            partial_text
            or ctx.state.get("interrupted_partial_response")
            or ctx.state.get("last_interviewer_response")
            or ""
        )
        if reason in ("manual_interrupt", "remote_interrupt"):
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
        Devam eden yanıt varsa ikinci yanıtı reddeder, `cancel_event` bayrağını sıfırlar
        ve yeni yanıt akışını arka planda izlenen bir `asyncio.Task` olarak başlatır.
        """
        if self.is_interviewer_speaking(session_id):
            coro.close()
            raise RuntimeError("Yanıt sürüyor")
        ctx = await self.get_or_create_session(session_id)
        ctx.touch()
        ctx.cancel_event.clear()
        ctx.partial_spoken_text = ""
        ctx.client_spoken_text = ""
        ctx.client_playback_ms = 0
        ctx.is_client_playing_audio = False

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
            ctx.touch()
            return True
        except Exception as exc:
            logger.warning(
                "[Session %s] WebSocket mesaj gönderimi başarısız: %s",
                session_id,
                exc,
            )
            return False

    # =========================================================================
    # VERİTABANI KALICILIĞI & GEÇMİŞ MÜLAKAT GERİ YÜKLEME (MİLESTONE 4)
    # =========================================================================

    def _build_snapshot_record(self, ctx: ActiveSessionContext) -> Dict[str, Any]:
        state = ctx.state
        profile = dict(state.get("candidate_profile") or {})
        serialized_msgs = serialize_langgraph_messages(list(state.get("messages", [])))
        eval_report = profile.get("evaluation_report")
        adaptive = profile.get("adaptive_metrics") or {}
        jd_gap = profile.get("jd_gap_analysis") or {}
        telemetry = list(profile.get("turn_telemetry") or [])
        ttfb_vals = [
            int(t["ttfb_ms"])
            for t in telemetry
            if isinstance(t.get("ttfb_ms"), (int, float)) and t["ttfb_ms"] > 0
        ]
        avg_ttfb_ms = int(round(sum(ttfb_vals) / len(ttfb_vals))) if ttfb_vals else 0
        effective_org_id = ctx.org_id or (
            str(profile.get("org_id")) if profile.get("org_id") else None
        )
        return {
            "session_id": ctx.session_id,
            "org_id": effective_org_id,
            "candidate_name": state.get("candidate_name", "Aday"),
            "role_title": state.get("role_title", "Senior Backend Developer"),
            "current_stage": state.get("current_stage", "introduction"),
            "turn_count": int(state.get("turn_count") or 0),
            "interruption_count": int(state.get("interruption_count") or 0),
            "last_interviewer_response": state.get("last_interviewer_response", ""),
            "candidate_profile": profile,
            "rag_context": list(state.get("rag_context") or []),
            "messages": serialized_msgs,
            "interview_preset": profile.get("interview_preset", "backend_senior"),
            "interviewer_persona": profile.get("interviewer_persona", "standard"),
            "final_difficulty_level": adaptive.get("difficulty_level", "mid"),
            "avg_depth_score": int(adaptive.get("avg_depth_score") or 0),
            "avg_ttfb_ms": avg_ttfb_ms,
            "jd_match_score": (
                int(jd_gap.get("match_score"))
                if isinstance(jd_gap, dict) and jd_gap.get("has_jd") and isinstance(jd_gap.get("match_score"), (int, float))
                else None
            ),
            "overall_score": eval_report.get("overall_score") if isinstance(eval_report, dict) else None,
            "hiring_recommendation": (
                eval_report.get("hiring_recommendation") if isinstance(eval_report, dict) else None
            ),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }

    async def persist_session_snapshot(
        self,
        session_id: str,
        user_text: Optional[str] = None,
        interviewer_text: Optional[str] = None,
        was_interrupted: bool = False,
        interrupted_partial: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Aktif oturumun durum özetini ve konuşma turlarını hem bellek arşivine
        hem de aktifse PostgreSQL (`interview_sessions` & `interview_turns`) tablosuna kaydeder.
        """
        ctx = self._sessions.get(session_id)
        if ctx is None:
            return {}

        record = self._build_snapshot_record(ctx)
        self._session_archive[session_id] = record

        if not is_db_online():
            return record

        try:
            session_uuid = uuid.UUID(session_id)
        except ValueError:
            return record

        try:
            async with AsyncSessionLocal() as db:
                stmt = select(InterviewSession).where(InterviewSession.id == session_uuid)
                res = await db.execute(stmt)
                db_session = res.scalar_one_or_none()

                snapshot_payload = {
                    "candidate_profile": record["candidate_profile"],
                    "turn_count": record["turn_count"],
                    "rag_context": record["rag_context"],
                    "messages": record["messages"],
                    "last_interviewer_response": record["last_interviewer_response"],
                }

                org_uuid: Optional[uuid.UUID] = None
                if record.get("org_id"):
                    try:
                        org_uuid = uuid.UUID(str(record["org_id"]))
                    except ValueError:
                        org_uuid = None

                if db_session is None:
                    db_session = InterviewSession(
                        id=session_uuid,
                        org_id=org_uuid,
                        candidate_name=record["candidate_name"],
                        role_title=record["role_title"],
                        current_stage=record["current_stage"],
                        interruption_count=record["interruption_count"],
                        state_snapshot=snapshot_payload,
                    )
                    db.add(db_session)
                    await db.flush()
                else:
                    if org_uuid is not None and db_session.org_id is None:
                        db_session.org_id = org_uuid
                    db_session.candidate_name = record["candidate_name"]
                    db_session.role_title = record["role_title"]
                    db_session.current_stage = record["current_stage"]
                    db_session.interruption_count = record["interruption_count"]
                    db_session.state_snapshot = snapshot_payload

                if record["current_stage"] == "completed":
                    db_session.is_active = False
                turn_idx = record["turn_count"]
                stage = record["current_stage"]
                if user_text and user_text.strip():
                    db.add(
                        InterviewTurn(
                            session_id=session_uuid,
                            turn_index=turn_idx,
                            role="candidate",
                            stage=stage,
                            content=user_text.strip(),
                            was_interrupted=was_interrupted,
                            interrupted_partial=interrupted_partial,
                        )
                    )
                if interviewer_text and interviewer_text.strip():
                    db.add(
                        InterviewTurn(
                            session_id=session_uuid,
                            turn_index=turn_idx,
                            role="interviewer",
                            stage=stage,
                            content=interviewer_text.strip(),
                            was_interrupted=False,
                        )
                    )
                await db.commit()
        except Exception as exc:
            logger.debug("[Session %s] DB kalıcılık kaydı atlandı (arşiv aktif): %s", session_id, exc)

        return record

    async def list_sessions(
        self,
        limit: int = 25,
        org_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Geçmiş ve aktif mülakat oturumlarını en yeniden eskiye sıralı döndürür (opsiyonel org_id izolasyonu)."""
        merged: Dict[str, Dict[str, Any]] = {}
        target_org = str(org_id).strip() if org_id else None

        # 1. PostgreSQL aktifse veritabanındaki son oturumları yükle
        if is_db_online():
            try:
                async with AsyncSessionLocal() as db:
                    stmt = select(InterviewSession)
                    if target_org:
                        stmt = stmt.where(InterviewSession.org_id == uuid.UUID(target_org))
                    else:
                        stmt = stmt.where(InterviewSession.org_id.is_(None))
                    stmt = stmt.order_by(desc(InterviewSession.updated_at)).limit(limit)
                    rows = (await db.execute(stmt)).scalars().all()
                    for row in rows:
                        snap = row.state_snapshot or {}
                        prof = snap.get("candidate_profile") or {}
                        rep = prof.get("evaluation_report") or snap.get("evaluation_report")
                        sid = str(row.id)
                        merged[sid] = {
                            "session_id": sid,
                            "org_id": str(row.org_id) if row.org_id else prof.get("org_id"),
                            "candidate_name": row.candidate_name,
                            "role_title": row.role_title,
                            "current_stage": row.current_stage,
                            "turn_count": int(snap.get("turn_count") or 0),
                            "interruption_count": int(row.interruption_count or 0),
                            "overall_score": rep.get("overall_score") if isinstance(rep, dict) else None,
                            "hiring_recommendation": (
                                rep.get("hiring_recommendation") if isinstance(rep, dict) else None
                            ),
                            "updated_at": row.updated_at.isoformat() if row.updated_at else "",
                        }
            except Exception as exc:
                logger.debug("DB oturum listesi alınamadı (bellek arşivi kullanılıyor): %s", exc)

        # 2. Bellek arşivi ve canlı oturumlarla birleştir
        for sid, rec in self._session_archive.items():
            rec_org = rec.get("org_id") or (rec.get("candidate_profile") or {}).get("org_id")
            if (str(rec_org) if rec_org else None) != target_org:
                continue
            merged[sid] = {
                "session_id": sid,
                "org_id": str(rec_org) if rec_org else None,
                "candidate_name": rec["candidate_name"],
                "role_title": rec["role_title"],
                "current_stage": rec["current_stage"],
                "turn_count": rec["turn_count"],
                "interruption_count": rec["interruption_count"],
                "interview_preset": rec.get("interview_preset", "backend_senior"),
                "interviewer_persona": rec.get("interviewer_persona", "standard"),
                "final_difficulty_level": rec.get("final_difficulty_level", "mid"),
                "avg_depth_score": rec.get("avg_depth_score", 0),
                "avg_ttfb_ms": rec.get("avg_ttfb_ms", 0),
                "jd_match_score": rec.get("jd_match_score"),
                "overall_score": rec.get("overall_score"),
                "hiring_recommendation": rec.get("hiring_recommendation"),
                "updated_at": rec.get("updated_at", ""),
            }

        for sid, ctx in self._sessions.items():
            rec = self._build_snapshot_record(ctx)
            rec_org = rec.get("org_id")
            if (str(rec_org) if rec_org else None) != target_org:
                continue
            merged[sid] = {
                "session_id": sid,
                "org_id": str(rec_org) if rec_org else None,
                "candidate_name": rec["candidate_name"],
                "role_title": rec["role_title"],
                "current_stage": rec["current_stage"],
                "turn_count": rec["turn_count"],
                "interruption_count": rec["interruption_count"],
                "interview_preset": rec.get("interview_preset", "backend_senior"),
                "interviewer_persona": rec.get("interviewer_persona", "standard"),
                "final_difficulty_level": rec.get("final_difficulty_level", "mid"),
                "avg_depth_score": rec.get("avg_depth_score", 0),
                "avg_ttfb_ms": rec.get("avg_ttfb_ms", 0),
                "jd_match_score": rec.get("jd_match_score"),
                "overall_score": rec.get("overall_score"),
                "hiring_recommendation": rec.get("hiring_recommendation"),
                "updated_at": rec.get("updated_at", ""),
            }

        items = sorted(merged.values(), key=lambda x: x.get("updated_at") or "", reverse=True)
        return items[:limit]

    async def get_all_session_records(
        self,
        limit: int = 50,
        org_id: Optional[str] = None,
    ) -> Dict[str, Dict[str, Any]]:
        """Analitik pano için tüm aktif ve arşivlenmiş oturumların tam kayıt sözlüğünü döndürür."""
        target_org = str(org_id).strip() if org_id else None
        records: Dict[str, Dict[str, Any]] = {}
        for sid, rec in self._session_archive.items():
            rec_org = rec.get("org_id") or (rec.get("candidate_profile") or {}).get("org_id")
            if (str(rec_org) if rec_org else None) != target_org:
                continue
            records[sid] = rec
        for sid, ctx in self._sessions.items():
            rec = self._build_snapshot_record(ctx)
            rec_org = rec.get("org_id")
            if (str(rec_org) if rec_org else None) != target_org:
                continue
            records[sid] = rec
        if len(records) <= limit:
            return records
        sorted_keys = sorted(
            records.keys(),
            key=lambda k: records[k].get("updated_at") or "",
            reverse=True,
        )[:limit]
        return {k: records[k] for k in sorted_keys}

    async def restore_session_history(self, session_id: str) -> Optional[Dict[str, Any]]:
        """
        Kayıtlı bir mülakat oturumunu PostgreSQL veya bellek arşivinden geri yükleyerek
        aktif LangGraph durumuna (`_sessions`) taşır ve tam diyalog geçmişini döndürür.
        """
        # Zaten aktif RAM'deyse doğrudan güncel özeti dön
        if session_id in self._sessions:
            return self._build_snapshot_record(self._sessions[session_id])

        # Bellek arşivinde varsa geri yükle
        if session_id in self._session_archive:
            rec = self._session_archive[session_id]
            ctx = await self.get_or_create_session(
                session_id=session_id,
                candidate_name=rec["candidate_name"],
                role_title=rec["role_title"],
                candidate_profile=rec.get("candidate_profile"),
                org_id=rec.get("org_id"),
            )
            async with ctx.lock:
                ctx.state["current_stage"] = rec.get("current_stage", "introduction")
                ctx.state["turn_count"] = int(rec.get("turn_count") or 0)
                ctx.state["interruption_count"] = int(rec.get("interruption_count") or 0)
                ctx.state["last_interviewer_response"] = rec.get("last_interviewer_response", "")
                ctx.state["rag_context"] = list(rec.get("rag_context") or [])
                ctx.state["messages"] = deserialize_langgraph_messages(rec.get("messages") or [])
            return self._build_snapshot_record(ctx)

        # PostgreSQL'den geri yüklemeyi dene
        if is_db_online():
            try:
                session_uuid = uuid.UUID(session_id)
                async with AsyncSessionLocal() as db:
                    stmt = select(InterviewSession).where(InterviewSession.id == session_uuid)
                    db_session = (await db.execute(stmt)).scalar_one_or_none()
                    if db_session is None:
                        return None

                    snap = db_session.state_snapshot or {}
                    saved_messages = snap.get("messages") or []
                    if not saved_messages:
                        turns_stmt = (
                            select(InterviewTurn)
                            .where(InterviewTurn.session_id == session_uuid)
                            .order_by(InterviewTurn.created_at.asc())
                        )
                        turns = (await db.execute(turns_stmt)).scalars().all()
                        saved_messages = [
                            {"role": t.role, "content": t.content} for t in turns
                        ]

                    ctx = await self.get_or_create_session(
                        session_id=session_id,
                        candidate_name=db_session.candidate_name,
                        role_title=db_session.role_title,
                        candidate_profile=snap.get("candidate_profile") or {},
                        org_id=str(db_session.org_id) if db_session.org_id else None,
                    )
                    async with ctx.lock:
                        ctx.state["current_stage"] = db_session.current_stage
                        ctx.state["turn_count"] = int(snap.get("turn_count") or 0)
                        ctx.state["interruption_count"] = int(db_session.interruption_count or 0)
                        ctx.state["last_interviewer_response"] = snap.get(
                            "last_interviewer_response", ""
                        )
                        ctx.state["rag_context"] = list(snap.get("rag_context") or [])
                        ctx.state["messages"] = deserialize_langgraph_messages(saved_messages)

                    restored = self._build_snapshot_record(ctx)
                    self._session_archive[session_id] = restored
                    return restored
            except Exception as exc:
                logger.warning("DB oturum geri yükleme hatası (%s): %s", session_id, exc)

        return None

    async def _sync_redis_meta(self, ctx: ActiveSessionContext) -> None:
        if not self.redis_bus.is_active:
            return
        ttl_seconds = max(300, int(settings.SESSION_IDLE_TTL_MINUTES) * 60)
        await self.redis_bus.set_session_meta(
            ctx.session_id,
            {
                "session_id": ctx.session_id,
                "org_id": ctx.org_id,
                "current_stage": ctx.state.get("current_stage", "introduction"),
                "turn_count": int(ctx.state.get("turn_count") or 0),
                "has_websocket": ctx.websocket is not None,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
            ttl_seconds=ttl_seconds,
        )

    async def _handle_remote_interrupt(self, payload: Dict[str, Any]) -> None:
        sid = str(payload.get("session_id") or "").strip()
        if not sid or sid not in self._sessions:
            return
        await self.cancel_active_response(
            session_id=sid,
            reason="remote_interrupt",
            client_spoken_text=payload.get("client_spoken_text"),
            playback_ms=payload.get("playback_ms"),
            propagate=False,
        )

    async def sweep_idle_sessions(
        self,
        now: Optional[float] = None,
        ttl_minutes: Optional[int] = None,
    ) -> List[str]:
        """Hareketsiz/terk edilen oturumları RAM'den ve açık LiveAvatar bağlantılarından temizler."""
        effective_ttl_min = (
            settings.SESSION_IDLE_TTL_MINUTES if ttl_minutes is None else ttl_minutes
        )
        if effective_ttl_min <= 0:
            return []
        cutoff = (time.monotonic() if now is None else float(now)) - (effective_ttl_min * 60.0)
        stale_ids = [
            sid
            for sid, ctx in list(self._sessions.items())
            if ctx.last_activity_at <= cutoff
        ]
        evicted: List[str] = []
        for sid in stale_ids:
            ctx = self._sessions.get(sid)
            if ctx is None:
                continue
            try:
                await self.persist_session_snapshot(sid)
            except Exception as exc:
                logger.warning("GC arşivleme hatası (%s): %s", sid, exc)
            await self.cancel_active_response(sid, reason="gc_eviction", propagate=False)
            ws = ctx.websocket
            ctx.websocket = None
            if ws is not None:
                try:
                    await ws.close(code=1001)
                except Exception:
                    pass
            if liveavatar_service.get_session(sid) is not None:
                try:
                    await liveavatar_service.stop_session(sid)
                except Exception as exc:
                    logger.warning("GC LiveAvatar temizleme hatası (%s): %s", sid, exc)
            self._sessions.pop(sid, None)
            await self.redis_bus.delete_session_meta(sid)
            evicted.append(sid)
        if evicted:
            logger.info("Oturum GC %d hareketsiz oturumu temizledi.", len(evicted))
        return evicted

    def start_lifecycle_tasks(self) -> None:
        """Arka plan oturum GC temizleyicisini ve (yapılandırıldıysa) Redis dinleyicisini başlatır."""
        self.redis_bus.start_listener(self._handle_remote_interrupt)
        if self._gc_task is not None and not self._gc_task.done():
            return
        interval = max(5, int(settings.SESSION_GC_INTERVAL_SECONDS))

        async def _gc_loop() -> None:
            while True:
                await asyncio.sleep(interval)
                try:
                    await self.sweep_idle_sessions()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning("Oturum GC döngüsü hatası: %s", exc)

        self._gc_task = asyncio.create_task(_gc_loop(), name=f"session-gc-{self.worker_id}")

    async def stop_lifecycle_tasks(self) -> None:
        if self._gc_task is not None and not self._gc_task.done():
            self._gc_task.cancel()
            try:
                await self._gc_task
            except asyncio.CancelledError:
                pass
        self._gc_task = None
        await self.redis_bus.close()


session_manager = ConnectionSessionManager()
