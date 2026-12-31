# Agent Kit: a FINOS Workspace plugin

A table, a chart and a row of headline figures that an agent can fill in the chat and a data backend can
use as widgets, and four skills that walk a user through Workspace. Plugin id `agent-kit`, version 1.2.0,
publisher 49 Agents. No build step, no backend of its own, no network access.

| Widget | Widget type | Chat component | What it draws |
|---|---|---|---|
| Kit table | `kit-table` | `agent-kit/table` | Rows with columns of text, numbers, percents, money and dates. Sortable, with a fixed head. |
| Kit chart | `kit-chart` | `agent-kit/chart` | A line, bar or area chart of up to six series, with values on hover or arrow keys, and a table view. |
| Kit figures | `kit-kpi` | `agent-kit/kpi` | Up to eight headline figures, each with its change. |

All three hand their rows to the agent (`copilotRows`), follow the light and dark themes, and work at any
card size. They are set in Montserrat, the app's own font, which travels in the package
(`agent-kit/1.2.0/fonts/`, SIL Open Font License, see `OFL.txt` there): a plugin frame cannot load the
app's fonts.

Skills: `first-day-tour`, `connect-a-data-source`, `earnings-week-check`, `explain-this-dashboard`. Each
tells an agent which screen and data tools to use, in which order, and what to do without them.

## The data

Each widget takes rows and a short description of how to draw them. In every one:

- a percent is written in percent units: `8.3` means 8.3%;
- a date is `YYYY-MM-DD` (a date and time works too);
- an empty cell is `null`.

Dates are written like the app's own: `Oct 23, 2026`, and `Oct 23` where room is short and the year is the
current one. Never `10/23/26`: outside the United States that order is read differently.

A loss is written with a true minus sign ahead of the currency (`−$31,270`). One chart writes all its
numbers the same way: short (`$333.3K`) once a value reaches six figures, else in full.

The exact schemas are in `agent-kit/1.2.0/plugin.json`: `artifact.data` for the chat components,
`handles[0].definition` for `widgets.json`. Examples of every shape are in `test/fixtures/`.

### Table

```json
{
  "title": "Holdings",
  "columns": [
    { "key": "symbol", "label": "Symbol" },
    { "key": "weight", "label": "Weight", "kind": "percent", "decimals": 1 },
    { "key": "value", "label": "Market value", "kind": "money", "currency": "USD" },
    { "key": "pnl", "label": "Day P&L", "kind": "money", "currency": "USD", "signed": true, "tone": true }
  ],
  "sort": { "key": "weight", "direction": "desc" },
  "rows": [{ "symbol": "NVLQ", "weight": 7.9, "value": 9412300, "pnl": 128400 }]
}
```

Kinds are `text`, `number`, `percent`, `money` and `date`. `signed` shows `+` on gains, and `tone` colors
gains and losses with the theme's green and red. Without `columns`, every key of the rows becomes a
column and its kind is read from the values. A chat component takes up to 500 rows.

A table never shows half a column. When the columns do not fit, long words get less room first (the whole
text is on hover), then whole columns are left out from the right; a button in the head says how many
(`+4`), and one press shows them. So put the columns that carry the meaning right after the one that names
the row. In a chat card, about 340 px wide, give at most 5.

| Option | What it does |
|---|---|
| `keep: true` on a column | This column is the last to be left out: the status of a limit, the action of a trade. |
| `tones` on a column | Colors words: `{"breach": "bad", "near": "warn", "ok": "good"}`. |
| `mark` on the table | Names a true/false value in each row: rows where it is true stand out and are brought into sight. |

### Chart

```json
{
  "type": "line",
  "x": "date",
  "series": [{ "column": "fund", "name": "Fund" }, { "column": "benchmark", "name": "Benchmark" }],
  "y_label": "Index",
  "rows": [{ "date": "2026-12-29", "fund": 103.8, "benchmark": 101.3 }]
}
```

`type` is `line`, `bar` or `area`. `kind` (`number`, `percent`, `money`), `currency` and `decimals` say how
to write the values; `x_label` and `y_label` name the axes. There is one value axis, so put one unit in one
chart. A chat component takes up to 1000 rows.

`horizontal: true` lays bars on their side: the names in full down the left, gains and losses to both sides
of zero. A bar chart does this by itself when a name would not fit under its bar; `false` keeps the bars
upright.

### Figures

```json
{
  "title": "Today",
  "currency": "USD",
  "rows": [
    { "label": "Net asset value", "value": 118942600, "kind": "money", "change": 0.34 },
    { "label": "Day P&L", "value": -843000, "kind": "money", "signed": true, "tone": true },
    { "label": "Gross exposure", "value": 163.4, "kind": "percent", "change": 2.1,
      "change_kind": "number", "good": "down", "note": "points this week" }
  ]
}
```

On a figure row, `signed` shows a plus on gains and `tone` colors gains green and losses red; zero and values that round to zero stay plain.

`change` is in percent unless `change_kind` says `number` or `money`. `good` says which direction is good
news (`up` unless said) and colors the change. `kind`, `currency`, `decimals`, `change_kind` and `good`
may be set once for all figures.

The figures stand in equal rows: 8 as 4 + 4, never as 5 + 3. When the card is short they tighten, in four
steps, instead of being cut. A chat card holds 4 figures. It still shows 5 or 6, without their notes; past
that it scrolls.

### The height of a chat card

Workspace's chat gives a plugin card its height by its kind, 25 px for each row of `grid.h`, at least 200 and
at most 600: 300 px for every table, whatever it holds. A widget cannot ask for another height; there is no
message for it. So in the chat the rows of a table open up, to 42 px at most, until they fill the card, and
what is left over in a card with little in it stands above and below. On a dashboard, where the reader sets
the height, rows keep their own.

## Use the widgets in a data backend

Let the endpoint return the rows as a plain JSON list, so that an agent can read them without drawing
anything, and put the rest in `widgets.json` under `data["<widget type>"]`:

```json
"nav_history": {
  "name": "Fund against its benchmark",
  "type": "kit-chart",
  "endpoint": "nav_history",
  "data": {
    "kit-chart": {
      "type": "line",
      "x": "date",
      "series": [{ "column": "fund", "name": "Fund" }, { "column": "benchmark", "name": "Benchmark" }]
    }
  }
}
```

- The same keys as above, without `rows`. Workspace drops a key that is not in the schema of the
  installed version and reports it. A dashboard keeps the definition it was made with, so options that came
  with a new version reach a dashboard only when it is made again after the version was approved.
- Everything in that part is optional. A chart without it draws the first date or text column against the
  number columns.
- For figures, `label`, `value` and `change` there name the columns, if they are called something else.
- `raw` is not needed: the endpoint already returns the rows.

## Check and test

Run `node --test plugin/test/*.test.mjs` for the package checks that do not need a browser.

```sh
plugin/check.sh            # FINOS Workspace's own validator, offline, in a throwaway container
plugin/check.sh --write    # after changing a file of the package: write the new checksum, then check
node tests/page/plugin.test.mjs
```

`check.sh` uses the image `finos/workspace-backend:latest`; name another in `WORKSPACE_IMAGE`.

The test needs Node 22.18 or newer, Chrome and Playwright (`PLAYWRIGHT_FROM` names a folder whose
`node_modules` holds it, if the folder you run from does not). It runs the widgets in `test/host.html` with a
stand-in model, at dashboard and chat card sizes. With `WORKSPACE_SOURCE` set to a checkout of FINOS
Workspace it also runs them in Workspace's own sealed plugin frame and checks their data with Workspace's
own code; without it those checks are skipped. Screenshots, dark and light, go to `OA_SHOTS`, or else to
`tests/page/out/shots/`.

The test has five parts: `^the package`, `^host.html`, `^chat card`, `^the demo's widgets` and
`^Workspace's sealed frame`. To run one alone, which keeps a run short on a slow machine:
`node --test --test-name-pattern="^chat card " tests/page/plugin.test.mjs`.

To look at the widgets yourself, serve this `plugin/` folder with any static server and open
`test/host.html` (`?mode=light`, `?w=360&h=240`).

`?set=demo&w=710` shows every Agent Kit widget of the demo fund with its real definition and rows, at the
width of a dashboard (350, 710 or 1400). They are in `test/fixtures/demo.json`; `test/demo_fixtures.py`
writes them again after a change to `demo/` (the command is at the top of that file).

## Install

Copy `plugin/agent-kit` into Workspace's plugins folder (`widget-plugins` beside its compose files, unless
`WORKSPACE_PLUGINS_DIR` names another), so that the package is at `<plugins folder>/agent-kit/1.2.0/`.
Then, on the host, with the name of your API container:

```sh
docker exec <api container> python -m scripts.plugin_check /opt/widget-plugins/agent-kit/1.2.0
docker exec <api container> python -m scripts.workspace_admin plugin rescan
docker exec <api container> python -m scripts.workspace_admin plugin approve agent-kit 1.2.0 --acknowledge
docker exec <api container> python -m scripts.workspace_admin plugin enable agent-kit --all
```

Last, give it to the roles that should see it, administrators included, in the app: `/admin` > "Roles and
Access" > "Edit permissions", choose the role, open "Widget plugins", tick "All widgets of this plugin"
under Agent Kit, then "Save changes" and "Yes, Continue".

To read the review before you accept it, run `approve` without `--acknowledge`: it lists what the version
adds (the widgets and their chat components, for each the permissions to read its own data and to hand its
rows to the agent, the four skills and the code), approves nothing and says so. If you installed the agent
of this repository, `install/check.sh` writes out the `rescan`, `approve` and `enable` commands still to run,
with your container's name filled in.

A version that was approved cannot be changed: a new release is a new folder with a new version number.
Approving it retires the version before. That the plugin is enabled, and the grants to roles, carry over.

## For a list of community plugins

One table row that describes the kit (columns: `Plugin`, `What it adds and where to find it`). Put the
address of this repository's `plugin/agent-kit` folder in place of `<address>`.

```markdown
| **Agent Kit** | A sortable table, line, bar and area charts and headline figures that an agent fills in the chat or a backend uses as widgets, with four skills that walk a user through Workspace: a first-day tour, connecting data, an earnings week check and explaining a dashboard. <address> |
```
