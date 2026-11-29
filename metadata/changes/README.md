# metadata/changes — yayınlanmış değişiklik setleri (ADR-0015)

Bu klasördeki `*.yaml` dosyaları Evren arayüzünde **taslak → onay → yayın** akışından geçmiş değişiklik setleridir
(Şema ve Değişiklikler sayfası). `load_metadata` temel dosyaları (`../classes.yaml`, `../data_sources.yaml`…)
yükledikten sonra bu dosyaları **ad sırasıyla** uygular. Dosya adı yayın zamanıyla başlar.

- Elle düzenlemeyin: düzeltme için yeni bir değişiklik seti açın. Kural setleri panelden geri alınır ("Geri alma taslağı…", ADR-0047 K1.4); sınıf ve alan setlerinde geri alma `git revert`'tür.
- Dosya, hazırlayanı ve onaylayanı (farklı kişiler; veritabanı kısıtı) başlıkta taşır.
- Dosyayı repoya ekleyen PR, CI'da `python tools/load_metadata.py --check` ile doğrulanır.
- Dağıtımdan sonra uzlaştırıcı çalışanı, kural izi değişen sınıfların ve rolü/sırası/yaşam döngüsü değişen kaynakların CI'larını kendiliğinden yeniden uzlaştırır (ADR-0047 K1.5); ilerleme setin sayfasında görünür. `python -m evren_reconciler.worker --rereconcile <kaynak>` elle yeniden uzlaştırma için kalır.
