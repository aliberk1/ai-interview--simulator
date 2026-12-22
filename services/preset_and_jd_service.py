"""
Rol/Mülakat Şablonları (Presets), Mülakatçı Kişilik Modları (Personas) ve
İş İlanı (JD) ↔ CV Boşluk Analizi (Gap Analysis) Servisi.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from services.live_plan import PERSONAS
from services.resume_service import KNOWN_TECH_KEYWORDS, _normalize_text, _split_section_into_windows

# Resume anahtar kelimelerini koruyarak JD'lerde sık geçen ek yetkinliklerle genişletilmiş sözlük
EXTENDED_TECH_KEYWORDS: List[str] = list(
    dict.fromkeys(
        KNOWN_TECH_KEYWORDS
        + [
            "GraphQL",
            "C++",
            "Unity",
            "Unreal Engine",
            "Kotlin",
            "Swift",
            "OpenCV",
            "MATLAB",
            "RTOS",
            "REST",
            "Terraform",
            "Ansible",
            "Linux",
            "Nginx",
            "Elasticsearch",
            "MongoDB",
            "MySQL",
            "SQL",
            "NoSQL",
            "Prometheus",
            "Grafana",
            "OpenTelemetry",
            "Distributed Systems",
            "System Design",
            "Event-Driven",
            "OAuth",
            "JWT",
            "Pytest",
            "Jest",
            "Vue",
            "Angular",
            "TailwindCSS",
            "HTML/CSS",
            "MLflow",
            "Hugging Face",
            "Fine-Tuning",
            "Prompt Engineering",
            "Vector DB",
            "Airflow",
            "Spark",
            "Snowflake",
            "LiveKit",
            "ElevenLabs",
        ]
    )
)

# Yaygın kısaltmalar / yazım varyasyonları -> kanonik teknoloji adı
_TECH_ALIASES: Dict[str, str] = {
    "postgres": "PostgreSQL",
    "psql": "PostgreSQL",
    "k8s": "Kubernetes",
    "ts": "TypeScript",
    "js": "JavaScript",
    "node": "Node.js",
    "nodejs": "Node.js",
    "nextjs": "Next.js",
    "reactjs": "React",
    "fastapi": "FastAPI",
    "pgvector": "pgvector",
    "langgraph": "LangGraph",
    "langchain": "LangChain",
    "golang": "Go",
    "spring": "Spring Boot",
    "dotnet": ".NET",
    "ci/cd": "CI/CD",
    "cicd": "CI/CD",
    "mikroservis": "Microservices",
    "dağıtık sistemler": "Distributed Systems",
    "sistem tasarımı": "System Design",
    "olay güdümlü": "Event-Driven",
    "vektör veritabanı": "Vector DB",
    "huggingface": "Hugging Face",
    "tailwind": "TailwindCSS",
    "restful": "REST",
}

_NICE_TO_HAVE_MARKERS = (
    "nice to have",
    "nice-to-have",
    "preferred",
    "bonus",
    "plus",
    "artı",
    "tercih",
    "avantaj",
    "opsiyonel",
    "optional",
)

_MUST_HAVE_MARKERS = (
    "requirements",
    "required",
    "must have",
    "must-have",
    "qualifications",
    "aranan nitelikler",
    "gereksinimler",
    "zorunlu",
    "sorumluluklar",
    "responsibilities",
)

# ---------------------------------------------------------------------------
# 1. ROL / MÜLAKAT ŞABLONLARI (INTERVIEW PRESETS)
# ---------------------------------------------------------------------------
INTERVIEW_PRESETS: Dict[str, Dict[str, Any]] = {
    "job_posting": {
        "id": "job_posting",
        "name": "İlana özel mülakat",
        "short_label": "İlana özel",
        "default_role_title": "Yazılım Mühendisi",
        "description": "İlandaki görevleri ve teknik gereksinimleri kendi deneyimlerin üzerinden çalış.",
        "focus_areas": ["İlandaki sorumluluklar", "Teknik kararlar", "Uygulama deneyimi"],
        "prompt_directive": (
            "Deneyim düzeyini ilana göre ayarla. İlk soruyu ilandaki somut bir görevle ilişkilendir. "
            "Sonraki sorularda adayın verdiği örneklerden ilerle ve ilana özgü bir senaryo kur. "
            "İşvereni temsil ettiğini veya gerçek mülakat sorularını bildiğini iddia etme."
        ),
        "default_skills": [],
    },
    "backend_senior": {
        "id": "backend_senior",
        "name": "Senior Backend & Distributed Systems",
        "short_label": "Backend",
        "default_role_title": "Senior Backend & AI Engineer",
        "description": "Asenkron API mimarisi, veritabanı indeksleme, kuyruk/önbellek stratejileri ve üretim dayanıklılığı.",
        "focus_areas": [
            "API tasarımı ve asenkron eşzamanlılık (concurrency)",
            "Veritabanı modelleme, transaction ve indeks optimizasyonu",
            "Önbellekleme (Redis), mesaj kuyrukları (Kafka/RabbitMQ) ve idempotency",
            "Gözlemlenebilirlik, hata toleransı ve performans darboğazları",
        ],
        "prompt_directive": (
            "Sorularında backend üretim mimarisi, veri tutarlılığı, eşzamanlılık darboğazları, "
            "önbellek geçersizleştirme ve hata toleransı (retry/circuit breaker/idempotency) konularına odaklan."
        ),
        "default_skills": ["Python", "FastAPI", "PostgreSQL", "Redis", "Docker", "Kubernetes"],
    },
    "system_design": {
        "id": "system_design",
        "name": "System Design & Ölçeklenebilir Mimari",
        "short_label": "System Design",
        "default_role_title": "Staff / Principal System Architect",
        "description": "Yüksek trafikli dağıtık sistem tasarımı, kapasite planlaması, CAP trade-off'ları ve darboğaz analizi.",
        "focus_areas": [
            "Gereksinim netleştirme (QPS, gecikme SLA, veri hacmi)",
            "Yatay ölçekleme, sharding, replication ve CAP/PACELC ödünleşimleri",
            "Rate limiting, backpressure, CDN ve çok katmanlı önbellekleme",
            "Tekil arıza noktaları (SPOF), disaster recovery ve maliyet optimizasyonu",
        ],
        "prompt_directive": (
            "Bu bir Sistem Tasarımı (System Design) mülakatıdır. Adaydan mutlaka ölçülebilir varsayımlar "
            "(trafik, veri boyutu, p99 gecikme), bileşenler arası veri akışı ve mimari trade-off'ları açıklamasını iste."
        ),
        "default_skills": ["System Design", "Distributed Systems", "Kafka", "Redis", "PostgreSQL", "Kubernetes"],
    },
    "frontend_fullstack": {
        "id": "frontend_fullstack",
        "name": "Frontend & Full-Stack Engineer",
        "short_label": "Full-Stack",
        "default_role_title": "Senior Frontend / Full-Stack Engineer",
        "description": "Modern React/TypeScript mimarisi, tarayıcı performansı, gerçek zamanlı WebSocket/WebRTC ve API entegrasyonu.",
        "focus_areas": [
            "Bileşen mimarisi, state yönetimi ve render optimizasyonu",
            "WebSocket/WebRTC gerçek zamanlı akış ve istemci senkronizasyonu",
            "Web güvenliği (XSS/CSRF/CSP), erişilebilirlik ve Core Web Vitals",
            "Uçtan uca API kontratları, hata yönetimi ve test stratejisi",
        ],
        "prompt_directive": (
            "Sorularında tarayıcı render döngüsü, durum yönetimi (state), ağ gecikmesi/optimistic UI, "
            "TypeScript tip güvenliği ve frontend-backend kontrat tasarımı üzerine yoğunlaş."
        ),
        "default_skills": ["TypeScript", "JavaScript", "React", "Next.js", "Node.js", "WebSocket"],
    },
    "ai_ml_engineer": {
        "id": "ai_ml_engineer",
        "name": "AI / LLM & RAG Engineer",
        "short_label": "AI / LLM",
        "default_role_title": "Senior AI & LLM Systems Engineer",
        "description": "Ajan (LangGraph) orkestrasyonu, RAG/pgvector geri çağırma kalitesi, halüsinasyon değerlendirmesi ve gecikme/maliyet.",
        "focus_areas": [
            "RAG parçalama (chunking), hibrit arama ve embedding vektör uzayı yönetimi",
            "Çok adımlı ajan grafikleri (LangGraph), tool-calling güvenilirliği ve guardrails",
            "LLM değerlendirme (evals), halüsinasyon azaltma ve bağlam penceresi yönetimi",
            "Streaming TTFB gecikmesi, token maliyeti ve 429 kota/fallback dayanıklılığı",
        ],
        "prompt_directive": (
            "Bu bir AI / LLM Mühendisliği mülakatıdır. RAG geri çağırma kalitesi (recall/precision), "
            "ajan durum yönetimi, deterministik fallback tasarımı, gecikme (TTFB) ve değerlendirme metriklerini sorgula."
        ),
        "default_skills": ["Python", "LLM", "RAG", "LangGraph", "pgvector", "PyTorch"],
    },
    "behavioral_leadership": {
        "id": "behavioral_leadership",
        "name": "Behavioral & Teknik Liderlik (STAR)",
        "short_label": "Behavioral",
        "default_role_title": "Engineering Lead / Senior Engineer",
        "description": "STAR (Situation, Task, Action, Result) çerçevesiyle teknik sahiplik, çatışma yönetimi ve ekip etkisi.",
        "focus_areas": [
            "STAR çerçevesiyle somut geçmiş olaylar ve kişisel katkı (Action)",
            "Ekip içi teknik anlaşmazlık ve paydaş (stakeholder) yönetimi",
            "Üretim kesintisi (post-mortem) sorumluluğu ve belirsizlik altında karar alma",
            "Mentorluk, kod inceleme kültürü ve ölçülebilir iş etkisi (Result)",
        ],
        "prompt_directive": (
            "Bu bir Behavioral (Davranışsal) mülakattır. Soyut veya genel yanıtlar yerine STAR metodolojisiyle "
            "(Durum, Görev, Adayın Bizzat Aldığı Aksiyon, Ölçülebilir Sonuç) gerçek bir olay üzerinden derinleş."
        ),
        "default_skills": ["System Design", "CI/CD", "Git", "Microservices"],
    },
    "dynamic_human": {
        "id": "dynamic_human",
        "name": "Dinamik İnsan Mülakatı (Karma & Senaryo)",
        "short_label": "Dinamik Karma",
        "default_role_title": "Software & Product Engineer",
        "description": "CV'ye bağımlı kalmadan; analitik tahmin, beklenmedik kısıtlar, canlı kriz/paydaş senaryoları ve teknik muhakemeyi harmanlayan doğal insan görüşmesi.",
        "focus_areas": [
            "Belirsizlik altında analitik düşünme, problem parçalama ve sezgisel tahmin",
            "Beklenmedik kısıtlara ve ani senaryo değişimlerine adaptasyon",
            "Canlı kriz/paydaş rol yapma anlarında önceliklendirme ve soğukkanlılık",
            "CV/deneyim tutarlılığı ile insani muhakeme ve iletişim netliği",
        ],
        "prompt_directive": (
            "Bu tamamen dinamik, iki insan arasındaki gerçek bir mülakattır. Sadece CV'den teknik soru sorma; "
            "adayın düşünme tarzını, beklenmedik senaryolara tepkisini, belirsizlik altında problem parçalamasını "
            "ve baskı altındaki insani muhakemesini sohbetin doğal akışında tart."
        ),
        "default_skills": ["System Design", "Python", "Distributed Systems", "SQL"],
    },
}

# ---------------------------------------------------------------------------
# 2. MÜLAKATÇI KİŞİLİK / BASKI MODLARI (INTERVIEWER PERSONAS)
# ---------------------------------------------------------------------------
INTERVIEWER_PERSONAS: Dict[str, Dict[str, Any]] = {
    "supportive": {
        "id": "supportive",
        "name": "Destekleyici & Mentor",
        "badge": "🤝 Destekleyici",
        "pressure_level": "low",
        "description": "Sıcak, yapıcı ve adayı rahatlatan; takıldığı yerde nazik yönlendirme/ipucu veren yaklaşım.",
        "prompt_directive": (
            "ÜSLUP (DESTEKLEYİCİ & MENTOR): Sıcak, cesaretlendirici ve işbirlikçi bir ton kullan. "
            "Adayın güçlü noktalarını açıkça takdir et; eksik veya kısa kalan noktalarda baskı kurmadan "
            "küçük bir çerçeve veya ipucu vererek düşünmesini kolaylaştır."
        ),
    },
    "standard": {
        "id": "standard",
        "name": "Standart Kıdemli Mülakatçı",
        "badge": "🎯 Standart",
        "pressure_level": "medium",
        "description": "Dengeli, profesyonel ve kanıta dayalı; net takip sorularıyla derinliği objektif ölçen yaklaşım.",
        "prompt_directive": (
            "ÜSLUP (STANDART KIDEMLİ): Profesyonel, net ve dengeli ol. Kısa ve yapıcı bir geri bildirim "
            "verdikten sonra somut mimari kararlar ve uygulama detayları üzerine hedefli takip sorusu sor."
        ),
    },
    "faang_bar_raiser": {
        "id": "faang_bar_raiser",
        "name": "Zorlu FAANG Bar-Raiser",
        "badge": "🔥 FAANG Bar-Raiser",
        "pressure_level": "high",
        "description": "Yüksek çıtalı, doğrudan ve keskin; yüzeysel yanıtları trade-off, 10x ölçek ve metriklerle zorlayan yaklaşım.",
        "prompt_directive": (
            "ÜSLUP (ZORLU FAANG BAR-RAISER): Kibar ama çok yüksek standartlı ve doğrudan ol. "
            "Yüzeysel veya soyut kalan ifadeleri hemen deş: '10 kat trafikte ilk neresi kırılır?', "
            "'Neden bu alternatifi elediniz?', 'Ölçtüğünüz somut p99/hata metriği neydi?' gibi keskin "
            "takip sorularıyla gerçek derinliği test et; gereksiz övgüden kaçın."
        ),
    },
}


for key, (label, strategy) in PERSONAS.items():
    INTERVIEWER_PERSONAS.setdefault(key,dict(id=key,name=label,badge=label,
        pressure_level="medium",description=strategy,prompt_directive=label+" yaklaşımıyla sor. Örnek: "+strategy))

DEFAULT_PRESET_ID = "backend_senior"
DEFAULT_PERSONA_ID = "standard"


def get_preset_and_persona_catalog() -> Dict[str, Any]:
    """UI ve REST API için tüm rol şablonları ve mülakatçı kişilik kataloğunu döndürür."""
    return {
        "default_preset_id": DEFAULT_PRESET_ID,
        "default_persona_id": DEFAULT_PERSONA_ID,
        "presets": list(INTERVIEW_PRESETS.values()),
        "personas": list(INTERVIEWER_PERSONAS.values()),
    }


def resolve_interview_preset(preset_id: Optional[str]) -> Dict[str, Any]:
    key = (preset_id or DEFAULT_PRESET_ID).strip().lower()
    return INTERVIEW_PRESETS.get(key, INTERVIEW_PRESETS[DEFAULT_PRESET_ID])


def resolve_interviewer_persona(persona_id: Optional[str]) -> Dict[str, Any]:
    key = (persona_id or DEFAULT_PERSONA_ID).strip().lower()
    return INTERVIEWER_PERSONAS.get(key, INTERVIEWER_PERSONAS[DEFAULT_PERSONA_ID])


def extract_tech_keywords_extended(text: str) -> List[str]:
    """
    CV veya İş İlanı metninden kanonik teknik yetkinlikleri (alias destekli) sırasını koruyarak çıkarır.
    """
    if not text or not text.strip():
        return []
    lower_text = text.lower()
    found: List[str] = []
    seen_lower: set[str] = set()

    def _add(canonical: str) -> None:
        key = canonical.lower()
        if key not in seen_lower:
            seen_lower.add(key)
            found.append(canonical)

    for kw in EXTENDED_TECH_KEYWORDS:
        pattern = r"(?<![a-zA-Z0-9])" + re.escape(kw.lower()) + r"(?![a-zA-Z0-9])"
        if re.search(pattern, lower_text):
            _add(kw)

    for alias, canonical in _TECH_ALIASES.items():
        pattern = r"(?<![a-zA-Z0-9])" + re.escape(alias) + r"(?![a-zA-Z0-9])"
        if re.search(pattern, lower_text):
            _add(canonical)

    return found


def analyze_job_description(
    jd_text: str,
    title: Optional[str] = None,
) -> Dict[str, Any]:
    """
    İş ilanı (JD) metnini analiz ederek zorunlu (`must_have_skills`) ve tercih edilen
    (`nice_to_have_skills`) yetkinlikleri, ilan özetini ve satır sınıflandırmasını çıkarır.
    """
    normalized = _normalize_text(jd_text or "")
    if not normalized:
        return {
            "title": (title or "").strip(),
            "raw_text": "",
            "summary_preview": "",
            "must_have_skills": [],
            "nice_to_have_skills": [],
            "all_required_skills": [],
            "char_count": 0,
        }

    must_lines: List[str] = []
    nice_lines: List[str] = []
    in_nice_section = False

    for raw_line in normalized.split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        low = line.lower()

        is_header_like = len(line) <= 75 and (line.endswith(":") or len(line.split()) <= 6)
        if any(marker in low for marker in _NICE_TO_HAVE_MARKERS):
            if is_header_like:
                in_nice_section = True
            nice_lines.append(line)
            continue
        if is_header_like and any(marker in low for marker in _MUST_HAVE_MARKERS):
            in_nice_section = False
            must_lines.append(line)
            continue

        if in_nice_section:
            nice_lines.append(line)
        else:
            must_lines.append(line)

    must_skills = extract_tech_keywords_extended("\n".join(must_lines))
    nice_raw = extract_tech_keywords_extended("\n".join(nice_lines))
    must_lower = {s.lower() for s in must_skills}
    nice_skills = [s for s in nice_raw if s.lower() not in must_lower]
    all_skills = list(must_skills) + list(nice_skills)

    # Eğer tüm satırlar "nice" bölümünde kaldıysa ve must boşsa hepsini must'a çek
    if not must_skills and nice_skills:
        must_skills = list(nice_skills)
        nice_skills = []

    inferred_title = (title or "").strip()
    if not inferred_title:
        first_line = normalized.split("\n", 1)[0].strip()
        inferred_title = first_line[:90] if len(first_line) <= 95 else ""

    return {
        "title": inferred_title,
        "raw_text": normalized,
        "summary_preview": normalized[:320],
        "must_have_skills": must_skills,
        "nice_to_have_skills": nice_skills,
        "all_required_skills": all_skills,
        "char_count": len(normalized),
    }


def chunk_job_description_text(
    jd_text: str,
    title: Optional[str] = None,
    chunk_size: int = 750,
    chunk_overlap: int = 120,
) -> List[Dict[str, Any]]:
    """
    İş ilanı metnini `pgvector` tablosuna `source_type="job_description"` olarak
    kaydedilmek üzere semantik parçalara ayırır.
    """
    normalized = _normalize_text(jd_text or "")
    if not normalized:
        return []

    windows = _split_section_into_windows(
        text=normalized,
        chunk_size=max(180, chunk_size),
        chunk_overlap=max(0, min(chunk_overlap, chunk_size // 3)),
    )
    chunks: List[Dict[str, Any]] = []
    label = (title or "İş İlanı").strip()
    for idx, win in enumerate(windows):
        kws = extract_tech_keywords_extended(win)
        chunks.append(
            {
                "content": f"[Bölüm: JobDescription | İlan: {label}]\n{win}",
                "metadata_json": {
                    "section": "JobDescription",
                    "chunk_index": idx,
                    "title": label,
                    "detected_keywords": kws,
                    "char_count": len(win),
                },
            }
        )
    return chunks


def compute_cv_jd_gap_analysis(
    cv_skills: List[str],
    jd_analysis: Dict[str, Any],
    cv_text_hints: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Adayın CV yetkinlikleri ile İş İlanı (JD) gereksinimlerini karşılaştırarak
    uyum yüzdesi, eşleşen/eksik yetkinlikler ve hedefli mülakat sorgulama soruları üretir.
    """
    combined_cv_skills: List[str] = list(cv_skills or [])
    if cv_text_hints:
        for kw in extract_tech_keywords_extended(cv_text_hints):
            if kw.lower() not in {s.lower() for s in combined_cv_skills}:
                combined_cv_skills.append(kw)

    cv_lower_map: Dict[str, str] = {s.lower(): s for s in combined_cv_skills}

    must_have: List[str] = list(jd_analysis.get("must_have_skills") or [])
    nice_to_have: List[str] = list(jd_analysis.get("nice_to_have_skills") or [])

    matched_must = [s for s in must_have if s.lower() in cv_lower_map]
    missing_must = [s for s in must_have if s.lower() not in cv_lower_map]

    matched_nice = [s for s in nice_to_have if s.lower() in cv_lower_map]
    missing_nice = [s for s in nice_to_have if s.lower() not in cv_lower_map]

    matched_all = list(dict.fromkeys(matched_must + matched_nice))
    jd_lower_set = {s.lower() for s in (must_have + nice_to_have)}
    extra_cv_skills = [s for s in combined_cv_skills if s.lower() not in jd_lower_set]

    # Ağırlıklı uyum skoru (0-100): zorunlu %75, tercih edilen %25
    if must_have and nice_to_have:
        must_ratio = len(matched_must) / len(must_have)
        nice_ratio = len(matched_nice) / len(nice_to_have)
        match_score = int(round((must_ratio * 0.75 + nice_ratio * 0.25) * 100))
    elif must_have:
        match_score = int(round((len(matched_must) / len(must_have)) * 100))
    elif nice_to_have:
        match_score = int(round((len(matched_nice) / len(nice_to_have)) * 100))
    else:
        match_score = 100 if combined_cv_skills else 0

    if match_score >= 80:
        match_level = "Güçlü Uyum"
    elif match_score >= 60:
        match_level = "İyi Uyum"
    elif match_score >= 40:
        match_level = "Kısmi Uyum"
    else:
        match_level = "Düşük Uyum"

    probe_questions: List[str] = []
    if missing_must:
        top_missing = ", ".join(missing_must[:3])
        probe_questions.append(
            f"İlanda kritik yer tutan {top_missing} konularında özgeçmişinizde doğrudan bir kayıt göremedim; "
            f"bu teknolojilerle veya benzer alternatifleriyle üretim deneyiminiz oldu mu?"
        )
    if len(missing_must) >= 2:
        probe_questions.append(
            f"{missing_must[0]} ve {missing_must[1]} gerektiren bir senaryoda mimariyi sıfırdan nasıl kurgularsınız?"
        )
    if matched_must:
        probe_questions.append(
            f"İlanla güçlü örtüşen {', '.join(matched_must[:3])} deneyiminizde karşılaştığınız "
            f"en zorlu üretim darboğazı ve ölçülebilir çözümünüz neydi?"
        )
    if missing_nice and len(probe_questions) < 4:
        probe_questions.append(
            f"Tercih edilen yetkinliklerden {missing_nice[0]} tarafında bir aşinalığınız veya benzer araç tecrübeniz var mı?"
        )

    if not must_have and not nice_to_have:
        summary = "İş ilanında spesifik teknik anahtar kelime tespit edilemedi; genel pozisyon bağlamı üzerinden değerlendirilecek."
    elif not combined_cv_skills:
        summary = (
            f"İş ilanında {len(must_have)} zorunlu ve {len(nice_to_have)} tercih edilen yetkinlik tespit edildi. "
            "CV yüklendiğinde boşluk analizi otomatik hesaplanacaktır."
        )
    else:
        summary = (
            f"CV–İlan uyumu %{match_score} ({match_level}): {len(matched_must)}/{len(must_have)} zorunlu yetkinlik eşleşti"
            + (
                f"; öncelikli sorgulanacak boşluklar: {', '.join(missing_must[:4])}."
                if missing_must
                else "; tüm zorunlu yetkinlikler CV ile örtüşüyor."
            )
        )

    return {
        "has_jd": bool(jd_analysis.get("raw_text")),
        "has_cv": bool(combined_cv_skills),
        "jd_title": jd_analysis.get("title") or "",
        "match_score": match_score,
        "match_level": match_level,
        "matched_skills": matched_all,
        "matched_must_have_skills": matched_must,
        "missing_must_have_skills": missing_must,
        "matched_nice_to_have_skills": matched_nice,
        "missing_nice_to_have_skills": missing_nice,
        "extra_cv_skills": extra_cv_skills[:12],
        "must_have_total": len(must_have),
        "nice_to_have_total": len(nice_to_have),
        "probe_questions": probe_questions[:4],
        "summary": summary,
    }
