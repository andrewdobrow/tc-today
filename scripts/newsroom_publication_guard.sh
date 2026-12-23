#!/usr/bin/env bash
# Remote authority is explicit opt-in; public artifact isolation is mandatory.
# Never downgrade an enabled or invalid configuration to shadow.
set -euo pipefail
case "${TCT_NEWSROOM_ENFORCE:-0}" in
  0)
    case "${1:-}" in
      push) exit 0 ;;
      begin-deploy) exec python -B newsroom/public_artifact.py build --bundle "${TCT_PUBLIC_ARTIFACT_BUNDLE:?Missing public artifact bundle}" ;;
      check-deploy|finish-deploy) exec python -B newsroom/public_artifact.py verify --bundle "${TCT_PUBLIC_ARTIFACT_BUNDLE:?Missing public artifact bundle}" ;;
      *) echo 'Unknown publication action' >&2; exit 2 ;;
    esac ;;

  1) ;;
  *) echo 'Invalid newsroom publication mode; publication blocked' >&2; exit 2 ;;
esac
if [[ "$1" == push || "$1" == begin-deploy ]]; then
  # Only the opt-in publisher needs Pillow. No production install in default mode.
  python -m pip install -q -r newsroom/requirements.txt
fi
python -B newsroom/publication_guard.py "$@"
