#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
exec 9>.git/sba-update.lock
flock -n 9 || exit 1
[[ -t 0 && -f .env && ! -L .env ]] || { echo "Нужны терминал и файл .env"; exit 1; }
python3 - <<'PY'
import getpass, http.client, json, os, re, tempfile
from pathlib import Path
p=Path(".env")
data=p.read_text()
key=getpass.getpass("Новый боевой ключ HexPartners (ввод скрыт) → ").strip()
if key.startswith("sb_") or not re.fullmatch(r"[a-zA-Z0-9._~-]{16,256}",key):
    raise SystemExit("Проверьте формат боевого ключа")
try:
    conn=http.client.HTTPSConnection("api.relayhub.surf",timeout=12)
    conn.request("GET","/api/v1/vpn/plans",headers={"Authorization":"Bearer "+key})
    r=conn.getresponse()
    if r.status!=200 or r.getheader("X-Sandbox")=="true" or not isinstance(json.load(r)["plans"],list):
        raise ValueError()
except Exception:
    raise SystemExit("Не удалось подтвердить ключ. Настройки не изменены.")
lines=[x for x in data.splitlines() if not re.match(r"^\s*(?:export\s+)?(?:VPN_API_KEY|HEXPARTNERS_API_KEY)\s*=",x)]
with tempfile.NamedTemporaryFile("w",dir=".",prefix=".env.",delete=False) as f:
    f.write("\n".join(lines+["VPN_API_KEY="+key,"HEXPARTNERS_API_KEY=",""]))
    os.fchown(f.fileno(),p.stat().st_uid,p.stat().st_gid)
    f.flush()
    os.fsync(f.fileno())
os.replace(f.name,p)
PY
docker compose up -d --wait --wait-timeout 180 --no-deps --no-build --force-recreate backend worker scheduler bot
echo "Проверьте баланс в админке и отзовите старый ключ в HexPartners."
