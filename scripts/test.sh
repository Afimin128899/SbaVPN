#!/usr/bin/env bash
# Disposable DB and Redis. Never loads the service .env file.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ ${1:-} == --ci-container ]]; then
 # Internal mode used only in the disposable Compose project (see ops/compose.ci.yml).
 [[ ${APP_ENV:-} = test && ${POSTGRES_PASSWORD:-} =~ ^[0-9a-f]{48}$ &&
    ${DATABASE_URL:-} == "postgresql+asyncpg://sba:$POSTGRES_PASSWORD@postgres:5432/sba_test" &&
    ${REDIS_URL:-} == "redis://redis:6379/0" && ${DOMAIN:-} == ci.invalid ]] || {
  echo 'Refusing to run destructive test fixtures outside the CI configuration.' >&2
  exit 2
 }
 command -v age >/dev/null
 command -v age-keygen >/dev/null
 pg_dump --version | grep -q ' 17\.'
 sql() { PGPASSWORD="$POSTGRES_PASSWORD" psql --no-password -X -v ON_ERROR_STOP=1 -h postgres -U sba -d sba_test; }
else
 prefix=sbatest-$(openssl rand -hex 5)
 password=$(openssl rand -hex 20)
 cleanup() {
   docker stop "$prefix-pg" "$prefix-redis" >/dev/null 2>&1 || true
 }
 trap cleanup EXIT
 docker run --rm -d --name "$prefix-pg" -e POSTGRES_DB=sba_test -e POSTGRES_PASSWORD="$password" -p 127.0.0.1::5432 postgres:17-alpine
 docker run --rm -d --name "$prefix-redis" -p 127.0.0.1::6379 redis:7-alpine
 ready=0
 for _ in {1..40}; do
  if docker exec "$prefix-pg" pg_isready -h 127.0.0.1 -U postgres >/dev/null && docker exec "$prefix-redis" redis-cli ping | grep -qx PONG; then
   ready=1
   break
  fi
  sleep 1
 done
 [[ $ready = 1 ]] || { echo 'Disposable PostgreSQL or Redis did not start.' >&2; exit 1; }
 pg=$(docker port "$prefix-pg" 5432/tcp)
 redis=$(docker port "$prefix-redis" 6379/tcp)
 export APP_ENV=test APP_SECRET="$(openssl rand -hex 36)" BOT_TOKEN="12345:$(openssl rand -hex 22)" BOT_USERNAME=TestBot DOMAIN=test.local MINI_APP_URL=https://test.local/mini/
 export DATABASE_URL="postgresql+asyncpg://postgres:$password@$pg/sba_test" REDIS_URL="redis://$redis/0"
 sql() { docker exec -i "$prefix-pg" psql --no-password -X -v ON_ERROR_STOP=1 -U postgres -d sba_test; }
fi
# Never let tests connect to the configured Telegram/VPN/payment providers.
export VPN_API_KEY= VPN_BOT_ID= HEXPARTNERS_API_KEY= HEXPARTNERS_WEBHOOK_SECRET= XROCKET_TOKEN= LAVE_API_KEY= XROCKET_WEBHOOK_SECRET= LAVE_WEBHOOK_SECRET= CRYPTO_TOKEN=
python -m alembic upgrade 007
sql <<'SQL'
INSERT INTO users (created,tg,name,username,invite,blocked,alerts,marketing,bonus)
 VALUES (1,42,'migration','','testoptout',false,false,false,0);
INSERT INTO settings (created,key,value) VALUES (1,'funding','{"minimum_rub":100,"manual_crypto":false}');
SQL
python -m alembic upgrade head
sql <<'SQL'
DO $$ BEGIN
 IF NOT EXISTS (SELECT 1 FROM settings WHERE key='funding' AND value->>'minimum_rub'='10' AND value->>'manual_crypto'='false')
 THEN RAISE EXCEPTION 'Funding migration failed'; END IF;
 IF NOT EXISTS (SELECT 1 FROM users WHERE invite='testoptout' AND NOT alerts AND NOT traffic_alerts AND NOT access_alerts)
 THEN RAISE EXCEPTION 'Subscription opt-out lost on upgrade'; END IF;
END $$;
DELETE FROM users WHERE invite='testoptout';
DELETE FROM settings WHERE key='funding';
SQL
python -m alembic check
if [[ ${1:-} == --ci-container ]]; then
 # Git-based updater scenarios run on the Actions host, not in the service image.
 python -m pytest -q -p no:cacheprovider --ignore=backend/tests/test_safe_update.py
else
 python -m pytest -q
fi
