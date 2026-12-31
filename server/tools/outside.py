"""Tools outside the workspace's widgets: the user's MCP servers (`find_tools`, `call_tool`) and, when the
firm has switched it on, a page of the web (`read_web`).

Their own Agent Tools refuse our agent, so the web is read by this server. That is
behind the setting `WEB_FETCH` (off unless set), and the address is checked before anything connects to it:
only http and https on their own ports, no address of this machine or of a private network, a size cap, a time
limit, text only. The model may not make an address up either, because it could carry data of the chat out: see
`_given`.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import re
import socket
import zlib
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from html import unescape
from typing import Any
from urllib.parse import unquote, urljoin, urlsplit

import httpx

from server import wire
from server.config import ConfigError
from server.data.cards import Card, clip, cut, render_cards
from server.data.files import decode_text
from server.data.sql import DataError, quote
from server.registry import Result, Tool, ToolError
from server.tools.catalog import (
    AGENT_TOOLS,
    RESULT_CHARS,
    WORKSPACE,
    mcp_tools,
    offered,
    schema_problem,
    search,
    shelf_of,
    spelled,
    tool_hit,
    words,
)
from server.tools.consent import Deed, approve, changing, kept_args

WEB_BYTES = 2_000_000  # of the page, unpacked
WEB_SECONDS = 15.0  # for everything: names, connections, redirects, the body
WEB_REDIRECTS = 5
# Says nothing of us or of the firm.
AGENT_HEADER = "Mozilla/5.0 (compatible; page-reader/1.0)"
TRANSPORT: httpx.AsyncBaseTransport | None = None  # None: the network. Tests put their own here.


def web_enabled(env: Mapping[str, str] | None = None) -> bool:
    value = (os.environ if env is None else env).get("WEB_FETCH", "")
    return value.strip().lower() in ("1", "true", "yes", "on")


# ---- which addresses may be read ----


class Refused(Exception):
    """An address or an answer we will not take. The message is for the model."""


@dataclass
class Page:
    url: str
    content_type: str
    charset: str
    data: bytes


_NAT64 = ipaddress.ip_network("64:ff9b::/96")
# Platform addresses of cloud machines that look public and are not.
_PLATFORM = frozenset({"168.63.129.16"})


# Networks and names a firm adds to what is never read, and names of which every address may be read.
DENY, ALLOW = "WEB_FETCH_DENY", "WEB_FETCH_ALLOW"
_LABEL = r"[a-z0-9_](?:[a-z0-9_-]*[a-z0-9_])?"
_HOST_NAME = re.compile(rf"(?:\*\.)?(?:{_LABEL}\.)*(?=[a-z0-9-]*[a-z]){_LABEL}")  # the last part is no number


def _listed(setting: str, env: Mapping[str, str] | None = None) -> list[Any]:
    """The networks and names of a setting. ConfigError for an entry that is neither: it would be of no effect,
    and nobody would know."""
    found: list[Any] = []
    for part in (os.environ if env is None else env).get(setting, "").split(","):
        if not (part := part.strip().lower().rstrip(".")):
            continue
        try:
            found.append(ipaddress.ip_network(part, strict=False))
            continue
        except ValueError:
            name = _ascii(part)
        if not _HOST_NAME.fullmatch(name):
            raise ConfigError(
                f"{setting} holds {part!r}, which is neither a network like 10.20.0.0/16 nor a name like "
                "intranet.example."
            )
        found.append(name)
    return found


def _ascii(name: str) -> str:
    """A host name as it travels: bücher.example is xn--bcher-kva.example."""
    try:
        return name.encode("ascii").decode()
    except UnicodeEncodeError:
        try:
            return httpx.URL(f"http://{name}/").raw_host.decode("ascii")
        except (httpx.InvalidURL, UnicodeError):
            return name


def _under(host: str, name: str) -> bool:
    return host == name or host.endswith(f".{name}")


def _public(address: Any) -> bool:
    """Whether an address is of the open internet. Addresses that carry an IPv4 address inside are judged by
    that one."""
    if address.version == 6:
        inner = address.ipv4_mapped or address.sixtofour
        if address.teredo:
            inner = address.teredo[1]
        if address in _NAT64:
            inner = ipaddress.ip_address(int(address) & 0xFFFFFFFF)
        if inner is not None:
            return _public(inner)
    return address.is_global and not address.is_multicast and not address.is_reserved


def _own(address: str) -> bool:
    """Whether the address is one of this machine's, however public it looks."""
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as probe:
            probe.bind((address, 0))
    except OSError:
        return False
    return True


async def _addresses(host: str, port: int) -> list[str]:
    """Where a name points, once every address it has was found allowed."""
    denied = _listed(DENY)
    name = host.lower().rstrip(".")
    if any(isinstance(d, str) and _under(name, d.removeprefix("*.")) for d in denied):
        raise Refused(f"{host} is on the firm's list of addresses that are not read.")
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise Refused(f"No server is found under {host}.") from None
    found = list(dict.fromkeys(str(info[4][0]) for info in infos))
    for text in found:
        address = ipaddress.ip_address(text.split("%")[0])
        listed = any(not isinstance(d, str) and address.version == d.version and address in d for d in denied)
        if listed or text in _PLATFORM or not _public(address) or _own(text):
            raise Refused(f"{host} is inside a private network or this machine, which is never read.")
    if not found:
        raise Refused(f"No server is found under {host}.")
    return sorted(found, key=lambda text: ":" in text)  # IPv4 first: containers often have no IPv6


def _checked(url: str) -> tuple[httpx.URL, int]:
    """An address we may try, and its port. It is taken apart once, by what will send the request, so that a
    second reading of an odd one cannot name another server."""
    try:
        target = httpx.URL(url)
    except httpx.InvalidURL:
        raise Refused("That is not a readable address.") from None
    if target.scheme not in ("http", "https"):
        raise Refused("Only http and https addresses are read.")
    if not target.raw_host:
        raise Refused("The address names no server.")
    if target.userinfo:
        raise Refused("Addresses that carry a user name or password are not read.")
    port = target.port if target.port is not None else 443 if target.scheme == "https" else 80
    if port not in (80, 443):
        raise Refused("Only the usual ports of the web, 80 and 443, are read.")
    return target, port


_TEXT_TYPES = re.compile(r"^(text/|application/(json|xml|xhtml\+xml|csv|javascript)$)|\+(json|xml)$")


async def _body(response: httpx.Response) -> bytes:
    """The body, unpacked, never more than the cap."""
    encoding = response.headers.get("content-encoding", "").strip().lower()
    if encoding not in ("", "identity", "gzip", "x-gzip", "deflate"):
        raise Refused("The page is packed in a way that cannot be read.")
    unpack = zlib.decompressobj(zlib.MAX_WBITS | 32) if encoding not in ("", "identity") else None
    body = bytearray()
    async for chunk in response.aiter_raw():
        try:
            body += unpack.decompress(chunk, WEB_BYTES + 1 - len(body)) if unpack else chunk
        except zlib.error:
            raise Refused("The page is packed in a way that cannot be read.") from None
        if len(body) > WEB_BYTES:
            raise Refused(f"The page is larger than {WEB_BYTES // 1_000_000} MB, which is the limit.")
    return bytes(body)


async def _get(client: httpx.AsyncClient, url: str) -> Page | str:
    """One request, to an address that was checked: the page, or where it redirects to."""
    target, port = _checked(url)
    # The name that is checked is spelled as the request will carry it.
    addresses = await _addresses(target.raw_host.decode("ascii"), port)
    netloc = target.netloc.decode("ascii")
    headers = {
        "Host": netloc,
        "User-Agent": AGENT_HEADER,
        "Accept": "text/html,application/xhtml+xml,application/json,text/plain,text/csv;q=0.9,*/*;q=0.1",
        "Accept-Encoding": "identity",
    }
    problem = None
    for address in addresses:
        # The connection goes to the checked address itself; the name travels in Host and in TLS.
        request = client.build_request(
            "GET", target.copy_with(host=address), headers=headers,
            extensions={"sni_hostname": target.raw_host.decode("ascii")},
        )
        try:
            response = await client.send(request, stream=True)
        except httpx.ConnectError as error:
            problem = error
            continue
        try:
            if response.is_redirect and (location := response.headers.get("location")):
                return urljoin(url, location)
            if response.status_code >= 400:
                raise Refused(f"The server answered {response.status_code} {response.reason_phrase}.")
            content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
            if content_type and not _TEXT_TYPES.search(content_type):
                raise Refused(f"That is {clip(content_type, 60)}, not a page of text.")
            return Page(url, content_type, response.charset_encoding or "", await _body(response))
        finally:
            await response.aclose()
    raise Refused(f"{target.host} cannot be reached: {clip(problem, 120)}")


async def fetch_page(url: str) -> Page:
    """A page of the open internet, or Refused. Every redirect is checked like the first address."""
    try:
        async with asyncio.timeout(WEB_SECONDS):
            # No proxy, cookie or credential of the machine goes along.
            async with httpx.AsyncClient(transport=TRANSPORT, trust_env=False, timeout=WEB_SECONDS) as client:
                for _ in range(WEB_REDIRECTS + 1):
                    client.cookies.clear()
                    answer = await _get(client, url)
                    if isinstance(answer, Page):
                        return answer
                    url = answer
        raise Refused("The address redirects too often.")
    except TimeoutError:
        raise Refused(f"The page did not arrive within {WEB_SECONDS:.0f} seconds.") from None
    except (httpx.HTTPError, httpx.InvalidURL, UnicodeError) as error:
        raise Refused(f"The page cannot be read: {clip(str(error) or type(error).__name__, 160)}") from None


def page_text(page: Page) -> str:
    text = None
    if page.charset:
        try:
            text = page.data.decode(page.charset, errors="replace")
        except LookupError:  # a charset nobody knows, or one that is no text encoding
            pass
    if text is None:
        text = decode_text(page.data)
    if text is None or "\x00" in text[:8192]:
        raise Refused("That is not a page of text.")
    return text


def _data_type(content_type: str, text: str) -> str:
    """How the data gate should read a page; JSON is left for it to recognise."""
    if "html" in content_type or text.lstrip()[:15].lower().startswith(("<!doctype html", "<html")):
        return "html"
    if content_type.endswith("csv"):
        return "csv"
    return "" if content_type.endswith("json") else "txt"


def file_fetcher(loop: asyncio.AbstractEventLoop) -> Callable[[str], bytes] | None:
    """For the data gate, which runs in a worker thread: a file their data only links to. None while the
    server is not allowed to fetch."""
    if not web_enabled():
        return None

    def fetch(url: str) -> bytes:
        return asyncio.run_coroutine_threadsafe(fetch_page(url), loop).result().data

    return fetch


# ---- which addresses the model may ask for ----

_ADDRESS = re.compile(r"https?://[^\s<>\"'|]+", re.IGNORECASE)
_NAMED = re.compile(r"(?<![\w@.-])(?:[^\W_](?:[\w-]*[^\W_])?\.)+[^\W\d_]{2,}(?![\w@-])")  # site.example, no ann@example.org


def _site(host: str) -> str:
    return _ascii(host.lower().rstrip(".")).removeprefix("www.")


def _sites_in(text: str) -> set[str]:
    """The hosts somebody names in a text, with or without `https://`."""
    found = {_site(match[0]) for match in _NAMED.finditer(text)}
    for match in _ADDRESS.finditer(text):
        try:
            found.add(_site(httpx.URL(match[0]).host))
        except httpx.InvalidURL:
            continue
    return found


def _on_the_firms_list(host: str) -> bool:
    """`site.example` stands for that host, `*.site.example` also for every host under it."""
    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        address = None
    for entry in _listed(ALLOW):
        if isinstance(entry, str):
            if _under(host, entry[2:]) if entry.startswith("*.") else _site(host) == _site(entry):
                return True
        elif address is not None and address.version == entry.version and address in entry:
            return True
    return False


def _bare(url: str) -> str:
    """The address without what does not matter for where it leads."""
    return re.sub(r"^https?://", "", url.split("#")[0], flags=re.IGNORECASE).rstrip("/")


def _whole(address: str) -> re.Pattern[str]:
    """Finds a bare address where it stands as a whole: neither the beginning of a longer one nor a part of
    another. Only its host may be spelled in other capitals, because even those could carry something out."""
    host = re.match(r"[^/?]*", address)[0]
    return re.compile(
        rf"(?<![\w/=%&?#.:@~+-])(?:https?://)?(?i:{re.escape(host)}){re.escape(address[len(host):])}/?"
        r"(?:#[^\s<>\"'|)\]]*)?(?=[.,;:!?…'\"*_]*(?:$|[\s<>|\"'`)\]}]))"
    )


def _small(text: str) -> str:
    """Small letters as SQLite's lower() writes them."""
    return "".join(letter.lower() if letter.isascii() else letter for letter in text)


def _texts_read(ctx: Any, address: str) -> Iterator[str]:
    """What this chat has read that may hold the address, which comes without `https://`."""
    for skill in ctx.request.get("selected_skills") or ():
        if isinstance(skill, dict):
            yield str(skill.get("contentMarkdown") or "")
    yield from (str(kept["content"]) for kept in list(shelf_of(ctx.run.chat).skills.values()))

    data, needle = ctx.data, _small(address)
    sources = dict(data.sources)
    yield from (str(source["url"]) for source in sources.values() if source.get("url"))
    for entry in data.listing():
        source = sources.get(entry["sid"]) or {}
        # The model writes the queries itself, and what it asked a source for may only come back as an echo.
        asked = f"{json.dumps(source.get('input_args'), ensure_ascii=False, default=str)} {source.get('url')}"
        if source.get("kind") in (None, "derived") or needle in _small(unquote(asked)):
            continue
        try:
            if entry["kind"] == "text":
                yield from (passage.text for passage in data.search(address, entry["id"], 20))
                continue
            for column in data.card(entry["id"]).columns:
                if column.type == "text":
                    name, wanted = quote(column.name), needle.replace("'", "''")
                    found = data.query(
                        f"SELECT {name} FROM {quote(entry['id'])} WHERE instr(lower({name}), '{wanted}') "
                        f"ORDER BY length({name}) LIMIT 20"
                    )
                    yield from (str(row[0]) for row in found.rows)
        except DataError:
            continue  # it was read anew meanwhile, or searching it takes too long


def _given(ctx: Any, url: str) -> bool:
    """Whether the address is not of the model's own making. Any address on a host that the user wrote in this
    chat, that their app sent along as a link, or that the firm lists; every other one only as it stands in
    something this chat has read. An address can carry data to whoever reads the log of its server."""
    host = _checked(url)[0].raw_host.decode("ascii").lower().rstrip(".")
    written = [str(m.get("content") or "") for m in wire.messages_of(ctx.request) if m.get("role") == "human"]
    links = [str(link) for link in ctx.request.get("urls") or ()]
    if any(_site(host) in _sites_in(text) for text in (ctx.question, *written, *links)):
        return True
    if _on_the_firms_list(host):
        return True
    address = _bare(url)
    whole = _whole(address)
    return any(whole.search(text) for text in _texts_read(ctx, address))


# ---- read_web ----

_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


async def read_web(ctx: Any, args: dict[str, Any]) -> Result:
    url = args["url"].strip()
    if not web_enabled():
        raise ToolError("not_available", "Reading web pages is switched off on this server.")
    if "://" not in url:
        url = f"https://{url}"
    try:
        host = _checked(url)[0].host
        if not await asyncio.to_thread(_given, ctx, url):
            raise ToolError(
                "not_given",
                "Nobody gave this address. Read only what the user wrote, or an address exactly as it stands in the "
                "data you read. Otherwise ask the user for it.",
            )
    except Refused as error:
        raise ToolError("web_refused", str(error)) from None
    ctx.step(f"Reading {host}", {"address": clip(url, 300)})
    try:
        page = await fetch_page(url)
        text = page_text(page)
    except Refused as error:
        raise ToolError("web_refused", str(error)) from None

    kind = _data_type(page.content_type, text)
    title = _TITLE.search(text) if kind == "html" else None
    split = urlsplit(page.url)
    name = " ".join(unescape(title.group(1)).split()) if title else ""
    source = {
        "kind": "web", "name": clip(name or f"{split.hostname}{split.path}".rstrip("/"), 100),
        "origin": split.hostname, "url": page.url, "input_args": {},
    }
    entry = {"items": [{"content": text, "data_format": {"data_type": kind}}]}
    cards = await asyncio.to_thread(ctx.data.ingest, entry, source)
    return _cards(ctx, cards, f"Read {source['name']}")


def _cards(ctx: Any, cards: list[Card], label: str) -> Result:
    sids = list(dict.fromkeys(card.sid for card in cards if card.sid and card.ok))
    for sid in sids:
        ctx.sources.use(sid)
    ok = any(card.ok for card in cards)
    return Result(ok, render_cards(cards, RESULT_CHARS), label=cut(label, 120), sources=sids)


# ---- the user's MCP tools ----


def _properties(entry: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    schema = entry.get("input_schema")
    schema = schema if isinstance(schema, dict) else {}
    properties = schema.get("properties")
    required = schema.get("required")
    return (
        properties if isinstance(properties, dict) else {},
        [str(name) for name in required] if isinstance(required, list) else [],
    )


def _signature(entry: Mapping[str, Any]) -> str:
    """The parameters of a tool in one line; `*` marks the ones it must be given."""
    properties, required = _properties(entry)
    parts = []
    for name, schema in properties.items():
        schema = schema if isinstance(schema, dict) else {}
        kind = schema.get("type") or ("choice" if "enum" in schema else "")
        if isinstance(schema.get("enum"), list):
            kind = "|".join(str(value) for value in schema["enum"][:6])
        parts.append(f"{name}{'*' if name in required else ''}" + (f": {kind}" if kind else ""))
    return ", ".join(parts) or "none"


async def find_tools(ctx: Any, args: dict[str, Any]) -> Result:
    tools = mcp_tools(ctx.request)
    label = "Looking for a tool of the connected servers"
    if not tools:
        return Result(True, "The user has no connected tools that can be called.", label=label)
    query = args["query"].strip()
    by_ref = {f"{entry['server_id']}/{entry['tool_name']}": entry for entry in tools}
    found = search([tool_hit(entry) for entry in tools], query, 5) if words(query) else []
    head = ""
    if not found:
        head = f"Nothing matches '{clip(query, 60)}'. " if words(query) else ""
        head += f"{len(tools)} tools in all; some of them:\n"
        found = [tool_hit(entry) for entry in tools[:5]]
    blocks = []
    for hit in found:
        entry = by_ref[hit.ref]
        described = clip(entry.get("description"), 220)
        blocks.append(
            f"- server {entry['server_id']}, tool {entry['tool_name']}: {described}\n"
            f"  arguments: {clip(_signature(entry), 400)}"
        )
    return Result(True, cut(head + "\n".join(blocks), RESULT_CHARS), label=label)


# Which tools only look (agent-server.md, section 8). The name starts with such a word, and what follows is what is
# looked at, `order` in `get_order`, until `and` or `or` brings a second deed. The request says nothing else of what a
# tool does but its description.
_LOOKS = frozenset(
    "analyse analyze calculate calc check compare compute convert count describe exact explain fetch find get "
    "list look lookup preview query read search show summarise summarize validate view".split()
)
# Of these, the ones that also name a thing: `list_create` makes a list, it does not list anything.
_LOOKS_OR_THINGS = frozenset("check count list look preview query search show view".split())
_REMOVES = frozenset("delete destroy drop purge remove revoke".split())
_CHANGES = _REMOVES | frozenset(
    "accept add adjust allocate amend append apply approve archive assign attach book buy call cancel change charge "
    "checkout clear close commit confirm copy create deploy deposit disable edit email enable erase execute export "
    "extend flag grant import insert invite kill link lock mark merge modify move notify order patch pay place post "
    "prune publish push put rebalance redeem refund register reject rename renew replace reset restart restore "
    "rollback run save schedule sell send set settle share sign start stop submit swap sync tag terminate toggle trade "
    "transfer trigger truncate undo unlock update upload upsert void wipe withdraw write".split()
)
_JOINS = frozenset(("and", "or"))
_RUNS = frozenset(("run", "execute"))  # `run_query` queries
# An argument that takes a statement or a program: with it, a tool that queries can also delete. What it was given
# says whether it does.
_SQL = frozenset(("sql", "query", "statement"))
_SQL_CHANGES = re.compile(
    r"\b(?:insert|update|delete|drop|alter|create|merge|truncate|grant|call|exec(?:ute)?)\b", re.IGNORECASE
)
_PROGRAMS = frozenset(("code", "script", "command", "cmd"))
_CODE_CHARS = 16  # `code` may as well be that of a country


# What a description may say before it says what the tool does: "This tool", "Use this to", "A tool that allows you to".
_OPENING = re.compile(
    r"\W*(?:(?:use )?this(?: (?:tool|function))?(?: (?:to|will|can))?|(?:an? |the )?(?:tool|function) (?:to|that|which|for)"
    r"|(?:allows?|lets?) (?:you|users?|the user)(?: to)?|(?:is |can be )?used to)\b\W*",
    re.IGNORECASE,
)


def _forms(word: str) -> set[str]:
    """What a verb may be the form of: "creates", "adding" and "copied" of create, add and copy."""
    found = {word}
    for ending, instead in (("s", ""), ("es", ""), ("ies", "y"), ("ing", ""), ("ing", "e"), ("ed", ""), ("d", ""), ("ied", "y")):
        if word.endswith(ending) and len(word) > len(ending) + 1:
            base = word[: -len(ending)] + instead
            found |= {base, base[:-1]} if base[-1:] == base[-2:-1] else {base}  # "dropping"
    return found


def _begins_with(verbs: frozenset[str], text: str) -> bool:
    """Is the first thing the text says of a tool one of these verbs, in any form? "Checks out" is one word."""
    while opening := _OPENING.match(text):
        text = text[opening.end() :]
    first, second = (*spelled(text[:200]), "", "")[:2]
    return bool(_forms(first) & verbs) or bool({form + second for form in _forms(first)} & verbs)


def _tells_of_looking(description: str) -> bool:
    """Does a description say that the tool looks, and not at once that it does something else as well?"""
    if _begins_with(_CHANGES, description) or not _begins_with(_LOOKS, description):
        return False
    said = spelled(description.partition(". ")[0])
    return not any(one in {"and", "or", "then"} and _forms(two) & _CHANGES for one, two in zip(said, said[1:], strict=False))


def _holds_a_deed(parts: list[str]) -> bool:
    return bool(_CHANGES.intersection(parts) or _CHANGES.intersection(map("".join, zip(parts, parts[1:], strict=False))))


def only_looks(name: str, given: Mapping[str, Any] | None = None, description: str = "") -> bool:
    """Whether a tool of an MCP server can be called without asking, by its name, its description and the arguments it
    is given. In doubt the user is asked."""
    parts, stems = spelled(name), words(name)
    if parts[:1] and parts[0] in _RUNS and stems[1:2] and stems[1] in _LOOKS:
        parts, stems = parts[1:], stems[1:]
    if not parts or stems[0] not in _LOOKS or "".join(parts[:2]) in _CHANGES:  # `check_out` is one word
        return False
    if _REMOVES.intersection(parts) or "then" in parts:  # neither is ever the name of what is looked at
        return False
    if _begins_with(_CHANGES, description):
        return False
    second = next((at for at, part in enumerate(parts) if part in _JOINS), len(parts))
    if _holds_a_deed(parts[second + 1 :]):
        return False
    if stems[0] in _LOOKS_OR_THINGS and _holds_a_deed(parts[1:]) and not _tells_of_looking(description):
        return False
    return not any(_may_change(name, value) for name, value in (given or {}).items())


def _may_change(name: str, value: Any) -> bool:
    """Could this argument be a statement or a program that changes something?"""
    if isinstance(value, dict):
        return any(_may_change(inner, one) for inner, one in value.items())
    text = value if isinstance(value, str) else json.dumps(value)
    if name.lower() in _SQL or "sql" in spelled(name):
        return bool(_SQL_CHANGES.search(text))
    return name.lower() in _PROGRAMS and (len(text) > _CODE_CHARS or bool(re.search(r"\s", text)))


def _tool_entry(ctx: Any, server: str, tool: str) -> dict[str, Any]:
    if server == WORKSPACE:
        raise ToolError("use_ours", "The workspace's own tools are reached through your own tools, not call_tool.")
    if server == AGENT_TOOLS:
        raise ToolError("not_available", "Their Agent Tools refuse this agent. Do without them.")
    entry = offered(ctx.request, tool, server)
    if entry is None:
        raise ToolError("unknown_tool", f"No server '{clip(server, 60)}' has a tool '{clip(tool, 60)}'. Use find_tools.")
    return entry


async def call_tool(ctx: Any, args: dict[str, Any]) -> Result:
    args, agreed = kept_args(ctx, "call_tool", args)
    server, tool = args["server"].strip(), args["tool"].strip().removeprefix(f"{args['server'].strip()}/")
    entry = _tool_entry(ctx, server, tool)
    given = {name: value for name, value in (args.get("arguments") or {}).items() if not name.startswith("x-agent-")}
    if problem := schema_problem(entry.get("input_schema"), given):
        raise ToolError("bad_args", f"{tool} takes other arguments: {problem}. They are: {_signature(entry)}.")

    described = str(entry.get("description") or "")
    changes = not only_looks(tool, given, described)
    label = f"Running {tool} on {server}"
    arguments = {"server_id": entry["server_id"], "tool_name": entry["tool_name"], "parameters": given}

    async def run() -> list[Any]:
        return await ctx.browser.call("execute_agent_tool", arguments, label, changes=changes)

    if changes:
        told = [f"{name} = {value if isinstance(value, str) else json.dumps(value)}" for name, value in given.items()]
        lines = told or ["It takes no arguments."]
        if sentence := re.split(r"\.\s+|(?<=[!?])\s+", described.strip(), maxsplit=1)[0]:
            lines.insert(0, f"It says of itself: “{clip(sentence, 120)}”")
        deed = Deed(
            key=f"call_tool:{server}/{tool}:{json.dumps(given, sort_keys=True, default=str)}",
            title=f"Run {tool} on {server}?",
            lines=lines,
            delete=bool(_REMOVES.intersection(words(tool))) or _begins_with(_REMOVES, described),
        )
        if asked := await approve(ctx, "call_tool", args, deed, agreed):
            return asked
        try:
            with changing(ctx, deed):
                data = await run()
        finally:
            shelf_of(ctx.run.chat).reads.clear()  # it may have changed what the widgets show
    else:
        data = await run()

    items: list[Any] = []
    for part in data or []:
        items += part["items"] if isinstance(part, dict) and isinstance(part.get("items"), list) else [part]
    if not items:
        text = f"{tool} on {server} ran and gave nothing back."
        return Result(True, text, label=f"Ran {tool} on {server}", changed=changes)
    source = {"kind": "tool", "name": tool, "origin": server, "widget_id": tool, "input_args": given}
    fetch = file_fetcher(asyncio.get_running_loop())
    cards = await asyncio.to_thread(ctx.data.ingest, {"items": items}, source, fetch)
    for card in cards:
        if card.kind == "error":
            ctx.notice("tool_failed", f"Could not run “{tool}” on {server}: {clip(card.body, 160)}")
    return replace(_cards(ctx, cards, f"Ran {tool} on {server}"), changed=changes)


# ---- the tools ----


def _has_mcp_tools(request: Mapping[str, Any]) -> bool:
    return bool(mcp_tools(request))


def tools(env: Mapping[str, str] | None = None) -> list[Tool]:
    """The tools of this module; `read_web` only where the firm has switched it on. ConfigError for a list of
    addresses that cannot be read, so that the server does not start with a hole in it."""
    for setting in (DENY, ALLOW):
        _listed(setting, env)
    found = [
        Tool(
            name="find_tools",
            description="Search the tools of the user's connected MCP servers. Up to 5, with their arguments.",
            input_schema={
                "type": "object",
                "properties": {"query": {"type": "string", "maxLength": 200}},
                "required": ["query"],
                "additionalProperties": False,
            },
            where="server",
            group="outside",
            changes=False,
            run=find_tools,
            needs=_has_mcp_tools,
        ),
        Tool(
            name="call_tool",
            description="Run a tool that find_tools listed. The user is asked first if it changes something.",
            input_schema={
                "type": "object",
                "properties": {
                    "server": {"type": "string"},
                    "tool": {"type": "string"},
                    "arguments": {"type": "object"},
                },
                "required": ["server", "tool"],
                "additionalProperties": False,
            },
            where="browser",
            group="outside",
            changes=False,  # most of them only look; those that change ask, one call at a time
            run=call_tool,
            needs=_has_mcp_tools,
        ),
    ]
    if web_enabled(env):
        found.append(
            Tool(
                name="read_web",
                description=(
                    "Read one web page as text: an address the user gave, or one exactly as it stands in data you read."
                ),
                input_schema={
                    "type": "object",
                    "properties": {"url": {"type": "string", "maxLength": 2000}},
                    "required": ["url"],
                    "additionalProperties": False,
                },
                where="server",
                group="outside",
                changes=False,
                run=read_web,
            )
        )
    return found


TOOLS = tools()
