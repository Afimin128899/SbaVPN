#!/usr/bin/env bash
# Ubuntu 24.04, system nginx terminates public TLS on 443.
set -Eeuo pipefail
umask 077
cd "$(dirname "$0")/.."
check=false
if [[ ${1:-} == --check ]]; then check=true; shift; fi
host=${1:-sbandsub.space}
if [[ $host == bot.sbandsub.space ]]; then host=sbandsub.space; fi
[[ $host =~ ^([a-z0-9][a-z0-9-]*\.)+[a-z]{2,}$ ]] || { echo "Укажите домен без схемы и порта"; exit 1; }
unset DOMAIN COMPOSE_FILE
work=$(mktemp -d)
trap 'rm -f "$work/override.yml" "$work/.env" "$work/http" "$work/docker-compose.yml"; rmdir "$work"' EXIT
source_env=.env
marker="# sbavpn-shared-https $host"
if $check; then
 source_env=.env.example
 export POSTGRES_PASSWORD=temporary
else
[[ $EUID = 0 && -f .env && -f docker-compose.yml ]] || { echo "Нужны root и готовая установка с .env"; exit 1; }
[[ $PWD =~ ^/[a-zA-Z0-9_./-]+$ ]] || exit 1
for f in compose.yaml compose.yml docker-compose.yaml compose.override.* docker-compose.override.yaml; do
 [[ ! -e $f ]] || { echo "Проверьте дополнительную конфигурацию $f"; exit 1; }
done
if grep -q '^COMPOSE_FILE=' .env; then echo 'Задан COMPOSE_FILE, нужна ручная проверка'; exit 1; fi
override=docker-compose.override.yml
site=/etc/nginx/conf.d/sbavpn-acme.conf
hook=/etc/letsencrypt/renewal-hooks/deploy/sbavpn
for file in "$override" "$site" "$hook"; do
 if [[ -e $file ]] && ! grep -Fxq "$marker" "$file"; then
  if [[ $host == sbandsub.space ]] && grep -Fxq "# sbavpn-shared-https bot.sbandsub.space" "$file"; then continue; fi
  echo "Уже существует $file. Остановка без перезаписи."; exit 1
 fi
done
getent ahostsv4 "$host" >/dev/null
for key in DOMAIN API_URL MINI_APP_URL ADMIN_URL; do
 [[ $(grep -c "^$key=" .env) == 1 ]] || { echo "Проверьте $key в .env"; exit 1; }
done
if [[ -n $(ss -H -ltn 'sport = :9443') ]] && ! docker compose port nginx 443 2>/dev/null | grep -q ':9443$'; then
 echo "Порт 9443 занят"; exit 1
fi
nginx -t
if ss -H -ltnp 'sport = :443' | grep -v '"nginx"' | grep . >/dev/null; then
 echo "TCP 443 занят другим сервисом. Настройте маршрутизацию TLS для $host до перехода."
 exit 1
fi
fi
cat > "$work/override.yml" <<YAML
$marker
services:
  nginx:
    ports: !override
      - "127.0.0.1:9443:443"
    environment:
      DOMAIN: "$host"
      BEHIND_HOST_NGINX: "1"
YAML
sed -e "s|^DOMAIN=.*|DOMAIN=$host|" \
 -e 's|^API_URL=.*|API_URL=https://${DOMAIN}/api|' \
 -e 's|^MINI_APP_URL=.*|MINI_APP_URL=https://${DOMAIN}/mini/|' \
 -e 's|^ADMIN_URL=.*|ADMIN_URL=https://${DOMAIN}/admin/|' "$source_env" > "$work/.env"
verify(){
 python3 -c 'import json,sys
s=json.load(sys.stdin)["services"]
h=sys.argv[1]
ports=s["nginx"]["ports"]
assert len(ports)==1 and ports[0]["host_ip"]=="127.0.0.1" and str(ports[0]["published"])=="9443" and ports[0]["target"]==443
assert s["nginx"]["environment"]["DOMAIN"]==h
assert s["nginx"]["environment"]["BEHIND_HOST_NGINX"]=="1"
for service in ("backend","worker","scheduler","bot"):
 env=s[service]["environment"]
 assert env["DOMAIN"]==h
 for k,path in (("API_URL","/api"),("MINI_APP_URL","/mini/"),("ADMIN_URL","/admin/")):
  assert env[k]=="https://"+h+path
' "$host"
}
# Validate port replacement before any host changes. Requires Compose 2.24.4+.
cp docker-compose.yml "$work/"
(cd "$work" && docker compose -p sbavpn --env-file .env -f docker-compose.yml -f override.yml config --format json) | verify
if $check; then echo "Compose OK · https://$host/"; exit 0; fi
root=/var/www/sbavpn-acme
if ! grep -Fxq "$marker" "$site" 2>/dev/null && nginx -T 2>/dev/null | awk -v host="$host" '
 $1=="server_name" { for(i=2;i<=NF;i++){sub(/;$/, "", $i); if ($i==host) found=1} }
 END {exit !found}'; then
 echo "Уже есть server_name для $host"; exit 1
fi
install -d -m755 "$root" "$root/.well-known" "$root/.well-known/acme-challenge"
backup=$(mktemp -d /root/sbavpn-env.XXXXXXXX)
cp .env "$backup/.env"
for file in "$override" "$site" "$hook"; do
 if [[ -e $file ]]; then cp "$file" "$backup/"; fi
done
echo "Резервная копия настроек: $backup"
restore_site(){
 if [[ -e $backup/${site##*/} ]]; then cp "$backup/${site##*/}" "$site"
 else mv "$site" "$backup/site.failed"; fi
 nginx -t && systemctl reload nginx
}
trap restore_site ERR
cat > "$work/http" <<NGINX
$marker
server {
    listen 80;
    listen [::]:80;
    server_name $host;
    location ^~ /.well-known/acme-challenge/ { root $root; }
    location / { return 301 https://$host\$request_uri; }
}
NGINX
if [[ ! -e /etc/letsencrypt/live/$host/fullchain.pem ]]; then
 cp "$work/http" "$site"
 nginx -t
 systemctl reload nginx
fi
email=$(sed -n 's/^ACME_EMAIL=//p' .env)
opts=()
if [[ -n $email ]]; then opts=(-m "$email"); fi
umask 022
certbot certonly --webroot -w "$root" --cert-name "$host" -d "$host" --agree-tos --keep-until-expiring "${opts[@]}"
umask 077
cp "$work/http" "$site"
cat >> "$site" <<NGINX
server {
    listen 443 ssl;
    listen [::]:443 ssl;
    server_name $host;
    ssl_certificate /etc/letsencrypt/live/$host/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/$host/privkey.pem;
    client_max_body_size 3m;
    location / {
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-Proto https;
        proxy_ssl_server_name on;
        proxy_ssl_name $host;
        proxy_pass https://127.0.0.1:9443;
    }
}
NGINX
nginx -t
systemctl reload nginx
trap - ERR
install -d -m755 "$(dirname "$hook")"
cat > "$hook" <<HOOK
#!/bin/sh
$marker
[ "\$RENEWED_LINEAGE" = "/etc/letsencrypt/live/$host" ] || exit 0
cd "$PWD" || exit 1
systemctl reload nginx && docker compose exec -T nginx nginx -s reload
HOOK
chmod 700 "$hook"
systemctl enable --now certbot.timer
install -m600 "$work/.env" .env
install -m600 "$work/override.yml" "$override"
docker compose config --format json | verify
docker compose up -d --no-deps --force-recreate backend bot worker scheduler nginx
curl -fsS --resolve "$host:443:127.0.0.1" --retry 12 --retry-delay 3 --retry-all-errors "https://$host/api/health"
echo
echo "Mini App: https://$host/mini/"
echo "Admin: https://$host/admin/"
