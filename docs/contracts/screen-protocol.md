# Screen protocol

This document describes messages between the 49 Pilot page script and the agent server.
The machine-readable tool names, schemas and defaults are in [page/tools.json](../../page/tools.json).
Server routes and runs are described in [agent-server.md](agent-server.md).

## 1. Transport

The server sends `screenCommand` and `screenState` events in the `/v1/query` answer stream.
Workspace's app ignores event names it does not recognize (observed with 0.1.0).
The page reads a copy of the response to a query that Workspace's app sent through its signed-in relay.
A `screenCommand` asks the page to act and return one result. A `screenState` supplies facts and needs no result.

The page sends JSON messages through the same relay, at
`<API>/app/custom-copilot/<agent id>/relay?target=<address>`. The relay adds signed identity headers.
A command's `reply_path`, normally `/v1/screen`, is resolved against the stream's target. If it points to
another origin or outside `agent_base`, the page uses the query's sibling `screen` address instead.
Messages without a command use that sibling address. The body has type `result`, `hello` or `event`.
The page uses `x-trace-id` for the chat of the stream it answers, or the last chat asked in this tab.
Before the first question in a new browser there may be no chat id.

The page accepts commands only from a query stream whose target matches its configured `agent_base`.
An empty `agent_base` accepts the agent chosen by the user. It drops commands with another major version,
a missing or previously seen id, or a foreign agent, and counts them in `hello.dropped`. Commands run
one at a time in arrival order. Their timeout starts on arrival, including time spent in the queue.
A command whose time expires while waiting returns `timeout` without running. The server waits for
`timeout_ms` plus 3,000 ms; this is a wait limit, not a guarantee of delivery.

On phones and at widths below 768 px the layout is `phone`. Only `where` runs there; other commands return
`unsupported`, and the server does not offer screen tools. Live answer text still works (section 2a).

### Dashboards and tabs

The agent's `open` command navigates pages, dashboards and tabs in the answer stream. It can point and
report the resulting page in the same answer. Workspace's `navigate_workspace` is a
`copilotFunctionCall`: it ends the stream and starts another request with the conversation
(observed with 0.1.0). When `screen_open` is unavailable, the server may offer `go_to`, which calls
`navigate_workspace`, for dashboard and tab navigation. Dashboard, tab and widget ids come from `workspace_state` or
`get_workspace_snapshot`.

## 2. Envelopes

### `screenCommand` (server to page)

```json
{ "v": 1, "id": "c_example", "run": "r_example", "name": "point",
  "args": { "target": "widget:example", "note": "Net exposure by sector" },
  "reply_path": "/v1/screen", "timeout_ms": 10000 }
```

`v` is the major protocol version. `id` identifies the command and is repeated in its result.
`run` identifies the server run. `name` is the command name in section 4, and `args` holds its arguments.
The tool defaults for `timeout_ms` are in `page/tools.json`; the page uses 8,000 ms if the envelope
has no positive timeout. `reply_path` selects the result address subject to the restriction in section 1.

### Result (page to server)

```json
{ "type": "result", "v": 1, "id": "c_example", "run": "r_example", "ok": true,
  "data": { "pointed_at": "Net exposure by sector", "kind": "widget" },
  "page": { "path": "/app/example?tab=risk", "name": "dashboard", "dashboard_id": "example", "tab_id": "risk", "chat": "here" },
  "took_ms": 640 }
```

A failed result has `ok: false` and an `error` with `code`, `message` and sometimes `candidates`.
Section 6 lists the errors. The `page` block describes the current page; `chat` is `here` or `left`
when there is no chat panel. When a result with data exceeds 6,000 serialized characters, the page shortens the data and sets
`data.cut`. If delivery fails it retries once after 700 ms.

A dashboard's `tab_id` is present only when known. When the URL has no tab id, the page can match the
open tab's name to exactly one tab in the map. Otherwise the id is omitted.

### `screenState` (server to page, no answer)

```json
{ "v": 1, "run": "r_example", "kind": "map",
  "data": { "dashboards": [{ "id": "example", "name": "Fund overview",
    "tabs": [{ "id": "risk", "name": "Risk",
      "widgets": [{ "uuid": "example", "name": "Net exposure by sector" }] }] }] } }
```

| `kind` | `data` and use |
|---|---|
| `map` | Dashboards, tabs and widgets known to the server. The page merges dashboards by id and uses them to find widgets and citations across tabs and dashboards. The server sends known changes before commands and when it learns more during the stream. |
| `cites` | Citations containing `widget`, `dashboard_id`, `tab_id` and `label`. A citation click can spotlight the widget, including on another tab or dashboard. For a widget the server read without knowing where it stands, the page looks it up in Workspace's own list of the user's dashboards. |
| `run` | Progress with `state` (`running`, `done`, `stopped` or `failed`), `label`, `step`, `of` and optionally `moved`. The pill displays progress. `moved: true` means another stream took over the run. An ended state or `moved` also helps the page recognize an interrupted answer. |

The page ignores unknown kinds. The server sends a `run` state as the stream starts, on progress
changes, and at the end of a finished run. When another request takes over, it sends `moved: true` on
the old stream.

### Page messages without a command

```json
{ "type": "hello", "v": 1, "protocol": "1.0", "build": "example",
  "page": { "path": "/app/connections", "name": "connections", "chat": "here" },
  "viewport": { "w": 1500, "h": 950, "dpr": 1 }, "theme": "dark", "layout": "desktop",
  "box": "open", "reduced_motion": false, "live_text": true,
  "selfcheck": { "ok": true, "failed": [] }, "tour": null, "dropped": 0 }
```

`hello` describes the page and its capabilities. Section 5a describes when it is sent.
`selfcheck.failed` contains selector names from `page/core/selectors.js`. The server excludes a tool
if its `needs` includes a failed selector and tells the model which selectors failed. `layout` is `desktop` or `phone`; `live_text` says whether
the page displays answer text as it arrives. The reply lists the newest live or undelivered run in
each chat of this user, with the named chat first.

An event has `type: "event"`, `v`, `run`, `name` and `data`. Events include:

- `tour_ended`: `finished`, `at_step` and `of`.
- `consent`: command `id` and `granted`.
- `stop`: `chat`; `run` can be null when the page has not yet learned it. The server then stops the
  live run of that chat, if any.
- `cite_shown`: `widget`.

## 2a. The answer while it is written

Workspace's chat draws collected answer text as a finished message (observed with 0.1.0). When
`live_text` is true, the page displays incoming `copilotMessageChunk` text in the chat's message
list as it arrives. Citations and artifacts keep their stream order. Workspace draws widgets; the page
reserves their space until Workspace's message appears. When a status update, function call, stream
end or Stop makes Workspace draw its message, the page replaces its own display with that message.
The display works in docked, floating and full-screen chat, including phones. It collects text while
chat is closed and shows it on return. On reload, the page keeps the text until the resumed stream
catches up, or removes it if there is no run to resume.

Text is available for selection and copying as it arrives. The page uses a word-by-word colour
entrance and honors reduced motion. It supports headings, paragraphs, bold, italics, inline code, links,
lists, tables, quotes and fenced code. Other markup is shown as plain text until Workspace's message
replaces it. Once the answer is shown, the page follows content below it at up to 0.3 px per ms; user
scrolling interrupts this. With reduced motion, it moves to the end at once. The page preserves table column positions and avoids showing empty list
markers or rows before their text.

A stream that showed a `run` state, ends normally without a final `copilotFunctionCall` and has neither an
ended state nor `moved` is treated as interrupted. The page marks the run failed and displays
“The answer broke off here. Ask again.” below the answer, including after reload while that answer is
last in its chat. It does not add the line when Workspace already shows an error.

When `live_text` is true the server normally keeps answer text in one message. It closes a completed
answer with a hidden `copilotStatusUpdate` before work such as follow-up generation, and cuts behind
an artifact when its producing call has finished. When live text is unavailable, the server can cut
long text into messages as described in [agent-server.md](agent-server.md). Page capabilities are
kept per user and chat for 30 minutes after the last page message. Tabs showing the same chat share
that capability record, including when one browser has the page script and another does not.

## 3. Targets

A command acting on an element takes a string `target`:

| Form | Example | Meaning |
|---|---|---|
| Widget | `widget:example` | A widget card identified by `data-widget-id`. The page uses the map or citation location to navigate to it; otherwise it searches tabs of the open dashboard. |
| Ref | `e12` | An element listed by `read`. Refs expire at the next read or page change. |
| Named place | `@sidebar.connections` | A place from `page/core/selectors.js`; `places` in `page/tools.json` lists the names. |
| Role and label | `button:Add data` | A visible control or text. Roles are `button`, `link`, `tab`, `field`, `menu`, `option`, `heading` and `text`. |
| Label | `Add data` | A visible control, widget or text. Exact matches rank before prefix and substring matches. |

Secrets and file fields cannot be used as targets for an action. The chat and the agent's elements
cannot be pressed or filled. Equal matches return `ambiguous` with up to 5 candidates and refs.
A floating chat box moves aside if it covers a target; the result can report `box_moved`.

## 4. Commands

The levels are `look` for reading, `guide` for navigation and visual guidance, and `act` for operating
controls. The page determines whether an action needs consent (section 5). The precise schemas and
timeouts are in `page/tools.json`.

| Command | Level | Arguments and result |
|---|---|---|
| `read` | look | `detail` is `summary` or `full`; optional `target` limits the area and `query` filters controls. Summary returns `title`, `headings`, `widgets`, `places`, `counts` and an open `dialog` or `menu` when present. Widget entries include `uuid`, `name`, `state` (`ok`, `loading`, `error` or `empty`) and `visible`. Full adds `text` (up to 3,000 characters) and up to 120 `controls` as `[ref, role, label, state?]`. Secret fields have hidden values. |
| `open` | guide | Opens a named `page`, same-site `path`, or `dashboard_id` with optional `tab_id`; a tab alone uses the open dashboard. Returns `path`, `name` and `changed`. Named pages are `apps`, `connections`, `widgets`, `ai`, `settings`, `help`, `dashboard`, `admin.users`, `admin.entities`, `admin.roles`, `admin.widgets`, `admin.apps`, `admin.theme` and `admin.account`. Paths are under `/app` or `/admin`. |
| `point` | guide | Takes `target`, optional `note` (up to 140 characters), `dim` (default false) and `hold_ms` (default 6,000; maximum 60,000; 0 keeps it until the next command or user action). Returns `pointed_at`, `kind`, `moved_tab` and `box_moved`. |
| `tour` | guide | Takes `title` and 2 to 12 `steps`. Each step has `note` and can have `title`, `open`, `target` and `advance` (`next` or `click`). Returns `started` and `steps` when the first step is shown. Titles are at most 60 characters and step notes at most 220. The user moves through the tour; `tour_ended` reports its end. |
| `clear` | guide | Removes the pointer, spotlight and tour; returns `cleared`. |
| `dismiss` | guide | Presses Escape on the open dialog or menu; returns `closed`. |
| `click` | act | Takes `target` and optional `why`. Returns `clicked`, `asked` and, when applicable, `opened`. |
| `fill` | act | Takes 1 to 12 `fields` with `target` and `value` (up to 2,000 characters), optional `submit` and `why`. Returns `filled`, `submitted` and `asked`. |
| `where` | look | Server-only capability check. Returns `protocol`, `build`, `layout`, `live_text`, `selfcheck`, `viewport`, `theme`, `box`, `reduced_motion`, `tour` and `dropped` in `data`, with `page` in the result. It also works on phones. The server waits up to 0.6 seconds before continuing. |
| `box` | guide | Takes `state` (`open` or `pill`) and returns `state`. It is not offered to the model. |
| `confirm` | act | Server-only consent card. Takes `title`, up to 8 `lines`, optional `why` and `class` (`change` or `delete`). Returns `granted: true`, or `declined` or `consent_timeout`. |

After `open`, `click`, `fill` and `dismiss`, the page waits for the page to settle: normally 400 ms
without a relevant DOM change, up to 6 seconds. A continuously changing widget is excluded after
1,500 ms. An account may lack access to some pages or controls; `open` returns `not_found` if a
navigation lands elsewhere, and `read` lists only visible places.

A tour step with `advance: "click"` waits for a trusted press on its target. The next step waits for
its place to become usable; a failed press leaves the current card in place and the page continues
looking. Skip checks whether the next place can be used, unless the next step opens a page. The tour retains its card during the
transition and returns focus to the chat or pill at the end.

Admin pages have no chat panel, but the answer stream can continue (observed with 0.1.0). Results
there carry `page.chat: "left"`. The agent can guide with `point` or `tour` and return to chat with
`open` before writing its answer. The pill remains available on admin pages.

## 5. Consent (the page enforces it; the server cannot override it)

For `click` and `fill`, the page classifies the actual control after finding it:

| Class | Examples | Result |
|---|---|---|
| `none` | Same-site navigation, tabs, expanders, pagers, search or filter fields, Close, Cancel and recognized dialog openers. | The page proceeds without a question. |
| `delete` | A control or dialog name indicates delete, remove, revoke, reset, disconnect, discard, sign out, log out, clear all, erase, destroy, wipe, purge, uninstall, unlink or trash. | A question card appears with focus on Don't. |
| `change` | Other actions, including submit, save, add, create, toggle and ordinary field input. | A question card appears with Do it as the affirmative action. |

The card describes the actual control and the fields and values for a fill, with `why` when supplied.
The target is highlighted. Only a trusted user press can answer; one click or one fill is one question.
Do it allows the action, Don't returns `declined`, and an unanswered question returns
`consent_timeout`. Stop or leaving the page also ends the question. If the user presses the control
themselves, the question returns `declined` and says it was done; losing the target returns
`page_changed`.

The question can stand for 60 seconds, but leaves 25 seconds of the command for the action, or
5 seconds for `confirm`. If less than 10 seconds would remain for the question, the page returns
`timeout` without asking. The command timeouts are 90,000 ms for `click` and `fill`, and 75,000 ms
for `confirm`. The server checks that at least the command timeout plus 15 seconds of run time remain before sending an action. The affirmative
press counts only after the card has stood for 500 ms and no typing has occurred for 700 ms.
The card includes Stop while an answer runs. Tab follows the card's button order.

Password, secret and file fields cannot be read as values or filled. Controls that reveal a secret,
external links, chat controls and the agent's own cards cannot be acted on. A field beside a secret
reveal control remains protected even if its type changes. Commands do not run on sign-in or password
pages. Hidden or direction-changing characters in action text are rejected as `bad_args`. The model
is told not to repeat a deed after `declined`.

## 5a. Stop, page change, reload (what the page does for the server)

The page sends `stop` when the user presses Stop on the pill or card, or when an answer stream is
aborted and the chat panel or phone chat control remains present 300 ms later. Unloading the tab or an abort without either control does not count as Stop. A command arriving after Stop for that turn returns `declined`
without running.

Navigation within `/app` keeps the stream and clears a spotlight on the page left behind. On reload,
`hello` can identify an undelivered run. Once its chat is open and no longer loading, the page calls
`POST /v1/runs/<run>/resume` through the relay and dispatches `copilotSubmit` with the run's
`question` and `addHumanMessage: false`. It restores any unsent input. A tour can resume at its saved
step. The page can resume a run with chat closed and keeps looking while the page is open until the
run is taken up, a new question is asked, or the server says it cannot continue.

The page says `hello` at load when it knows the relay, otherwise before the first question. A first
or stale hello can hold the question for at most 600 ms; a hello is stale after 25 minutes. The page
also sends it every 10 minutes, on changes to self-check, layout, tour or live text, and when a
question names another chat. A new-chat hello does not hold the question when the previous hello is
still current.

A failed load-time hello is retried after 2, 8 and 30 seconds, then 1, 2 and 4 minutes, and then
every 5 minutes. Retries wait while the tab is hidden. HTTP 403 or 404 ends the attempt. Resume
retries start at 10 seconds and back off to 5 minutes. After a server restart, the server can ask
`where` when it knows no page.

## 6. Errors

| Code | Meaning | Response |
|---|---|---|
| `unknown_command` | This page does not know the command. | Do not retry it. |
| `bad_args` | Arguments are missing or invalid. | Correct the arguments. |
| `not_found` | The target or page was not found; candidates may help. | Read the page or open the right page. |
| `ambiguous` | More than one target matches. | Use a candidate ref. |
| `stale_ref` | A ref is from an earlier read or page. | Read again. |
| `not_visible` | A target is hidden, covered or disabled. | Resolve the obstruction or tell the user. |
| `blocked` | A protected action is forbidden. | Tell the user to do it themselves. |
| `declined` | The user declined, stopped or acted themselves. | Do not repeat the deed. |
| `consent_timeout` | The user did not answer the card in time. | Ask in text whether to continue. |
| `page_changed` | The target or page changed during the command. | Read again. |
| `unsupported` | The page cannot perform the command, including on phones or after a failed self-check. | Continue without that screen tool. |
| `timeout` | The command ran out of time. | Retry once if appropriate. |
| `no_page` | The server received no command result from the page. | Continue without screen tools. |
| `no_time` | The server has insufficient run time for the action. | Answer with what remains to be done. |

## 7. Versioning

`v` is the major protocol version. The page drops commands with another major. `protocol` in `hello`
and `page/tools.json` is `major.minor`. Each tool has `since`; the server checks the page version,
layout and self-check before offering it. A silent page produces `no_page` and disables screen tools
for the rest of that run.

## 8. What the server has to do

The server loads the offered tools and preamble from `page/tools.json`. It sends commands in the stream,
waits for results at `/v1/screen`, and passes result data or errors and the page to the model. It
accepts `hello` and events at the same address, filters tools by capability and honors Stop. It sends
maps as dashboard information becomes known and citations for the answer. It keeps screen results as
short-lived snapshots and retains the current page in context.

10. The server calls `where` when it knows no page, including after a restart.

13. The server sends no new command after Stop.

For an action it checks that enough run time remains and shows a status while waiting. It sends an ended `run` state when the run ends, or `moved` when another
stream takes over. It advances the progress step when a step completes.

14. Progress labels are limited to 23 characters for the pill's line; the line holds about 26.
