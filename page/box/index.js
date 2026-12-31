// The chat as a floating box, and the pill it shrinks to. Their chat stays their own element, unchanged
// inside: box.css lifts it off the page, paint.js moves it, and what is written here decides when.
//
//   pill   closed. The pill floats in its corner, on a free spot
//   open   the box floats over the page
//   docked their normal side panel, by our button in the header
//   full   their full-screen view, by their own button
//
// Only their attribute data-panel-size says whether the chat is open, so their buttons, their Ctrl+L and
// Ctrl+U, and our pill all lead to the same place: sync().

import { configured, isOurs } from "../core/config.js";
import { app, chatSize, closeSourceCard, find, mayConnect } from "../core/selectors.js";
import { describe, inside } from "../core/router.js";
import { watchDrags } from "./drag.js";
import { createHandle } from "./handle.js";
import { createHeaderButton, dockWords } from "./headerbutton.js";
import { NO_BUTTONS, aroundCorner, freeWidth, headerLine, pageIsCovered, pageView, restHeight } from "./measure.js";
import { createMenu } from "./menu.js";
import { createFrame } from "./paint.js";
import { createPill, WIDEST } from "./pill.js";
import { HOME, MARGIN, SIZE, asPlace, besideTarget, boxRect, covers, dropped, droppedPill, held, pillRect } from "./place.js";
import { createGrips } from "./resize.js";
import { createTips } from "./tip.js";

const QUIET_MS = 220;
// Leave room for a 100 ms tick and the 200 ms glide within a second and a half.
const PATIENCE_MS = 1180;
// Below 768 their grid can save a single column over the user's layout. Leave 16 px in reserve.
const MIN_GRID = 784;
const REMEMBER_PAGES = 40;
const SHORTCUT = /Mac|iP/.test(navigator.platform) ? "⌘L" : "Ctrl+L";

const html = document.documentElement;
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const until = async (test, ms) => {
  for (const end = performance.now() + ms; !test();) {
    if (performance.now() > end) return false;
    await wait(30);
  }
  return true;
};
/** Where an element of theirs stands, without the small scaling of a view that is just settling in
    (box.css, oa-turn). */
const layoutRect = (el) => {
  const { x, y, width, height } = el.getBoundingClientRect();
  const h = el.offsetHeight;
  const w = height ? width * h / height : el.offsetWidth;
  return { x: x + (width - w) / 2, y: y + (height - h) / 2, width: w, height: h };
};
const rectOf = (el) => {
  const { x, y, width, height } = el.getBoundingClientRect();
  return { x, y, width, height };
};
const samePlace = (a, b) => ["x", "y", "width", "height"].every((each) => a[each] === b[each]);
const say = (event) => window.dispatchEvent(new CustomEvent(event));

export function start(core) {
  const { state, on, emit, memory, tabMemory, motion, settle, root, ui, config } = core;
  const { ms, ease } = motion;
  const narrowWindow = window.matchMedia("(max-width: 900px)");
  const narrow = () => narrowWindow.matches;

  // ---- What is kept in this browser. boot.js reads the first two before the first paint.

  const saved = memory.get("box", {});
  const kept = {
    docked: saved.attributes?.box === "dock",
    place: asPlace(saved.place) ?? HOME,
    size: { ...SIZE, ...saved.size },
    /** How far down the box starts, by page: known at once when the user comes back to a page. */
    rest: tabMemory.get("rest", {}),
  };
  const keep = () => memory.set("box", {
    attributes: kept.docked ? { box: "dock" } : {},
    properties: { x: `${home.x}px`, y: `${home.y}px`, w: `${home.width}px`, h: `${home.height}px` },
    place: kept.place,
    size: kept.size,
  });

  // ---- What there is now.

  const pageKey = () => `${location.pathname}:${innerWidth}:${kept.place.side}:${kept.size.width}`;
  let settled = false;
  // boot.js has already put this rect in the page. Keep it until the page can be measured,
  // so an early layout event cannot move a saved box to the edge of an unfinished page.
  const savedValues = ["x", "y", "w", "h"].map((name) => Number.parseFloat(saved.properties?.[name]));
  const savedHome = savedValues.every(Number.isFinite)
    ? { x: savedValues[0], y: savedValues[1], width: savedValues[2], height: savedValues[3] } : null;
  const known = kept.rest[pageKey()];
  let view = pageView(known ?? savedHome?.y ?? NO_BUTTONS);
  /** Where the box belongs on this page. */
  let home = known === undefined && savedHome ? savedHome : boxRect(kept.place, kept.size, view);
  /** While the agent points at something under the box: { target, rect, hidden, focus }. */
  let aside = null;
  /** What was shown last: a state of the box, or "sheet". */
  let told = null;

  const chatIsHere = () => Boolean(find("chat.panel"));
  const isPhone = () => state.layout === "phone";
  const onAdmin = () => !/^\/app(\/|$)/.test(window.location.pathname);

  /** Who sees box and pill, and the only place that decides it: whoever has a chat, whichever agent is picked
      in it, and without a chat who can add an agent. While that is not known yet: nobody. */
  const shows = () => chatIsHere() || onAdmin() || mayConnect() === true;

  // A preference may outlive a wide window. Until measured, box.css floats even a saved dock.
  let canDock = false;
  let share = tabMemory.get("panelShare", 42);
  // Two 12 px gutters between the group and their grid, measured again on a dashboard.
  let gutters = tabMemory.get("gridGutters", 24);
  const docked = () => kept.docked && canDock;
  function fitsDock() {
    const group = document.getElementById("center-right-group");
    if (!group || narrow()) return false;
    const width = group.getBoundingClientRect().width;
    const grid = find("dashboard.grid");
    if (grid && !docked() && chatSize() < 99 && width > 0) {
      const gap = width - grid.getBoundingClientRect().width;
      if (gap >= 0 && gap < width && gap !== gutters) {
        gutters = gap;
        tabMemory.set("gridGutters", gap);
      }
    }
    return width * (1 - share / 100) - gutters >= MIN_GRID;
  }
  function allowDock(allowed) {
    if (canDock !== allowed) menu.close();
    canDock = allowed;
    html.toggleAttribute("data-oa-can-dock", allowed);
    html.toggleAttribute("data-oa-docked", docked());
    if (!allowed) headerButton.apply(null);
  }
  function rememberShare() {
    const size = chatSize();
    if (!docked() || !size || size >= 99 || size === share) return;
    share = size;
    tabMemory.set("panelShare", share);
  }

  const standing = () => {
    const size = chatSize();
    if (size === 0 || aside?.hidden) return "pill";
    if (size >= 99) return "full";
    if (!shows()) return "docked";
    if (narrow()) return html.hasAttribute("data-oa-sheet") ? "open" : "pill";
    return docked() ? "docked" : "open";
  };
  /** Where the sheet of a narrow window stands when it is in, also while it slides. */
  const sheetRect = () => {
    const width = find("chat.panel").offsetWidth;
    return { x: window.innerWidth - width, y: 0, width, height: window.innerHeight };
  };
  /** The box where it stands or is on its way to; null when it is the pill. */
  const rectNow = () => {
    const now = standing();
    if (now === "pill") return null;
    if (now === "open") return narrow() ? sheetRect() : { ...(aside?.rect ?? home) };
    return layoutRect(find("chat.panel"));
  };

  // ---- The parts.

  const tip = createTips(core);
  const frame = createFrame(core);
  const menu = createMenu(core);
  const headerButton = createHeaderButton(core, frame, tip, () => dock(!kept.docked));
  const openWords = () => isOurs(app.selectedAgent()) ? `Open ${config.name}` : "Open the chat";
  const pill = createPill(core, tip, {
    onpress: press,
    onmenu: openMenu,
    words() {
      if (!chatIsHere() && onAdmin()) return { press: "Back to the chat", tip: "Back to the chat" };
      if (!chatIsHere()) return { press: `${config.name}: add an agent`, tip: "Add an agent" };
      // It opens a chat, and that is ours only while our agent is picked in it.
      const press = openWords();
      return { press, tip: `${press} (${SHORTCUT})` };
    },
  });
  const handle = createHandle(core, frame, (corner) => {
    endAside();
    kept.place = { ...kept.place, ...corner, dx: null, dy: null };
    arrive({ ms: ms.snap, ease: ease.snap });
  });
  const parts = [frame.el, pill.el, pill.news];
  /** box.css, which boot.js has put into their page before the first paint. */
  const sheet = document.querySelector('link[rel="stylesheet"][href$="/box/box.css"]');

  // ---- Places.

  let painted = null;
  const paint = (rect, how = {}) => {
    if (painted && !samePlace(rect, painted)) closeSourceCard();
    painted = { ...rect };
    frame.el.dataset.side = kept.place.side;
    frame.el.dataset.edge = kept.place.edge;
    frame.rest(rect, { ...how, from: pill.centre() });
    grips.tell(rect);
  };

  /** Brings the box to where it belongs on this page. A box that stepped aside stays there. While their
      app is not there yet, the place from the last visit counts, which boot.js has set. */
  function goHome(how) {
    if (!find("page.workarea")) return;
    view = pageView(kept.rest[pageKey()] ?? view.rest);
    home = boxRect(kept.place, kept.size, view);
    if (!aside) paint(home, how);
  }

  /** The free spot for the pill that is nearest to its corner, off `target` too. */
  function pillSpot(at, target, gently = false) {
    if (menu.isOpen() || pageIsCovered()) return null;
    const obstacles = aroundCorner(kept.place, at);
    const line = headerLine(kept.place);
    if (target) {
      obstacles.push(target);
      line?.taken.push(target);
    }
    if (gently && !running && !line && !covers(pill.drawn(), obstacles)) return null;
    const spot = pillRect(pill.size(), kept.place, at, obstacles, line);
    spot.room = freeWidth(spot, kept.place.side, at, WIDEST, [...obstacles, ...(line?.taken ?? [])]);
    return spot;
  }

  function placePill(how, target = aside?.target) {
    const spot = pillSpot(view, target);
    if (spot) pill.moveTo(spot, kept.place.side, how);
  }

  /** The user has given the box another place or size. */
  function arrive(how) {
    look({ how: how ?? {}, arriving: true });
    keep();
    emit("box", { state: standing(), rect: rectNow() });
  }

  /** The page has got another size, and has not been looked at since. */
  let resized = false;
  /** The window as box and pill were last fitted into it. */
  let seenWindow = { width: window.innerWidth, height: window.innerHeight };

  /** Reads first, then applies the new positions together. */
  function look({ gently = false, how = { ms: ms.rest, ease: ease.enter }, arriving = false, busy = false } = {}) {
    if (isPhone() || !inside() || drags.active() || !find("page.workarea")) return;
    const judgeAfter = resized && Boolean(aside);
    resized = false;
    const key = pageKey();
    const nextView = pageView(kept.rest[key] ?? view.rest);
    // The window has just got another size and refit() comes in this frame: no glide after the corner.
    if (window.innerWidth !== seenWindow.width || window.innerHeight !== seenWindow.height) how = {};
    const column = boxRect(kept.place, kept.size, nextView);
    const snappedToTop = kept.place.edge === "top" && kept.place.dy === null;
    const rest = snappedToTop && !narrow() && !["full", "docked"].includes(standing())
      ? restHeight(column, { dashboard: describe().name === "dashboard", settled: settled && !busy }) : null;
    const changed = rest !== null && rest !== kept.rest[key];
    if (changed) nextView.rest = rest;
    const nextHome = boxRect(kept.place, kept.size, nextView);
    const movedHome = !samePlace(nextHome, home);
    const spot = pillSpot(nextView, aside?.target, gently);
    const allowed = docked() || fitsDock();
    const button = !allowed ? null : busy ? undefined : headerButton.measure();
    const oldCentre = pill.centre();
    const nextCentre = spot && {
      x: kept.place.side === "right" ? spot.x + spot.width - 20 : spot.x + 20,
      y: spot.y + 20,
    };
    const repaint = !aside && (arriving || movedHome || (nextCentre &&
      (nextCentre.x !== oldCentre.x || nextCentre.y !== oldCentre.y)));
    const starts = repaint ? frame.snapshot(how) : null;

    if (allowed !== canDock) allowDock(allowed);
    if (changed) {
      delete kept.rest[key];
      kept.rest[key] = rest;
      kept.rest = Object.fromEntries(Object.entries(kept.rest).slice(-REMEMBER_PAGES));
      tabMemory.set("rest", kept.rest);
    }
    view = nextView;
    home = nextHome;
    if (changed || movedHome) keep();
    if (spot) pill.moveTo(spot, kept.place.side, how);
    if (repaint) paint(home, { ...how, starts });
    if (button !== undefined) headerButton.apply(button);
    pill.name();
    if (judgeAfter) requestAnimationFrame(judgeAside);
    if (docked() && told === "open") sync();
  }

  let lookTimer = null;
  let patienceTimer = null;
  let deadline = 0;
  let onlyGently = true;
  // A live page gets one look per 1.5 seconds. Leave room for the glide if the
  // buttons themselves change just after that look.
  function waitForRow(ms) {
    clearTimeout(patienceTimer);
    deadline = performance.now() + ms;
    patienceTimer = setTimeout(() => {
      look({ gently: onlyGently, busy: true });
      onlyGently = true;
      waitForRow(1500);
    }, ms);
  }
  function lookSoon({ gently = true, row = false } = {}) {
    if (!lookTimer) onlyGently = true;
    if (!lookTimer || (row && deadline - performance.now() > PATIENCE_MS)) waitForRow(PATIENCE_MS);
    onlyGently &&= gently;
    clearTimeout(lookTimer);
    lookTimer = setTimeout(() => {
      clearTimeout(patienceTimer);
      lookTimer = null;
      look({ gently: onlyGently });
    }, QUIET_MS);
  }

  /** Follow the edges in this frame. Look for the controls again when the resize ends. */
  function refit() {
    seenWindow = { width: window.innerWidth, height: window.innerHeight };
    if (drags.active()) return;
    if (find("page.workarea") && told !== null) {
      const next = pageView(view.rest);
      const spot = pill.drawn();
      spot.x += next.x - view.x + (kept.place.side === "right" ? next.width - view.width : 0);
      if (kept.place.edge === "bottom") spot.y += next.height - view.height;
      view = next;
      home = boxRect(kept.place, kept.size, view);
      if (!aside) {
        pill.moveTo(spot, kept.place.side);
        paint(home);
      }
    }
    resized = true;
    lookSoon({ gently: false });
  }

  // ---- States.

  let turnTimer = null;
  const turn = () => {
    html.dataset.oaTurn = "";
    clearTimeout(turnTimer);
    turnTimer = setTimeout(() => delete html.dataset.oaTurn, 260);
  };

  /** Looks at their panel and brings everything of ours in line with it. Runs at every change of their
      page, before the browser draws it, so it must stay cheap while nothing has changed. */
  function sync() {
    follow();
    // A user may have widened the dock with their own handle. Honour the drag while
    // it is open, then check that new share before re-opening from the pill.
    if (kept.docked && told === "docked" && chatSize() === 0) allowDock(fitsDock());
    const group = document.getElementById("center-right-group");
    if (group) group.toggleAttribute("data-oa-chat-closed", find("chat.panel")?.dataset.panelSize === "0.0");
    rememberShare();
    const visible = shows();
    // Where the box is not shown, their chat is as it was, without our sheet.
    if (chatIsHere() && sheet.disabled === visible) sheet.disabled = !visible;
    frame.el.hidden = !visible;
    const now = standing();
    const closed = now === "pill";
    pill.show(visible && closed && inside() && Boolean(find("page.workarea")));
    // A sheet is the box of a narrow window, with nothing of ours on it.
    const shape = now === "open" && narrow() ? "sheet" : now;
    if (shape === told) return;
    const before = told;
    told = shape;
    if (before !== null) closeSourceCard();
    if (narrow() && !aside && html.hasAttribute("data-oa-sheet")) tabMemory.set("sheet", !closed);
    frame.show(shape);
    if (closed) {
      paint(aside?.rect ?? home);
      // The keyboard goes with the chat into the pill, unless the box is only out of the way.
      if (before !== null && !aside && find("chat.panel")?.contains(document.activeElement)) ui.focus(pill.main);
    } else {
      pill.tell(null);
      menu.close();
      if (shape === "docked") frame.follow(layoutRect(find("chat.panel")));
      if (shape === "open") paint(aside?.rect ?? home);
    }
    headerButton.show(shape === "docked");
    lookSoon({ gently: false });
    emit("box", { state: now, rect: rectNow() });
    // The box grows out of the pill and a sheet slides in; the views of theirs just stand there.
    const between = shape === "open" && ["docked", "full"].includes(before);
    if (before !== null && (between || shape === "docked" || shape === "full")) turn();
  }

  /** Their panel and page are made anew when the layout changes, or on the way to an admin page. */
  let panel = null;
  let page = null;
  let group = null;
  const sizes = new ResizeObserver((entries) => {
    if (group && entries.some(({ target }) => target === group)) {
      allowDock(fitsDock());
      sync();
    }
    if (panel && entries.some(({ target }) => target === panel)) {
      const rect = standing() === "docked" ? layoutRect(panel) : null;
      const button = canDock ? headerButton.measure() : null;
      if (rect) frame.follow(rect);
      headerButton.apply(button);
    }
    if (entries.some(({ target }) => target === page)) {
      resized = true;
      lookSoon({ gently: false });
    }
  });
  function follow() {
    const [nextPanel, nextPage] = [find("chat.panel"), find("page.workarea")];
    if (nextPanel === panel && nextPage === page) return;
    const [newPanel, newPage] = [nextPanel !== panel, nextPage !== page];
    [panel, page] = [nextPanel, nextPage];
    sizes.disconnect();
    group = document.getElementById("center-right-group");
    for (const each of [panel, page, group]) if (each) sizes.observe(each);
    if (newPage) lookSoon({ gently: false });
    if (newPanel || newPage) allowDock(fitsDock());
    if (newPanel && panel) decideSheet(panel);
  }

  /** A narrow window starts with the pill, also when their panel was left open; only a sheet that
      the user has opened in this tab comes back. Until this is decided box.css shows no sheet. */
  async function decideSheet(shown) {
    if (html.hasAttribute("data-oa-sheet")) return;
    if (narrow() && !tabMemory.get("sheet", false)) {
      // Their panel listens a moment after it is in the page.
      for (let i = 0; i < 40 && shown.isConnected && chatSize() > 0; i += 1) {
        say(app.events.closeChat);
        await wait(50);
      }
    }
    html.dataset.oaSheet = "";
    sync();
  }

  function dock(wanted) {
    const fits = fitsDock();
    if (wanted && !fits) { allowDock(false); return; }
    endAside();
    kept.docked = wanted;
    allowDock(fits);
    keep();
    sync();
    lookSoon();
  }

  let missed = false;
  /** Out of full screen by their own button. In a version of theirs where that cannot be told from the others
      nothing is pressed, for beside it are the ones that delete and close the chat. */
  async function leaveFull() {
    const button = find("chat.fullscreen");
    if (!button) {
      if (!missed) console.warn("[our-agent] their full-screen button is not known in this version: the chat stays in full screen.");
      missed = true;
      return;
    }
    button.click();
    await until(() => chatSize() < 99, 1500);
  }

  /** Opens the chat the way the user has it: as the box, or at the side. */
  async function show() {
    endAside();
    if (!chatIsHere()) return;
    if (chatSize() === 0) {
      if (kept.docked) allowDock(fitsDock());
      say(app.events.openChat);
      await until(() => chatSize() > 0, 1500);
    }
    sync();
  }

  async function set(wanted) {
    if (isPhone()) return standing();
    if (wanted === "pill") {
      endAside();
      if (chatSize() > 0) say(app.events.closeChat);
      await until(() => chatSize() === 0, 1500);
      sync();
      await wait(motion.reduced() ? ms.reduced : ms.boxClose);
      return standing();
    }
    const from = told;
    await show();
    // Closed in full screen, their chat opens in full screen, a moment after it has opened.
    await wait(60);
    if (chatSize() >= 99) await leaveFull();
    sync();
    if (from !== told) await wait(motion.reduced() ? ms.reduced : ms.boxOpen);
    return standing();
  }

  // ---- Out of the way, while the agent points.

  /** The keyboard goes back to where it was in the chat before the box had to hide. */
  const giveBack = (el) => {
    if (el?.isConnected && document.activeElement === document.body) el.focus({ preventScroll: true });
  };

  function endAside() {
    if (!aside) return;
    const { focus } = aside;
    aside = null;
    delete html.dataset.oaAside;
    paint(home, { ms: ms.aside, ease: ease.enter });
    sync();
    giveBack(focus);
  }

  /** The nearest place to `at` that is off `target`, or null: then the box hides. It may be as high there as at
      home, also when it had to be lower for the last target. A sheet has only its one place. */
  const spotBeside = (at, target) => (narrow()
    ? (covers(at, [target]) ? null : at)
    : besideTarget({ ...at, height: home.height }, target, view));

  /** Puts the box off `target`. Returns false when it need not move for that. */
  function standAside(target, at) {
    const spot = spotBeside(at, target);
    const before = { hidden: Boolean(aside?.hidden), rect: aside?.rect ?? (narrow() ? at : home) };
    if (spot && !before.hidden && samePlace(spot, before.rect)) return false;
    const active = document.activeElement;
    const focus = aside?.focus ?? (find("chat.panel").contains(active) ? active : null);
    aside = { target, rect: spot ?? at, hidden: !spot, focus };
    html.toggleAttribute("data-oa-aside", !spot);
    paint(aside.rect, { ms: ms.aside, ease: ease.enter });
    sync();
    return true;
  }

  async function avoid(target) {
    if (isPhone() || !chatIsHere()) return false;
    let moved = false;
    if (standing() === "full") {
      await leaveFull();
      sync();
      if (standing() === "full") return false;
      moved = true;
    }
    if (standing() === "docked") return moved;
    if (chatSize() === 0) {
      placeOff(target);
      return moved;
    }
    if (!standAside(target, narrow() ? sheetRect() : aside?.rect ?? home)) return moved;
    if (!motion.reduced()) await wait(aside?.hidden ? ms.boxClose : ms.aside);
    emit("box", { state: standing(), rect: rectNow() });
    return true;
  }

  /** The page has another size while the box is out of the way: what is lit has moved, so a place beside it is
      looked for anew, from home. A box that had to hide can come back that way. */
  function judgeAside() {
    if (!aside || !chatIsHere()) return;
    const { hidden, focus } = aside;
    const ring = root.high.querySelector(".spot:not([data-away]) [data-ring]");
    const target = ring ? rectOf(ring) : aside.target;
    if (!standAside(target, narrow() ? sheetRect() : home) || (hidden && aside.hidden)) return;
    if (hidden) giveBack(focus);
    emit("box", { state: standing(), rect: rectNow() });
  }

  /** The pill too gives way. It comes back by itself when it is placed the next time. */
  function placeOff(target) {
    if (!covers(pill.drawn(), [target])) return;
    placePill({ ms: ms.rest }, target);
  }

  // ---- The pill: a press, and its menu.

  /** Items other packages put into the menu: { label, run, when }. */
  const offers = new Set();

  async function press() {
    menu.close();
    if (!chatIsHere()) {
      if (!onAdmin()) { openMenu(pill.main); return; }
      app.go(tabMemory.get("back", "/app"));
      if (!(await until(chatIsHere, 8000))) return;
      // Their panel listens a moment after it is in the page.
      await wait(100);
    }
    await show();
    if (!window.matchMedia("(pointer: coarse)").matches) find("chat.input")?.focus({ preventScroll: true });
  }

  function openMenu(owner) {
    if (menu.isOpen()) { menu.close(); return; }
    const items = [];
    let note = null;
    if (chatIsHere()) {
      items.push({ label: openWords(), run: press });
      if (docked() || fitsDock()) items.push({ label: dockWords(kept.docked), run: () => { dock(!kept.docked); show(); } });
    } else if (onAdmin()) items.push({ label: "Back to the chat", run: press });
    else if (mayConnect() === true) {
      note = "No agent has been added yet.";
      items.push({ label: "Add an agent", run: () => app.go("/app/ai") });
    }
    if (state.run.state === "running") items.push({ label: "Stop the answer", run: core.stopRun });
    for (const { label, run, when } of offers) if (when?.() ?? true) items.push({ label, run });
    menu.open(owner, pill.drawn(), { note, items });
  }

  let running = false;
  function showRun(run) {
    const works = run.state === "running";
    pill.run(run);
    if (works !== running) {
      running = works;
      lookSoon({ gently: false });
      if (works) pill.tell(null);
      else if (standing() === "pill" && run.state === "done") pill.tell("done", `${config.name} has answered.`);
      else if (standing() === "pill" && run.state === "failed") pill.tell("failed", `${config.name} could not finish the answer.`);
    }
  }

  // ---- By hand.

  const grips = createGrips(core, frame, {
    rect: () => home,
    place: () => kept.place,
    size(width, height) {
      endAside();
      const size = { width: width ?? kept.size.width, height: height ?? kept.size.height };
      home = boxRect(kept.place, size, view);
      frame.hold(home);
    },
    keep() {
      const fits = home.height === boxRect(kept.place, { ...kept.size, height: null }, view).height;
      kept.size = { width: home.width, height: fits ? null : home.height };
      arrive();
    },
    restore() { goHome({ ms: ms.rest, ease: ease.enter }); },
    reset() {
      kept.size = { ...SIZE };
      arrive({ ms: ms.rest, ease: ease.enter });
    },
  });

  /** The header of the chat, without its buttons. */
  const headerDrag = (event) => {
    if (standing() !== "open" || narrow()) return null;
    const chat = find("chat.panel");
    const own = event.composedPath()[0] === handle;
    if (!own) {
      if (!chat.contains(event.target) || find("chat.buttons")?.contains(event.target)) return null;
      const [outer, header] = [chat.getBoundingClientRect(), find("chat.header")?.getBoundingClientRect()];
      if (!header || event.clientY > header.bottom + (header.top - outer.top)) return null;
    }
    const { x, y } = chat.getBoundingClientRect();
    const from = { ...(aside?.rect ?? home), x: Math.round(x), y: Math.round(y) };
    let now = from;
    return {
      begin() {
        aside = null;
        delete html.dataset.oaAside;
      },
      move(dx, dy) {
        now = held({ ...from, x: from.x + dx, y: from.y + dy }, view);
        frame.hold(now);
      },
      drop() {
        kept.place = dropped(now, view);
        arrive({ ms: ms.snap, ease: ease.snap });
      },
      cancel() { goHome({ ms: ms.snap, ease: ease.enter }); },
    };
  };

  /** The pill takes the box along into another corner. */
  const pillDrag = (event) => {
    if (!event.composedPath().includes(pill.main)) return null;
    const from = pill.drawn();
    let now = from;
    return {
      begin() { menu.close(); },
      move(dx, dy) {
        now = held({ ...from, x: from.x + dx, y: from.y + dy }, view);
        pill.moveTo(now, kept.place.side);
      },
      drop() {
        kept.place = droppedPill(now, view);
        arrive({ ms: ms.snap, ease: ease.snap });
      },
      cancel() { placePill({ ms: ms.snap, ease: ease.enter }); },
    };
  };
  const drags = watchDrags(core, [grips.source, headerDrag, pillDrag]);

  // ---- What the others get.

  const box = {
    state: standing,
    set,
    rect: rectNow,
    avoid,
    release: endAside,
    focus() {
      const el = standing() === "pill" ? pill.main : find("chat.input");
      if (!el?.isConnected) return false;
      ui.focus(el);
      return el.matches(":focus");
    },
    /** Puts an item into the pill's menu: { label, run, when }. `when()` is asked each time the menu
        opens; without it the item is always there. Returns the function that takes it out again. */
    offer(item) {
      offers.add(item);
      return () => offers.delete(item);
    },
  };
  core.provide("box", box);
  core.registerCommand("box", async ({ state: wanted }) => {
    if (wanted !== "open" && wanted !== "pill") {
      throw new core.CommandError("bad_args", "`state` must be \"open\" or \"pill\".");
    }
    return { state: await set(wanted) };
  }, { needs: ["chat.panel"] });

  // ---- What is followed.

  const rememberBack = () => {
    if (!onAdmin()) tabMemory.set("back", window.location.pathname + window.location.search);
  };

  let round = 0;
  async function arriveOnPage() {
    const mine = ++round;
    settled = false;
    if (isPhone()) return;
    rememberBack();
    sync();
    pill.name();
    lookSoon({ gently: false, row: true });
    const result = await settle({ quiet: 250, first: 600, max: 5000 });
    if (mine !== round) return;
    settled = result.quiet;
    lookSoon({ gently: false });
  }

  function fitLayout() {
    if (isPhone()) {
      menu.close();
      for (const part of parts) part.remove();
      return;
    }
    if (!pill.el.isConnected) root.low.append(...parts);
    sync();
    refit();
  }

  new MutationObserver((changes) => {
    if (isPhone()) return;
    sync();
    const outside = changes.filter(({ target }) => !panel?.contains(target));
    if (!outside.length) return;
    const row = outside.some(({ target, addedNodes, removedNodes }) =>
      target.parentElement?.closest("button") || target.matches?.("button") ||
      [...addedNodes, ...removedNodes].some((el) => el.matches?.("button")));
    lookSoon({ row });
  }).observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ["data-panel-size"] });
  window.addEventListener("resize", () => {
    if (isPhone()) return;
    allowDock(fitsDock());
    sync();
    refit();
  });
  document.addEventListener("scroll", ({ target }) => {
    if (!isPhone() && !find("chat.panel")?.contains(target)) lookSoon();
  }, { capture: true, passive: true });
  narrowWindow.addEventListener("change", fitLayout);

  on("layout", fitLayout);
  on("route", arriveOnPage);
  on("run", showRun);

  html.dataset.oaPill = "";
  pill.moveTo({ x: view.x + view.width - MARGIN - 40, y: 16, width: 40, height: 40 }, kept.place.side);
  fitLayout();
  showRun(state.run);
  // Until the settings are read no agent is ours.
  configured.then(pill.name);
  arriveOnPage();
}
