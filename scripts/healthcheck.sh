#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
domain=$(sed -n 's/^DOMAIN=//p' .env)
docker compose ps
curl -fsS --retry 12 --retry-delay 4 --retry-all-errors "https://$domain/api/health"
for service in worker scheduler; do
 docker compose exec -T redis redis-cli exists "$service" | grep -qx 1
done
