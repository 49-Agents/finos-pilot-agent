// Draws the tree of markdown.js with the elements and class names of their chat (v0.1.0), so that
// their own stylesheet gives it the look their message will have. Every class name of theirs that the
// live text needs is in this file.

const CODE = "break-words whitespace-pre-wrap overflow-wrap-anywhere";
export const PROSE = "prose-sm text-xs! prose-p:my-1.5 pb-1 prose-pre:my-2.5 prose dark:prose-invert max-w-none "
  + "overflow-x-auto prose-code:break-words prose-code:whitespace-pre-wrap";
const TABLE = "overflow-auto table-auto rounded-[2px] w-full !m-0 dark:bg-dark-700 bg-light-200 [&_tbody]:bg-white "
  + "[&_tr]:even:bg-light-50 dark:[&_tbody]:bg-dark-600 dark:[&_tr]:even:bg-dark-500 [&_td]:pl-1 [&_th]:pl-1 "
  + "[&_th]:pt-1.5 [&_thead]:border-none";
const CHIP = "mx-0.5 cursor-pointer inline-flex items-center justify-center px-1 py-px relative no-underline rounded-xs "
  + "text-2xs break-words bg-light-50 dark:bg-dark-500 border border-light-300 dark:border-dark-400 "
  + "text-brand-darker dark:text-brand-lighter";
const CARD = "relative mx-1 rounded p-2 dark:bg-dark-400 bg-light-100";

/** One message of theirs: the group with its name line, the text, and the row of buttons under it. */
export const GROUP = "flex flex-col rounded mx-2 mb-2";
/** Added when the message follows step rows. */
export const AFTER_STEPS = "mt-[-10px]";
const SHELL = `
<div class="relative"><div data-part="name" class="mb-0.5 leading-3.75 z-10 pointer-events-none text-brand-darker
  dark:text-brand-lighter whitespace-nowrap text-xs truncate text-ellipsis max-w-[70%]"></div></div>
<div class="flex grow flex-col gap-1 relative"><div><div class="_message-content">
  <div class="flex flex-col gap-3.5 items-start justify-start relative text-xs"><div class="relative group w-full">
    <div class="w-full relative bg-general-bg-primary"><div data-part="prose" class="${PROSE}"></div></div>
    <div class="inline-block" aria-hidden="true"><div class="ws-divider my-1 mx-1.25"></div><div class="flex items-center">
      <button type="button" tabindex="-1"><div class="p-1.25"><svg class="h-3.5 w-3.5 text-light-600 dark:text-light-300"
        viewBox="0 0 14 14" fill="currentColor"><circle cx="2.5" cy="7" r="1.4"/><circle cx="7" cy="7" r="1.4"/><circle cx="11.5" cy="7" r="1.4"/></svg></div></button>
      <button type="button" tabindex="-1"><div class="p-1.25"><svg class="h-3.5 w-3.5"></svg></div></button>
    </div></div>
  </div></div>
</div></div></div>`.replace(/\n\s*/g, " ").replace(/> </g, "><");

/** A message of ours: { node, name, prose }. */
export function shell() {
  const node = document.createElement("div");
  node.className = GROUP;
  node.innerHTML = SHELL;
  const [name, prose] = ["name", "prose"].map((part) => node.querySelector(`[data-part=${part}]`));
  return { node, name, prose };
}

/** A selector of the text in one message: in theirs when it has an id, else in ours. */
export const pathOf = ({ id }) => `${id ? `[id="${CSS.escape(id)}"]` : "[data-oa-answer]"} ._message-content .prose`;

const classes = (text) => text.split(/\s+/).sort().join(" ");
const OURS = classes(PROSE);
/** Is this the text of an answer of theirs? A step row's details are drawn with other class names. When
    a new version of their app draws answers otherwise, none is recognised, and the live text stays away. */
export const isAnswerText = (el) => Boolean(el) && classes(el.className) === OURS;

/** Where their icons are: any icon that is in the page says it. */
const icon = (id, size) => {
  const known = document.querySelector('use[href*=".svg"]')?.getAttribute("href").split("#")[0];
  return `<svg class="${size}">${known ? `<use href="${known}#${id}"></use>` : ""}</svg>`;
};
const SMALL_BUTTON = '<button type="button" tabindex="-1" class="ws-small-navbar-btn flex items-center justify-center">';
const actions = (...icons) => `<div class="flex items-center justify-end gap-1 pt-1.5 pb-0.5 pr-0.5">${
  icons.map((id) => `${SMALL_BUTTON}${icon(id, "size-3.5")}</button>`).join("")}</div>`;

const element = (html) => {
  const holder = document.createElement("div");
  holder.innerHTML = html;
  return holder.firstElementChild;
};

/** The place of an artifact, as high as their app draws it before its content has loaded. */
const place = (height) => `<div style="height:${height}px"></div>`;
const artifacts = {
  html: ({ height }) => `<div class="${CARD}">${place(height)}${actions("maximize-01", "clipboard-icon", "solar-widget-add-outline")}</div>`,
  plugin: ({ height }) => `<div class="${CARD}">${place(height)}${actions("clipboard-icon", "solar-widget-add-outline")}</div>`,
  app: ({ height }) => `<div class="flex min-w-0 flex-col gap-3 rounded-md bg-components-chat-copilot-cards-bg p-3 mx-1 my-1">${place(height)}</div>`,
  text: () => '<div class="dark:bg-dark-400 rounded p-[3px] bg-light-100"><div></div></div>',
};

/** Tags that need more than their name: (node, parts) -> { el, inside }, `inside` holds the children. */
const special = {
  code({ props }) {
    const el = document.createElement("code");
    el.className = props.lang ? `${CODE} language-${props.lang}` : CODE;
    return { el, inside: el };
  },
  pre() {
    const el = document.createElement("pre");
    el.setAttribute("data-ai-pre", "true");
    return { el, inside: el };
  },
  table() {
    const el = element('<div class="bg-light-100 dark:bg-dark-400 rounded p-0.5 space-y-2 mb-2"><div class="overflow-auto">'
      + `<table class="${TABLE}"></table></div><div class="flex gap-x-2 pb-1"><button type="button" tabindex="-1" `
      + `aria-hidden="true" class="h-3 w-3">${icon("clipboard-icon", "h-3 w-3")}</button></div></div>`);
    return { el, inside: el.querySelector("table") };
  },
  cite({ props }, parts) {
    const cite = parts.get(props.id);
    if (!cite) return { el: document.createComment("cite") };
    const el = element(`<a data-state="closed" class="${CHIP}" style="vertical-align: baseline;"><div class="flex items-center gap-1">`
      + `${icon(cite.icon, "h-2.5 w-2.5 flex-shrink-0")}<span class="text-2xs font-medium leading-none break-words"></span></div></a>`);
    el.querySelector("span").textContent = cite.label;
    return { el };
  },
  artifact({ props }, parts) {
    const artifact = parts.get(props.id);
    if (!artifact) return { el: document.createComment("artifact") };
    const el = element('<div class="py-2"></div>');
    el.innerHTML = (artifacts[artifact.type] ?? artifacts.app)(artifact);
    if (artifact.tree) patch(el.firstChild.firstChild, [], artifact.tree, parts);
    return { el };
  },
};

function build(each, parts) {
  if (typeof each === "string") return document.createTextNode(each);
  let made = special[each.tag]?.(each, parts);
  if (!made) {
    // Headings carry an id in their chat. Here it is left out: nothing shows it, and it could be the
    // id of something else on the page.
    const el = document.createElement(each.tag);
    for (const [name, value] of Object.entries(each.props)) el.setAttribute(name, value);
    made = { el, inside: el };
  }
  if (each.folded) made.el.dataset.oaFolded = "";
  if (made.inside) made.inside.append(...each.children.map((child) => build(child, parts)));
  return made.el;
}

const same = (a, b) => a.tag === b.tag && a.tag !== "cite" && a.tag !== "artifact"
  && JSON.stringify(a.props) === JSON.stringify(b.props);

/** Brings the children of an element from one list of nodes to the next and touches only what differs:
    what the user has selected, and how far a table is scrolled, stays. True when something that was there is
    another element now: then what follows it can stand elsewhere. */
export function patch(parent, old, next, parts) {
  let replaced = false;
  for (let i = 0; i < next.length; i += 1) {
    const [before, after] = [old[i], next[i]];
    if (before === after) continue;
    const el = parent.childNodes[i];
    if (before === undefined) parent.append(build(after, parts));
    else if (typeof before === "string" && typeof after === "string") {
      if (after.startsWith(before)) el.appendData(after.slice(before.length));
      else el.data = after;
    } else if (before.tag && after.tag && before.tag === after.tag && before.props.id && before.props.id === after.props.id) {
      continue;
    } else if (before.tag && after.tag && same(before, after)) {
      if (before.folded !== after.folded) el.toggleAttribute("data-oa-folded", Boolean(after.folded));
      if (patch(after.tag === "table" ? el.querySelector("table") : el, before.children, after.children, parts)) replaced = true;
    } else {
      el.replaceWith(build(after, parts));
      replaced = true;
    }
  }
  while (parent.childNodes.length > next.length) parent.lastChild.remove();
  return replaced;
}

// ---- how much of a tree is shown

const ROW = "tr";

/** How long a node takes to be read: its signs, and one for what has none. Kept on the node. */
export const size = (each) => {
  if (typeof each === "string") return each.length;
  each.size ??= each.children.reduce((sum, child) => sum + size(child), 0) || 1;
  return each.size;
};
export const sizeOf = (tree) => tree.reduce((sum, each) => sum + size(each), 0);

/** The beginning of a tree, at least `length` long: up to the end of a word, or of a table's row. */
export function cut(tree, length) {
  const out = [];
  let left = length;
  for (const each of tree) {
    if (left <= 0) break;
    const own = size(each);
    if (own <= left || each.tag === ROW) out.push(each);
    else if (each.tag === "table") {
      // All rows contribute to automatic column widths from the first frame. Only the
      // rows reached so far take up height. Keep the rows themselves for the next patch.
      let room = left;
      const children = each.children.map((section) => ({
        ...section,
        children: section.children.map((row) => {
          const folded = room <= 0;
          room -= size(row);
          return folded ? { ...row, folded } : row;
        }),
      }));
      out.push({ ...each, children });
    } else if (typeof each === "string") {
      const rest = each.slice(left).search(/\s/);
      out.push(rest < 0 ? each : each.slice(0, Math.floor(left) + rest));
    } else {
      const children = cut(each.children, left);
      if (children.length) out.push({ ...each, size: undefined, children });
    }
    left -= own;
  }
  return out;
}

