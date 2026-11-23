# 🤝 Katkı, Branch ve Takım Çalışma Rehberi (`CONTRIBUTING.md`)

Bu projeye katkıda bulunacağın için teşekkürler! Ekip içinde çakışmadan, hızlı ve düzenli ilerleyebilmek için aşağıdaki çalışma akışını takip edelim.

---

## 1. Hızlı Kurulum

```bash
# 1) Repoyu klonla
git clone https://github.com/aliberk1/ai-interview--simulator.git
cd ai-interview--simulator

# 2) PostgreSQL + pgvector veritabanını ayağa kaldır
docker compose up -d

# 3) Python sanal ortamını kur
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\activate
# macOS / Linux:
# source .venv/bin/activate

pip install -r requirements.txt

# 4) Ortam değişkenlerini oluştur
cp .env.example .env
# .env içine kendi test API anahtarlarını ekleyebilir veya mock/local modda geliştirebilirsin
```

Geliştirme ve test araçları ile yerel CSS derlemesi için:

```bash
pip install -r requirements-dev.txt
npm ci
npm run build:css
```

`frontend/styles.css` derleme çıktısı repoda tutulur; Tailwind sınıfları değiştiğinde yeniden derleyip çıktıyı da commit edin.

### Sunucuyu Çalıştırma
```bash
uvicorn main:app --host 127.0.0.1 --port 8000 --reload
```
- Uygulama: `http://127.0.0.1:8000`
- API Dokümantasyonu (Swagger): `http://127.0.0.1:8000/docs`
- Sistem Sağlığı: `http://127.0.0.1:8000/health`

---

## 2. Görev Seçme, Otomatik Kilit (`/claim`) ve Branch Akışı

> **🔒 Tek Kişi Kuralı (Otomatik GitHub Botu):** Aynı anda **2 kişinin aynı Issue üzerinde çalışması** GitHub Actions (`issue-lock.yml` & `pr-issue-guard.yml`) ile otomatik olarak engellenir!

1. GitHub **Issues** sekmesinden `ready-to-claim` etiketli (açık) bir görev seç (veya [TASKS.md](./TASKS.md) tablosuna bak).
2. **Görevi Kilitle:** Seçtiğin Issue'nun altına yorum olarak **`/claim`** (veya `/al`) yaz!
   - Bot seni otomatik olarak **Assignee** atar, etiketi `ready-to-claim` → `in-progress` yapar ve görevi senin adına kilitler.
   - Başka biri bu Issue'ya `/claim` yazarsa veya sağ panelden kendini 2. kişi olarak eklerse bot otomatik olarak engeller.
   - Başka biri senin kilitlediğin Issue için PR açarsa **PR Görev Çakışma Koruması** otomatik başarısız (`❌`) olur.
   - Görevi bırakıp başka birine devretmek istersen Issue altına **`/unclaim`** yazman yeterli.
3. `main` dalını her zaman güncelleyip yeni branch aç:
   ```bash
   git checkout main
   git pull origin main
   git checkout -b feat/t04-multilingual-tr-en
   ```
4. **Branch İsimlendirme Standardı:**
   - Yeni özellik: `feat/tXX-kisa-aciklama` (örn. `feat/t01-llm-failover`)
   - Sistemsel / mimari görev: `refactor/sXX-...` veya `arch/sXX-...`
   - Hata düzeltme: `fix/kisa-aciklama` (örn. `fix/vad-threshold-reset`)
   - Dokümantasyon / test: `docs/...` veya `test/...`
5. **Doğrudan `main` dalına push atma!** Tüm değişiklikler kendi branch'inden **Pull Request (PR)** ile `main`'e gelsin. PR açıklamasına `Closes #<issue_no>` ekle.

---

## 3. Commit Mesajı Standardı (Conventional Commits)

```text
feat(t04): add TR/EN language selector and dynamic interview prompts
fix(liveavatar): handle sandbox timeout cleanly
test(t01): add 429 LLM failover unit tests
docs(tasks): mark T-04 as in-progress
```

---

## 4. Kaldığın Yeri İşaretleme (Handoff Kuralı)

Bir görevi tek oturuşta bitiremediysen veya başka bir arkadaşın devralmasını istiyorsan:
- `TASKS.md` içinde bitirdiğin alt maddeleri `- [x]` olarak işaretle.
- Görevin altındaki **`Kaldığım yer:`** satırına kısa ve net bir not bırak:
  > `Kaldığım yer: Backend endpoint ve testler bitti; sadece frontend/index.html Lobi dil seçici UI'ı kaldı.`
- Başka birinin devralabilmesi için durumu `⏸️ Beklemede` yap ve branch'ini pushla.

---

## 5. PR Açmadan Önce Zorunlu Kontroller

Aşağıdaki komutların tamamı hatasız geçmelidir:

```bash
# 1) Frontend JS sözdizimi kontrolü
node --check frontend/app.js

# 2) Usability & 0 Yetim DOM ID denetimi
python tests/test_usability_audit.py

# 3) Kendi eklediğin veya ilgili servisin testi
python tests/test_liveavatar_integration.py
```

Tüm testleri tek komutla ve harici API çağrısı olmadan çalıştırmak için:
```bash
pytest -q
ruff check .
npm run build:css
```

Değiştirdiğiniz Python dosyalarını `ruff format <dosya.py>` ile biçimlendirin. Eski dosyaların tümü henüz Ruff biçiminde olmadığı için repo genelinde `ruff format --check .` zorunlu kontrol değildir.

*(Not: `.env` dosyasını veya gerçek API anahtarlarını **asla** commitleme!)*
