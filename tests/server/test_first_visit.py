"""A first visit, from the browser's first request through the scripted model's answer."""

import json
import unittest
from unittest.mock import patch

from server.tools import TOOLS, connections
from test_loop import call, play, results
from test_reads import BACKEND, answers, echo, recorded, rows


def request():
    body = recorded("on-dashboard")
    # Use the complete first-turn tools and catalog, cut to the two recorded built-ins as on a first visit.
    body["widgets"]["extra"] = [widget for widget in body["widgets"]["extra"] if widget["origin"] == "Workspace"][:2]
    body["widgets"]["secondary"] = []
    body["workspace_options"] = {"show-steps": True}
    return body


def wrapped(data):
    return [{"items": [{"content": json.dumps({"ok": True, "data": data})}]}]


class FirstVisit(unittest.IsolatedAsyncioTestCase):
    async def test_wait_then_find_and_read_all_seven_dashboard_widgets(self):
        body = request()
        whole = recorded("first-turn")["widgets"]["extra"]
        widgets = [w for tab in body["workspace_state"]["current_dashboard_info"]["tabs"] for w in tab["widgets"]]
        refs = [f"widget:{w['widget_uuid'][:8]}" for w in widgets]
        numbers = {w["widget_uuid"]: n for n, w in enumerate(widgets)}
        model_call_counts = []
        states = iter(["pending", "pending", "success"])

        def answer(arguments):
            tool = arguments["tool_name"]
            if tool == "manage_backends":
                model_call_counts.append(len(model.calls))
                status = next(states)
                if status == "success":
                    tab.request["widgets"]["extra"] = whole
                return wrapped({"backends": [{"name": BACKEND, "status": status,
                                              "widget_count": 0 if status == "pending" else 31}]})
            self.assertEqual(tool, "read_widget")
            n = numbers[arguments["parameters"]["widget_uuid"]]
            return wrapped({"widget": {"origin": BACKEND, "widget_id": f"test-{n}", "name": widgets[n]["name"],
                                        "params": [], "data_args": {}, "data": [{"number": n}] if n < 3 else None}})

        turns = [call("find_data", query="html table"), call("read_data", sources=[{"id": ref} for ref in refs]),
                 {"text": "Finished."}]
        with patch.object(connections, "FIRST_WAIT", 0.01), patch.object(connections, "NEXT_WAIT", 0.01):
            async with play(turns, tools=TOOLS, request=body,
                            functions={"execute_agent_tool": answer, "get_widget_data": echo}) as (model, _, tab):
                turn = await tab.ask("Read the dashboard")
        self.assertEqual(model_call_counts, [0, 0, 0])
        self.assertEqual([m for _, m in turn.rows].count("Waiting for your data connections to load"), 1)
        self.assertIn(f"{BACKEND}/html_table_widget", results(model, 1)[0])
        self.assertEqual(results(model, 2)[0].count("table t"), 7)
        self.assertNotIn("limit", results(model, 2)[0].lower())
        self.assertEqual([c["function"] for c in turn.calls], ["execute_agent_tool"] * 10 + ["get_widget_data"])
        self.assertEqual([c["input_arguments"]["tool_name"] for c in turn.calls[:-1]],
                         ["manage_backends"] * 3 + ["read_widget"] * 7)
        self.assertEqual([s["id"] for s in turn.calls[-1]["input_arguments"]["data_sources"]],
                         ["test-3", "test-4", "test-5", "test-6"])

    async def test_missing_widget_is_retried_after_connections_load(self):
        body = request()
        body["widgets"]["extra"] = recorded("first-turn")["widgets"]["extra"]
        entry = json.loads(answers("workspace", "get_widget_data--unknown-widget")[0]["items"][0]["content"])["data"][0]
        data = iter([[entry], [rows({"answer": 42})]])
        states = iter(["success", "pending", "success"])

        def answer(arguments):
            if arguments["tool_name"] == "read_widget":
                return wrapped({"widget": {"origin": BACKEND, "widget_id": "param_dependent_dropdown",
                                            "name": "Dependent dropdowns", "params": [], "data_args": {}}})
            self.assertEqual(arguments["tool_name"], "manage_backends")
            status = next(states)
            return wrapped({"backends": [{"name": BACKEND, "status": status,
                                          "widget_count": 0 if status == "pending" else 31}]})

        turns = [call("read_data", sources=[{"id": "widget:2b97d38d"}]), {"text": "Finished."}]
        with patch.object(connections, "FIRST_WAIT", 0.01), patch.object(connections, "NEXT_WAIT", 0.01):
            async with play(turns, tools=TOOLS, request=body,
                            functions={"execute_agent_tool": answer, "get_widget_data": lambda _: next(data)}) as (model, rig, tab):
                turn = await tab.ask("Read this widget")
                notices = [e for e in rig.last_run().events if e["type"] == "notice"]
        self.assertIn("42", results(model, 1)[0])
        self.assertNotIn("Widget with id", results(model, 1)[0] + turn.text + json.dumps(notices))
        self.assertEqual([c["function"] for c in turn.calls],
                         ["execute_agent_tool", "execute_agent_tool", "get_widget_data", "execute_agent_tool",
                          "execute_agent_tool", "get_widget_data"])

