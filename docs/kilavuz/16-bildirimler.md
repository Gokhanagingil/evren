# Bildirimler ve uyarılar

**Bildirimler** üst çubuktaki zilde görünür: size, grubunuza ve rollerinize gelenler. Bir bildirime tıklayınca okundu sayılır ve ilgili ekran açılır.

Neler bildirilir:

- Size veya grubunuza görev atandı, son tarih yaklaşıyor, süresi geçti.
- Süresi geçen görev grubun yöneticisine (yoksa Konfigürasyon yöneticisine) iletilir.
- Süreç kaydının iş süresi dolmak üzere (atanana) ya da aşıldı (atanana ve gruba).
- Karar bekleyen onay politikadaki süreyi geçti (onaylayan gruba, bir kez).
- Platform uyarıları ilgili rollere gider.
- Emekliye ayırma adayı: Veri sorumlusuna günlük özet, CI sahibine bir kez.

**Uyarılar** [Sistem Durumu](#/sistem-durumu) sayfasındadır. Evren platformu sürekli izler: bir servis yanıt vermezse, veri akışı birikirse, bir kaynağın devre kesicisi açılırsa veya denetim izi mührü bozulursa uyarı açılır. Platform operatörü uyarıyı gerekçeyle onaylar; sorun düzelince uyarı kendiliğinden kapanır.

**E-posta ve Teams:** rol ve gruplara gelen bildirimler Sistem Durumu → Bildirimler bölümünden e-postaya veya Teams kanalına yönlendirilebilir. "Sınama bildirimi" ile kurulum denenir.

## Teknik ayrıntı

- [Uyarılar, bildirim merkezi ve metrikler](belge:adr/0040-gozlemlenebilirlik-ve-bildirimler)
- [Sistemin sağlığını izlemek](kilavuz:isletim)
