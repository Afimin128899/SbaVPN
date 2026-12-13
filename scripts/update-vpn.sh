#!/usr/bin/env bash
# Upgrade an existing stack, keeping the host's public ports unchanged.
set -euo pipefail
cd "$(dirname "$0")/.."
docker compose build migrate website
bash scripts/backup.sh
docker compose run --rm --no-deps migrate
docker compose up -d --wait --wait-timeout 180 --no-deps --force-recreate backend worker scheduler bot website miniapp admin
docker compose exec -T bot python - <<'PY'
from bot.main import VERSION
from backend.integrations.hexpartners import api_key,sandbox
print("SbaVPN", VERSION, "·", ("Песочница" if sandbox() else "Боевой режим") if api_key() else "Не задан VPN_API_KEY")
PY
