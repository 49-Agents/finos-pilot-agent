// The command `click`: presses one control for the user.

import { CommandError } from "../core/errors.js";
import { services } from "../core/services.js";
import { controlOf, label, openLayer } from "../lead/elements.js";
import { classOfPress, isOpener } from "./classify.js";
import { ask, mustAsk } from "./consent.js";
import { reach, reason, rest, seek, stay, still } from "./deed.js";
import { press } from "./press.js";
import { sentence } from "./words.js";

export async function click({ target, why }, { signal, run, id, deadline }) {
  const because = reason(why);
  const found = await seek(target, { signal });
  let { el } = found;
  // A text or a heading does nothing when it is pressed. Rows that open something show a hand.
  if (!controlOf(el) && getComputedStyle(el).cursor !== "pointer") {
    throw new CommandError("not_found", `"${found.label}" is a text and not a control. Read the page to see its controls.`);
  }
  if (el.tagName === "SELECT") throw new CommandError("bad_args", `"${found.label}" is a list: choose in it with screen_fill.`);
  const name = label(el) || found.label;
  await reach(el, name, { signal });

  const kind = classOfPress(el);
  const title = sentence(el);
  const before = openLayer();
  const path = window.location.pathname;
  const opener = isOpener(el);
  let light = null;
  if (mustAsk({ kind, run })) light = await ask({ kind, title, why: because }, { el, itself: () => el, signal, id, deadline });
  else await services.pointer.moveTo(el);
  try {
    signal.throwIfAborted();
    el = still(light?.element() ?? el, (now) => classOfPress(now) === kind && sentence(now) === title);
    await reach(el, name, { signal });
    signal.throwIfAborted();
    await press(el);
    if (!light) stay();
  } finally {
    light?.end();
  }
  return { clicked: name, asked: kind, ...await rest(before, path, { signal, opener }) };
}
