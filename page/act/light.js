// Keeps one thing lit for as long as a question or a tour step stands. The light is shared: when the
// agent points at something else meanwhile, or the user presses a source in an answer, that goes
// first and ours comes back after it.

import { root } from "../core/root.js";
import { services } from "../core/services.js";
import { turnNow } from "../lead/spotlight.js";
import { visible } from "../lead/elements.js";
import { again } from "../lead/targets.js";
import { grow, shown } from "../lead/view.js";

const LOOK_MS = 150;
/** Their app takes elements out and puts new ones in; this long a thing may be away. */
const GONE_MS = 600;
const RING = 6;

const somethingIsLit = () => Boolean(root.high.querySelector("[data-ring]"));

/** Lights `el` and keeps it lit until end(). Returns
      ready      resolves when the pointer has arrived and the ring stands
      to(el)     moves on to another thing; resolves when it is there
      element()  the element now: their app may have put a new one in its place
      rect()     what the ring takes up, or null while it cannot be seen
      theirs()   whether somebody else's light is on
      end()      lets go
    point: where the pointer goes, when that is not the middle of the thing itself, like the first field
    of a form. lost() is called once when the thing is no longer on the page. */
export function keepLit(el, { dim = true, point = null, lost } = {}) {
  let own = el;
  let tip = point;
  let round = 0;
  /** The number of our light, 0 while the pointer is still on its way. */
  let mine = 0;
  let goneSince = 0;
  let away = false;
  /** The pointer is walking there now: a second start would only send it off again. */
  let coming = false;

  async function light() {
    const now = ++round;
    coming = true;
    try { await walk(now); } finally { if (now === round) coming = false; }
  }
  async function walk(now) {
    // From one thing to the next pointer and light move together; the first time the ring closes
    // around the thing once the pointer is there.
    const together = somethingIsLit();
    const arrived = services.pointer.moveTo(tip?.isConnected ? tip : own);
    if (!together) await arrived;
    if (now !== round) return;
    const stands = services.spotlight.show(own, { dim, hold_ms: 0 });
    mine = turnNow();
    away = false;
    await Promise.all([arrived, stands]);
  }

  const timer = setInterval(() => {
    if (goneSince === Infinity) return;
    if (!own.isConnected || !visible(own)) {
      const next = own.isConnected ? null : again(own);
      if (!next) {
        goneSince ||= performance.now();
        if (performance.now() - goneSince < GONE_MS) return;
        goneSince = Infinity;
        lost?.();
        return;
      }
      own = next;
    }
    goneSince = 0;
    if (coming || !mine || turnNow() === mine) return;
    away = somethingIsLit();
    if (!away) light().catch(() => {});
  }, LOOK_MS);

  return {
    ready: light(),
    to(next) {
      own = next;
      tip = null;
      goneSince = 0;
      return light();
    },
    element: () => own,
    rect() {
      const part = own.isConnected ? shown(own) : null;
      return part && grow(part, RING);
    },
    theirs: () => away,
    /** Has the thing gone for good? Then nothing is lit any more; to() goes on with another one. */
    gone: () => goneSince === Infinity,
    end() {
      if (round === Infinity) return;
      round = Infinity;
      clearInterval(timer);
      // Also when it never stood: the pointer is on its way then.
      if (!mine || turnNow() === mine) services.spotlight.clear();
    },
  };
}
