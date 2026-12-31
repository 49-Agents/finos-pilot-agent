#!/bin/sh
# Workspace's compose files with install/agent.compose.yml beside them are valid: it adds only its own
# services, moves only the app's port and hands the settings on. Nothing is started.
set -eu
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
trap 'rm -rf "$tmp"' EXIT INT TERM

# The resolved files hold settings, so they stay in the test's own folder and are never printed.
resolve() {
    name=$1
    shift
    "$@" config --format json >"$tmp/$name.json" 2>"$tmp/$name.err" || {
        fail "compose rejects the files ($name):"
        cat "$tmp/$name.err"
        finish config
    }
}
theirs_alone() {
    docker compose --env-file "$tmp/empty.env" -f "$theirs/docker-compose.yml" -f "$theirs/docker-compose.hub.yml" "$@"
}

resolve theirs theirs_alone
resolve theirs-all theirs_alone --profile '*'
resolve ours compose
resolve with-demo compose --profile demo
# The example as shipped, taken as someone would take it: copied, and passed both ways.
cp "$repo/install/env.example" "$tmp/agent.env"
dummy=not-a-real-key
printf 'ANTHROPIC_API_KEY=%s\n' "$dummy" >>"$tmp/agent.env"
OA_ENV_FILE="$tmp/agent.env" resolve env-file compose --env-file "$tmp/agent.env"
PAGE_LISTEN=127.0.0.1:8300 SANDBOX_LISTEN=127.0.0.1:8301 resolve narrowed compose
# And with its lines about the card beside the chat and about the name taken out of their comments; the
# name's line holds no name, so the default stands.
sed 's/^#OA_INVITE=/OA_INVITE=/; s/^#OA_AGENT_NAME=/OA_AGENT_NAME=/' "$repo/install/env.example" >"$tmp/invite.env"
resolve invite-off compose --env-file "$tmp/invite.env"
# A firm's own name, written into the env file as install/env.example says: as it stands, and in single
# quotes when it holds a $.
printf '%s\n' "OA_AGENT_NAME=Müller & Söhne's Desk" >"$tmp/name.env"
resolve named compose --env-file "$tmp/name.env"
printf '%s\n' "OA_AGENT_NAME='Cash\$Flow Desk'" >"$tmp/dollar.env"
resolve dollar compose --env-file "$tmp/dollar.env"
source_build() {
    docker compose --env-file "$tmp/empty.env" -f "$theirs/docker-compose.yml" -f "$repo/install/agent.compose.yml" "$@"
}
OA_IMAGE=workspace-api:local resolve source source_build --profile demo
pass "compose accepts the files: hub images or a source build, with and without the demo profile"

if (unset OA_DIR && compose config >/dev/null 2>"$tmp/unset.err"); then
    fail "without OA_DIR the files are accepted"
elif grep -q "Set OA_DIR" "$tmp/unset.err"; then
    pass "without OA_DIR compose stops and says to set it"
else
    fail "without OA_DIR: $(cat "$tmp/unset.err")"
fi

python3 -I - "$tmp" "$repo" <<'EOF' || failed=1
import json
import os
import re
import sys

tmp, repo = sys.argv[1:]
load = lambda name: json.load(open(f"{tmp}/{name}.json", encoding="utf-8"))["services"]
theirs, ours, demo, env_file, narrowed = (load(n) for n in ("theirs", "ours", "with-demo", "env-file", "narrowed"))
built = load("source")
invite_off = load("invite-off")
wrong = []


def expect(condition, what):
    print(f"  {'pass' if condition else 'FAIL'}  {what}")
    if not condition:
        wrong.append(what)


def ports(services, name):
    return sorted((p.get("host_ip", ""), str(p.get("published")), p["target"]) for p in services[name].get("ports", []))


# Compose merges services of the same name: apart from the one override of web, no service added here may be named like one of Workspace's.
written = open(f"{repo}/install/agent.compose.yml", encoding="utf-8").read().split("\nservices:\n", 1)[1]
mine = set(re.findall(r"^  ([\w-]+):$", written, re.M)) - {"web"}
taken = sorted(mine & set(load("theirs-all")))
expect(mine == {"our-page", "our-agent", "our-demo"} and not taken,
       f"no added service has the name of one of Workspace's, in any profile (clash: {taken})")
expect(set(ours) - set(theirs) == {"our-page", "our-agent"}, "adds our-page and our-agent")
expect(set(demo) - set(theirs) == {"our-page", "our-agent", "our-demo"}, "adds our-demo only with the profile")
changed = [name for name in theirs if name != "web" and ours[name] != theirs[name]]
expect(not changed, f"leaves Workspace's services as they are (changed: {changed})")
without_ports = lambda service: {k: v for k, v in service.items() if k != "ports"}
expect(without_ports(ours["web"]) == without_ports(theirs["web"]), "changes nothing of web but its ports")
expect(ports(theirs, "web") == [("", "3000", 8080), ("", "3001", 8081)], "Workspace's web publishes 3000 and 3001")
expect(ports(ours, "web") == [("", "3001", 8081)], "web keeps the sandbox port only")
expect(ports(ours, "our-page") == [("", "3000", 8080)], "our-page takes over port 3000")
expect(not ports(demo, "our-agent") and not ports(demo, "our-demo"), "the agent and the demo publish no port")
expect(ports(narrowed, "our-page") == [("127.0.0.1", "8300", 8080)] and ports(narrowed, "web") == [("127.0.0.1", "8301", 8081)],
       "PAGE_LISTEN and SANDBOX_LISTEN narrow the two ports")
told = lambda services: services["our-page"]["environment"].get("OA_INVITE")
expect(told(ours) == "1" and told(invite_off) == "0",
       f"our-page is told OA_INVITE, 1 unless the env file says 0 (as shipped: {told(ours)}, switched off: {told(invite_off)})")


def names(services):
    """What our-page and our-agent are told the agent is called. `compose config` prints every $ doubled."""
    told = services["our-page"]["environment"]["OA_AGENT_NAME"], services["our-agent"]["environment"]["AGENT_NAME"]
    return tuple(name.replace("$$", "$") for name in told)


expect(names(ours) == ("49 Pilot", "49 Pilot") and names(invite_off) == names(ours),
       f"our-page and our-agent are both told 49 Pilot, also with the env file's line left empty: {names(ours)}")
named, dollar = names(load("named")), names(load("dollar"))
expect(named == ("Müller & Söhne's Desk",) * 2 and dollar == ("Cash$Flow Desk",) * 2,
       f"a name from the env file reaches both as written: {named[0]}, {dollar[0]}")

for name in ("our-page", "our-agent", "our-demo"):
    mounts = demo[name].get("volumes", [])
    expect(mounts and all(v.get("read_only") and v["source"].startswith(repo + "/") and os.path.exists(v["source"])
                          for v in mounts), f"{name} mounts only folders of this repository, read only")
    expect("WL_STYLESHEET" not in demo[name].get("environment", {}), f"{name} leaves WL_STYLESHEET alone")
for label, services in (("hub images", demo), ("a source build", built)):
    images = {(services[n]["image"], services[n].get("platform")) for n in ("api", "our-agent", "our-demo")}
    expect(len(images) == 1, f"with {label} the agent and the demo run in the API's image")
example = dict(line.rstrip("\n").split("=", 1) for line in open(f"{repo}/install/env.example", encoding="utf-8")
               if "=" in line and not line.startswith("#"))
told = env_file["our-agent"]["environment"]
expect(example.get("MODEL") and told.get("MODEL") == example["MODEL"] and told.get("ANTHROPIC_API_KEY") == "not-a-real-key",
       "the model and its key come from the env file, as install/env.example names them")
holders = sorted(n for n, s in env_file.items() if "not-a-real-key" in json.dumps(s))
expect(holders == ["our-agent"], f"and the key reaches nothing else (holders: {holders})")
sys.exit(bool(wrong))
EOF

finish config
