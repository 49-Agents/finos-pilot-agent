#!/bin/sh
# Runs our-page, our-agent and our-demo as install/agent.compose.yml defines them (their image, commands, mounts
# and restrictions) under names of the test's own, and lets install/check.sh look at them. The running
# Workspace's web container serves the page and its API publishes the keys; neither is changed. A
# stand-in for the API's container asks our-agent and our-demo, with those two names pointing at ours.
# No published ports; everything is removed at the end.
#
#   install/test/stack.sh          SESSION, NETWORK and WORKSPACE_DIR: see install/README.md, "Tests"
set -eu
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"

SERVICES="our-page our-agent our-demo"
cleanup() {
    for name in $SERVICES web api; do
        docker rm -f "$PREFIX-$name" >/dev/null 2>&1 || true
    done
    rm -rf "$tmp"
}
trap cleanup EXIT INT TERM
for name in $SERVICES web api; do docker rm -f "$PREFIX-$name" >/dev/null 2>&1 || true; done
network=$(workspace_network) || exit 1

# A model that needs a key, and none given: check.sh has to say so.
printf 'MODEL=anthropic:claude-opus-5-6\n' >"$tmp/agent.env"
export OA_ENV_FILE="$tmp/agent.env"
compose --profile demo config --format json >"$tmp/config.json"

start_py=$repo/install/test/start.py
project=$PREFIX
# Containers are started side by side: one after another takes several seconds more on a busy host.
pids=""
for service in $SERVICES; do
    # The labels are two options and their values.
    # shellcheck disable=SC2046
    python3 -I "$start_py" run "$tmp/config.json" "$service" "$PREFIX-$service" "$network" $(labels "$service") &
    pids="$pids $!"
done
for pid in $pids; do wait "$pid"; done
for service in $SERVICES; do
    if python3 -I "$start_py" wait "$tmp/config.json" "$service" "$PREFIX-$service"; then
        pass "$service is healthy by the compose file's own check"
    else
        fail "$service does not become healthy"
        docker logs "$PREFIX-$service" 2>&1 | tail -15
    fi
done

address() { docker inspect --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$PREFIX-$1"; }
files="$theirs/docker-compose.yml,$theirs/docker-compose.hub.yml,$repo/install/agent.compose.yml"
# web_stand_in <files> [docker run options…]: it says, as compose does on the web container, which files the
# project was started from.
web_stand_in() {
    started_from=$1
    shift
    stand_in "$PREFIX-web" web --network none --label "com.docker.compose.project.working_dir=$theirs" \
        --label "com.docker.compose.project.config_files=$started_from" "$@"
}
web_stand_in "$files" &
web=$!
api_stand_in "$PREFIX-api" --network "$network" \
    --add-host "our-agent:$(address our-agent)" --add-host "our-demo:$(address our-demo)"
wait "$web"

# The plugin's states are plugin-states.sh's business; here the plugin is simply not there yet.
status=0
"$repo/install/check.sh" "$PREFIX" >"$tmp/check.txt" 2>&1 || status=$?
missing=""
for wanted in \
    "no compose file of yours has a service of its own under an our-… name" \
    "Workspace reaches the agent at http://our-agent:6070" \
    "the model is anthropic:claude-opus-5-6, but ANTHROPIC_API_KEY is empty" \
    "the app's page loads the agent's script, once" \
    "/our-agent/config.json names the agent's address: http://our-agent:6070" \
    "our-demo serves Harbor Lane Capital as of" \
    "install agent-kit (Workspace does not list it yet)" \
    "the fund is not added for the organization" \
    "each person who will use the agent adds it once, signed in as Admin or Developer: AI > Add Agent, address http://our-agent:6070"; do
    grep -qF -- "$wanted" "$tmp/check.txt" || missing="$missing
        not said: $wanted"
done
if [ "$status" = 0 ] && [ -z "$missing" ] && ! grep -q "^  FAIL" "$tmp/check.txt"; then
    pass "check.sh finds the fresh install in order and names what is left to do"
else
    fail "check.sh on the fresh install (exit $status)$missing"
    cat "$tmp/check.txt"
fi

# The demo's three connections, as Workspace would fetch them.
if docker exec "$PREFIX-api" python -c '
import json, urllib.request
for source in ("portfolio", "market", "research"):
    widgets = json.load(urllib.request.urlopen(f"http://our-demo:5050/{source}/widgets.json", timeout=5))
    assert widgets, source
    print(f"        {source}: {len(widgets)} widgets")'; then
    pass "the demo's three sources answer"
else
    fail "the demo's sources do not answer"
fi

# A stopped agent, and a compose file of the installer's with a service of its own under one of these names:
# both are failures, and check.sh exits with 1.
docker kill "$PREFIX-our-agent" >/dev/null
printf 'services:\n  our-agent:\n    image: nginx:1.29-alpine\n' >"$tmp/taken.yml"
docker rm -f "$PREFIX-web" >/dev/null
web_stand_in "$files,$tmp/taken.yml"
status=0
"$repo/install/check.sh" "$PREFIX" >"$tmp/check.txt" 2>&1 || status=$?
if [ "$status" = 1 ] && grep -qF "FAIL  our-agent is not running" "$tmp/check.txt" &&
    grep -q "FAIL  your compose files already use these names.*: our-agent" "$tmp/check.txt"; then
    pass "check.sh exits 1 and names a stopped agent and a taken service name"
else
    fail "check.sh with a stopped agent and a taken name: exit $status"
    cat "$tmp/check.txt"
fi

# A file of the installer's that only adds settings to one of this install's services, here one that needs a variable from
# the env file the project was started with: it is read, and it is no clash. Without that env file the
# names cannot be compared, and check.sh says why. Only the names are looked at, so the API's stand-in goes:
# without it check.sh is quick.
docker rm -f "$PREFIX-api" "$PREFIX-web" >/dev/null
printf 'services:\n  our-agent:\n    environment:\n      EXTRA: ${EXTRA:?set EXTRA}\n' >"$tmp/adds.yml"
printf 'EXTRA=1\n' >"$tmp/adds.env"
names_said() { "$repo/install/check.sh" "$PREFIX" 2>&1 | sed -n '/^Service names$/,/^$/p' >"$tmp/said.txt"; }

web_stand_in "$files,$tmp/adds.yml" --label "com.docker.compose.project.environment_file=$tmp/adds.env"
names_said
if grep -qxF "  ok    no compose file of yours has a service of its own under an our-… name (your files only add settings to our-agent)" "$tmp/said.txt"; then
    pass "check.sh compares when a file only adds settings to our-agent, and reads the env file it was given"
else
    fail "check.sh with a file that only adds settings to our-agent"
    cat "$tmp/said.txt"
fi

docker rm -f "$PREFIX-web" >/dev/null
web_stand_in "$files,$tmp/adds.yml"
names_said
if grep -q "^  todo  service names not compared: compose cannot read your files: .*required variable EXTRA is missing" "$tmp/said.txt" &&
    grep -qF "look yourself: no file of yours may have a service of its own called our-page, our-agent, our-demo." "$tmp/said.txt"; then
    pass "check.sh says why it cannot compare, and what to do then"
else
    fail "check.sh with files it cannot read"
    cat "$tmp/said.txt"
fi

finish stack
