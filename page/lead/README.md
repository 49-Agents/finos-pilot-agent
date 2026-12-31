# lead: find, read, point, spotlight

Commands `read`, `point`, `clear`, `dismiss`; services `targets`, `pointer`, `spotlight`; a click on a source
in an answer lights the widget it came from. The shapes are in `../README.md` and in the screen protocol,
sections 3 and 4. This file holds only what the other parts need beyond them.

| File | Holds |
|---|---|
| `targets.js` | from a target text to an element; refs; going to a widget's tab |
| `elements.js` | what an element is to a reader: visible, names, kind, state, secret; the open dialog or menu |
| `widgets.js` | the widgets of the open tab: name, state, in view |
| `view.js` | the part that can be seen, scrolling to it, the box stepping aside, what covers it |
| `young.js` | a page that has just opened is not complete yet: look again before saying "not there" |
| `cites.js` `home.js` | a click on a source: which widget it is, and where that stands when nobody has said |
| `point.js` | "show me" as one deed; the user's own press ends it |
| `pointer.js` `spotlight.js` `note.js` `track.js` | what is drawn, and the one loop that keeps it on its element |

## For the part `act`

- `services.targets.resolve(target, { signal, stay })`: `stay: true` does not change the tab or page. Besides the
  codes in `../README.md` it throws `bad_args` (no target) and `not_visible` (a named place that is folded away).
- `@chat.…` places are found, for pointing. Everything else in the chat is `not_found`. **Before pressing or
  typing, refuse what lies in the chat panel yourself.**
- `coveredBy(el)` of `view.js` says in words what lies on an element, or `null`: ask it before a press.
  `bring(el, { signal })` scrolls there and moves the box off; `pointer.moveTo` and `spotlight.show` do it too.
- `forbidden(el)`, `secret(el)`, `kindOf(el)`, `label(el)`, `openLayer()` of `elements.js` are the one answer to
  what a password, key or file field is, what kind a control is, what it is called and which dialog is open.
- `spotlight.show(el, …)` while something is lit moves the light over in 320 ms: do not call `clear()` between two
  steps of a tour. `show` and `moveTo` resolve with `false` when another one began meanwhile.
- `clear` ends a tour with the event `clear` (`{ by: "agent" }`): listen with `on("clear", …)` and set `tour` to
  `null`. It is sent only while `state.tour` is set.
- A press of the user ends what `point` shows. What you show with the services stays until you clear it.
- Our things lie under your cards: a card in `root.high` needs no `z-index`.
- For tests: `[data-ring]` is the ring, `[data-pointer]` the pointer; its `.pointer-body` starts at the tip.
