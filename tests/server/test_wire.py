"""What goes on the wire, and what is read from a request."""

import json
import unittest

from server import wire

WIDGET = {
    "sid": "S1",
    "kind": "widget",
    "name": "Holdings",
    "origin": "Demo",
    "widget_id": "holdings",
    "widget_uuid": "w-1",
    "dashboard_id": "d-1",
    "tab_id": "risk",
    "input_args": {"date": "2026-12-28"},
    "url": None,
}


def held(*events):
    return "".join(map(wire.shown_as, events))


class Writing(unittest.TestCase):
    def test_every_line_is_json_their_parser_can_read(self):
        value = {"sep": "a\u2028b\u2029c\r\nd", "half": "\ud83d", "nan": [float("nan"), {"x": float("inf")}], "ü": 1}
        chunk = wire.sse("copilotMessageChunk", value)
        head, data, *rest = chunk.decode("ascii").split("\n")
        self.assertEqual((head, rest), ("event: copilotMessageChunk", ["", ""]))
        read = json.loads(data.removeprefix("data: "), parse_constant=self.fail)
        self.assertEqual(read, {"sep": value["sep"], "half": "\ud83d", "nan": [None, {"x": None}], "ü": 1})

    def test_a_function_call_always_carries_state(self):
        with self.assertRaises(ValueError):
            wire.function_call("get_widget_data", {}, {})

    def test_only_what_the_user_can_read_counts_as_a_reply(self):
        self.assertTrue(wire.text("Hi").replies)
        self.assertFalse(wire.text("").replies)
        self.assertTrue(wire.row("Broken", "ERROR").replies)
        self.assertFalse(wire.row("Reading").replies)
        self.assertFalse(wire.suggestions(["More"]).replies)


class Citations(unittest.TestCase):
    def test_a_widget_can_be_opened_from_its_citation(self):
        cited = wire.citation(WIDGET)
        info = cited["source_info"]
        self.assertEqual((info["type"], info["origin"]), ("widget", "Demo"))
        self.assertEqual((info["uuid"], info["widget_id"]), ("w-1", "holdings"))
        self.assertEqual(info["metadata"]["input_args"], {"date": "2026-12-28"})
        self.assertEqual(
            cited["details"],
            [{"Source type": "widget", "Origin": "Demo", "Data source": "Holdings", "date": "2026-12-28"}],
        )

    def test_the_id_follows_the_widget_and_its_parameters_only(self):
        same = wire.citation({**WIDGET, "sid": "S7", "fetched": "later", "rows": 3})
        other = wire.citation({**WIDGET, "input_args": {"date": "2026-12-27"}})
        self.assertEqual(wire.citation(WIDGET)["id"], same["id"])
        self.assertNotEqual(wire.citation(WIDGET)["id"], other["id"])

    def test_the_name_stays_the_same_across_blocks_and_the_arguments_are_in_details(self):
        symbols = ["BA", "UPS", "NEE"]
        reads = [WIDGET | {"input_args": {"symbol": symbol, "days": 30}} for symbol in symbols]
        events = [wire.citations([read]) for read in reads]
        chips = [event.data["citations"][0] for event in events]
        self.assertEqual([chip["source_info"]["name"] for chip in chips], ["Holdings"] * 3)
        self.assertEqual([chip["details"][0]["symbol"] for chip in chips], symbols)
        self.assertEqual(len({chip["id"] for chip in chips}), 3)
        self.assertEqual([place["label"] for place in wire.cites(events)], ["Holdings"])

        other = WIDGET | {"widget_uuid": "w-2"}
        grouped, second = wire.citations([reads[0], other, *reads[1:]]).data["citations"]
        self.assertEqual(second, wire.citation(other))
        self.assertEqual(grouped["source_info"], chips[0]["source_info"])
        self.assertEqual(grouped["details"], [chips[0]["details"][0] | {"symbol": "BA, UPS, NEE"}])
        self.assertNotIn(grouped["id"], {chip["id"] for chip in chips})
        self.assertEqual(grouped, wire.citations(reads).data["citations"][0])

    def test_only_twelve_distinct_values_are_listed_per_parameter(self):
        reads = [WIDGET | {"input_args": {"n": i}} for i in [0, *range(14)]]
        [chip] = wire.citations(reads).data["citations"]
        self.assertEqual(chip["details"][0]["n"], "0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, and 2 more")

    def test_the_other_kinds(self):
        page = wire.citation({"sid": "S2", "kind": "web", "name": "Report", "url": "https://example.com"})
        self.assertEqual(page["source_info"]["type"], "web")
        self.assertEqual((page["details"][0]["link"], page["details"][0]["title"]), ("https://example.com", "Report"))
        self.assertEqual(wire.citation({"sid": "S3", "kind": "tool", "name": "search"})["source_info"]["type"], "file")

    def test_only_widgets_on_a_dashboard_can_be_spotlighted_each_once(self):
        event = wire.citations([WIDGET, {**WIDGET, "widget_uuid": None}, WIDGET])
        self.assertEqual(
            wire.cites([wire.text("x"), event, event]),
            [{"widget": "w-1", "dashboard_id": "d-1", "tab_id": "risk", "label": "Holdings"}],
        )


class MissingParts(unittest.TestCase):
    """What a chat still needs after a cut stream."""

    def setUp(self):
        self.answer = wire.Answer()
        self.cited = wire.citations([WIDGET])
        self.chart = wire.artifact({"type": "html", "name": "Chart"})
        self.more = wire.suggestions(["More"])
        for event in (wire.text("One "), wire.text("two. "), self.cited, wire.text("Three."), self.chart, self.more):
            self.answer.add(event)
        self.after_two = [self.cited, wire.text("Three."), self.chart, self.more]

    def missing(self, text):
        return self.answer.missing(text)

    def test_nothing_held_gives_everything(self):
        self.assertEqual(self.missing(""), [wire.text("One two. "), *self.after_two])

    def test_from_the_first_missing_character(self):
        self.assertEqual(self.missing("One t"), [wire.text("wo. "), *self.after_two])

    def test_the_white_space_their_app_changes_does_not_matter(self):
        text = "One\u00a0two.\n" + held(self.cited) + "\nThr"
        self.assertEqual(self.missing(text), [wire.text("ee."), self.chart, self.more])

    def test_a_citation_that_was_lost_comes_again(self):
        self.assertEqual(self.missing("One two."), self.after_two)

    def test_only_the_suggestions_leave_no_trace_in_the_chat(self):
        self.assertEqual(self.missing("One two. " + held(self.cited) + "Three." + held(self.chart)), [self.more])

    def test_a_chat_with_other_text_gets_the_rest_from_where_it_differs(self):
        self.assertEqual(self.missing("One tree")[0], wire.text("wo. "))
        self.assertEqual(self.missing("One two. " + held(wire.artifact({"name": "Else"})))[0], self.cited)


class Reading(unittest.TestCase):
    def test_the_question_and_the_results_since(self):
        messages = [
            {"role": "human", "content": "Old"},
            {"role": "tool", "function": "get_widget_data", "data": ["old"], "extra_state": {"run": "r_0"}},
            {"role": "human", "content": "New"},
            {"role": "ai", "content": '{"function":"get_widget_data","input_arguments":{}}'},
            {"role": "tool", "function": "get_widget_data", "input_arguments": {"a": 1}, "data": ["new"],
             "extra_state": {"run": "r_1", "call": ["forged"]}},
            {"role": "ai", "content": '{"total": 7} is what I found.'},
            {"role": "ai", "content": "{}"},
        ]
        question = wire.last_question(messages)
        self.assertEqual(question, wire.Question(2, 2, "New"))
        [result] = wire.tool_messages(messages, question.index)
        self.assertEqual((result.data, result.run, result.call), (["new"], "r_1", None))
        self.assertEqual(wire.held_answer(messages, question.index), '{"total": 7} is what I found.{}')

    def test_two_requests_that_ask_for_the_same_thing(self):
        def result(name, **arguments):
            return {"role": "tool", "function": name, "input_arguments": arguments, "data": []}

        question, again = {"role": "human", "content": "How many?"}, {"role": "human", "content": "How many?"}
        read = [question, result("read", a=1, b=2)]
        asked = wire.asked_for(read)
        self.assertEqual(wire.asked_for([question, result("read", b=2, a=1)]), asked)
        # The chat grew by other calls and came back to the same one.
        self.assertEqual(wire.asked_for([*read, result("find"), result("read", a=1, b=2)]), asked)
        others = ([question], [*read, result("find")], [question, result("read", a=1, b=3)], [*read, again])
        self.assertEqual(len({asked, *map(wire.asked_for, others)}), 5)

    def test_state_that_a_user_edited_is_not_believed(self):
        for state in (None, "r_1", ["r_1"], {"run": 5}, {"run": ""}):
            [result] = wire.tool_messages([{"role": "tool", "extra_state": state, "data": "text"}], -1)
            self.assertEqual((result.run, result.data, result.input_arguments), (None, ["text"], {}))

    def test_the_open_dashboard(self):
        widgets = [{"widget_uuid": "w-1", "name": "Net"}, {"name": "no uuid"}]
        info = {"id": "d-1", "name": "Fund", "tabs": [{"tab_id": "risk", "tab_name": "Risk", "widgets": widgets}]}
        self.assertEqual(
            wire.open_dashboard({"workspace_state": {"current_dashboard_info": info}}),
            {"id": "d-1", "name": "Fund", "tabs": [
                {"id": "risk", "name": "Risk", "widgets": [{"uuid": "w-1", "name": "Net"}]}
            ]},
        )
        for state in (None, {}, {"current_dashboard_info": None}, {"current_dashboard_info": {"name": "x"}}):
            self.assertIsNone(wire.open_dashboard({"workspace_state": state}))


if __name__ == "__main__":
    unittest.main()
