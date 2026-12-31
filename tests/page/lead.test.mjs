// Package lead: finding, reading, pointer, spotlight, sources. node tests/page/lead.test.mjs [number …]
// One line per check. Uses the shared copy of FINOS Workspace, a signed-in test account (OA_STATE)
// and the fake agent of harness/agent.mjs. Creates chats and nothing else.
// Loading their app is what takes the time, and it is all computing: three windows at once take three
// times as long as one. So the checks share two windows, one per theme, which run at the same time. The
// third shows only their sign-in page and costs next to nothing.

import assert from "node:assert/strict";
import fs from "node:fs/promises";
import { openBrowser } from "./harness/browser.mjs";
import { firstDashboard, newChat, pause, until, widgetsLoaded } from "./harness/steps.mjs";

const WINDOWS = {
  dashboard: { theme: "dark" },
  pages: { theme: "light" },
  login: { signedIn: false },
};
const RING = "[data-ring]";
const inside = (point, box, by = 0) => point.x >= box.x - by && point.x <= box.x + box.width + by
  && point.y >= box.y - by && point.y <= box.y + box.height + by;
const near = (a, b, by, what) => {
  for (const side of ["x", "y"]) assert.ok(Math.abs(a[side] - b[side]) <= by, `${what}: ${side} ${a[side]} for ${b[side]}`);
  const [right, bottom] = [a.x + a.width - b.x - b.width, a.y + a.height - b.y - b.height];
  assert.ok(Math.abs(right) <= by && Math.abs(bottom) <= by, `${what}: right ${right}, bottom ${bottom} off`);
};

/** Does neither lie on the other? */
const apart = (a, b) => a.x + a.width <= b.x || b.x + b.width <= a.x || a.y + a.height <= b.y || b.y + b.height <= a.y;

/** Where ring, pointer tip, note and the widget are now. */
const look = (b, uuid) => b.page.evaluate((id) => {
  const layer = document.querySelector('oa-layer[data-layer="high"]').shadowRoot;
  const rect = (el) => { if (!el) return null; const { x, y, width, height } = el.getBoundingClientRect(); return { x, y, width, height }; };
  const seen = (el) => el && !el.closest("[data-away]") && getComputedStyle(el).opacity !== "0" ? el : null;
  return {
    ring: rect(seen(layer.querySelector("[data-ring]"))), tip: rect(seen(layer.querySelector(".pointer-body"))),
    note: rect(layer.querySelector(".note .card")), text: layer.querySelector(".note .card")?.innerText.trim() ?? "",
    dim: Boolean(layer.querySelector(".dim")), card: id ? rect(document.querySelector(`[data-widget-id="${id}"]`)) : null,
  };
}, uuid);

/** Where the chat box is or is on its way to, and where their panel is drawn; null when the chat is closed. */
const boxes = (b) => b.page.evaluate(async () => {
  const { services } = await import("/our-agent/core/services.js");
  const { x, y, width, height } = document.querySelector('[data-panel-id="right-panel"]').getBoundingClientRect();
  return { box: services.box.rect(), drawn: { x, y, width, height } };
});

/** The corners of the hole that the dark leaves for the chat, from the top left one clockwise, and those of the
    box itself. */
const corners = (b) => b.page.evaluate(() => {
  const dim = document.querySelector('oa-layer[data-layer="high"]').shadowRoot.querySelector(".dim");
  const arcs = [...getComputedStyle(dim).clipPath.matchAll(/a ?([\d.]+)[ ,]/gi)].map(([, r]) => Number(r));
  // The path begins behind the top left corner.
  const hole = [arcs.at(-1), ...arcs.slice(0, -1)];
  const box = getComputedStyle(document.querySelector('[data-panel-id="right-panel"]'));
  const names = ["TopLeft", "TopRight", "BottomRight", "BottomLeft"];
  return { hole, box: names.map((name) => Number.parseFloat(box[`border${name}Radius`])) };
});

/** Asks a question and lets the fake agent play `play`; resolves with what it returns. */
async function turn(b, play, question = "Show me") {
  let result;
  let failure = null;
  b.agent.play = async (t) => {
    try { result = await play(t); } catch (error) { failure = error; }
    t.say("Done.");
  };
  await newChat(b);
  const before = b.agent.questions.length;
  await b.ask(question);
  await until(() => b.agent.questions.length > before, 30000, "the question");
  await b.page.locator("html[data-oa-run=done]").waitFor();
  if (failure) throw failure;
  return result;
}

/** An answer with one source, as the server writes it into the chat. The chip's name is not the widget's. */
function cite(t, widget, dashboard, tab) {
  t.say("It stands there.");
  t.send("copilotCitationCollection", { citations: [{
    id: "old1", details: [{ Rows: 3 }], signature: "",
    source_info: {
      type: "widget", uuid: widget.uuid, origin: "Elsewhere", widget_id: "elsewhere", name: "An old name",
      metadata: { input_args: {}, widget_uuid: widget.uuid, dashboard_id: dashboard, tab_id: tab },
    },
  }] });
}

/** Goes over the open tab until every widget has its title: their app draws a card when it comes near the window. */
const titlesDrawn = (b) => b.page.waitForFunction(() => {
  const area = document.querySelector("#workarea");
  const without = [...document.querySelectorAll("[data-widget-id]")].slice(1).find((card) => !card.querySelector("p")?.innerText.trim());
  if (without) without.scrollIntoView({ block: "center", behavior: "instant" });
  else area.scrollTo({ top: 0, behavior: "instant" });
  return !without;
}, null, { polling: 100 });

/** The tabs of the dashboard, the first two with their widgets: [{ id, name, widgets }]. */
async function mapOf(b) {
  const bar = b.page.locator("#workarea .group\\/widget.overflow-auto > button");
  const tabs = [];
  for (let i = 0; i < await bar.count(); i += 1) {
    const name = (await bar.nth(i).innerText()).trim();
    if (i > 1) { tabs.push({ id: "", name, widgets: [] }); continue; }
    await bar.nth(i).click();
    await b.page.waitForFunction((n) =>
      document.querySelector("#workarea .group\\/widget.overflow-auto > button.font-medium")?.textContent.trim() === n, name);
    await b.page.locator("[data-widget-id]").nth(1).waitFor();
    await titlesDrawn(b);
    tabs.push({
      id: new URL(b.page.url()).searchParams.get("tab"), name,
      widgets: await b.page.evaluate(() => [...document.querySelectorAll("[data-widget-id]")].slice(1)
        .map((card, n) => ({ uuid: card.dataset.widgetId, name: card.querySelector("p")?.innerText.trim() || `Widget ${n}` }))),
    });
  }
  return tabs;
}
const toTab = async (b, dashboard, tab) => {
  await b.page.evaluate(async ([id, to]) => {
    const { open } = await import("/our-agent/core/router.js");
    await open({ page: "dashboard", dashboard_id: id, tab_id: to });
  }, [dashboard, tab]);
};

const checks = [
  {
    n: 18, window: "dashboard", name: "a missing widget says whether its dashboard was known",
    async run({ b, dashboard, tabs }) {
      await toTab(b, dashboard.id, tabs[0].id);
      const result = await b.page.evaluate(async ({ id, tab }) => {
        const { resolve } = await import("/our-agent/lead/targets.js");
        const { state } = await import("/our-agent/core/state.js");
        const uuid = "00000000-0000-4000-8000-000000000099";
        const ask = async () => { try { await resolve(`widget:${uuid}`, {}); } catch (error) { return [error.code, error.message]; } };
        const unknown = await ask();
        state.map.set(id, { id, tabs: [{ id: tab, widgets: [{ uuid }] }] });
        const known = await ask();
        return { unknown, known, at: location.search };
      }, { id: dashboard.id, tab: tabs[0].id });
      assert.deepEqual(result.unknown, ["not_found", "This widget is not on the open dashboard, and I was not told which dashboard holds it. Open that dashboard first."]);
      assert.deepEqual(result.known, ["not_found", "This widget is not where it was last seen. It may have been removed."]);
      assert.ok(result.at.includes(tabs[0].id), "returns to the starting tab");
    },
  },
  // ---- the window "dashboard" -------------------------------------------------------------------
  {
    n: 1, window: "dashboard", name: "a widget on another tab: with the map, and without one by trying the tabs",
    async run({ b, dashboard, tabs }) {
      const [first, second] = tabs;
      const [target] = second.widgets;
      const { rounds, missing } = await turn(b, async (t) => {
        const seen = [];
        for (const known of [false, true]) {
          await toTab(b, dashboard.id, first.id);
          if (known) t.state("map", { dashboards: [{ id: dashboard.id, name: "Tour", tabs }] });
          const { box: before } = await boxes(b);
          const result = await t.command("point", { target: `widget:${target.uuid}`, note: "This one is on another tab.", hold_ms: 0 }, { patience: 20000 });
          seen.push({ result, seen: await look(b, target.uuid), before, ...await boxes(b), tab: new URL(b.page.url()).searchParams.get("tab") });
          if (known) await b.shot("lead-other-tab");
        }
        return { rounds: seen, missing: await t.command("point", { target: "widget:00000000-0000-4000-8000-000000000000" }, { patience: 20000 }) };
      });
      for (const { result, seen, before, box, drawn, tab } of rounds) {
        assert.equal(result.error, undefined, JSON.stringify(result.error));
        // The widget may reach under the box, which then steps aside: the result says what the box did.
        const box_moved = JSON.stringify(box) !== JSON.stringify(before);
        assert.deepEqual(result.data, { pointed_at: target.name, kind: "widget", moved_tab: true, box_moved });
        near(drawn, box, 1, "the box stands where it says");
        assert.ok(apart(box, seen.card), "and not on the widget");
        assert.deepEqual([result.page.tab_id, tab], [second.id, second.id]);
        near(seen.ring, seen.card, 6, "ring on the card");
        assert.ok(inside(seen.tip, seen.card), "the tip is inside the card");
      }
      assert.equal(missing.error.code, "not_found");
      assert.equal(new URL(b.page.url()).searchParams.get("tab"), second.id, "back on the tab where the search began");
    },
  },
  {
    n: 3, window: "dashboard", name: "the chat box steps aside before the ring shows, and goes home after",
    async run({ b, dashboard, tabs }) {
      await toTab(b, dashboard.id, tabs[1].id);
      const target = tabs[1].widgets[0].uuid;
      // A box that lies on the target, in the place of the real one.
      await b.page.evaluate(async (id) => {
        const { provide, services } = await import("/our-agent/core/services.js");
        const { x, y } = document.querySelector(`[data-widget-id="${id}"]`).getBoundingClientRect();
        const ring = () => Boolean(document.querySelector('oa-layer[data-layer="high"]').shadowRoot.querySelector("[data-ring]"));
        window.oaBefore = services.box;
        window.oaBox = [];
        const box = { x: x + 60, y: y + 40, width: 420, height: 400 };
        provide("box", {
          state: () => "open", set: async (state) => state, rect: () => box,
          async avoid(rect) {
            window.oaBox.push({ did: "avoid", rect, ring: ring() });
            if (box.x > 900) return false;
            box.x = 1000;
            return true;
          },
          release() { window.oaBox.push({ did: "release", ring: ring() }); },
          focus() {},
          offer: () => () => false,
        });
      }, target);
      try {
        const [result, seen, calls] = await turn(b, async (t) => [
          await t.command("point", { target: `widget:${target}`, note: "Under the box.", hold_ms: 0 }),
          await look(b, target), await b.page.evaluate(() => window.oaBox.splice(0)),
        ]);
        assert.equal(result.data?.box_moved, true, JSON.stringify(result));
        const first = calls.find(({ did }) => did === "avoid");
        assert.equal(first.ring, false, "avoid is called before there is a ring");
        near(first.rect, seen.card, 1, "avoid gets the card's rect");
        const box = await b.page.evaluate(async () => (await import("/our-agent/core/services.js")).services.box.rect());
        assert.ok(apart(seen.note, box), `the note ${JSON.stringify(seen.note)} is not under the box ${JSON.stringify(box)}`);
        const cleared = await turn(b, async (t) => [await t.command("clear"), await b.page.evaluate(() => window.oaBox)]);
        assert.deepEqual(cleared[1].at(-1).did, "release");
      } finally {
        await b.page.evaluate(async () => (await import("/our-agent/core/services.js")).provide("box", window.oaBefore));
      }
    },
  },
  {
    n: 5, window: "dashboard", name: "read: widgets with their state, 6,000 characters at most, refs that work",
    async run({ b, dashboard, tabs }) {
      await toTab(b, dashboard.id, tabs[1].id);
      await b.page.evaluate(() => document.querySelector("#workarea").scrollTo(0, 0));
      await widgetsLoaded(b);
      const [summary, full, pointed, stale] = await turn(b, async (t) => {
        const read = await t.command("read");
        const all = await t.command("read", { detail: "full" });
        const [ref] = all.data.controls.find(([, kind, label]) => kind === "tab" && label === tabs[2].name);
        const answer = await t.command("point", { target: ref, hold_ms: 1 });
        await t.command("read", { detail: "full" });
        return [read, all, answer, await t.command("point", { target: ref })];
      });
      assert.deepEqual(summary.data.widgets.map(({ uuid, name }) => ({ uuid, name })), tabs[1].widgets);
      const [top] = summary.data.widgets;
      assert.deepEqual([top.state, top.visible], ["ok", true]);
      assert.equal(summary.data.widgets.at(-1).visible, false);
      assert.ok(summary.data.widgets.every(({ state }) => ["ok", "loading", "error", "empty"].includes(state)));
      assert.ok(summary.data.places.includes("@dashboard.tabs") && summary.data.places.includes("@sidebar.ai"));
      assert.equal("controls" in summary.data, false);
      for (const each of [summary, full]) {
        const { at, ...posted } = each;
        assert.ok(JSON.stringify(posted).length <= 6000, `${JSON.stringify(posted).length} characters`);
      }
      assert.ok(full.data.text.length > 40 && full.data.text.length <= 3000);
      assert.ok(full.data.controls.length > 10 && full.data.controls.length <= 120);
      assert.equal(full.data.controls.find(([, , label]) => label === tabs[1].name)[3], "selected");
      assert.equal(pointed.data?.pointed_at, tabs[2].name);
      assert.equal(stale.error.code, "stale_ref", "a ref of the read before");
    },
  },
  {
    n: 6, window: "dashboard", name: "a click on a source in an answer lights its widget, also on another tab",
    async run({ b, dashboard, tabs }) {
      await toTab(b, dashboard.id, tabs[0].id);
      const target = tabs[1].widgets[1];
      await turn(b, async (t) => {
        t.state("map", { dashboards: [{ id: dashboard.id, name: "Tour", tabs }] });
        t.say("The three largest make up most of it.");
        t.state("cites", [{ widget: target.uuid, dashboard_id: dashboard.id, tab_id: tabs[1].id, label: target.name }]);
        t.send("copilotCitationCollection", { citations: [{
          id: "s1", details: [{ Name: target.name, count: 3 }],
          source_info: { type: "widget", uuid: target.uuid, origin: "Reference backend", widget_id: "param_number", name: target.name, metadata: { input_args: { count: 3 } } },
        }] });
      });
      const chip = b.page.locator("#message-box a[data-state]").last();
      const events = b.agent.of("event").length;
      await chip.click();
      await until(() => b.agent.of("event").length > events, 25000, "cite_shown");
      const shown = b.agent.of("event").at(-1);
      assert.deepEqual([shown.name, shown.data], ["cite_shown", { widget: target.uuid }]);
      const seen = await look(b, target.uuid);
      near(seen.ring, seen.card, 6, "ring on the cited widget");
      assert.ok(seen.dim && seen.text.includes(target.name), seen.text);
      await b.shot("lead-cite");
      await b.page.mouse.move(600, 20);
      await b.page.mouse.down();
      await b.page.mouse.up();
      await until(async () => !(await look(b)).ring, 5000, "a press on the page to end it");

      // Two widgets of one name: the chips of one answer stand for them in order, whatever came before.
      const [one, two] = tabs[1].widgets.slice(2, 4);
      const answer = (ask, widgets) => ask(b, async (t) => {
        t.say("Both say the same.");
        t.state("cites", widgets.map(({ uuid }) => ({ widget: uuid, dashboard_id: dashboard.id, tab_id: tabs[1].id, label: "Twin" })));
        t.send("copilotCitationCollection", { citations: widgets.map((_, i) => ({
          id: `twin${i}`, details: [{ Row: i }],
          source_info: { type: "widget", uuid: `33333333-3333-4333-8333-33333333333${i}`, origin: "Elsewhere", widget_id: `twin_${i}`, name: "Twin", metadata: { input_args: {} } },
        })) });
      });
      await answer(turn, [one]);
      await answer(turn2, [one, two]);
      const twins = b.page.locator("#message-box a[data-state]").filter({ hasText: "Twin" });
      await until(async () => (await twins.count()) === 3, 5000, "three chips called Twin");
      for (const [place, widget] of [[1, one], [2, two]]) {
        const sent = b.agent.of("event").length;
        await twins.nth(place).click();
        await until(() => b.agent.of("event").length > sent, 15000, "cite_shown");
        assert.equal(b.agent.of("event").at(-1).data.widget, widget.uuid, `chip ${place} of the three`);
      }
    },
  },
  {
    n: 7, window: "dashboard", name: "scrolling and resizing: ring and tip stay on the card, on every frame",
    async run({ b, dashboard, tabs }) {
      await toTab(b, dashboard.id, tabs[1].id);
      const target = tabs[1].widgets[1].uuid;
      await turn(b, (t) => t.command("point", { target: `widget:${target}`, note: "It stays here.", hold_ms: 0 }));
      const frames = () => b.page.evaluate(async (id) => {
        const layer = document.querySelector('oa-layer[data-layer="high"]').shadowRoot;
        const area = document.querySelector("#workarea");
        const seen = [];
        for (let i = 0; i < 20; i += 1) {
          area.scrollBy({ top: i < 10 ? 9 : -9, behavior: "instant" });
          await new Promise((done) => requestAnimationFrame(() => setTimeout(done)));
          const [ring, card, tip] = [layer.querySelector("[data-ring]"), document.querySelector(`[data-widget-id="${id}"]`), layer.querySelector(".pointer-body")]
            .map((el) => el.getBoundingClientRect());
          seen.push({ top: ring.y - card.y, left: ring.x - card.x, width: ring.width - card.width, tip: tip.x > card.x && tip.x < card.right && tip.y > card.y && tip.y < card.bottom, y: card.y });
        }
        return seen;
      }, target);
      const check = (seen, what) => {
        assert.equal(seen.length, 20);
        assert.ok(new Set(seen.map(({ y }) => y)).size > 5, `${what}: the page did scroll`);
        for (const each of seen) {
          assert.ok(Math.abs(each.top) <= 6 && Math.abs(each.left) <= 6 && Math.abs(each.width) <= 12 && each.tip, `${what}: ${JSON.stringify(each)}`);
        }
      };
      check(await frames(), "scrolling");
      await b.page.setViewportSize({ width: 1240, height: 860 });
      try {
        await b.page.waitForTimeout(400);
        check(await frames(), "after a resize");
        const seen = await look(b, target);
        near(seen.ring, seen.card, 6, "ring after a resize");
        // The note looks for its new place when the card has stood still for some frames, and frames can be slow.
        await until(async () => {
          const { note } = await look(b, target);
          return note.x >= 0 && note.x + note.width <= 1240;
        }, 5000, "the note in the window");
      } finally {
        await b.page.setViewportSize({ width: 1500, height: 950 });
      }
    },
  },
  {
    n: 8, window: "dashboard", name: "pointing and spotlight as pictures, dark; clear and a lost command leave nothing",
    async run(shared) {
      const { b, dashboard, tabs } = shared;
      await toTab(b, dashboard.id, tabs[1].id);
      const [one, two, , , below] = tabs[1].widgets;
      const [cleared, after] = await turn(b, async (t) => {
        await t.command("point", { target: `widget:${two.uuid}`, note: "Alder Capital is the largest, at **31%**.", hold_ms: 0 });
        await b.shot("lead-point-dark");
        await t.command("point", { target: `widget:${below.uuid}`, note: "The manager's own words, from the source.", dim: true, hold_ms: 0 });
        assert.equal((await look(b)).dim, true);
        await b.shot("lead-spotlight");
        const picker = await t.command("point", { target: "@chat.agent_picker", note: "Pick the agent here.", dim: true, hold_ms: 0 });
        assert.equal(picker.error, undefined, JSON.stringify(picker.error));
        const { ring, note } = await look(b);
        assert.ok(note.y >= 0 && note.y + note.height <= 950 && note.x + note.width <= 1500, `the note is in the window: ${JSON.stringify(note)}`);
        assert.ok(note.y + note.height <= ring.y || note.y >= ring.y + ring.height || note.x >= ring.x + ring.width || note.x + note.width <= ring.x, "and off the thing it speaks about");
        const answer = await t.command("clear");
        await t.wait(500);
        return [answer, await look(b)];
      });
      assert.deepEqual(cleared.data, { cleared: ["pointer", "spotlight"] });
      assert.deepEqual([after.ring, after.tip, after.note, after.dim], [null, null, null, false]);
      const late = await turn(b, (t) => t.command("point", { target: `widget:${one.uuid}` }, { timeout_ms: 350 }));
      assert.equal(late.error.code, "timeout");
      await pause(500);
      const rest = await look(b);
      assert.deepEqual([rest.ring, rest.tip], [null, null], "nothing half shown is left");
    },
  },

  {
    n: 12, window: "dashboard", name: "the user's own step wins: a press on the way, another part's light, a dashboard that is gone",
    async run({ b, dashboard, tabs }) {
      await toTab(b, dashboard.id, tabs[1].id);
      const [one, two] = tabs[1].widgets;
      const gone = "11111111-1111-4111-8111-111111111111";
      const got = await turn(b, async (t) => {
        // From one widget to the next the way takes 400 ms and more; the press comes in the middle.
        await t.command("point", { target: `widget:${one.uuid}`, hold_ms: 0 });
        const going = t.command("point", { target: `widget:${two.uuid}`, note: "Not seen.", hold_ms: 0 });
        await b.page.waitForFunction(() => document.querySelector('oa-layer[data-layer="high"]').shadowRoot
          .querySelector(".pointer-body")?.getAnimations().length > 0);
        await b.page.mouse.click(620, 16);
        const pressed = await going;
        await t.wait(400);
        const after = await look(b);
        // A tour or a question lights something itself; a press must leave that alone.
        await t.command("point", { target: `widget:${one.uuid}`, hold_ms: 0 });
        await b.page.evaluate(async (id) => {
          const { services } = await import("/our-agent/core/services.js");
          await services.spotlight.show(document.querySelector(`[data-widget-id="${id}"]`), { note: "Of a tour." });
        }, two.uuid);
        await b.page.mouse.click(620, 16);
        await t.wait(400);
        const theirs = await look(b, two.uuid);
        await t.command("clear");
        t.state("map", { dashboards: [{ id: "22222222-2222-4222-8222-222222222222", name: "Old", tabs: [{ id: "", name: "", widgets: [{ uuid: gone, name: "Gone" }] }] }] });
        const before = b.page.url();
        const lost = await t.command("point", { target: `widget:${gone}` }, { patience: 20000, timeout_ms: 18000 });
        return { pressed, after, theirs, lost, back: b.page.url() === before };
      });
      assert.equal(got.pressed.ok, true, JSON.stringify(got.pressed));
      assert.deepEqual([got.after.ring, got.after.tip, got.after.note], [null, null, null], "nothing comes after the press");
      near(got.theirs.ring, got.theirs.card, 6, "the light of the other part");
      assert.equal(got.lost.error?.code, "not_found", JSON.stringify(got.lost));
      assert.ok(got.back, "the user is back where they were");
    },
  },

  // ---- the window "pages" -----------------------------------------------------------------------
  {
    n: 20, window: "dashboard", name: "their card of a source goes when the chat steps aside under the mouse",
    async run({ b, dashboard, tabs }) {
      await toTab(b, dashboard.id, tabs[0].id);
      await turn(b, (t) => { cite(t, tabs[1].widgets[1], dashboard.id, tabs[1].id); });
      const chip = b.page.locator("#message-box a[data-state]").last();
      const card = b.page.locator("[data-radix-popper-content-wrapper]");
      await chip.hover();
      await card.waitFor();
      await b.page.evaluate(async () => {
        const { services } = await import("/our-agent/core/services.js");
        await services.box.avoid(services.box.rect());
      });
      await card.waitFor({ state: "detached", timeout: 3000 });
      await b.page.evaluate(async () => (await import("/our-agent/core/services.js")).services.box.release());
      await b.page.mouse.move(600, 20);
    },
  },
  {
    n: 19, window: "dashboard", name: "a click on a source of an old answer, in a browser tab that has heard nothing of it",
    async run({ b, dashboard, tabs }) {
      await toTab(b, dashboard.id, tabs[0].id);
      const target = tabs[1].widgets[1];
      await turn(b, (t) => { cite(t, target, dashboard.id, tabs[1].id); });
      await b.page.evaluate(() => sessionStorage.clear());
      await b.reload();
      const chip = b.page.locator("#message-box a[data-state]").last();
      await chip.click();
      await until(async () => (await look(b, target.uuid)).text.includes("An old name"), 20000, "the note at the widget");
      const seen = await look(b, target.uuid);
      near(seen.ring, seen.card, 6, "ring on the cited widget");
    },
  },
  {
    n: 21, window: "dashboard", name: "a source that was read off no dashboard: the click finds the widget that shows the same, and only that",
    async run({ b, dashboard, tabs }) {
      await toTab(b, dashboard.id, tabs[0].id);
      const target = tabs[1].widgets[1];
      const known = await b.page.evaluate(async ([id, uuid]) => {
        const { app } = await import("/our-agent/core/selectors.js");
        const list = await (await fetch(app.api() + app.dashboards, { credentials: "include", headers: { [app.clientHeader]: app.client } })).json();
        const { widgetId, sourceName } = list.owned[id].content.data.widgets.find((each) => each.id === uuid);
        return { origin: sourceName, widget_id: widgetId };
      }, [dashboard.id, target.uuid]);
      await b.page.evaluate(async () => (await import("/our-agent/core/selectors.js")).app.go("/app"));
      await turn(b, (t) => {
        t.say("Two readings.");
        t.send("copilotCitationCollection", { citations: [{ no_such: "x" }, {}].map((input_args, i) => ({
          id: `off${i}`, details: [{ Row: i }], signature: "",
          source_info: { type: "widget", name: `Reading ${i}`, ...known, metadata: { input_args, sid: `s${i}` } },
        })) });
      });
      const chips = b.page.locator("#message-box a[data-state]");
      await until(async () => (await chips.count()) === 2, 5000, "two chips");
      await chips.first().click();
      await pause(2000);
      assert.deepEqual([await b.page.evaluate(() => location.pathname), (await look(b)).ring], ["/app", null], "another reading leads nowhere");
      await b.page.mouse.move(600, 20);
      await chips.last().click();
      await until(async () => (await look(b, target.uuid)).text.startsWith("Source:"), 25000, "the note at the widget");
      const seen = await look(b, target.uuid);
      near(seen.ring, seen.card, 6, "ring on the widget");
    },
  },
  {
    n: 22, window: "pages", name: "waiting for what is there already still lets the page draw",
    async run({ b }) {
      const drew = await b.page.evaluate(async () => {
        const { settle } = await import("/our-agent/core/settle.js");
        let ticked = false;
        setTimeout(() => { ticked = true; });
        await settle({ first: 500, enough: () => true });
        return ticked;
      });
      assert.ok(drew, "a loop around settle() would freeze the page");
    },
  },
  {
    n: 23, window: "dashboard", name: "a dashboard with a single tab has no tab bar: going there is not slower for it",
    async run({ b, dashboard, tabs }) {
      await toTab(b, dashboard.id, tabs[0].id);
      const single = await b.page.evaluate(async () => {
        const { app } = await import("/our-agent/core/selectors.js");
        const list = await (await fetch(app.api() + app.dashboards, { credentials: "include", headers: { [app.clientHeader]: app.client } })).json();
        for (const [id, { content }] of Object.entries(list.owned)) {
          const named = new Set((content?.data?.widgets ?? []).map((each) => each.innerTab));
          if (named.size === 1 && !named.has(undefined)) return { page: "dashboard", dashboard_id: id, tab_id: [...named][0] };
        }
        return null;
      });
      assert.ok(single, "this account needs a dashboard whose widgets are all on one tab");
      const [took, bar] = await b.page.evaluate(async (args) => {
        const { open } = await import("/our-agent/core/router.js");
        const { tabBar } = await import("/our-agent/core/selectors.js");
        const began = performance.now();
        await open(args);
        return [performance.now() - began, Boolean(tabBar())];
      }, single);
      assert.equal(bar, false, "no tab bar there");
      assert.ok(took < 7000, `it took ${Math.round(took)} ms`);
    },
  },
  {
    n: 2, window: "pages", name: "a source on Connections is its table row, not the sidebar entry that begins with the same words",
    async run({ b }) {
      const [name, result, seen, row] = await turn(b, async (t) => {
        await t.command("open", { page: "connections" });
        await b.page.locator("#workarea tbody tr").first().waitFor();
        // "Reference backend" beside the dashboard "Reference backend tour"; an account without such a pair shows
        // the row of its first source.
        const source = await b.page.evaluate(() => {
          const names = [...document.querySelectorAll("#workarea tbody tr")]
            .map((each) => [...each.cells].map((cell) => cell.innerText.trim()).find(Boolean));
          const entries = [...document.querySelectorAll('#sidebar [id^="tab-"]')].map((each) => each.innerText.trim());
          return names.find((each) => entries.some((entry) => entry.startsWith(each))) ?? names[0];
        });
        const answer = await t.command("point", { target: source, note: "This source is connected.", hold_ms: 0 });
        await b.shot("lead-point-light");
        const rect = await b.page.evaluate((own) => {
          const line = [...document.querySelectorAll("#workarea tbody tr")]
            .find((each) => [...each.cells].some((cell) => cell.innerText.trim() === own));
          const { x, y, width, height } = line.getBoundingClientRect();
          return { x, y, width, height };
        }, source);
        return [source, answer, await look(b), rect];
      });
      assert.equal(result.data?.pointed_at, name, JSON.stringify(result));
      for (const side of ["x", "y"]) assert.ok(Math.abs(seen.ring[side] - row[side]) <= 6, `${side}: ${seen.ring[side]} for ${row[side]}`);
      assert.ok(Math.abs(seen.ring.height - row.height) <= 12);
      assert.ok(inside(seen.tip, row), "the tip is on the row");
    },
  },
  {
    n: 4, window: "pages", name: "equal labels are ambiguous with refs, an old ref is stale, a wrong word gets help",
    async run({ b }) {
      const got = await turn(b, async (t) => {
        await t.command("open", { page: "ai" });
        // An account may have one agent, or none: two more rows with a button of that name.
        await b.page.evaluate(() => {
          const list = document.createElement("ul");
          list.id = "oa-test-rows";
          list.style.cssText = "position:fixed;left:290px;bottom:24px;z-index:30;padding:12px;background:canvas;color:canvastext";
          list.innerHTML = ["Alder", "Birch"].map((name) => `<li><span>${name}</span> <button>Disconnect</button></li>`).join("");
          document.body.append(list);
        });
        const twice = await t.command("point", { target: "button:Disconnect" });
        const { ref } = twice.error.candidates[0];
        const picked = await t.command("point", { target: ref, hold_ms: 1 });
        await b.page.evaluate(() => document.getElementById("oa-test-rows").remove());
        await t.command("open", { page: "connections" });
        return {
          twice, picked, stale: await t.command("point", { target: ref }),
          typo: await t.command("point", { target: "button:Conect Backend" }),
          kind: await t.command("point", { target: "button:Connections" }),
          chat: await t.command("point", { target: "field:Ask a question..." }),
          none: await t.command("point", {}),
        };
      });
      assert.equal(got.twice.error?.code, "ambiguous", JSON.stringify(got.twice));
      const { candidates } = got.twice.error;
      assert.ok(candidates.length >= 2 && candidates.length <= 5);
      assert.equal(new Set(candidates.map(({ label }) => label)).size, candidates.length, `told apart: ${JSON.stringify(candidates)}`);
      assert.equal(got.picked.data?.pointed_at, "Disconnect", JSON.stringify(got.picked));
      assert.equal(got.stale.error.code, "stale_ref");
      assert.equal(got.typo.error.code, "not_found");
      assert.ok(got.typo.error.candidates.includes("Connect Backend"));
      assert.match(got.kind.error.message, /link:Connections/);
      assert.equal(got.chat.error.code, "not_found", "nothing inside the chat is found by its label");
      assert.equal(got.none.error.code, "bad_args");
    },
  },
  {
    n: 9, window: "pages", name: "a menu and a dialog: read and find in it, secrets hidden and never a target, dismiss closes it",
    async run({ b }) {
      const [menu, option, closed] = await turn(b, async (t) => {
        await t.command("open", { page: "connections" });
        await b.page.getByRole("combobox", { name: "Sort by" }).click();
        const answer = await t.command("point", { target: "option:Last Added", note: "Newest first.", hold_ms: 0 });
        assert.equal(answer.data?.pointed_at, "Last Added", JSON.stringify(answer));
        const seen = await look(b);
        const list = await b.page.locator("[role=listbox]").boundingBox();
        return [list, seen, await t.command("dismiss")];
      });
      assert.ok(option.note.x >= menu.x + menu.width || option.note.x + option.note.width <= menu.x, "the note leaves the other options free");
      assert.deepEqual(closed.data, { closed: "menu" });
      await b.page.getByRole("button", { name: "Connect Backend" }).click();
      await b.page.locator("[role=dialog] form").waitFor();
      // Their form with a password and a key field of a test in it.
      await b.page.evaluate(() => {
        const form = document.querySelector("[role=dialog] form");
        const box = document.createElement("div");
        box.id = "test-secrets";
        box.innerHTML = '<label for="t1">Password</label><input id="t1" type="password" value="hunter2-very-secret">'
          + '<label for="t2">API key</label><input id="t2" value="hunter2-very-secret">'
          + '<label for="t3">Value</label><input id="t3" value="hunter2-very-secret">'
          // Not one of these says in its name that it is a secret. The second is made as their own token
          // field: text to the browser from the start, covered by a style.
          + '<div><label for="t4">Licence</label><input id="t4" type="password" value="hunter2-very-secret"><button type="button">Show</button></div>'
          + '<div><label for="t5">Badge</label><input id="t5" style="-webkit-text-security: disc" value="hunter2-very-secret"><button type="button" aria-label="Show password"></button></div>'
          + '<div><label for="t6">Contact</label><input id="t6" value="desk 7"><button type="button">Clear</button></div>';
        box.querySelector("#t4 + button").addEventListener("click", ({ target }) => {
          box.querySelector("#t4").type = "text";
          target.textContent = "Hide";
        });
        form.append(box);
      });
      await b.page.getByRole("button", { name: "Show", exact: true }).click();
      assert.equal(await b.page.locator("#t4").getAttribute("type"), "text", "the user has uncovered it");
      const got = await turn2(b, async (t) => {
        const read = await t.command("read", { detail: "full" });
        const [ref] = read.data.controls.find(([, , label]) => label === "Password");
        const answers = {
          read, byRef: await t.command("point", { target: ref }), byLabel: await t.command("point", { target: "field:API key" }),
          field: await t.command("point", { target: "field:Endpoint URL", note: "The address of your source.", hold_ms: 0 }),
          uncovered: await t.command("point", { target: "field:Licence" }),
          behind: await t.command("point", { target: "Reference backend" }),
        };
        answers.dismissed = await t.command("dismiss");
        answers.again = await t.command("dismiss");
        return answers;
      });
      const { read } = got;
      assert.equal(read.data.dialog, "Connect backend");
      assert.ok(!JSON.stringify(b.agent.messages).includes("hunter2"), "no secret leaves the page");
      const kindAndState = (name) => { const [, kind, , state] = read.data.controls.find(([, , label]) => label === name); return [kind, state]; };
      for (const name of ["Password", "API key", "Value", "Licence", "Badge"]) assert.deepEqual(kindAndState(name), ["field", "hidden"], name);
      assert.deepEqual(kindAndState("Contact"), ["field", "desk 7"], "an ordinary field with a button beside it");
      assert.ok(!read.data.controls.some(([, , label]) => label === "Connections"), "nothing behind the dialog is listed");
      assert.equal(got.byRef.error?.code, "blocked");
      assert.equal(got.byLabel.error?.code, "blocked");
      assert.equal(got.uncovered.error?.code, "blocked");
      assert.equal(got.field.data?.pointed_at, "Endpoint URL", JSON.stringify(got.field));
      assert.equal(got.behind.error?.code, "not_visible", JSON.stringify(got.behind));
      assert.deepEqual([got.dismissed.data, got.again.data], [{ closed: "dialog" }, { closed: "nothing" }]);
      assert.equal(await b.page.locator("[role=dialog]").count(), 0);
    },
  },

  {
    n: 11, window: "pages", name: "an admin page: read waits for what is on it, point works without the chat",
    async run({ b }) {
      const [read, point] = await turn(b, async (t) => {
        await t.command("open", { page: "admin.users" });
        const seen = await t.command("read", { detail: "full" });
        const shown = await t.command("point", { target: "button:Add users", note: "New colleagues are added here.", dim: true, hold_ms: 0 });
        await t.command("open", { page: "connections" });
        return [seen, shown];
      });
      assert.match(read.data.text, /User Management/);
      assert.ok(read.data.controls.some(([, kind, label]) => kind === "button" && label === "Add users"));
      assert.equal(point.data?.pointed_at, "Add users", JSON.stringify(point));
      assert.equal(point.page.chat, "left");
      assert.equal((await look(b)).ring, null, "the light goes with the page it was on");
    },
  },
  // ---- the window "login" -----------------------------------------------------------------------
  {
    n: 13, window: "login", name: "a password that their own button has uncovered stays a secret, also without the button",
    async run({ b }) {
      await b.open("/login");
      await b.page.locator("input[type=password]").waitFor();
      // Their real field and button, under a name that gives nothing away.
      await b.page.evaluate(() => {
        const field = window.oaField = document.querySelector("input[type=password]");
        for (const label of field.labels) label.textContent = "Licence";
        for (const name of ["name", "placeholder", "autocomplete", "id"]) field.removeAttribute(name);
      });
      await b.page.locator("input[type=password]").fill("hunter2-very-secret");
      await b.page.locator("input[type=email], input[name=email]").first().fill("someone@example.com");
      const look = () => b.page.evaluate(async () => {
        const { revealers, secret, stateOf } = await import("/our-agent/lead/elements.js");
        const field = window.oaField;
        const other = document.querySelector("input[type=email], input[name=email]");
        return {
          there: field.isConnected, type: field.type, holds: field.value.length > 0,
          beside: revealers?.(field).map((button) => button.getAttribute("aria-label")),
          secret: secret(field), state: stateOf(field), other: [secret(other), stateOf(other)],
        };
      });
      const same = { there: true, holds: true, secret: true, state: "hidden", other: [false, "someone@example.com"] };
      assert.deepEqual(await look(), { ...same, type: "password", beside: ["Show password"] });
      await b.page.getByRole("button", { name: "Show password" }).click();
      assert.deepEqual(await look(), { ...same, type: "text", beside: ["Hide password"] });
      await b.page.evaluate(() => document.querySelector('button[aria-label="Hide password"]').remove());
      assert.deepEqual(await look(), { ...same, type: "text", beside: [] }, "it was a password field once");
    },
  },

  ...[["dashboard", "dark", 16], ["pages", "light", 17]].map(([window, theme, n]) => ({
    n, window, name: `the pointer carries the whole name, also at the window's edge, ${theme}`,
    async run({ b, dashboard }) {
      await toTab(b, dashboard.id, dashboard.tab);
      await turn(b, async (t) => {
        const { page } = b;
        const at = async (target, picture) => {
          const shown = await t.command("point", { target, note: "Here.", hold_ms: 0 });
          assert.equal(shown.error, undefined, JSON.stringify(shown.error));
          await pause(300);
          await b.shot(picture);
          const tag = page.locator("[data-pointer] .pointer-name");
          assert.equal(await tag.textContent(), "49 Pilot");
          const [side, { x, y, width, height }] = [await page.locator("[data-pointer]").getAttribute("data-side"), await tag.boundingBox()];
          assert.ok(x >= 8 && x + width <= 1492 && y + height <= 950 && height < 26, `in the window and in one line: ${JSON.stringify([side, x, y, width, height])}`);
          return side;
        };
        assert.equal(await at("@sidebar.ai", `lead-name-${theme}`), "right");
        // So near to the edge that the name has no room beside the arrow: it stands on the other side.
        assert.equal(await at("@dashboard.add_widget", `lead-name-edge-${theme}`), "left");
        await t.command("clear");
      });
    },
  })),

  ...[["dashboard", "dark", 14], ["pages", "light", 15]].map(([window, theme, n]) => ({
    n, window, name: `the dark leaves the chat in its own shape, with a firm's radius too, ${theme}`,
    async run({ b }) {
      const { page } = b;
      const sheet = await fs.readFile(new URL("fixtures/join/firm.css", import.meta.url), "utf8");
      await turn(b, async (t) => {
        const seen = async () => {
          const shown = await t.command("point", { target: "@sidebar.ai", note: "Your agents.", dim: true, hold_ms: 0 });
          assert.equal(shown.error, undefined, JSON.stringify(shown.error));
          const now = await corners(b);
          await t.command("clear");
          return now;
        };
        assert.deepEqual(await seen(), { hole: [14, 14, 14, 14], box: [14, 14, 14, 14] }, "their own look");
        const firm = await page.addStyleTag({ content: sheet });
        try {
          assert.deepEqual(await seen(), { hole: [3.5, 3.5, 3.5, 3.5], box: [3.5, 3.5, 3.5, 3.5] }, "a firm with 2 px");
          await t.command("point", { target: "@sidebar.ai", note: "Your agents.", dim: true, hold_ms: 0 });
          await pause(400);
          await b.shot(`lead-firm-corner-${theme}`);
          await t.command("clear");
          // In a narrow window the box is a sheet at the edge, round on one side only.
          await page.setViewportSize({ width: 880, height: 800 });
          await page.evaluate(async () => (await import("/our-agent/core/services.js")).services.box.set("open"));
          assert.deepEqual(await seen(), { hole: [3.5, 0, 0, 3.5], box: [3.5, 0, 0, 3.5] }, "the sheet of a narrow window");
        } finally {
          await firm.evaluate((el) => el.remove());
          await page.setViewportSize({ width: 1500, height: 950 });
        }
      });
    },
  })),

  {
    n: 10, window: "pages", name: "reduce motion: nothing travels, everything stands at once",
    async run({ b, dashboard }) {
      await toTab(b, dashboard.id, dashboard.tab);
      await b.page.emulateMedia({ reducedMotion: "reduce" });
      const uuid = await b.page.locator("[data-widget-id]").nth(2).getAttribute("data-widget-id");
      const [moved, seen] = await turn(b, async (t) => {
        await b.page.evaluate(() => {
          window.oaMoved = [];
          const { animate } = Element.prototype;
          Element.prototype.animate = function (frames, options) {
            if (this.getRootNode() instanceof ShadowRoot && (options.duration > 100 || frames.some((each) => "transform" in each))) window.oaMoved.push(JSON.stringify([this.className, frames[0], options]));
            return animate.call(this, frames, options);
          };
        });
        await t.command("point", { target: `widget:${uuid}`, note: "No movement here.", dim: true, hold_ms: 0 });
        await b.shot("lead-reduced");
        return [await b.page.evaluate(() => window.oaMoved), await look(b, uuid)];
      });
      assert.deepEqual(moved, []);
      near(seen.ring, seen.card, 6, "ring on the card");
      assert.ok(inside(seen.tip, seen.card) && seen.dim);
      await b.page.emulateMedia({ reducedMotion: "no-preference" });
    },
  },
];

/** Like turn(), while a dialog of theirs is open: it holds the focus, so the question goes in by event. */
async function turn2(b, play) {
  let result;
  let failure = null;
  b.agent.play = async (t) => {
    try { result = await play(t); } catch (error) { failure = error; }
    t.say("Done.");
  };
  const before = b.agent.questions.length;
  await b.page.evaluate(() => window.dispatchEvent(new CustomEvent("copilotSubmit", { detail: { question: "Look at this", addHumanMessage: true } })));
  await until(() => b.agent.questions.length > before, 15000, "the question");
  await b.page.locator("html[data-oa-run=done]").waitFor();
  if (failure) throw failure;
  return result;
}

const results = [];
async function perform({ n, name, run }, shared) {
  const started = Date.now();
  let problem = null;
  try { await run(shared); } catch (error) { problem = error; }
  const errors = shared.b.errors.splice(0);
  if (!problem && errors.length) problem = new Error(`console errors from our files: ${JSON.stringify(errors.slice(0, 3))}`);
  results.push(!problem);
  console.log(`${problem ? "FAIL" : "PASS"} ${n} ${name} (${((Date.now() - started) / 1000).toFixed(1)} s)`);
  if (!problem) return;
  await shared.b.shot(`lead-fail-${n}`).catch(() => {});
  // A menu or dialog left open would fail the next check too.
  for (let i = 0; i < 2; i += 1) await shared.b.page.keyboard.press("Escape").catch(() => {});
  console.log(`     ${String(problem.stack).split("\n").slice(0, 12).join("\n     ")}`);
  if (errors.length) console.log(`     ${JSON.stringify(errors.slice(0, 3))}`);
  const why = await shared.b.brokenBecause().catch(() => "");
  if (why) console.log(`     ${why}`);
}

async function through(name, list) {
  const b = await openBrowser(WINDOWS[name]);
  try {
    const dashboard = WINDOWS[name].signedIn === false ? null : await firstDashboard(b);
    const shared = { b, dashboard, tabs: name === "dashboard" ? await mapOf(b) : null };
    console.log(`     the window "${name}" stands after ${Math.round((Date.now() - started) / 1000)} s`);
    for (const each of list) await perform(each, shared);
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
