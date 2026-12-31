// What is never pressed and never typed into, with or without a yes (protocol section 5): the chat and
// our own cards, passwords, keys and file fields, other sites. Every deed goes through here first.

import { CommandError } from "../core/errors.js";
import { find } from "../core/selectors.js";
import { controlOf, forbidden, inChat, names, revealers, visible } from "../lead/elements.js";

/** Does a press on this control uncover a secret? It does beside the field it belongs to, and, called so, in a
    form with a password: one "Show passwords" can be for several fields and stand beside none of them. */
const uncovers = (el) => {
  const called = names(el).some((name) => /\b(show|hide|reveal|unmask|eye)\b/i.test(name));
  const around = el.closest("form, [role='dialog'], tr, li") ?? el.parentElement?.parentElement ?? el;
  return [...around.querySelectorAll("input, textarea")]
    .some((field) => revealers(field).includes(el) || (called && field.type === "password"));
};

/** A link that leaves this workspace: another site, a mail, a script. */
function leaves(el) {
  const link = el.closest("a[href]");
  if (!link) return false;
  const url = new URL(link.href, window.location.href);
  return url.origin !== window.location.origin || !/^https?:$/.test(url.protocol);
}

/** The control an element stands for. The words beside a field mean the field, when it can be seen. */
function meant(el) {
  const control = controlOf(el) ?? el;
  const field = control.closest("label")?.control;
  return field && field !== control && !control.matches("button, a") && visible(field) ? field : control;
}

const blocked = (message) => new CommandError("blocked", message);

/** Throws when `found` (of services.targets.resolve) must not be touched. Returns the control it means.
    typing: whether something is to be typed into it, and not pressed. */
export function allowed({ el, label, kind }, { typing = false } = {}) {
  const chat = find("chat.panel");
  if (inChat(el) || (chat && el.contains(chat)) || el.getRootNode() !== document) {
    throw new CommandError("not_found", "The chat belongs to the user. Nothing in it can be pressed or typed into for them.");
  }
  if (kind === "widget") {
    throw new CommandError("bad_args", `"${label}" is a whole widget. Read it with \`target\` and take one of its controls.`);
  }
  const control = meant(el);
  // The words beside a file picker or a secret press it too.
  const behind = [control, el.closest("label")?.control].filter(Boolean);
  if (behind.some(forbidden)) {
    throw blocked(`"${label}" is a password, key or file field. Only the user may fill it in: tell them to.`);
  }
  if (!typing && uncovers(control)) throw blocked(`"${label}" shows a hidden secret. Only the user may press it.`);
  if (!typing && leaves(control)) throw blocked(`"${label}" leads to another site. Tell the user where it is; they open it themselves.`);
  return control;
}

/** Why a control cannot be used now, in words for the model, or null. */
export const idle = (el) => (el.closest(":disabled, [aria-disabled='true'], [inert]") ? "disabled" : null);
