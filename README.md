# Autonomous AI Interview Simulator

**LangGraph**, **FastAPI**, **PostgreSQL (`pgvector`)** ve **WebRTC / WebSocket** tabanlı, gerçek zamanlı **söz kesilebilir (interruptible / barge-in)** otonom teknik mülakat simülatörü.

Adayın PDF özgeçmişini anlamlı bölümlere (`Summary`, `Experience`, `Projects`, `Skills`, `Education`) ayırarak `pgvector` veritabanına gömer (RAG), mülakat esnasında adayın CV'sindeki gerçek projelere dayalı sorular üretir ve aday mülakatçının sözünü kestiği anda (`vad_speech_start` / `interrupt`) aktif ses (ElevenLabs) ve video/avatar (HeyGen) akışını milisaniyesinde durdurarak yeni bağlama uyum sağlayan bir kurtarma yanıtı üretir.

> ### 👥 Ekip Çalışması & Görev Takibi
> - **📋 [TASKS.md — Takım Görev Panosu](./TASKS.md):** Açık görevleri (`T-01` .. `T-15`) seç, branch aç, alt maddeleri işaretle ve kaldığın yeri takip et.
> - **🤝 [CONTRIBUTING.md — Katkı & Branch Rehberi](./CONTRIBUTING.md):** Kurulum, branch isimlendirme, PR ve çakışma önleme kuralları.
> - **🗺️ [ROADMAP.md — Tamamlanan Aşamalar (0–14)](./ROADMAP.md):** Bugüne kadar geliştirilen ve test edilen tüm özelliklerin kaydı.

---

## Temel Özellikler

- **Tamamen Asenkron (`async/await`) Python Mimarisi:** FastAPI, SQLAlchemy `AsyncSession` (`asyncpg`), `httpx.AsyncClient` ve `asyncio.Task` tabanlı sıfır bloklamalı gerçek zamanlı akış.
- **Bölüm Duyarlı PDF Özgeçmiş Ayrıştırma & `pgvector` RAG:**
  - `pypdf` ve `asyncio.to_thread` ile non-blocking PDF okuma.
  - Özgeçmiş başlıklarını (`Experience`, `Projects`, `Skills` vb.) tespit ederek bölüm ve sayfa bağlamını koruyan semantik parçalama (`[Bölüm: Projects | Sayfa: 1]`).
  - OpenAI `text-embedding-3-small` (`1536` boyut) toplu vektör gömme + çevrimdışı/test ortamları için deterministik L2-normalize n-gram vektör yedeklemesi.
- **3 Düğümlü LangGraph Durum ve Söz Kesme (Interrupt) Mimarisi:**
  - **`InterviewState`:** Konuşma geçmişi (`messages`), RAG'dan çekilen aday yetkinlik profili (`candidate_profile`) ve söz kesme bayrağı (`is_interrupted`).
  - **Düğüm 1 (`context_retrieval_node`):** Soru üretilmeden önce adayın son cümlesine göre `pgvector` üzerinden en alakalı CV parçalarını çeker.
  - **Düğüm 2 (`interviewer_llm_node`):** OpenAI (`gpt-4o-mini`) veya Google Gemini (`gemini-2.5-flash`) ile dinamik soru ve geri bildirim üretir.
  - **Düğüm 3 (`interrupt_handler_node`):** WebRTC/WebSocket üzerinden söz kesme sinyali geldiğinde aktif ses/video görevini iptal eder, mülakatçının yarıda kalan cümlesini ve adayın araya girdiği ifadeyi kurtarma bağlamı olarak işleyip LLM'i yeniden tetikler.
- **Harici Medya Sentezi (ElevenLabs & HeyGen):** Yerel model eğitimi veya ağır ses sentezi (XTTSv2/RVC) içermez; tamamen harici streaming API'leri (`cancel_event` ile kesilebilir chunk akışı) kullanır.
- **Gerçek Zamanlı WebRTC / WebSocket Stüdyo Arayüzü (`frontend/`):**
  - Kamera ve mikrofon (`getUserMedia` + `RTCPeerConnection`),
  - Web Audio API (`AnalyserNode`) tabanlı gerçek zamanlı VAD (Voice Activity Detection) ses enerjisi ölçümü ve otomatik söz kesme,
  - Tarayıcı tabanlı canlı Türkçe STT (`SpeechRecognition`) ve kelime kelime akan mülakatçı altyazısı (`spoken_progress`).

---

## LangGraph İş Akışı Mimarisi

```mermaid
flowchart LR
    START(["START"]) --> ROUTE{"is_interrupted?"}
    ROUTE -- "True (Söz Kesildi)" --> N3["Düğüm 3: interrupt_handler_node\n(Ses/Video Durdur & Kurtarma Bağlamı Ekle)"]
    ROUTE -- "False (Normal Tur)" --> N1["Düğüm 1: context_retrieval_node\n(pgvector Asenkron CV/RAG Çekimi)"]
    N3 --> N1
    N1 --> N2["Düğüm 2: interviewer_llm_node\n(OpenAI / Gemini Dinamik Soru & Geri Bildirim)"]
    N2 --> END(["END"])
```

---

## Proje Dizin Yapısı

```text
ai-interview-simulator/
├── main.py                     # FastAPI uygulama girişi, lifespan, CORS ve statik arayüz sunumu
├── config.py                   # pydantic-settings tabanlı ortam değişkenleri yönetimi
├── docker-compose.yml          # PostgreSQL 16 + pgvector konteyner yapılandırması
├── requirements.txt            # Asenkron Python bağımlılıkları
├── .env.example                # Örnek ortam değişkenleri şablonu
├── agents/
│   ├── state.py                # InterviewState ve InterviewStage tanımları
│   └── graph.py                # LangGraph StateGraph (Context Retrieval, Interviewer LLM, Interrupt Handler)
├── db/
│   ├── init.sql                # pgvector ve uuid-ossp başlangıç SQL betiği
│   ├── session.py              # AsyncEngine, AsyncSession ve sağlık kontrolü
│   ├── models.py               # InterviewSession ve DocumentChunk (Vector) ORM modelleri
│   └── rag.py                  # Asenkron batch embedding ve pgvector cosine_distance araması
├── routers/
│   └── interview.py            # REST API uç noktaları ve /ws/interview/{session_id} WebSocket yönetimi
├── services/
│   ├── session_manager.py      # Aktif WebSocket ve asyncio.Task iptal (barge-in) yöneticisi
│   ├── media_service.py        # ElevenLabs TTS chunk stream & HeyGen Streaming Avatar servisi
│   └── resume_service.py       # Asenkron PDF ayrıştırma ve bölüm duyarlı (section-aware) chunking
├── frontend/
│   ├── index.html              # Gerçek zamanlı WebRTC/WebSocket mülakat stüdyosu arayüzü
│   └── app.js                  # Kamera, mikrofon, Web Audio VAD, STT ve WebSocket istemci mantığı
└── tests/
    └── test_interrupt_flow.py  # Uçtan uca WebSocket + pgvector RAG + LangGraph Interrupt test betiği
```

---

## Hızlı Kurulum ve Çalıştırma

### 1. Veritabanını Başlatın (Docker PostgreSQL + `pgvector`)

```bash
docker compose up -d
```

### 2. Sanal Ortamı Kurun ve Bağımlılıkları Yükleyin

```bash
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\activate
# Linux / macOS:
# source .venv/bin/activate

pip install -r requirements.txt
```

### 3. Ortam Değişkenlerini Ayarlayın

```bash
cp .env.example .env
```

`.env` dosyasında kendi API anahtarlarınızı (`OPENAI_API_KEY`, `GEMINI_API_KEY`, `ELEVENLABS_API_KEY`, `LIVEAVATAR_API_KEY`) tanımlayabilirsiniz. *(API anahtarları tanımlanmasa bile sistem deterministik RAG vektörleri ve bağlam-duyarlı simülasyon moduyla uçtan uca çalışır.)*

### 4. FastAPI Sunucusunu Başlatın

```bash
uvicorn main:app --reload
```

- **WebRTC / WebSocket Stüdyo Arayüzü:** [http://localhost:8000](http://localhost:8000)
- **Swagger / OpenAPI Dokümantasyonu:** [http://localhost:8000/docs](http://localhost:8000/docs)
- **Sistem & `pgvector` Sağlık Kontrolü:** [http://localhost:8000/health](http://localhost:8000/health)

---

## Üretim ortamı (Docker Compose)

Üretim paketi PostgreSQL/pgvector, Alembic migration, FastAPI ve HTTPS/WebSocket
proxy'si olarak Nginx içerir. İlk kurulum için:

```powershell
Copy-Item .env.prod.example .env.prod
# .env.prod içinde POSTGRES_PASSWORD, JWT_SECRET_KEY, CORS_ORIGINS ve INVITE_BASE_URL değerlerini ayarlayın.
# Alan adınıza ait TLS sertifikalarını deploy/certs/fullchain.pem ve deploy/certs/privkey.pem olarak koyun.
docker compose --env-file .env.prod -f docker-compose.prod.yml up -d --build
docker compose --env-file .env.prod -f docker-compose.prod.yml ps
```

Nginx 80 numaralı portu HTTPS'ye yönlendirir ve 443 üzerinden HTTP/WebSocket
trafiğini uygulamaya aktarır. `migrate` servisi veritabanı sağlıklı olduktan sonra
`alembic upgrade head` çalıştırır; uygulama migration başarılı olmadan başlamaz.
`https://<alan-adı>/health` yanıtında `"status": "ok"` ve
`"database": {"connected": true}` görünmelidir. Sertifikalar bu paket tarafından
üretilmez; alan adınız için geçerli sertifikaları sağlamanız gerekir.

Geliştirme ortamındaki mevcut bir veritabanını migration yönetimine geçirirken
önce şemanın modellerle eşleştiğini `alembic check` ile doğrulayın. Yalnızca
eşleşiyorsa `alembic stamp head` kullanın; ilk migration mevcut tabloları
yeniden oluşturmaya çalışır. Yeni üretim veritabanında stamp gerekmez.

## API ve WebSocket Protokolü

### REST Uç Noktaları

| Metot | Uç Nokta | Açıklama |
| :--- | :--- | :--- |
| `POST` | `/api/v1/interviews` | Yeni bir mülakat oturumu ve başlangıç LangGraph durumu oluşturur. |
| `GET` | `/api/v1/interviews` | Geçmiş ve aktif mülakat oturumlarını skorlarıyla listeler. |
| `GET` | `/api/v1/interviews/{session_id}/history` | Kayıtlı bir oturumun tüm geçmişini ve LangGraph durumunu geri yükler. |
| `GET` | `/api/v1/interviews/{session_id}/state` | Aktif oturumun `current_stage`, `is_interrupted`, `interruption_count`, `turn_count` bilgilerini döndürür. |
| `POST` / `GET` | `/api/v1/interviews/{session_id}/report` | 5 boyutlu mülakat değerlendirme & puanlama raporu (Scorecard + Markdown) üretir/döndürür. |
| `POST` | `/api/v1/interviews/{session_id}/resume/upload` | PDF özgeçmiş yükler, anlamlı parçalara böler, `pgvector`'e kaydeder ve `candidate_profile`'ı günceller. |
| `GET` | `/api/v1/interviews/{session_id}/documents` | Oturuma ait `pgvector` tablosundaki tüm kayıtlı CV/doküman parçalarını listeler. |
| `POST` | `/api/v1/interviews/{session_id}/rag/search` | Doğrudan `pgvector` kosinüs benzerliği ve bölüm (`section`) bazlı RAG sorgusu çalıştırır. |
| `GET` | `/api/v1/interviews/presets` | 5 rol şablonu (Backend, System Design, Full-Stack, AI/LLM, Behavioral) ve 3 kişilik modunu (Destekleyici, Standart, FAANG Bar-Raiser) listeler. |
| `POST` | `/api/v1/interviews/{session_id}/config` | Aktif oturumun rol şablonunu ve mülakatçı kişilik modunu canlı günceller. |
| `POST` | `/api/v1/interviews/{session_id}/job-description` | İş ilanı (JD) metnini `pgvector`'e gömer ve CV ↔ JD boşluk analizini hesaplar. |
| `GET` | `/api/v1/interviews/{session_id}/gap-analysis` | Oturumun güncel CV ↔ İş İlanı (JD) uyum skorunu ve eksik yetkinliklerini döndürür. |
| `GET` | `/api/v1/interviews/{session_id}/progress` | Canlı adaptif zorluk seviyesi, 6 aşamalı ilerleme çizelgesi ve konu kapsamı özetini döndürür. |
| `POST` | `/api/v1/interviews/{session_id}/difficulty` | Zorluk kalibrasyon modunu (`auto` / `manual`) ve seviyesini (`junior`..`staff`) canlı günceller. |
| `GET` | `/api/v1/interviews/challenges` | Canlı kodlama sandbox'ı için hazır teknik görevleri ve Python/JS başlangıç şablonlarını döndürür. |
| `POST` | `/api/v1/interviews/{session_id}/code/run` | Adayın kodunu izole ve zaman aşımı korumalı sandbox'ta çalıştırır ve birim test sonuçlarını döndürür. |
| `GET` | `/api/v1/interviews/analytics/overview` | Tüm geçmiş ve aktif oturumların KPI, TTFB, 5 boyutlu ortalama ve kıyaslama analitiğini döndürür. |
| `GET` | `/api/v1/interviews/{session_id}/analytics` | Tek oturumun TTFB (min/avg/p95/max), barge-in oranı, derinlik yörüngesi ve replay zaman çizelgesini döndürür. |
| `GET` | `/api/v1/interviews/{session_id}/report/export` | Değerlendirme raporunu `format=json|markdown|html` (yazdırılabilir PDF) biçiminde dışa aktarır. |
| `GET` | `/api/v1/interviews/{session_id}/replay` | Mülakatın tur bazlı Replay zaman çizelgesini, zayıf/güçlü turları ve önbellekli koçluğu döndürür. |
| `POST` | `/api/v1/interviews/{session_id}/replay/coach` | Belirli bir tur veya tüm oturum için "Daha güçlü nasıl yanıt verilebilirdi?" AI koçluk analizi üretir. |
| `GET` | `/api/v1/interviews/voices` | Kullanılabilir ElevenLabs TTS ses kataloğunu ve varsayılan kadın/erkek ses ID'lerini listeler. |
| `POST` | `/api/v1/interviews/{session_id}/voice` | Oturumun ses modunu (`auto` / `manual`) ve aktif ElevenLabs `voice_id` ayarını canlı günceller. |
| `GET` | `/api/v1/interviews/liveavatar/avatars` | HeyGen LiveAvatar (`api.liveavatar.com`) kullanılabilir avatar listesini getirir. |
| `POST` | `/api/v1/interviews/{session_id}/avatar/liveavatar/{start,stop}` | HeyGen LiveAvatar LITE Mode + LiveKit HD video oturumunu başlatır / kredi korumalı kapatır. |
| `POST` | `/api/v1/interviews/{session_id}/avatar/webrtc/{new,start,ice,stop}` | Legacy HeyGen Interactive Avatar canlı WebRTC sinyalizasyon yaşam döngüsü. |

### WebSocket Mesaj Protokolü (`WS /ws/interview/{session_id}`)

**İstemciden Sunucuya (Client -> Server):**
- `{"type": "candidate_input", "text": "...", "client_spoken_text": "...", "playback_ms": 1850}`: Adayın konuşma metnini iletir ve mülakatçı yanıtını başlatır.
- `{"type": "playback_state", "turn_id": "...", "status": "playing"|"progress"|"ended", "playback_ms": 1200, "spoken_text": "..."}`: Tarayıcı Master Audio Clock oynatma konumunu sunucuyla senkronlar.
- `{"type": "vad_speech_start", "client_spoken_text": "...", "playback_ms": 1400}`: Aday konuşmaya başladığı anda aktif TTS ve HeyGen akışını anında susturur.
- `{"type": "interrupt", "text": "...", "client_spoken_text": "...", "playback_ms": 1400}`: Mülakatçının sözünü keser ve adayın duyduğu tam kelime üzerinden LangGraph kurtarma akışını (**Düğüm 3 -> Düğüm 1 -> Düğüm 2**) tetikler.
- `{"type": "audio_chunk", "audio_base64": "...", "transcript": "...", "use_server_stt": true, "is_final": true}`: Gerçek zamanlı ses paketi ve hibrit STT aktarımı.
- `{"type": "code_submission", "language": "python", "code": "...", "notes": "..."}`: Canlı kod/mimari çözümünü LangGraph teknik incelemesine gönderir.
- `{"type": "set_voice_config", "voice_mode": "auto"|"manual", "voice_id": "...", "avatar_id": "...", "avatar_name": "..."}`: Aktif ElevenLabs sesini canlı günceller (`auto` modunda avatar cinsiyetine göre otomatik eşleştirir).
- `{"type": "set_interview_config", "interview_preset": "...", "interviewer_persona": "..."}`: Aktif oturumun rol şablonunu ve mülakatçı kişilik/baskı modunu canlı değiştirir.
- `{"type": "set_difficulty_config", "difficulty_mode": "auto"|"manual", "difficulty_level": "junior"|"mid"|"senior"|"staff"}`: Adaptif zorluk modunu veya manuel zorluk kilidini canlı günceller.
- `{"type": "webrtc_signal", "signal_type": "offer", "sdp": "..."}`: WebRTC SDP/ICE sinyalizasyonu.

**Sunucudan İstemciye (Server -> Client):**
- `interviewer_text_start` & `interviewer_text_append`: Monotonik `turn_id` altında Streaming LLM cümle akışı, kelime ağırlıkları (`word_weights`) ve aşama bilgisi.
- `avatar_stream_sync`: HeyGen avatar görev senkronizasyon bilgisi.
- `tts_audio_chunk`: Base64 ses paketi, ElevenLabs milisaniye kelime hizalaması (`word_timings`), `ttfb_ms` ve `spoken_progress`.
- `interviewer_interrupted` & `interrupt_acknowledged`: Söz kesildiği anda mülakatçının hangi kelimede kaldığını (`partial_spoken_text`) bildirir.
- `interviewer_turn_complete`: Tüm cümlelerin birleşik `word_timings`, `total_duration_ms` ve `ttfb_ms` bilgileriyle tur kapanışını bildirir.

---

## Uçtan Uca Otomatik Testler

Tüm test paketlerini çalıştırmak için:

```bash
python tests/test_interrupt_flow.py
python tests/test_sync_engine.py
python tests/test_streaming_pipeline.py
python tests/test_vad_stt_pipeline.py
python tests/test_evaluation_report.py
python tests/test_session_persistence.py
python tests/test_coding_and_heygen.py
python tests/test_liveavatar_integration.py
python tests/test_security_hygiene.py
python tests/test_voice_matching_and_latency_fixes.py
python tests/test_embedding_resilience.py
python tests/test_presets_and_jd_gap.py
python tests/test_adaptive_difficulty.py
python tests/test_code_sandbox.py
python tests/test_analytics_and_export.py
python tests/test_replay_and_coaching.py
python tests/test_usability_audit.py
```
