// Package live: the answer while it is written. node tests/page/live.test.mjs [number …]
// One line per check. Uses the shared copy of FINOS Workspace, a signed-in test account (OA_STATE)
// and the fake agent of harness/agent.mjs. Creates chats and nothing else.
//
// What the user sees is measured in the page: every frame, and the task in which our message gives
// its place to theirs. Checks of one window run one after the other in it; windows run side by side.

import assert from "node:assert/strict";
import fs from "node:fs/promises";
import { watchChanges } from "./fixtures/join/change.mjs";
import { openBrowser } from "./harness/browser.mjs";
import { watchBusyTime } from "./harness/time.mjs";
import { firstDashboard, newChat, pause, until } from "./harness/steps.mjs";

const fixture = async (name, folder = "live") =>
  JSON.parse(await fs.readFile(new URL(`./fixtures/${folder}/${name}.json`, import.meta.url), "utf8"));
const [simple, steps, rich, long] = await Promise.all(["simple", "steps", "rich", "long"].map((name) => fixture(name)));
/** Two answers as the real model gave them. */
const real = await fixture("answers", "join");

/** The window of each group of checks: options of openBrowser(). */
const WINDOWS = {
  desk: { theme: "dark" },
  light: { theme: "light" },
  phone: { theme: "dark", viewport: { width: 390, height: 800 } },
  reload: {
    theme: "dark",
    files: {
      "box/index.js": (text) =>
        `if (sessionStorage.getItem("oaSlowBox")) await new Promise((go) => setTimeout(go, 2500));\n${text}`,
    },
  },
  broken: {
    theme: "dark",
    files: {
      "core/selectors.js": (text) => {
        const name = `"chat.group": '#message-box [id^="group-"]'`;
        assert.ok(text.includes(name), `core/selectors.js holds ${name}`);
        return text.replace(name, '"chat.group": "#gone"');
      },
    },
  },
};

// ---- playing an answer

/** Resolves when all that has come is shown and has stood still for eight frames. */
const rests = (b) => b.page.evaluate(() => new Promise((done) => {
  const start = performance.now();
  let last = "";
  let same = 0;
  const look = () => {
    const box = document.querySelector("#message-box");
    const prose = box?.querySelector("[data-oa-answer] [data-part=prose]");
    const now = `${prose?.textContent.length} ${prose?.getBoundingClientRect().y} ${box?.scrollTop}`;
    same = now === last ? same + 1 : 0;
    last = now;
    if (same >= 8 || performance.now() - start > 10000) done();
    else requestAnimationFrame(look);
  };
  look();
}));

/** Plays a fixture: its texts in pieces of `size` signs, one every `every` ms. An event { wait } holds the
    rest back, for so many ms or until its function is done. `calm`, a window: before each moment in which
    their app draws, all in it has come to rest. */
const plays = ({ events }, { size = 24, every = 45, calm = null } = {}) => async (turn) => {
  let said = "";
  const rest = async () => {
    if (!calm) return;
    const word = said.match(/[\p{L}\p{N}]+/gu).at(-1);
    await until(async () => (await shownText(calm)).includes(word), 15000, `the word "${word}"`);
    await rests(calm);
  };
  await turn.wait(100);
  for (const [i, event] of events.entries()) {
    if (event.say) {
      said = event.say;
      for (const piece of event.say.match(new RegExp(`[\\s\\S]{1,${size}}`, "g"))) {
        turn.say(piece);
        await turn.wait(every);
      }
      if (events[i + 1]?.step) await rest();
    } else if (event.wait) {
      await (typeof event.wait === "function" ? event.wait() : turn.wait(event.wait));
    } else if (event.step) {
      turn.step(event.step);
      await turn.wait(150);
    } else {
      turn.send(event.event, event.data);
      await turn.wait(every);
    }
  }
  await rest();
};

/** Notes what is seen from now on: every frame, and each change from our message to theirs. */
const record = async (b) => {
  await b.page.evaluate(watchChanges);
  await b.page.evaluate(() => {
    const box = () => document.querySelector("#message-box");
    const texts = () => [...(box()?.querySelectorAll('[id^="group-"] ._message-content .prose') ?? [])];
    const rect = (el) => { const { x, y, width, height } = el.getBoundingClientRect(); return { x, y, width, height }; };
    /** What a person can read, without what is meant to look like code. */
    const words = (el) => {
      const copy = el.cloneNode(true);
      for (const code of copy.querySelectorAll("pre, code")) code.replaceWith("code");
      for (const block of copy.querySelectorAll("p, div, li, tr, td, th, h1, h2, h3")) block.append("\n");
      return copy.textContent;
    };
    window.oaSeen?.stop();
    let on = true;
    const seen = (window.oaSeen = { frames: [], before: texts().length, stop() { on = false; } });
    const frame = (time) => {
      if (!on) return;
      const list = box();
      const ours = list?.querySelector("[data-oa-answer]");
      const prose = ours?.querySelector("[data-part=prose]");
      const theirs = texts().slice(seen.before);
      seen.frames.push({
        time, at: performance.now(),
        ours: ours ? { text: words(prose), ...rect(prose) } : null,
        theirs: theirs.length,
        last: theirs.length ? { ...rect(theirs.at(-1)) } : null,
        top: list?.scrollTop ?? null,
        gap: list ? list.scrollHeight - list.clientHeight - list.scrollTop : null,
        hidden: [...(CSS.highlights.get("oa-live-rest") ?? [])].reduce((sum, range) => sum + range.toString().length, 0),
        button: Boolean(document.querySelector('[aria-label="Scroll to latest message"]')),
        dots: [...document.querySelectorAll("#message-box .loading-ellipsis")].some((dots) => dots.getClientRects().length),
      });
      requestAnimationFrame(frame);
    };
    requestAnimationFrame(frame);
  });
};
const seen = (b) => b.page.evaluate(() => ({ frames: window.oaSeen.frames, changes: window.oaChanges, jumps: window.oaJumps }));
/** What a change is off by when nothing is: see fixtures/join/change.mjs. */
const exact = { x: 0, width: 0, group: 0, moved: 0, blocks: [], text: true, name: true };
const inShort = ({ at, seen: drawn, ...change }) => change;
/** Each of the changes is exact in place, size, blocks and words. */
function assertExact({ frames, changes }, count = 1) {
  const around = changes.map(({ at }) => frames.filter((frame) => Math.abs(frame.at - at) < 90)
    .map((frame) => `${Math.round(frame.at - at)} ms: y ${(frame.ours ?? frame.last)?.y.toFixed(1)}, top ${frame.top.toFixed(1)}, gap ${frame.gap.toFixed(1)}`));
  assert.deepEqual(changes.map(inShort), Array(count).fill(exact), `the change is not exact; around it: ${JSON.stringify(around)}`);
}

const shownText = (b) => b.page.evaluate(() =>
  document.querySelector("#message-box [data-oa-answer] [data-part=prose]")?.textContent ?? "");
const grownTo = (b, length) => until(async () => {
  const now = (await shownText(b)).length;
  if (now < length && await b.page.evaluate(() => document.documentElement.dataset.oaRun !== "running" && !document.querySelector("[data-oa-answer]"))) {
    throw new Error(`the answer ended before its live text had ${length} signs`);
  }
  return now >= length;
}, 25000, `${length} signs of live text`);
const over = (b) => b.page.locator("html:is([data-oa-run=done], [data-oa-run=stopped], [data-oa-run=failed])").waitFor();
const running = (b) => b.page.locator("html[data-oa-run=running]").waitFor();

/** Asks in a new chat, and notes what is seen until a second after the end. During the answer
    `meanwhile` runs. What is seen of the text already never jumps, unless less motion is asked for (`jumps`).
    Returns { frames, changes }. */
async function answer(b, play, { question = "How did my week go?", meanwhile, chat = true, jumps = false } = {}) {
  if (chat) await newChat(b);
  b.agent.play = play;
  await record(b);
  await b.ask(question);
  await running(b);
  await meanwhile?.();
  await over(b);
  await pause(1000);
  const left = await b.page.evaluate(() => [
    document.querySelectorAll("[data-oa-answer]").length,
    document.documentElement.hasAttribute("data-oa-live"),
    CSS.highlights.has("oa-live-rest"),
  ]);
  assert.deepEqual(left, [0, false, false], "a second after the end nothing of ours is left");
  const all = await seen(b);
  if (!jumps) assert.deepEqual(all.jumps, [], "no block that is seen already jumps");
  return all;
}

/** From the first frame with our text on, each frame holds the text once: ours, or as many of theirs
    as were drawn. `apart`: between two messages their list may hold only step rows. */
function assertOneText(frames) {
  const first = frames.findIndex(({ ours }) => ours);
  assert.ok(first >= 0, "the live text was seen");
  const none = frames.slice(first).filter(({ ours, theirs }) => !ours && !theirs);
  assert.equal(none.length, 0, "no frame without any text");
  let drawn = 0;
  for (const { ours, theirs } of frames.slice(first)) {
    assert.ok(theirs - drawn <= 1, "their messages come one by one");
    if (theirs > drawn) assert.ok(!ours || ours.text.length < 400 || theirs === drawn, "ours is gone when theirs is there");
    drawn = theirs;
  }
}

const mostSteps = (frames) => {
  const lengths = frames.filter(({ ours }) => ours).map(({ ours }) => ours.text.length);
  return lengths.filter((length, i) => length !== lengths[i - 1]).length;
};

/** Signs of markdown that no reader must see, unless the finished text holds them. */
const RAW = [/\*\*/, /`/, /\|[^\n]*\|/, /<\/?(?:citation|artifact)/, /^\s*#{1,6}\s/m, /\]\(/, /^\s*(?:[-*]|\d+\.)\s/m, /-{3,}/];

/** Moves their router as a click in the sidebar does. */
const go = (b, address) => b.page.evaluate((to) => {
  const idx = (window.history.state?.idx ?? 0) + 1;
  window.history.pushState({ usr: null, key: `t${idx}`, idx }, "", to);
  window.dispatchEvent(new PopStateEvent("popstate", { state: window.history.state }));
}, address);
const event = (b, name) => b.page.evaluate((type) => window.dispatchEvent(new CustomEvent(type)), name);

/** Runs in the page: waits frame by frame until their list is there and then for our text in it. */
const waitForText = () => {
  window.oaBack = new Promise((done) => {
    const start = performance.now();
    let list = null;
    const look = () => {
      const now = performance.now();
      if (list === null && document.querySelector('#message-box [id^="group-"]')) list = now;
      const text = document.querySelector("#message-box [data-oa-answer] [data-part=prose]")?.textContent;
      if (list !== null && text) return done({ ms: window.oaElapsed?.(list, now).ms ?? now - list, length: text.length });
      if ((window.oaElapsed?.(start, now).ms ?? now - start) > 30000) return done({ ms: Infinity, length: 0 });
      requestAnimationFrame(look);
    };
    look();
  });
};
/** From the first moment of the page: when the kept text was first and last seen. */
const watchText = () => {
  const seen = (window.oaText = { first: null, last: null });
  const look = () => {
    if (document.querySelector("[data-oa-answer]")) {
      seen.last = performance.now();
      seen.first ??= seen.last;
    }
    requestAnimationFrame(look);
  };
  look();
};
/** How long our text stayed after the server's first answer to a hello had come: { ms, busy }, or null while it is
    there. `busy` is the part of that time in which their app's code ran and nothing of ours could; `ms` is the rest. */
const stayed = (b) => b.page.evaluate(() => {
  const { first, last } = window.oaText;
  if (first === null || document.querySelector("[data-oa-answer]")) return null;
  return window.oaSinceHello(first, last) ?? null;
});

/** How long after their list our text was in it: { ms, length }. */
const comesBack = async (b) => {
  await b.page.evaluate(waitForText);
  return b.page.evaluate(() => window.oaBack);
};

const stopButton = (b) => b.page.locator('#send-copilot-message[aria-label="Stop response"]');
const stops = (b) => b.agent.of("event").filter(({ name }) => name === "stop").length;

// ---- what the desk and the phone both do

async function growsAndChanges(b) {
  const { frames, changes } = await answer(b, plays(simple, { calm: b }));
  assertOneText(frames);
  assertExact({ frames, changes });
  assert.ok(mostSteps(frames) >= 8, `the text grew in ${mostSteps(frames)} steps`);
  const first = frames.findIndex(({ ours }) => ours);
  const change = frames.findIndex(({ at }) => at >= changes[0].at);
  assert.ok(!frames.slice(first, change + 1).some(({ dots }) => dots), "their dots are away while ours are there");
  assert.match(frames[change - 1].ours.text, /the Positions tab\.\s*$/, "all of the text is seen before the change");
  const y = frames.slice(change - 5, change + 20).map((frame) => (frame.ours ?? frame.last).y);
  assert.ok(Math.max(...y) - Math.min(...y) < 0.01, "the text stands still over the change");
  return { frames, changes };
}

async function stopsInTheMiddle(b, shot) {
  const before = stops(b);
  let ours = null;
  const { frames } = await answer(b, plays(long, { size: 60, every: 60 }), {
    async meanwhile() {
      await grownTo(b, 500);
      ours = (await seen(b)).frames.at(-1).ours;
      await stopButton(b).click();
      await b.page.getByText("Request cancelled before completion").last().waitFor();
      await shot?.();
    },
  });
  assertOneText(frames);
  const last = frames.at(-1);
  assert.equal(last.theirs, 1, "their message is there, once");
  assert.ok(Math.abs(last.last.x - ours.x) < 0.01 && Math.abs(last.last.width - ours.width) < 0.01, "it stands where ours was");
  await until(() => stops(b) > before, 5000, "the stop");
  assert.equal(stops(b), before + 1, "one stop is posted");
}

// ---- the checks

/** The glide goes at most 3 px per ms, and a frame counts as 17 ms at most: see page/live/follow.js. */
const LONGEST_STEP = 52;
/** The longest way that the list goes from one frame to the next. */
const largestLeap = (frames) => Math.max(...frames.slice(1).map((frame, i) => Math.abs(frame.top - frames[i].top)));

const checks = [
  { n: 24, window: "desk", name: "a cut leaves one warning under the partial answer in its own chat until the next question", async run({ b }) {
    const { page } = b;
    const words = "The answer broke off here. Ask again.";
    const list = page.locator("#message-box");
    const note = list.getByRole("status").filter({ hasText: words });
    const partial = "The first two positions gained.";
    const warning = async () => {
      await note.waitFor({ timeout: 4000 });
      assert.deepEqual(await note.evaluate((el) => [
        el.textContent, el.previousElementSibling.querySelector("._message-content .prose")?.textContent,
        el.getBoundingClientRect().top >= el.previousElementSibling.getBoundingClientRect().bottom,
      ]), [words, partial, true]);
      assert.equal((await list.innerText()).split(partial).length, 2, "their text once");
      assert.equal(await list.locator("[data-oa-answer]").count(), 0);
    };
    const cut = async (turn) => {
      turn.state("run", { state: "running" });
      turn.step("Reading the positions");
      turn.say(partial);
      await turn.wait(700);
      turn.cut();
    };
    await newChat(b);
    b.agent.play = cut;
    await b.ask("Which gained?");
    await warning();
    await event(b, "collapseCopilot");
    await pause(400);
    await event(b, "expandCopilotIfHidden");
    await warning();
    const id = b.agent.questions.at(-1).chat;
    await newChat(b);
    assert.doesNotMatch(await list.innerText(), /broke off/);
    await page.getByLabel(/^Select chat/).first().click();
    await page.locator(`[data-chat-uuid="${id}"]`).click();
    await warning();
    await b.reload();
    await warning();

    b.agent.play = async (turn) => {
      turn.state("run", { state: "running" });
      turn.say("All four gained.");
      await turn.wait(700);
    };
    await b.ask("And the rest?");
    await running(b);
    assert.doesNotMatch(await list.innerText(), /broke off/);
    await over(b);
    await list.getByText("All four gained.").waitFor();
    assert.doesNotMatch(await list.innerText(), /broke off/);

    await answer(b, cut, { async meanwhile() { await event(b, "collapseCopilot"); } });
    await event(b, "expandCopilotIfHidden");
    await warning();
    await answer(b, async (turn) => {
      turn.state("run", { state: "running" });
      turn.cut();
      await turn.wait(400);
    });
    assert.match(await list.innerText(), /ended its reply without an answer|An error has occurred/);
    assert.doesNotMatch(await list.innerText(), /broke off/);
  } },

  { n: 25, window: "desk", name: "the last word stays in place at the change and follow-ups glide in gently", async run({ b, report }) {
    const suggestions = ["Why did rates move?", "What happened to equities?", "Show the largest positions.",
      "How much did cash earn?", "And the week before?"];
    const play = async (turn) => {
      await plays({ events: [{ say: long.events[0].say.slice(0, 2300).split("\n\n").slice(0, -1).join("\n\n") }] },
        { calm: b, size: 5000, every: 0 })(turn);
      turn.send("copilotPromptSuggestions", { suggestions });
    };
    const { frames, changes } = await answer(b, play);
    assertExact({ frames, changes });
    await until(async () => (await seen(b)).frames.at(-1).gap <= 1, 5000, "the glide to the follow-ups");
    const all = (await seen(b)).frames;
    const tail = all.slice(all.findLastIndex(({ ours }) => ours));
    assert.ok(tail[0].ours && tail[0].gap <= 1, "the words stood at the end before the change");
    const steps = tail.slice(1).map((frame, i) => frame.top - tail[i].top).filter((px) => px);
    const way = tail.at(-1).top - tail[0].top;
    const elapsed = tail.find(({ top }) => top === tail.at(-1).top).time - tail[0].time;
    report(`${way} px in ${Math.round(elapsed)} ms, steps ${steps.join(",")}`);
    assert.ok(way > 140 && elapsed >= way / 0.3 - 17, "the whole way at reading speed");
    assert.ok(steps.every((px) => px > 0 && px <= 5), "at most five pixels per frame");
    assert.ok(steps[0] < 5 && steps.at(-1) < 5, "a gentle start and finish");
    assert.ok(tail.at(-1).gap <= 1, "at the end");
  } },

  { n: 26, window: "desk", name: "chips, markers, rows, quotes and code appear with their first words", async run({ b, report }) {
    const { page } = b;
    const rowAnimation = await page.evaluate(() => {
      const sample = document.createElement("div");
      sample.dataset.oaAnswer = "";
      sample.innerHTML = "<table><thead><tr><th>Head</th></tr></thead><tbody><tr><td>First</td></tr></tbody></table>";
      document.body.append(sample);
      const names = [...sample.querySelectorAll("tr")].map((row) => getComputedStyle(row).animationName);
      sample.remove();
      return names;
    });
    assert.deepEqual(rowAnimation, ["none", "none"], "table words appear with their head and stripe");
    await newChat(b);
    await page.evaluate(() => {
      const film = window.oaMarks = { empty: [], seen: [], hidden: [], recording: true };
      function look() {
        if (!film.recording) return;
        const prose = document.querySelector("#message-box ._message-content .prose");
        if (prose) {
          const rest = [...(CSS.highlights.get("oa-live-rest") ?? [])][0];
          const shown = prose.textContent.length - (rest?.toString().length ?? 0);
          for (const el of prose.querySelectorAll("a[data-state],li,tr,table,blockquote,pre")) {
            // Folded rows retain their text only to size columns, so they are not yet shown.
            if (el.closest("[data-oa-folded]")) continue;
            const start = document.createRange();
            start.selectNodeContents(prose);
            start.setEndBefore(el);
            const at = start.toString().length + el.textContent.search(/\S/);
            const mark = el.tagName;
            const visible = getComputedStyle(el).visibility === "visible";
            if (at >= shown && visible) film.empty.push([mark, el.textContent.slice(0, 20), at, shown]);
            if (at < shown && !visible) film.empty.push(["late", mark, at, shown]);
            (visible ? film.seen : film.hidden).push(mark);
            if (mark === "TABLE" && at >= shown && getComputedStyle(el.parentElement.parentElement).visibility === "visible") {
              film.empty.push(["table frame", at, shown]);
            }
          }
        }
        requestAnimationFrame(look);
      }
      look();
    });
    const play = async (turn) => {
      await turn.wait(160);
      const text = rich.events[0].say;
      const nextRow = text.indexOf("| Alder Capital");
      turn.say("Here is what we found. ".repeat(6) + "\n\n" + text.slice(0, nextRow));
      await turn.wait(1200);
      turn.say(text.slice(nextRow));
      turn.send(rich.events[1].event, rich.events[1].data);
      turn.say("\n\nThe figures are rounded.");
    };
    const result = await answer(b, play, { chat: false, async meanwhile() {
      await page.locator("#message-box .prose table").waitFor();
      await b.shot("s13-live-table");
    } });
    const marks = await page.evaluate(() => { window.oaMarks.recording = false; return window.oaMarks; });
    report(`hidden then seen: ${[...new Set(marks.hidden)]}`);
    assert.deepEqual(marks.empty.slice(0, 4), [], "no decoration before the words or words without their decoration");
    for (const tag of ["A", "LI", "TR", "BLOCKQUOTE", "PRE"]) {
      assert.ok(marks.hidden.includes(tag) && marks.seen.includes(tag), tag);
    }
    assert.ok(marks.seen.includes("TABLE"), "the table appeared with its head");
    assertExact(result);
  } },

  { n: 27, window: "desk", name: "every visible table cell keeps its place across growth and the handoff", async run({ b, report }) {
    await newChat(b);
    await b.page.evaluate(() => {
      const rows = window.oaRows = [];
      function look() {
        if (window.oaRows !== rows) return;
        const table = document.querySelector("#message-box .prose table");
        if (table) {
          const cells = [...table.querySelectorAll("th,td")].filter((el) => getComputedStyle(el).visibility === "visible");
          rows.push({ ours: Boolean(table.closest("[data-oa-answer]")), cells: cells.map((cell) => {
            const range = document.createRange();
            range.selectNodeContents(cell);
            return range.getBoundingClientRect().x;
          }) });
        }
        requestAnimationFrame(look);
      }
      look();
    });
    const table = [
      "| Limit | Applies to | Current | Maximum |", "|---|---|---:|---:|",
      "| Largest long position | MSFT | 8.60 | 8.00 |",
      "| Largest short position | BA | 4.70 | 5.00 |",
      "| Net exposure to one sector | Information Technology | 31.10 | 30.00 |",
      "| Net exposure | Whole fund | 55.75 | 60.00 |",
    ].join("\n");
    const film = await answer(b, plays({ events: [{ say: "Limits for today.\n\n" + table + "\n\nThat is all." }] },
      { size: 5000, every: 0, calm: b }), { chat: false });
    const rows = await b.page.evaluate(() => { const film = window.oaRows; window.oaRows = null; return film; });
    const end = rows.at(-1);
    assert.ok(!end.ours && end.cells.length === 20);
    const early = rows.filter(({ ours, cells }) => ours && cells.length && cells.length < end.cells.length);
    assert.ok(early.length, "some rows stood before the last one");
    const shift = Math.max(...rows.flatMap(({ cells }) => cells.map((x, i) => Math.abs(x - end.cells[i]))));
    report(`largest sideways move ${shift} px`);
    assert.ok(shift <= 1, `a cell moved ${shift} px`);
    assertExact(film);
  } },

  { n: 28, window: "desk", name: "sending from higher in the chat brings the question and growing answer into view", async run({ b }) {
    const say = long.events[0].say.slice(0, 2200);
    await answer(b, plays({ events: [{ say }] }, { calm: b, size: 5000, every: 0 }));
    const box = b.page.locator("#message-box");
    await box.evaluate((el) => { el.scrollTop = 0; });
    await pause(200);
    assert.ok(await box.evaluate((el) => el.scrollHeight - el.clientHeight - el.scrollTop > 200), "well above the end");
    const question = "Which one moved most?";
    const frames = await answer(b, async (turn) => {
      await turn.wait(500);
      await plays({ events: [{ say }] }, { size: 90, every: 80, calm: b })(turn);
    }, { chat: false, question, async meanwhile() {
      const visible = await box.evaluate((el) => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => {
        const last = [...el.querySelectorAll(".ml-auto.rounded")].at(-1);
        const q = last.getBoundingClientRect();
        const view = el.getBoundingClientRect();
        done([last.textContent.trim(), q.top >= view.top && q.bottom <= view.bottom]);
      }))));
      assert.deepEqual(visible, [question, true], "the question is in view before the answer");
    } });
    const writing = frames.frames.filter(({ ours }) => ours?.text);
    assert.ok(writing.at(-1).top > writing[0].top + 200, "the list followed the answer");
    assert.ok(frames.frames.at(-1).gap <= 1, "at the new end");
    assertExact(frames);
  } },

  { n: 1, window: "desk", name: "one answer grows and carries their buttons; the change is exact", async run({ b, report }) {
    await growsAndChanges(b);
    // The last words come together with the end: the size is still the same, and they flow in. What the
    // user has selected meanwhile stays selected.
    const [{ say }] = simple.events;
    let select;
    const selected = new Promise((done) => { select = done; });
    const events = [{ say: say.slice(0, 240) }, { wait: () => selected }, { say: say.slice(240) }];
    const { frames, changes } = await answer(b, plays({ events }, { size: 120, every: 0 }), {
      async meanwhile() {
        await grownTo(b, 130);
        await b.page.evaluate(() => {
          const [first, second] = document.querySelectorAll("[data-oa-answer] li strong");
          document.getSelection().setBaseAndExtent(first.firstChild, 2, (second ?? first).firstChild, 4);
        });
        select();
      },
    });
    assert.match(await b.page.evaluate(() => document.getSelection().toString()), /^tes/);
    assert.ok(await b.page.evaluate(() => Boolean(document.getSelection().anchorNode.parentElement.closest('[id^="group-"]'))));
    assertOneText(frames);
    // Also when the end comes with the last words, and the list has yet to glide to them.
    assertExact({ frames, changes });
    report(`change: ${JSON.stringify(inShort(changes[0]))}`);
  } },

  { n: 2, window: "desk", name: "step rows before and between: two exact changes", async run({ b, report }) {
    const { frames, changes } = await answer(b, plays(steps, { size: 60, calm: b }), { question: "And in detail?" });
    assertExact({ frames, changes }, 2);
    assert.equal(frames.at(-1).theirs, 2);
    const leap = largestLeap(frames);
    report(`largest step of the list within one frame: ${leap.toFixed(0)} px`);
    assert.ok(leap <= LONGEST_STEP, "the list glides, it does not jump");
  } },

  { n: 3, window: "desk", name: "table, code, quote, link, list, chips, artifacts: the text above stands still", async run({ b, report }) {
    const { frames, changes } = await answer(b, plays(rich, { size: 40, calm: b }), { question: "Show me the table" });
    assert.equal(changes.length, 1);
    const at = frames.findIndex((frame) => frame.at >= changes[0].at);
    const y = frames.slice(at - 6).map((frame) => (frame.ours ?? frame.last).y);
    const moved = Math.max(...y.slice(1).map((value, i) => Math.abs(value - y[i])));
    // The cards bring 150 and 300 px at once: the way there is long, and still a glide.
    const leap = largestLeap(frames);
    report(`change: ${JSON.stringify(inShort(changes[0]))}; largest move of the text in a frame: ${moved.toFixed(2)} px; `
      + `of the list on its way to the end: ${leap.toFixed(0)} px`);
    assert.ok(leap <= LONGEST_STEP, "the list glides to the cards, it does not jump");
    assert.ok(!frames.some(({ button }) => button), "their button \"Scroll to latest message\" does not flash up");
    assert.ok(moved <= 1, `the text above moved by ${moved} px in one frame`);
    assertExact({ frames, changes });
  } },

  { n: 4, window: "desk", name: "three signs at a time: no raw markdown in any frame", async run({ b }) {
    for (const [name, what] of Object.entries({ simple, rich })) {
      const { frames } = await answer(b, plays(what, { size: 3, every: 12, calm: b }), { question: `Slowly: ${name}` });
      const texts = [...new Set(frames.filter(({ ours }) => ours).map(({ ours }) => ours.text))];
      assert.ok(texts.length > 15, `${texts.length} different frames`);
      for (const text of texts) {
        for (const sign of RAW) assert.doesNotMatch(text, sign, `raw signs in "${text.slice(-80)}"`);
      }
    }
  } },

  { n: 5, window: "desk", name: "their Stop in the middle", async run({ b }) { await stopsInTheMiddle(b); } },

  { n: 6, window: "desk", name: "away and back in the middle: closed, full screen, another page, an admin page, another chat", async run({ b, report }) {
    const { page } = b;
    const home = new URL(page.url());
    const address = home.pathname + home.search;
    const waits = {};
    const returns = async (name, leave, back) => {
      const before = (await shownText(b)).length;
      await leave();
      const [{ ms, length }] = await Promise.all([comesBack(b), back()]);
      waits[name] = Math.round(ms);
      assert.ok(ms <= 300, `${name}: the text was back ${ms} ms after the list`);
      assert.ok(length >= before, `${name}: ${length} signs, before it were ${before}`);
      assert.equal(await page.evaluate(() => document.querySelectorAll("[data-oa-answer]").length), 1);
    };
    const { changes, frames } = await answer(b, plays(long, { size: 24, every: 60, calm: b }), {
      question: "Everything, please",
      async meanwhile() {
        await grownTo(b, 200);
        await returns("closed", () => event(b, "collapseCopilot").then(() => pause(400)), () => event(b, "expandCopilotIfHidden"));
        await returns("full", () => page.keyboard.press("Control+u"), () => pause(300));
        await returns("docked", () => page.keyboard.press("Control+u"), () => pause(300));
        await returns("page", () => go(b, "/app/widgets").then(() => pause(500)), () => go(b, address));
        await returns("admin", async () => {
          await go(b, "/admin/users");
          await until(() => page.evaluate(() => !document.querySelector("#message-box")), 10000, "a page without the chat");
        }, () => go(b, address));
        await returns("chat", async () => {
          await newChat(b);
          await pause(500);
          assert.equal(await shownText(b), "", "nothing of ours in the new chat");
          await page.getByLabel(/^Select chat/).first().click();
        }, () => page.getByText("Generating").last().click());
      },
    });
    assertExact({ frames, changes: changes.slice(-1) });
    assert.equal(frames.at(-1).theirs, 1);
    report(`ms from the list to the text: ${JSON.stringify(waits)}`);
  } },

  { n: 7, window: "desk", name: "the user scrolls up: the list stays where it is", async run({ b }) {
    let top = null;
    const { frames, changes } = await answer(b, plays(long, { size: 60, every: 30, calm: b }), {
      question: "All of it",
      async meanwhile() {
        await grownTo(b, 3000);
        const { x, y } = await b.page.locator("#message-box").boundingBox();
        await b.page.mouse.move(x + 60, y + 200);
        await b.page.mouse.wheel(0, -200);
        await pause(300);
        top = await b.page.evaluate(() => { window.oaSeen.up = performance.now(); return document.querySelector("#message-box").scrollTop; });
      },
    });
    assert.ok(top > 0, "there was something to scroll");
    const up = await b.page.evaluate(() => window.oaSeen.up);
    const after = frames.filter(({ at }) => at > up);
    assert.ok(after.some(({ gap }) => gap > 210), "the answer went on below");
    assert.deepEqual([...new Set(after.map((frame) => frame.top))], [top]);
    assertExact({ frames, changes });
  } },

  { n: 8, window: "phone", name: "in their drawer on a phone: the change and Stop", async run({ b }) {
    await growsAndChanges(b);
    await stopsInTheMiddle(b);
  } },

  { n: 9, window: "reload", name: "a reload in the middle: the text is back at once and goes on, or goes", async run({ b, report }) {
    const question = "What moved?";
    // From the first moment of the new page on.
    await b.page.addInitScript(watchBusyTime);
    await b.page.addInitScript(waitForText);
    await b.page.addInitScript(watchText);
    const reloads = async (runs, play) => {
      await newChat(b);
      let first = null;
      b.agent.play = async (turn) => { first ??= turn; return plays(long, { size: 60, every: 60 })(turn); };
      b.agent.hello = async () => ({ ok: true, runs: [] });
      await b.ask(question);
      await running(b);
      await grownTo(b, 700);
      const before = await shownText(b);
      const asked = b.agent.questions.length;
      b.agent.play = play;
      b.agent.hello = async () => ({ ok: true, runs: runs(first) });
      await b.reload();
      const back = await b.page.evaluate(() => window.oaBack);
      assert.ok(back.ms <= 500, `the text was back ${back.ms} ms after the list`);
      assert.ok(back.length >= before.length * 0.9, `${back.length} of ${before.length} signs are back`);
      return { back, before, asked };
    };

    const listed = (first) => [{ run: first.run, chat: first.chat, question, state: "running", delivered: false }];
    const one = await reloads(listed, plays(long, { size: 200, every: 40, calm: b }));
    await record(b);
    await until(() => b.agent.questions.length > one.asked, 25000, "the run to be taken up again");
    await over(b);
    await pause(1000);
    const { frames, changes } = await seen(b);
    const lengths = frames.filter(({ ours }) => ours).map(({ ours }) => ours.text.length);
    const shorter = lengths.findIndex((length, i) => i > 0 && length < lengths[i - 1]);
    assert.equal(shorter, -1, `the text became shorter: ${lengths.slice(Math.max(0, shorter - 3), shorter + 3)} signs`);
    assertExact({ frames, changes });
    assert.equal(await b.page.evaluate(() => document.querySelectorAll("[data-oa-answer]").length), 0);

    // This time the parts that start before ours are slow.
    await b.page.evaluate(() => sessionStorage.setItem("oaSlowBox", "1"));
    const two = await reloads(() => [], plays(simple));
    await b.page.evaluate(() => sessionStorage.removeItem("oaSlowBox"));
    await until(async () => (await stayed(b)) !== null, 25000, "the text of a lost run to go");
    const { ms, busy } = await stayed(b);
    report(`ms from the list to the kept text: ${Math.round(one.back.ms)}, ${Math.round(two.back.ms)}; `
      + `from the answer to hello until the text of a lost run is gone: ${Math.round(ms)}, and ${Math.round(busy)} in which their app was busy`);
    assert.ok(ms <= 1000, `it stayed for ${ms} ms`);
    await until(() => b.page.evaluate(async () => (await import("/our-agent/core/state.js")).state.live_text), 25000, "the slow parts");
  } },

  // Closes the fake agent of its window, so it is the last there.
  { n: 18, window: "reload", name: "the connection breaks off: their error stands, our text goes", async run({ b }) {
    const { frames, changes } = await answer(b, plays(long, { size: 60, every: 60 }), {
      question: "Break off",
      async meanwhile() { await grownTo(b, 500); b.agent.close(); },
    });
    assert.equal(changes.length, 0);
    assert.equal(frames.at(-1).theirs, 0, "their app has dropped the text");
    assert.match(await b.page.evaluate(() => document.querySelector("#message-box").innerText), /error/i);
  } },

  { n: 10, window: "broken", name: "hello says live_text; with their messages not found it says no", async run({ b, whole }) {
    assert.equal((await whole()).agent.of("hello").at(-1).live_text, true);
    await newChat(b);
    b.agent.play = plays(simple);
    await b.page.evaluate(() => {
      window.oaMet = 0;
      new MutationObserver(() => { window.oaMet += document.querySelectorAll("[data-oa-answer]").length; })
        .observe(document.body, { childList: true, subtree: true });
    });
    await b.ask("Hello");
    await until(() => b.agent.of("hello").at(-1)?.live_text === false, 25000, "a hello that says no");
    await over(b);
    assert.equal(await b.page.evaluate(() => window.oaMet), 0, "nothing of ours enters their list");
  } },

  { n: 11, window: "desk", name: "nothing is left behind: no words, a stop before the first word", async run({ b }) {
    const { frames: none } = await answer(b, async (turn) => { turn.step("Looking"); await turn.wait(200); });
    assert.ok(!none.some(({ ours }) => ours), "without words there is no message of ours");
    const { frames: early } = await answer(b, async (turn) => { await turn.wait(6000); }, {
      question: "Stop at once",
      async meanwhile() { await stopButton(b).click(); },
    });
    assert.ok(!early.some(({ ours }) => ours));
  } },

  { n: 19, window: "light", name: "less motion: the text stands at once, nothing glides or blinks", async run({ b }) {
    await b.page.emulateMedia({ reducedMotion: "reduce" });
    let moving = null;
    const { frames, changes } = await answer(b, plays(steps, { size: 400, every: 300, calm: b }), {
      jumps: true,
      async meanwhile() {
        await grownTo(b, 200);
        moving = await b.page.evaluate(() => document.getAnimations()
          .filter((each) => each instanceof CSSAnimation && each.effect.target?.closest("[data-oa-answer]")).length);
      },
    });
    await b.page.emulateMedia({ reducedMotion: "no-preference" });
    assert.equal(moving, 0, "nothing in our message is animated");
    const lengths = new Set(frames.filter(({ ours }) => ours).map(({ ours }) => ours.text.length));
    assert.ok(lengths.size <= 8, `${lengths.size} different lengths for the few pieces that came`);
    assertExact({ frames, changes }, 2);
  } },

  { n: 12, window: "desk", name: "two chats answer at the same time, each in its own", async run({ b }) {
    const both = { left: "Left ", right: "Right " };
    const play = async (turn) => {
      const word = turn.messages.at(-1).content.includes("left") ? both.left : both.right;
      for (let i = 0; i < 70; i += 1) { turn.say(word); await turn.wait(90); }
    };
    b.agent.play = play;
    await newChat(b);
    await b.ask("Same, left");
    await running(b);
    await grownTo(b, 20);
    await newChat(b);
    await b.ask("Same, right");
    await until(async () => /Right/.test(await shownText(b)), 15000, "the second answer");
    assert.doesNotMatch(await shownText(b), /Left/);
    await b.page.getByLabel(/^Select chat/).first().click();
    await b.page.getByText("Generating").first().click();
    await until(async () => /^(Left ?)+$/.test(await shownText(b)), 5000, "the first answer in its chat");
    await until(() => b.page.evaluate(() => !document.querySelector("[data-oa-answer]")), 20000, "both ends");
    assert.match(await b.page.evaluate(() => document.querySelector("#message-box").innerText), /(Left ){69}Left/);
  } },

  // Not among the samples: SQL, which their app formats anew, and formulas, which it sets with a library.
  // With the CLI provider this is how an answer comes after a tool call.
  { n: 21, window: "desk", name: "a whole answer at once and the end with it: it flows in, without a leap", async run({ b, report }) {
    const { frames, changes } = await answer(b, plays(steps, { size: 5000, every: 0 }), { question: "All at once?" });
    // Ours may stand for no frame at all: theirs comes in the same moment.
    assert.ok(!frames.some(({ ours, theirs }) => ours?.text && theirs === 2), "never both");
    assertExact({ frames, changes }, 2);
    // Their last message, from its first frame on: what of it can be read.
    const last = frames.filter(({ theirs }) => theirs === 2);
    const hidden = last.map((frame) => frame.hidden);
    const flowing = hidden.findIndex((signs) => !signs);
    report(`hidden signs of the last message, frame by frame: ${hidden.slice(0, flowing + 1)}; all of it is seen after `
      + `${Math.round(last[flowing].at - last[0].at)} ms; largest step of the list: ${largestLeap(frames).toFixed(0)} px`);
    assert.ok(hidden[0] > 100 && flowing >= 8, "it flows in");
    assert.ok(hidden.slice(0, flowing).every((signs, i) => !i || signs < hidden[i - 1]), "more of it is seen on every frame");
    assert.ok(hidden.slice(flowing).every((signs) => !signs), "and then it stays");
    assert.ok(last[flowing].at - last[0].at < 1500, "in little time");
    assert.ok(largestLeap(frames) <= LONGEST_STEP, "the list glides, it does not jump");
  } },

  { n: 22, window: "desk", name: "two answers of the real model: cards in the text and before it, chips, the end while the list glides", async run({ b, report }) {
    const at = async (name, { events }, count, options) => {
      const { frames, changes } = await answer(b, plays({ events }, { size: 5000, every: 0, ...options }), { question: `Our largest positions, ${name}` });
      report(`${name}: ${changes.map(({ seen: drawn, moved, group, blocks }) => `${moved} px, height ${group} px${drawn ? "" : " (not drawn yet)"}${blocks.length ? `: ${blocks.join("; ")}` : ""}`).join(" | ")}`
        + `; largest step of the list: ${largestLeap(frames).toFixed(0)} px`);
      assertExact({ frames, changes }, count);
      assert.ok(largestLeap(frames) <= LONGEST_STEP, "the list glides, it does not jump");
    };
    await at("the cards within the text", real.within, 1);
    await at("each card before it", real.apart, 3);
    // The end of the stream comes while the list is on its way to words that have been drawn.
    const events = real.within.events.flatMap((event) => (event.say ? [event, { wait: 70 }] : [event]));
    await at("piece by piece", { events }, 1);
  } },

  { n: 23, window: "desk", name: "a growing text: what is seen of it glides to a new place, also when their message comes meanwhile", async run({ b, report }) {
    const cite = { event: "copilotCitationCollection", data: { citations: [
      { id: "c1", source_info: { type: "widget", uuid: "u-c1", widget_id: "positions", name: "Positions", origin: "Test", metadata: { input_args: {} } }, details: [] }] } };
    // In their chat the first paragraph has no margin when a second one comes, or one of 6 px; so has the second,
    // until its chip comes. A heading has more once something follows it.
    const texts = {
      "a chip late in a paragraph": [{ say: "The fund did well." }, cite, { say: "\n\nIts largest position fell by a little, and the two after it rose by as much." }, { wait: 400 }, cite, { wait: 400 }, { say: "\n\nThat is all of it." }],
      "one line, then more": [{ say: "The fund did well this week, as it did in the one before." }, { wait: 400 }, { say: "\n\nIts largest position fell by a little." }, { wait: 400 }],
      "a heading first": [{ say: "## The week of the fund" }, { wait: 400 }, { say: "\n\nIt did well, as it did in the one before." }, { wait: 400 }],
      "a list first": [{ say: "- Its largest position fell\n- The two after it rose" }, { wait: 400 }, { say: "\n\nThat is all of it." }, { wait: 400 }],
    };
    for (const [name, events] of Object.entries(texts)) {
      const grown = await answer(b, plays({ events }, { size: 24, every: 30 }), { question: `It grows: ${name}` });
      assertExact(grown);
      // The last piece and the end at once, a frame after the words before them were drawn.
      const last = events.findLastIndex((event) => !event.wait);
      const ends = await answer(b, plays({ events: events.slice(0, last + 1) }, { size: 5000, every: 0 }), { question: `It ends at once: ${name}` });
      report(`${name}: ${ends.changes.map(({ moved, blocks }) => `${moved} px${blocks.length ? ` (${blocks.join("; ")})` : ""}`).join()} as their message comes`);
      assertExact(ends);
    }
  } },

  { n: 20, window: "desk", name: "the place kept for our own cards is as high as the plugin says", async run({ b }) {
    const folder = new URL("../../plugin/agent-kit/", import.meta.url);
    const newest = (await fs.readdir(folder)).filter((name) => /^\d+\.\d+\.\d+$/.test(name))
      .sort((one, two) => one.localeCompare(two, "en", { numeric: true })).at(-1);
    const { id, contributes } = JSON.parse(await fs.readFile(new URL(`${newest}/plugin.json`, folder), "utf8"));
    const rows = await b.page.evaluate(async () => (await import("/our-agent/live/parts.js")).CARD_ROWS);
    assert.deepEqual(rows, Object.fromEntries(contributes.widgets.map((widget) => [`${id}/${widget.id}`, widget.grid.h])));
  } },

  { n: 13, window: "desk", name: "every sample is read as their app has drawn it", async run({ b, report }) {
    const samples = await fixture("markup");
    const wrong = await b.page.evaluate(async (list) => {
      const { read } = await import("/our-agent/live/markdown.js");
      const { patch } = await import("/our-agent/live/render.js");
      const KEPT = ["href", "title", "start", "type", "checked", "style"];
      const shape = (el) => [...el.childNodes].map((child) => {
        if (child.nodeType === Node.TEXT_NODE) return child.data;
        if (child.nodeType !== Node.ELEMENT_NODE || child.matches("svg, button")) return "";
        // The colours in code come from a library their app loads; the live text has none.
        if (child.matches('span[class^="pl-"], code span')) return shape(child);
        const attributes = KEPT.filter((name) => child.hasAttribute(name)).map((name) => ` ${name}="${child.getAttribute(name)}"`);
        return `<${child.localName}${attributes.join("")}>${shape(child)}</${child.localName}>`;
      }).join("");
      return list.flatMap(({ text, html }) => {
        const [ours, theirs] = [document.createElement("div"), document.createElement("div")];
        patch(ours, [], read(text), new Map());
        theirs.innerHTML = html;
        return shape(ours) === shape(theirs) ? [] : [{ text, ours: shape(ours), theirs: shape(theirs) }];
      });
    }, samples);
    report(`${samples.length - wrong.length} of ${samples.length} samples`);
    assert.deepEqual(wrong, []);
  } },

  ...["dark", "light"].map((theme, i) => ({ n: 14 + i, window: theme === "dark" ? "desk" : "light", name: `pictures, ${theme}`, async run({ b }) {
    const shot = (name) => b.shot(`live-${name}-${theme}`);
    await answer(b, plays(simple, { calm: b }), { async meanwhile() { await grownTo(b, 150); await shot("mid"); } });
    await shot("end");
    await answer(b, plays(rich, { size: 40, calm: b }), {
      question: "Show me the table",
      async meanwhile() { await grownTo(b, 230); await shot("table"); },
    });
    await shot("table-end");
    await answer(b, plays(steps, { size: 60, every: 80 }), {
      question: "And in detail?",
      async meanwhile() {
        await grownTo(b, 300);
        await b.page.keyboard.press("Control+u");
        await pause(400);
        await shot("full");
        await b.page.keyboard.press("Control+u");
      },
    });
    await stopsInTheMiddle(b, () => shot("stop"));
  } })),

  { n: 16, window: "phone", name: "pictures on a phone", async run({ b }) {
    for (const theme of ["dark", "light"]) {
      await b.page.evaluate((now) => document.documentElement.classList.toggle("dark", now === "dark"), theme);
      await answer(b, plays(simple, { calm: b }), { async meanwhile() { await grownTo(b, 150); await b.shot(`live-phone-${theme}`); } });
    }
    await b.page.evaluate(() => document.documentElement.classList.add("dark"));
  } },

  { n: 17, window: "desk", name: "thirty frames over one change, side by side", async run({ b }) { await filmChange(b); } },
];

/** Films the chat as the browser draws it, and lays thirty frames around the change side by side. */
async function filmChange(b) {
  const cdp = await b.context.newCDPSession(b.page);
  const film = [];
  cdp.on("Page.screencastFrame", ({ data, metadata, sessionId }) => {
    film.push({ data, at: metadata.timestamp * 1000 });
    cdp.send("Page.screencastFrameAck", { sessionId }).catch(() => {});
  });
  const { changes } = await answer(b, plays(simple, { calm: b }), {
    async meanwhile() { await cdp.send("Page.startScreencast", { format: "jpeg", quality: 80, everyNthFrame: 1 }); },
  });
  await cdp.send("Page.stopScreencast");
  const origin = await b.page.evaluate(() => performance.timeOrigin);
  film.sort((one, two) => one.at - two.at);
  const at = film.findIndex((frame) => frame.at >= origin + changes[0].at);
  const chosen = film.slice(Math.max(0, at - 15), at + 15);
  assert.ok(at > 0 && chosen.length >= 20, `${chosen.length} frames around the change`);
  const { x, y, width } = await b.page.locator("#message-box").boundingBox();
  const sheet = await b.context.newPage();
  const [WIDE, HIGH] = [320, 230];
  const scale = WIDE / width;
  await sheet.setViewportSize({ width: 6 * (WIDE + 6) + 10, height: 900 });
  await sheet.setContent(`<body style="margin:8px;background:#888;display:grid;grid-template-columns:repeat(6,${WIDE}px);gap:6px;font:12px sans-serif">${
    chosen.map(({ data, at: time }, i) => `<figure style="margin:0"><figcaption>${i + 1}: ${Math.round(time - origin - changes[0].at)} ms</figcaption>
      <div style="width:${WIDE}px;height:${HIGH}px;overflow:hidden;position:relative"><img src="data:image/jpeg;base64,${data}"
        style="position:absolute;left:${-x * scale}px;top:${-(y + 30) * scale}px;width:${1500 * scale}px"></div></figure>`).join("")}</body>`);
  await sheet.waitForFunction(() => [...document.images].every((image) => image.complete));
  // The harness knows where pictures go; the sheet takes the place of the one it makes there.
  await sheet.screenshot({ path: await b.shot("live-change"), fullPage: true });
  await sheet.close();
}

// ---- running them

const results = [];
async function perform({ n, name, run }, shared) {
  const since = Date.now();
  let problem = null;
  const notes = [];
  shared.warnings.length = 0;
  try { await run({ ...shared, report: (note) => notes.push(note) }); } catch (error) { problem = error; }
  const errors = [...shared.b.errors.splice(0).map(({ text }) => text), ...shared.warnings];
  if (!problem && errors.length) problem = new Error(`in the console: ${JSON.stringify(errors.slice(0, 3))}`);
  results.push(!problem);
  console.log(`${problem ? "FAIL" : "PASS"} ${n} ${name} (${((Date.now() - since) / 1000).toFixed(1)} s)`);
  for (const note of notes) console.log(`     ${note}`);
  if (!problem) return;
  await shared.b.shot(`live-fail-${n}`).catch(() => {});
  console.log(`     ${String(problem.stack ?? problem).split("\n").slice(0, 16).join("\n     ")}`);
  const why = await shared.b.brokenBecause().catch(() => "");
  if (why) console.log(`     ${why}`);
}

/** A window on a dashboard, with an answered first question. */
async function openWindow(name) {
  const b = await openBrowser(WINDOWS[name]);
  const warnings = [];
  b.page.on("console", (message) => {
    if (/react/i.test(message.text()) && /warning|error/.test(message.type())) warnings.push(message.text().slice(0, 300));
  });
  if (name === "phone") {
    await b.open("/app");
    await event(b, "expandCopilotIfHidden");
  } else await firstDashboard(b);
  return { b, warnings };
}

async function through(name, list) {
  let shared = null;
  const others = [];
  /** A whole window beside one that is broken on purpose: it says hello before its first question. */
  const whole = async () => {
    const { b } = await openWindow("desk");
    others.push(b);
    b.agent.play = plays(simple);
    await newChat(b);
    await b.ask("Hello");
    await over(b);
    return b;
  };
  try {
    shared = { ...await openWindow(name), whole };
    for (const each of list) await perform(each, shared);
  } catch (error) {
    results.push(false);
    console.log(`FAIL the window "${name}" did not open: ${error.message.split("\n").slice(0, 5).join(" ")}`);
  } finally {
    for (const b of [...others, shared?.b].filter(Boolean)) await b.close().catch(() => {});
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
