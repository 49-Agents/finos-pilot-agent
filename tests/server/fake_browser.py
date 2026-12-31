"""Plays FINOS Workspace in tests: its API that signs who is asking, and one browser tab with the chat.

`FakeBrowser` does what their app does with an answer stream (frontend/src/components/AI/hooks/
useStreamResponse.tsx and useGetFinalMessagesAndWidgets.tsx, v0.1.0): it takes the events apart with the same
rules, keeps the chat's messages, runs function calls and posts their results. It also stands in for our
page script: it answers screen commands, says hello, sends Stop and picks a run up after a reload.

    async with Rig(brain) as rig, rig.browser(functions={"get_widget_data": [...]}) as browser:
        turn = await browser.ask("What do we hold?")
        turn.text, turn.calls, turn.rows

`FakeBrowser(url, workspace)` works against any running server too.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import httpx
import jwt
import uvicorn
from cryptography.hazmat.primitives.asymmetric import ec
from jwt.algorithms import ECAlgorithm

from server.app import Brain, create_app
from server.config import Config, Limits
from server.registry import Registry
from server.runs import Run, Runs

ORIGIN = "http://agent:6070"
ANN = "ann@example.com"
BOB = "bob@example.com"

EMPTY_REPLY = "The agent ended its reply without an answer. Ask again to retry."

# The functions their app runs for an agent; it stops with an error at any other.
FUNCTIONS = (
    "get_widget_data",
    "get_params_options",
    "add_widget_to_dashboard",
    "add_generative_widget",
    "update_widget_in_dashboard",
    "execute_agent_tool",
    "manage_navigation_bar",
    "get_skill_content",
    "save_skill",
)

REQUEST: dict[str, Any] = {
    "widgets": {"primary": [], "secondary": [], "extra": []},
    "context": [],
    "urls": ["https://example.com/report"],
    "workspace_state": {
        "action_history": [],
        "current_dashboard_uuid": "d-1",
        "current_dashboard_info": {
            "id": "d-1",
            "name": "Fund overview",
            "current_tab_id": "risk",
            "current_tab_name": "Risk",
            "tabs": [
                {
                    "tab_id": "risk",
                    "tab_name": "Risk",
                    "widgets": [{"widget_uuid": "w-1", "name": "Net exposure"}],
                    "layout": [{"widget_uuid": "w-1", "x": 0, "y": 0, "w": 40, "h": 10, "min_w": 8, "min_h": 4}],
                }
            ],
            "groups": [],
        },
        "current_page_context": "dashboard",
    },
    "workspace_options": {
        "widget-global-search": True,
        "mcp-tools": True,
        "lead-on-screen": True,
        "act-for-me": True,
        "show-steps": True,
    },
    "timezone": "Europe/Paris",
    "tools": [],
}
# Only the first request of a question carries these.
FIRST_REQUEST_ONLY = ("urls", "timezone")


class Workspace:
    """Their API: signs the identity of a user and publishes the key."""

    def __init__(self, origin: str = ORIGIN) -> None:
        self.origin = origin
        self.keys_asked = 0
        self.keys_down = False
        # How long the API takes to answer.
        self.keys_seconds = 0.0
        self.new_key()

    def new_key(self) -> None:
        self._key = ec.generate_private_key(ec.SECP256R1())
        self._kid = str(uuid.uuid4())

    async def keys(self) -> dict[str, Any]:
        self.keys_asked += 1
        if self.keys_seconds:
            await asyncio.sleep(self.keys_seconds)
        if self.keys_down:
            raise httpx.ConnectError("the API is away")
        public = ECAlgorithm.to_jwk(self._key.public_key(), as_dict=True)
        return {"keys": [{**public, "kid": self._kid, "use": "sig", "alg": "ES256"}]}

    def token(self, user: str, *, audience: str | None = None, seconds: float = 300) -> str:
        now = int(time.time())
        claims = {
            "iss": "http://localhost:8000",
            "sub": str(uuid.uuid5(uuid.NAMESPACE_DNS, user)),
            "email": user,
            "aud": audience or self.origin,
            "iat": now,
            "exp": now + seconds,
            "jti": str(uuid.uuid4()),
        }
        return jwt.encode(claims, self._key, algorithm="ES256", headers={"kid": self._kid})

    def headers(self, user: str) -> dict[str, str]:
        """What the relay adds to every request."""
        return {"X-Workspace-User": user, "X-Workspace-Identity": self.token(user)}


@asynccontextmanager
async def serve(app: Any) -> AsyncIterator[str]:
    """Runs the app on a real socket, so that a cut stream is a cut stream."""
    # unittest switches asyncio's debug mode on, which only makes these tests slow.
    asyncio.get_running_loop().set_debug(False)
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error", timeout_graceful_shutdown=1)
    )
    task = asyncio.create_task(server.serve())
    while not server.started:
        if task.done():
            raise RuntimeError("the server did not start")
        await asyncio.sleep(0.01)
    try:
        yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    finally:
        server.should_exit = True
        await task


class Rig:
    """The agent server with `brain`, on a real socket, checking identities against a `Workspace` of its own.

    `limits` shortens waits (`limits={"wait_seconds": 0.2}`); other settings are those of `Config`. A page
    that said no hello is not there and is not asked for either, unless `limits` sets `meet_seconds`.
    """

    def __init__(
        self,
        brain: Brain,
        *,
        tools: Registry | None = None,
        limits: dict[str, Any] | None = None,
        workspace: Workspace | None = None,
        **settings: Any,
    ) -> None:
        self.workspace = workspace or Workspace()
        settings = {"workspace_api_url": "http://api:8000", "agent_origin": ORIGIN} | settings
        self.app = create_app(
            Config(limits=Limits(**{"meet_seconds": 0, **(limits or {})}), **settings),
            brain=brain,
            tools=tools or Registry(),
            fetch_keys=self.workspace.keys,
        )
        self.url = ""

    async def __aenter__(self) -> Rig:
        self._serving = serve(self.app)
        self.url = await self._serving.__aenter__()
        return self

    async def __aexit__(self, *error: Any) -> None:
        await self._serving.__aexit__(*error)

    @property
    def runs(self) -> Runs:
        return self.app.state.runs

    def last_run(self, user: str = ANN) -> Run:
        return self.runs.of(user)[0]

    def browser(self, **more: Any) -> FakeBrowser:
        return FakeBrowser(self.url, self.workspace, **more)


async def until(true: Callable[[], Any], seconds: float = 5) -> None:
    """Waits until `true()` holds."""
    async with asyncio.timeout(seconds):
        while not true():
            await asyncio.sleep(0.005)


@dataclass
class Reply:
    """One response of the agent, event by event."""

    events: list[tuple[str, Any]] = field(default_factory=list)
    comments: int = 0

    def of(self, name: str) -> list[Any]:
        return [data for event, data in self.events if event == name]

    @property
    def names(self) -> list[str]:
        return [name for name, _ in self.events]


@dataclass
class Turn:
    """Everything that happened between a question and the end of its answer, as the user sees it."""

    replies: list[Reply]
    messages: list[dict[str, Any]]

    @property
    def text(self) -> str:
        """The answer in their chat, with their citation and artifact markers."""
        return "".join(m["content"] for m in self.messages if m["role"] == "ai" and not m.get("hidden"))

    @property
    def rows(self) -> list[tuple[str, str]]:
        return [(m["content"]["eventType"], m["content"]["message"]) for m in self.messages if m["role"] == "system"]

    @property
    def calls(self) -> list[dict[str, Any]]:
        return [call for reply in self.replies for call in reply.of("copilotFunctionCall")]

    def told(self, kind: str) -> list[Any]:
        """The data of every `screenState` of one kind."""
        return [state["data"] for reply in self.replies for state in reply.of("screenState") if state["kind"] == kind]


class _Cut(Exception):
    """The tab lets go of the stream."""


Answer = Any | Callable[[dict[str, Any]], Any]


class FakeBrowser:
    """One tab of one signed-in user, with one open chat.

    `functions` maps their function names, `tools` the workspace's tool names and `screen` our screen
    commands to an answer, or to a function (also an async one) from the arguments to an answer:
    the `data` list, the tool's `data`, and the command's `data` (or a whole result with `ok`).
    """

    def __init__(
        self,
        url: str,
        workspace: Workspace | None = None,
        *,
        user: str = ANN,
        chat: str | None = None,
        request: dict[str, Any] | None = None,
        functions: dict[str, Answer] | None = None,
        tools: dict[str, Answer] | None = None,
        screen: dict[str, Answer] | None = None,
    ) -> None:
        self.user = user
        self.chat = chat or str(uuid.uuid4())
        self.request = {**REQUEST, **(request or {})}
        self.functions = functions or {}
        self.tools = tools or {}
        self.screen = screen or {}
        self.messages: list[dict[str, Any]] = []
        self.requests: list[dict[str, Any]] = []
        self.commands: list[dict[str, Any]] = []
        self.artifacts: list[dict[str, Any]] = []
        self.unknown_events: list[str] = []
        # Their v0.1.0 drops the data of every widget call, as it does when `extra_state` is empty.
        self.loses_widget_data = False
        self.run: str | None = None
        self._workspace = workspace
        self._http = httpx.AsyncClient(base_url=url, timeout=30)
        self._page_tasks: set[asyncio.Task[None]] = set()

    async def __aenter__(self) -> FakeBrowser:
        return self

    async def __aexit__(self, *_: object) -> None:
        for task in self._page_tasks:
            task.cancel()
        await self._http.aclose()

    # ---- the user ----

    async def ask(self, question: str, *, cut: Callable[[str, Any], bool] | None = None) -> Turn:
        """Sends a question and follows the answer to its end.

        With `cut` the stream is dropped as a reload drops it, right after the first event for which
        `cut(name, data)` is true: text that was still streaming is lost, closed bubbles stay.
        """
        self.messages.append({"role": "human", "content": question})
        return await self.submit(cut=cut)

    async def submit(self, *, cut: Callable[[str, Any], bool] | None = None) -> Turn:
        """Their `copilotSubmit` with `addHumanMessage: false`: sends the chat again as it stands."""
        # Not by position: an ERROR row takes older messages out of the chat.
        before, replies = {id(message) for message in self.messages}, []
        body = {**self.request, "messages": self._sent_messages()}
        try:
            await self._post(body, replies, cut)
        except _Cut:
            pass
        return Turn(replies, [message for message in self.messages if id(message) not in before])

    # ---- the page script ----

    async def hello(self, *, named: bool = True, **more: Any) -> dict[str, Any]:
        """`named`: the page names the chat it shows, as it does with every message once it knows it."""
        message = {
            "type": "hello",
            "v": 1,
            "protocol": "1.0",
            "build": "test",
            "page": {"path": "/app/d-1", "name": "dashboard"},
            "layout": "desktop",
            "selfcheck": {"ok": True, "failed": []},
        }
        return await self.tell(message | more, named=named)

    async def tell(self, message: dict[str, Any], *, named: bool = True) -> dict[str, Any]:
        headers = {"X-Trace-Id": self.chat} if named else {}
        return (await self.call("POST", "/v1/screen", json=message, headers=headers)).json()

    async def event(self, name: str, run: str | None = None, **data: Any) -> dict[str, Any]:
        return await self.tell({"type": "event", "v": 1, "run": run or self.run, "name": name, "data": data})

    async def pick_up(self, *, cut: Callable[[str, Any], bool] | None = None) -> Turn | None:
        """What the page does after a reload: hello, resume, and the chat sent again. None: nothing to do."""
        for run in (await self.hello())["runs"]:
            if run["chat"] == self.chat and not run["delivered"]:
                headers = {"X-Trace-Id": self.chat}
                if (await self.call("POST", f"/v1/runs/{run['run']}/resume", headers=headers)).json()["ok"]:
                    return await self.submit(cut=cut)
        return None

    async def call(self, method: str, path: str, **more: Any) -> httpx.Response:
        """Any request through the relay, with the headers it adds."""
        headers = self._headers() | more.pop("headers", {})
        return await self._http.request(method, path, headers=headers, **more)

    def _headers(self) -> dict[str, str]:
        return self._workspace.headers(self.user) if self._workspace else {"X-Workspace-User": self.user}

    # ---- their app: a request and its answer ----

    async def _post(self, body: dict[str, Any], replies: list[Reply], cut: Callable[[str, Any], bool] | None) -> None:
        self.requests.append(body)
        reply = Reply()
        replies.append(reply)
        bubble, replied, call = "", False, None
        headers = self._headers() | {"X-Trace-Id": self.chat}
        async with self._http.stream("POST", "/v1/query", json=body, headers=headers) as response:
            response.raise_for_status()
            assert response.headers["content-type"].startswith("text/event-stream"), response.headers
            async for name, data in self._events(response, reply):
                assert call is None, f"{name} came after a function call"
                reply.events.append((name, data))
                replied = replied or _replies(name, data)
                if name == "copilotFunctionCall":
                    self._close_bubble(bubble)
                    bubble, call = "", data
                else:
                    bubble = self._take(name, data, bubble)
                if cut is not None and cut(name, data):
                    raise _Cut
        if call is not None:
            await self._function_call(call, replies, cut)
            return
        self._close_bubble(bubble)
        if not replied:
            self.messages.append({"role": "system", "content": {"eventType": "ERROR", "message": EMPTY_REPLY}})

    @staticmethod
    async def _events(response: httpx.Response, reply: Reply) -> AsyncIterator[tuple[str, Any]]:
        """Their parser, with its habits: a line ends at U+2028, and what JSON does not know is an error."""
        waiting, name = "", ""
        async for chunk in response.aiter_text():
            *blocks, waiting = re.split(r"\r\n\r\n|\r\r|\n\n", waiting + chunk)
            for block in blocks:
                data = ""
                for line in re.split(r"\n|\r", block):
                    if line.startswith(":"):
                        reply.comments += 1
                    elif match := re.match(r"([^:]+)(?:: ?([^\u2028\u2029]*))?", line):
                        if match[1] == "event":
                            name = match[2] or ""
                        elif match[1] == "data":
                            data += (match[2] or "") + "\n"
                if data:
                    yield name, json.loads(data, parse_constant=_no_constant)

    def _take(self, name: str, data: Any, bubble: str) -> str:
        """Handles one event and returns the answer bubble that is still open."""
        gap = "\n" if bubble.endswith("| ") else ""
        match name:
            case "copilotMessageChunk":
                return bubble + data["delta"]
            case "copilotMessageArtifact":
                self.artifacts.append(data)
                return f'{bubble}{gap}<artifact className="{data["name"]}"/>'
            case "copilotCitationCollection":
                marks = "".join(f'<citation className="{cited["id"]}"/>' for cited in data["citations"])
                return bubble + gap + marks
            case "copilotStatusUpdate":
                self._close_bubble(bubble)
                if data["eventType"] == "ERROR":
                    self._drop_last_call()
                self.messages.append({"role": "system", "content": data})
                return ""
            case "screenState":
                self.run = data["run"]
            case "screenCommand":
                self.commands.append(data)
                task = asyncio.create_task(self._obey(data))
                self._page_tasks.add(task)
                task.add_done_callback(self._page_tasks.discard)
            case "copilotPromptSuggestions":
                pass
            case _:
                self.unknown_events.append(name)
        return bubble

    def _close_bubble(self, bubble: str) -> None:
        if bubble:
            self.messages.append({"role": "ai", "content": bubble})

    async def _function_call(
        self, call: dict[str, Any], replies: list[Reply], cut: Callable[[str, Any], bool] | None
    ) -> None:
        function, arguments = call["function"], call["input_arguments"]
        assert function in FUNCTIONS, f"their app does not know {function}"
        data = await self._result_of(function, arguments)
        record = json.dumps({"function": function, "input_arguments": arguments})
        self.messages.append({"role": "ai", "content": record, "hidden": True})
        self.messages.append(
            {
                "role": "tool",
                "function": function,
                "input_arguments": arguments,
                "data": data,
                "extra_state": call.get("extra_state"),
                "hidden": True,
            }
        )
        later = {key: value for key, value in self.request.items() if key not in FIRST_REQUEST_ONLY}
        await self._post({**later, "messages": self._sent_messages()}, replies, cut)

    async def _result_of(self, function: str, arguments: dict[str, Any]) -> Any:
        if function not in self.functions and arguments.get("server_id") == "workspace":
            tool = arguments["tool_name"]
            answer: dict[str, Any] = {"ok": False, "command": tool, "message": f"Unknown tool {tool}"}
            if tool in self.tools:
                data = await _answer(self.tools[tool], arguments["parameters"])
                answer = {"ok": True, "command": tool, "request_id": None, "message": "Done.", "data": data}
            return [{"items": [{"content": json.dumps(answer)}]}]
        if function not in self.functions:
            return [{"error_type": "not_found", "content": f"The test knows no answer for {function}"}]
        return await _answer(self.functions[function], arguments)

    def _drop_last_call(self) -> None:
        """At an ERROR row their app takes the last function call and its result out of the chat."""
        for index in range(len(self.messages) - 1, 0, -1):
            if self.messages[index]["role"] == "tool":
                del self.messages[index - 1 : index + 1]
                return

    def _sent_messages(self) -> list[dict[str, Any]]:
        history = [message for message in self.messages if message["role"] != "system"]
        sent = []
        for index, message in enumerate(history):
            result = message if message["role"] == "tool" else history[index + 1] if index + 1 < len(history) else {}
            is_call = message.get("hidden") and result.get("function") == "get_widget_data"
            if is_call and (self.loses_widget_data or not result["extra_state"]):
                continue
            message = {key: value for key, value in message.items() if key != "hidden"}
            if message["role"] == "ai":
                message["content"] = re.sub(
                    r'<(artifact|citation) className="([^"]+)"/>',
                    r"<|start_\1_id|>\2<|end_\1_id|>",
                    message["content"],
                )
            sent.append(message)
        return sent

    # ---- the page script: a command and its result ----

    async def _obey(self, command: dict[str, Any]) -> None:
        if command["name"] not in self.screen:
            return  # A page that does not answer.
        result = await _answer(self.screen[command["name"]], command["args"])
        if not (isinstance(result, dict) and "ok" in result):
            result = {"ok": True, "data": result}
        page = {"path": "/app/d-1", "name": "dashboard", "chat": "here"}
        head = {"type": "result", "v": 1, "id": command["id"], "run": command["run"], "page": page, "took_ms": 5}
        await self.tell(head | result)


async def _answer(answer: Answer, arguments: dict[str, Any]) -> Any:
    if not callable(answer):
        return answer
    value = answer(arguments)
    return await value if asyncio.iscoroutine(value) else value


def _replies(name: str, data: Any) -> bool:
    if name == "copilotMessageChunk":
        return bool(data.get("delta"))
    if name == "copilotStatusUpdate":
        return data["eventType"] == "ERROR"
    return name in {"copilotMessageArtifact", "copilotFunctionCall"}


def _no_constant(name: str) -> None:
    raise ValueError(f"their JSON.parse does not know {name}")
