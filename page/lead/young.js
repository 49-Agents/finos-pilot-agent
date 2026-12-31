// A page that has just opened is not complete: its tables and lists come after it, some of them late
// and without any sign before. For a few seconds we look again before we believe that a thing is not there.

import { on } from "../core/services.js";

const YOUNG_MS = 6000;
const LATE_MS = 2500;

let arrived = performance.now();
on("route", () => { arrived = performance.now(); });

/** Did the user or the agent come to this page only now? */
export const young = () => performance.now() - arrived < YOUNG_MS;

/** Waits until `there()` is true, 2.5 s at most. */
export async function comes(there, signal) {
  const end = performance.now() + LATE_MS;
  while (!there() && performance.now() < end) {
    await new Promise((done) => setTimeout(done, 120));
    signal?.throwIfAborted();
  }
}
