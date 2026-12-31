// Where the box and the pill stand. Arithmetic on rects in window coordinates; nothing here reads or
// changes the page, so every rule of the placement can be tried without one.
//
// A place is a corner and, when the user let go away from the edges, the distance to it:
//   { side: "right" | "left", edge: "top" | "bottom", dx, dy }   dx and dy null: snapped to the corner
// So the box keeps its distance to the nearer edges when the window changes.
// A view is the page's part of the window (without their sidebar) and the height under its buttons:
//   { x, y, width, height, rest }

import { overlap } from "../core/place.js";

export const MARGIN = 24;
/** Released this near to an edge, the box goes to the corner. */
const SNAP = 48;
/** Nothing of ours comes nearer to the window's edge. */
const EDGE = 8;
/** What the tallest page header takes with its buttons. The box is as high as fits under it, so its
    height stays the same from page to page. */
const HEADER = 176;

export const LIMITS = { width: [340, 760], height: [320, 1600] };
export const HOME = { side: "right", edge: "top", dx: null, dy: null };
/** width and height the user has pulled to; null for the height that fits. */
export const SIZE = { width: 420, height: null };
/** Higher than this the box is a wall and no longer a window beside the work. */
const TALLEST = 800;

/** A kept place that is still one, or null. */
export function asPlace(value) {
  const { side, edge, dx, dy } = value ?? {};
  const distance = (each) => each === null || Number.isFinite(each);
  const right = ["left", "right"].includes(side) && ["top", "bottom"].includes(edge) && distance(dx) && distance(dy);
  return right ? { side, edge, dx, dy } : null;
}

const clamp = (value, low, high) => Math.max(low, Math.min(value, Math.max(low, high)));
const right = (r) => r.x + r.width;
const bottom = (r) => r.y + r.height;

/** The box at its place: a rect in whole pixels, inside the window. */
export function boxRect({ side, edge, dx, dy }, size, view) {
  const width = clamp(size.width, LIMITS.width[0], Math.min(LIMITS.width[1], view.width - 2 * EDGE));
  const start = edge === "top" ? dy ?? view.rest : dy ?? MARGIN;
  const end = edge === "top" ? MARGIN : EDGE;
  const wanted = size.height ?? Math.min(TALLEST, view.height - HEADER - MARGIN);
  const height = clamp(wanted, LIMITS.height[0], Math.min(LIMITS.height[1], view.height - start - end));
  const x = side === "right" ? right(view) - width - (dx ?? MARGIN) : view.x + (dx ?? MARGIN);
  const y = edge === "top" ? start : view.height - height - start;
  return {
    x: Math.round(clamp(x, EDGE, right(view) - width - EDGE)),
    y: Math.round(clamp(y, EDGE, view.height - height - EDGE)),
    width: Math.round(width),
    height: Math.round(height),
  };
}

/** The corner a rect is nearest to: by its way to where it would rest at the top and at the bottom, for
    the box is higher than half the window. */
const nearestCorner = (rect, view, top) => ({
  side: rect.x + rect.width / 2 < view.x + view.width / 2 ? "left" : "right",
  edge: Math.abs(rect.y - top) <= Math.abs(rect.y - (view.height - MARGIN - rect.height)) ? "top" : "bottom",
});

/** The place of a box that was let go here. */
export function dropped(rect, view) {
  const corner = nearestCorner(rect, view, view.rest);
  const gaps = {
    left: rect.x - view.x, right: right(view) - right(rect), top: rect.y, bottom: view.height - bottom(rect),
  };
  if (Math.min(...Object.values(gaps)) <= SNAP) return { ...corner, dx: null, dy: null };
  return { ...corner, dx: Math.round(gaps[corner.side]), dy: Math.round(gaps[corner.edge]) };
}

/** The place of a pill that was let go here: always a corner. */
export const droppedPill = (rect, view) => ({ ...nearestCorner(rect, view, PILL_TOP), dx: null, dy: null });

/** A rect that is being dragged, kept inside the window. */
export const held = (rect, view) => ({
  ...rect,
  x: Math.round(clamp(rect.x, EDGE, right(view) - rect.width - EDGE)),
  y: Math.round(clamp(rect.y, EDGE, view.height - rect.height - EDGE)),
});

const grown = (r, by) => ({ x: r.x - by, y: r.y - by, width: r.width + 2 * by, height: r.height + 2 * by });

/** The free spot nearest to `home` for a rect of that size: inside `room`, `gap` px off every obstacle.
    Beside something is where the nearest free spot always is, so only those are tried. `rise`: how many
    px to the side one px up or down is worth. Returns the rect, or null when there is none. */
function nearest(home, room, obstacles, gap, rise = 1) {
  const blocked = obstacles.map((each) => grown(each, gap));
  const { width, height } = home;
  const inRoom = (x, y) => x >= room.x && y >= room.y && x + width <= right(room) && y + height <= bottom(room);
  const xs = [home.x, room.x, right(room) - width, ...blocked.flatMap((each) => [each.x - width, right(each)])];
  const ys = [home.y, room.y, bottom(room) - height, ...blocked.flatMap((each) => [each.y - height, bottom(each)])];
  let best = null;
  for (const x of new Set(xs)) {
    for (const y of new Set(ys)) {
      const way = Math.hypot(x - home.x, (y - home.y) * rise);
      if ((best && way >= best.way) || !inRoom(x, y)) continue;
      if (blocked.every((each) => !overlap({ x, y, width, height }, each))) best = { x, y, way };
    }
  }
  return best && { x: Math.round(best.x), y: Math.round(best.y), width, height };
}

const roomOf = (view, margin) => ({
  x: view.x + margin, y: margin, width: view.width - 2 * margin, height: view.height - 2 * margin,
});

/** Lower than this the chat cannot be read, and it hides instead. */
const LOWEST_ASIDE = 400;
const ASIDE_GAP = 14;

/** Where the box goes to uncover `target`: the nearest place beside it, or, when it is too high for any
    place, over or under the target and as low as it has to be. null when there is no room for it. */
export function besideTarget(rect, target, view) {
  const room = roomOf(view, 2 * EDGE);
  const free = nearest(rect, room, [target], ASIDE_GAP);
  if (free) return free;
  const under = bottom(target) + ASIDE_GAP;
  const spots = [
    { ...rect, y: room.y, height: target.y - ASIDE_GAP - room.y },
    { ...rect, y: under, height: bottom(room) - under },
  ].sort((a, b) => b.height - a.height);
  if (spots[0].height < LOWEST_ASIDE) return null;
  return { ...spots[0], y: Math.round(spots[0].y), height: Math.floor(spots[0].height) };
}

/** In the middle of the header bar their pages have. */
const PILL_TOP = 16;
const PILL_GAP = 6;
/** It rather stays in the row of the page's buttons than hang between that and the next. */
const PILL_RISE = 3;
/** Further away than this from the corner nobody looks for the pill. */
export const PILL_REACH = 420;

/** The pill in its corner, at the free spot nearest to it. `size` is what the pill takes up; `obstacles` are the
    controls around the corner. `line`: a line of the page it rather stands in, with what is `taken` in it. */
export function pillRect({ width, height }, { side, edge }, view, obstacles, line = null) {
  const home = {
    x: side === "right" ? right(view) - MARGIN - width : view.x + MARGIN,
    y: edge === "top" ? PILL_TOP : view.height - MARGIN - height,
    width, height,
  };
  let floor = EDGE;
  if (line) {
    const y = Math.max(EDGE, line.middle - height / 2);
    const inLine = nearest({ ...home, y }, { x: line.x, y, width: line.width, height }, line.taken, PILL_GAP);
    if (inLine && Math.abs(inLine.x - home.x) <= PILL_REACH) return inLine;
    if (line.frameHead) {
      floor = Math.min(view.height - EDGE - height, bottom(line.frameHead) + PILL_GAP);
      home.y = Math.max(home.y, floor);
    }
    // A long widget title can fill even the round end's place. Keep the title clear
    // when falling back to the usual free spot around the corner.
    obstacles = [...obstacles, ...line.taken.filter((r) => r.y < line.middle + height / 2 && bottom(r) > line.middle)];
  }
  // A page without a widget header may still have buttons in this row.
  if (!line && edge === "top") {
    const row = obstacles.find((r) => r.height >= 16 && r.height <= 44 &&
      Math.abs(r.y + r.height / 2 - (PILL_TOP + height / 2)) <= 10);
    if (row) home.y = Math.round(row.y + (row.height - height) / 2);
  }
  const room = roomOf(view, EDGE);
  room.height -= floor - room.y;
  room.y = floor;
  return nearest(home, room, obstacles, PILL_GAP, PILL_RISE) ?? home;
}

/** Does it lie on one of them? */
export const covers = (rect, others) => others.some((each) => overlap(rect, each) > 0);
