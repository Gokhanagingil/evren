# Sistemin sağlığını izlemek

[Sistem Durumu](#/sistem-durumu) sayfası Evren'in bütün parçalarını tek ekranda gösterir. Platform operatörü, Veri sorumlusu ve Denetçi görür.

## Durumları okumak

- **Çalışıyor:** sorun yok.
- **Dikkat:** çalışıyor ama ilgilenilmesi gereken bir şey var; kutudaki not ne yapılacağını söyler.
- **Sorun var:** bir parça çalışmıyor veya veri akmıyor.
- **Bu kurulumda yok:** o parça bu ortamda kurulu değil veya hiç başlatılmadı. Bu parçalar kart olarak değil, sayıların altında tek satırda listelenir; satıra tıklayınca her birinin neden yok sayıldığı açılır.

## Sık görülen durumlar

- **Uzlaştırıcı yanıt vermiyor:** elle yapılan değişiklikler ve kuyruk kararları uygulanmaz, sırada bekler; Ana sayfada "İnsan kararları henüz uygulanmadı" uyarısı görünür. Servisi yeniden başlatın.
- **Kafka'ya ulaşılamıyor:** kaynaklardan veri alınamaz. Ağ ve Kafka kümesini denetleyin.
- **Dizin geride:** arama eski sonuç gösterebilir. Dizinleyiciyi denetleyin; gerekirse tam yeniden dizinleme yapın.
- **Devre kesici açık:** bir kaynağın son çalışması eksik veya şüpheli. O çalışmada yıkıcı işlem yapılmadı; [kaynağı](#/kaynaklar) inceleyin.
- **Yedek eskidi veya tatbikat başarısız:** "Yedekleme ve kurtarma" kutusu son yedeği, WAL arşivini ve son geri yükleme tatbikatını gösterir. Başarısız tatbikatta hangi denetimin geçmediği yazar. Veritabanı yöneticisiyle yedek aracının günlüğüne bakın.
- **Gelecek ayın bölümü yok:** "Değişim geçmişi ve saklama" kutusu bölümleri, çevrimiçi geçmişin başladığı tarihi ve saklama sürelerini gösterir. Bölümleri görev çalışanı saatte bir açar; çalışmıyorsa başlatın.
- **Entegrasyon kapıları kapalı:** başka bir uygulama (GRC Platformu, kurum MCP uygulaması, self-service) Evren'e belirteçle bağlanamıyorsa önce bu kutuya bakın. Kapı yalnız kurulumda adıyla kaydedilmiş uygulamaya açılır; kayıtsız uygulamanın denemesi denetim izinde "Entegrasyon kapısı reddi" olarak görünür. Kaydı kurulum ekibi yapar.
- **Etkin örnek yok:** görev çalışanı ve ServiceNow replikası aynı anda tek örnekle çalışır, diğerleri bekler. Hepsi bekliyorsa eski bir bağlantı kilidi tutuyordur.

Bu durumlar için Evren kendiliğinden **uyarı** açar ve ilgili rollere bildirir: [Bildirimler ve uyarılar](kilavuz:bildirimler).

## Teknik ayrıntı

- [Operasyon ve ölçek](belge:12-operasyon-ve-olcek)
- [Sistem durumu (karar kaydı)](belge:adr/0032-sistem-durumu)
- [Yedekleme ve kurtarma (karar kaydı)](belge:adr/0057-yedekleme-kurtarma-ve-yuksek-erisilebilirlik)
- [Değişim geçmişinin saklanması (karar kaydı)](belge:adr/0058-degisim-gecmisi-saklama-ve-arsiv)
- [Entegrasyon kapıları ve son güvenlik gözden geçirmesi (karar kaydı)](belge:adr/0097-son-guvenlik-gozden-gecirmesi-ve-entegrasyon-kapilari)
