# Contract: the agent server

This contract describes the agent server: its routes, run lifecycle, data and screen tools.
[screen-protocol.md](screen-protocol.md) describes the screen channel's envelopes, commands, results and
consent. It takes precedence for what travels between the server and the page.

The agent's name is set by `AGENT_NAME`; its default is "49 Pilot". No route, event, file or variable carries it.

## 1. How the page reaches the server

The browser reaches the agent through Workspace's relay:
`<api>/app/custom-copilot/<agent uuid>/relay?target=<absolute address under the agent's origin>`.
The relay serves the account that added the agent. Admin and Developer accounts can add an agent; a
User account cannot, and its relay request returns 404 (observed with 0.1.0).

The relay passes GET, POST, PUT, PATCH and DELETE and request bodies up to 64 MiB. It forwards only
`accept`, `accept-language`, `content-type`, `last-event-id` and `x-trace-id`. It adds
`X-Workspace-User` and `X-Workspace-Identity`. The latter is an ES256 token with a five-minute
lifetime and the agent's origin as audience. Workspace publishes its keys at `<api>/.well-known/jwks.json`
(from its code). Other page inputs go in the path, query or body.

The relay waits 120 seconds for response headers and 600 seconds between chunks; a stream may last
3,600 seconds (from its code). The server sends the SSE comment `: k` every 15 seconds on an idle
stream. Workspace's parser ignores it (from its code).

`x-trace-id` on `POST /v1/query` is the chat id. Workspace sends the chat's UUID on each request
(from its code). The server does not send an `X-Trace-Id` response header. An id longer than 100
characters is treated as absent. A run, screen message or stop is accepted only from its user.
A chat id belongs to the first user who used it; a request by another user gets 403. The server
remembers the users of the last 10,000 chat ids, including chats otherwise forgotten (section 10).

The server checks `X-Workspace-Identity` on every user route in section 2. `/agents.json` and
`/v1/health` do not require it. The server requires `WORKSPACE_API_URL` and `AGENT_ORIGIN` at start.
For development and tests, `IDENTITY_CHECK=off` disables the check and uses `X-Workspace-User`.
Without a token, an authenticated route returns 401 `no_identity`. The server sends no CORS headers.

Keys are read at start and refreshed in the background after five minutes. A request with an unknown
key waits up to two seconds for a refresh. After the last successful read, keys remain usable for one
hour. With no usable keys the server returns 401 `no_keys` until a read succeeds.

## 2. Routes

| Route | Caller | Purpose |
|---|---|---|
| `GET /agents.json` | Workspace API | Descriptor for one agent (section 9). |
| `POST /v1/query` | Workspace app | Starts, continues or reattaches a run. The response is SSE (section 3). |
| `POST /v1/screen` | Page script | Receives screen protocol `result`, `hello` and `event` messages (section 6). This is the `reply_path`. |
| `POST /v1/files` | Workspace app | Receives attached files as multipart field `files`; `x-trace-id` identifies the chat. Returns a list with `original_file_name`, `stored_file_uuid`, `url`, `extension` and `failed` for each file. |
| `GET /v1/runs?chat=<chat id>` | Page script, tests | Returns the user's run summaries, newest first, at most 20. |
| `GET /v1/runs/<run id>` | Page script, tests | Returns the run record (section 4). |
| `GET /v1/runs/<run id>/work` | Tests | Returns the run's data work for its user (section 4). |
| `GET /v1/runs/<run id>/events?after=<seq>` | Tests | Streams numbered run events from `seq+1` until the run ends. `Last-Event-ID` also works. |
| `POST /v1/runs/<run id>/stop` | Tests | Stops the run, like the page's `stop` event. |
| `POST /v1/runs/<run id>/resume` | Page script | Arms a reattachment (section 5). Returns `{"ok":true}` or `{"ok":false,"reason":"delivered"\|"gone"}`. |
| `GET /v1/health` | Anyone | Returns `ok`, `version`, `model` and `pdf_text`. The model is an id or null; `pdf_text` says whether PDF text can be read. |

The upload handler reads each file on arrival. Its tables and text go into the chat's data, and
`read_data` can use them without a browser call. The server does not retain the file bytes. Workspace's
next request identifies a file in `widgets.primary` with origin `the backend`, `widget_id` of the form
`file-<stored_file_uuid>`, its name, empty `params` and `metadata.extension`; it does not include the
bytes or URL (observed with 0.1.0). If the chat has been forgotten, the user must attach the file again.
The server counts the body as it arrives and rejects more than 64 MiB, regardless of the length header.

JSON errors have `ok`, `error` and `message`. Authentication and authorization
errors have status 401 or 403; other handled errors have status 200. The descriptor and upload list have
their own shapes and do not contain `ok`.

## 3. `POST /v1/query`: what goes on the wire

The response uses SSE: `event: <name>\ndata: <one line of JSON>\n\n`.

| Event | Data | Use |
|---|---|---|
| `copilotStatusUpdate` | `eventType` (`INFO`, `WARNING` or `ERROR`), `message`, `group` and optional `details` | A step row. Workspace folds consecutive rows under "Step-by-step reasoning" and shows the newest as the title (from its code). An empty message with `hidden: true` draws no row and closes collected text: a cut (section 3a). |
| `copilotMessageChunk` | `{"delta":"…"}` | Answer text. Workspace collects it until a drawing moment (section 3a). |
| `copilotCitationCollection` | `{"citations":[citation]}` | Sources after the text they support (section 7). |
| `copilotMessageArtifact` | An `html` or `plugin` artifact | A table or chart in the chat (section 8). |
| `copilotPromptSuggestions` | `{"suggestions":[…]}` | Follow-ups or the buttons of a question. |
| `copilotFunctionCall` | `function`, `input_arguments`, `extra_state` with `run`, `call`, `n` | A browser call. It is the last event in its response. The result returns as a `tool` message in another query with the same `extra_state` (observed with 0.1.0). |
| `screenCommand` | The envelope in screen protocol section 2 | A command for the page. |
| `screenState` | `v`, `run`, `kind`, `data` | Facts for the page. Kinds are `map`, `cites` and `run`. |

The query stream follows these rules:

1. A run stream starts with `screenState` of kind `run`. Before its first screen command the server
   sends a `map`.
2. At most one function call appears in a response; screen commands are separate events.
3. `extra_state` is never empty: Workspace drops the data of a `get_widget_data` call otherwise
   (from its code). An `execute_agent_tool` call uses a `server_id` and `tool_name` offered in the
   request.
4. The server holds the first 200 characters of a model step until it sees whether the step calls a
   tool. A short remark beside a data tool becomes a step row: its first sentence, at most 120
   characters. At 200 characters the text becomes answer text, as does the held text when the step
   ends without a tool call. Before answer text has gone out, text beside `show` is answer text when it
   states a finding: it holds a figure of the data read and is more than a short word on what comes
   next, such as "Now the table of all 16.". Otherwise it is a remark; after answer text it stays in the answer. Answer text can also be interspersed with screen
   commands. The prompt asks the model to finish data work, including `show`, before writing the answer
   (section 3a).
5. The server sends `screenState` of kind `run` when progress or state changes. Workspace logs a
   warning for unknown event names (from its code).

**Data connections that are still loading.** Workspace can start a browser visit with connections
pending and widget lists incomplete (observed with 0.1.0). On a first visit `widgets.extra` can hold
only the two built-in Workspace widgets, and `widgets.secondary` can remain empty even after `extra`
has filled. After a reload, `secondary` contains the dashboard widgets (observed with 0.1.0).
`manage_backends` reports each connection's `status` and `widget_count`: status can be `pending`,
`success`, `error` or `rehydrated` (observed with 0.1.0). At the start of a run, the server checks
`manage_backends` with `{"operation":"list"}` when the chat has not seen its connections loaded and
either `widgets.extra` has no data connection widget or the open dashboard contains a widget absent
from `primary` and `secondary`. A search with words that finds no widget can also trigger a check.

While a connection is `pending`, or a connection reports widgets but a nonempty `extra` contains no
connection widget, the server waits two seconds and then checks every three seconds. It shows
"Waiting for your data connections to load". Total waiting is at most 20 seconds per chat. Once connections are loaded,
the chat does not check again at the start of each run; a workspace change resets this state. A
connection in `error` is not waited for. The model is told the names of connections still pending or
failed. If `manage_backends` is unavailable or fails, the server continues with the request it has.

If a known non-artifact widget returns `not_found`, the server checks connections when it has the time
and browser calls. If a connection was pending, it reads the widget once more. If the check cannot be
made, it can retry after two seconds and four seconds more, with "Waiting for the dashboard to finish
loading". Repeated unsuccessful retries are remembered for ten minutes. A parameter error is final.
The retries reserve at least three browser calls and 60 seconds of run time.

A widget belongs to the tab whose grid holds it. Workspace names an artifact on the tab it was made for, also
after it was moved to another. A widget that stands on no tab, as after its tab was deleted, is left out of the
tabs, the page's `map` and what can be found.

A widget named by `workspace_state` on the open dashboard can be found by name and as `widget:<id>`,
even when it is missing from `primary` and `secondary`. The dashboard instance takes precedence over
a catalog entry with the same name. The server reads an instance known only by its dashboard id through
`read_widget`, and uses `get_widget_data` for any rows still needed. It reserves a browser call for
that data read. The instance's identity is kept for the chat until the workspace changes; its settings
and rows are kept for the run. Model-supplied arguments are checked and added to the instance's own
arguments. A partial `read_data` returns the loaded cards and names the sources not read with their
reasons. Data already at hand can be used again without another call.

### 3a. The answer while it is written

Workspace collects `copilotMessageChunk` text and draws it as a new message at a status update, a
function call, the end of the stream or Stop. Each drawn message is stored separately. `screenState`,
`screenCommand` and keep-alives do not draw a message (from its code).

6. **One answer is one message.** The server sends answer text in chunks. It avoids rows and cuts
   between the first chunk and the end, including while checking figures. Notes on missing or old data
   go before or after the answer. A browser or page call can still split the answer. After a cut behind
   a drawing the run returns to its steps and can show step rows again.
7. **Live text.** The page can show chunks as they arrive and remove its display when Workspace draws
   them (screen protocol section 2a). It advertises this with `live_text: true` in `hello`. A missing
   field or unknown page means `ctx.screen.shows_text` is false.
8. **"Writing the answer".** With `show-steps` on, the server sends this row immediately before answer
   text when the last thing shown was a step row, or when nothing was shown and live text is unavailable.
   It is not a step in the run record.
9. **Fallback without live text.** The server can send a hidden `copilotStatusUpdate` cut at a blank
   line outside a code fence before a heading or plain paragraph, after any citation for the preceding
   text. The undrawn text must have waited at least five seconds. It also cuts before a screen command
   when text is waiting, so the text appears before the command acts. It does not cut inside a block.
10. **Held text.** The writer holds the 200 characters of rule 4, an unfinished `[S…]` marker, and
    each sentence or table until complete for the figure check. Code goes out line by line. After an
    unsupported figure, it holds text from that sentence until the model has had one chance to correct it.
11. **History.** `messages` can contain one answer as several consecutive `ai` messages after cuts, work
    or Stop. The server joins them when determining what to resend on reattachment.
12. **Artifacts.** Workspace draws an artifact at a drawing moment (from its code). The server cuts
    behind a new artifact when the tool result returns to the model, and no later than the next model
    call, whether or not live text is available. The artifact can then be drawn before the answer.
13. **White space.** A chunk is never white space alone. A blank line owed before a block travels with
    the following text; for a cited table it follows the last row before the citation event. A cut drops
    a gap owed only to an artifact but keeps one owed to preceding text. A cut needs visible text, an
    artifact or a citation; white space alone does not start the waiting clock.
14. **First row.** If nothing visible has been sent 1.5 seconds after a new question's stream opens,
    the server sends a "Thinking" status row when `show-steps` is on. This is a row, not a recorded
    step. Text directly after it gets the row of rule 8 first.
15. **Closing the answer.** When follow-up text begins or the final step ends, the server sends one
    hidden status update after the answer and its citations, provided text of the message is out. It
    does not close while text is held for the figure check. Workspace then draws the finished answer;
    later follow-ups attach to it (from its code).

The model is told to make all calls, including `show`, before writing the complete answer. A drawing
then appears above the answer. A `show` call in the middle of an answer can still put a table there.
The writer drops a line that is only a table placeholder.

16. **Pace.** When the page shows live text, the server can pace chunks that were already queued.
    Events keep their order. The first chunk, replayed text and text arriving slowly are sent without
    pacing. A chunk is eligible when it was written no more than 0.05 seconds after the previous text
    chunk left. If that previous chunk of `s` characters left at `t`, with `s` counted up to 200,
    the gap is the smaller of `max(s / 500, 0.1)` seconds and
    `(written + PACE_SECONDS - t) * s / (s + waiting)`, where `written` is the waiting chunk's
    write time and `waiting` is the queued text size, with each chunk counted up to 200 characters.
    The default deadline is two seconds after a chunk was written; `PACE_SECONDS=0` disables pacing.
    Other events wait behind earlier text. Stop drops queued text and citations; a stream takeover
    drains the old stream. At other endings queued text is sent before the events behind it.

## 4. The run

One question creates one run. It is a server task independent of any stream. A run record has this
shape; values here are examples:

```json
{
  "run": "r_example", "chat": "chat_example", "user": "user@example.org", "question": "…", "human_index": 3,
  "state": "running", "wait": null, "seq": 57, "step": 6, "step_cap": 24,
  "created": "…Z", "updated": "…Z", "delivered": false,
  "plan": [{"n": 1, "text": "…", "state": "done"}],
  "steps": [{"n": 1, "tool": "read_data", "label": "Reading 3 widgets", "state": "done", "ms": 840, "where": "browser"}],
  "sources": [], "answer": "…text so far…", "pending": null,
  "usage": {"model_calls": 5, "input_tokens": 0, "output_tokens": 0},
  "model": "model-id", "typed_numbers": []
}
```

A run summary omits `plan`, `steps`, `sources`, `answer`, `model` and `typed_numbers`.
`usage.input_tokens` includes provider input and prompt cache reads and writes. `model` identifies the
model that answered, which can differ from the requested model (section 9). `typed_numbers` lists once
each number the model wrote into SQL that did not occur in data it read (section 7).

`GET /v1/runs/<run id>/work` returns `ok`, `run` and `work`. Work records every `query` and every `show`
with SQL, in order. Each entry has the step number `n`, `tool`, `sql`, `sources` and the `result` read
by the model, or `error` on failure. It is kept in memory with the run for that run's user.

The states are `running`, `waiting`, `asked`, `done`, `stopped`, `failed` and `expired`. A waiting run
has `wait: "browser"` for an outstanding function call, `"screen"` for a screen command, or `"page"`
when it needs an attached stream. `asked` means the run ended with a question for the user. A new human
message stops an older live run of that chat. In `screenState` of kind `run`, `running` and `waiting`
map to `running`, `done` and `asked` to `done`, `stopped` to `stopped`, and `failed` and `expired` to
`failed`.

Run events have a `seq` that increases by one. They feed `/events`; they are separate from the query
stream.

| Type | Data |
|---|---|
| `state` | `state`, `wait` |
| `plan` | `items`, the whole list of `n`, `text` and `state` (`todo`, `doing`, `done` or `skipped`) |
| `step` | `n`, `tool`, `label`, `state` (`started`, `done` or `failed`), `where` (`server`, `browser` or `screen`), `args_preview`, `result_preview`, `ms` |
| `text` | `delta` |
| `source` | One source (section 7) |
| `artifact` | `kind` (`table` or `chart`), `name`, `how` (`plugin`, `html` or `markdown`) |
| `question` | `text`, `options` |
| `suggestions` | `items` |
| `screen` | `id`, `name`, `phase` (`sent`, `result` or `event`), `ok` |
| `notice` | `level` (`info`, `warning` or `error`), `code`, `text` |
| `end` | `state`, `reason` |

The step previews are at most 200 characters each. Argument strings are cut to 60 characters; lists
and objects are counted. Values of arguments whose names indicate a secret are replaced with `…`.

Progress rows use the present for work, such as "Reading 4 widgets" and "Calculating". A completed
change can say "Added …", "Removed …" or "Saved …". While a question is open, a row can say
"Waiting for your answer" or "Waiting for the page, or for your answer". A shown press or fill that did
not happen gets a row saying whether the user declined or it was not done. A model-named table is
called an earlier result in a calculation row. If a failure has no words of its own after a partial
answer, the error row says "Ask again to retry."

## 5. Page change, reload, stop

Navigation under `/app` keeps Workspace's chat and stream. Admin pages have no chat panel, but the
stream continues and the chat holds the answer for the return (observed with 0.1.0). The page reports
`page.chat: "left"` there.

A reload drops Workspace's stream. The restored chat holds the question, function calls and results,
step rows and closed answer messages; answer text still streaming is lost. A resend with
`copilotSubmit` and `addHumanMessage: false` carries the history under the same chat id
(observed with 0.1.0).

The server cannot distinguish a broken stream caused by reload from Workspace's Stop button. After a
break, it continues work that needs no browser for at most 60 seconds or one more model call, then
waits for a page. An in-progress model call finishes before the next step waits. A run waiting for a
page or browser expires after ten minutes. A `stop` page event ends it at once. If no page for the user
is known five seconds after the break, the run stops.

`POST /v1/runs/<id>/resume` arms the run for 15 seconds. The next query of that chat with the run's
question as its last human message reattaches. The server sends a "Picked up again" row, any rows
written with no stream attached, and the missing answer text, citations and artifacts. A browser call
still outstanding is sent again unless it can change something. A lost changing call is not repeated;
the tool gets an error saying it may or may not have happened, and the model is told to inspect the
workspace before retrying.

`delivered` becomes true when an ended run's stream is fully sent. A stopped run, including one replaced
by a new question, also counts as delivered. A reload does not bring it back. Work requiring the browser
waits for an attached stream.

The last request message determines how the server finds the run:

| Last message | Result |
|---|---|
| `tool` naming a known run of this user | Joins that run, including an ended run. A matching pending call receives its result. |
| `tool` for an unknown run, with no run of this chat held | Starts a run for the last question and reuses results in `messages`. |
| `tool` for an unknown run, with a run of this chat for the same human message | Joins that run. |
| `tool` for an unknown run, with other runs of this chat but none for the same human message | Returns an error asking the user to ask again. |
| `human`, and a run is armed for the question | Reattaches to that run. |
| `human`, no new human message, and the matching ended run was not delivered | Joins that run. |
| `human`, otherwise | Starts a new run and stops older live runs of the chat. |

The page sends `hello` after reload, resumes an undelivered run for the open chat, and dispatches
`copilotSubmit` with `addHumanMessage: false` when the chat is ready. It sends `stop` for Stop on the
pill and for an aborted stream under the conditions in screen protocol section 5a.

## 6. Screen channel, server side

The server sends `screenCommand` and `screenState` as described in [screen protocol](screen-protocol.md#2-envelopes).
A command has `v`, `id`, `run`, `name`, `args`, `reply_path` (`/v1/screen`) and `timeout_ms`. Its name is the
`command` in `page/tools.json`; its arguments pass through unchanged.

The server waits for a result with the same `id` at `POST /v1/screen`, for `timeout_ms` plus 3,000 ms.
If the page stays silent on the same stream, the model receives a `no_page` error and screen tools are off for
the rest of the run. If the stream changes during the wait, the result is `page_changed` instead. Commands of
a run are sent one at a time, in order. If no stream is attached after a reload, the run waits (`wait:"page"`)
until a stream attaches before sending the command.

`POST /v1/screen` responds to:

- `result`: `{"ok":true}`, or `{"ok":false,"error":"unknown_or_expired"}` for an unknown, answered or expired id.
- `hello`: `{"ok":true,"agent":{"name","version"},"protocol":"1.0","runs":[run summary]}`. The list has
  the newest run of every chat of this user that has not ended, or has ended without delivery. The chat in
  this tab comes first.
- `event`: `{"ok":true}`. `stop` ends the named run; with `run: null` it ends the live run of `data.chat`,
  if any. Page events, including `tour_ended` and `consent`, enter the run record. The model is told about `tour_ended`
  on the next user message. No command is sent after a stop. A command already on its way returns `declined`;
  the server waits 0.3 s for a following stop so that stopping is not kept as refusal of the deed.

Every page message names its tab's chat in `x-trace-id`. The server keeps the last `hello` per user and chat
until 30 minutes after that page's last message, including a `result`, `event` or `resume`. It reads
`protocol`, `layout`, `selfcheck.failed` and `live_text` from the hello. A run uses the more recent hello from
the page for its chat or a page that named no chat. If neither is available, it uses the user's most recent
hello. Tabs showing the same chat share one hello.

When no page is known, the server sends `where` before the answer and waits up to 0.6 s. Its result's `data`
and separate `page` block become the page's hello. If `data` has no `protocol`, the server assumes the
capabilities of a 1.0 page: `desktop`, or `phone` for `unsupported`, no failed checks and `live_text` false.
A later result still counts for the next run. A page that did not answer is not asked again for 30 minutes.

The server sends these `screenState` values:

- `run` at the start and on a change of state or step: `{"state","label","step","of"}`. `of` is the plan
  length or null. The label is shorter than 24 characters; a shortened model remark ends in `…`. The chat row
  keeps its full text. While working, the label shows the most recently started step other than `plan`, while
  it is running or for at least 2 s from its start; otherwise it says "Thinking". It changes when the 2 s end.
  The `plan` tool's `now` gives the current step, alone or with `steps`. Earlier steps, other than skipped steps, are
  then done; the count is not inferred from other calls.
- `map` before the first command on a stream if a dashboard is known, and when known dashboards change. It
  includes the open dashboard from `workspace_state` and dashboards passed to `ctx.screen.know(dashboards)`. Each later map contains at
  least the new or changed dashboards. No map is sent if nothing changed. The server does not look up the
  dashboard of an unread widget for this purpose.
- `cites` after a `copilotCitationCollection` when the answer has dashboard locations, as described in section 7.

An ended `run` state is the last `screenState` on a stream where a run ends or is replayed after ending. A
stream displaced by another request gets a `run` state with `"moved":true` before it closes, after any held
answer text is released. A stream ending with a function call, or one that never showed a `run` state, need
not receive it.

Server tools call `await ctx.screen.send(command, args, timeout_ms)` and receive
`{"ok","data"|"error","page"}`.

## 7. Sources and citations

A table, text or page read by the agent becomes a source, kept for the run and chat. For example:

```json
{"sid":"S3","kind":"widget","name":"Holdings","origin":"Reference backend","widget_id":"holdings",
 "widget_uuid":null,"dashboard_id":null,"tab_id":null,
 "input_args":{"date":"2026-12-28"},"fetched":"2026-12-28T12:00:00Z","rows":1250,"url":null,"table":"t3"}
```

The kinds are `widget`, `tool` (an MCP server tool), `web`, `file` and `derived` (a query result). A derived
source has `from`, the source ids of the tables the query read.

On the wire, a citation has a stable `id`, `source_info`, `details` and `signature`. `source_info` has
`type` (`widget`, `web` or `file`), `name`, `origin`, `widget_id`, `uuid`, `citable` and `metadata` containing
`input_args`, `widget_uuid`, `sid`, `tab_id` and `dashboard_id`. Workspace can open the widget from it
(from its code). Its chat shows a chip and a popover of `details` parameters, and can scroll to or outline the
widget (observed with 0.1.0). When the answer has dashboard locations, a citation event is followed by
`screenState` `cites`, containing
`[{"widget":uuid,"dashboard_id","tab_id","label"}]` for sources with a `widget_uuid`. A source without one
has no dashboard location to spotlight.

The model writes marks such as `[S1]` or `[S1, S3]`; the writer removes them and sends citation events.
Marks belong at the end of the sentence or list item they support. Table marks stand on a line below the table.
A list or table whose rows share sources may instead be covered by marks at the end of the introducing line,
when that line ends in a colon. The system text teaches the first two placements.

The writer sends each source once per paragraph or list, in the order first named, at the block's end. List
citations go on a line below the list, with a blank line before it; a table keeps its own citation line.
Sources of one citation event that represent the same thing with different arguments (equal `kind`, `origin`,
`widget_id`, `url`, `name` and `widget_uuid`) become one citation. Its `details` lists each parameter once,
with differing values in read order, up to 12 followed by "and N more". Its `uuid` and `metadata` come from
the first source, and its id hashes the thing and all members' arguments. A source on its own keeps its id.
The citation name is the source's name; differences in arguments appear in `details`.

For an unmarked table, sentence or list item whose figures passed the figure check and which is not covered by
the introducing line, the server chooses a set of at most three sources explaining all figures. It first
minimizes the number not already cited, then the total number of sources. It adds none when there is no single
choice or figures come only from the user's words. Valid model marks determine their sources; unknown marks do not. Whole numbers below 1,000 and 100% do
not require or choose citations. Headings, suppositions and pieces with a figure in doubt get none. A figure
found both with and without a source can still be cited.

A figure passes the check if a recorded value rounds to it as written. The server records numbers in tool
results, loaded table cards, search passages and the first user message. The check does no arithmetic. A number
typed into SQL is recorded when already known or a plain constant: at most two written digits apart from leading
zeros, a power of ten, or 252, 360 or 365. Other typed numbers are named under the result and counted in
`typed_numbers` in the run record.

A query's sources are those of the tables read and known numbers typed into it, selected as for an unmarked
sentence. A query of known numbers alone can therefore have sources. An unknown number typed by the model and
returned unchanged is not recorded from that result; a value calculated from it is recorded.

## 8. How screen tools reach the model; consent; chat components

**Screen tools.** The server loads `page/tools.json` at start, or the file named by `SCREEN_TOOLS_FILE`. It
offers a tool with its `name`, `description` and `input_schema` unchanged when all of these hold:

1. `offer` is true and `lead-on-screen` is on. For `level: "act"`, `act-for-me` must also be on.
2. A page of this user said `hello` or answered `where` and was heard from in the last 30 minutes. Its
   `protocol` is at least the tool's `since`, none of its `needs` is in `selfcheck.failed`, and `layout` is
   `desktop`.
3. No command of this run ended in `no_page`.

The `preamble` enters the system text once when any screen tool is offered. Without screen tools the model can
use `go_to` to navigate dashboards and tabs through Workspace's `navigate_workspace` function. The offered
screen tools cost at most 1,100 tokens and the preamble at most 250, counting characters divided by four in
compact JSON for each tool's name, description and schema. The server logs the count and refuses to start over
budget.

The model receives `ok`, `data` or `error`, and `page` from a result, with a limit of 6,000 characters for
screen results. With HTTP providers, older screen results can be reduced to `ok` and `page` after two result
steps when that saves at least 500 characters. After `declined` the model is told not to try the deed again.
An `act` command is not sent if less than its `timeout_ms` plus 15 s of the run remains;
the result says that the answer's time is nearly used up.

**Consent for changes.** Before a data tool changes the workspace, such as adding or changing a widget, tab or
dashboard, or saving a skill or prompt, the server asks the page with `confirm`. The command takes
`{"title","lines":[…],"class":"change"|"delete"}` and returns `data: {"granted":true}` or an error such as
`declined` or `consent_timeout`. It is not offered to the model. Each changing call asks for itself. A refusal
is final for that deed in the run, unless the run was stopped (section 6).

The title asks what will be done and to what. The lines give details such as the name, place and any tab to be
made first. For a pinned table, chart or set of figures, a line says that it is a copy and does not update. A pin
is drawn without its own title where the widget's bar says most of it already. An
MCP tool's first description sentence appears in quotation marks. The server sends no `why`. In chat the same
question is the title in bold and the lines. After a change that may or may not have happened (section 5), the
model is told to look first; a later question says that an earlier attempt may already have done it.

Without a usable page, or enough time for the card, the run ends as `asked`, with the question in chat and
suggestions "Yes, do it" and "No". A page is unusable if none is known, its layout is not `desktop`,
`chat.panel` failed, or it answers `no_page`, `unsupported` or `unknown_command`. The next human message
decides:

- A plain English yes of at most six agreeing words causes the server to carry out the kept change as asked,
  before the next model call, and give the model its result.
- A plain English no does nothing and refuses the deed for that run.
- Anything else does nothing automatically. The model is told what was asked and that the message is no plain
  yes. A changed call is asked about again.

After a change makes a widget, tab or dashboard, the server can lead the user there without a model call. If a
page is known and `screen_open` and `screen_point` are offered, it sends `open` and then `point` at the new
widget, or only `point` if the user is already there. After `edit_dashboard` makes tabs it opens the first,
without pointing. If there is no page, a command fails or time is short, the result tells the model whether the
user reached the place, so it can offer to take them.

**Questions about meaning.** The model can use `ask_user` when a word fits different things in the data and
each reading gives a different answer. It looks once, then asks with the readings as buttons before calculating.
The run ends as `asked`; the question is answer text and the buttons are `copilotPromptSuggestions`. It does
not ask when the user's words, the open dashboard or the chat settle the meaning, or the distinction does not
change the answer. For narrower and wider cuts of the same thing, such as a sector alone or with companies
often counted in it, or net and gross exposure, the system text tells the model to answer with the plainest
reading, name it and give the other figures.

**MCP tools.** `find_tools` and `call_tool` reach tools of the user's MCP servers. A tool runs without a
question only when all of these conditions hold:

1. Its name begins with a word for looking, such as `get`, `list`, `find`, `search`, `read`, `describe` or
   `calculate`. A `run_` or `execute_` prefix is skipped.
2. Its name contains no `then` or removal word such as `delete`, `destroy`, `drop`, `purge`, `remove` or
   `revoke`.
3. After a word that only names looking, such as `get`, `fetch`, `read`, `find`, `lookup`, `describe`,
   `explain`, `calculate`, `compute`, `analyse`, `compare`, `convert`, `summarise` or `validate`, later words
   name the object unless they follow `and` or `or`. Thus `get_order` can run.
4. After a first word that can also name a thing, such as `list`, `view`, `query`, `search`, `show`, `check`,
   `count`, `preview` or `look`, a change word requires consent unless the description begins with a word for
   looking. Thus `list_create` asks.
5. The description, if present, does not begin with a word for changing or removing. Prefixes such as "This
   tool", "Use this to", "Tool to", "A tool that" and "Allows you to" are skipped first.
6. No free-form argument can change something: `sql`, `query` or `statement` containing a change word, or
   `code`, `script` or `command` containing whitespace or more than 16 characters.

The list of change words is not complete; an unknown word can pass these checks. Otherwise the user is asked,
with the arguments in the question. Consent covers one call. With `act-for-me` off a changing tool is refused.
Workspace's own tools are reached through the agent's tools. Agent Tools (`agent-tools`) and tools with
`x-agent-*` arguments are excluded.

**Chat components.** The server sends a `plugin` artifact only for a component listed in the request's
`plugin_artifacts`, using its `data_schema`. It finds components by plugin id and widget name. `CHAT_COMPONENTS`
defaults to `{"chart":"agent-kit/chart","table":"agent-kit/table"}`. Without a listed component the server
uses an `html` artifact with an inline SVG chart or table, or a markdown table for up to 20 rows. Workspace's
chat stores each artifact under its own name; the next request carries the chat's artifacts in `context`, with
HTML content as JSON text but without plugin data (observed with 0.1.0). The server keeps what it showed.
An HTML chart supplies its own background. A plugin artifact with `add_to_dashboard: true` adds the widget to
the open dashboard; the server sends it only after confirmation. The widget has origin `Workspace`, is read
with `read_widget`, and `get_widget_data` returns `not_found` after its dashboard is closed (observed with
0.1.0).

**Tables.** The server sends a component key only when its `data_schema` names it:

- `tones` marks breach words (`breach`, `breached`, `exceeded`, `fail`, `failed`, `violation`) as `bad` and
  warning words (`near`, `warning`, `watch`, `at risk`) as `warn` in a text column of verdict words. Such a
  column also gets `keep`.
- `show` accepts a column's `look` as `gain`, `keep` or `mark`. `gain` sends `signed` and `tone` for green
  positive and red negative values. `keep` retains the column on a narrow card. A boolean `mark` column marks
  rows and is not shown. The server does not colour a number by sign without `gain`.
- The server does not send `horizontal`; the component chooses bar orientation using its width.

In HTML and markdown, a `mark` column is omitted and the first cell of its marked rows is bold; `gain` and
`keep` have no effect. A table of one or two rows and at most five columns is written as markdown even when the
component is available. It is still kept for `pin`.

**Pinning components.** Workspace adds an artifact to the dashboard and tab that were open when the user's
message was submitted, even if the page has moved since (from its code). To pin the user's component on that
dashboard, `pin` can create a tab and send the artifact with `add_to_dashboard` before moving the page. For a
target other than the original tab, `manage_dashboard` read and `update_widget_layout` must be available.
When both tools are available, it reads the dashboard to find the new widget by name, immediately and, if
needed, after 2 s and another 4 s. It moves the widget to the target tab if needed and sizes a table to show
its rows, up to 24 grid rows. Then it opens the tab and points at the widget. If the widget is not found, the
result says it was sent but not seen.

For another or new dashboard, a missing component, or missing workspace tools where they are needed, `pin`
uses a note or HTML widget and calls it a plain copy in the consent question. A table note does not repeat the
widget title, formats dates and numbers as the chat table does, and is sized for its rows. When the component's
title equals the pin title, the component sent by `pin` omits it. A partial table is titled "First N of M rows".
The same artifact also appears in chat, so that chat card has no title when it was omitted for the dashboard.

## 9. `agents.json`

The server advertises one agent. Its id is `AGENT_ID`, default `agent49`. Its features are `streaming`,
`widget-dashboard-select`, `widget-dashboard-search`, `widget-global-search`, `mcp-tools` and, when the
upload receiver exists, `file-upload`. Its endpoints are `query` at `/v1/query` and, when the receiver exists,
`upload_docs` at `/v1/files`. `models` is the list of `{"id","name"}` returned by `server.model:list_models()`.
User settings are extra feature keys sent in each request's `workspace_options`. Workspace can omit
`workspace_options["mcp-tools"]` when the page loaded with this agent already chosen; the server uses the
request's `tools` list to determine availability (observed with 0.1.0).

A request's `model` is used only if `MODEL` or `MODELS` lists it. Otherwise the default model answers and the
server logs one warning per run. The run record names the model that answered. When two or more models are
offered, the chat also gets a row before the first step, unless that requested id was the last one warned
about in the chat: "The model you chose is no longer offered here. <name> answers instead." With one offered
model there is no row.

| Key | Kind | Default | Meaning |
|---|---|---|---|
| `lead-on-screen` | switch | on | Offer the screen tools |
| `act-for-me` | switch | on | Offer `act` screen tools and data tools that change the workspace, with consent |
| `show-steps` | switch | on | Send step rows |

## 10. Limits the page can rely on

| What | Value |
|---|---|
| Steps per run | 24 model calls; the answer is forced from step 22 |
| Browser round trips per run | 40 by default (`BROWSER_CALLS`). Each function call to the browser counts once; a result already in the chat does not |
| Same tool with the same arguments | The second call gets a successful kept result, or retries a failure; the third is refused. Screen tools that look always run. Changes can clear kept results |
| Run time | 540 s with a stream attached. The engine cuts the answer 20 s after `ctx.seconds_left` reaches zero. Workspace's limit is 600 s (observed with 0.1.0) |
| Requests of one chat | More than 20 equal requests in 10 s produce one error status row and no function call |
| Chats kept | A chat with its runs, tables and files is forgotten 60 minutes after last use. Above 20 chats per user, the least recently used chat at rest goes first; if all are working, one working chat goes and its run gets a row saying why. Above 200 chats in all (`CHATS`), only chats at rest are removed |
| Keep-alive | Every 15 s |
| First row | "Thinking" if nothing was shown 1.5 s after the question (section 3a) |
| Pace of an answer | Text received in a block leaves piece by piece, with no event more than 2 s after it was written (`PACE_SECONDS`; section 3a). This applies while the page shows the text |
| A step's `run.label` | While the step runs, and at least until 2 s after it began; then "Thinking" (section 6) |
| Reads | `read_data` takes up to 8 sources. Reads starting within 30 ms share a function call of at most 16 sources. A read with the same parameters uses the chat's tables for 10 minutes unless `fresh` is set. A widget known only by dashboard id costs one extra call. A read that cannot finish returns what it loaded (section 3) |
| File upload request | At most 64 MiB in total (section 2) |
| Web page | With `WEB_FETCH` on, `read_web` allows 2 MB unpacked, 15 s in total, at most 5 redirects and text only |
| Cuts inside an answer | None while the page shows the text; otherwise at most one in 5 s, between whole blocks (section 3a) |
| Server process | Runs live in memory, in one container and one process |

## 11. For tests of both halves

- `MODEL=script` and `SCRIPT_FILE=<json>` play a fixed list of model turns, without a key or network.
- `IDENTITY_CHECK=off` disables identity checking for tests and development (section 1).
- `DEBUG_COMMANDS=1` enables `/screen <command> <json>` to send a screen command and print its result,
  `/tool <name> <json>` to run a workspace tool, and `/slow <seconds>` to stream text slowly. It is off by default.
- `PACE_SECONDS=0` turns off pacing. A `Config` made directly also has no pace by default.
- `tests/server/fake_browser.py` simulates Workspace's app, including questions, function calls and screen results.

The server can run in `finos/workspace-backend:latest` on the workspace network, on port 6070, with service
name `agent` and command `python -m uvicorn server.app:app`.

## 12. Reserved

Reserved. Section numbers are kept because comments in the code refer to them.

## 13. Inside the server: what the engine gives the other parts

The engine provides these interfaces to the server modules.

- **Tools.** `server.tools` and `server.talk` each export `TOOLS: list[Tool]`; the engine loads both at
  start. A module is skipped, with one log line, only when it is itself absent (a `ModuleNotFoundError`
  that names exactly that module). Any other import error stops the start.
- **`await ctx.model_turn()`.** The brain awaits it at every `step` event of the conversation. It counts
  the model call in the run record. After a stream breaks, the run can make one more model call for up to
  60 seconds before it waits for a page (section 5). With the HTTP wires the `step` event comes before the
  model call goes out, so the call itself waits. With the CLI provider the call has begun; what the process writes meanwhile waits in the
  provider's queue.
- **`ctx.seconds_left`.** Counts down from 540 s (section 10). At 0 the brain closes the conversation
  and writes its ending; the engine cuts a brain that is still running 20 s later.
- **`ctx.usage(input_tokens=…, output_tokens=…)`.** The brain calls it once for every `usage` event of
  the conversation. `input_tokens` is the event's `input_tokens` plus `cache_read_tokens` plus
  `cache_write_tokens` (section 4); with the input count alone a run through a caching provider would
  show almost no input.
- **`ctx.browser.call`, `ctx.screen.send`.** Several tasks of one run may call them at once; they queue,
  one at a time, in order. After a reload a browser call goes out again, except for a tool that changes
  something (section 5).
- **`ctx.cut()`, `ctx.waiting_since`, `ctx.screen.shows_text`** (section 3a; used by the answer loop).
  `ctx.cut()` sends the hidden row; it does nothing when no text waits. `ctx.waiting_since`
  is the time (monotonic seconds) of the oldest answer event that Workspace's chat has not drawn yet, or
  `None`: the engine sets it at an answer event that finds none waiting and clears it at every status
  row and function call it writes. `ctx.screen.shows_text` is `live_text` in the `hello` of the page
  that shows the run's chat (section 6).
  `ctx.screen.send` cuts first when text waits and `shows_text` is false. The row of rule 8 is sent by
  `ctx.text` itself.
- **`ctx.step(label, details=None, *, row=True)`.** Says what is being done now: a step in the run
  record and, with `show-steps` on, a row in the chat. It ends the step before it. With `row=False`
  it stands in the record only; the answer writer uses that between the first and the last chunk of
  an answer (rule 6).
- **`Result.changed`, `Tool.needs`.** A tool that is not marked `changes` sets `changed` on a result when
  that call did change something (`call_tool`). The loop then forgets its kept results as after any change.
  `Tool.needs` is a function of the request, or `None`: a tool whose `needs` says no is not offered and not counted as usable in its
  group (`save_analysis` without Workspace's `save_skill` and `save_prompt`; `find_tools` and `call_tool`
  without a tool to call).
- **`ctx.screen.know(dashboards)`.** A data tool that learns dashboards, tabs and widgets (the workspace
  map) hands them over in the `map` shape of `screen-protocol.md` section 2; the engine puts them into
  the next `screenState` `map`.
- **`server.model:list_models()`** gives `[{"id","name"}]` for `agents.json` (section 9).
- **`server.tools.uploads:receive(chat, files)`** takes the files of `POST /v1/files` and returns their
  JSON list (section 2). The engine runs it in a thread with an event loop of its own, so open answers
  go on while a large document is read. It works on `chat.data` and awaits nothing that belongs to the
  server's own loop (no run, no stream).
- **`server.memory.moment()`.** Supplies the machine's aware UTC time for the first message's `now` and
  working days, a pinned table's snapshot line, and the time beside a cached read. It is called through the
  module, so code outside `server/` can replace it before creating the app. Other time uses, including run
  records, logs, cache age, limits and model reset times, read the real clock. The data engine refuses SQL that
  asks for the current time or date, including `CURRENT_DATE`, `CURRENT_TIME`, `CURRENT_TIMESTAMP`, `'now'`
  and a date function without a time value; its error names the user's day.
- **Settings next to each other:** `AGENT_NAME` and `AGENT_ID` (section 14).

## 14. Settings of the server

Read from the environment.

| Setting | Default | What |
|---|---|---|
| `WORKSPACE_API_URL`, `AGENT_ORIGIN` | none, needed | The identity check (section 1) |
| `MODEL` | none | The default model: `anthropic:<name>`, `openai:<name>` or `script` (section 11) |
| `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `OPENAI_API_KEY` | none | Credentials for the HTTP providers |
| `ANTHROPIC_BASE_URL`, `OPENAI_BASE_URL` | Provider URLs | Optional gateway or compatible server addresses |
| `ANTHROPIC_VERSION` | `2026-10-21` | The Anthropic version header |
| `MODELS` | none | Further models a user may pick, with commas; `id=Label` names one (section 9). A request's `model` is used only when `MODEL` or `MODELS` lists it; any other id is answered by the default model, with one warning line per run in the log; with several models offered the user is told (section 9) |
| `MODEL_MAX_TOKENS`, `MODEL_CALL_TIMEOUT`, `MODEL_IDLE_TIMEOUT` | by wire | Limits of one model call |
| `AGENT_ID` | the constant | Section 9 |
| `AGENT_NAME` | "49 Pilot" | The agent's name: in `agents.json`, in the answer to `hello` and in the system text. The install gives the page and the server the same value (`OA_AGENT_NAME`, the screen half) |
| `IDENTITY_CHECK` | on | `off` for tests and development only |
| `BROWSER_CALLS` | 40 | Section 10 |
| `CHATS` | 200 | Section 10 |
| `PACE_SECONDS` | 2 | The most an answer may be late because its text is let out piece by piece (section 3a, rule 16); 0 to 5, and 0 switches the pace off |
| `SCREEN_TOOLS_FILE` | `page/tools.json` | Section 8 |
| `CHAT_COMPONENTS` | section 8 | Which plugin widgets draw a chart and a table |
| `PDF_TEXT` | on | `off` leaves PDFs unread. The reader ships with the server: `pypdf` 7.4.2 (BSD-3-Clause), unchanged, under `server/vendor/` with its licence, used when the image has no `pypdf` of its own. |
| `WEB_FETCH` | off | On: the tool `read_web` is offered, and a file that widget or tool data only links to is fetched by the same checks. Off: the tool is not in the list at all |
| `WEB_FETCH_DENY` | none | Networks and names that are never read, with commas (`10.20.0.0/16`, `intranet.example`), on top of what is refused anyway |
| `WEB_FETCH_ALLOW` | none | Names of which every address may be read, with commas: `site.example` is that host and its `www`, `*.site.example` also every host under it; networks are taken too |
| `SCRIPT_FILE`, `DEBUG_COMMANDS`, `BRAIN` | for tests | Section 11; `BRAIN` names the function that answers a question |

**Date.** The server tells the user and model the machine's date (section 13). There is no setting for a
replacement date.

**`read_web`, what is refused anyway:** every scheme but http and https; an address with a
user name; a name of which any address is not of the open internet (private, loopback, link-local,
carrier, multicast, reserved; an IPv4 address inside an IPv6 one is judged by the inner one), is one
of this machine's own, or is a cloud platform's own; every redirect is checked like the first
address. The connection goes to the address that was checked, with the name in `Host` and in TLS,
so a name cannot point elsewhere between check and connect. No proxy, cookie or credential of the
machine goes along, and the request names neither the agent nor the firm.

**Which addresses the model may ask for:** any address on a host that
the user wrote in this chat, that the request's `urls` hold, or that is on `WEB_FETCH_ALLOW`. Every
other address only when it stands as a whole in something this chat read: a loaded table or text,
a skill, or a source's own address; not a query result, which the model writes itself. Everything
else is refused as `not_given`. Ports 80 and 443 only. A list entry that is neither a network nor a
name stops the start.

**Using `WEB_FETCH`.** The server calls public addresses from the firm's network without its proxy. A site
sees the server's address and the address requested. Returned pages are data for the model, but can contain
attempts to steer it. The address rules restrict where requests can go. Inside a container the server does not
know the host's public address; the firm can put its public names and addresses in `WEB_FETCH_DENY` and choose
which hosts to add to `WEB_FETCH_ALLOW`.
