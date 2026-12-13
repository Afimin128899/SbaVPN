#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
[[ "${2:-}" == '--replace-database' ]] || { echo 'Заменит базу! restore.sh backups/имя.dump --replace-database'; exit 2; }
sha256sum -c "$1.sha256"
docker compose --profile links stop links nginx backend bot worker scheduler
bash scripts/backup.sh
docker compose exec -T postgres pg_restore --single-transaction --exit-on-error --clean --if-exists --no-owner -U sba -d sba < "$1"
docker compose exec -T postgres psql -U sba -v ON_ERROR_STOP=1 -c 'DELETE FROM user_sessions'
docker compose exec -T redis redis-cli FLUSHDB
docker compose run --rm migrate
echo 'Сверьте платежи и очередь перед запуском приложений. Для текущих портов используйте bash scripts/update-vpn.sh и запустите ваш HTTPS-прокси.'
