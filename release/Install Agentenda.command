#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
for candidate in python3.14 python3.13 python3.12 python3.11 python3; do
  for path in "$(command -v "$candidate" || true)" "/opt/homebrew/bin/$candidate" "/usr/local/bin/$candidate"; do
    if [[ -n "$path" && -x "$path" ]] && "$path" -I -c 'import sys,sqlite3,venv; sys.exit(sys.version_info < (3,11))' >/dev/null 2>&1; then
      exec "$path" -I install_agentdesk.py
    fi
  done
done
printf '%s\n' 'Python 3.11 or newer is required. Install Python from python.org or Homebrew, then run this installer again.'
exit 1
