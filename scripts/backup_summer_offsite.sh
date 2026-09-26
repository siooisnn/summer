#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${SUMMER_APP_DIR:-/opt/summer}"
WORK_DIR="${SUMMER_OFFSITE_WORK_DIR:-/opt/summer-offsite-backup}"
RECIPIENT_CERT="${SUMMER_BACKUP_RECIPIENT_CERT:-$APP_DIR/.backup-recipient.pem}"
DEPLOY_KEY="${SUMMER_BACKUP_DEPLOY_KEY:-/root/.ssh/summer_backup_github}"
REPOSITORY="${SUMMER_BACKUP_REPOSITORY:-git@github.com:siooisnn/summer-encrypted-backups.git}"
KEEP="${SUMMER_OFFSITE_BACKUP_KEEP:-30}"
REPO_DIR="$WORK_DIR/repository"

if [[ ! "$KEEP" =~ ^[1-9][0-9]*$ ]]; then
  echo "SUMMER_OFFSITE_BACKUP_KEEP must be a positive integer" >&2
  exit 1
fi

for required in "$APP_DIR/data" "$APP_DIR/README.md" "$RECIPIENT_CERT" "$DEPLOY_KEY"; do
  if [[ ! -e "$required" ]]; then
    echo "Missing required backup input: $required" >&2
    exit 1
  fi
done

mkdir -p "$WORK_DIR"
chmod 700 "$WORK_DIR"

export GIT_SSH_COMMAND="ssh -i $DEPLOY_KEY -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new"

if [[ ! -d "$REPO_DIR/.git" ]]; then
  git clone "$REPOSITORY" "$REPO_DIR"
  git -C "$REPO_DIR" checkout -B main
else
  git -C "$REPO_DIR" fetch origin
  git -C "$REPO_DIR" checkout main
  git -C "$REPO_DIR" reset --hard origin/main
fi

git -C "$REPO_DIR" config user.name "summer-backup"
git -C "$REPO_DIR" config user.email "summer-backup@local"

tmp_dir="$(mktemp -d "$WORK_DIR/tmp.XXXXXX")"
trap 'rm -rf -- "$tmp_dir"' EXIT

timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
archive="$tmp_dir/summer-data-$timestamp.tar.gz"
encrypted="$REPO_DIR/summer-data-$timestamp.tar.gz.p7m"

tar -C "$APP_DIR" -czf "$archive" data README.md
openssl cms -encrypt -binary -aes-256-cbc \
  -in "$archive" \
  -outform DER \
  -out "$encrypted" \
  "$RECIPIENT_CERT"
chmod 600 "$encrypted"

mapfile -t backups < <(find "$REPO_DIR" -maxdepth 1 -type f -name 'summer-data-*.tar.gz.p7m' | sort)
remove_count=$((${#backups[@]} - KEEP))
if ((remove_count > 0)); then
  for ((i = 0; i < remove_count; i++)); do
    rm -f -- "${backups[$i]}"
  done
fi

if [[ ! -f "$REPO_DIR/README.md" ]]; then
  cat >"$REPO_DIR/README.md" <<'EOF'
# Summer encrypted backups

This private repository contains encrypted offsite copies of `summer/data`.
It never contains the recovery private key.

Decrypt a backup with OpenSSL and the recovery files stored separately in OneDrive:

```bash
openssl cms -decrypt -binary -inform DER \
  -in summer-data-YYYYMMDDTHHMMSSZ.tar.gz.p7m \
  -recip summer-backup-recipient.pem \
  -inkey summer-recovery-private.pem \
  -out summer-data.tar.gz
```
EOF
fi

git -C "$REPO_DIR" add --all
if git -C "$REPO_DIR" diff --cached --quiet; then
  echo "No offsite backup changes to push"
  exit 0
fi

git -C "$REPO_DIR" commit -m "Backup $timestamp"
git -C "$REPO_DIR" push origin main
echo "$encrypted"
