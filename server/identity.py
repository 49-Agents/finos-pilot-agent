"""Who is asking.

Every request from a FINOS Workspace carries `X-Workspace-Identity`, a token its API signs (ES256, five
minutes, audience = the origin the agent was added with). The API publishes its public keys at
`/.well-known/jwks.json`. A valid token is the only thing the server believes: `X-Workspace-User` alone can
be written by anyone who reaches the port.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import httpx
import jwt

log = logging.getLogger("agent.identity")

TOKEN_HEADER = "x-workspace-identity"
USER_HEADER = "x-workspace-user"
ALGORITHM = "ES256"
KEYS_FRESH_SECONDS = 300
# While the API is away the keys read last stay good, but not for longer than this.
KEYS_END_SECONDS = 60 * 60
# A token with an unknown key makes the server ask for the keys again, but not more often than this. Without
# any key nobody can be let in, so then it asks sooner.
KEYS_RETRY_SECONDS = 10
NO_KEYS_RETRY_SECONDS = 1
# How long a request waits for a key that is not there yet. Nobody else waits with it.
KEYS_WAIT_SECONDS = 2
CLOCK_LEEWAY_SECONDS = 30

FetchKeys = Callable[[], Awaitable[dict[str, Any]]]


class NotAllowed(Exception):
    """The caller is not known (401) or asks for something of another user (403)."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def keys_from(api_url: str) -> FetchKeys:
    async def fetch() -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(f"{api_url}/.well-known/jwks.json")
            response.raise_for_status()
            return response.json()

    return fetch


class Identity:
    def __init__(self, origin: str, fetch_keys: FetchKeys, *, check: bool = True) -> None:
        self._origin = origin
        self._fetch_keys = fetch_keys
        self._check = check
        self._keys: dict[str, jwt.PyJWK] = {}
        self._asked = float("-inf")
        self._loaded = float("-inf")
        self._loading: asyncio.Task[None] | None = None

    async def user(self, headers: Mapping[str, str]) -> str:
        """The email of the signed-in user, or NotAllowed."""
        if not self._check:
            return headers.get(USER_HEADER) or "local"
        token = headers.get(TOKEN_HEADER)
        if not token:
            raise NotAllowed(401, "no_identity", "The request carries no identity of a workspace user.")
        try:
            key = await self._key(jwt.get_unverified_header(token).get("kid"))
            claims = jwt.decode(
                token,
                key,
                algorithms=[ALGORITHM],
                audience=self._origin,
                leeway=CLOCK_LEEWAY_SECONDS,
                options={"require": ["exp", "aud", "sub"]},
            )
        except jwt.InvalidAudienceError as error:
            log.warning("an identity token is meant for another address than AGENT_ORIGIN (%s)", self._origin)
            raise NotAllowed(401, "bad_identity", "The identity token is meant for another agent.") from error
        except jwt.InvalidTokenError as error:
            log.warning("an identity token was refused: %s", type(error).__name__)
            raise NotAllowed(401, "bad_identity", "The identity token is not valid.") from error
        return str(claims.get("email") or claims["sub"])

    def refresh(self) -> None:
        """Reads the keys again when it is time, beside the requests: nobody waits for it."""
        if self._check and time.monotonic() - self._loaded > KEYS_FRESH_SECONDS:
            self._load()

    def close(self) -> None:
        if self._loading is not None:
            self._loading.cancel()

    async def _key(self, kid: Any) -> jwt.PyJWK:
        if kid in self._good_keys():
            self.refresh()
        elif (loading := self._load()) is not None:
            await asyncio.wait({loading}, timeout=KEYS_WAIT_SECONDS)
        keys = self._good_keys()
        if kid in keys:
            return keys[kid]
        if not keys:
            raise NotAllowed(401, "no_keys", "The workspace's keys could not be read, so nobody can be recognised.")
        raise jwt.InvalidTokenError("unknown key")

    def _good_keys(self) -> dict[str, jwt.PyJWK]:
        return self._keys if time.monotonic() - self._loaded <= KEYS_END_SECONDS else {}

    def _load(self) -> asyncio.Task[None] | None:
        """The reading of the keys that is under way or begins now. None when the last one is too short ago."""
        if self._loading is None or self._loading.done():
            now = time.monotonic()
            if now - self._asked < (KEYS_RETRY_SECONDS if self._good_keys() else NO_KEYS_RETRY_SECONDS):
                return None
            self._asked = now
            self._loading = asyncio.get_running_loop().create_task(self._read(now))
        return self._loading

    async def _read(self, now: float) -> None:
        try:
            published = await self._fetch_keys()
            self._keys = {
                entry["kid"]: jwt.PyJWK(entry, algorithm=ALGORITHM)
                for entry in published["keys"]
                if entry.get("kid") and entry.get("kty") == "EC"
            }
            self._loaded = now
        except Exception as error:
            log.warning("the workspace's keys could not be read: %s", type(error).__name__)
