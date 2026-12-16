#!/usr/bin/env bash
# Produce an age-encrypted PostgreSQL dump without writing plaintext to disk.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077

recipient=${SBA_BACKUP_RECIPIENT:-}
if [[ -z $recipient && -f .env ]]; then
 recipient=$(sed -n 's/^BACKUP_AGE_RECIPIENT=//p' .env)
fi
[[ $recipient =~ ^age1[023456789acdefghjklmnpqrstuvwxyz]{58}$ ]] || {
 echo 'Set BACKUP_AGE_RECIPIENT to a public age recipient; no backup created.' >&2
 exit 2
}
command -v age >/dev/null
directory=${SBA_BACKUP_DIR:-"$PWD/backups/encrypted"}
[[ $directory = /* ]] || { echo 'SBA_BACKUP_DIR must be absolute.' >&2; exit 2; }
mkdir -p -- "$directory"
[[ ! -L $directory && $(stat -c '%u:%a' -- "$directory") = "$EUID:700" ]] || {
 echo 'The backup directory must be owned by this user with mode 0700, not a symlink.' >&2
 exit 2
}
exec 9>"$directory/.backup.lock"
flock -n 9 || { echo 'A backup is already running.' >&2; exit 1; }

part=$(mktemp "$directory/.backup.XXXXXXXX")
manifest=
trap 'rm -f -- "$part" ${manifest:+"$manifest"}' EXIT
manifest=$(mktemp "$directory/.sha256.XXXXXXXX")
name="sba-$(date -u +%Y%m%dT%H%M%SZ)-${part##*.}.dump.age"
# Docker uses the already configured project; SQL credentials never leave it.
docker compose exec -T postgres sh -ec 'exec pg_dump --no-password -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB"' |
 age --encrypt --recipient "$recipient" > "$part"
[[ -s $part ]]
checksum=$(sha256sum < "$part")
printf '%s  %s\n' "${checksum%% *}" "$name" > "$manifest"
# A ciphertext is discoverable as complete only after both files are in place.
mv -- "$manifest" "$directory/$name.sha256"
mv -- "$part" "$directory/$name"
printf '%s\n' "$directory/$name"
