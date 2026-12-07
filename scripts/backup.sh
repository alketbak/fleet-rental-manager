#!/bin/sh
# Nightly pg_dump of the rental database, keeping the last $BACKUP_KEEP_DAYS days.
#
# Runs in the `backup` container of compose.prod.yml (postgres image, so pg_dump matches the server).
# Connection settings come from the standard PG* environment variables.
#
#   sh backup.sh        wait for $BACKUP_TIME every day, then back up (the container's normal mode)
#   sh backup.sh now    back up once, right away
set -eu

BACKUP_DIR="${BACKUP_DIR:-/backups}"
BACKUP_TIME="${BACKUP_TIME:-03:00}"
BACKUP_KEEP_DAYS="${BACKUP_KEEP_DAYS:-14}"

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') backup: $*"; }

backup() {
    stamp="$(date '+%Y-%m-%d_%H%M')"
    final="$BACKUP_DIR/rental-$stamp.dump"
    partial="$final.partial"
    # Custom format (-Fc): compressed, restored with pg_restore.
    if pg_dump --format=custom --file="$partial" "$PGDATABASE"; then
        mv "$partial" "$final"
        log "saved $final ($(du -h "$final" | cut -f1))"
    else
        rm -f "$partial"
        log "FAILED"
        return 1
    fi
    # Delete dumps older than BACKUP_KEEP_DAYS days.
    find "$BACKUP_DIR" -name 'rental-*.dump' -type f -mtime "+$((BACKUP_KEEP_DAYS - 1))" -print -delete \
        | while read -r old; do log "deleted old $old"; done
}

mkdir -p "$BACKUP_DIR"

if [ "${1:-}" = "now" ]; then
    backup
    exit
fi

log "daily backups at $BACKUP_TIME ($(date +%Z)), keeping $BACKUP_KEEP_DAYS days, in $BACKUP_DIR"
while true; do
    now="$(date +%s)"
    next="$(date -d "today $BACKUP_TIME" +%s)"
    if [ "$next" -le "$now" ]; then
        next="$(date -d "tomorrow $BACKUP_TIME" +%s)"
    fi
    sleep "$((next - now))"
    backup || true # a failed night is logged; try again tomorrow
done
