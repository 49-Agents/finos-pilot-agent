"""Settings of the server, read once from the environment."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

# The agent's name, unless the setting AGENT_NAME gives another. It stands only here: no route, event or file carries it.
AGENT_NAME = "49 Pilot"
# How their app tells our agent from the user's other agents, unless the setting AGENT_ID says otherwise.
AGENT_ID = "agent49"
AGENT_DESCRIPTION = (
    "Answers questions from all your data sources, shows where each figure comes from, "
    "and leads you through the workspace."
)
VERSION = "0.1.0"

ROOT = Path(__file__).resolve().parent.parent
FIRST_ROW_SECONDS = 1.5

PACE_SECONDS = 2.0  # The most a piece of the answer may be late.
PACE_CHARS = 500  # Characters shown per second when there is time.
PACE_LEAST = 0.1  # Seconds between pieces: closer together they read as one jump.
PACE_MOST = 200  # A table holds the next piece no longer than a long sentence.
BLOCK_GAP = 0.05  # Seconds after a piece leaves in which more text counts as part of its block.


class ConfigError(Exception):
    """A setting is missing or wrong. The message says which one and what to write there."""


@dataclass(frozen=True)
class Limits:
    """The numbers of agent-server.md section 10 (and the waits of section 5), in seconds."""

    model_turns: int = 24
    # How often one question may ask the browser: the setting BROWSER_CALLS.
    round_trips: int = 40
    # The time a run has with a stream open, and how much later the engine cuts one that did not finish
    # by itself. Their app gives up after 600.
    run_seconds: float = 540
    overrun_seconds: float = 20
    keep_alive: float = 15
    # How long a run waits for the browser or for a page before it expires.
    wait_seconds: float = 600
    # How long a run goes on by itself after its stream broke.
    alone_seconds: float = 60
    alone_turns: int = 1
    # A broken stream of a user whose page script never said hello ends the run after this.
    no_page_seconds: float = 5
    resume_seconds: float = 15
    # A page that was not heard for this long is not counted on any more.
    hello_seconds: float = 30 * 60
    # How long a question waits for a page that nobody knows (the server was restarted) to say that it is
    # there. 0: no page is asked.
    meet_seconds: float = 0.6
    screen_grace: float = 3
    # A chat that shows nothing this long after the question gets one row that says it is being worked on. 0: none.
    # Such a row depends on the speed of the machine, so a config made by hand, as in the tests, has none:
    # `Config.from_env` switches it on. It is no setting, so it does not count when limits are compared.
    first_row_seconds: float = field(default=0, compare=False)
    pace_seconds: float = field(default=0, compare=False)
    # More equal requests of one chat than `burst` within `burst_seconds` are their app's request loop.
    burst: int = 20
    burst_seconds: float = 10
    # A chat, its runs and its tables are forgotten this long after their last use.
    chat_seconds: float = 60 * 60
    runs_per_chat: int = 20
    # More chats than this, of one user or of all (the setting CHATS), and the one that was not used for longest is
    # forgotten early.
    chats_per_user: int = 20
    chats: int = 200
    # How many chat ids of the past stay with the user who used them first.
    owners: int = 10_000
    body_bytes: int = 64 * 1024 * 1024


@dataclass(frozen=True)
class Config:
    agent_id: str = AGENT_ID
    agent_name: str = field(default_factory=lambda: AGENT_NAME)
    # Identity: where the workspace publishes its keys, and the address the agent was added with.
    workspace_api_url: str = ""
    agent_origin: str = ""
    check_identity: bool = True
    # What answers a question: "<module>:<async function taking the context>".
    brain: str = "server.debug:answer"
    # What takes the files a user attaches: "<module>:<async function taking the chat and the files>".
    uploads: str = "server.tools.uploads:receive"
    tool_packages: tuple[str, ...] = ("server.tools", "server.talk")
    screen_tools_file: Path = ROOT / "page" / "tools.json"
    model: str = ""
    debug_commands: bool = False
    # Whether the text of PDFs is read, if there is a reader for it (server/data/files.py).
    pdf_text: bool = True
    limits: Limits = field(default_factory=Limits)

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> Config:
        return cls(
            agent_id=env.get("AGENT_ID", "").strip() or cls.agent_id,
            agent_name=" ".join(env.get("AGENT_NAME", "").split()) or AGENT_NAME,
            workspace_api_url=env.get("WORKSPACE_API_URL", "").strip().rstrip("/"),
            agent_origin=env.get("AGENT_ORIGIN", "").strip().rstrip("/").lower(),
            check_identity=_switch(env, "IDENTITY_CHECK", default=True),
            brain=env.get("BRAIN", "").strip() or cls.brain,
            screen_tools_file=Path(env.get("SCREEN_TOOLS_FILE", "").strip() or cls.screen_tools_file),
            model=env.get("MODEL", "").strip(),
            debug_commands=_switch(env, "DEBUG_COMMANDS", default=False),
            pdf_text=_switch(env, "PDF_TEXT", default=True),
            limits=Limits(
                round_trips=_count(env, "BROWSER_CALLS", default=Limits.round_trips),
                chats=_count(env, "CHATS", default=Limits.chats),
                first_row_seconds=FIRST_ROW_SECONDS,
                pace_seconds=_pace(env),
            ),
        )

    def check(self) -> None:
        """Refuses a server that could not tell one user from another."""
        if not self.check_identity:
            return
        missing = [
            name
            for name, value in (
                ("WORKSPACE_API_URL (the workspace's API, for example http://api:8000)", self.workspace_api_url),
                ("AGENT_ORIGIN (the address the agent was added with, for example http://agent:6070)",
                 self.agent_origin),
            )
            if not value
        ]
        if missing:
            raise ConfigError(
                "The server checks who is asking and needs " + " and ".join(missing) + ". "
                "For a development server without that check set IDENTITY_CHECK=off."
            )


def _switch(env: Mapping[str, str], name: str, *, default: bool) -> bool:
    value = env.get(name, "").strip().lower()
    if not value:
        return default
    if value in {"1", "on", "true", "yes"}:
        return True
    if value in {"0", "off", "false", "no"}:
        return False
    raise ConfigError(f"{name} is on or off, not {value!r}.")


def _count(env: Mapping[str, str], name: str, *, default: int) -> int:
    value = env.get(name, "").strip()
    if not value:
        return default
    if value.isascii() and value.isdigit() and int(value) > 0:
        return int(value)
    raise ConfigError(f"{name} is a whole number above 0, not {value!r}.")


def _pace(env: Mapping[str, str]) -> float:
    value = env.get("PACE_SECONDS", "").strip()
    if not value:
        return PACE_SECONDS
    try:
        seconds = float(value)
    except ValueError:
        pass
    else:
        if 0 <= seconds <= 5:
            return seconds
    raise ConfigError(f"PACE_SECONDS is a number from 0 to 5, not {value!r}.")
