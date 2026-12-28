#!/bin/sh
# Daily copy of the database and decks. Add to cron:  15 2 * * *  /opt/vc-agent/deploy/backup.sh /opt/backups
set -eu
to="${1:?folder for the backups}"; day="$(date +%F)"; here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$to"; umask 077
run() { docker compose -f "$here/compose.yaml" --env-file "$here/.env" exec -T app "$@"; }
run vc backup /data/backup.db
run tar -C /data -czf - backup.db files inbox > "$to/vc-$day.tar.gz"
run rm /data/backup.db
tar -tzf "$to/vc-$day.tar.gz" > /dev/null   # stops here if the copy is broken
ls -1t "$to"/vc-*.tar.gz | tail -n +15 | xargs -r rm --
echo "Saved $to/vc-$day.tar.gz"
