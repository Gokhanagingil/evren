#!/bin/sh
# Evren test sunucusunda yerel hesap komutları (ADR-0083). Dağıtım iş akışı ve sunucu yöneticisi kullanır:
#   printf '%s' "$PAROLA" | sh admin.sh bootstrap <kullanıcı> "<Görünen ad>"   # ilk yönetici / parola yenile (stdin)
#   sh admin.sh reset <kullanıcı>                                              # geçici parola (bir kez yazdırılır)
#   sh admin.sh list
#   sh admin.sh reference <CSV klasörü>                                         # test ortamı referans verisi (F1-44)
# Parola komut satırına ve günlüğe yazılmaz; yalnızca standart girdiden okunur.
set -eu
BASE=${EVREN_BASE:-/opt/evren}
SRC=$(cd "$(dirname "$0")/../.." && pwd)
[ -f "$BASE/settings.env" ] && . "$BASE/settings.env"
export EVREN_SECRETS="$BASE/secrets" EVREN_SUBNET="${EVREN_SUBNET:-172.30.231.0/24}" EVREN_RELEASE="${EVREN_RELEASE:?settings.env içinde EVREN_RELEASE yok; önce deploy.sh}"
COMPOSE="docker compose -p evren -f $SRC/deploy/server/compose.yaml"
cmd=${1:-list}
case "$cmd" in
  bootstrap)
    user=${2:?kullanıcı adı}; name=${3:-Kurulum Yöneticisi}
    case "$user" in *[!a-z0-9._@-]*) echo "Geçersiz kullanıcı adı" >&2; exit 1;; esac
    $COMPOSE run --rm --no-deps --pull never -T admin local-account bootstrap --username "$user" --name "$name" --password-stdin ;;
  reset)
    user=${2:?kullanıcı adı}
    case "$user" in *[!a-z0-9._@-]*) echo "Geçersiz kullanıcı adı" >&2; exit 1;; esac
    $COMPOSE run --rm --no-deps --pull never -T admin local-account reset --username "$user" --by sunucu-yoneticisi ;;
  list)
    $COMPOSE run --rm --no-deps --pull never -T admin local-account list ;;
  reference)
    dir=${2:?CSV klasörü}
    [ -d "$dir" ] || { echo "Klasör yok: $dir" >&2; exit 1; }
    dir=$(cd "$dir" && pwd)
    $COMPOSE run --rm --no-deps --pull never -T -v "$dir:/data/reference:ro" admin reference-file --in /data/reference --apply ;;
  *) echo "Kullanım: admin.sh bootstrap|reset|list|reference" >&2; exit 2 ;;
esac
