#!/usr/bin/env bash
set -euo pipefail

url="${SUMMER_HEALTH_URL:-http://127.0.0.1:8765/health}"

curl -fsS "$url"
echo
pm2 describe summer >/dev/null
echo "summer pm2 ok"
