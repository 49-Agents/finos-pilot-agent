// The two colours of the firm that we also write with, made readable: its brand colour, which we write on as
// well, and its colour for errors. A firm may pick any. Every other colour is taken over as it is by ui.css.

const pen = () => document.createElement("canvas").getContext("2d", { willReadFrequently: true });
let canvas = null;

/** Any CSS colour as [r, g, b], 0 to 255; null when the browser does not know it. */
export function rgb(colour) {
  canvas ??= pen();
  canvas.clearRect(0, 0, 1, 1);
  canvas.fillStyle = "#010203";
  canvas.fillStyle = colour;
  if (canvas.fillStyle === "#010203") return null;
  canvas.fillRect(0, 0, 1, 1);
  return [...canvas.getImageData(0, 0, 1, 1).data.slice(0, 3)];
}

const light = (channel) => {
  const c = channel / 255;
  return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
};
const luminance = ([r, g, b]) => 0.2126 * light(r) + 0.7152 * light(g) + 0.0722 * light(b);

/** Contrast of two colours, 1 to 21. Text needs 4.5. */
export function contrast(a, b) {
  const [high, low] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (high + 0.05) / (low + 0.05);
}

const mix = (from, to, part) => from.map((channel, i) => Math.round(channel + (to[i] - channel) * part));
const css = (colour) => `rgb(${colour.join(" ")})`;

/** Moves `colour` towards `end` in small steps until it reads on `ground`. */
function until(colour, end, ground, needed = 4.6) {
  for (let part = 0; part <= 1; part += 0.05) {
    const moved = mix(colour, end, part);
    if (contrast(moved, ground) >= needed) return moved;
  }
  return end;
}

const WHITE = [255, 255, 255];
const BLACK = [0, 0, 0];

/** The brand colour for each use and the red for text, as custom properties for our layers. */
export function readableTheme(element = document.documentElement) {
  const own = getComputedStyle(element);
  const dark = element.classList.contains("dark");
  const read = (name, fallback) => rgb(own.getPropertyValue(name).trim() || fallback) ?? rgb(fallback);
  const brand = read("--color-main-100", "#0086bf");
  const card = read("--surface-card", dark ? "#123244" : "#e7f2f8");
  const danger = read("--alert-error", dark ? "#ef5555" : "#b91c1c");
  // Text on a filled button: white where the brand can carry it with little darkening, else black.
  const onWhite = until(brand, BLACK, WHITE);
  const keepsBrand = contrast(onWhite, brand) < 1.6;
  const label = keepsBrand ? WHITE : BLACK;
  return {
    "--oa-brand": css(brand),
    "--oa-brand-fill": css(keepsBrand ? onWhite : until(brand, WHITE, BLACK)),
    "--oa-brand-label": css(label),
    // Brand coloured text and thin lines on a card, and a warning in words.
    "--oa-brand-text": css(until(brand, dark ? WHITE : BLACK, card)),
    "--oa-danger-text": css(until(danger, dark ? WHITE : BLACK, card)),
  };
}
