#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ -z "${DASHBOARD_PASSWORD:-}" && "${DASHBOARD_AUTH:-}" != "off" ]]; then
  echo "Set DASHBOARD_PASSWORD, or DASHBOARD_AUTH=off for loopback testing." >&2
  exit 2
fi
exec python3 -m paseo_mobile "$@"
