"""The Anthropic Messages wire: streaming, tool calls, thinking, cache marks.

Nothing is sent that only some models take, so any Claude model the firm names works: thinking
is left to the model's own default, and `effort` is sent only when one is set (and left out
again if the model refuses it).

Three cache marks: on the system text, on the tool list, and one that moves with the history, so
that a call pays full price only for what is new since the call before.
"""

from __future__ import annotations

import asyncio
import json
import logging

from .conversation import StepConversation
from .http import Limits, Reader, SSEClient
from .types import End, ModelError, Settings, Text, ToolCall, ToolSpec, Usage, parse_args

log = logging.getLogger("server.model")

BASE_URL = "https://api.anthropic.com"
API_VERSION = "2026-10-21"
MAX_TOKENS = 32000
_CACHE = {"type": "ephemeral"}
_STOPS = {"end_turn": "end", "stop_sequence": "end", "pause_turn": "end", "tool_use": "tool_use",
          "max_tokens": "limit", "model_context_window_exceeded": "limit", "refusal": "refused"}
# error.type inside a stream -> (our code, worth another try)
_STREAM_ERRORS = {"overloaded_error": ("overloaded", True), "rate_limit_error": ("rate_limit", True),
                  "api_error": ("server", True), "timeout_error": ("timeout", True),
                  "authentication_error": ("auth", False), "permission_error": ("auth", False),
                  "invalid_request_error": ("bad_request", False)}


class AnthropicProvider:
    fixed_tools = False
    tool_prefix = ""

    def __init__(self, model: str, *, api_key: str = "", auth_token: str = "",
                 base_url: str = BASE_URL, version: str = API_VERSION,
                 max_tokens: int = MAX_TOKENS, limits: Limits = Limits(), transport=None,
                 sleep=asyncio.sleep):
        self.model = model
        self.base_url = base_url or BASE_URL
        self.version = version
        self.max_tokens = max_tokens
        self.limits = limits
        self._api_key = api_key
        self._auth_token = auth_token
        self._transport = transport
        self._sleep = sleep
        self._refused: dict[str, set[str]] = {}  # per model: optional fields it does not take

    async def open(self, system: str, tools, settings: Settings) -> StepConversation:
        headers = {"anthropic-version": self.version}
        if self._api_key:
            headers["x-api-key"] = self._api_key
        elif self._auth_token:
            headers["authorization"] = f"Bearer {self._auth_token}"
        client = SSEClient(self.base_url, headers, secrets=(self._api_key, self._auth_token),
                           limits=self.limits, transport=self._transport, sleep=self._sleep)
        model = (settings.model or self.model).removeprefix("anthropic:")
        wire = AnthropicWire(client, model, self.max_tokens,
                             self._refused.setdefault(model, set()))
        return StepConversation(wire, system, tools, settings)


class AnthropicWire:
    def __init__(self, client: SSEClient, model: str, max_tokens: int, refused: set):
        self._client = client
        self._model = model
        self._max_tokens = max_tokens
        self._refused = refused

    async def aclose(self) -> None:
        await self._client.aclose()

    def body(self, system: str, messages: list[dict], tools: list[ToolSpec],
             settings: Settings) -> dict:
        body = {"model": self._model, "max_tokens": self._max_tokens, "stream": True,
                "messages": _with_cache_mark(messages)}
        if system:
            body["system"] = [{"type": "text", "text": system, "cache_control": _CACHE}]
        if tools:
            body["tools"] = [{"name": t.name, "description": t.description,
                              "input_schema": t.input_schema} for t in tools]
            body["tools"][-1]["cache_control"] = _CACHE
            if settings.tools_off:
                # The list stays: the history uses it, and taking it out would break the cache.
                body["tool_choice"] = {"type": "none"}
        if settings.effort and "effort" not in self._refused:
            body["output_config"] = {"effort": settings.effort}
        return body

    def stream(self, system, messages, tools, settings):
        def adapt(error: ModelError) -> bool:
            if settings.effort and "effort" not in self._refused \
                    and "effort" in error.message.lower():
                log.warning("%s does not take the effort setting; leaving it out", self._model)
                self._refused.add("effort")
                return True
            return False

        return self._client.stream("/v1/messages",
                                   lambda: self.body(system, messages, tools, settings),
                                   _MessagesReader, adapt)


def _with_cache_mark(messages: list[dict]) -> list[dict]:
    """The history with a cache mark on the last block of its newest message.

    Each call then reads from the cache what the call before wrote there. The newest message is
    the user's (text or tool results), whose blocks may all carry a mark. The history that is
    passed in stays without one, so there is never a second mark further up.
    """
    *earlier, newest = messages
    *blocks, last = newest["content"]
    return [*earlier, {**newest, "content": [*blocks, {**last, "cache_control": _CACHE}]}]


class _MessagesReader(Reader):
    def __init__(self):
        self._blocks: dict[int, dict] = {}
        self._json: dict[int, str] = {}
        self._usage: dict = {}
        self._stop = None

    def feed(self, name, data):
        try:
            event = json.loads(data)
            kind = event.get("type", name)
            if kind == "content_block_delta":
                return self._delta(event["index"], event["delta"])
            if kind == "content_block_start":
                block = dict(event["content_block"])
                self._blocks[event["index"]] = block
                if block.get("type") == "text" and block.get("text"):
                    return [Text(block["text"])]
            elif kind == "content_block_stop":
                if event.get("incomplete"):
                    self._blocks.pop(event["index"], None)
            elif kind == "message_start":
                self._count(event["message"].get("usage"))
            elif kind == "message_delta":
                self._stop = event.get("delta", {}).get("stop_reason") or self._stop
                self._count(event.get("usage"))
            elif kind == "message_stop":
                self.done = True
            elif kind == "error":
                raise _stream_error(event.get("error") or {})
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise ModelError("protocol", "The model service sent an event that cannot be read.",
                             retryable=True) from error
        return []  # pings and kinds added later

    def _delta(self, index: int, delta: dict) -> list:
        block = self._blocks.get(index)
        kind = delta.get("type")
        if block is None:
            return []
        if kind == "text_delta":
            block["text"] = block.get("text", "") + delta["text"]
            return [Text(delta["text"])] if delta["text"] else []
        if kind == "input_json_delta":
            self._json[index] = self._json.get(index, "") + delta.get("partial_json", "")
        elif kind == "thinking_delta":
            block["thinking"] = block.get("thinking", "") + delta.get("thinking", "")
        elif kind == "signature_delta":
            block["signature"] = block.get("signature", "") + delta.get("signature", "")
        return []

    def _count(self, usage: dict | None) -> None:
        # The counts of message_delta are running totals: the latest one stands.
        self._usage.update({k: v for k, v in (usage or {}).items() if v is not None})

    def finish(self):
        if not self.done:
            raise ModelError("connection", "The model's answer stopped before it was complete.",
                             retryable=True)
        if self._stop == "schema_enforcement_failed":
            raise ModelError("protocol", "The model could not produce a valid tool call.")
        content, calls = [], []
        for index in sorted(self._blocks):
            block = self._blocks[index]
            if block.get("type") == "tool_use":
                raw = self._json.get(index, "")
                args = parse_args(raw) if raw else block.get("input") or {}
                block = {**block, "input": args if args is not None else {}}
                calls.append(ToolCall(block["id"], block["name"], args, raw))
            elif block.get("type") == "text":
                if not block.get("text", "").strip():
                    continue  # the API refuses an empty text block when it comes back
                if not block.get("citations"):
                    block.pop("citations", None)
            content.append(block)
        usage = Usage(self._usage.get("input_tokens", 0), self._usage.get("output_tokens", 0),
                      self._usage.get("cache_read_input_tokens", 0),
                      self._usage.get("cache_creation_input_tokens", 0))
        return [*calls, usage, End(_STOPS.get(self._stop, "end"), content)]


def _stream_error(error: dict) -> ModelError:
    code, retryable = _STREAM_ERRORS.get(error.get("type"), ("server", False))
    said = error.get("message") or error.get("type") or "no reason given"
    return ModelError(code, f"The model service failed while answering: {said}",
                      retryable=retryable)
