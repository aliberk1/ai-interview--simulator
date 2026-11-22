# Autonomous AI Interview Simulator — Geliştirme Yol Haritası (ROADMAP)

Bu belge, projedeki geliştirme adımlarını, teknik kapsamı ve her aşamanın test/doğrulama durumunu canlı olarak takip eder.

---

## Tamamlanan Temel Aşamalar

- [x] **Aşama 0 — Master Audio Clock A/V/T (Ses + Görüntü + Yazı) Senkronizasyon Motoru**
  - ElevenLabs `/stream/with-timestamps` + `WordAlignmentAssembler` (milisaniye kelime hizalama)
  - Monotonik `turn_id` izolasyonu + istemci `playback_state` senkronizasyonu (oynatma ortasında doğru barge-in)
  - 60 FPS Master Audio Clock + MediaSource (`audio/mpeg`) düşük gecikmeli oynatma + Web Audio FFT dudak senkronlu SVG Avatar
  - Doğrulama: `tests/test_sync_engine.py`, `tests/test_interrupt_flow.py`, `node --check frontend/app.js`

---

## Aktif Geliştirme Aşamaları

### 1. Streaming LLM → Cümle Bazlı Paralel TTS Hattı (Ultra-Düşük Gecikme)
- **Durum:** ✅ Tamamlandı & Test Edildi
- **Hedefler:**
  - [x] `agents/graph.py`: OpenAI (`stream=True`) & Gemini (`streamGenerateContent?alt=sse`) token akışı + `SentenceStreamSplitter` + fallback cümle akışı
  - [x] `routers/interview.py`: Producer–Consumer `asyncio.Queue` ile 1. cümle bitmeden 2. cümleyi paralel üretip ElevenLabs TTS'e aktarma, monotonik zaman/kelime ofset birleştirme, `interviewer_text_append` & TTFB telemetrisi
  - [x] `frontend/app.js`: `interviewer_text_append` desteğiyle kesintisiz (gapless) MSE çoklu-cümle oynatma + TTFB ölçüm göstergesi
  - [x] Test: `tests/test_streaming_pipeline.py` + regresyon testleri (`test_sync_engine.py`, `test_interrupt_flow.py`, `node --check`)

### 2. Akıllı VAD (Hysteresis + Speech-Band Filtre) & Hibrit Sunucu STT Hattı
- **Durum:** ✅ Tamamlandı & Test Edildi
- **Hedefler:**
  - [x] `services/media_service.py`: Türkçe+İngilizce teknik terim normalizasyonu (`FastAPI`, `pgvector`, `LangGraph`, `WebRTC`, `Kubernetes`, `RabbitMQ` vb.)
  - [x] `frontend/app.js`: Konuşma frekans bandı (300Hz–3400Hz) + ~135ms sürdürülebilir konuşma onay penceresi (hysteresis VAD) ile yanlış söz kesmeyi önleme
  - [x] `frontend/app.js` & `frontend/index.html`: Tam ses kaydı tamponlayan Hibrit Sunucu STT (Deepgram/Whisper) anahtarı ve canlı VAD durum göstergesi
  - [x] Test: `tests/test_vad_stt_pipeline.py` + `node --check frontend/app.js`

### 3. Mülakat Sonu Otonom Değerlendirme & Puanlama Raporu (Scorecard)
- **Durum:** ✅ Tamamlandı & Test Edildi
- **Hedefler:**
  - [x] `services/evaluation_service.py`: 5 boyutlu puanlama (Teknik Derinlik, Sistem Tasarımı, İletişim Netliği, CV–Yanıt Tutarlılığı, Baskı/Barge-In Yönetimi), işe alım tavsiyesi, kanıt alıntıları ve Markdown rapor üretici (LLM + akıllı çevrimdışı fallback)
  - [x] `routers/interview.py`: `POST /api/v1/interviews/{session_id}/report` & `GET /api/v1/interviews/{session_id}/report`
  - [x] `frontend/index.html` & `frontend/app.js`: İnteraktif Değerlendirme Raporu Modalı + Markdown/Yazdır-PDF dışa aktarma
  - [x] Test: `tests/test_evaluation_report.py` + `node --check frontend/app.js`

### 4. Veritabanı Oturum Kalıcılığı & Geçmiş Mülakatlar
- **Durum:** ✅ Tamamlandı & Test Edildi
- **Hedefler:**
  - [x] `db/models.py` & `services/session_manager.py`: `InterviewTurn` ORM modeli, asenkron tur/rapor kalıcılığı + çevrimdışı bellek içi yedekleme
  - [x] `routers/interview.py`: `GET /api/v1/interviews` (oturum listesi) & `GET /api/v1/interviews/{session_id}/history` (oturum geçmişini geri yükleme)
  - [x] `frontend/index.html` & `frontend/app.js`: Sol panelde Geçmiş Mülakatlar listesi ve tek tıkla oturumu geri yükleme
  - [x] Test: `tests/test_session_persistence.py` + `node --check frontend/app.js`

### 5. Canlı Kodlama / Mimari Editörü & Gerçek HeyGen WebRTC Sinyalizasyon Köprüsü
- **Durum:** ✅ Tamamlandı & Test Edildi
- **Hedefler:**
  - [x] `frontend/index.html`, `frontend/app.js`, `routers/interview.py`, `agents/graph.py`: Canlı Kod/Mimari paneli (`code_submission` WS olayı + LangGraph kod inceleme bağlamı)
  - [x] `services/media_service.py`, `routers/interview.py`, `frontend/app.js`: Gerçek HeyGen Interactive Avatar WebRTC (`streaming.new`, `streaming.start`, `streaming.ice`, `streaming.stop`) sinyalizasyon köprüsü + `#heygenAvatarVideo` bağlantısı
  - [x] Test: `tests/test_coding_and_heygen.py` + 7 testlik tam regresyon paketi (`node --check frontend/app.js` dahil)

### 6. HeyGen LiveAvatar (api.liveavatar.com) LITE Mode + LiveKit HD Video & PCM 24kHz Senkronizasyonu
- **Durum:** ✅ Tamamlandı & Test Edildi
- **Hedefler:**
  - [x] `config.py` & `.env.example`: `LIVEAVATAR_API_KEY`, `LIVEAVATAR_AVATAR_ID`, `LIVEAVATAR_BASE_URL`, `LIVEAVATAR_MODE=LITE`, `LIVEAVATAR_IS_SANDBOX` desteği
  - [x] `services/liveavatar_service.py`: `/v1/avatars/public` avatar listeleme, `/v1/sessions/token` + `/v1/sessions/start` + `/v1/sessions/stop` (kredi korumalı kapanış), LITE WebSocket (`agent.speak` PCM 24kHz kareleme, `agent.speak_end`, `agent.interrupt`, sunucu olay dinleyici)
  - [x] `services/media_service.py` & `routers/interview.py`: ElevenLabs `pcm_24000` doğrudan akış + Free/Starter hesaplar için otomatik `mp3_44100_128` + tarayıcı Web Audio 24kHz PCM köprüsü (`liveavatar_pcm_push`), WS bağlantısı koptuğunda otomatik `/sessions/stop`
  - [x] `frontend/index.html` & `frontend/app.js`: LiveKit Client SDK v2, 16:9 HD LiveAvatar video sahnesi, avatar seçici, `agent.speak_started` / `agent.speak_ended` olaylarıyla 0ms drift altyazı kilidi, `beforeunload` kredi koruma
  - [x] Test: `tests/test_liveavatar_integration.py` + 8 testlik tam regresyon paketi (`node --check frontend/app.js` dahil)

### 7. Güvenlik Hijyeni, Otomatik Avatar–Ses Eşleştirme & RAG Embedding Dayanıklılığı
- **Durum:** ✅ Tamamlandı & Test Edildi
- **Hedefler:**
  - [x] `agents/graph.py`, `db/rag.py`, `services/evaluation_service.py`, `services/liveavatar_service.py`: Gemini API anahtarının URL query (`?key=`) yerine `x-goog-api-key` başlığıyla iletilmesi ve LiveAvatar WS URL query maskelemesi (`_redact_url_query`)
  - [x] `services/media_service.py`, `services/session_manager.py`, `routers/interview.py`, `frontend/index.html`, `frontend/app.js`: Avatar cinsiyetine göre otomatik ElevenLabs ses eşleştirme (Kadın: Sarah / Erkek: George), canlı ses seçici + özel Voice ID override (`REST /voice`, `WS set_voice_config`), gereksiz legacy `api.heygen.com` çağrılarının engellenmesi
  - [x] `db/rag.py`, `main.py`, `config.py`, `.env.example`: `gemini-embedding-001` (`outputDimensionality`) yükseltmesi, yerel 0ms embedding modları (`local`, `deterministic`, `mock`), HTTP 429 kota soğuma (cooldown + `Retry-After`) + çapraz sağlayıcı yedeği, LRU sorgu embedding önbelleği (`_QUERY_EMBEDDING_CACHE`), chunk `embedding_provider` metadata kaydı ve `/health` çalışma zamanı raporlaması
  - [x] Test: `tests/test_security_hygiene.py`, `tests/test_voice_matching_and_latency_fixes.py`, `tests/test_embedding_resilience.py` + 11 testlik tam regresyon paketi (`node --check frontend/app.js` dahil)

### 8. İş İlanı (JD) ↔ CV Boşluk Analizi & Rol/Kişilik Şablonları
- **Durum:** ✅ Tamamlandı & Test Edildi
- **Hedefler:**
  - [x] `services/preset_and_jd_service.py`: 5 rol şablonu (`backend_senior`, `system_design`, `frontend_fullstack`, `ai_ml_engineer`, `behavioral_leadership`), 3 mülakatçı kişilik modu (`supportive`, `standard`, `faang_bar_raiser`), alias destekli JD zorunlu/tercih edilen yetkinlik ayrıştırması ve ağırlıklı CV ↔ JD boşluk analizi + hedefli doğrulama soruları
  - [x] `agents/graph.py` & `services/evaluation_service.py`: System Prompt, çevrimdışı fallback ve Değerlendirme Raporu (Scorecard + Markdown) içine şablon odağı, kişilik tonu ve JD boşluk analizinin enjekte edilmesi; `pgvector` üzerinde `resume` + `job_description` birlikte RAG sorgusu
  - [x] `routers/interview.py`: `GET /presets`, `POST /{session_id}/config`, `POST /{session_id}/job-description`, `GET /{session_id}/gap-analysis`, CV yükleme sonrası otomatik boşluk yeniden hesaplama ve WS `set_interview_config`
  - [x] `frontend/index.html` & `frontend/app.js`: Rol şablonu & kişilik seçicileri, İş İlanı & Boşluk Analizi paneli (uyum çubuğu, örtüşen/eksik yetkinlik rozetleri, hedefli soru önizlemesi, örnek ilan doldurma) ve Scorecard JD özeti
  - [x] Test: `tests/test_presets_and_jd_gap.py` + 12 testlik tam regresyon paketi (`node --check frontend/app.js` dahil)

### 9. Adaptif Zorluk Motoru & Canlı Mülakat İlerleme/Süre Paneli
- **Durum:** ✅ Tamamlandı & Test Edildi
- **Hedefler:**
  - [x] `services/adaptive_engine.py`: 4 seviyeli (`junior`, `mid`, `senior`, `staff`) <1ms adaptif zorluk motoru (hysteresis yükseltme/dengeleme, manuel zorluk kilidi, 6 sütunlu konu kapsamı, 6 aşamalı ilerleme çizelgesi)
  - [x] `agents/graph.py` & `services/evaluation_service.py`: Her turda otomatik derinlik kalibrasyonu, System Prompt & fallback zorluk yönergeleri, Scorecard `adaptive_summary` + Markdown raporu
  - [x] `routers/interview.py`: `GET /{session_id}/progress`, `POST /{session_id}/difficulty`, WS `adaptive_progress_update` yayını ve `set_difficulty_config` canlı zorluk kontrolü
  - [x] `frontend/index.html` & `frontend/app.js`: Üst barda canlı süre sayacı (`⏱ MM:SS`) + adaptif zorluk rozeti; sağ panelde 6 aşamalı ilerleme çubuğu, derinlik metriği, manuel/otomatik zorluk seçici ve canlı konu kapsamı rozetleri
  - [x] Test: `tests/test_adaptive_difficulty.py` + 13 testlik tam regresyon paketi (`node --check frontend/app.js` dahil)

### 10. Güvenli Canlı Kod Çalıştırma Sandbox'ı & Hazır Teknik Görevler
- **Durum:** ✅ Tamamlandı & Test Edildi
- **Hedefler:**
  - [x] `services/code_sandbox_service.py`: 4 hazır teknik görev (`sliding_window_rate_limiter`, `lru_cache_o1`, `rag_top_k_cosine`, `idempotent_event_dedup`), Python AST / JS desen güvenlik engeli, `.env` izolasyonlu alt süreç ve sert zaman aşımı (timeout) korumalı birim test çalıştırıcısı
  - [x] `routers/interview.py`, `agents/graph.py`, `services/evaluation_service.py`: `GET /challenges`, `POST /{session_id}/code/run`, WS `code_submission` otomatik test koşumu + `code_execution_result`, gerçek test sonuçlarının LangGraph System Prompt / fallback ve Scorecard raporuna aktarılması
  - [x] `frontend/index.html` & `frontend/app.js`: Hazır görev seçici (otomatik şablon yükleme), `▶ Çalıştır & Test Et` butonu ve canlı test/konsol çıktı paneli
  - [x] Test: `tests/test_code_sandbox.py` + 14 testlik tam regresyon paketi (`node --check frontend/app.js` dahil)

### 11. Mülakat Analitik Panosu & Gelişmiş JSON / Yazdırılabilir PDF Raporlama
- **Durum:** ✅ Tamamlandı & Test Edildi
- **Hedefler:**
  - [x] `services/analytics_service.py` & `services/session_manager.py`: Tur bazlı TTFB/barge-in telemetri kaydı, tekil oturum TTFB (min/avg/p95/max) & replay zaman çizelgesi, çoklu oturum KPI & 5 boyutlu ortalama yetkinlik agregasyonu, yapısal JSON (`schema_version=1.1`) ve yazdırılabilir (`@media print`) HTML/PDF rapor üreteci
  - [x] `routers/interview.py`: `GET /analytics/overview`, `GET /{session_id}/analytics`, `GET /{session_id}/report/export?format=json|markdown|html`
  - [x] `frontend/index.html` & `frontend/app.js`: Üst barda `📈 Analitik Pano` modalı (KPI kartları, 5 boyut ortalaması, tur derinlik grafiği, oturum kıyaslama tablosu) + Scorecard modalında `📦 JSON İndir` ve `🖨️ Temiz PDF / Yazdır` aksiyonları
  - [x] Test: `tests/test_analytics_and_export.py` + 15 testlik tam regresyon paketi (`node --check frontend/app.js` dahil)

### 12. Session Replay Studio & Yapay Zeka Koçluk Geri Bildirimi
- **Durum:** ✅ Tamamlandı & Test Edildi
- **Hedefler:**
  - [x] `services/replay_coaching_service.py`: Tur bazlı soru–cevap–telemetri zaman çizelgesi (en zayıf/güçlü tur & odak tespiti), LLM + çevrimdışı kanıta dayalı tur koçluğu (`what_worked`, `missed_opportunities`, `stronger_answer_rewrite`, `follow_up_drill_question`) ve 3 maddelik aksiyon planı
  - [x] `routers/interview.py`: `GET /{session_id}/replay` ve `POST /{session_id}/replay/coach` (tek tur veya tüm oturum, önbellekli kalıcılık)
  - [x] `frontend/index.html` & `frontend/app.js`: Üst barda `🎬 Replay & Koçluk` modalı, etkileşimli tur scrubber'ı, otomatik oynatma + opsiyonel sesli okuma, Analitik Pano satırlarından tek tıkla Replay geçişi ve "Bu soruya daha güçlü nasıl yanıt verilebilirdi?" koçluk kartı
  - [x] Test: `tests/test_replay_and_coaching.py` + 16 testlik tam regresyon paketi (`node --check frontend/app.js` dahil)

### 13. Ekran Yeniden Tasarımı, Erişilebilirlik (A11y) & Otomatik Usability Testing
- **Durum:** ✅ Tamamlandı & Test Edildi
- **Hedefler:**
  - [x] `frontend/index.html` & `frontend/app.js`: 4 sekmeli sol çalışma alanı (`Kurulum` / `CV` / `İlan` / `Geçmiş`), 2 sekmeli sağ panel (`Diyalog` / `Telemetri`), açılır `Ses & Avatar` ayar çekmecesi, sadeleştirilmiş üst bar ve dikkat dağıtmayan **Odak Modu (`Alt+F`)**
  - [x] `frontend/index.html` & `frontend/app.js`: 16 bloklayıcı `alert()` çağrısının tamamı erişilebilir `aria-live="polite"` non-blocking **Toast bildirimlerine** dönüştürüldü; 3 adımlı rehberli başlangıç çubuğu, tek tıkla hızlı başlangıç çipleri, tüm modallarda `role="dialog"` / `aria-modal="true"` / `Esc` kapanışı ve klavye kısayolları (`Alt+F`, `Alt+I`, `Alt+M`, `?`) eklendi
  - [x] Test: `tests/test_usability_audit.py` (DOM bütünlüğü, 0 yinelenen/eksik ID, A11y, 0 `alert()`, bilgi mimarisi + 13 adımlı uçtan uca kullanıcı yolculuğu) + 17 testlik tam regresyon paketi (`node --check frontend/app.js` dahil)

### 14. 2 Aşamalı Sade Akış (Hazırlık Lobisi → Google Meet Tarzı Mülakat Odası) & LiveAvatar Oturum Koruması
- **Durum:** ✅ Tamamlandı & Test Edildi
- **Hedefler:**
  - [x] `frontend/index.html` & `frontend/app.js`: Tek adımlı **Hazırlık Lobisi (`#lobbyView`)** (profil/pozisyon, sürükle-bırak PDF CV yükleme, opsiyonel iş ilanı, otomatik medya/karşılama/HD avatar tercihleri, geçmiş oturum kartları) ve tek tıkla **Mülakat Odasına (`#roomView`)** geçiş
  - [x] `frontend/index.html` & `frontend/app.js`: Google Meet tarzı dikkat dağıtmayan canlı sahne, alt kontrol dock'u ve yalnızca talep edildiğinde açılan 4 panelli sağ çekmece (`Sohbet`, `Kodlama`, `CV & İlerleme`, `Ayarlar`), Lobiye dönüş / Mülakat bitirme sırasında temiz ses/medya/LiveAvatar/timer kapatma
  - [x] `services/liveavatar_service.py`: Yeni bir LiveAvatar oturumu başlatılırken eşzamanlı oturum limiti ve kredi sızıntısını önlemek için tüm diğer aktif oturumların otomatik `/sessions/stop` ile kapatılması; `HTTP 403 / 4033 (Insufficient credits)` durumunda otomatik ücretsiz **Sandbox HD Avatar (`Wayne`)** yedeğine geçiş ve arayüz Toast bilgilendirmesi
  - [x] Test: `tests/test_usability_audit.py` (2 aşamalı akış & 0 yetim DOM ID denetimi) + `tests/test_liveavatar_integration.py` (eşzamanlı oturum temizliği + 4033 Sandbox fallback doğrulaması) + 17 testlik tam regresyon paketi (`node --check frontend/app.js` dahil)

