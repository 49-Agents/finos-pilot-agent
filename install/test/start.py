"""Starts one service of a resolved compose file as a plain container, or waits until it is healthy.

Image, command, settings, mounts and restrictions are the compose file's own; the container has a name of
the test's own, publishes no port and takes no service name on the network, so it cannot be mistaken for a
service of the running Workspace.

    start.py run <config.json> <service> <container> <network> [docker run options…]
    start.py wait <config.json> <service> <container>        runs the service's own health check
"""

from __future__ import annotations

import json
import subprocess
import sys
import time


def plain(value):
    """The value as a container gets it: `compose config` prints every `$` doubled, as a compose file has
    to write it."""
    if isinstance(value, str):
        return value.replace("$$", "$")
    if isinstance(value, list):
        return [plain(item) for item in value]
    if isinstance(value, dict):
        return {name: plain(item) for name, item in value.items()}
    return value


def arguments(service: dict) -> tuple[list[str], list[str]]:
    """The `docker run` options and the command line after the image."""
    options: list[str] = []
    for name, value in (service.get("environment") or {}).items():
        options += ["--env", f"{name}={value}"]
    for volume in service.get("volumes", []):
        if volume["type"] != "bind":
            raise SystemExit(f"start.py knows bind mounts only, not {volume['type']}")
        options += ["--volume", f"{volume['source']}:{volume['target']}" + (":ro" if volume.get("read_only") else "")]
    if service.get("working_dir"):
        options += ["--workdir", service["working_dir"]]
    if service.get("user"):
        options += ["--user", service["user"]]
    if service.get("read_only"):
        options += ["--read-only"]
    for path in service.get("tmpfs", []):
        options += ["--tmpfs", path]
    for capability in service.get("cap_drop", []):
        options += ["--cap-drop", capability]
    for setting in service.get("security_opt", []):
        options += ["--security-opt", setting]
    command = list(service.get("command") or [])
    if service.get("entrypoint"):
        program, *rest = service["entrypoint"]
        options += ["--entrypoint", program]
        command = rest + command
    return options, command


def wait(service: dict, container: str) -> None:
    kind, *test = service["healthcheck"]["test"]
    assert kind == "CMD", kind
    deadline = time.monotonic() + 20
    while subprocess.run(["docker", "exec", container, *test], capture_output=True).returncode:
        if time.monotonic() > deadline:
            raise SystemExit(f"{container} did not become healthy within 20 seconds")
        time.sleep(0.3)


def main() -> None:
    action, config, service_name, container, *rest = sys.argv[1:]
    with open(config, encoding="utf-8") as handle:
        service = plain(json.load(handle)["services"][service_name])
    if action == "wait":
        wait(service, container)
        return
    network, *extra = rest
    options, command = arguments(service)
    subprocess.run(
        ["docker", "run", "--detach", "--pull", "never", "--name", container, "--network", network,
         *options, *extra, service["image"], *command],
        check=True, stdout=subprocess.DEVNULL,
    )


if __name__ == "__main__":
    main()
