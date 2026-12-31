"""The browser's own connection state controls the first-visit wait."""

import unittest
from pathlib import Path
from unittest import mock
import json

from server.tools import connections
from server.tools.catalog import shelf_of
from server.registry import ToolError

FIXTURES = Path(__file__).parent / "fixtures" / "requests"


def request(name):
    return json.loads((FIXTURES / f"{name}.json").read_text())["body"]


class Object:
    pass


class Connections(unittest.IsolatedAsyncioTestCase):
    def context(self):
        ctx = Object()
        ctx.run = Object()
        ctx.run.chat = Object()
        ctx.request = request("first-turn")
        ctx.request["widgets"]["extra"] = ctx.request["widgets"]["extra"][:2]
        ctx.steps = []
        ctx.step = ctx.steps.append
        return ctx

    async def test_waits_for_pending_and_uses_latest_request(self):
        ctx = self.context()
        whole = request("first-turn")["widgets"]["extra"]
        calls = []

        async def answer(context, tool, args):
            calls.append(tool)
            status = "pending" if len(calls) < 3 else "success"
            if status == "success":
                context.request["widgets"]["extra"] = whole
            return {"backends": [{"name": "Reference backend", "status": status, "widget_count": 0 if status == "pending" else 31}]}

        with mock.patch.object(connections, "call_workspace", answer), mock.patch.object(connections.asyncio, "sleep", new=mock.AsyncMock()):
            await connections.at_start(ctx)
        self.assertEqual(calls, ["manage_backends"] * 3)
        self.assertEqual(ctx.steps, ["Waiting for your data connections to load"])
        self.assertTrue(shelf_of(ctx.run.chat).connections_loaded)
        self.assertEqual(ctx.request["widgets"]["extra"], whole)

    async def test_error_is_reported_without_waiting_and_loaded_mark_is_forgotten(self):
        ctx = self.context()
        data = {"backends": [{"name": "Desk", "status": "error", "widget_count": 0}]}
        with mock.patch.object(connections, "call_workspace", new=mock.AsyncMock(return_value=data)) as call:
            await connections.at_start(ctx)
            await connections.at_start(ctx)
        self.assertEqual(call.await_count, 1)
        self.assertEqual(ctx.steps, [])
        self.assertIn("Failed to load in the user's browser: Desk.", connections.model_text(ctx))
        shelf = shelf_of(ctx.run.chat)
        ctx.run = type("Run", (), {"chat": ctx.run.chat})()
        self.assertIn("Failed to load in the user's browser: Desk.", connections.model_text(ctx))
        shelf.forget_map()
        self.assertFalse(shelf.connections_loaded)
        self.assertEqual(connections.model_text(ctx), "")

    async def test_success_waits_for_request_to_catch_up(self):
        ctx = self.context()
        calls = 0

        async def answer(context, tool, args):
            nonlocal calls
            calls += 1
            if calls == 2:
                context.request["widgets"]["extra"] = request("first-turn")["widgets"]["extra"]
            return {"backends": [{"name": "Desk", "status": "success", "widget_count": 1}]}

        with mock.patch.object(connections, "call_workspace", answer), mock.patch.object(connections.asyncio, "sleep", new=mock.AsyncMock()):
            await connections.at_start(ctx)
        self.assertEqual(calls, 2)
        self.assertEqual(len(ctx.steps), 1)

    async def test_exhausted_wait_is_shared_with_later_runs(self):
        ctx = self.context()
        data = {"backends": [{"name": "Desk", "status": "pending", "widget_count": 0}]}
        with mock.patch.object(connections, "call_workspace", new=mock.AsyncMock(return_value=data)) as call, \
                mock.patch.object(connections.asyncio, "sleep", new=mock.AsyncMock()) as sleep:
            await connections.at_start(ctx)
            prior = call.await_count
            self.assertEqual(shelf_of(ctx.run.chat).connections_waited, 20)
            ctx.run = type("Run", (), {"chat": ctx.run.chat})()
            await connections.at_start(ctx)
        self.assertEqual(call.await_count, prior + 1)
        self.assertEqual(sum(c.args[0] for c in sleep.await_args_list), 20)
        self.assertIn("Still loading in the user's browser", connections.model_text(ctx))

    async def test_refusal_is_not_asked_again_in_the_chat(self):
        ctx = self.context()
        with mock.patch.object(connections, "call_workspace", new=mock.AsyncMock(side_effect=ToolError("refused", "no"))) as call:
            await connections.at_start(ctx)
            ctx.run = type("Run", (), {"chat": ctx.run.chat})()
            await connections.at_start(ctx)
        self.assertEqual(call.await_count, 1)
        self.assertTrue(shelf_of(ctx.run.chat).connections_unavailable)

    async def test_loaded_first_visit_is_asked_once_without_waiting(self):
        ctx = self.context()
        ctx.request = request("on-dashboard")
        ctx.request["widgets"]["extra"] = request("first-turn")["widgets"]["extra"]
        ctx.request["widgets"]["secondary"] = []
        ctx.request["tools"] = request("first-turn")["tools"]
        data = {"backends": [{"name": "Desk", "status": "success", "widget_count": 1}]}
        with mock.patch.object(connections, "call_workspace", new=mock.AsyncMock(return_value=data)) as call:
            await connections.at_start(ctx)
            ctx.run = type("Run", (), {"chat": ctx.run.chat})()
            await connections.at_start(ctx)
        self.assertEqual(call.await_count, 1)
        self.assertEqual(ctx.steps, [])

    async def test_new_pending_state_clears_an_earlier_loaded_mark(self):
        ctx = self.context()
        shelf = shelf_of(ctx.run.chat)
        shelf.connections_loaded = True
        shelf.connections_waited = connections.WAIT_LIMIT
        pending = {"backends": [{"name": "Desk", "status": "pending", "widget_count": 0}]}
        with mock.patch.object(connections, "call_workspace", new=mock.AsyncMock(return_value=pending)) as call:
            await connections.check(ctx, force=True)
            ctx.run = type("Run", (), {"chat": ctx.run.chat})()
            await connections.at_start(ctx)
        self.assertFalse(shelf.connections_loaded)
        self.assertEqual(call.await_count, 2)

    async def test_whole_requests_and_plain_user_cost_no_start_call(self):
        for name in ("first-turn", "on-dashboard", "plain-user-first-turn"):
            with self.subTest(name=name):
                ctx = self.context()
                ctx.request = request(name)
                with mock.patch.object(connections, "call_workspace", new=mock.AsyncMock()) as call:
                    await connections.at_start(ctx)
                self.assertEqual(call.await_count, 0)

