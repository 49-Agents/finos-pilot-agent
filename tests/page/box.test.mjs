// Package box: the floating chat and its pill. node tests/page/box.test.mjs [number …]   one line per check.
// Uses the shared copy of FINOS Workspace, a signed-in test account (OA_STATE) and the fake agent of
// harness/agent.mjs. Creates chats and nothing else.
// Loading their app is what takes the time: the checks marked `shares` run one after the other in one window.

import assert from "node:assert/strict";
import fs from "node:fs/promises";
import path from "node:path";
import { PAGE_DIR, openBrowser as openTestBrowser } from "./harness/browser.mjs";
import { firstDashboard, newChat, pause, until, widgetsLoaded } from "./harness/steps.mjs";

// Keep every picture of this round together with the requested prefix.
async function openBrowser(options) {
  const b = await openTestBrowser(options);
  // A narrow grid can persist a one-column layout. Keep dashboard writes inside this browser.
  await b.context.route("**/app/dash/sync", (route) => route.request().method() === "POST"
    ? route.fulfill({ json: {} }) : route.fallback());
  const shot = b.shot;
  b.shot = (name, ...rest) => shot(`s10c-${name}`, ...rest);
  return b;
}

const WIDE = { width: 1500, height: 950 };
const ROOMY = { width: 1900, height: 950 };
const PANEL = '[data-panel-id="right-panel"]';
const OPENERS = [["/app/ai", "Add Agent"], ["/app/connections", "Connect Backend"], ["/app/widgets", "Add Data"]];

const results = [];
const check = (n, name, run, shares = false) => ({ n, name, run, shares });

/** What a test asks and does with the box, on one window. */
function boxOf(b) {
  const { page } = b;
  const service = (member, ...args) => page.evaluate(async ([member, args]) => {
    const { services } = await import("/our-agent/core/services.js");
    return services.box[member](...args);
  }, [member, args]);
  /** Resolves when nothing of ours moves any more. */
  const still = () => page.waitForFunction((selector) => {
    const low = document.querySelector("oa-layer[data-layer=low]")?.shadowRoot;
    const moving = [document.querySelector(selector), ...(low?.querySelectorAll("*") ?? [])]
      .flatMap((el) => el?.getAnimations() ?? []);
    return moving.every((each) => ["pill-turn", "pill-breathe"].includes(each.animationName));
  }, PANEL);
  const rects = () => page.evaluate((selector) => {
    const low = document.querySelector("oa-layer[data-layer=low]").shadowRoot;
    const rect = (el) => {
      if (!el) return null;
      const { x, y, width, height } = el.getBoundingClientRect();
      return { x, y, width, height };
    };
    return {
      panel: rect(document.querySelector(selector)),
      frame: rect(low.querySelector(".frame")),
      middle: rect(document.querySelector('[data-panel-id="middle-panel"]')),
      sidebar: rect(document.querySelector("#sidebar")),
      handle: rect(document.querySelector("#center-right-group > [data-panel-resize-handle-id]")),
    };
  }, PANEL);
  return {
    service, still, rects,
    state: () => service("state"),
    async set(state) {
      await service("set", state);
      await still();
    },
    /** To a page as a click in their sidebar would, until it has come to rest. */
    go: (path) => page.evaluate(async (to) => {
      const { app } = await import("/our-agent/core/selectors.js");
      const { settle } = await import("/our-agent/core/settle.js");
      if (window.location.pathname + window.location.search !== to) app.go(to);
      await settle({ first: 1500, quiet: 500 });
    }, path),
    pill: page.locator(".pill-main"),
    close: page.locator('[aria-label="Close Agent"]'),
    /** Their button for full screen. */
    full: page.locator('#ws-copilot-header-buttons button:has(use[href$="#maximize-01"], use[href$="#minimize-01"])'),
    dock: page.locator(".dock"),
    async drag(from, to) {
      await page.mouse.move(from.x, from.y);
      await page.mouse.down();
      for (let i = 1; i <= 8; i += 1) {
        await page.mouse.move(from.x + ((to.x - from.x) * i) / 8, from.y + ((to.y - from.y) * i) / 8);
      }
      await page.mouse.up();
      await still();
    },
  };
}

/** What the pill tells a screen reader of the last answer. */
const news = (b) => b.page.locator("oa-layer .unseen[role=status]").textContent();

/** The rects that lie on each other. */
const overlap = (a, b) => a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;

/** What the pill is called, what its tip says, and what its menu offers. */
async function wordsOf({ page }) {
  const pill = page.locator(".pill-main");
  await page.mouse.move(700, 500);
  await pill.hover();
  await page.locator(".tip").waitFor();
  const [name, tip] = [await pill.getAttribute("aria-label"), await page.locator(".tip").innerText()];
  await pill.click({ button: "right" });
  const items = page.getByRole("menuitem");
  await items.first().waitFor();
  const menu = await items.allInnerTexts();
  await page.keyboard.press("Escape");
  await items.first().waitFor({ state: "detached" });
  return { name, tip, menu };
}

/** This window plays an account of type User: their own app then draws what such an account sees. */
const asUserAccount = ({ context }) => context.route(/\/app\/(session|access|dash\/validate-and-sync)$/, async (route) => {
  const response = await route.fetch();
  const json = await response.json().catch(() => null);
  const holder = json?.access ?? json;
  if (holder?.user_type) holder.user_type = "User";
  return json ? route.fulfill({ response, json }) : route.fulfill({ response });
});

/** Their chat is there when an agent is connected or their built-in one is on. This window gets a copy that has
    neither: both answers are played here, and nothing reaches the account. */
async function withoutChat({ context }) {
  await context.route(/^https?:\/\/[^/]+\/config\.js$/, async (route) => {
    const response = await route.fetch();
    const body = `${await response.text()}\nwindow.__APP_CONFIG__.copilot.defaultCopilot = false;`;
    return route.fulfill({ response, body });
  });
  await context.route(/\/app\/custom-copilot(\/.*)?$/, (route) => route.fulfill({ json: [] }));
  await context.addInitScript(() => localStorage.removeItem("copilot"));
}

let shared = null;
/** The window of the checks that share one, on a dashboard: { b, box, dashboard }. */
const sharedWindow = () => (shared ??= (async () => {
  const b = await openBrowser({ viewport: WIDE });
  const { id, tab } = await firstDashboard(b);
  return { b, box: boxOf(b), dashboard: `/app/${id}?tab=${tab}` };
})());

/** The controls of the open page whose middle is covered by something of ours, and how many it has. */
const covered = (page) => page.evaluate((selector) => {
  const controls = document.querySelectorAll("a[href], button, input, select, textarea, [role=button], [role=tab], [role=combobox]");
  const chat = document.querySelector(selector);
  const found = [];
  let count = 0;
  for (const el of controls) {
    if (chat?.contains(el) || !el.checkVisibility({ visibilityProperty: true })) continue;
    const { x, y, width, height } = el.getBoundingClientRect();
    const middle = [x + width / 2, y + height / 2];
    // Only those a user can see: in the window and not scrolled out of their list.
    if (!document.elementsFromPoint(...middle).includes(el)) continue;
    count += 1;
    const top = document.elementFromPoint(...middle);
    if (top.localName === "oa-layer" || chat?.contains(top)) {
      found.push(`${el.localName} "${(el.innerText || el.ariaLabel || "").trim().slice(0, 30)}" at ${middle.map(Math.round)}`);
    }
  }
  return { count, found };
}, PANEL);

/** One picture of every state, in one theme. */
const pictures = (theme) => async (keep) => {
  const b = keep(await openBrowser({ viewport: WIDE, theme }));
  const box = boxOf(b);
  await firstDashboard(b);
  await widgetsLoaded(b);
  let finish;
  b.agent.play = async (turn) => {
    turn.state("run", { state: "running", label: "Reading 4 widgets", step: 3, of: 7 });
    await new Promise((done) => { finish = done; });
    turn.say("Rates moved the fund: **-0.4%** since the open, most of it from the long end.");
  };
  await box.set("open");
  await newChat(b);
  await b.ask("What moved the fund today?");
  await b.page.locator("html[data-oa-run=running]").waitFor();
  await box.set("pill");
  await pause(300);
  await b.shot(`box-working-${theme}`);
  finish();
  await b.page.locator("html[data-oa-run=done]").waitFor();
  await box.still();
  await b.shot(`box-pill-${theme}`);
  await box.set("open");
  await b.shot(`box-open-${theme}`);
  await b.page.setViewportSize(ROOMY);
  await box.dock.click();
  await b.page.mouse.move(700, 600);
  await box.still();
  await b.shot(`box-dock-${theme}`);
  await box.dock.click();
  await box.full.click();
  await until(async () => (await box.state()) === "full", 3000, "full screen");
  await box.still();
  await b.shot(`box-full-${theme}`);
  await box.full.click();
  await until(async () => (await box.state()) === "open", 3000, "the box");
  await b.page.setViewportSize({ width: 820, height: 700 });
  await pause(300);
  await box.still();
  await b.shot(`box-sheet-${theme}`);
};

/** A real box with a page and a chat we can change at will. */
async function testPage(keep, rows = 0) {
  const b = keep(await openBrowser({ signedIn: false, viewport: WIDE }));
  await b.context.route("**/app/s4c-test", (route) => route.fulfill({ contentType: "text/html", body: `<!doctype html>
    <link rel="stylesheet" href="/our-agent/box/box.css">
    <div id="center-right-group">
      <main data-panel style="position:fixed;inset:0" id="workarea" data-panel-id="middle-panel"><div class="react-grid-layout"><div data-widget-id="one"><button style="position:absolute;right:24px;top:24px;height:24px">Widget</button></div></div></main>
      <div data-panel-resize-handle-id="handle"></div>
      <section data-panel style="box-sizing:border-box" data-panel-id="right-panel" data-panel-size="30.0">
        <div id="ws-copilot-header"><div id="ws-copilot-header-buttons"><button>Close</button></div></div>
        <div id="message-box"></div>
      </section>
    </div>` }));
  await b.open("/app/s4c-test");
  await b.page.evaluate(async (rows) => {
    const [{ start }, { ui }, { motion }, { memory, tabMemory }, services, { settle }, { place }] = await Promise.all([
      import("/our-agent/box/index.js"), import("/our-agent/core/ui.js"), import("/our-agent/core/motion.js"),
      import("/our-agent/core/memory.js"), import("/our-agent/core/services.js"), import("/our-agent/core/settle.js"),
      import("/our-agent/core/place.js"),
    ]);
    const root = {};
    for (const name of ["low", "high"]) {
      const host = document.createElement("oa-layer");
      host.dataset.layer = name;
      document.documentElement.append(host);
      root[name] = host.attachShadow({ mode: "open" });
    }
    root.styles = (css, layer = "low") => {
      const style = document.createElement("style");
      style.textContent = css;
      root[layer].append(style);
    };
    const panel = document.querySelector('[data-panel-id="right-panel"]');
    window.addEventListener("collapseCopilot", () => { panel.dataset.panelSize = "0.0"; });
    window.addEventListener("expandCopilotIfHidden", () => { panel.dataset.panelSize = "30.0"; });
    const list = document.querySelector("#message-box");
    const fragment = document.createDocumentFragment();
    for (let i = 0; i < rows; i += 1) {
      const row = document.createElement("div");
      for (let j = 0; j < 15; j += 1) row.append(document.createElement("span"));
      fragment.append(row);
    }
    list.append(fragment);
    start({ state: { layout: "wide", run: { state: "idle" } }, ...services, memory, tabMemory, motion, settle,
      root, ui, place, config: { name: "49 Pilot" }, here: () => ({ name: "dashboard" }), registerCommand() {} });
  }, rows);
  return b;
}

const checks = [
  check(1, "the pill covers no control, at rest and at work, on five pages in two sizes", async () => {
    const { b, box, dashboard } = await sharedWindow();
    let finish;
    b.agent.play = async (turn) => {
      turn.state("run", { state: "running", label: "Reading 4 widgets of the open dashboard", step: 3, of: 7 });
      await new Promise((done) => { finish = done; });
      turn.say("Done.");
    };
    await box.set("pill");
    for (const works of [false, true]) {
      if (works) {
        await box.set("open");
        await newChat(b);
        await b.ask("Work for a while");
        await b.page.locator("html[data-oa-run=running]").waitFor();
        await box.set("pill");
      }
      for (const path of ["/app", dashboard, "/app/connections", "/app/widgets", "/app/ai"]) {
        await box.go(path);
        for (const viewport of works ? [WIDE] : [WIDE, { width: 1100, height: 700 }]) {
          await b.page.setViewportSize(viewport);
          await pause(400);
          await box.still();
          const { count, found } = await covered(b.page);
          assert.ok(count > 8, `${path} has only ${count} controls`);
          assert.deepEqual(found, [], `${path} at ${viewport.width}, ${works ? "at work" : "at rest"}`);
          assert.ok(await box.pill.isVisible());
        }
        await b.page.setViewportSize(WIDE);
      }
    }
    finish();
    await b.page.locator("html[data-oa-run=done]").waitFor();
  }, true),

  check(2, "the open box leaves the page's main button free: it can be pressed", async () => {
    const { b, box } = await sharedWindow();
    await box.set("open");
    for (const [path, name] of OPENERS) {
      await box.go(path);
      await pause(300);
      await box.still();
      const button = b.page.locator("#workarea").getByRole("button", { name, exact: true });
      const there = await button.evaluate((el) => {
        const { x, y, width, height } = el.getBoundingClientRect();
        return el.contains(document.elementFromPoint(x + width / 2, y + height / 2));
      });
      assert.ok(there, `${name} is covered`);
      const [{ panel }, line] = [await box.rects(), await button.boundingBox()];
      assert.ok(panel.y - (line.y + line.height) < 30, `the box stands close under ${name}: ${panel.y}`);
      await button.click();
      const dialog = b.page.getByRole("dialog");
      await dialog.waitFor();
      await b.page.keyboard.press("Escape");
      await dialog.waitFor({ state: "hidden" });
      assert.equal(await box.state(), "open");
    }
  }, true),

  check(4, "their buttons and ours: pill, box, full screen, side panel", async () => {
    const { b, box, dashboard } = await sharedWindow();
    await b.page.setViewportSize(ROOMY);
    await box.go(dashboard);
    await box.set("open");
    const open = await box.rects();
    assert.deepEqual(open.frame, open.panel, "our frame lies exactly over the box");
    assert.ok(open.middle.width > 1200, "the page has its full width under the box");

    await box.close.click();
    await until(async () => (await box.state()) === "pill", 3000, "the pill");
    await box.still();
    assert.ok(await box.pill.isVisible());
    assert.equal(await b.page.locator(PANEL).evaluate((el) => getComputedStyle(el).visibility), "hidden");

    await box.pill.click();
    await until(async () => (await box.state()) === "open", 3000, "the box");
    await box.still();
    assert.deepEqual((await box.rects()).panel, open.panel, "the box is back where it was");
    assert.equal(await b.page.evaluate(() => document.activeElement.id), "copilot-input", "ready to type");

    await box.full.click();
    await until(async () => (await box.state()) === "full", 3000, "full screen");
    await box.still();
    const full = await box.rects();
    assert.ok(Math.abs(full.panel.x - (full.sidebar.x + full.sidebar.width)) <= 2, "from the sidebar's right edge");
    assert.equal(Math.round(full.panel.x + full.panel.width), ROOMY.width);
    // Another version of theirs, where the button has another picture: then nothing is pressed in its place.
    const said = [];
    const listen = (message) => { if (message.text().includes("full-screen button")) said.push(message.type()); };
    b.page.on("console", listen);
    const rename = (from, to) => b.page.evaluate(([is, will]) => {
      for (const use of document.querySelectorAll(`#ws-copilot-header-buttons use[href$="${is}"]`)) {
        use.setAttribute("href", use.getAttribute("href").replace(is, will));
      }
    }, [from, to]);
    await rename("#minimize-01", "#minimize-99");
    assert.equal(await box.service("set", "open"), "full", "the chat stays as it is");
    assert.equal(await box.service("avoid", { x: 1300, y: 300, width: 120, height: 40 }), false);
    assert.deepEqual((await box.rects()).panel, full.panel);
    assert.deepEqual(said, ["warning"], "said once");
    b.page.off("console", listen);
    await rename("#minimize-99", "#minimize-01");
    assert.equal(await box.service("set", "open"), "open", "with its name it is pressed");
    await box.still();
    // Our button of the floating box has no place in full screen, not even for a moment.
    const lingers = b.page.evaluate(async (selector) => {
      const [panel, button] = [document.querySelector(selector), document.querySelector("oa-layer[data-layer=low]").shadowRoot.querySelector(".dock")];
      const seen = [];
      for (const end = performance.now() + 1500; performance.now() < end; await new Promise(requestAnimationFrame)) {
        if (Number.parseFloat(panel.dataset.panelSize) >= 99) seen.push(getComputedStyle(button).visibility);
      }
      return seen;
    }, PANEL);
    await box.full.click();
    await until(async () => (await box.state()) === "full", 3000, "full screen again");
    const seen = await lingers;
    assert.ok(seen.length > 5 && seen.every((each) => each === "hidden"), `our button in full screen: ${[...new Set(seen)]}`);
    await box.full.click();
    await until(async () => (await box.state()) === "open", 3000, "the box again");
    await box.still();

    await box.dock.click();
    assert.equal(await box.state(), "docked");
    await box.still();
    const docked = await box.rects();
    assert.ok(docked.middle.width < open.middle.width - 300, "the page is narrower beside the panel");
    assert.ok(docked.handle.width > 0 && Math.abs(docked.handle.x - docked.panel.x) <= 2, "their bar to resize is back");
    assert.equal(docked.panel.height, WIDE.height);
    // Their own bar still works, and our button stays at its place in the header.
    await box.drag({ x: docked.handle.x, y: 500 }, { x: docked.handle.x - 90, y: 500 });
    const [button, theirs] = [await box.dock.boundingBox(), await b.page.locator("#ws-copilot-header-buttons").boundingBox()];
    assert.ok(theirs.x - (button.x + button.width) >= 0 && theirs.x - (button.x + button.width) < 6, "beside their buttons");
    assert.ok(Math.abs(button.y + button.height / 2 - (theirs.y + theirs.height / 2)) <= 1.5, "in one line with them");

    await box.dock.click();
    await box.still();
    assert.deepEqual((await box.rects()).panel, open.panel, "floating at the same place again");
    await b.page.setViewportSize(WIDE);
  }, true),

  check(5, "the pill tells how far the agent is, shows a dot when the answer has landed, and stops it", async () => {
    const { b, box, dashboard } = await sharedWindow();
    await box.go(dashboard);
    let turn;
    let finish;
    b.agent.play = async (now) => {
      turn = now;
      turn.state("run", { state: "running", label: "Reading 4 widgets", step: 3, of: 7 });
      await Promise.race([new Promise((done) => { finish = done; }), turn.gone, turn.wait(20000)]);
      turn.say("Rates moved it.");
    };
    const ask = async (question) => {
      await box.set("open");
      await b.ask(question);
      await b.page.locator("html[data-oa-run=running]").waitFor();
      await box.close.click();
      await b.page.locator(".pill[data-shown][data-works]").waitFor();
      await box.still();
    };
    const pill = b.page.locator(".pill");
    await box.set("open");
    await newChat(b);

    await ask("What moved the fund today?");
    assert.equal(await b.page.locator(".pill-line").textContent(), "Reading 4 widgets · 3 of 7");
    const ring = b.page.locator(".pill-ring .done");
    const pulse = await ring.evaluate((el) => el.getAnimations().find((a) => a.animationName === "pill-breathe")
      ?.effect.getKeyframes().map((frame) => Number(frame.opacity)));
    assert.deepEqual(pulse, [1, 0.55, 1]);
    const offset = () => ring.evaluate((el) => Math.round(Number.parseFloat(getComputedStyle(el).strokeDashoffset)));
    assert.equal(await offset(), Math.round(100 - 300 / 7), "the ring is filled three parts of seven");
    turn.state("run", { state: "running", label: "Checking the numbers against the limits of the fund", step: 7, of: 7 });
    await b.page.locator(".pill-step", { hasText: "7 of 7" }).waitFor();
    await box.still();
    assert.equal(await offset(), 0);
    const [line, more] = [await b.page.locator(".pill-line").boundingBox(), await b.page.locator(".pill-more").boundingBox()];
    assert.ok(line.x + line.width <= more.x + 1, "a long line is cut before the menu button");
    finish();
    await b.page.locator(".pill[data-news=done]").waitFor();
    await box.still();
    assert.equal(await b.page.locator(".pill-dot").evaluate((el) => getComputedStyle(el).opacity), "1");
    assert.equal((await b.page.locator(".pill-main").boundingBox()).width, 40, "round again");
    assert.equal(await news(b), "49 Pilot has answered.");
    await box.pill.click();
    await b.page.locator(".pill:not([data-news])").waitFor({ state: "attached" });

    await ask("And yesterday?");
    const stops = () => b.agent.of("event").filter(({ name }) => name === "stop");
    const before = stops().length;
    await b.page.locator(".pill-more").click();
    await b.page.getByRole("menuitem", { name: "Stop the answer", exact: true }).click();
    await until(() => stops().length > before, 5000, "the stop event");
    assert.equal(stops().at(-1).run, turn.run);
    await b.page.locator(".pill:not([data-works])").waitFor();
    assert.equal(await pill.getAttribute("data-news"), null, "the user's own stop is no news");
  }, true),

  check(9, "it steps aside for a target, hides when there is no room, and comes back", async () => {
    const { b, box } = await sharedWindow();
    await box.go("/app/connections");
    await box.set("open");
    const home = await box.service("rect");
    const free = (rect, target) => !rect || rect.x + rect.width <= target.x || target.x + target.width <= rect.x
      || rect.y + rect.height <= target.y || target.y + target.height <= rect.y;
    for (const [target, state, moved] of [
      [{ x: 300, y: 200, width: 400, height: 200 }, "open", false],
      [{ x: 1300, y: 300, width: 120, height: 40 }, "open", true],
      [{ x: 275, y: 180, width: 1200, height: 40 }, "open", true],
      [{ x: 275, y: 380, width: 1200, height: 220 }, "pill", true],
      [{ x: 1300, y: 300, width: 120, height: 40 }, "open", true],
    ]) {
      assert.equal(await box.service("avoid", target), moved, JSON.stringify(target));
      assert.equal(await box.state(), state);
      await box.still();
      const { panel } = await box.rects();
      const shown = await b.page.locator(PANEL).evaluate((el) => getComputedStyle(el).visibility === "visible");
      assert.equal(shown, state === "open");
      assert.ok(!shown || free(panel, target), `the box is off ${JSON.stringify(target)}`);
      const pill = shown ? null : await b.page.locator(".pill-main").boundingBox();
      assert.ok(free(pill, target), "and so is the pill");
      if (shown) assert.deepEqual(await box.service("rect"), panel, "rect() is where it stands");
    }
    await box.service("release");
    await box.still();
    assert.deepEqual(await box.service("rect"), home);
    assert.deepEqual((await box.rects()).panel, home);

    // From full screen the page must come out first, and a docked panel never lies on it.
    await box.full.click();
    await until(async () => (await box.state()) === "full", 3000, "full screen");
    assert.equal(await box.service("avoid", { x: 1300, y: 300, width: 120, height: 40 }), true);
    assert.equal(await box.state(), "open");
    await box.service("release");
    await b.page.setViewportSize(ROOMY);
    await box.dock.click();
    assert.equal(await box.service("avoid", { x: 300, y: 300, width: 120, height: 40 }), false);
    assert.equal(await box.state(), "docked");
    await box.dock.click();

    const got = [];
    b.agent.play = async (turn) => {
      for (const args of [{ state: "pill" }, { state: "open" }, { state: "gone" }]) got.push(await turn.command("box", args));
      turn.say("Done.");
    };
    await b.ask("Open and close");
    await until(() => got.length === 3, 20000, "three results");
    assert.deepEqual(got.map(({ data, error }) => data?.state ?? error.code), ["pill", "open", "bad_args"]);
    await b.page.locator("html[data-oa-run=done]").waitFor();
  }, true),

  check(11, "by keyboard: opening, the corner, the size, the menu", async () => {
    const { b, box } = await sharedWindow();
    const { page } = b;
    await page.setViewportSize(ROOMY);
    await box.go("/app/ai");
    await box.set("open");
    await box.still();
    const start = await box.service("rect");
    await page.locator(".handle").focus();
    await page.keyboard.press("ArrowLeft");
    await page.keyboard.press("ArrowDown");
    await box.still();
    const { panel, sidebar } = await box.rects();
    assert.equal(panel.x, Math.round(sidebar.x + sidebar.width) + 25, "beside the sidebar, not on it");
    assert.equal(panel.y + panel.height, WIDE.height - 24);
    await page.keyboard.press("ArrowRight");
    await page.keyboard.press("ArrowUp");
    await box.still();
    assert.deepEqual(await box.service("rect"), start);

    const width = page.locator('.grip[data-pulls="width"]');
    await width.focus();
    await page.keyboard.press("ArrowLeft");
    assert.equal((await box.service("rect")).width, start.width + 24);
    assert.equal(await width.getAttribute("aria-valuenow"), String(start.width + 24));
    await width.dblclick();
    await box.still();
    assert.deepEqual(await box.service("rect"), start);

    await page.locator("#copilot-input").click();
    await page.keyboard.press("Control+l");
    await until(async () => (await box.state()) === "pill", 3000, "their shortcut closes it");
    await box.still();
    const focused = () => page.evaluate(() =>
      document.querySelector("oa-layer[data-layer=low]").shadowRoot.activeElement?.className ?? document.activeElement.id);
    assert.equal(await focused(), "pill-main", "the keyboard goes along into the pill");
    await page.keyboard.press("ArrowDown");
    const items = page.getByRole("menuitem");
    assert.deepEqual(await items.allInnerTexts(), ["Open 49 Pilot", "Dock to the side"]);
    await page.keyboard.press("ArrowDown");
    assert.equal(await items.nth(1).evaluate((el) => el.matches(":focus")), true);
    await page.keyboard.press("Escape");
    await items.first().waitFor({ state: "detached" });
    assert.equal(await focused(), "pill-main");
    await page.keyboard.press("Enter");
    await until(async () => (await focused()) === "copilot-input", 3000, "the chat, ready to type");
    assert.equal(await box.state(), "open");
  }, true),

  check(3, "dragged to the bottom left it snaps, and after a reload it stands there to the pixel", async (keep) => {
    const b = keep(await openBrowser({ viewport: WIDE }));
    const box = boxOf(b);
    // Every rect the panel has from its first moment, to see that nothing jumps while the page loads.
    await b.page.addInitScript((selector) => {
      const seen = new Set();
      window.oaTestRects = seen;
      const look = () => {
        const { x, y, width, height } = document.querySelector(selector)?.getBoundingClientRect() ?? {};
        if (width) seen.add([x, y, width, height].join());
        requestAnimationFrame(look);
      };
      look();
    }, PANEL);
    await firstDashboard(b);
    await box.set("open");
    const { panel } = await box.rects();
    await box.drag({ x: panel.x - 3, y: 400 }, { x: panel.x - 43, y: 400 });
    assert.equal((await box.rects()).panel.width, panel.width + 40, "pulled wider by its left edge");

    const chats = b.page.locator("[data-radix-popper-content-wrapper]");
    await box.drag({ x: panel.x + 60, y: panel.y + 21 }, { x: 370, y: 380 });
    const { panel: left, sidebar } = await box.rects();
    assert.equal(await chats.count(), 0, "the press that dragged opens no list of chats");
    assert.equal(left.x, Math.round(sidebar.x + sidebar.width) + 25);
    assert.equal(left.y + left.height, WIDE.height - 24);
    await b.page.getByRole("combobox", { name: /^Select chat/ }).click();
    await chats.waitFor();
    await b.page.keyboard.press("Escape");

    await b.reload();
    await b.page.locator(PANEL).waitFor();
    await until(async () => (await box.state()) === "open", 20000, "the box");
    await box.still();
    await pause(1200);
    assert.deepEqual((await box.rects()).panel, left);
    const seen = await b.page.evaluate(() => [...window.oaTestRects]);
    assert.deepEqual(seen, [[left.x, left.y, left.width, left.height].join()], "one rect from the first paint on");

    // Let go in the middle it stays there, and keeps its distance to the nearer edges.
    await box.drag({ x: left.x + 60, y: left.y + 21 }, { x: 760, y: 121 });
    const free = await box.service("rect");
    assert.deepEqual([free.x, free.y], [700, 100]);
    await b.page.setViewportSize({ width: 1400, height: 950 });
    await pause(300);
    assert.equal((await box.service("rect")).x, 600);
  }),

  check(6, "a page change: the same node, one rect; only the height under the buttons moves", async (keep) => {
    const [b, calm] = await Promise.all([
      openBrowser({ viewport: WIDE }).then(keep),
      openBrowser({ viewport: WIDE, reducedMotion: "reduce" }).then(keep),
    ]);
    /** The panel's rect in every frame for a while from a page change on, and whether it stayed one node. */
    const change = ({ page }, path) => page.evaluate(async ([selector, to]) => {
      const { app } = await import("/our-agent/core/selectors.js");
      const [panel, messages] = [selector, "#message-box"].map((each) => document.querySelector(each));
      const rects = [];
      const moving = new Set();
      const look = () => {
        const { x, y, width, height } = panel.getBoundingClientRect();
        // To a tenth of a pixel: the browser reckons a move in floating point.
        rects.push([x, y, width, height].map((each) => Math.round(each * 10) / 10));
      };
      look();
      app.go(to);
      const end = performance.now() + 1800;
      while (performance.now() < end || rects.length < 30) {
        await new Promise(requestAnimationFrame);
        look();
        // Ours only: the panel, and our layers, which document.getAnimations() does not look into. Their
        // loading icons and sidebar links move with reduced motion too.
        const ours = [panel, ...[...document.querySelectorAll("oa-layer")].map(({ shadowRoot }) => shadowRoot)];
        for (const { effect, transitionProperty, animationName } of ours.flatMap((each) => each.getAnimations())) {
          moving.add(`${effect.target.localName}.${effect.target.className} ${transitionProperty ?? animationName ?? "move"}`);
        }
      }
      return {
        rects, moving: [...moving], arrived: window.location.pathname === to,
        same: panel === document.querySelector(selector) && messages === document.querySelector("#message-box"),
      };
    }, [PANEL, path]);

    await Promise.all([b, calm].map(async (each) => {
      const box = boxOf(each);
      await each.open("/app/connections");
      await each.page.locator(PANEL).waitFor({ state: "attached" });
      await until(async () => (await box.state()) !== null, 5000, "the box");
      await box.set("open");
      // Both pages once, so that their heights are known.
      await box.go("/app/ai");
      await box.go("/app/connections");
      await pause(400);
      await box.still();
    }));
    const { rects, same, arrived, moving } = await change(b, "/app/ai");
    assert.ok(arrived && same && rects.length >= 30, `${rects.length} frames`);
    assert.ok(moving.length > 0, "with motion the box glides");
    const [first, last] = [rects[0], rects.at(-1)];
    assert.ok(last[1] > first[1], "the buttons of this page reach further down");
    for (const [i, [x, y, width, height]] of rects.entries()) {
      assert.deepEqual([x, width, height], [first[0], first[2], first[3]], `frame ${i}`);
      assert.ok(y >= (rects[i - 1]?.[1] ?? 0) && y <= last[1], `frame ${i} goes one way`);
    }

    const still = await change(calm, "/app/ai");
    assert.ok(still.same);
    assert.deepEqual(still.moving, [], "nothing is animated with reduced motion");
    assert.deepEqual([...new Set(still.rects.map(String))], [first, last].map(String), "there in one step");

    await b.page.locator(".handle").focus();
    await b.page.keyboard.press("ArrowDown");
    await boxOf(b).still();
    const put = await change(b, "/app/connections");
    assert.ok(put.arrived && put.same);
    assert.equal(new Set(put.rects.map(String)).size, 1, "where the user has put it, it does not move at all");
  }),

  check(7, "a narrow window has a sheet and starts with the pill; a phone has nothing of ours", async (keep) => {
    const b = keep(await openBrowser({ viewport: { width: 820, height: 700 } }));
    const box = boxOf(b);
    await b.page.addInitScript((selector) => {
      window.oaTestShown = false;
      const look = () => {
        const panel = document.querySelector(selector);
        if (panel && getComputedStyle(panel).visibility === "visible") window.oaTestShown = true;
        if (!window.oaTestPressed) requestAnimationFrame(look);
      };
      look();
    }, PANEL);
    await b.open("/app/connections");
    await b.page.locator(".pill[data-shown]").waitFor();
    await b.page.locator("html[data-oa-sheet]").waitFor();
    await pause(500);
    assert.equal(await box.state(), "pill");
    assert.equal(await b.page.evaluate(() => {
      window.oaTestPressed = true;
      return window.oaTestShown;
    }), false, "the chat they had left open does not flash");
    assert.deepEqual((await covered(b.page)).found, []);
    await box.pill.click();
    await until(async () => (await box.state()) === "open", 3000, "the sheet");
    await box.still();
    assert.deepEqual((await box.rects()).panel, { x: 400, y: 0, width: 420, height: 700 });
    assert.deepEqual(await box.service("rect"), { x: 400, y: 0, width: 420, height: 700 });
    assert.equal(await box.dock.isVisible(), false);
    assert.equal(await box.service("avoid", { x: 200, y: 100, width: 400, height: 40 }), true);
    assert.equal(await box.state(), "pill", "a sheet has nowhere to go");
    await box.service("release");
    assert.equal(await box.state(), "open");

    await b.page.setViewportSize({ width: 600, height: 800 });
    await b.page.locator("#expand-copilot-mobile-btn").waitFor({ state: "attached" });
    await pause(300);
    assert.equal(await b.page.evaluate(() =>
      [...document.querySelectorAll("oa-layer")].reduce((sum, { shadowRoot }) => sum + shadowRoot.childElementCount, 0)), 0);
    await b.page.setViewportSize(WIDE);
    await b.page.locator(PANEL).waitFor({ state: "attached" });
    await box.set("open");
    const { panel, frame } = await box.rects();
    assert.equal(panel.x + panel.width, WIDE.width - 24, "and back in a wide window it floats");
    assert.deepEqual(frame, panel);
  }),

  check(8, "pictures of every state, dark", pictures("dark")),
  check(12, "pictures of every state, light", pictures("light")),

  check(13, "a firm's own colour, font and radius: our parts follow them", async (keep) => {
    const b = keep(await openBrowser({ viewport: WIDE, theme: "light" }));
    const box = boxOf(b);
    // The shared copy names no stylesheet of a firm (WL_STYLESHEET), so this window's answer gets one. Their app
    // then links it by itself.
    await b.context.route(/^https?:\/\/[^/]+\/config\.js$/, async (route) => {
      const response = await route.fetch();
      const own = 'window.__APP_CONFIG__.whiteLabel = { ...window.__APP_CONFIG__.whiteLabel, stylesheet: "/oa-test-firm.css" };';
      return route.fulfill({ response, body: `${await response.text()}\n${own}` });
    });
    await b.context.route("**/oa-test-firm.css", (route) => route.fulfill({
      contentType: "text/css",
      body: ':root, .dark { --color-main-100: #b4236a !important; --font-family: "Liberation Serif" !important; --radius: 2px !important; }',
    }));
    await b.open("/app/connections");
    await b.page.locator(PANEL).waitFor({ state: "attached" });
    await box.set("pill");
    await box.pill.hover();
    await b.page.locator(".tip").waitFor();
    const look = await b.page.locator(".pill").evaluate((el) => ({
      font: getComputedStyle(el).fontFamily,
      fill: getComputedStyle(el.querySelector(".pill-disc")).backgroundColor,
    }));
    assert.match(look.font, /Liberation Serif/);
    assert.equal(look.fill, "rgb(180, 35, 106)");
    // The box takes their radius by the rule of our cards: 1.75 times, at most 28 px.
    const corners = () => b.page.locator(PANEL).evaluate((el) => getComputedStyle(el).borderRadius);
    const radius = (value) => b.page.evaluate((to) => document.documentElement.style.setProperty("--radius", to, "important"), value);
    assert.equal(await corners(), "3.5px");
    await radius("8px");
    assert.equal(await corners(), "14px", "their own look");
    await radius("40px");
    assert.equal(await corners(), "28px");
    await radius("2px");
    await b.page.setViewportSize({ width: 860, height: 800 });
    assert.equal(await corners(), "3.5px 0px 0px 3.5px", "the sheet too");
    await b.page.setViewportSize(WIDE);
    await b.shot("box-brand");
  }),

  check(10, "the geometry: always in the window, snapping, free spots", async (keep) => {
    const b = keep(await openBrowser({ signedIn: false }));
    await b.open("/login");
    const got = await b.page.evaluate(async () => {
      const place = await import("/our-agent/box/place.js");
      const outside = [];
      let tried = 0;
      for (const [width, height] of [[1500, 950], [1100, 700], [910, 500], [2560, 1400]]) {
        const view = { x: 250, y: 0, width: width - 250, height, rest: 163 };
        for (const side of ["left", "right"]) for (const edge of ["top", "bottom"]) {
          for (const [dx, dy] of [[null, null], [0, 0], [300, 200], [5000, 5000]]) {
            for (const size of [place.SIZE, { width: 9999, height: 9999 }, { width: 10, height: 10 }]) {
              const r = place.boxRect({ side, edge, dx, dy }, size, view);
              tried += 1;
              if (r.x < 8 || r.y < 8 || r.x + r.width > width || r.y + r.height > height) outside.push([side, edge, dx, dy, r]);
            }
          }
        }
      }
      const heights = [500, 720, 950, 1000, 1400].map((height) =>
        place.boxRect(place.HOME, place.SIZE, { x: 250, y: 0, width: 1250, height, rest: 163 }).height);
      const pulled = place.boxRect(place.HOME, { width: 420, height: 640 }, { x: 250, y: 0, width: 1250, height: 950, rest: 163 }).height;
      const view = { x: 250, y: 0, width: 1250, height: 950, rest: 163 };
      const box = { width: 420, height: 640 };
      const drop = (x, y) => place.dropped({ x, y, ...box }, view);
      const pill = (obstacles) => place.pillRect({ width: 40, height: 40 }, place.HOME, view, obstacles);
      return {
        tried, outside, heights, pulled,
        fullHeader: place.pillRect({ width: 40, height: 40 }, place.HOME, view, [], { x: 250, width: 1250, middle: 40, taken: [{ x: 250, y: 20, width: 1250, height: 40 }], frameHead: { x: 1300, y: 60, width: 200, height: 48 } }),
        drops: [drop(1040, 200), drop(700, 100), drop(290, 260), drop(1000, 5), drop(100, 100)],
        same: place.boxRect(drop(700, 100), { width: 420, height: 640 }, view),
        pills: [
          pill([]), pill([{ x: 1417, y: 30, width: 60, height: 20 }]),
          pill([{ x: 250, y: 0, width: 1250, height: 60 }]), pill([{ x: 0, y: 0, width: 3000, height: 3000 }]),
        ].map(({ x, y }) => [x, y]),
        kept: [{ side: "left", edge: "top", dx: 3, dy: 4 }, { side: "up", edge: "top", dx: 1, dy: 1 }, null, { side: "left", edge: "top", dx: "a", dy: 1 }]
          .map((each) => Boolean(place.asPlace(each))),
      };
    });
    assert.ok(got.fullHeader.y >= 108, "a full header leaves the frame head clear");
    assert.equal(got.tried, 192);
    assert.deepEqual(got.outside, []);
    assert.deepEqual(got.heights, [320, 520, 750, 800, 800], "as high as fits, at most 800");
    assert.equal(got.pulled, 640, "what the user has pulled to stays");
    assert.deepEqual(got.drops, [
      { side: "right", edge: "top", dx: null, dy: null },
      { side: "right", edge: "top", dx: 380, dy: 100 },
      { side: "left", edge: "bottom", dx: null, dy: null },
      { side: "right", edge: "top", dx: null, dy: null },
      { side: "left", edge: "top", dx: null, dy: null },
    ]);
    assert.deepEqual(got.same, { x: 700, y: 100, width: 420, height: 640 });
    assert.deepEqual(got.pills, [[1436, 16], [1371, 20], [1436, 66], [1436, 16]]);
    assert.deepEqual(got.kept, [true, false, false, false]);
  }),

  check(14, "the pill dragged to a corner, the corner grip, closed in full screen, focus, a failed answer", async (keep) => {
    const b = keep(await openBrowser({ viewport: WIDE }));
    const { page } = b;
    const box = boxOf(b);
    await b.open("/app/connections");
    await page.locator(PANEL).waitFor({ state: "attached" });
    await box.set("open");
    // The first visit to a page: once its button is there, the box goes under it.
    await page.getByRole("button", { name: "Connect Backend", exact: true }).waitFor();
    await until(async () => (await box.service("rect")).y === 141, 5000, "the box under the page's button");
    await box.still();
    const start = await box.service("rect");

    // Two edges at once, by the corner that looks into the page; Escape takes a pull back.
    const corner = { x: start.x - 1, y: start.y + start.height + 1 };
    await box.drag(corner, { x: corner.x - 60, y: corner.y + 30 });
    const larger = { x: start.x - 60, y: start.y, width: start.width + 60, height: start.height + 30 };
    assert.deepEqual((await box.rects()).panel, larger);
    await page.mouse.move(larger.x - 1, larger.y + larger.height + 1);
    await page.mouse.down();
    await page.mouse.move(larger.x + 90, larger.y + larger.height - 90, { steps: 4 });
    await page.keyboard.press("Escape");
    await page.mouse.up();
    await box.still();
    assert.deepEqual((await box.rects()).panel, larger);
    await page.mouse.dblclick(larger.x - 1, larger.y + larger.height + 1);
    await box.still();
    assert.deepEqual((await box.rects()).panel, start);

    // Who is typing goes on typing after the box had to hide.
    await page.locator("#copilot-input").click();
    assert.equal(await box.service("avoid", { x: 275, y: 380, width: 1200, height: 220 }), true);
    assert.equal(await box.state(), "pill");
    await box.service("release");
    await box.still();
    assert.equal(await page.evaluate(() => document.activeElement.id), "copilot-input");

    // Closed in full screen, their chat comes back in full screen; the agent's "open" is the box.
    await box.full.click();
    await until(async () => (await box.state()) === "full", 3000, "full screen");
    await box.close.click();
    await until(async () => (await box.state()) === "pill", 3000, "the pill");
    await box.set("open");
    assert.equal(await box.state(), "open");
    assert.deepEqual((await box.rects()).panel, start);

    await box.set("pill");
    await box.drag({ x: 1456, y: 36 }, { x: 420, y: 800 });
    const pill = await box.pill.boundingBox();
    assert.deepEqual([pill.x, pill.y + pill.height], [275, WIDE.height - 24]);
    assert.equal(await box.state(), "pill", "the press that dragged does not open");
    await box.pill.click();
    await until(async () => (await box.state()) === "open", 3000, "the box");
    await box.still();
    const { panel } = await box.rects();
    assert.deepEqual([panel.x, panel.y + panel.height], [275, WIDE.height - 24], "the box opens in that corner");

    b.agent.play = async (turn) => {
      turn.state("run", { state: "running", label: "Reading" });
      await turn.wait(1500);
      turn.state("run", { state: "failed" });
    };
    await b.ask("Fail");
    await page.locator("html[data-oa-run=running]").waitFor();
    await box.set("pill");
    await page.locator(".pill[data-news=failed]").waitFor();
    assert.equal(await news(b), "49 Pilot could not finish the answer.");

    // An item another package puts into the menu.
    const labels = async () => {
      await box.pill.click({ button: "right" });
      const all = await page.getByRole("menuitem").allInnerTexts();
      await page.keyboard.press("Escape");
      return all;
    };
    await page.evaluate(async () => {
      const { services } = await import("/our-agent/core/services.js");
      window.oaTestTake = services.box.offer({ label: "Show me around", run() {}, when: () => !window.oaTestNever });
    });
    assert.deepEqual(await labels(), ["Open 49 Pilot", "Show me around"]);
    await page.evaluate(() => { window.oaTestNever = true; });
    assert.deepEqual(await labels(), ["Open 49 Pilot"]);
    await page.evaluate(() => { window.oaTestNever = false; window.oaTestTake(); });
    assert.deepEqual(await labels(), ["Open 49 Pilot"]);
  }),

  check(15, "without a chat: who can add an agent is led to where one is connected; nobody else sees anything of ours", async (keep) => {
    const [b, user] = (await Promise.all([openBrowser({ viewport: WIDE }), openBrowser({ viewport: WIDE })])).map(keep);
    const { page } = b;
    const box = boxOf(b);
    await Promise.all([withoutChat(b), withoutChat(user), asUserAccount(user)]);
    await Promise.all([b.open("/app/connections"), user.open("/app")]);
    const answer = (each) => each.page.evaluate(async () => (await import("/our-agent/core/selectors.js")).mayConnect());

    // No: there is nothing such an account could open.
    await until(async () => (await answer(user)) === false, 15000, "their sidebar without Connections");
    assert.equal(await user.page.locator(PANEL).count(), 0, "their app shows no chat");
    await pause(1500);
    assert.equal(await user.page.locator(".pill[data-shown]").count(), 0, "no pill");
    assert.equal(await user.page.locator(".frame").isVisible(), false, "no box");
    await user.shot("box-no-agent-user");

    // Not known yet: nothing, and it comes by itself.
    await box.pill.waitFor();
    assert.equal(await page.locator(PANEL).count(), 0, "their app shows no chat");
    const know = (known) => page.evaluate((so) => {
      for (const id of ["apps", "connections"]) {
        const entry = document.querySelector(`#sidebar #${so ? `${id}-unknown` : id}`);
        entry.id = so ? id : `${id}-unknown`;
      }
      document.body.append(document.createElement("i"));
      document.body.lastChild.remove();
    }, known);
    await know(false);
    assert.equal(await answer(b), null);
    await page.locator(".pill:not([data-shown])").waitFor({ state: "attached" });
    await know(true);
    await page.locator(".pill[data-shown]").waitFor();

    // Yes.
    assert.equal(await box.pill.getAttribute("aria-label"), "49 Pilot: add an agent");
    assert.equal(await box.state(), "pill");
    assert.equal(await box.service("avoid", { x: 1300, y: 300, width: 120, height: 40 }), false);
    await box.pill.click();
    await page.getByText("No agent has been added yet.").waitFor();
    await page.getByRole("menuitem", { name: "Show me how to add 49 Pilot" }).waitFor();
    await box.still();
    await b.shot("box-no-agent");
    await page.getByRole("menuitem", { name: "Add an agent" }).click();
    await page.waitForURL((url) => url.pathname === "/app/ai");
    await page.getByRole("button", { name: "Add Agent", exact: true }).waitFor();
    assert.deepEqual((await covered(page)).found, []);
  }),

  check(16, "the pill is called after our agent while that is picked, and else after the chat", async (keep) => {
    const b = keep(await openBrowser({ viewport: ROOMY }));
    const { page } = b;
    const box = boxOf(b);
    await b.open("/app/ai");
    await box.set("open");
    const picker = page.locator("#copilot-chat-footer button._manage-copilots");
    // The selected value can still carry an old name. Use the entry from their current list.
    const pick = async (name) => {
      await picker.click();
      await page.locator("[data-radix-popper-content-wrapper]").getByText(name, { exact: true }).click();
      await page.keyboard.press("Escape");
      await page.locator("[data-radix-popper-content-wrapper]").waitFor({ state: "detached" });
    };
    const ours = { name: "Open 49 Pilot", tip: "Open 49 Pilot (Ctrl+L)", menu: ["Open 49 Pilot", "Dock to the side"] };
    // This account has our agent. When another is selected, act offers the picker.
    const others = { name: "Open the chat", tip: "Open the chat (Ctrl+L)", menu: ["Open the chat", "Dock to the side", "Show me where to pick 49 Pilot"] };
    await box.set("pill");
    assert.deepEqual(await wordsOf(b), ours);
    await box.set("open");
    await pick("Agent");
    await box.set("pill");
    const otherWords = await wordsOf(b);
    await box.set("open");
    await pick("49 Pilot");
    await box.set("pill");
    assert.deepEqual(await wordsOf(b), ours, "and again");
    assert.deepEqual(otherWords, others);
  }),

  check(17, "an account of type User: the pill opens the chat and connects nothing", async (keep) => {
    // It only looks, so it may run with an account of that type too; with any other one this window plays it.
    const b = keep(await openBrowser({ viewport: ROOMY, config: { name: "49 Pilot", agent_base: "http://our-agent:6070" } }));
    const box = boxOf(b);
    await asUserAccount(b);
    await b.context.addInitScript(() => localStorage.removeItem("copilot"));
    await b.open("/app");
    const nothing = { name: "Open the chat", tip: "Open the chat (Ctrl+L)", menu: ["Open the chat", "Dock to the side"] };
    await b.page.waitForFunction(async () => (await import("/our-agent/core/selectors.js")).mayConnect() === false);
    await box.set("pill");
    assert.deepEqual(await wordsOf(b), nothing, "on Apps");
    await b.page.locator('#sidebar [id^="tab-"]:not([id$="-tooltip"])').first().click();
    await b.page.locator("[data-widget-id]").first().waitFor();
    // The pill finds its free spot once the page has come to rest.
    await box.go(await b.page.evaluate(() => window.location.pathname + window.location.search));
    await pause(1200);
    await box.still();
    assert.deepEqual(await wordsOf(b), nothing, "on a dashboard");
  }),

  check(18, "who sees box and pill is one function: when it says no, their chat is as it was", async (keep) => {
    const [b, stock] = (await Promise.all([openBrowser({ viewport: WIDE }), openBrowser({ viewport: WIDE, stock: true })])).map(keep);
    const code = await fs.readFile(path.join(PAGE_DIR, "box/index.js"), "utf8");
    const body = code.replace(/const shows = \(\) => [^;]+;/, "const shows = () => false;");
    assert.ok(body !== code, "the one function");
    await b.context.route("**/our-agent/box/index.js", (route) => route.fulfill({ contentType: "text/javascript", body }));
    const panelOf = async (each) => {
      await each.open("/app/connections");
      const panel = each.page.locator(PANEL);
      await panel.waitFor({ state: "attached" });
      await each.page.evaluate(() => window.dispatchEvent(new CustomEvent("expandCopilotIfHidden")));
      await pause(1500);
      return { ...await panel.boundingBox(), position: await panel.evaluate((el) => getComputedStyle(el).position) };
    };
    const [without, theirs] = await Promise.all([panelOf(b), panelOf(stock)]);
    assert.deepEqual(without, theirs);
    assert.equal(await boxOf(b).state(), "docked");
    for (const part of [".frame", ".dock", ".pill[data-shown]"]) assert.equal(await b.page.locator(part).filter({ visible: true }).count(), 0, part);
    await b.page.locator('[aria-label="Close Agent"]').click();
    await pause(800);
    assert.equal(await b.page.locator(".pill[data-shown]").count(), 0);
    const back = (each) => each.page.locator("#center-right-group > :not([data-panel])").filter({ visible: true }).count();
    await stock.page.locator('[aria-label="Close Agent"]').click();
    await pause(800);
    assert.equal(await back(b), await back(stock), "their own way to open it is there");
  }),

  check(19, "the window narrow for a moment while the chat is open: it stands as before, also beside a light", async (keep) => {
    const b = keep(await openBrowser({ viewport: WIDE }));
    const { page } = b;
    const box = boxOf(b);
    await b.open("/app/ai");
    await box.set("open");
    await box.go("/app/ai");
    await box.still();
    const resize = async (width, height) => {
      await page.setViewportSize({ width, height });
      await pause(900);
      await box.still();
    };
    const start = await box.service("rect");
    for (const [width, height] of [[1240, 860], [880, 800], [600, 800]]) {
      await resize(width, height);
      await resize(WIDE.width, WIDE.height);
      assert.equal(await box.state(), "open", `after ${width}`);
      assert.deepEqual(await box.service("rect"), start, `after ${width}`);
    }

    // Two things of theirs at the right edge, one that leaves a place beside it, and one that leaves none in a
    // smaller window. Lit as the agent lights them, until somebody presses something.
    const light = (css) => page.evaluate(async (style) => {
      const el = Object.assign(document.createElement("button"), { id: "oa-test-lit", textContent: "Lit" });
      el.style.cssText = `position:fixed;z-index:5;${style}`;
      document.body.append(el);
      const { services } = await import("/our-agent/core/services.js");
      await services.spotlight.show(el, { hold_ms: 0 });
    }, css);
    const dark = () => page.evaluate(async () => {
      (await import("/our-agent/core/services.js")).services.spotlight.clear();
      document.getElementById("oa-test-lit").remove();
    });
    const stands = async (what) => {
      const { width, height } = page.viewportSize();
      const [rect, { panel, frame }] = [await box.service("rect"), await box.rects()];
      const lit = await page.locator("#oa-test-lit").boundingBox();
      assert.equal(await box.state(), "open", what);
      assert.deepEqual([rect, frame], [panel, panel], `${what}: it stands where it says`);
      assert.ok(panel.x >= 0 && panel.y >= 0 && panel.x + panel.width <= width && panel.y + panel.height <= height, `${what}: in the window: ${JSON.stringify(panel)}`);
      assert.ok(!overlap(panel, lit), `${what}: not on what is lit: ${JSON.stringify([panel, lit])}`);
    };
    await light("right:60px;top:300px;width:200px;height:60px");
    await stands("lit");
    await resize(1240, 860);
    await stands("lit, narrower");
    await resize(WIDE.width, WIDE.height);
    await stands("lit, wide again");
    await dark();
    await box.still();
    assert.deepEqual(await box.service("rect"), start);

    await light("left:600px;right:40px;top:40%;height:120px");
    await stands("a wide thing");
    await resize(1000, 700);
    assert.equal(await box.state(), "pill", "no room beside it: out of the way");
    await resize(WIDE.width, WIDE.height);
    await stands("a wide thing, wide again");
    await dark();
    await box.still();
    assert.deepEqual(await box.service("rect"), start);
  }),

  ...[["dark", 22], ["light", 23]].map(([theme, n]) => check(n, `on a dashboard without tabs the pill stands in the first widget's header line, at rest and at work, ${theme}`, async (keep) => {
    const b = keep(await openBrowser({ viewport: WIDE, theme }));
    const { page } = b;
    const box = boxOf(b);
    await b.open("/app");
    // The one dashboard of the demo without tabs; an account that has not got it makes it from its app.
    const entry = page.locator('#sidebar [id^="tab-"]').filter({ hasText: "Research desk" }).first();
    await page.locator('#sidebar [id^="tab-"]').first().waitFor();
    const app = page.locator("#workarea [role=button]").filter({ has: page.getByText("Research desk", { exact: true }) }).first();
    if (!await entry.count()) await app.waitFor();
    // Their page takes no press for a moment after it is drawn. The second one is only for an entry that has not come.
    for (let i = 0; i < 4 && !await entry.count(); i += 1) {
      await app.click();
      await entry.waitFor({ timeout: 6000 }).catch(() => {});
    }
    await entry.click();
    const card = page.locator("[data-widget-id]").first();
    await card.locator("iframe").waitFor();
    const stands = async (what) => {
      await box.go(await page.evaluate(() => window.location.pathname + window.location.search));
      await pause(1200);
      await box.still();
      const pill = await page.locator(".pill-body").evaluate((el) => {
        const all = [...el.children, el.parentElement.querySelector(".pill-main")].map((each) => each.getBoundingClientRect());
        const [x, y] = [Math.min(...all.map((r) => r.left)), Math.min(...all.map((r) => r.top))];
        return { x, y, width: Math.max(...all.map((r) => r.right)) - x, height: Math.max(...all.map((r) => r.bottom)) - y };
      });
      const parts = await card.evaluate((el) => [...el.querySelectorAll("button, p, iframe")].filter((each) => each.checkVisibility()).map((each) => {
        const { x, y, width, height } = each.getBoundingClientRect();
        return { what: `${each.localName} ${each.innerText ?? ""}`.trim(), x, y, width, height };
      }));
      assert.ok(parts.length > 5 && parts.some(({ what: each }) => each === "iframe"), `${what}: the widget's parts`);
      assert.deepEqual(parts.filter((part) => overlap(part, pill)), [], `${what}: it touches nothing of the widget: ${JSON.stringify(pill)}`);
      const last = parts.filter(({ what: each }) => each.startsWith("button")).at(-1);
      assert.ok(Math.abs(pill.y + pill.height / 2 - last.y - last.height / 2) <= 0.5, `${what}: in one line with the widget's buttons`);
      await b.shot(`box-no-tabs-${what.replaceAll(" ", "-")}-${theme}`);
    };
    await box.set("pill");
    await stands("at rest");
    let finish;
    b.agent.play = async (turn) => {
      turn.state("run", { state: "running", label: "Reading 4 widgets of the open dashboard", step: 3, of: 7 });
      await new Promise((done) => { finish = done; });
      turn.say("Done.");
    };
    await box.set("open");
    await newChat(b);
    await b.ask("Work for a while");
    await page.locator("html[data-oa-run=running]").waitFor();
    await box.set("pill");
    await stands("at work");
    finish();
    await page.locator("html[data-oa-run=done]").waitFor();
  })),

  ...[["dark", 20], ["light", 21]].map(([theme, n]) => check(n, `pictures of the box with a table in the answer, in a high and in a low window, ${theme}`, async (keep) => {
    const b = keep(await openBrowser({ viewport: WIDE, theme }));
    const { page } = b;
    const box = boxOf(b);
    await b.open("/app/connections");
    await page.getByRole("button", { name: "Connect Backend", exact: true }).waitFor();
    await box.set("open");
    b.agent.play = async (turn) => {
      turn.say([
        "The fund is **0.4 %** behind its benchmark today. Three positions make up most of it:\n\n",
        "| Position | Weight | Today | Part of the loss |\n|---|---:|---:|---:|\n",
        ...["Alder Capital", "Birch Foods", "Cedar Rail", "Dogwood Energy", "Elm Pharma", "Fir Software", "Gorse Mining"]
          .map((name, i) => `| ${name} | ${(6.2 - i * 0.7).toFixed(1)} % | -${(2.9 - i * 0.3).toFixed(1)} % | ${31 - i * 4} % |\n`),
        "\nThe limits of the fund are kept. The next check is at the close.",
      ].join(""));
    };
    await newChat(b);
    await b.ask("What moved the fund today?");
    await page.locator("html[data-oa-run=done]").waitFor();
    await page.locator("#message-box table").waitFor();
    for (const [height, tall] of [[950, 750], [720, 520]]) {
      await page.setViewportSize({ width: 1500, height });
      await pause(900);
      await box.still();
      const { panel } = await box.rects();
      const buttons = await page.locator("#workarea").getByRole("button", { name: "Connect Backend", exact: true }).boundingBox();
      assert.equal(panel.height, tall);
      assert.ok(panel.y >= buttons.y + buttons.height, "under the page's buttons");
      assert.ok(panel.y + panel.height <= height - 8, "in the window");
      await b.shot(`box-table-${height}-${theme}`);
    }
  })),
  check(24, "a changing dashboard with a long chat does not repeatedly measure the box", async (keep) => {
    const b = await testPage(keep, 1500);
    for (const shape of ["open", "pill"]) {
      if (shape === "pill") await b.page.evaluate(() => window.dispatchEvent(new CustomEvent("collapseCopilot")));
      await pause(900);
      const result = await b.page.evaluate(async () => {
        const list = document.querySelector("#message-box");
        const marker = document.createElement("div");
        document.querySelector("#workarea").append(marker);
        await new Promise((resolve) => setTimeout(resolve, 400));
        const original = Element.prototype.getClientRects;
        let busy = true, during = 0, after = 0;
        Element.prototype.getClientRects = function (...args) {
          if (this.id === "ws-copilot-header-buttons") {
            if (busy) during += 1; else after += 1;
          }
          return original.apply(this, args);
        };
        try {
          await new Promise((resolve) => {
            const timer = setInterval(() => {
              marker.replaceChildren(document.createElement("i"));
              list.firstElementChild.replaceChildren(document.createElement("span"));
            }, 80);
            setTimeout(() => { clearInterval(timer); resolve(); }, 2400);
          });
          busy = false;
          await new Promise((resolve) => setTimeout(resolve, 650));
          return { elements: list.querySelectorAll("*").length, during, after };
        } finally {
          Element.prototype.getClientRects = original;
          marker.remove();
        }
      });
      assert.ok(result.elements >= 23000, `${shape}: a long chat, got ${result.elements}`);
      assert.equal(result.during, 0, `${shape}: no repeated look while the page changes: ${JSON.stringify(result)}`);
      assert.ok(result.after >= 1, `${shape}: a look after the page rests: ${JSON.stringify(result)}`);
    }
  }),

  check(25, "the pill uses the short run label and cuts a fallback row between words", async (keep) => {
    const b = keep(await openBrowser({ signedIn: false, viewport: WIDE }));
    await b.context.route("**/app/s4c-words", (route) => route.fulfill({ contentType: "text/html", body: "<!doctype html><body></body>" }));
    await b.open("/app/s4c-words");
    const result = await b.page.evaluate(async () => {
      const [{ createPill }, { ui }, { motion }, state, { on }] = await Promise.all([
        import("/our-agent/box/pill.js"), import("/our-agent/core/ui.js"), import("/our-agent/core/motion.js"),
        import("/our-agent/core/state.js"), import("/our-agent/core/services.js"),
      ]);
      const host = document.createElement("oa-layer");
      document.documentElement.append(host);
      const low = host.attachShadow({ mode: "open" });
      const root = { low, styles(css) { const style = document.createElement("style"); style.textContent = css; low.append(style); } };
      const base = document.createElement("style");
      base.textContent = ":host { font: 14px Arial, sans-serif; }";
      low.append(base);
      const pill = createPill({ root, ui, motion }, () => {}, { onpress() {}, onmenu() {}, words: () => ({ press: "Open", tip: "Open" }) });
      low.append(pill.el, pill.news);
      on("run", (run) => pill.run(run));
      state.runBegins("test", false);
      const row = "Reading the detailed balances from every portfolio account before comparing the latest limits";
      state.stepRow(row);
      const what = low.querySelector(".pill-what");
      const rect = what.getBoundingClientRect();
      const text = what.firstChild;
      const ranges = [...row.matchAll(/\S+/g)].map(({ index, 0: word }) => {
        const range = document.createRange();
        range.setStart(text, index);
        range.setEnd(text, index + word.length);
        const r = range.getBoundingClientRect();
        return { left: r.left, right: r.right, top: r.top, bottom: r.bottom };
      });
      const partial = ranges.filter((r) => r.top < rect.bottom && r.bottom > rect.top && r.left < rect.right && r.right > rect.right + 0.5);
      const fallback = { text: what.textContent, partial: partial.length, lines: new Set(ranges.map((r) => Math.round(r.top))).size };
      state.apply({ kind: "run", data: { state: "running", label: "Reading balances", step: 3, of: 7 } });
      state.stepRow("A later verbose status row");
      return { fallback, short: low.querySelector(".pill-line").textContent };
    });
    assert.ok(result.fallback.lines > 1, "the fallback must be long enough to wrap");
    assert.equal(result.fallback.partial, 0, "the fallback ends between words");
    assert.equal(result.short, "Reading balances · 3 of 7", "the server label takes precedence over the row");
  }),
  check(26, "a live page gets its new button row within 1.5 seconds, even while the chat changes", async (keep) => {
    const b = await testPage(keep);
    await pause(900);
    const positions = await b.page.evaluate(async () => {
      const button = document.querySelector("#workarea button");
      const panel = document.querySelector('[data-panel-id="right-panel"]');
      const marker = document.createElement("div");
      document.querySelector("#workarea").append(marker);
      const timer = setInterval(() => {
        marker.replaceChildren(document.createElement("i"));
        document.querySelector("#message-box").replaceChildren(document.createElement("i"));
      }, 90);
      try {
        const seen = [];
        for (const top of [60, 20]) {
          button.style.top = top + "px";
          button.replaceChildren("Live");
          await new Promise((resolve) => setTimeout(resolve, 1500));
          seen.push(panel.getBoundingClientRect().top);
        }
        return seen;
      } finally { clearInterval(timer); }
    });
    assert.deepEqual(positions, [96, 56]);
  }),

  check(27, "every frame of a resize keeps box and pill in their corner", async (keep) => {
    const b = await testPage(keep);
    const { page } = b;
    await page.locator("#workarea button").evaluate((el) => el.remove());
    await pause(900);
    for (const target of [PANEL, ".pill"]) {
      if (target === ".pill") await boxOf(b).set("pill");
      await page.locator(target).evaluate((el) => {
        window.gaps = [];
        const look = () => {
          window.gaps.push(Math.round(innerWidth - el.getBoundingClientRect().right));
          window.frame = requestAnimationFrame(look);
        };
        look();
      });
      for (const width of [1480, 1400, 1280, 1240, 1500]) {
        await page.setViewportSize({ width, height: 950 });
        await pause(60);
      }
      const gaps = await page.evaluate(() => { cancelAnimationFrame(window.frame); return [...new Set(window.gaps)]; });
      assert.deepEqual(gaps, [24], target);
    }
  }),

  check(28, "docking preserves two columns through a resize and reload, even with a saved dock", async (keep) => {
    const b = keep(await openBrowser({ viewport: WIDE }));
    const { page, context } = b;
    const box = boxOf(b);
    // Keep the app's real layout saves across reloads, in this check only.
    const saved = {};
    await context.route("**/app/dash/sync", (route) => {
      if (route.request().method() !== "POST") return route.fallback();
      Object.assign(saved, route.request().postDataJSON().items);
      return route.fulfill({ json: {} });
    });
    await context.route("**/app/dash/validate-and-sync", async (route) => {
      const response = await route.fetch();
      const json = await response.json();
      for (const [id, item] of Object.entries(json.owned)) if (saved[id]) item.content = saved[id];
      await route.fulfill({ response, json });
    });
    await context.addInitScript(() => {
      window.samples = [];
      const record = () => {
        const chat = document.querySelector('[data-panel-id="right-panel"]');
        const grid = document.querySelector("#workarea .react-grid-layout");
        if (chat && grid && grid.clientWidth) window.samples.push([getComputedStyle(chat).position, grid.clientWidth]);
        requestAnimationFrame(record);
      };
      requestAnimationFrame(record);
    });
    await b.open("/app");
    await page.locator("#sidebar").getByText("Reference backend tour", { exact: true }).first().click();
    const layout = async () => {
      await page.locator(".react-grid-item").nth(2).waitFor();
      await pause(650);
      const result = await page.evaluate(() => {
        const cards = [...document.querySelectorAll(".react-grid-item")].map((e) => {
          const { x, y, width, height } = e.getBoundingClientRect();
          return [x, y, width, height].map(Math.round);
        });
        return { cards, width: document.querySelector(".react-grid-layout").clientWidth };
      });
      assert.ok(new Set(result.cards.map(([x]) => x)).size >= 2, JSON.stringify(result));
      assert.ok(result.width >= 784);
      return result.cards;
    };
    await page.locator("#workarea .group\\/widget.overflow-auto > button").first().click();
    await box.set("open");
    const original = await layout();
    assert.equal(await box.dock.isVisible(), false, "no dock at 1500");
    await box.set("pill");
    await box.pill.press("ArrowDown");
    assert.ok(!(await page.getByRole("menuitem").allInnerTexts()).includes("Dock to the side"));
    await page.keyboard.press("Escape");
    await box.set("open");
    await page.setViewportSize(ROOMY);
    const wide = await layout();
    await box.dock.click();
    assert.equal(await box.state(), "docked");
    await layout();
    await page.setViewportSize(WIDE);
    assert.equal(await box.state(), "open");
    assert.deepEqual(await layout(), original);
    await b.reload();
    assert.deepEqual(await layout(), original);
    assert.ok(await page.evaluate(() => window.samples.length > 0 &&
      window.samples.every(([position, width]) => position === "fixed" && width >= 784)), "safe from first paint");
    await page.setViewportSize(ROOMY);
    await layout();
    assert.equal(await box.state(), "docked", "the user's choice returns");
    await box.dock.click();
    assert.deepEqual(await layout(), wide);
    await b.reload();
    assert.deepEqual(await layout(), wide);
  }),

  check(29, "the keyboard lights a whole edge, and both edges of the corner", async (keep) => {
    const b = keep(await openBrowser({ viewport: WIDE }));
    await b.open("/app/connections");
    const box = boxOf(b);
    await box.set("open");
    await b.page.locator(".handle").focus();
    for (const pulls of ["width", "height", "both"]) {
      await b.page.keyboard.press("Tab");
      const lit = await b.page.locator(".frame").evaluate((el) => {
        const edge = el.getRootNode().activeElement;
        const css = getComputedStyle(el, "::after");
        const sample = document.createElement("span");
        sample.style.color = "var(--oa-focus)";
        el.append(sample);
        const color = getComputedStyle(sample).color;
        sample.remove();
        return { grip: edge?.dataset.pulls, seen: edge?.matches(":focus-visible"),
          width: css.borderLeftWidth === "2px" && css.borderLeftColor === color && parseFloat(css.height) >= el.offsetHeight - 4,
          height: css.borderBottomWidth === "2px" && css.borderBottomColor === color && parseFloat(css.width) >= el.offsetWidth - 4 };
      });
      assert.deepEqual(lit, { grip: pulls, seen: true, width: pulls !== "height", height: pulls !== "width" });
    }
    const before = await box.service("rect");
    await b.page.keyboard.press("ArrowLeft");
    await b.page.keyboard.press("ArrowUp");
    const after = await box.service("rect");
    assert.equal(after.width, before.width + 24);
    assert.equal(after.height, before.height - 24);
  }),

  check(30, "the working pill grows from its own spot only into free space, and still offers Stop", async (keep) => {
    const b = keep(await openBrowser({ viewport: WIDE }));
    const { page } = b;
    const box = boxOf(b);
    await b.open("/app");
    await page.locator("#sidebar").getByText("Research desk", { exact: true }).first().click();
    const card = page.locator("[data-widget-id]").first();
    await card.locator("iframe").waitFor();
    await box.set("pill");
    const label = "Reading the limits of every holding in this portfolio against the benchmark";
    const work = (on) => page.evaluate(async ({ label, on }) => {
      const { set } = await import("/our-agent/core/state.js");
      set("run", on ? { state: "running", label, step: 2, of: 5 } : { state: "idle" });
    }, { label, on });
    for (const width of [768, 900]) {
      await page.setViewportSize({ width, height: 900 });
      if (width === 900) await card.locator("p").first().evaluate((el) => {
        el.firstChild.data = "Risk by name for every position of the fund, sorted by its share of the whole risk, with last week beside it";
      });
      await pause(1000);
      const rest = await box.pill.boundingBox();
      await work(true);
      await pause(850);
      const drawn = await box.pill.boundingBox();
      assert.equal(drawn.x + drawn.width, rest.x + rest.width);
      assert.equal(drawn.y, rest.y);
      const occupied = await card.evaluate((el) => [...el.querySelectorAll("p, button, iframe")].map((part) => {
        const { x, y, width, height } = part.getBoundingClientRect();
        return { x, y, width, height };
      }));
      if (drawn.width > 40) assert.deepEqual(occupied.filter((r) => overlap(r, drawn)), []);
      assert.ok(!overlap(await card.locator("p").first().boundingBox(), drawn), "the title stays clear");
      if (width === 768) {
        assert.ok(drawn.width > 40 && drawn.width < 316, "shortened in the widget header");
        const shown = await page.locator(".pill-what").innerText();
        assert.ok(shown.endsWith("…") && label.startsWith(shown.slice(0, -1) + " "), shown);
        await work(false);
      } else {
        assert.equal(drawn.width, 40, "no room for 96 px of text");
        assert.ok((await box.pill.evaluate((el) =>
          el.getRootNode().getElementById(el.getAttribute("aria-describedby")).textContent)).includes(label));
        await box.pill.hover();
        assert.ok((await page.locator(".tip").innerText()).includes(label));
        await box.pill.press("ArrowDown");
        await page.getByRole("menuitem", { name: /^Stop/ }).waitFor();
        await page.keyboard.press("Escape");
        await box.pill.click({ button: "right" });
        await page.getByRole("menuitem", { name: /^Stop/ }).waitFor();
        await page.keyboard.press("Escape");
      }
    }
    await page.setViewportSize(WIDE);
    await pause(1000);
    assert.ok((await box.pill.boundingBox()).width > 40, "the line returns");
  }),

  check(31, "one move to late dashboard buttons, and no detour on a reload", async (keep) => {
    const b = keep(await openBrowser({ signedIn: false, viewport: WIDE }));
    const { page } = b;
    await b.context.route("**/app/late-*", (route) => route.fulfill({ contentType: "text/html", body: `<!doctype html>
      <script src="/our-agent/screen.js"></script>
      <style>* { box-sizing:border-box } #workarea { position:fixed; inset:0 }
        #workarea button { position:absolute; right:24px; height:24px }</style>
      <div id="center-right-group">
        <main data-panel id="workarea" data-panel-id="middle-panel"></main>
        <section data-panel data-panel-id="right-panel" data-panel-size="42.0">
          <div id="ws-copilot-header"><div id="ws-copilot-header-buttons"><button>Close</button></div></div>
          <div id="message-box"></div>
        </section>
      </div>
      <script>
        const panel = document.querySelector('[data-panel-id="right-panel"]');
        window.heights = [];
        const watch = () => {
          const top = Math.round(panel.getBoundingClientRect().top);
          if (top !== window.heights.at(-1)) window.heights.push(top);
          requestAnimationFrame(watch);
        };
        requestAnimationFrame(watch);
        window.draw = (top, delay) => {
          const area = document.getElementById("workarea");
          area.replaceChildren();
          setTimeout(() => {
            area.innerHTML = '<div class="react-grid-layout"><div data-widget-id="one"><button style="top:' +
              top + 'px">Action</button></div></div>';
          }, delay);
        };
        if (location.pathname.endsWith("first")) draw(100, 0);
        else draw(24, 3000);
      </script>` }));
    await b.open("/app/late-first");
    await page.waitForFunction(() => window.heights.at(-1) === 136);
    await page.evaluate(() => {
      window.heights = [136];
      history.pushState({}, "", "/app/late-next");
      window.draw(24, 3000);
    });
    await pause(2100);
    const waiting = await page.evaluate(() => window.heights);
    await pause(1900);
    const change = await page.evaluate(() => window.heights);
    await b.reload();
    await pause(4100);
    const again = await page.evaluate(() => window.heights);
    assert.deepEqual(again, [60], "the saved page at this width, from first paint");
    assert.equal(change.at(-1), 60);
    assert.ok(change.every((y, i) => i === 0 || y < change[i - 1]), JSON.stringify(change));
    assert.deepEqual(waiting, [136], "hold while the next page is empty");
    // Apps leaves its refresh button in the row while loading but disables hit testing.
    await page.evaluate(() => {
      window.heights = [60];
      const button = document.querySelector("#workarea button");
      button.parentElement.style.cssText = "position:absolute; inset:0 0 auto; height:50px";
      button.disabled = true;
      button.style.pointerEvents = "none";
      button.textContent = "Loading";
    });
    await pause(1500);
    assert.deepEqual(await page.evaluate(() => window.heights), [60], "the loading row keeps its height");
  }),

  check(32, "focus goes to the input in every open view, and back to the pill after a tour", async (keep) => {
    const b = keep(await openBrowser({ viewport: ROOMY }));
    const { page } = b;
    const box = boxOf(b);
    await b.open("/app/connections");
    await box.set("open");
    const input = async () => {
      await box.close.focus();
      assert.equal(await box.service("focus"), true);
      assert.equal(await page.evaluate(() => document.activeElement.id), "copilot-input");
    };
    await input();
    await box.dock.click();
    await box.still();
    await input();
    await box.dock.click();
    await box.full.click();
    await box.still();
    await input();
    await box.full.click();
    await box.set("pill");
    await page.locator("#sidebar #connections").focus();
    assert.equal(await box.service("focus"), true);
    assert.equal(await box.pill.evaluate((el) => el.matches(":focus")), true);
    for (const key of ["Escape", "Enter"]) {
      await page.evaluate(async () => {
        const { startTour } = await import("/our-agent/act/tour.js");
        await startTour({ title: "A look", steps: [
          { title: "Your data", note: "Here are the connections.", target: "@sidebar.connections" },
          { title: "Your agents", note: "Here they are.", target: "@sidebar.ai" },
        ] }, {});
      });
      await page.locator("[data-tour] [data-next]").press("Enter");
      const done = page.getByRole("button", { name: "Done", exact: true });
      await done.focus();
      await page.keyboard.press(key);
      await done.waitFor({ state: "detached" });
      assert.equal(await box.pill.evaluate((el) => el.matches(":focus")), true, key);
    }
  }),

];

async function perform({ n, name, run, shares }) {
  const open = [];
  const started = Date.now();
  let problem = null;
  try {
    await run((b) => { open.push(b); return b; });
  } catch (error) {
    problem = error;
  }
  const windows = [...(shares ? [(await shared?.catch(() => null))?.b] : []), ...open].filter(Boolean);
  const errors = windows.flatMap((b) => b.errors.splice(0));
  if (!problem && errors.length) {
    problem = new Error(`console errors from our files: ${JSON.stringify(errors.slice(0, 3))}`);
  }
  const broken = [];
  if (problem) {
    await windows.at(-1)?.shot(`box-fail-${n}`).catch(() => {});
    for (const b of windows) broken.push(await b.brokenBecause());
  }
  await Promise.all(open.map((b) => b.close().catch(() => {})));
  results.push(!problem);
  const seconds = ((Date.now() - started) / 1000).toFixed(1);
  console.log(`${problem ? "FAIL" : "PASS"} ${n} ${name} (${seconds} s)`);
  if (problem) console.log(`     ${(problem.stack ?? problem.message).split("\n").slice(0, 16).join("\n     ")}`);
  for (const why of broken.filter(Boolean)) console.log(`     ${why}`);
}

const wanted = process.argv.slice(2).map(Number);
const chosen = checks.filter(({ n }) => !wanted.length || wanted.includes(n));
const inTurn = async (list) => { for (const each of list) await perform(each); };
await inTurn(chosen.filter(({ shares }) => shares));
await (await shared?.catch(() => null))?.b.close();
await inTurn(chosen.filter(({ shares }) => !shares));
process.exit(results.length && results.every(Boolean) ? 0 : 1);
