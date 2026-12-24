# Prova kurumsal işe alım sistemi geliştirme planı

**İnceleme sürümü** `1f861c0`

**Tarih** 24 Aralık 2026

**Durum** Ürün ve mühendislik önerisi

Prova’nın müşterisi, kendi pozisyonları için aday değerlendiren şirkettir. İK ekibi pozisyonu ve değerlendirme ölçütlerini tanımlar. Aday davetle görüşmeye katılır. Prova, her denemenin sonucunu doğru şirketin yetkili ekibine ulaştırır. Teknik ekip bulguları inceler, işe alım yetkilisi gerekçeli kararını kaydeder. Hedef üründe serbest deneme ekranı yalnızca ürün geliştirme ve kalite kontrolünde kullanılacak.

**İlk teslim hedefi** Bir başvuruda iki ayrı görüşme yapıldığında İK her ikisinin sonucunu görebilmeli, raporlardaki her yorumu kaynak yanıta kadar izleyebilmeli ve hangi rapor sürümüne dayanarak karar verdiğini kaydedebilmelidir. Şirket dışına veya yanlış alıcıya veri gitmemelidir.

## 1. Kod incelemesinde bulunan eksikler

| Öncelik | Bugünkü davranış ve kanıt | İşe alım sürecindeki sonuç |
|---|---|---|
| P0 | [Oturum başlangıcı](routers/sessions.py#L88) daveti değerlendirme moduna alıyor. [Canlı rapor](services/evaluation_service.py#L1137) sonuç alanına “Prova geri bildirimi” yazıyor. [Türkçe çıktı](services/evaluation_service.py#L1180) simülasyon metnini ekliyor. | İK, kurumsal görüşmede bile aday odaklı bir çıktı görebiliyor. Raporun amacı görüşme modundan bağımsız olarak sunucuda belirlenmeli. |
| P0 | [Başvuru](db/models.py#L390) tek bir oturuma işaret ediyor. [Yeniden davet](services/job_service.py#L1188) mevcut oturum kimliğini kullanabiliyor. [Başlatma kontrolü](routers/sessions.py#L188) başlamış veya bitmiş davete 409 döndürebiliyor. | Bağlantıyı yeniden göndermek ile ikinci bir değerlendirme başlatmak ayrı işlemler olarak yönetilmiyor. Başvuruya bağlı sıralı deneme geçmişi gerekiyor. |
| P0 | [WebSocket kapanışı](routers/ws_interview.py#L97) `panel_only=True` kullanıyor. [Tamamlama servisi](services/notification_service.py#L1645) bu yolda bildirim sayısını sıfır döndürüyor. [HTTP üzerinden rapor üretimi](routers/analytics.py#L88) ise İK bildirimlerini tetikleyebiliyor. | Sesli mülakatın sona ermesi, alıcıya haber verildiğini göstermiyor. Sonradan rapor üretmek de ayrı bir bildirim tetikleyebiliyor. |
| P0 | [Kalıcı yazma](services/notification_service.py#L1613) hatası bazı yollarda yalnızca günlüğe düşüyor. [Kapanış mesajı](routers/ws_interview.py#L113) rapor ve kurum bilgisiyle panel durumunu belirliyor. [Arayüz](frontend/js/ws.js#L168) teslim ifadesi kullanıyor. | Panelden okunabilirlik doğrulanmadan adaya teslim mesajı gösterme riski var. Raporun oluşması, panelde yayımlanması, bildirimi ve okunması ayrı olaylar olmalı. |
| P0 | [Kanal bildirimleri](services/notification_service.py#L1137) kural ve alıcı ayarlarına bağlı. Teslimat listesi boş değilse, başarısız kayıtlar da varken, oturum bellek içindeki `_notified_sessions` kümesine girebiliyor. | Aynı sunucuda eksik teslimatı atlama, yeniden başlatmada yinelenen gönderim riski var. Başarı her alıcı ve kanal için ayrı izlenmeli. |
| P0 | [Canlı puanlama](services/evaluation_service.py#L1141) en az iki kaynak yanıt ve iki ağırlıklı puan arıyor. [HTML raporu](services/analytics_service.py#L407) ölçülmeyen alanları ve alıntıları gösteriyor. [Standart değerlendirmede](services/evaluation_service.py#L544) ayrıca duygu ve özgüven gibi alanlar bulunuyor. | İki yanıt koşulu, işin kritik gereklerinin değerlendirildiğini kanıtlamaz. Yalnız işe ilişkin bulgular gösterilmeli. Teknik kesinti ve eksik ölçüm aday aleyhine yorumlanmamalı. |
| P1 | [Ekip yorumu ve insan değerlendirmesi](services/review_service.py), [aday aşaması ve karar e-postası](routers/applications.py) var. [Dış sistem olayı](services/webhook_service.py#L18) listesinde `report.ready` ve `interview.completed` tanımlı. Uygulama akışında doğrudan gönderim çağrısı [kısa listeye alma](routers/applications.py#L176) için bulundu. | İnsan değerlendirmesi oturum kimliğiyle güncellendiğinden iki uzmanın bağımsız kararlarını saklamak için [mevcut yapıyı](services/review_service.py#L186) genişletmek gerekiyor. Rapor sürümü, uzman görüşleri ve başvuru kararı arasında izlenebilir bağlantı ile gerçek kapanıştan ATS’ye uçtan uca teslim henüz doğrulanmadı. |

P0, gerçek adaylı pilot öncesindeki zorunlu işleri gösterir. P1, kurumsal yaygınlaştırma öncesi işleri gösterir. Önceki görev panosundaki durum etiketleri yerine bu sürümdeki kod ve testler esas alındı.

## 2. Hedef iş akışı ve yetkiler

1. **İK sorumlusu** şirket çalışma alanında ilanı açar. Yetkili teknik değerlendiricileri, soruları, dili, süreyi ve deneme hakkını seçer. Her ilanın en az bir aktif rapor sorumlusu olur.
2. **Teknik sorumlu** kritik yetkinlikleri ve beklenen davranış örneklerini onaylar. Görüşme başlayınca ölçüt sürümü sabitlenir. Aday, davet bağlantısından rolü veya ölçütleri değiştiremez.
3. **Aday** davet üzerinden kimlik ve cihaz kontrolünü tamamlar. Veri işleme bilgilerini görür. Görüşmeye katılır. Kesintide aynı denemeye döner. Kurum içi puan, ekip notu veya karar taslağı aday ekranında ve aday API yanıtında görünmez.
4. **Sistem** her başlayan deneme için bir sonuç kaydı oluşturur. Tamamlananları değerlendirir. Yarım kalan veya teknik hatalı denemeleri, neden ve toparlama seçeneğiyle İK’ya bildirir. Hiç açılmayan davet ayrı bir davet durumu olarak izlenir.
5. **İK ve teknik ekip** başvuru kartında tüm denemeleri kronolojik görür. Önceki rapor korunur. Aynı pozisyon ve ölçüt sürümündeki adaylar karşılaştırılabilir. Hangi denemenin karara esas alınacağını ekip gerekçesiyle seçer. En yüksek puanı otomatik seçme veya geçmişi silme yoktur.
6. **Yetkili karar sahibi** ilerletme, ek görüşme, teklif ya da ret kararını kanıt ve gerekçeyle onaylar. Adaya gidecek sonuç mesajı ayrı bir onaydan geçer. Otomatik puan veya kanal bildirimi başvuru aşamasını tek başına değiştirmez.

## 3. İK karar raporunun asgari içeriği

**İlk sayfa** hangi pozisyonun değerlendirildiğini, adayın hangi kritik gereklilikleri gösterdiğini, hangi noktaların belirsiz kaldığını ve karar için hangi ek incelemenin gerektiğini tek bakışta anlatmalı. İK özeti ve teknik ayrıntılar aynı kanıt kayıtlarından üretilmeli.

| Bölüm | Zorunlu içerik |
|---|---|
| Başlık ve bağlam | Kurum, ilan, başvuru, aday kodu, deneme sıra numarası, tarih, süre, dil, oturum sonucu, rapor ve ölçüt sürümü |
| Karar özeti | Karşılanan kritik ölçütler, önemli eksikler, eksik verinin nedeni, önerilen sonraki işlem ve gerekçesi. İnsan kararı ve işlem sahibi ayrı alanlarda. |
| Her yetkinlik | İş gereği, ağırlığı, beklenen davranış, adayın birebir alıntısı, soru ve yanıt numarası, mevcutsa zaman damgası, yorum ve karşı kanıt. Alıntıdan transkripte geçiş. |
| Kapsam ve belirsizlik | Toplam ve ölçülen kritik gereklilik sayısı. Sorulmamış konu, belirsiz yanıt, çelişkili ifade ve teknik aksaklık ayrı etiketler alır. Özgeçmiş iddiası ile görüşmede gösterilen beceri ayrı tutulur. |
| Teknik inceleme | Doğrulama sorusu, beklenen gözlenebilir yanıt, görev veya test çıktısı varsa kaynağı. Beyan ile bağımsız doğrulama ayrımı. |
| İnsan kararı | Yetkili, gerekçe, dayanak olan ölçüt ve deneme, rapor sürümü, tarih. Görüş ayrılıkları ve sonradan yapılan düzeltmeler geçmişte saklanır. |

### Önerilen yorumlama kuralları

- Her ölçüt için **karşılıyor**, **kısmen karşılıyor**, **karşılamıyor** veya **ölçülemedi** durumlarından biri seçilir. İlk üçü için gözlenebilir kanıt gerekir. “Karşılamıyor” ancak somut yanıt önceden tanımlı gerekle çelişiyorsa kullanılabilir. Eksik soru veya ses kaybı sıfır puan sayılmaz.
- Kritik bir ölçüt eksikse genel puan yayımlanmaz. Rapor eksik ölçütü ve ek soruyu gösterir. Model yanıtı yoksa inceleme bekleyen durum raporu çıkar. Yerel yedek tahmin, nihai işe alım değerlendirmesi sayılmaz.
- Aynı iddia aynı bağlamda hem güçlü yön hem eksik olarak yazılamaz. Kaynak yanıtta bulunmayan alıntı, hesapla uyuşmayan özet veya çelişkili karar gerekçesi yayını durdurur. İK, inceleme bekleyen kaydı yine görür.
- Yüz, ses tonu, aksan, göz teması, duygu, kişilik ve kamera kullanımından işe uygunluk sonucu çıkarılmaz. Teknik aksaklık veya gözetim uyarısı ayrı bir inceleme konusudur. Bunlar başarı puanını değiştirmez.
- Geçiş notu ve ağırlıklar kuruma ve pozisyona göre önceden onaylanır. Gerekçesiz otomatik işe alım veya eleme yoktur. İtiraz ve düzeltmeler yeni sürüm açar.

### Örnek şirket raporu

**Başvuru A-017, Gömülü Yazılım Mühendisi, deneme 2, rapor 1.** Kurgusal örnektir. İlk görüşme mikrofon kesintisiyle sonuçlandı. İK yeni denemeye izin verdi. Deneme 1’in durum raporu saklandı.

**İK özeti.** Aday veri kaybına yönelik kendi müdahalesini açıkladı. Test koşullarını kısmen anlattı. Kritik bellek sınırını ele almadık. Kalıcı çözümün yeterliliği açık kaldığı için teknik ekibin kısa bir doğrulama görüşmesi yapmasını öneriyoruz. Üç kritik ölçütten ikisinde kanıt var. Genel puan beklemede.

| İş gereği | Kaynak ve bulgu | Durum ve yorum |
|---|---|---|
| Hata kaynağını ve kişisel müdahaleyi açıklama | Yanıt 2. “Veri tamponu doluyordu. Okuma işlemini ayrı bir göreve taşıdım.” | Karşılıyor. Aday sorun ile kendi değişikliğini ilişkilendirdi. |
| Tekrarlanabilir test tasarlama | Yanıt 3. “Aynı yük altında bir dakika boyunca kaybolan paketleri saydım. Kayıp sayısı 40’tan 5’e düştü.” | Kısmen karşılıyor. Süre ve sayı var. Tekrar sayısı ve farklı yük sonuçları belirsiz. Sayılar adayın beyanı. |
| Bellek sınırı altında davranış | Görüşmede soru yok. | Ölçülemedi. Adayın eksikliği olarak kaydedilemez. |

**Komisyonun sonraki sorusu.** “Bellek sınırı sabitken veri akışı iki katına çıkarsa tampon taşmasını nasıl sınarsınız?” Beklenen kanıt, kapasite hesabı ve sınır koşulunu tekrarlayan bir testtir.

**İnsan kararı.** Bekliyor. Teknik değerlendirici bulguları onayladıktan sonra işe alım sorumlusu kararını ve dayanaklarını kaydeder. Bu örnekte bir işe alım sonucu üretilmemiştir.

## 4. Her denemenin şirkete teslimi

**Kayıt ilişkisi.** Mevcut şirket, ilan, başvuru ve oturum modellerini koruyun. Başvurunun altına sıra numaralı deneme kayıtları, her denemenin altına değiştirilemeyen rapor sürümleri ekleyin. Bir başvuruda birden çok deneme, bir denemede birden çok rapor sürümü olabilir. Şirket kimliği her sorguda sunucudaki oturum yetkisiyle doğrulanır.

| Olay | Şirketin göreceği kayıt | Tekrar kuralı |
|---|---|---|
| Daveti yeniden gönderme veya bağlantıyı yenileme | Aynı deneme ve kaldığı yer | Yeni hak tüketmez, ikinci rapor üretmez. |
| İK onaylı yeni deneme | Yeni sıra numarası ve yeni oturum | Önceki raporları ve kararları korur. Eşzamanlı talepler tek yeni kayıt oluşturur. |
| Tamamlanma | Sürümlü değerlendirme veya kanıt yetersizliği raporu | Aynı kapanış tekrar gelirse mevcut sonucu döndürür. |
| Terk, süre aşımı, kalıcı teknik hata | Süre, kapsanan sorular, kesinti nedeni ve önerilen işlem | Eksik yanıtları başarısızlık saymaz. Geçici kopmada önce geri dönüş süresini bekler. |
| Model veya veritabanı hatası | İşleme hatası, yeniden deneme ve operasyon uyarısı | Kalıcı kayıt yoksa teslim mesajı vermez. Kurtarma işi sonuçsuz kalan oturumları tarar. |
| İnsan düzeltmesi veya yeniden hesaplama | Aynı denemede yeni rapor sürümü, önceki sürüme bağlantı ve değişiklik nedeni | Yeni aday denemesi açmaz. Eski kararı yeniden incelemeye işaretler. |

**Teslim sözleşmesi**

1. Kurumsal görüşmenin kapanışı tek bir servis üzerinden ilerler. Aynı veritabanı işlemi rapor sürümünü, yetkili kurumun gelen kutusu kaydını ve gönderilecek olayları kaydeder. Her deneme için kurum içi teslim zorunludur. Adayın serbest test oturumları bu kuyruğa giremez.
2. Yetkili İK paneli kaydı okuyabildiğinde durum **yayımlandı** olur. Her sorumlu için okundu ve incelendi zamanları ayrı tutulur. E-posta alıcısı yoksa şirket yöneticisine panel uyarısı açılır. Düşük puan veya boş skor hiçbir sonucu gizleyemez.
3. Gönderim işçisi şirket ayarına göre e-posta, Teams, Slack veya aday takip sistemine (ATS) bildirim yollar. Mesajdaki bağlantı oturum açmayı ve ilgili ilana erişim yetkisini gerektirir. Mesaja açık özgeçmiş, transkript, puan veya hassas veri eklenmez. Alıcı listesini kurum yapılandırır.
4. Her kanal için kurum, deneme, rapor sürümü, olay, kanal ve alıcı birleşimi benzersizdir. Başarı, geçici hata, kalıcı hata, son deneme zamanı ve sağlayıcı işlem kimliği saklanır. Başarısız gönderimi artan aralıklarla yeniden deneyin. Sonuç belirsizse sağlayıcı kaydıyla uzlaştırın. E-posta sağlayıcısının kabulü, İK’nın okuduğu anlamına gelmez.
5. Kalıcı hatada sorumluya panel görevi açın. Başarılı kanalları tekrar çalıştırmadan sorunlu kanalı elle yeniden denemeye izin verin. Uygulama yeniden başlatıldığında bekleyen işler kaybolmamalı. Raporu okumak, indirmek veya görüntülemek gönderim başlatmamalı.
6. Adayın göreceği son mesaj yalnızca kendi oturum durumunu bildirir. Kurum içi raporun içeriği, puanı veya inceleme listesi aday istemcisine gönderilmez. Dış paylaşım varsayılan olarak kapalıdır. İstisnalar süre, kapsam, iptal ve erişim kaydı gerektirir.

## 5. Geliştirme sırası ve kabul ölçütleri

Bunlar yeni plan maddeleridir. GitHub görevlerinin durumlarını değiştirmez. Ekip mevcut servisleri ve testleri genişletir.

| İş | Sorumlu ve bağımlılık | Bitti sayılması için |
|---|---|---|
| [ ] K01 – P0 – Kurum akışı | Ürün, ön yüz, kimlik. T-07 ve P-01 | Kurum girişi ilan ve aday listesiyle başlar. Davetli sadece kendi oturumuna katılır. Ana sayfadaki serbest deneme üretimde kapalıdır. Kurum, ilan, süre ve ölçütleri sunucu doğrular. |
| [ ] K02 – P0 – Deneme geçmişi | Arka uç ve veri. K01, P-04, P-05 | Aynı başvuruya iki ayrı oturum açılır. İlk rapor değişmez. Yeniden bağlantı deneme sayısını artırmaz. Mevcut oturumlar ilişki kesin olduğunda taşınır. Belirsiz kayıtlar elle incelenir. |
| [ ] K03 – P0 – İlan ölçütleri | Teknik komisyon ve ürün. K01, soru bankası | Her kritik ölçütün kabul örneği, ağırlığı ve sürümü kayıtlıdır. Eksik ölçüt için takip sorusu sorulur veya neden sorulamadığı yazılır. Aday metni ölçütleri değiştiremez. |
| [ ] K04 – P0 – Karar raporu | Değerlendirme ekibi. K02 ve K03 | Bölüm 3’teki üç durum otomatik örnekle doğrulanır. Alıntılar kaynakla eşleşir. Eksik kritik kanıtta puan yoktur. Türkçe ve İngilizce panel, JSON, HTML ve Markdown aynı sonuca ulaşır. |
| [ ] K05 – P0 – Kalıcı teslim | Arka uç. K02, K04, P-07 | Otomatik, elle ve süre sonu kapanışları tek teslim yoluna girer. Her kapanmış deneme için bir sonuç görünür. Çifte kapanış, servis yeniden başlatma, alıcısız kurum ve kısmi kanal hatası testleri geçer. |
| [ ] K06 – P0 – İK gelen kutusu | Ön yüz ve yetkilendirme. K05 ve P-09 | İlan, deneme, durum, sorumlu ve okunma filtresi çalışır. Yetkisiz kurum, aynı kurumdaki yetkisiz kişi ve aday rapora API, çıktı veya bağlantıyla erişemez. |
| [ ] K07 – P0 – İnsan kararı | İK ve teknik ekip. K04, K06, P-08 ve P-09 | İki değerlendiricinin bağımsız görüşü korunur. Yetkili kişinin açıklaması ve rapor sürümü olmadan nihai karar kaydedilemez. Aday e-postası ayrıca onaylanır. |
| [ ] K08 – P0 – Kurum kabulü | Bilgi güvenliği, hukuk ve operasyon. K01 ile paralel | Veri envanteri, dış servisler, erişim, saklama ve silme politikası kurumla onaylanır. Silme testi rapor, türev, bağlantı, kuyruk ve arşiv politikasını kapsar. Onay yoksa yalnızca kurgusal veri kullanılır. |
| [ ] K09 – P1 – ATS aktarımı | Entegrasyon. K05, K07 ve P-12 | Gerçek kapanıştan test alıcısına olay ulaşır. Aynı olay iki kez işlense de tek başvuru güncellenir. Eski rapor sürümü yeni kararın üzerine yazamaz. |
| [ ] K10 – P1 – Karşılaştırma | Ürün analitiği. K06 ve K07 | Sadece aynı rol ve ölçüt sürümündeki kayıtlar karşılaştırılır. Ölçülmeyen alanlar ortalamaya girmez. Birden çok deneme aday sayısını şişirmez. |

### İlk uçtan uca kabul senaryosu

İki kurgusal kurum ve aynı isimle iki başvuru oluşturun. A kurumunda ilk denemeyi bağlantı arızasıyla sonlandırın. İK’nın durum raporunu gördüğünü doğrulayın. İkinci denemeyi yeni davetle tamamlayın. Kapanış olayını iki kez gönderin. E-postayı geçici olarak başarısız, Teams’i başarılı kılın. Uygulamayı yeniden başlatın. Yalnız e-posta yeniden denensin. A kurumunda iki deneme, iki sonuç ve ikinci rapora bağlı tek karar görünmeli. B kurumu ve aday hiçbir iç rapora erişememeli. İkinci raporu yeniden üretin. Deneme sayısı iki kalmalı, rapor geçmişine bir sürüm eklenmeli.

### Mevcut doğrulama

24 Aralık 2026 tarihinde aşağıdaki seçili regresyon testlerinden **49’u geçti**. Bunlar mevcut parçaları doğrular. Yukarıdaki yeni kabul senaryosu ve canlı sağlayıcı teslim performansı ayrıca sınanmalıdır.

```powershell
.venv\Scripts\python -m pytest -q tests/test_auth_and_invites.py tests/test_jobs_and_bulk_import.py tests/test_natural_interview.py tests/test_evaluation_report.py tests/test_question_bank.py tests/test_notifications.py tests/test_turn_completion.py tests/test_team_reviews_and_share.py tests/test_usage_and_webhooks.py tests/test_ats_pipeline.py tests/test_proctoring_and_audit.py
```

## 6. Pazar, rakipler ve doğrulanacak fark

**İlk müşteri profili.** Aynı teknik pozisyon için çok sayıda görüşme planlayan, İK ve teknik komisyondan ayrı görüş alan şirketler. Alıcı İK yöneticisi, günlük kullanıcı işe alım uzmanı, teknik değerlendirici bölüm mühendisi, kurumsal geçişin paydaşları bilgi güvenliği ve BT ekipleridir. Bugünkü alternatiflerden biri de mevcut ATS, görüntülü görüşme ve elle tutulan komisyon notlarıdır.

[SHRM’in 8 Nisan 2026 tarihli araştırma özeti](https://www.shrm.org/in/topics-tools/news/ai-hr-2026-from-hype-to-measured-human-centered-impact) 1.908 İK profesyonelinin verisine dayanıyor. Araştırmadaki kurumların %27’si yetenek kazanımında yapay zekâ kullandığını bildiriyor. Bu oran Türkiye pazarı, yapay zekâ mülakatlarının payı veya satın alma eğilimi olarak yorumlanamaz.

| Rakip ve birincil kaynak | Üreticinin açıkladığı özellik | Prova açısından çıkarım |
|---|---|---|
| [HRPeak](https://www.hrpeak.com/yapay-zeka-destekli-video-mulakat/) | Video yanıtlarının analizi ve aday bazında otomatik rapor | Rapor üretmek tek başına ayırt edici olmaz. İK’nın kaynak yanıta erişme süresini ölçelim. |
| [AwatarHR](https://awatarhr.com/yapay-zeka-mulakat/) | Sesli ve görüntülü görüşme, yanıta bağlı takip ve soru bazında puanlama | Türkçe ses veya avatarı benzersiz özellik olarak sunmayalım. Teknik takip sorularının kalitesini sınayalım. |
| [HireVue](https://www.hirevue.com/solutions/ai-interviewer) | Nitelik ve beceri soruları, özelleştirilebilir puanlama, insan incelemesi | Yetkili incelemesi ve ölçüt yönetimi kurumsal ürün beklentisidir. |
| [HackerRank Chakra](https://www.hackerrank.com/blog/how-chakra-scores-an-interview/) | Görüşme planı, canlı sorular, transkriptle ilişkilendirilmiş değerlendirme ve ölçülemeyen maddeler | Kanıta dayalı puanlama da pazarda var. Her denemeden gerekçeli komisyon kararına kadar izlenebilirliği karşılaştıralım. |

**Konumlandırma önerisi.** Prova’nın hedefi, Türkçe teknik ön görüşmede her denemenin sonucunu aynı başvuru altında toplamak, kritik gerekliliklerin dayanaklarını göstermek ve yetkili komisyonun kararını doğru rapor sürümüne bağlamaktır. Bugün görüşme, kaynak alıntıları ve insan incelemesi için temel var. Çoklu deneme ve teslim takibi geliştirme kapsamındadır. Rakiplerde bu işlevlerin eksik olduğu veya Prova’nın daha ucuz olduğu kanıtlanmış değildir.

**Karşılaştırma yöntemi.** Her ürün ve mevcut manuel işleyiş için aynı kurgusal ilanı, aynı yanıtları, bir bağlantı kesintisini ve ikinci denemeyi kullanın. İki uzman aynı kontrol listesini bağımsız doldursun. Ölçümleri süre, kanıta erişim, kayıp deneme ve yetki hatası bazında karşılaştırın. Denenmeyen alanlara “doğrulanmadı” yazın. Fiyat karşılaştırması için aynı görüşme hacmi, dakika, yeniden deneme ve destek koşullarında yazılı teklif alın. Türkiye için kurum sayısı ve doğrulanmış sözleşme bedeli olmadan pazar büyüklüğü ilan etmeyin.

## 7. ASELSAN için önerilen pilot

Bir gömülü yazılım ilanı, 10 kurgusal başvuru ve her birinde iki deneme öneriyoruz. İlk denemelerden ikisini teknik kesintiyle bitirin. Diğer 18 görüşmeyi tamamlayın. İki teknik uzman aynı ölçütlerle bağımsız inceleme yapsın. Gerçek kurum verisi veya gerçek işe alım kararı kullanılmaz.

| Önerilen ölçüm | Başarı koşulu |
|---|---|
| Şirket paneline teslim | 20 deneme için doğru başvuruda 18 değerlendirme ve 2 kesinti raporu. Kayıp veya yinelenen kayıt yok. |
| Erişim ve kanıt | Yetkisiz erişim yok. Tüm yayımlanmış yetkinlik yorumları kaynak yanıtla eşleşir. Ölçülemeyen maddeler puanlanmaz. |
| Soru niteliği | Her uzman, takip sorularının en az %80’inin açık bir iş gereğini araştırdığını doğrular. Payda aynı denemelerdeki tüm takip sorularıdır. |
| İK iş yükü | Aynı 10 dosya için manuel inceleme ile Prova destekli incelemenin aktif sürelerini ayrı ölçün. Sıra etkisini azaltmak için uzmanların dosyaların yarısında önce manuel, diğer yarısında önce Prova ile başlamasını sağlayın. Başvuru başına ortanca dakika düşmeli, kritik kanıt eksikleri artmamalı. |
| Karar izi | 10 örnek kararın tamamı yetkili inceleyene, gerekçeye ve geçerli rapor sürümüne bağlanır. |

Bu eşikler pilot önerisidir. Yetki ihlali, kayıp deneme veya dayanaksız bir değerlendirme varsa pilotu durdurup hatayı yeniden üretin. Diğer hedefler karşılanmazsa ilgili akışı düzeltip aynı senaryoyu tekrar sınayın. Başarı, daha geniş değerlendirmeye geçme gerekçesidir. Küçük bir pilot işe alım geçerliliğini, aday grupları arasında eşit performansı veya kurumsal üretim onayını kanıtlamaz.
