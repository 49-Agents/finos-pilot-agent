// Where the widget of a source stands, when neither the answer nor the server has said: the agent can read
// a widget that is on no open dashboard. Their app's own list of the user's dashboards knows.

import { memory } from "../core/memory.js";
import { here } from "../core/router.js";
import { app } from "../core/selectors.js";

const LONGEST_MS = 5000;

/** What was asked, in the words of the widget: does it show the same? A source of Shell's filings is not the
    widget that shows Tesla's. What the widget does not name cannot be compared, so it counts as different. */
function showsTheSame(widget, asked) {
  const plain = (value) => JSON.stringify(Array.isArray(value) ? value.map(String).sort() : String(value));
  return Object.entries(asked ?? {}).every(([name, value]) => {
    if (value === null || value === undefined || value === "") return true;
    const shown = widget.storage?.params?.[name] ?? widget.params?.find?.((each) => each.paramName === name)?.value;
    return shown !== undefined && shown !== null && plain(shown) === plain(value);
  });
}

/** { widget, dashboard_id, tab_id, label } of a widget that shows what the source says, the open dashboard
    first; null when none does or their app does not tell. */
export async function homeOf(source) {
  const api = app.api(memory.get("relay")?.relay);
  if (!api || !source?.widget_id) return null;
  try {
    const answer = await fetch(api + app.dashboards, {
      credentials: "include", headers: { [app.clientHeader]: app.client }, signal: AbortSignal.timeout(LONGEST_MS),
    });
    if (!answer.ok) return null;
    const homes = Object.values(await answer.json()).flatMap((group) => Object.entries(group ?? {}))
      .flatMap(([id, dashboard]) => (dashboard?.content?.data?.widgets ?? [])
        .filter((widget) => widget.widgetId === source.widget_id && widget.sourceName === source.origin
          && showsTheSame(widget, source.metadata?.input_args))
        .map((widget) => ({ widget: widget.id, dashboard_id: id, tab_id: widget.innerTab || undefined, label: widget.name })));
    const open = here().dashboard_id;
    return homes.find((home) => home.dashboard_id === open) ?? homes[0] ?? null;
  } catch { return null; }
}
