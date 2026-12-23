#!/usr/bin/env bash
# Advisory only. No private authority is configured in production by default.
# No path, draft text, exception output, or credentials are printed by this hook.
set -u
if [[ "${TCT_NEWSROOM_SHADOW:-0}" != "1" ]]; then
  exit 0
fi
source="${TCT_NEWSROOM_SHADOW_SOURCE:-local}"
if [[ -z "${TCT_NEWSROOM_SHADOW_REPORT_DIR:-}" ]] ||
   [[ "$source" == "local" && -z "${TCT_NEWSROOM_SHADOW_LEDGER:-}" ]] ||
   [[ "$source" != "local" && "$source" != "remote" ]]; then
  echo 'TCT_NEWSROOM_SHADOW {"status":"unavailable","reason":"private_configuration_missing","production_enabled":false}'
  exit 0
fi
args=(--root . --report-dir "$TCT_NEWSROOM_SHADOW_REPORT_DIR" --phase "$1" --writer "$2")
if [[ "$source" == "remote" ]]; then
  command=(newsroom/remote_authority.py shadow)
else
  command=(newsroom/engine_shadow.py)
  args+=(--ledger "$TCT_NEWSROOM_SHADOW_LEDGER")
fi
if [[ -n "${TCT_NEWSROOM_SHADOW_EXPECTED_HEAD:-}" ]]; then
  args+=(--expected-head "$TCT_NEWSROOM_SHADOW_EXPECTED_HEAD")
fi
# Timeout or any advisory failure is visible, but never changes the existing
# production workflow's result. -B prevents Python cache writes in checkout.
rc=0
timeout 180s python -B "${command[@]}" "${args[@]}" 2>/dev/null || rc=$?
if [[ "$rc" != "0" ]]; then
  echo 'TCT_NEWSROOM_SHADOW {"status":"advisory_nonzero","production_enabled":false}'
fi
exit 0
