#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
bash scripts/backup.sh
docker compose build --pull migrate website
docker compose stop worker scheduler bot backend
docker compose run --rm migrate
docker compose up -d --force-recreate backend bot worker scheduler website miniapp admin nginx
bash scripts/healthcheck.sh
