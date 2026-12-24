#!/usr/bin/env bash
# GitHub runner only; runs no Telegram bot, workers, scheduler, public nginx, or provider traffic.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ ${GITHUB_ACTIONS:-} = true && ! -e .env ]] || {
 echo 'This runner requires a disposable GitHub Actions checkout with no .env file.' >&2
 exit 2
}
umask 077
export COMPOSE_PROJECT_NAME="sbaci-$(openssl rand -hex 8)"
export COMPOSE_FILE=docker-compose.yml:ops/compose.ci.yml
export SBA_BACKUP_DIR
tmp=$(mktemp -d)
SBA_BACKUP_DIR="$tmp/backups"
cleanup() {
 rc=$?
 if (( rc != 0 )); then docker compose ps --all || true; docker compose logs --tail 60 postgres redis backend website migrate || true; fi
 docker compose down --volumes --remove-orphans --timeout 5 || true
 rm -f -- .env
 rm -rf -- "$tmp"
 exit "$rc"
}
trap cleanup EXIT
password=$(openssl rand -hex 24)
cp .env.example .env
sed -i "s/^DOMAIN=.*/DOMAIN=ci.invalid/;s/^APP_ENV=production$/APP_ENV=test/;s/^APP_SECRET=$/APP_SECRET=$(openssl rand -hex 32)/;s/^BOT_TOKEN=$/BOT_TOKEN=12345:$(openssl rand -hex 22)/;s/^BOT_USERNAME=$/BOT_USERNAME=CiTestBot/;s/^POSTGRES_PASSWORD=$/POSTGRES_PASSWORD=$password/;s|postgres:5432/sba$|postgres:5432/sba_test|" .env
docker compose config --quiet
docker compose build migrate website
docker compose up -d --wait --wait-timeout 120 postgres redis
# Mount only the public example, never the CI .env or any production environment.
docker compose run --rm --no-deps -v "$PWD/.env.example:/app/.env.example:ro" \
 migrate bash scripts/test.sh --ci-container
docker compose up -d --wait --wait-timeout 120 backend website miniapp admin
docker compose exec -T backend python scripts/ci-smoke.py

age-keygen -o "$tmp/identity"
export SBA_BACKUP_RECIPIENT
SBA_BACKUP_RECIPIENT=$(age-keygen -y "$tmp/identity")
backup=$(bash scripts/backup-encrypted.sh)
bash scripts/verify-backup.sh "$backup" "$tmp/identity"
cp -- "$backup" "$tmp/corrupt.dump.age"
cp -- "$backup.sha256" "$tmp/corrupt.dump.age.sha256"
printf 'corrupt' >> "$tmp/corrupt.dump.age"
if bash scripts/verify-backup.sh "$tmp/corrupt.dump.age" "$tmp/identity"; then
 echo 'Verifier incorrectly accepted a corrupt archive.' >&2
 exit 1
fi

# Rehearse an app-image rollback over the migrated database with the 0.9.16 release.
# Do not downgrade DB migrations or replace Redis; no services use production credentials.
ref=b81c6502c6aa6b4cd3704af22f04fa898c976afe
mkdir "$tmp/previous"
git archive "$ref" | tar -xf - -C "$tmp/previous"
for image in api ui; do
 docker image tag "$COMPOSE_PROJECT_NAME-$image:ci" "$COMPOSE_PROJECT_NAME-$image:candidate"
done
docker build -t "$COMPOSE_PROJECT_NAME-api:ci" "$tmp/previous"
docker build -f "$tmp/previous/web/Dockerfile" -t "$COMPOSE_PROJECT_NAME-ui:ci" "$tmp/previous"
db_revision() {
 docker compose exec -T postgres psql --no-password -X -v ON_ERROR_STOP=1 -At -U sba -d sba_test -c 'SELECT version_num FROM alembic_version'
}
revision=$(db_revision)
docker compose up -d --wait --wait-timeout 120 --no-deps --force-recreate backend website miniapp admin
# Use candidate smoke code on host stdin; the previous image need not contain it.
docker compose exec -T backend python - < scripts/ci-smoke.py
[[ $(db_revision) == "$revision" ]]
for image in api ui; do
 docker image tag "$COMPOSE_PROJECT_NAME-$image:candidate" "$COMPOSE_PROJECT_NAME-$image:ci"
done
docker compose up -d --wait --wait-timeout 120 --no-deps --force-recreate backend website miniapp admin
docker compose exec -T backend python scripts/ci-smoke.py
[[ $(db_revision) == "$revision" ]]
