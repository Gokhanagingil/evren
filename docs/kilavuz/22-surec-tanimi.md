# Süreç tanımı

**Devredildi (ADR-0095).** Süreç tanımı ITSM uygulamasının işidir; bu sayfa Evren'de kapalıdır. Aşağıdaki anlatım başvuru içindir.

[Süreç tanımı](#/surec-tanimi) sayfası (Yönetim) her kayıt türünün sürecini gösterir:

- **Durumlar ve kurallar:** her durumda kaç açık kayıt olduğu, duruma girerken hangi alanların zorunlu olduğu ve durumun iş süresine etkisi (saat işler, durur, tamamlanır, iptal olur);
- **Durum geçişleri:** her durumdan elle geçilebilen durumlar ve özel geçişler (onaylar tamamlanınca, türe göre, yeniden açma);
- **Form:** bölümler ve alanların sırası.

Şema tasarımcısı **Düzenle…** ile değiştirir. **Etkiyi gör** açık kayıtlara etkisini gösterir ve hiçbir şey kaydetmez. Prova şunları sayar: geçişi kalkan kayıtlar, yeni zorunlu alanı boş olan kayıtlar, iş süresi etkisi değişen kayıtlar. **Taslak oluştur** değişiklik seti açar. Seti başka biri onaylar ve yayınlar; değişiklik dağıtımla yürürlüğe girer ve her kaydın bir sonraki güncellemesinde uygulanır.

Güvenlik için bazı değişiklikler kabul edilmez:

- açık bir durumdan hiç geçiş bırakmamak (o durumdaki kayıtlar mahsur kalırdı);
- zorunlu alanı formdan çıkarmak;
- onay akışını bozmak.

Durum eklenip kaldırılamaz. Geri almak için Şema'da yayınlanmış seti açın ve **Geri al**'a basın; geri alma da taslak olarak açılır ve onaylanır.

## Teknik ayrıntı

- [Süreç tanımının panelden düzenlenmesi (karar kaydı)](belge:adr/0081-surec-tanimi-panelden)
- [Süreç uygulaması: form ve durum geçişleri (karar kaydı)](belge:adr/0078-surec-uygulamasi-form-ve-gecisler)
