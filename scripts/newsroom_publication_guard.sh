#!/usr/bin/env bash
# Explicit opt-in. Never downgrade an enabled or invalid configuration to shadow.
set -euo pipefail
case "${TCT_NEWSROOM_ENFORCE:-0}" in
  0) exit 0 ;;
  1) ;;
  *) echo 'Invalid newsroom publication mode; publication blocked' >&2; exit 2 ;;
esac
if [[ "$1" == push || "$1" == begin-deploy ]]; then
  # Only the opt-in publisher needs Pillow. No production install in default mode.
  python -m pip install -q -r newsroom/requirements.txt
fi
python -B newsroom/publication_guard.py "$@"
