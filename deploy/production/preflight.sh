#!/bin/sh
# Evren üretim ön denetimi (D1, ADR-0093). Her servis KENDİ konteyner ayarıyla denetlenir: ortak ortam dosyası
# (evren.env), compose'un servis başına verdikleri ve yalnız o servisin sır klasörü. Servisler başlatılmaz.
#
#   sh preflight.sh                 # compose.yaml ile aynı klasörde (ör. /opt/evren)
#   sh preflight.sh api gateway     # yalnız bu servisler
#
# Çıktıda sır değeri yoktur. Hata varsa çıkış kodu 1; servisleri başlatmadan düzeltin (docs/17).
set -eu
cd "$(dirname "$0")"
services=${*:-"api worker ingest gateway indexer governance sn-sync connector-runner"}
status=0
for svc in $services; do
  echo "== $svc"
  docker compose run --rm --no-deps -T "$svc" preflight --service "$svc" --quiet || status=1
done
if [ "$status" -eq 0 ]; then
  echo "Ön denetim: bütün servisler geçti."
else
  echo "Ön denetim: hata var; servisleri başlatmadan düzeltin (docs/17-kurulum-ve-yukseltme.md)." >&2
fi
exit "$status"
