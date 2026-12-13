#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
domain=$(sed -n 's/^DOMAIN=//p' .env)
docker compose ps
curl -fsS --retry 12 --retry-delay 4 --retry-all-errors "https://$domain/api/health"
for service in worker scheduler; do
 docker compose exec -T redis redis-cli exists "$service" | grep -qx 1
done
base=$(sed -n 's/^SUBSCRIPTION_PUBLIC_ORIGIN=//p' .env)
if grep -qx SBA_LINKS_SERVICE=1 .env && [[ -n $base ]]; then
 curl -fsS --max-time 10 --retry 2 "$base/api/connect/health" -o /dev/null
 echo "Подписки доступны на $base"
fi
