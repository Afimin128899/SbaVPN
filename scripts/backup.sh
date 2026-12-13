#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
mkdir -p backups
file="backups/sba-$(date -u +%Y%m%d-%H%M%S).dump"
docker compose exec -T postgres pg_dump -U sba -Fc sba > "$file.part"
docker compose exec -T postgres pg_restore -l < "$file.part" >/dev/null
mv "$file.part" "$file"
sha256sum "$file" > "$file.sha256"
echo "$file"
