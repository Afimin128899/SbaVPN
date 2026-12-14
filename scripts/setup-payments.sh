#!/usr/bin/env bash
set +x
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
if [[ ${1:-} == --check ]]; then
  exec docker compose exec -T backend python -m scripts.payment_setup check
fi
if [[ $# == 0 ]]; then
  echo '1) xRocket   2) Crypto Pay (@send)   3) СБП через администратора   4) Обе криптокассы   5) Все'
  read -rp 'Что настроить? ' choice
  case "$choice" in
    1) set -- --xrocket ;;
    2) set -- --crypto-pay ;;
    3) set -- --sbp ;;
    4) set -- --xrocket --crypto-pay ;;
    5) set -- --xrocket --crypto-pay --sbp ;;
    *) exit 1 ;;
  esac
fi
[[ -f .env && ! -L .env ]] || { echo 'Нужен существующий файл .env'; exit 1; }
exec 9>.env.payment-lock
flock -n 9 || { echo 'Настройка уже выполняется'; exit 1; }
echo 'Включится рублёвый режим бота. Приложения будут пересозданы. Цены не изменятся.'
methods=$(python3 -m scripts.payment_env "$@")
read -ra selected <<< "$methods"
backup=$(mktemp .env.before-payments.XXXXXXXX)
cp .env "$backup"
echo "Резервная копия настроек: $backup"
rollback() {
  if [[ -f .env.payments-new ]]; then
    unlink .env.payments-new
  else
    cp "$backup" .env
    echo 'Восстановлен предыдущий .env'
  fi
}
trap rollback EXIT
mv .env.payments-new .env
docker compose config --quiet
source scripts/update-vpn.sh
prepare_update
docker compose run --rm --no-deps migrate python -m scripts.payment_setup preflight "${selected[@]}"
trap - EXIT
echo 'Если запуск прервётся, повторите настройку. Для отката восстановите копию .env и запустите bash scripts/update-vpn.sh.'
start_apps
docker compose exec -T backend python -m scripts.payment_setup enable "${selected[@]}"
