// The command `fill`: types into fields and presses a button after them, as one deed with one question.

import { CommandError } from "../core/errors.js";
import { services } from "../core/services.js";
import { controls, kindOf, label, openLayer, secret, short, tidy } from "../lead/elements.js";
import { classOfPress, classOfTyping, heaviest } from "./classify.js";
import { ask, mustAsk } from "./consent.js";
import { current, misleads, reach, reason, rest, seek, stay, still, wordAtEnd } from "./deed.js";
import { allowed, idle } from "./never.js";
import { check, content, isField, press, put } from "./press.js";
import { bold, place, sentence } from "./words.js";

const MOST_FIELDS = 12;
const LONGEST_VALUE = 2000;
/** A button that waits for the fields wakes up a moment after they are filled. */
const WAKES_MS = 3000;

const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const bad = (message) => new CommandError("bad_args", message);

function wanted(fields) {
  if (!Array.isArray(fields) || !fields.length || fields.length > MOST_FIELDS) throw bad(`\`fields\` must be a list of 1 to ${MOST_FIELDS}.`);
  return fields.map((field, i) => {
    const { target, value } = field ?? {};
    if (typeof target !== "string" || !target.trim()) throw bad(`\`fields[${i}].target\` is missing.`);
    if (!["string", "number", "boolean"].includes(typeof value)) throw bad(`\`fields[${i}].value\` must be a text.`);
    if (misleads(String(value))) throw bad(`\`fields[${i}].value\` holds hidden characters. Send plain text.`);
    if (String(value).length > LONGEST_VALUE) throw bad(`\`fields[${i}].value\` is longer than ${LONGEST_VALUE} characters.`);
    return { target, value: String(value) };
  });
}

/** The smallest box around several elements. */
function around(elements) {
  let box = elements[0];
  while (!elements.every((el) => box.contains(el))) box = box.parentElement;
  return box;
}

const formOf = (elements) => around(elements).closest("form, [role='dialog']") ?? around(elements);

/** What their form says is wrong with it, as "Endpoint URL: Invalid URL format". */
function complaints(elements) {
  return [...formOf(elements).querySelectorAll("[aria-invalid='true']")].filter((el) => !secret(el)).map((el) => {
    const said = (el.getAttribute("aria-errormessage") ?? el.getAttribute("aria-describedby") ?? "").split(/\s+/)
      .map((id) => tidy(document.getElementById(id)?.innerText)).filter(Boolean).join(" ");
    return short(`${label(el)}: ${said || "not accepted"}`, 160);
  });
}

/** The other buttons of the form that could be pressed now, by name: one of them may be what wakes up the last. */
function awake(elements) {
  const may = (el) => {
    try { return allowed({ el, label: label(el) }) === el && !idle(el); } catch { return false; }
  };
  return [...new Set(controls(formOf(elements)).filter((el) => kindOf(el) === "button" && may(el)).map(label))]
    .filter((name) => name && !/^(close|cancel)$/i.test(name));
}

export async function fill({ fields, submit, why }, { signal, run, id, deadline }) {
  const because = reason(why);
  if (submit !== undefined && (typeof submit !== "string" || !submit.trim())) throw bad("`submit` must be the target of a button.");

  // Everything is found and looked at first; nothing is typed when one of them does not work.
  const all = [];
  for (const { target, value } of wanted(fields)) {
    const found = await seek(target, { typing: true, signal });
    const { el } = found;
    const name = label(el) || found.label;
    if (!isField(el)) throw bad(`"${name}" is not a field.`);
    if (all.some((each) => each.el === el)) throw bad(`"${name}" is named twice.`);
    if (el.readOnly) throw new CommandError("not_visible", `"${name}" can only be read.`);
    check(el, value);
    all.push({ el, name, value, was: content(el), kind: classOfTyping(el) });
  }
  let last = null;
  if (submit !== undefined) {
    const found = await seek(submit, { signal });
    last = { el: found.el, name: label(found.el) || found.label, kind: classOfPress(found.el), title: sentence(found.el) };
    if (all.some((each) => each.el === last.el)) throw bad("`submit` is one of the fields.");
  }
  const elements = [...all.map(({ el }) => el), ...(last ? [last.el] : [])];
  // From the last to the first, so that the first one is in view when the question comes.
  for (const each of last ? [last, ...all.toReversed()] : all.toReversed()) await reach(each.el, each.name, { signal, disabled: each === last });

  const kind = heaviest([...all, last].filter(Boolean).map((each) => each.kind));
  const [{ el: first, name: firstName }] = all;
  let light = null;
  if (mustAsk({ kind, run })) {
    light = await ask({
      kind,
      title: all.length === 1 ? `Fill in ${bold(firstName)}${place(first)}` : `Fill in ${all.length} fields${place(first)}`,
      rows: all.map(({ name, value, was }) => ({ name, value, was })),
      then: last && `Then ${last.title.replace(/^./, (letter) => letter.toLowerCase()).replace(place(last.el), "")}.`,
      why: because,
    }, { el: around(elements), point: first, itself: () => last?.el, signal, id, deadline });
  }

  const done = [];
  // A form that is half filled in is told as such, however it came to that.
  const soFar = (message) => (done.length ? `${message} Filled in before that: ${done.join(", ")}.` : message);
  const unsaid = wordAtEnd(signal, soFar);
  try {
    for (const each of all) {
      signal.throwIfAborted();
      each.el = still(each.el, (now) => (label(now) || each.name) === each.name && classOfTyping(now) === each.kind, { typing: true });
      await reach(each.el, each.name, { signal });
      await (light ? light.to(each.el) : services.pointer.moveTo(each.el));
      signal.throwIfAborted();
      await put(each.el, each.value, signal);
      done.push(each.name);
    }
    const layer = openLayer();
    const path = window.location.pathname;
    if (last) {
      for (const end = performance.now() + WAKES_MS; performance.now() < end && idle(current(last.el) ?? last.el); await wait(60)) signal.throwIfAborted();
      last.el = still(last.el, (now) => classOfPress(now) === last.kind && sentence(now) === last.title);
      if (idle(last.el)) {
        const there = elements.filter((el) => el.isConnected);
        const [wrong, others] = there.length ? [complaints(there), awake(there)] : [[], []];
        const hint = wrong.length ? `The form says: ${wrong.join("; ")}.`
          : `Something else has to be done first: ${others.length ? "maybe one of the form's other buttons, named in `candidates`" : "read the page"}.`;
        throw new CommandError("not_visible", `"${last.name}" is still disabled, so it was not pressed. ${hint}`, others);
      }
      await reach(last.el, last.name, { signal });
      await (light ? light.to(last.el) : services.pointer.moveTo(last.el));
      signal.throwIfAborted();
      await press(last.el);
    }
    if (!light) stay();
    light?.end();
    const came = await rest(layer, path, { signal });
    const wrong = elements.some((el) => el.isConnected) ? complaints(elements.filter((el) => el.isConnected)) : [];
    return { filled: all.map(({ name }) => name), submitted: Boolean(last), asked: kind, ...came, ...(wrong.length ? { problems: wrong } : {}) };
  } catch (error) {
    if (!(error instanceof CommandError) || error === signal.reason) throw error;
    throw new CommandError(error.code, soFar(error.message), error.candidates);
  } finally {
    unsaid();
    light?.end();
  }
}
