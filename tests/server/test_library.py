"""`use_skill` and `save_analysis` with W1's recorded answers."""

import json
import unittest
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from types import SimpleNamespace

from fake_browser import Rig
from test_loop import call, offered, play, said

from server import memory
from server.registry import Registry
from server.tools import TOOLS, consent
from server.tools.catalog import search, skill_hits
from server.tools.library import PART_CHARS

FIXTURES, ROOT = Path(__file__).parent / "fixtures", Path(__file__).parents[2]
FIRST = json.loads((FIXTURES / "requests" / "first-turn.json").read_text())["body"]
GRANTED = {"confirm": {"granted": True}}


def recorded(name, folder="workspace"):
    return json.loads((FIXTURES / "results" / folder / f"{name}.json").read_text())["data"]


def request(**more):
    body = {key: value for key, value in FIRST.items() if key != "messages"}
    return body | {"workspace_options": body["workspace_options"] | {"show-steps": True}} | more


def skill(content):
    return [{"status": "success", "data": {"skill": {"slug": "read-rows", "contentMarkdown": content}}}]


class Brain:
    def __init__(self):
        self.script, self.results = [], []

    async def __call__(self, ctx):
        await consent.answer(ctx, partial(ctx.tools.run, ctx))  # as the loop begins
        for name, args in self.script.pop(0):
            self.results.append(await ctx.tools.run(ctx, name, args))
        if not ctx.run.asked:
            ctx.text("Done.")


@asynccontextmanager
async def workspace(the_request, *, page=True, **browser):
    brain = Brain()
    async with Rig(brain, tools=Registry(TOOLS)) as rig, rig.browser(request=the_request, **browser) as tab:
        if page:
            await tab.hello()

        async def ask(*calls, question="Go on"):
            brain.script.append(list(calls))
            brain.results = []
            turn = await tab.ask(question)
            return brain.results, turn

        yield SimpleNamespace(ask=ask, rig=rig, tab=tab)


def use(slug="read-rows", **more):
    return ("use_skill", {"slug": slug, **more})


def save(**more):
    args = {"slug": "Weekly limits!", "description": "Check the desk limits", "content": "# Limits\nRead, then sum."}
    return ("save_analysis", args | more)


class UseSkill(unittest.IsolatedAsyncioTestCase):
    async def test_a_skill_is_read_once_and_again_only_when_the_list_says_it_changed(self):
        found = recorded("get_skill_content--found", "native")
        async with workspace(request(), functions={"get_skill_content": found}) as w:
            [first], turn = await w.ask(use("/read-rows"))
            [call] = turn.calls
            self.assertEqual((call["function"], call["input_arguments"]), ("get_skill_content", {"slug": "read-rows"}))
            self.assertIn("Name the largest value first", first.text)

            [again], turn = await w.ask(use())
            self.assertEqual(turn.calls, [])
            self.assertEqual(again.text, first.text)

            newer = [dict(entry, updatedAt="2026-12-30T00:00:00Z") for entry in FIRST["skills_catalog"]]
            w.tab.request = w.tab.request | {"skills_catalog": newer}
            _, turn = await w.ask(use())
            self.assertEqual(len(turn.calls), 1)

    async def test_a_skill_that_came_with_the_message_costs_nothing(self):
        sent = [{"slug": "read-rows", "description": "", "contentMarkdown": "# Read", "source": "forced_slash"}]
        async with workspace(request(selected_skills=sent)) as w:
            [result], turn = await w.ask(use())

        self.assertEqual(turn.calls, [])
        self.assertIn("already above", result.text)

    async def test_an_unknown_skill_is_not_asked_for_and_a_missing_one_says_why(self):
        missing = recorded("get_skill_content--missing", "native")
        async with workspace(request(), functions={"get_skill_content": missing}) as w:
            [unknown, gone], turn = await w.ask(use("zz-nope"), use())

        self.assertEqual(len(turn.calls), 1)
        self.assertIn("There are: read-rows.", unknown.text)
        self.assertIn('not found in user\'s skill library', gone.text)

    async def test_a_long_skill_comes_in_parts(self):
        long = "\n\n".join(f"Step {n}: " + "look again. " * 40 for n in range(30))
        async with workspace(request(), functions={"get_skill_content": skill(long)}) as w:
            [first, second, beyond], turn = await w.ask(use(), use(part=2), use(part=9))

        self.assertEqual(len(turn.calls), 1)
        for part in (first, second):
            self.assertLessEqual(len(part.text), 6000)
            self.assertLessEqual(len(part.text.split("\n\n", 1)[1]), PART_CHARS)
        self.assertIn("part 1 of 3; read on with part=2", first.text)
        self.assertIn("Step 0:", first.text)
        self.assertNotIn("Step 0:", second.text)
        self.assertIn("has 3 parts", beyond.text)


def kit_skills():
    """The skills of the kit as their app lists them in a request."""
    kit = json.loads(next((ROOT / "plugin" / "agent-kit").glob("*/plugin.json")).read_text())
    return [{"slug": one["slug"], "description": one["description"], "source": "plugin"} for one in kit["contributes"]["skills"]]


class TheFirmsSkills(unittest.IsolatedAsyncioTestCase):
    """The model comes to a skill by itself."""

    USE_SKILL = [one for one in TOOLS if one.name == "use_skill"]
    LINE = "`skills` lists how this firm wants certain tasks done."

    @staticmethod
    def block(first):
        return first.partition("<skills>\n")[2].partition("\n</skills>")[0]

    async def test_the_kits_skills_stand_in_the_first_message(self):
        given = {"skills_catalog": kit_skills(), "selected_skills": [{"slug": "mine", "contentMarkdown": "# Mine"}]}
        async with play([{"text": "Hello."}], tools=self.USE_SKILL, request=given) as (model, _, tab):
            await tab.ask("Hi")
            first, system = said(model), model.calls[0].system
        lines = self.block(first).splitlines()
        self.assertEqual([line.partition(":")[0] for line in lines],
                         ["/first-day-tour", "/connect-a-data-source", "/earnings-week-check", "/explain-this-dashboard"])
        self.assertEqual(lines[1], "/connect-a-data-source: Help the user connect a data backend (their prices, positions or risk "
                                   "service) and check that its widgets arrived. Use for 'how do I…")
        for line in lines:
            self.assertLessEqual(len(line.partition(": ")[2]), memory.SKILL_LINE + 1)
        self.assertLess(first.index("<skills>"), first.index("<skills_the_user_chose>"))
        self.assertIn("use_skill", offered(model))
        self.assertIn(self.LINE, system)
        self.assertLess(system.index("Start with what the message brings"), system.index(self.LINE))

    def test_of_many_skills_those_that_fit_come_first(self):
        # As a firm may have them: 39 that all sound alike, and one on the question, the last of the list.
        many = [{"slug": f"desk-report-{n}", "description": f"How the desk writes its report number {n} for the client, step by step."}
                for n in range(39)]
        many.append({"slug": "hedge-a-currency", "description": "Hedge the currency of a position with a forward."})
        told = memory.listed_skills({"skills_catalog": many}, "How do I hedge my yen position?")
        *lines, last = told.splitlines()
        self.assertLessEqual(len(told), memory.LISTED_CHARS)
        self.assertGreater(len(told), memory.LISTED_CHARS - 120)  # the room is used
        self.assertTrue(lines[0].startswith("/hedge-a-currency: "))
        self.assertEqual(lines[1].partition(":")[0], "/desk-report-0")  # the others in their own order
        self.assertEqual(last, f"({40 - len(lines)} more: find_data finds them)")
        self.assertEqual(search(skill_hits({"skills_catalog": many}), "hedge yen")[0].name, "hedge-a-currency")

    def test_what_is_not_listed(self):
        catalog = kit_skills()
        chosen = [{"slug": "earnings-week-check", "contentMarkdown": "# Earnings"}]
        told = memory.listed_skills({"skills_catalog": catalog, "selected_skills": chosen}, "Who reports?")
        self.assertEqual((len(told.splitlines()), "earnings-week-check" in told), (3, False))
        for request_ in ({}, {"skills_catalog": []}, {"skills_catalog": catalog[:1], "selected_skills": catalog[:1]},
                         {"skills_catalog": ["odd", {"description": "no slug"}]}):
            self.assertEqual(memory.listed_skills(request_, "Hi"), "", request_)
        self.assertEqual(memory.listed_skills({"skills_catalog": [{"slug": "bare", "description": None}]}, "Hi"), "/bare")

    async def test_a_number_in_a_description_vouches_for_nothing(self):
        given = {"skills_catalog": [{"slug": "look-ahead", "description": "Reports of the next 4217 days, at 8.75%."}]}
        turns = [{"text": "It is 4,217, or 8.75%."}, {"text": "I do not know."}]
        async with play(turns, tools=self.USE_SKILL, request=given) as (model, _, tab):
            turn = await tab.ask("How much?")
            self.assertIn("match no tool result: “4,217”, “8.75%”. ", said(model))
            self.assertEqual(turn.text, "I do not know.")

    async def test_without_a_skill_nothing_speaks_of_them(self):
        for given, there in (({"skills_catalog": []}, False), ({"selected_skills": [{"slug": "a", "contentMarkdown": "b"}]}, True)):
            given = {"skills_catalog": []} | given
            for fixed in (False, True):
                async with play([{"text": "Hello."}], tools=self.USE_SKILL, fixed=fixed, request=given) as (model, _, tab):
                    await tab.ask("Hi")
                    self.assertNotIn("<skills>", said(model))
                    self.assertEqual("use_skill" in offered(model), there)
                    self.assertEqual("lists how this firm" in model.calls[0].system, there)

    async def test_a_skill_is_read_without_unlocking_anything(self):
        found = recorded("get_skill_content--found", "native")
        turns = [call("use_skill", slug="read-rows"), {"text": "Done."}]
        given = {"skills_catalog": FIRST["skills_catalog"]}
        async with play(turns, tools=self.USE_SKILL, request=given, functions={"get_skill_content": found}) as (model, _, tab):
            await tab.ask("Read the rows")
            [result] = [block for block in model.calls[1].messages[-1]["content"] if block["type"] == "tool_result"]
            self.assertIn("Name the largest value first", result["content"])

    def test_a_long_word_is_cut_too(self):
        self.assertEqual(memory.clip_words("a" * 30, 10), "a" * 9 + "…")
        self.assertEqual(memory.clip_words("one two, three", 10), "one two…")
        self.assertEqual(memory.clip_words("one  two", 7), "one two")


class SaveAnalysis(unittest.IsolatedAsyncioTestCase):
    async def test_a_skill_is_saved_after_the_yes_under_a_name_their_form_allows(self):
        saved = recorded("save_skill--added")
        async with workspace(request(), functions={"execute_agent_tool": saved}, screen=GRANTED) as w:
            [result], turn = await w.ask(save())
            [command] = w.tab.commands

        self.assertEqual(command["args"]["title"], "Save the skill /weekly-limits?")
        self.assertEqual(command["args"]["lines"], [
            "When to use it: Check the desk limits", "It begins: # Limits Read, then sum.",
        ])
        [call] = turn.calls
        self.assertEqual(call["input_arguments"]["tool_name"], "save_skill")
        self.assertEqual(
            call["input_arguments"]["parameters"],
            {"slug": "weekly-limits", "description": "Check the desk limits", "content": "# Limits\nRead, then sum."},
        )
        self.assertIn("/weekly-limits is in the user's library. It was added.", result.text)

    async def test_saving_over_a_skill_says_so_in_the_question_and_the_next_use_reads_it_anew(self):
        async with workspace(
            request(),
            functions={
                "execute_agent_tool": recorded("save_skill--edited"),
                "get_skill_content": skill("# Old"),
            },
            screen=GRANTED,
        ) as w:
            _, turn = await w.ask(use(), save(slug="read-rows"), use())
            [command] = w.tab.commands

        self.assertEqual(command["args"]["title"], "Replace the skill /read-rows?")
        self.assertEqual(
            [call["function"] for call in turn.calls], ["get_skill_content", "execute_agent_tool", "get_skill_content"]
        )

    async def test_a_prompt_takes_the_widgets_the_chat_read(self):
        holdings = recorded("get_widget_data--three-sources", "native")[0]
        async with workspace(
            request(),
            functions={"get_widget_data": [holdings], "execute_agent_tool": recorded("save_prompt--added")},
            screen=GRANTED,
        ) as w:
            await w.ask(("read_data", {"sources": [{"id": "Reference backend/html_table_widget"}]}))
            [result], turn = await w.ask(("save_analysis", {"as": "prompt", "content": "Summarize the holdings"}))
            [command] = w.tab.commands
            self.assertEqual(command["args"]["title"], "Save this prompt in your library?")
            self.assertEqual(command["args"]["lines"], ["It reads: Summarize the holdings"])

        [call] = turn.calls
        self.assertEqual(
            call["input_arguments"]["parameters"],
            {"prompt": "Summarize the holdings", "widgets": ["html_table_widget"]},
        )
        self.assertIn("The prompt is in the user's library", result.text)

    async def test_nothing_is_saved_after_a_no(self):
        no = {"confirm": {"ok": False, "error": {"code": "declined", "message": "No."}}}
        async with workspace(request(), screen=no) as w:
            [result], turn = await w.ask(save())

        self.assertEqual(turn.calls, [])
        self.assertIn("declined", result.text)

    async def test_an_unanswered_question_changes_nothing(self):
        late = {"confirm": {"ok": False, "error": {"code": "consent_timeout", "message": "No answer."}}}
        async with workspace(request(), screen=late) as w:
            [result], turn = await w.ask(save())

        self.assertEqual(turn.calls, [])
        self.assertIn("Ask in your answer whether to go on", result.text)

    async def test_without_their_tools_it_is_not_possible_and_their_switched_off_function_is_not_tried(self):
        async with workspace(request(tools=[]), screen=GRANTED) as w:
            [result], turn = await w.ask(save())

        self.assertEqual((turn.calls, w.tab.commands), ([], []))
        self.assertIn("not possible from here", result.text)

    async def test_a_skill_needs_a_name_and_a_description(self):
        async with workspace(request(), screen=GRANTED) as w:
            [name, description], turn = await w.ask(save(slug="!"), save(description=""))

        self.assertEqual((turn.calls, w.tab.commands), ([], []))
        self.assertIn("Give `slug`", name.text)
        self.assertIn("needs a `description`", description.text)

    def test_it_is_there_only_when_their_app_can_save_one_of_the_two(self):
        [save] = [tool for tool in TOOLS if tool.name == "save_analysis"]
        for names, there in (((), False), (("list_skills",), False), (("save_prompt",), True), (("save_skill",), True)):
            tools = [{"server_id": "workspace", "tool_name": name} for name in names]
            self.assertIs(save.needs({"tools": tools}), there, names)
        self.assertFalse(save.needs({}))


if __name__ == "__main__":
    unittest.main()
