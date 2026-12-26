#!/usr/bin/env bash
# Installs a handed-over file on this machine the way a customer's IT does, uses it, breaks it
# and repairs it. Needs Docker; leaves nothing behind.
#
#   packages/test_install.sh dist/analytics-bank-0.5.0-1a2b3c4d-amd64.tar.gz
set -euo pipefail

FILE="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
WORK="$(mktemp -d)"
PORT=18080
URL="http://127.0.0.1:$PORT"
JAR="$WORK/cookies"

if docker volume inspect analytics_data >/dev/null 2>&1; then
  echo "[FAIL] this machine has an installation (volume analytics_data); the test would delete it" >&2
  exit 1
fi
cleanup() {
  local code=$?
  if [ -d "$WORK/analytics" ]; then
    cd "$WORK/analytics"
    [ $code -eq 0 ] || HOST_USER=0:0 docker compose --env-file package.env --env-file settings.env logs --tail 60 || true
    HOST_USER=0:0 docker compose --env-file package.env --env-file settings.env down --volumes >/dev/null 2>&1 || true
  fi
  rm -rf "$WORK"
  [ $code -eq 0 ] && echo "All install checks passed." || echo "[FAIL] the install test stopped here" >&2
}
trap cleanup EXIT

ok() { echo "[ OK ] $*"; }
check() { local name="$1"; shift; "$@" || { echo "[FAIL] $name" >&2; exit 1; }; ok "$name"; }
refused() { ! "$@" >/dev/null 2>&1; }
api() { curl --silent --show-error --fail --max-time 60 --cookie "$JAR" --cookie-jar "$JAR" "$@"; }
json() { python3 -c "import json, sys; print(json.load(sys.stdin)$1)"; }
container() { docker ps --quiet --filter label=com.docker.compose.project=analytics --filter "label=com.docker.compose.service=$1"; }
uploads() { api "$URL/api/uploads" | json "['items'].__len__()"; }

# -- install --
mkdir "$WORK/unpacked"
tar -xzf "$FILE" -C "$WORK/unpacked"
mv "$WORK/unpacked"/* "$WORK/analytics"
cd "$WORK/analytics"
check "start asks for the settings first" refused ./analytics.sh start
# As on a machine that never saw the images: they have to come from the file.
docker image rm --force "$(sed -n 's/^APP_IMAGE=//p' package.env)" "$(sed -n 's/^DB_IMAGE=//p' package.env)" >/dev/null
./analytics.sh init
check "settings.env is private" test "$(stat -c %a settings.env)" = 600
check "init does not replace the settings" refused ./analytics.sh init
sed -i "s/^PORT=.*/PORT=$PORT/; s/^TIME_ZONE=.*/TIME_ZONE=Asia\/Baku/" settings.env
./analytics.sh start
check "the platform is healthy" test "$(api "$URL/api/health" | json "['status']")" = ok
check "the interface opens" sh -c "curl -sf $URL/ | grep -q '<div id=\"root\"'"

# -- access --
check "the application has no owner password" refused docker exec "$(container app)" sh -c 'env | grep -q DATABASE_ADMIN_URL'
check "the application is not root" test "$(docker exec "$(container app)" id -u)" != 0
check "the database has no open port" test -z "$(docker port "$(container db)")"
check "the database reaches nothing outside" refused docker exec "$(container db)" bash -c 'timeout 5 bash -c "</dev/tcp/1.1.1.1/443"'
check "only this machine can open it" test "$(docker port "$(container app)" 8000)" = "127.0.0.1:$PORT"

# -- use --
code="$(sed -n 's/^SETUP_CODE=//p' settings.env)"
api -H 'Content-Type: application/json' -o /dev/null "$URL/api/auth/setup" \
  -d "{\"code\":\"$code\",\"email\":\"it@bank.example\",\"name\":\"IT\",\"password\":\"a long enough password\"}"
ok "the setup code creates the owner"
printf 'branch,overdue\nNorth,12\nSouth,7\n' >"$WORK/loans.csv"
api -o /dev/null --data-binary "@$WORK/loans.csv" "$URL/api/uploads?filename=loans.csv"
check "a file can be uploaded" test "$(uploads)" = 1
login="{\"email\":\"it@bank.example\",\"password\":\"a long enough password\"}"
./analytics.sh reset-owner it@bank.example
check "a forgotten owner password is reset" refused curl -sf -H 'Content-Type: application/json' -d "$login" "$URL/api/auth/login"
check "the site asks for the setup code again" test "$(curl -s "$URL/api/auth/session" | json "['setup']")" = needed
api -H 'Content-Type: application/json' -o /dev/null "$URL/api/auth/setup" \
  -d "{\"code\":\"$code\",\"email\":\"it@bank.example\",\"name\":\"IT\",\"password\":\"a long enough password\"}"
actions="$(api "$URL/api/audit?limit=200" | json "['items'].__str__()")"
for action in owner.created file.uploaded owner.reset login; do
  check "the activity log has $action" grep -q "'action': '$action'" <<<"$actions"
done
./analytics.sh refresh
ok "the dashboards can be refreshed"
check "the nightly jobs wait for their time" sh -c \
  "docker logs $(container refresh) 2>&1 | grep -q 'Next run: .* 03:00 +04' && docker logs $(container backup) 2>&1 | grep -q 'Next backup: .* 04:00 +04'"

# -- backup, stop, restore --
./analytics.sh backup
backup="$(ls backups)"
check "the backup is private and ours" test "$(stat -c '%a %u' "backups/$backup")" = "600 $(id -u)"
api -o /dev/null --data-binary "@$WORK/loans.csv" "$URL/api/uploads?filename=second.csv"
./analytics.sh stop
./analytics.sh start
check "the data survives a stop, the login too" test "$(uploads)" = 2
head -c 2000 "backups/$backup" >backups/analytics-broken.dump
check "a broken backup is refused" refused ./analytics.sh restore analytics-broken.dump --yes
check "and nothing was changed" test "$(uploads)" = 2
rm backups/analytics-broken.dump
./analytics.sh restore "$backup" --yes
check "a restore brings the older data back" test "$(uploads)" = 1

# -- update, and a new machine --
old="$(sed -n 's/^APP_IMAGE=//p' package.env)"
docker tag "$old" "$old-next" # stands for the image of a newer package
sed -i "s/^APP_IMAGE=.*/&-next/" package.env
./analytics.sh update
check "the new version runs" test "$(docker inspect --format '{{.Config.Image}}' "$(container app)")" = "$old-next"
check "an update makes a backup and keeps the data" test "$(uploads) $(ls backups | wc -l)" = "1 2"
./analytics.sh stop
docker volume rm analytics_data >/dev/null
./analytics.sh restore "$backup" --yes
check "a new machine gets everything from the backup and settings.env" test "$(uploads)" = 1
check "with the same access rules" sh -c \
  "HOST_USER=0:0 docker compose --env-file package.env --env-file settings.env run --rm -T setup | grep -q '31/31 checks passed'"
./analytics.sh status
