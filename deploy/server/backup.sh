#!/bin/sh
# Evren test sunucusu PostgreSQL yedeği (pg_dump, özel biçim) $BASE/backups altına; 14 günden eski yedekler silinir.
#   sh deploy/server/backup.sh [etiket]
# Geri yükleme (yeni ve boş bir veritabanına): docs/15-test-sunucusu.md, "Yedek ve geri yükleme".
# Üretimdeki yedek ve felaket kurtarma düzeni ayrıdır (tools/backup.py: şifreli taban yedeği + WAL, ADR-0057).
set -eu
BASE=${EVREN_BASE:-/opt/evren}
SRC=$(cd "$(dirname "$0")/../.." && pwd)
umask 077
mkdir -p "$BASE/backups"
[ -f "$BASE/settings.env" ] && . "$BASE/settings.env"
export EVREN_SECRETS="$BASE/secrets" EVREN_SUBNET="${EVREN_SUBNET:-172.30.231.0/24}" EVREN_RELEASE="${EVREN_RELEASE:?settings.env içinde EVREN_RELEASE yok; önce deploy.sh}"
name="$BASE/backups/evren-$(date -u +%Y%m%dT%H%M%SZ)${1:+-$1}.dump"
docker compose -p evren -f "$SRC/deploy/server/compose.yaml" exec -T postgres \
  pg_dump -U evren_owner -d evren -Fc > "$name.part"
[ -s "$name.part" ] || { rm -f "$name.part"; echo "Yedek boş; iptal" >&2; exit 1; }
mv "$name.part" "$name"
sha256sum "$name" > "$name.sha256"
find "$BASE/backups" -name 'evren-*.dump*' -mtime +14 -delete
echo "$name"
