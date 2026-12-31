// The command `confirm`: the same question for a tool of the server that changes the workspace itself.

import { CommandError } from "../core/errors.js";
import { ask, spare } from "./consent.js";
import { misleads, reason } from "./deed.js";

const LONGEST = { title: 80, line: 160 };
const MOST_LINES = 8;
const bad = (message) => new CommandError("bad_args", message);

export async function confirm({ title, lines = [], why, class: kind }, { signal, id, deadline }) {
  if (kind !== "change" && kind !== "delete") throw bad("`class` must be change or delete.");
  if (typeof title !== "string" || !title.trim() || title.length > LONGEST.title) throw bad(`\`title\` must be a text of at most ${LONGEST.title} characters.`);
  // What does not fit is refused and not cut: the yes is given to what can be read on the card.
  if (!Array.isArray(lines) || lines.length > MOST_LINES || lines.some((line) => typeof line !== "string" || line.length > LONGEST.line)) {
    throw bad(`\`lines\` must be at most ${MOST_LINES} texts of at most ${LONGEST.line} characters.`);
  }
  if ([title, ...lines].some(misleads)) throw bad("`title` and `lines` hold hidden characters. Send plain text.");
  await ask({ kind, title: title.trim(), lines: lines.map((line) => line.trim()).filter(Boolean), why: reason(why) },
    { signal, id, deadline, leave: spare.word_ms });
  return { granted: true };
}
