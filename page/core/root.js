// Our own two layers. They are shadow roots on <html>, beside <body>: their app never sees them,
// their styles do not reach in, and their re-renders cannot remove them.
//   low   above the page, under their dialogs (z-index 40): pill, header button, grips
//   high  above everything: pointer, spotlight, cards

import { BASE } from "./config.js";
import { on } from "./services.js";
import { state } from "./state.js";
import { readableTheme } from "./theme.js";

const Z = { low: 39, high: 2147483000 };

export const root = {
  /** @type {ShadowRoot} */ low: null,
  /** @type {ShadowRoot} */ high: null,
  /** Resolves when the shared styles are in both layers. Show nothing before. */
  ready: null,
  styles,
};

/** Adds a package's own CSS (a text) to a layer: "low", "high", or both when left out. */
function styles(css, layer) {
  const sheet = new CSSStyleSheet();
  sheet.replaceSync(css);
  for (const name of layer ? [layer] : ["low", "high"]) {
    root[name].adoptedStyleSheets = [...root[name].adoptedStyleSheets, sheet];
  }
}

export function mountRoot(fetch) {
  const hosts = ["low", "high"].map((name) => {
    const host = document.createElement("oa-layer");
    host.dataset.layer = name;
    host.style.cssText = `position:fixed;inset:0;z-index:${Z[name]};pointer-events:none;`;
    root[name] = host.attachShadow({ mode: "open" });
    document.documentElement.append(host);
    return host;
  });

  // A press or focus in a card must not count as "outside" for a dialog of theirs that is open
  // underneath: it would close, or take the focus back.
  for (const type of ["pointerdown", "mousedown", "touchstart", "focusin"]) {
    hosts[1].addEventListener(type, (event) => event.stopPropagation(), { passive: true });
  }

  const paint = () => {
    const colours = readableTheme();
    for (const host of hosts) {
      host.dataset.theme = state.theme;
      for (const [name, value] of Object.entries(colours)) host.style.setProperty(name, value);
    }
  };
  on("theme", paint);

  root.ready = fetch(new URL("core/ui.css", BASE), { cache: "no-cache" })
    .then((answer) => {
      if (!answer.ok) throw new Error(`ui.css: HTTP ${answer.status}`);
      return answer.text();
    })
    .then((css) => {
      styles(css);
      paint();
      // A firm's stylesheet can arrive after us; its colours are read again once all is loaded.
      if (document.readyState !== "complete") window.addEventListener("load", paint, { once: true });
    });
  return root.ready;
}
