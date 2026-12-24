from typing import Annotated
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import select
from db.models import QuestionBank

DIMENSIONS = (
    "technical_depth",
    "system_design",
    "analytical_problem_solving",
    "communication_clarity",
    "adaptability_curveball",
)


class BankInput(BaseModel):
    role_title: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)
    ]
    questions: list[
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
    ] = Field(min_length=1, max_length=20)
    weights: dict[str, Annotated[int, Field(strict=True, ge=0, le=100)]]

    @model_validator(mode="after")
    def validate_bank(self):
        if set(self.weights) != set(DIMENSIONS) or sum(self.weights.values()) != 100:
            raise ValueError("Beş yetkinliğin ağırlıkları toplamı 100 olmalı.")
        if len({q.casefold() for q in self.questions}) != len(self.questions):
            raise ValueError("Aynı soru birden fazla kez kullanılamaz.")
        return self


def scoped(user):
    if not user or not user.get("org_id"):
        raise HTTPException(403, "Şirket üyeliği gerekli.")
    return select(QuestionBank).where(QuestionBank.org_id == UUID(str(user["org_id"])))


async def lookup(db, user, bank_id):
    bank = await db.scalar(scoped(user).where(QuestionBank.id == bank_id))
    if not bank:
        raise HTTPException(404, "Soru bankası bulunamadı.")
    return bank


def snapshot(bank):
    return dict(
        id=str(bank.id),
        role_title=bank.role_title,
        questions=list(bank.questions),
        weights=dict(bank.weights),
    )


def next_required(state):
    bank = (state.get("candidate_profile") or {}).get("question_bank") or {}
    asked = {
        m.content.strip()
        for m in state.get("messages", [])
        if getattr(m, "type", "") == "ai" and isinstance(m.content, str)
    }
    return next((q for q in bank.get("questions", []) if q not in asked), None)


def weighted_score(report, bank):
    weights = bank["weights"]
    measured = [(report["dimensions"][key]["score"], weight) for key, weight in weights.items()
                if weight > 0 and report["dimensions"].get(key, {}).get("score") is not None]
    total = sum(weight for _, weight in measured)
    return round(sum(score * weight for score, weight in measured) / total) if total else None
