#!/bin/sh
# Checks the demo in a networkless container. With --networked, starts it as FINOS Workspace would reach it
# and checks it from a second container:
# the invented pack in both widget modes, other made-up packs in place of it, and the moved dates.
# Containers are named fa-<session>-…, publish no port and are removed at the end.
#
#   demo/test/check.sh
#   SESSION=s6 NETWORK=finos-ws_workspace demo/test/check.sh --networked
set -eu

# Run the same pack and widget checks over loopback in one networkless container.
if [ "${1:-}" = "" ] || [ "${1:-}" = "--offline" ]; then
    repo=$(cd "$(dirname "$0")/../.." && pwd)
    cd "$repo"
    docker run --rm --network none --user 1000:1000 --entrypoint python -e PYTHONDONTWRITEBYTECODE=1 \
        -v "$PWD":/w:ro -w /w finos/workspace-backend:latest -m unittest discover -s tests/server -p 'test_demo_offline.py'
    echo "demo: PASS"
    exit 0
fi
[ "$1" = "--networked" ] || { echo "usage: $0 [--offline|--networked]" >&2; exit 2; }

demo=$(cd "$(dirname "$0")/.." && pwd)
repo=$(dirname "$demo")
IMAGE=${IMAGE:-finos/workspace-backend:latest}
NETWORK=${NETWORK:-finos-ws_workspace}
PREFIX=fa-${SESSION:-s6}-demo
set -- "$repo"/plugin/agent-kit/*/plugin.json
[ "$#" -eq 1 ] && [ -f "$1" ] || { echo "expected one Agent Kit version" >&2; exit 1; }
PLUGIN=$1
SERVERS="kit builtin tiny made-up rolled"
tmp=$(mktemp -d)

cleanup() {
    for server in $SERVERS prepare; do
        docker rm -f "$PREFIX-$server" "$PREFIX-ask-$server" >/dev/null 2>&1 || true
    done
    rm -rf "$tmp"
}
trap cleanup EXIT INT TERM
cleanup 2>/dev/null
mkdir -p "$tmp"

# start <name> <pack folder> <widget types> <roll>
start() {
    docker run -d --rm --name "$PREFIX-$1" --pull never --network "$NETWORK" \
        -e PYTHONDONTWRITEBYTECODE=1 -e DEMO_PACK=/pack -e WIDGET_TYPES="$3" -e DEMO_ROLL="$4" \
        -v "$demo":/demo:ro -v "$2":/pack:ro --entrypoint python \
        "$IMAGE" -m uvicorn --app-dir /demo app:app --host 0.0.0.0 --port 5050 >/dev/null
}

# ask <server> <check.py arguments>: from a second container, on the same network. Each server is
# asked in turn; what was found stands in a file until it is told in order.
ask() {
    name=$1
    server=$PREFIX-$1
    shift
    asked="$asked $name"
    find_out "$@" >"$tmp/$name.said" 2>&1
}

find_out() {
    plugin=""
    [ -f "$PLUGIN" ] && plugin="-v $PLUGIN:/plugin.json:ro"
    # $plugin is one option and its value, or nothing.
    # shellcheck disable=SC2086
    if ! docker run --rm --name "$PREFIX-ask-$name" --pull never --network "$NETWORK" \
        -e PYTHONDONTWRITEBYTECODE=1 -v "$demo":/demo:ro -v "$tmp":/work:ro $plugin --entrypoint python \
        "$IMAGE" /demo/test/check.py --base "http://$server:5050" --plugin /plugin.json "$@"; then
        touch "$tmp/$name.failed"
        docker logs "$server" 2>&1 | grep -E "Error|Traceback|line [0-9]+" | tail -15 || true
    fi
}

failed=0
asked=""

# The made-up packs, and truths for all three packs.
docker run --rm --name "$PREFIX-prepare" --pull never --network none --user "$(id -u):$(id -g)" \
    -e PYTHONDONTWRITEBYTECODE=1 -v "$demo":/demo:ro -v "$tmp":/work --entrypoint python \
    "$IMAGE" /demo/test/prepare.py /work

if diff -r "$demo/truth" "$tmp/truth-invented" >/dev/null; then
    echo "PASS the committed truths are those of the committed pack"
else
    echo "FAIL demo/truth is stale: run python3 demo/make_truth.py"
    failed=1
fi

# The invented pack in both widget modes; other packs in the same layout, with no change to the code; and
# the invented pack with its dates moved to today.
start kit "$demo/packs/invented" kit 0
ask kit --truth /demo/truth
docker stop "$PREFIX-kit" >/dev/null
start builtin "$demo/packs/invented" builtin 0
ask builtin --truth /demo/truth
docker stop "$PREFIX-builtin" >/dev/null
start tiny "$tmp/tiny" kit 0
ask tiny --truth /work/truth-tiny
docker stop "$PREFIX-tiny" >/dev/null
start made-up "$tmp/made-up" builtin 0
ask made-up --truth /work/truth-made-up
docker stop "$PREFIX-made-up" >/dev/null
start rolled "$demo/packs/invented" kit 1
ask rolled --rolled
docker stop "$PREFIX-rolled" >/dev/null
for name in $asked; do
    cat "$tmp/$name.said"
    [ ! -e "$tmp/$name.failed" ] || failed=1
done

if [ "$failed" = 0 ]; then echo "demo: PASS"; else echo "demo: FAIL"; exit 1; fi
