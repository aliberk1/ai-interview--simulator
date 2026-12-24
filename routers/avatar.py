import logging
from typing import Any, Dict, Optional
from fastapi import APIRouter, HTTPException, Query
from services.liveavatar_service import liveavatar_service
from services.media_service import get_voice_catalog, media_service
from services import quota_service
from services.session_manager import session_manager
from schemas.interview import HeyGenIceRequest, HeyGenStartRequest, HeyGenStopRequest, LiveAvatarStartRequest, VoiceConfigRequest

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/interviews", tags=["interviews"])


async def _forward_liveavatar_event_to_ws(
    interview_session_id: str, event: Dict[str, Any]
) -> None:
    """LiveAvatar LITE WebSocket olaylarını (speak_started/ended/interrupted) tarayıcıya aktarır."""
    ctx = session_manager._sessions.get(interview_session_id)
    ev_type = str(event.get("type") or event.get("event_type") or "").strip()
    if not ev_type:
        return
    await session_manager.send_json_safe(
        interview_session_id,
        {
            "type": "liveavatar_event",
            "session_id": interview_session_id,
            "turn_id": ctx.current_turn_id if ctx else None,
            "event_type": ev_type,
            "event_id": event.get("source_event_id") or event.get("event_id"),
            "state": event.get("state"),
        },
    )


@router.get(
    "/tts/voices",
    summary="ElevenLabs çok dilli (TR) hazır ses kataloğunu ve otomatik cinsiyet eşleştirme varsayılanlarını döndürür",
)
async def list_tts_voices() -> Dict[str, Any]:
    return get_voice_catalog()


@router.post(
    "/{session_id}/voice",
    summary="Aktif mülakat oturumunun ses tonu ve avatar-ses otomatik eşleştirme ayarını canlı günceller",
)
async def update_session_voice_config(
    session_id: str,
    payload: VoiceConfigRequest,
) -> Dict[str, Any]:
    ctx = await session_manager.get_or_create_session(session_id=session_id)
    avatar_name = payload.avatar_name
    avatar_gender = payload.avatar_gender
    if payload.avatar_id and not (avatar_name or "").strip():
        meta = liveavatar_service.get_avatar_metadata(
            avatar_id=payload.avatar_id,
            fallback_name=avatar_name,
            fallback_gender=avatar_gender,
        )
        avatar_name = meta["name"] or avatar_name
        avatar_gender = meta["gender"] if meta["gender"] != "unknown" else avatar_gender

    async with ctx.lock:
        resolved = ctx.apply_voice_config(
            voice_mode=payload.voice_mode,
            voice_id=payload.voice_id,
            avatar_id=payload.avatar_id,
            avatar_name=avatar_name,
            avatar_gender=avatar_gender,
        )

    await session_manager.send_json_safe(
        session_id,
        {
            "type": "voice_config_updated",
            "session_id": session_id,
            **resolved,
        },
    )
    return {"session_id": session_id, **resolved}


@router.get(
    "/liveavatar/avatars",
    summary="HeyGen LiveAvatar hesabında kullanılabilir avatarları listeler",
)
async def list_liveavatar_avatars(
    page_size: int = Query(default=24, ge=1, le=50),
) -> Dict[str, Any]:
    return await liveavatar_service.list_avatars(page_size=page_size)


@router.post(
    "/{session_id}/avatar/liveavatar/start",
    summary="HeyGen LiveAvatar (LITE Mode + LiveKit) canlı oturumunu başlatır",
)
async def start_liveavatar_session(
    session_id: str,
    payload: Optional[LiveAvatarStartRequest] = None,
) -> Dict[str, Any]:
    ctx = await session_manager.get_or_create_session(session_id=session_id)
    quota = quota_service.check_session_quota(
        ctx.state.get("candidate_profile") or {},
        turn_count=int(ctx.state.get("turn_count") or 0),
        starting_liveavatar=True,
    )
    if "max_liveavatar_minutes" in quota["exceeded"]:
        raise HTTPException(
            status_code=429,
            detail="Oturum için izin verilen LiveAvatar süre kotası doldu.",
        )
    req = payload or LiveAvatarStartRequest()
    result = await liveavatar_service.start_session(
        interview_session_id=session_id,
        avatar_id=req.avatar_id,
        mode=req.mode,
        is_sandbox=req.is_sandbox,
        track_credits=ctx.state.get("candidate_profile", {}).get("conversation_mode") == "natural",
        event_callback=_forward_liveavatar_event_to_ws,
        avatar_name=req.avatar_name,
        avatar_gender=req.avatar_gender,
    )
    async with ctx.lock:
        prof = dict(ctx.state.get("candidate_profile") or {})
        if result.get("liveavatar_session_id"):
            prof["liveavatar_session_id"] = result["liveavatar_session_id"]
        if result.get("avatar_id"):
            prof["liveavatar_avatar_id"] = result.get("avatar_id")
            prof["liveavatar_avatar_name"] = result.get("avatar_name") or ""
            prof["liveavatar_avatar_gender"] = result.get("avatar_gender") or "unknown"
        if not result.get("is_mock") and result.get("liveavatar_session_id"):
            quota_service.start_liveavatar_usage(prof)
        ctx.state["candidate_profile"] = prof

        if prof.get("conversation_mode") == "natural":
            return {"session_id": session_id, **result}

        resolved_voice = ctx.apply_voice_config(
            voice_mode=req.voice_mode,
            voice_id=req.voice_id,
            avatar_id=result.get("avatar_id") or req.avatar_id,
            avatar_name=result.get("avatar_name") or req.avatar_name,
            avatar_gender=result.get("avatar_gender") or req.avatar_gender,
        )

    await session_manager.send_json_safe(
        session_id,
        {
            "type": "voice_config_updated",
            "session_id": session_id,
            **resolved_voice,
        },
    )

    return {
        "session_id": session_id,
        **result,
        "resolved_voice_id": resolved_voice["voice_id"],
        "resolved_voice_name": resolved_voice["voice_name"],
        "voice_mode": resolved_voice["voice_mode"],
        "avatar_gender": resolved_voice["avatar_gender"],
    }


@router.post(
    "/{session_id}/avatar/liveavatar/stop",
    summary="Aktif HeyGen LiveAvatar oturumunu ve kredi kullanımını güvenli şekilde kapatır",
)
async def stop_liveavatar_session(session_id: str) -> Dict[str, Any]:
    result = await liveavatar_service.stop_session(interview_session_id=session_id)
    ctx = session_manager._sessions.get(session_id)
    if ctx is not None:
        async with ctx.lock:
            prof = dict(ctx.state.get("candidate_profile") or {})
            quota_service.stop_liveavatar_usage(prof)
            ctx.state["candidate_profile"] = prof
    return {"session_id": session_id, **result}


@router.post(
    "/{session_id}/avatar/webrtc/new",
    summary="HeyGen Interactive Avatar WebRTC oturumu oluşturur (SDP offer & ICE sunucuları)",
)
async def create_avatar_webrtc_session(
    session_id: str,
    quality: str = Query(default="medium"),
    avatar_id: Optional[str] = Query(default=None),
) -> Dict[str, Any]:
    ctx = await session_manager.get_or_create_session(session_id=session_id)
    result = await media_service.create_heygen_streaming_session(
        quality=quality, avatar_id=avatar_id
    )
    if result.get("heygen_session_id"):
        async with ctx.lock:
            prof = dict(ctx.state.get("candidate_profile") or {})
            prof["heygen_session_id"] = result["heygen_session_id"]
            ctx.state["candidate_profile"] = prof
    return {"session_id": session_id, **result}


@router.post(
    "/{session_id}/avatar/webrtc/start",
    summary="Tarayıcı SDP Answer'ını HeyGen WebRTC oturumuna iletir",
)
async def start_avatar_webrtc_session(
    session_id: str,
    payload: HeyGenStartRequest,
) -> Dict[str, Any]:
    res = await media_service.start_heygen_streaming_session(
        heygen_session_id=payload.heygen_session_id,
        sdp_answer=payload.sdp,
    )
    return {"session_id": session_id, **res}


@router.post(
    "/{session_id}/avatar/webrtc/ice",
    summary="Tarayıcı WebRTC ICE adayını HeyGen'e iletir",
)
async def submit_avatar_webrtc_ice(
    session_id: str,
    payload: HeyGenIceRequest,
) -> Dict[str, Any]:
    res = await media_service.submit_heygen_ice_candidate(
        heygen_session_id=payload.heygen_session_id,
        candidate=payload.candidate,
    )
    return {"session_id": session_id, **res}


@router.post(
    "/{session_id}/avatar/webrtc/stop",
    summary="Aktif HeyGen WebRTC oturumunu kapatır",
)
async def stop_avatar_webrtc_session(
    session_id: str,
    payload: HeyGenStopRequest,
) -> Dict[str, Any]:
    res = await media_service.close_heygen_streaming_session(
        heygen_session_id=payload.heygen_session_id
    )
    return {"session_id": session_id, **res}
