// Package core: the spine. node tests/page/core.test.mjs [number …]   one line per check.
// Uses the shared copy of FINOS Workspace, a signed-in test account (OA_STATE) and the fake agent
// of harness/agent.mjs. Creates chats and nothing else.
// Loading their app is what takes the time, so the checks that ask questions share two windows and
// run one after the other in them, the first question of a fresh browser first and the reloads last.
// The checks that sign nobody in come first and run side by side.

import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import fs from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { PARTS, openBrowser } from "./harness/browser.mjs";
import { watchBusyTime } from "./harness/time.mjs";
import { firstDashboard, newChat, pause, until, widgetsLoaded } from "./harness/steps.mjs";

const results = [];
/** shares: the name of the window the check runs in; without one it opens its own. NOBODY: it signs nobody in. */
const check = (n, name, run, shares = null) => ({ n, name, run, shares });
const NOBODY = "nobody";

/** The windows that several checks share, one after the other. The part `live` tells `live_text` itself and
    puts the answer into the chat before their app does: a check of the core's own part in this runs without it. */
const SHARED = {
  bare: { without: ["live"] },
  whole: {},
};
const shared = new Map();
/** A shared window: { b, dashboard, hellos, events, answers }, on a dashboard. */
const sharedWindow = (name) => {
  if (!shared.has(name)) {
    shared.set(name, (async () => {
      // A question that waits for hello gives up after 600 ms, so a wait too many would look like a slow
      // machine. Here it does not give up: check 9 answers hello only when the question has come.
      const b = await openBrowser({
        ...SHARED[name], files: { "core/hello.js": change("const HOLD_MS = 600;", "const HOLD_MS = 60000;") },
      });
      const [hellos, events, answers] = ["hello", "event", "result"].map((type) => watchPosts(b, type));
      return { b, dashboard: await firstDashboard(b), hellos, events, answers };
    })());
  }
  return shared.get(name);
};

/** For `files`: the same text with one line changed, which must be there. */
const change = (now, then) => (text) => {
  assert.ok(text.includes(now), `the file holds "${now}"`);
  return text.replace(now, then);
};

/** The same for several lines. */
const changes = (...pairs) => (text) => pairs.reduce((now, [from, to]) => change(from, to)(now), text);

/** Every message of that type as it left the page: { chat, body }. The chat is in a header of theirs. */
function watchPosts(b, type) {
  const posts = [];
  b.page.on("request", (request) => {
    if (request.method() !== "POST" || !/\/custom-copilot\/[^/]+\/relay\?/.test(request.url())) return;
    const body = request.postDataJSON();
    if (body?.type === type) posts.push({ chat: request.headers()["x-trace-id"] ?? null, body });
  });
  return posts;
}

/** From now on time passes in this page only when the check lets it (`page.clock.runFor`), however slow the machine is. */
const stopClock = async ({ page }) => page.clock.pauseAt(await page.evaluate(() => Date.now()) + 1000);

/** What `where` answers: what hello says of the page, without the envelope and the page block. */
const about = ({ type, v, page, ...rest }) => rest;

/** Keeps every `answer` event in window.oaTold, with the chat's text at that moment. */
const listenToAnswers = (b) => b.page.evaluate(async () => {
  const { on } = await import("/our-agent/core/services.js");
  window.oaTold = [];
  window.oaStopListening?.();
  window.oaStopListening = on("answer", (told) => {
    window.oaTold.push({ ...told, shown: document.querySelector("#message-box")?.innerText ?? "" });
  });
});
const told = (b) => b.page.evaluate(() => window.oaTold);
/** Shows another chat of the account, by its id, the way a user does: in the list under the chat's title. */
const toChat = async (b, id) => {
  await b.page.locator("#ws-copilot-header button").first().click();
  await b.page.locator(`[data-chat-uuid="${id}"]`).click();
  await b.page.locator(`[data-chat-uuid="${id}"]`).waitFor({ state: "detached" });
};
const THEIR_STOP = '#send-copilot-message[aria-label="Stop response"]';
const inShort = (events) => events.map(({ kind, data }) =>
  [kind, data.why ?? data.delta ?? data.again ?? data.citations ?? data.artifact]);

const checks = [
  check(2, "hello comes before the first question, and names what is broken", async (keep) => {
    const greeting = async ({ b }) => {
      await newChat(b);
      await b.ask("Hello");
      await until(() => b.agent.questions.length && b.agent.of("hello").length, 30000, "a hello and a question");
      await b.page.locator("html[data-oa-run=done]").waitFor();
      return b.agent.of("hello")[0];
    };
    const gone = (text, name) => {
      const line = new RegExp(`("${name.replace(".", "\\.")}":) .+,`);
      assert.match(text, line, `selectors.js has "${name}"`);
      return text.replace(line, '$1 "#gone",');
    };
    const broken = keep(await openBrowser({
      ...SHARED.bare,
      files: { "core/selectors.js": (text) => ["chat.input", "chat.fullscreen", "chat.group"].reduce(gone, text) },
    }));
    const [bare] = await Promise.all([sharedWindow("bare"), firstDashboard(broken)]);
    // The page looks when it has come to rest, and once more before it calls a name missing. A question that
    // leaves before that gets a hello without the names, and one with them after it.
    const names = () => broken.page.evaluate(async () => (await import("/our-agent/core/selfcheck.js")).failedNames());
    await until(async () => {
      const known = await names();
      return ["chat.input", "chat.fullscreen"].every((name) => known.includes(name));
    }, 20000, "the names that are missing");
    // One after the other: their app takes two chats of one account that were made in the same millisecond for
    // one, and from then on it does not load for that account any more.
    const hello = await greeting(bare);
    const limping = await greeting({ b: broken });
    const { b } = bare;
    assert.ok(hello.at <= b.agent.questions[0].at, "hello first");
    assert.deepEqual(hello.selfcheck, { ok: true, failed: [] });
    assert.equal(hello.v, 1);
    assert.equal(hello.protocol, "1.0");
    assert.equal(hello.layout, "desktop");
    assert.deepEqual(hello.viewport, { w: 1500, h: 950, dpr: 1 });
    assert.equal(hello.page.name, "dashboard");
    assert.equal(hello.dropped, 0);
    assert.equal(hello.live_text, false);
    assert.equal(limping.selfcheck.ok, false);
    for (const name of ["chat.input", "chat.fullscreen"]) {
      assert.ok(limping.selfcheck.failed.includes(name), `the first hello names ${name}, which is not there`);
    }
    // The groups can be missed only where the chat shows a question: at the latest when this one is answered.
    await until(() => broken.agent.of("hello").at(-1).selfcheck.failed.length === 3, 20000, "a hello with all three names");
    assert.deepEqual(broken.agent.of("hello").at(-1).selfcheck.failed.sort(), ["chat.fullscreen", "chat.group", "chat.input"]);
  }, "bare"),

  check(1, "commands: open, where, unknown, wrong version, repeated id", async () => {
    const { b, dashboard, hellos } = await sharedWindow("whole");
    const got = [];
    b.agent.play = async (turn) => {
      turn.state("run", { state: "running", label: "Showing you around" });
      got.push(await turn.command("open", { page: "connections" }));
      got.push(await turn.command("open", { page: "dashboard", dashboard_id: dashboard.id, tab_id: dashboard.tab }));
      got.push(await turn.command("where", {}, { id: "c_where" }));
      got.push(await turn.command("open", { path: "https://example.com/app" }));
      got.push(await turn.command("open", { page: "dashboard", dashboard_id: dashboard.id, tab_id: "no-such-tab" }));
      got.push(await turn.command("fly", {}));
      turn.command("where", {}, { v: 2 });
      turn.command("where", {}, { id: "c_where" });
      await turn.wait(400);
      turn.say("Done.");
    };
    await newChat(b);
    await b.ask("Show me around");
    await until(() => got.length === 6, 45000, "six results");
    await b.page.locator("html[data-oa-run=done]").waitFor();
    const [connections, tab, where, elsewhere, noTab, unknown] = got;

    assert.equal(connections.error, undefined);
    assert.deepEqual(connections.data, { path: "/app/connections", name: "connections", changed: true });
    assert.deepEqual(connections.page, { path: "/app/connections", name: "connections", chat: "here" });
    assert.deepEqual([tab.error, tab.data?.changed], [undefined, true]);
    assert.deepEqual(where.page, {
      path: `/app/${dashboard.id}?tab=${dashboard.tab}`, name: "dashboard",
      dashboard_id: dashboard.id, tab_id: dashboard.tab, chat: "here",
    });
    assert.deepEqual(where.data, about(hellos.at(-1).body), "where says what hello says");
    for (const field of ["protocol", "layout", "live_text", "selfcheck"]) assert.ok(field in where.data, field);
    assert.equal(elsewhere.error.code, "bad_args");
    assert.equal(noTab.error.code, "not_found");
    assert.equal(unknown.error.code, "unknown_command");
    assert.equal(new URL(b.page.url()).pathname, `/app/${dashboard.id}`);

    const posted = b.agent.of("result");
    assert.equal(posted.length, 6, "the wrong version and the repeated id are not answered");
    for (const result of posted) {
      assert.equal(result.v, 1);
      assert.match(result.run, /^r_test/);
      assert.equal(typeof result.took_ms, "number");
      assert.equal("data" in result, result.ok);
    }
    const dropped = await b.page.evaluate(async () => (await import("/our-agent/core/commands.js")).dropped);
    assert.equal(dropped, 2);
  }, "whole"),

  check(3, "another agent's stream moves nothing and is counted", async (keep) => {
    const b = keep(await openBrowser({ config: { name: "49 Pilot", agent_base: "http://some-other-agent:6070" } }));
    await firstDashboard(b);
    b.agent.play = async (turn) => {
      turn.command("open", { page: "connections" });
      await turn.wait(700);
      turn.say("I tried.");
    };
    await newChat(b);
    await listenToAnswers(b);
    const before = b.page.url();
    await b.ask("Move me");
    await b.page.locator("#message-box", { hasText: "I tried." }).waitFor();
    assert.equal(b.page.url(), before);
    assert.equal(b.agent.messages.length, 0, "nothing is posted to an agent that is not ours");
    const dropped = await b.page.evaluate(async () => (await import("/our-agent/core/commands.js")).dropped);
    assert.equal(dropped, 1);
    assert.deepEqual(await told(b), [], "the parts hear nothing of another agent's answer");
  }),

  check(4, "their Stop button posts stop, once; ours ends an answer that the server does not end, also with the chat closed", async () => {
    const { b } = await sharedWindow("whole");
    b.agent.play = async (turn) => {
      turn.state("run", { state: "running", label: "Thinking" });
      turn.say("One moment");
      await turn.gone;
    };
    await newChat(b);
    await listenToAnswers(b);
    const before = b.agent.of("event").length;
    await b.ask("Think long");
    await b.page.waitForFunction(() => window.oaTold.some(({ kind }) => kind === "text"));
    await b.page.locator('#send-copilot-message[aria-label="Stop response"]').click();
    await until(() => b.agent.of("event").length > before, 15000, "the stop event");
    await b.page.locator("html[data-oa-run=stopped]").waitFor();
    await pause(700);
    assert.equal(b.agent.of("event").length, before + 1);
    const stop = b.agent.of("event").at(-1);
    assert.equal(stop.name, "stop");
    assert.match(stop.run, /^r_test/);
    const events = await told(b);
    assert.deepEqual(inShort(events), [["begin", false], ["text", "One moment"], ["commit", "stop"]]);
    assert.ok(!events.at(-1).shown.includes("One moment"), "told before their app has drawn the cancelled message");
    await b.page.locator("#message-box", { hasText: "One moment" }).waitFor();

    let gone = false;
    b.agent.play = async (turn) => {
      turn.state("run", { state: "running", label: "Thinking" });
      await turn.gone;
      gone = true;
    };
    await newChat(b);
    await b.ask("Think longer");
    await b.page.locator('#send-copilot-message[aria-label="Stop response"]').waitFor();
    await b.page.locator("html[data-oa-run=running]").waitFor();
    const size = await b.page.evaluate(async () => {
      const load = (name) => import(`/our-agent/core/${name}.js`);
      const [{ services }, { chatSize }, { stopRun }] = await Promise.all(["services", "selectors", "runs"].map(load));
      await services.box.set("pill");
      const closed = chatSize();
      await stopRun();
      await services.box.set("open");
      return closed;
    });
    assert.equal(size, 0, "their chat was closed");
    await until(() => gone, 5000, "the end of the answer in their chat");
    assert.equal(b.agent.of("event").length, before + 2, "and the server is told once");
  }, "whole"),

  check(20, "our Stop presses theirs only in the chat of the run it stops", async () => {
    const { b } = await sharedWindow("whole");
    const turns = [];
    b.agent.play = async (turn) => {
      turns.push(turn);
      turn.state("run", { state: "running", label: "Thinking" });
      turn.gone.then(() => { turn.ended = true; });
      await turn.gone;
    };
    // The same words in both chats: only the chat itself tells them apart.
    for (const count of [1, 2]) {
      await newChat(b);
      await b.ask("Think long");
      await until(() => turns.length === count, 20000, `question ${count}`);
      await until(() => b.runs.at(-1)?.id === turns.at(-1).run, 10000, `run ${count}`);
    }
    const [first, second] = turns;
    assert.notEqual(first.chat, second.chat);
    const lines = [];
    b.page.on("console", (message) => { if (message.text().includes("[our-agent]")) lines.push(message.text()); });
    const before = b.agent.of("event").length;
    const stop = async () => {
      await b.page.evaluate(async () => (await import("/our-agent/core/runs.js")).stopRun());
      await pause(500);
      return [Boolean(first.ended), Boolean(second.ended)];
    };

    await toChat(b, first.chat);
    await b.page.locator(THEIR_STOP).waitFor();
    assert.deepEqual(await stop(), [false, false], "the answer the user looks at goes on");
    const [told, ...more] = b.agent.of("event").slice(before);
    assert.deepEqual([told.name, told.run, told.data, more.length], ["stop", second.run, { chat: second.chat }, 0], "the server is asked, once");
    assert.equal(lines.length, 1, `and the console says why theirs is not pressed: ${lines.join(" | ")}`);

    await toChat(b, second.chat);
    await b.page.locator(THEIR_STOP).waitFor();
    assert.deepEqual(await stop(), [false, true], "in its own chat theirs ends it");
    await toChat(b, first.chat);
    await b.page.locator(THEIR_STOP).click();
    await until(() => first.ended, 5000, "the end of the first answer");
  }, "whole"),

  check(15, "a command that waits its turn: answered when its time is up or its turn is stopped, and never run", async () => {
    const { b, answers } = await sharedWindow("whole");
    // `hold` stands as a question to the user does, until the check lets it go; `mark` only says that it ran.
    await b.page.evaluate(async () => {
      const { registerCommand } = await import("/our-agent/core/commands.js");
      window.oaHeld = [];
      window.oaMarks = [];
      registerCommand("hold", (args, { signal, run, id, deadline }) => new Promise((done) => {
        window.oaHeld.push({ run, id, left: Math.round(deadline - performance.now()), ended: signal.aborted, done });
      }));
      registerCommand("mark", ({ name }) => { window.oaMarks.push(name); return { name }; });
    });
    const held = () => b.page.evaluate(() => window.oaHeld.map(({ done, ...rest }) => rest));
    const letGo = () => b.page.evaluate(() => window.oaHeld.at(-1).done({ held: true }));
    const before = answers.length;
    const ids = () => answers.slice(before).map(({ body }) => body.id);
    const long = { timeout_ms: 40000, patience: 40000 };

    const first = {};
    b.agent.play = async (turn) => {
      Object.assign(first, turn);
      first.hold = turn.command("hold", {}, { id: "c_hold", ...long });
      first.late = await turn.command("mark", { name: "late" }, { id: "c_late", timeout_ms: 1200, patience: 6000 });
      first.answeredAfter = ids();
      first.next = turn.command("mark", { name: "next" }, { id: "c_next", ...long });
      await first.next;
      turn.say("Done.");
    };
    await newChat(b);
    await b.ask("Hold on");
    await until(() => "late" in first, 30000, "an answer to the command that waited, or none");
    assert.ok(first.late, "the server hears of it in time, and not only when its turn comes");
    assert.deepEqual(first.answeredAfter, ["c_late"], "while the one before it still stands");
    const { ok, error, page, took_ms: took } = first.late;
    assert.deepEqual([ok, error.code, page.name, page.chat], [false, "timeout", "dashboard", "here"]);
    assert.ok(took >= 1190 && took < 3000, `answered after ${took} ms of 1200`);
    const [holding] = await held();
    assert.deepEqual([holding.id, holding.run, holding.ended], ["c_hold", first.run, false], "what a command gets");
    assert.ok(holding.left > 38000 && holding.left <= 40000, `${holding.left} ms were left of 40000`);

    // Another chat asks meanwhile. Its commands wait too, and the user stops that answer.
    const second = {};
    b.agent.play = async (turn) => {
      Object.assign(second, turn);
      second.waited = Promise.all(["one", "two"].map((name) => turn.command("mark", { name }, { id: `c_${name}`, ...long })));
      await turn.gone;
    };
    await newChat(b);
    await b.ask("Another one");
    await b.page.locator('#send-copilot-message[aria-label="Stop response"]').waitFor();
    await until(() => "waited" in second, 20000, "the second question");
    await pause(300);
    assert.deepEqual(ids(), ["c_late"], "both wait");
    await b.page.locator('#send-copilot-message[aria-label="Stop response"]').click();
    const stopped = await Promise.race([second.waited, pause(6000)]);
    assert.ok(stopped, "both are answered at once");
    assert.deepEqual(stopped.map(({ error: { code } }) => code), ["declined", "declined"]);
    assert.deepEqual(answers.slice(-2).map(({ chat, body }) => [chat, body.id]), [[second.chat, "c_one"], [second.chat, "c_two"]]);

    // Now the turn comes to them all.
    await letGo();
    assert.equal((await first.hold).data?.held, true, "the first one was not disturbed");
    assert.equal((await first.next).data?.name, "next");
    await pause(500);
    assert.deepEqual(await b.page.evaluate(() => window.oaMarks), ["next"], "what was answered while it waited is never run");
    assert.deepEqual(ids(), ["c_late", "c_one", "c_two", "c_hold", "c_next"], "and each is answered once");
  }, "whole"),

  check(25, "after the user's Stop nothing of that run is begun, whatever the command; the next question is a new turn", async () => {
    const { b, dashboard } = await sharedWindow("whole");
    let pressed;
    const stopped = new Promise((done) => { pressed = done; });
    const late = {};
    b.agent.play = async (turn) => {
      turn.state("run", { state: "running", label: "Thinking" });
      late.run = turn.run;
      await stopped;
      // This agent ignores the stop. Half a second later their app closes the stream.
      await turn.wait(1000);
      const long = { patience: 4000 };
      const all = [
        ["open", { page: "connections" }], ["point", { target: "@sidebar.ai", note: "Here" }],
        ["read", {}], ["where", {}],
      ].map(([name, args]) => turn.command(name, args, { id: `c_late_${name}`, ...long }));
      turn.send("screenCommand", { v: 1, id: "c_late_where", run: turn.run, name: "where", args: {}, reply_path: "/v1/screen", timeout_ms: 4000 });
      late.results = await Promise.all(all);
      await turn.gone;
    };
    const droppedNow = () => b.page.evaluate(async () => (await import("/our-agent/core/commands.js")).dropped);
    await b.page.evaluate(async (path) => (await import("/our-agent/core/router.js")).open({ path }), `/app/${dashboard.id}?tab=${dashboard.tab}`);
    await newChat(b);
    await b.ask("Think long");
    await until(() => late.run && b.runs.at(-1)?.id === late.run, 20000, "the run");
    const [before, dropped] = [b.page.url(), await droppedNow()];
    // As a user does it, with the chat closed.
    await b.page.evaluate(async () => (await import("/our-agent/core/services.js")).services.box.set("pill"));
    await b.page.locator(".pill-more").click();
    await b.page.getByRole("menuitem", { name: "Stop the answer", exact: true }).click();
    await b.page.locator("html[data-oa-run=stopped]").waitFor();
    pressed();
    await until(() => late.results, 8000, "four answers");
    assert.deepEqual(late.results.map((result) => [result?.id, result?.ok, result?.error?.code, result?.error?.message]),
      ["open", "point", "read", "where"].map((name) => [`c_late_${name}`, false, "declined", "The user pressed Stop."]));
    assert.ok(late.results.every(({ took_ms: took }) => took < 200), "at once");
    await pause(1500);
    assert.equal(b.page.url(), before, "the page stays where it is");
    assert.equal(await b.page.locator("[data-ring], [data-pointer]").count(), 0, "and nothing points");
    assert.equal(await droppedNow(), dropped + 1, "their ids count as seen");
    assert.equal(b.agent.of("result").filter(({ id }) => id === "c_late_where").length, 1, "and are answered once");

    const next = [];
    b.agent.play = async (turn) => {
      next.push(await turn.command("open", { page: "connections" }));
      next.push(await turn.command("open", { page: "dashboard", dashboard_id: dashboard.id, tab_id: dashboard.tab }));
      turn.say("Done.");
    };
    await b.page.evaluate(async () => (await import("/our-agent/core/services.js")).services.box.set("open"));
    await b.ask("Go on then");
    await until(() => next.length === 2, 40000, "the next question's commands");
    await b.page.locator("html[data-oa-run=done]").waitFor();
    assert.deepEqual(next.map(({ ok, page: { name } }) => [ok, name]), [[true, "connections"], [true, "dashboard"]], "in the same chat");
  }, "whole"),

  check(16, "their full-screen button is found by what it is, wherever it stands", async () => {
    const { b } = await sharedWindow("whole");
    await newChat(b);
    const look = () => b.page.evaluate(async () => {
      const { chatSize, find, findAll, selectors } = await import("/our-agent/core/selectors.js");
      if (!selectors["chat.fullscreen"]) return null;
      const icon = find("chat.fullscreen")?.querySelector("use")?.getAttribute("href").split("#")[1];
      return { count: findAll("chat.fullscreen").length, icon, full: chatSize() >= 99, dark: document.documentElement.classList.contains("dark") };
    });
    const press = async (full) => {
      await b.page.evaluate(async () => (await import("/our-agent/core/selectors.js")).find("chat.fullscreen").click());
      await until(async () => (await look()).full === full, 8000, full ? "full screen" : "the way back");
      return look();
    };
    const small = await look();
    assert.ok(small, "it has a name");
    assert.deepEqual([small.count, small.icon, small.full], [1, "maximize-01", false]);
    // What a new release might do: two more buttons, one on each side of it.
    await b.page.evaluate(() => {
      const row = document.querySelector("#ws-copilot-header-buttons");
      for (const name of ["Share", "Pin"]) {
        const button = document.createElement("button");
        button.textContent = name;
        button.dataset.oaTest = "";
        row[name === "Share" ? "prepend" : "append"](button);
      }
    });
    const seen = [await press(true), await press(false)];
    await b.page.evaluate(() => { for (const each of document.querySelectorAll("[data-oa-test]")) each.remove(); });
    // The other theme; the shortcut is theirs, and the harness keeps the change from the account.
    await b.page.keyboard.press("Control+m");
    await until(async () => (await look()).dark !== small.dark, 5000, "the other theme");
    seen.push(await look(), await press(true), await press(false));
    await b.page.keyboard.press("Control+m");
    assert.deepEqual(seen.map(({ count, icon, dark }) => [count, icon, dark === small.dark]), [
      [1, "minimize-01", true], [1, "maximize-01", true],
      [1, "maximize-01", false], [1, "minimize-01", false], [1, "maximize-01", false],
    ]);
  }, "whole"),

  check(8, "the answer as it is read: every part in order, before their app draws it", async () => {
    const { b } = await sharedWindow("bare");
    const citations = [{
      id: "c1", source_info: { type: "widget", name: "Prices", origin: "Test", widget_id: "prices", metadata: {} },
    }];
    const artifact = { type: "html", uuid: "a1", name: "Small table", description: "Two rows", content: "<p>Two rows</p>" };
    const row = { eventType: "INFO", message: "", hidden: true };
    const shows = (text) => b.page.locator("#message-box", { hasText: text }).waitFor();
    let names = null;
    b.agent.play = async (turn) => {
      if (turn.messages.at(-1).role === "tool") {
        // Three events in one piece of the stream.
        turn.raw([["copilotMessageChunk", { delta: "Gamma" }], ["copilotStatusUpdate", row], ["copilotMessageChunk", { delta: "Delta" }]]
          .map(([name, data]) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`).join(""));
        await shows("Gamma");
        return;
      }
      turn.say("Al");
      turn.say("pha");
      turn.send("copilotStatusUpdate", row);
      await shows("Alpha");
      turn.step("Reading");
      await shows("Reading");
      names = await b.page.evaluate(async () => {
        const { findAll } = await import("/our-agent/core/selectors.js");
        const count = Object.fromEntries(["chat.group", "chat.answer", "chat.dots"].map((name) => [name, findAll(name).length]));
        return { ...count, lists: new Set(findAll("chat.group").map((group) => group.parentElement)).size };
      });
      turn.say("Beta");
      turn.send("copilotCitationCollection", { citations });
      turn.send("copilotMessageArtifact", artifact);
      turn.send("copilotFunctionCall", {
        function: "get_skill_content", input_arguments: { slug: "no-such-skill" }, extra_state: { run: turn.run, call: "1" },
      });
    };
    await newChat(b);
    await listenToAnswers(b);
    await b.ask("Tell me in parts");
    await b.page.locator("html[data-oa-run=done]").waitFor();
    await shows("Delta");

    assert.deepEqual(names, { "chat.group": 3, "chat.answer": 1, "chat.dots": 1, lists: 1 }, "question, answer, step row");
    const all = await told(b);
    // The first request may close before or after their app has sent the next one; only before it is told.
    const next = all.findIndex(({ kind, data }) => kind === "begin" && data.again);
    const events = all.filter(({ data }, i) => !(i === next - 1 && data.why === "end"));
    assert.deepEqual(inShort(events), [
      ["begin", false], ["text", "Al"], ["text", "pha"], ["commit", "status"], ["commit", "status"],
      ["text", "Beta"], ["cites", citations], ["artifact", artifact], ["commit", "call"],
      ["begin", true], ["text", "Gamma"], ["commit", "status"], ["text", "Delta"], ["commit", "end"],
    ]);
    const chat = b.agent.questions.at(-1).chat;
    assert.ok(chat && events.every((event) => event.chat === chat), "each names the chat of the question");
    const firstShown = (text) => events.findIndex(({ shown }) => shown.includes(text));
    assert.deepEqual([firstShown("Alpha"), firstShown("Beta")], [4, 9], "drawn only after the commit was told");
    assert.deepEqual([firstShown("Gamma"), firstShown("Delta")], [13, -1]);
  }, "bare"),

  check(9, "after a reload the page still names the chat and the run, as before it", async () => {
    const { b, hellos, events } = await sharedWindow("whole");
    let run = null;
    b.agent.play = async (turn) => {
      run = turn.run;
      turn.state("run", { state: "running", label: "Showing you around" });
      turn.say("Fine.");
    };
    const askInNewChat = async (question) => {
      const before = b.agent.questions.length;
      await newChat(b);
      await b.ask(question);
      await until(() => b.agent.questions.length > before, 20000, `the question "${question}"`);
      await b.page.locator("html[data-oa-run=done]").waitFor();
      return b.agent.questions.at(-1).chat;
    };
    const first = await askInNewChat("First chat");
    await until(() => hellos.at(-1)?.chat === first, 10000, "a hello that names the first chat");
    const before = hellos.length;
    await b.ask("And again");
    await b.page.locator("#message-box", { hasText: "And again" }).waitFor();
    await b.page.locator("html[data-oa-run=done]").waitFor();
    assert.equal(hellos.length, before, "a second question in the same chat needs no hello");

    // Answered only when the question is here: a question that waited for hello would never come.
    const asked = b.agent.questions.length;
    b.agent.hello = async () => {
      await until(() => b.agent.questions.length > asked, 25000, "the question that must not wait for hello");
      return { ok: true, runs: [] };
    };
    const second = await askInNewChat("Second chat");
    assert.notEqual(second, first);
    assert.equal(hellos.length, before + 1);
    assert.equal(hellos.at(-1).chat, second);

    await b.reload();
    await until(() => hellos.length === before + 2, 30000, "the hello of the reload");
    assert.equal(hellos.at(-1).chat, second, "after a reload it names the chat of the last question");
    assert.deepEqual(hellos.at(-1).body.selfcheck, { ok: true, failed: [] }, "in a chat that shows a question");

    // A tour goes on after a reload, and its end is told although nothing was asked since.
    const outcome = { finished: false, at_step: 2, of: 4 };
    const took = await b.page.evaluate(async (data) =>
      (await import("/our-agent/core/runs.js")).sendEvent("tour_ended", data), outcome);
    assert.equal(took, true, "the server took the event");
    assert.deepEqual(events.at(-1), { chat: second, body: { v: 1, type: "event", run, name: "tour_ended", data: outcome } });
  }, "whole"),

  check(10, "live_text is told when it changes, also while hello is on its way", async () => {
    const { b, hellos } = await sharedWindow("bare");
    const setLiveText = (value) => b.page.evaluate(async (now) =>
      (await import("/our-agent/core/state.js")).set("live_text", now), value);
    b.agent.hello = async () => ({ ok: true, runs: [] });
    b.agent.play = async (turn) => { turn.say("Fine."); };
    await newChat(b);
    await b.ask("Do you show the text?");
    await b.page.locator("html[data-oa-run=done]").waitFor();
    const { chat } = b.agent.questions.at(-1);
    /** Does something and waits for the hello that comes of it. */
    const helloAfter = async (what, act) => {
      const before = hellos.length;
      await act();
      await until(() => hellos.length > before, 15000, `the hello after ${what}`);
    };
    await helloAfter("the change", () => setLiveText(true));
    assert.deepEqual([hellos.at(-1).body.live_text, hellos.at(-1).chat], [true, chat]);

    // A part may start while the first hello of the page is on its way; the server must hear of it all the same.
    let answerHello;
    const held = new Promise((done) => { answerHello = done; });
    b.agent.hello = async () => { await held; return { ok: true, runs: [] }; };
    await helloAfter("the reload", () => b.reload());
    assert.equal(hellos.at(-1).body.live_text, false, "it starts as false");
    await setLiveText(true);
    await helloAfter("the first one", answerHello);
    assert.deepEqual([hellos.at(-1).body.live_text, hellos.at(-1).chat], [true, chat]);
    const settled = hellos.length;
    await pause(1000);
    assert.equal(hellos.length, settled, "and then it rests");
  }, "bare"),

  check(5, "a reload in mid-answer: no stop, resumed once, the chat whole, no error box", async () => {
    const { b } = await sharedWindow("whole");
    const before = { stops: b.agent.of("event").length, questions: b.agent.questions.length };
    const question = "What moved the fund today?";
    let first = null;
    b.agent.play = async (turn) => {
      if (first) { turn.say("Rates moved it."); return; }
      first = turn;
      turn.step("Reading 4 widgets");
      turn.say("Rates");
      await turn.gone;
    };
    b.agent.hello = async () => ({
      ok: true, agent: { name: "49 Pilot", version: "test" }, protocol: "1.0",
      runs: first ? [{ run: first.run, chat: first.chat, question, state: "running", delivered: false }] : [],
    });
    await newChat(b);
    await b.ask(question);
    await b.page.locator("#message-box", { hasText: "Reading 4 widgets" }).waitFor();
    await b.page.locator("#copilot-input").click();
    await b.page.keyboard.insertText("and tomorrow");
    await b.page.waitForTimeout(500);
    await b.reload();
    await b.page.locator("#message-box", { hasText: "Rates moved it." }).waitFor();
    await b.page.locator("html[data-oa-run=done]").waitFor();
    assert.deepEqual(b.agent.resumed, [first.run]);
    assert.equal(b.agent.of("event").length, before.stops, "a reload is not a stop");
    assert.equal(b.agent.questions.length, before.questions + 2, "the question is sent again once");
    assert.equal(b.agent.questions.at(-1).chat, first.chat);
    assert.equal(b.agent.questions.at(-1).question, question);
    const chat = await b.page.locator("#message-box").innerText();
    assert.equal(chat.split(question).length - 1, 1, "the question stands in the chat once");
    assert.ok(!chat.includes("An error has occurred"), "no error box");
    assert.equal(await b.page.locator("#copilot-input").inputValue(), "and tomorrow", "the draft is kept");
  }, "whole"),

  check(6, "with core alone the page looks as without us", async (keep) => {
    const [ours, stock] = await Promise.all([
      openBrowser({ theme: "dark", without: PARTS }).then(keep), openBrowser({ theme: "dark", stock: true }).then(keep),
    ]);
    const shots = await Promise.all([ours, stock].map(async (b) => {
      await firstDashboard(b);
      await widgetsLoaded(b);
      // What is in view has loaded. A source of the account that does not answer holds a request for 60 s.
      await b.page.waitForLoadState("networkidle", { timeout: 8000 }).catch(() => {});
      await b.page.waitForTimeout(1500);
      return b.page.screenshot({
        animations: "disabled", mask: [b.page.locator('[data-panel-id="right-panel"]')],
      });
    }));
    const here = await ours.page.evaluate(() =>
      [document.querySelectorAll("oa-layer").length, document.documentElement.hasAttribute("data-oa-pill")]);
    assert.deepEqual(here, [2, false], "the core is there, and no other part");
    await ours.shot("core-01", { animations: "disabled" });
    const different = await ours.page.evaluate(async (images) => {
      const read = async (image) => {
        const bitmap = await createImageBitmap(await (await fetch(`data:image/png;base64,${image}`)).blob());
        const pen = new OffscreenCanvas(bitmap.width, bitmap.height).getContext("2d");
        pen.drawImage(bitmap, 0, 0);
        return pen.getImageData(0, 0, bitmap.width, bitmap.height);
      };
      const [{ data: a, width }, { data: b }] = await Promise.all(images.map(read));
      const found = [];
      for (let i = 0; i < Math.max(a.length, b.length); i += 4) {
        if (a[i] !== b[i] || a[i + 1] !== b[i + 1] || a[i + 2] !== b[i + 2]) {
          found.push(`${(i / 4) % width},${Math.floor(i / 4 / width)}: ${a.slice(i, i + 3)} for ${b.slice(i, i + 3)}`);
        }
      }
      return found;
    }, shots.map((shot) => shot.toString("base64")));
    assert.equal(different.length, 0, `${different.length} pixels differ, at ${different.slice(0, 5).join("; ")}`);
    assert.deepEqual(new Set(ours.theirs), new Set(stock.theirs), "their app logs the same as without us");
  }),

  check(7, "reading a stream, fitting a result, placing a card, knowing our agent", async (keep) => {
    const b = keep(await openBrowser({ signedIn: false }));
    await b.open("/login");
    const got = await b.page.evaluate(async () => {
      const load = (name) => import(`/our-agent/core/${name}.js`);
      const [{ EventReader }, { fit }, { place, overlap }, { isOurs, sameAddress }] =
        await Promise.all(["tap", "channel", "place", "config"].map(load));

      // One stream, cut at every possible place, always gives the same events.
      const stream = ': hi\r\n\r\nevent: a\r\ndata: {"x":1}\r\n\r\nevent: b\ndata: 1\ndata: 2\n\ndata: é\n\n';
      const readings = new Set();
      for (let cut = 0; cut <= stream.length; cut += 1) {
        const reader = new EventReader();
        readings.add(JSON.stringify([...reader.read(stream.slice(0, cut)), ...reader.read(stream.slice(cut))]));
      }

      const controls = Array.from({ length: 300 }, (_, i) => [`e${i}`, "button", `Label ${i}`]);
      const large = { ok: true, data: { text: "x".repeat(9000), controls }, page: { path: "/app" } };
      const small = { ok: true, data: { text: "short" }, page: { path: "/app" } };
      const cut = fit(large);

      const chat = { x: 1060, y: 104, width: 420, height: 640 };
      const size = { width: 320, height: 160 };
      const spots = [];
      for (let x = 0; x < innerWidth - 100; x += 175) for (let y = 0; y < innerHeight - 36; y += 130) {
        const anchor = { x, y, width: 100, height: 36 };
        const spot = place(anchor, size, [chat]);
        const box = { x: spot.x, y: spot.y, ...size };
        spots.push(spot.free && box.x >= 0 && box.y >= 0 && box.x + 320 <= innerWidth && box.y + 160 <= innerHeight
          && !overlap(box, anchor) && !overlap(box, chat));
      }
      return {
        readings: [...readings], length: JSON.stringify(cut).length, cut: cut.data.cut, page: cut.page,
        kept: large.data.text.length, small: fit(small), badSpots: spots.filter((good) => !good).length,
        ours: ["http://agent:6070/v1/query", "http://agent:60700/v1/query", "http://agent:6070.evil.example/v1/query", "no address"]
          .map((address) => isOurs(address, "http://agent:6070")),
        paths: ["https://f/agent/v1/query", "https://f/agentx/v1/query"].map((address) => isOurs(address, "https://f/agent/")),
        open: [isOurs("http://any:1/v1/query", ""), isOurs("http://any:1/v1/query", null)],
        capitals: isOurs("http://FA-Agent:6070/v1/query", "http://fa-agent:6070"),
        same: ["http://Agent:6070/v1/query/", "http://agent:6070/V1/query", "http://agent:60700/v1/query", "https://agent:6070/v1/query", "", null]
          .map((address) => sameAddress(address, "http://agent:6070/v1/query")),
        port: sameAddress("https://Agents.Example/v1/query", "https://agents.example:443/v1/query"),
      };
    });
    assert.deepEqual(got.readings, [JSON.stringify([
      { event: "a", data: '{"x":1}' }, { event: "b", data: "1\n2" }, { event: "message", data: "é" },
    ])]);
    assert.ok(got.length <= 6000 && got.cut === true, `${got.length} characters`);
    assert.deepEqual(got.page, { path: "/app" });
    assert.equal(got.kept, 9000, "the original is not changed");
    assert.equal("cut" in got.small.data, false);
    assert.equal(got.badSpots, 0, "every card is in the window, off its anchor and off the chat");
    assert.deepEqual(got.ours, [true, false, false, false]);
    assert.deepEqual(got.paths, [true, false]);
    assert.deepEqual(got.open, [true, false]);
    assert.deepEqual([got.capitals, got.port], [true, true], "one address, written in two ways");
    assert.deepEqual(got.same, [true, false, false, false, false, false], "only the name of the server may differ in its capitals");
  }, NOBODY),

  check(11, "the answer's awkward ends: late, stopped, broken, two chats at once", async (keep) => {
    const b = keep(await openBrowser({ signedIn: false }));
    await b.open("/login");
    const got = await b.page.evaluate(async () => {
      const [runs, { on }] = await Promise.all(["runs", "services"].map((name) => import(`/our-agent/core/${name}.js`)));
      let events = [];
      on("answer", ({ chat, kind, data }) => events.push([chat, kind, ...Object.values(data)].join(" ")));
      const ask = (chat, { signal } = new AbortController()) => {
        const question = { relay: "/relay", target: "http://agent:6070/v1/query", chat, signal };
        runs.begin(question);
        return question;
      };
      const say = (question, delta) => runs.event(question, "copilotMessageChunk", { delta });
      const call = (question) => runs.event(question, "copilotFunctionCall", { function: "get_widget_data" });
      const story = (tell) => { events = []; tell(); return events; };
      return {
        // Their next request leaves before the server has closed the one before it.
        late: story(() => {
          const control = new AbortController();
          const first = ask("a", control);
          call(first);
          const second = ask("a", control);
          runs.ended(first, "done");
          say(second, "x");
          runs.ended(second, "done");
          runs.ended(second, "broken");
        }),
        stopped: story(() => {
          const control = new AbortController();
          const question = ask("a", control);
          say(question, "x");
          control.abort();
          say(question, "too late");
          runs.ended(question, "aborted");
        }),
        // Stop while their app fetches the data that the answer asked for.
        between: story(() => {
          const control = new AbortController();
          const question = ask("a", control);
          call(question);
          runs.ended(question, "done");
          control.abort();
        }),
        broken: story(() => {
          const question = ask("a");
          say(question, "x");
          runs.ended(question, "broken");
        }),
        twoChats: story(() => {
          const [a, c] = [ask("a"), ask("c")];
          say(a, "1");
          say(c, "2");
          runs.ended(a, "done");
          say(c, "3");
          runs.ended(c, "done");
        }),
        nothing: story(() => {
          const question = ask("a");
          for (const data of [null, {}, { delta: "" }]) runs.event(question, "copilotMessageChunk", data);
          runs.event(question, "copilotCitationCollection", {});
          runs.event(question, "copilotPromptSuggestions", { suggestions: ["More"] });
          runs.event(question, "screenState", { v: 1, run: "r_1", kind: "run", data: { state: "running" } });
        }),
      };
    });
    assert.deepEqual(got, {
      late: ["a begin false", "a commit call", "a begin true", "a text x", "a commit end"],
      stopped: ["a begin false", "a text x", "a commit stop"],
      between: ["a begin false", "a commit call", "a commit end", "a commit stop"],
      broken: ["a begin false", "a text x", "a commit broken"],
      twoChats: ["a begin false", "c begin false", "a text 1", "c text 2", "a commit end", "c text 3", "c commit end"],
      nothing: ["a begin false"],
    });
  }, NOBODY),

  check(12, "on a phone: where is answered, nothing else runs, their Stop posts stop", async (keep) => {
    const b = keep(await openBrowser({ viewport: { width: 600, height: 800 } }));
    const hellos = watchPosts(b, "hello");
    const got = {};
    b.agent.play = async (turn) => {
      got.where = await turn.command("where");
      got.open = await turn.command("open", { page: "connections" });
      turn.say("I stay here.");
      await turn.gone;
    };
    await b.open("/app");
    await newChat(b);
    await b.ask("Where am I?");
    await until(() => got.open, 30000, "two results");
    assert.deepEqual(got.where.data, about(hellos.at(-1).body));
    assert.deepEqual([got.where.ok, got.where.data.layout, got.where.data.protocol], [true, "phone", "1.0"]);
    assert.deepEqual(got.where.data.selfcheck, { ok: true, failed: [] });
    assert.deepEqual([got.where.page.name, got.where.page.chat], ["apps", "here"], "the user is reading the chat");
    assert.equal(got.open.error?.code, "unsupported");
    await b.page.locator('#send-copilot-message[aria-label="Stop response"]').click();
    await until(() => b.agent.of("event").length, 15000, "the stop event");
    await pause(700);
    assert.deepEqual(b.agent.of("event").map(({ name }) => name), ["stop"]);
  }),

  check(13, "on a phone: after a reload the answer goes on when the user opens the chat, also when the server was away", async (keep) => {
    const OFTEN_MS = 2000;
    const b = keep(await openBrowser({
      viewport: { width: 600, height: 800 },
      files: {
        "core/reattach.js": change("const OFTEN_FOR_MS = 20000;", `const OFTEN_FOR_MS = ${OFTEN_MS};`),
        "core/hello.js": change("const RETRY_MS = [2000, 8000, 30000, 60000, 120000, 240000, 300000];", "const RETRY_MS = [100, 100, 200];"),
      },
    }));
    let away = 0;
    const question = "What moved the fund today?";
    let first = null;
    b.agent.play = async (turn) => {
      if (first) { turn.say("Rates moved it."); return; }
      first = turn;
      turn.step("Reading 4 widgets");
      turn.say("Rates");
      await turn.gone;
    };
    let greeted = null;
    b.agent.hello = async (message) => {
      if (away > 0) { away -= 1; throw new Error("away"); } // The page gets a 500.
      greeted = message;
      return {
        ok: true, agent: { name: "49 Pilot", version: "test" }, protocol: "1.0",
        runs: first ? [{ run: first.run, chat: first.chat, question, state: "running", delivered: false }] : [],
      };
    };
    await b.open("/app");
    await newChat(b);
    await b.ask(question);
    await b.page.locator("#message-box", { hasText: "Reading 4 widgets" }).waitFor();
    greeted = null;
    // More refusals than there are times to wait: the last one is used again.
    away = 5;
    await b.reload();
    await until(() => greeted, 30000, "a hello that gets through after the reload");
    assert.equal(away, 0, "the server was away for five of them");
    assert.equal(greeted.page.chat, "left", "their chat is closed after a reload");
    // Longer than the page looks often: it goes on looking.
    await pause(OFTEN_MS + 500);
    assert.deepEqual(b.agent.resumed, [], "nothing is taken up while the chat is closed");
    await b.page.getByRole("button", { name: "Agent", exact: true }).click();
    await b.page.locator("#message-box", { hasText: "Rates moved it." }).waitFor({ timeout: 20000 });
    await b.page.locator("html[data-oa-run=done]").waitFor();
    assert.deepEqual(b.agent.resumed, [first.run]);
    assert.deepEqual(b.agent.questions.map(({ chat }) => chat), [first.chat, first.chat], "sent again once, in its chat");
    const chat = await b.page.locator("#message-box").innerText();
    assert.equal(chat.split(question).length - 1, 1, "the question stands in the chat once");
    assert.ok(!chat.includes("An error has occurred"), "no error box");
  }),

  check(14, "an event of the page's own names the last run the server told of", async (keep) => {
    const b = keep(await openBrowser({ signedIn: false, config: { name: "49 Pilot", agent_base: "http://agent:6070" } }));
    await b.open("/login");
    /** Runs `story` in the page with our own requests caught: what it returned, and what was sent. */
    const tell = (story) => b.page.evaluate(async (text) => {
      const [runs, channel, { config }] = await Promise.all(
        ["runs", "channel", "config"].map((name) => import(`/our-agent/core/${name}.js`)));
      while (config.agent_base === null) await new Promise((done) => setTimeout(done, 20));
      const sent = [];
      channel.useFetch(async (url, { headers, body }) => {
        const { run, name } = JSON.parse(body);
        sent.push([new URL(url, location.href).searchParams.get("target"), headers["X-Trace-Id"], run, name].join(" "));
        return new Response("{}");
      });
      const ask = (chat, target = "http://agent:6070/v1/query", { signal } = new AbortController()) => {
        const question = { relay: "/relay", target, chat, signal };
        runs.begin(question);
        return question;
      };
      const says = (question, run) =>
        runs.event(question, "screenState", { v: 1, run, kind: "run", data: { state: "running" } });
      const event = () => runs.sendEvent("tour_ended", {});
      const took = await new Function("runs", "ask", "says", "event", "config", `return (${text})()`)(runs, ask, says, event, config);
      return { took, sent };
    }, String(story));
    const to = (chat, run) => `http://agent:6070/v1/screen ${chat} ${run} tour_ended`;

    assert.deepEqual(await tell(async () => [await event()]), { took: [false], sent: [] }, "no run yet");
    assert.deepEqual(await tell(async () => {
      const took = [];
      says(ask("a"), "r_1");
      took.push(await event());
      // The next question has left and the server has not said anything of it yet.
      const next = ask("a");
      took.push(await event());
      says(next, "r_2");
      took.push(await event());
      // Two chats answer at the same time; the one whose request left last counts.
      const control = new AbortController();
      const [c, d] = [ask("c", undefined, control), ask("d")];
      says(d, "r_4");
      says(c, "r_3");
      took.push(await event());
      runs.event(c, "copilotFunctionCall", { function: "get_widget_data" });
      ask("c", undefined, control);
      took.push(await event());
      return took;
    }), {
      took: [true, true, true, true, true],
      sent: [to("a", "r_1"), to("a", "r_1"), to("a", "r_2"), to("d", "r_4"), to("c", "r_3")],
    });

    await b.reload();
    assert.deepEqual(await tell(async () => [await event()]), { took: [true], sent: [to("c", "r_3")] }, "after a reload");
    assert.deepEqual(await tell(async () => {
      config.agent_base = "http://another:6070";
      return [await event()];
    }), { took: [false], sent: [] }, "an agent that is not ours any more hears nothing");
  }, NOBODY),

  check(17, "what the parts get at once: the settings when they are read, a box that takes offers", async (keep) => {
    // One small part that hands out the core as the parts get it.
    const b = keep(await openBrowser({
      signedIn: false, without: PARTS.filter((part) => part !== "lead"),
      files: { "lead/index.js": () => "export function start(core) { window.oaCore = core; }" },
    }));
    let answer;
    await b.context.route("**/our-agent/config.json", (route) => answer(route));
    const look = () => b.page.evaluate(async () => {
      const { configured, config } = window.oaCore;
      const { isOurs } = await import("/our-agent/core/config.js");
      const soon = new Promise((done) => setTimeout(done, 50, "open"));
      const known = configured instanceof Promise && await Promise.race([configured.then(() => "ended", () => "failed"), soon]);
      return { known, name: config.name, invite: config.invite, ours: isOurs("http://agent:6070/v1/query") };
    });
    /** Loads the page, lets the file come only when the parts have started, and tells what they see then and after. */
    const load = async (give) => {
      let letGo;
      const held = new Promise((done) => { letGo = done; });
      answer = async (route) => { await held; await give(route); };
      await b.open("/login");
      await b.page.waitForFunction(() => window.oaCore);
      const early = await look();
      letGo();
      if (early.known) await b.page.evaluate(() => window.oaCore.configured.catch(() => {}));
      return { early, late: await look() };
    };
    const file = (settings) => (route) => route.fulfill({ json: { name: "49 Pilot", agent_base: "http://agent:6070", ...settings } });
    const early = { known: "open", name: "49 Pilot", invite: true, ours: false };
    assert.deepEqual(await load(file({ invite: 1, name: " Desk " })), { early, late: { known: "ended", name: "Desk", invite: true, ours: true } },
      "the parts do not wait for the file, and hear when it is read");

    const box = await b.page.evaluate(() => {
      const { provide, services } = window.oaCore;
      const attempt = (box) => { try { provide("box", box); return "taken"; } catch (error) { return error.message; } };
      const back = services.box.offer?.({ label: "Show me how", run() {} });
      const offered = [typeof back, back?.(), back?.()];
      const { offer, ...old } = services.box;
      return { offered, old: attempt(old), whole: attempt({ ...old, offer }) };
    });
    assert.deepEqual(box, { offered: ["function", true, false], old: 'Service "box" lacks offer.', whole: "taken" });

    for (const [what, give, invite, ours] of [
      ["invite 0", file({ invite: 0 }), false, true],
      ["invite false", file({ invite: false }), false, true],
      // A firm that writes the file by hand may write a text.
      ...["0", "false", "Off"].map((text) => [`invite "${text}"`, file({ invite: text }), false, true]),
      ...["1", "yes", ""].map((text) => [`invite "${text}"`, file({ invite: text }), true, true]),
      ["an older file", file({}), true, true],
      ["no file", (route) => route.fulfill({ status: 404, body: "" }), true, false],
      ["no network", (route) => route.abort(), true, false],
      ["another text", (route) => route.fulfill({ body: "<html>" }), true, false],
    ]) {
      assert.deepEqual(await load(give), { early, late: { known: "ended", name: "49 Pilot", invite, ours } }, what);
    }
    // The browser itself writes a line for the file that is not there and for the one that is refused.
    const lines = b.errors.splice(0);
    assert.ok(lines.length <= 2 && lines.every(({ url }) => url.endsWith("/our-agent/config.json")), JSON.stringify(lines));
  }, NOBODY),

  // Asks nothing and opens no chat, so that it may run with an account of type User too.
  check(18, "who can add an agent: known when their sidebar stands, and never wrong before", async (keep) => {
    const b = keep(await openBrowser({ without: PARTS, config: { name: "49 Pilot", agent_base: "http://nobody:1" } }));
    /** What their API says of the account; the page itself must do without it. */
    let type = null;
    b.page.on("response", async (response) => {
      if (/\/app\/(session|dash\/validate-and-sync)$/.test(new URL(response.url()).pathname) && response.ok()) {
        type = (await response.json().catch(() => null))?.access?.user_type ?? type;
      }
    });
    // Every value it ever had, looked at after each change of the page, from before their app draws.
    await b.context.addInitScript(async () => {
      window.oaSaid = [];
      const { mayConnect } = await import("/our-agent/core/selectors.js");
      const look = () => {
        const now = mayConnect();
        if (window.oaSaid.at(-1) !== now) window.oaSaid.push(now);
      };
      new MutationObserver(look).observe(document, { childList: true, subtree: true, attributes: true });
      look();
    });
    const said = async () => {
      await widgetsLoaded(b);
      await b.page.waitForTimeout(800);
      return b.page.evaluate(() => window.oaSaid);
    };
    const seen = {};
    await b.open("/app");
    seen.apps = await said();
    const entry = b.page.locator('#sidebar [id^="tab-"]:not([id$="-tooltip"])').first();
    const dashboard = (await entry.getAttribute("id")).replace("tab-", "");
    await entry.click();
    await b.page.waitForURL((url) => url.pathname === `/app/${dashboard}`);
    seen.dashboard = await said();
    await b.reload();
    seen.reload = await said();
    await b.open("/admin/users");
    seen.admin = await said();
    const may = type !== "User";
    console.log(`     an account of type ${type}: ${may}`);
    assert.ok(["Admin", "Developer", "User"].includes(type), `the account has a type: ${type}`);
    for (const [where, values] of Object.entries(seen)) assert.deepEqual(values, [null, may], where);
    assert.equal(new URL(b.page.url()).pathname, type === "Admin" ? "/admin/users" : "/app");

    // A narrow window gets their phone layout; its menu holds the same sidebar.
    await b.open("/app");
    await said();
    await b.page.setViewportSize({ width: 390, height: 800 });
    await b.page.locator("#expand-copilot-mobile-btn").waitFor({ state: "attached" });
    await b.page.getByRole("button", { name: "Menu", exact: true }).click();
    await b.page.locator("#sidebar").waitFor();
    assert.deepEqual(await said(), [null, may, null], "not known on a phone, also with the menu open");
    await b.page.setViewportSize({ width: 1500, height: 950 });
    await until(async () => (await b.page.evaluate(() => window.oaSaid)).at(-1) === may, 10000, "the answer in a wide window");

    // A sidebar that the user has folded away is no sidebar without the entry.
    if (may) {
      await b.page.evaluate(() => document.querySelector("#toggle-left-sidebar-btn").click());
      await b.page.waitForFunction(() => document.querySelector('[data-panel-id="left-panel"]').offsetWidth === 0);
      assert.deepEqual(await said(), [null, true, null, true], "folded away");
    }
  }),

  check(19, "on a phone our Stop ends an answer that the server does not end", async (keep) => {
    const b = keep(await openBrowser({ viewport: { width: 390, height: 800 } }));
    let gone = false;
    b.agent.play = async (turn) => {
      turn.state("run", { state: "running", label: "Thinking" });
      turn.say("One moment");
      turn.gone.then(() => { gone = true; });
      await turn.gone;
    };
    await b.open("/app");
    await newChat(b);
    await b.ask("Think long");
    const theirStop = b.page.locator('#send-copilot-message[aria-label="Stop response"]');
    await theirStop.waitFor();
    await until(() => b.runs.at(-1)?.id, 15000, "the run");
    await b.page.evaluate(async () => (await import("/our-agent/core/runs.js")).stopRun());
    await until(() => gone, 5000, "the end of the answer in their chat");
    await theirStop.waitFor({ state: "detached" });
    await b.page.locator("#message-box", { hasText: "One moment" }).waitFor();
    await pause(700);
    assert.deepEqual(b.agent.of("event").map(({ name }) => name), ["stop"], "the server is told once");
    assert.equal(b.runs.at(-1).state, "stopped");
  }),

  check(21, "an answer lost in a reload is taken up in its own chat, however late, and nothing typed is disturbed", async (keep) => {
    const OFTEN_MS = 1500;
    const b = keep(await openBrowser({
      files: { "core/reattach.js": change("const OFTEN_FOR_MS = 20000;", `const OFTEN_FOR_MS = ${OFTEN_MS};`) },
    }));
    const question = "What moved the fund today?\n\nName the two largest - in one line each.";
    let lost = null;
    let letHello = null;
    const row = "Picked up again, 1 step done";
    b.agent.play = async (turn) => {
      if (lost) {
        turn.state("run", { state: "running", label: "Reading 4 widgets", step: 2, of: 3 });
        turn.step(row);
        await turn.wait(3500);
        turn.say("Rates moved it.");
        return;
      }
      if (b.agent.questions.length === 1) { turn.say("Nothing did."); return; }
      lost = turn;
      turn.say("Rates");
      await turn.gone;
    };
    b.agent.hello = async () => {
      await letHello;
      return { ok: true, runs: lost ? [{ run: lost.run, chat: lost.chat, question, state: "running", delivered: false }] : [] };
    };
    await b.open("/app");
    // Two chats that end with the same question; the answer in the second one is cut.
    await newChat(b);
    await b.ask(question);
    await b.page.locator("html[data-oa-run=done]").waitFor();
    const other = b.agent.questions[0].chat;
    await newChat(b);
    await b.ask(question);
    await until(() => lost, 20000, "the second question");
    assert.equal(b.agent.questions[1].question, question, "the lines are sent as they were typed");
    await b.page.locator(THEIR_STOP).waitFor();
    let go;
    letHello = new Promise((done) => { go = done; });
    await b.reload();
    await b.page.locator("#message-box", { hasText: "What moved the fund" }).waitFor();

    const seen = await b.page.evaluate(async () => {
      const [{ lastQuestion, app }, { services }] = await Promise.all(["selectors", "services"].map((name) => import(`/our-agent/core/${name}.js`)));
      const open = [lastQuestion(), app.openChat()];
      await services.box.set("pill");
      const closed = [lastQuestion(), app.openChat()];
      await services.box.set("open");
      return { open, closed };
    });
    assert.deepEqual(seen.open, [question, lost.chat], "the question with its lines, and the chat");
    assert.deepEqual(seen.closed, seen.open, "the same while the chat is hidden");

    // The user is in the other chat when the server names the run, and writes there.
    await toChat(b, other);
    const input = b.page.locator("#copilot-input");
    await input.click();
    await b.page.keyboard.insertText("half a tought");
    for (let i = 0; i < 5; i += 1) await b.page.keyboard.press("ArrowLeft");
    go();
    await pause(OFTEN_MS + 2500);
    await b.page.keyboard.insertText("h");
    assert.equal(await input.inputValue(), "half a thought", "the text and the place in it stay");
    assert.deepEqual([b.agent.resumed, b.agent.questions.length], [[], 2], "the same words in another chat are not enough");

    await toChat(b, lost.chat);
    await until(() => b.agent.questions.length === 3, 8000, "the question sent again");
    assert.deepEqual([b.agent.resumed, b.agent.questions[2].chat], [[lost.run], lost.chat]);
    await b.page.locator("#message-box", { hasText: "Rates moved it." }).waitFor();
    await b.page.locator("html[data-oa-run=done]").waitFor();
    const lines = b.runs.slice(b.runs.findLastIndex(({ state, id }) => state === "running" && !id))
      .filter(({ state, label }) => state === "running" && label).map(({ label, step, of }) => [label, step, of]);
    const said = lines.filter((line, i) => i === 0 || String(line) !== String(lines[i - 1]));
    assert.deepEqual(said.slice(-2), [[row, null, null], ["Reading 4 widgets", 2, 3]], "first the row that says so, then the steps");
    await pause(1500);
    assert.equal(b.agent.questions.length, 3, "once");
  }),

  check(22, "a lost answer: what it is found by, and when the page stops looking", async (keep) => {
    const b = keep(await openBrowser({
      signedIn: false, without: PARTS, config: { name: "49 Pilot", agent_base: "http://agent:6070" },
      files: { "core/reattach.js": changes(
        ["const OFTEN_FOR_MS = 20000;", "const OFTEN_FOR_MS = 300;"], ["const OFTEN_MS = 250;", "const OFTEN_MS = 40;"],
        ["const CALM_MS = 1000;", "const CALM_MS = 80;"], ["const AGAIN_MS = [10000,", "const AGAIN_MS = [400,"]) },
    }));
    await b.page.addInitScript(watchBusyTime);
    /** One load of a page with a chat as theirs, hidden: `shown` is its last question, `picked` the agent, `open` its id.
        `later` is what changes after the time in which the page looks often. The server answers with `replies` in turn. */
    const look = async (story) => {
      await b.page.evaluate(() => sessionStorage.clear()).catch(() => {});
      await b.open("/login");
      // Until their page stands it writes its own settings, the picked agent among them.
      await b.page.locator("input").first().waitFor();
      return b.page.evaluate(async ({ shown, picked, open, later = {}, replies = [{ ok: true }], asks = false }) => {
        const load = (name) => import(`/our-agent/core/${name}.js`);
        const [{ takeUpAgain }, channel, runs] = await Promise.all(["reattach", "channel", "runs"].map(load));
        const draw = (now) => {
          if (now.picked) localStorage.setItem("copilot", JSON.stringify({ state: { selectedCopilot: { endpoints: { query: now.picked } } } }));
          if ("open" in now) open = now.open;
          if (!now.shown) return;
          document.querySelector("#oa-test")?.remove();
          const lines = now.shown.split("\n").map((line) => `<div>${line.split(" ").map((word) => `<span>${word}</span>`).join("<span> </span>")}</div>`);
          document.body.insertAdjacentHTML("beforeend", `<div id="oa-test" style="visibility:hidden"><div id="message-box">
            <div id="group-1"><div class="ml-auto rounded"><div><div>${lines.join("")}</div></div></div></div></div></div>`);
        };
        const [resumed, sent] = [[], []];
        let draft = "";
        channel.useFetch(async (url) => {
          resumed.push(new URL(new URL(url).searchParams.get("target")).pathname.split("/")[3]);
          const { status = 200, ...reply } = replies[Math.min(resumed.length, replies.length) - 1];
          return new Response(JSON.stringify(reply), { status });
        });
        const ask = (chat) => runs.begin({ relay: "/relay", target: "http://agent:6070/v1/query", chat, signal: new AbortController().signal });
        window.addEventListener("copilotSubmit", ({ detail }) => { sent.push(detail.question); ask("c1"); });
        window.addEventListener("copilotCommand", ({ detail: { command } }) => {
          if (!open) return;
          draft = typeof command === "function" ? command(draft) : command;
          localStorage.setItem(`copilot-command:me@example.com:${open}`, draft);
        });
        draw({ shown, picked, open });
        let ended = false;
        const list = [["r_old", "stopped"], ["r_1", "running"], ["r_2", "done"]]
          .map(([run, state]) => ({ run, state, chat: "c1", question: "One line\nand another", delivered: false }));
        takeUpAgain(list.slice(0, 2), { relay: "http://localhost/relay", target: "http://Agent:6070/v1/query" }).then(() => { ended = true; });
        /** Once the search has ended nothing more can come of it. */
        const pause = async (ms) => {
          for (const start = performance.now(); !ended && window.oaElapsed(start).ms < ms;) await new Promise((done) => setTimeout(done, 20));
        };
        await pause(500);
        const early = resumed.length;
        if (asks) ask("c9");
        await pause(100);
        draw(later);
        await pause(1200);
        return { early, resumed, sent, ended };
      }, { shown: "One line\nand another", picked: "http://agent:6070/v1/query", open: "c1", ...story });
    };
    const once = { resumed: ["r_1"], sent: ["One line\nand another"], ended: true };
    const taken = { early: 1, ...once };
    const late = { early: 0, ...once };
    assert.deepEqual(await look({}), taken, "a hidden chat, a question of two lines, an address with a capital");
    assert.deepEqual(await look({ open: "" }), taken, "where the open chat cannot be told, the words decide");
    assert.deepEqual(await look({ shown: "Hello", later: { shown: "One line\nand another" } }), late, "its chat is shown later");
    assert.deepEqual(await look({ open: "c2", later: { open: "c1" } }), late, "the same words in another chat");
    assert.deepEqual(await look({ picked: "http://other:1/v1/query", later: { picked: "http://AGENT:6070/v1/query" } }), late, "another agent is picked");
    assert.deepEqual(await look({ shown: "Hello", asks: true, later: { shown: "One line\nand another" } }),
      { early: 0, resumed: [], sent: [], ended: true }, "the user has asked something new");
    assert.deepEqual(await look({ replies: [{ ok: false, reason: "gone" }] }),
      { early: 1, resumed: ["r_1"], sent: [], ended: true }, "the server cannot go on");
    assert.deepEqual(await look({ replies: [{ status: 403 }] }), { early: 1, resumed: ["r_1"], sent: [], ended: true }, "not this user's");
    const again = await look({ replies: [{ status: 502 }, { ok: true }] });
    assert.deepEqual([again.resumed, again.sent, again.ended], [["r_1", "r_1"], once.sent, true], "the server was away for a moment");
    // The browser itself writes a line for each answer with an error.
    b.errors.splice(0);
  }, NOBODY),

  check(23, "a firm's radius and its red: every corner has its share, and the red can be read", async (keep) => {
    const b = keep(await openBrowser({ signedIn: false, without: PARTS, config: { name: "49 Pilot", agent_base: "http://agent:6070" } }));
    await b.open("/login");
    const got = await b.page.evaluate(async () => {
      const [{ root }, { rgb, contrast }] = await Promise.all(["root", "theme"].map((name) => import(`/our-agent/core/${name}.js`)));
      while (!root.high) await new Promise((done) => setTimeout(done, 20));
      await root.ready;
      const html = document.documentElement;
      const probe = root.high.appendChild(document.createElement("i"));
      const read = (property, value) => { probe.style.cssText = `${property}: ${value}`; return getComputedStyle(probe).getPropertyValue(property); };
      const corners = {};
      for (const radius of ["", "2px", "40px", "0px", "0"]) {
        if (radius) html.style.setProperty("--radius", radius); else html.style.removeProperty("--radius");
        corners[radius] = ["button", "card", "box"].map((what) => read("border-top-left-radius", `var(--oa-radius-${what})`)).join(" ");
      }
      html.style.removeProperty("--radius");
      const reds = [];
      for (const theme of ["light", "dark"]) {
        const cards = theme === "light" ? ["#ffffff", "#fff4e5", "#c9d3da"] : ["#000000", "#101418", "#3a4652"];
        for (const [red, card] of [["", ""], ["#ff0000", cards[0]], ["#ffb3b3", cards[1]], ["rgb(122 0 0)", cards[2]]]) {
          html.classList.toggle("dark", theme === "dark");
          for (const [name, value] of [["--alert-error", red], ["--surface-card", card]]) {
            if (value) html.style.setProperty(name, value); else html.style.removeProperty(name);
          }
          // The page follows a change of theme by itself; a colour that changes alone it reads at the next one.
          html.classList.toggle("dark"); await new Promise((done) => setTimeout(done));
          html.classList.toggle("dark"); await new Promise((done) => setTimeout(done));
          const [own, text, ground] = ["--oa-danger", "--oa-danger-text", "--oa-card"].map((name) => rgb(read("color", `var(${name})`)));
          root.high.host.style.removeProperty("--oa-danger-text");
          const before = rgb(read("color", "var(--oa-danger-text)"));
          reds.push({ theme, red, own: own.join(), text: text.join(), ratio: contrast(text, ground), before: contrast(before, ground) });
        }
      }
      return { corners, reds };
    });
    assert.deepEqual(got.corners, {
      "": "6px 10px 14px", "2px": "1.5px 2.5px 3.5px", "40px": "30px 50px 28px", "0px": "0px 0px 0px", 0: "0px 0px 0px",
    }, "button, card, box");
    for (const { theme, red, ratio } of got.reds) assert.ok(ratio >= 4.5, `${theme}, ${red || "their own"}: ${ratio.toFixed(2)}`);
    const own = got.reds.filter(({ red }) => !red);
    assert.equal(own[0].text, own[0].own, "a red that can be read stays as it is");
    for (const { theme, before } of own) assert.ok(before >= 4.5, `${theme}, before theme.js has run: ${before.toFixed(2)}`);
  }, NOBODY),

  check(26, "a Stop is of one turn: their button too, with two chats at once, and while another command holds the queue", async (keep) => {
    const b = keep(await openBrowser({ signedIn: false, without: PARTS, config: { name: "49 Pilot", agent_base: "http://agent:6070" } }));
    await b.open("/login");
    const got = await b.page.evaluate(async () => {
      const [runs, channel, { registerCommand }, { config }] = await Promise.all(
        ["runs", "channel", "commands", "config"].map((name) => import(`/our-agent/core/${name}.js`)));
      while (config.agent_base === null) await new Promise((done) => setTimeout(done, 20));
      // Commands are for the pages behind the sign-in.
      window.history.replaceState(null, "", "/app");
      const [ran, answers] = [[], []];
      channel.useFetch(async (url, { body }) => {
        const { type, id, ok, error } = JSON.parse(body);
        if (type === "result") answers.push(`${id} ${ok ? "ok" : error.code}`);
        return new Response("{}");
      });
      registerCommand("mark", (args, { id }) => { ran.push(id); });
      let letGo;
      registerCommand("hold", () => new Promise((done) => { letGo = done; }));
      const ask = (chat) => {
        const control = new AbortController();
        const question = { relay: "/relay", target: "http://agent:6070/v1/query", chat, signal: control.signal };
        runs.begin(question);
        return { send: (id, name = "mark") => runs.event(question, "screenCommand", { v: 1, id, run: `r_${chat}`, name }), stop: () => control.abort() };
      };
      const until = async (test) => { for (const end = Date.now() + 15000; !test() && Date.now() < end;) await new Promise((done) => setTimeout(done, 10)); };

      const [older, newer] = [ask("older"), ask("newer")];
      // The piece of the stream that was already read when their Stop ended the request.
      newer.stop();
      newer.send("c_stopped");
      older.send("c_other_chat");
      older.send("c_holds", "hold");
      await until(() => letGo);
      newer.send("c_not_waiting");
      await until(() => answers.length === 3);
      const whileHeld = [...answers];
      letGo();
      await until(() => answers.length === 4);
      return { ran, whileHeld, answers };
    });
    const atOnce = ["c_stopped declined", "c_other_chat ok", "c_not_waiting declined"];
    assert.deepEqual(got, { ran: ["c_other_chat"], whileHeld: atOnce, answers: [...atOnce, "c_holds ok"] });
  }, NOBODY),

  check(27, "a hello that got no answer is said again ever more rarely, and never from a hidden tab", async (keep) => {
    const target = "http://agent:6070/v1/query";
    /** A page of their app in small, on a clock of the check's own: hours pass in a moment, with the real waits. */
    const load = async (status) => {
      const b = keep(await openBrowser({
        signedIn: false, without: PARTS, config: { name: "49 Pilot", agent_base: "http://agent:6070" },
        // The hello of every ten minutes is another one.
        files: { "core/hello.js": change("const EVERY_MS = 10 * 60 * 1000;", "const EVERY_MS = 2 ** 31 - 1;") },
      }));
      const lines = [];
      // That the parts are left out is said at the start; it is no word about a hello.
      b.page.on("console", (message) => { if (/^\[our-agent\](?!.* is not here:)/.test(message.text())) lines.push(message.text()); });
      await b.page.clock.install();
      await b.context.addInitScript((to) => localStorage.setItem("oa.relay", JSON.stringify({ relay: "http://localhost/relay", target: to })), target);
      await b.open("/login");
      // Their router reads the address when their page comes up; after that it may say /app.
      await b.page.locator("input").first().waitFor();
      await b.page.evaluate(async (first) => {
        const channel = await import("/our-agent/core/channel.js");
        window.oaStatus = first;
        window.oaHellos = [];
        channel.useFetch(async (url, { body }) => {
          if (JSON.parse(body).type === "hello") window.oaHellos.push(Date.now());
          return new Response('{"ok":true,"runs":[]}', { status: window.oaStatus });
        });
        let hidden = false;
        Object.defineProperty(document, "hidden", { get: () => hidden });
        window.oaHide = (now) => { hidden = now; document.dispatchEvent(new Event("visibilitychange")); };
        await (await import("/our-agent/core/config.js")).configured;
        window.history.replaceState(null, "", "/app");
        document.body.insertAdjacentHTML("beforeend", '<div id="workarea"></div>');
      }, status);
      await stopClock(b);
      const said = () => b.page.evaluate(() => window.oaHellos.splice(0));
      await until(async () => {
        await b.page.clock.runFor(250);
        return b.page.evaluate(() => window.oaHellos.length > 0);
      }, 20000, "the first hello");
      return {
        b, lines, said,
        /** Lets `seconds` pass: after how many of them a hello was said, 0 for one that has come since the last pass. */
        async pass(seconds) {
          const from = await b.page.evaluate(() => Date.now());
          await b.page.clock.runFor(seconds * 1000);
          return (await said()).map((at) => Math.round((at - from) / 1000));
        },
        hide: (now) => b.page.evaluate((to) => window.oaHide(to), now),
        answer: (now) => b.page.evaluate((to) => { window.oaStatus = to; }, now),
      };
    };
    const [away, gone] = await Promise.all([load(500), load(404)]);

    // Every wait runs from the one before: the times are 2 s, 8 s, 30 s, 1, 2 and 4 minutes, then always 5.
    await away.said();
    const first = await away.pass(1600);
    const waits = first.map((at, i) => at - (first[i - 1] ?? 0));
    assert.deepEqual(waits.slice(1), [8, 30, 60, 120, 240, 300, 300, 300], `at ${first.join(", ")} s`);
    assert.ok(waits[0] <= 2, `${waits[0]} s after the first`);

    // 1600 s are over: the last one was said at about 1360, so the next one is due in about 60 s.
    const [due] = await away.pass(290);
    assert.ok(due >= 50 && due <= 62, `due after ${due} s`);
    await away.hide(true);
    assert.deepEqual(await away.pass(3 * 3600), [], "three hours in a hidden tab");
    await away.hide(false);
    assert.deepEqual(await away.pass(1), [0], "seen again, an overdue one comes at once");
    assert.deepEqual(await away.pass(100), []);
    await away.hide(true);
    await away.pass(60);
    await away.hide(false);
    const [next, ...more] = await away.pass(200);
    assert.ok(next >= 137 && next <= 140 && !more.length, `seen again before it was due, it comes when it is: ${next}, ${more}`);

    // A question gets through meanwhile, with a hello of its own: then nobody needs this one any more.
    await away.answer(200);
    await away.b.page.evaluate(async (to) => {
      const { beforeQuestion } = await import("/our-agent/core/hello.js");
      await beforeQuestion({ relay: "http://localhost/relay", target: to, chat: "c1" });
    }, target);
    assert.equal((await away.said()).length, 1, "the question's own");
    assert.deepEqual(await away.pass(1200), [], "and none after it");

    assert.equal((await gone.said()).length, 1);
    assert.deepEqual(await gone.pass(3600), [], "404 ends it");
    assert.equal(await gone.b.page.evaluate(() => localStorage.getItem("oa.relay")), null);
    assert.deepEqual([away.lines, gone.lines], [[], []], "nothing is written to the console");
  }, NOBODY),

  check(28, "a try to take an answer up that led to nothing: the next ever later, not from a hidden tab, and one at once when something changes", async (keep) => {
    const b = keep(await openBrowser({ signedIn: false, without: PARTS, config: { name: "49 Pilot", agent_base: "http://agent:6070" } }));
    await b.page.clock.install();
    await b.open("/login");
    await b.page.locator("input").first().waitFor();
    await stopClock(b);
    await b.page.evaluate(async () => {
      const [{ takeUpAgain }, channel] = await Promise.all(["reattach", "channel"].map((name) => import(`/our-agent/core/${name}.js`)));
      // Their chat in small: the panel, its last question, and the draft that says which chat is open.
      document.body.insertAdjacentHTML("beforeend", `<div data-panel-id="right-panel" data-panel-size="30.0"><div id="message-box">
        <div id="group-1"><div class="ml-auto rounded"><div><div><div><span>What moved the fund?</span></div></div></div></div></div></div></div>`);
      localStorage.setItem("copilot", JSON.stringify({ state: { selectedCopilot: { endpoints: { query: "http://agent:6070/v1/query" } } } }));
      window.oaChat = "c1";
      window.oaTries = [];
      window.oaSent = 0;
      window.oaReply = { status: 502 };
      let draft = "";
      window.addEventListener("copilotCommand", ({ detail: { command } }) => {
        draft = typeof command === "function" ? command(draft) : command;
        localStorage.setItem(`copilot-command:me@example.com:${window.oaChat}`, draft);
      });
      window.addEventListener("copilotSubmit", () => { window.oaSent += 1; });
      channel.useFetch(async () => {
        window.oaTries.push(Date.now());
        const { status, ...reply } = window.oaReply;
        return new Response(JSON.stringify(reply), { status });
      });
      let hidden = false;
      Object.defineProperty(document, "hidden", { get: () => hidden });
      window.oaHide = (now) => { hidden = now; document.dispatchEvent(new Event("visibilitychange")); };
      window.oaClose = (now) => { document.querySelector('[data-panel-id="right-panel"]').dataset.panelSize = now ? "0.0" : "30.0"; };
      window.oaEnded = false;
      takeUpAgain([{ run: "r_1", state: "running", chat: "c1", question: "What moved the fund?", delivered: false }],
        { relay: "http://localhost/relay", target: "http://agent:6070/v1/query" }).then(() => { window.oaEnded = true; });
    });
    /** Lets `seconds` pass: after how many seconds of them the server was asked. */
    const pass = async (seconds) => {
      const from = await b.page.evaluate(() => { window.oaTries.length = 0; return Date.now(); });
      await b.page.clock.runFor(seconds * 1000);
      return (await b.page.evaluate(() => window.oaTries)).map((at) => (at - from) / 1000);
    };
    const now = (what) => b.page.evaluate(what);

    const first = await pass(1300);
    // The very first try came at once, when the clock stood.
    const waits = first.map((at, i) => at - (first[i - 1] ?? 0));
    // The page looks once a second, so each may come a second late.
    for (const [i, wait] of [10, 20, 40, 80, 160, 300, 300, 300].entries()) {
      assert.ok(waits[i] >= wait - 0.1 && waits[i] < wait + 1.3, `wait ${i + 1}: ${waits[i]} s for ${wait}, of ${waits.map(Math.round).join(", ")}`);
    }
    assert.equal(waits.length, 8);

    await now(() => window.oaHide(true));
    assert.deepEqual(await pass(3600), [], "an hour in a hidden tab");
    const atOnce = async (what, change) => {
      await now(change);
      const [one, ...more] = await pass(200);
      assert.ok(one < 1.3 && !more.length, `${what}: one try at once, and then the calm again: ${[one, ...more].join(", ")}`);
    };
    await atOnce("seen again", () => window.oaHide(false));
    await atOnce("the chat is closed", () => window.oaClose(true));
    await atOnce("the chat is opened", () => window.oaClose(false));
    await now(() => { window.oaChat = "c2"; });
    assert.deepEqual(await pass(600), [], "another chat with the same words is open");
    await atOnce("its own chat again", () => { window.oaChat = "c1"; });

    // The server can go on, but their app does not send: that led to nothing either.
    await now(() => { window.oaReply = { status: 200, ok: true }; window.oaSent = 0; });
    await atOnce("their app does not send", () => window.oaClose(true));
    assert.equal(await now(() => window.oaSent), 1, "it was told to, once");
    await now(() => { window.oaReply = { status: 404 }; });
    assert.equal(await now(() => window.oaEnded), false);
    await atOnce("404", () => window.oaClose(false));
    assert.equal(await now(() => window.oaEnded), true, "and that ends the search");
  }, NOBODY),

  check(29, "a relay end without the server’s end fails only the stream that broke off", async (keep) => {
    const b = keep(await openBrowser({ signedIn: false }));
    await b.open("/login");
    const got = await b.page.evaluate(async () => {
      const [runs, { on }, { state }] = await Promise.all(["runs", "services", "state"].map((name) => import(`/our-agent/core/${name}.js`)));
      const commits = [];
      on("answer", ({ kind, data }) => { if (kind === "commit") commits.push(data.why); });
      const control = new AbortController();
      const stream = (states, call = false, { signal } = new AbortController()) => {
        const request = { chat: "c", signal };
        runs.begin(request);
        for (const data of states) runs.event(request, "screenState", { v: 1, run: "r", kind: "run", data });
        runs.event(request, "copilotMessageChunk", { delta: "Rates rose." });
        if (call) runs.event(request, "copilotFunctionCall", { function: "get_widget_data" });
        runs.ended(request, "done");
        return [commits.splice(0), state.run.state];
      };
      const running = { state: "running" };
      return [
        stream([running]), stream([{ ...running, moved: true }, running]), stream([]),
        stream([running, { state: "failed" }]), stream([running], true, control), stream([running], false, control),
      ];
    });
    assert.deepEqual(got, [
      [["cut"], "failed"], [["end"], "done"], [["end"], "done"],
      [["end"], "failed"], [["call", "end"], "running"], [["cut"], "failed"],
    ]);
  }, NOBODY),

  check(30, "a blocked page after a reload takes up the answer once and shows Picked up again", async (keep) => {
    const b = keep(await openBrowser());
    const question = "Which position rose?";
    const answer = "Cedarline rose.";
    let lost = null;
    b.agent.play = async (turn) => {
      turn.state("run", { state: "running", label: "Reading positions" });
      if (!lost) {
        lost = turn;
        turn.say("Cedarline");
        await turn.gone;
        return;
      }
      turn.step("Picked up again");
      turn.say(answer);
      await turn.wait(700);
    };
    b.agent.hello = async () => ({ ok: true, runs: lost ? [
      { chat: lost.chat, run: lost.run, state: "running", delivered: false, question },
    ] : [] });
    await b.open("/app");
    await newChat(b);
    await b.ask(question);
    await b.page.locator("[data-oa-answer]", { hasText: "Cedarline" }).waitFor();
    await b.page.addInitScript(() => {
      // Let the submit leave, then occupy the main thread before their app can act on it.
      window.addEventListener("copilotSubmit", (event) => {
        event.stopImmediatePropagation();
        setTimeout(() => {
          const start = performance.now();
          while (performance.now() - start < 4000) { /* their bundle */ }
          window.oaBlocked = performance.now() - start;
          setTimeout(() => window.dispatchEvent(new CustomEvent(event.type, { detail: event.detail })), 50);
        });
      }, { capture: true, once: true });
    });
    await b.reload();
    await b.page.locator("html[data-oa-run=done]").waitFor();
    await b.page.locator("#message-box ._message-content .prose", { hasText: answer }).waitFor();
    assert.ok(await b.page.evaluate(() => window.oaBlocked >= 4000));
    assert.deepEqual(b.agent.resumed, [lost.run]);
    assert.deepEqual(b.agent.questions.map((q) => [q.chat, q.question]), Array(2).fill([lost.chat, question]));
    const text = await b.page.locator("#message-box").innerText();
    for (const words of [question, answer]) assert.equal(text.split(words).length, 2, words);
    assert.ok(b.runs.some(({ label }) => label === "Picked up again"), "the resumed row was shown");
  }),

  check(24, "the harness chooses no account and knows no place of this machine", async () => {
    const here = fileURLToPath(new URL(".", import.meta.url));
    /** Runs node with these arguments, without the variables named: { code, out, err }. */
    const node = (args, without, more = {}) => new Promise((done) => {
      const env = { ...process.env, ...more };
      for (const name of without) delete env[name];
      execFile(process.execPath, args, { env, timeout: 40000 }, (error, out, err) => done({ code: error?.code ?? 0, out, err }));
    });

    // Check 7 is signed out: also a harness that chose an account would not use it here.
    const none = await node([fileURLToPath(import.meta.url), "7"], ["OA_STATE"]);
    assert.deepEqual([none.code, none.out], [1, ""], "without OA_STATE no check runs");
    assert.match(none.err, /^[^\n]*\bOA_STATE\b[^\n]*\n$/, "one line says what to set");

    for (const name of await fs.readdir(path.join(here, "harness"))) {
      const text = await fs.readFile(path.join(here, "harness", name), "utf8");
      assert.doesNotMatch(text, /["'`]\/(home|Users|root|srv|opt)\//, `${name} holds no path of a machine`);
    }

    // A picture goes beside the tests, and Playwright's folder may be written without its last slash.
    const story = `
      import { openBrowser } from ${JSON.stringify(new URL("harness/browser.mjs", import.meta.url).href)};
      const b = await openBrowser({ signedIn: false });
      console.log(await b.shot("core-24"));
      await b.close();
      process.exit(0);`;
    const from = process.env.PLAYWRIGHT_FROM?.replace(/\/+$/, "");
    const shot = await node(["--input-type=module", "-e", story], ["OA_SHOTS"], from ? { PLAYWRIGHT_FROM: from } : {});
    assert.equal(shot.err, "");
    assert.equal(shot.out.trim(), path.join(here, "out/shots/core-24.png"));
    await fs.rm(shot.out.trim());
  }, NOBODY),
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
  const windows = [(await shared.get(shares)?.catch(() => null))?.b, ...open].filter(Boolean);
  const errors = windows.flatMap((b) => b.errors.splice(0));
  if (!problem && errors.length) {
    problem = new Error(`console errors from our files: ${JSON.stringify(errors.slice(0, 3))}`);
  }
  const broken = [];
  if (problem) {
    await windows[0]?.shot(`core-fail-${n}`).catch(() => {});
    for (const b of windows) broken.push(await b.brokenBecause());
  }
  await Promise.all(open.map((b) => b.close().catch(() => {})));
  results.push(!problem);
  const seconds = ((Date.now() - started) / 1000).toFixed(1);
  console.log(`${problem ? "FAIL" : "PASS"} ${n} ${name} (${seconds} s)`);
  if (problem) console.log(`     ${problem.message.split("\n").slice(0, 14).join("\n     ")}`);
  for (const why of broken.filter(Boolean)) console.log(`     ${why}`);
}

const wanted = process.argv.slice(2).map(Number);
const chosen = checks.filter(({ n }) => !wanted.length || wanted.includes(n));
const inTurn = async (list) => { for (const each of list) await perform(each); };
const AT_ONCE = 3;
const signedOut = chosen.filter(({ shares }) => shares === NOBODY);
await Promise.all(Array.from({ length: AT_ONCE }, async () => { while (signedOut.length) await perform(signedOut.shift()); }));
for (const name of Object.keys(SHARED)) {
  await inTurn(chosen.filter(({ shares }) => shares === name));
  await (await shared.get(name)?.catch(() => null))?.b.close();
}
await inTurn(chosen.filter(({ shares }) => !shares));
process.exit(results.length && results.every(Boolean) ? 0 : 1);
