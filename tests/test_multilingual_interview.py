import pytest
from pydantic import ValidationError
from langchain_core.messages import HumanMessage, AIMessage
from agents.state import create_initial_state
from agents.graph import _build_interviewer_system_prompt, _generate_context_aware_fallback_response
from schemas.interview import CreateInterviewRequest
from services.evaluation_service import generate_interview_evaluation
from services.replay_coaching_service import _heuristic_turn_coaching


def test_language_validation():
    assert CreateInterviewRequest(candidate_name="Test", consent=True).interview_language == "tr"
    with pytest.raises(ValidationError):
        CreateInterviewRequest(candidate_name="Test", consent=True, interview_language="xx")


async def test_english_interview():
    profile = {"interview_language": "en"}
    state = create_initial_state("english", candidate_profile=profile)
    assert "Respond only in natural English" in _build_interviewer_system_prompt(
        state, "introduction"
    )
    assert "Welcome" in _generate_context_aware_fallback_response(state, "introduction")
    state["messages"] = [
        AIMessage(content="Which database?"),
        HumanMessage(content="PostgreSQL served 200 requests a second."),
    ]
    report = await generate_interview_evaluation(state)
    assert "Interview scorecard" in report["markdown_report"]
    assert "Local assessment" in report["executive_summary"]
    turn = dict(
        turn_index=1,
        stage="background",
        depth_score=55,
        difficulty_level="mid",
        candidate_answer="I used PostgreSQL.",
    )
    coaching = _heuristic_turn_coaching(turn, state)
    assert "Which alternative" in coaching["follow_up_drill_question"]


async def test_language_persists_at_creation():
    from unittest.mock import AsyncMock, Mock
    from routers.sessions import create_interview_session
    from services.session_manager import session_manager

    db = Mock()
    db.commit = AsyncMock()
    result = await create_interview_session(
        CreateInterviewRequest(candidate_name="Test", consent=True, interview_language="en"), db=db, current_user=None
    )
    ctx = await session_manager.get_or_create_session(result.session_id)
    assert result.interview_language == ctx.state["candidate_profile"]["interview_language"] == "en"
    assert db.add.call_args.args[0].state_snapshot["candidate_profile"]["interview_language"] == "en"
