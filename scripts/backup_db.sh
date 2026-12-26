#!/bin/sh
# Nightly backup of the jobintel and metabase databases from the hive-postgres container.
# Keeps 14 days of compressed dumps in ~/career_intel/backups/. Run by cron.
set -eu
DEST="$HOME/career_intel/backups"
STAMP=$(date +%Y-%m-%d)
umask 077
mkdir -p "$DEST"
for DB in jobintel metabase; do
    OUT="$DEST/${DB}_${STAMP}.sql.gz"
    docker exec hive-postgres pg_dump -U n8n --no-owner "$DB" | gzip > "$OUT.tmp"
    mv "$OUT.tmp" "$OUT"
    echo "$(date '+%F %T') backed up $DB -> $OUT ($(du -h "$OUT" | cut -f1))"
done
find "$DEST" -name '*.sql.gz' -mtime +14 -delete
