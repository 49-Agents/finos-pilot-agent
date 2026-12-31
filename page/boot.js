/* The one tag in the page: classic, small, synchronous, before their app.
   1. Puts the chat box back where it was, before the first paint.
   2. Lets our hook see the requests their app sends to a custom agent. Nothing else is looked at.
   3. Loads the rest.
   When anything of ours fails to load, all of it is taken back and the page is theirs alone. */
(() => {
  const html = document.documentElement;
  const base = new URL(".", document.currentScript.src);
  const RELAY = /\/custom-copilot\/[^/?#]+\/relay\?/;
  const LOAD_WAIT_MS = 1500;

  // `oa.box` is written by box/: { attributes: { name: value }, properties: { name: value } }
  // becomes data-oa-<name> and --oa-<name> on <html>. box.css is keyed on them.
  const placed = [];
  try {
    const { attributes = {}, properties = {} } = JSON.parse(localStorage.getItem("oa.box")) ?? {};
    for (const [name, value] of Object.entries(attributes)) {
      html.setAttribute(`data-oa-${name}`, value);
      placed.push(() => html.removeAttribute(`data-oa-${name}`));
    }
    for (const [name, value] of Object.entries(properties)) {
      html.style.setProperty(`--oa-${name}`, value);
      placed.push(() => html.style.removeProperty(`--oa-${name}`));
    }
  } catch { /* storage closed or an old shape: the box starts at its rest place */ }

  const sheet = document.createElement("link");
  sheet.rel = "stylesheet";
  sheet.href = new URL("box/box.css", base).href;
  sheet.setAttribute("blocking", "render");
  document.head.append(sheet);

  const theirFetch = window.fetch;
  let hook = null;
  let failed = false;
  const loaded = import(new URL("main.js", base).href)
    .then((main) => main.start({ fetch: theirFetch.bind(window) }))
    .then((started) => { hook = started; })
    .catch((error) => {
      failed = true;
      sheet.remove();
      for (const undo of placed) undo();
      console.warn("[our-agent] not started, the page works without it:", error);
    });

  window.fetch = function (input, init) {
    const url = typeof input === "string" ? input : (input?.url ?? String(input));
    if (failed || !RELAY.test(url)) return theirFetch.apply(this, arguments);
    const send = () => theirFetch.call(window, input, init);
    if (hook) return hook({ url, input, init }, send);
    return Promise.race([loaded, new Promise((go) => setTimeout(go, LOAD_WAIT_MS))])
      .then(() => (hook ? hook({ url, input, init }, send) : send()));
  };
})();
