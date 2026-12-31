# live: the answer while it is written

Their chat draws answer text only as a finished message. This part keeps one message
of ours, `[data-oa-answer]`, as the last group of their list, lets the text grow in it, and gives its place to
their message in the task in which that one is added. Its only source is the event `answer` (`../README.md`).
It registers no command and offers no service. `state.live_text` says whether it is at work.

| File | Holds |
|---|---|
| `index.js` | the start, the styles, `live_text`: true from the start, false for good when their page does not fit |
| `swap.js` | the answers by chat, which chat is open, what their app has drawn, the change |
| `mirror.js` | our one message: showing, growing, giving way, the user's selection |
| `markdown.js` | from text to a tree, read as their chat reads it; with `open`, no raw sign is ever shown |
| `render.js` | from the tree to their elements. **Every class name of theirs that this part needs is here** |
| `parts.js` | citations and artifacts: the markers their app writes, the names on the chips, the heights kept free |
| `follow.js` | the list stays at its end until the user scrolls up |
| `settle.js` | a block that has to stand elsewhere glides there, in our message and in theirs |
| `veil.js` | the last words flow in although their message already holds them: a text highlight, no element |
| `cut.js` | the status below an incomplete answer, kept by chat id and message counts in the browser |
| `keep.js` | the text over a reload |

## How it knows what their app has drawn

It counts. An answer is a list of pieces, one per `commit` with text; `before` is how many messages the list had
when the answer began. The messages beyond that are the pieces already drawn. So nothing has to be noticed at the
right moment: closed chat, full screen, another page, another chat and back all end in the same count.

A message of theirs is recognised by the class names of its text, which must be exactly those in `render.js`. After
a new release that draws answers otherwise, none is recognised at the end of the first answer; then the part says
so in the console, sets `live_text` to false, and the server cuts the answer into messages as before. To repair it,
compare `render.js` with what their app draws, and take new samples for `tests/page/fixtures/live/markup.json`.

## An answer that comes all at once

With the CLI provider the text after a tool call arrives whole, and the end with it. Their message is then drawn
in the same moment. It flows in all the same, in about half a second: its words are hidden by a text highlight
(`veil.js`) and shown from the top on. Nothing in their message is changed for that.

## For the other parts

- While an answer runs `<html>` carries `data-oa-live`. Never pick a child of their list by its place.
- Chips in our message match `chat.citation`: a click on one lights its widget already while the answer is written.
- A new card in `plugin/agent-kit` belongs into `CARD_ROWS` in `parts.js`, with its rows, or its place is too low
  until their app has drawn it.

## What is seen of the change

Nothing of the text, in place or size. In their chat the place of a block depends on what comes later: a plain
paragraph has a margin and one with a chip or bold words none, and the first block has none while it is alone. So a
block can have to stand up to 10 px elsewhere when more of the text comes, also with their message. It never jumps
there: `settle.js` lets it glide, with a rule in a sheet of our own, for 160 ms. With reduced motion it stands there at
once. A heading is never all that comes, so it has its margin from its first word on.

Two things are easily taken for a jump. The list glides to its end by up to 52 px in a frame (`follow.js`); measure a
place within one frame, as `tests/page/fixtures/join/change.mjs` does.

These four things their app draws with libraries we do not load twice: the colours in code, SQL (which it also lays
out anew, so its height can change), formulas, and footnotes.
