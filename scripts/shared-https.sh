#!/usr/bin/env bash
# Ubuntu 24.04, system nginx on 80, another application on 443.
set -Eeuo pipefail
umask 077
cd "$(dirname "$0")/.."
host=${1:-}
[[ $host =~ ^([a-z0-9][a-z0-9-]*\.)+[a-z]{2,}$ ]] || { echo "Укажите отдельный поддомен"; exit 1; }
[[ $EUID = 0 && -f .env && -f docker-compose.yml ]] || { echo "Нужны root и готовая установка с .env"; exit 1; }
[[ $PWD =~ ^/[a-zA-Z0-9_./-]+$ ]] || exit 1
for f in compose.yaml compose.yml docker-compose.yaml compose.override.* docker-compose.override.yaml; do
 [[ ! -e $f ]] || { echo "Проверьте дополнительную конфигурацию $f"; exit 1; }
done
unset DOMAIN COMPOSE_FILE
if grep -q '^COMPOSE_FILE=' .env; then echo 'Задан COMPOSE_FILE, нужна ручная проверка'; exit 1; fi
override=docker-compose.override.yml
site=/etc/nginx/conf.d/sbavpn-acme.conf
hook=/etc/letsencrypt/renewal-hooks/deploy/sbavpn
marker="# sbavpn-shared-https $host"
for file in "$override" "$site" "$hook"; do
 if [[ -e $file ]] && ! grep -Fxq "$marker" "$file"; then echo "Уже существует $file. Остановка без перезаписи."; exit 1; fi
done
getent ahostsv4 "$host" >/dev/null
for key in DOMAIN API_URL MINI_APP_URL ADMIN_URL; do
 [[ $(grep -c "^$key=" .env) == 1 ]] || { echo "Проверьте $key в .env"; exit 1; }
done
if [[ -n $(ss -H -ltn 'sport = :9443') ]] && ! docker compose port nginx 443 2>/dev/null | grep -q ':9443$'; then
 echo "Порт 9443 занят"; exit 1
fi
nginx -t
work=$(mktemp -d)
trap 'rm -f "$work/override.yml" "$work/env"; rmdir "$work"' EXIT
cat > "$work/override.yml" <<YAML
$marker
services:
  nginx:
    ports: !override
      - "9443:443"
    environment:
      DOMAIN: "$host"
YAML
sed -e "s|^DOMAIN=.*|DOMAIN=$host:9443|" \
 -e 's|^API_URL=.*|API_URL=https://${DOMAIN}/api|' \
 -e 's|^MINI_APP_URL=.*|MINI_APP_URL=https://${DOMAIN}/mini/|' \
 -e 's|^ADMIN_URL=.*|ADMIN_URL=https://${DOMAIN}/admin/|' .env > "$work/env"
verify(){
 python3 -c 'import json,sys
s=json.load(sys.stdin)["services"]
h=sys.argv[1]
ports=s["nginx"]["ports"]
assert len(ports)==1 and str(ports[0]["published"])=="9443" and ports[0]["target"]==443
assert s["nginx"]["environment"]["DOMAIN"]==h
assert s["backend"]["environment"]["DOMAIN"]==h+":9443"
assert s["bot"]["environment"]["MINI_APP_URL"]=="https://"+h+":9443/mini/"
' "$host"
}
# Validate port replacement before any host changes. Requires Compose 2.24.4+.
docker compose --env-file "$work/env" -f docker-compose.yml -f "$work/override.yml" config --format json | python3 -c 'import sys,json
ports=json.load(sys.stdin)["services"]["nginx"]["ports"]
assert len(ports)==1 and str(ports[0]["published"])=="9443"'
root=/var/www/sbavpn-acme
if [[ ! -e $site ]] && nginx -T 2>/dev/null | grep -E '^[[:space:]]*server_name' | grep -F "$host" >/dev/null; then
 echo "Уже есть server_name для $host"; exit 1
fi
install -d -m755 "$root" "$root/.well-known" "$root/.well-known/acme-challenge"
cat > "$site" <<NGINX
$marker
server {
    listen 80;
    listen [::]:80;
    server_name $host;
    location ^~ /.well-known/acme-challenge/ { root $root; }
    location / { return 302 https://$host:9443\$request_uri; }
}
NGINX
if ! nginx -t; then mv "$site" "$site.disabled-$(date +%s)"; exit 1; fi
systemctl reload nginx
email=$(sed -n 's/^ACME_EMAIL=//p' .env)
opts=()
if [[ -n $email ]]; then opts=(-m "$email"); fi
umask 022
certbot certonly --webroot -w "$root" --cert-name "$host" -d "$host" --agree-tos --keep-until-expiring "${opts[@]}"
umask 077
install -d -m755 "$(dirname "$hook")"
cat > "$hook" <<HOOK
#!/bin/sh
$marker
[ "\$RENEWED_LINEAGE" = "/etc/letsencrypt/live/$host" ] || exit 0
cd "$PWD" || exit 1
docker compose exec -T nginx nginx -s reload
HOOK
chmod 700 "$hook"
systemctl enable --now certbot.timer
backup=$(mktemp -d /root/sbavpn-env.XXXXXXXX)
cp .env "$backup/.env"
echo "Резервная копия настроек: $backup/.env"
install -m600 "$work/env" .env
install -m600 "$work/override.yml" "$override"
docker compose config --format json | verify
docker compose up -d --no-deps --force-recreate backend bot worker scheduler nginx
curl -fsS --resolve "$host:9443:127.0.0.1" --retry 12 --retry-delay 3 --retry-all-errors "https://$host:9443/api/health"
echo
echo "Mini App: https://$host:9443/mini/"
echo "Admin: https://$host:9443/admin/"
