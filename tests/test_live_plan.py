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
    assert "sizin" in claim_question(p["live_notes"])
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


def test_short_answers_do_not_restart_persona_or_topic_questions():
    for pressure in (2, 4):
        p = {"interviewer_persona": "challenger", "live_pressure": pressure}
        step(p, "Merhaba")
        questions = [step(p, "Bilmiyorum") for _ in range(12)]
        assert len(set(questions)) == len(questions)
        assert "Sonucu nasıl değerlendirdin?" not in questions
        assert "teknik" in p["last_director_plan"]["missing"]
        assert "analiz" in {n["topic"] for n in p["live_notes"]}


async def test_generated_questions_in_both_paths(monkeypatch):
    from importlib import import_module

    graph = import_module("agents.graph")
    monkeypatch.setattr(graph.settings, "LLM_PROVIDER", "gemini")
    answer = "Redis kullandım"
    previous = "Önbellek için ne seçtin?"
    generated = "Redis anahtarlarının ömrünü hangi veriye göre belirledin?"
    profile = {"interviewer_persona": "challenger"}
    step(profile, "Merhaba")
    state = dict(
        candidate_profile=profile, turn_count=1, last_interviewer_response=previous,
        messages=[graph.AIMessage(content=previous), graph.HumanMessage(content=answer)],
    )

    async def director(**kwargs):
        return dict(tactical_move="probe_deeper", next_stage="behavioral", micro_goal="Önbellek")

    async def model(system_prompt, messages):
        assert "Önbellek" in system_prompt
        assert "riskini nasıl" not in system_prompt
        assert [m.content for m in messages] == [previous, answer]
        return generated

    async def tokens(system_prompt, messages, **kwargs):
        if result := await model(system_prompt, messages):
            yield result

    monkeypatch.setattr(graph, "plan_next_interview_move", director)
    monkeypatch.setattr(graph, "_call_external_llm", model)
    monkeypatch.setattr(graph, "stream_external_llm_tokens", tokens)
    state.update(await graph.interview_director_node(state))
    assert state["director_plan"]["generate_question"]
    fallback = "Bu seçimi yaparken hangi gereksinim belirleyici oldu?"
    for generated, expected in [
        (generated, generated), (None, fallback),
        ("Peki, önbellek için ne seçtin?", fallback),
        (generated + " Bir de neden?", generated),
        ("Ekip ikna oldu mu, süreç nasıl sonuçlandı?", "Ekip ikna oldu mu?"),
        ("Redis mi, PostgreSQL mi?", "Redis mi, PostgreSQL mi?"),
    ]:
        normal = await graph.interviewer_llm_node(state)
        stream = [s async for s in graph.stream_interviewer_sentences(state, "", "behavioral")]
        assert normal["last_interviewer_response"] == expected
        assert " ".join(stream) == expected
        assert 1 <= len(stream) <= 2


def test_live_goals_exclude_scripted_questions():
    for answer, expected in [
        ("Maaş beklentim 60 bin TL", "55 bin TL"),
        ("Ödeme sistemi", "Son yanıt"),
        ("Performansı yüzde 40 artırdık", "Son yanıt"),
    ]:
        p = {}
        remember(p, 1, answer, "")
        plan = dict(tactical_move="situational_roleplay")
        guide(p, plan, "Backend", generate=True)
        assert not plan["live_question"]
        assert expected in plan["micro_goal"]
        assert "?" not in plan["micro_goal"]
        assert not p.get("live_cases")
        assert "claim_turn" not in plan


async def test_director_uses_evidence_not_keywords(monkeypatch):
    import json
    import httpx
    from services.interview_director import plan_next_interview_move, settings

    monkeypatch.setattr(settings, "LLM_PROVIDER", "gemini")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "A" * 40)
    result = dict(
        tactical_move="behavioral_judgment", next_stage="behavioral", target="ekip",
        evidence_turn=1, covered=["teknik", "bilinmeyen"], intent="interview",
        director_rationale="Ölçümü açıkladın. Ekibin katkısını anlamak istiyorum.",
        micro_goal="Ekip içi görev paylaşımı",
    )
    prompts = []

    async def post(self, url, **kwargs):
        prompts.append(kwargs["json"]["contents"][0]["parts"][0]["text"])
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "candidates": [{"content": {"parts": [{"text": "{"}, {"text": json.dumps(result)[1:]}]}}]
        })

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    profile = {}

    async def decide(turn, answer):
        remember(profile, turn, answer, "")
        plan = await plan_next_interview_move(
            current_stage="background", next_turn_count=turn, user_text=answer,
            messages=[], candidate_profile=profile, role_title="Backend",
        )
        guide(profile, plan, "Backend", generate=True)
        profile["last_director_plan"] = plan
        return plan

    first = await decide(1, "p95 ölçtüm")
    assert first["decided_by"] == "llm_director_gemini"
    assert first["covered"] == ["teknik"]
    assert "teknik" not in first["missing"]
    result["detail"] = "performansını yüzde 40 artırdık"
    second = await decide(2, "Ödeme performansını yüzde 40 artırdık")
    assert "p95 ölçtüm" in prompts[-1]
    assert second["evidence_turn"] == 1
    assert second["micro_goal"] == result["micro_goal"]
    assert second["target"] == "ekip" and "ekip" in second["missing"]
    assert profile["live_notes"][1]["detail"] == result["detail"]
    result["detail"] = "uydurulan bir sonuç"
    result["evidence_turn"] = 999
    third = await decide(3, "Ekip kaç kişi diye bana sordular?")
    assert third["evidence_turn"] is None and not third["detail"]
    assert "detail" not in profile["live_notes"][-1]
    for turn in range(4, 17):
        remember(profile, turn, "İlgisiz başka proje", "")
    result.update(evidence_turn=17, related_turn=2, gap="Ölçümde ekip katkısı")
    later = await decide(17, "Aynı ödeme projesinde ekip küçüldü")
    assert result["gap"] == later["gap"]
    assert "performansını yüzde 40 artırdık" in prompts[-1]
    from agents.graph import _conversation_messages, _conversation_prompt, HumanMessage

    prompt = _conversation_prompt("", dict(director_plan=later, candidate_profile=profile))
    assert "Ödeme performansını yüzde 40 artırdık" in prompt
    assert "Aynı ödeme projesinde ekip küçüldü" in prompt
    assert result["gap"] in prompt
    assert "İlgisiz başka proje" not in prompt
    assert "uydurulan bir sonuç" not in prompt
    messages = [HumanMessage(content=n["answer"]) for n in profile["live_notes"]]
    restored = _conversation_messages(dict(director_plan=later, candidate_profile=profile, messages=messages))
    assert restored[0].content == messages[1].content and restored[-1] == messages[-1]
    assert len(restored) <= 10
    profile["live_minutes"] = 0
    assert (await decide(18, "Devam"))["decided_by"] == "session"
    result.clear()
    profile["live_minutes"] = 30
    profile.pop("last_director_plan")
    fallback = await decide(19, "Devam")
    assert fallback["decided_by"] == "deterministic_director"
    assert fallback["next_stage"] != "wrap_up"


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
    p = {"job_description_text": "Ekip kod incelemesi yapar. Haftada iki gün ofiste çalışılır."}
    assert "belirtilmemiş" in step(p, "Ofis günlerinin hangileri olduğu belirtilmiş mi?")
    assert "belirtilmemiş" in step(p, "Ekip kaç kişi?")
    assert "iki gün" in step(p, "Haftada kaç gün ofiste çalışılıyor")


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
                assert (await ws.client_receive_json(timeout=10))["type"] == "interview_completed"
                assert ctx.state["current_stage"] == "completed"
            else:
                assert "Acele" in ctx.state["last_interviewer_response"]
        finally:
            await ws.client_close()
            await asyncio.wait_for(task, 5)
            session_manager._sessions.pop(sid, None)
    session_manager._session_archive.pop(sid, None)


INTERVIEW_CASES = [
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
]


async def test_five_interviews():
    from agents.state import create_initial_state
    from agents.graph import run_interview_turn
    from services.evaluation_service import generate_interview_evaluation

    for label, answer, expected, key in INTERVIEW_CASES:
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


async def test_timed_interview_follows_one_clock_and_answers_before_closing(monkeypatch):
    from importlib import import_module

    graph = import_module("agents.graph")
    monkeypatch.setattr(graph.settings, "LLM_PROVIDER", "gemini")
    profile = dict(
        duration_minutes=11, live_minutes=3, interview_started_at=1000,
        job_description_text="Python ve PostgreSQL. Ekip kod incelemesi yapar. Haftada iki gün ofiste çalışılır.",
    )
    state = dict(candidate_profile=profile, last_interviewer_response="Son projeniz neydi?")

    async def director(current_stage, user_text, **kwargs):
        assert current_stage == expected_stage
        return dict(
            decided_by="llm_director_gemini", target="teknik", micro_goal="Takip",
            next_stage="technical_deep_dive", intent="finish" if "ofis" in user_text else "interview",
        )

    async def empty(**kwargs):
        yield ""

    monkeypatch.setattr(graph, "plan_next_interview_move", director)
    monkeypatch.setattr(graph, "stream_external_llm_tokens", empty)
    for index, (elapsed, expected_stage, answer, expected) in enumerate([
        (80, "background", "Ödeme sorgularını hızlandırdık.", "hangi ölçümle"),
        (250, "technical_deep_dive", "P95 süresi 300 milisaniyeye indi.", "yük koşullarını"),
        (540, "behavioral", "Bu ayrıntıyı hatırlamıyorum, geçelim.", "ekip arkadaşın"),
        (580, "candidate_questions", "Bu kararı birlikte aldık.", "rol veya ekip"),
        (600, "candidate_questions", "Haftada kaç gün ofiste çalışılıyor?", "Haftada iki gün ofiste çalışılır."),
        (640, "wrap_up", "Teşekkür ederim.", "tamamlıyoruz"),
    ]):
        monkeypatch.setattr("services.adaptive_engine.time.time", lambda: 1000 + elapsed)
        state.update(turn_count=index, messages=[graph.HumanMessage(content=answer)])
        state.update(await graph.interview_director_node(state))
        plan = state["director_plan"]
        assert plan["next_stage"] == expected_stage and plan["remaining_seconds"] == 660 - elapsed
        parts = [s async for s in graph.stream_interviewer_sentences(state, "", expected_stage)]
        text = " ".join(parts)
        assert expected in text
        if "ofis" in answer:
            assert text == expected
        state.update(current_stage=expected_stage, last_interviewer_response=text)


def test_candidate_can_end_early_without_model():
    p = {}
    step(p, "Merhaba")
    step(p, "Teşekkürler, görüşmeyi sonlandıralım.")
    assert p["last_director_plan"]["next_stage"] == "wrap_up"
