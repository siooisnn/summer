#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${SUMMER_APP_DIR:-/opt/summer}"
BACKUP_DIR="${SUMMER_BACKUP_DIR:-/opt/summer-backups}"
KEEP="${SUMMER_BACKUP_KEEP:-30}"

mkdir -p "$BACKUP_DIR"

timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
archive="$BACKUP_DIR/summer-data-$timestamp.tar.gz"

tar -C "$APP_DIR" -czf "$archive" data README.md
chmod 600 "$archive"

find "$BACKUP_DIR" -maxdepth 1 -type f -name 'summer-data-*.tar.gz' \
  | sort \
  | head -n "-$KEEP" \
  | xargs -r rm -f

echo "$archive"
