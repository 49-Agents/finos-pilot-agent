"""One streaming POST that answers with server-sent events: what both HTTP wires need.

Retries happen only while nothing of the answer has been shown. Every wait has a limit: the
connection, a silence inside the stream, and the whole model call with its retries. Cancelling
the task that reads the stream closes the connection.
"""

from __future__ import annotations

import asyncio
import functools
import json
import logging
import random
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass

import httpx

from .types import ModelError

log = logging.getLogger("server.model")

_RETRY_STATUS = frozenset({408, 409, 429, 500, 502, 503, 504, 529})
_CODES = {400: "bad_request", 401: "auth", 402: "billing", 403: "auth", 404: "not_found",
          413: "too_large", 422: "bad_request", 429: "rate_limit", 529: "overloaded"}
_PHRASES = {
    "auth": "The model service refused the key",
    "billing": "The model service reports a billing problem",
    "not_found": "The model service does not know this model or address",
    "too_large": "The request is too large for the model service",
    "rate_limit": "The model service's rate limit is reached",
    "overloaded": "The model service is overloaded",
    "server": "The model service failed",
    "bad_request": "The model service refused the request",
    "config": "The model service's address redirects elsewhere; set the address it points to",
}


@dataclass(frozen=True)
class Limits:
    connect: float = 10.0
    # Longest silence, before the answer starts or inside it. A service that sends events while
    # its model thinks is silent only when something broke; for one that does not, this is
    # math.inf and `total` alone ends the call.
    idle: float = 300.0
    total: float = 420.0    # one model call, retries included
    retries: int = 3
    max_wait: float = 30.0  # a longer Retry-After is not waited out


@functools.cache
def _ssl_context():
    # Loading the certificates blocks the event loop for tens of milliseconds, so do it once.
    return httpx.create_ssl_context()


class Reader:
    """Turns the server-sent events of one attempt into model events. One per attempt."""

    done = False

    def feed(self, name: str | None, data: str) -> list:
        raise NotImplementedError

    def finish(self) -> list:
        """The closing events; raises ModelError if the stream ended early."""
        raise NotImplementedError


class SSEClient:
    def __init__(self, base_url: str, headers: dict, *, secrets: tuple = (),
                 limits: Limits = Limits(), transport: httpx.AsyncBaseTransport | None = None,
                 sleep: Callable = asyncio.sleep):
        self._base_url = base_url.rstrip("/")
        self._headers = headers
        self._secrets = tuple(s for s in secrets if s)
        self._limits = limits
        self._sleep = sleep
        self._client = httpx.AsyncClient(
            transport=transport, verify=_ssl_context(),
            timeout=httpx.Timeout(connect=limits.connect, read=min(limits.idle, limits.total),
                                  write=30.0, pool=10.0))

    async def aclose(self) -> None:
        await self._client.aclose()

    async def stream(self, path: str, body: Callable[[], dict], reader: Callable[[], Reader],
                     adapt: Callable[[ModelError], bool]) -> AsyncIterator:
        """Yields the reader's events.

        `adapt(error)` is asked when the service rejects the request: it returns True after
        changing what the service does not take, and the request is sent again.
        """
        clock = asyncio.get_running_loop().time
        deadline = clock() + self._limits.total
        attempt = 0
        while True:
            shown = False
            try:
                async for event in self._attempt(path, body(), reader(), deadline):
                    shown = shown or event.type == "text"
                    yield event
                return
            except ModelError as error:
                error.message = self._redact(error.message)  # a service may quote the key
                error.args = (error.message,)
                if not shown and error.code == "bad_request" and adapt(error):
                    continue
                if shown or not error.retryable or attempt >= self._limits.retries:
                    raise
                wait = error.retry_after
                if wait is None:
                    wait = min(8.0, 0.5 * 2 ** attempt) * (1 + random.random() / 4)
                if wait > self._limits.max_wait or clock() + wait >= deadline:
                    raise
                log.warning("model call failed (%s), trying again in %.1f s", error.code, wait)
                await self._sleep(wait)
                attempt += 1

    async def _attempt(self, path: str, body: dict, reader: Reader, deadline: float):
        response = None
        try:
            request = self._client.build_request("POST", self._base_url + path, json=body,
                                                 headers=self._headers)
            response = await self._within(self._client.send(request, stream=True), deadline)
            if response.status_code >= 300:
                raise await self._status_error(response, deadline)
            lines = _lines(response.aiter_bytes())
            name, data = None, []
            while not reader.done:
                line = await self._within(anext(lines, None), deadline)
                if line is None:
                    break
                if line:
                    key, _, value = line.partition(":")
                    value = value.removeprefix(" ")
                    if key == "data":
                        data.append(value)
                    elif key == "event":
                        name = value
                    continue
                if data:
                    for event in reader.feed(name, "\n".join(data)):
                        yield event
                name, data = None, []
            if data and not reader.done:  # a last event without its blank line
                try:
                    events = reader.feed(name, "\n".join(data))
                except ModelError as error:
                    if error.code != "protocol":
                        raise
                    events = []  # cut in half: `finish` says the stream ended early
                for event in events:
                    yield event
            if reader.done:
                await _drain(lines)
            for event in reader.finish():
                yield event
        except httpx.TimeoutException as error:
            raise ModelError("timeout", "The model service did not answer in time.",
                             retryable=True) from error
        except (httpx.InvalidURL, httpx.UnsupportedProtocol) as error:
            raise ModelError("config", "The address of the model service is not valid. It starts "
                             "with http:// or https://.") from error
        except httpx.HTTPError as error:
            raise ModelError("connection",
                             f"The model service could not be reached ({type(error).__name__}).",
                             retryable=True) from error
        finally:
            if response is not None:
                await response.aclose()

    async def _within(self, awaitable, deadline: float):
        """Awaits under the limit for silence and the limit for the whole call."""
        left = deadline - asyncio.get_running_loop().time()
        try:
            async with asyncio.timeout(max(0.0, min(left, self._limits.idle))):
                return await awaitable
        except TimeoutError as error:
            if left <= self._limits.idle:
                raise ModelError("timeout", "The model took too long for one step.") from error
            raise ModelError("timeout", "The model service went silent.",
                             retryable=True) from error

    async def _status_error(self, response: httpx.Response, deadline: float) -> ModelError:
        status = response.status_code
        try:
            raw = await self._within(response.aread(), deadline)
        except (httpx.HTTPError, ModelError):
            raw = b""
        code = "config" if status < 400 else _CODES.get(
            status, "server" if status >= 500 else "bad_request")
        message = f"{_PHRASES[code]} (HTTP {status})."
        said, param = server_error(raw.decode("utf-8", "replace"))
        if said:
            message += f" It said: {self._redact(said)[:300]}"
        advice = response.headers.get("x-should-retry")
        retryable = advice == "true" if advice in ("true", "false") else status in _RETRY_STATUS
        return ModelError(code, message, retryable=retryable,
                          retry_after=_retry_after(response.headers), param=param)

    def _redact(self, text: str) -> str:
        for secret in self._secrets:
            text = text.replace(secret, "***")
        return text


async def _lines(chunks: AsyncIterator[bytes]) -> AsyncIterator[str]:
    """Lines split at newlines only: httpx's own reader also splits at U+2028, which JSON
    strings may hold unescaped."""
    pending = b""
    async for chunk in chunks:
        *complete, pending = (pending + chunk).split(b"\n")
        for line in complete:
            yield line.rstrip(b"\r").decode("utf-8", "replace")
    if pending:
        yield pending.rstrip(b"\r").decode("utf-8", "replace")


async def _drain(lines: AsyncIterator[str]) -> None:
    """Reads what follows the last event, so that the next step can use the same connection."""
    try:
        async with asyncio.timeout(1):
            async for _ in lines:
                pass
    except (TimeoutError, httpx.HTTPError):
        pass  # the answer is complete; only the connection is lost


def server_error(text: str) -> tuple[str, str]:
    """The sentence a service put into its error body, and the request field it named there."""
    try:
        body = json.loads(text)
        error = body.get("error", body)
        said, param = (error, None) if isinstance(error, str) else (error.get("message"),
                                                                    error.get("param"))
        if isinstance(said, str):
            return " ".join(said.split()), param if isinstance(param, str) else ""
    except (ValueError, AttributeError):
        pass
    text = " ".join(text.split())
    return "" if text.startswith("<") else text, ""  # an HTML error page says nothing


def _retry_after(headers: httpx.Headers) -> float | None:
    for name, scale in (("retry-after-ms", 0.001), ("retry-after", 1.0)):
        try:
            value = float(headers.get(name, ""))
        except ValueError:
            continue  # absent, or an HTTP date: the usual backoff applies
        if 0 <= value < float("inf"):
            return value * scale
    return None
