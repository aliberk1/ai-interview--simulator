from services.live_plan import remember
from services.session_manager import ConnectionSessionManager


async def test_memory(monkeypatch):
    from importlib import import_module

    monkeypatch.setattr(import_module("services.session_manager"), "is_db_online", lambda: False)
    manager = ConnectionSessionManager()
    ctx = await manager.get_or_create_session("first")
    profile = ctx.state["candidate_profile"]
    for turn in range(1, 14):
        remember(
            profile, turn, "Performansı yüzde 40 artırdık" if turn == 1 else "yanıt", "katkın?"
        )
    remember(profile, 1, "tekrar", "")
    ctx.state["turn_count"] = 13
    await manager.persist_session_snapshot("first")
    manager._sessions.pop("first")
    restored = await manager.restore_session_history("first")
    notes = restored["candidate_profile"]["live_notes"]
    assert len(notes) == 13 and "40" in notes[0]["answer"]
    other = await manager.get_or_create_session("second")
    assert not other.state["candidate_profile"].get("live_notes")
    manager._sessions.pop("first")
    manager._session_archive.pop("first")
    assert await manager.restore_session_history("first") is None


def test_claims():
    from services.live_plan import claim_question

    p = {}
    remember(p, 1, "Performansı yüzde 40 artırdık", "")
    assert p["live_notes"][0]["pending"] == ["measurement", "ownership"]
    assert "ölçtünüz" in claim_question(p["live_notes"])
    remember(p, 2, "p95 ile ölçtük", "")
    assert p["live_notes"][0]["pending"] == ["ownership"]
    assert "senin" in claim_question(p["live_notes"])
    remember(p, 3, "İndeks ekledim", "")
    remember(p, 4, "Baskıyı seviyorum", "")
    assert not claim_question(p["live_notes"])
    remember(p, 5, "Sürekli teslim baskısı yüzünden ayrıldım", "")
    assert "farkı" in claim_question(p["live_notes"])
    remember(p, 6, "Kısa süreli baskı farklı", "")
    assert p["live_notes"][3]["sources"] == {"clarify": 6}
    assert not claim_question(p["live_notes"])


async def test_both_paths(monkeypatch):
    from agents.graph import interviewer_llm_node, stream_interviewer_sentences
    from services.live_plan import guide

    p = {}
    remember(p, 1, "Performansı yüzde 40 artırdık", "")
    plan = {}
    guide(p, plan, "Backend")
    state = dict(candidate_profile=p, director_plan=plan)
    normal = await interviewer_llm_node(state)
    stream = [s async for s in stream_interviewer_sentences(state, "", "background")]
    assert stream == [normal["last_interviewer_response"]]
    assert "ölçtünüz" in stream[0]
    for minutes, stage in [(2, "candidate_questions"), (0, "wrap_up")]:
        p["live_minutes"] = minutes
        guide(p, plan, "Backend")
        assert plan["next_stage"] == stage


from services.live_plan import guide  # noqa: E402


def step(p, text, role="Backend"):
    remember(p, len(p.get("live_notes", [])) + 1, text, "")
    plan = {}
    guide(p, plan, role)
    p["last_director_plan"] = plan
    return plan["live_question"]


def test_persona_company():
    questions = []
    for style in ["skeptic", "founder"]:
        p = {"interviewer_persona": style}
        step(p, "Merhaba")
        questions.append(step(p, "Çalıştık"))
        assert "altı" in step(p, "Ekip kaç kişi?")
        assert "altı" in step(p, "Takım kaç kişi?")
    assert len(set(questions)) == 2
    p = {"job_description_text": "Ekip 8 kişi"}
    assert "8" in step(p, "Ekip kaç kişi?")
    assert "belirtilmemiş" in step(p, "Maaş nedir?")


def test_cases():
    p = {}
    assert "iki kez" in step(p, "Ödeme sistemi")
    assert "Log" in step(p, "Log okurum")
    assert "müşteriye" in step(p, "Tekrar için idempotency")
    step(p, "İade süresini belirtirim")
    assert p["live_cases"][0]["done"]
    for choice, expect in [("mesai", "kalamıyor"), ("kapsam", "Müşteri")]:
        p = {}
        step(p, "Teslim sıkıntısı")
        assert expect in step(p, choice)
        step(p, "Anlaştık")
        assert p["live_cases"][0]["done"]
    assert "arkadaşın" in step({}, "Ekip çatışması", "Satış")


def test_salary():
    for answer, status in [
        ("Kabul etmiyorum", "declined"),
        ("Süre istiyorum", "pending"),
        ("Kabul", "accepted"),
    ]:
        p = {}
        assert "55 bin" in step(p, "Maaş beklentim 60 bin TL")
        assert "52 bin" in step(p, "52.000 TL")
        step(p, answer)
        assert p["live_offer"] == status


def test_pressure():
    answers = [step({"live_pressure": v}, "Performansı %40 artırdık") for v in (1, 5, 1)]
    assert answers[0] == answers[2] != answers[1]


def test_conversation():
    assert "ilk adım" in step({}, "Anlamadım")
    assert "kısaca" in step({}, "örnek " * 122)


def test_report_retry():
    from services.live_plan import evidence
    from services.replay_coaching_service import build_session_replay_payload
    from copy import deepcopy

    p = {}
    for t in ["İndeks ekledim", "İtiraz ettim", "Maaş beklentim 60 bin TL"]:
        step(p, t)
    rows = evidence(p)
    for idx, key in enumerate(["bireysel katkı", "itiraz", "pazarlık"], 1):
        assert rows[key][0]["turn"] == idx and rows[key][0]["at"] and rows[key][0]["tip"]
    assert not rows["etik"]
    record = dict(
        session_id="test",
        candidate_profile=p,
        messages=[dict(role="candidate", content="İndeks ekledim")],
    )
    old = deepcopy(record)
    replay = build_session_replay_payload(record)
    assert len(replay["turns"][0]["practice_profiles"]) == 9
    assert old == record


async def test_controls_reconnect():
    import asyncio
    import uuid
    from routers.ws_interview import interview_websocket_endpoint
    from services.session_manager import session_manager
    from tests.test_interrupt_flow import MockAsyncWebSocket

    sid = str(uuid.uuid4())
    for attempt in range(2):
        if attempt:
            # The room loads the authorized history endpoint before reconnecting.
            assert await session_manager.restore_session_history(sid)
        ws = MockAsyncWebSocket()
        task = asyncio.create_task(interview_websocket_endpoint(ws, sid))
        try:
            assert (await ws.client_receive_json())["type"] == "session_connected"
            ctx = await session_manager.get_or_create_session(sid)
            if not attempt:
                for level, opt in [(1, False), (5, False), (5, True), (1, False)]:
                    await ws.client_send_json(dict(type="live_pressure", level=level, opt_in=opt))
                    if level != 5 or opt:
                        assert (await ws.client_receive_json())["level"] == level
            else:
                assert ctx.state["candidate_profile"]["live_notes"][0]["turn"] == 1
                ctx.state["candidate_profile"]["live_minutes"] = 0
            message = dict(
                type="candidate_input", text="Performansı %40 artırdık", event_id=str(attempt)
            )
            await ws.client_send_json(message)
            await ws.client_send_json(message)
            while (await ws.client_receive_json())["type"] != "interviewer_turn_complete":
                pass
            assert len(ctx.state["candidate_profile"]["live_notes"]) == attempt + 1
            if attempt:
                assert ctx.state["current_stage"] == "wrap_up"
            else:
                assert "Acele" in ctx.state["last_interviewer_response"]
        finally:
            await ws.client_close()
            await asyncio.wait_for(task, 5)
            session_manager._sessions.pop(sid, None)
    session_manager._session_archive.pop(sid, None)


async def test_five_interviews():
    from agents.state import create_initial_state
    from agents.graph import run_interview_turn
    from services.evaluation_service import generate_interview_evaluation

    for label, answer, expected, key in [
        (
            "kariyer",
            "Kariyerimde yeni bir sorumluluk almak için ekip değiştirdim",
            "kariyer kararında",
            "motivasyon",
        ),
        ("katkı", "Performansı yüzde 40 artırdık", "ölçtünüz", "bireysel katkı"),
        ("kriz", "Ödeme sırasında çift tahsilat sorununu araştırdım", "iki kez", "teknik"),
        ("baskı", "Performansı yüzde 40 artırdık", "Süren kısıtlı", "bireysel katkı"),
        ("pazarlık", "Maaş beklentim 60 bin TL", "55 bin", "pazarlık"),
    ]:
        state = create_initial_state(
            label,
            "Test",
            "Backend",
            dict(detected_skills=["Python"], live_pressure=5 if label == "baskı" else 2),
        )
        for text in ["Merhaba", answer]:
            state = await run_interview_turn(state, text)
        follow = state["last_interviewer_response"]
        assert expected in follow, follow
        report = await generate_interview_evaluation(state)
        assert report["live_evidence"][key][0]["turn"] == 2
        assert all(d["sources"] or d["score"] is None for d in report["dimensions"].values())
        print(label, follow, key)


def test_spoken_questions_and_scope():
    assert "altı" in step({}, "Ekip kaç kişi")
    p = {}
    step(p, "Performansı yüzde 40 artırdık")
    step(p, "Ölçümü bilmiyorum")
    step(p, "Ben de bilmiyorum")
    step(p, "Farklı bir projede p95 ölçtüm")
    assert p["live_notes"][0]["pending"] == ["measurement", "ownership"]
