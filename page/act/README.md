# act: tours, doing it for the user, the question

The part of the page that acts. Four commands (docs/contracts/screen-protocol.md, sections 4 to 6):
`tour`, `click`, `fill`, `confirm`. It uses `lead` to find and light things and provides no service.

The promise: **nothing is pressed or typed without the user's own real press on "Do it"**, unless it only
shows something. The page keeps it, whatever the server or the model says.

## The way of a deed

    never.js      may it be touched at all?      chat and our own cards → not_found; password, key, file, other site → blocked
    classify.js   what does it do?               none · change · delete, from the real control; unknown is change
    consent.js    ask()                          only for change and delete
    deed.js       still()                        after the yes: is it still the same control, and still allowed?
    press.js      the hands                      the events of a real press, the setter React listens to

`click.js` and `fill.js` go this way and nothing else calls the hands. One `fill` is one question.

- **When it asks** is one line: `mustAsk` in `consent.js`. Today every change asks, every time. Should one
  yes hold for the rest of an answer: remember `run` there, never for `delete`.
- **What takes something away** is a list of words in `classify.js` (`DELETES`), looked for in the names of
  the control and in the title of its dialog, so "Continue" in "Delete this backend?" is red too.
- **What a yes is**: a real press (`isTrusted`) on "Do it", after the card has stood in its place for 500 ms
  without moving, not within 700 ms of a key that was meant for a text, not by a key held down. Script-made
  presses do nothing. One function says whether a yes counts now (`counts` in `ask`), and the button looks that
  way in every frame: `aria-disabled` comes back when the card moves or somebody types.
- **What ends a question**: Don't, Esc, Stop, another page, the user pressing the control themselves
  (`declined`); no answer in its time (`consent_timeout`); the thing gone or changed (`page_changed`).
- **Stop on the card** is there while an answer runs, for the card lies over the chat's own Stop. It ends the
  question with `declined`, "The user stopped the answer.", and the answer with it (`stopRun`). For the keyboard it
  comes last, after both answers. A question of our own, or one that outlives its answer, has none.
- **After Stop nothing is begun**: until the server has heard of it, it goes on and may send more. The core answers
  every command of such an answer with `declined` (`stopCommands` in `core/commands.js`), so act needs no guard of its own.
- **How long a question stands**: 60 s, but never so long that its command runs out of time over it. It leaves
  25 s for the deed of a `click` or `fill` and 5 s for the word of a `confirm` (`spare` in `consent.js`, reckoned
  from the command's `deadline`). With less than 10 s for the user nothing is asked: `timeout`.
- **The event** `consent` `{ id, granted }` tells the server at once how each question ended; `id` is the command's.
- **A half-filled form is told as such**, also when time is up or the user pressed Stop. The core answers with the
  reason of the `signal` right then, so what is to be told goes into that reason: `wordAtEnd` in `deed.js`.

## Files

| File | What |
|---|---|
| `question.js` | How the question looks. At the foot of the chat box; beside its target when the chat is closed or the page has none. It changes seats while it stands |
| `light.js` | `keepLit(el)`: one thing lit for as long as a question or step stands. Gives way to a source chip or the agent's own `point`, and comes back |
| `beside.js` | `keepBeside(holder, card, …)`: a card that stays beside its thing while the page scrolls |
| `tour.js`, `tourcard.js` | The tour and its card. Lives in `tabMemory` (`tour`), so a reload comes back to the step |
| `tours/*.json` | Tours that come with the page. `{name}` and `{address}` are filled in; `missing` is said when the place is not there |
| `account.js` | Checks the saved agents and asks the account which tour to offer |
| `invite.js` | Offers the tour beside the chat and in the menu |
| `words.js` | "Press **Disconnect** for “49 Pilot”": made from the control, never from the model's words |
| `typing.js` | `typedWithin(ms)`, `writing(ms)`: is the user writing? Then no card takes the keyboard |

## Tours

- One light moves through all steps. A place that is not there yet is waited for while its page comes up
  (6 s), then looked for again every 0.9 s; the step mends itself when it appears.
- `tour_ended` goes out when the user finishes or stops it, also after a reload, with the run that began the
  tour. Not when the agent clears it or starts another one: the user has ended nothing then.
- A new built-in tour is a file in `tours/` and `startBuiltIn("its-name")` from `tour.js`.

## Who is invited

The invitation and the entry in the pill's menu are for accounts that
can add an agent (`core.selectors.mayConnect() === true`), in a browser that has not met ours. Nobody can add an
agent for somebody else, so an account of type User sees neither. While it is not known yet, nothing is shown.

- After their app has asked for its list, we ask the same address once. An account with the agent
  gets just the last step, where to pick it. An account without it gets the tour to add it.
  If the list is unknown, only the menu stays. It tries once more before starting the tour.
- The card stands beside the chat while that is open, floating or at the side; on at most three visits, and never
  again after "Not now". With the chat closed the menu is the way.
- A firm switches the card off with `OA_INVITE=0`, which the installer writes into `config.json` as `invite`. The
  entry in the menu stays: it is there for who looks for it.

## For whoever builds beside it

- `asDeed(command)` in `deed.js` gives the chat box back after a command that moved it, however it ends.
- Commands run one after the other (core), so a second one waits while a question stands. Give a command that may
  ask the time that `page/tools.json` names: 90 s for `click` and `fill`, 75 s for `confirm`. With less the user
  gets less time to answer, and under 35 s and 15 s the question is not asked at all.
- A card of ours is `.card[role=dialog]` when it asks, `[data-tour] .card` for a tour, `[data-invite] .card` for the invitation (low layer). `[data-tone=danger]` is the red one.
- Tests shorten the wait: `(await import("/our-agent/act/consent.js")).limits.answer_ms = 2000`.

## Checks

    node tests/page/act.test.mjs             everything (about 3 minutes)
    node tests/page/act.test.mjs 11 20 23    single checks

What they need is in `tests/page/README.md`. Check 9 is about an account of type User and only looks: it may run with
the state of one, and plays one with any other account.

"Do it" is only ever pressed for controls the test itself puts on the page, and for fields that are closed
without saving.
