#!/bin/sh
# The scripted agent server of the join checks: one container of its own on the workspace's network, with
# server/ and page/ of this worktree. It publishes no port; Workspace reaches it as http://fa-<name>-agent:6070.
#
#   server.sh start | stop | restart | logs        OA_JOIN names it (default: join)
#
# Their app takes no second agent with an id or a name it already has, and the account holds the shared
# "49 Pilot" too. So this one is called "49 Pilot (scripted)", with an id of its own; nothing else differs from
# install/agent.compose.yml. Pick it by its address. The name is the setting AGENT_NAME.
#
# It plays tests/page/fixtures/join/playing.json, which the check writes before it asks. The file is read
# anew for every question, so a new script needs no restart. `restart` is for the check of a server that
# was restarted, and after a merge.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../../../.." && pwd)
name="fa-${OA_JOIN:-join}-agent"
address=$(printf %s "$name" | tr '[:upper:]' '[:lower:]')

start() {
  [ -f "$here/playing.json" ] || echo '[]' > "$here/playing.json"
  docker run -d --name "$name" --network finos-ws_workspace --network-alias "$address" \
    --entrypoint python --workdir /app --read-only --tmpfs /tmp --cap-drop ALL \
    --security-opt no-new-privileges:true \
    -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONUNBUFFERED=1 \
    -e AGENT_ID=agent49-scripted -e AGENT_NAME="49 Pilot (scripted)" -e BRAIN="${BRAIN-server.loop:answer}" -e MODEL=script -e SCRIPT_FILE=/join/playing.json -e DEBUG_COMMANDS=1 \
    -e WORKSPACE_API_URL=http://api:8000 -e AGENT_ORIGIN="http://$address:6070" \
    -e SCREEN_TOOLS_FILE=/app/page/tools.json \
    -v "$repo/server:/app/server:ro" -v "$repo/page:/app/page:ro" -v "$here:/join:ro" \
    finos/workspace-backend:latest -m uvicorn server.app:app --host 0.0.0.0 --port 6070 >/dev/null
  healthy
}

healthy() {
  for _ in $(seq 60); do
    if docker exec "$name" python -c \
      "import urllib.request; urllib.request.urlopen('http://127.0.0.1:6070/v1/health', timeout=2)" 2>/dev/null
    then echo "$name answers"; return; fi
    sleep 0.5
  done
  docker logs --tail 20 "$name"
  exit 1
}

case "${1:-}" in
  start) start ;;
  stop) docker rm -f "$name" >/dev/null && echo "$name is gone" ;;
  restart) docker restart -t 2 "$name" >/dev/null && healthy ;;
  logs) docker logs --tail "${2:-50}" "$name" ;;
  *) sed -n '2,15p' "$0"; exit 2 ;;
esac
