#!/usr/bin/env bash
# Disposable DB and Redis. Never loads the service .env file.
set -euo pipefail
cd "$(dirname "$0")/.."
prefix=sbatest-$(openssl rand -hex 5)
password=$(openssl rand -hex 20)
cleanup() {
  docker stop "$prefix-pg" "$prefix-redis" >/dev/null 2>&1 || true
}
trap cleanup EXIT
docker run --rm -d --name "$prefix-pg" -e POSTGRES_DB=sba_test -e POSTGRES_PASSWORD="$password" -p 127.0.0.1::5432 postgres:17-alpine
docker run --rm -d --name "$prefix-redis" -p 127.0.0.1::6379 redis:7-alpine
for n in {1..30}; do
 if docker exec "$prefix-pg" pg_isready -h 127.0.0.1 -U postgres >/dev/null; then break; fi
 sleep 1
done
pg=$(docker port "$prefix-pg" 5432/tcp)
redis=$(docker port "$prefix-redis" 6379/tcp)
export APP_ENV=test APP_SECRET="$(openssl rand -hex 36)" BOT_TOKEN="12345:$(openssl rand -hex 22)" BOT_USERNAME=TestBot DOMAIN=test.local MINI_APP_URL=https://test.local/mini/
export DATABASE_URL="postgresql+asyncpg://postgres:$password@$pg/sba_test" REDIS_URL="redis://$redis/0"
export VPN_API_KEY= VPN_BOT_ID= HEXPARTNERS_API_KEY= HEXPARTNERS_WEBHOOK_SECRET= XROCKET_TOKEN= LAVE_API_KEY= XROCKET_WEBHOOK_SECRET= LAVE_WEBHOOK_SECRET= CRYPTO_TOKEN=
python -m alembic upgrade 007
docker exec -i "$prefix-pg" psql -v ON_ERROR_STOP=1 -U postgres -d sba_test <<'SQL'
INSERT INTO settings (created,key,value) VALUES (1,'funding','{"minimum_rub":100,"manual_crypto":false}');
SQL
python -m alembic upgrade head
docker exec -i "$prefix-pg" psql -v ON_ERROR_STOP=1 -U postgres -d sba_test <<'SQL'
DO $$ BEGIN
 IF NOT EXISTS (SELECT 1 FROM settings WHERE key='funding' AND value->>'minimum_rub'='10' AND value->>'manual_crypto'='false')
 THEN RAISE EXCEPTION 'Funding migration failed'; END IF;
END $$;
DELETE FROM settings WHERE key='funding';
SQL
python -m alembic check
python -m pytest -q
