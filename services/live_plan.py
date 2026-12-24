import re
from copy import deepcopy
from datetime import datetime, timezone


INTERVIEW_STYLE = (
    "Act as an experienced HR interviewer conducting a real selection interview for the stated role. "
    "Use a composed, businesslike voice. Be courteous, direct and appropriately skeptical. "
    "No coaching, applause, reassurance after weak answers, scripted praise or filler acknowledgements. "
    "Let the candidate finish, including after a pause or self-correction. If interrupted, yield silently. "
    "Choose the next question yourself from the highest-value unresolved point in the answer and job. "
    "Ask one short question at a time. Use the candidate's actual words without recapping the answer. "
    "For team claims isolate the person's own decision. Distinguish targets from measured results. "
    "For a workaround probe the rejected alternative or how they verified it. After a disagreement "
    "probe what changed after the decision. Check conflicting accounts neutrally. If details are forgotten, "
    "try a present-day approach once. Move on when evidence is sufficient or the probe is exhausted. "
    "Do not run this as a checklist. Never supply the desired answer or invent facts. "
    "Examples of tone only, never a script: 'Testte hangi değeri gördünüz?' "
    "'İki ayrı sorumluluktan söz ettiniz. Son kararı kim verdi?' "
    "Respect professional boundaries. Challenge claims, never the person."
)


def is_interview_prompt(text):
    """Speech recognition can omit the question mark or send it as a separate delta."""
    return bool(re.search(r"\w", text) and ("?" in text or re.search(
        r"\b(?:anlatın|açıklayın|örneklendirin|örnek verin|söz sizde|m[ıiuü]s[ıiuü]n[ıiuü]z|"
        r"tell me|describe|walk me through|go ahead|what did|how did|why did)\b", text, re.I
    )))


def remember(profile, turn, answer, question, *, at=None):
    notes = deepcopy(profile.get("live_notes", []))
    if not answer or any(n["turn"] == turn for n in notes):
        return
    notes.append(
        dict(
            turn=turn,
            answer=answer,
            question=question,
            at=at or datetime.now(timezone.utc).isoformat(),
            pending=[],
            status="unverified",
        )
    )
    profile["live_notes"] = notes

    update_claims(notes)


def normalized(text):
    return text.replace("İ", "i").lower()


def update_claims(notes):
    current = notes[-1]
    text = normalized(current["answer"])
    for note in notes[:-1]:
        for field, pattern in (
            ("measurement", r"ölçtüm|ölçtük|p99|p95|milisaniye|benchmark"),
            ("ownership", r"yaptım|geliştirdim|optimize ettim|yazdım|ekledim"),
            ("clarify", r"fark|ancak|ama |sürekliydi|geçici|kısa süre|kontrollü"),
        ):
            if (
                field in note["pending"]
                and re.search(pattern, text)
                and (
                    (note.get("asked") == field and note.get("asked_at") == current["turn"] - 1)
                    or (field != "clarify" and note["turn"] == current["turn"] - 1)
                )
                and not text.startswith("bilmiyorum")
            ):
                note["pending"].remove(field)
                note.setdefault("sources", {})[field] = current["turn"]
                note["status"] = "explained" if not note["pending"] else "partial"
    if re.search(r"(yüzde|%) *[0-9]", text) and re.search(r"artır|iyileş|azalt|düşür|hızlan", text):
        if not re.search("p95|p99|benchmark|ölçtüm|ölçtük", text):
            current["pending"].append("measurement")
        if not re.search("yaptım|ekledim|yazdım|optimize ettim", text):
            current["pending"].append("ownership")
    if "baskı" in text and re.search("ayrıldım|bıraktım", text):
        for old in reversed(notes[:-1]):
            if re.search("baskı.{0,32}seviyorum", normalized(old["answer"])):
                if "clarify" not in old.get("sources", {}) and "clarify" not in old["pending"]:
                    old["pending"].append("clarify")
                    old["contrast"] = current["turn"]
                break


def claim_question(notes):
    for note in reversed(notes):
        for field in note["pending"]:
            if field in note.get("attempted", []):
                continue
            note.setdefault("attempted", []).append(field)
            note["asked"] = field
            note["asked_at"] = notes[-1]["turn"]
            if field == "clarify":
                return "Baskı altında çalışmayı sevdiğinizi ama teslim baskısı nedeniyle ayrıldığınızı söylediniz. İki deneyim arasındaki farkı açabilir misiniz?"
            if field == "measurement":
                return "Bu değişimi hangi başlangıç değeriyle karşılaştırarak ölçtünüz?"
            return "Bu sonuçta doğrudan sizin yaptığınız değişiklik neydi?"
    return ""


TOPICS = {
    "geçmiş": "Son işinizde kendi başınıza verdiğiniz bir kararı anlatır mısınız?",
    "motivasyon": "Bu rol hangi kariyer hedefinizle örtüşüyor?",
    "teknik": "Son projenizdeki en riskli değişikliği nasıl doğruladınız?",
    "ekip": "Bir ekip arkadaşınız kararınıza itiraz ettiğinde nasıl ilerlediniz?",
    "etik": "Kimsenin fark etmediği bir hatanız müşteriyi etkilediğinde ilk kime söylersiniz?",
    "analiz": "Kullanıcı sayısı artarken gelirin düşmesini nasıl araştırırsınız?",
    "öz farkındalık": "Son eleştiriden sonra hangi davranışınızı değiştirdiniz?",
    "koşullar": "Çalışma düzeninde hangi sınırlara ihtiyacınız var?",
}


def question_key(text):
    # Compare the question alone, ignoring introductory acknowledgements.
    question = re.split(r"[.!?;]\s+", (text or "").strip())[-1]
    question = re.sub(r"^(?:(?:peki|anladım|teşekkürler)[, ]+)+", "", normalized(question))
    return " ".join(re.findall(r"\w+", question))


def repeated_question(profile, sentence):
    if "?" not in sentence:
        return False
    key = question_key(sentence)
    return any(
        question_key(q) == key
        for note in profile.get("live_notes", [])
        for q in re.findall(r"[^?]*\?", note.get("question") or "")
    )


def recovery_question(profile, plan):
    """Recover an empty or repeated model question using evidence from this turn."""
    notes = profile.get("live_notes") or []
    stage = plan.get("next_stage")
    if profile.get("interview_language") == "en":
        if stage == "wrap_up":
            return "Thank you for your time. This concludes our interview."
        if stage == "candidate_questions" or plan.get("intent") == "company_question":
            return "I don't have confirmed information about that in the job description."
        choices = ["What was your own contribution?", "How did you check the outcome?", "What would you do differently?"]
        return next((q for q in choices if not repeated_question(profile, q)), "What would you like to ask about the role?")
    if stage == "wrap_up":
        return "Vakit ayırdığınız için teşekkür ederim. Görüşmeyi sonlandırıyorum."
    if stage == "candidate_questions" or plan.get("intent") == "company_question":
        return "İlanda bu konuda doğrulanmış bir bilgi yok."
    if not notes or (len(notes) == 1 and not notes[-1].get("question") and len(notes[-1]["answer"].split()) < 3):
        return "Son projenizde hangi sorumluluğu üstlendiniz?"
    note = notes[-1]
    text = normalized(note["answer"])
    choices = []
    skip = re.search(r"bilmiyorum|hatırlamıyorum|geçelim|geçebilir|pas geç", text)
    if not skip:
        if note.get("pending"):
            choices.append(claim_question([deepcopy(note)]))
        if re.search("hızlan|iyileş|azalt|düşür", text) and not re.search("ölç|p95|p99|milisaniye", text):
            choices.append("Bu iyileşmeyi hangi ölçümle doğruladınız?")
        if re.search("p95|p99|milisaniye|benchmark", text):
            choices.append("İki ölçümde yük koşullarını nasıl sabit tuttunuz?")
        if re.search(r"\b(?:kullandım|seçtim|tercih ettim)\b", text):
            choices.append("Bu seçimi yaparken hangi gereksinim belirleyici oldu?")
        if re.search("yaptık|geliştirdik|ekledik|çözdük", text):
            choices.append("Bu çalışmada sizin üstlendiğiniz kısım neydi?")
    if stage == "behavioral":
        choices.extend([TOPICS["ekip"], TOPICS["öz farkındalık"]])
    topics = [*plan.get("missing", []), *TOPICS]
    choices.extend(TOPICS[k] for k in topics if k in TOPICS and k != note.get("topic"))
    return next((q for q in choices if q and not repeated_question(profile, q)),
                "Bu deneyimden sonra neyi farklı yapardınız?")


def _requests_end(text, taking_questions):
    if re.search(
        r"\b(?:görüşmeyi|mülakatı) (?:bitir(?:elim|mek istiyorum|ebilir miyiz)?|"
        r"sonlandır(?:alım|mak istiyorum|abilir miyiz)?)[.?!]*$", text,
    ):
        return True
    return taking_questions and bool(re.fullmatch(
        r"(?:(?:başka )?sorum yok|hayır|yok|teşekkürler|teşekkür ederim)"
        r"[,.! ]*(?:teşekkür(?:ler| ederim)[.! ]*)?", text,
    ))


def guide(profile, plan, role, *, generate=False, budget=None):
    if generate:
        plan.update(generate_question=True, live_question="")
    notes = profile.get("live_notes", [])
    if not notes:
        return
    note = notes[-1]
    previous = profile.get("last_director_plan") or {}
    note["topic"] = previous.get("target", "geçmiş")
    tech = bool(re.search("backend|developer|engineer|yazılım|frontend", normalized(role)))
    priority = ["teknik", "analiz"] if tech else ["ekip", "motivasyon"]
    covered = {n.get("topic") for n in notes if len(n["answer"].split()) >= 5}
    missing = [k for k in dict.fromkeys(priority + list(TOPICS)) if k not in covered]
    # A brief answer leaves an evidence gap, but shouldn't restart the same script.
    asked = {n.get("prompt") for n in notes} | {n.get("question") for n in notes}
    asked.update(p.get("live_question") for p in profile.get("director_history", []))
    remaining = [k for k in missing if TOPICS[k] not in asked]
    target = next((k for k in remaining if k != note["topic"]), next(iter(remaining), "kapanış"))
    if budget:
        left = budget["remaining"]
        closing = budget["stage"] == "wrap_up"
        questions = budget["stage"] == "candidate_questions"
    else:
        elapsed = (datetime.now(timezone.utc) - datetime.fromisoformat(notes[0]["at"])).total_seconds()
        left = max(0, int(profile.get("live_minutes", 30) * 60 - elapsed))
        closing, questions = left <= 30, left <= 120
    depth = previous.get("follow_depth", 0)
    question = ""
    stage = None
    text = normalized(note["answer"]).strip()
    reply = company_reply(profile, role, text)
    model = generate and str(plan.get("decided_by", "")).startswith("llm_director_")
    intent = plan.get("intent")
    taking_questions = previous.get("next_stage") == "candidate_questions"
    if reply and (taking_questions or questions):
        # A genuine question during Q&A must survive a mistaken model finish intent.
        plan["intent"] = intent = "company_question"
    if model:
        if intent != "company_question":
            reply = ""
        plan["covered"] = [k for k in TOPICS if k in plan.get("covered", [])]
        missing = [k for k in TOPICS if k not in plan["covered"]]
        if plan.get("target") not in TOPICS:
            plan["target"] = note["topic"]
    persona = profile.get("interviewer_persona")
    english = profile.get("interview_language") == "en"
    if (
        closing
        or previous.get("next_stage") == "wrap_up"
        or _requests_end(text, taking_questions)
        or (model and intent == "finish" and "?" not in text and not taking_questions)
    ):
        stage = "wrap_up"
        question = ("Thank you for your time. This concludes our interview." if english else
                    "Vakit ayırdığınız için teşekkür ederim. Görüşmemizi burada tamamlıyoruz.")
    elif reply:
        if questions or taking_questions:
            stage = "candidate_questions"
        question = reply
        target = "koşullar"
    elif questions:
        stage = "candidate_questions"
        question = ("What would you like to know about the role or team?" if english else
                    "Kapanıştan önce rol veya ekip hakkında ne öğrenmek istersiniz?")
    elif model:
        if plan.get("detail") and plan["detail"] in note["answer"]:
            note["detail"] = plan["detail"]
        target = plan["target"]
        if plan.get("next_stage") in ("candidate_questions", "wrap_up"):
            target = "kapanış"
        elif intent == "negotiation":
            target = "koşullar"
            negotiate(profile, text)
            plan["micro_goal"] += " İlan koşullarını aşma."
            if profile.get("live_offer") == "open":
                plan["micro_goal"] += f" Simülasyon teklifi {profile['live_amount']} bin TL."
        elif intent == "company_question":
            plan["micro_goal"] = "Bilginin doğrulanamadığını belirt. Şirkete ait koşul uydurma."
        plan.update(
            target=target, source_turn=note["turn"], remaining_seconds=left,
            pressure=profile.get("live_pressure", 2), missing=missing,
            follow_depth=depth + 1 if target == note["topic"] else 0,
        )
        return
    elif generate:
        # Keep the director's intent. Only pass facts and evidence gaps to the speaker.
        stage = plan.get("next_stage")
        goal = plan.get("micro_goal", "")
        if stage in ("wrap_up", "candidate_questions") and plan.get("decided_by") == "deterministic_director":
            # The live time budget above takes precedence over offline turn limits.
            stage = "behavioral"
            plan.update(tactical_move="probe_deeper", move_label_tr="Yanıt takibi", scenario_type="Takip")
        if plan.get("target") in TOPICS:
            target = plan["target"]
        elif target == "kapanış":
            target = note["topic"]
        if stage in ("candidate_questions", "wrap_up"):
            target = "kapanış"
        elif negotiate(profile, text):
            target = "koşullar"
            status = profile.get("live_offer", "ilan")
            goal = f"Pazarlık durumu {status}. İlandaki koşulları aşma."
            if status == "open":
                goal += f" Simülasyon karşı teklifi {profile['live_amount']} bin TL."
            stage = "behavioral"
        else:
            goal = "Son yanıtın önceki soruyu nasıl karşıladığını değerlendir. Açık nokta varsa ona odaklan."
            plan["director_rationale"] = "Yerel plan, yanıtın bağlamını değerlendirmeyi konuşma modeline bıraktı."
        plan.update(
            micro_goal=goal, target=target, source_turn=note["turn"],
            remaining_seconds=left, missing=missing, pressure=profile.get("live_pressure", 2),
            follow_depth=depth + 1 if target == note["topic"] else 0,
        )
        if stage:
            plan["next_stage"] = stage
        return
    elif re.search("tekrar sor|anlamadım|başka şekilde|açar mısın", text):
        target = note["topic"]
        question = {
            "teknik": "Yaptığın değişikliğin işe yaradığını nasıl anladın?",
            "ekip": "Bir anlaşmazlıkta ilk ne söyledin?",
            "koşullar": "Hangi çalışma düzeni sana uygun?",
        }.get(target, "Bir örnek üzerinden ilk adımını anlatabilir misin?")
    elif len(text.split()) > 120:
        question = "Burada kısaca duralım. Bu olayda senin verdiğin en önemli karar neydi?"
        target = note["topic"]
    elif question := negotiate(profile, text):
        target = "koşullar"
    elif depth < 2 and (question := claim_question(notes)):
        origin = next(n for n in notes if n.get("asked_at") == note["turn"])
        plan["claim_turn"] = origin["turn"]
        target = origin.get("topic", note["topic"])
    elif "kariyer" in text and len(notes) > 1 and not profile.get("live_career"):
        profile["live_career"] = True
        target = "motivasyon"
        question = "Bu kariyer kararında hangi fırsattan vazgeçtin?"
    elif question := scenario(profile, note, text, tech):
        target = {"payment": "teknik", "delivery": "analiz", "conflict": "ekip"}[
            profile["live_cases"][-1]["kind"]
        ]
        if profile["live_cases"][-1]["start"] == note["turn"]:
            note["topic"] = target
        plan["tactical_move"] = "situational_roleplay"
        stage = "scenario_simulation"
    elif (
        len(notes) == 1
        and profile.get("interview_preset") == "job_posting"
        and profile.get("job_description_text")
    ):
        skills = (profile.get("jd_analysis") or {}).get("all_required_skills") or []
        target = "teknik"
        if profile.get("interview_language") == "en":
            question = (
                f"Which project best prepared you to work with {skills[0]}?"
                if skills else f"Which project best prepared you for the {role} role?"
            )
        else:
            question = (
                f"İlanda geçen {skills[0]} ile çözdüğün bir problemi anlatır mısın?"
                if skills else f"{role} pozisyonuna seni en iyi hazırlayan projeyi anlatır mısın?"
            )
    elif len(notes) > 1 and len(text.split()) < 4 and depth < 2:
        question = PERSONAS.get(
            persona, ("", "Bu durumda kendi kararını somut bir örnekle anlatabilir misin?")
        )[1]
        if persona == "challenger" and profile.get("live_pressure", 2) <= 2:
            question = "Bu kararın riskini nasıl değerlendirdin?"
        if depth or question in asked:
            question = {
                "teknik": "Değişikliği yayına almadan önce hangi testi yaptın?",
                "analiz": "İlk olarak hangi iki veriyi karşılaştırırsın?",
                "ekip": "Karşındaki kişinin itirazı neydi?",
                "motivasyon": "Bu rolde hangi becerini geliştirmek istiyorsun?",
                "etik": "Hatanın etkisini azaltmak için ilk ne yaparsın?",
                "öz farkındalık": "Bu değişikliği fark eden biri sana ne söyledi?",
                "koşullar": "Hangi çalışma saatleri sana uygun?",
            }.get(note["topic"], "Bu kararı verirken hangi seçenekleri düşündün?")
        if question in asked:
            question = ""
        else:
            target = note["topic"]
    if not question and len(notes) > 1 and not remaining:
        stage = "candidate_questions"
        question = "Görüşmeyi tamamlamadan önce bize ne sormak istersin?"
    elif not question and len(notes) > 1:
        question = TOPICS[target]
        if target == "koşullar":
            choices = [
                "Ofis ve uzaktan çalışma dengesini nasıl kurarsın?",
                "Taşınma gerektiren bir rolü değerlendirir misin?",
                "Hafta sonu mesaisi konusunda sınırların neler?",
                "Görev tanımın dışındaki işleri nasıl önceliklendirirsin?",
                "Ne zaman başlayabilirsin?",
                "Yan haklar dahil ücret beklentin nedir?",
            ]
            question = next((q for q in choices if q not in asked), question)
    if stage:
        if stage != "scenario_simulation":
            target = "kapanış"
        plan["next_stage"] = stage
    elif question:
        plan["next_stage"] = "technical_deep_dive" if target == "teknik" else "behavioral"
    if stage == "scenario_simulation":
        plan.update(move_label_tr="Canlı senaryo", scenario_type=profile["live_cases"][-1]["kind"])
    note["prompt"] = question
    if not question and len(notes) == 1:
        target = "motivasyon"
    level = profile.get("live_pressure", 2)
    if question and not stage and not reply and target != "koşullar":
        prefix = {
            1: "Acele etmeden düşünebilirsin. ",
            2: "",
            3: "Somut bir örnek arıyorum. ",
            4: "Kararını gerekçelendirmeni bekliyorum. ",
            5: "Süren kısıtlı, en kritik kanıta odaklan. ",
        }
        question = prefix[level] + question
    plan.update(
        pressure=level,
        target=target,
        source_turn=note["turn"],
        remaining_seconds=left,
        follow_depth=depth + 1 if target == note["topic"] else 0,
        missing=missing,
        live_question=question,
    )
    if question:
        plan["micro_goal"] = question
        if generate and stage == "candidate_questions" and not reply and taking_questions:
            plan.update(live_question="", micro_goal="Adayın sorusunu yanıtla. İlanda olmayan bilgiyi uydurma.")
        plan["director_rationale"] = (
            f"{target} alanını {note['turn']}. turdaki yanıta göre takip et."
        )
        plan["move_label_tr"] = target.capitalize()
        plan["scenario_type"] = stage or target
        if generate:
            if stage == "wrap_up":
                reason = "Görüşme süresi doluyor." if closing else "Görüşme sona eriyor."
            elif reply:
                reason = "Şirket veya rol hakkında kayıtlı bilgiler kullanıldı."
            else:
                reason = "Kalan süre kendi sorularını sorman için ayrıldı."
            plan.update(decided_by="session", evidence_turn=None, director_rationale=reason)


PERSONAS = {
    "supportive": ("Samimi İK", "O deneyimde sana en çok kim destek oldu?"),
    "skeptic": ("Şüpheci İK", "Sonucun senin kararından kaynaklandığını nasıl doğruladın?"),
    "reserved": ("Mesafeli İK", "Sonuç ne oldu?"),
    "challenger": ("Baskıcı mülakatçı", "Süren yarıya inse hangi kararını değiştirirdin?"),
    "technical": ("Teknik lider", "Hangi teknik alternatifi eledin ve neden?"),
    "founder": ("Kurucu", "Kaynakların yarıya inse ilk neyi korurdun?"),
    "corporate": ("Kurumsal yönetici", "Kararını diğer ekiplere nasıl duyurdun?"),
    "detail": ("Detaycı", "İlk işareti tam olarak ne zaman fark ettin?"),
    "negotiator": ("Pazarlıkçı İK", "Hangi koşulda uzlaşmaya açık olurdun?"),
}


def company_reply(profile, role, text):
    facts = profile.setdefault(
        "live_company", dict(role=role, jd=profile.get("job_description_text", ""))
    )
    if "?" not in text and not re.search(
        r"kaç kişi|kaç gün|ne kadar|hangi gün|var mı|nedir|nasıl bir|ne zaman", text
    ):
        return ""
    for pattern, field, example in [
        ("ofis|hibrit|uzaktan", "çalışma", "Haftada üç gün ofiste çalışıyoruz."),
        ("ekip|takım", "ekip", "Ekip altı kişilik."),
        ("maaş|bütçe|ücret", "ücret", "Bütçe 45–55 bin TL."),
        ("başla", "başlangıç", "İki hafta içinde başlamanı bekliyoruz."),
        ("yan hak|sigorta", "yan hak", "Yemek ve ulaşım desteği sunuyoruz."),
        ("şirket|firma", "şirket", "NovaTech finans teknolojileri alanında çalışıyor."),
        ("pozisyon|rol", "rol", facts["role"]),
    ]:
        if re.search(pattern, text):
            if field == "rol":
                return "Görüştüğümüz pozisyon " + facts["role"] + "."
            if facts["jd"]:
                for line in re.split(r"\n+|(?<=[.!?])\s+", facts["jd"]):
                    detail = normalized(line)
                    if not re.search(pattern, detail):
                        continue
                    if field == "çalışma" and re.search("hangi gün|günlerin hang|günlerinin hang", text):
                        if not re.search(r"\b(?:pazartesi|salı|çarşamba|perşembe|cuma|cumartesi|pazar)\b", detail):
                            continue
                    if field == "ekip" and "kaç kişi" in text and not re.search(r"\d|kişi|üyeden", detail):
                        continue
                    return line.strip()[:180]
                return "İlanda bu bilgi belirtilmemiş. Görüşme sonrasında netleştirmek üzere not alalım."
            return "Bu simülasyonda varsaydığımız koşul şu. " + example
    return ""


def scenario(profile, note, text, tech):
    history = list(profile.get("live_cases", []))
    active = dict(history[-1]) if history and not history[-1]["done"] else None
    seen = {case["kind"] for case in history}
    if active:
        history.pop()
        kind = active["kind"]
        branch = active["constraint"]
        if kind == "payment" and "log" in text and branch == "start":
            branch = "retry"
            q = "Loglarda aynı ödeme isteğini iki kez gördün. Ağ tekrarlarını nasıl yönetirsin?"
        elif kind == "payment" and branch != "customer":
            branch = "customer"
            q = "Tekrarı önledikten sonra çift tahsilatı müşteriye nasıl açıklarsın?"
        elif kind == "delivery" and branch == "start" and "mesai" in text:
            branch = "staff"
            q = "İki kişi mesaiye kalamıyor. Planını nasıl değiştirirsin?"
        elif kind == "delivery" and branch == "start" and re.search("kapsam|özellik", text):
            branch = "scope"
            q = "Müşteri tüm özellikleri bekliyor. Hangi sırayla teslim etmeyi önerirsin?"
        else:
            branch = "closed"
            q = ""
        active.update(
            constraint=branch,
            done=not q,
            decisions=active["decisions"] + [dict(turn=note["turn"], result=branch)],
        )
    else:
        if tech and re.search("ödeme|tahsilat", text):
            kind = "payment"
            q = "Bir müşteriden aynı sipariş için iki kez ödeme alınmış. İlk neyi incelersin?"
        elif re.search("teslim|deadline|proje gecik", text):
            kind = "delivery"
            q = "Teslime iki gün kaldı ve işin yüzde otuzu eksik. Nasıl ilerlersin?"
        elif not tech and re.search("ekip|çatışma", text):
            kind = "conflict"
            q = "Ekip arkadaşın senin katkını kendi başarısı gibi anlattı. Ona ne söylersin?"
        else:
            return ""
        if kind in seen:
            return ""
        active = dict(kind=kind, start=note["turn"], constraint="start", decisions=[], done=False)
    active["context"] = (
        "Çift tahsilatın müşteriye açıklanmasını ele al."
        if active["constraint"] == "customer"
        else q.partition(". ")[0] + "." if q else ""
    )
    history.append(active)
    profile["live_cases"] = history
    return q


def negotiate(profile, text):
    status = profile.get("live_offer")
    if status in ("open", "pending"):
        if re.search("redd|kabul etm|uygun değil|istemiyorum", text):
            profile["live_offer"] = "declined"
            return "Kararına saygı duyuyorum. Başka hangi koşul senin için önemli?"
        if re.search("düşün|süre|zaman", text):
            profile["live_offer"] = "pending"
            return "Elbette, yanıt için hangi tarihi tercih edersin?"
        if "kabul" in text:
            profile["live_offer"] = "accepted"
            return "Ücret konusunda anlaştık. Ne zaman başlayabilirsin?"
    money = re.search(r"(?<![0-9])([1-9][0-9]{1,2}) *(?:bin|[.,]?000|k\b)", text)
    if money and (status or re.search("maaş|ücret|tl|beklent|teklif", text)):
        if profile["live_company"]["jd"]:
            return "İlandaki koşulları aşan bir teklif veremem. Hangi yan haklar öncelikli?"
        amount = max(45, min(55, int(money[1])))
        profile.update(live_offer="open", live_amount=amount)
        return f"Simülasyondaki karşı teklifimiz {amount} bin TL. Nasıl değerlendirirsin?"
    return ""


def evidence(profile):
    tips = {
        "bireysel katkı": "Kendi kararını ve ölçüm yöntemini ayrı anlat.",
        "itiraz": "İtirazın gerekçesini ve nasıl karşılık verdiğini örnekle.",
        "pazarlık": "Ücret beklentini görev kapsamıyla ilişkilendir.",
        "koşullar": "Sınırını açıkla ve uygun bir alternatif sun.",
        "teknik": "Seçtiğin yöntemi bir alternatifle karşılaştır.",
        "analiz": "Varsayımını ve nasıl doğrulayacağını belirt.",
        "ekip": "İletişimin ekip üzerindeki etkisini açıkla.",
    }
    result = {k: [] for k in [*TOPICS, "bireysel katkı", "itiraz", "pazarlık"]}
    for n in profile.get("live_notes", []):
        answer = n["answer"]
        text = normalized(answer)
        if (
            text.startswith("merhaba, mülakata hazırım")
            or text.endswith("?")
            or text in ("merhaba", "hazırım", "bilmiyorum")
        ):
            continue
        topic = n.get("topic")
        targets = set()
        if topic in TOPICS and len(text.split()) >= 5 and n.get("question"):
            targets.add(topic)
        if re.search("itiraz|katılmıyor|karşı çıkt", text):
            targets.add("itiraz")
        if re.search("maaş|ücret|teklif|bin tl", text):
            targets.add("pazarlık")
        if "ownership" in n["pending"] or re.search("yaptım|ekledim|geliştirdim|yazdım", text):
            targets.add("bireysel katkı")
        for key in sorted(targets):
            result[key].append(
                dict(
                    turn=n["turn"],
                    at=n["at"],
                    quote=answer[:160],
                    tip=tips.get(key, "Durumu, kendi kararını ve sonucu bir örnekle anlat."),
                )
            )
    return result


def link_dimensions(report, profile, interruptions):
    notes = profile["live_notes"]
    skills = profile.get("detected_skills") or []
    cases = {d["turn"] for case in profile.get("live_cases", []) for d in case["decisions"]}
    for key, dimension in report["dimensions"].items():
        sources = []
        for note in notes:
            text = normalized(note["answer"])
            if len(text.split()) < 3 or text.endswith("?"):
                continue
            matches = {
                "technical_depth": note.get("topic") == "teknik"
                or re.search("api|backend|python|sql|indeks", text),
                "system_design": re.search("mimari|kuyruk|ölçek|cache|replica|shard", text),
                "communication_clarity": note.get("topic") != "koşullar" and len(text.split()) >= 5,
                "analytical_problem_solving": note.get("topic") == "analiz"
                or re.search("varsayım|hesap|ölçt", text),
                "adaptability_curveball": note["turn"] in cases,
                "resume_consistency": any(normalized(s) in text for s in skills if s),
                "barge_in_composure": interruptions and note.get("interrupted"),
            }
            if matches.get(key):
                sources.append(dict(turn=note["turn"], quote=note["answer"][:140], at=note["at"]))
        dimension["sources"] = sources
        if not sources:
            dimension.update(score=None, rationale="Ölçülmedi")
        else:
            dimension["rationale"] += f" (Tur {sources[0]['turn']})"
