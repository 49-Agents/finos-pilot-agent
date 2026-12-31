"""Holds what the proxy answers against what the web container behind it answers. proxy.sh runs it.

    proxy_check.py <proxy> <folder of page files>
    proxy_check.py --settings <host> <name> <0 or 1> <what was set> …    reads config.json of each
"""

from __future__ import annotations

import gzip
import json
import re
import sys
import time
from pathlib import Path

import httpx

WEB = "http://web:8080"
TAG = b'<script src="/our-agent/boot.js"></script>'
PAGES = ("/", "/app", "/index.html")
HTML = {"accept": "text/html,application/xhtml+xml"}

failed = False


def expect(condition: bool, what: str) -> bool:
    global failed
    print(f"  {'pass' if condition else 'FAIL'}  {what}")
    failed = failed or not condition
    return condition


def fetch(client: httpx.Client, url: str, **headers) -> tuple[httpx.Response, bytes]:
    """The reply and its bytes as sent, undecoded."""
    with client.stream("GET", url, headers={"accept-encoding": "identity", **headers}) as reply:
        return reply, b"".join(reply.iter_raw())


def wait_for(client: httpx.Client, proxy: str) -> None:
    deadline = time.monotonic() + 15
    while True:
        try:
            client.get(f"{proxy}/our-agent/config.json").raise_for_status()
            return
        except httpx.HTTPError:
            if time.monotonic() > deadline:
                raise SystemExit("The proxy did not answer within 15 seconds.")
            time.sleep(0.2)


def settings(invite: int, name: str = "49 Pilot") -> dict:
    return {"name": name, "agent_base": "http://our-agent:6070", "invite": invite}


def told(rows: list[str]) -> None:
    """Each proxy's config.json reads as the name and the invitation it was started for."""
    deadline = time.monotonic() + 10
    with httpx.Client(timeout=5) as client:
        for host, name, invite, what in zip(rows[0::4], rows[1::4], rows[2::4], rows[3::4], strict=True):
            said = "no answer"
            while True:
                try:
                    said = client.get(f"http://{host}:8080/our-agent/config.json").content.decode()
                    break
                except httpx.HTTPError:
                    if time.monotonic() > deadline:
                        break
                    time.sleep(0.2)
            try:
                read = json.loads(said)
            except ValueError:
                read = None
            expect(read == settings(int(invite), name), f"{what}: {said}")
    sys.exit(failed)


def main() -> None:
    if sys.argv[1] == "--settings":
        told(sys.argv[2:])
    proxy, files = sys.argv[1], Path(sys.argv[2])
    with httpx.Client(timeout=15) as client:
        wait_for(client, proxy)

        for path in PAGES:
            theirs, original = fetch(client, WEB + path, **HTML)
            ours, page = fetch(client, proxy + path, **HTML)
            before = page.find(TAG)
            expect(
                ours.status_code == theirs.status_code
                and page.count(b"/our-agent/boot.js") == 1
                and 0 <= before < page.find(b'src="/config.js"')
                and page.replace(TAG, b"", 1) == original,
                f"{path}: Workspace's page plus exactly one tag, before /config.js",
            )
            for header in ("content-type", "content-security-policy", "cache-control"):
                expect(ours.headers.get(header) == theirs.headers.get(header), f"{path}: {header} as Workspace sends it")

        _, original = fetch(client, WEB + "/", **HTML)
        asset = next(p for p in re.findall(r'(?:src|href)="(/[^"]+\.js)"', original.decode()) if p != "/config.js")
        for path in ("/config.js", asset, "/logo.svg"):
            theirs, expected = fetch(client, WEB + path)
            ours, got = fetch(client, proxy + path)
            expect(ours.status_code == 200 and got == expected, f"{path}: byte for byte Workspace's ({len(got)} bytes)")
            expect(ours.headers["content-type"] == theirs.headers["content-type"], f"{path}: content type as Workspace sends it")

        # A browser that already holds the page from before the install must get the new one.
        theirs, _ = fetch(client, WEB + "/", **HTML)
        held = {"if-none-match": theirs.headers["etag"], "if-modified-since": theirs.headers["last-modified"]}
        expect(client.get(WEB + "/", headers={**HTML, **held}).status_code == 304, "Workspace's web container would answer 'not modified' here")
        again, page = fetch(client, proxy + "/", **HTML, **held)
        expect(again.status_code == 200 and TAG in page, "a page held from before the install is sent again, with the tag")
        theirs, _ = fetch(client, WEB + asset)
        cached = client.get(proxy + asset, headers={"if-none-match": theirs.headers["etag"]})
        expect(cached.status_code == 304, "other files are still cached by the browser")

        zipped, body = fetch(client, proxy + "/", **{**HTML, "accept-encoding": "gzip"})
        expect(zipped.headers.get("content-encoding") == "gzip" and TAG in gzip.decompress(body), "pages are compressed on the way out")
        zipped, body = fetch(client, proxy + asset, **{"accept-encoding": "gzip"})
        expect(zipped.headers.get("content-encoding") == "gzip", "so are scripts")

        head = client.head(proxy + "/", headers=HTML)
        expect(head.status_code == 200, "HEAD works")

        config = client.get(proxy + "/our-agent/config.json")
        expect(
            config.headers["content-type"].startswith("application/json") and config.json() == settings(1),
            f"/our-agent/config.json: {config.text}",
        )

        served = sorted(p for p in files.rglob("*") if p.is_file())
        expect(bool(served), "there are page files to serve")
        for file in served:
            name = file.relative_to(files).as_posix()
            reply, got = fetch(client, f"{proxy}/our-agent/{name}")
            kind = {".js": "application/javascript", ".mjs": "application/javascript", ".json": "application/json",
                    ".css": "text/css", ".svg": "image/svg+xml"}.get(file.suffix)
            expect(
                reply.status_code == 200 and got == file.read_bytes() and reply.headers.get("cache-control") == "no-cache"
                and (kind is None or reply.headers["content-type"].startswith(kind)),
                f"/our-agent/{name}: the file itself, never stale",
            )

        for path in ("/our-agent/no-such-file.js", "/our-agent/../our-agent/no-such-file.js", "/our-agent/..%2f..%2fetc/passwd"):
            reply = client.get(proxy + path)
            expect(reply.status_code in (400, 404) and b"root:" not in reply.content, f"{path}: {reply.status_code}")
        reply = client.get(proxy + "/")
        expect("nginx/" not in reply.headers.get("server", ""), "the proxy does not tell its version")

    sys.exit(failed)


if __name__ == "__main__":
    main()
