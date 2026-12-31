// One loop for everything that stays on an element: called before each drawn frame, only while
// something is shown. Scrolling, resizing and their re-renders need no listeners of their own.

const watchers = new Set();
let running = false;

function frame() {
  for (const look of [...watchers]) {
    try { look(); } catch (error) {
      watchers.delete(look);
      console.error("[our-agent] following an element:", error);
    }
  }
  if (watchers.size) requestAnimationFrame(frame);
  else running = false;
}

/** Calls `look()` now and before every frame. Returns the function that ends it. */
export function everyFrame(look) {
  look();
  watchers.add(look);
  if (!running) {
    running = true;
    requestAnimationFrame(frame);
  }
  return () => watchers.delete(look);
}

/** Runs from 0 to 1 along a curve of motion.js, for what is drawn by us frame by frame. */
export function clock(duration, easing) {
  const run = new Animation(new KeyframeEffect(null, null, { duration, easing, fill: "both" }));
  run.play();
  return () => run.effect.getComputedTiming().progress ?? 1;
}
