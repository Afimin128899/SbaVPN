#!/usr/bin/env bash
# One-shot production health probe; only a configured dead-man monitor sees a heartbeat.
set -euo pipefail
cd "$(dirname "$0")/.."
failed=0
fail() { printf 'SbaVPN check failed: %s\n' "$1" >&2; failed=1; }
value() { sed -n "s/^$1=//p" .env; }
probe() {
 local status
 status=$(curl --proto '=https' --silent --fail --connect-timeout 4 --max-time 10 \
  --output /dev/null --write-out '%{http_code}' "$1") && [[ $status = 200 ]]
}

for percentage in "${SBA_MAX_DISK_PCT:-85}" "${SBA_MIN_MEM_PCT:-10}" "${SBA_MAX_CPU_PCT:-95}"; do
 [[ $percentage =~ ^([1-9][0-9]?|100)$ ]] || { echo 'Invalid host threshold.' >&2; exit 2; }
done
disk=$(df -P . | awk 'END { gsub(/%/, "", $5); print $5 }')
memory=$(awk '/^MemTotal:/ { total=$2 } /^MemAvailable:/ { available=$2 } END { if (total) printf "%d", available*100/total }' /proc/meminfo)
[[ $disk =~ ^[0-9]+$ && $disk -lt ${SBA_MAX_DISK_PCT:-85} ]] || fail 'disk'
[[ $memory =~ ^[0-9]+$ && $memory -ge ${SBA_MIN_MEM_PCT:-10} ]] || fail 'available memory'

# Aggregate host CPU over a five-second window; idle and I/O wait are not busy time.
cpu_sample() {
 awk 'NR == 1 && $1 == "cpu" && NF >= 9 {
  for (i = 2; i <= 9; i++) total += $i
  printf "%.0f %.0f\n", total, $5 + $6
 }' /proc/stat
}
if read -r total_a quiet_a < <(cpu_sample) && sleep 5 &&
   read -r total_b quiet_b < <(cpu_sample) &&
   [[ $total_a =~ ^[0-9]+$ && $total_b =~ ^[0-9]+$ && $quiet_a =~ ^[0-9]+$ && $quiet_b =~ ^[0-9]+$ ]] &&
   (( total_b > total_a && quiet_b >= quiet_a && quiet_b - quiet_a <= total_b - total_a )); then
 busy=$(( 100 * (total_b - total_a - quiet_b + quiet_a) / (total_b - total_a) ))
 (( busy <= ${SBA_MAX_CPU_PCT:-95} )) || fail "CPU busy: $busy%"
else
 fail 'CPU measurement unavailable'
fi

services=(postgres redis backend worker scheduler bot website miniapp admin)
if [[ $(value SBA_LINKS_SERVICE) == 1 ]]; then services+=(links); fi
for service in "${services[@]}"; do
 id=$(docker compose --profile links ps -q "$service" 2>/dev/null) || id=
 status=
 if [[ -n $id ]]; then
  status=$(docker inspect --format '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$id" 2>/dev/null) || status=
 fi
 [[ $status = 'running healthy' ]] || fail "$service"
done
domain=$(value DOMAIN)
if [[ $domain =~ ^[a-zA-Z0-9.-]+$ ]]; then
 probe "https://$domain/" || fail 'website HTTPS'
 probe "https://$domain/api/health" || fail 'API HTTPS'
else
 fail 'domain configuration'
fi
if [[ $(value SBA_LINKS_SERVICE) == 1 ]]; then
 origin=$(value SUBSCRIPTION_PUBLIC_ORIGIN)
 if [[ $origin =~ ^https://[a-zA-Z0-9.-]+$ ]]; then
  probe "$origin/api/connect/health" || fail 'subscription HTTPS'
 else
  fail 'subscription origin configuration'
 fi
fi
directory=${SBA_BACKUP_DIR:-"$PWD/backups/encrypted"}
minutes=${SBA_BACKUP_MAX_AGE_MINUTES:-1620}
[[ $minutes =~ ^[1-9][0-9]{0,4}$ ]] || { echo 'Invalid backup age threshold.' >&2; exit 2; }
fresh=0
if [[ -d $directory ]]; then
 backup_disk=$(df -P -- "$directory" | awk 'END { gsub(/%/, "", $5); print $5 }')
 [[ $backup_disk =~ ^[0-9]+$ && $backup_disk -lt ${SBA_MAX_DISK_PCT:-85} ]] || fail 'backup disk'
 while IFS= read -r -d '' candidate; do
  if [[ -s $candidate && -s $candidate.sha256 ]]; then fresh=1; break; fi
 done < <(find "$directory" -maxdepth 1 -type f -name 'sba-*.dump.age' -mmin "-$minutes" -print0)
fi
[[ $fresh = 1 ]] || fail 'no recent encrypted backup'
[[ $failed = 0 ]] || exit 1

if [[ -n ${SBA_MONITOR_PING_FILE:-} ]]; then
 path=$SBA_MONITOR_PING_FILE
 [[ -f $path && ! -L $path && $(stat -c '%u:%a' -- "$path") = "$EUID:600" ]] || {
  echo 'Monitor heartbeat file must be owned by this user with mode 0600.' >&2
  exit 2
 }
 url=$(cat -- "$path")
 # Limit the secret to a plain HTTPS URL and keep it out of process arguments and logs.
 [[ $url =~ ^https://[a-zA-Z0-9.-]+(/[a-zA-Z0-9._~/?=\&%+-]*)?$ ]] || {
  echo 'Invalid monitor heartbeat URL.' >&2
  exit 2
 }
 printf 'url = "%s"\n' "$url" |
  curl --proto '=https' --silent --fail --connect-timeout 4 --max-time 10 --output /dev/null --config - || {
   echo 'Failed to send monitor heartbeat.' >&2
   exit 1
  }
fi
printf 'SbaVPN health checks passed.\n'
