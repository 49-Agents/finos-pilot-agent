"""Stands in for FINOS Workspace's admin command in the install tests. It answers only what check.sh asks, all
of it a listing with `--json`, in the shape Workspace's command prints: `plugin list`, `entity list`,
`data-backend list <entity>` and `user list`. A test chooses what is there by writing /tmp/plugin-state,
/tmp/data-state and /tmp/user-state."""

from __future__ import annotations

import json
import sys
from pathlib import Path


def plugin(status: str, version: str | None, organisations: int) -> dict:
    return {"plugin_id": "agent-kit", "status": status, "active_version": version, "enabled_entities": organisations}


PLUGIN_STATES = {
    "off": [],
    "absent": [],
    "unapproved": [plugin("disabled", None, 0)],
    "disabled": [plugin("enabled", "1.2.0", 0)],
    "enabled": [plugin("enabled", "1.2.0", 1)],
    "older": [plugin("enabled", "1.1.0", 1)],
    "revoked": [plugin("revoked", "1.2.0", 1)],
}

ACME = "11111111-1111-4111-8111-111111111111"
BETA = "22222222-2222-4222-8222-222222222222"
NAMES = {ACME: "Acme Capital", BETA: "Beta Partners"}
FUND = ("portfolio", "market", "research")


def backend(number: int, name: str, url: str) -> dict:
    uuid = f"00000000-0000-4000-8000-{number:012d}"
    return {"name": name, "url": url, "endpointHeaders": [], "uuid": uuid, "id": uuid,
            "createdDate": "2026-12-29T10:00:00", "updatedDate": "2026-12-29T10:00:00",
            "isEntityBackend": True, "mcpServers": None}


def fund(*parts: str) -> list[dict]:
    """The firm's own backend, which is not part of the fund, and these of the fund's."""
    return [backend(0, "Reference backend", "http://reference-backend:6020/")] + [
        backend(FUND.index(part) + 1, f"Harbor Lane {part}", f"http://our-demo:5050/{part}") for part in parts]


# The organizations and their data backends. "unreadable" is listed and then not found.
DATA_STATES = {
    "none": {ACME: fund()},
    "two": {ACME: fund("portfolio", "research")},
    "all": {ACME: fund(*FUND)},
    "two-organizations": {ACME: fund(), BETA: fund()},
    "one-organization-of-two": {ACME: fund(*FUND), BETA: fund("market")},
    "unreadable": {ACME: None},
}

# The accounts' types; None is an account without one.
USER_STATES = {
    "mixed": ["Admin", "Developer", "User", "User", "User"],
    "one-of-each": ["Admin", "User"],
    "untyped": ["Admin", None],
}


def state(name: str, default: str) -> str:
    kept = Path(f"/tmp/{name}")
    return kept.read_text().strip() if kept.exists() else default


def page(items: list, size: int) -> dict:
    return {"items": items[:size], "total": len(items), "page": 1, "size": size,
            "pages": -(-len(items) // size)}


def organizations() -> dict:
    return DATA_STATES[state("data-state", "none")]


def entity(uuid: str) -> dict:
    return {"uuid": uuid, "name": NAMES[uuid], "sharing_enabled": True, "disabled": False}


def account(number: int, kind: str | None) -> dict:
    uuid = f"33333333-3333-4333-8333-{number:012d}"
    permissions = None if kind is None else {"entity_uuid": ACME, "name": kind, "uuid": uuid, "entity": entity(ACME)}
    return {"uuid": uuid, "email": f"person{number}@example.com", "permissions": permissions}


def answer(words: list[str], size: int) -> object:
    match words:
        case ["plugin", "list"]:
            chosen = state("plugin-state", "absent")
            return {"enabled": chosen != "off", "development": False, "plugins": PLUGIN_STATES[chosen]}
        case ["entity", "list"]:
            return page([entity(uuid) for uuid in organizations()], size)
        case ["data-backend", "list", uuid]:
            backends = organizations().get(uuid)
            if backends is None:
                raise SystemExit("✗ Error (404): Entity not found")
            return backends
        case ["user", "list"]:
            return page([account(n, kind) for n, kind in enumerate(USER_STATES[state("user-state", "mixed")])], size)
    raise SystemExit(f"unexpected arguments: {sys.argv[1:]}")


def main() -> None:
    words = sys.argv[1:]
    size = 100
    if "--size" in words:
        at = words.index("--size")
        size = int(words[at + 1])
        del words[at:at + 2]
    if "--json" not in words:
        raise SystemExit(f"the stand-in answers in JSON only: {sys.argv[1:]}")
    words.remove("--json")
    print(json.dumps(answer(words, size), indent=2))


if __name__ == "__main__":
    main()
