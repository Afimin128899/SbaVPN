#!/usr/bin/env bash
# Run on a separate trusted verifier. Does not read .env or access live PostgreSQL.
set -euo pipefail
backup=${1:-}
identity=${2:-}
if [[ $# != 2 || ! -f $backup || ! -f $backup.sha256 || ! -f $identity ]]; then
 echo 'Usage: verify-backup.sh BACKUP.dump.age AGE_IDENTITY_FILE' >&2
 exit 2
fi
[[ ! -L $identity && $(stat -c '%u:%a' -- "$identity") =~ ^$EUID:(400|600)$ ]] || {
 echo 'Identity must be owned by this user with mode 0400 or 0600.' >&2
 exit 2
}
expected=$(cut -d ' ' -f1 < "$backup.sha256")
actual=$(sha256sum < "$backup")
[[ $expected =~ ^[0-9a-f]{64}$ && $expected = "${actual%% *}" ]] || {
 echo 'Encrypted backup checksum failed.' >&2
 exit 1
}
prefix="sba-restore-check-$(openssl rand -hex 12)"
# Never mount the backup files or identity in the container. No network or ports.
docker run -d --rm --name "$prefix" --network none \
 -e POSTGRES_DB=sba_restore -e POSTGRES_HOST_AUTH_METHOD=trust postgres:17-alpine >/dev/null
trap 'docker stop --time 2 "$prefix" >/dev/null 2>&1 || true' EXIT
ready=0
for _ in {1..45}; do
 if docker exec "$prefix" pg_isready -h 127.0.0.1 -U postgres -d sba_restore >/dev/null 2>&1; then
  ready=1
  break
 fi
 sleep 1
done
[[ $ready = 1 ]] || { echo 'Isolated PostgreSQL did not start.' >&2; exit 1; }
age --decrypt --identity "$identity" -- "$backup" |
 docker exec -i "$prefix" pg_restore --no-password --single-transaction --exit-on-error \
  --no-owner --no-acl -U postgres -d sba_restore
docker exec -i "$prefix" psql --no-password -X -v ON_ERROR_STOP=1 -At -U postgres -d sba_restore <<'SQL'
DO $$
BEGIN
 IF (SELECT count(*) FROM alembic_version) <> 1 THEN
   RAISE EXCEPTION 'Missing or ambiguous Alembic revision';
 END IF;
 PERFORM count(*) FROM users;
 PERFORM count(*) FROM orders;
 PERFORM count(*) FROM payments;
 PERFORM count(*) FROM subscriptions;
END
$$;
SELECT 'Restored and checked data tables; Alembic revision: ' || version_num FROM alembic_version;
SQL
