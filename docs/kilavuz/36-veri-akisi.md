# Veri akışı

[Veri akışı](#/veri-akisi) tek bir soruyu yanıtlar: kaynaktan gelen kayıt akıl katmanından geçtikten sonra nereye vardı?

## Dört sayı

Her kaynak için bir satır vardır. Bugün gelen her kayıt aşağıdaki gruplardan yalnız birine düşer:

- **CMDB'de:** Akıl katmanından geçti ve bir CI'a bağlandı. Yeni CI açmış ya da var olan CI'a bağlanmış olabilir.
- **Bekliyor:** Eşleştirme kararı bekliyor ya da uzlaştırıcı henüz işlemedi.
- **Alınmadı:** Kural ya da analist kararı gereği CMDB'ye alınmadı. Nedeni CMDB'ye alma politikası, kayıt istisnası, gölgedeki kaynak ya da eşleştirme kuyruğundaki "kaynakta düzeltilecek" kararı olabilir. Kayıt saklanır.
- **Artık gelmiyor:** Kaynak son tam çalışmada göndermedi. Kayıt bir CI'a bağlıysa CI yerinde kalır; eskime kuralı karar verir.

Satırın altındaki cümle özeti verir, ör. "101 kaydın 59 tanesi CMDB'de, 36 tanesi bekliyor, 6 tanesi alınmadı."

## Kayıtlar ve iz

Bir sayıya basınca o gruptaki kayıtlar ve her birinin kısa nedeni listelenir. Ad ya da kaynak anahtarıyla arayabilirsiniz. Bir kayda basınca sağda iz açılır:

- Ne oldu: ör. "Kimlik kuralıyla var olan CI'a bağlandı" ya da "CMDB'ye alma politikası: alınmıyor".
- CMDB'deki CI (görme yetkiniz varsa).
- Kaynağın gönderdiği her değer, CMDB'deki değer ve sonucu: **Kullanıldı**, **Aynı değer**, **Başka kaynak kullanıldı** (hangi kaynak ve neden), **Bu kaynak yazamaz**, **Geçersiz değer**.

İzden ilgili ekrana geçilir: CI, eşleştirme kuyruğu, CMDB'ye alma kuralları ya da kural istisnaları.

## Kim görür

Sayıları CMDB'yi okuyan herkes görür. Kayıt listesi ve iz kaynak verisidir: Veri sorumlusu ve Denetçi gibi bağlayıcıları gören rollere açıktır. Görme yetkiniz olmayan CI'ın adı ve değerleri gösterilmez. Ekran hiçbir şey yazmaz.

Kişi, grup, konum ve değişiklik kayıtları CI değildir; [Ana veriler](#/ana-veriler)'de görünür. Kaynağın gönderip Evren'in hiç almadığı alanlar [Kaynak verisi](kilavuz:kaynak-verisi) ekranındadır.
