# ADR-0049: Eşleştirme kuyruğunda toplu karar ve atama; ilişki modelinin değişiklik setiyle yönetimi

- Durum: Kabul edildi
- Tarih: 30.11.2026
- Karar verenler: Mimari (S1.2; plan F1-29 ve F1-22)

## Bağlam

**Kuyruk.** Eşleştirme kuyruğunda karar kayıt kayıt veriliyordu. Gerçek kurulumda bir kaynak ilk kez bağlandığında aynı nedenle onlarca kayıt birden kuyruğa düşer. Örnek: yeni izleme aracı aynı ad kalıbıyla 40 sunucu bildirir. Bunları tek tek açmak yavaştır ve yorgun analist hata yapar. Toplu kararın kendisi de risklidir; tek gerekçeyle yüzlerce yanlış birleştirme yapılabilir. Ayrıca kuyrukta "bu kim tarafından bakılıyor?" bilgisi yoktu.

**İlişki modeli.** İzinli ilişki kuralları (ADR-0019) ve ilişki tiplerinin etki yönü (ADR-0030) yalnızca YAML dosyasıyla değişiyordu. Etki yönü önemlidir: etki analizi ve görev önceliği (taşıdığı hizmet, ADR-0046 P1.4) ona göre yürür. Kuralın kalkması ise var olan ilişkileri izinsiz yapar. Bunlar sınıf ve alan değişiklikleri gibi dört gözle ve etkisi görülerek değişmelidir (kural 6).

## Karar

### Toplu karar (F1-29)

1. **Tek kararın kuralları kayıt başına uygulanır, toplu karar daha sıkıdır.**
   - Birleştirme yalnızca inceleme kaydında yapılır. En iyi aday güçlü olmalı (olasılık ≥ %50) ve ikinci adaydan açıkça ayrılmalı (fark ≥ 0,2).
   - Birleştirme yasağı (K1.3) ve sınıf uyumsuzluğu kaydı atlar.
   - Kimliği yetersiz veya eşleşmeyen kayıt toplu birleştirilmez; tek tek bağlanır.
   - "Yeni CI" ve "Ertele" yalnızca inceleme kaydında; "Kaynakta düzeltilsin" yalnızca diğer türlerde verilir.
2. **Önce önizleme.** `POST /api/v1/match-queue/bulk-preview` yazmaz; kayıt başına sonuç, hedef CI ya da atlama nedeni döner.
3. **Uygulama.** `POST /api/v1/match-queue/bulk-decision`:
   - Aynı denetimi kilitli satırlarda yeniden yapar. Uygun kayıtlara karar yazar, atlananları nedeniyle döner. Hiçbiri uygun değilse 422 döner.
   - Gerekçe zorunludur (en az 10 karakter) ve her kayda yazılır.
   - Kayıtlar aynı toplu karar kimliğini (`decision_batch`) taşır. Denetim izinde kayıt başına `match_decision`, toplu iş için `match_bulk_decision` vardır.
   - Uzlaştırıcı kararları tek karar gibi uygular (kural 1). İstek başına en çok 200 kayıt; tekrar güvenlidir.
4. **Benzer kayıt.** Aynı tür, kaynak, sınıf ve aynı ilk neden. Arayüzde "Benzerlerini seç" bunları seçer, karar yine önizlemeden geçer.
5. **Atama.** `POST /api/v1/match-queue/assign`:
   - Kayıt kişiye, gruba veya ikisine birden atanır. "Bana ata" oturumdaki kişinin kaydına (Entra'da değişmez nesne kimliğiyle) yapılır. Kişi ve grup etkin olmalı.
   - Atama karar yetkisi vermez; karar yine Eşleştirme analisti rolündedir.
   - Size atananlar kuyrukta "Bana atananlar" süzgecinde ve "Size düşen işler"de görünür. Atama denetim izinde (`match_assign`) yer alır.
   - API yalnız atama ve karar sütunlarını yazabilir (göç 0048).

### İlişki modeli (F1-22)

6. **Dört yeni değişiklik seti işlemi.**
   - `add_relationship_type` ve `modify_relationship_type`: Türkçe ad ve etki yönü değişir. Tip adı ServiceNow anahtarıdır, değişmez.
   - `add_relation_rule` ve `remove_relation_rule`.
   - Aynı tipte ters yönlü kural varsa yeni kural reddedilir; denetim kalıtım üzerinden de yapılır (yön ebeveyn tanımlayıcının ağzından okunur).
7. **Etki, bugünkü ilişkilerle sayılır.**
   - Kural eklenir veya kalkarsa: kaç var olan ilişki izinli veya izinsiz olur (sınıf çifti başına, kural motoruyla eski ve yeni kurallar).
   - Etki yönü değişirse: kaç ilişkinin yönü değişir.
   - 50 ve üstü ilişki etkilenirse onaylayan gerekçe yazmak zorundadır.
   - Kalkan kuralın ilişkileri silinmez. Zorlama kipi "uyar" ise "izinli olmayan ilişki" bulgusu olur, "zorla" ise yeni gelen ilişki reddedilir.
8. **Doğrulama defteri.** Kuralların çoğu ServiceNow belgesiyle doğrulama defterinde kayıtlıdır (F0-07). Onaylı setle kaldırılan kuralın defter kaydı da düşer; kararın kaydı yayınlanan değişiklik setidir. Etki notu bunu söyler.
9. **Geri alma (K1.4).** Kural ekleme ve kaldırma birbirinin tersidir; etki yönü değişikliği önceki değere döner. Tip eklemenin tersi yoktur: tip ServiceNow anahtarıdır, ilişkiler ona bağlanır. Böyle bir set Git'te geri alınır.
10. **Arayüz.** Veri modeli → İlişki kuralları'nda "Kural ekle…", "Kaldır…", tipte "Değiştir…", "İlişki tipi ekle…" vardır. Akış kural merkeziyle aynıdır: Etkiyi gör → Taslak oluştur → onay → yayın. Gelişmiş şema formunda bu işlemler yer almaz.

## Sonuçlar

- Kuyruk yükü gruplar hâlinde, güvenli olanlar birlikte, belirsizler tek tek çözülür. Toplu karar insan kararıdır ve her kaydı ayrı denetimden geçer.
- İlişki modeli de sınıf ve alanlar gibi yönetilir: dört göz, etki, dosya ile yayın, geri alma.
- Sınırlar:
  - Atanana bildirim (e-posta/Teams) gitmez; yalnızca "Size düşen işler"de görünür. Bildirim türü eklenebilir (F1-15 kapsamı).
  - Zorlama kipinin değişmesi (kapalı/uyar/zorla) panelden yapılmaz, dosyayla değişir.
  - Toplu kararda adaylar her kaydın kendi en iyi adayıdır; "hepsini şu CI'a birleştir" yoktur (bilinçli: farklı kayıtları tek CI'a toplamak mükerrer ayıklama işidir, ayırma ile geri alınır).
  - Etki yönü değişikliği dağıtımda etki analizine yansır. Açık görevlerin önceliği bir sonraki öncelik hesabında güncellenir.
