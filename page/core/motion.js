// How things move. One table for every package; nothing else holds a duration or a curve.

export const ease = {
  enter: "cubic-bezier(.2,.8,.2,1)",
  exit: "cubic-bezier(.4,0,1,1)",
  snap: "cubic-bezier(.34,1.2,.64,1)",
};

export const ms = {
  boxOpen: 220,
  boxClose: 160,
  snap: 280,
  rest: 200,
  aside: 240,
  ring: 260,
  dim: 180,
  morph: 320,
  card: 160,
  reduced: 100,
};

/** How long the pointer glides over a distance in px. */
export const glide = (px) => Math.min(900, Math.round(300 + 0.5 * px));

const calm = window.matchMedia("(prefers-reduced-motion: reduce)");
/** Does the user ask for less motion? Asked anew each time: it can change while the page is open. */
export const reduced = () => calm.matches;

const still = (frame) => {
  const { transform, translate, scale, rotate, offsetDistance, ...rest } = frame;
  return rest;
};

/** Plays keyframes on an element and resolves when they are over: true when they ran to the end,
    false when they were cancelled. With reduced motion only opacity changes, in at most 100 ms.
    Also resolves in a hidden tab, where the browser stops drawing and never reports the end. */
export async function play(el, frames, { duration = ms.card, easing = ease.enter, fill = "none" } = {}) {
  let steps = frames;
  let time = duration;
  if (reduced()) {
    steps = frames.map(still);
    if (!steps.some((step) => "opacity" in step)) return true;
    time = Math.min(duration, ms.reduced);
  }
  const animation = el.animate(steps, { duration: time, easing, fill });
  const late = new Promise((done) => setTimeout(done, time + 80, true));
  return Promise.race([animation.finished.then(() => true, () => false), late]);
}

/** A card comes in: rises 8 px and fades. */
export const enter = (el) =>
  play(el, [{ opacity: 0, transform: "translateY(8px)" }, { opacity: 1, transform: "none" }]);

/** A card goes: fades where it stands. The element stays invisible until the caller removes it. */
export const leave = (el) =>
  play(el, [{ opacity: 1 }, { opacity: 0 }], { easing: ease.exit, fill: "forwards" });

export const motion = { ease, ms, glide, reduced, play, enter, leave };
