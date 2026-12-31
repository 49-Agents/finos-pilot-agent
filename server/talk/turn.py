"""`plan`, `ask_user` and `more_tools`: the model steers its own work."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from server.answer import new_block
from server.registry import Result, Tool, ToolError
from server.toolspec import CHANGES_OFF, CORE, MORE_TOOLS, UNLOCKABLE, available, usable

if TYPE_CHECKING:
    from server.context import Context

PLAN_STATES = ("todo", "doing", "done", "skipped")


async def plan(ctx: Context, args: dict[str, Any]) -> Result:
    previous = ctx.run.plan
    if "steps" in args:
        items = [
            {"n": number, "text": item["text"], "state": item.get("state", "todo")}
            for number, item in enumerate(args["steps"], 1)
        ]
    elif "now" not in args:
        raise ToolError("bad_args", "Give `steps` or `now`.")
    elif not previous:
        raise ToolError("bad_args", "There is no plan yet: give `steps`.")
    else:
        # Earlier plan events in the record keep the state they went out with.
        items = [item.copy() for item in previous]

    now = int(args["now"]) if "now" in args else None
    if now is not None:
        if now > len(items):
            raise ToolError("bad_args", f"The plan has {len(items)} steps.")
        for item in items:
            if item["n"] < now and item["state"] != "skipped":
                item["state"] = "done"
            elif item["n"] == now:
                item["state"] = "doing"
            elif item["state"] == "doing":
                item["state"] = "todo"

    ctx.plan(items, now=now)
    if items != previous:
        details = {str(item["n"]): f"{item['text']} ({item['state']})" for item in items}
        doing = next((item for item in items if item["state"] == "doing"), None)
        if not previous and now is None:
            ctx.step(f"Plan: {len(items)} step{'s' * (len(items) != 1)}", details)
        elif doing is not None:
            ctx.step(f"Step {doing['n']} of {len(items)}: {doing['text']}", details)
    return Result(True, "The user sees the plan. Go on.")


async def ask_user(ctx: Context, args: dict[str, Any]) -> Result:
    options = [option.strip() for option in args["options"] if option.strip()]
    if len(set(options)) < 2:
        raise ToolError("bad_args", "Give at least two different options.")
    ctx.ask(new_block(ctx) + args["question"].strip(), list(dict.fromkeys(options)))
    return Result(True, "Asked. The answer comes as the user's next message.")


async def more_tools(ctx: Context, args: dict[str, Any]) -> Result:
    """The loop adds the group to the list once this has said yes."""
    group = args["group"]
    names = [tool.name for tool in usable(ctx, group)]
    if names:
        return Result(True, f"You can use now: {', '.join(names)}.")
    if any(available(ctx, tool) for tool in ctx.tools.group(group)):
        raise ToolError("off", CHANGES_OFF)
    raise ToolError("none", f'There are no "{group}" tools for this user. Go on without them.')


TOOLS = [
    Tool(
        name="plan",
        description=(
            "Show the user your plan, for a question with several parts or work of three or more steps: `steps`, once, "
            "beside your first read. Later, beside another call: `now`, the number of the step you begin; `steps` "
            "again only when the plan changes."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "steps": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 8,
                    "items": {
                        "type": "object",
                        "properties": {
                            "text": {"type": "string", "maxLength": 80},
                            "state": {"enum": list(PLAN_STATES)},
                        },
                        "required": ["text"],
                        "additionalProperties": False,
                    },
                },
                "now": {"type": "integer", "minimum": 1, "maximum": 8},
            },
            "additionalProperties": False,
        },
        where="server",
        group=CORE,
        changes=False,
        run=plan,
    ),
    Tool(
        name="ask_user",
        description=(
            "Ask which reading the user means: one short question with 2 to 4 answers to press, and stop. For a "
            "question whose key word fits several things in the data, each with another answer. The reply comes as "
            "the next message."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "question": {"type": "string", "minLength": 1, "maxLength": 300},
                "options": {
                    "type": "array",
                    "minItems": 2,
                    "maxItems": 4,
                    "items": {"type": "string", "minLength": 1, "maxLength": 80},
                },
            },
            "required": ["question", "options"],
            "additionalProperties": False,
        },
        where="server",
        group=CORE,
        changes=False,
        run=ask_user,
    ),
    Tool(
        name=MORE_TOOLS,
        description="Unlock more tools.",  # `Offer` adds the groups there are
        input_schema={
            "type": "object",
            "properties": {"group": {"enum": list(UNLOCKABLE)}},
            "required": ["group"],
            "additionalProperties": False,
        },
        where="server",
        group=CORE,
        changes=False,
        run=more_tools,
    ),
]
