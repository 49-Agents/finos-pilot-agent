// The change from our message to theirs, and what jumps in ours before that, measured in the page. For
// live.test.mjs and join.test.mjs.
//
// What counts is what the user saw last against what he sees next, without the way the list glides: it goes to
// its end by itself while an answer grows, also in the frame in which their message comes. So each place is noted
// after every step of a frame, the last of which is what the browser draws, and once more at the end of the task
// in which their message has taken the place of ours. Between these two nothing glides. In the same way a jump
// in the growing text is told from a glide: within one step of a frame the clock stands still, so what is
// elsewhere after it than before it has jumped.

/** Runs in the page, before an answer begins. From then on window.oaChanges holds each change:
      at               when
      seen             had the browser drawn our message at all? Their message can come in the same moment as the text
      x, width, group  what the text is off by, and by how much the height of the whole message differs, in px
      moved            the longest way that a block of the text, or the question above it, has gone up or down
      blocks           what is off, block by block: "P 'The first words' y 4, height 17"; [] when nothing is
      text, name       true: the same text, and the agent's name where ours had it
    and window.oaJumps each jump: "P 'The first words' 6 px". */
export function watchChanges() {
  if (window !== window.top) return;
  window.oaChanges = [];
  window.oaJumps = [];
  if (window.oaChangesWatched) return;
  window.oaChangesWatched = true;

  const box = () => document.querySelector("#message-box");
  const texts = () => [...(box()?.querySelectorAll('[id^="group-"] ._message-content .prose') ?? [])];
  const askedAt = () => [...(box()?.querySelectorAll('[id^="group-"] .ml-auto.rounded') ?? [])].at(-1)?.getBoundingClientRect().y;
  const round = (px) => Math.round(px * 100) / 100;
  /** The blocks of a text. They can stand in one plain element more. */
  const blocksOf = (prose) => {
    let el = prose;
    while (el.children.length === 1 && el.firstElementChild.tagName === "DIV" && !el.firstElementChild.className) el = el.firstElementChild;
    // One line without a block of its own is measured by the text's place.
    const isLine = !el.children.length || getComputedStyle(el.firstElementChild).display.startsWith("inline");
    return isLine ? [el] : [...el.children];
  };
  const measure = (prose, group) => {
    const { x, width } = prose.getBoundingClientRect();
    return {
      x, width, group: group.getBoundingClientRect().height, text: prose.textContent,
      name: Boolean(group.firstElementChild.textContent.trim()) && group.firstElementChild.firstElementChild?.getClientRects().length > 0,
      blocks: blocksOf(prose).map((el) => {
        const { y, height } = el.getBoundingClientRect();
        return { what: `${el.tagName} '${el.textContent.trim().slice(0, 24)}'`, y, height };
      }),
    };
  };
  const proseOf = (ours) => ours.querySelector("[data-part=prose]");

  /** As the browser drew it last: the question, how many messages of theirs, the blocks of ours. */
  let drawn = { asked: undefined, theirs: 0, blocks: null };
  const ourBlocks = () => {
    const ours = box()?.querySelector("[data-oa-answer]");
    if (!ours || !proseOf(ours).hasChildNodes()) return null;
    const { y } = proseOf(ours).getBoundingClientRect();
    return blocksOf(proseOf(ours)).map((el) => ({ el, y: el.getBoundingClientRect().y - y }));
  };
  const jumped = (before, after) => {
    if (!before || !after) return;
    before.forEach(({ y }, i) => {
      const by = after[i] ? round(after[i].y - y) : 0;
      if (Math.abs(by) >= 0.5) window.oaJumps.push(`${after[i].el.tagName} '${after[i].el.textContent.trim().slice(0, 24)}' ${by} px`);
    });
  };
  const note = () => {
    const ours = box()?.querySelector("[data-oa-answer]");
    drawn = { asked: askedAt(), theirs: texts().length, blocks: ours ? measure(proseOf(ours), ours).blocks : null };
  };
  const nextFrame = window.requestAnimationFrame;
  window.requestAnimationFrame = (step) => nextFrame.call(window, (now) => {
    const before = ourBlocks();
    step(now);
    jumped(before, ourBlocks());
    note();
  });
  const always = () => window.requestAnimationFrame(always);
  always();

  // Our message goes with remove(), in the task in which theirs has come.
  const remove = Element.prototype.remove;
  Element.prototype.remove = function () {
    if (!this.hasAttribute("data-oa-answer") || !this.isConnected) return remove.call(this);
    const [was, last] = [measure(proseOf(this), this), drawn];
    remove.call(this);
    queueMicrotask(() => {
      const theirs = texts().at(-1);
      // It has gone without one of theirs: the chat was closed, or nothing came of the answer.
      if (!theirs || texts().length <= last.theirs) return;
      const is = measure(theirs, theirs.closest('[id^="group-"]'));
      const ways = last.asked === undefined ? [0] : [round(askedAt() - last.asked)];
      const blocks = [];
      for (let i = 0; i < Math.max(was.blocks.length, is.blocks.length); i += 1) {
        const [prior, now, stood] = [was.blocks[i], is.blocks[i], last.blocks?.[i]];
        if (!prior || !now) { blocks.push(`${(prior ?? now).what} only in ${prior ? "ours" : "theirs"}`); continue; }
        const [y, height] = [stood ? round(now.y - stood.y) : 0, round(now.height - prior.height)];
        ways.push(y);
        if (y || height) blocks.push(`${now.what} y ${y}, height ${height}`);
      }
      window.oaChanges.push({
        at: performance.now(), seen: Boolean(last.blocks),
        x: round(is.x - was.x), width: round(is.width - was.width), group: round(is.group - was.group),
        moved: ways.reduce((far, way) => (Math.abs(way) > Math.abs(far) ? way : far)), blocks,
        text: is.text === was.text || `${was.text.slice(-60)} -> ${is.text.slice(-60)}`, name: is.name === was.name,
      });
    });
  };
}
