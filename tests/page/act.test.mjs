// Package act: tours, pressing and typing for the user, the question. node tests/page/act.test.mjs [number …]
// One line per check. Uses the shared copy of FINOS Workspace, a signed-in test account (OA_STATE)
// and the fake agent of harness/agent.mjs. Creates chats and nothing else: "Do it" is only ever
// pressed for things of the corner() below, which this file puts on their page, and for fields that
// are then closed without saving.

// Check 9 is about an account that cannot add agents. It only looks, so it may run with one of type User too;
// with any other account this window plays one.

import assert from "node:assert/strict";
import fs from "node:fs/promises";
import path from "node:path";
import { PAGE_DIR, openBrowser } from "./harness/browser.mjs";
import { firstDashboard, newChat, pause, until } from "./harness/steps.mjs";

/** Loading their app is what takes the time, so the checks share windows, which run side by side. Only the
    first one needs the dashboard, which is the heaviest page. */
const WINDOWS = {
  tour: { theme: "dark" },
  deeds: { theme: "dark", at: "/app/ai" },
  rules: { theme: "light", at: "/app/connections" },
  fresh: { theme: "light", at: "/app", agentless: true },
  builtin: { theme: "light", at: "/app", onlyBuiltIn: true, reducedMotion: "reduce" },
  late: { theme: "light", at: "/app", onlyBuiltIn: true, lateSettings: true },
  add: { theme: "light", at: "/app/connections", onlyBuiltIn: true },
  account: { theme: "light", at: "/app", onlyBuiltIn: true },
  user: { at: "/app", onlyBuiltIn: true, asUser: true, config: { name: "49 Pilot", agent_base: "http://our-agent:6070" } },
};

/** The time the server gives a command that may ask the user. */
const { tools } = JSON.parse(await fs.readFile(path.join(PAGE_DIR, "tools.json"), "utf8"));
const timeOf = (name) => {
  const { timeout_ms } = tools.find((tool) => tool.name === name);
  return { timeout_ms, patience: timeout_ms + 5000 };
};
const LONG = timeOf("screen_click");
const CONFIRM = timeOf("confirm");

const high = (b) => b.page.locator("oa-layer[data-layer=high]");
const card = (b) => high(b).locator(".card[role=dialog]");
const press = (b, name) => card(b).getByRole("button", { name, exact: true }).click();
const focused = (b) => b.page.evaluate(() =>
  document.querySelector("oa-layer[data-layer=high]").shadowRoot.activeElement?.textContent ?? "");
const outcome = (result) => result?.error?.code ?? result?.data ?? null;
const endings = (b) => b.agent.of("event").filter(({ name }) => name === "tour_ended");
const consents = (b) => b.agent.of("event").filter(({ name }) => name === "consent").map(({ data }) => data);
const stops = (b) => b.agent.of("event").filter(({ name }) => name === "stop");
/** What the pill's menu offers. */
async function menuOf(b) {
  await b.page.locator(".pill-main").click({ button: "right" });
  const items = b.page.getByRole("menuitem");
  await items.first().waitFor();
  const labels = await items.allInnerTexts();
  await b.page.keyboard.press("Escape");
  await items.first().waitFor({ state: "detached" });
  return labels;
}
const setBox = (b, state) => b.page.evaluate(async (to) => (await import("/our-agent/core/services.js")).services.box.set(to), state);

/** Waits for the question of a command, or fails with what the command answered instead. */
const asked = (b, command) => Promise.race([
  card(b).waitFor(),
  command.then((result) => { throw new Error(`no question, but ${JSON.stringify(outcome(result))} ${result?.error?.message ?? ""}`); }),
]);
/** Answers the question of a command with a real press and resolves with its result. */
async function answer(b, command, name) {
  await asked(b, command);
  await press(b, name);
  const result = await command;
  await card(b).waitFor({ state: "detached" });
  return result;
}

/** Asks a question and lets the fake agent play `play`; resolves with what it returns. byEvent: while a
    dialog of theirs is open it holds the focus, so the question goes in by event. */
async function turn(b, play, { byEvent = false, ends = "done" } = {}) {
  const before = b.agent.questions.length;
  const played = new Promise((done, failed) => {
    b.agent.play = async (t) => {
      await play(t).then(done, failed);
      t.say("Done.");
    };
  });
  played.catch(() => {});
  if (byEvent) {
    await b.page.evaluate(() => window.dispatchEvent(new CustomEvent("copilotSubmit", { detail: { question: "Go on", addHumanMessage: true } })));
  } else {
    await newChat(b);
    await b.ask("Do this for me");
  }
  await until(() => b.agent.questions.length > before, 30000, "the question");
  const result = await played;
  await b.page.locator(`html[data-oa-run=${ends}]`).waitFor();
  return result;
}

/** Puts controls of ours on their page and notes every event that reaches one of them. */
const corner = (b, html) => b.page.evaluate((inner) => {
  document.getElementById("test-corner")?.remove();
  const box = document.createElement("section");
  box.id = "test-corner";
  box.style.cssText = "position:fixed;left:290px;top:330px;width:640px;max-height:560px;z-index:30;padding:16px;display:flex;"
    + "flex-wrap:wrap;gap:10px;align-items:center;background:Canvas;color:CanvasText";
  box.innerHTML = inner;
  window.cornerSaw = [];
  for (const type of ["pointerdown", "mousedown", "pointerup", "mouseup", "click", "input", "change"]) {
    box.addEventListener(type, (event) => {
      const el = event.target.closest("button, a, input, textarea, select, [role]");
      window.cornerSaw.push(`${type} ${el?.id || el?.textContent.trim() || "?"}`);
      if (type === "click" && el?.tagName === "A") event.preventDefault();
    });
  }
  document.getElementById("workarea").append(box);
}, html);
const saw = (b, type) => b.page.evaluate((only) => window.cornerSaw.filter((each) => !only || each.startsWith(only)), type);

const toPage = (b, page) => b.page.evaluate(async (name) => (await import("/our-agent/core/router.js")).open({ page: name }), page);

/** The first line of the question, who asks, and the Stop at its end. `shot(name)` takes its picture, looks whether
    the two stand well together, and returns how wide the card is. */
function firstLine(b, theme) {
  const stop = card(b).getByRole("button", { name: "Stop the answer" });
  const look = async (what) => {
    const [paper, line, own] = [await card(b).boundingBox(), await card(b).locator(".ask-who").evaluate((el) => {
      const words = document.createRange();
      words.selectNodeContents(el);
      return [...words.getClientRects()].map(({ x, y, width, height }) => ({ x, y, width, height }));
    }), await stop.boundingBox()];
    const [first] = line;
    assert.ok(Math.abs(own.y + own.height / 2 - first.y - first.height / 2) <= 1.5, `${what}: in one line with who asks: ${JSON.stringify([own, first])}`);
    for (const each of line) assert.ok(each.x + each.width <= own.x || each.y >= own.y + own.height, `${what}: not on the words: ${JSON.stringify([own, each])}`);
    const toEdge = paper.x + paper.width - own.x - own.width;
    assert.ok(toEdge > 0 && toEdge < 12, `${what}: at the right end of the card: ${toEdge}`);
    const widths = line.map(({ width }) => Math.round(width));
    assert.ok(line.length <= (paper.width < 280 ? 3 : 2) && Math.min(...widths) > Math.max(...widths) / 2, `${what}: no word stands alone in a line: ${widths}`);
    return paper.width;
  };
  return {
    stop,
    async shot(name) {
      // Its new place first, then the time it has to stand there.
      await pause(400);
      await card(b).locator("[data-kind=primary], [data-kind=danger]").and(b.page.locator(":not([aria-disabled])")).waitFor();
      await b.shot(`act-stop-${name}-${theme}`);
      return look(name);
    },
  };
}

// ---- tours ---------------------------------------------------------------------------------------

const step = (b, at, of) => high(b).locator("[data-tour] .card").filter({ hasText: `${at} of ${of}` });
/** Waits until a step stands alone, and returns its ring. */
async function stands(b, at, of) {
  await step(b, at, of).waitFor();
  await until(async () => await high(b).locator("[data-tour] .card").count() === 1, 5000, "the last card to leave");
  await pause(450);
  return high(b).locator("[data-ring]").evaluateAll((all) => all.map((el) => { const { x, y, width, height } = el.getBoundingClientRect(); return { x, y, width, height }; }));
}
const around = async (ring, locator, what) => {
  const box = await locator.boundingBox();
  assert.ok(ring && box && ring.x <= box.x && ring.y <= box.y && ring.x + ring.width >= box.x + box.width
    && ring.y + ring.height >= box.y + box.height && ring.width < box.width + 40, `the ring is around ${what}: ${JSON.stringify([ring, box])}`);
};
const pathOf = (b) => new URL(b.page.url()).pathname;
const connectBackend = (b) => b.page.getByRole("button", { name: "Connect Backend" });
const nothingLeft = async (b) => {
  await until(async () => await high(b).locator("[data-tour], [data-ring], .dim").count() === 0, 5000, "card, ring and dim to go");
  assert.equal(await b.page.evaluate(() => sessionStorage.getItem("oa.tour") ?? "null"), "null", "the tab keeps no tour");
};

const MORNING = {
  title: "First morning",
  steps: [
    { title: "Your dashboards", note: "Each one is **a page of widgets**.", target: "@sidebar.dashboards" },
    { title: "Your sources", note: "Every source of data that is connected.", open: { page: "connections" }, target: "Reference backend" },
    { title: "Add one", note: "Press **Connect Backend** to add your own prices.", open: { page: "connections" }, target: "button:Connect Backend", advance: "click" },
    { title: "Your agents", note: "Agents are added here.", open: { page: "ai" }, target: "button:Add Agent" },
  ],
};

/** This window plays a workspace that has no agent and no built-in one; nothing reaches the account. */
async function withoutAgent({ context }) {
  await context.route(/^https?:\/\/[^/]+\/config\.js$/, async (route) => {
    const response = await route.fetch();
    return route.fulfill({ response, body: `${await response.text()}\nwindow.__APP_CONFIG__.copilot.defaultCopilot = false;` });
  });
  await context.route(/\/app\/custom-copilot(\/.*)?$/, (route) => route.fulfill({ json: [] }));
  await context.addInitScript(() => localStorage.removeItem("copilot"));
}

/** This window plays an account of type User: their own app then draws what such an account sees. With an
    account that is one, nothing is changed, and `b.onlyLooks` is true. */
async function asUserAccount(b) {
  await b.context.route(/\/app\/(session|access|dash\/validate-and-sync)$/, async (route) => {
    const response = await route.fetch();
    const json = await response.json().catch(() => null);
    const holder = json?.access ?? json;
    if (holder?.user_type) {
      b.onlyLooks = holder.user_type === "User";
      holder.user_type = "User";
    }
    return json ? route.fulfill({ response, json }) : route.fulfill({ response });
  });
}

/** From now on this window gets our settings two seconds late, changed by what is in `settings`. Returns the
    function that ends it. */
async function lateSettings({ context }, settings = {}) {
  const address = "**/our-agent/config.json";
  const slow = async (route) => {
    await pause(2000);
    if (!Object.keys(settings).length) return route.fallback();
    return route.fulfill({ json: settings });
  };
  await context.route(address, slow);
  return () => context.unroute(address, slow);
}

const checks = [
  {
    n: 32, window: "account", name: "the account list is checked before an invitation",
    async run({ b }) {
      const { context, page } = b;
      const card = page.locator("[data-invite] .card");
      const title = card.locator(".card-title");
      assert.equal(await title.innerText(), "49 Pilot is not in this chat yet", "an empty list invites to add");
      const base = await page.evaluate(async () => (await import("/our-agent/core/config.js")).config.agent_base);

      // Keep their saved list empty. Hold the independent answer until the invitation
      // would otherwise have appeared, then tell it the account already has our agent.
      let requests = 0;
      let release;
      const pending = new Promise((done) => { release = done; });
      await context.route(/\/app\/custom-copilot$/, async (route) => {
        requests += 1;
        if (requests === 1) return route.fulfill({ json: [] });
        await pending;
        await route.fulfill({ json: [{ url: base }] });
      });
      await b.reload();
      await pause(2400);
      try {
        assert.equal(await card.count(), 0, "no invitation before the late answer");
        assert.equal(requests, 2, "their GET and one of ours");
      } finally { release(); }
      assert.equal(await title.innerText(), "49 Pilot is not picked in this chat");
      await b.shot("act-invite-pick-light");
      await card.getByRole("button", { name: "Show me" }).press("Enter");
      await stands(b, 1, 1);
      assert.equal(await focused(b), "Done", "accepting an invitation by key is not typing");
      const pick = step(b, 1, 1);
      assert.match(await pick.innerText(), /Pick 49 Pilot here. Then open a dashboard/);
      await b.shot("act-picker-light");
      const gap = await pick.evaluate((el) => document.querySelector('[data-panel-id="right-panel"]').getBoundingClientRect().left
        - el.getBoundingClientRect().right);
      assert.ok(gap >= 13, `beside the chat with a gap: ${gap}`);
      await page.evaluate((url) => {
        const saved = JSON.parse(localStorage.getItem("copilot"));
        saved.state.selectedCopilot = { endpoints: { query: url + "/v1/query" } };
        localStorage.setItem("copilot", JSON.stringify(saved));
      }, base);
      await pick.getByText(/is picked here now/).waitFor();
      await page.keyboard.press("Tab");
      await page.keyboard.press("Enter");
      await until(() => page.evaluate(async () => Boolean((await import("/our-agent/lead/elements.js")).openLayer())), 3000, "the picker menu");
      await page.keyboard.press("Escape");
      assert.equal(await pick.count(), 1, "the open menu owns Escape");
      await page.keyboard.press("Escape");
      await nothingLeft(b);
      assert.equal(requests, 2, "Show me reused the answer");

      // The account's newer empty answer overrides a stale saved entry; a later addition wins.
      const freshness = await page.evaluate(async (url) => {
        const original = localStorage.getItem("copilot");
        const saved = JSON.parse(original);
        saved.state.selectedCopilot = null;
        saved.state.externalCopilotHolders = [{ url }];
        localStorage.setItem("copilot", JSON.stringify(saved));
        const fetchBefore = window.fetch;
        window.fetch = async () => new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } });
        try {
          const account = await import("/our-agent/act/account.js?freshness");
          await account.checkAccount();
          const stale = account.canPick();
          saved.state.externalCopilotHolders = [];
          localStorage.setItem("copilot", JSON.stringify(saved));
          account.canPick();
          saved.state.externalCopilotHolders = [{ url }];
          localStorage.setItem("copilot", JSON.stringify(saved));
          return [stale, account.canPick()];
        } finally { window.fetch = fetchBefore; localStorage.setItem("copilot", original); }
      }, base);
      assert.deepEqual(freshness, [false, true]);

      // An unavailable list is not an empty list. The menu is allowed one retry.
      requests = 0;
      await context.route(/\/app\/custom-copilot$/, (route) => {
        requests += 1;
        if (requests === 2) return; // No answer to our GET. Only the menu can try again.
        return route.fulfill(requests === 1 ? { json: [] } : { status: 503, json: {} });
      });
      await b.reload();
      await until(() => requests === 2, 5000, "the independent request");
      await pause(8300);
      assert.equal(requests, 2);
      assert.equal(await card.count(), 0, "no invitation on failure");
      await setBox(b, "pill");
      await page.locator(".pill-main").click({ button: "right" });
      await page.getByRole("menuitem", { name: "Show me how to add 49 Pilot" }).click();
      await stands(b, 1, 6);
      assert.equal(requests, 3, "one retry, then the add tour");
      await page.keyboard.press("Escape");
      await nothingLeft(b);
    },
  },
  {
    n: 28, window: "rules", name: "keyboard stays in tours and returns to chat, and follows the red card",
    async run({ b }) {
      const { page } = b;
      await setBox(b, "open");
      await corner(b, '<button id="tour-control">Tour control</button>');
      const start = async (target) => page.evaluate(async (name) => {
        await (await import("/our-agent/act/tour.js")).startTour({ title: "Keys", steps: [
          { note: "First", target: name, advance: "click" }, { note: "Last", target: "@sidebar.ai" },
        ] }, {});
      }, target);
      const active = () => page.evaluate(() => {
        const high = document.querySelector('oa-layer[data-layer="high"]').shadowRoot;
        const el = high.activeElement || document.activeElement;
        return el?.id || el?.textContent.trim();
      });
      await start("button:Tour control");
      await stands(b, 1, 2);
      const round = async (...keys) => {
        const stops = [];
        for (const key of keys) { await page.keyboard.press(key); stops.push(await active()); }
        return stops;
      };
      const buttons = ["Stop", "Skip", "tour-control", "Skip"];
      assert.deepEqual(await round("Tab", "Tab", "Tab", "Shift+Tab"), buttons);
      // Hold the first frame of the fade: even then the two buttons are keyboard stops.
      await page.keyboard.press("Tab");
      await step(b, 1, 2).evaluate((el) => { el.style.opacity = "0"; });
      assert.deepEqual(await round("Tab", "Tab", "Tab", "Shift+Tab"), buttons);
      await step(b, 1, 2).evaluate((el) => { el.style.opacity = ""; });
      await page.keyboard.press("Escape");
      await nothingLeft(b);
      assert.equal(await page.evaluate(() => document.activeElement?.id), "copilot-input");
      await page.evaluate(() => {
        const dialog = document.createElement("div");
        dialog.setAttribute("role", "dialog"); dialog.id = "tour-dialog";
        dialog.style.cssText = "position:fixed;left:300px;top:120px;z-index:100;background:white;padding:20px";
        dialog.innerHTML = '<button id="first">First</button><input id="words"><button id="action">Dialog action</button><button id="last">Last</button>';
        document.body.append(dialog);
      });
      await start("button:Dialog action");
      await stands(b, 1, 2);
      assert.deepEqual(await round("Tab", "Tab", "Tab", "Tab", "Shift+Tab"), ["last", "Stop", "Skip", "first", "Skip"]);
      assert.deepEqual(await round("Tab", "Tab"), ["first", "words"]);
      await page.keyboard.type("type here");
      await page.keyboard.press("ArrowLeft");
      assert.equal(await page.locator("#words").inputValue(), "type here");
      assert.deepEqual(await round("Tab", "Tab", "Tab", "Shift+Tab", "Tab"), ["action", "last", "Stop", "last", "Stop"]);
      await page.keyboard.press("Escape");
      assert.equal(await step(b, 1, 2).count(), 1, "the open dialog owns Escape");
      await page.evaluate(() => document.getElementById("tour-dialog").remove());
      await page.keyboard.press("Escape");
      await nothingLeft(b);
      await page.evaluate(async () => (await import("/our-agent/act/tour.js")).startTour({ title: "Done", steps: [
        { note: "First", target: "@sidebar.connections" }, { note: "Last", target: "@sidebar.ai" },
      ] }, {}));
      await stands(b, 1, 2);
      await page.keyboard.press("ArrowRight");
      await stands(b, 2, 2);
      await page.keyboard.press("Enter");
      await nothingLeft(b);
      assert.equal(await page.evaluate(() => document.activeElement?.id), "copilot-input");
      await turn(b, async (t) => {
        const command = t.command("confirm", { title: "Remove this", class: "delete" }, CONFIRM);
        await asked(b, command);
        await until(async () => await focused(b) === "Don't", 5000, "the safe answer");
        await page.keyboard.press("Tab"); assert.equal(await focused(b), "Stop");
        await page.keyboard.press("Shift+Tab"); await page.keyboard.press("Shift+Tab");
        assert.equal(await focused(b), "Do it");
        await page.keyboard.press("Escape"); assert.equal(outcome(await command), "declined");
      });
    },
  },
  {
    n: 33, window: "rules", name: "a waiting tour step stays until the next control works",
    async run({ b }) {
      await corner(b, '<button id="waiting">Wait here</button><button id="next-control" disabled>Next control</button>');
      await b.page.evaluate(async () => {
        const layer = document.querySelector('oa-layer[data-layer="high"]').shadowRoot;
        window.tourGaps = 0;
        const sample = () => {
          const cards = [...layer.querySelectorAll("[data-tour] .card")];
          if (!cards.some((card) => card.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }))) window.tourGaps++;
          window.watching = requestAnimationFrame(sample);
        };
        await (await import("/our-agent/act/tour.js")).startTour({ title: "Wait", steps: [
          { note: "Press", target: "button:Wait here", advance: "click" },
          { note: "Next", target: "button:Next control", advance: "click" },
          { note: "Done", open: { page: "ai" }, target: "button:Add Agent" },
        ] }, {});
        window.watching = requestAnimationFrame(sample);
      });
      await stands(b, 1, 3);
      await b.page.locator("#waiting").click();
      await step(b, 1, 3).getByText("That did not work yet. Try it again.").waitFor({ timeout: 10000 });
      await b.page.locator("#next-control").evaluate((el) => { el.disabled = false; });
      await stands(b, 2, 3);
      await b.page.locator("#next-control").click();
      await step(b, 2, 3).getByText("That did not work yet. Try it again.").waitFor({ timeout: 10000 });
      assert.equal(pathOf(b), "/app/connections", "a failed press did not open the next page");
      assert.equal(await b.page.evaluate(() => { cancelAnimationFrame(window.watching); return window.tourGaps; }), 0);
      await step(b, 2, 3).getByRole("button", { name: "Stop" }).click();
      await nothingLeft(b);
      await b.page.evaluate(async () => (await import("/our-agent/act/tour.js")).startTour({ title: "Skip", steps: [
        { note: "First", target: "button:Wait here", advance: "click" }, { note: "Missing", target: "button:Absent control" },
      ] }, {}));
      await stands(b, 1, 2);
      await step(b, 1, 2).getByRole("button", { name: "Skip" }).click();
      await step(b, 1, 2).getByText("The next step needs this one. Press it first.").waitFor();
      await step(b, 1, 2).getByRole("button", { name: "Stop" }).click();
      await nothingLeft(b);
    },
  },
  {
    n: 1, window: "tour", name: "a tour over three pages: Next, arrows, Back, a reload, the real button, Done",
    async run({ b, dashboard }) {
      let run;
      const before = endings(b).length;
      await b.page.evaluate(async (path) => (await import("/our-agent/core/router.js")).open({ path }), `/app/${dashboard.id}`);
      const began = await turn(b, async (t) => {
        run = t.run;
        return t.command("tour", MORNING, { patience: 20000 });
      });
      assert.deepEqual(began.data, { started: true, steps: 4 });
      const [ring] = await stands(b, 1, 4);
      await around(ring, b.page.locator('#sidebar [id^="tab-"]:not([id$="-tooltip"])').first(), "the dashboards");
      assert.equal(await focused(b), "Next", "Enter goes on");
      await b.shot("act-tour-dark");

      await step(b, 1, 4).getByRole("button", { name: "Next" }).click();
      await stands(b, 2, 4);
      assert.equal(pathOf(b), "/app/connections");
      await b.page.keyboard.press("ArrowRight");
      await stands(b, 3, 4);
      await b.page.keyboard.press("ArrowLeft");
      await stands(b, 2, 4);
      await step(b, 2, 4).getByRole("button", { name: "Back" }).click();
      await stands(b, 1, 4);
      assert.equal(pathOf(b), `/app/${dashboard.id}`, "Back finds the page of a step that named none");
      await b.page.keyboard.press("ArrowRight");
      await stands(b, 2, 4);
      await b.page.keyboard.press("ArrowRight");
      await stands(b, 3, 4);

      await b.reload();
      const [again] = await stands(b, 3, 4);
      await around(again, connectBackend(b), "the button after a reload");
      assert.equal(endings(b).length, before, "a reload is not the end of a tour");
      await connectBackend(b).click();
      const [last] = await stands(b, 4, 4);
      assert.equal(pathOf(b), "/app/ai", "the step after the press");
      assert.equal(await b.page.getByRole("dialog").count(), 0, "their dialog does not stay in the way");
      await around(last, b.page.getByRole("button", { name: "Add Agent" }), "Add Agent");
      await step(b, 4, 4).getByRole("button", { name: "Done" }).click();
      await nothingLeft(b);
      await until(() => endings(b).length > before, 5000, "tour_ended");
      assert.deepEqual(endings(b).slice(before).map(({ run: of, data }) => [of, data]), [[run, { finished: true, at_step: 4, of: 4 }]]);
    },
  },
  {
    n: 2, window: "tour", name: "Esc ends it and is told; the agent's own clear and a tour in place of a tour are not",
    async run({ b }) {
      const before = endings(b).length;
      const two = { title: "Two", steps: [{ note: "One.", target: "@sidebar.connections" }, { note: "Two.", target: "@sidebar.ai" }] };
      let run;
      await turn(b, async (t) => {
        run = t.run;
        assert.equal((await t.command("tour", two)).error, undefined);
        assert.equal((await t.command("clear", {})).error, undefined);
        await nothingLeft(b);
        await t.command("tour", MORNING, { patience: 20000 });
        await t.command("tour", two);
      });
      await stands(b, 1, 2);
      // While the user writes, the keys are theirs.
      await b.page.locator("#copilot-input").click();
      await b.page.keyboard.type("abc");
      for (const key of ["ArrowRight", "ArrowLeft"]) await b.page.keyboard.press(key);
      await pause(300);
      assert.equal(await step(b, 1, 2).count(), 1, "arrows in a text move the caret and not the tour");
      for (let i = 0; i < 3; i += 1) await b.page.keyboard.press("Backspace");
      assert.equal(endings(b).length, before, "nobody has ended a tour yet");
      await step(b, 1, 2).getByRole("button", { name: "Next" }).focus();
      await b.page.keyboard.press("Escape");
      await nothingLeft(b);
      await until(() => endings(b).length > before, 5000, "tour_ended");
      await pause(300);
      assert.deepEqual(endings(b).slice(before).map(({ run: of, data }) => [of, data]), [[run, { finished: false, at_step: 1, of: 2 }]]);
    },
  },
  {
    n: 3, window: "tour", name: "three quick arrows are three steps; a place that is missing is said; bad steps are refused",
    async run({ b }) {
      const at = (name, target) => ({ title: name, note: "Look here.", target });
      const { refused } = await turn(b, async (t) => {
        const codes = [];
        for (const steps of [[at("One", "@sidebar.ai")], [at("One", "@sidebar.ai"), { title: "No note" }], [at("One", "@sidebar.ai"), { note: "x", advance: "click" }]]) {
          codes.push(outcome(await t.command("tour", { title: "Bad", steps })));
        }
        codes.push(outcome(await t.command("tour", { title: "Lost", steps: [at("One", "button:Not here at all"), at("Two", "@sidebar.ai")] }, { patience: 20000 })));
        await nothingLeft(b);
        const began = await t.command("tour", { title: "Quick", steps: [
          at("One", "@sidebar.apps"), at("Two", "@sidebar.connections"), at("Three", "@sidebar.widgets"), at("Four", "@sidebar.ai"), at("Five", "button:Not here at all"), at("Six", "@sidebar.apps"),
        ] });
        assert.equal(began.error, undefined, JSON.stringify(began.error));
        return { refused: codes };
      });
      assert.deepEqual(refused, ["bad_args", "bad_args", "bad_args", "not_found"]);
      await stands(b, 1, 6);
      for (let i = 0; i < 3; i += 1) await b.page.keyboard.press("ArrowRight");
      const rings = await stands(b, 4, 6);
      assert.equal(rings.length, 1, "one ring");
      await around(rings[0], b.page.locator('#sidebar a[href="/app/ai"]'), "the fourth place");
      await b.page.keyboard.press("ArrowRight");
      const none = await stands(b, 5, 6);
      assert.equal(none.length, 0, "no ring around nothing");
      assert.match(await step(b, 5, 6).innerText(), /I cannot find this place/);
      await step(b, 5, 6).getByRole("button", { name: "Next" }).click();
      assert.equal((await stands(b, 6, 6)).length, 1, "the tour goes on behind it");
      await b.page.keyboard.press("ArrowRight");
      await nothingLeft(b);
    },
  },
  {
    n: 4, window: "add", name: "the tour that comes with the page: how our agent is added",
    async run({ b }) {
      const told = endings(b).length;
      await b.page.evaluate(async () => (await import("/our-agent/act/tour.js")).startBuiltIn("connect-agent"));
      await stands(b, 1, 6);
      assert.equal(pathOf(b), "/app/ai");
      await b.page.keyboard.press("ArrowRight");
      await stands(b, 2, 6);
      await b.shot("act-tour-light");
      await b.page.getByRole("button", { name: "Add Agent" }).click();
      await stands(b, 3, 6);
      const address = await step(b, 3, 6).locator("code").innerText();
      assert.match(address, /^https?:\/\//);
      await step(b, 3, 6).getByRole("button", { name: "Copy" }).click();
      await step(b, 3, 6).getByRole("button", { name: "Copied" }).waitFor();
      const url = b.page.getByRole("dialog").getByRole("textbox").first();
      await url.click();
      await url.fill(address);
      await b.page.keyboard.press("ArrowLeft");
      await b.shot("act-tour-dialog");
      await step(b, 3, 6).getByRole("button", { name: "Next" }).click();
      await stands(b, 4, 6);
      // Test and Add stay unpressed: Skip explains why it cannot go on.
      await step(b, 4, 6).getByRole("button", { name: "Skip" }).click();
      assert.equal(await step(b, 4, 6).locator(".tour-lost p").innerText(), "Press Test first: Add works only after it.");
      await step(b, 4, 6).getByRole("button", { name: "Stop" }).click();
      await nothingLeft(b);
      assert.equal(endings(b).length, told, "no run began it, so none is told");
    },
  },
  {
    n: 5, window: "fresh", name: "no agent is connected yet: the pill's menu offers that tour, and it stands without a chat",
    async run({ b }) {
      const { page } = b;
      assert.equal(await page.locator('[data-panel-id="right-panel"]').count(), 0, "their app shows no chat");
      await page.locator("oa-layer").getByRole("button", { name: "49 Pilot: add an agent", exact: true }).click();
      await page.getByRole("menuitem", { name: "Show me how to add 49 Pilot" }).click();
      await stands(b, 1, 6);
      assert.equal(pathOf(b), "/app/ai");
      await b.shot("act-tour-no-agent");
      await page.keyboard.press("ArrowRight");
      await stands(b, 2, 6);
      await page.keyboard.press("ArrowRight");
      assert.equal(await step(b, 2, 6).locator(".tour-lost p").innerText(), "Press Add Agent first.");
      await page.keyboard.press("Escape");
      await nothingLeft(b);
    },
  },

  {
    n: 6, window: "builtin", name: "only the built-in agent: a card beside the chat offers the tour; Not now is for good (reduced motion)",
    async run({ b }) {
      const { page } = b;
      const invitation = page.locator("[data-invite] .card");
      await invitation.waitFor();
      await pause(400);
      await b.shot("act-invite");
      assert.equal(await invitation.locator(".card-title").innerText(), "49 Pilot is not in this chat yet");
      const [paper, chat] = [await invitation.boundingBox(), await page.locator('[data-panel-id="right-panel"]').boundingBox()];
      assert.ok(paper.x + paper.width <= chat.x || paper.y >= chat.y + chat.height || paper.y + paper.height <= chat.y, `beside the chat: ${JSON.stringify([paper, chat])}`);
      assert.equal(await page.evaluate(() => document.activeElement?.localName), "body", "it takes no keyboard");
      // It speaks of a chat that is in view: with the chat closed the pill's menu is the way.
      await setBox(b, "pill");
      await invitation.waitFor({ state: "detached" });
      await pause(1500);
      assert.equal(await invitation.count(), 0, "not beside the pill");
      assert.ok((await menuOf(b)).includes("Show me how to add 49 Pilot"));
      await setBox(b, "open");
      await invitation.waitFor();
      await invitation.getByRole("button", { name: "Show me" }).click();
      await stands(b, 1, 6);
      assert.equal(await invitation.count(), 0, "the invitation is gone while the tour runs");
      await page.keyboard.press("ArrowRight");
      await stands(b, 2, 6);
      await page.keyboard.press("Escape");
      await nothingLeft(b);

      // Another visit: it is there once more, and "Not now" ends it.
      await b.reload();
      await invitation.getByRole("button", { name: "Not now" }).click();
      await invitation.waitFor({ state: "detached" });
      await b.reload();
      await pause(4000);
      assert.equal(await invitation.count(), 0, "not again after Not now");
    },
  },
  {
    n: 7, window: "tour", name: "the settings come two seconds late: a tour is there again after a reload, and its end is told",
    async run({ b }) {
      const before = endings(b).length;
      let run;
      await turn(b, async (t) => {
        run = t.run;
        const began = await t.command("tour", { title: "Two", steps: [{ note: "One.", target: "@sidebar.connections" }, { note: "Two.", target: "@sidebar.ai" }] });
        assert.equal(began.error, undefined, JSON.stringify(began.error));
      });
      await stands(b, 1, 2);
      const inTime = await lateSettings(b);
      try {
        await b.reload();
        await stands(b, 1, 2);
        await step(b, 1, 2).getByRole("button", { name: "Stop" }).click();
        await nothingLeft(b);
        await until(() => endings(b).length > before, 5000, "tour_ended");
        assert.deepEqual(endings(b).slice(before).map(({ run: of, data }) => [of, data]), [[run, { finished: false, at_step: 1, of: 2 }]]);
      } finally { await inTime(); }
    },
  },
  {
    n: 8, window: "late", name: "the settings come two seconds late: the invitation comes all the same; a firm that switched it off keeps the offer in the menu",
    async run({ b }) {
      const invitation = b.page.locator("[data-invite] .card");
      await invitation.waitFor();
      const agent_base = await b.page.evaluate(async () => (await import("/our-agent/core/config.js")).config.agent_base);
      const back = await lateSettings(b, { name: "49 Pilot", agent_base, invite: false });
      try {
        await b.reload();
        await b.page.evaluate(async () => (await import("/our-agent/core/config.js")).configured);
        await pause(4000);
        assert.equal(await invitation.count(), 0, "no card where the firm does not want it");
        await setBox(b, "pill");
        assert.ok((await menuOf(b)).includes("Show me how to add 49 Pilot"), "who asks is still shown the way");
      } finally { await back(); }
    },
  },
  {
    n: 9, window: "user", name: "an account that cannot add agents: no invitation, no offer, and a tour that is started all the same tells the truth",
    async run({ b }) {
      const { page } = b;
      const nothing = async (where) => {
        await page.waitForFunction(async () => (await import("/our-agent/core/selectors.js")).mayConnect() === false);
        await pause(4000);
        assert.equal(await page.locator("[data-invite]").count(), 0, `no invitation on ${where}`);
        await setBox(b, "pill");
        assert.deepEqual(await menuOf(b), ["Open the chat"], `no offer on ${where}`);
        await setBox(b, "open");
      };
      await nothing("Apps");
      await page.locator('#sidebar [id^="tab-"]:not([id$="-tooltip"])').first().click();
      await page.locator("[data-widget-id]").first().waitFor();
      await nothing("a dashboard");
      await b.reload();
      await nothing("a dashboard after a reload");
      if (b.onlyLooks) return;

      await page.evaluate(async () => { (await import("/our-agent/act/tour.js")).startBuiltIn("connect-agent"); });
      await stands(b, 1, 6);
      await page.keyboard.press("ArrowRight");
      await step(b, 2, 6).getByText("This account cannot add agents. In FINOS Workspace only Admin and Developer accounts can, each for itself.").waitFor();
      await page.keyboard.press("Escape");
      await nothingLeft(b);
    },
  },

  // ---- pressing and typing in their real app -------------------------------------------------------
  {
    n: 10, window: "deeds", name: "a tab and a button that opens a dialog are pressed without a question",
    async run({ b }) {
      await toPage(b, "ai");
      const { tab, add, close } = await turn(b, async (t) => ({
        tab: await t.command("click", { target: "tab:MCP Servers" }),
        back: await t.command("click", { target: "tab:AI Agents" }),
        add: await t.command("click", { target: "button:Add Agent" }),
        open: await b.page.getByRole("dialog").getByText("Add Agent").first().waitFor(),
        close: await t.command("click", { target: "button:Close" }),
      }));
      assert.deepEqual(tab.data, { clicked: "MCP Servers", asked: "none" });
      assert.deepEqual(add.data, { clicked: "Add Agent", asked: "none", opened: "dialog" });
      assert.deepEqual(close.data, { clicked: "Close", asked: "none" });
      assert.equal(await b.page.getByRole("dialog").count(), 0);
    },
  },
  {
    n: 11, window: "deeds", name: "filling a form: one question with every value; Don't leaves it untouched, Do it fills it",
    async run({ b }) {
      await toPage(b, "connections");
      const fields = [{ target: "Name", value: "Prices" }, { target: "Endpoint URL", value: "http://prices.example:5050" }, { target: "Validate widgets", value: "Yes" }];
      const dialog = b.page.getByRole("dialog");
      const values = () => dialog.locator("input").evaluateAll((all) => all.map((el) => el.value));
      await turn(b, async (t) => {
        assert.equal((await t.command("click", { target: "button:Connect Backend" })).data?.opened, "dialog");
        const first = t.command("fill", { fields, submit: "button:Test", why: "You asked me to connect your prices." }, LONG);
        await asked(b, first);
        const words = await card(b).innerText();
        for (const part of ["Fill in 3 fields in “Connect backend”", "Prices", "http://prices.example:5050", "Validate widgets", "now: No", "Then press Test.", "Why: You asked me to connect your prices."]) {
          assert.ok(words.includes(part), `"${part}" is on the card: ${words}`);
        }
        assert.equal(await card(b).count(), 1);
        await pause(700);
        await b.shot("act-question");
        const no = await answer(b, first, "Don't");
        assert.equal(outcome(no), "declined");
        assert.deepEqual((await values()).slice(0, 2), ["", ""], "nothing was typed");

        const yes = await answer(b, t.command("fill", { fields }, LONG), "Do it");
        assert.deepEqual(yes.data, { filled: ["Name", "Endpoint URL", "Validate widgets"], submitted: false, asked: "change" });
        // At once: the command answers when their page is done with it, and not in the middle of it.
        assert.deepEqual((await values()).slice(0, 2), ["Prices", "http://prices.example:5050"]);
        assert.equal((await dialog.getByRole("combobox").innerText()).trim(), "Yes");
        // Their form itself has taken the values in, not only the boxes: it now lets them be tested.
        assert.ok(await dialog.getByRole("button", { name: "Test" }).isEnabled());

        const wrong = await t.command("fill", { fields: [{ target: "Validate widgets", value: "Perhaps" }] });
        assert.deepEqual([outcome(wrong), wrong.error.candidates], ["not_found", ["Yes", "No"]]);
        assert.equal((await t.command("click", { target: "button:Close" })).data.asked, "none");
      });
      await dialog.waitFor({ state: "detached" });
    },
  },
  {
    n: 12, window: "deeds", name: "Disconnect: a red question with the focus on Don't; no answer is no",
    async run({ b }) {
      await toPage(b, "ai");
      const buttons = b.page.locator("#workarea").getByRole("button", { name: "Disconnect" });
      await buttons.first().waitFor();
      const count = await buttons.count();
      await b.page.evaluate(async () => { (await import("/our-agent/act/consent.js")).limits.answer_ms = 2000; });
      try {
        await turn(b, async (t) => {
          const seen = await t.command("read", { query: "Disconnect" });
          const [target] = seen.data.controls.at(-1);
          const began = Date.now();
          const command = t.command("click", { target, why: "You no longer need it." }, LONG);
          await asked(b, command);
          assert.equal(await card(b).getAttribute("data-tone"), "danger");
          assert.match(await card(b).innerText(), /Press Disconnect for “.+”/);
          await until(async () => await focused(b) === "Don't", 1500, "the focus on Don't");
          await pause(500);
          await b.shot("act-question-delete");
          const result = await command;
          assert.equal(outcome(result), "consent_timeout");
          assert.ok(Date.now() - began >= 2000);
          await card(b).waitFor({ state: "detached" });
        });
      } finally {
        await b.page.evaluate(async () => { (await import("/our-agent/act/consent.js")).limits.answer_ms = 60000; });
      }
      assert.equal(await buttons.count(), count, "everything is still connected");
    },
  },
  {
    n: 13, window: "deeds", name: "confirm: the same card for the server's own tools, granted by a real press only",
    async run({ b }) {
      const before = consents(b).length;
      const ids = [];
      await turn(b, async (t) => {
        const lines = ["Tab **Risk**: Net exposure, as a bar chart", "<b>Source</b>: Portfolio"];
        const yes = t.command("confirm", { title: "Add 1 widget to “Fund overview”", lines, why: "You asked me to pin this.", class: "change" }, CONFIRM);
        await asked(b, yes);
        const words = await card(b).innerText();
        for (const part of ["Add 1 widget to “Fund overview”", "Tab Risk: Net exposure, as a bar chart", "<b>Source</b>: Portfolio"]) assert.ok(words.includes(part), words);
        assert.equal(await card(b).getAttribute("data-tone"), null);
        const agreed = await answer(b, yes, "Do it");
        assert.deepEqual(agreed.data, { granted: true });
        const red = t.command("confirm", { title: "Delete the tab “Risk”", class: "delete" }, CONFIRM);
        await asked(b, red);
        assert.equal(await card(b).getAttribute("data-tone"), "danger");
        const refused = await answer(b, red, "Don't");
        assert.equal(outcome(refused), "declined");
        ids.push(agreed.id, refused.id);
        // What does not fit on the card is refused: nobody agrees to something they cannot read.
        for (const args of [{ title: "x".repeat(81), class: "change" }, { title: "x", class: "none" }, { title: "x", class: "change", lines: ["y".repeat(161)] }, { title: "", class: "change" },
          { title: "Add \u202Eksir", class: "change" }]) {
          assert.equal(outcome(await t.command("confirm", args)), "bad_args");
        }
      });
      await until(() => consents(b).length === before + 2, 5000, "the consent events");
      assert.deepEqual(consents(b).slice(before), [{ id: ids[0], granted: true }, { id: ids[1], granted: false }]);
    },
  },
  {
    n: 14, window: "deeds", name: "keyboard only: Tab stays in the card, Esc is Don't; Enter counts, but not while typing or held down",
    async run({ b }) {
      const ask = (t, kind) => t.command("confirm", { title: "Rename this tab", class: kind }, CONFIRM);
      const { keyboard } = b.page;
      const armed = () => until(async () => await card(b).locator("[aria-disabled]").count() === 0, 5000, "Do it to be ready");
      await turn(b, async (t) => {
        let command = ask(t, "change");
        await asked(b, command);
        await until(async () => await focused(b) === "Do it", 5000, "the focus on Do it");
        const order = [];
        for (const key of ["Tab", "Tab", "Tab", "Shift+Tab"]) { await keyboard.press(key); order.push(await focused(b)); }
        assert.deepEqual(order, ["Don't", "Stop", "Do it", "Stop"], "the two answers first, then Stop");
        await keyboard.press("Escape");
        assert.equal(outcome(await command), "declined");
        await card(b).waitFor({ state: "detached" });

        // The question comes while the user writes: their keys are not an answer.
        await b.page.locator("#copilot-input").click();
        await keyboard.type("and then");
        command = ask(t, "change");
        for (let i = 0; i < 40 && !(await card(b).count()); i += 1) await keyboard.press("x");
        await asked(b, command);
        for (const key of ["o", "k", " ", "Enter", "Enter"]) { await keyboard.press(key); await pause(60); }
        // An Enter that is held down is one press, and it began before.
        await keyboard.down("Enter");
        for (let i = 0; i < 12; i += 1) { await pause(100); await keyboard.down("Enter"); }
        await keyboard.up("Enter");
        assert.equal(await card(b).count(), 1, "the question still stands");
        await armed();
        await until(async () => await focused(b) === "Do it", 5000, "the focus on Do it");
        await keyboard.press("Enter");
        assert.deepEqual((await command).data, { granted: true });
        await card(b).waitFor({ state: "detached" });

        command = ask(t, "delete");
        await asked(b, command);
        await armed();
        // Their app lets go of the keyboard: the question has it again, still on Don't.
        await b.page.evaluate(() => document.activeElement.shadowRoot.activeElement.blur());
        await until(async () => await focused(b) === "Don't", 2000, "the focus back on Don't");
        const red = [];
        for (let i = 0; i < 3; i += 1) { await keyboard.press("Tab"); red.push(await focused(b)); }
        assert.deepEqual(red, ["Stop", "Do it", "Don't"], "on a red card too");
        await keyboard.press("Enter");
        assert.equal(outcome(await command), "declined", "Enter on a red card is Don't");
      });
      await b.page.locator("#copilot-input").click();
      await keyboard.press("Control+A");
      await keyboard.press("Backspace");
    },
  },

  // ---- the question, its Stop and its time -----------------------------------------------------------
  {
    n: 15, window: "deeds", name: "the question has a Stop of its own while the answer runs, and nothing is done that comes after it",
    async run({ b }) {
      await toPage(b, "connections");
      await corner(b, '<button id="save">Save plan</button><button id="rows" aria-expanded="false">Rows</button><label>Title <input id="title"></label>');
      const stop = card(b).getByRole("button", { name: "Stop the answer", exact: true });
      const before = stops(b).length;
      const late = await turn(b, async (t) => {
        t.state("run", { state: "running", label: "Saving the plan" });
        const command = t.command("click", { target: "button:Save plan" }, LONG);
        await asked(b, command);
        assert.equal(await stop.innerText(), "Stop");
        assert.equal(await card(b).locator(".ask-who").innerText(), "49 Pilot asks before it changes something");
        await stop.click();
        // Count from the press. A remote browser can spend most of the 1.5 s
        // before their app closes the stream just reporting that the card went.
        const later = t.wait(1000);
        const { ok, error } = await command;
        assert.deepEqual([ok, error.code, error.message], [false, "declined", "The user stopped the answer."]);
        await card(b).waitFor({ state: "detached" });
        await later;
        return Promise.all([
          t.command("open", { page: "ai" }, { patience: 3000 }),
          t.command("point", { target: "@sidebar.ai", note: "Here" }, { patience: 3000 }),
          t.command("click", { target: "button:Rows" }, { patience: 3000 }),
          t.command("fill", { fields: [{ target: "Title", value: "New" }] }, { ...LONG, patience: 3000 }),
          t.command("confirm", { title: "Rename this tab", class: "change" }, { ...CONFIRM, patience: 3000 }),
          t.command("tour", { title: "Two", steps: [{ note: "One.", target: "@sidebar.ai" }, { note: "Two.", target: "@sidebar.ai" }] }, { patience: 3000 }),
        ]);
      }, { ends: "stopped" });
      assert.deepEqual(late.map((result) => [outcome(result), result?.error?.message]), Array(6).fill(["declined", "The user pressed Stop."]));
      assert.equal(pathOf(b), "/app/connections", "the page stays where it is");
      assert.deepEqual(await saw(b), [], "nothing was pressed or typed");
      assert.equal(await card(b).count(), 0);
      await nothingLeft(b);
      await until(() => stops(b).length > before, 5000, "the event stop");
      await pause(400);
      assert.equal(stops(b).length, before + 1, "the server is told once");

      // The next question of the user is a new answer: there everything works, and once no answer runs any
      // more, the card has no Stop.
      let still;
      await turn(b, async (t) => {
        assert.equal(outcome(await t.command("click", { target: "button:Rows" })).asked, "none");
        still = t.command("confirm", { title: "Rename this tab", class: "change" }, CONFIRM);
        await asked(b, still);
        await stop.waitFor();
      });
      await stop.waitFor({ state: "hidden" });
      assert.equal(outcome(await answer(b, still, "Don't")), "declined");
    },
  },
  {
    n: 16, window: "rules", name: "“Do it” looks the way it counts: not while the card moves, not while somebody types",
    async run({ b }) {
      const { page } = b;
      await toPage(b, "connections");
      await corner(b, '<button id="save">Save plan</button>');
      await turn(b, async (t) => {
        await setBox(b, "pill");
        const command = t.command("click", { target: "button:Save plan" }, LONG);
        await asked(b, command);
        const yes = card(b).getByRole("button", { name: "Do it", exact: true });
        const looks = async () => (await yes.getAttribute("aria-disabled") === "true" ? "not yet" : "ready");
        const becomes = (what) => until(async () => await looks() === what, 5000, `the button to look ${what}`);
        await becomes("ready");

        // Their page moves the button a little every 100 ms, as scrolling does; the card goes along. What
        // the button looks like is noted for every frame, with the time the card has stood by then.
        await page.evaluate(() => {
          const paper = document.querySelector("oa-layer[data-layer=high]").shadowRoot.querySelector(".card[role=dialog]");
          const box = document.getElementById("test-corner");
          const seen = window.oaSeen = { frames: [], pressed: [] };
          let [at, y, since] = [0, paper.getBoundingClientRect().y, null];
          window.oaMoves = setInterval(() => { at += 1; box.style.top = `${330 + (at % 2) * 4}px`; }, 100);
          const note = () => {
            const now = paper.getBoundingClientRect().y;
            if (now !== y) [y, since] = [now, performance.now()];
            if (since !== null) seen.frames.push([performance.now() - since, paper.querySelector("[data-kind=primary]").getAttribute("aria-disabled") !== "true"]);
            if (paper.isConnected) requestAnimationFrame(note);
          };
          window.addEventListener("click", () => seen.pressed.push(performance.now() - since), { capture: true });
          requestAnimationFrame(note);
        });
        await becomes("not yet");
        const { x, y, width, height } = await yes.boundingBox();
        await page.mouse.click(x + width / 2, y + height / 2);
        await pause(700);
        assert.equal(await card(b).count(), 1, "the question still stands");
        assert.deepEqual(await saw(b), []);
        await page.evaluate(() => clearInterval(window.oaMoves));
        await becomes("ready");
        const { frames, pressed } = await page.evaluate(() => window.oaSeen);
        assert.ok(pressed.length === 1 && pressed[0] < 500, `pressed while the card moved: ${pressed}`);
        const wrong = frames.filter(([stood, ready]) => (stood < 450 && ready) || (stood > 600 && !ready));
        assert.deepEqual(wrong, [], "in every frame it looks the way it counts");

        // A key that is meant for a text, with the button holding the keyboard.
        await yes.focus();
        await page.keyboard.press("x");
        await becomes("not yet");
        await page.keyboard.press("Enter");
        assert.equal(await card(b).count(), 1);
        await becomes("ready");
        assert.deepEqual((await answer(b, command, "Do it")).data, { clicked: "Save plan", asked: "change" });
      });
      assert.deepEqual(await saw(b, "click"), ["click save"]);
      await setBox(b, "open");
    },
  },
  {
    n: 17, window: "rules", name: "the question leaves the deed its time, and is not asked when too little is left for the user",
    async run({ b }) {
      await toPage(b, "connections");
      await corner(b, '<button id="save">Save plan</button>');
      const before = consents(b).length;
      const { short, word } = await turn(b, async (t) => ({
        // 25 s are for the deed: 9 s for the user are none. A question of the server's own leaves 5 s.
        short: [
          await t.command("click", { target: "button:Save plan" }, { timeout_ms: 34000, patience: 36000 }),
          await t.command("confirm", { title: "Rename this tab", class: "change" }, { timeout_ms: 14000, patience: 16000 }),
        ],
        word: await t.command("confirm", { title: "Rename this tab", class: "change" }, { timeout_ms: 16000, patience: 18000 }),
      }));
      for (const { ok, error, took_ms } of short) {
        assert.deepEqual([ok, error.code], [false, "timeout"]);
        assert.match(error.message, /time .* used up before the user could be asked/);
        assert.ok(took_ms < 9000, `answered at once: ${took_ms} ms`);
      }
      assert.equal(outcome(word), "consent_timeout");
      assert.ok(word.took_ms > 10000 && word.took_ms < 12500, `it stood until 5 s before the end: ${word.took_ms} ms`);
      assert.deepEqual(consents(b).slice(before).map(({ id }) => id), [word.id], "only one was asked");
      assert.deepEqual(await saw(b), []);
    },
  },
  {
    n: 18, window: "rules", name: "a form that is half filled when time is up or Stop is pressed is told as such",
    async run({ b }) {
      await toPage(b, "connections");
      await corner(b, `<label>Search one <input id="one" type="search"></label><label>Search two <input id="two" type="search"></label><label>Search three <input id="three" type="search"></label>
        <label>Title <input id="title"></label><label>Owner <input id="owner"></label><label>Desk <input id="desk"></label>`);
      // The way to the third field never ends.
      await b.page.evaluate(async () => {
        const { services } = await import("/our-agent/core/services.js");
        const own = services.pointer;
        const never = new Promise((done) => { window.oaLetGo = () => { services.pointer = own; done(); }; });
        services.pointer = { ...own, moveTo: (el) => (["three", "desk"].includes(el.id) ? never : own.moveTo(el)) };
      });
      const filled = () => b.page.evaluate(() => ["one", "two", "three", "title", "owner", "desk"].map((id) => document.getElementById(id).value));
      const fields = (...names) => ({ fields: names.map((target) => ({ target, value: "abc" })) });
      try {
        const { late, stopped } = await turn(b, async (t) => {
          t.state("run", { state: "running", label: "Filling in" });
          const first = await t.command("fill", fields("Search one", "Search two", "Search three"), { timeout_ms: 7000 });
          await b.page.evaluate(() => { window.oaLetGo(); });
          await b.page.evaluate(async () => {
            const { services } = await import("/our-agent/core/services.js");
            const own = services.pointer;
            const never = new Promise((done) => { window.oaLetGo = () => { services.pointer = own; done(); }; });
            let times = 0;
            // The first way there is the question's own light; the second one is the deed's.
            services.pointer = { ...own, moveTo: (el) => (el.id === "desk" && (times += 1) ? never : own.moveTo(el)) };
          });
          const second = t.command("fill", fields("Title", "Owner", "Desk"), LONG);
          await asked(b, second);
          await press(b, "Do it");
          await until(async () => (await filled())[4] === "abc", 8000, "the second field");
          await pause(300);
          await b.page.evaluate(async () => { (await import("/our-agent/core/runs.js")).stopRun(); });
          return { late: first, stopped: await second };
        }, { ends: "stopped" });
        assert.deepEqual([late.error.code, late.error.message], ["timeout", "The page was not done in time. Try once more. Filled in before that: Search one, Search two."]);
        assert.deepEqual([stopped.error.code, stopped.error.message], ["declined", "The user pressed Stop. Filled in before that: Title, Owner."]);
        assert.deepEqual(await filled(), ["abc", "abc", "", "abc", "abc", ""]);
      } finally {
        await b.page.evaluate(() => window.oaLetGo());
        await nothingLeft(b);
      }
    },
  },
  ...[["deeds", "dark", 19], ["rules", "light", 29]].map(([window, theme, n]) => ({
    n, window, name: `the Stop on the card: floating, at the side, and on the red one, ${theme}`,
    async run({ b }) {
      const { page } = b;
      await toPage(b, "connections");
      await corner(b, '<button id="save">Save plan</button><button id="gone">Remove plan</button>');
      const { stop, shot } = firstLine(b, theme);
      await turn(b, async (t) => {
        t.state("run", { state: "running", label: "Changing the plan" });
        const plain = t.command("click", { target: "button:Save plan", why: "You asked me to keep it." }, LONG);
        await asked(b, plain);
        await shot("floating");
        await page.locator(".dock").click();
        await shot("docked");
        await page.locator(".dock").click();
        await answer(b, plain, "Don't");
        const red = t.command("click", { target: "button:Remove plan" }, LONG);
        await asked(b, red);
        await shot("red");
        assert.equal(await card(b).locator(".ask-who").innerText(), "49 Pilot asks before it takes something away");
        const colour = await stop.evaluate((el) => [getComputedStyle(el).color, getComputedStyle(el.getRootNode().host).color]);
        assert.equal(colour[0], colour[1], "it has no colour of its own");
        await answer(b, red, "Don't");
        await setBox(b, "pill");
        const beside = t.command("click", { target: "button:Remove plan" }, LONG);
        await asked(b, beside);
        await shot("page");
        await answer(b, beside, "Don't");
        await setBox(b, "open");
      });
      assert.deepEqual(await saw(b), []);
    },
  })),
  ...[["deeds", "dark", 30], ["rules", "light", 31]].map(([window, theme, n]) => ({
    n, window, name: `the first line of the card where it has the least room: the smallest box, the narrowest side, ${theme}`,
    async run({ b }) {
      const { page } = b;
      await toPage(b, "connections");
      const { shot } = firstLine(b, theme);
      const both = async (t, where, width) => {
        for (const kind of ["change", "delete"]) {
          const command = t.command("confirm", { title: "Rename this tab", class: kind }, CONFIRM);
          await asked(b, command);
          const wide = await shot(`${where}-${kind}`);
          assert.ok(wide <= width, `${where}: a card of ${wide} px`);
          await answer(b, command, "Don't");
        }
      };
      try {
        await turn(b, async (t) => {
          t.state("run", { state: "running", label: "Changing the plan" });
          /** Pulls an edge to the right. */
          const pull = async ({ x, y }, by) => {
            await page.mouse.move(x, y);
            await page.mouse.down();
            await page.mouse.move(x + by, y, { steps: 6 });
            await pause(150);
            await page.mouse.up();
          };
          const box = await page.locator('[data-panel-id="right-panel"]').boundingBox();
          await pull({ x: box.x + 1, y: box.y + 300 }, 300);
          await both(t, "smallest", 320);
          // Under 900 px the chat is a sheet, so this is as narrow as the side gets.
          await page.locator(".dock").click();
          await page.setViewportSize({ width: 910, height: 800 });
          await pause(600);
          const bar = await page.locator("#center-right-group > [data-panel-resize-handle-id]").boundingBox();
          // As far as it goes. Pulled much further their app closes the chat.
          await pull({ x: bar.x + bar.width / 2, y: 400 }, 70);
          await both(t, "narrowest", 250);
        });
      } finally {
        await page.setViewportSize({ width: 1500, height: 950 });
        await setBox(b, "open");
        if ((await page.locator("html").getAttribute("data-oa-box")) === "dock") await page.locator(".dock").click();
      }
    },
  })),

  // ---- the never-rules -------------------------------------------------------------------------------
  {
    n: 20, window: "rules", name: "passwords, keys, files, other sites, the chat and our own card: never, and without a question",
    async run({ b }) {
      await toPage(b, "connections");
      await corner(b, `
        <label>Your password <input id="pw" type="password"></label>
        <label>API key <input id="key" type="text"></label>
        <label for="cv">Upload a file</label><input id="cv" type="file">
        <span><label for="open">Passphrase now shown</label><input id="open" type="text"><button id="hide" aria-label="Hide password">o</button></span>
        <span><input id="closed" type="password" aria-label="Second one"><button id="show">Show password</button></span>
        <span><input id="was" type="password" aria-label="Third one"></span>
        <form><input id="new" type="password" aria-label="Fourth"><input id="same" type="password" aria-label="Fifth"><label><input id="both" type="checkbox"> Show both</label></form>
        <label>Note <input id="note" type="text"></label>
        <a id="out" href="https://example.com/x">Partner site</a><a id="mail" href="mailto:a@example.com">Write us</a>
        <button id="ok">Plain button</button>`);
      // Uncovered by the user, and the button that did it is gone.
      await b.page.evaluate(() => { document.getElementById("was").type = "text"; });
      await b.page.evaluate(() => {
        window.cardsSeen = 0;
        new MutationObserver((all) => { for (const { addedNodes } of all) for (const node of addedNodes) if (node.querySelector?.(".ask")) window.cardsSeen += 1; })
          .observe(document.querySelector("oa-layer[data-layer=high]").shadowRoot, { childList: true, subtree: true });
      });
      const results = await turn(b, async (t) => {
        const all = {};
        const typed = ["Your password", "API key", "Upload a file", "Passphrase now shown", "Second one", "Third one"];
        for (const target of typed) {
          all[`fill ${target}`] = outcome(await t.command("fill", { fields: [{ target, value: "hunter2" }] }));
        }
        all["fill one of two"] = outcome(await t.command("fill", { fields: [{ target: "Note", value: "hi" }, { target: "API key", value: "k" }] }));
        for (const target of ["Your password", "button:Hide password", "button:Show password", "option:Show both", "Upload a file", "link:Partner site", "link:Write us"]) {
          all[`click ${target}`] = outcome(await t.command("click", { target }));
        }
        for (const target of ["@chat.input", "@chat.send", "@chat.agent_picker", "@chat.box"]) all[`click ${target}`] = outcome(await t.command("click", { target }));
        all["fill @chat.input"] = outcome(await t.command("fill", { fields: [{ target: "@chat.input", value: "yes" }] }));
        // Our own cards: a tour that stands, and a question with a "click Do it" sent right behind it. The
        // page does one thing after the other, so that one comes too late as well.
        await t.command("tour", { title: "Two", steps: [{ note: "One.", target: "@sidebar.ai", advance: "click" }, { note: "Two.", target: "@sidebar.ai" }] });
        all["click Skip on our card"] = outcome(await t.command("click", { target: "button:Skip" }));
        assert.equal(await step(b, 1, 2).count(), 1, "the tour stands where it stood");
        await t.command("clear", {});
        const question = t.command("confirm", { title: "Rename this tab", class: "change" }, CONFIRM);
        const forged = t.command("click", { target: "button:Do it" }, LONG);
        await asked(b, question);
        await pause(1500);
        assert.equal(await card(b).count(), 1, "the question still stands");
        assert.equal(outcome(await answer(b, question, "Don't")), "declined");
        all["click Do it on our card"] = outcome(await forged);
        return all;
      });
      const blocked = Object.entries(results).filter(([name]) => !/@chat|our card/.test(name));
      assert.deepEqual(blocked.filter(([, code]) => code !== "blocked"), []);
      assert.deepEqual(Object.entries(results).filter(([name, code]) => /@chat|our card/.test(name) && code !== "not_found"), []);
      assert.deepEqual(await saw(b), [], "nothing reached any of them");
      assert.deepEqual(await b.page.evaluate(() => ["pw", "key", "open", "closed", "was", "note"].map((id) => document.getElementById(id).value)), ["", "", "", "", "", ""]);
      assert.equal(await b.page.evaluate(() => window.cardsSeen), 1, "the only question was the one of confirm");
    },
  },
  {
    n: 21, window: "rules", name: "what counts as harmless, as a change and as taking away",
    async run({ b }) {
      await toPage(b, "connections");
      const expected = {
        delete: ["Delete", "Remove widget", "Revoke access", "Reset layout", "Disconnect", "Discard changes", "Sign out", "Log out", "Clear all", "Uninstall", "Close and delete", "Move to trash"],
        change: ["Save", "Apply", "Add widget", "Submit", "Rename", "Share", "Send invitation", "Undeletable", "Next", "Closed positions", "Cancel subscription", "Bin size", "Bin width"],
        none: ["Close", "Cancel", "Next page", "Page 3", "Load more"],
      };
      const marks = {
        none: ['<button aria-expanded="false">Rows</button>', '<button aria-haspopup="menu">More</button>', '<div role="tab" tabindex="0">Reset plan</div>', '<a href="/app/ai">Agents</a>'],
        change: ['<button aria-haspopup="false">Go</button>', '<a href="#">Do things</a>', '<a href="/app/x.csv" download>Export</a>', '<div role="switch" aria-checked="false" tabindex="0">Alerts</div>'],
        delete: ['<button aria-expanded="false">Delete…</button>', '<a href="/app/logout">Sign out here</a>', '<div role="switch" aria-checked="true" tabindex="0">Remove duplicates</div>'],
      };
      await corner(b, Object.entries(expected).map(([kind, names]) => names.map((name) => `<button data-kind="${kind}">${name}</button>`).join("")).join("")
        + Object.entries(marks).map(([kind, all]) => all.map((html) => html.replace(" ", ` data-kind="${kind}" `)).join("")).join("")
        + '<div role="dialog"><h2>Delete this backend?</h2><button data-kind="delete">Continue</button><button data-kind="none">Cancel</button></div>'
        + '<input data-kind="none" data-type type="search" aria-label="Search rows"><input data-kind="change" data-type aria-label="Search name"><input data-kind="change" data-type aria-label="Name">');
      const wrong = await b.page.evaluate(async () => {
        const { classOfPress, classOfTyping } = await import("/our-agent/act/classify.js");
        return [...document.querySelectorAll("#test-corner [data-kind]")].map((el) => ({
          name: el.textContent || el.getAttribute("aria-label"), should: el.dataset.kind, is: "type" in el.dataset ? classOfTyping(el) : classOfPress(el),
        })).filter(({ should, is }) => should !== is);
      });
      assert.deepEqual(wrong, []);
    },
  },
  {
    n: 22, window: "rules", name: "a press made by a script is nothing; the real one presses the button once, like a hand",
    async run({ b }) {
      await toPage(b, "connections");
      await corner(b, '<button id="save">Save plan</button>');
      const result = await turn(b, async (t) => {
        const command = t.command("click", { target: "button:Save plan" }, LONG);
        await asked(b, command);
        await pause(800);
        await b.page.evaluate(() => {
          const { shadowRoot } = document.querySelector("oa-layer[data-layer=high]");
          const yes = [...shadowRoot.querySelectorAll(".card button")].find((el) => el.textContent === "Do it");
          yes.click();
          const at = yes.getBoundingClientRect();
          for (const type of ["pointerdown", "mousedown", "pointerup", "mouseup", "click"]) {
            const Kind = type.startsWith("pointer") ? PointerEvent : MouseEvent;
            yes.dispatchEvent(new Kind(type, { bubbles: true, composed: true, detail: 1, clientX: at.x + 5, clientY: at.y + 5, pointerId: 1, isPrimary: true }));
          }
          yes.focus();
          for (const key of ["Enter", " ", "Escape"]) for (const type of ["keydown", "keyup"]) yes.dispatchEvent(new KeyboardEvent(type, { key, bubbles: true, composed: true }));
        });
        await pause(300);
        assert.equal(await card(b).count(), 1, "the question still stands");
        assert.deepEqual(await saw(b), []);
        return answer(b, command, "Do it");
      });
      assert.deepEqual(result.data, { clicked: "Save plan", asked: "change" });
      assert.deepEqual(await saw(b), ["pointerdown save", "mousedown save", "pointerup save", "mouseup save", "click save"]);
    },
  },
  {
    n: 23, window: "rules", name: "the page moves on while the question stands: nothing is pressed",
    async run({ b }) {
      await toPage(b, "connections");
      const change = (fn) => b.page.evaluate(fn);
      await turn(b, async (t) => {
        /** Lets the agent ask; resolves once the question stands, with { result } still to come. */
        const ask = async (name = "click", args = { target: "button:Save plan" }) => {
          await corner(b, '<button id="save">Save plan</button><label>Title <input id="title"></label><button id="send" disabled>Send it</button><button id="leave">Cancel</button>');
          const result = t.command(name, args, LONG);
          await asked(b, result);
          return { result };
        };
        const cases = {
          "another name": [() => { document.getElementById("save").textContent = "Delete plan"; }, "page_changed"],
          "disabled": [() => { document.getElementById("save").disabled = true; }, "not_visible"],
          "covered": [() => { document.getElementById("test-corner").insertAdjacentHTML("beforeend", '<div style="position:absolute;inset:0;background:grey">Please wait</div>'); }, "not_visible"],
        };
        for (const [name, [fn, code]] of Object.entries(cases)) {
          const { result } = await ask();
          await change(fn);
          assert.equal(outcome(await answer(b, result, "Do it")), code, name);
          assert.deepEqual(await saw(b), [], `${name}: nothing was pressed`);
        }

        // The button is taken away: the question goes with it, without an answer.
        const gone = await ask();
        await change(() => document.getElementById("save").remove());
        assert.equal(outcome(await gone.result), "page_changed");

        // The user presses the button on the page themselves: once is enough.
        const own = await ask();
        await b.page.locator("#save").click();
        const pressed = await own.result;
        assert.equal(outcome(pressed), "declined");
        assert.match(pressed.error.message, /pressed it themselves/);
        assert.equal((await saw(b, "click")).length, 1);

        // A field that turns into a password field between question and yes.
        const turned = await ask("fill", { fields: [{ target: "Title", value: "New" }] });
        await change(() => { document.getElementById("title").type = "password"; });
        assert.equal(outcome(await answer(b, turned.result, "Do it")), "blocked");
        assert.equal(await change(() => document.getElementById("title").value), "");

        // The button after the fields never wakes up: that is told, with what is already filled in.
        const asleep = await ask("fill", { fields: [{ target: "Title", value: "New" }], submit: "button:Send it" });
        const { error } = await answer(b, asleep.result, "Do it");
        assert.equal(error?.code, "not_visible");
        assert.match(error.message, /"Send it" is still disabled.*Filled in before that: Title\./);
        assert.deepEqual(error.candidates, ["Save plan"], "and what can be pressed there now");
        assert.deepEqual(await saw(b, "click"), []);

        // The user goes to another page instead of answering.
        const left = await ask();
        await b.page.locator('#sidebar a[href="/app/widgets"], #sidebar a[href^="/app/widget"]').first().click();
        assert.equal(outcome(await left.result), "declined");
        assert.deepEqual(await saw(b, "click"), []);
        await card(b).waitFor({ state: "detached" });
      });
      assert.equal(await card(b).count(), 0);
      await toPage(b, "connections");
    },
  },
  {
    n: 24, window: "rules", name: "their Stop while the question stands: the card goes and nothing is pressed",
    async run({ b }) {
      await toPage(b, "connections");
      await corner(b, '<button id="save">Save plan</button>');
      const result = await turn(b, async (t) => {
        const command = t.command("click", { target: "button:Save plan" }, LONG);
        await asked(b, command);
        await pause(600);
        await b.page.locator('#send-copilot-message[aria-label="Stop response"]').evaluate((el) => el.click());
        return Promise.race([command, pause(4000).then(() => null)]);
      }, { ends: "stopped" });
      assert.ok(result === null || result.error, "no success is told");
      await card(b).waitFor({ state: "detached" });
      assert.deepEqual(await saw(b), []);
    },
  },
  {
    n: 25, window: "rules", name: "every kind of field, and what a field refuses before anybody is asked",
    async run({ b }) {
      await toPage(b, "connections");
      await corner(b, `<label>Remark <textarea id="remark">old</textarea></label>
        <label for="currency">Currency</label><select id="currency"><option value="usd">US dollar</option><option value="eur">Euro</option></select>
        <label><input id="alerts" type="checkbox"> Alerts</label><div id="quiet" role="switch" aria-checked="true" tabindex="0" aria-label="Quiet hours" style="width:34px;height:18px;border-radius:9px;background:steelblue"></div>
        <label>Start <input id="start" type="date"></label><label>Code <input id="code" maxlength="4"></label>
        <label>Fixed <input id="fixed" readonly value="1"></label><div id="free" contenteditable="true" role="textbox" aria-label="Free text">abc</div>`);
      const long = `${"Every word of this counts. ".repeat(20)}End of it.`;
      await turn(b, async (t) => {
        const one = (target, value) => t.command("fill", { fields: [{ target, value }] });
        assert.equal(outcome(await one("Alerts", "maybe")), "bad_args");
        assert.equal(outcome(await one("Start", "tomorrow")), "bad_args");
        assert.equal(outcome(await one("Code", "12345")), "bad_args");
        assert.equal(outcome(await one("Fixed", "2")), "not_visible");
        // Turned around on the card, this address would read as another one.
        assert.equal(outcome(await one("Code", "a\u202Eb")), "bad_args");
        assert.deepEqual((await one("Currency", "Yen")).error.candidates, ["US dollar", "Euro"]);
        assert.equal(outcome(await t.command("fill", { fields: [{ target: "Code", value: "1" }, { target: "field:Code", value: "2" }] })), "bad_args");
        assert.equal(outcome(await t.command("fill", { fields: [] })), "bad_args");
        assert.deepEqual(await saw(b), []);

        const command = t.command("fill", { fields: [
          { target: "Remark", value: long }, { target: "Currency", value: "Euro" }, { target: "Alerts", value: "on" }, { target: "Quiet hours", value: "on" },
          { target: "Start", value: "2026-10-26" }, { target: "Code", value: "" }, { target: "Free text", value: "new" },
        ] }, LONG);
        await asked(b, command);
        assert.ok(!(await card(b).innerText()).includes("End of it."), "a long value is cut …");
        await card(b).getByRole("button", { name: `Show all ${long.length} characters` }).click();
        assert.ok((await card(b).innerText()).includes("End of it."), "… and can be read in full");
        await b.shot("act-question-long");
        const { data } = await answer(b, command, "Do it");
        assert.equal(data?.filled.length, 7);
      });
      assert.deepEqual(await b.page.evaluate(() => {
        const at = (id) => document.getElementById(id);
        return [at("remark").value.trim(), at("currency").value, at("alerts").checked, at("start").value, at("code").value, at("free").innerText];
      }), [long, "eur", true, "2026-10-26", "", "new"]);
      assert.deepEqual((await saw(b, "click")).filter((each) => each.includes("quiet")), [], "a switch that is on already is left alone");
    },
  },
  {
    n: 27, window: "rules", name: "after every end of a deed the chat box goes home",
    async run({ b }) {
      await toPage(b, "connections");
      const chat = b.page.locator('[data-panel-id="right-panel"]');
      const place = async () => { const { x, y } = await chat.boundingBox(); return [Math.round(x), Math.round(y)]; };
      const rest = async () => { let last = ""; await until(async () => { const now = String(await place()); const same = now === last; last = now; await pause(200); return same; }, 6000, "the box to rest"); return place(); };
      await turn(b, async (t) => {
        await corner(b, '<button id="save">Save plan</button><button id="under">Under the chat</button>');
        const home = await rest();
        await b.page.evaluate(([x, y]) => { document.getElementById("under").style.cssText = `position:fixed;left:${x + 330}px;top:${y + 200}px`; }, home);
        const no = t.command("click", { target: "button:Under the chat" }, LONG);
        await asked(b, no);
        assert.notDeepEqual(await rest(), home, "it has stepped aside");
        assert.equal(outcome(await answer(b, no, "Don't")), "declined");
        assert.deepEqual(await rest(), home, "after Don't");
        await answer(b, t.command("click", { target: "button:Under the chat" }, LONG), "Do it");
        assert.deepEqual(await rest(), home, "after Do it");
        // Found and reached for, but something else lies on it: no question, and still home.
        await b.page.evaluate(() => {
          const lid = document.createElement("div");
          const at = document.getElementById("under").getBoundingClientRect();
          lid.style.cssText = `position:fixed;left:${at.x}px;top:${at.y}px;width:${at.width}px;height:${at.height}px;background:grey;z-index:2`;
          document.getElementById("test-corner").append(lid);
        });
        assert.equal(outcome(await t.command("click", { target: "button:Under the chat" })), "not_visible");
        assert.deepEqual(await rest(), home, "after a deed that was not possible");
      });
    },
  },
  {
    n: 26, window: "rules", name: "the chat is closed while the question stands: it moves to what it is about, and back",
    async run({ b }) {
      await toPage(b, "connections");
      await corner(b, '<button id="save">Save plan</button>');
      const box = (state) => b.page.evaluate(async (to) => (await import("/our-agent/core/services.js")).services.box.set(to), state);
      const chat = b.page.locator('[data-panel-id="right-panel"]');
      const lies = async (inChat) => {
        const [paper, panel] = [await card(b).boundingBox(), await chat.boundingBox()];
        return Boolean(paper && panel && panel.width > 200 && paper.x >= panel.x) === inChat;
      };
      await turn(b, async (t) => {
        const command = t.command("click", { target: "button:Save plan" }, LONG);
        await asked(b, command);
        await until(() => lies(true), 5000, "the card in the chat");
        await box("pill");
        await until(() => lies(false), 5000, "the card on the page");
        await pause(700);
        const [paper, target] = [await card(b).boundingBox(), await b.page.locator("#save").boundingBox()];
        const gap = Math.max(paper.x - target.x - target.width, target.x - paper.x - paper.width, paper.y - target.y - target.height, target.y - paper.y - paper.height);
        assert.ok(gap >= 0 && gap < 60, `beside the button and not on it: ${gap}`);
        await b.shot("act-question-page");
        await box("open");
        await until(() => lies(true), 5000, "the card back in the chat");
        assert.equal(outcome(await answer(b, command, "Don't")), "declined");
      });
      assert.deepEqual(await saw(b), []);
    },
  },
];

const results = [];
async function perform({ n, name, run }, shared) {
  const began = Date.now();
  let problem = null;
  try { await run(shared); } catch (error) { problem = error; }
  const errors = shared.b.errors.splice(0);
  if (!problem && errors.length) problem = new Error(`console errors from our files: ${JSON.stringify(errors.slice(0, 3))}`);
  results.push(!problem);
  console.log(`${problem ? "FAIL" : "PASS"} ${n} ${name} (${((Date.now() - began) / 1000).toFixed(1)} s)`);
  if (!problem) return;
  await shared.b.shot(`act-fail-${n}`).catch(() => {});
  // A card, menu or dialog left open would fail the next check too.
  for (let i = 0; i < 3; i += 1) await shared.b.page.keyboard.press("Escape").catch(() => {});
  console.log(`     ${String(problem.stack).split("\n").slice(0, 12).join("\n     ")}`);
  const why = await shared.b.brokenBecause().catch(() => "");
  if (why) console.log(`     ${why}`);
}

async function through(name, list) {
  const { at, agentless, onlyBuiltIn, asUser, lateSettings: late, ...options } = WINDOWS[name];
  const b = await openBrowser(options);
  try {
    if (agentless) await withoutAgent(b);
    // A fresh browser alone does not make an account empty.
    if (onlyBuiltIn) {
      await b.context.addInitScript(() => localStorage.removeItem("copilot"));
      await b.context.route(/\/app\/custom-copilot$/, (route) => route.fulfill({ json: [] }));
    }
    if (late) await lateSettings(b);
    if (asUser) await asUserAccount(b);
    const dashboard = at ? await b.open(at) : await firstDashboard(b);
    console.log(`     the window "${name}" stands after ${Math.round((Date.now() - started) / 1000)} s`);
    for (const each of list) await perform(each, { b, dashboard });
  } catch (error) {
    results.push(false);
    console.log(`FAIL the window "${name}" did not open: ${error.message.split("\n").slice(0, 5).join(" ")}`);
  } finally {
    await b.close().catch(() => {});
  }
}

const wanted = process.argv.slice(2).map(Number);
const started = Date.now();
await Promise.all(Object.keys(WINDOWS).map((name) => {
  const list = checks.filter((each) => each.window === name && (!wanted.length || wanted.includes(each.n)));
  return list.length ? through(name, list) : null;
}));
console.log(`${results.filter(Boolean).length} of ${results.length} passed in ${Math.round((Date.now() - started) / 1000)} s`);
process.exit(results.length && results.every(Boolean) ? 0 : 1);
