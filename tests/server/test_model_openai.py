"""The OpenAI-compatible wire against recorded-style streams. No network, no key."""

import json
import logging
import unittest

from model_fixtures.support import TOOLS, Service, kinds, play, recorded, said
from server.model import Call, Settings, TurnEnd, Usage
from server.model.openai_wire import OpenAIProvider, to_chat_messages

CALLS = recorded("openai_two_calls.sse")
ANSWER = recorded("openai_answer.sse")
KEY = "sk" "-test-not-a-real-key"


def chat(*deltas, finish="stop", done=True) -> bytes:
    chunks = [{"choices": [{"index": 0, "delta": delta, "finish_reason": None}]}
              for delta in deltas]
    chunks.append({"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]})
    body = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks)
    return (body + ("data: [DONE]\n\n" if done else "")).encode()


def numbered_zero(**function) -> dict:
    """A piece of a tool call as a server sends it that gives no id and numbers every call 0."""
    return {"tool_calls": [{"index": 0, "function": function}]}


def called(events) -> list:
    return [(event.name, event.args) for event in events if event.type == "call"]


# A server that thinks out loud in `reasoning_content`: one step with a call, then the answer.
THOUGHT_AND_CALL = chat(
    {"role": "assistant", "content": None, "reasoning_content": ""},
    {"reasoning_content": "I need the "}, {"reasoning_content": "holdings."},
    {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "query", "arguments": "{}"}}]},
    finish="tool_calls")
THOUGHT_AND_ANSWER = chat({"reasoning_content": "Now the sum."}, {"content": "12."})


def reasoning_sent(body) -> list:
    return [message.get("reasoning_content") for message in body["messages"]
            if message["role"] == "assistant"]


async def opened(service, settings=Settings(), api_key=KEY, **options):
    provider = OpenAIProvider("fixture-model", api_key=api_key, base_url="http://local:8000/v1/",
                              transport=service.transport, sleep=service.sleep, **options)
    return await provider.open("Be exact.", TOOLS, settings)


class Wire(unittest.IsolatedAsyncioTestCase):
    async def test_text_and_two_calls_with_split_arguments(self):
        service = Service(CALLS, ANSWER)
        conversation = await opened(service, Settings(effort="low"))
        events = await play(conversation, "How exposed are we?")

        self.assertEqual(kinds(events), ["step", "text", "text", "usage", "call", "call",
                                         "step", "text", "turn_end"])
        self.assertEqual(said(events[:4]), "Reading both widgets — one moment.")
        self.assertEqual([e for e in events if e.type == "call"], [
            Call("call_abc", "read_data", {"widget": "holdings", "date": "2026-12-28"}),
            Call("call_def", "query", {"sql": "SELECT 1"})])
        self.assertEqual(events[3], Usage(412, 96, 3100, 0), "cached input counts apart")
        self.assertEqual(events[-1], TurnEnd("end"))

        request = service.requests[0]
        self.assertEqual(str(request.url), "http://local:8000/v1/chat/completions")
        self.assertEqual(request.headers["authorization"], f"Bearer {KEY}")
        first = service.body(0)
        self.assertEqual((first["model"], first["reasoning_effort"]), ("fixture-model", "low"))
        self.assertEqual(first["stream_options"], {"include_usage": True})
        self.assertNotIn("max_tokens", first)
        self.assertEqual(first["tools"][1], {"type": "function", "function": {
            "name": "query", "description": "Run SQL.", "parameters": TOOLS[1].input_schema}})

        sent = service.body(1)["messages"]
        self.assertEqual([m["role"] for m in sent], ["system", "user", "assistant", "tool", "tool"])
        self.assertEqual(sent[2]["content"], "Reading both widgets — one moment.")
        self.assertEqual(json.loads(sent[2]["tool_calls"][0]["function"]["arguments"]),
                         {"widget": "holdings", "date": "2026-12-28"})
        self.assertEqual(sent[3], {"role": "tool", "tool_call_id": "call_abc",
                                   "content": "result of read_data call_abc"})

    async def test_servers_that_leave_things_out(self):
        # No ids, no indexes, arguments as objects, "stop" although there are calls, no [DONE].
        odd = chat({"tool_calls": [{"function": {"name": "query", "arguments": {"sql": "A"}}}]},
                   {"tool_calls": [{"function": {"name": "query", "arguments": '{"sql":'}}]},
                   {"tool_calls": [{"function": {"arguments": ' "B"}'}}]}, done=False)
        service = Service(odd, odd, ANSWER)
        events = await play(await opened(service, api_key=""), "Go.")
        calls = [e for e in events if e.type == "call"]
        self.assertEqual([c.args for c in calls], [{"sql": "A"}, {"sql": "B"}] * 2)
        self.assertEqual(len({c.id for c in calls}), 4, "ids are unique in the conversation")
        self.assertNotIn("authorization", service.requests[0].headers)

    async def test_every_call_numbered_zero(self):
        piece = lambda call_id, name: {"tool_calls": [
            {"index": 0, "id": call_id, "function": {"name": name, "arguments": "{}"}}]}
        service = Service(chat(piece("x", "query"), piece("y", "read_data"), finish="tool_calls"),
                          ANSWER)
        events = await play(await opened(service), "Go.")
        self.assertEqual([(c.id, c.name) for c in events if c.type == "call"],
                         [("x", "query"), ("y", "read_data")])

    async def test_no_tools_and_failed_results(self):
        service = Service(CALLS, ANSWER)
        conversation = await opened(service)
        async for event in conversation.send("Go."):
            if event.type == "call":
                conversation.set_tools([])
                await conversation.result(event.id, "no such thing", is_error=True)
        self.assertNotIn("tools", service.body(1))
        self.assertEqual(service.body(1)["messages"][3]["content"], "Error: no such thing")

    async def test_fields_the_server_does_not_take_are_left_out(self):
        def refusal(name):
            return (400, {"error": {"message": f"Unrecognized request argument: {name}"}})

        service = Service(refusal("stream_options"), refusal("reasoning_effort"),
                          (400, {"error": {"message": "Use 'max_completion_tokens' instead."}}),
                          ANSWER, ANSWER)
        conversation = await opened(service, Settings(effort="max"), max_tokens=900)
        with self.assertLogs("server.model", logging.WARNING):
            events = await play(conversation, "Go.")
        self.assertEqual(events[-1].reason, "end")
        self.assertEqual(sorted(service.body(3)),
                         ["max_completion_tokens", "messages", "model", "stream", "tools"])
        self.assertEqual(service.waits, [])
        await play(conversation, "Again.")
        self.assertEqual(sorted(service.body(4)), sorted(service.body(3)), "remembered")

    async def test_a_field_named_only_in_error_param_is_left_out(self):
        def refusal(param):
            return (400, {"error": {"message": "Unsupported value.", "param": param,
                                    "type": "invalid_request_error"}})

        service = Service(refusal("reasoning_effort"), refusal("stream_options.include_usage"),
                          refusal("max_tokens"), ANSWER)
        conversation = await opened(service, Settings(effort="high"), max_tokens=900)
        with self.assertLogs("server.model", logging.WARNING):
            events = await play(conversation, "Go.")
        self.assertEqual(events[-1], TurnEnd("end"))
        self.assertEqual(sorted(service.body(3)),
                         ["max_completion_tokens", "messages", "model", "stream", "tools"])

    async def test_the_top_efforts_are_sent_as_high(self):
        for asked, sent in (("low", "low"), ("medium", "medium"), ("high", "high"),
                            ("xhigh", "high"), ("max", "high")):
            with self.subTest(effort=asked):
                service = Service(ANSWER)
                await play(await opened(service, Settings(effort=asked)), "Go.")
                self.assertEqual(service.body(0)["reasoning_effort"], sent)

    async def test_what_one_model_refused_says_nothing_about_another(self):
        service = Service((400, {"error": {"message": "no reasoning_effort here"}}),
                          ANSWER, ANSWER)
        provider = OpenAIProvider("plain", api_key=KEY, transport=service.transport,
                                  sleep=service.sleep)
        with self.assertLogs("server.model", logging.WARNING):
            await play(await provider.open("", [], Settings(effort="high")), "Go.")
        await play(await provider.open("", [], Settings(model="openai:thinker", effort="high")),
                   "Go.")
        self.assertNotIn("reasoning_effort", service.body(1))
        self.assertEqual(service.body(2)["reasoning_effort"], "high")

    async def test_two_calls_without_ids_both_numbered_zero(self):
        service = Service(chat(numbered_zero(name="query", arguments=""),
                               numbered_zero(arguments='{"sql":'), numbered_zero(arguments=' "A"}'),
                               numbered_zero(name="read_data", arguments=""),
                               numbered_zero(arguments='{"widget": "w"}'),
                               finish="tool_calls"), ANSWER)
        events = await play(await opened(service), "Go.")
        self.assertEqual(called(events),
                         [("query", {"sql": "A"}), ("read_data", {"widget": "w"})])

    async def test_a_repeated_name_starts_a_new_call_only_after_whole_arguments(self):
        # Some servers name the call in every piece of it.
        service = Service(chat(numbered_zero(name="query", arguments='{"sql":'),
                               numbered_zero(name="query", arguments=' "A"}'),
                               numbered_zero(name="query", arguments='{"sql": "B"}'),
                               finish="tool_calls"), ANSWER)
        events = await play(await opened(service), "Go.")
        self.assertEqual(called(events), [("query", {"sql": "A"}), ("query", {"sql": "B"})])

    async def test_reasoning_goes_back_within_the_turn_and_not_after_it(self):
        service = Service(THOUGHT_AND_CALL, THOUGHT_AND_ANSWER, ANSWER)
        conversation = await opened(service)
        said_aloud = []
        async for event in conversation.send("Go."):
            if event.type == "text":
                said_aloud.append(event.delta)
            if event.type == "call":
                conversation.set_tools(TOOLS[1:])  # which drops signed thinking, not this
                await conversation.result(event.id, "12 rows")
        self.assertEqual(said_aloud, ["12."], "reasoning is not part of the answer")
        self.assertEqual(reasoning_sent(service.body(1)), ["I need the holdings."])
        await play(conversation, "And now?")
        self.assertEqual(reasoning_sent(service.body(2)), [None, None])

    async def test_a_server_that_wants_all_reasoning_back_gets_it(self):
        demand = (400, {"error": {"message": "The `reasoning_content` in the thinking mode must "
                                             "be passed back to the API."}})
        service = Service(THOUGHT_AND_CALL, THOUGHT_AND_ANSWER, demand, ANSWER, ANSWER)
        conversation = await opened(service)
        await play(conversation, "Go.")
        with self.assertLogs("server.model", logging.WARNING):
            events = await play(conversation, "Check it.")
        self.assertEqual(events[-1], TurnEnd("end"))
        self.assertEqual(reasoning_sent(service.body(2)), [None, None])
        self.assertEqual(reasoning_sent(service.body(3)), ["I need the holdings.", "Now the sum."])
        await play(conversation, "Once more.")
        self.assertEqual(reasoning_sent(service.body(4))[:2],
                         ["I need the holdings.", "Now the sum."], "remembered")

    async def test_a_server_that_takes_no_reasoning_back_ends_up_with_none(self):
        refusal = (400, {"error": {"message": "Extra inputs are not permitted",
                                   "param": "reasoning_content"}})
        service = Service(THOUGHT_AND_CALL, refusal, refusal, ANSWER)
        conversation = await opened(service)
        with self.assertLogs("server.model", logging.WARNING):
            events = await play(conversation, "Go.")
        self.assertEqual(events[-1], TurnEnd("end"))
        self.assertEqual([reasoning_sent(service.body(number)) for number in (1, 2, 3)],
                         [["I need the holdings."], ["I need the holdings."], [None]])

    async def test_refusals_that_nothing_satisfies_are_not_held_against_the_next_run(self):
        refusal = (400, {"error": {"message": "bad reasoning_content"}})
        service = Service(THOUGHT_AND_CALL, refusal, refusal, refusal, THOUGHT_AND_CALL, ANSWER)
        provider = OpenAIProvider("fixture-model", api_key=KEY, transport=service.transport,
                                  sleep=service.sleep)
        with self.assertLogs("server.model", logging.WARNING):
            end = (await play(await provider.open("", TOOLS, Settings()), "Go."))[-1]
        self.assertEqual((end.code, len(service.requests)), ("bad_request", 4))
        await play(await provider.open("", TOOLS, Settings()), "Again.")
        self.assertEqual(reasoning_sent(service.body(5)), ["I need the holdings."])

    async def test_any_other_refusal_is_reported(self):
        service = Service((400, {"error": {"message": "context length exceeded"}}))
        with self.assertLogs("server.model", logging.WARNING):
            end = (await play(await opened(service), "Go."))[-1]
        self.assertEqual(end.code, "bad_request")
        self.assertIn("context length exceeded", end.detail)

    async def test_an_error_inside_the_stream(self):
        failed = b'data: {"error": {"type": "invalid_request_error", "message": "bad image"}}\n\n'
        service = Service(failed)
        with self.assertLogs("server.model", logging.WARNING):
            end = (await play(await opened(service), "Go."))[-1]
        self.assertEqual((end.code, len(service.requests)), ("server", 1))
        self.assertIn("bad image", end.detail)

    async def test_a_stream_without_an_end_is_tried_again(self):
        service = Service(b'data: {"choices": [{"delta": {"tool_calls": [', ANSWER)
        with self.assertLogs("server.model", logging.WARNING):
            events = await play(await opened(service), "Go.")
        self.assertEqual(events[-1].reason, "end")
        self.assertEqual(len(service.requests), 2)

    async def test_length_and_content_filter(self):
        service = Service(chat({"content": "Half"}, finish="length"),
                          chat(finish="content_filter"))
        conversation = await opened(service)
        self.assertEqual((await play(conversation, "Go."))[-1].reason, "limit")
        self.assertEqual((await play(conversation, "Go on."))[-1].code, "refused")


class Translation(unittest.TestCase):
    def test_thinking_is_left_out_and_results_come_before_new_text(self):
        sent = to_chat_messages("", [
            {"role": "assistant", "content": [
                {"type": "thinking", "thinking": "", "signature": "s"},
                {"type": "tool_use", "id": "1", "name": "query", "input": {}}]},
            {"role": "user", "content": [
                {"type": "text", "text": "Also this."},
                {"type": "tool_result", "tool_use_id": "1",
                 "content": [{"type": "text", "text": "42"}]}]},
        ])
        self.assertEqual([m["role"] for m in sent], ["assistant", "tool", "user"])
        self.assertIsNone(sent[0]["content"])
        self.assertEqual(sent[1]["content"], "42")


if __name__ == "__main__":
    unittest.main()
