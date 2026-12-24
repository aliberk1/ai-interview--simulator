# Autonomous AI Interview Simulator

**LangGraph**, **FastAPI**, **PostgreSQL (`pgvector`)** ve **WebRTC / WebSocket** tabanlı, gerçek zamanlı otonom teknik mülakat simülatörü.

**Standart mülakatta** adayın özgeçmişinden ilgili proje bilgilerini alarak sorular üretir. Mülakatçı konuşurken mikrofon yanıt toplamaz. **El Kaldır** ile söz istendiğinde o anki cümle tamamlanır. “Buyurun, söz sizde.” bittikten sonra el iner ve mikrofon yanıt almaya başlar.

### Doğal mülakat

1. Sunucudaki `.env` dosyasına GPT-Live 1.2 ve GPT-6.3 Astra erişimi olan bir projenin `OPENAI_API_KEY` değerini ekleyip sunucuyu yeniden başlatın. [WebRTC bağlantısı](https://developers.openai.com/api/docs/guides/voice-webrtc?api=live) için HTTPS veya localhost kullanın. API kullanımında sesli oturum süresi ve model kullanımı ayrıca ücretlendirilir.
2. **Konuşma biçimi** alanından **Doğal mülakat** seçin. CV ve ilanı bağlantıdan önce ekleyin. Odada **Kamera ve mikrofonla bağlan** düğmesine basın. Kamera önizlemesi yalnızca cihazınızda görünür. Görüntü GPT-Live veya avatar sağlayıcısına gönderilmez. **Bağlanınca kameramı aç** seçimini kaldırabilir veya görüşme sırasında kamerayı açıp kapatabilirsiniz. Kamera izni verilmezse sesli görüşme devam eder. Oturumu aynı sekmeden sürdürebilirsiniz.
3. Mikrofon sesi GPT-Live'a gider. Model, konuşurken de dinleyebilir. El kaldırma bir söz isteğidir. Sesli modda metin, beyaz tahta ve kod gönderimi kullanılmaz.
   - Mülakatçının sesi her zaman GPT-Live'dan gelir. Ses seçimini lobide yapın. Yerel avatar sesi tarayıcıda analiz ederek ağzını hareket ettirir. Doğal mülakat için `TTS_PROVIDER` ayarını değiştirmeniz gerekmez.
   - **Simli AI** için `.env` dosyasına `SIMLI_API_KEY` ekleyip sunucuyu yeniden başlatın. Varsayılan yüz Anna'dır. `SIMLI_FACE_ID` ile [başka bir yüz](https://docs.simli.com/api-reference/preset-faces) seçebilirsiniz. Lobide **Mülakatçı görüntüsü → Simli AI** seçin. Mikrofon izni verildiğinde sunucu, doğrulanmış görüşme bağlantısı üzerinden geçici bir belirteç gönderir. Tarayıcı [Simli'ye](https://docs.simli.com/api-reference/simli-webrtc) yalnızca mülakatçının sesini 16 kHz mono PCM biçiminde iletir ve sessiz görüntüyü gösterir. Bu ses, adayın yanıtlarına yapılan atıfları içerebilir. Görüntü gecikebilir. Bağlantı kesilirse yerel avatar devreye girer. Simli dakika kullanımı ayrıca ücretlendirilebilir. Her bağlantının süresi kalan görüşme süresi, `MAX_LIVEAVATAR_MINUTES_PER_SESSION` ve 60 dakika ile sınırlıdır.
   - **ElevenLabs görseli** isteğe bağlıdır. `.env` içindeki `ELEVENLABS_API_KEY` için [Image & Video veya Flows izni ve en az Pro planı](https://elevenlabs.io/docs/eleven-api/guides/cookbooks/image-and-video) gerekir. Kurulumdan sonra `avatar-hazirla.bat` dosyasını çalıştırıp tek seferlik ücretli üretimi onaylayın. Sabit bir karakter tarifi gönderilir. `frontend/interviewer.png` içinde ağız açıklığı farklı dört kare üretilir. Karelerin hizasını kontrol edin ve sayfayı yenileyin. Görüşme sırasında ElevenLabs'a ses veya metin gönderilmez. Bu yöntem ses şiddetine göre kare seçer. Dosya yoksa yerleşik avatar kullanılır.
   - İsteğe bağlı **LiveAvatar HD** seçimi yerel görselin yerine HeyGen görüntüsünü açar. Ayrı bir `LIVEAVATAR_API_KEY` gerekir, kullanım ücretli olabilir. LITE modunda GPT-Live'ın sesinin bir kopyası 24 kHz PCM olarak LiveAvatar'a gönderilir. Ağ gecikmesi görüntüde kaymaya yol açabilir. HD kesilirse yerel avatarla devam edilir.
   - Varsayılan karakteri değiştirmek için `.env` içindeki `LIVEAVATAR_AVATAR_ID` değerini kaydedin, sunucuyu yeniden başlatın ve sayfayı yenileyin. Lobide LiveAvatar seçeneğinde karakterin adı görünür. Odadaki **Otomatik** seçimi sunucu ayarını kullanır. Elle seçilen karakter o görüşmede önceliklidir. GPT-Live sesini ayrıca seçebilirsiniz.
   - LiveAvatar için birincil anahtar `LIVEAVATAR_API_KEY`, isteğe bağlı yedekler `LIVEAVATAR_API_KEY_2` ile `LIVEAVATAR_API_KEY_8` arasındadır. Anahtarları yalnızca sunucudaki `.env` dosyasına yazıp sunucuyu yeniden başlatın. Listeleme veya oturum belirteci alma sırasında HTTP 401 dönerse her farklı anahtar en fazla bir kez denenir. Son başarılı oturum anahtarı sonraki bağlantıda önceliklidir. Kredi bakiyesi hesaba aittir. Kredi veya istek sınırında başka hesaba geçilmez. Başlangıçta kredi yetersizse Wayne Sandbox denenir.
   - Sunumdan önce `kredi-kontrol.bat` ile her hesabın [bakiyesini](https://docs.liveavatar.com/api-reference/users/get-user-credits) kontrol edebilirsiniz. Lobide **Doğal mülakat** ve **15 dakikalık LiveAvatar sunumunu seç** düğmesiyle LITE ve 15 dakika seçilir. [Ücretsiz planda](https://www.liveavatar.com/pricing) görüntü oturumu en fazla 2 dakikadır. 10 kredi yaklaşık 10 dakika görüntü sağlar. 15 dakika, sesli görüşmenin hedef süresidir.
   - Her yeni LITE bağlantısında etkin hesabın bakiyesi okunur. Kalan kredi süresi, geçen yayın süresiyle tahmin edilir. Başka bir uygulama aynı anda kredi harcarsa tahmin değişebilir. Görüntü oturumunun ayrı sayacı sağlayıcının bildirdiği süreyi kullanır. Son 10 saniyede sayaç uyarı verir.
   - Görüntünün bitmesine 2 saniye kaldığında, en az 30 saniye çalışmış bağlantı için yenileme denenir. Bunun için yeterli kredi, uygulamada kalan avatar kotası ve mülakatın bitmesine 15 saniyeden fazla olması gerekir. Bu sırada yerel avatar görünür. Kredi bitmek üzereyse veya bağlantı kurulamazsa GPT-Live sesi ve yerel avatarla devam edilir.
4. İlk bağlantıda CV ve ilandan sınırlı metin, rol ve varsa önceki görüşmenin son mesajları paylaşılır. GPT-Live teknik analiz için Astra'ya başvurabilir. Uygulama sunucusu metin dökümünü kaydeder. Kapanışta Astra'dan değerlendirme istenir. Model yanıtı alınamazsa yerel değerlendirme kullanılır. Kuruma bağlı görüşmelerin raporu mevcut İK paneline kaydedilir.

> ### 👥 Ekip Çalışması & Görev Takibi
> - **📋 [TASKS.md — Takım Görev Panosu](./TASKS.md):** Açık görevleri (`T-01` .. `T-15`) seç, branch aç, alt maddeleri işaretle ve kaldığın yeri takip et.
> - **🤝 [CONTRIBUTING.md — Katkı & Branch Rehberi](./CONTRIBUTING.md):** Kurulum, branch isimlendirme, PR ve çakışma önleme kuralları.
> - **🗺️ [ROADMAP.md — Tamamlanan Aşamalar (0–14)](./ROADMAP.md):** Bugüne kadar geliştirilen ve test edilen tüm özelliklerin kaydı.

---

## Gerçek ilanla mülakat provası

Hazırlık ekranında **Yazılım ilanı bul** bölümünü aç. Kaynak, teknoloji veya şehirle sonuçları daralt. **İlanı seç** ile hedef pozisyonu, ilan metnini ve **İlana özel** mülakat türünü doldur. Metni kontrol et, istersen CV ekle ve onaydan sonra **Mülakata başla** düğmesine bas. Bu bir simülasyondur. İşverene başvuru gönderilmez.

- Savunma Kariyer'in açık listesinin ilk 50 kaydı ve Lever üzerinden Peak ile Dream Games ilanları anahtarsız taranır.
- LinkedIn ve Kariyer.net arama özetleri için [Tavily](https://docs.tavily.com/documentation/api-reference/endpoint/search) anahtarını sunucunun `.env` dosyasında `TAVILY_API_KEY` olarak tanımlayıp sunucuyu yeniden başlat. Her site için son ayla sınırlı bir arama yapılır. Kapsam arama dizinine bağlıdır. Özet eksik veya ilan kapanmış olabilir. Kaynağı kontrol edip tam metni elle ekleyebilirsin.
- `GET /api/v1/interviews/practice-jobs` sonuçları işlem başına 30 dakika, hatalar bir dakika önbellekte kalır. Tavily yapılandırıldığında her yenileme döneminde iki sorgu kotadan düşebilir. Filtreleme tarayıcıda yapılır. İlan servislerine CV, isim veya görüşme içeriği gönderilmez.

## Temel Özellikler

- **Tamamen Asenkron (`async/await`) Python Mimarisi:** FastAPI, SQLAlchemy `AsyncSession` (`asyncpg`), `httpx.AsyncClient` ve `asyncio.Task` tabanlı sıfır bloklamalı gerçek zamanlı akış.
- **Bölüm Duyarlı PDF Özgeçmiş Ayrıştırma & `pgvector` RAG:**
  - `pypdf` ve `asyncio.to_thread` ile non-blocking PDF okuma.
  - Özgeçmiş başlıklarını (`Experience`, `Projects`, `Skills` vb.) tespit ederek bölüm ve sayfa bağlamını koruyan semantik parçalama (`[Bölüm: Projects | Sayfa: 1]`).
  - OpenAI `text-embedding-3-small` (`1536` boyut) toplu vektör gömme + çevrimdışı/test ortamları için deterministik L2-normalize n-gram vektör yedeklemesi.
- **Standart modda konuşma sırası**
  - Aday konuşurken geçici metin üzerinden tur başına en çok üç yanıt taslağı hazırlanabilir. Bu işlem ek model kullanımı doğurabilir. Yalnızca kesin metinle eşleşen taslak kullanılabilir.
  - Son sözcük bekleme süresini değiştirmez. Son sesin üzerinden 400 ms geçtiğinde kesin metin iletilir. Geçici metinde konuşma tanıma için 650 ms ayrılır. Model iki saniyelik süreyi aşarsa yerel bir takip sorusu kullanılır. Ses sentezinin süresi ayrıca değişebilir.
  - Yanıt 80 saniyeyi geçtiğinde yalnızca ekranda özetleme önerisi belirir.
  - Mülakatçı en fazla iki cümlelik yanıt üretir. Söz istediğinizde kalan cümleler atlanır.
  - Kapanışın sesi bittiğinde görüşme kapanır. Şirket davetiyle yapılan görüşmenin raporu ilgili şirketin **Analizler** ekranında görünür. Bağımsız ilan provaları işverenle paylaşılmaz.
- **Harici Medya Sentezi (ElevenLabs & HeyGen):** Yerel model eğitimi veya ağır ses sentezi (XTTSv2/RVC) içermez; tamamen harici streaming API'leri (`cancel_event` ile kesilebilir chunk akışı) kullanır.
- **Gerçek Zamanlı WebRTC / WebSocket Stüdyo Arayüzü (`frontend/`):**
  - Kamera ve mikrofon (`getUserMedia` + `RTCPeerConnection`),
  - Web Audio API (`AnalyserNode`) tabanlı gerçek zamanlı VAD (Voice Activity Detection) ses enerjisi ölçümü ve adayın konuşma süresinin takibi,
  - Tarayıcı tabanlı canlı Türkçe STT (`SpeechRecognition`) ve kelime kelime akan mülakatçı altyazısı (`spoken_progress`).

---

## Canlı görüşme akışı

1. Adayın yanıtıyla ilgili CV parçaları ve görüşme geçmişi alınır.
2. Model kısa bir yanıt üretir. Her cümle ayrı seslendirilir ve oynatmanın bittiği doğrulanır.
3. Sunucu varsa el kaldırma isteğini işler. Kapanışta yeni yanıt alınmaz ve rapor hazırlanır.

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
│   ├── session_manager.py      # Oturum geçmişi, oynatma ve söz sırası
│   ├── media_service.py        # ElevenLabs TTS chunk stream & HeyGen Streaming Avatar servisi
│   └── resume_service.py       # Asenkron PDF ayrıştırma ve bölüm duyarlı (section-aware) chunking
├── frontend/
│   ├── index.html              # Gerçek zamanlı WebRTC/WebSocket mülakat stüdyosu arayüzü
│   └── app.js                  # Kamera, mikrofon, Web Audio VAD, STT ve WebSocket istemci mantığı
└── tests/
    └── test_interrupt_flow.py  # Uçtan uca WebSocket + pgvector RAG + el kaldırma test betiği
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
| `GET` | `/api/v1/interviews/{session_id}/analytics` | Tek oturumun TTFB (min/avg/p95/max), derinlik yörüngesi ve replay zaman çizelgesini döndürür. |
| `GET` | `/api/v1/interviews/{session_id}/report/export` | Değerlendirme raporunu `format=json|markdown|html` (yazdırılabilir PDF) biçiminde dışa aktarır. |
| `GET` | `/api/v1/interviews/{session_id}/replay` | Mülakatın tur bazlı Replay zaman çizelgesini, zayıf/güçlü turları ve önbellekli koçluğu döndürür. |
| `POST` | `/api/v1/interviews/{session_id}/replay/coach` | Belirli bir tur veya tüm oturum için "Daha güçlü nasıl yanıt verilebilirdi?" AI koçluk analizi üretir. |
| `GET` | `/api/v1/interviews/voices` | Kullanılabilir ElevenLabs TTS ses kataloğunu ve varsayılan kadın/erkek ses ID'lerini listeler. |
| `POST` | `/api/v1/interviews/{session_id}/voice` | Oturumun ses modunu (`auto` / `manual`) ve aktif ElevenLabs `voice_id` ayarını canlı günceller. |
| `GET` | `/api/v1/interviews/liveavatar/avatars` | HeyGen LiveAvatar (`api.liveavatar.com`) kullanılabilir avatar listesini getirir. |
| `POST` | `/api/v1/interviews/{session_id}/avatar/liveavatar/{start,stop}` | HeyGen LiveAvatar LITE Mode + LiveKit HD video oturumunu başlatır / kredi korumalı kapatır. |
| `POST` | `/api/v1/interviews/{session_id}/avatar/webrtc/{new,start,ice,stop}` | Legacy HeyGen Interactive Avatar canlı WebRTC sinyalizasyon yaşam döngüsü. |

### WebSocket mesajları

Tarayıcı `/ws/interview/{session_id}?playback=sentence` bağlantısını kullanır. Her sesli cümle ayrı bir `turn_id` taşır. Görüşme turu sayısı bir yanıt için yalnızca bir kez artar.

- `interviewer_text_start` ve `tts_audio_chunk` metni ve sesi taşır. `interviewer_sentence_complete` ses üretiminin bittiğini bildirir.
- Tarayıcı `playback_state` ile oynatmayı takip eder. `status=ended` yalnızca ses bittiğinde gönderilir.
- `raise_hand` geçerli `turn_id` ile söz ister. Aynı cümle için tekrarlanan istekler tek sefer işlenir.
- `interviewer_turn_complete` o turda gerçekten söylenen metni içerir. `floor_open` sonrasında aday `candidate_input`, `audio_chunk`, `code_submission` veya `whiteboard_submission` gönderebilir.
- `end_interview` görüşmeyi elle bitirir. Otomatik ve elle kapanışta `interview_closing` ardından `interview_completed` gelir. `panel_ready` şirket raporunun durumunu belirtir.
- `set_voice_config`, `set_interview_config`, `set_difficulty_config` ve `webrtc_signal` ile ses, şablon, zorluk ve WebRTC ayarları güncellenir.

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
