# 📋 Takım Görev Panosu & Profesyonelleştirme Yol Haritası (`TASKS.md`)

Bu belge, projeyi **kurumsal / profesyonel iş mülakatı seviyesine** taşımak için planlanan özellikleri takip etmek, ekip üyeleri arasında iş bölümü yapmak ve **herkesin hangi görevde kaldığını şeffaf biçimde görmek** için hazırlanmıştır.

> **Önceki Tamamlanan Aşamalar (Aşama 0–14):** Temel mimari ve tamamlanan özelliklerin geçmişi için [ROADMAP.md](./ROADMAP.md) dosyasına, kurulum ve branch/PR kuralları için [CONTRIBUTING.md](./CONTRIBUTING.md) dosyasına bakın.

---

## 🚀 Nasıl Görev Alınır & Kaldığın Yerden Devam Edilir?

1. **Açık (`🟢 Açık`) bir görev seç:** Aşağıdaki özet tablodan henüz kimsenin üstlenmediği bir görev (`T-01` .. `T-15`) seç.
2. **Görevi sahiplen (çakışmayı önle):**
   - `main` dalını güncelle: `git checkout main && git pull origin main`
   - Görevin önerilen branch'ini aç: örn. `git checkout -b feat/t01-llm-failover`
   - Bu dosyada (`TASKS.md`) tablodaki **Sorumlu** sütununa `@github_kullanici_adin`, **Durum** sütununa `🟡 Devam Ediyor` yazıp ilk commit'ini at (veya GitHub'da bu görev için Issue açıp kendini **Assignee** yap).
3. **Alt görevleri işaretle (`- [ ]` → `- [x]`):** Geliştirme yaparken tamamladığın her alt maddeyi işaretle; yarım kaldıysan o görevin altına `> Kaldığım yer:` notu bırak ki sıradaki kişi veya ertesi gün sen anında devam edebilesin.
4. **Test et & PR aç:** İlgili testleri + `node --check frontend/app.js` kontrolünü çalıştır, `main` dalına **Pull Request (PR)** aç ve durumunu `🟣 PR İncelemede` yap.
5. **Merge sonrası kapat:** PR birleştiğinde tablodaki durumu `✅ Tamamlandı` olarak güncelle.

### Durum Etiketleri
- `🟢 Açık` — Henüz başlanmadı, herkes alabilir
- `🟡 Devam Ediyor` — Bir ekip üyesi üzerinde çalışıyor (branch aktif)
- `🟣 PR İncelemede` — Kod tamamlandı, `main` için review bekliyor
- `⏸️ Beklemede` — Yarım bırakıldı, başka biri devralabilir (`Kaldığım yer` notuna bak)
- `✅ Tamamlandı` — `main` dalına birleştirildi ve test edildi

---

## 📊 Özet Takip Tablosu

| ID | Özellik | Kategori | Öncelik | Zorluk | Sorumlu | Önerilen Branch | Durum |
| :--- | :--- | :--- | :---: | :---: | :--- | :--- | :--- |
| [T-01](#t-01-çoklu-llm-sağlayıcı-yedeği-failover-router) | Çoklu LLM Sağlayıcı Yedeği (Failover Router) | Ses & AI Güvenilirliği | 🔴 P0 | Orta | _Boş_ | `feat/t01-llm-failover` | 🟢 Açık |
| [T-02](#t-02-gerçek-zamanlı-deepgram-websocket-streaming-stt) | Gerçek Zamanlı Deepgram WebSocket Streaming STT | Ses & AI Güvenilirliği | 🔴 P0 | Zor | _Boş_ | `feat/t02-deepgram-streaming-stt` | 🟢 Açık |
| [T-03](#t-03-akustik-yankı-engelleme-aec--dinamik-vad-kalibrasyonu) | Akustik Yankı Engelleme (AEC) & Dinamik VAD | Ses & AI Güvenilirliği | 🟠 P1 | Orta | _Boş_ | `feat/t03-aec-dynamic-vad` | 🟢 Açık |
| [T-04](#t-04-tam-çoklu-dil-desteği-tr--en-mülakat-modu) | Tam Çoklu Dil Desteği (TR / EN Mülakat Modu) | Mülakat Gerçekçiliği | 🔴 P0 | Kolay | _Boş_ | `feat/t04-multilingual-tr-en` | 🟢 Açık |
| [T-05](#t-05-mülakat-öncesi-15-saniyelik-cihaz--bağlantı-testi-tech-check) | Mülakat Öncesi Cihaz & Bağlantı Testi (Tech Check) | Aday Deneyimi | 🔴 P0 | Kolay | _Boş_ | `feat/t05-pre-interview-tech-check` | 🟢 Açık |
| [T-06](#t-06-süre-bütçeli-aşama-yönetimi-time-boxed-stages) | Süre Bütçeli Aşama Yönetimi (Time-Boxed Stages) | Mülakat Gerçekçiliği | 🟠 P1 | Orta | _Boş_ | `feat/t06-time-boxed-stages` | 🟢 Açık |
| [T-07](#t-07-kullanıcı-girişi-rbac--tek-kullanımlık-aday-davet-linki) | Kullanıcı Girişi (Auth/RBAC) & Aday Davet Linki | Kurumsal Güvenlik | 🔴 P0 | Zor | _Boş_ | `feat/t07-auth-rbac-invite-links` | 🟢 Açık |
| [T-08](#t-08-gerçek-mülakat-modu-vs-pratik-modu--ik-kıyaslama-paneli) | Gerçek Mülakat Modu vs Pratik Modu & İK Paneli | Mülakat Gerçekçiliği | 🟠 P1 | Orta | _Boş_ | `feat/t08-recruiter-panel-modes` | 🟢 Açık |
| [T-09](#t-09-interaktif-sistem-tasarımı-beyaz-tahtası-whiteboard) | İnteraktif Sistem Tasarımı Beyaz Tahtası (Whiteboard) | Mülakat Gerçekçiliği | 🟠 P1 | Zor | _Boş_ | `feat/t09-system-design-whiteboard` | 🟢 Açık |
| [T-10](#t-10-şirket--pozisyon-bazlı-özel-soru-bankası--ağırlıklı-rubrikler) | Özel Soru Bankası & Ağırlıklı Rubrikler | Mülakat Gerçekçiliği | 🟡 P2 | Orta | _Boş_ | `feat/t10-custom-question-bank` | 🟢 Açık |
| [T-11](#t-11-docker--konteyner-tabanlı-güvenli-kod-sandboxı) | Docker / Konteyner Tabanlı Güvenli Kod Sandbox'ı | Kurumsal Güvenlik | 🟠 P1 | Zor | _Boş_ | `feat/t11-docker-code-sandbox` | 🟢 Açık |
| [T-12](#t-12-oturum-sesvideo-kaydı--senkron-replay-oynatıcı) | Oturum Ses/Video Kaydı & Senkron Replay | Aday Deneyimi | 🟡 P2 | Zor | _Boş_ | `feat/t12-av-recording-replay` | 🟢 Açık |
| [T-13](#t-13-kvkk--gdpr-açık-rıza-onayı--otomatik-veri-temizleme) | KVKK / GDPR Açık Rıza & Otomatik Veri Temizleme | Kurumsal Güvenlik | 🟠 P1 | Kolay | _Boş_ | `feat/t13-kvkk-gdpr-retention` | 🟢 Açık |
| [T-14](#t-14-oturum-maliyet--süre-kotaları-rate-limiting--cost-guard) | Oturum Maliyet & Süre Kotaları (Rate Limiting) | Üretim & Altyapı | 🟠 P1 | Orta | _Boş_ | `feat/t14-rate-limit-cost-guard` | 🟢 Açık |
| [T-15](#t-15-prod-docker-paketi-alembic-migration--github-actions-ci) | Prod Docker, Alembic Migration & GitHub Actions CI | Üretim & Altyapı | 🔴 P0 | Orta | _Boş_ | `feat/t15-prod-docker-ci-e2e` | 🟢 Açık |

---

## 🧩 Görev Detayları & Alt Maddeler

### T-01: Çoklu LLM Sağlayıcı Yedeği (Failover Router)
- **Branch:** `feat/t01-llm-failover` · **Öncelik:** 🔴 P0 · **Sorumlu:** _Boş_
- **Amaç:** Birincil LLM (örn. Gemini `429 Too Many Requests` veya `503`) hata verdiğinde mülakatın mock yanıtına düşmeden otomatik ikincil sağlayıcıya (`Gemini → OpenAI → Groq/Anthropic`) kesintisiz geçmesi.
- **Alt Görevler:**
  - [ ] `config.py` ve `.env.example` içine `LLM_FALLBACK_ORDER` (örn. `gemini,openai,groq`) ve opsiyonel `GROQ_API_KEY` / `LLM_COOLDOWN_SECONDS` ayarlarını ekle
  - [ ] `services/llm_router.py` (yeni servis) içinde 429/5xx cooldown takibi + streaming token failover mekanizmasını yaz
  - [ ] `agents/graph.py`, `services/evaluation_service.py` ve `services/replay_coaching_service.py` çağrılarını bu yönlendiriciye bağla
  - [ ] `/health` çıktısında aktif ve cooldown'daki LLM sağlayıcılarını raporla
  - [ ] `tests/test_llm_failover.py` birim testini ekle (429 simülasyonu → 2. sağlayıcıdan streaming doğrulaması)
- **Kaldığım yer:** _Henüz başlanmadı_

---

### T-02: Gerçek Zamanlı Deepgram WebSocket Streaming STT
- **Branch:** `feat/t02-deepgram-streaming-stt` · **Öncelik:** 🔴 P0 · **Sorumlu:** _Boş_
- **Amaç:** Tarayıcıya bağımlı Web Speech API yerine tüm tarayıcılarda (Safari/Firefox/Chrome) düşük gecikmeli, Türkçe + İngilizce teknik terimleri yüksek doğrulukla tanıyan canlı Deepgram WebSocket STT hattı kurmak.
- **Alt Görevler:**
  - [ ] `services/stt_stream_service.py` (yeni servis) içinde `wss://api.deepgram.com/v1/listen` canlı WebSocket köprüsü yaz (`interim_results=true`, `endpointing`, `smart_format=true`)
  - [ ] `routers/interview.py` WebSocket akışında istemciden gelen `audio_chunk` karelerini canlı Deepgram akışına ilet ve ara/son transkriptleri istemciye geri gönder
  - [ ] `frontend/app.js` içinde Deepgram aktifken tarayıcı Web Speech API yerine canlı sunucu ara transkriptini `#candidateInterimTranscript` alanında göster
  - [ ] Deepgram anahtarı yoksa mevcut tarayıcı STT + Whisper fallback davranışını koru
  - [ ] `tests/test_streaming_stt.py` testini ekle
- **Kaldığım yer:** _Henüz başlanmadı_

---

### T-03: Akustik Yankı Engelleme (AEC) & Dinamik VAD Kalibrasyonu
- **Branch:** `feat/t03-aec-dynamic-vad` · **Öncelik:** 🟠 P1 · **Sorumlu:** _Boş_
- **Amaç:** Kulaklık takmayan adaylarda mülakatçının kendi sesinin mikrofona dönüp yanlış söz kesme (barge-in) tetiklemesini engellemek.
- **Alt Görevler:**
  - [ ] `frontend/app.js` `getUserMedia` kısıtlarında `echoCancellation: true`, `noiseSuppression: true`, `autoGainControl: true` yapılandırmasını doğrula ve cihaz yeteneğini telemetriye yaz
  - [ ] Mülakatçı konuşurken (`state.isInterviewerSpeaking === true`) VAD eşiğini dinamik çarpanla (örn. `1.45x`) yükselt, susunca normale indir
  - [ ] İlk 2 saniyelik ortam gürültüsü ölçümüyle otomatik taban gürültü (noise floor) kalibrasyonu ekle
  - [ ] Ayarlar çekmecesine "Kulaklık Modu / Hoparlör Modu" tek tık geçişi ekle
  - [ ] `tests/test_usability_audit.py` + `node --check frontend/app.js` doğrulamasını geç
- **Kaldığım yer:** _Henüz başlanmadı_

---

### T-04: Tam Çoklu Dil Desteği (TR / EN Mülakat Modu)
- **Branch:** `feat/t04-multilingual-tr-en` · **Öncelik:** 🔴 P0 · **Sorumlu:** _Boş_
- **Amaç:** Adayın Lobide tek tıkla **Türkçe (TR)** veya **İngilizce (EN)** mülakat dili seçebilmesi; tüm prompt, TTS sesi, STT dili, Scorecard ve Koçluk çıktılarının seçilen dilde üretilmesi.
- **Alt Görevler:**
  - [ ] `agents/state.py`, `routers/interview.py` ve `services/session_manager.py` oturum oluşturma şemasına `interview_language: "tr" | "en"` alanı ekle
  - [ ] `agents/graph.py`, `services/evaluation_service.py` ve `services/replay_coaching_service.py` prompt'larını seçili dile göre dinamikleştir
  - [ ] `frontend/index.html` (Lobi) içine dil seçici (`🇹🇷 Türkçe` / `🇬🇧 English`) ekle ve `frontend/app.js` içinde Web Speech API (`tr-TR` / `en-US`) + karşılama cümlesini dile bağla
  - [ ] `tests/test_multilingual_interview.py` testini ekle
- **Kaldığım yer:** _Henüz başlanmadı_

---

### T-05: Mülakat Öncesi 15 Saniyelik Cihaz & Bağlantı Testi (Tech Check)
- **Branch:** `feat/t05-pre-interview-tech-check` · **Öncelik:** 🔴 P0 · **Sorumlu:** _Boş_
- **Amaç:** Mülakata girmeden önce adayın kamerasını, mikrofon seviyesini, hoparlör test sesini ve sunucu gecikmesini (ping) Lobide hızlıca doğrulayabilmesi.
- **Alt Görevler:**
  - [ ] `frontend/index.html` Lobisi içine açılır **"🎥 Cihaz & Ses Testi"** modalı/kartı ekle
  - [ ] `frontend/app.js` içinde canlı kamera önizleme, anlık mikrofon seviye çubuğu, Web Audio API ile 1 saniyelik hoparlör test tonu ve `/health` ping ms ölçümü ekle
  - [ ] Kamera/mikrofon cihaz seçici (`enumerateDevices`) ile birden fazla mikrofon/kamera arasında seçim imkânı sun
  - [ ] Test kapatıldığında geçici medya akışını temiz bırak (`track.stop()`) ve `tests/test_usability_audit.py` denetimini geç
- **Kaldığım yer:** _Henüz başlanmadı_

---

### T-06: Süre Bütçeli Aşama Yönetimi (Time-Boxed Stages)
- **Branch:** `feat/t06-time-boxed-stages` · **Öncelik:** 🟠 P1 · **Sorumlu:** _Boş_
- **Amaç:** Gerçek bir teknik mülakat gibi toplam süre (örn. 30 / 45 dk) ve aşama bazlı süre bütçesi tanımlamak; süre daraldığında mülakatçının doğal geçiş yapmasını sağlamak.
- **Alt Görevler:**
  - [ ] `services/adaptive_engine.py` içine aşama süre bütçeleri (`introduction: 3dk`, `experience: 8dk`, `technical: 14dk`, `behavioral: 7dk`, `candidate_questions: 3dk`, `closing: 2dk`) ve kalan süre hesaplayıcı ekle
  - [ ] `agents/graph.py` System Prompt içine kalan süre uyarısını enjekte et (örn. *"Teknik aşamada son 2 dakika; toparlayıp davranışsal soruya geç"*)
  - [ ] Lobide mülakat süresi seçici (`15 dk Hızlı`, `30 dk Standart`, `45 dk Kapsamlı`) ve Oda üst barında geri sayım / renk uyarısı göster
  - [ ] `tests/test_adaptive_difficulty.py` içine süre bütçesi testlerini ekle
- **Kaldığım yer:** _Henüz başlanmadı_

---

### T-07: Kullanıcı Girişi (Auth/RBAC) & Tek Kullanımlık Aday Davet Linki
- **Branch:** `feat/t07-auth-rbac-invite-links` · **Öncelik:** 🔴 P0 · **Sorumlu:** _Boş_
- **Amaç:** API'leri herkese açık halden çıkarıp `recruiter` (İK/Yönetici) ve `candidate` (Aday) rolleriyle korumak; İK'nın adaylara süreli davet linki üretebilmesini sağlamak.
- **Alt Görevler:**
  - [ ] `db/models.py` içine `User` (`id`, `email`, `password_hash`, `role`) ve `InterviewInvite` (`token`, `session_id`, `expires_at`, `used_at`) ORM modellerini ekle
  - [ ] `services/auth_service.py` (yeni servis) ile JWT üretimi/doğrulama ve şifre hashleme (`passlib`/`bcrypt` veya `argon2`) yaz
  - [ ] `routers/auth.py` (yeni router): `POST /api/v1/auth/register`, `POST /api/v1/auth/login`, `POST /api/v1/invites`, `GET /api/v1/invites/{token}` uç noktalarını aç
  - [ ] Mevcut admin/analitik uç noktalarına opsiyonel (`AUTH_REQUIRED=true` ile zorunlu) JWT koruması ekle (mevcut 17 testin `AUTH_REQUIRED=false` varsayılanıyla kırılmamasını koru)
  - [ ] `tests/test_auth_and_invites.py` testini ekle
- **Kaldığım yer:** _Henüz başlanmadı_

---

### T-08: Gerçek Mülakat Modu vs Pratik Modu & İK Kıyaslama Paneli
- **Branch:** `feat/t08-recruiter-panel-modes` · **Öncelik:** 🟠 P1 · **Sorumlu:** _Boş_
- **Amaç:** Pratik yapan adaylar tüm koçluk/zorluk araçlarını görürken, davet linkiyle giren adayların yalnızca temiz mülakat odasını görmesi; İK'nın ise adayları yan yana kıyaslayabilmesi.
- **Alt Görevler:**
  - [ ] `frontend/index.html` & `frontend/app.js` içinde `interviewMode: "practice" | "assessment"` desteği ekle (`assessment` modunda zorluk kilidi, telemetri, koçluk ve anlık Scorecard gizlensin)
  - [ ] `routers/interview.py` içine `GET /api/v1/interviews/compare?ids=...` çoklu aday kıyaslama endpoint'i ekle (5 boyut + JD uyum + kodlama sonucu yan yana)
  - [ ] Analitik Pano modalına **"👥 Adayları Kıyasla"** sekmesi ve CSV dışa aktarma ekle
  - [ ] `tests/test_recruiter_comparison.py` testini ekle
- **Kaldığım yer:** _Henüz başlanmadı_

---

### T-09: İnteraktif Sistem Tasarımı Beyaz Tahtası (Whiteboard)
- **Branch:** `feat/t09-system-design-whiteboard` · **Öncelik:** 🟠 P1 · **Sorumlu:** _Boş_
- **Amaç:** Senior/Staff sistem tasarımı mülakatlarında adayın bileşenler (API Gateway, Queue, Cache, DB, LB) ekleyip bağlayabilmesi ve AI mülakatçının bu mimariyi okuyarak ölçeklenme/darboğaz sorusu sorması.
- **Alt Görevler:**
  - [ ] Mülakat Odası açılır çekmecesine (`data-drawer-tab="whiteboard"`) hafif bir düğüm-bağlantı / Mermaid diyagram tahtası ekle (hazır şablonlar: Mikroservis, Event-Driven, RAG Pipeline)
  - [ ] WebSocket protokolüne `whiteboard_submission` olayı ekle (`routers/interview.py`) — diyagram JSON/Mermaid temsilini sunucuya gönder
  - [ ] `agents/graph.py` System Prompt'una gönderilen mimari diyagramı bağlam olarak ekle (SPOF, caching, backpressure sorgulaması)
  - [ ] Değerlendirme raporuna (Scorecard) mimari tasarım özeti ekle ve `tests/test_whiteboard_flow.py` yaz
- **Kaldığım yer:** _Henüz başlanmadı_

---

### T-10: Şirket / Pozisyon Bazlı Özel Soru Bankası & Ağırlıklı Rubrikler
- **Branch:** `feat/t10-custom-question-bank` · **Öncelik:** 🟡 P2 · **Sorumlu:** _Boş_
- **Amaç:** Şirketlerin kendi pozisyonlarına özel zorunlu ("must-ask") sorularını ve 5 yetkinlik boyutunun ağırlıklarını tanımlayabilmesi.
- **Alt Görevler:**
  - [ ] `db/models.py` ve `services/question_bank_service.py` (yeni servis) ile özel soru şablonu + rubrik ağırlık CRUD yapısını kur
  - [ ] `routers/interview.py` içine `GET/POST/DELETE /api/v1/interviews/question-banks` uç noktalarını ekle
  - [ ] `agents/graph.py` içinde mülakat sırasında henüz sorulmamış zorunlu soruları sırayla kapsama mantığını ekle
  - [ ] `services/evaluation_service.py` genel skor hesaplamasında özel rubrik ağırlıklarını kullan
  - [ ] `tests/test_question_bank.py` testini ekle
- **Kaldığım yer:** _Henüz başlanmadı_

---

### T-11: Docker / Konteyner Tabanlı Güvenli Kod Sandbox'ı
- **Branch:** `feat/t11-docker-code-sandbox` · **Öncelik:** 🟠 P1 · **Sorumlu:** _Boş_
- **Amaç:** Canlı kod çalıştırma motorunu yerel alt süreçten (`subprocess`) çıkarıp ağ erişimsiz, CPU/RAM limitli konteyner izolasyonuna (`--network=none --memory=128m --cpus=0.5`) taşımak.
- **Alt Görevler:**
  - [ ] `services/code_sandbox_service.py` içine `SANDBOX_RUNTIME=subprocess|docker` yapılandırması ekle
  - [ ] Docker modu için salt okunur dosya sistemi, `--network=none`, `--pids-limit=32`, `--memory=128m`, sert timeout ile çalışan izole çalıştırıcı yaz
  - [ ] Docker daemon erişilemezse geliştirme ortamında güvenli biçimde `subprocess` moduna düş (`SANDBOX_STRICT_DOCKER=true` iken reddet)
  - [ ] `tests/test_code_sandbox.py` içine konteyner komut/limit doğrulama testleri ekle
- **Kaldığım yer:** _Henüz başlanmadı_

---

### T-12: Oturum Ses/Video Kaydı & Senkron Replay Oynatıcı
- **Branch:** `feat/t12-av-recording-replay` · **Öncelik:** 🟡 P2 · **Sorumlu:** _Boş_
- **Amaç:** Adayın konuşma kayıtlarını (yerel disk veya S3/MinIO) soru zaman damgalarıyla saklayıp Session Replay Studio'da doğrudan o turun sesini dinleyebilmek.
- **Alt Görevler:**
  - [ ] `services/storage_service.py` (yeni servis) ile yerel (`./storage/recordings`) + opsiyonel S3/MinIO ses kaydı yükleme/okuma soyutlaması yaz
  - [ ] `routers/interview.py` içine tur bazlı ses kaydı yükleme (`POST /{session_id}/turns/{turn_index}/recording`) ve stream (`GET`) uç noktalarını ekle
  - [ ] `frontend/app.js` Replay modalında her tur kartına gerçek `<audio controls>` oynatıcı bağla
  - [ ] `tests/test_recording_storage.py` testini ekle
- **Kaldığım yer:** _Henüz başlanmadı_

---

### T-13: KVKK / GDPR Açık Rıza Onayı & Otomatik Veri Temizleme
- **Branch:** `feat/t13-kvkk-gdpr-retention` · **Öncelik:** 🟠 P1 · **Sorumlu:** _Boş_
- **Amaç:** Mülakat başlamadan önce adayın açık rıza onayını kayıt altına almak ve kişisel verilerin (CV, transkript, kayıtlar) tek tıkla silinebilmesini / süre sonunda temizlenmesini sağlamak.
- **Alt Görevler:**
  - [ ] Lobide (`frontend/index.html`) zorunlu aydınlatma metni + açık rıza onay kutusu ekle, onay zaman damgasını oturum profiline kaydet
  - [ ] `routers/interview.py` içine `DELETE /api/v1/interviews/{session_id}` (CV chunk'ları, turlar, rapor ve kayıtların tamamını silen "Unutulma Hakkı" endpoint'i) ekle
  - [ ] `services/retention_service.py` ile `DATA_RETENTION_DAYS` süresini aşan eski oturumları temizleyen bakım fonksiyonu ekle
  - [ ] `tests/test_privacy_and_deletion.py` testini ekle
- **Kaldığım yer:** _Henüz başlanmadı_

---

### T-14: Oturum Maliyet & Süre Kotaları (Rate Limiting & Cost Guard)
- **Branch:** `feat/t14-rate-limit-cost-guard` · **Öncelik:** 🟠 P1 · **Sorumlu:** _Boş_
- **Amaç:** Hem kötüye kullanımı (DDoS) hem de sürpriz LLM / ElevenLabs / LiveAvatar faturalarını önlemek için oturum ve IP bazlı limitler koymak.
- **Alt Görevler:**
  - [ ] `config.py` içine `MAX_SESSION_DURATION_MINUTES`, `MAX_TURNS_PER_SESSION`, `MAX_TTS_CHARS_PER_SESSION`, `MAX_LIVEAVATAR_MINUTES_PER_SESSION` limitlerini ekle
  - [ ] `services/quota_service.py` (yeni servis) ile oturum bazlı kullanım takibi ve limit aşımında zarif kapanış/uyarı mekanizması kur
  - [ ] REST API uç noktalarına IP bazlı rate-limit middleware'i ekle
  - [ ] Analitik Pano'da oturum başına tahmini maliyet/kullanım (TTS karakteri, LiveAvatar süresi, tur sayısı) özetini göster
  - [ ] `tests/test_quota_and_rate_limit.py` testini ekle
- **Kaldığım yer:** _Henüz başlanmadı_

---

### T-15: Prod Docker Paketi, Alembic Migration & GitHub Actions CI
- **Branch:** `feat/t15-prod-docker-ci-e2e` · **Öncelik:** 🔴 P0 · **Sorumlu:** _Boş_
- **Amaç:** Projenin tek komutla canlıya alınabilmesi ve GitHub'a atılan her PR'ın otomatik testlerden geçmesi.
- **Alt Görevler:**
  - [ ] Çok aşamalı `Dockerfile` (Python 3.10+ slim + non-root kullanıcı) ve prod `docker-compose.prod.yml` (App + PostgreSQL/pgvector + Nginx/HTTPS) oluştur
  - [ ] Veritabanı şema değişiklikleri için `alembic` kurulumunu ve ilk migration dosyasını ekle
  - [ ] `.github/workflows/ci.yml` oluştur: her Push ve PR'da `node --check frontend/app.js` + `tests/test_*.py` (17+ test) otomatik koşsun
  - [ ] Opsiyonel Playwright tarayıcı E2E duman testi (`Lobi → Oda → Çekmece → Rapor`) ekle
- **Kaldığım yer:** _Henüz başlanmadı_

---

## 💡 Paralel Çalışma İpucu (Çakışma Önleme)
Aynı anda birden fazla arkadaş çalışırken **merge conflict** yaşamamak için:
- Yeni backend mantığını her zaman `services/<ozellik>_service.py` altında yeni bir dosya olarak açın; `routers/interview.py` içine sadece kısa endpoint bağlaması ekleyin.
- Frontend'de büyük bir bileşen (örn. Whiteboard veya Tech Check) ekliyorsanız mümkünse `frontend/<ozellik>.js` modülü olarak ayırıp `index.html`'de yükleyin.
- PR açmadan önce kendi branch'inizde `git pull --rebase origin main` çalıştırıp tüm testlerin geçtiğini doğrulayın.
