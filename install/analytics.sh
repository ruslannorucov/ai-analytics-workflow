#!/usr/bin/env bash
# The one command of an installation. Works with the bash of Linux and of macOS (3.2).
set -euo pipefail
cd "$(dirname "$0")"

SETTINGS=settings.env
CONNECTIONS=connections.env
IMAGES=images.tar.gz

usage() {
  cat <<'TEXT'
Usage: ./analytics.sh <command>

  init             create settings.env with new passwords (once, first)
  start            start, or apply changed settings; the first time it also installs
  stop             stop everything; the data stays
  status           what is running, and the newest backup
  logs [service]   follow the messages (app, setup, refresh, backup, db)
  update           after unpacking a newer package over this folder: back up, then change over
  backup           make a backup now, in backups/
  restore <file>   replace all data with that of a backup
  refresh          bring the dashboards up to date now
  check-data [id]  check the data sources: connection, rights, template, personal data
  check-model      ask the AI model one question and say what works
  reset-owner <e-mail>   the only owner forgot the password: ask for the setup code again

Read README.md for the first installation.
TEXT
}

fail() { echo "[FAIL] $*" >&2; exit 1; }
say() { echo "[ .. ] $*"; }

# A value of a KEY=value file, without quotes; empty when it is missing.
value_of() { sed -n "s/^$2=//p" "$1" | tail -n 1 | sed "s/^'\(.*\)'\$/\1/; s/^\"\(.*\)\"\$/\1/"; }

new_secret() { (set +o pipefail; LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 32); }

compose() {
  HOST_USER="$(id -u):$(id -g)" docker compose --progress quiet --env-file package.env --env-file "$SETTINGS" -f compose.yml "$@"
}

need_docker() {
  command -v docker >/dev/null || fail "Docker is not installed."
  docker info >/dev/null 2>&1 || fail "Docker is not running, or this user may not use it."
  docker compose version >/dev/null 2>&1 || fail "Docker Compose (docker compose) is not installed."
  [ -f package.env ] || fail "package.env is missing: run this in the unpacked package."
}

need_settings() {
  [ -f "$SETTINGS" ] || fail "There is no $SETTINGS yet: run ./analytics.sh init first."
  local name
  for name in SETUP_CODE DB_ADMIN_PASSWORD ANALYTICS_DB_PASSWORD APP_DB_PASSWORD; do
    [ -n "$(value_of "$SETTINGS" "$name")" ] || fail "$name is empty in $SETTINGS (./analytics.sh init fills it in)."
  done
}

load_images() {
  local image
  for image in "$(value_of package.env APP_IMAGE)" "$(value_of package.env DB_IMAGE)"; do
    if ! docker image inspect "$image" >/dev/null 2>&1; then
      [ -f "$IMAGES" ] || fail "The image $image is not loaded and $IMAGES is missing."
      say "Loading the images of the package (this takes a minute)"
      docker load --input "$IMAGES"
      return
    fi
  done
}

# What the services expect to find. The application is another user of this machine: it has to be able to
# read data-sources/ and certificates/, which hold no secrets. Docker itself reads connections.env.
prepare_files() {
  mkdir -p backups data-sources certificates
  [ -f "$CONNECTIONS" ] || (umask 077; cp "$CONNECTIONS.example" "$CONNECTIONS")
  chmod -R a+rX data-sources certificates
}

# When the setup is the reason, Compose only says that it failed: show what it said.
up() {
  if ! compose up --detach --wait --remove-orphans; then
    compose logs --no-log-prefix --tail 60 setup 2>/dev/null | grep -F "[FAIL]" >&2 || true
    compose logs --no-log-prefix --tail 60 app 2>/dev/null | grep -E "^app\.[a-z.]+Error: " | tail -n 1 >&2 || true
    fail "It did not start. The messages above and ./analytics.sh logs say why."
  fi
}

address() {
  local host
  host="$(value_of "$SETTINGS" BIND_ADDRESS)"
  [ "$host" != 0.0.0.0 ] || host="$(hostname)"
  echo "http://${host:-127.0.0.1}:$(value_of "$SETTINGS" PORT | grep . || echo 8080)"
}

cmd_init() {
  [ ! -e "$SETTINGS" ] || fail "$SETTINGS exists already. Its passwords belong to the data, so it is not replaced."
  # New passwords would not open the database of an earlier installation on this machine.
  if command -v docker >/dev/null && docker volume inspect analytics_data >/dev/null 2>&1; then
    fail "This machine already has the data of an installation (volume analytics_data). Put its $SETTINGS here."
  fi
  (
    umask 077
    while IFS= read -r line || [ -n "$line" ]; do
      case "$line" in
        SETUP_CODE= | DB_ADMIN_PASSWORD= | ANALYTICS_DB_PASSWORD= | APP_DB_PASSWORD=) echo "$line$(new_secret)" ;;
        *) echo "$line" ;;
      esac
    done <settings.env.example >"$SETTINGS"
  )
  echo "[ OK ] $SETTINGS created. Fill in its first part, then run ./analytics.sh start"
}

cmd_start() {
  load_images
  say "Starting"
  up
  echo "[ OK ] It runs at $(address)"
  [ -n "$(value_of "$SETTINGS" GEMINI_API_KEY)$(value_of "$SETTINGS" LLM_BASE_URL)" ] ||
    echo "[NOTE] No AI model in $SETTINGS (GEMINI_API_KEY or LLM_BASE_URL): people can log in, but not analyse."
  echo "       A new installation asks for the setup code: SETUP_CODE in $SETTINGS"
}

cmd_status() {
  compose ps --all --format 'table {{.Service}}\t{{.State}}\t{{.Status}}'
  local newest
  newest="$(ls -t backups/analytics-*.dump 2>/dev/null | head -n 1 || true)"
  echo "Package: $(value_of package.env APP_IMAGE)"
  echo "Newest backup: ${newest:-none yet}"
}

cmd_backup() { compose run --rm --no-TTY backup now; }

cmd_update() {
  docker volume inspect analytics_data >/dev/null 2>&1 || fail "Nothing is installed yet: use ./analytics.sh start"
  load_images
  say "Backing up before the update"
  cmd_backup || fail "No update without a backup."
  say "Changing over"
  up
  echo "[ OK ] Updated. It runs at $(address)"
}

cmd_restore() {
  local name
  name="$(basename "${1:?Usage: ./analytics.sh restore <file in backups/>}")"
  [ -f "backups/$name" ] || fail "There is no backups/$name"
  if [ "${2:-}" != --yes ]; then
    printf 'All current data is replaced with that of %s. Type yes to go on: ' "$name"
    local answer
    read -r answer
    [ "$answer" = yes ] || fail "Nothing was changed."
  fi
  load_images
  # First the setup on whatever is there: on a new machine it creates the database roles.
  compose up --detach --wait db
  compose run --rm --no-TTY setup >/dev/null || fail "The database is not ready: ./analytics.sh logs db"
  compose stop app refresh backup
  if ! compose run --rm --no-TTY backup restore "$name"; then
    up
    fail "Nothing was changed, and it runs again."
  fi
  up # its setup brings the tables of an older backup up to date
  echo "[ OK ] It runs at $(address)"
}

# The site asks for the setup code again when no owner has a password (docs/logins.md).
cmd_reset_owner() {
  local email="${1:?Usage: ./analytics.sh reset-owner <e-mail>}" changed
  changed="$(compose exec --no-TTY db psql -U postgres -d analytics -qAt -v ON_ERROR_STOP=1 -v email="$email" <<'SQL'
WITH reset AS (
  UPDATE app.users SET password_hash = NULL WHERE lower(email) = lower(:'email') AND role = 'owner' RETURNING *
)
INSERT INTO app.audit_log (user_name, action, target_type, target_id, target_name, details)
SELECT 'The platform', 'owner.reset', 'user', id, name, jsonb_build_object('email', email) FROM reset RETURNING 1;
SQL
  )"
  [ -n "$changed" ] || fail "There is no owner with this e-mail address."
  echo "[ OK ] Open the site and use the setup code (SETUP_CODE in $SETTINGS) with the same e-mail address."
}

command="${1:-help}"
[ $# -eq 0 ] || shift
case "$command" in
  help | -h | --help) usage; exit 0 ;;
  init) cmd_init; exit 0 ;;
  start | stop | status | logs | update | backup | restore | refresh | check-data | check-model | reset-owner) ;;
  *) usage >&2; exit 2 ;;
esac
need_docker
need_settings
prepare_files # before every command: Compose reads all of its files, also to stop or to restore
case "$command" in
  start) cmd_start ;;
  stop) compose down ;;
  status) cmd_status ;;
  logs) compose logs --follow --tail 200 "$@" ;;
  update) cmd_update ;;
  backup) cmd_backup ;;
  restore) cmd_restore "$@" ;;
  reset-owner) cmd_reset_owner "$@" ;;
  check-data) load_images; compose run --rm --no-TTY --no-deps app python scripts/check_data_sources.py "$@" ;;
  check-model) load_images; compose run --rm --no-TTY --no-deps app python scripts/check_model.py ;;
  refresh) compose run --rm --no-TTY refresh python scripts/refresh_dashboards.py ;;
esac
