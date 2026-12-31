#!/bin/sh
# What install/check.sh says about the sample data in each state it can be in and, from the same stand-ins,
# about who can add the agent and which version of Workspace runs. Stand-ins for the web, API and demo
# containers; a small server in the API's stand-in answers as our-demo. No published ports; removed at the
# end.
#
#   SESSION=s6 install/test/data-states.sh
set -eu
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"

project=$PREFIX-data
cleanup() {
    docker rm -f "$project-web" "$project-api" "$project-our-demo" >/dev/null 2>&1 || true
    rm -rf "$tmp"
}
trap cleanup EXIT INT TERM
docker rm -f "$project-web" "$project-api" "$project-our-demo" >/dev/null 2>&1 || true

stand_in "$project-web" web --network none &
stand_in "$project-our-demo" our-demo --network none &
api_stand_in "$project-api" --network none --add-host our-demo:127.0.0.1
wait

# our-demo's front page, which check.sh asks for from the API's container.
docker exec -d "$project-api" python -c '
import http.server, json

class Demo(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"fund": "Harbor Lane Capital", "as_of": "2026-10-26"}).encode())

    def log_message(self, *args):
        pass

http.server.HTTPServer(("127.0.0.1", 5050), Demo).serve_forever()'
docker exec "$project-api" python -c '
import time, urllib.request
for attempt in range(50):
    try:
        urllib.request.urlopen("http://our-demo:5050/", timeout=1)
        break
    except OSError:
        time.sleep(0.1)'

# put <file of the stand-in> <content>
put() { docker exec "$project-api" python -c 'import sys; open("/tmp/" + sys.argv[1], "w").write(sys.argv[2])' "$1" "$2"; }
version() { put pyproject.toml "$(printf '[tool.poetry]\nname = "backend"\nversion = "%s"\n' "$1")"; }
look() { "$repo/install/check.sh" "$project" >"$tmp/check.txt" 2>&1 || true; }

# says <section> <what is looked at> <line it must say>… -- <line it must not say>…
says() {
    section=$1
    what=$2
    shift 2
    sed -n "/^$section\$/,/^\$/p" "$tmp/check.txt" >"$tmp/said.txt"
    wrong=""
    expected=yes
    for line in "$@"; do
        if [ "$line" = -- ]; then
            expected=no
        elif grep -qF -- "$line" "$tmp/said.txt"; then
            [ "$expected" = yes ] || wrong="$wrong
        should not say: $line"
        else
            [ "$expected" = no ] || wrong="$wrong
        does not say: $line"
        fi
    done
    if [ -z "$wrong" ]; then
        pass "$what"
    else
        fail "$what$wrong"
        cat "$tmp/said.txt"
    fi
}

acme=11111111-1111-4111-8111-111111111111
beta=22222222-2222-4222-8222-222222222222
demo=http://our-demo:5050
# The command that adds one of the fund's connections: add <entity id> <source>
add() { echo "docker exec $project-api python -m scripts.workspace_admin data-backend add $1 --name \"Harbor Lane $2\" --url $demo/$2"; }

version 0.1.0
put data-state none
look
says "Sample data" "none added: both ways, with the commands for the one organization" \
    "ok    our-demo serves Harbor Lane Capital as of 2026-10-26" \
    "todo  the fund is not added for the organization" \
    "For yourself" "Connections > Connect Backend" "$demo/portfolio   $demo/market   $demo/research" \
    "For everyone" "$(add $acme portfolio)" "$(add $acme market)" "$(add $acme research)" \
    "The sample data for everyone" \
    -- "as an administrator" "<entity id>" "can no longer" "only through a role"
says "In the app" "each person adds the agent, and only Admin and Developer accounts can" \
    "todo  each person who will use the agent adds it once, signed in as Admin or Developer: AI > Add Agent, address http://our-agent:6070" \
    "Accounts of type User cannot add an agent, and cannot use one that somebody else added." \
    "Accounts that can add it: 2. Accounts that cannot: 3."
says "The page" "a version the page was checked with" \
    "ok    FINOS Workspace 0.1.0, a version the page was checked with" \
    -- "is not a version"

# What the guide says to run is what check.sh writes out, with its two placeholders.
missing=""
grep -F "data-backend add" "$tmp/check.txt" |
    sed "s/^ *//; s/$project-api/<api container>/; s/$acme/<entity id>/" >"$tmp/commands.txt"
while IFS= read -r line; do
    grep -qxF -- "$line" "$repo/install/README.md" || missing="$missing
        not in the README: $line"
done <"$tmp/commands.txt"
if [ "$(grep -c . "$tmp/commands.txt")" = 3 ] && [ -z "$missing" ]; then
    pass "the README has the same three commands"
else
    fail "the README has the same three commands$missing"
fi

version 0.2.0
put data-state two
look
says "Sample data" "two of three added: the missing one, and no connecting by hand" \
    "todo  the organization \"Acme Capital\" lacks: $demo/market" "can no longer be connected by hand" \
    "$(add $acme market)" \
    -- "$(add $acme portfolio)" "$(add $acme research)" "is not added for the organization" "ok    the fund's three"
says "The page" "a version the page was not checked with: what to try" \
    "todo  FINOS Workspace 0.2.0 is not a version the page was checked with (0.1.0)." \
    "switch the chat to full screen" "lines that begin with [our-agent]" \
    -- "ok    FINOS Workspace"

docker exec "$project-api" python -c 'import os; os.remove("/tmp/pyproject.toml")'
put data-state all
put user-state untyped
look
says "Sample data" "all three added: ok, and the grant as a reminder" \
    "ok    the fund's three addresses are added for the organization \"Acme Capital\"" \
    "todo  people see the fund only through a role: if Apps does not offer \"Fund overview\"" \
    "The sample data for everyone" \
    -- "data-backend add" "Connect Backend" "connect it" "can no longer"
says "In the app" "an account without a type: no counts" \
    "todo  each person who will use the agent" -- "Accounts that can add it"
says "The page" "no version to read" \
    "todo  cannot tell which version of FINOS Workspace runs (the page was checked with 0.1.0)." \
    "lines that begin with [our-agent]"

put data-state two-organizations
look
says "Sample data" "two organizations without it: the id is the reader's to choose" \
    "todo  the fund is not added for the organization" "$(add '<entity id>' portfolio)" \
    "$acme Acme Capital" "$beta Beta Partners"

put data-state one-organization-of-two
look
says "Sample data" "one organization with it and one with part of it" \
    "ok    the fund's three addresses are added for the organization \"Acme Capital\"" \
    "todo  the organization \"Beta Partners\" lacks: $demo/portfolio $demo/research" \
    "$(add $beta portfolio)" "$(add $beta research)" \
    -- "$(add $beta market)" "is not added for the organization"

put data-state unreadable
look
says "Sample data" "backends that cannot be read are not reported as absent" \
    "FAIL  cannot read the data backends of the organization \"Acme Capital\"" \
    -- "is not added for the organization" "ok    the fund's three" "data-backend add"

docker rm -f "$project-our-demo" >/dev/null
look
says "Sample data" "the demo not started" "not started (optional)" -- "data-backend" "organization"

stand_in "$project-our-demo" our-demo --network none
docker rm -f "$project-api" >/dev/null
look
says "Sample data" "the API not running: not checked" \
    "FAIL  not checked: api is not running." -- "not started (optional)" "data-backend" "Connect Backend"
says "In the app" "the API not running: no counts" \
    "todo  each person who will use the agent" -- "Accounts that can add it"

finish data-states
