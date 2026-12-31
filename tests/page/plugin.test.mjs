// The Agent Kit widgets without a running FINOS Workspace: first in plugin/test/host.html with a
// stand-in model, then in Workspace's own sealed plugin frame, built from its source.
//
//   node tests/page/plugin.test.mjs
//   node --test-name-pattern=package tests/page/plugin.test.mjs     one part at a time, which stays
//   node --test-name-pattern=host.html tests/page/plugin.test.mjs   short on a heavily loaded machine
//   node --test-name-pattern="chat card" tests/page/plugin.test.mjs
//   node --test-name-pattern=demo tests/page/plugin.test.mjs
//   node --test-name-pattern=frame tests/page/plugin.test.mjs
//
// Needs Chrome, Playwright and Node 22.18 or newer.
//   PLAYWRIGHT_FROM    a folder whose node_modules holds playwright; without it, the folder you run from
//   WORKSPACE_SOURCE   a checkout of FINOS Workspace; without it the checks that need its code are skipped
//   OA_SHOTS           where the screenshots go; without it tests/page/out/shots/
// Nothing is sent anywhere: every page is served from this repository.
// One browser page serves every test in turn, so a run stays short on a busy machine.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, readdirSync } from "node:fs";
import { createRequire } from "node:module";
import { extname, join } from "node:path";
import { after, before, describe, it } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const plugin = fileURLToPath(new URL("../../plugin/", import.meta.url));
const workspace = process.env.WORKSPACE_SOURCE;
const shots = process.env.OA_SHOTS || fileURLToPath(new URL("out/shots/", import.meta.url));
const { chromium } = createRequire(join(process.env.PLAYWRIGHT_FROM || process.cwd(), "/"))("playwright");

// The web app's own code: how it checks artifact data, and the policy of a plugin frame.
const needsWorkspace = !workspace && "set WORKSPACE_SOURCE to a checkout of FINOS Workspace to run this";
const theirs = (path) => join(workspace, "frontend/src/plugins", path);
const { validateDefinition } = workspace ? await import(pathToFileURL(theirs("definition.ts"))) : {};
const { compose, serialize } = workspace ? await import(pathToFileURL(theirs("csp.ts"))) : {};

const read = (path) => readFileSync(join(plugin, path), "utf8");
const json = (path) => JSON.parse(read(path));
const versions = readdirSync(join(plugin, "agent-kit"), { withFileTypes: true }).filter((entry) => entry.isDirectory());
assert.equal(versions.length, 1, "expected one Agent Kit version");
const kit = `agent-kit/${versions[0].name}`;
const { layoutOf, shapesOf, facingOf, formats } = await import(pathToFileURL(join(plugin, kit, "entry.js")));
const manifest = json(`${kit}/plugin.json`);
const widgetOf = (id) => manifest.contributes.widgets.find((widget) => widget.id === id);
const themes = json("test/fixtures/theme.json");
const fixtures = {
  table: json("test/fixtures/table.json"),
  line: json("test/fixtures/chart-line.json"),
  bar: json("test/fixtures/chart-bar.json"),
  area: json("test/fixtures/chart-area.json"),
  kpi: json("test/fixtures/kpi.json"),
};
// Gains, losses and nothing, in money and in percent.
const money = { kind: "money", currency: "USD" };
const losses = {
  columns: [
    { key: "name" },
    { key: "pnl", ...money, signed: true, tone: true },
    { key: "day", kind: "percent", tone: true },
    { key: "cost", ...money },
  ],
  rows: [
    { name: "a", pnl: 128400, day: 1.5, cost: -31270 },
    { name: "b", pnl: -31270, day: -2.41, cost: 5 },
    { name: "c", pnl: 0, day: -0.001, cost: 0 },
  ],
};
const kindOf = { table: "table", line: "chart", bar: "chart", area: "chart", kpi: "kpi" };
const boxOf = { table: "#table", line: "#chart-line", bar: "#chart-bar", area: "#chart-area", kpi: "#kpi" };
// Workspace's chat card: about 340 px wide, the height set by the widget's grid (PluginArtifactFrame).
const chatSize = (kind) => ({ width: 340, height: Math.min(600, Math.max(200, widgetOf(kind).grid.h * 25)) });
const filled = (rows, series) =>
  series.reduce((sum, item) => sum + rows.filter((row) => row[item.column] !== null).length, 0);

const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".json": "application/json" };
let context;
let page;
// Everything the page has complained about since the test began.
const problems = [];

before(async () => {
  mkdirSync(shots, { recursive: true });
  // A context that comes with its page: opening another one is slow on a busy machine.
  context = await chromium.launchPersistentContext("", {
    channel: "chrome",
    headless: true,
    // Wide and tall enough for the whole gallery, so screenshots need no scrolling.
    viewport: { width: 1300, height: 1200 },
  });
  page = context.pages()[0];
  page.setDefaultTimeout(20000);
  page.on("console", (message) => {
    if (["error", "warning"].includes(message.type())) problems.push(message.text());
  });
  page.on("pageerror", (error) => problems.push(String(error)));
  // Only plugin/ is served, and nothing leaves the machine.
  await page.route("**/*", (route) => {
    const url = new URL(route.request().url());
    if (url.host !== "kit.test") return route.abort();
    if (url.pathname === "/blank") return route.fulfill({ contentType: "text/html", body: "<!doctype html><title>.</title>" });
    try {
      return route.fulfill({ body: read(url.pathname.slice(1)), contentType: TYPES[extname(url.pathname)] });
    } catch {
      return route.fulfill({ status: 404, body: "" });
    }
  });
});
after(() => context?.close());

async function open(query = "") {
  await page.goto(`http://kit.test/test/host.html${query}`);
  await page.waitForFunction(() => window.kit);
}

// One widget alone on the host page, drawn and waited for. `release` and friends stay in window.kit.only.
async function show(kind, data, definition, size = { width: 620, height: 380 }) {
  if (!page.url().includes("/test/host.html")) await open();
  await page.evaluate((options) => window.kit.show(options), { kind, data, definition, ...size });
}

// Until the font is in and what follows from a new size has been drawn.
const settled = () =>
  page.evaluate(async () => {
    await document.fonts.ready;
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  });

const texts = (locator) => locator.allTextContents();
// The columns in sight; the place of the "+3" button is no column.
const headers = async () =>
  (await texts(page.locator("thead th:not([hidden], .kit-rest)"))).map((text) => text.replace(/[\u25b2\u25bc]/g, ""));
const firstColumn = () => texts(page.locator("tbody tr td:first-child"));
const sortBy = (label) => page.locator(".kit-sort", { hasText: label }).click();

// The lowest contrast between any piece of text and what is behind it.
const worstContrast = () =>
  page.evaluate(() => {
    const context = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
    const rgba = (color) => {
      context.clearRect(0, 0, 1, 1);
      context.fillStyle = color;
      context.fillRect(0, 0, 1, 1);
      const [r, g, b, a] = context.getImageData(0, 0, 1, 1).data;
      return [r, g, b, a / 255];
    };
    const over = (top, under) => under.map((channel, i) => top[i] * top[3] + channel * (1 - top[3]));
    const light = (color) => {
      const [r, g, b] = color.map((c) => (c / 255 <= 0.04045 ? c / 255 / 12.92 : ((c / 255 + 0.055) / 1.055) ** 2.4));
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    let worst = { ratio: Infinity, text: "", counted: 0 };
    let counted = 0;
    for (const node of document.querySelectorAll(".kit *")) {
      const text = [...node.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join("").trim();
      if (!text || node.closest(".kit-spoken, [hidden]")) continue;
      const chain = [];
      for (let at = node; at; at = at.parentElement) chain.unshift(rgba(getComputedStyle(at).backgroundColor));
      const behind = chain.reduce((under, top) => over(top, under), [0, 0, 0]);
      const style = getComputedStyle(node);
      const color = rgba(node instanceof SVGElement ? style.fill : style.color);
      const [a, b] = [light(over(color, behind)), light(behind)];
      const ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
      counted += 1;
      if (ratio < worst.ratio) worst = { ratio, text };
    }
    return { ...worst, counted };
  });

describe("the package", () => {
  it("chooses whole columns for a width, equal rows for figures, and bars that face each other", () => {
    const text = (keep = false) => ({ kind: "text", keep });
    const number = (keep = false) => ({ kind: "number", keep });
    const columns = [text(), number(), text(true), number(), number()];
    const natural = [120, 90, 140, 90, 90];
    const whole = (room, options) => {
      const layout = layoutOf(columns, natural, room, options);
      const used = layout.widths.reduce((sum, width) => sum + width, layout.more ? 36 : 0);
      assert.ok(used <= room + 0.5 || options?.all, `${used} of ${room}`);
      return layout;
    };
    assert.deepEqual(whole(700).shown, [0, 1, 2, 3, 4]);
    assert.equal(whole(700).more, false);
    assert.deepEqual(whole(500), { ...whole(500), shown: [0, 1, 2, 3], out: [4], more: true });
    assert.deepEqual(whole(330).shown, [0, 2], "the name and the column that stays come first");
    // A number is never squeezed; a text that stays gives way.
    assert.ok(whole(240).widths.every((width) => width >= 78), String(whole(240).widths));
    assert.deepEqual(whole(330, { all: true }).shown, [0, 1, 2, 3, 4]);

    const shapes = { 1: [1], 3: [3, 1], 4: [4, 2, 1], 5: [5, 3, 1], 6: [6, 3, 2, 1], 7: [7, 4, 1], 8: [8, 4, 2, 1] };
    for (const [count, shape] of Object.entries(shapes)) assert.deepEqual(shapesOf(Number(count)), shape, `${count} figures`);

    const side = (...values) => ({ values });
    assert.equal(facingOf([side(5, 3, null), side(-1, 0, -2)]), true);
    assert.equal(facingOf([side(5, -3), side(-1, -2)]), false);
    assert.equal(facingOf([side(5, 3)]), false);

    const fmt = formats("en-US");
    assert.equal(fmt.date("2026-10-23"), "Oct 23, 2026");
    assert.doesNotMatch(fmt.date("2026-10-23", "brief"), /\//);
  });

  it("takes every fixture as artifact data, and its drawing part as a widget's definition", { skip: needsWorkspace }, () => {
    for (const [name, data] of Object.entries({ ...fixtures, losses })) {
      const widget = widgetOf(kindOf[name] ?? "table");
      assert.deepEqual(validateDefinition(data, widget.artifact.data), [], `${name}: artifact data`);
      const { rows, ...how } = data;
      assert.deepEqual(validateDefinition(how, widget.handles[0].definition), [], `${name}: definition`);
      assert.notDeepEqual(validateDefinition({ ...data, color: "red" }, widget.artifact.data), []);
    }
  });

  it("loads its font first and carries the font's licence", () => {
    assert.equal(manifest.entry.styles[0], "fonts/montserrat.css");
    const licence = read(`${kit}/fonts/OFL.txt`);
    assert.match(licence, /Copyright 2011 The Montserrat Project Authors/);
    assert.match(licence, /SIL OPEN FONT LICENSE Version 1\.1/);
  });

  it("carries the app's own font, byte for byte", { skip: needsWorkspace }, () => {
    const embedded = /data:font\/woff2;base64,([^"]+)/.exec(read(`${kit}/fonts/montserrat.css`))[1];
    const theirFile = join(workspace, "website/src/css/fonts/montserrat-latin-wght-normal.woff2");
    assert.ok(Buffer.from(embedded, "base64").equals(readFileSync(theirFile)));
  });
});

// What a drawn widget must hold; `at` is its box on the host page, or the frame it is in.
const drawn = {
  async table(at, data) {
    assert.equal(await at.locator("tbody tr").count(), data.rows.length);
    assert.equal(await at.locator("thead th:not(.kit-rest)").count(), data.columns.length);
  },
  async line(at, data) {
    assert.equal(await at.locator("g.kit-series").count(), data.series.length);
    const points = await at.locator("path.kit-line").evaluateAll((paths) => paths.map((p) => p.getAttribute("d").match(/[ML]/g).length));
    assert.deepEqual(points, data.series.map(() => data.rows.length));
    assert.deepEqual(await texts(at.locator(".kit-legend li")), data.series.map((item) => item.name));
  },
  async bar(at, data) {
    assert.equal(await at.locator("g.kit-series").count(), data.series.length);
    assert.equal(await at.locator("path.kit-bar").count(), filled(data.rows, data.series));
    assert.equal(await at.locator(".kit-x").count(), data.rows.length);
  },
  async area(at, data) {
    assert.equal(await at.locator("path.kit-area").count(), data.series.length);
    assert.equal(await at.locator(".kit-legend").count(), 0, "one series needs no legend");
  },
  async kpi(at, data) {
    assert.deepEqual(await texts(at.locator(".kit-label")), data.rows.map((row) => row.label));
  },
};

describe("host.html", () => {
  for (const mode of ["dark", "light"]) {
    it(`${mode}: every fixture, drawn at no size and then resized, holds what the fixture says`, async () => {
      problems.length = 0;
      await open(`?mode=${mode}&w=0&h=0`);
      assert.equal(await page.locator(".kit-plot svg").count(), 0, "nothing is plotted without a size");
      await page.evaluate(() => window.kit.resize(620, 380));
      await page.waitForFunction(() => document.querySelectorAll(".kit-plot svg").length === 3);
      await Promise.all(Object.entries(fixtures).map(([name, data]) => drawn[name](page.locator(boxOf[name]), data)));

      const [r, g, b] = themes[mode].tokens.background.match(/\w\w/g).map((pair) => parseInt(pair, 16));
      const painted = await page.locator(".kit").evaluateAll((all) => all.map((node) => getComputedStyle(node).backgroundColor));
      assert.deepEqual(painted, Array(5).fill(`rgb(${r}, ${g}, ${b})`));
      const contrast = await worstContrast();
      assert.ok(contrast.counted > 40 && contrast.ratio >= 4.5, JSON.stringify(contrast));

      const cards = await page.evaluate(
        (selectors) => selectors.map((at) => document.querySelector(at).getBoundingClientRect().toJSON()),
        ["#table", "#chart-line", "#kpi"],
      );
      for (const [index, kind] of ["table", "chart", "kpi"].entries())
        await page.screenshot({ path: join(shots, `plugin-${kind}-${mode}.png`), clip: cards[index] });
      assert.deepEqual(problems, []);
    });
  }

  it("table: formats by kind, sorts with blanks last, and hands every row to the agent", async () => {
    problems.length = 0;
    await show("table", fixtures.table, undefined, { width: 900, height: 380 });
    assert.deepEqual(await texts(page.locator("tbody tr").first().locator("td:not(.kit-rest)")), [
      "NVLQ", "Northvale Logic", "Technology", "$9,412,300", "7.9%", "+$128,400", "Jan 6, 2027",
    ]);
    const header = (label) => page.locator("th", { hasText: label });
    assert.equal(await header("Weight").getAttribute("aria-sort"), "descending");
    await sortBy("Weight");
    assert.equal((await firstColumn())[0], "KSTL");
    await sortBy("Weight");
    assert.deepEqual(await firstColumn(), fixtures.table.rows.map((row) => row.symbol), "third press: as sent");

    const blank = fixtures.table.rows.filter((row) => !row.reports).map((row) => row.symbol).sort();
    for (const [first, direction] of [["CDLN", "ascending"], ["IVYB", "descending"]]) {
      await sortBy("Reports");
      assert.equal(await header("Reports").getAttribute("aria-sort"), direction);
      const symbols = await firstColumn();
      assert.equal(symbols[0], first);
      assert.deepEqual(symbols.slice(-blank.length).sort(), blank);
    }

    // A refresh or a theme switch keeps the reader's order.
    await sortBy("Symbol");
    const other = (await page.locator(".kit").getAttribute("data-mode")) === "dark" ? "light" : "dark";
    await page.evaluate((theme) => window.kit.only.model.set("theme", theme), themes[other]);
    assert.equal(await page.locator(".kit").getAttribute("data-mode"), other);
    assert.equal((await firstColumn())[0], "ALDR");

    assert.deepEqual(await page.evaluate(() => window.kit.only.exports.copilotRows()), fixtures.table.rows);
    assert.deepEqual(problems, []);
  });

  it("chart: reads out values by pointer and keys, has a table view, follows its size", async () => {
    problems.length = 0;
    await show("chart", fixtures.line);
    const tip = page.locator(".kit-tip");
    const plot = page.locator(".kit-plot");
    await plot.locator("svg").waitFor();
    await plot.focus();
    await page.keyboard.press("End");
    const last = fixtures.line.rows.at(-1);
    const reading = await tip.innerText();
    for (const part of ["Dec 29, 2026", "Harbor Lane", last.fund.toFixed(1), "Benchmark", last.benchmark.toFixed(1)])
      assert.ok(reading.includes(part), `${part} in ${reading}`);
    assert.match(await page.locator("[aria-live]").textContent(), /^Dec 29, 2026: Harbor Lane /);
    await page.keyboard.press("Home");
    assert.ok((await tip.innerText()).includes("Nov 16, 2026"));
    await page.keyboard.press("Escape");
    assert.equal(await tip.isVisible(), false);
    const box = await plot.boundingBox();
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    assert.equal(await tip.isVisible(), true);

    // The button names the view it leads to.
    await page.getByRole("button", { name: "Table" }).click();
    assert.equal(await page.locator("tbody tr").count(), fixtures.line.rows.length);
    assert.deepEqual(await headers(), ["Date", "Harbor Lane", "Benchmark"]);
    assert.equal(await page.getByRole("button", { name: "Table" }).count(), 0);
    await page.getByRole("button", { name: "Chart" }).click();
    await plot.locator("svg").waitFor();

    // At a small and a large size the drawing follows its card and keeps every label inside.
    for (const [width, height] of [[360, 240], [820, 500]]) {
      await page.evaluate(([w, h]) => Object.assign(window.kit.only.box.style, { width: `${w}px`, height: `${h}px` }), [width, height]);
      await page.waitForFunction((w) => {
        const at = document.querySelector(".kit-plot");
        const drawing = Number(at.querySelector("svg")?.getAttribute("width"));
        return drawing === at.clientWidth && drawing > w - 60 && drawing <= w;
      }, width);
      const outside = await plot.evaluate((node) => {
        const frame = node.querySelector("svg").getBoundingClientRect();
        return [...node.querySelectorAll("text")]
          .map((text) => ({ text: text.textContent, box: text.getBoundingClientRect() }))
          .filter(({ box }) => box.left < frame.left - 1 || box.right > frame.right + 1 || box.bottom > frame.bottom + 1)
          .map(({ text }) => text);
      });
      assert.deepEqual(outside, [], `${width}x${height}`);
    }
    assert.deepEqual(problems, []);
  });

  it("writes a loss with a true minus sign ahead of the currency, and tones gains and losses", async () => {
    problems.length = 0;
    await show("table", losses);
    await page.evaluate((theme) => window.kit.only.model.set("theme", theme), themes.dark);
    const written = () => page.locator("tbody tr").evaluateAll((all) => all.map((tr) => [...tr.cells].slice(0, 4).map((td) => td.textContent)));
    assert.deepEqual(await written(), [
      ["a", "+$128,400", "1.50%", "\u2212$31,270"],
      ["b", "\u2212$31,270", "\u22122.41%", "$5"],
      ["c", "$0", "0.00%", "$0"],
    ]);

    // Green and red are the theme's own; nothing that rounds to zero, and no column not asked, has either.
    const rgb = (hex) => `rgb(${hex.match(/\w\w/g).map((pair) => parseInt(pair, 16)).join(", ")})`;
    const { "alert-success": up, "alert-error": down, foreground } = themes.dark.tokens;
    const [good, bad, plain] = [up, down, foreground].map(rgb);
    const colors = await page.locator("tbody tr").evaluateAll((all) =>
      all.map((tr) => [...tr.cells].slice(0, 4).map((td) => getComputedStyle(td).color)),
    );
    assert.deepEqual(colors, [
      [plain, good, good, plain],
      [plain, bad, bad, plain],
      [plain, plain, plain, plain],
    ]);

    // Also where the language writes the currency first.
    await page.evaluate((theme) => window.kit.only.model.set("theme", theme), { ...themes.dark, locale: "nl-NL" });
    assert.equal((await written())[1][1], "\u2212$\u00a031.270");

    await show("kpi", [{ label: "Day P&L", value: -402310, kind: "money", currency: "USD", change: -61200, change_kind: "money" }]);
    assert.equal(await page.locator(".kit-number").textContent(), "\u2212$402K");
    assert.equal(await page.locator(".kit-change [aria-hidden]").textContent(), "\u25bc \u2212$61,200");
    assert.deepEqual(problems, []);
  });

  it("signs and tones each figure using the table colors in both themes", async () => {
    const rows = [
      { label: "Gain", value: 125, signed: true, tone: true },
      { label: "Loss", value: -25, signed: true, tone: true },
      { label: "Zero", value: 0, signed: true, tone: true },
      { label: "Rounded", value: -0.001, decimals: 2, signed: true, tone: true },
      { label: "Plain", value: 25 },
    ];
    for (const mode of ["dark", "light"]) {
      await open(`?mode=${mode}`);
      await show("table", losses);
      const tableColors = await page.locator("tbody tr").evaluateAll((all) =>
        all.map((tr) => [...tr.cells].map((td) => getComputedStyle(td).color)),
      );
      await show("kpi", rows);
      assert.deepEqual(await texts(page.locator(".kit-number")), ["+125", "\u221225", "0", "0.00", "25"]);
      const colors = await page.locator(".kit-number").evaluateAll((all) => all.map((node) => getComputedStyle(node).color));
      assert.deepEqual(colors, [tableColors[0][1], tableColors[1][1], tableColors[2][1], tableColors[2][1], tableColors[2][1]]);
      const contrast = await worstContrast();
      assert.ok(contrast.ratio >= 4.5, JSON.stringify(contrast));
    }
    assert.deepEqual(problems, []);
  });

  it("writes one chart's numbers one way, short or in full", async () => {
    problems.length = 0;
    const bars = (values) => ({
      type: "bar",
      x: "sector",
      series: [{ column: "pnl" }],
      kind: "money",
      currency: "USD",
      rows: values.map((pnl, i) => ({ sector: `S${i}`, pnl })),
    });
    const labels = () => texts(page.locator(".kit-value"));
    const ticks = () => texts(page.locator(".kit-tick:not(.kit-x)"));

    await show("chart", bars([333300, 27300, -88400, -31270, -15900, 56100]));
    assert.deepEqual(await labels(), ["$333.3K", "$27.3K", "\u2212$88.4K", "\u2212$31.3K", "\u2212$15.9K", "$56.1K"]);
    for (const tick of await ticks()) assert.match(tick, /^(\$0|\u2212?\$[\d.]+K)$/);

    await show("chart", bars([56100, 27300, -15900]));
    assert.deepEqual(await labels(), ["$56,100", "$27,300", "\u2212$15,900"]);
    for (const tick of await ticks()) assert.match(tick, /^\u2212?\$[\d,]+$/);
    assert.deepEqual(problems, []);
  });

  it("draws every part in the app's own font", async () => {
    problems.length = 0;
    const cdp = await context.newCDPSession(page);
    await cdp.send("DOM.enable");
    await cdp.send("CSS.enable");
    // The fonts that were really used to draw a node's text, leaving the system's out.
    const drawnWith = async (selector) => {
      const { root } = await cdp.send("DOM.getDocument");
      const { nodeId } = await cdp.send("DOM.querySelector", { nodeId: root.nodeId, selector });
      const { fonts } = await cdp.send("CSS.getPlatformFontsForNode", { nodeId });
      // Chrome names the variable font after its thinnest instance.
      return fonts.filter((font) => font.isCustomFont).map((font) => font.familyName.split(" ")[0]);
    };
    for (const [kind, data, selectors] of [
      ["table", fixtures.table, [".kit-title", "tbody td"]],
      ["chart", fixtures.line, [".kit-legend li span:last-child", ".kit-tick"]],
      ["kpi", fixtures.kpi, [".kit-number"]],
    ]) {
      await show(kind, data);
      await settled();
      for (const selector of selectors) assert.deepEqual(await drawnWith(selector), ["Montserrat"], selector);
    }
    await cdp.detach();
    assert.deepEqual(problems, []);
  });

  it("keeps the keyboard's focus ring off the axis name", async () => {
    problems.length = 0;
    await show("chart", fixtures.line, undefined, chatSize("chart"));
    await settled();
    await page.mouse.move(0, 0);
    // The whole pixels inside the name's box.
    const box = await page.locator(".kit-axis-name").first().boundingBox();
    const [x, y] = [Math.ceil(box.x), Math.ceil(box.y)];
    const clip = { x, y, width: Math.floor(box.x + box.width) - x, height: Math.floor(box.y + box.height) - y };
    const without = await page.screenshot({ clip });
    await page.locator(".kit-toggle").focus();
    const plot = page.locator(".kit-plot");
    for (let i = 0; i < 4 && !(await plot.evaluate((node) => node.matches(":focus-visible"))); i += 1)
      await page.keyboard.press("Tab");
    assert.equal(await plot.evaluate((node) => getComputedStyle(node).outlineStyle), "solid");
    assert.ok(without.equals(await page.screenshot({ clip })), "the ring runs through the axis name");
    assert.deepEqual(problems, []);
  });

  it("takes a backend's plain rows with the drawing part from widgets.json", async () => {
    problems.length = 0;
    const { rows, ...how } = fixtures.line;
    await show("chart", rows, how);
    await page.locator(".kit-plot svg").waitFor();
    await drawn.line(page, fixtures.line);
    assert.equal(await page.evaluate(async () => (await window.kit.only.exports.copilotRows()).length), rows.length);

    await show(
      "kpi",
      [{ name: "Fees", amount: 1250000, delta: 4.25 }],
      { label: "name", value: "amount", change: "delta", kind: "money", currency: "EUR", good: "down" },
    );
    assert.deepEqual(await texts(page.locator(".kit-label, .kit-number")), ["Fees", "\u20ac1.25M"]);
    assert.deepEqual(await texts(page.locator(".kit-change.kit-bad > span")), ["\u25b2 +4.25%", "up +4.25%"]);
    assert.deepEqual(problems, []);
  });

  it("keeps the labels of a row of figures level, though one tile has less to say", async () => {
    problems.length = 0;
    await show("kpi", fixtures.kpi);
    await settled();
    // How many labels stand on each line of tiles: six figures, in rows of the same number.
    const rows = () =>
      page.locator(".kit-label").evaluateAll((all) => {
        const lines = {};
        for (const node of all) lines[Math.round(node.getBoundingClientRect().top)] = (lines[Math.round(node.getBoundingClientRect().top)] ?? 0) + 1;
        return Object.values(lines);
      });
    assert.deepEqual(await rows(), [2, 2, 2]);
    await show("kpi", fixtures.kpi, undefined, { width: 620, height: 220 });
    await settled();
    assert.deepEqual(await rows(), [3, 3]);
    assert.deepEqual(problems, []);
  });

  it("says what is wrong with data it cannot draw, and never reads data as markup", async () => {
    problems.length = 0;
    const said = async (kind, data) => {
      await show(kind, data);
      return page.locator(".kit").innerText();
    };
    assert.match(await said("table", null), /No data to show\./);
    assert.match(await said("chart", { title: "Empty", type: "line", x: "d", series: [], rows: [] }), /Empty\s+No data to show\./);
    assert.match(await said("table", "not rows"), /not a list of rows/);
    assert.match(await said("chart", [{ name: "a", note: "b" }]), /no numbers in this data/);
    assert.match(await said("kpi", [{ label: "a" }]), /no figures in this data/);

    const many = Object.fromEntries(Array.from({ length: 8 }, (_, i) => [`s${i}`, i + 1]));
    assert.match(await said("chart", [{ day: "2026-12-28", ...many }, { day: "2026-12-29", ...many }]), /2 more series are in the table view/);
    assert.equal(await page.locator("g.kit-series").count(), 6);
    const ten = Array.from({ length: 10 }, (_, i) => ({ label: `f${i}`, value: i }));
    assert.match(await said("kpi", ten), /2 more figures are not shown\./);
    assert.equal(await page.locator(".kit-figure").count(), 8);

    const markup = '<img src="x" onerror="document.title=1">';
    for (const [kind, data] of [
      ["table", { title: markup, rows: [{ [markup]: markup }] }],
      ["chart", { title: markup, x: markup, series: [{ column: "v", name: markup }, { column: "w" }], rows: [{ [markup]: markup, v: 1, w: 2 }] }],
      ["kpi", [{ label: markup, value: markup, note: markup }]],
    ]) {
      assert.ok((await said(kind, data)).includes(markup), `${kind} shows the text`);
      assert.equal(await page.locator(".kit img").count(), 0);
    }
    assert.deepEqual(problems, []);
  });

  it("lets go of the model and the page when the widget is closed", async () => {
    problems.length = 0;
    await show("chart", fixtures.line);
    const left = await page.evaluate(() => {
      const { release, controller, model, box } = window.kit.only;
      release();
      controller.abort();
      return { listening: model.listening(), nodes: box.childElementCount };
    });
    assert.deepEqual(left, { listening: 0, nodes: 0 });
    assert.deepEqual(problems, []);
  });
});

describe("chat card", () => {
  // What of an element's content is out of sight.
  const hidden = (selector) =>
    page.locator(selector).evaluate((node) => ({
      right: Math.max(0, node.scrollWidth - node.clientWidth),
      below: Math.max(0, node.scrollHeight - node.clientHeight),
    }));
  const overlapping = () =>
    page.locator(".kit-x").evaluateAll((all) => {
      const boxes = all.map((node) => [node.textContent, node.getBoundingClientRect()]);
      return boxes.flatMap(([name, a], i) =>
        boxes
          .slice(i + 1)
          .filter(([, b]) => a.left < b.right && b.left < a.right && a.top < b.bottom - 1 && b.top < a.bottom - 1)
          .map(([other]) => `${name} / ${other}`),
      );
    });
  // The widget at the chat card's size, on the card's color, saved as plugin-chat-<name>-<mode>.png.
  async function shoot(name, kind, data, mode) {
    await show(kind, data, undefined, chatSize(kind));
    await page.evaluate((theme) => {
      window.kit.only.model.set("theme", theme);
      document.body.style.background = theme.tokens.card;
    }, themes[mode]);
    await settled();
    const { x, y, width, height } = await page.locator(".box").boundingBox();
    const clip = { x: x - 8, y: y - 8, width: width + 16, height: height + 16 };
    await page.screenshot({ path: join(shots, `plugin-chat-${name}-${mode}.png`), clip });
  }

  for (const mode of ["dark", "light"]) {
    it(`${mode}: the figures are in sight, every bar is named, nothing is cut off`, async () => {
      problems.length = 0;
      await shoot("table", "table", fixtures.table, mode);
      // Whole columns only, what names the row first, long words last; the head says how many are out.
      assert.deepEqual(await headers(), ["Symbol", "Market value", "Weight", "Day P&L"]);
      assert.deepEqual(await hidden(".kit-scroll"), { right: 0, below: await page.locator(".kit-scroll").evaluate((node) => node.scrollHeight - node.clientHeight) });
      const more = page.locator(".kit-columns");
      assert.equal(await more.textContent(), "+3");
      assert.match(await more.getAttribute("title"), /^Show 3 more columns: Company, Sector, Reports$/);

      await shoot("chart", "chart", fixtures.line, mode);
      await shoot("bar", "chart", fixtures.bar, mode);
      assert.deepEqual(await texts(page.locator(".kit-x")), fixtures.bar.rows.map((row) => row.sector));
      assert.deepEqual(await overlapping(), []);

      await shoot("kpi", "kpi", { ...fixtures.kpi, rows: fixtures.kpi.rows.slice(0, 4) }, mode);
      assert.deepEqual(await hidden(".kit-figures"), { right: 0, below: 0 });
      assert.equal(await page.locator(".kit-note").first().isVisible(), true);
      assert.deepEqual(problems, []);
    });
  }

  it("holds what the agent is told it holds: five columns, four figures; more figures stand tighter, uncut", async () => {
    problems.length = 0;
    assert.match(widgetOf("table").artifact.description, /at most 5 columns/);
    assert.match(widgetOf("kpi").artifact.description, /4 fit a chat card/);
    const columns = fixtures.table.columns.filter((column) => !["name", "sector"].includes(column.key));
    await show("table", { ...fixtures.table, columns }, undefined, chatSize("table"));
    await settled();
    assert.equal((await hidden(".kit-scroll")).right, 0);

    await show("kpi", fixtures.kpi, undefined, chatSize("kpi"));
    await settled();
    assert.equal(await page.locator(".kit-figure").count(), 6);
    assert.deepEqual(await hidden(".kit-figures"), { right: 0, below: 0 });
    await show("kpi", fixtures.kpi, undefined, { width: 340, height: 170 });
    await settled();
    assert.deepEqual(await hidden(".kit-figures"), { right: 0, below: 0 });
    assert.equal(await page.locator(".kit-note").first().isVisible(), false, "the notes give way first");
    assert.deepEqual(problems, []);
  });

  // Workspace's chat gives every table the same height, whatever it holds (PluginArtifactFrame).
  it("uses the height the chat gives it: rows open up, none is cut, what is left stands above and below", async () => {
    problems.length = 0;
    const columns = [{ key: "name", label: "Name" }, { key: "value", label: "Market value", kind: "money", currency: "USD" }];
    const rows = Array.from({ length: 30 }, (_, i) => ({ name: `Company ${i + 1}`, value: 21504910 - i * 1000 }));
    const measured = async (count, data = { title: "Positions", columns, rows: rows.slice(0, count) }, kind = "table") => {
      await show(kind, data, undefined, { ...chatSize(kind), width: 366 });
      await settled();
      return page.evaluate(() => {
        const card = document.querySelector(".kit").getBoundingClientRect();
        const scroller = document.querySelector(".kit-scroll")?.getBoundingClientRect();
        const all = [...document.querySelectorAll("tbody tr, .kit-figure")].map((node) => node.getBoundingClientRect());
        const seen = scroller ? all.filter((row) => row.top < scroller.bottom - 1.5) : all;
        return {
          rows: seen.length,
          row: Math.round(all[0].height),
          cut: seen.some((row) => row.bottom > (scroller ?? card).bottom + 1.5),
          above: Math.round(document.querySelector(".kit-title").getBoundingClientRect().top - card.top),
          below: Math.round(card.bottom - (document.querySelector(".kit-count:not([hidden])")?.getBoundingClientRect().bottom ?? seen.at(-1).bottom)),
        };
      });
    };
    for (const count of [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 14, 30]) {
      const card = await measured(count);
      const words = `${count} rows: ${JSON.stringify(card)}`;
      assert.equal(card.cut, false, words);
      assert.ok(card.row >= 24 && card.row <= 42, words);
      // A margin like any other, or the same room above as below.
      assert.ok(card.below <= 40 || Math.abs(card.above - card.below) <= 12, words);
      if (count <= 8) assert.equal(card.rows, count, words);
    }
    const one = await measured(1, { title: "Today", rows: [{ label: "Net asset value", value: 250000000 }] }, "kpi");
    assert.ok(Math.abs(one.above - one.below) <= 12, JSON.stringify(one));
    // On a dashboard, where the reader sets the card's height, rows keep their own.
    await show("table", rows.slice(0, 3), { columns }, { width: 366, height: 300 });
    await settled();
    assert.ok((await page.locator("tbody tr").first().evaluate((row) => row.offsetHeight)) < 30);
    assert.deepEqual(problems, []);
  });

  it("keeps the name of a row in front, and the given order once the card is wide", async () => {
    problems.length = 0;
    const columns = ["rank", "company", "sector", "value"].map((key) => ({ key }));
    const company = "Hearthstone Homes and Building Supplies";
    await show("table", { columns, rows: [{ rank: 1, company, sector: "Consumer staples", value: 3870220 }] }, undefined, chatSize("table"));
    await settled();
    assert.deepEqual(await headers(), ["Rank", "Company", "Value"]);

    await page.evaluate(() => (window.kit.only.box.style.width = "900px"));
    await page.waitForFunction(() => document.querySelector("th.kit-rest").hidden);
    assert.deepEqual(await headers(), ["Rank", "Company", "Sector", "Value"]);

    // Long names along a line are cut to their place, not pushed into each other.
    const names = ["Northvale Logic", "Birchcroft Power", "Cedarline Networks", "Dunmore Therapeutics", "Glassen Materials"];
    const data = { type: "line", x: "name", series: [{ column: "v" }], rows: names.map((name, v) => ({ name, v })) };
    await show("chart", data, undefined, chatSize("chart"));
    await settled();
    assert.equal(await page.locator(".kit-x").count(), names.length);
    assert.deepEqual(await overlapping(), []);
    assert.deepEqual(problems, []);
  });
});

// The demo fund's real rows, at the widths its dashboards have: half a dashboard beside the chat, a
// whole one beside it, and a whole one without it. Saved as kit-demo-<width>-<mode>.png.
describe("the demo's widgets", () => {
  const demo = json("test/fixtures/demo.json");
  const card = (id) => page.locator(`[data-widget="${id}"]`);

  it("their definitions and rows are what the package takes", { skip: needsWorkspace }, () => {
    for (const { id, kind, definition, data } of demo) {
      assert.deepEqual(validateDefinition(definition, widgetOf(kind).handles[0].definition), [], id);
      const whole = { ...definition, rows: data };
      assert.deepEqual(validateDefinition(whole, widgetOf(kind).artifact.data), [], `${id}: with its rows`);
    }
  });

  for (const width of [350, 710, 1400])
    for (const mode of ["dark", "light"])
      it(`${width} px, ${mode}: nothing is cut, no half column, no half row, one way to write a date`, async () => {
        problems.length = 0;
        await page.setViewportSize({ width: Math.max(1100, width + 24), height: 1200 });
        await open(`?set=demo&w=${width}&mode=${mode}`);
        await settled();
        await page.screenshot({ path: join(shots, `kit-demo-${width}-${mode}.png`), fullPage: true });

        const faults = await page.evaluate(() => {
          const found = [];
          for (const section of document.querySelectorAll(".card")) {
            const say = (what) => found.push(`${section.dataset.widget}: ${what}`);
            const words = section.innerText;
            if (/\d+\/\d+\/\d+|\d{4}-\d{2}-\d{2}/.test(words)) say(`a date in figures: ${/\S*(\d+\/\d+\/\d+|\d{4}-\d{2}-\d{2})/.exec(words)[0]}`);
            const scroller = section.querySelector(".kit-scroll");
            if (scroller) {
              const box = scroller.getBoundingClientRect();
              if (scroller.scrollWidth > scroller.clientWidth) say("columns run out of the card");
              const figures = [...section.querySelectorAll("td.kit-num:not([hidden])")];
              if (!figures.length && !/filings|calendar/.test(section.dataset.widget)) say("no figures were looked at");
              for (const cell of figures) if (cell.scrollWidth > cell.clientWidth + 1) say(`a figure is cut: ${cell.textContent}`);
              const rows = [...section.querySelectorAll("tbody tr")].map((row) => row.getBoundingClientRect());
              const half = rows.find((row) => row.top < box.bottom - 1.5 && row.bottom > box.bottom + 1.5);
              if (half) say("a row is cut through");
              // Where the letters of a column's name end, not its box.
              const endOf = (th) => {
                const letters = document.createRange();
                letters.selectNodeContents(document.createTreeWalker(th, NodeFilter.SHOW_TEXT).nextNode());
                return Math.round(letters.getBoundingClientRect().bottom * 10) / 10;
              };
              const heads = [...section.querySelectorAll("thead th:not([hidden], .kit-rest)")].map(endOf);
              const rest = section.querySelector("thead .kit-rest:not([hidden])");
              if (rest && Math.abs(endOf(rest) - heads[0]) > 1) say(`the button for more columns is not level: ${endOf(rest)}, ${heads[0]}`);
              if (heads.length < 2 || heads.some((bottom) => Math.abs(bottom - heads[0]) > 0.6)) say(`headers are not level: ${heads}`);
            }
            const list = section.querySelector(".kit-figures");
            if (list) {
              if (list.scrollHeight > list.clientHeight) say("the figures are cut");
              const lines = {};
              for (const tile of list.children) lines[tile.offsetTop] = (lines[tile.offsetTop] ?? 0) + 1;
              if (new Set(Object.values(lines)).size !== 1) say(`rows of ${Object.values(lines)}`);
              for (const part of list.querySelectorAll(".kit-label, .kit-number, .kit-note"))
                if (part.offsetHeight && part.scrollWidth > part.clientWidth) say(`cut: ${part.textContent}`);
            }
            const svg = section.querySelector(".kit-plot svg");
            if (svg) {
              const frame = svg.getBoundingClientRect();
              for (const label of svg.querySelectorAll("text")) {
                const box = label.getBoundingClientRect();
                if (box.left < frame.left - 1 || box.right > frame.right + 1) say(`outside the plot: ${label.textContent}`);
                if (label.textContent.includes("\u2026")) say(`shortened: ${label.textContent}`);
              }
            }
          }
          return found;
        });
        assert.deepEqual(faults, []);

        // What carries the meaning is in sight at every width.
        const inSight = async (id) =>
          (await texts(card(id).locator("thead th:not([hidden], .kit-rest)"))).map((label) => label.replace(/[\u25b2\u25bc]/g, ""));
        const limits = await inSight("portfolio/limits");
        assert.deepEqual(limits.filter((label) => label !== "Applies to").slice(0, 3), ["Limit", "Status", "Used"]);
        const names = await card("portfolio/limits").locator("tbody td:first-child, tbody th").evaluateAll((all) => all.filter((cell) => cell.scrollWidth > cell.clientWidth).map((cell) => cell.textContent));
        assert.deepEqual(names, [], "the limits are named in full");
        assert.deepEqual(await texts(card("portfolio/limits").locator("td .kit-bad, td.kit-bad")), ["breach", "breach"]);
        assert.ok((await inSight("portfolio/trades")).includes("Action"));
        assert.ok((await inSight("portfolio/positions")).includes("Market value"));
        assert.ok((await inSight("portfolio/holdings_calendar")).includes("Time of day"));
        const sectors = demo.find(({ id }) => id === "portfolio/sector_exposure").data.map((row) => row.sector);
        const shown = await texts(card("portfolio/sector_chart").locator("svg text"));
        for (const sector of sectors) assert.ok(shown.includes(sector), `${sector} in full beside its bars`);
        assert.match(await card("portfolio/fund_summary").innerText(), /\u2212\$6\.5M/);

        // Where columns are left out, the foot says so, and the fade shows only while more is to the right.
        const quotes = card("market/quotes");
        const total = demo.find(({ id }) => id === "market/quotes").definition.columns.length;
        const some = (await inSight("market/quotes")).length;
        assert.equal((await quotes.locator(".kit-count").textContent()).includes(`${some} of ${total} columns`), some < total);
        assert.equal(await page.locator(".kit-more").count(), 0);
        if (some < total) {
          await quotes.locator(".kit-columns").click();
          await settled();
          assert.equal((await inSight("market/quotes")).length, total);
          assert.equal(await quotes.locator(".kit-more").count(), 1);
          await quotes.locator(".kit-scroll").evaluate((node) => (node.scrollLeft = node.scrollWidth));
          await page.waitForFunction(() => !document.querySelector(".kit-more"));
          await quotes.locator(".kit-columns").click();
          assert.equal((await inSight("market/quotes")).length, some);
        }
        assert.deepEqual(problems, []);
      });

  it("marks the chosen company in the list of all, and brings it into sight", async () => {
    problems.length = 0;
    const { definition, data, height } = demo.find(({ id }) => id === "research/risk_figures");
    // The last one, which is out of sight at first.
    const { ticker } = data.at(-1);
    const rows = data.map((row) => ({ ...row, chosen: row.ticker === ticker }));
    await show("table", rows, definition, { width: 710, height });
    await settled();
    const marked = page.locator("tr.kit-marked");
    assert.equal(await marked.count(), 1);
    assert.equal(await marked.locator("td").first().textContent(), ticker);
    assert.equal(await marked.getAttribute("aria-current"), "true");
    const inSight = () =>
      page.waitForFunction(() => {
        const box = document.querySelector(".kit-scroll").getBoundingClientRect();
        const row = document.querySelector("tr.kit-marked").getBoundingClientRect();
        return row.top >= box.top && row.bottom <= box.bottom + 1;
      }, null, { timeout: 3000 });
    await inSight();

    // Another company, with the app's further updates while the table is still on its way there.
    await show("table", data, definition, { width: 710, height });
    await settled();
    await page.evaluate(async (rows) => {
      const { model } = window.kit.only;
      model.set("data", rows);
      for (const wait of [30, 60]) {
        await new Promise((resolve) => setTimeout(resolve, wait));
        model.set("definition", model.get("definition"));
      }
    }, rows);
    await inSight();
    // Once there, a reader who scrolls away is left alone.
    await page.waitForTimeout(500);
    await page.evaluate(() => (document.querySelector(".kit-scroll").scrollTop = 0));
    await settled();
    await page.evaluate(() => window.kit.only.model.set("definition", window.kit.only.model.get("definition")));
    await settled();
    assert.equal(await page.locator(".kit-scroll").evaluate((node) => node.scrollTop), 0);

    // A card that has no size yet when the company is chosen.
    await show("table", rows, definition, { width: 0, height: 0 });
    await page.evaluate((h) => Object.assign(window.kit.only.box.style, { width: "710px", height: `${h}px` }), height);
    await page.waitForFunction(() => document.querySelector(".kit-scroll").clientHeight > 100);
    await inSight();
    assert.deepEqual(problems, []);
  });
});

// Workspace puts a plugin in a sandboxed frame with no network and talks to it over a message
// channel. This is that frame, built from Workspace's policy and shell script.
describe("Workspace's sealed frame", () => {
  let srcdoc;
  before(async () => {
    if (!workspace) return;
    const shell = readFileSync(theirs("shell/shell.js"), "utf8");
    const hash = `sha256-${createHash("sha256").update(shell).digest("base64")}`;
    srcdoc = [
      '<!doctype html><html data-ws="{&quot;probes&quot;:[&quot;connect&quot;,&quot;img&quot;,&quot;inline&quot;,&quot;eval&quot;]}"><head>',
      `<meta http-equiv="Content-Security-Policy" content="${serialize(compose({}), hash)}">`,
      '<meta name="color-scheme" content="dark">',
      '<meta charset="utf-8">',
      "<style>html,body,#root{margin:0;width:100%;height:100%;overflow:hidden}</style>",
      '</head><body><div id="root"></div>',
      `<script>${shell}</script>`,
      "</body></html>",
    ].join("");
    await page.goto("http://kit.test/blank");
  });

  // The table hands rows to the host; the chart measures text and follows its size.
  for (const name of ["table", "line"]) {
    it(`${name}: loads, draws, follows a change and answers the host`, { skip: needsWorkspace }, async () => {
      problems.length = 0;
      const state = {
        data: fixtures[name],
        definition: {},
        theme: themes.dark,
        meta: { pluginId: "agent-kit", version: manifest.version, widgetId: kindOf[name], instanceId: "test" },
      };
      await page.evaluate(
        async ({ kit, srcdoc, state, styles, permissions }) => {
          const entry = await (await fetch(`/${kit}/entry.js`)).arrayBuffer();
          document.body.replaceChildren();
          const frame = document.createElement("iframe");
          frame.setAttribute("sandbox", "allow-scripts");
          // As in the app: the frame has the app's color scheme, so its own background is clear.
          frame.style.cssText = "width:640px;height:380px;border:0;display:block;color-scheme:dark";
          document.body.style.cssText = "margin:8px;background:#ff00ff";
          const ready = new Promise((resolve) =>
            addEventListener("message", (event) => event.data?.type === "ws-shell-ready" && resolve()),
          );
          frame.srcdoc = srcdoc;
          document.body.append(frame);
          await ready;
          const channel = new MessageChannel();
          window.messages = [];
          window.port = channel.port1;
          channel.port1.onmessage = ({ data }) => {
            window.messages.push(data);
            if (data.t !== "hello") return;
            const timeouts = { initialize: 5000, render: 5000 };
            channel.port1.postMessage({ t: "load", entry, styles, state, writable: [], permissions, timeouts }, [entry]);
          };
          frame.contentWindow.postMessage({ type: "ws-shell-port" }, "*", [channel.port2]);
        },
        { kit, srcdoc, state, styles: manifest.entry.styles.map((path) => read(`${kit}/${path}`)), permissions: widgetOf(kindOf[name]).permissions },
      );
      const answer = async (type) => {
        const found = await page.waitForFunction((t) => window.messages.find((m) => m.t === t || m.t === "error"), type);
        return found.jsonValue();
      };
      assert.deepEqual(await answer("loaded"), { t: "loaded", exports: ["copilotRows"] });

      const inside = page.frameLocator("iframe");
      if (name === "line") await inside.locator(".kit-plot svg").waitFor();
      await drawn[name](inside, fixtures[name]);
      // The stylesheets apply under the frame's policy, and the font in them loads.
      assert.equal(await inside.locator(".kit").evaluate((node) => getComputedStyle(node).display), "flex");
      const faces = await inside.locator(".kit").evaluate(async () => {
        await document.fonts.ready;
        return [...document.fonts].map((face) => `${face.family.replaceAll('"', "")} ${face.status}`);
      });
      assert.deepEqual(faces, ["Montserrat loaded"]);
      // A rounded card: the corner shows what is behind the frame.
      const { x, y } = await page.locator("iframe").boundingBox();
      const pixel = (atX, atY) => page.screenshot({ clip: { x: atX, y: atY, width: 1, height: 1 } });
      assert.ok((await pixel(x, y)).equals(await pixel(x - 4, y)), "the corner is square");

      await page.evaluate((theme) => window.port.postMessage({ t: "push", traits: { theme } }), themes.light);
      await inside.locator('.kit[data-mode="light"]').waitFor();
      await page.evaluate(() => window.port.postMessage({ t: "call-export", id: 7, member: "copilotRows", args: [], timeout: 5000 }));
      const result = await answer("export-result");
      assert.deepEqual(result, { t: "export-result", id: 7, ok: true, value: fixtures[name].rows });

      const messages = await page.evaluate(() => window.messages.map((message) => message.t));
      assert.deepEqual(messages.filter((t) => ["error", "csp", "log"].includes(t)), []);
      // The shell's own probes of the policy are refused, loudly; anything else is ours.
      assert.deepEqual(problems.filter((text) => !/Content Security Policy/.test(text)), []);
    });
  }
});
