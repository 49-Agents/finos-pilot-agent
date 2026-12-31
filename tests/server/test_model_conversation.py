"""StepConversation, driven by the scripted model: steps, results, tools, trim, stop."""

import asyncio
import logging
import unittest
from unittest.mock import patch

from model_fixtures.support import TOOLS, kinds, play, said
from server.model import Call, ModelError, ScriptedProvider, Settings, TurnEnd

TWO_CALLS = {"text": "Looking.", "calls": [
    {"name": "read_data", "args": {"widget": "holdings"}, "id": "a"},
    {"name": "query", "args": {"sql": "SELECT 1"}, "id": "b"}]}
ANSWER = {"text": "Done."}
ONE_CALL = {"calls": [{"name": "query", "args": {"sql": "SELECT 1"}}]}


async def opened(turns, tools=TOOLS, **shape):
    provider = ScriptedProvider(turns, **shape)
    return provider, await provider.open("system text", tools, Settings(run_id="r_1"))


def results_sent(provider, call: int) -> list:
    """The tool_result blocks of the last message given to model call `call` (from 0)."""
    message = provider.calls[call].messages[-1]
    assert message["role"] == "user", message
    return message["content"]


class Steps(unittest.IsolatedAsyncioTestCase):
    async def test_next_model_call_waits_for_both_results_given_in_the_other_order(self):
        provider, conversation = await opened([TWO_CALLS, ANSWER])
        stream = conversation.send("How much do we hold?")
        first = [await anext(stream) for _ in range(4)]
        self.assertEqual(kinds(first), ["step", "text", "usage", "call"])
        second = await anext(stream)
        self.assertEqual([first[3], second], [
            Call("a", "read_data", {"widget": "holdings"}), Call("b", "query", {"sql": "SELECT 1"})])

        await conversation.result("b", "2 rows")
        await asyncio.sleep(0.02)
        self.assertEqual(len(provider.calls), 1, "one result is not enough")
        await conversation.result("a", "no such widget", is_error=True)

        rest = [event async for event in stream]
        self.assertEqual(kinds(rest), ["step", "text", "usage", "turn_end"])
        self.assertEqual(rest[-1], TurnEnd("end"))
        self.assertEqual(results_sent(provider, 1), [
            {"type": "tool_result", "tool_use_id": "a", "content": "no such widget",
             "is_error": True},
            {"type": "tool_result", "tool_use_id": "b", "content": "2 rows"}])
        asked = provider.calls[1].messages[-2]
        self.assertEqual([b["type"] for b in asked["content"]], ["text", "tool_use", "tool_use"])

    async def test_each_model_call_waits_until_the_reader_reads_on_from_its_step(self):
        provider, conversation = await opened([ONE_CALL, ANSWER])
        stream = conversation.send("Go.")
        for number in (0, 1):
            self.assertEqual((await anext(stream)).type, "step")
            await asyncio.sleep(0.02)  # the run waits for its page here
            self.assertEqual(len(provider.calls), number, "sent while the reader held it")
            event = await anext(stream)
            self.assertEqual(len(provider.calls), number + 1)
            while event.type not in ("call", "turn_end"):
                event = await anext(stream)
            if event.type == "call":
                await conversation.result(event.id, "1")
        self.assertEqual(event, TurnEnd("end"))

    async def test_a_second_send_goes_on_in_the_same_history(self):
        provider, conversation = await opened([ANSWER, {"text": "Corrected."}])
        await play(conversation, "Sum it.")
        events = await play(conversation, "One number does not match. Check it.")
        self.assertEqual(said(events), "Corrected.")
        self.assertEqual([m["role"] for m in provider.calls[1].messages],
                         ["user", "assistant", "user"])

    async def test_results_are_checked(self):
        _, conversation = await opened([TWO_CALLS, ANSWER])
        stream = conversation.send("Go.")
        with self.assertRaisesRegex(RuntimeError, "already running"):
            conversation.send("Again.")
        while (await anext(stream)).type != "call":
            pass
        with self.assertRaisesRegex(ValueError, "no open call"):
            await conversation.result("zzz", "?")
        await conversation.result("a", "one")
        with self.assertRaisesRegex(ValueError, "already has its result"):
            await conversation.result("a", "two")
        await conversation.close()

    async def test_an_empty_result_still_says_something(self):
        provider, conversation = await opened([ONE_CALL, ANSWER])
        await play(conversation, "Go.", answer=lambda call: ("", True))
        self.assertTrue(results_sent(provider, 1)[0]["content"])

    async def test_arguments_that_are_no_object_are_answered_without_the_loop(self):
        provider, conversation = await opened([
            {"calls": [{"name": "query", "args": '{"sql": "SELECT'},
                       {"name": "read_data", "args": {}}]},
            ANSWER])
        events = await play(conversation, "Go.")
        self.assertEqual([e.name for e in events if e.type == "call"], ["read_data"])
        refused, fine = results_sent(provider, 1)
        self.assertTrue(refused["is_error"])
        self.assertIn("not a JSON object", refused["content"])
        self.assertNotIn("is_error", fine)

    async def test_a_model_that_only_writes_unreadable_calls_is_given_up_on(self):
        provider, conversation = await opened(
            [{"calls": [{"name": "query", "args": "[1]"}], "repeat": True}])
        with self.assertLogs("server.model", logging.WARNING):
            events = await play(conversation, "Go.")
        self.assertEqual(events[-1].code, "bad_tool_call")
        self.assertEqual(len(provider.calls), 3)

    async def test_a_cut_off_answer_ends_as_limit_and_keeps_no_call(self):
        provider, conversation = await opened(
            [{**TWO_CALLS, "stop": "limit"}, ANSWER])
        events = await play(conversation, "Go.")
        self.assertEqual(kinds(events), ["step", "text", "usage", "turn_end"])
        self.assertEqual(events[-1].reason, "limit")
        await play(conversation, "Shorter, please.")
        kept = provider.calls[1].messages[1]
        self.assertEqual(kept["content"], [{"type": "text", "text": "Looking."}])

    async def test_a_refusal_is_an_error_and_is_not_kept(self):
        provider, conversation = await opened([{"text": "I", "stop": "refused"}, ANSWER])
        end = (await play(conversation, "Go."))[-1]
        self.assertEqual((end.reason, end.code), ("error", "refused"))
        await play(conversation, "Something else.")
        self.assertEqual([m["role"] for m in provider.calls[1].messages], ["user", "user"])

    async def test_a_failed_model_call_ends_the_turn_and_the_next_send_works(self):
        _, conversation = await opened(
            [{"error": {"code": "overloaded", "message": "Busy."}}, ANSWER])
        with self.assertLogs("server.model", logging.WARNING):
            events = await play(conversation, "Go.")
        self.assertEqual(events[-1], TurnEnd("error", "Busy.", "overloaded"))
        self.assertEqual(said(await play(conversation, "Again.")), "Done.")

    async def test_the_end_of_a_failed_turn_says_when_the_service_takes_questions_again(self):
        _, conversation = await opened([ANSWER])
        error = ModelError("rate_limit", "Too many requests.", retry_after=42.0)
        with patch.object(conversation._caller, "stream", side_effect=error):
            with self.assertLogs("server.model", logging.WARNING):
                events = await play(conversation, "Go.")
        self.assertEqual(events[-1], TurnEnd("error", "Too many requests.", "rate_limit", 42.0))


class Tools(unittest.IsolatedAsyncioTestCase):
    async def test_no_tools_and_back(self):
        provider, conversation = await opened(
            [ONE_CALL, {**ONE_CALL, "text": "Answering now."}, ANSWER])
        stream = conversation.send("Go.")
        async for event in stream:
            if event.type == "call":
                conversation.set_tools([])  # the loop's forced answer
                await conversation.result(event.id, "1")
        self.assertEqual(provider.calls[1].tools, [])
        self.assertEqual([t.name for t in provider.calls[0].tools], ["read_data", "query"])
        conversation.set_tools(TOOLS[:1])
        await play(conversation, "Again.")
        self.assertEqual([t.name for t in provider.calls[2].tools], ["read_data"])

    async def test_tools_taken_away_at_a_step_are_gone_from_that_very_call(self):
        provider, conversation = await opened([ONE_CALL, ANSWER])
        steps = 0
        async for event in conversation.send("Go."):
            if event.type == "step":
                steps += 1
                if steps == 2:  # the loop counts steps and forces the answer
                    conversation.set_tools([])
            elif event.type == "call":
                await conversation.result(event.id, "1")
        self.assertEqual([len(call.tools) for call in provider.calls], [2, 0])

    async def test_changed_tools_are_offered_at_the_next_call(self):
        provider, conversation = await opened([ONE_CALL, ANSWER])
        async for event in conversation.send("Go."):
            if event.type == "call":
                conversation.set_tools(TOOLS[1:])
                await conversation.result(event.id, "1")
        self.assertEqual([t.name for t in provider.calls[1].tools], ["query"])

    async def test_trim_sees_the_history_before_each_call_and_what_it_cuts_stays_cut(self):
        provider, conversation = await opened([ONE_CALL, ONE_CALL, ANSWER])
        seen = []

        def trim(messages):
            seen.append(len(messages))
            for message in messages:
                for block in message["content"]:
                    if block["type"] == "tool_result":
                        block["content"] = "cut"  # changed in place, nothing returned

        conversation.trim = trim
        await play(conversation, "Go.", answer=lambda call: ("a long result",))
        self.assertEqual(seen, [1, 3, 5])
        last = provider.calls[2].messages
        self.assertEqual([m["content"][0]["content"] for m in (last[2], last[4])], ["cut", "cut"])
        self.assertEqual(provider.calls[1].messages[2]["content"][0]["content"], "cut")

    async def test_trim_may_return_a_new_list(self):
        provider, conversation = await opened([ANSWER, ANSWER])
        await play(conversation, "First.")
        conversation.trim = lambda messages: messages[-1:]
        await play(conversation, "Second.")
        self.assertEqual([m["content"][0]["text"] for m in provider.calls[1].messages], ["Second."])

    async def test_a_broken_trim_ends_the_turn_instead_of_hanging(self):
        _, conversation = await opened([ANSWER])
        conversation.trim = lambda messages: messages[99]
        with self.assertLogs("server.model", logging.ERROR):
            events = await play(conversation, "Go.")
        self.assertEqual(kinds(events), ["step", "turn_end"])
        self.assertEqual(events[-1].code, "internal")

    async def test_a_fixed_tool_list_ignores_set_tools_and_trim(self):
        provider, conversation = await opened([TWO_CALLS, ANSWER], fixed_tools=True)
        self.assertTrue(provider.fixed_tools)
        self.assertEqual(provider.tool_prefix, "mcp__agent__")
        conversation.trim = lambda messages: []
        stream = conversation.send("Go.")
        calls = []
        async for event in stream:
            if event.type == "call":
                calls.append(event)
                conversation.set_tools([])
                if len(calls) == 2:  # both open at once, as the CLI does it
                    await conversation.result(calls[1].id, "second")
                    await conversation.result(calls[0].id, "first")
        self.assertEqual(len(provider.calls[1].tools), 2)
        self.assertEqual(len(provider.calls[1].messages), 3)


class Stopping(unittest.IsolatedAsyncioTestCase):
    async def test_close_while_a_step_is_held_sends_nothing(self):
        provider, conversation = await opened([ANSWER])
        stream = conversation.send("Go.")
        self.assertEqual((await anext(stream)).type, "step")
        await conversation.close()
        self.assertEqual([event async for event in stream], [])
        self.assertEqual(provider.calls, [])

    async def test_close_ends_a_slow_answer_at_once(self):
        _, conversation = await opened([{"text": ["one ", "two"], "chunk_ms": 60000}])
        stream = conversation.send("Go.")
        self.assertEqual((await anext(stream)).type, "step")
        self.assertEqual((await anext(stream)).delta, "one ")
        waiting = asyncio.ensure_future(anext(stream, None))
        await asyncio.sleep(0.02)
        async with asyncio.timeout(1):
            await conversation.close()
            self.assertIsNone(await waiting)
        await conversation.close()  # twice is fine
        with self.assertRaisesRegex(RuntimeError, "closed"):
            conversation.send("More.")

    async def test_close_while_calls_are_open_drops_what_was_not_read(self):
        provider, conversation = await opened([TWO_CALLS, ANSWER])
        stream = conversation.send("Go.")
        while (await anext(stream)).type != "call":
            pass
        async with asyncio.timeout(1):
            await conversation.close()
            self.assertEqual([e async for e in stream], [], "the second call is not handed out")
        await conversation.result("a", "too late")  # a tool finishing after Stop
        self.assertEqual(len(provider.calls), 1)

    async def test_close_right_after_send(self):
        _, conversation = await opened([ANSWER])
        stream = conversation.send("Go.")
        async with asyncio.timeout(1):
            await conversation.close()
            self.assertEqual([e async for e in stream], [])

    async def test_a_reader_that_times_out_can_read_on(self):
        _, conversation = await opened([{"text": "late", "wait_ms": 80}])
        stream = conversation.send("Go.")
        await anext(stream)
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(anext(stream), 0.01)
        self.assertEqual((await anext(stream)).delta, "late")


if __name__ == "__main__":
    unittest.main()
