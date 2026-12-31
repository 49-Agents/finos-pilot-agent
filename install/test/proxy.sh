#!/bin/sh
# Starts the proxy, as install/agent.compose.yml defines it, in front of the running web container of
# FINOS Workspace (only read) and compares what the two answer. Then starts it once for each thing an
# installer might write into OA_INVITE and OA_AGENT_NAME, and reads /our-agent/config.json. No published
# port; removed at the end.
#
#   install/test/proxy.sh          SESSION, NETWORK and WORKSPACE_DIR: see install/README.md, "Tests"
set -eu
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"

others="$PREFIX-proxy-1 $PREFIX-proxy-2 $PREFIX-proxy-3 $PREFIX-proxy-4 $PREFIX-proxy-5 $PREFIX-proxy-6 $PREFIX-proxy-old"
cleanup() {
    # shellcheck disable=SC2086
    docker rm -f "$PREFIX-proxy" "$PREFIX-proxy-checker" $others >/dev/null 2>&1 || true
    rm -rf "$tmp"
}
trap cleanup EXIT INT TERM
# shellcheck disable=SC2086
docker rm -f "$PREFIX-proxy" "$PREFIX-proxy-checker" $others >/dev/null 2>&1 || true

network=$(workspace_network) || exit 1
start_py=$repo/install/test/start.py
compose config --format json >"$tmp/config.json"
python3 -I "$start_py" run "$tmp/config.json" our-page "$PREFIX-proxy" "$network"

docker run --rm --name "$PREFIX-proxy-checker" --pull never --network "$network" \
    -e PYTHONDONTWRITEBYTECODE=1 -v "$repo/install/test":/test:ro -v "$repo/page":/page:ro \
    --entrypoint python "$PYTHON_IMAGE" /test/proxy_check.py "http://$PREFIX-proxy:8080" /page || failed=1

# What OA_INVITE and OA_AGENT_NAME may hold, and what config.json must then say. The long values hold what
# would end a quoted text in an nginx file or in JSON, or be read as a variable, if it got that far as it
# stands.
pids=""
# with_settings <number> <docker run options…>: one more proxy, with these settings changed.
with_settings() {
    name=$PREFIX-proxy-$1
    shift
    python3 -I "$start_py" run "$tmp/config.json" our-page "$name" "$network" "$@" &
    pids="$pids $!"
}
hostile='2"; } \ $host ${x} '"'"
spaces="Harbor Lane Desk"
apostrophe="O'Neill Desk"
umlaut="Müller Desk"
signs='Desk "A" \ $host ${x} '"'; }"' \u0027'
with_settings 1 --env OA_INVITE=0 --env "OA_AGENT_NAME=$spaces"
with_settings 2 --env OA_INVITE=FALSE --env "OA_AGENT_NAME=$apostrophe"
with_settings 3 --env OA_INVITE=1 --env "OA_AGENT_NAME=$umlaut"
with_settings 4 --env OA_INVITE=yes --env "OA_AGENT_NAME=$signs"
with_settings 5 --env OA_INVITE=
with_settings 6 --env "OA_INVITE=$hostile"
# A proxy container made before OA_INVITE, restarted after an update: the new nginx file, the old settings.
python3 -I -c '
import json, sys
config = json.load(open(sys.argv[1]))
page = config["services"]["our-page"]
page["environment"].pop("OA_INVITE", None)
page["entrypoint"] = page["command"] = None
json.dump(config, open(sys.argv[2], "w"))' "$tmp/config.json" "$tmp/old.json"
python3 -I "$start_py" run "$tmp/old.json" our-page "$PREFIX-proxy-old" "$network" &
pids="$pids $!"
for pid in $pids; do wait "$pid"; done

docker run --rm --name "$PREFIX-proxy-checker" --pull never --network "$network" \
    -e PYTHONDONTWRITEBYTECODE=1 -v "$repo/install/test":/test:ro \
    --entrypoint python "$PYTHON_IMAGE" /test/proxy_check.py --settings \
    "$PREFIX-proxy-1" "$spaces" 0 "OA_INVITE is 0, a name with spaces" \
    "$PREFIX-proxy-2" "$apostrophe" 0 "OA_INVITE is FALSE, a name with an apostrophe" \
    "$PREFIX-proxy-3" "$umlaut" 1 "OA_INVITE is 1, a name with an umlaut" \
    "$PREFIX-proxy-4" "$signs" 1 "OA_INVITE is yes, a name with quotes, a backslash and \$ signs" \
    "$PREFIX-proxy-5" "49 Pilot" 1 "OA_INVITE is empty" \
    "$PREFIX-proxy-6" "49 Pilot" 1 "OA_INVITE holds quotes, braces and \$" \
    "$PREFIX-proxy-old" "49 Pilot" 1 "OA_INVITE is not there (a container from before it)" || failed=1

errors=""
for name in "$PREFIX-proxy" $others; do
    errors="$errors$(docker logs "$name" 2>&1 | grep -E "\[(emerg|alert|crit|error)\]" | grep -v no-such-file || true)"
done
if [ -z "$errors" ]; then
    pass "nginx logged no errors"
else
    fail "nginx logged: $errors"
fi

finish proxy
