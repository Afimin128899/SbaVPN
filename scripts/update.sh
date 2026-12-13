#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
bash scripts/backup.sh
docker compose build --pull migrate website
docker compose --profile links stop links worker scheduler bot backend
docker compose run --rm migrate
if grep -q '^SBA_LINKS_SERVICE=1' .env; then
 docker compose --profile links up -d --wait --no-deps --force-recreate links
fi
docker compose up -d --force-recreate backend bot worker scheduler website miniapp admin nginx
bash scripts/healthcheck.sh
