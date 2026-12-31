// The two halves together, in the shared copy: node tests/page/join.test.mjs <1 … 17>
//
// Nothing is played here. Their app is the shared copy's; the agent server is a real one:
//   scripted   the server of this worktree with the scripted model (fixtures/join/server.sh starts it), and
//              the page of this worktree. The check writes the script before it asks.
//   real       the shared server with the real model, and the page as the shared copy serves it; with
//              OA_PAGE=own the page of this worktree.
// OA_STATE is the signed-in state of an account that has both agents added (AI > Add Agent) and a dashboard
// made from the app "Fund overview". One check at a time, and never two browsers in one account: their app
// takes two chats made in the same millisecond for one and then does not load for that account any more.
// Each check leaves join-<n>.png, or several, in the shots folder: look at them before calling it passed.
//   OA_JOIN       the name of the scripted server: fa-<OA_JOIN>-agent (default: join)
//   OA_ADDRESS    its address as the account has it, when that is another
//   OA_DASHBOARD  the name of the dashboard (default: Fund overview)
//   OA_FIRM=real  for 14: the web container itself names the firm's sheet (fixtures/join/firm.yml)
//   OA_REAL_MS    how long to wait for an answer of the real model (default: 110000)
// 11c, 12, 16 and 16b ask the real model. 15 is for the state of an account of type User; it only looks.

import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import fs from "node:fs/promises";
import os from "node:os";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import { watchChanges } from "./fixtures/join/change.mjs";
import { openBrowser } from "./harness/browser.mjs";
import { newChat, pause, until, widgetsLoaded } from "./harness/steps.mjs";

const FIXTURES = new URL("./fixtures/join/", import.meta.url);
const SCRIPTED = {
  name: "49 Pilot (scripted)",
  agent_base: process.env.OA_ADDRESS ?? `http://fa-${process.env.OA_JOIN ?? "join"}-agent:6070`.toLowerCase(),
};
const REAL = { name: "49 Pilot", agent_base: "http://our-agent:6070" };
const DASHBOARD = process.env.OA_DASHBOARD ?? "Fund overview";
const OWN_PAGE = process.env.OA_PAGE === "own";
/** How long a check waits for an answer of the real model. */
const REAL_MS = Number(process.env.OA_REAL_MS ?? 110000);

// ---- what is on the page

const chat = (b) => b.page.locator("#message-box");
const inOurs = (b, layer) => b.page.locator(`oa-layer[data-layer=${layer}]`);
const pill = (b) => inOurs(b, "low").locator(".pill");
/** A real press on "Do it" waits for this: the button counts half a second after the card stands. */
const DO_IT = ".card[role=dialog] .button:not([aria-disabled])";
const question = (b) => inOurs(b, "high").locator(".card[role=dialog]");
const press = (b, words) => inOurs(b, "high").locator(DO_IT, { hasText: words }).click();
const centre = ({ x, y, width, height }) => ({ x: x + width / 2, y: y + height / 2 });
const holds = (box, point) =>
  point.x >= box.x && point.x <= box.x + box.width && point.y >= box.y && point.y <= box.y + box.height;
const inside = (outer, inner, slack = 1) =>
  inner.x >= outer.x - slack && inner.y >= outer.y - slack
  && inner.x + inner.width <= outer.x + outer.width + slack && inner.y + inner.height <= outer.y + outer.height + slack;
const plain = (words) => words.replace(/\s+/g, " ").trim();
const times = (text, words) => plain(text).split(plain(words)).length - 1;
const ERROR_BOX = /An error has occurred/;

const results = (b) => b.posts.filter(({ kind }) => kind === "result").map(({ body }) => body);
const pointed = (b) => results(b).findLast(({ data }) => data?.pointed_at);

// ---- the server, and what it plays

/** GET at the agent server, the way the page reaches it. */
const fromServer = (b, name) => b.page.evaluate(async (path) => {
  const { relay, target } = JSON.parse(localStorage.getItem("oa.relay"));
  const address = `${relay}?target=${encodeURIComponent(new URL(path, target).href)}`;
  const answer = await fetch(address, { credentials: "include", headers: { "X-Workspace-Client": "web" } });
  return answer.json();
}, name);

/** The record of the newest run of the open chat, or of the one `back` before it. */
const lastRun = async (b, back = 0) => {
  const chatId = await b.page.evaluate(() => JSON.parse(sessionStorage.getItem("oa.chat")));
  const { runs } = await fromServer(b, `runs?chat=${encodeURIComponent(chatId)}`);
  return fromServer(b, `runs/${runs[back].run}`);
};

/** The dashboards the server told the page of: { dashboard, tab(name), widget("Tab/Name") }. */
async function idsOf(b) {
  const map = await b.page.evaluate(() => JSON.parse(sessionStorage.getItem("oa.map")) ?? []);
  const { dashboard_id: open } = await here(b);
  const dashboard = map.map(([, each]) => each).find(({ id }) => id === open);
  assert.ok(dashboard, `the server's map holds the open dashboard ${open}`);
  const one = (list, name, what) => {
    const found = list.filter((each) => each.name === name);
    assert.equal(found.length, 1, `one ${what} "${name}" among ${list.map((each) => each.name).join(", ")}`);
    return found[0];
  };
  const tab = (name) => one(dashboard.tabs, name, "tab");
  return {
    dashboard: dashboard.id,
    tab: (name) => tab(name).id,
    widget(path) {
      const [on, name] = path.split("/");
      return one(tab(on).widgets, name, "widget").uuid;
    },
  };
}

/** Gives the server the script it plays for the next question. */
async function plays(script, ids, words = {}) {
  const text = await fs.readFile(new URL(`${script}.json`, FIXTURES), "utf8");
  const filled = text.replace(/\{\{([^}]+)\}\}/g, (_, name) => {
    const [kind, rest] = name.split(/:(.*)/s);
    const value = name in words ? words[name] : kind === "dashboard" ? ids.dashboard : rest && ids[kind]?.(rest);
    assert.ok(value, `${script}.json asks for "${name}"`);
    return JSON.stringify(value).slice(1, -1);
  });
  JSON.parse(filled);
  const next = new URL("playing.json.next", FIXTURES);
  await fs.writeFile(next, filled);
  await fs.rename(next, new URL("playing.json", FIXTURES));
}

// ---- asking, and what comes of it

const ENDS = ["done", "stopped", "failed"];
/** Waits until the run is over, however it ends, and wants it to be `how`. */
async function ended(b, { how = "done", ms = 30000 } = {}) {
  const over = ENDS.map((end) => `html[data-oa-run=${end}]`).join(", ");
  const words = async () => `the chat says: …${plain(await chat(b).innerText().catch(() => "(no chat)")).slice(-300)}`;
  await b.page.locator(over).waitFor({ timeout: ms })
    .catch(async () => { throw new Error(`no end of the run within ${ms} ms; ${await words()}`); });
  const end = await b.page.evaluate(() => document.documentElement.dataset.oaRun);
  if (end !== how) throw new Error(`the run ended as "${end}", not as "${how}"; ${await words()}`);
}
const running = (b, ms = 8000) => b.page.locator("html[data-oa-run=running]").waitFor({ timeout: ms });

/** Asks and waits for the end; gives back the text of the chat. */
async function say(b, words, options) {
  await b.ask(words);
  await running(b);
  await ended(b, options);
  return chat(b).innerText();
}

const here = (b) => b.page.evaluate(async () => (await import("/our-agent/core/router.js")).here());
const boxTo = (b, state) => b.page.evaluate(async (to) => {
  const { services } = await import("/our-agent/core/services.js");
  return services.box.set(to);
}, state);

/** What their app knows of the account's agents: { picked: { address, holder }, holders: [id of an entry of the
    account], agents: [{ holder, address, name, off }] in the order of their picker }. `off`: Disconnect was
    pressed on the page AI, and the picker leaves it out. */
const known = (b) => b.page.evaluate(() => {
  const { externalCopilotHolders = [], selectedCopilot: picked } = JSON.parse(localStorage.getItem("copilot"))?.state ?? {};
  const origin = (agent) => (agent?.endpoints?.query ? new URL(agent.endpoints.query).origin : "");
  return {
    picked: { address: origin(picked), holder: picked?.holderUuid },
    holders: externalCopilotHolders.map(({ uuid }) => uuid),
    agents: externalCopilotHolders.flatMap(({ uuid, enabled, copilots }) =>
      (copilots ?? []).map((agent) => ({ holder: uuid, address: origin(agent), name: agent.name, off: enabled === false }))),
  };
});

/** Waits until their app knows the agents the account has now: `account`, what their server says of them. Until
    then it goes by what the saved state holds, where an agent added since is missing and one removed since still
    stands. It takes the new list only when every agent in it has answered, and one whose server is gone takes 5 s
    for that, once it took 11; for half a minute after that it is known to be gone, and answers at once. */
async function accountListed(b, account) {
  // Of two entries with one address their app keeps the first.
  const wanted = account.filter(({ url }, i) => account.findIndex((each) => each.url === url) === i).map(({ uuid }) => uuid);
  await until(async () => (await known(b)).holders.toSorted().join() === wanted.toSorted().join(), 25000,
    `their app to know the ${wanted.length} agents of the account`);
}

/** Picks the agent with this address in their chat. Names say nothing sure: an account keeps the name an agent had
    when it was added. */
async function pick(b, { agent_base }) {
  const wanted = new URL(agent_base).origin;
  const { agents } = await known(b);
  const shown = agents.filter(({ off }) => !off);
  const at = shown.findIndex(({ address }) => address === wanted);
  const all = agents.map(({ name, address, off }) => `"${name}" at ${address}${off ? " (disconnected)" : ""}`).join(", ");
  if (at < 0) throw new Error(`no agent at ${wanted} in their picker: add it under AI > Add Agent. It holds ${all || "none"}`);
  // One that was removed and added again has the same address, and a question to the old entry is refused (404).
  const isPicked = async () => {
    const { picked } = await known(b);
    return picked.address === wanted && picked.holder === shown[at].holder;
  };
  if (await isPicked()) return;
  await b.page.locator("#copilot-chat-footer button._manage-copilots").click();
  // Above these the picker has their own agent, in a part of its own.
  const entries = b.page.locator("[data-radix-popper-content-wrapper] .overflow-y-auto span.text-ds-text-body.truncate");
  await entries.first().waitFor();
  assert.deepEqual(await entries.allInnerTexts(), shown.map(({ name }) => name), "their picker shows what their app knows");
  await entries.nth(at).click();
  await until(isPicked, 3000, `the agent at ${wanted} to be picked, entry ${at + 1} of a picker that holds ${all}`);
  await b.page.keyboard.press("Escape");
}

// ---- what came and what was seen, moment by moment

/** Runs in the page before everything else: keeps every event of every answer with the moment it came, in
    window.oaWire: [{ at, events: [{ at, name, data }] }]. `closeAt`, a status row: it is put into the first
    answer behind its eighth piece, as the server does for a step or a cut; their app then closes the text so
    far as a message. (`/slow` sends no row of its own.) */
const listen = (closeAt = null) => {
  const theirs = window.fetch;
  window.oaWire = [];
  window.fetch = async (input, init) => {
    const response = await theirs.call(window, input, init);
    const target = new URL(String(input?.url ?? input), location.href).searchParams.get("target");
    if (!target?.endsWith("/v1/query") || !response.body) return response;
    const answer = { at: performance.now(), events: [] };
    window.oaWire.push(answer);
    const decoder = new TextDecoder();
    let rest = "";
    let pieces = 0;
    const body = response.body.pipeThrough(new TransformStream({
      transform(bytes, on) {
        on.enqueue(bytes);
        const blocks = (rest + decoder.decode(bytes, { stream: true })).split(/\r?\n\r?\n/);
        rest = blocks.pop();
        for (const block of blocks) {
          const [, name] = /^event: (.*)$/m.exec(block) ?? [];
          if (!name) continue;
          const data = JSON.parse(/^data: (.*)$/m.exec(block)?.[1] ?? "null");
          answer.events.push({ at: performance.now(), name, data });
          if (name === "copilotMessageChunk") pieces += 1;
        }
        if (!closeAt || pieces < 8 || sessionStorage.getItem("closed")) return;
        sessionStorage.setItem("closed", "yes");
        on.enqueue(new TextEncoder().encode(`event: copilotStatusUpdate\ndata: ${JSON.stringify(closeAt)}\n\n`));
      },
    }));
    const { status, statusText, headers } = response;
    return new Response(body, { status, statusText, headers });
  };
};
const wire = (b) => b.page.evaluate(() => window.oaWire);
const commands = async (b) => (await wire(b)).flatMap(({ events }) => events)
  .filter(({ name }) => name === "screenCommand").map(({ data }) => data.name);

/** Runs in the page: notes on every frame what of the answer can be seen. `mark` is how the answer begins. */
const film = (mark) => {
  // In the sealed frame of a table or chart: say in the console when something is drawn.
  if (window !== window.top) {
    const look = setInterval(() => {
      if (!document.querySelector("svg path, canvas, tbody tr, .kit-figures li")) return;
      clearInterval(look);
      console.debug(`oa-drawn ${Date.now()}`);
    }, 16);
    return;
  }
  const flat = (text) => text.replace(/\s+/g, " ");
  window.oaFrames = [];
  window.oaTexts = [];
  const kept = (text) => { const i = window.oaTexts.lastIndexOf(text); return i < 0 ? window.oaTexts.push(text) - 1 : i; };
  const frame = () => {
    const box = document.querySelector("#message-box");
    const ours = box?.querySelector("[data-oa-answer] [data-part=prose]");
    const theirs = [...(box?.querySelectorAll('[id^="group-"] ._message-content .prose') ?? [])];
    const texts = [...theirs, ours].filter(Boolean).map((el) => flat(el.textContent));
    const veiled = [...(CSS.highlights.get("oa-live-rest") ?? [])].reduce((sum, range) => sum + range.toString().length, 0);
    const asked = [...(box?.querySelectorAll('[id^="group-"] .ml-auto.rounded') ?? [])].at(-1);
    const line = document.querySelector("oa-layer[data-layer=low]")?.shadowRoot.querySelector(".pill-line");
    window.oaFrames.push({
      at: performance.now(),
      list: Boolean(box),
      copies: texts.reduce((sum, text) => sum + text.split(mark).length - 1, 0),
      ours: ours ? ours.textContent.length : 0,
      theirs: theirs.length,
      veiled,
      length: texts.filter((text) => text.includes(mark)).at(-1)?.length ?? 0,
      asked: asked ? asked.getBoundingClientRect().top : null,
      end: box ? box.scrollHeight - box.clientHeight - box.scrollTop : null,
      rows: /Picked up again/.test(box?.textContent ?? ""),
      pill: line && getComputedStyle(line).opacity > 0 ? line.textContent : "",
      cards: box?.querySelectorAll("iframe").length ?? 0,
      places: ours?.querySelectorAll('div[style*="height"]').length ?? 0,
      shown: mark === "\u0000" ? texts.map(kept) : [],
    });
    requestAnimationFrame(frame);
  };
  requestAnimationFrame(frame);
};
const frames = (b) => b.page.evaluate(() => window.oaFrames);
/** From the first frame that shows the answer on, every frame shows it once. */
function assertOnce(all, what) {
  const first = all.findIndex(({ copies }) => copies > 0);
  assert.notEqual(first, -1, `${what}: a frame shows the answer`);
  const wrong = all.slice(first).filter(({ copies, list }) => list && copies !== 1);
  assert.deepEqual(wrong.map(({ at, copies }) => `${copies} copies at ${Math.round(at)} ms`), [],
    `${what}: on each of ${all.length - first} frames the answer stands there once`);
  return all.length - first;
}

let opened = null;
/** A window on the dashboard with a new chat and the right agent in it. */
async function begin({ agent = SCRIPTED, tab = "Overview", row = null, mark = null, before = null, ...options } = {}) {
  const b = await openBrowser(agent === REAL && !OWN_PAGE ? { live: true, ...options } : { live: "agent", config: agent, ...options });
  opened = b;
  // The agents the account has. A question to one that was removed is refused (404).
  const account = b.page.waitForResponse((answer) => answer.request().method() === "GET"
    && new URL(answer.url()).pathname.endsWith("/app/custom-copilot") && answer.ok(), { timeout: 20000 })
    .then((answer) => answer.json());
  account.catch(() => {});
  await b.context.addInitScript(listen, row);
  if (before) await before(b);
  if (mark) {
    await b.context.addInitScript(film, mark);
    await b.context.addInitScript(watchChanges);
  }
  await b.open("/app");
  await b.page.locator('#sidebar [id^="tab-"]:not([id$="-tooltip"])', { hasText: DASHBOARD }).first().click();
  await b.page.locator("[data-widget-id]").nth(1).waitFor();
  await toTab(b, tab);
  await newChat(b);
  await accountListed(b, await account);
  await pick(b, agent);
  return b;
}
const toTab = async (b, name) => {
  await b.page.locator("#workarea .group\\/widget.overflow-auto > button", { hasText: name }).first().click();
  await until(async () => (await here(b)).tab_id === name.toLowerCase().replace(/\W+/g, "_") || name === "Overview", 4000, `the tab ${name}`)
    .catch(() => {});
};
/** The same, and the ids of the dashboard, which the first answer of the server brings. `early`: do not wait
    until the widgets show their data. Before that their app does not know the widgets of a connection yet. */
async function beginWithIds({ early = false, ...options } = {}) {
  const b = await begin(options);
  if (!early) await widgetsLoaded(b);
  await say(b, "/screen where {}");
  const ids = await idsOf(b);
  await newChat(b);
  return { b, ids };
}

/** Numbers in a text, in order. */
const numbers = (text) => (text.match(/\b\d+\b/g) ?? []).map(Number);
const upTo = (from, to) => Array.from({ length: to - from + 1 }, (_, i) => from + i);

const ANSWER = "1 2 3 4 5 6 ";
/** `/slow <seconds>` counts to five times its seconds. The chat holds that in one message, whole and once, and
    from the first frame that shows it after the reload on it was there once. Gives back these frames. */
async function wholeOnce(b, seconds) {
  await pause(500);
  const count = seconds * 5;
  const last = await lastRun(b);
  assert.deepEqual([last.state, last.delivered], ["done", true]);
  assert.equal(last.answer.trim().endsWith(`Counted to ${count}.`), true);
  const answer = await chat(b).locator('[id^="group-"] ._message-content .prose').allInnerTexts();
  assert.deepEqual(answer.map(numbers), [[...upTo(1, count), count]], "one message, whole and once");
  const text = await chat(b).innerText();
  assert.equal(times(text, `/slow ${seconds}`), 1, "the question stands there once");
  assert.doesNotMatch(text, ERROR_BOX, "no error box");
  const seen = await frames(b);
  return { seen, count: assertOnce(seen, "after the reload") };
}

/** Is it the chat that is closed, with the pill in its place? */
const isPill = async (b) => await b.page.evaluate(async () =>
  (await import("/our-agent/core/services.js")).services.box.state()) === "pill";
/** The pill says that the agent has answered; a press on it opens the chat. */
async function answeredOnPill(b) {
  assert.ok(await isPill(b), "the chat stayed closed");
  await inOurs(b, "low").locator(".pill[data-news=done]").waitFor({ timeout: 4000 });
  assert.equal(await inOurs(b, "low").locator("[role=status]", { hasText: "has answered" }).innerText(), `${SCRIPTED.name} has answered.`);
  await pause(400);
  await b.shot("join-4b-answered");
  await pill(b).locator(".pill-main").click();
  await until(async () => !await isPill(b), 4000, "the chat behind the pill");
}

/** A question, a reload in the middle of its answer, and what the user sees of it then. */
async function reloaded({ name, open = false, b = null }) {
  b ??= await begin({ mark: ANSWER });
  await b.ask("/slow 20");
  await running(b);
  if (!open) await boxTo(b, "pill");
  await pause(5000);
  const had = (await frames(b)).at(-1).length;
  await b.reload();
  const from = Date.now();
  await running(b, 25000);
  console.log(`     the run goes on ${Date.now() - from} ms after their app stood again`);
  if (open) await chat(b).getByText(/Picked up again/).first().waitFor({ timeout: 8000 });
  else await pill(b).locator(".pill-line", { hasText: /Picked up again/ }).waitFor({ timeout: 8000 });
  await pause(300);
  await b.shot(`join-${name}-again`);
  await ended(b, { ms: 30000 });
  if (!open) await answeredOnPill(b);

  const { seen, count } = await wholeOnce(b, 20);
  const list = seen.find((each) => each.list && each.asked !== null).at;
  const back = seen.find(({ copies }) => copies > 0);
  assert.ok(back.length >= had - 5, `the text of before the reload is back: ${had} signs before, ${back.length} at first`);
  console.log(`     ${count} frames, each with one copy; the text was back ${Math.round(back.at - list)} ms after the question, ${back.length} of ${had} signs`);
}

/** The chat is closed, and the answer ends on the server while the page is away. */
async function endedAway() {
  const b = await begin({ mark: ANSWER });
  await b.ask("/slow 6");
  await running(b);
  await boxTo(b, "pill");
  const back = b.page.url();
  await b.page.goto("about:blank");
  await pause(8000);
  await b.open(new URL(back).pathname);
  await running(b, 25000).catch(() => {});
  await ended(b, { ms: 10000 });
  const { runs } = b.posts.findLast(({ kind }) => kind === "hello").answer;
  assert.deepEqual([runs[0].state, runs[0].delivered], ["done", false], "it had ended when the page came back");
  await answeredOnPill(b);
  await wholeOnce(b, 6);
}

/** The chat is closed, and the user opens it 40 s after the reload. */
async function openedLater() {
  const b = await begin({ mark: ANSWER });
  await b.ask("/slow 20");
  await running(b);
  await boxTo(b, "pill");
  await pause(1500);
  const from = Date.now();
  await b.reload();
  await pause(from + 40000 - Date.now());
  await answeredOnPill(b);
  await wholeOnce(b, 20);
}

/** Takes the scripted agent out of the account and adds it anew under this address, in their page as a user does:
    their app takes no second agent with a name or an id it already has. */
async function addAnew(b, address) {
  await boxTo(b, "pill");
  await b.page.locator("#sidebar").getByText("AI", { exact: true }).click();
  await b.page.getByPlaceholder("Search for agents").fill(SCRIPTED.name);
  const cards = b.page.locator("#workarea .group", { hasText: SCRIPTED.name });
  const dialog = (words) => b.page.locator("[role=dialog], [role=alertdialog]", { hasText: words });
  if (await cards.first().waitFor({ timeout: 4000 }).then(() => true, () => false)) {
    assert.equal(await cards.count(), 1, "one scripted agent");
    await cards.hover();
    await cards.locator('button:has(use[href$="#trash-04"])').click();
    await dialog("Delete Agent Group").getByRole("button", { name: "Delete", exact: true }).click();
    await cards.waitFor({ state: "detached", timeout: 8000 });
  }
  await b.page.locator("#workarea").getByRole("button", { name: "Add Agent" }).first().click();
  const add = dialog("Build your own agent");
  await add.locator("input").first().fill(address);
  await add.getByRole("button", { name: "Test", exact: true }).click();
  await add.getByText("Test successful").waitFor({ timeout: 10000 });
  await add.getByRole("button", { name: "Add", exact: true }).click();
  await cards.waitFor({ timeout: 10000 });
}

/** The user has typed the agent's address with capital letters: http://fa-W1-agent and http://fa-w1-agent are one. */
async function capitals() {
  const b = await begin({ mark: ANSWER });
  const address = SCRIPTED.agent_base.replace(/\/\/(.*?)-agent/, (_, name) => `//${name.toUpperCase()}-agent`);
  assert.notEqual(address, SCRIPTED.agent_base);
  try {
    await addAnew(b, address);
    await b.page.locator("#sidebar").getByText(DASHBOARD, { exact: true }).click();
    await newChat(b);
    await pick(b, SCRIPTED);
    const picked = await b.page.evaluate(() => JSON.parse(localStorage.getItem("copilot")).state.selectedCopilot.endpoints.query);
    assert.ok(picked.startsWith(`${address}/`), `the picked agent has capitals in its address: ${picked}`);
    await reloaded({ name: "4c", open: true, b });
  } finally {
    await addAnew(b, SCRIPTED.agent_base);
    console.log("     the agent is in the account with small letters again");
  }
}

const TEXT = "copilotMessageChunk";
/** The cuts inside the text of an answer. A cut is a hidden status row: their app draws there what it has so far as
    a message. Two are no cuts of the text: the one behind a chart or table, which is drawn at once as a message of
    its own, and the one behind the last piece, which closes the finished answer (agent-server.md 3a, 12 and 15). */
function cutsInText(events) {
  const last = events.findLastIndex(({ name }) => name === TEXT);
  return events.slice(events.findIndex(({ name }) => name === TEXT), last).filter(({ name, data }, i, part) =>
    name === "copilotStatusUpdate" && data?.hidden
    && part.slice(0, i).findLast((each) => [TEXT, "copilotMessageArtifact"].includes(each.name))?.name === TEXT);
}

/** A long answer with a table and two citations, noted frame by frame. */
async function long({ restarted = false } = {}) {
  const { b, ids } = await beginWithIds({ mark: "The fund stands close to its rules." });
  if (restarted) {
    await restart();
  }
  await plays("long", ids);
  const asked = (await frames(b)).length;
  await say(b, "How close is the fund to its limits?", { ms: 40000 });
  await pause(1500);
  const seen = (await frames(b)).slice(asked);
  const count = assertOnce(seen, "while it is written");
  // It grows: many lengths, none shorter than the one before by more than a mark being closed.
  const growing = seen.filter(({ copies }) => copies).map(({ length, veiled }) => length - veiled);
  const steps = new Set(growing).size;
  assert.ok(steps > 25, `it grows in many steps: ${steps}`);
  const messages = chat(b).locator('[id^="group-"] ._message-content .prose', { hasText: "The fund stands close" });
  assert.equal(await messages.count(), 1, "it ends as one message");
  assert.match(plain(await messages.innerText()), /The fund stands close.*What could be done.*a list to talk about\.$/, "whole");
  assert.equal(await messages.locator("table tr").count(), 5, "its table");
  // The model has marked two sentences. The table it left without a mark, and the server cites what its figures are from.
  const cited = await messages.locator("a[data-state].inline-flex").allInnerTexts();
  assert.deepEqual(cited.map(plain), ["Fund summary", "Limits", "Limits"], "its two citations, and the one of the table");
  const { events } = (await wire(b)).at(-1);
  assert.equal(cutsInText(events).length, 0, "the server made no cut in the text");
  const run = await lastRun(b);
  assert.deepEqual([run.state, run.delivered], ["done", true]);
  console.log(`     ${count} frames, each with one copy; ${steps} lengths; no cut in the text`);
}

/** The same of the real model. It writes what it wants to, so what it is measured by comes from the answer. */
async function longReal() {
  const { b, answers } = await burst({ agent: REAL,
    question: "How close is the fund to its limits? Put them in a table, go through each one that is over or near, and say what could be done." });
  const events = answers.flatMap((each) => each.events);
  assert.equal(cutsInText(events).length, 0, "the server made no cut in the text");
  // Their app has drawn the text behind the last row or card as one message, with its first and its last words.
  const from = events.findLastIndex(({ name, data }, i) => i < events.findLastIndex((each) => each.name === TEXT)
    && (name === "copilotFunctionCall" || name === "copilotStatusUpdate"));
  const written = plain(events.slice(from + 1).filter(({ name }) => name === TEXT).map(({ data }) => data.delta).join(""));
  const words = (text) => text.match(/[\p{L}\p{N}]+/gu) ?? [];
  const ends = [words(written).slice(0, 4), words(written).slice(-4)].map((each) => each.join(" "));
  const messages = (await chat(b).locator('[id^="group-"] ._message-content .prose').allInnerTexts()).map((text) => words(text).join(" "));
  const holding = messages.filter((text) => ends.every((end) => text.includes(end)));
  assert.equal(holding.length, 1, `one message holds it from "${ends[0]}" to "${ends[1]}"`);
  const chips = await chat(b).locator("a[data-state].inline-flex").count();
  const tables = await chat(b).locator('[id^="group-"] .prose table').count() + await chat(b).locator("iframe").count();
  console.log(`     ${written.length} signs, ${chips} citations, ${tables} tables or charts, ${messages.length} messages; no cut in the text`);
  assert.ok(chips >= 2 && tables >= 1, "citations and a table");
}

/** How well a text can be read on what lies behind it: WCAG's ratio, for each text of a card. */
const contrasts = (root) => root.evaluate((card) => {
  const paint = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
  const rgba = (colour) => { paint.clearRect(0, 0, 1, 1); paint.fillStyle = colour; paint.fillRect(0, 0, 1, 1); const [r, g, b, a] = paint.getImageData(0, 0, 1, 1).data; return [r, g, b, a / 255]; };
  const over = ([r, g, b, a], under) => [r, g, b].map((v, i) => v * a + under[i] * (1 - a));
  const up = (el) => el.assignedSlot ?? el.parentElement ?? el.getRootNode().host ?? null;
  const behind = (el) => {
    const layers = [];
    for (let at = el; at; at = up(at)) {
      const colour = rgba(getComputedStyle(at).backgroundColor);
      if (colour[3] > 0) layers.push(colour);
      if (colour[3] === 1) break;
    }
    return layers.reverse().reduce((under, layer) => over(layer, under), [0, 0, 0]);
  };
  const light = (rgb) => rgb.map((v) => v / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
    .reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
  const found = [];
  const walker = document.createTreeWalker(card, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const el = node.parentElement;
    if (!node.data.trim() || !el.checkVisibility({ opacityProperty: true, visibilityProperty: true }) || /^(STYLE|SCRIPT)$/.test(el.tagName)) continue;
    const under = behind(el);
    const [a, b] = [light(over(rgba(getComputedStyle(el).color), under)), light(under)];
    found.push({ text: node.data.trim().slice(0, 40), ratio: Math.round(((Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)) * 100) / 100 });
  }
  return found;
});

const restart = async () => {
  await promisify(execFile)(fileURLToPath(new URL("server.sh", FIXTURES)), ["restart"]);
  console.log("     the server was restarted");
};

/** The backend of check 12: the reference backend under its second address, which no account has connected. */
const BACKEND = { name: "Join check", url: "http://finos-ws-reference-backend-1:5050" };
const toConnections = async (b) => {
  // After a no the dialog the agent opened still stands, for the user to go on in it.
  const dialog = b.page.locator("[role=dialog][data-state=open]");
  for (let i = 0; i < 3 && await dialog.count(); i += 1) {
    await b.page.keyboard.press("Escape");
    await pause(500);
  }
  await boxTo(b, "pill");
  await b.page.locator("#sidebar").getByText("Connections", { exact: true }).click();
  await b.page.getByPlaceholder("Search for connections").waitFor();
  await b.page.getByPlaceholder("Search for connections").fill(BACKEND.name);
  await pause(1200);
  return b.page.locator("#workarea .group", { hasText: BACKEND.name });
};
async function disconnect(b) {
  const row = (await toConnections(b)).last();
  await row.hover();
  await row.locator("button").last().click();
  const sure = b.page.locator("[role=dialog], [role=alertdialog]", { hasText: "Delete connection" });
  await sure.waitFor();
  assert.match(await sure.innerText(), new RegExp(`delete "${BACKEND.name}"`), "it is ours that goes");
  await sure.getByRole("button", { name: "Yes, Delete" }).click();
  await sure.waitFor({ state: "hidden" });
  await until(async () => !await (await toConnections(b)).count(), 6000, "the connection to be gone");
}

/** Asks the real model for a deed, and answers each question of the page with `how`: yes, no, or not at all. */
async function deed(how) {
  const b = await begin({ agent: REAL });
  assert.equal(await (await toConnections(b)).count(), 0, "the account does not have this backend yet");
  // The page as a user has it: nothing is searched for.
  await b.page.getByPlaceholder("Search for connections").fill("");
  await b.page.locator("#sidebar").getByText(DASHBOARD, { exact: true }).click();
  await b.page.locator("[data-widget-id]").nth(1).waitFor();
  await boxTo(b, "open");
  await newChat(b);
  if (how === "alone") {
    // The question stands 8 s here, not 60: the one thing in this check that is not as users have it.
    await b.page.evaluate(async () => { (await import("/our-agent/act/consent.js")).limits.answer_ms = 8000; });
  }
  const from = Date.now();
  await b.ask(`Connect the data backend at ${BACKEND.url} for me and call it "${BACKEND.name}".`);
  await running(b);
  let asked = 0;
  const over = () => b.page.evaluate((ends) => ends.includes(document.documentElement.dataset.oaRun), ENDS);
  while (!await over()) {
    if (Date.now() - from > REAL_MS) break;
    const button = inOurs(b, "high").locator(DO_IT, { hasText: how === "yes" ? "Do it" : "Don't" });
    if (await button.count()) {
      asked += 1;
      // It slides in; what counts is where it comes to stand.
      await until(async () => {
        const [card, panel] = [await question(b).boundingBox(), await b.page.locator('[data-panel-id="right-panel"]').boundingBox()];
        return Boolean(card && panel) && inside(panel, card);
      }, 2500, "the question to stand in the chat");
      console.log(`     ${((Date.now() - from) / 1000).toFixed(1)} s, question ${asked}: ${plain(await question(b).innerText())}`);
      await b.shot(`join-12-${how}-question${asked}`);
      if (how !== "alone") await button.click();
      await question(b).waitFor({ state: "detached", timeout: 12000 });
    }
    await pause(150);
  }
  await ended(b, { ms: 1000 });
  console.log(`     the answer took ${((Date.now() - from) / 1000).toFixed(1)} s`);
  const said = plain(await chat(b).innerText());
  await b.shot(`join-12-${how}-answer`);

  // What the page told the server, in order: each question, and the result of the command that asked it.
  const told = b.posts.filter(({ kind, body }) => kind === "result" || body?.name === "consent");
  const codes = results(b).map(({ ok, error }) => (ok ? "ok" : error.code));
  const asking = told.flatMap(({ body }, i) => (body.name === "consent" ? [told.slice(i + 1).find(({ kind }) => kind === "result")?.body.id] : []));
  console.log(`     commands: ${(await commands(b)).join(", ")}; results: ${codes.join(", ")}`);
  for (const { error } of results(b)) if (error) console.log(`     ${error.code}: ${error.message}`);
  console.log(`     it says: …${said.slice(-260)}`);
  const stored = await (await toConnections(b)).count();
  await b.shot(`join-12-${how}-connections`);
  if (stored) {
    await disconnect(b);
    console.log("     the connection was removed again");
  }
  assert.ok(asked >= 1, "it asked");
  assert.equal(new Set(asking).size, asked, "one command for each question");
  assert.ok(!codes.includes("no_page"), "the page was always there");
  const run = await lastRun(b);
  assert.equal(run.state, "done");
  if (how === "yes") assert.ok(stored > 0, "the connection is there");
  else {
    assert.equal(stored, 0, "nothing is stored");
    assert.ok(codes.includes(how === "no" ? "declined" : "consent_timeout"), codes.join(", "));
  }
}

/** Where their message takes the place of ours the text stands still: a rounded line at most. */
const STILL_PX = 1;
/** The list glides by 3 px in a ms at most, and a frame counts as 17 ms (page/live/follow.js). */
const GLIDE_PX = 52;
/** So long the place of a table or chart may stand empty. */
const EMPTY_MS = 1500;
/** Check 16: what the record says of the frames, the changes and the cards. */
function judge({ origin, asked, answers, seen, texts, drawn, changes, took, load }) {
  assert.ok(changes, "a record from before the changes were noted has to be made anew");
  console.log(`     the answer took ${(took / 1000).toFixed(1)} s, ${seen.length} frames; load of the machine ${load.toFixed(1)}`);
  const flat = (text) => text.replace(/\s+/g, " ").trim();
  const wrong = [];
  const ms = (at) => Math.round(origin + at - asked);
  const length = (frame) => frame.shown.reduce((sum, i) => sum + flat(texts[i]).length, 0);
  // Pieces that came without a pause between them are one burst.
  const pieces = answers.flatMap(({ events }) => events).filter(({ name, at }) => name === "copilotMessageChunk" && origin + at > asked);
  const bursts = [];
  for (const { at, data } of pieces) {
    if (!bursts.length || at - bursts.at(-1).last > 400) bursts.push({ first: at, last: at, said: "" });
    const burst = bursts.at(-1);
    Object.assign(burst, { last: at, said: burst.said + data.delta });
  }
  // The first and the last words of a burst, as the model wrote them: without the signs of a heading, a list or bold
  // text, and only up to the next such sign, because what stands behind it can be the name of a source.
  const runs = (said) => said.split(/[*[\]|`\n]|^[\s\-#>\d.]+/m).map(flat).filter((run) => run.length >= 6);
  for (const burst of bursts) {
    burst.begins = flat(burst.said.slice(0, 40));
    burst.head = runs(burst.said)[0]?.slice(0, 24).trim();
    burst.tail = runs(burst.said).at(-1)?.slice(-24).trim();
  }
  /** Do the last words of a burst stand behind its first ones, with nothing hidden any more? */
  const holds = (frame, { head, tail }) => {
    const text = flat(frame.shown.map((i) => texts[i]).join(" "));
    const from = text.indexOf(head);
    return !frame.veiled && from >= 0 && text.includes(tail, from);
  };
  for (const burst of bursts) {
    const before = seen.findLast(({ at }) => at <= burst.first);
    const had = before ? length(before) - before.veiled : 0;
    const after = seen.filter(({ at }) => at > burst.first);
    const begins = after.findIndex((frame) => length(frame) - frame.veiled > had);
    const whole = burst.head ? after.find((frame) => frame.at > burst.last && holds(frame, burst)) : null;
    const [begin, end] = [begins < 0 ? null : after[begins].at - burst.first, whole ? whole.at - burst.last : null];
    console.log(`     burst at ${ms(burst.first)} ms, ${burst.said.length} signs in ${Math.round(burst.last - burst.first)} ms ("${burst.begins}"): begins to show ${begin === null ? "never" : `${Math.round(begin)} ms (${begins + 1} frames)`} after it came, all seen ${end === null ? "never" : `${Math.round(end)} ms after its last piece`}`);
    if (begins < 0 || begins > 2) wrong.push(`the burst "${burst.begins}" begins to show in frame ${begins + 1}`);
    if (burst.head && (end === null || end > 1200)) wrong.push(`the burst "${burst.begins}" is all seen after ${end === null ? "never" : Math.round(end)} ms`);
  }
  // From the first frame that shows the first words of a burst on, they stand there once on every frame.
  for (const { begins, head: mark } of bursts) {
    if (!mark) { console.log(`     no words to follow in "${begins}"`); continue; }
    const copies = (frame) => frame.shown.reduce((sum, j) => sum + flat(texts[j]).split(mark).length - 1, 0);
    const from = seen.findIndex((frame) => copies(frame) > 0);
    if (from < 0) { wrong.push(`"${mark}" is never there`); continue; }
    const odd = seen.slice(from).filter((frame) => frame.list && copies(frame) !== 1);
    console.log(`     "${mark}": ${seen.length - from} frames, ${odd.length} of them without it or with two`);
    if (odd.length) wrong.push(`"${mark}" stands there ${copies(odd[0])} times at ${ms(odd[0].at)} ms, ${odd.length} frames in all`);
  }
  // A frame that takes long is a page that stands still: what came meanwhile is seen only after it.
  const still = seen.slice(1).map((frame, k) => ({ at: seen[k].at, long: frame.at - seen[k].at })).filter(({ at, long }) => long > 100 && ms(at) > 500);
  console.log(`     the page stands still: ${still.map(({ at, long }) => `${Math.round(long)} ms at ${ms(at)} ms`).join(", ") || "never over 100 ms"}`);
  // How far the question, and all above the answer with it, moves between two frames: the list glides to its end.
  const moves = seen.slice(1).map((frame, k) => ({ at: frame.at, by: frame.asked !== null && seen[k].asked !== null ? frame.asked - seen[k].asked : 0 }));
  const far = moves.toSorted((one, two) => Math.abs(two.by) - Math.abs(one.by)).slice(0, 3);
  console.log(`     the list moves at most ${far.map(({ by, at }) => `${Math.round(by)} px at ${ms(at)} ms`).join(", ")} in one frame`);
  for (const { by, at } of far) if (Math.abs(by) > GLIDE_PX) wrong.push(`the list jumps by ${Math.round(by)} px at ${ms(at)} ms`);
  // Their message in the place of ours, without that glide.
  const during = changes.filter(({ at }) => origin + at > asked);
  if (!during.length) console.log("     their message never took the place of ours: it came in the moment the text came");
  for (const { at, seen: wasSeen, moved, x, width, group, blocks, text } of during) {
    const off = [moved, x, width, group];
    console.log(`     at ${ms(at)} ms their message takes the place of ours${wasSeen ? "" : ", which was not drawn yet"}: the text moves ${moved} px, `
      + `its side ${x} px, its width ${width} px, the height of the message ${group} px${blocks.length ? `; ${blocks.join("; ")}` : ""}`);
    if (off.some((px) => Math.abs(px) > STILL_PX)) wrong.push(`their message moves the text at ${ms(at)} ms: ${off.join(", ")} px; ${blocks.join("; ")}`);
    if (text !== true) wrong.push(`their message holds another text at ${ms(at)} ms: ${text}`);
  }
  // The place of a table or chart: from the first frame that has it to the moment something is drawn in its frame.
  // They are drawn in the order in which they came.
  const fills = drawn.filter((at) => at > asked).toSorted((one, two) => one - two);
  for (let k = 1, had = 0; k < seen.length; k += 1) {
    for (; had < seen[k].cards + seen[k].places; had += 1) {
      const from = origin + seen[k].at;
      const next = fills.findIndex((at) => at >= from);
      const empty = next < 0 ? null : Math.round(fills.splice(next, 1)[0] - from);
      console.log(`     place ${had + 1} of a table or chart is there at ${ms(seen[k].at)} ms and ${empty === null ? "nothing was seen to be drawn in it" : `stands empty for ${empty} ms`}`);
      if (empty === null || empty > EMPTY_MS) wrong.push(`place ${had + 1} stands empty ${empty === null ? "to the end" : `for ${empty} ms`}`);
    }
  }
  assert.deepEqual(wrong, [], "the text as it comes");
}

const LARGEST = "Which five positions are our largest, and how has each done over the past month?";
/** Asks, notes all that comes and all that is seen of it, and judges that. */
async function burst({ agent, question, script = null }) {
  const b = await begin({ agent, mark: "\u0000" });
  await widgetsLoaded(b);
  if (script) {
    await say(b, "/screen where {}");
    await plays(script, await idsOf(b));
    await newChat(b);
  }
  const drawn = [];
  b.page.on("console", (message) => {
    const [, at] = /^oa-drawn (\d+)$/.exec(message.text()) ?? [];
    if (at) drawn.push(Number(at));
  });
  const asked = Date.now();
  await b.ask(question);
  await running(b);
  await ended(b, { ms: REAL_MS });
  const took = Date.now() - asked;
  const [load] = os.loadavg();
  await pause(2500);
  const { origin, texts, changes } = await b.page.evaluate(() => ({ origin: performance.timeOrigin, texts: window.oaTexts, changes: window.oaChanges }));
  const [answers, all] = [await wire(b), await frames(b)];
  const seen = all.filter(({ at }) => origin + at > asked);
  // The whole record, to look at again without another run of the model. It stays out of git.
  const record = { origin, asked, answers, seen, texts, drawn, changes, took, load };
  await fs.writeFile(new URL("record-16.json", FIXTURES), JSON.stringify(record));
  judge(record);
  return { b, answers };
}

/** Lets this browser's app link the made-up firm's sheet, as it does with the address that WL_STYLESHEET names:
    their web container writes it into /config.js; here it is added on its way (only there: a file of ours has the
    same name, and it comes from this folder). What follows is their own code, which waits for the sheet before
    it draws anything. */
async function linkFirm(context) {
  if (process.env.OA_FIRM === "real") return; // The web container has the real setting: fixtures/join/firm.yml.
  const sheet = await fs.readFile(new URL("firm.css", FIXTURES), "utf8");
  await context.route((url) => url.pathname === "/config.js", async (route) => {
    const answer = await route.fetch();
    const body = `${await answer.text()}\nwindow.__APP_CONFIG__.whiteLabel = { ...window.__APP_CONFIG__.whiteLabel, stylesheet: "/oa-join-firm.css" };\n`;
    await route.fulfill({ response: answer, body });
  });
  await context.route("**/oa-join-firm.css", (route) => route.fulfill({ contentType: "text/css", body: sheet }));
}
const problems = [];

/** What firm.css says with `--radius: 2px`: a card has 1.25 times it, a button 0.75 times (core/ui.css). */
const CORNERS = { card: "2.5px", button: "1.5px" };
/** Is a part of ours in the firm's font and colour, and can each of its texts be read? With `corners` it is a card,
    and it and its buttons take the firm's radius. */
async function lookAt(b, theme, what, part, wrong, { coloured = true, corners = true } = {}) {
  const brand = theme === "dark" ? "rgb(255, 122, 176)" : "rgb(180, 35, 106)";
  // The page darkens or lightens the brand colour where a text on it could not be read (core/theme.js).
  const shades = await inOurs(b, "high").evaluate((host) => {
    const probe = host.shadowRoot.appendChild(document.createElement("i"));
    const found = ["", "-fill", "-text"].map((use) => { probe.style.color = `var(--oa-brand${use})`; return getComputedStyle(probe).color; });
    probe.remove();
    return found;
  });
  if (shades[0] !== brand) wrong.push(`${what}: the page took ${shades[0]} for the firm's colour ${brand}`);
  const got = await part.evaluate((el) => {
    const colours = new Set([el, ...el.querySelectorAll("*")].flatMap((each) => { const s = getComputedStyle(each); return [s.backgroundColor, s.color, s.borderTopColor, s.fill, s.outlineColor, getComputedStyle(each, "::before").backgroundColor]; }));
    const s = getComputedStyle(el);
    const buttons = [...el.querySelectorAll(".button")].map((each) => getComputedStyle(each).borderTopLeftRadius);
    return { font: s.fontFamily, colours: [...colours], card: s.borderTopLeftRadius, buttons: [...new Set(buttons)] };
  });
  if (!/^"?Liberation Serif/.test(got.font)) wrong.push(`${what}: font ${got.font}`);
  if (coloured && !shades.some((shade) => got.colours.includes(shade))) wrong.push(`${what}: none of ${shades.join(", ")} is on it, only ${got.colours.join(" ")}`);
  const poor = (await contrasts(part)).filter(({ ratio }) => ratio < 4.5);
  if (poor.length) wrong.push(`${what}: hard to read: ${poor.map(({ text, ratio }) => `"${text}" ${ratio}`).join(", ")}`);
  console.log(`     ${theme}, ${what}: ${got.font.split(",")[0]}, corners ${got.card}, of its buttons ${got.buttons.join(", ") || "none"}`);
  if (corners && (got.card !== CORNERS.card || got.buttons.join() !== CORNERS.button)) {
    wrong.push(`${what}: the firm's radius is not taken: ${got.card} for ${CORNERS.card}, its buttons ${got.buttons.join(", ")} for ${CORNERS.button}`);
  }
}

async function themed(theme) {
  const b = await begin({ theme, before: ({ context }) => linkFirm(context) });
  assert.equal(await b.page.locator('head link[href="/oa-join-firm.css"]').count(), 1, "their app has linked the firm's sheet");
  const wrong = [];
  const look = (what, part, options) => lookAt(b, theme, what, part, wrong, options);
  const confirm = (kind) => `/screen confirm {"title":"Store a note","lines":["On the tab Risk"],"class":"${kind}","why":"you asked for it"}`;
  for (const kind of ["change", "delete"]) {
    await b.ask(confirm(kind));
    await question(b).waitFor({ timeout: 10000 });
    await pause(700);
    await look(kind === "change" ? "question" : "red question", question(b), { coloured: kind === "change" });
    await b.shot(`join-14-${theme}-${kind}`);
    await press(b, "Don't");
    await ended(b);
  }
  await b.ask('/screen tour {"title":"One stop","steps":[{"title":"Your apps","note":"Dashboards that come with your data.","target":"@sidebar.apps"},{"title":"Your agents","note":"Here you add an agent.","target":"@sidebar.ai"}]}');
  const tour = inOurs(b, "high").locator(".card", { hasText: "Your apps" });
  await tour.waitFor({ timeout: 10000 });
  await pause(700);
  await look("tour card", tour);
  await b.shot(`join-14-${theme}-tour`);
  await b.page.keyboard.press("Escape");
  await ended(b);
  await boxTo(b, "pill");
  await pill(b).hover();
  await pause(600);
  await look("pill", pill(b), { corners: false });
  await b.shot(`join-14-${theme}-pill`);
  assert.deepEqual(wrong, [], "all parts take the theme");
}

async function drawn(theme) {
  const { b, ids } = await beginWithIds({ theme });
  await plays("show", ids);
  await say(b, "How has the fund done, and what does it hold?");
  await boxTo(b, "open");
  const cards = chat(b).locator("iframe");
  await until(async () => await cards.count() === 2, 8000, "a chart and a table");
  // Their frames are sealed: what is in them is read here, not in the page.
  const inFrame = async (i) => (await (await cards.nth(i).elementHandle()).contentFrame()).locator("body");
  const [chart, table] = [await inFrame(0), await inFrame(1)];
  await chart.locator("svg path, canvas").first().waitFor({ timeout: 8000 });
  const events = (await wire(b)).flatMap(({ events }) => events);
  const artifact = events.findLast(({ name, data }) => name === "copilotMessageArtifact"
    && data?.plugin?.widget === "table" && data?.data?.rows?.length)?.data;
  assert.ok(artifact, "the server sent a populated table");
  const first = artifact.data.rows[0];
  const label = artifact.data.columns.map(({ key }) => first[key]).find((value) => typeof value === "string" && value.length);
  assert.ok(label, "the table has a text value to check");
  await table.getByText(label, { exact: true }).first().waitFor({ timeout: 8000 });
  // What is in the frame's page need not be painted yet: an empty area makes a picture of under 3 kB.
  for (const [i, what] of ["chart", "table"].entries()) {
    await cards.nth(i).scrollIntoViewIfNeeded();
    const from = Date.now();
    await until(async () => (await cards.nth(i).screenshot()).length > 6000, 4000, `the ${what} to be painted`);
    console.log(`     the ${what} is painted ${Date.now() - from} ms after it was scrolled to`);
    await b.shot(`join-9-${theme}-${what}`);
  }
  assert.equal((await lastRun(b)).steps.filter(({ tool }) => tool === "read_data").every(({ state }) => state === "done"), true);
}

async function behindClosed({ seconds, row, away = 0 }) {
  const b = await begin({ row });
  const sent = [];
  b.page.on("request", (request) => {
    const target = new URL(request.url()).searchParams.get("target");
    if (request.method() === "POST" && target?.endsWith("/v1/query")) sent.push(request.postDataJSON().messages);
  });
  await b.ask(`/slow ${seconds}`);
  await b.page.waitForFunction(() => sessionStorage.getItem("closed"));
  await pause(1000);
  // Away for longer than the answer takes, or straight back into it.
  if (away) {
    const back = b.page.url();
    await b.page.goto("about:blank");
    await pause(away);
    await b.open(new URL(back).pathname);
  } else await b.reload();
  await until(() => sent.length > 1, 20000, "the question sent again");
  await ended(b, { ms: 25000 });
  await until(async () => /Counted to/.test(await chat(b).innerText()), 5000, "the end of the answer in the chat");

  const [human, closed, ...others] = sent[1].map(({ role, content }) => [role, content.trim()]);
  assert.deepEqual([human, closed[0], others], [["human", `/slow ${seconds}`], "ai", []], "the history they send");
  const count = seconds * 5;
  const had = numbers(closed[1]).length;
  assert.deepEqual(numbers(closed[1]), upTo(1, had), "it ends with the closed message");
  const again = (await wire(b)).at(-1).events.filter(({ name }) => name === "copilotMessageChunk");
  assert.deepEqual(numbers(again.map(({ data }) => data.delta).join("")), [...upTo(had + 1, count), count], "the server sends what is missing, once");
  const messages = await chat(b).locator('[id^="group-"] ._message-content .prose').allInnerTexts();
  assert.deepEqual(messages.map(numbers), [upTo(1, had), [...upTo(had + 1, count), count]], "two messages");
  assert.doesNotMatch(await chat(b).innerText(), ERROR_BOX, "no error box");
  assert.equal(sent.length, 2, "sent again once");
  const run = await lastRun(b);
  assert.deepEqual([run.state, run.delivered], ["done", true]);
  const { runs } = b.posts.findLast(({ kind }) => kind === "hello").answer;
  assert.equal(runs.find((each) => each.run === run.run).state, away ? "done" : "running", "as the page came back");
}

const checks = {
  1: ["the first question in a fresh browser: hello comes before it, and all eight screen tools are offered and work", async () => {
    const b = await begin();
    await plays("tools", null);
    await say(b, "What can you do on my screen?", { ms: 40000 });
    const order = b.posts.map(({ kind }) => kind);
    assert.ok(order.indexOf("hello") !== -1 && order.indexOf("hello") < order.indexOf("query"), order.join(", "));
    const hello = b.posts.find(({ kind }) => kind === "hello");
    assert.equal(hello.answer.ok, true);
    assert.deepEqual(hello.body.selfcheck, { ok: true, failed: [] });
    // The server refuses a tool it does not offer, and the page then gets no command.
    assert.deepEqual(await commands(b), ["read", "open", "point", "click", "fill", "dismiss", "tour", "clear"]);
    assert.deepEqual(results(b).map(({ ok, error }) => (ok ? "ok" : error.code)), Array(8).fill("ok"), "each was done");
    console.log(`     hello answered before the first question; 8 commands, slowest ${Math.max(...results(b).map((each) => each.took_ms))} ms`);
  }],

  2: ["/screen open moves the page and the chat shows the result", async () => {
    const b = await begin();
    const text = await say(b, '/screen open {"page":"connections"}');
    assert.equal(new URL(b.page.url()).pathname, "/app/connections");
    assert.match(text, /"name": "connections"/);
  }],

  3: ["a cited answer points at a widget of another tab; its citation lights it again", async () => {
    const { b, ids } = await beginWithIds();
    const limits = ids.widget("Risk/Limits");
    await plays("cite", ids);
    await say(b, "Where do our limits stand?");
    const onLimits = async () => {
      const card = await b.page.locator(`[data-widget-id="${limits}"]`).boundingBox();
      const ring = await inOurs(b, "high").locator("[data-ring]").boundingBox();
      return Boolean(card && ring) && holds(card, centre(ring));
    };
    const { data, page } = pointed(b);
    assert.deepEqual([data.kind, data.moved_tab, page.tab_id], ["widget", true, ids.tab("Risk")]);
    assert.ok(await onLimits(), "the ring is on the card of Limits");
    const { steps } = await lastRun(b);
    assert.match(steps.find(({ tool }) => tool === "read_data").label, /2 widgets|Fund summary.*Limits/, "two widgets were read");
    await b.shot("join-3-point");

    await toTab(b, "Overview");
    await b.page.locator(`[data-widget-id="${limits}"]`).waitFor({ state: "detached" });
    await until(async () => !(await inOurs(b, "high").locator("[data-ring]").count()), 5000, "the ring to go with its tab");
    await b.page.locator("#message-box a[data-state].inline-flex", { hasText: "Limits" }).last().click();
    await until(() => b.posts.some(({ body }) => body?.name === "cite_shown"), 8000, "cite_shown");
    assert.ok(await onLimits(), "the ring is on it again");
  }],

  "3b": ["a question asked while the dashboard is still loading reads its widgets all the same", async () => {
    const { b, ids } = await beginWithIds({ early: true });
    await plays("cite", ids);
    const text = await say(b, "Where do our limits stand?");
    assert.doesNotMatch(text, /Could not read/, "both tables were read");
  }],

  4: ["/slow 20 and a reload at second 5, the chat open: the answer is whole, once, without an error box", () => reloaded({ name: "4", open: true })],
  "4b": ["the same with the chat closed: the pill says that it was picked up again and then that it is answered", () => reloaded({ name: "4b" })],
  "4c": ["the same with capital letters in the agent's address", capitals],
  "4d": ["the chat closed, and the answer has ended on the server before the page is back", endedAway],
  "4e": ["the chat closed, and opened 40 s after the reload", openedLater],

  5: ["their Stop ends the run on the server within a second", async () => {
    const b = await begin();
    await b.ask("/slow 20");
    await running(b);
    await until(async () => /1 2 3 4/.test(plain(await chat(b).innerText())), 8000, "the first words");
    await b.page.locator('#send-copilot-message[aria-label="Stop response"]').click();
    await pause(1000);
    assert.equal((await lastRun(b)).state, "stopped");
    await ended(b, { how: "stopped", ms: 1000 });
  }],

  6: ["pressing Disconnect asks in red; Don't gives declined, and the agent is still there", async () => {
    const b = await begin();
    await say(b, '/screen open {"page":"ai"}');
    // Every agent has a button "Disconnect". Their search leaves ours alone on the page.
    await b.page.getByPlaceholder("Search for agents").fill(SCRIPTED.name);
    const buttons = b.page.locator("#workarea").getByRole("button", { name: "Disconnect" }).filter({ visible: true });
    await until(async () => await buttons.count() === 1, 5000, "one agent on the page");
    await b.ask('/screen click {"target":"button:Disconnect","why":"you asked me to"}');
    const card = question(b);
    await card.waitFor({ timeout: 10000 });
    assert.equal(await card.getAttribute("data-tone"), "danger", "the red card");
    assert.match(await card.innerText(), /takes something away[\s\S]*Disconnect/);
    await pause(700);
    await b.shot("join-6-question");
    await press(b, "Don't");
    await ended(b);
    assert.equal(results(b).at(-1).error.code, "declined");
    assert.match(await chat(b).innerText(), /"code": "declined"/, "whoever asked reads it");
    assert.equal(await buttons.count(), 1, "the agent is still connected");
    await until(async () => !await card.count(), 2000, "the card to go");
  }],

  7: ["pinned after a real press on Do it: the widget is there, the agent opens its tab and points at it", async () => {
    const { b, ids } = await beginWithIds();
    const title = `Note of the join check ${Date.now() % 100000}`;
    await plays("pin", ids, { title });
    const before = (await commands(b)).length;
    await b.ask("Keep a note about the limits on the Risk tab");
    const card = question(b);
    await card.waitFor({ timeout: 15000 });
    assert.match(await card.innerText(), new RegExp(title), "the card says what will be stored");
    await pause(700);
    await b.shot("join-7-question");
    const note = b.page.locator("[data-widget-id]", { hasText: title });
    assert.equal(await note.count(), 0, "nothing is stored before the press");
    await press(b, "Do it");
    await ended(b);
    try {
      // The model only pins: the server sends the page to what is new, and points at it, by itself.
      assert.deepEqual((await commands(b)).slice(before), ["confirm", "open", "point"]);
      assert.equal(results(b).find(({ data }) => data?.granted)?.ok, true, "granted by the press");
      assert.equal((await here(b)).tab_id, ids.tab("Risk"), "the agent opened its tab");
      assert.equal(await note.count(), 1, "the widget is there, once");
      const ring = centre(await inOurs(b, "high").locator("[data-ring]").boundingBox());
      assert.ok(holds(await note.boundingBox(), ring), "the ring is on the new widget");
      await b.shot("join-7-point");
    } finally {
      // It is taken away again with their own button.
      await boxTo(b, "pill");
      await toTab(b, "Risk");
      const uuid = await note.first().getAttribute("data-widget-id", { timeout: 4000 }).catch(() => null);
      if (uuid) await b.page.locator(`#close-widget-${uuid}`).click();
      await until(async () => !await note.count(), 4000, "the note to be gone");
      await pause(1500);
      console.log(`     ${uuid ? "the note was removed again" : "NO NOTE FOUND TO REMOVE"}`);
    }
  }],

  8: ["an admin page: open and point work with the chat away, and the pill leads back", async () => {
    const { b, ids } = await beginWithIds();
    await plays("admin", ids, { target: "button:Add Users" });
    // There is no chat to type into on an admin page, so one answer does both.
    await b.ask("Show me where people are added");
    await running(b);
    await ended(b);
    const there = results(b).find(({ data }) => data?.name === "admin.users");
    assert.equal(there?.page.chat, "left", "the page opened and the chat is away");
    const point = pointed(b);
    assert.equal(point?.page.name, "admin.users", "something on the admin page was pointed at");
    const button = await b.page.getByRole("button", { name: "Add Users" }).first().boundingBox();
    assert.ok(holds(button, centre(await inOurs(b, "high").locator("[data-ring]").boundingBox())), "the ring is on it");
    await b.shot("join-8-admin");
    await inOurs(b, "low").getByRole("button", { name: "Back to the chat" }).click();
    await b.page.locator("#ws-copilot-header").waitFor({ timeout: 10000 });
    await until(async () => times(await chat(b).innerText(), "An administrator adds people on the page Users.") === 1, 5000,
      "the whole answer in the chat, once");
  }],

  9: ["a chart and a table of the plugin under an answer, dark", () => drawn("dark")],
  "9b": ["the same, light", () => drawn("light")],

  10: ["without anything of ours in the page and a server that has just started: answered in parts, no screen tool", async () => {
    // `stock` gives this browser their page alone. With PLAIN=1 the whole stack is without us; the same is to be seen.
    await restart();
    const b = await begin({ stock: true });
    assert.equal(await b.page.locator("oa-layer").count(), 0, "nothing of ours is in the page");
    await plays("plain", null);
    const stop = b.page.locator('#send-copilot-message[aria-label="Stop response"]');
    await b.ask("Can you answer without your page part?");
    await stop.waitFor();
    const from = Date.now();
    await until(async () => /This first part is long/.test(await chat(b).innerText()), 11000, "the first part");
    const read = Date.now() - from;
    assert.ok(await stop.count() && !/lighthouse/.test(await chat(b).innerText()), "it can be read while the rest is written");
    await b.shot("join-10-parts");
    await stop.waitFor({ state: "detached", timeout: 30000 });
    await pause(500);
    const text = await chat(b).innerText();
    for (const words of ["Without its page part", "The second part tells", "The third part begins", "with the word lighthouse."]) {
      assert.equal(times(text, words), 1, `"${words}" stands there once`);
    }
    assert.doesNotMatch(text, ERROR_BOX);
    const events = (await wire(b)).flatMap((answer) => answer.events);
    // `where` is the server's own question whether a page is there (screen-protocol.md, rule 10); no tool of the model.
    const sent = events.filter(({ name }) => name === "screenCommand").map(({ data }) => data.name);
    assert.deepEqual(sent.filter((each) => each !== "where"), [], "no screen tool runs for a page that is not there");
    assert.ok(sent.length <= 1, `it is asked for once: ${sent.length}`);
    const cuts = events.filter(({ name, data }) => name === "copilotStatusUpdate" && data?.hidden).length;
    const messages = await chat(b).locator('[id^="group-"] ._message-content .prose').count();
    assert.ok(cuts >= 1 && messages > 1, `the answer came in parts: ${cuts} cuts, ${messages} messages`);
    console.log(`     the first part could be read after ${(read / 1000).toFixed(1)} s; ${cuts} cuts, ${messages} messages; commands: ${sent.join(", ") || "none"}`);
  }],

  11: ["a long answer with a table and two citations grows and ends as one message", () => long()],
  "11b": ["the same as the first question after a restart of the server", () => long({ restarted: true })],

  "11c": ["a long answer of the real model with a table and citations", longReal],

  12: ["the real model connects a backend after a real press on Do it", () => deed("yes")],
  "12b": ["the same with Don't: declined, and nothing is stored", () => deed("no")],
  "12c": ["the same left alone: consent_timeout, the next answer says so, and nothing is stored", () => deed("alone")],

  13: ["the question stands at the foot of the chat: floating, moved, docked, in full screen", async () => {
    // The chat docks only where their grid keeps its columns beside it.
    const b = await begin({ viewport: { width: 2000, height: 1000 } });
    const panel = () => b.page.locator('[data-panel-id="right-panel"]').boundingBox();
    const dock = inOurs(b, "low").getByRole("button", { name: /Dock to the side|Float over the page/ });
    const full = b.page.locator("#ws-copilot-header-buttons button").nth(-2);
    const standing = () => b.page.evaluate(async () => (await import("/our-agent/core/services.js")).services.box.state());
    /** The card is whole inside the chat, at its foot. */
    const atFoot = async (what) => {
      let last = "";
      await until(async () => {
        const [chatBox, card] = [await panel(), await question(b).boundingBox()];
        if (!chatBox || !card) return false;
        const below = chatBox.y + chatBox.height - (card.y + card.height);
        last = `chat ${JSON.stringify(chatBox)}, card ${JSON.stringify(card)}`;
        return inside(chatBox, card) && below < 40;
      }, 3000, `the card at the foot of the chat, ${what}`).catch((error) => { throw new Error(`${error.message}: ${last}`); });
      await b.shot(`join-13-${what}`);
    };
    await boxTo(b, "open");
    await b.ask('/screen confirm {"title":"Store a note","lines":["On the tab Risk"],"class":"change","why":"you asked for it"}');
    await question(b).waitFor({ timeout: 10000 });
    await atFoot("floating");
    const from = await panel();
    await b.page.mouse.move(from.x + 60, from.y + 21);
    await b.page.mouse.down();
    for (let i = 1; i <= 8; i += 1) await b.page.mouse.move(from.x + 60 - i * 130, from.y + 21 + i * 12);
    await b.page.mouse.up();
    await pause(600);
    assert.ok(Math.abs((await panel()).x - from.x) > 200, "the box was moved");
    await atFoot("moved");
    await dock.click();
    await until(async () => await standing() === "docked", 4000, "the chat docked");
    await atFoot("docked");
    await full.click();
    await until(async () => await standing() === "full", 4000, "the chat in full screen");
    await atFoot("full");
    await pause(1000);
    await b.shot("join-13-full-later");
    const stray = await dock.isVisible() ? await dock.boundingBox() : null;
    await full.click();
    await until(async () => await standing() === "docked", 4000, "the chat docked again");
    await dock.click();
    await until(async () => await standing() === "open", 4000, "the chat floating again");
    await atFoot("again");
    assert.equal(results(b).length, 0, "nothing of this was an answer");
    await press(b, "Don't");
    await ended(b);
    assert.equal(results(b).at(-1).error.code, "declined");
    assert.ok(!stray || stray.y < 60, `in full screen our dock button does not stand in the middle of the chat: ${JSON.stringify(stray)}`);
  }],
  "13b": ["the Stop on the question itself ends the run", async () => {
    const b = await begin();
    await boxTo(b, "open");
    await b.ask('/screen confirm {"title":"Store a note","lines":["On the tab Risk"],"class":"change","why":"you asked for it"}');
    await question(b).waitFor({ timeout: 10000 });
    const stop = question(b).getByRole("button", { name: /stop/i });
    await pause(700);
    assert.equal(await stop.count(), 1, "the card has a Stop of its own");
    await stop.click();
    await ended(b, { how: "stopped", ms: 5000 });
    assert.equal((await lastRun(b)).state, "stopped");
  }],

  14: ["a firm's theme, dark: pill, tour card, question and red question take it, and can be read", () => themed("dark")],
  "14b": ["the same, light", () => themed("light")],

  "14c": ["the invitation takes a firm's theme too, dark and light", async () => {
    for (const theme of ["dark", "light"]) {
      // An installation whose agent this account has not added: that is who gets the invitation.
      const b = await openBrowser({ live: "agent", theme, config: { name: "49 Pilot", agent_base: "http://not-added-agent:6070" } });
      opened = b;
      await linkFirm(b.context);
      await b.open("/app");
      // It stands beside the chat, for whoever looks at it.
      await b.page.locator("html[data-oa-pill]").waitFor({ timeout: 15000 });
      await boxTo(b, "open");
      const paper = inOurs(b, "low").or(inOurs(b, "high")).locator(".card", { hasText: "is not in this chat yet" });
      await paper.waitFor({ timeout: 15000 });
      await pause(600);
      const wrong = [];
      await lookAt(b, theme, "invitation", paper, wrong);
      await b.shot(`join-14c-${theme}`);
      problems.push(...wrong.map((each) => `${theme}: ${each}`));
      if (theme === "dark") await b.close();
    }
    assert.deepEqual(problems.splice(0), [], "it takes the theme");
  }],

  15: ["an account of type User, looking only: no invitation, no connect offer, no way to the connections", async () => {
    // OA_STATE is that account's here (p9). Nothing is asked and nothing is pressed that changes something.
    const b = await openBrowser({ live: "agent", config: REAL });
    opened = b;
    const invitation = b.page.locator("oa-layer .card", { hasText: "is not in this chat yet" });
    const wrong = [];
    for (const path of ["/app", "/app/ai", "/app/widgets"]) {
      await b.open(path);
      const until20 = Date.now() + 20000 / 3;
      while (Date.now() < until20) {
        if (await invitation.count()) { wrong.push(`an invitation on ${path}`); break; }
        await pause(250);
      }
    }
    await b.open("/app");
    const { places, denied } = await b.page.evaluate(async () => {
      const { read } = await import("/our-agent/lead/read.js");
      const { open } = await import("/our-agent/core/router.js");
      const { data, ...rest } = await read({ detail: "summary" }, {});
      const denied = await open({ page: "connections" }, {}).then(() => "it opened", (error) => error.code);
      return { places: (data ?? rest).places, denied };
    });
    assert.ok(places?.length, "read names places");
    if (places.includes("@sidebar.connections")) wrong.push("places[] holds @sidebar.connections");
    if (denied !== "not_found") wrong.push(`open connections: ${denied}`);
    await boxTo(b, "pill").catch(() => {});
    await pill(b).hover();
    await pause(700);
    const label = await pill(b).locator(".pill-main").getAttribute("aria-label");
    if (!/Open the chat/.test(label ?? "")) wrong.push(`the pill says "${label}"`);
    await b.shot("join-15-pill");
    await pill(b).locator(".pill-main").click({ button: "right" });
    const items = await inOurs(b, "low").or(inOurs(b, "high")).locator("[role=menuitem]").allInnerTexts();
    if (!items.length) wrong.push("the pill has no menu");
    if (items.some((each) => /connect/i.test(each))) wrong.push(`the menu offers ${items.join(", ")}`);
    assert.deepEqual(wrong, []);
  }],

  16: ["a burst of the real model after a tool call: seen at once, whole within 1.2 s, never twice, never gone, no jump",
    () => burst({ agent: REAL, question: LARGEST })],
  "16b": ["the same with a chart and a table above it: no place stands empty for long",
    () => burst({ agent: REAL, question: `${LARGEST} Draw their prices over that month as a chart, and show the five as a table.` })],
  "16c": ["the same with the scripted model", () => burst({ agent: SCRIPTED, question: LARGEST, script: "burst" })],

  17: ["a reload behind a closed message: the rest comes once, while the run goes on",
    () => behindClosed({ seconds: 20, row: { eventType: "INFO", message: "Reading 4 widgets", group: "reasoning" } })],
  "17b": ["the same when the run ends while the page is away",
    () => behindClosed({ seconds: 6, row: { eventType: "INFO", message: "", hidden: true }, away: 7000 })],

  "5b": ["a question that fails ends as failed on the page too, and the chat says why", async () => {
    const b = await begin();
    await plays("fails", null);
    const text = await say(b, "Will this work?", { how: "failed", ms: 15000 });
    assert.equal((await lastRun(b)).state, "failed");
    assert.match(text, /The model is overloaded right now/);
  }],
};

checks["16r"] = ["check 16 once more on the record of its last run, without a browser", async () => {
  judge(JSON.parse(await fs.readFile(new URL("record-16.json", FIXTURES), "utf8")));
}];

const n = process.argv[2];
if (!checks[n]) {
  console.log(Object.entries(checks).map(([key, [name]]) => `${key}  ${name}`).join("\n"));
  process.exit(2);
}
const [name, run] = checks[n];
const start = Date.now();
let problem = null;
try {
  await run();
  if (opened) assert.deepEqual(opened.errors, [], "no error of our files");
} catch (error) {
  problem = error;
}
await opened?.shot(`join-${n}`).catch(() => {});
await opened?.close().catch(() => {});
console.log(`${problem ? "FAIL" : "PASS"} ${n} ${name} (${((Date.now() - start) / 1000).toFixed(1)} s)`);
if (problem) console.log(`     ${String(problem.stack ?? problem).split("\n").slice(0, 14).join("\n     ")}`);
process.exit(problem ? 1 : 0);
