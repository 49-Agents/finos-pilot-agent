"""The OpenAI-compatible chat wire: OpenAI, and the servers that copy it (vLLM, Ollama,
llama.cpp, LiteLLM and the like).

The history stays in the Anthropic block form and is translated on the way out. The servers
differ in small ways; what they leave out (call ids, indexes, usage, [DONE]) is made up for,
and an optional field a server rejects is left out after that.

A server that thinks in `reasoning_content` gets it back with the calls of the running turn
(some refuse the next call without it). It is not part of the answer, and the turns after it
go without, unless the server asks for those too.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math

from .conversation import StepConversation
from .http import Limits, Reader, SSEClient
from .types import End, ModelError, Settings, Text, ToolCall, ToolSpec, Usage, parse_args

log = logging.getLogger("server.model")

BASE_URL = "https://api.openai.com/v1"
# Many servers send nothing at all while a model thinks or reads a long prompt, so silence alone
# does not end a call on this wire.
LIMITS = Limits(idle=math.inf)
REASONING = "reasoning_content"  # the field, and the block that keeps it in the history
_EFFORTS = {"xhigh": "high", "max": "high"}  # the scale of this wire ends at "high"
_EARLIER = "earlier reasoning"  # beside refused fields: a history without it was refused


class OpenAIProvider:
    fixed_tools = False
    tool_prefix = ""

    def __init__(self, model: str, *, api_key: str = "", base_url: str = BASE_URL,
                 max_tokens: int | None = None, limits: Limits = LIMITS, transport=None,
                 sleep=asyncio.sleep):
        self.model = model
        self.base_url = base_url or BASE_URL
        self.max_tokens = max_tokens
        self.limits = limits
        self._api_key = api_key
        self._transport = transport
        self._sleep = sleep
        self._refused: dict[str, set[str]] = {}  # per model: what its server does not take

    async def open(self, system: str, tools, settings: Settings) -> StepConversation:
        headers = {"authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        client = SSEClient(self.base_url, headers, secrets=(self._api_key,), limits=self.limits,
                           transport=self._transport, sleep=self._sleep)
        model = (settings.model or self.model).removeprefix("openai:")
        wire = OpenAIWire(client, model, self.max_tokens,
                          self._refused.setdefault(model, set()))
        return StepConversation(wire, system, tools, settings)


class OpenAIWire:
    def __init__(self, client: SSEClient, model: str, max_tokens: int | None, refused: set):
        self._client = client
        self._model = model
        self._max_tokens = max_tokens
        self._refused = refused
        self._ids: set[str] = set()  # call ids of this conversation, to keep them unique

    async def aclose(self) -> None:
        await self._client.aclose()

    def body(self, system: str, messages: list[dict], tools: list[ToolSpec],
             settings: Settings) -> dict:
        reasoning = ("none" if REASONING in self._refused
                     else "all" if _EARLIER in self._refused else "turn")
        body = {"model": self._model, "stream": True,
                "messages": to_chat_messages(system, messages, reasoning)}
        if "stream_options" not in self._refused:
            body["stream_options"] = {"include_usage": True}
        if tools and not settings.tools_off:
            body["tools"] = [{"type": "function",
                              "function": {"name": t.name, "description": t.description,
                                           "parameters": t.input_schema}} for t in tools]
        if settings.effort and "reasoning_effort" not in self._refused:
            body["reasoning_effort"] = _EFFORTS.get(settings.effort, settings.effort)
        if self._max_tokens:
            field = "max_completion_tokens" if "max_tokens" in self._refused else "max_tokens"
            body[field] = self._max_tokens
        return body

    def stream(self, system, messages, tools, settings):
        def adapt(error: ModelError) -> bool:
            # A server names the field in its sentence, in `error.param`, or in both. Each
            # change is made at most once, so this cannot go on for ever.
            named = error.param.partition(".")[0]
            for field, sent, sign in (
                    ("stream_options", True, "stream_options"),
                    ("reasoning_effort", bool(settings.effort), "reasoning_effort"),
                    ("max_tokens", bool(self._max_tokens), "max_completion_tokens")):
                if sent and field not in self._refused and (sign in error.message
                                                            or named == field):
                    log.warning("%s does not take %s; changing the request", self._model, field)
                    self._refused.add(field)
                    return True
            # A refusal about the reasoning: first send that of every turn too (DeepSeek's
            # thinking mode wants it), and if that is refused as well, none.
            if REASONING in error.message or named == REASONING:
                for change in (_EARLIER, REASONING):
                    if change not in self._refused:
                        log.warning("%s refused the reasoning as sent; changing the request",
                                    self._model)
                        self._refused.add(change)
                        return True
                self._refused -= {_EARLIER, REASONING}  # neither helped: do not keep either
            return False

        return self._client.stream("/chat/completions",
                                   lambda: self.body(system, messages, tools, settings),
                                   lambda: _ChatReader(self._ids), adapt)


def to_chat_messages(system: str, messages: list[dict], reasoning: str = "turn") -> list[dict]:
    """The history in the chat form. `reasoning` says whose `reasoning_content` goes along:
    the running turn's ("turn"), every turn's ("all") or nobody's ("none")."""
    out = [{"role": "system", "content": system}] if system else []
    turn = max((n for n, message in enumerate(messages) if _starts_turn(message)), default=0)
    first_with_reasoning = {"turn": turn, "all": 0, "none": len(messages)}[reasoning]
    for number, message in enumerate(messages):
        role, content = message["role"], message["content"]
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
        texts = [b["text"] for b in content if b["type"] == "text"]
        if role == "assistant":
            calls = [{"id": b["id"], "type": "function",
                      "function": {"name": b["name"],
                                   "arguments": json.dumps(b["input"], ensure_ascii=False)}}
                     for b in content if b["type"] == "tool_use"]
            if texts or calls:  # thinking blocks have no place in this form
                entry = {"role": "assistant", "content": "".join(texts) or None}
                if calls:
                    entry["tool_calls"] = calls
                thought = [b["text"] for b in content if b["type"] == REASONING]
                if thought and number >= first_with_reasoning:
                    entry[REASONING] = "".join(thought)
                out.append(entry)
            continue
        unknown = {b["type"] for b in content} - {"text", "tool_result"}
        if unknown:
            raise ModelError("bad_request",
                             f"This model cannot be sent a block of type {sorted(unknown)[0]}.")
        # Results have to follow their calls directly, so they go before any new text.
        for block in content:
            if block["type"] == "tool_result":
                text = block.get("content") or ""
                if isinstance(text, list):
                    text = "".join(part.get("text", "") for part in text)
                if block.get("is_error"):
                    text = f"Error: {text}"
                out.append({"role": "tool", "tool_call_id": block["tool_use_id"], "content": text})
        if texts:
            out.append({"role": role, "content": "\n\n".join(texts)})
    return out


def _starts_turn(message: dict) -> bool:
    """A turn begins with what the user says; the results of calls belong to the running one."""
    content = message["content"]
    return message["role"] == "user" and (
        isinstance(content, str) or all(block["type"] != "tool_result" for block in content))


class _ChatReader(Reader):
    def __init__(self, ids: set):
        self._ids = ids
        self._reasoning: list[str] = []  # stays empty when the server sends none
        self._text: list[str] = []
        self._calls: list[dict] = []
        self._by_index: dict = {}
        self._finish = None
        self._usage = None

    def feed(self, name, data):
        if data.strip() == "[DONE]":
            self.done = True
            return []
        out = []
        try:
            chunk = json.loads(data)
            if chunk.get("error") or name == "error":
                raise _stream_error(chunk.get("error") or chunk)
            self._usage = chunk.get("usage") or self._usage
            for choice in chunk.get("choices") or []:
                if choice.get("index"):  # one answer is asked for
                    continue
                delta = choice.get("delta") or {}
                if isinstance(delta.get(REASONING), str):
                    self._reasoning.append(delta[REASONING])
                text = delta.get("content") or delta.get("refusal")
                if isinstance(text, list):
                    text = "".join(part.get("text", "") for part in text)
                if text:
                    self._text.append(text)
                    out.append(Text(text))
                for piece in delta.get("tool_calls") or []:
                    self._piece(piece)
                if delta.get("function_call"):  # the older form of one call
                    self._piece({"index": 0, "function": delta["function_call"]})
                self._finish = choice.get("finish_reason") or self._finish
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise ModelError("protocol", "The model service sent an event that cannot be read.",
                             retryable=True) from error
        return out

    def _piece(self, piece: dict) -> None:
        """Puts a tool call together. Pieces of one call share an index; some servers send
        none, or number every call 0, so a new id or a second name also starts a new call."""
        index, call_id = piece.get("index"), piece.get("id")
        function = piece.get("function") or {}
        if index is not None:
            call = self._by_index.get(index)
        elif call_id:
            call = next((c for c in self._calls if c["id"] == call_id), None)
        else:
            call = self._calls[-1] if self._calls else None
        if call is not None and _starts_another(call, call_id, function.get("name")):
            call = None
        if call is None:
            call = {"id": None, "name": "", "args": ""}
            self._calls.append(call)
            if index is not None:
                self._by_index[index] = call
        call["id"] = call["id"] or call_id
        call["name"] = call["name"] or function.get("name") or ""
        arguments = function.get("arguments")
        if isinstance(arguments, dict):
            arguments = json.dumps(arguments, ensure_ascii=False)
        call["args"] += arguments or ""

    def _unique(self, call_id: str | None) -> str:
        number = len(self._ids)
        while not call_id or call_id in self._ids:
            number += 1
            call_id = f"call_{number}"
        self._ids.add(call_id)
        return call_id

    def finish(self):
        if not self.done and self._finish is None:
            raise ModelError("connection", "The model's answer stopped before it was complete.",
                             retryable=True)
        text = "".join(self._text)
        content = []
        if self._reasoning:
            content.append({"type": REASONING, "text": "".join(self._reasoning)})
        if text.strip():
            content.append({"type": "text", "text": text})
        calls = []
        for call in self._calls:
            if not call["name"]:
                continue
            call_id, args = self._unique(call["id"]), parse_args(call["args"])
            content.append({"type": "tool_use", "id": call_id, "name": call["name"],
                            "input": args if args is not None else {}})
            calls.append(ToolCall(call_id, call["name"], args, call["args"]))

        if self._finish == "length":
            stop = "limit"
        elif self._finish == "content_filter":
            stop = "refused"
        else:  # some servers say "stop" although they sent calls
            stop = "tool_use" if calls else "end"

        out = list(calls)
        if self._usage:
            cached = (self._usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
            out.append(Usage((self._usage.get("prompt_tokens") or 0) - cached,
                             self._usage.get("completion_tokens") or 0, cached, 0))
        out.append(End(stop, content))
        return out


def _starts_another(call: dict, call_id: str | None, name: str | None) -> bool:
    """Whether a piece that points at `call` is the first piece of the call after it."""
    if call_id and call["id"]:
        return call_id != call["id"]
    if not name or not call["name"]:
        return False
    # Some servers name a call in every piece of it: the same name again starts a new call only
    # once the arguments so far are whole.
    whole = bool(call["args"].strip()) and parse_args(call["args"]) is not None
    return name != call["name"] or whole


def _stream_error(error) -> ModelError:
    if not isinstance(error, dict):
        error = {"message": str(error)}
    kind = str(error.get("code") or error.get("type") or "")
    retryable = any(word in kind for word in ("overloaded", "rate_limit", "server_error",
                                              "429", "500", "502", "503"))
    code = "rate_limit" if "rate_limit" in kind or kind == "429" else "server"
    said = error.get("message") or kind or "no reason given"
    return ModelError(code, f"The model service failed while answering: {said}",
                      retryable=retryable)
