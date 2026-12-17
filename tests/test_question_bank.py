from uuid import uuid4
from unittest.mock import AsyncMock, Mock
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from langchain_core.messages import AIMessage, HumanMessage

from services.question_bank_service import DIMENSIONS, BankInput, next_required
from services.evaluation_service import generate_interview_evaluation
from routers.sessions import save_bank, delete_bank, list_banks
from agents.graph import interviewer_llm_node, stream_interviewer_sentences
from agents.state import create_initial_state


def example():
    return BankInput(
        role_title="Backend",
        questions=["Question A?", "Question B?"],
        weights=dict(zip(DIMENSIONS, [80, 20, 0, 0, 0])),
    )


async def test_order_and_weighted_result():
    state = create_initial_state("bank")
    assert next_required(state) is None
    state["candidate_profile"]["question_bank"] = example().model_dump()
    first = await interviewer_llm_node(state)
    assert first["last_interviewer_response"] == "Question A?"
    state["messages"] = [AIMessage(content="Question A?"), HumanMessage(content="I used Redis.")]
    assert [q async for q in stream_interviewer_sentences(state, "", "background")] == [
        "Question B?"
    ]
    state["messages"].append(AIMessage(content="Question B?"))
    assert not next_required(state)
    report = await generate_interview_evaluation(state)
    dims = report["dimensions"]
    assert report["overall_score"] == round(
        (dims["technical_depth"]["score"] * 80 + dims["system_design"]["score"] * 20) / 100
    )


async def test_crud_and_org():
    db = Mock()
    db.commit = AsyncMock()
    db.refresh = AsyncMock()
    db.delete = AsyncMock()
    user = {"org_id": str(uuid4())}
    await save_bank(example(), db=db, user=user)
    bank = db.add.call_args.args[0]
    bank.id = uuid4()
    db.scalar = AsyncMock(return_value=bank)
    db.scalars = AsyncMock(return_value=[bank])
    assert (await list_banks(db, user))[0]["id"] == str(bank.id)
    update = example()
    update.questions = ["New?"]
    assert (await save_bank(update, bank.id, db, user))["questions"] == ["New?"]
    assert bank.org_id in db.scalar.call_args.args[0].compile().params.values()
    await delete_bank(bank.id, db, user)
    db.delete.assert_awaited_once_with(bank)
    db.scalar.return_value = None
    with pytest.raises(HTTPException):
        await delete_bank(bank.id, db, {"org_id": str(uuid4())})
    with pytest.raises(ValidationError):
        BankInput(role_title="test", questions=["a"], weights={"system_design": 100})
