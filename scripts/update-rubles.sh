#!/usr/bin/env bash
# Explicit opt-in. The general update script never changes provider settings.
set -euo pipefail
cd "$(dirname "$0")/.."
bash scripts/update-vpn.sh
docker compose exec -T backend python -m scripts.rubles "$@"
