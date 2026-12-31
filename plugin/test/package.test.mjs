// Package checks that do not need a browser or a running Workspace.
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { test } from "node:test";
import { facingOf, formats, layoutOf, shapesOf } from "../agent-kit/1.2.0/entry.js";

const packageDir = new URL("../agent-kit/1.2.0/", import.meta.url);
const manifest = JSON.parse(readFileSync(new URL("plugin.json", packageDir), "utf8"));

test("package includes one release and its font licence", () => {
  assert.deepEqual(readdirSync(new URL("../agent-kit/", import.meta.url)), ["1.2.0"]);
  assert.equal(manifest.entry.styles[0], "fonts/montserrat.css");
  assert.match(readFileSync(new URL("fonts/OFL.txt", packageDir), "utf8"), /SIL OPEN FONT LICENSE Version 1\.1/);
});

test("layouts keep whole columns and figure rows", () => {
  const columns = [{ kind: "text" }, { kind: "number" }, { kind: "text", keep: true }, { kind: "number" }, { kind: "number" }];
  const natural = [120, 90, 140, 90, 90];
  assert.deepEqual(layoutOf(columns, natural, 700).shown, [0, 1, 2, 3, 4]);
  assert.deepEqual(layoutOf(columns, natural, 330).shown, [0, 2]);
  for (const [count, shape] of Object.entries({ 1: [1], 3: [3, 1], 5: [5, 3, 1], 8: [8, 4, 2, 1] })) {
    assert.deepEqual(shapesOf(Number(count)), shape);
  }
});

test("chart direction and dates remain readable", () => {
  assert.equal(facingOf([{ values: [5, 3, null] }, { values: [-1, 0, -2] }]), true);
  assert.equal(facingOf([{ values: [5, -3] }, { values: [-1, -2] }]), false);
  assert.equal(formats("en-US").date("2026-10-23"), "Oct 23, 2026");
});
