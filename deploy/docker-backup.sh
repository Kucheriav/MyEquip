#!/usr/bin/env bash
# Back up the Dockerised MyEquip: MySQL dump plus uploaded photos.
#
# Usage (from the project root next to docker-compose.yml):
#   deploy/docker-backup.sh [backup_dir]
#
# Optional environment variables:
#   BACKUP_DIR      default ./backups
#   KEEP_DAYS       default 14
#   COMPOSE_ENV_FILE  pass `--env-file <file>` to docker compose
set -euo pipefail

BACKUP_DIR="${1:-${BACKUP_DIR:-$(pwd)/backups}}"
KEEP_DAYS="${KEEP_DAYS:-14}"
STAMP="$(date +%Y%m%d-%H%M%S)"
mkdir -p "$BACKUP_DIR"

COMPOSE=(docker compose)
if [ -n "${COMPOSE_ENV_FILE:-}" ]; then
    COMPOSE+=(--env-file "$COMPOSE_ENV_FILE")
fi

DB_FILE="$BACKUP_DIR/myequip-db-$STAMP.sql.gz"
UPLOADS_FILE="$BACKUP_DIR/myequip-uploads-$STAMP.tar.gz"
trap 'rm -f "$DB_FILE.tmp" "$UPLOADS_FILE.tmp"' EXIT

echo "Dumping MySQL into $DB_FILE ..."
"${COMPOSE[@]}" exec -T db sh -c \
    'exec mysqldump --single-transaction --quick --routines --triggers --no-tablespaces --set-gtid-purged=OFF -u"$MYSQL_USER" -p"$MYSQL_PASSWORD" "$MYSQL_DATABASE"' \
    | gzip -c > "$DB_FILE.tmp"
mv "$DB_FILE.tmp" "$DB_FILE"

echo "Archiving uploaded photos into $UPLOADS_FILE ..."
"${COMPOSE[@]}" exec -T app tar -C /app -czf - data \
    > "$UPLOADS_FILE.tmp"
mv "$UPLOADS_FILE.tmp" "$UPLOADS_FILE"

trap - EXIT

find "$BACKUP_DIR" -type f -name 'myequip-*.gz' -mtime "+$KEEP_DAYS" -delete

echo "Done:"
ls -lh "$BACKUP_DIR/myequip-"*"-$STAMP."*
