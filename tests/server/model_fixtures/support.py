"""What the model tests share: a fake model service and a way to play a turn."""

import asyncio
import json
import pathlib

import httpx

from server.model import ToolSpec

HERE = pathlib.Path(__file__).parent

TOOLS = [
    ToolSpec("read_data", "Read widgets.", {"type": "object",
                                            "properties": {"widget": {"type": "string"}}}, True),
    ToolSpec("query", "Run SQL.", {"type": "object", "properties": {"sql": {"type": "string"}}}),
]


def recorded(name: str) -> bytes:
    return (HERE / name).read_bytes()


class Pieces(httpx.AsyncByteStream):
    """A response body that arrives a few bytes at a time and then ends, or goes silent."""

    def __init__(self, body: bytes, size: int = 7, hang: bool = False):
        self.body, self.size, self.hang = body, size, hang
        self.closed = asyncio.Event()

    async def __aiter__(self):
        for start in range(0, len(self.body), self.size):
            yield self.body[start:start + self.size]
        if self.hang:
            await asyncio.Event().wait()

    async def aclose(self):
        self.closed.set()


class Service:
    """Answers the requests of a wire in order and keeps what it was sent.

    An answer is the bytes of a stream, a Pieces, (status, body) or (status, body, headers),
    or an exception to raise.
    """

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []
        self.waits: list[float] = []  # what the wire asked to sleep between tries
        self.transport = httpx.MockTransport(self._handle)

    def _handle(self, request):
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        if isinstance(answer, bytes):
            answer = Pieces(answer)
        if isinstance(answer, Pieces):
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  stream=answer)
        status, body, *headers = answer
        content = body if isinstance(body, str) else json.dumps(body)
        return httpx.Response(status, content=content.encode(),
                              headers=headers[0] if headers else {})

    def body(self, number: int) -> dict:
        return json.loads(self.requests[number].content)

    async def sleep(self, seconds):
        self.waits.append(seconds)


def done(call) -> tuple:
    return (f"result of {call.name} {call.id}",)


async def play(conversation, content, answer=done) -> list:
    """Sends a message and reads the turn to its end, answering every call with `answer`."""
    events = []
    async with asyncio.timeout(10):
        async for event in conversation.send(content):
            events.append(event)
            if event.type == "call" and answer is not None:
                await conversation.result(event.id, *answer(event))
    return events


def kinds(events) -> list[str]:
    return [event.type for event in events]


def said(events) -> str:
    return "".join(event.delta for event in events if event.type == "text")
