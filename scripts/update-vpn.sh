#!/usr/bin/env bash
# Upgrade an existing stack, keeping the host's public ports unchanged.
set -euo pipefail

prepare_update() {
 docker compose build migrate website
 bash scripts/backup.sh
 docker compose run --rm --no-deps migrate
}

start_apps() {
 docker compose up -d --wait --wait-timeout 180 --no-deps --force-recreate backend worker scheduler bot website miniapp admin
 docker compose exec -T bot python - <<'PY'
from bot.main import VERSION
from backend.integrations.hexpartners import api_key,sandbox
print("SbaVPN", VERSION, "·", ("Песочница" if sandbox() else "Боевой режим") if api_key() else "Не задан VPN_API_KEY")
PY
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
 cd "$(dirname "$0")/.."
 prepare_update
 if grep -q '^SBA_LINKS_SERVICE=1' .env; then
   docker compose --profile links up -d --wait --wait-timeout 90 --no-deps --force-recreate links
 fi
 start_apps
fi
