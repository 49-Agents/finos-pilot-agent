"""The scripted model and its script files."""

import json
import logging
import tempfile
import time
import unittest

from model_fixtures.support import HERE, TOOLS, kinds, play, said
from server.model import ModelError, ScriptedProvider, Settings, get_provider

SCRIPT = str(HERE / "script_two_reads.json")


class Playing(unittest.IsolatedAsyncioTestCase):
    async def test_plays_a_script_file(self):
        provider = get_provider("script", {"SCRIPT_FILE": SCRIPT})
        conversation = await provider.open("system", TOOLS, Settings())
        events = await play(conversation, "What is our exposure?")
        self.assertEqual(kinds(events), [
            "step", "text", "usage", "call", "call",
            "step", "usage", "call",
            "step", "text", "text", "usage", "turn_end"])
        self.assertEqual([c.args.get("widget") for c in events if c.type == "call"][:2],
                         ["holdings", "prices"])
        self.assertEqual(said(events), "Reading two widgets.Total exposure is $1.23M [S1].")
        self.assertEqual(len({c.id for c in events if c.type == "call"}), 3)
        self.assertEqual([c.system for c in provider.calls], ["system"] * 3)

        # A second run starts the script again.
        events = await play(await provider.open("system", TOOLS, Settings()), "And now?")
        self.assertEqual(kinds(events).count("call"), 3)

    async def test_a_used_up_script_is_an_error(self):
        conversation = await ScriptedProvider([]).open("", [], Settings())
        with self.assertLogs("server.model", logging.WARNING):
            end = (await play(conversation, "Go."))[-1]
        self.assertEqual(end.code, "script_exhausted")

    async def test_repeat(self):
        call = {"calls": [{"name": "query"}]}
        provider = ScriptedProvider([{**call, "repeat": 2}, {"text": "Enough."}])
        events = await play(await provider.open("", TOOLS, Settings()), "Go.")
        self.assertEqual((kinds(events).count("call"), kinds(events).count("step")), (3, 4))

    async def test_what_it_plays_when_no_tool_may_be_used(self):
        for extra, expected in (({}, "No tools may be used now, so the script ends here."),
                                ({"no_tools": {"text": "From what I have."}}, "From what I have.")):
            provider = ScriptedProvider([{"calls": [{"name": "query"}], "repeat": True, **extra}])
            conversation = await provider.open("", TOOLS, Settings())
            events = []
            async for event in conversation.send("Go."):
                events.append(event)
                if event.type == "call":
                    conversation.set_tools([])
                    await conversation.result(event.id, "ok")
            self.assertEqual(said(events), expected)
            self.assertEqual(events[-1].reason, "end")

    async def test_slow_pieces(self):
        provider = ScriptedProvider([{"text": ["a", "b", "c"], "wait_ms": 20, "chunk_ms": 20}])
        started = time.monotonic()
        await play(await provider.open("", [], Settings()), "Go.")
        self.assertGreaterEqual(time.monotonic() - started, 0.055)


class Files(unittest.TestCase):
    def write(self, script) -> str:
        file = tempfile.NamedTemporaryFile("w", suffix=".json")
        self.addCleanup(file.close)
        json.dump(script, file)
        file.flush()
        return file.name

    def test_the_shape_of_the_cli_provider(self):
        provider = ScriptedProvider.from_file(self.write({"fixed_tools": True, "turns": []}))
        self.assertEqual((provider.fixed_tools, provider.tool_prefix), (True, "mcp__agent__"))

    def test_mistakes_are_named(self):
        for script, words in (
                ([{"text": "ok"}, {"call": []}], "turn 2: not known: ['call']"),
                ([{"calls": [{"args": {}}]}], "a call has name"),
                ([{"calls": [{"name": "a", "id": "1"}, {"name": "b", "id": "1"}]}], "share an id"),
                ([{"stop": "done"}], "stop is one of"),
                ([{"text": 3}], "text is a string"),
                ([{"repeat": -1}], "repeat is"),
                ([{"wait_ms": "5"}], "wait_ms is a number"),
                ([{"error": "busy"}], "error has a code"),
                ([{"usage": {"tokens": 1}}], "usage takes"),
                ([{"no_tools": {"txt": ""}}], "no_tools 1: not known"),
                ({"turns": [], "fixed": True}, "A script is"),
                ("turns", "A script is"),
        ):
            with self.subTest(script=script), self.assertRaises(ModelError) as raised:
                ScriptedProvider.from_file(self.write(script))
            self.assertIn(words, raised.exception.message)

    def test_a_missing_file(self):
        with self.assertRaisesRegex(ModelError, "cannot be read"):
            ScriptedProvider.from_file("/no/such/script.json")


if __name__ == "__main__":
    unittest.main()
