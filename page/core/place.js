// Where a card goes next to the thing it speaks about.

const right = (r) => r.x + r.width;
const bottom = (r) => r.y + r.height;
const clamp = (value, low, high) => Math.max(low, Math.min(value, Math.max(low, high)));

export function overlap(a, b) {
  const w = Math.min(right(a), right(b)) - Math.max(a.x, b.x);
  const h = Math.min(bottom(a), bottom(b)) - Math.max(a.y, b.y);
  return w > 0 && h > 0 ? w * h : 0;
}

/** Finds the place for a box of `size` {width, height} beside `anchor` (a rect in window
    coordinates): inside the window, off the anchor, and off the `avoid` rects as far as possible.
    Sides are tried in `order`; an earlier side wins when two are equally free.
    Returns { x, y, side, free }: side is "bottom" | "right" | "left" | "top" | "over"
    ("over": the anchor fills the window, the box lies on it); free is false when it still
    covers the anchor or an avoided rect. */
export function place(anchor, size, avoid = [], {
  gap = 14, margin = 12, order = ["bottom", "right", "left", "top"],
  view = { width: window.innerWidth, height: window.innerHeight },
} = {}) {
  const { width, height } = size;
  const maxX = view.width - width - margin;
  const maxY = view.height - height - margin;
  // Along the anchor's edge: its start, its middle, its end.
  const alongX = [anchor.x, anchor.x + (anchor.width - width) / 2, right(anchor) - width];
  const alongY = [anchor.y, anchor.y + (anchor.height - height) / 2, bottom(anchor) - height];
  const spots = {
    bottom: alongX.map((x) => ({ x, y: bottom(anchor) + gap })),
    top: alongX.map((x) => ({ x, y: anchor.y - gap - height })),
    right: alongY.map((y) => ({ x: right(anchor) + gap, y })),
    left: alongY.map((y) => ({ x: anchor.x - gap - width, y })),
  };
  let best = null;
  const weigh = (side, spot, rank, home = spot) => {
    const box = { x: clamp(spot.x, margin, maxX), y: clamp(spot.y, margin, maxY), width, height };
    const onAnchor = overlap(box, anchor);
    const onOthers = avoid.reduce((sum, rect) => sum + overlap(box, rect), 0);
    const pushed = Math.abs(box.x - home.x) + Math.abs(box.y - home.y);
    const cost = onAnchor * 4 + onOthers * 2 + pushed + rank * 40;
    if (!best || cost < best.cost) best = { x: box.x, y: box.y, side, free: onAnchor + onOthers === 0, cost, onAnchor };
  };
  // Each spot as it is, and moved just clear of every rect to avoid.
  const consider = (side, spot, rank) => {
    weigh(side, spot, rank);
    for (const rect of avoid) {
      for (const x of [rect.x - gap - width, right(rect) + gap]) weigh(side, { x, y: spot.y }, rank, spot);
      for (const y of [rect.y - gap - height, bottom(rect) + gap]) weigh(side, { x: spot.x, y }, rank, spot);
    }
  };
  order.forEach((side, rank) => spots[side].forEach((spot, i) => consider(side, spot, rank + i / 10)));
  if (best.onAnchor) {
    for (const x of [maxX, margin]) for (const y of [maxY, margin]) consider("over", { x, y }, order.length);
  }
  return { x: Math.round(best.x), y: Math.round(best.y), side: best.onAnchor ? "over" : best.side, free: best.free };
}
