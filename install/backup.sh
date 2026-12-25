#!/usr/bin/env bash
# Runs inside the backup service (compose.yml): "now" makes one backup, "daily" one every day
# at BACKUP_TIME. ./analytics.sh backup and restore use it too.
set -euo pipefail
umask 077

backup_now() {
  local name file
  name="analytics-$(date +%Y-%m-%d_%H%M%S).dump"
  file="/backups/$name"
  # Under another name until it is complete and readable, so a broken file never looks like a backup.
  if pg_dump --format=custom --file="$file.partial" && pg_restore --list "$file.partial" >/dev/null; then
    mv "$file.partial" "$file"
    echo "[ OK ] backup $name ($(du -h "$file" | cut -f1))"
  else
    rm -f "$file.partial"
    echo "[FAIL] backup $name: see the message above; the older backups were kept" >&2
    return 1
  fi
  # Old ones go only after a new one is there.
  find /backups -maxdepth 1 -name 'analytics-*.dump' -mtime "+$BACKUP_KEEP_DAYS" -delete
}

daily() {
  [[ "$BACKUP_TIME" =~ ^([01][0-9]|2[0-3]):[0-5][0-9]$ ]] || { echo "[FAIL] BACKUP_TIME must look like 04:00" >&2; exit 1; }
  [[ "$BACKUP_KEEP_DAYS" =~ ^[0-9]+$ ]] || { echo "[FAIL] BACKUP_KEEP_DAYS must be a number" >&2; exit 1; }
  trap 'exit 0' TERM INT
  while true; do
    local next
    next=$(date -d "today $BACKUP_TIME" +%s)
    [ "$next" -gt "$(date +%s)" ] || next=$(date -d "tomorrow $BACKUP_TIME" +%s)
    echo "Next backup: $(date -d "@$next" '+%Y-%m-%d %H:%M %Z')"
    # In short steps: a computer that slept meanwhile (a laptop) makes the backup when it wakes up.
    # In the background: bash hears "stop" only between two commands, or while it waits.
    while [ "$(date +%s)" -lt "$next" ]; do
      sleep 30 &
      wait $!
    done
    backup_now || true
  done
}

# Into a new database first: until it is complete, the current one stays as it is.
restore() {
  local file="/backups/$1"
  psql -d postgres -v ON_ERROR_STOP=1 -q -c "DROP DATABASE IF EXISTS analytics_restore WITH (FORCE)" \
    -c "CREATE DATABASE analytics_restore"
  if ! pg_restore --exit-on-error --dbname=analytics_restore "$file"; then
    psql -d postgres -q -c "DROP DATABASE IF EXISTS analytics_restore WITH (FORCE)"
    echo "[FAIL] $1 could not be restored; the current data was not changed" >&2
    return 1
  fi
  # The two change places in one step; the old one goes last.
  psql -d postgres -v ON_ERROR_STOP=1 -q -c "DROP DATABASE IF EXISTS analytics_old WITH (FORCE)" \
    -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'analytics'" -o /dev/null
  psql -d postgres -v ON_ERROR_STOP=1 -q --single-transaction -c "ALTER DATABASE analytics RENAME TO analytics_old" \
    -c "ALTER DATABASE analytics_restore RENAME TO analytics"
  psql -d postgres -v ON_ERROR_STOP=1 -q -c "DROP DATABASE analytics_old WITH (FORCE)"
  echo "[ OK ] restored $1"
}

case "${1:-}" in
  now) backup_now ;;
  daily) daily ;;
  restore) restore "$2" ;;
  *) echo "Usage: backup.sh now | daily | restore <file>" >&2; exit 2 ;;
esac
