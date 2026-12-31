// What stands in the text beside words: their citations and artifacts. Their app writes a marker into
// the text it collects and draws the thing in its place; markers() writes the same one.

import { read } from "./markdown.js";
import { locate } from "../core/state.js";

const ICONS = {
  "direct retrieval": "code-browser", findb: "database", widget: "layout-top", file: "layout-top",
  web: "link-03", artifact: "cube-01",
};

/** The shorter side of a page title such as "Rates rise | Example News", as their chip shows it. */
function shortTitle(title) {
  const sides = [" | ", " - ", " : "].filter((sign) => title.includes(sign)).flatMap((sign) => {
    const parts = title.split(sign).map((part) => part.trim());
    return [parts[0], parts.at(-1)];
  }).filter(Boolean);
  return sides.length ? sides.reduce((best, side) => (side.length < best.length ? side : best)) : title;
}

/** What their chip will show of a citation: { icon, label }. */
function chip({ source_info: source = {}, details }) {
  const { type, metadata } = source;
  const widget = locate(metadata?.widget_uuid ?? source.uuid)?.widget;
  const own = type === "artifact" ? source.name?.slice(0, -6) : source.name;
  const label = `${widget?.name || own || "Source"}${metadata?.matching === true ? "*" : ""}`;
  const inFile = details?.some((detail) => detail && ("Filename" in detail || "File" in detail));
  return { icon: ICONS[inFile ? "file" : type] ?? ICONS.widget, label: type === "web" ? shortTitle(label) : label };
}

/** After a table row the marker starts a line of its own. */
const markers = (text, list) => (list.length && text.endsWith("| ") ? "\n" : "") + list.join("");

/** Adds citations to a piece of the answer: { text, parts }. */
export function addCites(piece, citations) {
  for (const citation of citations) piece.parts.set(String(citation.id), chip(citation));
  piece.text += markers(piece.text, citations.map(({ id }) => `<citation className="${id}"/>`));
}

/** The heights of our own cards in grid rows, as in the plugin.json of our agent-kit. */
export const CARD_ROWS = { "agent-kit/table": 12, "agent-kit/chart": 14, "agent-kit/kpi": 10 };

/** How high their app draws what is in an artifact before it has loaded. */
function height({ type, plugin }) {
  if (type === "plugin") return Math.min(600, Math.max(200, 25 * (CARD_ROWS[`${plugin?.id}/${plugin?.widget}`] ?? 0)));
  return type === "html" ? 150 : 72;
}

/** Adds an artifact to a piece of the answer. A text is shown as it is, all others by their place. */
export function addArtifact(piece, artifact) {
  const { name, type, content } = artifact;
  piece.parts.set(String(name), type === "text"
    ? { type, tree: read(String(content ?? "")) }
    : { type, height: height(artifact) });
  piece.text += markers(piece.text, [`<artifact className="${name}"/>`]);
}
