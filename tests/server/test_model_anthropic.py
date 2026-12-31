"""The Anthropic wire against recorded-style streams. No network, no key."""

import asyncio
import json
import logging
import unittest

import httpx

from model_fixtures.support import TOOLS, Pieces, Service, kinds, play, recorded, said
from server.model import Call, Settings, TurnEnd, Usage
from server.model.anthropic_wire import AnthropicProvider
from server.model.http import Limits

CALLS = recorded("anthropic_two_calls.sse")
ANSWER = recorded("anthropic_answer.sse")
KEY = "sk" "-ant-test-not-a-real-key"


def sse(*events) -> bytes:
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e, ensure_ascii=False)}\n\n"
                   for e in events).encode()


def block(index, start, *deltas):
    return [{"type": "content_block_start", "index": index, "content_block": start},
            *({"type": "content_block_delta", "index": index, "delta": d} for d in deltas),
            {"type": "content_block_stop", "index": index}]


def reply(*blocks, stop="end_turn") -> bytes:
    return sse({"type": "message_start", "message": {"usage": {"input_tokens": 1}}},
               *(event for one in blocks for event in one),
               {"type": "message_delta", "delta": {"stop_reason": stop}, "usage": {}},
               {"type": "message_stop"})


def text_block(index, text):
    return block(index, {"type": "text", "text": ""}, {"type": "text_delta", "text": text})


def thinking_block(index, signature):
    return block(index, {"type": "thinking", "thinking": "", "signature": ""},
                 {"type": "signature_delta", "signature": signature})


def call_block(index, call_id, name, arguments):
    return block(index, {"type": "tool_use", "id": call_id, "name": name, "input": {}},
                 {"type": "input_json_delta", "partial_json": arguments})


async def opened(service, settings=Settings(), limits=Limits(), tools=TOOLS, system="Be exact."):
    provider = AnthropicProvider("claude-fixture", api_key=KEY, limits=limits,
                                 transport=service.transport, sleep=service.sleep)
    return await provider.open(system, tools, settings)


def thinking_in(body) -> list[str]:
    return [b["signature"] for m in body["messages"] if isinstance(m["content"], list)
            for b in m["content"] if b["type"] == "thinking"]


class Wire(unittest.IsolatedAsyncioTestCase):
    async def test_text_and_two_calls_with_split_arguments(self):
        service = Service(Pieces(CALLS, size=5), ANSWER)
        conversation = await opened(service, Settings(run_id="r_1", effort="medium"))
        events = await play(conversation, "How exposed are we?")

        self.assertEqual(kinds(events), ["step", "text", "text", "usage", "call", "call",
                                         "step", "text", "usage", "turn_end"])
        self.assertEqual(said(events[:4]), "Reading both widgets — one moment.")
        self.assertEqual([e for e in events if e.type == "call"], [
            Call("toolu_01", "read_data", {"widget": "holdings", "date": "2026-12-28"}),
            Call("toolu_02", "query", {"sql": "SELECT 1"})])
        self.assertEqual(events[3], Usage(412, 96, 0, 3100))
        self.assertEqual(events[8], Usage(38, 14, 3100, 0))
        self.assertEqual(events[-1], TurnEnd("end"))

        request = service.requests[0]
        self.assertEqual(str(request.url), "https://api.anthropic.com/v1/messages")
        self.assertEqual(request.headers["x-api-key"], KEY)
        self.assertEqual(request.headers["anthropic-version"], "2026-10-21")
        first = service.body(0)
        self.assertEqual((first["model"], first["stream"]), ("claude-fixture", True))
        self.assertEqual(first["output_config"], {"effort": "medium"})
        self.assertNotIn("thinking", first)
        self.assertNotIn("tool_choice", first)

        # The turn goes back exactly as it came, thinking signature included.
        second = service.body(1)
        self.assertEqual(second["messages"][1], {"role": "assistant", "content": [
            {"type": "thinking", "thinking": "", "signature": "c2lnbmF0dXJlLW9uZQ=="},
            {"type": "text", "text": "Reading both widgets — one moment."},
            {"type": "tool_use", "id": "toolu_01", "name": "read_data",
             "input": {"widget": "holdings", "date": "2026-12-28"}},
            {"type": "tool_use", "id": "toolu_02", "name": "query",
             "input": {"sql": "SELECT 1"}}]})
        self.assertEqual([b["tool_use_id"] for b in second["messages"][2]["content"]],
                         ["toolu_01", "toolu_02"])

    async def test_cache_marks_on_the_system_text_and_the_tool_list(self):
        service = Service(ANSWER)
        await play(await opened(service), "Hi.")
        body = service.body(0)
        mark = {"type": "ephemeral"}
        self.assertEqual(body["system"],
                         [{"type": "text", "text": "Be exact.", "cache_control": mark}])
        self.assertEqual([t.get("cache_control") for t in body["tools"]], [None, mark])
        self.assertEqual(sorted(body["tools"][0]), ["description", "input_schema", "name"])

    async def test_a_cache_mark_moves_with_the_newest_message(self):
        service = Service(CALLS, ANSWER, ANSWER)
        conversation = await opened(service)
        await play(conversation, "Go.")
        await play(conversation, "And again.")

        def marked(body):
            return [(number, block["type"]) for number, message in enumerate(body["messages"])
                    for block in message["content"] if "cache_control" in block]

        first, second, third = (service.body(number) for number in range(3))
        self.assertEqual(marked(first), [(0, "text")])
        self.assertEqual(marked(second), [(2, "tool_result")])
        self.assertEqual(second["messages"][2]["content"][-1]["cache_control"],
                         {"type": "ephemeral"})
        self.assertEqual(marked(third), [(4, "text")])
        # System text, tool list and history: three of the four marks a request may carry.
        self.assertEqual(json.dumps(third).count('"cache_control"'), 3)
        self.assertNotIn("cache_control", json.dumps(conversation.messages))

    async def test_the_api_version_can_be_set(self):
        service = Service(ANSWER)
        provider = AnthropicProvider("claude-fixture", api_key=KEY, version="2023-06-01",
                                     transport=service.transport)
        await play(await provider.open("", [], Settings()), "Hi.")
        self.assertEqual(service.requests[0].headers["anthropic-version"], "2023-06-01")

    async def test_the_model_of_the_settings_wins_over_the_providers(self):
        service = Service(ANSWER, ANSWER)
        await play(await opened(service, Settings(model="anthropic:claude-other")), "Hi.")
        await play(await opened(service, Settings(model="claude-third"), tools=[], system=""), "Hi.")
        self.assertEqual([service.body(0)["model"], service.body(1)["model"]],
                         ["claude-other", "claude-third"])
        self.assertNotIn("tools", service.body(1))
        self.assertNotIn("system", service.body(1))

    async def test_no_tools_keeps_the_list_and_forbids_its_use(self):
        service = Service(CALLS, ANSWER)
        conversation = await opened(service)
        async for event in conversation.send("Go."):
            if event.type == "call":
                conversation.set_tools([])
                await conversation.result(event.id, "ok")
        first, second = service.body(0), service.body(1)
        self.assertEqual(second["tools"], first["tools"])
        self.assertEqual(second["tool_choice"], {"type": "none"})
        self.assertEqual(thinking_in(second), ["c2lnbmF0dXJlLW9uZQ=="], "nothing changed")

    async def test_thinking_goes_when_the_tools_change(self):
        service = Service(CALLS, reply(thinking_block(0, "two"), text_block(1, "Done.")), ANSWER)
        conversation = await opened(service)
        async for event in conversation.send("Go."):
            if event.type == "call":
                conversation.set_tools(TOOLS[1:])
                await conversation.result(event.id, "ok")
        self.assertEqual(thinking_in(service.body(1)), [])
        self.assertEqual(len(service.body(1)["messages"][1]["content"]), 3)
        await play(conversation, "And now?")
        self.assertEqual(thinking_in(service.body(2)), ["two"], "newer thinking is kept")

    async def test_thinking_after_a_trimmed_message_goes_and_earlier_thinking_stays(self):
        service = Service(
            reply(thinking_block(0, "one"), call_block(1, "t1", "query", "{}"), stop="tool_use"),
            reply(thinking_block(0, "two"), call_block(1, "t2", "query", "{}"), stop="tool_use"),
            reply(thinking_block(0, "three"), call_block(1, "t3", "query", "{}"), stop="tool_use"),
            ANSWER)
        conversation = await opened(service)

        def trim(messages):
            results = [b for m in messages for b in m["content"] if b["type"] == "tool_result"]
            for block_ in results[1:-1]:  # leaves the first and the newest
                block_["content"] = "cut"

        conversation.trim = trim
        await play(conversation, "Go.")
        self.assertEqual(thinking_in(service.body(2)), ["one", "two"])
        # The third request cut the second result: what followed it may not go back.
        self.assertEqual(thinking_in(service.body(3)), ["one", "two"])
        self.assertEqual(service.body(3)["messages"][4]["content"][0]["content"], "cut")

    async def test_a_line_with_a_unicode_line_separator_arrives_whole(self):
        service = Service(Pieces(reply(text_block(0, "a b c")), size=3))
        self.assertEqual(said(await play(await opened(service), "Hi.")), "a b c")

    async def test_empty_text_blocks_are_not_sent_back(self):
        service = Service(reply(block(0, {"type": "text", "text": ""}),
                                call_block(1, "t1", "query", ""), stop="tool_use"), ANSWER)
        await play(await opened(service), "Go.")
        self.assertEqual(service.body(1)["messages"][1]["content"],
                         [{"type": "tool_use", "id": "t1", "name": "query", "input": {}}])

    async def test_a_cut_off_call_is_not_run(self):
        service = Service(reply(text_block(0, "Let me"),
                                call_block(1, "t1", "query", '{"sql": "SEL'), stop="max_tokens"))
        events = await play(await opened(service), "Go.")
        self.assertEqual(kinds(events), ["step", "text", "usage", "turn_end"])
        self.assertEqual(events[-1].reason, "limit")

    async def test_a_refusal(self):
        service = Service(reply(stop="refusal"))
        end = (await play(await opened(service), "Go."))[-1]
        self.assertEqual((end.reason, end.code), ("error", "refused"))


class Failures(unittest.IsolatedAsyncioTestCase):
    async def failing(self, *answers, limits=Limits()):
        service = Service(*answers)
        conversation = await opened(service, limits=limits)
        with self.assertLogs("server.model", logging.WARNING):
            events = await play(conversation, "Go.")
        await conversation.close()
        return service, events

    async def test_overloaded_then_fine_is_tried_again(self):
        service, events = await self.failing(
            (529, {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}),
            ANSWER)
        self.assertEqual(said(events), "Total exposure is $1.23M [S1].")
        self.assertEqual(events[-1], TurnEnd("end"))
        self.assertEqual(kinds(events).count("step"), 1, "a retry is not a new step")
        self.assertEqual((len(service.requests), len(service.waits)), (2, 1))
        self.assertLess(service.waits[0], 1)

    async def test_the_service_says_how_long_to_wait(self):
        service, _ = await self.failing((429, {"error": {"message": "slow down"}},
                                         {"retry-after": "7"}), ANSWER)
        self.assertEqual(service.waits, [7.0])

    async def test_a_very_long_wait_is_not_sat_out(self):
        service, events = await self.failing((429, {"error": {"message": "daily limit"}},
                                              {"retry-after": "3600"}))
        self.assertEqual(events[-1].code, "rate_limit")
        self.assertIn("daily limit", events[-1].detail)
        self.assertEqual(service.waits, [])

    async def test_tries_are_limited(self):
        service, events = await self.failing(*[(529, "")] * 4)
        self.assertEqual(events[-1].code, "overloaded")
        self.assertEqual(len(service.requests), 4)

    async def test_a_refused_key_is_not_tried_again_and_never_shown(self):
        service, events = await self.failing(
            (401, {"error": {"type": "authentication_error", "message": f"bad key {KEY}"}}))
        end = events[-1]
        self.assertEqual((end.code, len(service.requests)), ("auth", 1))
        self.assertEqual(end.detail,
                         "The model service refused the key (HTTP 401). It said: bad key ***")

    async def test_a_redirect_points_at_the_address_setting(self):
        service, events = await self.failing((308, "", {"location": "https://elsewhere/"}))
        self.assertEqual((events[-1].code, len(service.requests)), ("config", 1))

    async def test_the_service_may_forbid_a_retry(self):
        service, _ = await self.failing((500, "", {"x-should-retry": "false"}))
        self.assertEqual(len(service.requests), 1)

    async def test_no_connection(self):
        service, events = await self.failing(httpx.ConnectError("refused"), ANSWER)
        self.assertEqual(events[-1].reason, "end")
        self.assertEqual(len(service.requests), 2)

    async def test_an_error_inside_the_stream_before_any_text_is_tried_again(self):
        broken = sse({"type": "message_start", "message": {"usage": {}}},
                     {"type": "error", "error": {"type": "overloaded_error", "message": "Busy"}})
        service, events = await self.failing(broken, ANSWER)
        self.assertEqual(said(events), "Total exposure is $1.23M [S1].")

    async def test_a_stream_cut_short_after_text_is_an_error(self):
        half = CALLS[:CALLS.index(b"toolu_02")]
        service, events = await self.failing(half)
        self.assertEqual(events[-1].code, "connection")
        self.assertEqual(len(service.requests), 1, "the text shown would come twice")
        self.assertNotIn("call", kinds(events))

    async def test_a_silent_service_times_out(self):
        silent = Pieces(sse({"type": "ping"}), hang=True)
        async with asyncio.timeout(5):
            _, events = await self.failing(silent, limits=Limits(idle=0.05, retries=0))
        self.assertEqual(events[-1].code, "timeout")
        self.assertTrue(silent.closed.is_set())

    async def test_one_call_has_a_time_limit_however_busy_the_stream(self):
        silent = Pieces(sse({"type": "ping"}), hang=True)
        async with asyncio.timeout(5):
            service, events = await self.failing(silent, limits=Limits(idle=9, total=0.05))
        self.assertEqual((events[-1].code, len(service.requests)), ("timeout", 1))

    async def test_effort_the_model_does_not_take_is_left_out(self):
        service = Service(
            (400, {"error": {"message": "This model does not support the effort parameter."}}),
            ANSWER)
        conversation = await opened(service, Settings(effort="high"))
        with self.assertLogs("server.model", logging.WARNING):
            events = await play(conversation, "Go.")
        self.assertEqual(events[-1].reason, "end")
        self.assertIn("output_config", service.body(0))
        self.assertNotIn("output_config", service.body(1))

    async def test_stop_while_the_model_writes_closes_the_connection(self):
        stream = Pieces(CALLS[:CALLS.index(b"toolu_01")], hang=True)
        conversation = await opened(Service(stream))
        events = conversation.send("Go.")
        while (await anext(events)).type != "text":
            pass
        async with asyncio.timeout(1):
            await conversation.close()
        self.assertTrue(stream.closed.is_set())


class OverARealSocket(unittest.IsolatedAsyncioTestCase):
    """The mock transport above never opens a connection; this goes through httpx's own."""

    async def test_streams_and_stop_closes_the_connection(self):
        request, hung_up = [], asyncio.Event()

        async def serve(reader, writer):
            head = await reader.readuntil(b"\r\n\r\n")
            length = int(head.lower().split(b"content-length:")[1].split(b"\r\n")[0])
            request.append((head, json.loads(await reader.readexactly(length))))
            writer.write(b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\n"
                         b"transfer-encoding: chunked\r\n\r\n")
            answer = sse({"type": "message_start", "message": {"usage": {}}},
                         *text_block(0, "Still writing")[:2])
            writer.write(b"%x\r\n%s\r\n" % (len(answer), answer))
            await writer.drain()
            await reader.read()  # nothing more is sent; returns when the client hangs up
            hung_up.set()
            writer.close()

        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        self.addCleanup(server.close)
        port = server.sockets[0].getsockname()[1]
        provider = AnthropicProvider("claude-fixture", api_key=KEY,
                                     base_url=f"http://127.0.0.1:{port}/",
                                     transport=httpx.AsyncHTTPTransport())
        conversation = await provider.open("", [], Settings())
        async with asyncio.timeout(5):
            stream = conversation.send("Go.")
            self.assertEqual((await anext(stream)).type, "step")
            self.assertEqual((await anext(stream)).delta, "Still writing")
            await conversation.close()
            await hung_up.wait()
        head, body = request[0]
        self.assertTrue(head.startswith(b"POST /v1/messages HTTP/1.1"), head)
        self.assertEqual(body["messages"][0]["content"],
                         [{"type": "text", "text": "Go.", "cache_control": {"type": "ephemeral"}}])

    async def test_the_steps_of_a_run_share_one_connection(self):
        answers = [CALLS, ANSWER]
        connections = []

        async def serve(reader, writer):
            connections.append(writer)
            try:
                while answers:
                    head = await reader.readuntil(b"\r\n\r\n")
                    length = int(head.lower().split(b"content-length:")[1].split(b"\r\n")[0])
                    await reader.readexactly(length)
                    answer = answers.pop(0)
                    writer.write(b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\n"
                                 b"transfer-encoding: chunked\r\n\r\n")
                    writer.write(b"%x\r\n%s\r\n" % (len(answer), answer))
                    await writer.drain()
                    await asyncio.sleep(0.02)  # the end of the body comes after the last event
                    writer.write(b"0\r\n\r\n")
                    await writer.drain()
            finally:
                writer.close()

        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        self.addCleanup(server.close)
        provider = AnthropicProvider(
            "claude-fixture", base_url=f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}",
            transport=httpx.AsyncHTTPTransport())
        conversation = await provider.open("", TOOLS, Settings())
        async with asyncio.timeout(5):
            events = await play(conversation, "Go.")
            await conversation.close()
        self.assertEqual(events[-1], TurnEnd("end"))
        self.assertEqual(len(connections), 1)

    async def test_an_address_without_a_scheme_is_a_setting_to_fix(self):
        provider = AnthropicProvider("claude-fixture", base_url="localhost:1234")
        conversation = await provider.open("", [], Settings())
        with self.assertLogs("server.model", logging.WARNING):
            end = (await play(conversation, "Go."))[-1]
        await conversation.close()
        self.assertEqual(end.code, "config")


if __name__ == "__main__":
    unittest.main()
