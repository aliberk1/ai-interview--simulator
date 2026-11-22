"""Compatibility entry point for the interview API and existing imports."""
from fastapi import APIRouter
from schemas.interview import *
from routers.sessions import router as sessions_router, create_interview_session, list_interview_sessions, get_interview_history, get_interview_state, list_interview_presets, update_session_interview_config, upload_session_job_description, get_session_gap_analysis, get_session_adaptive_progress, update_session_difficulty
from routers.analytics import router as analytics_router, create_interview_report, get_interview_report, get_interviews_analytics_overview, get_single_session_analytics, export_interview_report, get_session_replay, coach_session_replay
from routers.coding import router as coding_router, get_coding_challenges_catalog, run_session_code_sandbox
from routers.avatar import router as avatar_router, _forward_liveavatar_event_to_ws, list_tts_voices, update_session_voice_config, list_liveavatar_avatars, start_liveavatar_session, stop_liveavatar_session, create_avatar_webrtc_session, start_avatar_webrtc_session, submit_avatar_webrtc_ice, stop_avatar_webrtc_session
from routers.rag import router as rag_router, add_session_document, get_session_documents, upload_candidate_resume_pdf, search_session_rag_chunks
from routers.ws_interview import router as ws_interview_router, transcribe_session_audio_stt, _stream_interviewer_turn, interview_websocket_endpoint

router = APIRouter()
router.include_router(sessions_router)
router.include_router(analytics_router)
router.include_router(coding_router)
router.include_router(avatar_router)
router.include_router(rag_router)
router.include_router(ws_interview_router)
