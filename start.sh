#!/bin/sh
# Build and (re)start the cc-board container. Run it again after changing code or .env.
# The container uses restart: unless-stopped, so Docker brings it back after a reboot.
set -e
cd "$(dirname "$0")"

if [ "$(id -u)" = 0 ]; then
  echo "Do not run as root. Run as the user who owns ~/.claude (that user must be in the docker group)." >&2
  exit 1
fi

# Docker Desktop runs containers in a VM, so host pid and host networking reach the VM, not this machine:
# every session would look dead and the board would not be on localhost
desktop() {
  echo "$1 cannot run cc-board in Docker. Run it without Docker instead (README: \"Running without Docker / macOS\")." >&2
  exit 1
}
[ "$(uname)" != Darwin ] || desktop "macOS"
case $(docker info --format '{{.OperatingSystem}}' 2>/dev/null || true) in
  *"Docker Desktop"*) desktop "Docker Desktop" ;;
esac

if [ ! -f .env ]; then
  tz=$(readlink /etc/localtime 2>/dev/null | sed -n 's|.*zoneinfo/||p')
  [ -n "$tz" ] || tz=$(cat /etc/timezone 2>/dev/null || true)
  [ -n "$tz" ] || tz=UTC
  # awk takes the values from the environment, so paths need no escaping
  V_HOME=$HOME V_UID=$(id -u) V_GID=$(id -g) V_TZ=$tz awk '
    /^CCB_HOME=/ { print "CCB_HOME=" ENVIRON["V_HOME"]; next }
    /^CCB_UID=/ { print "CCB_UID=" ENVIRON["V_UID"]; next }
    /^CCB_GID=/ { print "CCB_GID=" ENVIRON["V_GID"]; next }
    /^CCB_TZ=/ { print "CCB_TZ=" ENVIRON["V_TZ"]; next }
    { print }' .env.example > .env
  echo "Created .env. To change settings, edit .env and run ./start.sh again."
fi

# Read single keys instead of sourcing .env: compose accepts unquoted values with spaces, the shell does not.
# The last line wins; one pair of surrounding quotes is removed, and for unquoted values a " #" comment, as compose does.
env_get() {
  v=$(sed -n "s/^[[:space:]]*\(export[[:space:]][[:space:]]*\)\{0,1\}$1=//p" .env | tail -n 1 | tr -d '\r')
  case $v in
    \"*\") v=${v#\"}; v=${v%\"} ;;
    \'*\') v=${v#\'}; v=${v%\'} ;;
    *) v=$(printf '%s\n' "${v%% #*}" | sed 's/[[:space:]]*$//') ;;
  esac
  printf '%s\n' "${v:-$2}"
}
CCB_HOME=$(env_get CCB_HOME)
[ -n "$CCB_HOME" ] || { echo "CCB_HOME is missing in .env" >&2; exit 1; }
CCB_HOST=$(env_get CCB_HOST 127.0.0.1)
CCB_PORT=$(env_get CCB_PORT 8791)
CCB_AUTH=$(env_get CCB_AUTH always)
CCB_SEND=$(env_get CCB_SEND off)
CCB_SUMMARY=$(env_get CCB_SUMMARY auto)
model=$(env_get CCB_SUMMARY_MODEL claude-haiku-5-5)
new_cwd=$(env_get CCB_NEW_CWD "$CCB_HOME")
# Exported so compose uses the same values as this script, as when .env was sourced
export CCB_HOME CCB_HOST CCB_PORT CCB_AUTH CCB_SEND CCB_SUMMARY

# Create the mounted folders first; otherwise Docker creates them owned by root and neither the server nor Claude Code can use them
mkdir -p "$CCB_HOME/.claude/projects" "$CCB_HOME/.cache/cc-board"
for d in "$CCB_HOME/.config/cc-board" "$CCB_HOME/.config/anthropic"; do
  [ -d "$d" ] || { mkdir -p "$d"; chmod 700 "$d"; }
done
key="$CCB_HOME/.config/cc-board/key"
if [ ! -s "$key" ]; then
  (umask 077; head -c 18 /dev/urandom | base64 | tr '+/' '-_' > "$key")
  echo "Created access key: $key"
fi
# Codex threads are shown when Codex is installed; otherwise an empty folder takes the place of ~/.codex
if [ -d "$CCB_HOME/.codex" ]; then CCB_CODEX="$CCB_HOME/.codex"; else CCB_CODEX="$CCB_HOME/.cache/cc-board/no-codex"; mkdir -p "$CCB_CODEX"; fi
export CCB_CODEX
# The same for the Antigravity CLI (agy). CCB_HAS_AGY tells the server, which cannot tell the placeholder from the real folder.
A="$CCB_HOME/.gemini/antigravity-cli"
if [ -d "$A/conversations" ]; then CCB_AGY_CONV="$A/conversations"; CCB_AGY_CACHE="$A/cache"; CCB_HAS_AGY=1; mkdir -p "$CCB_AGY_CACHE"
else CCB_AGY_CONV="$CCB_HOME/.cache/cc-board/no-agy"; CCB_AGY_CACHE="$CCB_AGY_CONV"; CCB_HAS_AGY=0; mkdir -p "$CCB_AGY_CONV"; fi
export CCB_AGY_CONV CCB_AGY_CACHE CCB_HAS_AGY

# The same rule as the server: ANTHROPIC_API_KEY is not passed into the container, so only the key file counts
if [ "$CCB_SUMMARY" = off ]; then summaries=off
elif [ -s "$CCB_HOME/.config/anthropic/api_key" ]; then summaries="on($model)"
else summaries="off(no $CCB_HOME/.config/anthropic/api_key)"; fi

docker compose up -d --build --force-recreate
# A server bound to all addresses answers on localhost
case $CCB_HOST in
  0.0.0.0|::) url_host=127.0.0.1 ;;
  *:*) url_host="[$CCB_HOST]" ;;
  *) url_host=$CCB_HOST ;;
esac
# The first start can take tens of seconds on slow disks; wait until the port answers (skipped without curl)
if command -v curl >/dev/null 2>&1; then
  i=0
  until curl -s -o /dev/null "http://$url_host:$CCB_PORT/" 2>/dev/null; do
    i=$((i + 1)); [ $i -le 120 ] || { echo "Not up after 2 minutes. Check: docker logs cc-board" >&2; exit 1; }
    sleep 1
  done
fi
echo "Open http://$url_host:$CCB_PORT/  (access key in $key)"
echo "auth=$CCB_AUTH send=$CCB_SEND summaries=$summaries new_cwd=$new_cwd"
