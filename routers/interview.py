"""Compatibility entry point for the interview API and existing imports."""

from fastapi import APIRouter

from routers.analytics import (
    router as analytics_router,
    coach_session_replay,
    create_interview_report,
    export_interview_report,
    get_interview_report,
    get_interviews_analytics_overview,
    get_session_replay,
    get_single_session_analytics,
)
from routers.avatar import (
    router as avatar_router,
    _forward_liveavatar_event_to_ws,
    create_avatar_webrtc_session,
    list_liveavatar_avatars,
    list_tts_voices,
    start_avatar_webrtc_session,
    start_liveavatar_session,
    stop_avatar_webrtc_session,
    stop_liveavatar_session,
    submit_avatar_webrtc_ice,
    update_session_voice_config,
)
from routers.coding import (
    router as coding_router,
    get_coding_challenges_catalog,
    run_session_code_sandbox,
)
from routers.rag import (
    router as rag_router,
    add_session_document,
    get_session_documents,
    search_session_rag_chunks,
    upload_candidate_resume_pdf,
)
from routers.sessions import (
    router as sessions_router,
    create_interview_session,
    get_interview_history,
    get_interview_state,
    get_session_adaptive_progress,
    get_session_gap_analysis,
    list_interview_presets,
    list_interview_sessions,
    stream_turn_recording,
    update_session_difficulty,
    update_session_interview_config,
    upload_session_job_description,
    upload_turn_recording,
)
from routers.ws_interview import (
    router as ws_interview_router,
    _stream_interviewer_turn,
    interview_websocket_endpoint,
    transcribe_session_audio_stt,
)
from schemas.interview import (
    CodeRunRequest,
    CreateInterviewRequest,
    CreateInterviewResponse,
    DifficultyConfigRequest,
    HeyGenIceRequest,
    HeyGenStartRequest,
    HeyGenStopRequest,
    IngestDocumentRequest,
    InterviewConfigRequest,
    JobDescriptionRequest,
    LiveAvatarStartRequest,
    RagSearchRequest,
    ReplayCoachRequest,
    ResumeChunkPreview,
    ResumeUploadResponse,
    VoiceConfigRequest,
)

__all__ = [
    "router",
    "coach_session_replay",
    "create_interview_report",
    "export_interview_report",
    "get_interview_report",
    "get_interviews_analytics_overview",
    "get_session_replay",
    "get_single_session_analytics",
    "_forward_liveavatar_event_to_ws",
    "create_avatar_webrtc_session",
    "list_liveavatar_avatars",
    "list_tts_voices",
    "start_avatar_webrtc_session",
    "start_liveavatar_session",
    "stop_avatar_webrtc_session",
    "stop_liveavatar_session",
    "submit_avatar_webrtc_ice",
    "update_session_voice_config",
    "get_coding_challenges_catalog",
    "run_session_code_sandbox",
    "add_session_document",
    "get_session_documents",
    "search_session_rag_chunks",
    "upload_candidate_resume_pdf",
    "create_interview_session",
    "get_interview_history",
    "get_interview_state",
    "get_session_adaptive_progress",
    "get_session_gap_analysis",
    "list_interview_presets",
    "list_interview_sessions",
    "stream_turn_recording",
    "update_session_difficulty",
    "update_session_interview_config",
    "upload_session_job_description",
    "upload_turn_recording",
    "_stream_interviewer_turn",
    "interview_websocket_endpoint",
    "transcribe_session_audio_stt",
    "CodeRunRequest",
    "CreateInterviewRequest",
    "CreateInterviewResponse",
    "DifficultyConfigRequest",
    "HeyGenIceRequest",
    "HeyGenStartRequest",
    "HeyGenStopRequest",
    "IngestDocumentRequest",
    "InterviewConfigRequest",
    "JobDescriptionRequest",
    "LiveAvatarStartRequest",
    "RagSearchRequest",
    "ReplayCoachRequest",
    "ResumeChunkPreview",
    "ResumeUploadResponse",
    "VoiceConfigRequest",
]

router = APIRouter()
router.include_router(sessions_router)
router.include_router(analytics_router)
router.include_router(coding_router)
router.include_router(avatar_router)
router.include_router(rag_router)
router.include_router(ws_interview_router)
