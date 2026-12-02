#!/bin/sh
# Evren test sunucusu kurulumu ve güncellemesi (C1.2, F2-17, ADR-0083). Sunucuda root (veya sudo) ile:
#   sh /opt/evren/current/deploy/server/deploy.sh
# Dağıtım iş akışı (.github/workflows/deploy-test.yml) kaynağı /opt/evren/releases/<sürüm> altına açar, current
# bağlantısını günceller ve bu betiği çalıştırır.
#
# Yalıtım: yalnızca "evren" compose projesine dokunulur; başka konteyner, ağ, birim, ters vekil veya güvenlik duvarı
# ayarı değiştirilmez; sunucu genelinde prune veya "down -v" yapılmaz. Başlamadan önce ve sonra öteki konteynerlerin
# kimliği ve başlama zamanı karşılaştırılır; fark varsa betik hata verir.
#
# Ayarlar (ilk kurulumda ortamdan, sonra $BASE/settings.env'den):
#   EVREN_DOMAIN     adres (ör. evren.203-0-113-7.sslip.io)
#   EVREN_EDGE       internal (kendi sertifika otoritesi; 443/80 başka uygulamadaysa) | acme (Let's Encrypt; 443 boş)
#   EVREN_EDGE_PORT  dış port (internal: 8443 önerilir; acme: 443)
#   EVREN_PROFILE    lite (~2 GB) | full (Kafka, OpenSearch, alım geçidi; ~8 GB)
#   EVREN_SUBNET     yığının iç ağı (öteki ağlarla çakışmamalı; varsayılan 172.30.231.0/24)
set -eu
BASE=${EVREN_BASE:-/opt/evren}
PROJECT=evren
SRC=$(cd "$(dirname "$0")/../.." && pwd)
COMPOSE="docker compose -p $PROJECT -f $SRC/deploy/server/compose.yaml"
export EVREN_SECRETS="$BASE/secrets" EVREN_RELEASE="${EVREN_RELEASE:-$(date -u +%Y%m%d%H%M%S)}"

say() { printf '%s\n' "$*"; }
fail() { printf 'HATA: %s\n' "$*" >&2; exit 1; }

# ------------------------------------------------------------------------------------------ Docker
if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
  if [ "${EVREN_INSTALL_DOCKER:-0}" = 1 ] && command -v apt-get >/dev/null 2>&1; then
    say "Docker kuruluyor (Ubuntu paketleri: docker.io, docker-compose-v2, docker-buildx)"
    apt-get update -q
    DEBIAN_FRONTEND=noninteractive apt-get install -y -q docker.io docker-compose-v2 docker-buildx
    systemctl enable --now docker
  else
    fail "Docker Engine ve Compose v2 kurulu değil. Kurmak için EVREN_INSTALL_DOCKER=1 verin."
  fi
fi
docker compose version

umask 077
mkdir -p "$BASE/secrets" "$BASE/backups"
chmod 0700 "$BASE" "$BASE/secrets" "$BASE/backups"

# ------------------------------------------------------------------------------------------ kalıcı ayarlar
SETTINGS="$BASE/settings.env"
RELEASE_NEW=$EVREN_RELEASE
[ -f "$SETTINGS" ] && . "$SETTINGS"
EVREN_RELEASE=$RELEASE_NEW
EVREN_DOMAIN=${EVREN_DOMAIN_SET:-${EVREN_DOMAIN:-}}
EVREN_EDGE=${EVREN_EDGE_SET:-${EVREN_EDGE:-internal}}
EVREN_EDGE_PORT=${EVREN_EDGE_PORT_SET:-${EVREN_EDGE_PORT:-8443}}
EVREN_PROFILE=${EVREN_PROFILE_SET:-${EVREN_PROFILE:-lite}}
EVREN_SUBNET=${EVREN_SUBNET_SET:-${EVREN_SUBNET:-172.30.231.0/24}}
[ -n "$EVREN_DOMAIN" ] || fail "Adres gerekli (EVREN_DOMAIN_SET, ör. evren.203-0-113-7.sslip.io)"
case "$EVREN_DOMAIN" in *[!a-z0-9.-]*|.*|*.|*..*) fail "Geçersiz adres: $EVREN_DOMAIN";; esac
case "$EVREN_EDGE" in internal|acme) ;; *) fail "EVREN_EDGE internal ya da acme olmalı";; esac
case "$EVREN_PROFILE" in lite|full) ;; *) fail "EVREN_PROFILE lite ya da full olmalı";; esac
case "$EVREN_EDGE_PORT" in ''|*[!0-9]*) fail "Geçersiz port: $EVREN_EDGE_PORT";; esac
[ "$EVREN_EDGE_PORT" -ge 1 ] && [ "$EVREN_EDGE_PORT" -le 65535 ] || fail "Geçersiz port: $EVREN_EDGE_PORT"
[ "$EVREN_EDGE" = acme ] && [ "$EVREN_EDGE_PORT" != 443 ] && fail "acme (Let's Encrypt) yalnızca 443 portunda çalışır"
case "$EVREN_SUBNET" in *[!0-9./]*) fail "Geçersiz ağ: $EVREN_SUBNET";; esac
# Ters vekilin sabit adresi: ağın .10'u (API yalnızca bu adresten gelen X-Forwarded-For'a güvenir)
EVREN_EDGE_IP=$(printf '%s' "$EVREN_SUBNET" | awk -F'[./]' '{print $1"."$2"."$3".10"}')
printf 'EVREN_DOMAIN=%s\nEVREN_EDGE=%s\nEVREN_EDGE_PORT=%s\nEVREN_PROFILE=%s\nEVREN_SUBNET=%s\nEVREN_RELEASE=%s\n' \
  "$EVREN_DOMAIN" "$EVREN_EDGE" "$EVREN_EDGE_PORT" "$EVREN_PROFILE" "$EVREN_SUBNET" "$EVREN_RELEASE" > "$SETTINGS"

if [ "$EVREN_EDGE_PORT" = 443 ]; then PUBLIC="https://$EVREN_DOMAIN"; else PUBLIC="https://$EVREN_DOMAIN:$EVREN_EDGE_PORT"; fi
PROFILES=edge
if [ "$EVREN_PROFILE" = full ]; then
  PROFILES=edge,full
  export EVREN_KAFKA_BOOTSTRAP=kafka:9092 EVREN_OPENSEARCH_URL=http://opensearch:9200
fi
export COMPOSE_PROFILES="$PROFILES" EVREN_SITE="$EVREN_DOMAIN" EVREN_EDGE EVREN_EDGE_PORT EVREN_SUBNET EVREN_EDGE_IP \
  EVREN_PUBLIC_URL="$PUBLIC"

# ------------------------------------------------------------------------------------------ çakışma denetimleri
ours_port() { docker ps --filter "label=com.docker.compose.project=$PROJECT" --format '{{.Ports}}' 2>/dev/null | grep -q ":$1->"; }
if command -v ss >/dev/null 2>&1 && ss -ltn "sport = :$EVREN_EDGE_PORT" | grep -q LISTEN && ! ours_port "$EVREN_EDGE_PORT"; then
  fail "$EVREN_EDGE_PORT. port başka bir uygulamada. Başka port seçin (iş akışında edge_port; ör. 8443, 9443)."
fi
docker network ls -q | while read -r net; do
  docker network inspect --format '{{.Name}} {{index .Labels "com.docker.compose.project"}} {{range .IPAM.Config}}{{.Subnet}} {{end}}' "$net"
done | awk -v p="$PROJECT" -v s="$EVREN_SUBNET" '$2 != p { for (i = 3; i <= NF; i++) if ($i == s) { print $1; exit 1 } }' \
  || fail "$EVREN_SUBNET ağı başka bir Docker ağında kullanılıyor; EVREN_SUBNET_SET ile başka bir /24 seçin."

others() {   # bu projeye ait olmayan konteynerler: kimlik, ad, başlama zamanı
  docker ps -aq | while read -r id; do
    docker inspect --format '{{.Id}} {{.Name}} {{.State.StartedAt}} {{index .Config.Labels "com.docker.compose.project"}}' "$id"
  done | awk -v p="$PROJECT" '$4 != p {print $1, $2, $3}' | sort
}
others > "$BASE/.others-before"

# ------------------------------------------------------------------------------------------ sırlar (bir kez)
S="$BASE/secrets"
rand() { head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n'; }
fernet() { head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '\n'; }
put() { [ -s "$S/$1" ] || { printf '%s' "$2" > "$S/$1"; }; }
put pg_owner_password "$(rand)"
put owner_dsn "postgresql://evren_owner:$(cat "$S/pg_owner_password")@postgres:5432/evren"
for pair in api:evren_api_svc worker:evren_worker_svc gateway:evren_gateway_svc ingest:evren_ingest_svc \
            indexer:evren_indexer_svc connector:evren_connector_svc governance:evren_governance_svc sync:evren_sync_svc; do
  svc=${pair%%:*}; login=${pair#*:}
  put "$login" "$(rand)"
  put "${svc}_dsn" "postgresql://$login:$(cat "$S/$login")@postgres:5432/evren"
done
put session_key "$(fernet)"
put webhook_key "$(fernet)"
chown 999:999 "$S/pg_owner_password"            # postgres:16 (Debian) kullanıcısı
for f in "$S"/*; do [ "$f" = "$S/pg_owner_password" ] || chown 10001:10001 "$f"; done   # Evren konteyner kullanıcısı
chmod 0400 "$S"/*

# ------------------------------------------------------------------------------------------ yedek, derleme, başlatma
if $COMPOSE ps --status running --services 2>/dev/null | grep -qx postgres; then
  sh "$SRC/deploy/server/backup.sh" pre-deploy
fi
$COMPOSE build migrate
$COMPOSE up -d --remove-orphans
say "Servislerin hazır olması bekleniyor"
i=0
while :; do
  state=$(docker inspect --format '{{.State.Health.Status}}' "$($COMPOSE ps -q api)" 2>/dev/null || echo yok)
  [ "$state" = healthy ] && break
  i=$((i + 1))
  [ "$i" -le 60 ] || { $COMPOSE ps; $COMPOSE logs --tail 40 migrate api; fail "API hazır olmadı (durum: $state)"; }
  sleep 5
done
code=$(docker inspect --format '{{.State.ExitCode}}' "$($COMPOSE ps -aq migrate)")
[ "$code" = 0 ] || fail "Göç başarısız (çıkış kodu $code): $COMPOSE logs migrate"

# ------------------------------------------------------------------------------------------ ilk yönetici
# Yerel hesap yoksa ilk yönetici açılır; geçici parola yalnızca root'un okuyabildiği dosyaya yazılır (CI günlüğüne
# basılmaz). İş akışının admin_account girdisi parolayı sır kasasından (EVREN_ADMIN_INITIAL_PASSWORD) verir.
if $COMPOSE run --rm --no-deps -T admin local-account list | grep -qx 'Yerel hesap yok.'; then
  out=$($COMPOSE run --rm --no-deps -T admin local-account bootstrap --username "${EVREN_ADMIN:-evren.yonetici}" \
        --name "Kurulum Yöneticisi")
  printf '%s\n' "$out" > "$BASE/.first-login"
  chmod 0600 "$BASE/.first-login"
  say "İlk yönetici açıldı (${EVREN_ADMIN:-evren.yonetici}); geçici parola: $BASE/.first-login (yalnızca root okur)"
fi

# ------------------------------------------------------------------------------------------ demo verisi (isteğe bağlı)
if [ "${EVREN_SEED_DEMO:-0}" = 1 ]; then
  if $COMPOSE run --rm --no-deps -T demo; then
    say "Sentetik demo verisi yüklendi (arayüzde 'Sentetik demo verisi' işareti görünür)."
  else
    say "Demo yüklenmedi: veritabanında CI var (demo yalnız boş veritabanına yüklenir)."
  fi
fi

# ------------------------------------------------------------------------------------------ dış giriş denetimi
i=0
while :; do
  status=$(curl --noproxy '*' -sk --max-time 5 -o /dev/null -w '%{http_code}' --resolve "$EVREN_DOMAIN:$EVREN_EDGE_PORT:127.0.0.1" \
           "https://$EVREN_DOMAIN:$EVREN_EDGE_PORT/api/v1/me" || true)
  [ "$status" = 401 ] && break
  i=$((i + 1))
  [ "$i" -le 24 ] || { $COMPOSE logs --tail 40 caddy; fail "Ters vekil üzerinden beklenen 401 alınamadı (gelen: $status)"; }
  sleep 5
done
if [ "$EVREN_EDGE" = internal ]; then
  # Kendi sertifika otoritesinin kök sertifikası: tarayıcı uyarısını kaldırmak isteyen kullanıcı içe aktarır
  $COMPOSE exec -T caddy cat /data/caddy/pki/authorities/local/root.crt > "$BASE/evren-kok-sertifika.crt" 2>/dev/null || true
  chmod 0644 "$BASE/evren-kok-sertifika.crt" 2>/dev/null || true
fi
if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q '^Status: active' && \
   ! ufw status 2>/dev/null | grep -qE "^$EVREN_EDGE_PORT(/tcp)?[[:space:]]+ALLOW"; then
  say "UYARI: ufw etkin ve $EVREN_EDGE_PORT/tcp izni görünmüyor; dışarıdan erişim için sunucu yöneticisi izin vermeli."
fi

# ------------------------------------------------------------------------------------------ günlük yedek, temizlik
if [ "${EVREN_BACKUP_CRON:-1}" = 1 ] && [ -d /etc/cron.d ] && [ -e "$BASE/current" ]; then
  printf '%s\n' "# Evren test sunucusu günlük PostgreSQL yedeği (deploy.sh yazar)" \
    "29 2 * * * root EVREN_BASE=$BASE sh $BASE/current/deploy/server/backup.sh daily >/dev/null 2>&1" > /etc/cron.d/evren-backup
  chmod 0644 /etc/cron.d/evren-backup
fi
if [ -d "$BASE/releases" ]; then   # eski sürüm klasörleri ve imajları (yalnızca bu uygulamanınkiler): son 5 tutulur
  ls -1dt "$BASE/releases"/* 2>/dev/null | tail -n +6 | while read -r old; do rm -rf "$old"; done
fi
docker image ls --format '{{.Repository}}:{{.Tag}}' evren | grep -vx "evren:$EVREN_RELEASE" | tail -n +4 | \
  while read -r img; do docker image rm "$img" >/dev/null 2>&1 || true; done

others > "$BASE/.others-after"
if ! cmp -s "$BASE/.others-before" "$BASE/.others-after"; then
  say "UYARI: öteki konteynerlerde değişiklik görüldü:" >&2
  diff "$BASE/.others-before" "$BASE/.others-after" >&2 || true
  exit 1
fi
say "Evren çalışıyor: $PUBLIC ($EVREN_PROFILE, $([ "$EVREN_EDGE" = internal ] && echo 'kendi sertifikası: tarayıcı ilk girişte uyarır' || echo "Let's Encrypt")). Öteki konteynerler değişmedi."
