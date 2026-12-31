#!/bin/sh
# Looks at a running install and says what is right, what is broken, and what is left for you to do.
# It changes nothing and needs only Docker.
#
#   install/check.sh [compose project]      the project of your Workspace; "workspace" unless you set one
#
# Exit status 1 when something is broken (FAIL). "todo" lines are steps still open.
set -u

repo=$(cd "$(dirname "$0")/.." && pwd)
project=${1:-${COMPOSE_PROJECT_NAME:-workspace}}
failed=0
# The versions of FINOS Workspace the page was checked with, separated by spaces.
CHECKED_VERSIONS="0.1.0"
# The sample data, as the containers of Workspace reach it.
demo_base=http://our-demo:5050

ok() { echo "  ok    $*"; }
bad() { echo "  FAIL  $*"; failed=1; }
todo() { echo "  todo  $*"; }

# The running containers of the project, one "service name" per line. A container is named, not numbered,
# in every command below, so the lines this prints can be copied.
running=""
container() { printf '%s\n' "$running" | awk -v service="$1" '$1 == service { print $2; exit }'; }
# Workspace's admin command in the API's container. It is only ever asked to list here.
admin_tool() { docker exec "$api" python -m scripts.workspace_admin "$@"; }

echo "Checking the compose project \"$project\"."
if ! docker version >/dev/null 2>&1; then
    bad "Docker does not answer. Run this where Workspace runs, as a user who may use Docker."
    exit 1
fi

version=$(docker compose version --short 2>/dev/null | sed 's/^v//')
if [ -z "$version" ]; then
    bad "docker compose (version 2) is not installed."
elif [ "$(printf '2.24.4\n%s\n' "$version" | sort -V | head -n 1)" != "2.24.4" ]; then
    bad "docker compose $version is too old for install/agent.compose.yml: 2.24.4 or newer is needed."
else
    ok "docker compose $version"
fi

[ -f "$repo/page/boot.js" ] && ok "the page script is in this copy" ||
    todo "page/boot.js is missing from this repository: the chat works, but the agent cannot act on the screen."

echo
echo "Containers"
running=$(docker ps --filter "label=com.docker.compose.project=$project" \
    --format '{{.Label "com.docker.compose.service"}} {{.Names}}')
web=$(container web)
api=$(container api)
page=$(container our-page)
agent=$(container our-agent)
demo=$(container our-demo)
if [ -z "$web$api" ]; then
    bad "no FINOS Workspace in the project \"$project\". Running projects: $(docker compose ls -q 2>/dev/null | tr '\n' ' ')"
    echo
    echo "Pass the right one: install/check.sh <project>"
    exit 1
fi
for pair in "web:$web" "api:$api" "our-page:$page" "our-agent:$agent"; do
    service=${pair%%:*}
    id=${pair#*:}
    if [ -n "$id" ]; then
        ok "$service is running ($id)"
    else
        bad "$service is not running. Start it with your compose files and install/agent.compose.yml (install/README.md, \"Start\")."
    fi
done

echo
echo "Service names"
# Compose merges services of the same name, so no service of yours may be called like one that
# install/agent.compose.yml adds. Compose notes on each container which files it came from, and which env
# files it was given.
label() { docker inspect --format "{{index .Config.Labels \"com.docker.compose.project.$1\"}}" "${web:-$api}" 2>/dev/null; }
files=$(label config_files)
folder=$(label working_dir)
env_files=$(label environment_file)
ours=$(sed -n '/^services:/,$ s/^  \([a-z0-9_-]*\):$/\1/p' "$repo/install/agent.compose.yml" | grep -vx web | tr '\n' ' ')
set -f
set --
yours=0
old_ifs=$IFS
IFS=,
for file in $env_files; do
    [ -f "$file" ] && set -- "$@" --env-file "$file"
done
for file in $files; do
    case $file in */install/agent.compose.yml) ;; *) set -- "$@" -f "$file" && yours=$((yours + 1)) ;; esac
done
IFS=$old_ifs
set +f
# Your files as compose reads them without this repository's. A file of yours that only adds settings to one
# of the services added here is no whole service by itself: --no-consistency reads it all the same.
read_yours() {
    OA_DIR=${OA_DIR:-$repo} docker compose --project-directory "$folder" "$@" --profile '*' config --no-consistency
}
by_hand="no file of yours may have a service of its own called $(echo ${ours% } | sed 's/ /, /g')"
if [ "$yours" = 0 ]; then
    todo "service names not compared: the containers do not say which compose files they came from."
    echo "        Look yourself: $by_hand."
elif model=$(read_yours "$@" 2>/dev/null); then
    # "whole <name>" is a service of your own under one of these names: it has an image or a build.
    # "adds <name>" is a service of this install that your files only add settings to.
    found=$(printf '%s\n' "$model" | awk -v ours="$ours" '
        BEGIN { count = split(ours, list, " "); for (i = 1; i <= count; i++) mine[list[i]] = 1 }
        /^[^ ]/ { top = $1; name = "" }
        top == "services:" && /^  [^ ]/ { name = $1; sub(/:$/, "", name); if (name in mine) kind[name] = "adds" }
        top == "services:" && (name in mine) && /^    (image|build):/ { kind[name] = "whole" }
        END { for (name in kind) print kind[name], name }' | sort)
    clash=$(printf '%s\n' "$found" | sed -n 's/^whole //p' | tr '\n' ' ')
    added=$(printf '%s\n' "$found" | sed -n 's/^adds //p' | tr '\n' ' ')
    if [ -n "$clash" ]; then
        bad "your compose files already use these names, and compose merges same-named services: $clash"
    else
        ok "no compose file of yours has a service of its own under an our-… name${added:+ (your files only add settings to ${added% })}"
    fi
else
    # The first line that is not a warning says what is wrong.
    why=$(read_yours "$@" 2>&1 >/dev/null | grep -v -e 'level=warning' -e '^WARN' | head -n 1)
    todo "service names not compared: compose cannot read your files: ${why:-it gives no reason}"
    echo "        Put that right and run check.sh again, or look yourself: $by_hand."
fi

echo
echo "The page"
if [ -n "$page" ]; then
    html=$(docker exec "$page" wget -qO- --header 'Accept: text/html' http://127.0.0.1:8080/ 2>/dev/null)
    tags=$(printf '%s' "$html" | grep -o '<script src="/our-agent/boot.js"></script><script src="/config.js"' | wc -l)
    if [ "$tags" -eq 1 ]; then
        ok "the app's page loads the agent's script, once, before the app's own"
    elif [ -z "$html" ]; then
        bad "our-page cannot fetch the app from the web container. Look at: docker logs $page"
    else
        bad "the agent's script tag is not in the app's page. Workspace's page may have changed: see install/proxy/nginx.conf.template."
    fi
    config=$(docker exec "$page" wget -qO- http://127.0.0.1:8080/our-agent/config.json 2>/dev/null)
    base=$(printf '%s' "$config" | sed -n 's/.*"agent_base": *"\([^"]*\)".*/\1/p')
    [ -n "$base" ] && ok "/our-agent/config.json names the agent's address: $base" ||
        bad "/our-agent/config.json does not name the agent's address."
    if [ -f "$repo/page/boot.js" ]; then
        docker exec "$page" wget -qO /dev/null http://127.0.0.1:8080/our-agent/boot.js 2>/dev/null &&
            ok "/our-agent/boot.js is served" || bad "/our-agent/boot.js is not served: is OA_DIR this repository?"
    fi
    published=$(docker port "$page" 8080/tcp 2>/dev/null | tr '\n' ' ')
    [ -n "$published" ] && ok "our-page is published on $published" || todo "our-page publishes no port (PAGE_LISTEN)."
else
    bad "not checked: our-page is not running."
fi
if [ -n "$api" ]; then
    # The version in the API's pyproject.toml is the release. The number in the app's sidebar is another one,
    # fixed when the web app was built, and Workspace's images carry no label.
    workspace_version=$(docker exec "$api" python -c '
import tomllib
with open("pyproject.toml", "rb") as file:
    about = tomllib.load(file)
print(about.get("project", {}).get("version") or about["tool"]["poetry"]["version"])' 2>/dev/null)
    case " $CHECKED_VERSIONS " in
    *" ${workspace_version:-unknown} "*) ok "FINOS Workspace $workspace_version, a version the page was checked with" ;;
    *)
        if [ -n "$workspace_version" ]; then
            todo "FINOS Workspace $workspace_version is not a version the page was checked with ($CHECKED_VERSIONS)."
        else
            todo "cannot tell which version of FINOS Workspace runs (the page was checked with $CHECKED_VERSIONS)."
        fi
        echo "        Open the app, open the chat with the round button at the top right, switch the chat to full screen"
        echo "        and back, and look at the browser's console for lines that begin with [our-agent]."
        ;;
    esac
fi

echo
echo "The agent"
if [ -n "$agent" ] && [ -n "$api" ]; then
    # Asked from the API's container, the way Workspace itself reaches the agent.
    address=${base:-http://our-agent:6070}
    if health=$(docker exec "$api" python -c '
import json, sys, urllib.request
base = sys.argv[1]
health = json.load(urllib.request.urlopen(base + "/v1/health", timeout=5))
urllib.request.urlopen(base + "/agents.json", timeout=5).read()
print(health.get("model") or "")' "$address" 2>/dev/null); then
        ok "Workspace reaches the agent at $address"
        if [ -z "$health" ]; then
            todo "no model is set: put MODEL and its key into install/agent.env, then recreate our-agent (install/README.md, \"Updating\")."
        else
            key=$(docker exec "$agent" python -c '
import os
model = os.environ.get("MODEL", "")
needs = {"anthropic": ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"), "openai": ("OPENAI_API_KEY", "OPENAI_BASE_URL")}
names = needs.get(model.partition(":")[0], ())
print("" if not names or any(os.environ.get(n) for n in names) else names[0])' 2>/dev/null)
            [ -z "$key" ] && ok "the model is $health" || todo "the model is $health, but $key is empty."
        fi
    else
        bad "Workspace cannot reach the agent. Look at: docker logs $agent"
    fi
    origin=$(docker exec "$agent" python -c 'import os; print(os.environ.get("AGENT_ORIGIN", ""))' 2>/dev/null)
    [ -z "${base:-}" ] || [ "$origin" = "$base" ] ||
        bad "the page is told $base but the agent expects $origin: set OA_AGENT_BASE in install/agent.env and recreate our-page and our-agent."
else
    bad "not checked: our-agent or api is not running."
fi

echo
echo "The Agent Kit plugin, agent-kit (tables and charts)"
# Who gets a plugin's widgets is decided in the app.
grant_where="/admin > Roles and Access > Edit permissions > Widget plugins"
plugins_dir=""
release=$(ls "$repo/plugin/agent-kit" 2>/dev/null | sort -V | tail -n 1)
if [ -n "$api" ]; then
    echo "        asking Workspace for its plugins (its admin command takes a while to start)…"
    plugins_dir=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/opt/widget-plugins"}}{{.Source}}{{end}}{{end}}' "$api")
    state=$(admin_tool plugin list --json 2>/dev/null |
        docker exec -i "$api" python -c '
import json, sys
listing = json.load(sys.stdin)
plugin = next((p for p in listing.get("plugins", []) if p["plugin_id"] == "agent-kit"), None)
if not listing.get("enabled"): print("off")
elif plugin is None: print("absent")
elif plugin.get("status") == "revoked": print("revoked")
elif not plugin.get("active_version"): print("unapproved")
elif plugin.get("status") != "enabled" or not plugin.get("enabled_entities"): print("disabled")
else: print("enabled|" + str(plugin["active_version"]))' 2>/dev/null)
    active_version=${state#*|}
    state=${state%%|*}
    admin="docker exec $api python -m scripts.workspace_admin plugin"
    case $state in
    enabled)
        ok "agent-kit is approved and enabled (version $active_version)"
        if [ -n "$release" ] && [ "$active_version" != "$release" ]; then
            todo "Workspace has agent-kit $active_version approved; this repository has $release. See plugin/README.md for how to update it."
        fi
        todo "if some people are not offered its widgets, give it to their role: $grant_where"
        ;;
    off) todo "widget plugins are off (the API has no WIDGET_PLUGINS_DIR). To do without them, set WIDGET_TYPES=builtin in install/agent.env and recreate our-demo." ;;
    revoked) todo "agent-kit was revoked, so its widgets are off. To undo that: $admin restore agent-kit" ;;
    absent | unapproved | disabled)
        case $state in
        absent) missing="Workspace does not list it yet" ;;
        unapproved) missing="not approved yet" ;;
        *) missing="approved, not enabled yet" ;;
        esac
        todo "install agent-kit ($missing):"
        [ "$state" = absent ] && echo "          cp -r \"$repo/plugin/agent-kit\" \"${plugins_dir:-<your plugins folder>}/\""
        [ "$state" != disabled ] && {
            echo "          $admin rescan"
            echo "          $admin approve agent-kit $release --acknowledge"
        }
        echo "          $admin enable agent-kit --all"
        echo "        Then give it to the roles that should see it, in the app: $grant_where"
        ;;
    *) bad "cannot read the plugin list from the API." ;;
    esac
else
    bad "not checked: api is not running."
fi

echo
echo "Sample data"
# The command that adds one of the fund's three backends for an organization:
#   add_command <entity id> <portfolio|market|research>
add_command() {
    echo "          docker exec $api python -m scripts.workspace_admin data-backend add $1 --name \"Harbor Lane $2\" --url $demo_base/$2"
}

# What the organizations have of the fund, and what is left to do. Workspace's admin command cannot list what a role
# grants, so the grant is a reminder, in words that stay true once it is done.
organization_data() {
    if ! organizations=$(admin_tool entity list --json --size 1000 2>/dev/null | docker exec -i "$api" python -c '
import json, sys
for organization in json.load(sys.stdin)["items"]:
    print(organization["uuid"], organization["name"])' 2>/dev/null); then
        bad "cannot read the organizations from the API."
        return
    fi
    said="" complete=""
    while read -r id name; do
        [ -n "$id" ] || continue
        if ! missing=$(admin_tool data-backend list "$id" --json 2>/dev/null | docker exec -i "$api" python -c '
import json, sys
added = {backend["url"].rstrip("/") for backend in json.load(sys.stdin)}
print(*[part for part in ("portfolio", "market", "research") if sys.argv[1] + "/" + part not in added])' "$demo_base" 2>/dev/null); then
            bad "cannot read the data backends of the organization \"$name\" from the API."
            said=yes
        elif [ -z "$missing" ]; then
            ok "the fund's three addresses are added for the organization \"$name\""
            said=yes complete=yes
        elif [ "$missing" != "portfolio market research" ]; then
            addresses=""
            for part in $missing; do addresses="$addresses $demo_base/$part"; done
            todo "the organization \"$name\" lacks:$addresses"
            echo "        Add what is missing for it too: the ones already added can no longer be connected by hand."
            for part in $missing; do add_command "$id" "$part"; done
            echo "        Then give all three to a role (install/README.md, \"The sample data for everyone\")."
            said=yes
        fi
    done <<EOF
$organizations
EOF
    if [ -n "$complete" ]; then
        todo "people see the fund only through a role: if Apps does not offer \"Fund overview\", give the three"
        echo "        backends, their widgets and the two apps to a role (install/README.md, \"The sample data for everyone\")."
    fi
    [ -z "$said" ] || return

    # No organization has any of it: both ways.
    count=$(printf '%s\n' "$organizations" | grep -c .)
    entity="<entity id>"
    [ "$count" != 1 ] || entity=${organizations%% *}
    todo "the fund is not added for the organization. Two ways: take one of them for all three addresses."
    echo "        For yourself, signed in as Admin or Developer (what a person connected for themselves does not"
    echo "        show here): Connections > Connect Backend, once for each of"
    echo "          $demo_base/portfolio   $demo_base/market   $demo_base/research"
    echo "        For everyone: add them for the organization, then give them to a role (install/README.md,"
    echo "        \"The sample data for everyone\"):"
    for part in portfolio market research; do add_command "$entity" "$part"; done
    if [ "$count" != 1 ]; then
        echo "        The organizations, each after its entity id:"
        printf '%s\n' "$organizations" | sed 's/^/          /'
    fi
}

if [ -z "$demo" ]; then
    echo "        not started (optional): add --profile demo to the compose command."
elif [ -z "$api" ]; then
    bad "not checked: api is not running."
elif about=$(docker exec "$api" python -c '
import json, sys, urllib.request
about = json.load(urllib.request.urlopen(sys.argv[1] + "/", timeout=5))
print(about["fund"], "as of", about["as_of"])' "$demo_base" 2>/dev/null); then
    ok "our-demo serves $about"
    echo "        asking Workspace for its organizations and their data backends…"
    organization_data
else
    bad "our-demo is running but does not answer. Look at: docker logs $demo"
fi

echo
echo "In the app"
todo "each person who will use the agent adds it once, signed in as Admin or Developer: AI > Add Agent, address ${base:-http://our-agent:6070}"
echo "        Accounts of type User cannot add an agent, and cannot use one that somebody else added."
if [ -n "$api" ]; then
    # Only the two numbers are printed, never who. Left out unless every account's type is there.
    echo "        asking Workspace for its accounts…"
    admin_tool user list --json --size 10000 2>/dev/null | docker exec -i "$api" python -c '
import json, sys
page = json.load(sys.stdin)
kinds = [(account.get("permissions") or {}).get("name") for account in page["items"]]
if kinds and all(kinds) and len(kinds) == page["total"]:
    can = sum(kind in ("Admin", "Developer") for kind in kinds)
    print(f"        Accounts that can add it: {can}. Accounts that cannot: {len(kinds) - can}.")' 2>/dev/null
fi

echo
[ "$failed" = 0 ] && echo "Nothing is broken." || echo "Something is broken: see the FAIL lines."
exit "$failed"
