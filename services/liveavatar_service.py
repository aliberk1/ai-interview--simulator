import asyncio
import base64
import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional
from urllib.parse import urlsplit

import httpx
import websockets

from config import settings
from services.liveavatar_credits import LiteBudget, read_credits
from services.media_service import infer_avatar_gender, resolve_voice_id_for_avatar

logger = logging.getLogger(__name__)

# 24kHz, 16-bit mono PCM = 48,000 bayt/saniye -> ~24,000 bayt ≈ 500ms akıcı kare boyutu
_PCM_FRAME_MAX_BYTES = 24000

# LiveAvatar ücretsiz Sandbox modunda resmi olarak desteklenen varsayılan avatar (Wayne)
SANDBOX_FALLBACK_AVATAR_ID = "dd73ea75-1218-4ef3-92ce-606d5f7fbc0a"
SANDBOX_FALLBACK_AVATAR_NAME = "Wayne (Sandbox)"

LiveAvatarEventCallback = Callable[[str, Dict[str, Any]], Awaitable[None]]


def _extract_http_error_detail(exc: Exception) -> tuple[Optional[int], Optional[int], str]:
    """httpx.HTTPStatusError içinden (http_status, api_code, mesaj) üçlüsünü çıkarır."""
    if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
        http_status = exc.response.status_code
        api_code: Optional[int] = None
        msg = ""
        try:
            body = exc.response.json()
            if isinstance(body, dict):
                raw_code = body.get("code")
                if isinstance(raw_code, int):
                    api_code = raw_code
                msg = str(body.get("message") or body.get("detail") or "").strip()
                data_field = body.get("data")
                if isinstance(data_field, list) and data_field and isinstance(data_field[0], dict):
                    sub_msg = str(data_field[0].get("message") or "").strip()
                    if sub_msg:
                        msg = f"{msg}: {sub_msg}" if msg else sub_msg
        except Exception:
            msg = (exc.response.text or "")[:240].strip()
        return http_status, api_code, msg or str(exc)
    return None, None, str(exc)


def _redact_url_query(url: str) -> str:
    """Log sızıntısını önlemek için URL içindeki query parametrelerini (token/key vb.) temizler."""
    try:
        parts = urlsplit(url)
        if not parts.scheme or not parts.netloc:
            return url.split("?", 1)[0]
        base = f"{parts.scheme}://{parts.netloc}{parts.path}"
        return f"{base}?[REDACTED]" if parts.query else base
    except Exception:
        return url.split("?", 1)[0]


def _is_ws_open(ws: Any) -> bool:
    """websockets kütüphanesinin eski (<=13) ve yeni (>=14) sürümleriyle uyumlu açıklık kontrolü."""
    if ws is None:
        return False
    closed_attr = getattr(ws, "closed", None)
    if isinstance(closed_attr, bool):
        return not closed_attr
    state = getattr(ws, "state", None)
    if state is not None:
        state_name = getattr(state, "name", str(state)).upper()
        return state_name == "OPEN"
    return True


@dataclass
class LiveAvatarSessionState:
    """Tek bir mülakat oturumuna bağlı canlı HeyGen LiveAvatar (LITE/LiveKit) durumu."""

    interview_session_id: str
    liveavatar_session_id: str
    session_token: str
    avatar_id: str
    avatar_name: str = ""
    avatar_gender: str = "unknown"
    mode: str = "LITE"
    livekit_url: str = ""
    livekit_client_token: str = ""
    ws_url: str = ""
    ws_conn: Any = None
    reader_task: Optional[asyncio.Task[Any]] = None
    ws_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    active_event_id: Optional[str] = None
    is_speaking: bool = False
    is_mock: bool = False
    event_callback: Optional[LiveAvatarEventCallback] = None
    budget: Optional[LiteBudget] = None


class LiveAvatarService:
    """
    HeyGen LiveAvatar API (`https://api.liveavatar.com/v1`) istemcisi ve LITE-mode
    WebSocket ses köprüsü.

    Akış:
    1. `GET /v1/avatars/public` (veya `/v1/avatars`) ile kullanılabilir avatarları listeler.
    2. `POST /v1/sessions/token` (`X-API-KEY`) ile `session_id` ve kısa ömürlü `session_token` alır.
    3. `POST /v1/sessions/start` (`Authorization: Bearer <session_token>`) ile LiveKit oda
       bilgilerini (`livekit_url`, `livekit_client_token`) ve LITE WebSocket adresini (`ws_url`) alır.
    4. Sunucu arka planda `ws_url` bağlantısını açar; ElevenLabs'ten gelen PCM 24kHz 16-bit mono
       ses paketlerini `agent.speak` / `agent.speak_end` olaylarıyla doğrudan avatara aktarır.
    5. Bağlantı kapatılırken kalan ses tamponunu temizler.
    6. Oturum kapandığında `POST /v1/sessions/stop` çağırarak kredi tüketimini derhal durdurur.
    """

    def __init__(self) -> None:
        self._client: Optional[httpx.AsyncClient] = None
        self._sessions: Dict[str, LiveAvatarSessionState] = {}
        self._avatar_cache: Dict[str, Dict[str, Any]] = {}
        self._key_index = 0
        self._lock = asyncio.Lock()

    async def get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(30.0, connect=10.0)
            )
        return self._client

    def _base_url(self) -> str:
        return (settings.LIVEAVATAR_BASE_URL or "https://api.liveavatar.com/v1").rstrip("/")

    async def _key_request(self, request, url: str, **kwargs) -> httpx.Response:
        """Retry only rejected credentials, before any billable session starts."""
        keys = settings.liveavatar_keys
        first = self._key_index
        for offset in range(len(keys)):
            index = (first + offset) % len(keys)
            response = await request(url, headers={
                "X-API-KEY": keys[index],
                "Content-Type": "application/json",
                "Accept": "application/json",
            }, **kwargs)
            if response.status_code != 401:
                # A public list can succeed without a working session credential.
                if url.endswith("/sessions/token") and response.status_code < 300:
                    self._key_index = index
                return response
            if offset == len(keys) - 1:
                return response
        raise RuntimeError("LiveAvatar anahtarı tanımlı değil.")

    @staticmethod
    def _bearer_headers(session_token: str) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {session_token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def get_session(self, interview_session_id: str) -> Optional[LiveAvatarSessionState]:
        return self._sessions.get(interview_session_id)

    def has_active_session(self, interview_session_id: str) -> bool:
        sess = self._sessions.get(interview_session_id)
        if sess is None or sess.is_mock:
            return False
        if sess.mode.upper() == "LITE":
            return _is_ws_open(sess.ws_conn)
        return bool(sess.livekit_url and sess.livekit_client_token)

    async def list_avatars(self, page_size: int = 24) -> Dict[str, Any]:
        """
        LiveAvatar hesabında kullanılabilir genel (public) ve özel avatarları listeler.
        API anahtarı tanımlı değilse yerel 60 FPS SVG avatar bilgisini döndürür.
        """
        if not settings.has_liveavatar_key:
            return {
                "status": "mock_fallback",
                "configured": False,
                "is_mock": True,
                "avatars": [],
                "detail": (
                    "LIVEAVATAR_API_KEY tanımlı değil. .env dosyasına LIVEAVATAR_API_KEY "
                    "eklediğinizde gerçek LiveAvatar karakterleri burada listelenir."
                ),
            }

        client = await self.get_client()
        base = self._base_url()

        raw_items: List[Dict[str, Any]] = []
        last_error: Optional[str] = None

        # Önce kullanıcının özel avatarlarını ve ardından public avatarları dene
        for endpoint in (f"{base}/avatars/public", f"{base}/avatars"):
            try:
                resp = await self._key_request(
                    client.get, endpoint,
                    params={"page": 1, "page_size": page_size},
                )
                if resp.status_code >= 400:
                    last_error = f"LiveAvatar HTTP {resp.status_code}"
                    if resp.status_code in (401, 429):
                        break
                    continue
                body = resp.json()
                data = body.get("data") if isinstance(body, dict) else body
                if isinstance(data, dict):
                    items = data.get("results") or data.get("avatars") or data.get("items") or []
                elif isinstance(data, list):
                    items = data
                else:
                    items = []
                if isinstance(items, list) and items:
                    raw_items.extend([it for it in items if isinstance(it, dict)])
                    break
            except Exception as exc:
                last_error = "LiveAvatar avatar listesi alınamadı."
                logger.warning("LiveAvatar avatar listesi alınamadı (%s)", type(exc).__name__)

        normalized: List[Dict[str, Any]] = []
        seen_ids = set()
        for item in raw_items:
            av_id = str(item.get("id") or item.get("avatar_id") or "").strip()
            if not av_id or av_id in seen_ids:
                continue
            seen_ids.add(av_id)
            av_name = str(
                item.get("name")
                or item.get("avatar_name")
                or item.get("display_name")
                or av_id[:12]
            )
            av_gender = infer_avatar_gender(
                name=av_name,
                explicit_gender=str(item.get("gender") or ""),
            )
            rec_voice = resolve_voice_id_for_avatar(
                avatar_name=av_name,
                avatar_gender=av_gender,
                voice_mode="auto",
            )
            entry = {
                "avatar_id": av_id,
                "name": av_name,
                "preview_url": item.get("preview_url")
                or item.get("preview_image_url")
                or item.get("thumbnail_url")
                or "",
                "gender": av_gender,
                "recommended_voice_id": rec_voice["voice_id"],
                "recommended_voice_name": rec_voice["voice_name"],
                "status": item.get("status") or "active",
            }
            normalized.append(entry)
            self._avatar_cache[av_id] = entry

        return {
            "status": "ok" if normalized else ("error" if last_error else "empty"),
            "configured": True,
            "is_mock": False,
            "count": len(normalized),
            "default_avatar_id": (settings.LIVEAVATAR_AVATAR_ID or "").strip()
            or (normalized[0]["avatar_id"] if normalized else ""),
            "avatars": normalized,
            "detail": last_error if not normalized and last_error else None,
        }

    async def _resolve_avatar_id(self, requested_avatar_id: Optional[str]) -> str:
        candidate = (requested_avatar_id or "").strip()
        if candidate and candidate != "default_avatar_id":
            return candidate
        configured = (settings.LIVEAVATAR_AVATAR_ID or "").strip()
        if configured and configured != "default_avatar_id":
            return configured
        legacy = (settings.HEYGEN_AVATAR_ID or "").strip()
        if legacy and legacy != "default_avatar_id":
            return legacy

        listing = await self.list_avatars(page_size=10)
        avatars = listing.get("avatars") or []
        if avatars:
            return str(avatars[0]["avatar_id"])
        return ""

    def get_avatar_metadata(
        self,
        avatar_id: str,
        fallback_name: Optional[str] = None,
        fallback_gender: Optional[str] = None,
    ) -> Dict[str, str]:
        """Önbellekten veya verilen yedek değerlerden avatar adı ve cinsiyetini döndürür."""
        cached = self._avatar_cache.get((avatar_id or "").strip()) or {}
        name = str(cached.get("name") or "").strip() or (fallback_name or "").strip()
        raw_gender = str(cached.get("gender") or "").strip()
        if not raw_gender or raw_gender == "unknown":
            raw_gender = (fallback_gender or "").strip()
        gender = infer_avatar_gender(name=name, explicit_gender=raw_gender)
        return {
            "avatar_id": (avatar_id or "").strip(),
            "name": name,
            "gender": gender,
        }

    async def start_session(
        self,
        interview_session_id: str,
        avatar_id: Optional[str] = None,
        mode: Optional[str] = None,
        is_sandbox: Optional[bool] = None,
        event_callback: Optional[LiveAvatarEventCallback] = None,
        avatar_name: Optional[str] = None,
        avatar_gender: Optional[str] = None,
        track_credits: bool = False,
    ) -> Dict[str, Any]:
        """
        Verilen mülakat oturumu için yeni bir HeyGen LiveAvatar oturumu başlatır.
        Aynı oturumda açık eski bir LiveAvatar varsa kredi sızıntısını önlemek için önce kapatır.
        """
        resolved_mode = (mode or settings.LIVEAVATAR_MODE or "LITE").upper().strip()
        if resolved_mode not in ("LITE", "FULL", "CUSTOM"):
            resolved_mode = "LITE"

        if not settings.has_liveavatar_key:
            return {
                "status": "simulated",
                "provider": "liveavatar_fallback",
                "liveavatar_session_id": f"sim-liveavatar-{interview_session_id[:8]}",
                "avatar_id": avatar_id or "local_svg_avatar",
                "mode": resolved_mode,
                "livekit_url": None,
                "livekit_client_token": None,
                "ws_connected": False,
                "is_mock": True,
                "detail": (
                    "LIVEAVATAR_API_KEY tanımlı değil; yerel 60 FPS Web Audio FFT dudak "
                    "senkronlu SVG Avatar kullanılıyor."
                ),
            }

        # Eşzamanlı oturum limiti & kredi sızıntısını önlemek için diğer açık oturumları da temiz kapat
        for existing_sid in list(self._sessions.keys()):
            await self.stop_session(existing_sid)

        resolved_avatar_id = await self._resolve_avatar_id(avatar_id)
        if not resolved_avatar_id:
            return {
                "status": "error",
                "provider": "liveavatar",
                "liveavatar_session_id": None,
                "avatar_id": None,
                "mode": resolved_mode,
                "livekit_url": None,
                "livekit_client_token": None,
                "ws_connected": False,
                "is_mock": True,
                "detail": (
                    "Kullanılabilir bir LiveAvatar avatar_id bulunamadı. .env dosyasında "
                    "LIVEAVATAR_AVATAR_ID belirtebilir veya API anahtarınızın yetkilerini kontrol edebilirsiniz."
                ),
            }

        # Önbellekte bu avatar yoksa ve adı/cinsiyeti gönderilmediyse listeyi bir kez doldur
        if (
            resolved_avatar_id not in self._avatar_cache
            and not (avatar_name or "").strip()
            and not (avatar_gender or "").strip()
        ):
            try:
                await self.list_avatars(page_size=24)
            except Exception:
                pass

        avatar_meta = self.get_avatar_metadata(
            avatar_id=resolved_avatar_id,
            fallback_name=avatar_name,
            fallback_gender=avatar_gender,
        )
        resolved_avatar_name = avatar_meta["name"]
        resolved_avatar_gender = avatar_meta["gender"]
        rec_voice = resolve_voice_id_for_avatar(
            avatar_name=resolved_avatar_name,
            avatar_gender=resolved_avatar_gender,
            voice_mode="auto",
        )

        sandbox_flag = (
            settings.LIVEAVATAR_IS_SANDBOX if is_sandbox is None else bool(is_sandbox)
        )
        effective_sandbox = sandbox_flag
        used_sandbox_fallback = False
        fallback_notice = ""
        budget = None
        client = await self.get_client()
        base = self._base_url()

        async def _create_token_and_start(
            target_avatar_id: str, use_sandbox: bool
        ) -> tuple[str, str, str, str, str]:
            nonlocal budget
            token_payload: Dict[str, Any] = {
                "mode": resolved_mode,
                "avatar_id": target_avatar_id,
            }
            if use_sandbox:
                token_payload["is_sandbox"] = True

            token_resp = await self._key_request(
                client.post, f"{base}/sessions/token",
                json=token_payload,
            )
            token_resp.raise_for_status()
            token_body = token_resp.json()
            token_data = token_body.get("data") if isinstance(token_body, dict) else token_body
            if not isinstance(token_data, dict):
                raise ValueError("Beklenmeyen token yanıtı")

            tok_session_id = str(token_data.get("session_id") or "").strip()
            tok_str = str(token_data.get("session_token") or "").strip()
            if not tok_str:
                raise ValueError("LiveAvatar session_token boş döndü")

            credits = None
            if track_credits and resolved_mode == "LITE" and not use_sandbox:
                # Query the account that issued this token, even after 401 failover.
                credits = await read_credits(client, base, token_resp.request.headers["X-API-KEY"])
            start_resp = await client.post(
                f"{base}/sessions/start",
                headers=self._bearer_headers(tok_str),
                json={},
            )
            start_resp.raise_for_status()
            start_body = start_resp.json()
            start_data = start_body.get("data") if isinstance(start_body, dict) else start_body
            if not isinstance(start_data, dict):
                raise ValueError("Beklenmeyen start yanıtı")

            if track_credits and resolved_mode == "LITE":
                budget = LiteBudget.start(credits, start_data.get("max_session_duration"), use_sandbox)
            started_sid = str(start_data.get("session_id") or tok_session_id).strip()
            lk_url = str(start_data.get("livekit_url") or "").strip()
            lk_token = str(
                start_data.get("livekit_client_token")
                or start_data.get("livekit_token")
                or ""
            ).strip()
            stream_ws_url = str(
                start_data.get("ws_url") or start_data.get("websocket_url") or ""
            ).strip()
            return started_sid, tok_str, lk_url, lk_token, stream_ws_url

        # 1 & 2. Aşama: /sessions/token -> /sessions/start (+ kredi yetersizse otomatik ücretsiz Sandbox yedeği)
        la_session_id = ""
        session_token = ""
        livekit_url = ""
        livekit_client_token = ""
        ws_url = ""
        try:
            (
                la_session_id,
                session_token,
                livekit_url,
                livekit_client_token,
                ws_url,
            ) = await _create_token_and_start(resolved_avatar_id, sandbox_flag)
        except Exception as exc:
            http_status, api_code, api_msg = _extract_http_error_detail(exc)
            lower_msg = api_msg.lower()
            is_credit_error = http_status == 402 or (
                http_status == 403 and (api_code == 4033 or "insufficient credit" in lower_msg)
            )
            is_sandbox_avatar_mismatch = (
                sandbox_flag
                and http_status == 400
                and ("sandbox" in lower_msg)
                and resolved_avatar_id != SANDBOX_FALLBACK_AVATAR_ID
            )

            # Kredi yetersizse (403/4033) veya sandbox seçili avatarı desteklemiyorsa
            # ücretsiz Sandbox HD Avatar (Wayne) ile otomatik yeniden dene
            should_retry_sandbox = (
                (not sandbox_flag and is_credit_error) or is_sandbox_avatar_mismatch
            )
            if should_retry_sandbox:
                logger.warning(
                    "LiveAvatar oturumu başlatılamadı (status=%s code=%s) — Sandbox HD (Wayne) deneniyor",
                    http_status,
                    api_code,
                )
                try:
                    (
                        la_session_id,
                        session_token,
                        livekit_url,
                        livekit_client_token,
                        ws_url,
                    ) = await _create_token_and_start(SANDBOX_FALLBACK_AVATAR_ID, True)
                    resolved_avatar_id = SANDBOX_FALLBACK_AVATAR_ID
                    resolved_avatar_name = SANDBOX_FALLBACK_AVATAR_NAME
                    resolved_avatar_gender = "male"
                    rec_voice = resolve_voice_id_for_avatar(
                        avatar_name="Wayne",
                        avatar_gender="male",
                        voice_mode="auto",
                    )
                    effective_sandbox = True
                    used_sandbox_fallback = True
                    fallback_notice = (
                        "LiveAvatar hesap kredisi yetersiz olduğu için ücretsiz Sandbox HD Avatar "
                        "(Wayne) moduna otomatik geçildi."
                        if is_credit_error
                        else "Seçili avatar Sandbox modunu desteklemediği için Wayne (Sandbox) başlatıldı."
                    )
                except Exception as sb_exc:
                    sb_status, sb_code, _ = _extract_http_error_detail(sb_exc)
                    logger.warning(
                        "LiveAvatar Sandbox yedeği de başarısız oldu (status=%s code=%s)",
                        sb_status,
                        sb_code,
                    )
                    return {
                        "status": "error",
                        "provider": "liveavatar",
                        "liveavatar_session_id": None,
                        "avatar_id": resolved_avatar_id,
                        "mode": resolved_mode,
                        "livekit_url": None,
                        "livekit_client_token": None,
                        "ws_connected": False,
                        "is_mock": True,
                        "detail": (
                            "LiveAvatar ve Sandbox bağlantısı kurulamadı. "
                            "Yerel 60 FPS dudak senkronlu avatar kullanılmaya devam ediyor."
                        ),
                    }
            else:
                logger.warning(
                    "LiveAvatar oturum başlatma hatası (status=%s code=%s)",
                    http_status,
                    api_code,
                )
                return {
                    "status": "error",
                    "provider": "liveavatar",
                    "liveavatar_session_id": la_session_id or None,
                    "avatar_id": resolved_avatar_id,
                    "mode": resolved_mode,
                    "livekit_url": None,
                    "livekit_client_token": None,
                    "ws_connected": False,
                    "is_mock": True,
                    "detail": ("LiveAvatar kimlik doğrulaması başarısız. Sunucudaki anahtarları kontrol edin."
                               if http_status == 401 else "LiveAvatar oturumu başlatılamadı."),
                }

        # 3. Aşama: LITE modunda gerçek zamanlı ses/kontrol WebSocket bağlantısını aç
        ws_conn: Any = None
        if ws_url:
            try:
                ws_conn = await websockets.connect(
                    ws_url,
                    ping_interval=20,
                    ping_timeout=20,
                    max_size=8 * 1024 * 1024,
                )
            except Exception as exc:
                logger.warning(
                    "LiveAvatar ws_url bağlantısı açılamadı (%s): %s",
                    _redact_url_query(ws_url),
                    exc,
                )
                # Kredi sızıntısı olmaması için başlatılan oturumu kapat
                await self._call_stop_api(session_token, la_session_id)
                return {
                    "status": "error",
                    "provider": "liveavatar",
                    "liveavatar_session_id": la_session_id,
                    "avatar_id": resolved_avatar_id,
                    "mode": resolved_mode,
                    "livekit_url": None,
                    "livekit_client_token": None,
                    "ws_connected": False,
                    "is_mock": True,
                    "detail": f"LiveAvatar WebSocket akışı açılamadı: {exc}",
                }

        sess_state = LiveAvatarSessionState(
            interview_session_id=interview_session_id,
            liveavatar_session_id=la_session_id,
            session_token=session_token,
            avatar_id=resolved_avatar_id,
            avatar_name=resolved_avatar_name,
            avatar_gender=resolved_avatar_gender,
            mode=resolved_mode,
            livekit_url=livekit_url,
            livekit_client_token=livekit_client_token,
            ws_url=ws_url,
            ws_conn=ws_conn,
            is_mock=False,
            event_callback=event_callback,
            budget=budget,
        )

        if ws_conn is not None:
            sess_state.reader_task = asyncio.create_task(
                self._ws_reader_loop(sess_state),
                name=f"liveavatar-ws-reader-{interview_session_id[:8]}",
            )

        async with self._lock:
            self._sessions[interview_session_id] = sess_state

        logger.info(
            "[Session %s] LiveAvatar başlatıldı (la_session=%s, avatar=%s [%s/%s], mode=%s, ws=%s)",
            interview_session_id,
            la_session_id,
            resolved_avatar_id,
            resolved_avatar_name or "auto",
            resolved_avatar_gender,
            resolved_mode,
            bool(ws_conn),
        )

        return {
            "status": "started",
            "provider": "liveavatar",
            "liveavatar_session_id": la_session_id,
            "avatar_id": resolved_avatar_id,
            "avatar_name": resolved_avatar_name,
            "avatar_gender": resolved_avatar_gender,
            "recommended_voice_id": rec_voice["voice_id"],
            "recommended_voice_name": rec_voice["voice_name"],
            "mode": resolved_mode,
            "livekit_url": livekit_url,
            "livekit_client_token": livekit_client_token,
            "ws_connected": bool(ws_conn),
            "is_sandbox": effective_sandbox,
            "sandbox_fallback": used_sandbox_fallback,
            "detail": fallback_notice or None,
            "is_mock": False,
        }

    async def _ws_reader_loop(self, sess: LiveAvatarSessionState) -> None:
        """
        LiveAvatar LITE WebSocket sunucusundan gelen olayları (`agent.speak_started`,
        `agent.speak_ended`, `agent.speak_interrupted`, `session.state_updated`) dinler
        ve arayüz altyazı saatiyle milisaniye hizalaması için istemciye iletir.
        """
        try:
            async for raw_msg in sess.ws_conn:
                if isinstance(raw_msg, bytes):
                    try:
                        raw_msg = raw_msg.decode("utf-8", errors="ignore")
                    except Exception:
                        continue
                try:
                    event = json.loads(raw_msg)
                except Exception:
                    continue

                ev_type = str(event.get("type") or event.get("event_type") or "").strip()
                source_id = event.get("source_event_id")
                current = not source_id or source_id == sess.active_event_id
                if current and ev_type == "agent.speak_started":
                    sess.is_speaking = True
                elif current and ev_type in ("agent.speak_ended", "agent.speak_interrupted"):
                    sess.is_speaking = False

                if sess.event_callback is not None:
                    try:
                        await sess.event_callback(sess.interview_session_id, event)
                    except Exception as cb_exc:
                        logger.debug("LiveAvatar event callback uyarısı: %s", cb_exc)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.info(
                "[Session %s] LiveAvatar WS dinleyici sonlandı: %s",
                sess.interview_session_id,
                exc,
            )

    async def send_audio_chunk(
        self,
        interview_session_id: str,
        pcm_bytes: bytes,
        event_id: Optional[str] = None,
    ) -> bool:
        """
        PCM 16-bit 24kHz mono ham ses verisini LiveAvatar LITE WebSocket üzerinden
        `agent.speak` olaylarıyla akıcı kareler halinde gönderir.
        """
        if not pcm_bytes:
            return False
        sess = self._sessions.get(interview_session_id)
        if sess is None or sess.is_mock or not _is_ws_open(sess.ws_conn):
            return False

        resolved_event_id = event_id or sess.active_event_id or f"evt-{uuid.uuid4().hex[:12]}"
        sess.active_event_id = resolved_event_id

        try:
            async with sess.ws_lock:
                for offset in range(0, len(pcm_bytes), _PCM_FRAME_MAX_BYTES):
                    frame = pcm_bytes[offset : offset + _PCM_FRAME_MAX_BYTES]
                    if not frame:
                        continue
                    payload = {
                        "type": "agent.speak",
                        "event_id": resolved_event_id,
                        "audio": base64.b64encode(frame).decode("ascii"),
                    }
                    await sess.ws_conn.send(json.dumps(payload))
            sess.is_speaking = True
            return True
        except Exception as exc:
            logger.warning(
                "[Session %s] LiveAvatar agent.speak gönderim hatası: %s",
                interview_session_id,
                exc,
            )
            return False

    async def end_speak(
        self,
        interview_session_id: str,
        event_id: Optional[str] = None,
    ) -> bool:
        """
        Mevcut turun ses akışının bittiğini LiveAvatar'a `agent.speak_end` ile bildirir.
        """
        sess = self._sessions.get(interview_session_id)
        if sess is None or sess.is_mock or not _is_ws_open(sess.ws_conn):
            return False

        resolved_event_id = event_id or sess.active_event_id or f"evt-{uuid.uuid4().hex[:12]}"
        try:
            async with sess.ws_lock:
                await sess.ws_conn.send(
                    json.dumps(
                        {
                            "type": "agent.speak_end",
                            "event_id": resolved_event_id,
                        }
                    )
                )
            return True
        except Exception as exc:
            logger.warning(
                "[Session %s] LiveAvatar agent.speak_end hatası: %s",
                interview_session_id,
                exc,
            )
            return False

    async def interrupt_avatar(self, interview_session_id: str) -> Dict[str, Any]:
        """
        Oturum kapatılırken LiveAvatar konuşmasını ve
        ses tamponunu milisaniyesinde durdurmak için `agent.interrupt` gönderir.
        """
        sess = self._sessions.get(interview_session_id)
        if sess is None or sess.is_mock:
            return {
                "status": "no_active_liveavatar",
                "interview_session_id": interview_session_id,
                "is_mock": True,
            }

        event_id = sess.active_event_id or f"int-{uuid.uuid4().hex[:10]}"
        sess.is_speaking = False
        if not _is_ws_open(sess.ws_conn):
            return {
                "status": "ws_closed",
                "liveavatar_session_id": sess.liveavatar_session_id,
                "is_mock": False,
            }

        try:
            async with sess.ws_lock:
                await sess.ws_conn.send(
                    json.dumps(
                        {
                            "type": "agent.interrupt",
                            "event_id": event_id,
                        }
                    )
                )
            return {
                "status": "interrupted",
                "provider": "liveavatar",
                "liveavatar_session_id": sess.liveavatar_session_id,
                "event_id": event_id,
                "is_mock": False,
            }
        except Exception as exc:
            logger.warning(
                "[Session %s] LiveAvatar agent.interrupt hatası: %s",
                interview_session_id,
                exc,
            )
            return {
                "status": "interrupt_error",
                "liveavatar_session_id": sess.liveavatar_session_id,
                "detail": str(exc),
                "is_mock": False,
            }

    async def _call_stop_api(self, session_token: str, liveavatar_session_id: str) -> bool:
        if not session_token:
            return False
        client = await self.get_client()
        base = self._base_url()
        try:
            resp = await client.post(
                f"{base}/sessions/stop",
                headers=self._bearer_headers(session_token),
                json={"session_id": liveavatar_session_id} if liveavatar_session_id else {},
            )
            return resp.status_code < 400
        except Exception as exc:
            logger.warning("LiveAvatar /sessions/stop çağrısı başarısız: %s", exc)
            return False

    async def stop_session(self, interview_session_id: str) -> Dict[str, Any]:
        """
        LiveAvatar WebSocket akışını kapatır ve `/v1/sessions/stop` çağırarak
        LiveKit odasını ve kredi tüketimini güvenli şekilde sonlandırır.
        """
        async with self._lock:
            sess = self._sessions.pop(interview_session_id, None)

        if sess is None:
            return {
                "status": "already_stopped",
                "interview_session_id": interview_session_id,
                "is_mock": True,
            }

        if sess.reader_task is not None and not sess.reader_task.done():
            sess.reader_task.cancel()
            try:
                await sess.reader_task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass

        if sess.ws_conn is not None:
            try:
                await sess.ws_conn.close()
            except Exception:
                pass

        api_stopped = False
        if not sess.is_mock:
            api_stopped = await self._call_stop_api(
                sess.session_token, sess.liveavatar_session_id
            )

        logger.info(
            "[Session %s] LiveAvatar oturumu kapatıldı (la_session=%s, api_stopped=%s)",
            interview_session_id,
            sess.liveavatar_session_id,
            api_stopped,
        )
        return {
            "status": "stopped",
            "provider": "liveavatar",
            "liveavatar_session_id": sess.liveavatar_session_id,
            "api_stopped": api_stopped,
            "is_mock": sess.is_mock,
        }

    async def close_all(self) -> None:
        """Uygulama kapanışında tüm aktif LiveAvatar oturumlarını ve HTTP havuzunu kapatır."""
        session_ids = list(self._sessions.keys())
        for sid in session_ids:
            try:
                await self.stop_session(sid)
            except Exception as exc:
                logger.warning("LiveAvatar kapanış temizliği uyarısı (%s): %s", sid, exc)
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None


liveavatar_service = LiveAvatarService()
