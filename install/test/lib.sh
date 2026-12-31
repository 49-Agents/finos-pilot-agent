# Shared by the install tests; sourced, not run.

repo=$(cd "$(dirname "$0")/../.." && pwd)
PREFIX=fa-${SESSION:-test}
PYTHON_IMAGE=${IMAGE:-finos/workspace-backend:latest}
failed=0

pass() { echo "  pass  $*"; }
fail() { echo "  FAIL  $*"; failed=1; }

# The Docker network of the running FINOS Workspace: NETWORK, or the only compose network here that
# Workspace's compose file calls "workspace". For the tests that stand in front of it or beside it.
workspace_network() {
    if [ -n "${NETWORK:-}" ]; then
        echo "$NETWORK"
        return 0
    fi
    found=$(docker network ls --filter label=com.docker.compose.network=workspace --format '{{.Name}}')
    if [ "$(printf '%s\n' "$found" | grep -c .)" = 1 ]; then
        echo "$found"
        return 0
    fi
    echo "Set NETWORK to the Docker network of the running FINOS Workspace (see: docker network ls)." >&2
    return 1
}

# The folder of FINOS Workspace itself (only read): WORKSPACE_DIR, or a finos-workspace folder near this one.
their_folder() {
    for folder in "${WORKSPACE_DIR:-}" "$repo/../finos-workspace" "$repo/../../finos-workspace"; do
        [ -n "$folder" ] && [ -f "$folder/docker-compose.yml" ] && { (cd "$folder" && pwd); return 0; }
    done
    echo "Set WORKSPACE_DIR to the folder that holds FINOS Workspace's docker-compose.yml." >&2
    return 1
}

# Workspace's compose files with ours beside them, as the README says to run it. Arguments go to compose.
compose() {
    docker compose --env-file "$tmp/empty.env" -f "$theirs/docker-compose.yml" \
        -f "$theirs/docker-compose.hub.yml" -f "$repo/install/agent.compose.yml" "$@"
}

# The settings of the shell must not decide what a test sees.
unset OA_AGENT_NAME OA_AGENT_BASE OA_INVITE OA_WEB_UPSTREAM OA_ENV_FILE OA_IMAGE PAGE_LISTEN SANDBOX_LISTEN \
    DEMO_PACK DEMO_ROLL WIDGET_TYPES WORKSPACE_VERSION PLATFORM COMPOSE_PROJECT_NAME COMPOSE_FILE COMPOSE_PROFILES
export OA_DIR="$repo"

theirs=$(their_folder) || exit 1
tmp=$(mktemp -d)
: >"$tmp/empty.env"
export OA_ENV_FILE="$tmp/empty.env"

# Stand-ins for containers of FINOS Workspace, carrying the labels compose gives its containers.
labels() { echo "--label com.docker.compose.project=$project --label com.docker.compose.service=$1"; }

# stand_in <container> <service> [docker run options…]: a container that only waits.
stand_in() {
    container=$1
    service=$2
    shift 2
    # The labels are two options and their values.
    # shellcheck disable=SC2046
    docker run -d --rm --name "$container" --pull never $(labels "$service") "$@" \
        --entrypoint python "$PYTHON_IMAGE" -c "import time; time.sleep(600)" >/dev/null
}

# api_stand_in <container> [docker run options…]: with Workspace's admin command's listings faked (stub/), and
# $tmp/plugins as the plugins folder. Its working folder is /tmp, where a test puts what the stand-in is to
# answer and, for the version, a pyproject.toml.
api_stand_in() {
    container=$1
    shift
    mkdir -p "$tmp/plugins"
    stand_in "$container" api -e PYTHONDONTWRITEBYTECODE=1 -e PYTHONPATH=/stub -v "$repo/install/test/stub":/stub:ro \
        -v "$tmp/plugins":/opt/widget-plugins:ro -w /tmp "$@"
}

finish() {
    if [ "$failed" = 0 ]; then echo "$1: PASS"; else echo "$1: FAIL"; exit 1; fi
}
