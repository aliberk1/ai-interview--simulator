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

### Sunucuyu Çalıştırma
```bash
uvicorn main:app --host 127.0.0.1 --port 8000 --reload
```
- Uygulama: `http://127.0.0.1:8000`
- API Dokümantasyonu (Swagger): `http://127.0.0.1:8000/docs`
- Sistem Sağlığı: `http://127.0.0.1:8000/health`

---

## 2. Görev Seçme ve Branch Akışı

1. **[TASKS.md](./TASKS.md)** dosyasındaki tablodan durumu `🟢 Açık` olan bir görev seç (ör. `T-04`).
2. `main` dalını her zaman güncelleyip yeni branch aç:
   ```bash
   git checkout main
   git pull origin main
   git checkout -b feat/t04-multilingual-tr-en
   ```
3. **Görev Sahiplenme:** `TASKS.md` tablosunda kendi adını (`@kullanici_adin`) yazıp durumu `🟡 Devam Ediyor` olarak güncelle ve pushla (veya GitHub'da bu görev için bir Issue açıp kendini **Assignee** ata). Böylece iki kişi aynı özelliğe girmez.
4. **Branch İsimlendirme Standardı:**
   - Yeni özellik: `feat/tXX-kisa-aciklama` (örn. `feat/t01-llm-failover`)
   - Hata düzeltme: `fix/kisa-aciklama` (örn. `fix/vad-threshold-reset`)
   - Dokümantasyon / test: `docs/...` veya `test/...`
5. **Doğrudan `main` dalına push atma!** Tüm değişiklikler kendi branch'inden **Pull Request (PR)** ile `main`'e gelsin.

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

Tüm 17+ testi tek seferde çalıştırmak için (Windows PowerShell):
```powershell
Get-ChildItem tests\test_*.py | ForEach-Object { python $_.FullName; if ($LASTEXITCODE -ne 0) { throw "FAILED: $($_.Name)" } }
```

*(Not: `.env` dosyasını veya gerçek API anahtarlarını **asla** commitleme!)*
