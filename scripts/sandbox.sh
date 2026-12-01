#!/usr/bin/env bash
# Run the game in an isolated sandbox: separate home (so saves, settings, and Steam are never touched),
# separate Mods folder, a hidden virtual display. Usage: sandbox.sh start|stop|log|ready
#   ready: start it unless it's running, then wait until the mod is listening
#   SANDBOX_SHOW=1: in a window on your desktop instead (muted), to watch it play
#   SANDBOX_ID=N: sandbox number N, with its own folder (.tools/sandbox-N) and port (8738+N), to run several at once
#   SANDBOX_NO_BUILD=1: ready doesn't rebuild the mod (build once before starting several)
set -euo pipefail
source "$(dirname "$0")/env.sh"
# a numbered sandbox has its own virtual display too: started together, `xvfb-run -a` would hand them all the same free one,
# and the first to stop would take the others' games down with it
if [ -n "${SANDBOX_ID:-}" ]; then BOX="${SANDBOX:-$ROOT/.tools/sandbox-$SANDBOX_ID}"; PORT=$((8738 + SANDBOX_ID)); display="-n $((100 + SANDBOX_ID))"
else BOX="${SANDBOX:-$ROOT/.tools/sandbox}"; PORT=8738; display="-a"; fi
export STARDEW_BRIDGE_PORT="${STARDEW_BRIDGE_PORT:-$PORT}"

your_game() {  # a game running from this install that isn't a sandbox (they run with HOME in some checkout's .tools/sandbox*);
  # one from another install (a server in a container, say) shares nothing with the sandboxes
  local pid here
  here="$(realpath "$STARDEW_PATH")"
  for pid in $(pgrep -x StardewModdingA); do
    [ "$(realpath "/proc/$pid/cwd" 2>/dev/null)" = "$here" ] || continue
    tr '\0' '\n' < "/proc/$pid/environ" 2>/dev/null | grep -q "^HOME=.*/\.tools/sandbox" || return 0
  done
  return 1
}

case "${1:-start}" in
  start)
    # never run beside your own game: both share the install (other sandboxes are fine)
    if your_game; then echo "your game is running; close it first" >&2; exit 1; fi
    mkdir -p "$BOX/home/.config" "$BOX/Mods"
    rm -rf "$BOX/Mods/StardewMcp" "$BOX/Mods/StardewBridge"; cp -r "$ROOT/dist/StardewBridge" "$BOX/Mods/"
    # shown: a plain window, not one over the whole screen; hidden: fill the virtual screen (only the sandbox's own settings)
    prefs="$BOX/home/.config/StardewValley/startup_preferences"
    if [ -f "$prefs" ]; then
      if [ "${SANDBOX_SHOW:-0}" = 1 ]; then mode=1 borderless=false; else mode=0 borderless=true; fi  # windowMode 0 is borderless full-screen, 1 windowed
      sed -i "s|<windowMode>[0-9]*</windowMode>|<windowMode>$mode</windowMode>|; s|<windowedBorderlessFullscreen>[a-z]*<|<windowedBorderlessFullscreen>$borderless<|" "$prefs"
    fi
    cd "$STARDEW_PATH"
    isolated=(HOME="$BOX/home" XDG_CONFIG_HOME="$BOX/home/.config" XDG_DATA_HOME="$BOX/home/.local/share" SMAPI_MODS_PATH="$BOX/Mods" SMAPI_NO_TERMINAL=true
              SDL_VIDEODRIVER=x11 SDL_AUDIODRIVER=dummy ALSOFT_DRIVERS=null)
    if [ "${SANDBOX_SHOW:-0}" = 1 ]; then
      [ -n "${DISPLAY:-}" ] || { echo "--show needs a desktop (DISPLAY isn't set)" >&2; exit 1; }
      env -u WAYLAND_DISPLAY "${isolated[@]}" setsid ./StardewModdingAPI --no-terminal > "$BOX/out.log" 2>&1 &
      echo shown > "$BOX/mode"
    else
      env -u WAYLAND_DISPLAY -u DISPLAY "${isolated[@]}" LIBGL_ALWAYS_SOFTWARE=1 \
        setsid xvfb-run $display -s "-screen 0 1280x720x24" ./StardewModdingAPI --no-terminal > "$BOX/out.log" 2>&1 &
      echo hidden > "$BOX/mode"
    fi
    echo $! > "$BOX/pid"
    ;;
  stop)
    # only ever signals our own process group, by its recorded ID
    group="$(cat "$BOX/pid")"
    kill -- -"$group" 2>/dev/null || true
    for _ in 1 2 3 4 5 6; do kill -0 -- -"$group" 2>/dev/null || exit 0; sleep 1; done
    kill -9 -- -"$group" 2>/dev/null || true
    ;;
  log) tail -n "${2:-40}" "$BOX/out.log" ;;
  ready)
    session="$BOX/Mods/StardewBridge/session.json"
    want=$([ "${SANDBOX_SHOW:-0}" = 1 ] && echo shown || echo hidden)
    if [ -f "$BOX/pid" ] && kill -0 -- -"$(cat "$BOX/pid")" 2>/dev/null; then
      have="$(cat "$BOX/mode" 2>/dev/null || echo hidden)"
      if [ "$want" = shown ] && [ "$have" != shown ]; then
        echo "the sandbox is already running hidden; run \`just sandbox stop\`, then play again with --show" >&2; exit 1
      fi
    else
      rm -f "$session"
      [ "${SANDBOX_NO_BUILD:-0}" = 1 ] || "$(dirname "$0")/build.sh" >/dev/null  # so it starts with the current mod
      "$0" start
    fi
    for _ in $(seq 90); do
      [ -f "$session" ] && exit 0
      sleep 1
    done
    echo "the sandbox didn't come up; see: just sandbox log" >&2; exit 1
    ;;
  *) echo "usage: sandbox.sh start|stop|log|ready" >&2; exit 2 ;;
esac

# connect with: STARDEW_SESSION=.tools/sandbox/Mods/StardewBridge/session.json
