#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ -x .venv/bin/python ]] && .venv/bin/python -I -c 'import sys; sys.exit(sys.version_info < (3,11))'; then
  exec .venv/bin/python -m agentenda serve --port "${AGENTENDA_PORT:-${AGENTDESK_PORT:-8765}}" --open
fi
for executable in python3.14 python3.13 python3.12 python3.11 python3; do
  for path in "$(command -v "$executable" || true)" "/opt/homebrew/bin/$executable" "/usr/local/bin/$executable"; do
    if [[ -n "$path" && -x "$path" ]] && "$path" -I -c 'import sys,sqlite3; sys.exit(sys.version_info < (3,11))' >/dev/null 2>&1; then
      exec "$path" -m agentenda serve --port "${AGENTENDA_PORT:-${AGENTDESK_PORT:-8765}}" --open
    fi
  done
done
printf '%s\n' 'Agentenda requires Python 3.11 or newer.'
exit 1
