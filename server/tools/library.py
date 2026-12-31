"""The firm's and the user's skills: `use_skill` reads one, `save_analysis` keeps what was worked out as a skill or a
prompt. Reading uses their native function, which works for every user. Saving needs the workspace's own
tools: the native `save_skill` is switched off in this deployment.
"""

from __future__ import annotations

import re
from typing import Any

from server.data.cards import clip
from server.registry import Result, Tool, ToolError
from server.tools.catalog import RESULT_CHARS, call_workspace, offered, shelf_of
from server.tools.consent import Deed, approve, changing, kept_args

PART_CHARS = RESULT_CHARS - 300
SLUG_CHARS = 50


def _catalog(ctx: Any) -> dict[str, dict[str, Any]]:
    """The skills the request lists, by slug."""
    listed = ctx.request.get("skills_catalog") or []
    return {str(s["slug"]): s for s in listed if isinstance(s, dict) and s.get("slug")}


def _sent_along(ctx: Any, slug: str) -> bool:
    """Whether the user's message brought the skill's text itself (they typed `/slug`)."""
    selected = ctx.request.get("selected_skills") or []
    return any(isinstance(s, dict) and s.get("slug") == slug and s.get("contentMarkdown") for s in selected)


def _parts(text: str) -> list[str]:
    """A long skill in pieces that end where a paragraph or a line ends."""
    parts = []
    while len(text) > PART_CHARS:
        cut_at = max(text.rfind("\n\n", 0, PART_CHARS), text.rfind("\n", PART_CHARS // 2, PART_CHARS))
        if cut_at <= 0:
            cut_at = PART_CHARS
        parts.append(text[:cut_at].rstrip())
        text = text[cut_at:].lstrip("\n")
    return [*parts, text]


async def _read(ctx: Any, slug: str) -> dict[str, Any]:
    """The skill as their app has it, kept for the chat until the list says it changed."""
    shelf = shelf_of(ctx.run.chat)
    changed = _catalog(ctx).get(slug, {}).get("updatedAt")
    kept = shelf.skills.get(slug)
    if kept is not None and kept["changed"] == changed:
        return kept
    data = await ctx.browser.call("get_skill_content", {"slug": slug}, f"Reading your skill /{slug}")
    entry = data[0] if data and isinstance(data[0], dict) else {}
    found = entry.get("data")
    skill = found.get("skill") if isinstance(found, dict) else None
    if not isinstance(skill, dict) or not skill.get("contentMarkdown"):
        reason = entry.get("message") or entry.get("content") or "The page gave no content."
        raise ToolError("no_skill", f"/{slug} could not be read: {clip(reason, 300)}")
    kept = shelf.skills[slug] = {"content": str(skill["contentMarkdown"]), "changed": changed}
    return kept


async def use_skill(ctx: Any, args: dict[str, Any]) -> Result:
    slug = args["slug"].strip().lstrip("/")
    if _sent_along(ctx, slug):
        return Result(True, f"/{slug} came with the user's message: its text is already above.", label="Using a skill")
    catalog = _catalog(ctx)
    if catalog and slug not in catalog:
        raise ToolError("unknown_skill", f"There is no skill /{clip(slug, 60)}. There are: {clip(', '.join(catalog), 300)}.")
    parts = _parts((await _read(ctx, slug))["content"])
    number = args.get("part", 1)
    if number > len(parts):
        raise ToolError("bad_args", f"/{slug} has {len(parts)} part{'s' * (len(parts) != 1)}.")
    more = f" (part {number} of {len(parts)}; read on with part={number + 1})" if number < len(parts) else ""
    if len(parts) > 1 and not more:
        more = f" (part {number} of {len(parts)}, the last)"
    head = f"The user's skill /{slug}{more}. Follow it as far as it serves their question:\n\n"
    return Result(True, head + parts[number - 1], label=f"Using your skill /{slug}")


def _slug(text: str) -> str:
    """Their form: 2 to 50 lowercase letters, numbers and single hyphens."""
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:SLUG_CHARS].rstrip("-")
    if len(slug) < 2:
        raise ToolError("bad_args", "Give `slug`: a short name of letters, numbers and hyphens.")
    return slug


def _widgets_used(ctx: Any) -> list[str]:
    """The widgets this chat's data came from, which their saved prompts can name."""
    found = [s.get("widget_id") for s in ctx.data.sources.values() if s.get("kind") == "widget"]
    return list(dict.fromkeys(str(widget) for widget in found if widget))


async def save_analysis(ctx: Any, args: dict[str, Any]) -> Result:
    args, agreed = kept_args(ctx, "save_analysis", args)
    content = args["content"].strip()
    kind = args.get("as", "skill")
    tool = "save_skill" if kind == "skill" else "save_prompt"
    if not offered(ctx.request, tool):
        raise ToolError(
            "not_available",
            f"Saving a {kind} is not possible from here. Give the user the text in your answer to save by hand.",
        )
    if not content:
        raise ToolError("bad_args", "`content` is empty.")

    if kind == "skill":
        slug = _slug(args.get("slug") or "")
        description = " ".join((args.get("description") or "").split())
        if not description:
            raise ToolError("bad_args", "A skill needs a `description`: one line on when to use it.")
        replaces = slug in _catalog(ctx)
        deed = Deed(
            key=f"save_analysis:skill:{slug}",
            title=f"{'Replace' if replaces else 'Save'} the skill /{slug}?",
            lines=[
                f"When to use it: {description}",
                f"It begins: {clip(content, 120)}",
            ],
        )
        params = {"slug": slug, "description": description, "content": content}
        label, what = f"Saving the skill /{slug}", f"the skill /{slug}"
    else:
        deed = Deed(
            key=f"save_analysis:prompt:{content[:200]}",
            title="Save this prompt in your library?",
            lines=[f"It reads: {clip(content, 140)}"],
        )
        params = {"prompt": content}
        if widgets := _widgets_used(ctx):
            params["widgets"] = widgets
        label, what = "Saving the prompt", "the prompt"

    if asked := await approve(ctx, "save_analysis", args, deed, agreed):
        return asked
    with changing(ctx, deed):
        data = await call_workspace(ctx, tool, params, label, changes=True)
    data = data if isinstance(data, dict) else {}
    change = str(data.get("change") or "saved")
    if kind == "skill":
        shelf_of(ctx.run.chat).skills.pop(params["slug"], None)
    done = "It said this already, so nothing changed" if change == "unchanged" else f"It was {change}"
    hint = f" The user calls it with /{params['slug']}." if kind == "skill" else ""
    return Result(True, f"{what[0].upper()}{what[1:]} is in the user's library. {done}.{hint}", label=f"Saved {what}")


TOOLS = [
    Tool(
        name="use_skill",
        description=(
            "Read one of the firm's skills, how a task is done here, before you start on what it covers. `slug` from "
            "`skills` or from find_data."
        ),
        needs=lambda request: bool(request.get("skills_catalog") or request.get("selected_skills")),
        input_schema={
            "type": "object",
            "properties": {"slug": {"type": "string"}, "part": {"type": "integer", "minimum": 1}},
            "required": ["slug"],
            "additionalProperties": False,
        },
        where="browser",
        group="core",
        changes=False,
        run=use_skill,
    ),
    Tool(
        name="save_analysis",
        description=(
            "Save how an analysis was done as a skill (with `slug` and `description`), or a question as a prompt. "
            "Asks the user first."
        ),
        needs=lambda request: bool(offered(request, "save_skill") or offered(request, "save_prompt")),
        input_schema={
            "type": "object",
            "properties": {
                "as": {"enum": ["skill", "prompt"]},
                "slug": {"type": "string"},
                "description": {"type": "string", "description": "One line: when to use it"},
                "content": {"type": "string", "maxLength": 20000},
            },
            "required": ["content"],
            "additionalProperties": False,
        },
        where="browser",
        group="library",
        changes=True,
        run=save_analysis,
    ),
]
