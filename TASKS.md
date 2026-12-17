# 📋 Takım Görev Panosu & Otomatik Claim Sırası (`TASKS.md`)

> Canlı görüşme geliştirmeleri için [sıralı görev takibini](LIVE_INTERVIEW.md) ve [ajan çalışma düzenini](AGENTS.md) kullanın.

Bu pano, projeyi **gerçek bir şirketin yarın kullanabileceği kurumsal AI mülakat ürününe (B2B SaaS)** dönüştürmek için planlanan **33 görevi** (`P-01`–`P-12` Kullanıcı/Şirket Ürün Hattı, `T-01`–`T-15` Mülakat Çekirdeği, `S-01`–`S-06` Sistemsel Mimari) ve **otomatik önkoşul (`Depends-on`) kilitleme sırasını** içerir.

> **Önceki Tamamlanan Aşamalar (Aşama 0–14):** [ROADMAP.md](./ROADMAP.md) · **Kurulum & PR Kuralları:** [CONTRIBUTING.md](./CONTRIBUTING.md) · **Canlı GitHub Issues:** https://github.com/aliberk1/ai-interview--simulator/issues

---

## 🔒 Otomatik Kilit & Önkoşul Kuralları (GitHub Actions)

Bu repoda iki otomatik bot aktiftir (`.github/workflows/issue-lock.yml` ve `pr-issue-guard.yml`):
1. **Tek Kişi Kilidi (`/claim` & `/unclaim`):** Açık (`ready-to-claim`) bir Issue altına **`/claim`** yazan kişi otomatik olarak **tek Assignee** olur (`in-progress`). İkinci bir kişi `/claim` yazarsa veya sağ panelden elle eklenirse bot otomatik geri alır. Bırakmak için **`/unclaim`** yazılır.
2. **Önkoşul Kilidi (`blocked` / `Depends-on: #...`):** Önkoşul Issue'su kapanmamış görevler **`blocked`** etiketlidir — `/claim`, elle atama ve PR otomatik engellenir.
3. **Otomatik Kilit Açma:** Bir önkoşul Issue kapatıldığı (`closed`) saniye bot bağlı tüm görevleri tarar, tüm önkoşulları tamamlananları otomatik olarak **`blocked` → `ready-to-claim`** açar ve yorumla bildirir!

---

## 🗺️ Kullanıcı & Şirket Odaklı Ana Akış (Claim Zinciri)

```mermaid
flowchart LR
    T07["#7 T-07: Auth, RBAC & Davet\n(HEMEN AÇIK)"] --> P01["#23 P-01: Şirket Workspace\n& Ekip & Şifre Sıfırlama"]
    T07 --> T08["#8 T-08: İK Paneli & Modlar"]
    T07 --> T10["#10 T-10: Soru Bankası"]
    T05["#5 T-05: Cihaz Testi\n(HEMEN AÇIK)"] --> P10["#32 P-10: Isınma & CSAT"]
    T07 --> P10

    P01 --> P02["#24 P-02: Google & MS SSO"]
    P01 --> P03["#25 P-03: Şirket Markalaması\n& Kariyer Linki"]
    P01 --> P04["#26 P-04: İlanlar & Toplu\nCSV/CV Aday Ekleme"]
    P01 --> P09["#31 P-09: Ekip Notları &\nPaylaşılabilir Rapor"]
    T08 --> P09

    P04 --> P05["#27 P-05: E-posta Motoru\nDavet/Hatırlatma/Şablon"]
    P05 --> P06["#28 P-06: Planlama & .ics\nTakvim / Toplantı Maili"]
    P05 --> P07["#29 P-07: İK Skor Bildirimi\n& Slack/Teams"]
    P05 --> P08["#30 P-08: Mini-ATS Kanban\n& Sonuç Maili"]
    T08 --> P08

    T08 --> P11["#33 P-11: Dürüstlük Sinyali\n& Audit Log"]
    T13["#13 T-13: KVKK & Silme\n(HEMEN AÇIK)"] --> P11
    T13 --> T12["#12 T-12: Ses/Video Replay"]
    P01 --> P12["#34 P-12: Abonelik/Kredi\n& ATS Webhook"]
```

---

## 🟢 DALGA 0 — ŞU AN HEMEN ALINABİLİR (`ready-to-claim` · 9 Görev)

Bu 9 görevin **hiçbir önkoşulu yoktur** — ekip arkadaşları bugün doğrudan `/claim` yazarak paralel başlayabilir:

| Issue | ID | Görev | Hat | Öncelik | Önerilen Branch | Durum |
| :---: | :---: | :--- | :--- | :---: | :--- | :--- |
| #7 | **T-07** | Kullanıcı Girişi (Auth/RBAC) & Tek Kullanımlık Aday Davet Linki | 🏢 Şirket / Ürün | 🔴 P0 | `feat/t07-auth-rbac-invite-links` | 🟣 `pr-in-review` |
| #5 | **T-05** | Mülakat Öncesi 15 Sn Cihaz & Bağlantı Testi (Tech Check) | 🏢 Aday Deneyimi | 🔴 P0 | `feat/t05-pre-interview-tech-check` | 🟢 `ready-to-claim` |
| #13 | **T-13** | KVKK / GDPR Açık Rıza Onayı & Otomatik Veri Temizleme | 🏢 Uyumluluk | 🟠 P1 | `feat/t13-kvkk-gdpr-retention` | 🟢 `ready-to-claim` |
| #1 | **T-01** | Çoklu LLM Sağlayıcı Yedeği (Failover Router) | 🧠 AI & Ses | 🔴 P0 | `feat/t01-llm-failover` | 🟢 `ready-to-claim` |
| #6 | **T-06** | Süre Bütçeli Aşama Yönetimi (Time-Boxed Stages) | 🧠 Mülakat Akışı | 🟠 P1 | `feat/t06-time-boxed-stages` | 🟢 `ready-to-claim` |
| #11 | **T-11** | Docker / Konteyner Tabanlı Güvenli Kod Sandbox'ı | 🛡️ Güvenlik | 🟠 P1 | `feat/t11-docker-code-sandbox` | 🟢 `ready-to-claim` |
| #17 | **S-01** | Monolitik Dosyaların Modülerleştirilmesi (`app.js` & `interview.py`) | 🏗️ Mimari | 🔴 P0 | `refactor/s01-modularize-core` | 🟢 `ready-to-claim` |
| #21 | **S-05** | `pytest` İzole Fixture'lar, `ruff` Linter & Derlenmiş CSS Build | 🏗️ Kalite & DX | 🔴 P0 | `chore/s05-pytest-ruff-css-build` | 🟣 `pr-in-review` |
| #20 | **S-04** | pgvector HNSW İndeksi & Hybrid RAG (Vektör + Full-Text / RRF) | 🏗️ Veritabanı | 🟠 P1 | `arch/s04-hybrid-rag-hnsw` | 🟣 `pr-in-review` |

---

## 🔒 DALGA 1 — KULLANICI & ŞİRKET ÜRÜN HATTI (`P-01`–`P-12` + İK Görevleri · `blocked`)

Önkoşulları kapatıldığı saniye bot bu görevleri otomatik olarak `ready-to-claim` açar:

| Issue | ID | Görev | Önkoşul (`Depends-on`) | Öncelik | Önerilen Branch | Durum |
| :---: | :---: | :--- | :---: | :---: | :--- | :--- |
| #23 | **P-01** | Şirket Çalışma Alanı (Multi-Tenant Workspace), Ekip Daveti & Şifre Sıfırlama | `#7` | 🔴 P0 | `feat/p01-company-workspace-team` | 🔴 `blocked` |
| #8 | **T-08** | Gerçek Mülakat Modu vs Pratik Modu & İK Kıyaslama Paneli | `#7` | 🟠 P1 | `feat/t08-recruiter-panel-modes` | 🔴 `blocked` |
| #10 | **T-10** | Şirket / Pozisyon Bazlı Özel Soru Bankası & Ağırlıklı Rubrikler | `#7` | 🟡 P2 | `feat/t10-custom-question-bank` | 🔴 `blocked` |
| #32 | **P-10** | Aday Isınma Sorusu (Warm-Up), Teknik Sorun Bildirimi & CSAT Anketi | `#5, #7` | 🟠 P1 | `feat/p10-candidate-warmup-csat` | 🔴 `blocked` |
| #24 | **P-02** | Kurumsal Tek Oturum (Google & Microsoft 365 SSO Girişi) | `#23` | 🟠 P1 | `feat/p02-google-microsoft-sso` | 🔴 `blocked` |
| #25 | **P-03** | Şirket Markalaması (White-Label Logo/Renk) & Herkese Açık Başvuru Linki | `#23` | 🟠 P1 | `feat/p03-white-label-public-apply` | 🔴 `blocked` |
| #26 | **P-04** | İş İlanı / Pozisyon Yönetimi & Toplu Aday Ekleme (CSV/Excel + Çoklu CV) | `#23` | 🔴 P0 | `feat/p04-job-postings-bulk-candidates` | 🔴 `blocked` |
| #27 | **P-05** | E-posta Motoru (SMTP/Resend), Markalı Davet / Hatırlatma / Teşekkür Mailleri & Şablon Editörü | `#26` | 🔴 P0 | `feat/p05-email-automation-templates` | 🔴 `blocked` |
| #28 | **P-06** | Mülakat Planlama & Otomatik Takvim Daveti (`.ics` / Google Calendar & Outlook) | `#27` | 🔴 P0 | `feat/p06-scheduling-ics-calendar` | 🔴 `blocked` |
| #29 | **P-07** | İK & Yönetici Anlık Bildirimleri (E-posta Skor Özeti + Slack / MS Teams) | `#27` | 🟠 P1 | `feat/p07-recruiter-slack-teams-alerts` | 🔴 `blocked` |
| #30 | **P-08** | Aday Süreç Panosu (Mini-ATS Pipeline Kanban) & Tek Tıkla Sonuç / 2. Tur Maili | `#8, #27` | 🟠 P1 | `feat/p08-ats-pipeline-decision-emails` | 🔴 `blocked` |
| #31 | **P-09** | Ekip İçi Değerlendirme Notları, İnsan Puanı (Human-in-the-Loop) & Paylaşılabilir Rapor Linki | `#8, #23` | 🟠 P1 | `feat/p09-team-reviews-shareable-report` | 🔴 `blocked` |
| #33 | **P-11** | Şeffaf Dürüstlük Sinyalleri (Yumuşak Proctoring) & Kurumsal Denetim İzi (Audit Log) | `#8, #13` | 🟡 P2 | `feat/p11-proctoring-signals-audit-log` | 🔴 `blocked` |
| #34 | **P-12** | Şirket Paket / Kullanım & Kredi Paneli + Dış ATS Webhook Entegrasyonu | `#23, #14` | 🟡 P2 | `feat/p12-billing-usage-ats-webhooks` | 🔴 `blocked` |

---

## 🔒 DALGA 2 — SES, MÜLAKAT & SİSTEMSEL ÖLÇEKLENME HATTI (`blocked`)

| Issue | ID | Görev | Önkoşul (`Depends-on`) | Öncelik | Önerilen Branch | Durum |
| :---: | :---: | :--- | :---: | :---: | :--- | :--- |
| #2 | **T-02** | Gerçek Zamanlı Deepgram WebSocket Streaming STT | `#17` | 🔴 P0 | `feat/t02-deepgram-streaming-stt` | 🔴 `blocked` |
| #3 | **T-03** | Akustik Yankı Engelleme (AEC) & Dinamik VAD Kalibrasyonu | `#17` | 🟠 P1 | `feat/t03-aec-dynamic-vad` | 🔴 `blocked` |
| #4 | **T-04** | Tam Çoklu Dil Desteği (TR / EN Mülakat Modu) | `#17` | 🔴 P0 | `feat/t04-multilingual-tr-en` | 🔴 `blocked` |
| #9 | **T-09** | İnteraktif Sistem Tasarımı Beyaz Tahtası (Whiteboard) | `#17` | 🟠 P1 | `feat/t09-system-design-whiteboard` | 🔴 `blocked` |
| #19 | **S-03** | WebSocket Otomatik Yeniden Bağlanma (Auto-Reconnect & State Resume) | `#17` | 🔴 P0 | `arch/s03-ws-auto-reconnect` | 🔴 `blocked` |
| #12 | **T-12** | Oturum Ses/Video Kaydı & Senkron Replay Oynatıcı | `#13, #17` | 🟡 P2 | `feat/t12-av-recording-replay` | 🔴 `blocked` |
| #15 | **T-15** | Prod Docker Paketi, Alembic Migration & GitHub Actions CI | `#21` | 🔴 P0 | `feat/t15-prod-docker-ci-e2e` | 🔴 `blocked` |
| #18 | **S-02** | Redis Tabanlı Çoklu Worker Oturum Yönetimi & Bellek Temizleyici (GC) | `#15, #19` | 🟠 P1 | `arch/s02-redis-sessions-gc` | 🔴 `blocked` |
| #14 | **T-14** | Oturum Maliyet & Süre Kotaları (Rate Limiting & Cost Guard) | `#7, #18` | 🟠 P1 | `feat/t14-rate-limit-cost-guard` | 🔴 `blocked` |
| #22 | **S-06** | Yapısal JSON Loglama, Prometheus `/metrics` & Prod Güvenlik Sertleştirme | `#15` | 🟠 P1 | `arch/s06-observability-hardening` | 🔴 `blocked` |

---

## 💡 Kullanıcı Odaklı Hızlı Başlangıç Önerisi
Eğer ekibin önceliği **bir şirketin kullanabileceği giriş + mail + toplantı/takvim + İK paneli** ise, hemen bugün şu sırayla ilerleyebilirsiniz:
1. **1. Kişi → `#7 [T-07]`** *(Giriş/Auth + Aday Davet Linki)* — Biter bitmez **`#23 [P-01]`**, **`#8 [T-08]`**, **`#10 [T-10]`** kilidi açılır!
2. **2. Kişi → `#5 [T-05]`** *(Cihaz & Ses Testi)* — `#7` ile birlikte **`#32 [P-10]`** (Isınma & CSAT) kilidini açar.
3. **3. Kişi → `#13 [T-13]`** *(KVKK/GDPR Rıza & Silme)* — Kayıt ve proctoring görevlerinin önünü açar.
4. **`#23 [P-01]` → `#26 [P-04]` → `#27 [P-05]` (Mail Motoru) → `#28 [P-06]` (`.ics` Toplantı & Takvim Daveti) + `#29 [P-07]` (Slack/Teams) + `#30 [P-08]` (ATS Kanban)** zinciri otomatik olarak birbiri ardına açılır!

> Her görevin detaylı alt maddeleri (`- [ ]`) ve kabul kriterleri doğrudan ilgili GitHub Issue sayfasındadır: https://github.com/aliberk1/ai-interview--simulator/issues
