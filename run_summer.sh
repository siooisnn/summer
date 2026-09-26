#!/usr/bin/env bash
set -euo pipefail

cd /opt/summer

if [ -f /opt/summer/.summer-token ]; then
  export SUMMER_TOKEN="$(tr -d '\r\n' < /opt/summer/.summer-token)"
fi

exec python3 -m src.mcp_server --host 127.0.0.1 --port 8765
