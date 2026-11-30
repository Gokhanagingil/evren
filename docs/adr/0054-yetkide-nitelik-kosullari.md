# ADR-0054: Yetkide nitelik koşulları (ABAC) — kayda göre izin, tek süzgeç, panelden koşul yönetimi

- Durum: Kabul edildi
- Tarih: 30.11.2026
- Karar verenler: Mimari (S1.6; plan F1-10'un kalanı)

## Bağlam

Yetki modeli baştan beri "RBAC + ABAC" olarak tanımlıydı (docs/07). İzin tablosunda koşul sütunu (`iam.permission.condition`) vardı ve tohumda bir örnek bulunuyordu: CI sahibi yalnızca destek grubu üyesi olduğu CI'ların yönetişim alanlarını düzenler. Koşulu değerlendiren kod yoktu. API koşullu izni güvenli varsayılanla hiç vermiyordu (ADR-0010, ADR-0034). Bu yüzden CI sahibi rolü fiilen salt okurdu.

Kurumun ihtiyacı satır düzeyindedir:

- "yalnızca kendi destek grubunun CI'larını düzenler";
- "yalnızca üretim dışı CI'lar";
- "yalnızca sorumlusu olduğu kayıtlar".

Aynı koşul her erişim yolunda geçerli olmalıdır: arayüz, REST API, MCP ve ServiceNow uyumlu Table API. Biri koşulu atlarsa koşul anlamsızlaşır. Koşulun kendisi de bir yetkidir: yanlış koşul yetkiyi genişletir. Bu yüzden koşulu kimin, nasıl değiştirdiği denetlenmelidir.

## Karar

### Koşul dili

1. **Küçük ve kapalı bir dil (`evren_core.abac`).** Koşul bir JSON nesnesidir. Serbest SQL veya ifade yoktur.
   - **Karşılaştırma:** `{"field": alan, "op": işlem, "value": değer}`.
   - **İşlemler:** `eq`, `ne`, `in`, `not_in`, `empty`, `not_empty`.
   - **Değer:** sabit, en çok 50 sabitlik liste ya da kişinin niteliği: `$user.sys_id`, `$user.groups` (yalnızca `in`/`not_in` ile), `$user.department`.
   - **Birleşim:** `all` / `any`; en çok 3 düzey ve 10 karşılaştırma.
2. **Alanlar yalnızca sözlükten** çözülür (`metadata_field_resolver`), değerler SQL parametresidir. Koşul, iznin göremediği hassasiyetteki bir alana dayanamaz: dayansaydı gizli değer süzgeç sonucundan sezilebilirdi (yan kanal).
3. **Güvenli varsayılan.**
   - Kişinin Evren'de kaydı yoksa veya nitelik bilinmiyorsa karşılaştırma sağlanmaz. Kayıt eşlemesi Entra'da yalnızca değişmez nesne kimliğiyle yapılır (ADR-0027).
   - Bozuk koşul izin vermez.
   - Boş alan "eşittir" ile eşleşmez; "eşit değildir" ve "şunlardan biri değildir" boş alanda sağlanır. Bu ServiceNow'daki `!=` anlamıdır.
4. **Kişinin grupları** iki kaynaktan gelir: ServiceNow grup üyelikleri (etkin gruplar) ve oturumdaki Entra gruplarının eşlendiği gruplar (`entra_group_id`). Entra'dan Graph eşitlemesi gelince aynı alan dolacak (U10).

### Uygulama: tek anlam, iki değerlendirici

5. **Kayda göre karar ve satır süzgeci aynı anlamı taşır.**
   - `evaluate` tek kaydın değerleriyle karar verir.
   - `compile_sql` liste için parametreli satır koşulu üretir.
   - İkisinin aynı CI'ları seçtiği PostgreSQL'de sınanır.
6. **`Grant` koşullu izni ret sayar.** Koşulsuz izin yoksa `allowed=False` döner ve koşulları taşır. Koşula duyarlı olmayan her uç bu yüzden koşullu izni ret sayar (güvenli varsayılan). Koşula duyarlı uçlar şunlardır:
   - **Liste, arama, Table API (tablo ve tekil kayıt):** tek satır süzgeci (`Ctx.read_filter`). Koşulsuz okunan alt sınıflar olduğu gibi, koşullu sınıflar kendi koşullarıyla görünür; reddedilen alt sınıf hiç görünmez. Alanlar koşullu izinlerin en dar hassasiyetiyle gösterilir.
   - **Ayrıntı (MCP `get_ci` dahil):** kayda göre karar (`Ctx.require_record`). İlişki, bağımlı ve başvuru listelerinde okunamayan komşunun adı gösterilmez.
   - **Table API `cmdb_rel_ci`:** ilişkinin iki ucu da okunabilmelidir.
   - **Arama dizini (OpenSearch)** koşulu bilmez. Koşullu okumada fazlası istenir ve sonuç kayıt kayıt süzülür. Sonuç sayısı istenenden az olabilir; bilinen sınırdır.
7. **Yazmada önce ve sonra.** Elle düzenleme bugünkü hâlde ve değişiklikten sonraki hâlde koşulu sağlamalıdır. Kişi CI'ı yetkisinin dışına taşıyamaz (ör. destek grubunu başka gruba çeviremez). Koşullu iznin alan listesi (`fields`) varsa yalnızca o alanlar yazılır. Ret, nedeniyle (`condition`, `condition_after`) denetim izine yazılır. Değer yine Manual kaynak kaydı olarak uzlaştırmadan geçer (kural 1).

### Panelden yönetim ve görevler ayrılığı

8. **Koşul "Kullanıcılar ve Roller → Roller ve yetkiler" sekmesinde yönetilir.**
   - Matris koşullu izni ayrı işaretle gösterir (◐). "Koşullu izinler" bölümü her koşulu Türkçe cümlesiyle verir.
   - Düzenleyici alan, işlem, seçim listesi ve kişi niteliği sunar; tek düzey birleşim (ve/veya) içerir. İç içe koşul gösterilir ama yalnızca API ile düzenlenir.
   - Kaydetmeden önce kişiye göre prova yapılabilir: koşulu sağlayan CI sayısı ve örnekler.
9. **Kurallar.**
   - Yalnızca Yetki yöneticisi değiştirir.
   - Yalnızca CI sınıflarındaki okuma ve düzenleme izinlerinin koşulu değişir.
   - Gerekçe zorunludur (en az 10 karakter).
   - **Koşul kaldırılamaz ve koşulsuz izne koşul eklenemez.** Bu yetkiyi genişletmenin ya da izni yeniden tanımlamanın kapısıdır; izin tanımı göçle değişir. Veritabanı tetikleyicisi de zorlar (göç 0053).
   - **Görevler ayrılığı:** kimse sahip olduğu rolün (kalıtılan dahil) koşulunu değiştiremez.
   - **Makine hesabı rollerinin izni panelden değişmez** (göç 0054; API ve tetikleyici). Önizlemede bulundu: tohumdaki sn-sync izninin koşulu (`$data_source`) istek bağlamıdır, CI niteliği değildir. Koşul dili onu tanımaz ve izin vermez. Ama panel onu düzenlenebilir gösteriyordu; geçerli bir koşul yazılsaydı makine hesabına API'den yazma yetkisi açılabilirdi.
   - API yalnızca `condition` sütununu güncelleyebilir (sütun yetkisi). Rol, kaynak, işlem, alanlar, hassasiyet ve etki değişmez.
10. **İz.** Tetikleyici her değişikliği eski ve yeni koşul, yapan ve gerekçeyle `audit.security_event`'e yazar (`permission_condition_update`). Olay yetki geçmişinde ve denetim izinde görünür. İzin önbelleği değişikliğin yapıldığı API örneğinde hemen boşaltılır; diğer örneklerde en geç 60 saniyede yenilenir.

## Sonuçlar

- CI sahibi rolü çalışır: kendi destek grubunun CI'larında yönetişim alanlarını düzenler, başka grubun CI'ına dokunamaz, CI'ı grubunun dışına taşıyamaz.
- Satır düzeyi okuma kısıtı (ör. taşeronun yalnızca kendi grubunun CI'larını görmesi) arayüz, API, MCP ve Table API'de tek koşulla sağlanır.
- Koşul değişikliği denetlenebilir bir yönetim işlemidir: kim, neyi, neden, eski ve yeni hâliyle.
- Sınırlar:
  - Koşula duyarlı olmayan uçlar koşullu izni ret sayar: ilişki haritası, zaman çizelgesi, etki analizi, kapsam dosyası, toplu içe aktarma, birleştirme ve ayırma. Bu uçlar koşulsuz izin ister; gerektikçe koşula duyarlı yapılır.
  - Koşullu oluşturma (`create`) yoktur; oluşturma isteği kimlik çözümlemesinden geçtiği için koşul uygulanacak kayıt istek anında belli değildir.
  - `$user.groups` ServiceNow üyelikleri ve oturumdaki Entra gruplarıyla sınırlıdır; Graph eşitlemesi ve iç içe grup U10'dadır.
  - Kurumun rol matrisinin ve koşullarının süreç sahiplerince onayı U10'dadır; tohumdaki örnek koşullar sentetiktir.
