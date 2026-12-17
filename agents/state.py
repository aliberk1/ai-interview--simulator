from enum import Enum
from typing import Annotated, Any, Dict, List, Optional, TypedDict
from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class InterviewStage(str, Enum):
    """Mülakat simülasyonunun aşamaları."""

    INTRODUCTION = "introduction"
    BACKGROUND = "background"
    TECHNICAL_DEEP_DIVE = "technical_deep_dive"
    SCENARIO_SIMULATION = "scenario_simulation"
    BEHAVIORAL = "behavioral"
    CANDIDATE_QUESTIONS = "candidate_questions"
    WRAP_UP = "wrap_up"


class InterviewState(TypedDict, total=False):
    """
    LangGraph mülakat durumu (state) şeması.
    - `messages`: `Annotated[List[AnyMessage], add_messages]` ile tüm konuşma geçmişini biriktirir.
    - `candidate_profile`: CV/RAG yetkinlikleri, adaptif zorluk, yüz/duygu telemetrisi ve direktör geçmişi.
    - `director_plan`: Interview Director düğümünün bu tur için seçtiği taktik hamle ve ton planı.
    - `is_interrupted`: Adayın mülakatçının sözünü kesme (barge-in / interrupt) bayrağı.
    """

    session_id: str
    candidate_name: str
    role_title: str
    current_stage: str
    messages: Annotated[List[AnyMessage], add_messages]
    candidate_profile: Dict[str, Any]
    director_plan: Optional[Dict[str, Any]]
    is_interrupted: bool
    interrupted_partial_response: Optional[str]
    interrupted_user_utterance: Optional[str]
    interruption_count: int
    rag_context: List[str]
    last_interviewer_response: str
    turn_count: int


def create_initial_state(
    session_id: str,
    candidate_name: str = "Aday",
    role_title: str = "Senior Backend Developer",
    candidate_profile: Optional[Dict[str, Any]] = None,
) -> InterviewState:
    """Yeni bir mülakat oturumu için başlangıç LangGraph durumunu oluşturur."""
    default_profile: Dict[str, Any] = {
        "detected_skills": [],
        "interview_language": "tr",
        "detected_sections": [],
        "retrieved_chunks": [],
        "retrieved_competencies": [],
        "active_topic_context": "",
        "active_rag_context": [],
    }
    if candidate_profile:
        default_profile.update(candidate_profile)

    return InterviewState(
        session_id=session_id,
        candidate_name=candidate_name,
        role_title=role_title,
        current_stage=InterviewStage.INTRODUCTION.value,
        messages=[],
        candidate_profile=default_profile,
        director_plan=None,
        is_interrupted=False,
        interrupted_partial_response=None,
        interrupted_user_utterance=None,
        interruption_count=0,
        rag_context=[],
        last_interviewer_response="",
        turn_count=0,
    )
