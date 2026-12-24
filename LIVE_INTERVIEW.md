# Canlı mülakat geliştirme ve doğrulama planı

Hedef, adayın verdiği yanıtın sonraki soruyu ve senaryoyu gerçekten değiştirdiği bir canlı görüşme. Kaynak tasarım [Canlı Mülakat Simülatörü](Canli-Mulakat-Simulatoru.pdf). PDF olmadan da aşağıdaki sıra uygulanabilir.

## İlerleme

İşaretli kutu yalnızca TAMAM anlamına gelir. BEKLİYOR mevcut kodun henüz bu ölçütlere göre doğrulanmadığını gösterir. DEVAM ve ENGEL durumları için son günlük kaydına bak. Başlangıç noktası ilk açık kutudur. Aksi belirtilmedikçe önceki adım önkoşuldur.

- [x] CM-01 | TAMAM | Oturum hafızası
- [x] CM-02 | TAMAM | İddialar ve çelişkiler
- [x] CM-03 | TAMAM | Direktör ve yetkinlik takibi
- [x] CM-04 | TAMAM | Şirket ve mülakatçı kişilikleri
- [x] CM-05 | TAMAM | Dallanan iş senaryoları
- [x] CM-06 | TAMAM | İş koşulları ve pazarlık
- [x] CM-07 | TAMAM | Kullanıcı kontrollü baskı
- [x] CM-08 | TAMAM | Canlı ses ve konuşma sırası
- [x] CM-09 | TAMAM | Kanıta dayalı rapor
- [x] CM-10 | TAMAM | Tekrar ve koçluk
- [x] CM-11 | TAMAM | Uçtan uca kabul (Chrome ses motoru ve gerçek mikrofon)

### Bağımsız kullanıcı isteği

- [x] CM-08 | TAMAM | LiveAvatar varsayılan karakteri sunucu ayarıyla eşleşiyor. Otomatik ve elle seçim doğrulandı.

- [x] CM-08 | TAMAM | Doğal mülakatta aday kamerası varsayılan olarak açılır. Yerel önizleme, açma ve kapatma, izin reddi ve kapanış yapay kamerayla doğrulandı.

- [x] CM-08 | TAMAM | 15 dakikalık sunum seçimi, LiveAvatar kredi ve görüntü süresi takibi, 10 saniyelik uyarı ve GPT-Live sesini koruyan geçiş yerelde doğrulandı.

- [x] CM-08 | TAMAM | LiveAvatar LITE için sekiz anahtar alanı, HTTP 401 durumunda yedek anahtar ve kredi hatasında Sandbox dönüşü yerelde doğrulandı.
- [x] CM-08 | TAMAM | Görüntü kapanınca GPT-Live sesini koruyarak yeni bir LITE bağlantısı deneme ve hata durumunda yerel avatarla devam etme yerelde doğrulandı.

- [x] CM-08 | TAMAM | Doğal mülakata Simli görüntüsü eklendi. GPT-Live sesi, yerel avatar ve LiveAvatar LITE seçenekleri korundu. Yerel kabul ve gerçek Simli belirteci doğrulandı.

- [x] CM-08 | TAMAM | Doğal görüşmede tek ses GPT-Live. ElevenLabs ile önceden görsel hazırlama, yerel ağız hareketi ve isteğe bağlı sessiz HD görüntü yerelde doğrulandı.

- [ ] CM-11 | ENGEL | ElevenLabs görsel API sorgusu 401 missing_permissions döndü. Image & Video veya Flows izni ve uygun planla görsel üretimini, kare hizasını ve gerçek sesle hareketi doğrula.

- [x] CM-08 | TAMAM | Önceki ElevenLabs ses denemesi sonlandırıldı. Kullanıcı tercihiyle doğal mod GPT-Live sesine döndü.

- [x] CM-03 / CM-08 / CM-09 | TAMAM | İK üslubu, yanıtı izleyen sorular, doğal görüşmede tam konuşma turları ve tutarlı kanıt raporu. Yerel kabul.

- [x] CM-08 | TAMAM | Standart akışın yanında doğal mülakat entegrasyonu ve yerel WebRTC denemesi.
- [ ] CM-11 | ENGEL | GPT-Live 1.2 ve GPT-6.3 Astra ile canlı sağlayıcı doğrulaması.

- [x] CM-08 | TAMAM | Normal sesli görüşmede aday konuşurken yanıt hazırlığı ve hızlı söz devri.

- [x] CM-11 | TAMAM | Mülakatın seyrini izleme ve ElevenLabs ile uzun görüşme denemesi.
- [x] CM-11 | TAMAM | Yeni LiveAvatar anahtarlarının bakiye doğrulaması ve ücretsiz Sandbox bağlantısı geçti.
- [ ] CM-11 | BEKLİYOR | Gerçek GPT-Live sesinin LiveAvatar görüntüsüyle uyumunu ve 15 dakikalık sunumu ölç.

- [x] CM-11 | TAMAM | ElevenLabs ile Türkçe seslendirme ve söz devri.

- [x] CM-08 | TAMAM | El kaldırarak söz alma, konuşma sonu algılama ve İK paneline rapor.

- [x] İlan provası | TAMAM | Yazılım ilanlarını getir, seçilen rol ve gereksinimlerle mülakat başlat.
- [x] LinkedIn ve Kariyer.net canlı arama doğrulaması | TAMAM | İki kaynağın sonuçları ve seçilen ilanların mülakat formuna aktarımı doğrulandı.

## Uygulama ve kabul ölçütleri

### CM-01 — Oturum hafızası
agents/state.py, agents/graph.py ve services/session_manager.py üzerinden son konuşma penceresinden bağımsız, oturuma özel notlar tut. Kaynak tur kimliği, aday ifadesi, açık soru ve doğrulama durumunu sakla. İlk turdaki katkı iddiası 12 tur sonra ve yeniden bağlantıda bulunmalı. Tekrarlanan olay çift kayıt yaratmamalı. İkinci oturum ilkine erişememeli. Silme işleminde notlar da temizlenmeli. İlk test dosyası tests/test_session_persistence.py.

### CM-02 — İddialar ve çelişkiler
“Performansı yüzde 40 artırdık” ifadesinde ölçüm ve bireysel katkı ayrı ayrı açık kalsın. “Baskıyı seviyorum” ile “sürekli teslim baskısı yüzünden ayrıldım” ifadelerine kaynak göstererek tarafsız açıklama iste. Açıklanan farkı kapat, tekrar sorgulama. Yanlış anlaşılmayı yalan olarak etiketleme. Açık, açıklanmış ve çelişkisiz üç örneği test et.

### CM-03 — Direktör ve yetkinlik takibi
services/interview_director.py ve agents/graph.py içinde hedef, kaynak tur, seçilen hamle, takip derinliği, eksik yetkinlik ve kalan süreyi birlikte değerlendir. Teknik bilgi, geçmiş, motivasyon, öz farkındalık, ekip ilişkileri, etik, analitik düşünme ve çalışma koşullarını role göre ağırlıklandır. Muğlak cevabı derinleştir, yeterli kanıtta ilerle, süre azalınca aday sorularına ve kapanışa yer ayır. Model hatasında yedek akış da bu kurallara uysun. Hem normal hem canlı akışı test et. İlgili ekip işleri T-06 ve T-10.

### CM-04 — Şirket ve kişilik
İlan bilgilerini kurgusal varsayımlardan ayır. Şirket, rol, ekip, bütçe, iş modeli ve işe başlama beklentisi oturumda sabit kalsın. Samimi, şüpheci, mesafeli, baskıcı, teknik lider, kurucu, kurumsal yönetici, detaycı ve pazarlıkçı profillerini destekle. Aynı cevaba iki profilde farklı takip stratejisi uygulanırken şirket bilgileri değişmemeli. Aday da soru sorabilmeli.

### CM-05 — Dallanan senaryolar
Olay, karar, kısıt ve sonucu turlar arasında taşı. Çift tahsilat vakasında log inceleme, yeniden deneme ve müşteriye açıklama yollarını dene. Teslime iki gün kalan projede fazla mesai ile kapsam azaltma farklı sonuç vermeli. İyi çözüm olayı kapatabilmeli. Teknik olmayan bir pozisyonda ekip çatışması örneğini de doğrula. Tanım sorusuna veya sonsuz itiraz döngüsüne düşme.

### CM-06 — İş koşulları ve pazarlık
Ofis, uzaktan çalışma, taşınma, mesai, rol sınırları, başlangıç tarihi ve yan hakları bağlama göre konuş. Örnek bütçe 45–55 bin TL iken 60 bin talebine bütçe içinde karşı teklif ver. Ret, düşünme süresi ve karşı teklif yollarını test et. Profesyonel sınır koymayı puan kaybına dönüştürme.

### CM-07 — Kontrollü baskı
Arayüz ve sunucuda rahat, normal, zorlayıcı, yüksek baskı ve stres düzeylerini bağla. Stres yalnızca açık seçimle başlasın. Azaltma ve durdurma canlı görüşmede çalışsın. İtirazı cevaba yönelt. Hakaret, küçük düşürme ve yüz ifadesinden kişilik, dürüstlük veya işe uygunluk çıkarımını engelle. Aynı yanıtı düşük ve yüksek düzeyde, ardından seviye düşürerek doğrula.

### CM-08 — Canlı konuşma
routers/ws_interview.py ve istemcide düşünme duraklaması, söz kesme, yeniden ifade, uzun cevabı toparlama ve aday sorularını doğrula. Aday araya girdiğinde eski turun sesi, altyazısı ve avatarı devam etmemeli. İlk ses gecikmesini değişiklik öncesi ve sonrası aynı koşullarda kaydet. T-02, T-03 ile örtüşmeyi kontrol et.

### CM-09 — Rapor
services/evaluation_service.py içinde her yetkinliği kaynak tur ve somut örnekle destekle. Kanıtsız alanı ölçülmedi göster. Örnek raporda bireysel katkı, itirazı karşılama ve pazarlık için zaman damgası ve uygulanabilir öneri doğrula. Simülasyon yorumunu gerçek işe alma kararı gibi sunma.

### CM-10 — Tekrar ve koçluk
services/replay_coaching_service.py ve arayüzde kritik ana gitme, örnek cevap, yeniden deneme ve farklı profille tekrar akışını bağla. Yeni deneme eski raporu değiştirmemeli. Kayıt yoksa metin üzerinden çalışmalı. Kayıt izni ve silme davranışını kontrol et. İlgili işler T-12 ve T-13.

### CM-11 — Uçtan uca kabul
Aynı sentetik CV ile kariyer, teknik katkı, kriz, baskı ve pazarlık odaklı beş görüşme yürüt. Her biri için beklenen ayrımı, gerçekleşen takip sorusunu, kaynak turu ve rapor kanıtını günlüğe ekle. En az bir canlı sesli oturumda kesinti, yeniden bağlantı ve kapanışı doğrula. Sahte servisle yapılan testleri gerçek cihaz denemesinden ayrı bildir. Tam test sonuçlarını ve açık riskleri kaydet.

## Doğrulama komutları

Proje kökünde uygun Python ortamıyla ilgili grubu ve eklenen testleri çalıştır.

- CM-01–03 için python -m pytest -q tests/test_session_persistence.py tests/test_dynamic_director_and_affect.py
- CM-04–07 için python -m pytest -q tests/test_dynamic_director_and_affect.py tests/test_adaptive_difficulty.py tests/test_presets_and_jd_gap.py
- CM-08 için python -m pytest -q tests/test_interrupt_flow.py tests/test_streaming_pipeline.py tests/test_vad_stt_pipeline.py tests/test_sync_engine.py
- CM-09–10 için python -m pytest -q tests/test_evaluation_report.py tests/test_replay_and_coaching.py
- CM-11 için python -m pytest -q ve python -m ruff check .

## Devam günlüğü

2026-12-20 | CM-08 | DEVAM | Ayrı sesli görüşme seçeneği, CV ve ilan bağlamı, görüşme kaydı ve rapor bağlantısı inceleniyor. OpenAI anahtarı tanımlı değil. Gerçek cihazlar açılmadan doğrulama yapılacak.

Yeni kayıtları sona ekle. Biçim: tarih | görev | durum | dosyalar | komut ve sonuç | engel veya sıradaki somut adım

2026-12-16 | Plan | Oluşturuldu | AGENTS.md, LIVE_INTERVIEW.md, TASKS.md | Ürün testleri henüz çalıştırılmadı | CM-01 için oturum durumunun yazılması ve yeniden yüklenmesini izle, 12 turluk hafıza testini çalıştır veya ekle.

2026-12-16 | CM-01 | DEVAM | candidate_profile arşiv akışı incelendi.
2026-12-16 | CM-01 | TAMAM | services/live_plan.py, agents/graph.py, services/session_manager.py, tests/test_live_plan.py | pytest hafıza 1, mevcut oturum ve direktör 2 geçti. Arşiv silme RAM üzerinde sınandı. Ayrı bir silme API’si yok.
2026-12-16 | CM-02 | DEVAM | İddia takibi ve tarafsız açıklama
2026-12-16 | CM-02 | TAMAM | services/live_plan.py, tests/test_live_plan.py | pytest test_live_plan 2 geçti. Kaynak ve açıklama takibi.
2026-12-16 | CM-03 | DEVAM | Ortak direktör ve zaman bütçesi
2026-12-16 | CM-03 | TAMAM | agents/graph.py, services/live_plan.py, tests/test_live_plan.py | pytest canlı plan, oturum, direktör, adaptasyon, ilan 7 geçti. Süre ilk yanıttan başlar.
2026-12-16 | CM-04 | DEVAM | Profil kataloğu ve şirket bilgileri
2026-12-16 | CM-05 | DEVAM | Senaryo kararları ve sonuçları
2026-12-16 | CM-04 | TAMAM | services/live_plan.py, preset_and_jd_service.py, routers/sessions.py, tests/test_live_plan.py ve test_presets_and_jd_gap.py | pytest 6 geçti.
2026-12-16 | CM-05 | TAMAM | services/live_plan.py, preset_and_jd_service.py, routers/sessions.py, tests/test_live_plan.py ve test_presets_and_jd_gap.py | pytest 6 geçti.
2026-12-16 | CM-06 | DEVAM | Ücret sınırları ve çalışma koşulları
2026-12-16 | CM-07 | DEVAM | Canlı seviye kontrolü
2026-12-16 | CM-06 | TAMAM | services/live_plan.py tests/test_live_plan.py | pytest 7 geçti. Varsayımsal bütçe, karşı teklif, süre ve ret sınandı.
2026-12-16 | CM-08 | DEVAM | İlk ölçüm 4291 ms, servis ayarları farklı ve çok cümle testi başarısız. Karşılaştırma için test ayarlarıyla tekrar ölçülüyor.
2026-12-16 | CM-07 | DEVAM | frontend/index.html, frontend/js/ws.js, routers/ws_interview.py, services/evaluation_service.py | düşük-yüksek-düşük testi geçti. Canlı WS kontrolü sırada.
2026-12-16 | CM-08 | DEVAM | agents/graph.py, frontend/js/ws.js | pytest ses, kesinti, VAD, senkronizasyon, rapor ve canlı plan 20 geçti. Mock TTFB 62 ms önce, 275 ms sonra.
2026-12-16 | CM-09 | DEVAM | Kaynak tur ve öneri
2026-12-16 | CM-10 | DEVAM | Metin tabanlı yeniden deneme
2026-12-16 | CM-09 | DEVAM | services/evaluation_service.py, services/live_plan.py, frontend/js/modals.js | pytest canlı plan, rapor ve replay 11 geçti. Mevcut puan kartı ayrıca incelenecek.
2026-12-16 | CM-10 | DEVAM | services/replay_coaching_service.py, frontend/js/modals.js, tests/test_live_plan.py | metin denemesi ve orijinal verinin korunması test edildi. Kayıt izni ve silme henüz doğrulanmadı.
2026-12-16 | CM-11 | DEVAM | Beş görüşme, canlı kontrol ve tam regresyon
2026-12-16 | CM-07 | TAMAM | frontend/index.html, frontend/js/room_ui.js, ws.js, routers/ws_interview.py, services/evaluation_service.py | pytest test_controls_reconnect ve test_pressure geçti. Açık seçim olmadan seviye 5 reddedildi, ardından 1 → 5 → 1 doğrulandı. Yüz puanı genel puana katılmaz.
2026-12-16 | CM-08 | TAMAM | agents/graph.py, services/session_manager.py, frontend/js/ws.js, tests/test_live_plan.py | pytest kesinti, senkronizasyon, VAD, aktarım, yeniden ifade ve tekrar olayları geçti. Sahte servislerle ilk paket önce 62 ms, sonra 275 ve 102 ms. Hızlanma çıkarımı yapılamaz. Gerçek ses CM-11 kapsamında.
2026-12-16 | CM-09 | TAMAM | services/live_plan.py, services/evaluation_service.py, services/analytics_service.py, frontend/js/modals.js | test_report_retry ve test_five_interviews geçti. Canlı raporda ölçülmeyen boyutlar puansız. Eski genel puan mekanizması korunuyor.
2026-12-16 | CM-10 | TAMAM | services/replay_coaching_service.py, frontend/js/modals.js, practice_audio.js | pytest replay ve node tests/practice_audio.mjs geçti. Sahte mikrofonla izin reddi, geciken izin, bitirme ve silme doğrulandı. Sesli prova yereldir.
2026-12-16 | CM-11 | ENGEL | tests/test_live_plan.py | python -m pytest -q 73 geçti, takvimde 2 eski Starlette uyarısı. python -m ruff check . ve Node sözdizimi kontrolleri geçti. Docker motoru ve PostgreSQL erişilemedi. Oturumlar RAM arşivinde denendi. Gerçek mikrofon katılımı ve izin bekleniyor.

### CM-11 otomatik görüşme kanıtları

Aynı sentetik Backend profili ve Python becerisiyle test_five_interviews çalıştı. Her görüşmede ilk tur selamlaşma, ikinci tur aşağıdaki kaynak yanıttır. Model ve ses servisleri test ayarlarında taklit edildi.

| Odak | Kaynak tur 2 | Gerçekleşen takip | Raporda doğrulanan alan |
| --- | --- | --- | --- |
| Kariyer | Yeni sorumluluk için ekip değiştirdim | Bu kariyer kararında hangi fırsattan vazgeçtin? | motivasyon |
| Teknik katkı | Performansı yüzde 40 artırdık | Sözünü ettiğin değişimi hangi başlangıç değeriyle karşılaştırarak ölçtünüz? | bireysel katkı |
| Kriz | Çift tahsilatı araştırdım | Bir müşteriden aynı sipariş için iki kez ödeme alınmış. İlk neyi incelersin? | teknik |
| Baskı | Performansı yüzde 40 artırdık | Süren kısıtlı, en kritik kanıta odaklan. Sözünü ettiğin değişimi hangi başlangıç değeriyle karşılaştırarak ölçtünüz? | bireysel katkı |
| Pazarlık | Maaş beklentim 60 bin TL | Simülasyondaki karşı teklifimiz 55 bin TL. Nasıl değerlendirirsin? | pazarlık |

Sonraki adım CM-11. Kullanıcının katılımıyla izinli mikrofon ve gerçek ses sağlayıcısı üzerinden konuşmayı kes, ses, altyazı ve avatarın durduğunu doğrula. Geçmişten aynı oturuma bağlan, ilk iddiayı ve kapanışı kontrol et. İlk paket süresini ve sonucu kaydet. Ayrı servis ayarlarıyla önceki çok cümleli akış denemesinde ikinci cümle gelmedi. Gerçek sağlayıcıyla yeniden incele. Kalıcı PostgreSQL silme ve yeniden başlatma davranışı bu ortamda doğrulanmadı.
2026-12-16 | CM-11 | ENGEL | Yerel PostgreSQL canlı. ConnectionSessionManager ile sentetik UUID için üç ayrı Python sürecinde yazma, geri yükleme ve temizlik geçti. 13 not ile ilk turdaki ölçüm ve katkı soruları korundu. Test satırları doğrudan SQL ile silindi, geri yükleme boş döndü. Uygulama üzerinden silme sınanmadı. 8011 sağlık kontrolünde STT mock_fallback. Gerçek mikrofon ve ses sağlayıcısıyla kesinti, yeniden bağlantı ve kapanış açık.
2026-12-17 | CM-03 | DEVAM | Kısa yanıtlarda aynı iki takip sorusunun yinelenmesi incelendi.
2026-12-17 | CM-03 | TAMAM | services/live_plan.py ve tests/test_live_plan.py içinde sorulan metinleri izleme, konuya göre takip ve tekrar testi. python -B -m pytest -p no:cacheprovider tests/test_live_plan.py tests/test_dynamic_director_and_affect.py -q ile 14 test geçti. 8012 sağlık kontrolü başarılı. Sırada CM-11 gerçek ses doğrulaması var.
2026-12-17 | CM-03 | DEVAM | Canlı soru üretimini hazır metinlerden ayırma.
2026-12-17 | CM-03 | TAMAM | agents/graph.py, services/interview_director.py, services/live_plan.py ve tests/test_live_plan.py. Canlı soruları model oluşturuyor. python -B -m pytest -p no:cacheprovider tests/test_live_plan.py tests/test_dynamic_director_and_affect.py tests/test_interrupt_flow.py -q ile 17 test geçti. Ruff ve git diff --check geçti. Sentetik Gemini denemesinde normal akışta bir başarı ve bir yanıtsız çağrı, cümle akışında bir başarı görüldü. Model bazen iki ayrıntıyı birlikte soruyor. 8012 çalışıyor. CM-11 mikrofon ve ses doğrulaması açık.
2026-12-17 | CM-03 | DEVAM | Model kararını koruma, önceki turlara dayalı değerlendirme ve karar kaynağını gösterme.
2026-12-17 | CM-03 | TAMAM | services/interview_director.py, services/live_plan.py, frontend/js/room_ui.js, tests/test_live_plan.py. Model kararı, kanıt turu, yetkinlik kapsamı ve yerel plan ayrımı. python -B -m pytest -p no:cacheprovider tests/test_live_plan.py tests/test_dynamic_director_and_affect.py tests/test_interrupt_flow.py -q ile 18 test geçti. Ruff, node --check ve git diff --check geçti. Sentetik Gemini isteğinde dayanak turu doğrulandı. Edge içinde renderDirectorMove ile üç kaynak etiketi kontrol edildi. 8012 sağlık durumu iyi. CM-11 gerçek mikrofonla kabul bekliyor.
2026-12-17 | CM-03 | DEVAM | Uzun görüşmelerde önceki yanıtlarla bağlantı ve kişiye özgü takip.
2026-12-17 | CM-03 | TAMAM | services/interview_director.py, services/live_plan.py, agents/graph.py ve tests/test_live_plan.py. İlk ve son 59 turdan seçilen eski yanıt, doğrulanmış kesit ve açık nokta. python -B -m pytest -p no:cacheprovider tests/test_live_plan.py tests/test_dynamic_director_and_affect.py tests/test_interrupt_flow.py -q ile 18 test, Ruff ve git diff --check geçti. Sentetik 17. turda Gemini 2. turu ilişkilendirdi. Son denemelerde yerel plana dönüş ve soruda varsayım görüldü. 8013 sağlıklı. CM-11 için canlı tutarlılık ve mikrofon doğrulaması açık.
2026-12-18 | İlan provası | DEVAM | Mevcut ilan analizi ve oturum akışı incelendi. Açık ilan kaynakları ve isteğe bağlı arama sağlayıcısı eklenecek. CM-11 kapsam dışı.
2026-12-18 | İlan provası | TAMAM | services/practice_jobs.py, routers/sessions.py, config.py, .env.example, README.md, frontend/index.html, frontend/prova.css, frontend/app.js, frontend/js/practice_jobs.js ve room_ui.js, agents/graph.py, services/live_plan.py, services/adaptive_engine.py, services/preset_and_jd_service.py, tests/conftest.py ve tests/test_practice_jobs.py. python -m pytest -q --tb=short ile 132 test geçti. Takvimde iki kullanımdan kaldırma uyarısı var. Ruff, node --check (app.js, practice_jobs.js, room_ui.js), npm run build:css ve git diff --check geçti. Edge 1400 ve 390 pikselde gerçek ilanları listeledi. Savunma Kariyer ilanından açılan oturumda yerel model ilk soruda Python deneyimini sordu. 8014 sağlık kontrolü geçti ve 13 ilan geldi.
2026-12-18 | LinkedIn ve Kariyer.net | ENGEL | Arama özetleri, kaynak sınırı ve bağlantılar sabit yanıtlarla doğrulandı. Canlı kontrol için TAVILY_API_KEY tanımlandıktan sonra sunucuyu yeniden başlatıp her iki kaynağı ayrı filtrele. CM-11 durumu değişmedi.
2026-12-18 | LinkedIn ve Kariyer.net | DEVAM | Yapılandırma anahtarı okudu. 8014 üzerinde kaynak ve ilan kontrollerine başlandı.
2026-12-18 | LinkedIn ve Kariyer.net | TAMAM | services/practice_jobs.py ve tests/test_practice_jobs.py. Benzer ilan önerileri ayıklandı, şirket ve rol ayrımı düzeltildi. 8014 yeniden başlatıldı. GET /api/v1/interviews/practice-jobs ile LinkedIn 5, Kariyer.net 8, Savunma Kariyer 1 ve Lever 12 sonuç verdi. Edge'de LinkedIn ve Kariyer.net filtreleri, kaynak bağlantısı, başlık, açıklama ve ilana özel şablon doğrulandı. python -m pytest -q --tb=short ile 137 test geçti, takvimde iki kullanımdan kaldırma uyarısı var. Ruff ve git diff --check geçti. İlan işi kapandı. CM-11 ayrı kabul bekliyor.

2026-12-18 | CM-08 | DEVAM | Otomatik sesli kesme kaldırılıyor. El söz verme cümlesi tamamlanınca inecek. Kapanışta kurumsal rapor doğrulanacak.

2026-12-18 | CM-08 | TAMAM | El kaldırma, bekleme ve rapor akışı aşağıdaki dosyalarda güncellendi. `python -m pytest -q --tb=short` ile 143 test geçti. Takvim modülünde iki Starlette uyarısı var. `node tests/turn_control.mjs`, `node tests/vad_calibration.mjs`, `node tests/ws_backoff.mjs` ve `node tests/practice_audio.mjs` geçti. `python -m ruff check`, JavaScript modül ayrıştırması ve `git diff --check` temiz. Başsız Edge ile yerel denemede yapay ses, mikrofon ve örnek şirket kullanıldı. Cümle bitişi, söz verme anında elin inmesi, yankının reddi, kapanış, İK paneli ve JSON raporu doğrulandı. 8014 yeniden başlatıldı. Sağlık kontrolünde veritabanı bağlı, el kaldırma etkin. Gerçek donanım ve servislerle ses kabulü CM-11 kapsamında ayrı kaldı.

### CM-08 dosya özeti · 18 Aralık 2026

| Dosya | Bu istekte yapılan değişiklik |
|---|---|
| `frontend/index.html` | El Kaldır düğmesi, 80 saniye uyarısı ve kapanış bildirimi eklendi. Otomatik söz kesme ayarları kaldırıldı. |
| `frontend/prova.css` | El beklerken sarı renkle vurgulanıyor. Kapanışta çağrı kontrolleri gizleniyor. |
| `frontend/app.js` | Düğme ve Alt+I aynı el kaldırma isteğini gönderiyor. Mikrofon tercihi ve elle bitirme işlemi yeni akışa bağlandı. |
| `frontend/js/state.js` | Konuşma sırası, el ve bitiş durumu tutuluyor. Eski kesme ayarları kaldırıldı. |
| `frontend/js/turn_control.js` | Konuşma sonunu ve 80 saniyelik ipucunu izler. 20 Aralık güncellemesiyle sözcüğe bağlı bekleme kaldırıldı. |
| `frontend/js/vad_calibration.js` | Yalnızca aday dinlenirken ortam sesine göre konuşma eşiğini ayarlıyor. |
| `frontend/js/vad_stt.js` | AI konuşurken mikrofon ses kanalını ve yazıya çevirmeyi kapatıyor. Gecikmiş sonuçları atıyor. |
| `frontend/js/audio_sync.js` | Oynatma tamamlanınca sunucuya o cümlenin kimliğiyle haber veriyor. |
| `frontend/js/liveavatar.js` | Eski avatar olaylarının yeni cümleyi bitirmesini engelliyor. |
| `frontend/js/ws.js` | Daveti doğruluyor, el ve mikrofon durumunu sunucuyla eşliyor. Kapanışta cihazları, sayacı ve bağlantıyı kapatıyor. |
| `frontend/js/auth_workspace.js` | Davetli adayın API isteklerinde davete ait yetkiyi kullanıyor. |
| `frontend/js/room_ui.js` | Yazılı cevap konuşma sırasını bekliyor. Kapanmış görüşmenin sayacı tekrar başlatılamıyor. |
| `frontend/js/coding.js` | Kod gönderimi konuşmayı kesmiyor. |
| `frontend/js/whiteboard.js` | Mimari gönderimi için söz sırası gerektiğini bildiriyor. |
| `frontend/js/modals.js` | Kayıtlı raporu açıyor ve İK panelinde rapor indirme isteklerine yetki bilgisini ekliyor. |
| `main.py` | Sağlık bilgisinde el kaldırma desteğini gösteriyor. |
| `agents/graph.py` | Yanıtları iki cümleyle sınırlıyor ve kesinleşen kapanış kararını koruyor. |
| `routers/ws_interview.py` | Cümle bitişlerini ve söz devrini yönetiyor. Doğrudan hakaret, kapanış sözü veya görüşme sonu halinde raporu hazırlatıyor. |
| `routers/avatar.py` | Avatardan gelen yanıtı ilgili oynatma isteğiyle eşliyor. |
| `routers/sessions.py` | Davetli adayı aynı şirket, pozisyon ve oturumla başlatıyor. Bağımsız provalardan şirket bilgisi almıyor. |
| `routers/analytics.py` | Kayıtlı raporu okuma ve dışa aktarma sırasında oturum geçmişini geri yüklüyor. |
| `services/session_manager.py` | Üst üste yanıt üretimini engelliyor, kapanışı kaydediyor ve şirket oturumlarını ayırıyor. |
| `services/notification_service.py` | Otomatik kapanış raporunu İK paneline kaydediyor. Bu akış e-posta veya harici bildirim göndermiyor. |
| `services/auth_service.py` | Davet bağlantısı görüşme ekranına açılıyor. Şirket ve davet kapsamları denetleniyor. |
| `services/email_service.py` | Hatırlatmalarda da aynı görüşme ekranına giden bağlantıyı kullanıyor. |
| `services/evaluation_service.py` | Söz kesme sayısını puanlama talimatından ve hesaplamadan çıkardı. Eski rapor alan adları okunabiliyor. |
| `services/analytics_service.py` | Yazdırılan rapordan söz kesme göstergesini kaldırdı. |
| `services/replay_coaching_service.py` | Tekrar ekranındaki söz kesme tavsiyesini kaldırdı. |
| `services/liveavatar_service.py` | Ses tamponunun oturum kapanışında temizlendiğini açıklıyor. |
| `tests/test_interrupt_flow.py` | El kaldırma, çift tıklama, yankı, gecikmiş ses ve özgeçmiş bağlamını sınar. |
| `tests/test_sync_engine.py` | Oynatma sırasında sesin yok sayıldığını denetler. |
| `tests/test_liveavatar_integration.py` | Eski avatar kesme komutunun reddini ve cihaz kapanışını doğrular. |
| `tests/test_live_plan.py` | Cümle akışını ve süre sonunda tamamlanan görüşmeyi doğrular. |
| `tests/test_auth_and_invites.py` | Davet bağlantısının kullanıcı ekranına yöneldiğini doğrular. |
| `tests/test_turn_completion.py` | Kapanış, hakaret, şirket izolasyonu, davet, yeniden bağlantı ve cümle sınırını sınar. |
| `tests/turn_control.mjs` | Duraklama sürelerini, devam eden yanıtı ve uzun cevap ipucunu denetler. |
| `tests/vad_calibration.mjs` | Dinleme sırasındaki ortam sesi ölçümünü sınar. |
| `tests/ws_backoff.mjs` | Yeniden bağlantı testini yeni konuşma sırasına uyarladı. |
| `README.md` | Kullanım ve WebSocket olaylarını güncelliyor. |
| `LIVE_INTERVIEW.md` | Bu ek isteğin günlük kayıtlarını ve dosya özetini içeriyor. |

2026-12-18 | CM-11 | DEVAM | 8014 sağlık kontrolünde PostgreSQL bağlı. TTS canlı olarak ayarlı, sunucu STT yedek modda. Beş senaryo, cümle bitişinde el ile söz devri, bağlantı yenileme, kapanış ve uygulamadan silme yeniden sınanıyor. Fiziksel mikrofon için katılım istendi.

### CM-11 kabul kanıtı · 18 Aralık 2026

**Gerçek cihaz** — Chrome'da yalnızca mikrofon izniyle konuşuldu. Ses tanıma yanıtı iletti. AI konuşurken mikrofon kanalı kapalı kaldı. El, “Buyurun, söz sizde.” seslendirmesinin sonuna kadar havadaydı. Söz devrinde eski altyazının etkin kelime sayısı sıfırdı ve ekrandaki avatarın ağzı bekleme konumuna döndü. İlk tarayıcı seslendirmesinin başlangıcı yaklaşık 459 ms olarak ölçüldü. Bağlantı yenilenince iki tur korundu. Görüşme kapandı, mikrofon durdu, rapor oluşturuldu. Deneme oturumu uygulamadan silindi ve geçmiş isteği 404 döndürdü.

**Ses sağlayıcısı** — Bu deneme Chrome'un ses tanıma ve seslendirme özelliklerini kullandı. Sunucudaki model ve TTS test modundaydı. Harici avatar kullanılmadı. Ayrı denemede ElevenLabs 401 invalid_api_key döndürdü. İlk sunucu paketi 652 ms'de yedek akıştan geldi. Bu değer canlı ElevenLabs gecikmesi olarak kullanılamaz. Geçerli anahtarla bu sağlayıcı ayrıca doğrulanmalı.

**Kapanış kontrolü** — Mikrofonlu oturumun son seslendirmesi kesinti bildirdi. Mikrofon açılmadan Chrome'da otomatik kapanış ve elle bitirme karşılaştırıldı. Otomatik kapanışta üç ses de hatasız bitti. Konuşma sırasında elle bitirmede üçüncü ses kesildi. Her iki denemede de el devir cümlesi bitene kadar havadaydı. Sentetik test kayıtları silindi.

**Otomatik senaryolar** — Aynı sentetik Python ve PostgreSQL özgeçmişiyle beş WebSocket görüşmesi yürütüldü. Model ve sunucu sesi sabitlendi. Raporlar bellek önbelleği temizlendikten sonra PostgreSQL üzerinden okundu. Her raporun kanıtı ikinci turu gösterdi.

| Odak | Beklenen ayrım | Gerçek takip sorusu | Rapordaki kanıt |
|---|---|---|---|
| Kariyer | Seçimin bedeli | Bu kariyer kararında hangi fırsattan vazgeçtin? | Tur 2 · motivasyon |
| Teknik katkı | İddianın ölçümü | Sözünü ettiğin değişimi hangi başlangıç değeriyle karşılaştırarak ölçtünüz? | Tur 2 · bireysel katkı |
| Kriz | İlk müdahale | Bir müşteriden aynı sipariş için iki kez ödeme alınmış. İlk neyi incelersin? | Tur 2 · teknik |
| Baskı | Aynı katkı sorusunda yüksek baskı | Süren kısıtlı, en kritik kanıta odaklan. Sözünü ettiğin değişimi hangi başlangıç değeriyle karşılaştırarak ölçtünüz? | Tur 2 · bireysel katkı |
| Pazarlık | Bütçeyi koruyan karşı teklif | Simülasyondaki karşı teklifimiz 55 bin TL. Nasıl değerlendirirsin? | Tur 2 · pazarlık |

**Kalıcı oturum** — İlk turda iki cümle oynatıldıktan sonra bağlantı yeniden kurulduğunda son cümle kimliği kayboluyordu. `services/session_manager.py` artık kaydedilen son oynatma kimliğini geri yüklüyor. `tests/test_live_plan.py` senaryoları paylaşıyor. `tests/test_paced_acceptance.py` beş görüşmeyi, kimliklerin tekrar kullanılmamasını, ilk iddianın sonraki turda doğrulanmasını, raporu, açık görüşmede silme reddini ve kapandıktan sonra silmeyi sınar. Ayrı bir denemede sunucu süreci yeniden başlatılıp tamamlanan oturum ve raporu geri okundu.

2026-12-18 | CM-11 | TAMAM | services/session_manager.py, tests/test_live_plan.py, tests/test_paced_acceptance.py, LIVE_INTERVIEW.md | python -m pytest -q -s tests/test_paced_acceptance.py ile 6 kabul testi geçti. python -m pytest -q --tb=short ile 149 test geçti. Takvimde iki eski Starlette uyarısı var. python -m ruff check . ve git diff --check temiz. node ile tests/practice_audio.mjs, tests/turn_control.mjs, tests/vad_calibration.mjs ve tests/ws_backoff.mjs geçti. Yerel 8014 sunucusu yeniden başlatıldı, sağlık kontrolü ve veritabanı bağlantısı başarılı. CM sırası tamamlandı. ElevenLabs'a özel doğrulama geçerli anahtar bekliyor.

2026-12-18 | CM-11 | DEVAM | Yeni anahtarla Türkçe ses paketi ve tarayıcıda cümle geçişi yeniden kontrol ediliyor.

2026-12-18 | CM-11 | ENGEL | Yeni Python sürecinde uygulama ayarlarının kök .env dosyasındaki değerle eşleştiği doğrulandı. ElevenLabs Türkçe seslendirme ve hesap isteği HTTP 401 invalid_api_key döndürdü. Tarayıcıyla tamamlanan kabul geçerli. Sonraki adım, kaydedilmiş geçerli anahtarla yeniden doğrulama ve canlı oynatma kontrolü.

### Önceki ara kaydı · 18 Aralık 2026 · 20 Aralık'ta tamamlandı

Kullanıcı burada ara verdi. CM-01–CM-11 tamamlandı. Gerçek mikrofon ve Chrome ses motoruyla söz devri, yeniden bağlantı ve kapanış doğrulandı. Son çalıştırmada 149 Python testi ve 4 JavaScript testi geçti. Çalışma alanında henüz commit edilmemiş değişiklikler var.

**Sıradaki iş yalnızca ElevenLabs doğrulaması.** Son kontrolde servis `401 invalid_api_key` döndürdü.

1. Proje kökündeki `.env` dosyasından `ELEVENLABS_API_KEY` değerini yeni bir süreçte yükle. Anahtarı göstermeden kısa bir Türkçe seslendirme isteğiyle doğrula.
2. Ses verisi gelirse 8014’te etkin görüşme olmadığını kontrol et ve yerel sunucuyu güncel ayarlarla başlat. Tarayıcıda sesin ElevenLabs’tan geldiğini ve cümlelerin çakışmadığını doğrula.
3. El Kaldır’a basıldığında mevcut cümlenin tamamlandığını, “Buyurun, söz sizde.” bitince elin indiğini ve mikrofonun açıldığını kontrol et. Kapanışı ve sonucu günlüğe kaydet.

2026-12-20 | CM-11 | DEVAM | Kayıtlı ayarlardan yeni bir süreçte Türkçe seslendirme ve yerel sunucu durumu kontrol ediliyor.

2026-12-20 | CM-11 | ENGEL | 15.12'de kaydedilen .env dosyası dahil iki denemede ElevenLabs HTTP 400 api_key_id_used_as_api_key döndürdü. Ayarlardaki değer dosyadan geliyor. Sonraki adım, ELEVENLABS_API_KEY alanına anahtar oluşturulurken gösterilen gizli değeri kaydedip Türkçe ses denemesini tekrarlamak. Başarı halinde 8014'te aktif görüşme yokken yeniden başlat ve el kaldırma, ses geçişi, yeniden bağlanma ve kapanışı ElevenLabs sesiyle doğrula.

2026-12-20 | Yerel doğrulama | Docker Desktop ve mevcut PostgreSQL çalışıyor. Yerel 8014 sunucusu hatırlatma e-postaları kapalı olarak başlatıldı. Ana sayfa HTTP 200, sağlık kontrolü başarılı ve pgvector bağlı. python -m pytest -q ile test_voice_matching_and_latency_fixes, test_sync_engine, test_turn_completion ve test_interrupt_flow içindeki 12 test ve test_paced_acceptance içindeki 6 test geçti. node tests/turn_control.mjs ve python -m ruff check . geçti. Uygulama kodu değişmedi.

2026-12-20 | CM-11 | DEVAM | 15.15'te kaydedilen ayarlarla Türkçe ses ve konuşma sırası kontrolü başlatıldı.

### ElevenLabs doğrulaması · 20 Aralık 2026

2026-12-20 | CM-11 | TAMAM | LIVE_INTERVIEW.md | Türkçe ses isteği HTTP 200 ve 13.836 bayt ses döndürdü. Etkin bağlantı olmadığı doğrulanarak yerel 8014 sunucusu yeni ayarlarla başlatıldı. Ana sayfa, sağlık kontrolü ve PostgreSQL bağlantısı başarılı. Uygulama kodu değişmedi.

- Ayrı bir yerel test sunucusunda Edge ve gerçek ElevenLabs sesiyle dört cümle çakışmadan oynatıldı. İlk turda ilk ses paketi 698 ms'de geldi. Model yanıtları sabitti, mikrofon yapaydı ve harici avatar kapalıydı.
- El ilk cümlenin ve “Buyurun, söz sizde.” ifadesinin sonuna kadar havada kaldı. Mikrofon dört seslendirme sırasında kapalıydı, söz devrinden sonra açıldı ve kapanışta durdu.
- Yeniden bağlantıda iki tur ve ölçüm iddiası korundu. Otomatik kapanış sonrasında test sunucusu yeniden başlatıldığında geçmiş ve rapor PostgreSQL'den okundu. Deneme oturumu uygulamadan silindi, geçmiş isteği 404 döndürdü.
- python -m pytest -q ile ses seçimi, senkronizasyon, kapanış ve el kaldırma için 12 test geçti. node tests/turn_control.mjs ve python -m ruff check . geçti. CM planında açık adım kalmadı.

2026-12-20 | CM-11 | DEVAM | Son yanıta göre takip, tekrar, konu geçişleri ve kapanışın süreyle uyumu inceleniyor. Ses ve canlı avatar kataloğu erişilebilir.

- İlk deneme 11 dakika ve 15 tur sürdü. Örnek aday yazılı yanıt verdi. Mikrofon ve kamera erişimi engellendi. Gemini, ElevenLabs ve yerel avatarla ödeme sorgularından ölçüme, çift ödeme senaryosuna, ekip itirazına ve kapanışa geçildi. 2, 3 ve 13. turlarda modelden kullanılabilir yanıt alınamadı. Bir ofis sorusuna ilgisiz ilan cümleleri okundu. İki süre ayarının farklı değerleri aşama ve kapanış kararlarını ayırdı.
- frontend/index.html, frontend/js/room_ui.js ve frontend/js/ws.js tek süre alanı kullanıyor. schemas/interview.py, routers/sessions.py ve services/adaptive_engine.py 3–120 dakika aralığını ve eski istemcilerin süre bilgisini destekliyor.
- agents/graph.py, services/live_plan.py ve services/interview_director.py aynı aşama bilgisini kullanıyor. Model boş dönerse veya önceki soruyu tekrarlarsa adayın son yanıtına göre takip sorusu seçiliyor. Adayın sorusu ilanın ilgili cümlesinden yanıtlanıyor. tests/test_live_plan.py ve tests/test_adaptive_difficulty.py süreyi, geçişleri, boş yanıtı, tekrarı, ilan sorularını ve kapanışı sınadı.
- Değişikliklerden sonra saat ilerletilerek sekiz turluk Gemini denemesi yapıldı. Aday soru bölümünde ofis yanıtını aldı ve bitirme isteğiyle görüşme kapandı. Ayrı bir dört turluk Edge denemesinde El Kaldır sonrasında cümle tamamlandı, “Buyurun, söz sizde” seslendirildi ve adayın sorusu yanıtlandı. İki tarayıcı denemesinde de rapor hazırlandı. Deneme oturumları silindi ve geçmiş istekleri 404 döndürdü.

2026-12-20 | CM-11 | TAMAM | Mülakat seyri ve sesli deneme. python -m pytest -q --tb=short ile 151 test geçti. Takvim modülünde iki eski Starlette uyarısı var. node ile tests/practice_audio.mjs, tests/turn_control.mjs, tests/vad_calibration.mjs ve tests/ws_backoff.mjs geçti. python -m ruff check . ve git diff --check temiz. 8014 sunucusu aktif bağlantı yokken yenilendi. Ana sayfa 200, tek süre alanı, PostgreSQL ve ElevenLabs doğrulandı.

2026-12-20 | CM-11 | ENGEL | LiveAvatar kataloğu erişilebilir ancak oturum açma isteği HTTP 401 Invalid API key döndürdü. LIVEAVATAR_API_KEY güncellendiğinde oturum açmayı ve görüntü ile ses uyumunu tekrar sına. Uzun denemede bazı turlarda ilk ses verisi 6–7,5 saniye sürdü. Sonraki performans incelemesinde model ve ses gecikmelerini ayrı ölç.

2026-12-20 | CM-08 | DEVAM | Kullanıcı gerçek görüşmenin hızını önceliklendirdi. Son kelimeye göre ek bekleme kaldırılıyor. Aday konuşurken hazırlık, değişen metni iptal etme ve yalnızca kesin yanıtı işleme sınanacak.

2026-12-20 | CM-08 | TAMAM | Normal sesli görüşmede hızlı söz devri

- frontend/js/turn_control.js, frontend/js/vad_stt.js, frontend/index.html ve services/stt_stream_service.py son kelimeye bağlı süreyi kaldırdı. Son sesten itibaren kesin metinde 400 ms, geçici metinde 650 ms sessizlik kontrol ediliyor. Ses yeniden başlarsa gönderim erteleniyor. Sunucu üzerinden ikinci yazıya çevirme yalnızca metin eksik olduğunda devreye giriyor.
- routers/ws_interview.py ve agents/graph.py aday konuşurken geçici metin üzerinden taslak hazırlıyor. Tur başına en çok üç taslak için ek model çağrısı yapılabilir. Yalnızca son metin ve aşama eşleşirse taslak kullanılabilir. Seslendirme kesin cevap geldikten sonra başlıyor. Sesli turda yerel planlama kullanılıyor. Model iki saniyelik bütçeyi aşarsa yerel takip sorusu devreye giriyor. README.md güncellendi.
- tests/turn_control.mjs, tests/test_streaming_stt.py ve tests/test_paced_acceptance.py ile söz devri, güncel metin, iptal ve zaman sınırı denetlendi. python -m pytest -q --tb=short ile 154 test geçti, takvimde iki eski Starlette uyarısı var. Dört tests/*.mjs dosyası, python -m ruff check . ve git diff --check geçti.
- Mikrofon ve kamera kullanılmadı. Yerel WebSocket işleyicisine üç örnek metin gönderildi. Canlı Gemini ve ElevenLabs ile kesin metinden ilk ses verisine kadar 1407, 868 ve 1370 ms ölçüldü. Fiziksel mikrofon, ağ üzerinden istemciye iletim ve hoparlör gecikmesi ölçüme dahil değil. Deneme kaydı silindi. 8014 yenilendi, ana sayfa ve güncel ses dosyaları doğrulandı. Sıradaki bağımsız açık iş LiveAvatar oturum anahtarı.

2026-12-20 | CM-08 | TAMAM | İki konuşma biçimi ve yerel doğrulama

- frontend/index.html, frontend/prova.css, frontend/js/state.js, frontend/js/room_ui.js, frontend/js/ws.js ve frontend/js/natural.js standart modu koruyor. Doğal modda ses seçimi, açık kullanıcı eylemiyle mikrofon bağlantısı, sessize alma, konuşma dökümü, el kaldırma ve oturum kapatma eklendi.
- main.py, schemas/interview.py, routers/sessions.py, routers/ws_interview.py ve services/session_manager.py ile mod, anahtar durumu ve oturum doğrulama bağlandı. services/natural_interview.py WebRTC bağlantısını, CV ve ilan bağlamını, sunucu tarafında döküm ve süre yönetimini üstleniyor. services/evaluation_service.py doğal görüşme raporu için Astra ve yerel değerlendirme kullanıyor. README.md ile .env.example güncellendi.
- tests/test_natural_interview.py sabit servis yanıtlarıyla erişim, bağlam, söz devri, metin parçaları, manuel ve sözlü kapanış ile raporu sınadı. python -m pytest -q --tb=short ile 157 test geçti. Takvimde iki eski Starlette uyarısı var. Dört tests/*.mjs dosyası, python -m ruff check . ve git diff --check geçti. Edge içinde yapay sesle iki yerel WebRTC ucu bağlandı. El kaldırma, mikrofon kapatma, rapor ve deneme kaydının silinmesi doğrulandı. Fiziksel mikrofon ve kamera açılmadı.

2026-12-20 | CM-11 | ENGEL | 8014 güncel, PostgreSQL bağlı. OPENAI_API_KEY tanımlı olmadığı için canlı sağlayıcı ve ses kalitesi doğrulanamadı. Anahtar eklendiğinde açık bağlantı yokken sunucuyu yenile. Örnek CV ve ilanla ücretli canlı oturum açılışını, Türkçe soru takibini, söz devrini ve Astra raporunu dene. Fiziksel mikrofon kullanımı için kullanıcı tercihini koru.

2026-12-22 | CM-03 / CM-08 / CM-09 | DEVAM | Doğal modda soru seçimini model yapıyor. Konuşmacı değişimi erken tur kaydına, kanıt bağlama sonrasında yenilenmeyen özet tutarsız puanlara yol açıyor. Sabit yanıtlarla soru politikası, bölünen cümle, kapanış, yedek değerlendirme ve rapor çıktıları sınanacak. CM-11 için anahtarlar artık yapılandırılmış. Sağlayıcı doğrulaması ayrı iş olarak açık.

2026-12-22 | CM-03 / CM-08 / CM-09 | TAMAM | Kullanıcı isteği için yerel doğrulama

- agents/graph.py, services/live_plan.py ve services/natural_interview.py içinde takip sorusunu modelin seçmesi, kişisel katkı, hedef ile gerçekleşen sonuç ve doğrulama üzerine kısa ve tarafsız soru sorması istendi. frontend/js/natural.js ve sunucu, konuşma parçalarını konuşmacıya göre ayrı biriktiriyor.
- services/evaluation_service.py ve services/question_bank_service.py doğal görüşmede alıntıyı kaynak yanıtla karşılaştırıyor. Canlı rapor için en az iki ayrı tur ve ağırlığı pozitif iki yetkinlik gerekiyor. Genel puan yalnızca ölçülen alanları kullanıyor. Modelden rapor alınamazsa doğal mod puansız çalışma soruları veriyor.
- frontend/js/modals.js ile services/analytics_service.py, services/review_service.py ve services/notification_service.py puansız sonuçları sıfıra çevirmeden gösteriyor. Kayıtlı eski raporlar değişmedi.
- tests/test_natural_interview.py ve tests/test_dynamic_director_and_affect.py güncellendi. .venv\Scripts\python -m pytest -q --tb=short ile 162 test geçti. Takvimdeki iki Starlette uyarısı sürüyor. .venv\Scripts\python -m ruff check ., git diff --check, iki değişen JS dosyası için node --check ve dört tests/*.mjs geçti. Edge'de örnek puanlı ve puansız rapor görüntülendi. 8011 yeniden başlatıldı. Arayüz 200, sağlık durumu ok ve PostgreSQL bağlı.
- Sırada CM-11 kapsamında gerçek sağlayıcıyla yeni üslubun, söz devrinin ve raporun doğrulanması var. Bu çalışmada ücretli oturum, fiziksel mikrofon ve kamera kullanılmadı.

2026-12-22 | CM-08 / CM-11 | DEVAM | LiveAvatar karakter listesi 24 sonuç verdi. Doğal görüşme standart ses hattına uğramıyor. Var olan ElevenLabs, LiveAvatar LITE ve LiveKit bileşenlerini doğal görüşmenin sunucu dökümüne bağlama çalışması başladı.

2026-12-22 | CM-08 | TAMAM | Doğal görüşmede ElevenLabs ve konuşan avatar

- services/natural_interview.py yalnızca sunucunun aldığı mülakatçı metnini seslendiriyor. services/liveavatar_service.py ve routers/avatar.py oynatma sonunu ve kota kullanımını izliyor. frontend/index.html, frontend/prova.css, frontend/js/natural.js, frontend/js/liveavatar.js, frontend/js/ws.js ve README.md içinde yerel avatar, isteğe bağlı HD, tek ses, kesme ve bağlantı hatasında geri dönüş bağlandı.
- tests/test_natural_interview.py sabit ses, PCM, MP3 dönüşümü, kota, konuşma iptali ve kapanışı sınadı. .venv\Scripts\python -m pytest -q --tb=short ile 167 test geçti, iki eski takvim uyarısı var. .venv\Scripts\python -m ruff check ., git diff --check, değişen üç JS dosyasında node --check ve dört tests/*.mjs geçti. Edge yapay mikrofon ve yapay sesle yerel ağız hareketini, sahte LiveKit ile HD açılışını ve HD hata dönüşünü doğruladı. 8011 yeniden başlatıldı. Sağlık durumu ok ve PostgreSQL bağlı.

2026-12-22 | CM-11 | ENGEL | ElevenLabs ses bilgisi HTTP 200 döndü. LiveAvatar ücretsiz LITE denemesinde Invalid API key yanıtı alındı. LIVEAVATAR_API_KEY güncellendiğinde oturumu tekrar açıp gerçek HD eşleşmesini doğrula. Ücretli ses sentezi ve fiziksel mikrofon denenmedi.

2026-12-22 | CM-08 | DEVAM | Kullanıcı ses kaynağını netleştirdi. Doğal modda ElevenLabs metin seslendirmesi kaldırılacak. GPT-Live uzak ses izi tek ses kaynağı olacak.

2026-12-22 | CM-08 | TAMAM | Doğal modda duyulan tek kaynak GPT-Live WebRTC sesidir.
- frontend/index.html, frontend/prova.css, frontend/js/{natural,liveavatar,ws,audio_sync}.js, routers/avatar.py, services/{natural_interview,liveavatar_service}.py güncellendi. Ses şiddeti tarayıcıda ağız hareketini belirler. Yalnızca HD seçilirse GPT-Live sesinin bir kopyası LiveAvatar LITE'a gider.
- avatar-hazirla.bat, services/elevenlabs_avatar.py, main.py, .env.example, .gitignore ve README.md ile bir kez görsel hazırlama ve yerleşik avatara dönüş eklendi. ElevenLabs'a mülakat verisi gönderilmez.
- tests/test_natural_interview.py ve tests/test_elevenlabs_avatar.py sabit yanıtlarla sınandı. .venv\Scripts\python -m pytest -q --tb=short ile 168 test geçti. Takvimde iki eski kullanım uyarısı sürüyor. .venv\Scripts\python -m ruff check ., git diff --check, dört JS dosyasında node --check ve tests/*.mjs geçti.
- Edge'de yapay ses, örnek görsel ve sahte LiveKit ile ağız açıklığı, tek ses, yalnızca HD'de PCM, görüntü kesintisi ve kapanış geçti. baslat.bat ile 8011 yeniden açıldı. /health HTTP 200, PostgreSQL bağlı.

2026-12-22 | CM-11 | ENGEL | ElevenLabs görsel izni eksik. Ücretli üretim başlatılmadı. İzin ve plan doğrulandıktan sonra avatar-hazirla.bat ile görseli hazırlayıp kareleri kontrol et. Fiziksel mikrofon, gerçek GPT-Live ve HD oturumu ayrıca doğrulanmalı.

2026-12-22 | CM-08 | DEVAM | Simli anahtarını sunucuda tutarak doğal görüşmeye isteğe bağlı, yalnızca görüntü üreten Simli bağlantısı ekleniyor.

2026-12-22 | CM-08 | TAMAM | Doğal mülakat lobisinde Simli, LiveAvatar LITE ve yerel görüntü seçilebiliyor.
- config.py, .env.example, main.py, services/natural_interview.py ve services/session_manager.py ile sunucu yapılandırması, doğrulanmış bağlantı üzerinden süreli Simli belirteci ve tekrar istek sınırı eklendi. Anahtar git dışında tutuldu.
- frontend/index.html, frontend/prova.css, frontend/js/{natural,simli,ws,pcm_capture}.js ve README.md güncellendi. Simli yalnızca GPT-Live sesinin 16 kHz mono PCM kopyasını alır. Tarayıcı sessiz LiveKit görüntüsünü açar. Söz kesme, bağlantı kaybı ve kapanış sınandı.
- tests/conftest.py, tests/test_natural_interview.py ve tests/simli.mjs güncellendi. .venv\Scripts\python -m pytest -q --tb=short ile 171 test geçti. Takvimde iki eski kullanım uyarısı sürüyor. Ruff, git diff --check, node --check ve beş tests/*.mjs geçti.
- Gerçek Simli API, Anna için 1800 saniyelik isteğe geçici belirteç verdi. Edge'de yapay ses ve sahte görüntü bağlantılarıyla beş senaryo geçti. 8011 yeniden başlatıldı. /health, PostgreSQL, Simli ayarı, lobide seçim ve LiveKit yüklemesi doğrulandı.
- CM-11 kapsamında gerçek GPT-Live ve Simli yayınıyla Türkçe dudak uyumu, gecikme ve kesintisiz görüşme süresi ayrıca ölçülecek. Bu doğrulamada gerçek yayın başlatılmadı.

2026-12-23 | CM-08 | DEVAM | Mevcut tek anahtar bakiye sorgusunda HTTP 401 döndürdü. Anahtar hatası, kredi tükenmesi ve oturum süresi ayrı ele alınacak.
2026-12-23 | CM-08 | DEVAM | Kullanıcı ayrı hesaplar kullandığını ve görüntü oturumu kapanınca GPT-Live sesiyle devam ederken yeni bağlantı denenmesini istedi.

2026-12-23 | CM-08 | TAMAM | config.py, .env.example, .env.prod.example, services/liveavatar_service.py ve README.md ile sekiz anahtar alanı, geçersiz anahtar yedeği ve kredi hatası ayrımı eklendi. Kredi ya da istek sınırını aşmak için hesap değiştirilmez.
- services/natural_interview.py ve frontend/js/{liveavatar,natural,ws}.js görüntü bağlantısını yenilerken ilk ses oturumunu ve mikrofonu korur. Kısa sürede kopan görüntü, kapanış ve süre kotası için yeniden deneme engellendi.
- tests/conftest.py, tests/test_liveavatar_keys.py ve tests/test_natural_interview.py sabit yanıtlarla sınandı. İlk çalışmada PostgreSQL kapalıydı. Docker ile postgres başlatıldıktan sonra .venv\Scripts\python -m pytest -q --tb=short ile 180 test geçti. Takvimde iki eski kullanım uyarısı var. Ruff, git diff --check, üç JS dosyasında node --check ve beş tests/*.mjs geçti. Edge'de yapay ses ve sahte LiveKit ile yeniden bağlantı, HTTP 429 ve kota senaryoları geçti.

2026-12-23 | CM-11 | ENGEL | Önceden tanımlı tek anahtar bakiye sorgusunda HTTP 401 döndürdü. Yeni anahtarlar yerel .env dosyasına eklendikten sonra bakiye sorgusunu ve gerçek görüntü bağlantısını doğrula.

2026-12-23 | CM-08 | DEVAM | Güncel .env içindeki sekiz ayrı anahtar için /users/credits sorgusu HTTP 200 döndürdü. Sunum süresi ile hesap kredisi ve tek görüntü oturumunun süresi ayrı izlenecek.

2026-12-23 | CM-08 / CM-11 | TAMAM | services/liveavatar_credits.py, services/liveavatar_service.py, routers/avatar.py ve services/natural_interview.py etkin hesap bakiyesini ve sağlayıcının bildirdiği görüntü süresini ayrı izliyor. kredi-kontrol.bat sekiz bakiyeyi doğruladı. Yalnızca ücretsiz Sandbox için ilk anahtarla belirteç, başlatma ve kapatma sırasıyla HTTP 200, 201 ve 200 döndürdü. Sandbox 60 saniye bildirdi.
- frontend/index.html, frontend/prova.css, frontend/js/natural.js ve README.md içinde 15 dakikalık seçim, son 10 saniyede uyarı ve son 2 saniyede yenileme veya yerel avatara geçiş eklendi. Hesaplar arasında kredi aktarımı ya da kota dolunca hesap değiştirme yok.
- tests/test_liveavatar_keys.py ve tests/test_natural_interview.py dahil .venv\Scripts\python -m pytest -q --tb=short ile 191 test geçti. İki eski takvim uyarısı var. Ruff, git diff --check, node --check ve beş tests/*.mjs geçti. Edge yapay sesle 30 ve 10 saniye eşiklerini, seçimi, yenilemeyi, HTTP 429 ve kotada yerel görüntüyü doğruladı. 8011 sağlık kontrolü ve PostgreSQL bağlantısı başarılı. Gerçek 15 dakikalık görüşme yapılmadı.

2026-12-23 | CM-08 | DEVAM | Doğal modun sadece ses isteyen bağlantısı doğrulandı. Aday görüntüsü ayrı tutulacak. Kamera izni reddedilirse sesli görüşme sürecek.

2026-12-23 | CM-08 | TAMAM | frontend/index.html, frontend/prova.css, frontend/app.js, frontend/js/{camera,natural,vad_stt}.js ve README.md güncellendi. Kamera bağlantı düğmesine basıldıktan ve mikrofon izni alındıktan sonra açılır. Önizleme isteğe bağlıdır. GPT-Live bağlantısına yalnızca mikrofon sesi eklenir.
- tests/camera.mjs dahil altı tests/*.mjs, değişen dört JS dosyasında node --check ve git diff --check geçti. .venv\Scripts\python -m pytest -q --tb=short tests/test_natural_interview.py tests/test_liveavatar_integration.py tests/test_usability_audit.py ile 21 test geçti.
- Edge yapay kamera ve mikrofon ile varsayılan açılış, tercihle kapalı başlama, izin reddi ve yeniden deneme, sesin sürmesi, avatar yenileme ve kapanışta cihazların serbest kalmasını doğruladı. 8011 yeni dosyaları sunuyor. Fiziksel kamera ve gerçek görüşme ayrıca denenebilir.

2026-12-23 | CM-08 | DEVAM | Çalışan sunucu .env güncellemesinden önce başlamış. İstemcinin otomatik seçim etiketi de listenin ilk elemanına bağlı. Seçim, sunucunun varsayılanına ve kullanıcının açık seçimine göre doğrulanacak.

2026-12-23 | CM-08 | TAMAM | frontend/js/liveavatar.js, services/liveavatar_service.py, routers/avatar.py, tests/test_liveavatar_keys.py ve README.md güncellendi. Otomatik seçim sunucu ayarını izler. Karakter adı ve cinsiyeti seçilen kimliğin katalog kaydından alınır.
- .venv\Scripts\python -m pytest -q --tb=short tests/test_liveavatar_keys.py tests/test_liveavatar_integration.py tests/test_voice_matching_and_latency_fixes.py tests/test_natural_interview.py ile 39 test geçti. Ruff, node --check ve git diff --check geçti.
- Aktif bağlantı yokken 8011 yeniden başlatıldı. Sağlık kontrolü ve PostgreSQL başarılı. Gerçek katalogda ve Edge'de Bryan Tech Expert varsayılanı doğrulandı. Sahte başlatma ile manuel seçim ve ilk sayfada bulunmayan kimlik de doğrulandı. Kredili video yayını açılmadı.
