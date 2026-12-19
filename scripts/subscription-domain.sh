#!/usr/bin/env bash
# Existing SbaVPN installation, Ubuntu system nginx on 80. Never stop other listeners.
set -Eeuo pipefail
umask 077
cd "$(dirname "$0")/.."
source scripts/update-vpn.sh

fail() { echo "$*" >&2; exit 1; }
[[ $EUID = 0 && -f .env && ! -L .env ]] || fail "Нужны root и готовая установка с .env."
for cmd in nginx systemctl ss docker curl flock python3; do
 command -v "$cmd" >/dev/null || fail "Не найдена команда $cmd"
done
exec 9>/run/lock/sbavpn-links.lock
flock -n 9 || fail "Установка уже выполняется."
unset SUBSCRIPTION_PUBLIC_ORIGIN SUBSCRIPTION_UPSTREAM_HOSTS COMPOSE_FILE DOMAIN
[[ $(grep -c '^SUBSCRIPTION_PUBLIC_ORIGIN=' .env || :) -le 1 ]] || fail "Уберите повтор SUBSCRIPTION_PUBLIC_ORIGIN в .env."
current=$(sed -n 's/^SUBSCRIPTION_PUBLIC_ORIGIN=//p' .env)
host=${1:-}
[[ $# -le 2 && ( -z ${2:-} || ${2:-} == --provider-import || ${2:-} == --branded-import ) ]] || fail "Укажите домен и при необходимости --branded-import или --provider-import"
provider_import=$(sed -n 's/^SUBSCRIPTION_PROVIDER_IMPORT=//p' .env)
if [[ ${2:-} == --provider-import ]]; then provider_import=1; fi
if [[ ${2:-} == --branded-import ]]; then provider_import=0; fi
provider_import=${provider_import:-0}
[[ $provider_import =~ ^[01]$ ]] || fail "Проверьте SUBSCRIPTION_PROVIDER_IMPORT"
unset SUBSCRIPTION_PROVIDER_IMPORT
mode=enable
if [[ $host == --disable ]]; then
 [[ $current == https://* ]] || fail "Собственный домен не включён."
 host=${current#https://}
 mode=disable
fi
[[ $host =~ ^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$ && ${#host} -le 197 ]] || fail "Используйте bash scripts/subscription-domain.sh имя.домена или --disable."
base="https://$host"
[[ -z $current || $current == "$base" ]] || fail "Уже включён $current. Чтобы сменить домен, сначала используйте --disable."
site=/etc/nginx/conf.d/sbavpn-links.conf
acme=/etc/nginx/conf.d/sbavpn-links-acme-$host.conf
shared=/etc/nginx/conf.d/sbavpn-acme.conf
hook=/etc/letsencrypt/renewal-hooks/deploy/sbavpn-links-$host
root=/var/www/sbavpn-acme
marker="# sbavpn-links $host"
for file in "$site" "$acme" "$hook"; do
 [[ ! -L $file ]] || fail "Отказ от перезаписи ссылки $file."
 if [[ -e $file ]]; then grep -Fxq "$marker" "$file" || fail "Уже существует $file с другой конфигурацией."; fi
done
systemctl is-active --quiet nginx || fail "Для этого сценария нужен работающий системный nginx на 80."
nginx -t
docker compose --profile links config --quiet
reload_nginx() { nginx -t && systemctl reload nginx; }
start_links() {
 SUBSCRIPTION_PUBLIC_ORIGIN=$base docker compose --profile links up -d --wait --wait-timeout 90 --no-deps --force-recreate links
}
stop_links() { docker compose --profile links stop links; }
change_env() {
 local tmp
 tmp=$(mktemp .env.links.XXXXXXXX)
 sed -E '/^(SUBSCRIPTION_PUBLIC_ORIGIN|SUBSCRIPTION_CONNECT_PAGE|SBA_LINKS_SERVICE)=/d' .env >"$tmp"
 printf '\nSUBSCRIPTION_PUBLIC_ORIGIN=%s\n' "$1" >>"$tmp"
 if [[ -n $1 ]]; then
   sed -i '/^SUBSCRIPTION_PROVIDER_IMPORT=/d' "$tmp"
   echo "SUBSCRIPTION_PROVIDER_IMPORT=$provider_import" >>"$tmp"
   printf 'SUBSCRIPTION_CONNECT_PAGE=1\nSBA_LINKS_SERVICE=1\n' >>"$tmp"
   if ! grep -Eq '^SUBSCRIPTION_UPSTREAM_HOSTS=.+' "$tmp"; then
     sed -i '/^SUBSCRIPTION_UPSTREAM_HOSTS=/d' "$tmp"
     echo SUBSCRIPTION_UPSTREAM_HOSTS=api.relayhub.surf >>"$tmp"
   fi
 else
   printf 'SUBSCRIPTION_CONNECT_PAGE=0\nSBA_LINKS_SERVICE=0\n' >>"$tmp"
 fi
 mv "$tmp" .env
}
backup=$(mktemp -d /root/sbavpn-links.XXXXXXXX)
echo "Копия настроек сохранена в $backup"
cp .env "$backup/.env"
for file in "$site" "$acme" "$hook"; do
 if [[ -f $file ]]; then cp -p "$file" "$backup/"; fi
done

# Only undo changes made to managed files and services. Never delete existing certificates.
apps_changed=0
links_changed=0
rollback() {
 local result=$?
 trap - EXIT
 [[ $result != 0 ]] || return 0
 set +e
 echo "Переключение прервано. Восстанавливаем настройки из $backup." >&2
 if [[ $apps_changed == 1 ]]; then install -m600 "$backup/.env" .env; fi
 for file in "$site" "$acme" "$hook"; do
   if [[ -f $backup/${file##*/} ]]; then
     cp -p "$backup/${file##*/}" "$file"
   elif [[ -f $file ]] && grep -Fxq "$marker" "$file"; then
     mv "$file" "$backup/failed-${file##*/}"
   fi
 done
 reload_nginx || echo "Проверьте системный nginx вручную." >&2
 if [[ $links_changed == 1 ]]; then
   if grep -qx SBA_LINKS_SERVICE=1 .env; then start_links; else stop_links; fi
 fi
 if [[ $apps_changed == 1 ]]; then
   docker compose up -d --no-deps --force-recreate backend bot worker
 fi
 exit "$result"
}
if [[ $mode == disable ]]; then
 [[ -f $site ]] || fail "Отсутствует ранее созданный конфиг $site."
 trap rollback EXIT
 apps_changed=1
 change_env ""
 docker compose up -d --no-deps --wait --wait-timeout 120 --force-recreate backend bot worker
 mv "$site" "$backup/disabled.conf"
 # Leave the HTTP challenge location for future renewals of the certificate.
 reload_nginx
 links_changed=1
 stop_links
 trap - EXIT
 echo "Возвращены прямые ссылки поставщика. HTTPS для подписок отключён."
 exit 0
fi

if [[ $(sed -n 's/^DOMAIN=//p' .env) == "$host" ]]; then
 fail "Этот адрес уже назначен сайту на 443. Укажите отдельный поддомен."
fi
listeners=$(ss -H -ltnp 'sport = :443')
if [[ -n $listeners ]] && grep -v '"nginx"' <<<"$listeners" >/dev/null; then
 fail "TCP 443 занят другим процессом. Проверьте sudo ss -ltnp 'sport = :443'. Ничего не остановлено."
fi
if [[ -n $(ss -H -ltn 'sport = :18443') ]] && ! docker compose --profile links port links 8000 2>/dev/null | grep -Fxq '127.0.0.1:18443'; then
 fail "Локальный порт 18443 занят."
fi
getent ahostsv4 "$host" >/dev/null || fail "Проверьте запись A для $host."
# An old SbaVPN vhost on 80 can also serve ACME for the new HTTPS listener.
reuse=0
if [[ -f $shared ]] && grep -Fxq "# sbavpn-shared-https $host" "$shared"; then reuse=1; fi
if nginx -T 2>/dev/null | awk -v h="$host" -v tls="$site:" -v acme="$acme:" -v shared="$shared:" -v reuse="$reuse" '
 /^# configuration file / { managed=($4==tls || $4==acme || (reuse && $4==shared)) }
 !managed {
   sub(/#.*/, "")
   gsub(/[;{}]/," & ",$0); n=split($0,lines,/[[:space:]]+/)
   for (i=1; i<=n; i++){
     if(lines[i] !~ /^[;{}]$/){ part=part " " lines[i]; continue }
     gsub(/^[[:space:]]+|[[:space:]]+$/, "", part)
     if (lines[i]=="{") {
       depth++
       if(part=="server"){ inside=depth; matchhost=0; listeners=0; publicport=0 }
     } else if (lines[i]=="}") {
       if (inside && depth==inside) {
         if(matchhost && (!listeners || publicport)) found=1
         inside=0
       }
       depth--
     } else if(inside && depth==inside){
       count=split(part,fields,/[[:space:]]+/)
       if(fields[1]=="listen"){
         listeners++
         if(fields[2] ~ /(^|:)(80|443)$/ || fields[2] !~ /[0-9]$/) publicport=1
       }
       if(fields[1]=="server_name") for(j=2;j<=count;j++) if(tolower(fields[j])==h) matchhost=1
     }
     part=""
   }
 }
 END {exit !found}'; then
 fail "Конфигурация nginx для $host уже существует. Выберите свободное имя."
fi
if ! command -v certbot >/dev/null; then
 apt-get update && apt-get install -y certbot
fi
echo "Сборка SbaVPN и резервное копирование БД"
prepare_update
SUBSCRIPTION_PUBLIC_ORIGIN=$base docker compose --profile links run --rm --no-deps -T links python -m backend.gateway
trap rollback EXIT
links_changed=1
SUBSCRIPTION_PROVIDER_IMPORT=$provider_import start_links

install -d -m755 "$root" "$root/.well-known" "$root/.well-known/acme-challenge"
if [[ $reuse == 0 ]]; then
 cat >"$acme" <<NGINX
$marker
server {
    listen 80;
    listen [::]:80;
    server_name $host;
    access_log off;
    error_log /dev/null crit;
    location ^~ /.well-known/acme-challenge/ { root $root; }
    location / { return 404; }
}
NGINX
 reload_nginx
fi
email=$(sed -n 's/^ACME_EMAIL=//p' .env)
opts=()
if [[ -n $email ]]; then opts=(-m "$email"); fi
umask 022
certbot certonly --webroot -w "$root" --cert-name "$host" -d "$host" --agree-tos --keep-until-expiring "${opts[@]}"
umask 077
install -d -m755 "$(dirname "$hook")"
cat >"$hook" <<HOOK
#!/bin/sh
$marker
[ "\$RENEWED_LINEAGE" = "/etc/letsencrypt/live/$host" ] || exit 0
nginx -t && systemctl reload nginx
HOOK
chmod 700 "$hook"
if systemctl cat certbot.timer >/dev/null 2>&1; then systemctl enable --now certbot.timer; fi
sed "s/__HOST__/$host/g" nginx/subscriptions.conf.template >"$site"
reload_nginx
check_https() {
 local code
 code=$(curl --noproxy '*' -fsS --connect-timeout 5 --max-time 12 --retry 3 --retry-all-errors --retry-delay 2 -o /dev/null -w '%{http_code}' "$@" "$base/api/connect/health")
 [[ $code == 204 ]] || fail "Проверка HTTPS вернула код $code."
}
check_https --resolve "$host:443:127.0.0.1"
check_https
apps_changed=1
change_env "$base"
start_apps
check_https
trap - EXIT
echo "Готово. Адрес подписок $base/sub/ · Проверка $base/api/connect/health (HTTP 204)"
if [[ $provider_import == 1 ]]; then
 echo "QR на странице открывает профиль поставщика. Для ограничений SbaVPN импортируйте адрес $base/sub/ из бота."
else
 echo "Ссылка и QR используют адрес SbaVPN. При ограничении откройте ссылку в браузере."
fi
echo "Откройте /subscriptions в боте. Ранее импортированные профили можно добавить заново по новой ссылке."
