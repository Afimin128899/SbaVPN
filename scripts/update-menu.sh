#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
docker compose build migrate website
docker compose up -d --no-deps --force-recreate backend worker bot website miniapp
docker compose exec -T bot python - <<'PY'
from bot.main import VERSION,menu
from backend.assets import images
from bot.icons import files
assert images["support"]=="22_support.png" and len(files)==22
print("SbaVPN", VERSION, menu()[0][0].text, images["support"], "PNG:",len(files))
PY
echo 'Откройте личный чат бота с аккаунта ADMIN_IDS. Отправьте /version и /start. Если иконок нет, отправьте /icons.'
