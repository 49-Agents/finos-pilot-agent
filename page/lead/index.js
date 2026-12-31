// The part that leads: finds places on the page, reads what is on it, and shows them with a pointer,
// a ring and a note. Offers `targets`, `pointer` and `spotlight` to the other parts.

import * as note from "./note.js";
import { watchCites } from "./cites.js";
import { dismiss } from "./dismiss.js";
import { pointAt, take, watchUser } from "./point.js";
import * as light from "./pointer.js";
import { read } from "./read.js";
import * as spot from "./spotlight.js";
import { refs, resolve } from "./targets.js";

const HOLD_MS = 6000;
const LONGEST_HOLD_MS = 60000;

export function start(core) {
  const { CommandError, on, emit, provide, registerCommand, root, state } = core;
  root.styles(light.css + note.css + spot.css, "high");
  provide("targets", { resolve, refs });
  provide("pointer", light.pointer);
  provide("spotlight", spot.spotlight);
  on("route", () => refs.clear());
  watchUser();
  watchCites();

  registerCommand("read", read, { needs: ["page.workarea"] });
  registerCommand("dismiss", dismiss);

  registerCommand("point", async ({ target, note: text, dim = false, hold_ms: hold = HOLD_MS }, { signal }) => {
    if (text !== undefined && typeof text !== "string") throw new CommandError("bad_args", "`note` must be a text.");
    if (!Number.isFinite(hold) || hold < 0) throw new CommandError("bad_args", "`hold_ms` must be 0 to 60000.");
    const { found, box_moved } = await pointAt((options) => resolve(target, options), {
      note: text?.trim(), dim: dim === true, hold_ms: Math.min(hold, LONGEST_HOLD_MS), signal,
    });
    return { pointed_at: found.label, kind: found.kind, moved_tab: found.moved_tab, box_moved };
  }, { needs: ["page.workarea"] });

  // A tour belongs to another part: it ends on the event `clear`.
  registerCommand("clear", () => {
    const tour = Boolean(state.tour);
    const cleared = take();
    if (tour) emit("clear", { by: "agent" });
    return { cleared: tour ? [...cleared, "tour"] : cleared };
  });
}
