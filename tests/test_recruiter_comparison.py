from uuid import uuid4

import pytest
from fastapi import HTTPException
from routers.analytics import compare_candidates, session_manager


async def test_compares_only_same_organization(monkeypatch):
    ids = [str(uuid4()), str(uuid4())]
    org = str(uuid4())
    owners = dict.fromkeys(ids, org)
    calls = []

    async def owner(sid):
        return owners.get(sid)

    async def restore(sid):
        calls.append(sid)
        return {
            "org_id": org,
            "candidate_profile": {
                "evaluation_report": {"dimensions": {"technical_depth": {"score": 0}}},
                "jd_gap_analysis": {"match_score": 85},
                "latest_code_execution": {"status": "passed", "tests_passed": 3, "tests_total": 3},
                "email": "private",
            },
        }

    monkeypatch.setattr(session_manager, "get_session_org_id", owner)
    monkeypatch.setattr(session_manager, "restore_session_history", restore)
    user = {"org_id": org, "role": "recruiter"}
    result = await compare_candidates(",".join(ids), user)
    assert len(result["candidates"]) == 2
    row = result["candidates"][0]
    assert row["technical_depth"] == 0 and row["communication_clarity"] is None
    assert row["jd_match"] == 85 and row["tests"] == "3/3"
    assert "email" not in row
    calls.clear()
    owners[ids[1]] = str(uuid4())
    for selection, status in [(",".join(ids), 404), ("bad", 422), (ids[0], 422)]:
        with pytest.raises(HTTPException) as error:
            await compare_candidates(selection, user)
        assert error.value.status_code == status
    assert not calls
