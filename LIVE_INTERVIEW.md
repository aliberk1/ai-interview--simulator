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
- [ ] CM-11 | ENGEL | Uçtan uca kabul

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
