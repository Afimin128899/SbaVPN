#!/usr/bin/env bash
set -Eeuo pipefail
cd "$(dirname "$0")"
umask 077
trap 'echo "Установка прервана на строке $LINENO. Исправьте причину и повторите sudo bash install.sh" >&2' ERR
if [[ "${1:-}" == "--check" ]]; then
 for file in .env.example scripts/configure.py docker-compose.yml nginx/site.conf.template Dockerfile web/Dockerfile; do test -s "$file"; done
 for script in scripts/*.sh; do bash -n "$script"; done
 echo "Файлы установки найдены. Для установки нужны Ubuntu 24.04, домен, свободные TCP 80/443, email, токен и имя бота, Telegram ID."
 exit 0
fi
[[ "$EUID" == 0 ]] || { echo "Запустите sudo bash install.sh"; exit 1; }
[[ "$PWD" =~ ^/[a-zA-Z0-9_./-]+$ ]] || { echo "Используйте путь без пробелов, например /opt/sbavpn"; exit 1; }
source /etc/os-release
[[ "$ID" == ubuntu && "$VERSION_ID" == "24.04" ]] || { echo "Автоустановка рассчитана на Ubuntu 24.04 LTS"; exit 1; }
echo "1/5 · Устанавливаем зависимости"
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y ca-certificates curl openssl cron certbot python3 git age
if ! command -v docker >/dev/null; then apt-get install -y docker.io docker-compose-v2
elif ! docker compose version >/dev/null 2>&1; then
 if dpkg-query -W docker-ce >/dev/null 2>&1; then apt-get install -y docker-compose-plugin
 else apt-get install -y docker-compose-v2; fi
fi
systemctl enable --now docker cron
echo "2/5 · Настраиваем окружение"
python3 scripts/configure.py
chmod 600 .env
getvar(){ sed -n "s/^$1=//p" .env; }
for key in APP_SECRET POSTGRES_PASSWORD; do
 if grep -qx "$key=" .env; then sed -i "s/^$key=$/$key=$(openssl rand -hex 36)/" .env; fi
done
domain=$(getvar DOMAIN)
owner=$(getvar ADMIN_IDS)
owner=${owner%%,*}
[[ "$domain" =~ ^[a-zA-Z0-9.-]+$ && "$owner" =~ ^[0-9]+$ && -n $(getvar BOT_TOKEN) && -n $(getvar BOT_USERNAME) && -n $(getvar ACME_EMAIL) ]] || { echo "Проверьте DOMAIN, ADMIN_IDS, BOT_TOKEN, BOT_USERNAME и ACME_EMAIL в .env"; exit 1; }
getent ahosts "$domain" >/dev/null || { echo "Настройте DNS для $domain"; exit 1; }
docker compose config -q
if docker compose ps --status running --services | grep -qx backend; then
 echo "Сервис уже работает. Для обновления используйте sudo bash scripts/update.sh"
 exit 0
fi
echo "3/5 · Собираем образы и получаем HTTPS-сертификат"
docker compose build migrate website
mkdir -p certs backups
chmod 755 certs
if [[ ! -s /etc/letsencrypt/live/$domain/fullchain.pem ]]; then
 certbot certonly --standalone -n -d "$domain" --agree-tos -m "$(getvar ACME_EMAIL)"
fi
echo "4/5 · Запускаем базу, миграции, API, Telegram и сайт"
docker compose up -d postgres redis
docker compose up -d
printf '30 4 * * * root cd %s && certbot renew --cert-name %s --webroot -w %s/certs --deploy-hook "docker compose exec -T nginx nginx -s reload"\n' "$PWD" "$domain" "$PWD" > /etc/cron.d/sbavpn
chmod 644 /etc/cron.d/sbavpn
if [[ $(getvar BACKUP_AGE_RECIPIENT) =~ ^age1[023456789acdefghjklmnpqrstuvwxyz]{58}$ ]]; then
 sed "s|/opt/sbavpn|$PWD|g" ops/systemd/sbavpn-backup.service > /etc/systemd/system/sbavpn-backup.service
 chmod 644 /etc/systemd/system/sbavpn-backup.service
 install -m 644 ops/systemd/sbavpn-backup.timer /etc/systemd/system/sbavpn-backup.timer
 if systemctl daemon-reload && systemctl enable --now sbavpn-backup.timer && systemctl start sbavpn-backup.service; then
  echo 'Ежедневный зашифрованный бэкап включён. Настройте хранение и отдельную проверку вне VPS.'
 else
  echo 'ВНИМАНИЕ: зашифрованный бэкап не проверен. Выполните journalctl -u sbavpn-backup.service.' >&2
 fi
else
 echo 'ВНИМАНИЕ: автоматический бэкап не включён. Укажите публичный BACKUP_AGE_RECIPIENT и настройте sbavpn-backup.timer. Бэкапы без шифрования по расписанию не создаются.' >&2
fi
bash scripts/healthcheck.sh
echo "5/5 · Сайт https://$domain/ · Админка https://$domain/admin/"
echo "В BotFather задайте Mini App https://$domain/mini/ и отправьте /start боту @$(getvar BOT_USERNAME)"
if [[ -t 0 ]]; then
 read -r -p "Создать администратора $owner сейчас? [y/N] " answer
 if [[ "$answer" =~ ^(y|Y|да|Да)$ ]]; then docker compose exec backend python -m scripts.admin "$owner"; fi
fi
echo "Команда создания владельца — sudo docker compose exec backend python -m scripts.admin $owner"
echo "Сохраните .env отдельно в защищённом месте. Для входа запросите /login у бота."
if [[ -t 0 ]] && read -r -p "Импортировать тарифы HexPartners и выбрать цены? [y/N] " answer && [[ "$answer" =~ ^(y|Y|да|Да)$ ]]; then
 docker compose exec backend python -m scripts.tariffs || echo "Повторите настройку тарифов отдельно."
fi
echo "Настройка тарифов — docker compose exec backend python -m scripts.tariffs"
