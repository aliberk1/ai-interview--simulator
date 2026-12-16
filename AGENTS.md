# Proje ajanlarının çalışma düzeni

Kullanıcının güncel isteği önceliklidir. Canlı görüşme geliştirme veya “sıradaki göreve devam et” isteğinde [canlı mülakat planını](LIVE_INTERVIEW.md) aç. Başka bir iş, inceleme veya soru için kendiliğinden bu sırayı başlatma.

1. git status --short ile çalışma alanını incele. Kullanıcının değişikliklerini koru. TASKS.md ve CONTRIBUTING.md içindeki ilgili bağımlılıkları ve ekip kurallarını kontrol et. CM kodları yerel iş adımlarıdır. GitHub görev durumlarını değiştirme veya kullanıcı yetkisi olmadan dışarıya mesaj gönderme.
2. LIVE_INTERVIEW.md tek ilerleme kaynağıdır. Önce devam eden adımı ve son günlük kaydını oku. Ardından numara sırasındaki ilk bitmemiş adımı seç. Başka birinin aktif çalışmasını devralma. Engeli yeniden kontrol et ve çözebiliyorsan çöz.
3. İlgili kodu ve testleri incele. Mevcut davranışı doğrula, eksikleri belirle. Aynı işlev için ikinci bir sistem kurma. Görev satırını DEVAM olarak güncelle ve günlüğe başlangıç kaydı ekle.
4. Geliştirme istendiğinde plan yazmakla kalma. Değişikliği uygula, ilgili testleri ekle veya güncelle ve çalıştır. Model yanıtlarını testlerde sabitle. Gerçek aday verilerini ve sırları belgelere yazma.
5. Kabul ölçütü ve ilgili regresyon testleri geçince satırı TAMAM yap ve kutuyu işaretle. Günlüğe değişen dosyaları, komutları, sonuçları ve sıradaki işi yaz. Önceden çalışan özellikler de kanıtla kapanır. Test çalışmadıysa tamamlandı deme.
6. Kesinti halinde DEVAM durumunda tam kaldığın noktayı yaz. Gerçek engelde ENGEL durumunu, nedeni ve çözüm adımını kaydet. Bağımsız işleri sürdürebilirsin. Önkoşulu eksik olan adımı tamamlandı sayma.
7. Kullanıcının istediği kapsam bitene kadar sırayla ilerle. Tek görev istendiyse onunla sınırla. Son yanıtta tamamlanan kodları, doğrulamayı ve açık kalan işleri bildir.

PDF ürün vizyonunu açıklar. Güncel sıra ve kabul ölçütleri LIVE_INTERVIEW.md içindedir. ROADMAP.md geçmiş çalışmaları gösterir.
