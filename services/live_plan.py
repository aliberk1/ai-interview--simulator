import re
from copy import deepcopy
from datetime import datetime, timezone


def remember(profile, turn, answer, question):
    notes = deepcopy(profile.get("live_notes", []))
    if not answer or any(n["turn"] == turn for n in notes):
        return
    notes.append(
        dict(
            turn=turn,
            answer=answer,
            question=question,
            at=datetime.now(timezone.utc).isoformat(),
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
                return "Başta baskıyı sevdiğini, sonra teslim baskısı nedeniyle ayrıldığını söyledin. İki deneyim arasındaki farkı açabilir misin?"
            if field == "measurement":
                return "Sözünü ettiğin değişimi hangi başlangıç değeriyle karşılaştırarak ölçtünüz?"
            return "Bu sonuçta doğrudan senin yaptığın değişiklik neydi?"
    return ""


TOPICS = {
    "geçmiş": "Son işinde kendi başına verdiğin bir kararı anlatır mısın?",
    "motivasyon": "Bu rol hangi kariyer hedefinle örtüşüyor?",
    "teknik": "Son projenin en riskli değişikliğini nasıl doğruladın?",
    "ekip": "Bir ekip arkadaşın kararına itiraz ettiğinde nasıl ilerledin?",
    "etik": "Kimsenin fark etmediği bir hatan müşteriyi etkilediğinde ilk kime söylersin?",
    "analiz": "Kullanıcı sayısı artarken gelirin düşmesini nasıl araştırırsın?",
    "öz farkındalık": "Son eleştiriden sonra hangi davranışını değiştirdin?",
    "koşullar": "Çalışma düzeninde hangi sınırlara ihtiyacın var?",
}


def guide(profile, plan, role, *, generate=False):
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
    elapsed = (datetime.now(timezone.utc) - datetime.fromisoformat(notes[0]["at"])).total_seconds()
    left = max(0, int(profile.get("live_minutes", 30) * 60 - elapsed))
    depth = previous.get("follow_depth", 0)
    question = ""
    stage = None
    text = normalized(note["answer"])
    reply = company_reply(profile, role, text)
    model = generate and str(plan.get("decided_by", "")).startswith("llm_director_")
    intent = plan.get("intent")
    if model:
        if intent != "company_question":
            reply = ""
        plan["covered"] = [k for k in TOPICS if k in plan.get("covered", [])]
        missing = [k for k in TOPICS if k not in plan["covered"]]
        if plan.get("target") not in TOPICS:
            plan["target"] = note["topic"]
    persona = profile.get("interviewer_persona")
    if (
        left <= 30
        or previous.get("next_stage") == "wrap_up"
        or (model and intent == "finish")
        or (
            not model and previous.get("next_stage") == "candidate_questions"
            and not reply
            and re.search("yok|hayır|teşekkür|bitir", text)
        )
    ):
        stage = "wrap_up"
        question = "Vakit ayırdığın için teşekkür ederim. Görüşmemizi burada tamamlıyoruz."
    elif reply:
        if previous.get("next_stage") == "candidate_questions":
            stage = "candidate_questions"
        question = reply
        target = "koşullar"
    elif left <= 120:
        stage = "candidate_questions"
        question = "Kapanıştan önce rol veya ekip hakkında ne öğrenmek istersin?"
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
        if generate and stage == "candidate_questions" and not reply:
            plan.update(live_question="", micro_goal="Adaya kendi sorularını sorması için söz ver.")
        plan["director_rationale"] = (
            f"{target} alanını {note['turn']}. turdaki yanıta göre takip et."
        )
        plan["move_label_tr"] = target.capitalize()
        plan["scenario_type"] = stage or target
        if generate:
            if stage == "wrap_up":
                reason = "Görüşme süresi doluyor." if left <= 30 else "Görüşme sona eriyor."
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
        r"kaç kişi|ne kadar|hangi gün|var mı|nedir|nasıl bir|ne zaman", text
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
                for line in facts["jd"].splitlines():
                    if re.search(pattern, normalized(line)):
                        return "İlanda şu bilgi var: " + line[:180]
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
