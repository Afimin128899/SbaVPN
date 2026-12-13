#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
[[ "$EUID" == 0 ]] || { echo "Запустите через sudo"; exit 1; }
[[ -f .env ]] || { echo "Скопируйте .env.example в .env и заполните параметры"; exit 1; }
chmod 600 .env
apt-get update
apt-get install -y certbot openssl curl cron ca-certificates
if ! docker compose version >/dev/null 2>&1; then
 apt-get install -y docker.io docker-compose-v2
fi
systemctl enable --now docker cron
for key in APP_SECRET POSTGRES_PASSWORD; do
 if grep -qx "$key=" .env; then sed -i "s/^$key=$/$key=$(openssl rand -hex 36)/" .env; fi
done
getvar(){ sed -n "s/^$1=//p" .env; }
domain=$(getvar DOMAIN)
[[ "$domain" =~ ^[a-zA-Z0-9.-]+$ && -n $(getvar BOT_TOKEN) && -n $(getvar BOT_USERNAME) && -n $(getvar ACME_EMAIL) ]] || { echo "Проверьте .env"; exit 1; }
docker compose config -q
docker compose build migrate website
mkdir -p certs backups
chmod 755 certs
if [[ ! -s /etc/letsencrypt/live/$domain/fullchain.pem ]]; then
 certbot certonly --standalone -n -d "$domain" --agree-tos -m "$(getvar ACME_EMAIL)"
fi
docker compose up -d postgres redis
docker compose up -d
[[ "$PWD" =~ ^/[a-zA-Z0-9_./-]+$ ]] || exit 1
printf '10 3 * * * root cd %s && bash scripts/backup.sh\n' "$PWD" > /etc/cron.d/sbavpn
printf '30 4 * * * root cd %s && certbot renew --cert-name %s --webroot -w %s/certs --deploy-hook "docker compose exec -T nginx nginx -s reload"\n' "$PWD" "$domain" "$PWD" >> /etc/cron.d/sbavpn
chmod 644 /etc/cron.d/sbavpn
bash scripts/healthcheck.sh
