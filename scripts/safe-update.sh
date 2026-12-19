#!/usr/bin/env bash
# Run from the checkout. Preserve the running app images and never rewind the DB.
set -euo pipefail
expected=
if (( $# )); then
 [[ $# == 2 && $1 == --expect && $2 =~ ^[0-9a-f]{40}$ ]] || { echo "Использование: bash scripts/safe-update.sh [--expect полный_SHA]" >&2; exit 2; }
 expected=$2
fi
cd "$(git rev-parse --show-toplevel)"
exec 9>.git/sba-update.lock
flock -n 9 || { echo "Обновление уже выполняется"; exit 1; }
branch=$(git branch --show-current)
case "$branch" in
 dot/rubles-097) ;;
 dot/sbavpn-0.9.17|dot/subscription-notices)
  [[ -n $expected ]] || { echo "Для ветки проверки требуется --expect с проверенным SHA"; exit 1; }
  ;;
 *) echo "Проверьте текущую ветку SbaVPN"; exit 1 ;;
esac
[[ -f .env && ! -L .env ]] || { echo "Проверьте файл .env"; exit 1; }
clean() { git diff --quiet && git diff --cached --quiet; }
clean || { echo "Сначала сохраните локальные изменения"; exit 1; }
git fetch origin "$branch"
old=$(git rev-parse HEAD)
new=$(git rev-parse FETCH_HEAD)
[[ -z $expected || $new == "$expected" ]] || { echo "Ветка изменилась: ожидали $expected, получен $new" >&2; exit 1; }
if [[ $old == "$new" ]]; then
 echo "Рабочая копия уже на $old; обновление не запускалось"
 exit 0
fi
git merge-base --is-ancestor "$old" "$new" || { echo "Ветки разошлись, требуется проверка"; exit 1; }
tag="rollback-$(date -u +%Y%m%d%H%M%S)-${old:0:12}"
pin() {
 local id
 id=$(docker compose ps -q "$1")
 [[ -n $id ]] || { echo "Сервис $1 не запущен"; exit 1; }
 docker image tag "$(docker inspect --format '{{.Image}}' "$id")" "$2:$tag"
}
pin backend sbavpn-api
pin website sbavpn-ui
echo "Сохранены образы с меткой $tag, версия $old"
git merge --ff-only --no-overwrite-ignore "$new"
if bash scripts/update-vpn.sh; then
 echo "Установлена версия $new"
 exit 0
fi
echo "Ошибка обновления. Проверяем возможность отката приложений." >&2
[[ $(git rev-parse HEAD) == "$new" ]] && clean || { echo "Файлы изменились во время установки, автоматический откат остановлен"; exit 1; }
if ! git diff --quiet "$old" "$new" -- docker-compose.yml; then
 echo "Конфигурация Docker Compose изменилась. Автоматический откат остановлен; сохранены образы $tag." >&2
 exit 1
fi
if ! git diff --quiet "$old" "$new" -- migrations; then
 old_version=$(git show "$old:bot/main.py" | sed -n 's/^VERSION = "\([0-9.]*\)"$/\1/p')
 new_version=$(git show "$new:bot/main.py" | sed -n 's/^VERSION = "\([0-9.]*\)"$/\1/p')
 # Only exact additions tested over these releases allow application rollback.
 changes=$(git diff --name-status --no-renames "$old" "$new" -- migrations)
 known=0
 if [[ $new_version == 0.9.17 ]]; then
  migration12=$(git rev-parse --verify "$new:migrations/versions/012.py" 2>/dev/null || :)
  migration13=$(git rev-parse --verify "$new:migrations/versions/013.py" 2>/dev/null || :)
  if [[ $migration12 == 6d87b4bea4090f48447830a8d34e6bf504c459ee ]]; then
   if [[ $old_version == 0.9.16 && $changes == $'A\tmigrations/versions/012.py' ]]; then
    known=1
   elif [[ $migration13 == 9300ce7f34dd89b25bfa558c63632dc2d0f3948b ]]; then
    if [[ $old_version == 0.9.17 && $changes == $'A\tmigrations/versions/013.py' ]] ||
       [[ $old_version == 0.9.16 && $changes == $'A\tmigrations/versions/012.py\nA\tmigrations/versions/013.py' ]]; then
     known=1
    fi
   fi
  fi
 fi
 if [[ $known != 1 ]]; then
  echo "Совместимость миграции с прежним кодом не установлена. Автоматический откат остановлен; сохранены образы $tag." >&2
  exit 1
 fi
fi
git reset --keep "$old"
for image in sbavpn-api sbavpn-ui; do docker image tag "$image:$tag" "$image:local"; done
apps=(backend worker scheduler bot website miniapp admin)
if grep -q '^SBA_LINKS_SERVICE=1' .env; then apps+=(links); fi
docker compose --profile links up -d --wait --wait-timeout 180 --no-deps --no-build --force-recreate "${apps[@]}"
echo "Приложения возвращены на $old. Схема и данные PostgreSQL сохранены." >&2
exit 1
