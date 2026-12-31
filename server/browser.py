"""The round trip through the user's browser.

Only the browser can read a widget or change the workspace: it holds the user's rights. A call ends the open
response as a `copilotFunctionCall`; the result comes with their next request. `Browser` is what tools see of
that: one call, one awaited answer. Calls of several tools at once go out one after the other.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from server import wire
from server.registry import ToolError
from server.runs import CallLost, NoRoundTripLeft

if TYPE_CHECKING:
    from server.runs import Run

# What their app runs for an agent (`frontend/src/lib/utils/ai.ts`). It fails on any other name.
FUNCTIONS = frozenset(
    {
        "get_widget_data",
        "get_params_options",
        "add_widget_to_dashboard",
        "add_generative_widget",
        "update_widget_in_dashboard",
        "execute_agent_tool",
        "manage_navigation_bar",
        "get_skill_content",
        "save_skill",
    }
)


class Browser:
    def __init__(self, run: Run, step: Callable[[str], Any], changes: bool = False) -> None:
        self._run = run
        self._step = step
        self._changes = changes

    async def call(
        self, function: str, input_arguments: dict[str, Any], label: str | None = None, *, changes: bool | None = None
    ) -> list[Any]:
        """Runs one of their functions and returns the `data` of its result, a list, as their app sent it.

        `label` becomes the step row. `changes` says that the call changes the workspace (default: what the
        tool declares); such a call is never sent twice when its answer got lost.
        """
        if function not in FUNCTIONS:
            raise ValueError(f"their app runs no function called {function}")
        if label:
            self._step(label)
        kept = self._left_over(function, input_arguments)
        if kept is not None:
            return kept
        try:
            return await self._run.call_browser(
                function, input_arguments, changes=self._changes if changes is None else changes
            )
        except NoRoundTripLeft:
            limit = self._run.limits.round_trips
            raise ToolError(
                "round_trips", f"The browser was asked {limit} times for this question, which is the limit. "
                "Answer with what you have."
            ) from None
        except CallLost:
            raise ToolError(
                "outcome_unknown", "The page was reloaded while this was being done, so it may or may not have "
                "happened. Look at the workspace before you try again."
            ) from None

    async def workspace(
        self, tool: str, params: dict[str, Any] | None = None, label: str | None = None, *, changes: bool | None = None
    ) -> Any:
        """Runs one of the workspace's own tools and returns its `data`. Raises ToolError when it failed."""
        arguments = {"server_id": wire.WORKSPACE_SERVER, "tool_name": tool, "parameters": params or {}}
        return workspace_result(tool, await self.call("execute_agent_tool", arguments, label, changes=changes))

    def _left_over(self, function: str, input_arguments: dict[str, Any]) -> list[Any] | None:
        """A result that is already in the chat because an earlier run fetched it and the server restarted."""
        for index, message in enumerate(self._run.leftovers):
            if message.function == function and message.input_arguments == input_arguments:
                return self._run.leftovers.pop(index).data
        return None


def workspace_result(tool: str, data: list[Any]) -> Any:
    """Unwraps the answer of a workspace tool: `[{"items":[{"content":"{\\"ok\\":…,\\"data\\":…}"}]}]`.

    A failure can stand at three depths: in place of the items, as `ok: false`, and as an `error_type` inside
    the data of an answer that says `ok: true`.
    """
    entry = data[0] if data else None
    if (failure := _failure(entry)) is not None:
        raise failure
    items = entry.get("items") if isinstance(entry, dict) else None
    content = items[0].get("content") if isinstance(items, list) and items and isinstance(items[0], dict) else None
    try:
        answer = json.loads(content) if isinstance(content, str) else content
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        raise ToolError("no_result", f"{tool} gave no readable answer.")
    if (failure := _failure(answer)) is not None:
        raise failure
    if not answer.get("ok"):
        error = answer.get("error")
        error = error if isinstance(error, dict) else {}
        message = error.get("message") or answer.get("message") or f"{tool} failed."
        raise ToolError(str(error.get("code") or "failed"), str(message))
    result = answer.get("data")
    for part in result if isinstance(result, list) else [result]:
        if (failure := _failure(part)) is not None:
            raise failure
    return result


def _failure(value: Any) -> ToolError | None:
    if isinstance(value, dict) and value.get("error_type"):
        return ToolError(str(value["error_type"]), str(value.get("content") or "The workspace gave no reason."))
    return None
