import logging
from typing import Any, Dict, Optional
from fastapi import APIRouter, Query
from services.code_sandbox_service import execute_code_sandboxed, list_coding_challenges
from services.session_manager import session_manager
from schemas.interview import CodeRunRequest

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/interviews", tags=["interviews"])


@router.get(
    "/challenges",
    summary="Canlı kodlama sandbox'ı için hazır teknik görevleri ve Python/JavaScript başlangıç şablonlarını döndürür",
)
async def get_coding_challenges_catalog(
    preset_id: Optional[str] = Query(default=None),
) -> Dict[str, Any]:
    challenges = list_coding_challenges(preset_id=preset_id)
    return {
        "total": len(challenges),
        "challenges": challenges,
    }


@router.post(
    "/{session_id}/code/run",
    summary="Adayın kodunu izole ve zaman aşımı korumalı sandbox'ta çalıştırır, varsa görev birim testlerini koşar",
)
async def run_session_code_sandbox(
    session_id: str,
    payload: CodeRunRequest,
) -> Dict[str, Any]:
    ctx = await session_manager.get_or_create_session(session_id=session_id)
    result = await execute_code_sandboxed(
        code=payload.code,
        language=payload.language,
        challenge_id=payload.challenge_id,
        timeout_seconds=payload.timeout_seconds,
    )
    async with ctx.lock:
        profile = dict(ctx.state.get("candidate_profile") or {})
        profile["latest_code_execution"] = result
        ctx.state["candidate_profile"] = profile

    await session_manager.send_json_safe(
        session_id,
        {
            "type": "code_execution_result",
            "session_id": session_id,
            **result,
        },
    )
    return {
        "session_id": session_id,
        **result,
    }
