"""The provider table, the firm's model list, and the tools a model is shown."""

import sys
import types
import unittest
from dataclasses import dataclass
from unittest import mock

from model_fixtures.support import HERE
from server.model import (ModelError, ScriptedProvider, ToolSpec, list_models, get_provider,
                          resolve_model, tool_specs)
from server.model.anthropic_wire import AnthropicProvider
from server.model.openai_wire import OpenAIProvider

BRIDGE = "server.bridge.provider"


class Table(unittest.TestCase):
    def test_each_prefix(self):
        claude = get_provider("anthropic:claude-fixture", {"ANTHROPIC_API_KEY": "k"})
        self.assertIsInstance(claude, AnthropicProvider)
        self.assertEqual((claude.model, claude.base_url, claude.max_tokens),
                         ("claude-fixture", "https://api.anthropic.com", 32000))
        local = get_provider("openai:qwen3:8b", {"OPENAI_BASE_URL": "http://ollama:11434/v1",
                                                 "MODEL_MAX_TOKENS": "2000"})
        self.assertIsInstance(local, OpenAIProvider)
        self.assertEqual((local.model, local.max_tokens), ("qwen3:8b", 2000))
        script = get_provider("script", {"SCRIPT_FILE": str(HERE / "script_two_reads.json")})
        self.assertIsInstance(script, ScriptedProvider)
        for provider in (claude, local, script):
            self.assertEqual((provider.fixed_tools, provider.tool_prefix), (False, ""))

    def test_a_model_id_keeps_its_provider_and_with_it_what_was_refused(self):
        env = {"ANTHROPIC_API_KEY": "k"}
        for model_id, settings in (("anthropic:claude-kept", env),
                                   ("openai:kept", {"OPENAI_API_KEY": "k"})):
            with self.subTest(model_id=model_id):
                first = get_provider(model_id, settings)
                self.assertIs(get_provider(model_id, dict(settings, PATH="/elsewhere")), first)
        first = get_provider("anthropic:claude-kept", env)
        self.assertIsNot(get_provider("anthropic:claude-other", env), first)
        changed = get_provider("anthropic:claude-kept", {"ANTHROPIC_API_KEY": "new"})
        self.assertIsNot(changed, first)
        # The scripted model records every call it gets, so each asker has its own.
        script = {"SCRIPT_FILE": str(HERE / "script_two_reads.json")}
        self.assertIsNot(get_provider("script", script), get_provider("script", script))

    def test_the_api_version_is_a_setting(self):
        env = {"ANTHROPIC_API_KEY": "k"}
        self.assertEqual(get_provider("anthropic:x", env).version, "2026-10-21")
        older = dict(env, ANTHROPIC_VERSION="2023-06-01")
        self.assertEqual(get_provider("anthropic:x", older).version, "2023-06-01")

    def test_silence_is_not_cut_while_a_model_may_be_thinking_unseen(self):
        claude, local = {"ANTHROPIC_API_KEY": "k"}, {"OPENAI_API_KEY": "k"}
        # Claude's stream carries events while it thinks; other servers may send nothing at all.
        self.assertEqual(get_provider("anthropic:x", claude).limits.idle, 300)
        self.assertEqual(get_provider("openai:x", local).limits.idle, float("inf"))
        for model_id, env in (("anthropic:x", claude), ("openai:x", local)):
            set_by_the_firm = dict(env, MODEL_IDLE_TIMEOUT="45", MODEL_CALL_TIMEOUT="600")
            limits = get_provider(model_id, set_by_the_firm).limits
            self.assertEqual((limits.idle, limits.total), (45, 600))

    def test_settings_that_are_missing_or_wrong_are_said_plainly(self):
        for model_id, env, words in (
                ("anthropic:x", {}, "ANTHROPIC_API_KEY is not set"),
                ("openai:x", {}, "OPENAI_API_KEY is not set"),
                ("script", {}, "needs SCRIPT_FILE"),
                ("gemini:x", {}, "is not a model id"),
                ("anthropic:", {}, "is not a model id"),
                ("claude-fixture", {}, "is not a model id"),
                ("anthropic:x", {"ANTHROPIC_API_KEY": "k", "MODEL_MAX_TOKENS": "many"},
                 "MODEL_MAX_TOKENS"),
                ("openai:x", {"OPENAI_API_KEY": "k", "MODEL_CALL_TIMEOUT": "0"},
                 "MODEL_CALL_TIMEOUT"),
                ("openai:x", {"OPENAI_API_KEY": "k", "MODEL_IDLE_TIMEOUT": "soon"},
                 "MODEL_IDLE_TIMEOUT"),
        ):
            with self.subTest(model_id=model_id), self.assertRaises(ModelError) as raised:
                get_provider(model_id, env)
            self.assertEqual(raised.exception.code, "config")
            self.assertIn(words, raised.exception.message)

    def test_cli_without_the_bridge_says_so(self):
        with mock.patch.dict(sys.modules, {BRIDGE: None}):  # as if it were not there
            with self.assertRaisesRegex(ModelError, "need the model bridge"):
                get_provider("cli:opus", {})

    def test_cli_is_loaded_by_name_and_only_when_asked(self):
        class Provider:
            def __init__(self, model):
                self.model = model

        bridge = types.ModuleType(BRIDGE)
        bridge.Provider = Provider
        with mock.patch.dict(sys.modules, {BRIDGE: None}):
            get_provider("anthropic:x", {"ANTHROPIC_API_KEY": "k"})  # does not touch it
        with mock.patch.dict(sys.modules, {BRIDGE: bridge}):
            provider = get_provider("cli:opus", {})
        self.assertIsInstance(provider, Provider)
        self.assertEqual(provider.model, "opus")


class ModelList(unittest.TestCase):
    ENV = {"MODEL": "anthropic:claude-a",
           "MODELS": " openai:local=Local model , anthropic:claude-a=Claude A,cli:opus,,"}

    def test_the_default_comes_first(self):
        self.assertEqual(list_models(self.ENV), [
            {"id": "anthropic:claude-a", "name": "Claude A"},
            {"id": "openai:local", "name": "Local model"},
            {"id": "cli:opus", "name": "opus"}])
        self.assertEqual(list_models({"MODEL": "script"}),
                         [{"id": "script", "name": "script"}])
        self.assertEqual(list_models({}), [])

    def test_only_offered_models_are_taken_from_a_request(self):
        self.assertEqual(resolve_model(None, self.ENV), "anthropic:claude-a")
        self.assertEqual(resolve_model("", self.ENV), "anthropic:claude-a")
        self.assertEqual(resolve_model("openai:local", self.ENV), "openai:local")

    def test_a_model_that_is_not_offered_gives_the_default(self):
        # A list kept from before, another spelling of an offered id, and what is no id at all.
        for requested in ("anthropic:claude-costly", "script", "local", "openai:local ",
                          7, ["openai:local"], {"id": "openai:local"}):
            with self.subTest(requested=requested):
                self.assertEqual(resolve_model(requested, self.ENV), "anthropic:claude-a")
        # Without MODEL the first of MODELS is the default.
        self.assertEqual(resolve_model("anthropic:claude-gone", {"MODELS": "openai:local,cli:opus"}),
                         "openai:local")

    def test_without_a_configured_model_nothing_is_taken_from_a_request(self):
        for requested in (None, "anthropic:claude-costly"):
            with self.subTest(requested=requested), self.assertRaises(ModelError) as raised:
                resolve_model(requested, {})
            self.assertEqual((raised.exception.code, raised.exception.message),
                             ("config", "No model is configured. Set MODEL."))


class Tools(unittest.TestCase):
    def test_registry_tools_and_mappings_are_taken(self):
        @dataclass
        class Tool:
            name: str
            description: str
            input_schema: dict
            changes: bool

        specs = tool_specs([Tool("pin", "Pin it.", {"type": "object"}, True),
                            Tool("query", "Ask.", {"type": "object"}, False),
                            {"name": "plan", "description": "Plan.", "input_schema": {}},
                            ToolSpec("show", "Show.", {"type": "object"}, True)])
        self.assertEqual([(s.name, s.read_only) for s in specs],
                         [("pin", False), ("query", True), ("plan", False), ("show", True)])
        self.assertEqual(specs[2].input_schema, {"type": "object", "properties": {}})

    def test_a_tool_without_a_name_is_refused(self):
        with self.assertRaisesRegex(ValueError, "without a name"):
            tool_specs([{"description": "?"}])

    def test_two_tools_of_one_name_are_refused(self):
        with self.assertRaisesRegex(ValueError, "share a name"):
            tool_specs([ToolSpec("a", "", {}), ToolSpec("a", "", {})])


if __name__ == "__main__":
    unittest.main()
