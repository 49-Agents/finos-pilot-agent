# The page script

Runs inside the user's FINOS Workspace tab, beside their app and without changing it. The agent server
leads the user through it: opens pages, points, asks. What travels between the two is fixed in
`docs/contracts/screen-protocol.md`; the tools the model sees are in `tools.json`.

No build step: plain ES modules, served as files under `/our-agent/`. One tag enters the page, before
every other script:

```html
<script src="/our-agent/boot.js"></script>
```

`/our-agent/config.json` is written by the installer:

```json
{ "name": "49 Pilot", "agent_base": "http://agent:6070", "invite": 1 }
```

`name` is what users read. `agent_base` is the address of the agent server as Workspace calls it; the page
obeys no other agent. `""` accepts every agent the user picks and is for development only. When the file is
missing or wrong, no agent is accepted. `invite` says whether the page may invite a user who has not met the
agent yet to connect it; only `false`, `0` and `off` say no, also written as a text.

| Part | Holds | Files |
|---|---|---|
| core | the spine and the look | `boot.js`, `main.js`, `core/` |
| box | the floating chat, the pill | `box/` |
| lead | finding, reading, pointer, spotlight, citations | `lead/` |
| act | tours, pressing and typing for the user, the question card | `act/` |
| live | the answer in their chat while it is written | `live/` |

A part that is not there is left out; the others work. When `main.js` itself does not load, everything of
ours is taken back and the page is theirs alone.

## How a part starts

`box/index.js`, `lead/index.js`, `act/index.js` and `live/index.js` export one function. They are started in this
order, and commands from the server wait until all four are done, so keep it short.

```js
export function start(core) {
  core.provide("box", { state, set, rect, avoid, release, focus, offer });
  core.registerCommand("box", async ({ state }) => ({ state: await set(state) }), { needs: ["chat.panel"] });
}
```

`core` holds everything below. The same things can be imported from `../core/*.js`.

### What the installer set: `config`, `configured`

`config.name`, `config.agent_base` and `config.invite` (`true` unless the file says no) come from `config.json`.
**The parts start before that file is read**, so that the box stands at the first paint. Until then
`config.agent_base` is `null`, `isOurs()` of `core/config.js` is `false` for every address, and `config.invite` is
`true`. Whoever judges by one of these first waits for `await core.configured`. It ends when the file is read or
could not be read, and never fails; without a file `agent_base` stays `null`. A name in a text needs no waiting
when the text is made at the moment it is shown.

### Events: `on(event, fn)`, `emit(event, value)`

`on` returns the function that ends it. An event tells a change; the value now is in `state`.

| Event | Value |
|---|---|
| `route` | `{ page, by }`: `page` is `{ path, name, dashboard_id?, tab_id? }`; `by` is `agent` when `open()` moved, else `user` |
| `run` | `state.run`: `{ id, chat, state, label, step, of }`, state `idle running done stopped failed`. Also on `<html data-oa-run="…">` |
| `map` | `state.map`: a Map of dashboards by id, `{ id, name, tabs: [{ id, name, widgets: [{ uuid, name }] }] }` |
| `cites` | `state.cites`: `[{ widget, dashboard_id, tab_id, label }]` of all answers in this tab, newest last |
| `theme` | `state.theme`: `dark` or `light` |
| `layout` | `state.layout`: `desktop` or `phone` |
| `box` | for the box package: told with `emit("box", …)` when the box changes state or place |
| `tour` | `state.tour`: `{ id, at_step, of }` or `null`. The act package writes it with `set("tour", …)`; `hello` is then sent again |
| `live_text` | `state.live_text`: `true` when the page shows the answer while it is written, `false` at start. The live package writes it with `set("live_text", …)`; `hello` is then sent again |
| `answer` | `{ chat, kind, data }`: what an answer brings, as it is read. Next section |
| `selfcheck` | the names that do not match on this version of their app |

`set(field, value)` changes a field of `state` and tells it. `locate(uuid)` gives
`{ dashboard, tab, widget }` from the map, or `null`.

### The answer as it is read: the event `answer`

Their app collects the text of an answer unseen and draws it as one finished message at certain moments. `answer`
tells both, in the order of the stream and for the answers of our agent only:

| `kind` | `data` | When |
|---|---|---|
| `begin` | `{ again }` | a question is about to leave. `again` is `true` for the next request of the same run: their app has fetched what the answer asked for |
| `text` | `{ delta }` | a piece of the text (`copilotMessageChunk`), never empty |
| `cites` | `{ citations }` | their citation objects (`copilotCitationCollection`); they belong right behind the text before them |
| `artifact` | `{ artifact }` | their artifact object (`copilotMessageArtifact`); its place is there too |
| `commit` | `{ why }` | their app draws what it has collected since the last `commit`, or nothing when that is nothing |

`why` is `status` (a step row, a hidden one too), `call` (the answer asks their app for something), `end` (the stream
is done), `cut` (the relay closed normally but the server did not finish the answer), `stop` (the user pressed Stop) or `broken` (the stream broke off or was refused; their app then shows its
error and not the text).

- It is told in the task in which our copy of the stream is read. Their app gets that piece only afterwards, so at a
  `commit` its message is not in the page yet. One piece can hold several events; they are told one after the other
  in the same task. So do little in the listener, and nothing that waits.
- `cut` means this stream had a `run` state but none with `done`, `stopped`, `failed` or `moved: true`, and did not end
  in a function call. Their app keeps the text as at `end`. The page marks the run failed and live puts a status
  line below the partial answer until the next question in that chat.
- `end`, `cut`, `stop` and `broken` are the last thing told of a request. After a `call` do not wait for `end`: when the
  next request leaves before the server has closed the stream, only `begin` with `again` comes.
- `stop` can come with no text open, also between two requests. Their app then marks its last message as cancelled, or
  adds an empty one that says so.
- Their app can answer in several chats at the same time. Keep them apart by `chat`, the chat's id.
- A reload tells nothing. The answer that is taken up again starts with `begin` (`again` is `false`) and brings its
  text from the first character. That can be minutes after the reload, and with the chat closed: see "The rest".

### Commands: `registerCommand(name, run, { needs })`

`run(args, { signal, run, id, deadline })` returns the result's `data`, or throws
`new CommandError(code, message, candidates)` with a code of the protocol's section 6. `needs` holds the
self-check names of the tool in `tools.json`; when one is missing the command is answered with `unsupported` and
not run.

| A command gets | |
|---|---|
| `signal` | ends when time is up or the user presses Stop; its `reason` is the `CommandError` to throw |
| `run` | the server's id of the run |
| `id` | the command's own id, as in its result |
| `deadline` | when its time is up, on the clock of `performance.now()`: `deadline - performance.now()` ms are left |

Commands run one at a time. The core checks version and id, counts the time from arrival, adds `page` and
`took_ms`, cuts a result to 6,000 characters (`data.cut` is then true) and sends it. When time is up or the user
presses Stop, `signal` ends and the answer is sent at once: clean up what you show on `signal`'s `abort`.
The same holds for a command that still waits for its turn: it is answered with `timeout` when its time is up and
with `declined` when the user stops its answer, at that moment, and is never run. So the server gets an answer in
time also while a question to the user stands, and what waited has less of its time left when it begins.
After the user's Stop, on whichever button, nothing of that answer is begun any more: a command that still arrives is
answered with `declined` at once, `open` and `where` too. The next question is a new turn. A part needs no guard of its own.
Any other error is answered with `unsupported` and logged. In the phone layout every command but `where` is
answered with `unsupported` and not run.

Here already: `open`, and `where`, whose `data` is what `hello` says without `type` and `page`.

### Services: `services.<name>`, `provide(name, implementation)`

Each starts as a stand-in that works without its package. `provide` replaces it and wants every member. Always
call through `services.…`, never keep a copy.

| Service | Member | Does |
|---|---|---|
| `box` | `state()` | `"open"`, `"pill"`, `"docked"` or `"full"` (the stand-in knows no `open`: their panel is docked) |
| | `await set(state)` | brings the box to `"open"` or `"pill"`; resolves with the state when it is there |
| | `rect()` | `{ x, y, width, height }` of the box in the window, `null` when it is the pill |
| | `await avoid(rect)` | moves the box off a rect; resolves when it is off, `true` when it moved (`box_moved`) |
| | `release()` | lets it go back to its place |
| | `focus()` | focuses the open chat's input or the closed chat's pill and returns whether it took focus. The stand-in omits this method |
| | `offer(item)` | puts `{ label, run, when }` into the pill's menu; `when()` is asked each time the menu opens, without it the item is always there. Returns the function that takes the item out again. The stand-in has no menu and only keeps the item |
| `targets` | `await resolve(target)` | `{ el, label, kind, moved_tab }` for a target text of protocol section 3, going to the widget's tab first; `kind` is `widget` or `control`. Throws `not_found`, `ambiguous`, `stale_ref` or `blocked`; the stand-in returns `null` instead |
| | `refs` | the Map of the last `read`: ref to element |
| `pointer` | `await moveTo(el)` | glides to the element; resolves when it has arrived |
| | `hide()` | takes it away |
| `spotlight` | `await show(el, { dim, note, hold_ms })` | ring, note and, with `dim`, the dark rest; resolves when it stands. `hold_ms` 0: until `clear()` |
| | `clear()` | takes all away; returns what was there, of `pointer`, `spotlight` |

### Going somewhere: `open(args, { enough, signal })`, `here()`, `settle(options)`

`open` takes the arguments of `screen_open` (also `dashboard_id` or `tab_id` alone) and resolves with
`{ path, name, changed }` when the page has come to rest. It throws `not_found` for a page, dashboard or tab that
is not there or that this account may not see, and `page_changed` when the user went elsewhere meanwhile.
`here()` is the `page` block of a result. Its `chat` is `here` when their chat is in the page: on a desktop on every
page but the admin ones, also with the panel closed; on phones only while the user has it open. Otherwise it is `left`.

`settle({ quiet, max, first, enough, signal })` waits until their app has stopped changing: 400 ms of quiet, at most 6 s.
`enough()` ends the wait early, when what is wanted is there already; `open` hands it on.
`first` is how long to wait for a first change after an action that may take time to show. The chat does not
count, and a widget that never rests is left out after 1.5 s. Use it after every click and fill.

### Drawing: `root`, `ui`, `place`, `motion`

Our elements live in two shadow roots on `<html>`, beside `<body>`. **Nothing of ours goes into their tree, and
no node of theirs is changed by script.** While an answer runs, the live package keeps one
node of ours, `[data-oa-answer]`, as the last group of their message list (the parent of `chat.group`), and
`<html>` carries `data-oa-live`. After a cut, `[data-oa-cut]` stands below their last message instead. Neither moves, changes or removes any node of theirs. So never pick a child of that list
by its place or number, and do not build or move the inside of the chat panel anew.

- `root.low` lies above the page and under their dialogs: pill, header button, grips.
- `root.high` lies above everything: pointer, spotlight, cards. A press or focus there does not close a dialog
  of theirs that is open underneath.
- `root.styles(css, "low" | "high")` adds a part's own CSS. Start's caller has already waited for `root.ready`.
- The layers let presses through; an element that takes them needs `pointer-events: auto` (`.card` and `.button`
  have it).

`ui.h(tag, props, ...children)` makes an element, `ui.rich(text)` turns `**bold**` into nodes; texts are never
read as HTML. `ui.button(label, { kind, onpress })` has the kinds `primary`, `plain`, `quiet`, `danger`;
`onpress` answers a real press only (`isTrusted`). `ui.card({ title, body, actions, tone, role })` makes a card
with class `card` (fixed, so give it `left` and `top`). `ui.focus(el)` takes the focus even from an open dialog of
theirs. `ui.focusTrap(el, { initial, keys })` keeps the keyboard inside until the function it returns is called;
`keys` is `{ Escape: fn, ArrowRight: fn }`.

`place(anchorRect, size, avoidRects, { order, gap, margin })` returns `{ x, y, side, free }` for a box beside the
anchor: in the window, off the anchor, off the avoided rects (give it `services.box.rect()`).

`motion` is the one table of how things move: `motion.ms`, `motion.ease`, `motion.glide(px)`, and
`await motion.play(el, keyframes, { duration, easing })`, `motion.enter(card)`, `motion.leave(card)`. With "reduce
motion" they show opacity only, in at most 100 ms; `motion.reduced()` tells. For a transition in CSS write the
`prefers-reduced-motion` rule yourself.

Colours in CSS: use the names of `core/ui.css` (`--oa-card`, `--oa-raised`, `--oa-line`, `--oa-heading`,
`--oa-text`, `--oa-hover`, `--oa-dim`, `--oa-focus`, `--oa-danger`, `--oa-shadow`, `--oa-radius-…`, sizes times
`--oa-scale`). They follow the firm's theme. The brand colour comes in four: `--oa-brand` as it is (rings,
dots), `--oa-brand-fill` with `--oa-brand-label` on it, and `--oa-brand-text` for text and icons on a card. The last
three are shifted until they can be read, whatever colour the firm picked. The red comes in two: `--oa-danger` as the
firm has it, for lines and dots, and `--oa-danger-text` for words on a card, shifted in the same way.

Corners follow the firm's `--radius`: `--oa-radius-button` is 0.75 times it, `--oa-radius-card` 1.25 times and
`--oa-radius-box` 1.75 times, but at most 28 px. With their own `.5rem` that is 6, 10 and 14 px. The pointer's name
tag keeps its shape.

In `box.css`, which styles their panel in the document, none of these names exist: use their own properties there,
for the corner `min(28px, 1.75 * var(--radius, .5rem))`.

### Their app: `selectors`

Every selector, header, storage key and event name of theirs is in `core/selectors.js`, under a name. Add new
ones there rather than in another file. `find(name)`, `findAll(name)`, `widgetCard(uuid)`,
`dashboardEntry(id)`, `findPlace("@sidebar.ai")`, `openers`, `app.events`.

`chat.fullscreen` is their button for full screen and back, in the docked chat, in the box and in full screen, also
when no agent is picked. It has no label and no id, so it is found by its picture (`#maximize-01`, and `#minimize-01`
in full screen), never by its place among the buttons. On phones there is none.

`mayConnect()` says whether this account may add an agent, which only the types Admin and Developer may: `true` when
the sidebar beside the page holds Connections, `false` when it stands without it, `null` while that is not known.
Ask at the moment you need it, and do nothing on `null`: it is `null` until their app has drawn, and always on phones,
where the sidebar is only in the page while the menu is open. In the admin area the answer is `true`, for nobody but
an Admin gets in. Their app keeps the account's type only in the memory of its own code, not in the browser's storage,
a cookie or the page, so the sidebar is the one place to see it.
That it never says `false` too early was measured from the first moment of a load, after every change of the page: the
sidebar comes 0.9 to 4 s after a load, in one step, with Apps and, for those who have it, Connections in it. Their
code draws it only once the account is known. `false` therefore needs Apps to be there. Check 18 repeats this for the
account it runs with.

### The rest

- `memory` and `tabMemory`: `get(key, fallback)`, `set(key, value)`, kept in the browser or in the tab under `oa.…`.
  The core uses `relay` in the browser, and `chat`, `run`, `map`, `cites` and `seen` in the tab. Live keeps `live` in the tab and `cuts` in the browser.
- `memory.set("box", { attributes: { … }, properties: { … } })`: before the first paint `boot.js` puts them on
  `<html>` as `data-oa-<name>` and `--oa-<name>`, so the box stands where it was. Other fields are yours.
- `hello` is said by the core: at page load or before the first question, every ten minutes, when `layout`, `tour`,
  `live_text` or the self-check changes, and when a question leaves in another chat than the last `hello` named. Like
  every message to the server it names a chat: the one this tab last asked in.
- `sendEvent(name, data)` sends an event of protocol section 2 (`tour_ended`, `consent`, `cite_shown`) for the run
  that is open or was last, also after a reload, before anything is asked. It resolves with `true` when the server
  took it, and with `false` when it did not or when this tab has had no run.
- An answer that a reload cut is taken up again by the core, also while the chat is closed. It waits until their chat
  holds the chat of that run, with its question as the last one, and rests; then it asks the server to go on and has
  their app send the question again. It looks four times a second in the first 20 s and once a second after that, for
  as long as the page is open. It ends when the answer is taken up, when the user asks something new in this tab, or
  when the server cannot go on. When the server gave no answer it is asked again after 10, 20, 40 s and so on, at most
  every 5 minutes and not while the tab is hidden; and once at once when the chat is opened or closed, when its chat is
  shown again, and when the tab is seen again. When the answer is taken up, `state.run.label` is the row "Picked up
  again" for 2.5 s, before the server's own label and count follow; an end does not wait for that.
- `stopRun()` is Stop for our own controls. When the server has not ended the answer after 1.5 s, their own Stop
  ends it in their chat: on a desktop also while the chat is closed, on phones while it is open. Theirs ends whatever
  the open chat is writing, so it is pressed only when that is this run; otherwise it stays with the server's stop,
  and the console says so.
- `sameAddress(a, b)` in `core/config.js` says whether two addresses lead to the same place. Never compare them as
  texts: an address may be typed with capitals, and what the browser gives back is in small letters.
- `app.openChat()` in `core/selectors.js` is the id of the chat that is open, seen or not, and `""` when it cannot be
  told (on phones while the chat is closed). Their page shows it nowhere; how it is found stands there. What the user
  has typed stays as it is.
- `config.name` is the agent's name in every text. It never goes into paths, keys or class names.

## Tests

```
node tests/page/core.test.mjs          all checks, or the numbers given
node tests/page/join.test.mjs <n>      one join check, against the real server (11: with the files of this worktree)
```

What they need, how the account's sign-in is saved and every variable are in `tests/page/README.md`.

`tests/page/harness/browser.mjs` opens a real browser on the shared copy with the files of this worktree, and
`harness/agent.mjs` plays the agent server:

```js
const b = await openBrowser({ theme: "dark" });
b.agent.play = async (turn) => {
  const result = await turn.command("point", { target: "@sidebar.ai", note: "Here" });
  turn.say("Done.");
};
```

`b.agent.of("result")`, `of("hello")`, `of("event")` are what the page posted; `b.errors` are console errors of our
files and must be empty at the end. `b.theirs` are errors of their app's own requests: their fetch passes through
`boot.js`, so the console names our file for them; without us they are the same.

`openBrowser({ without: ["box"] })` leaves parts out as if they were not there; `without: PARTS` is the core alone.
A check of what the core itself says of `live_text`, or of the moment their app draws, leaves `live` out: that part
changes both.

The account comes from `OA_STATE`; the harness never chooses one. Every run starts as a browser that has never met us,
and only the sign-in is written back. Several windows can use the account at the same time; signing in again ends them
all. `harness/steps.mjs` has the usual ways: `firstDashboard`, `newChat`, `until`, `widgetsLoaded`. A single load of
their app takes 5 to 30 s when the machine is busy, so do much in one window rather than little in many.
Use `b.open` and `b.reload`, not Playwright's own: when a container starts or stops on this machine, Chrome drops
all requests on their way (`ERR_NETWORK_CHANGED`) and their app comes up as an error page; these two load again then.

The join checks find our elements by these marks, so please set them:

| Element | Mark | Layer |
|---|---|---|
| ring of the spotlight | attribute `data-ring` | high |
| a question card | `ui.card({ role: "dialog" })`, buttons "Do it" and "Don't"; `tone: "danger"` for the red one | high |
| the way back to the chat from a page without it | a button named "Back to chat" | low |

## A new release of FINOS Workspace

Open a dashboard and look at the `hello` message, or run check 2: `selfcheck.failed` lists the names in
`core/selectors.js` that no longer match. Until they are mended the server leaves out the tools that need them,
and the rest goes on working. `chat.group` can be looked for only in a chat that shows a question, `chat.fullscreen`
only while the chat is open. `mayConnect()` has no name there, because an entry that is missing is an answer: run
check 18 with an account of type Admin or Developer.
