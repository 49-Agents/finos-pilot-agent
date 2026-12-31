#!/bin/sh
# What install/check.sh says about the agent-kit plugin in each state it can be in. A stand-in for the
# API's container answers `plugin list`; only the plugin's lines are looked at, so the other services need
# not run. No published ports; removed at the end.
#
#   SESSION=s6 install/test/plugin-states.sh
set -eu
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"

project=$PREFIX-states
cleanup() {
    docker rm -f "$project-api" >/dev/null 2>&1 || true
    rm -rf "$tmp"
}
trap cleanup EXIT INT TERM
docker rm -f "$project-api" >/dev/null 2>&1 || true
api_stand_in "$project-api" --network none

# state <plugin state> <what the plugin section must say>… -- <what it must not say>…
state() {
    name=$1
    shift
    docker exec "$project-api" python -c "open('/tmp/plugin-state', 'w').write('$name')"
    "$repo/install/check.sh" "$project" 2>&1 | sed -n '/^The Agent Kit plugin, agent-kit/,/^$/p' >"$tmp/said.txt"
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
        pass "plugin $name"
    else
        fail "plugin $name$wrong"
        cat "$tmp/said.txt"
    fi
}

admin="docker exec $project-api python -m scripts.workspace_admin plugin"
release=$(ls "$repo/plugin/agent-kit" | sort -V | tail -n 1)
where="/admin > Roles and Access > Edit permissions > Widget plugins"
state absent "Workspace does not list it yet" "cp -r \"$repo/plugin/agent-kit\" \"$tmp/plugins/\"" "$admin rescan" \
    "$admin approve agent-kit $release --acknowledge" "$admin enable agent-kit --all" "$where"
state unapproved "not approved yet" "$admin rescan" "$admin approve agent-kit $release --acknowledge" "$admin enable agent-kit --all" -- "cp -r"
state disabled "approved, not enabled yet" "$admin enable agent-kit --all" "$where" -- "cp -r" " approve "
state enabled "ok    agent-kit is approved and enabled" "$where" -- "cp -r" " approve " " enable "
state older "agent-kit is approved and enabled (version 1.1.0)" "Workspace has agent-kit 1.1.0 approved; this repository has $release" "$where"
state revoked "$admin restore agent-kit" -- " approve " " enable "
state off "widget plugins are off" "WIDGET_TYPES=builtin" -- "$admin"

finish plugin-states
