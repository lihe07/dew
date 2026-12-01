#!/usr/bin/env bash
# Run experiments side by side, one sandbox each: experiment.sh SETTINGS.toml [SETTINGS.toml ...]
# Each settings file is a stardew.toml for one run (its model, version, new farm, days, budget). Run N plays in sandbox N
# (.tools/sandbox-N), keeps its data in stardew-data/experiments/<file name>/, logs to that folder's run.log, and stops its
# sandbox when it's done. Your own game must be closed.
set -euo pipefail
source "$(dirname "$0")/env.sh"
[ $# -gt 0 ] || { echo "usage: experiment.sh SETTINGS.toml [SETTINGS.toml ...]" >&2; exit 2; }
"$ROOT/scripts/build.sh" >/dev/null  # once, so the sandboxes don't all rebuild the mod at the same time

run() {
  local id=$1 settings
  settings="$(realpath "$2")"
  local name out box
  name="$(basename "$settings" .toml)"
  out="$ROOT/stardew-data/experiments/$name"
  box="$ROOT/.tools/sandbox-$id"
  mkdir -p "$out"
  trap 'SANDBOX_ID='"$id"' "$ROOT/scripts/sandbox.sh" stop' EXIT
  SANDBOX_ID=$id SANDBOX_NO_BUILD=1 "$ROOT/scripts/sandbox.sh" ready
  cd "$ROOT/agent"
  STARDEW_SESSION="$box/Mods/StardewBridge/session.json" STARDEW_SETTINGS="$settings" STARDEW_DATA="$out" \
    uv run stardew play < /dev/null > "$out/run.log" 2>&1
}

id=0
for settings in "$@"; do
  id=$((id + 1))
  (run "$id" "$settings") &
  echo "run $id: $(basename "$settings" .toml), sandbox $id, log stardew-data/experiments/$(basename "$settings" .toml)/run.log"
done
wait
