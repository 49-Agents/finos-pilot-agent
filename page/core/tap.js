// Reads along when their app talks to a custom agent. This is the only way in for commands: the
// body of an answer to a request their app itself sent.

import { isOurs } from "./config.js";
import { isQuery, readRelay } from "./channel.js";

const wait = (ms) => new Promise((done) => setTimeout(done, ms));

/** Cuts a stream of text into its events: { event, data } with data as the text sent. */
export class EventReader {
  #rest = "";

  read(text) {
    this.#rest += text;
    const events = [];
    for (;;) {
      const end = /\r\n\r\n|\n\n|\r\r/.exec(this.#rest);
      if (!end) return events;
      const block = this.#rest.slice(0, end.index);
      this.#rest = this.#rest.slice(end.index + end[0].length);
      let event = "message";
      const data = [];
      for (const line of block.split(/\r\n|\n|\r/)) {
        const [, field, value] = /^([^:]+)(?:: ?(.*))?$/.exec(line) ?? [];
        if (field === "event") event = value ?? "";
        if (field === "data") data.push(value ?? "");
      }
      if (data.length) events.push({ event, data: data.join("\n") });
    }
  }
}

let going = false;
/** Is the tab leaving this page (reload, close, sign-out)? */
export const leaving = () => going;

export function watchLeaving() {
  // beforeunload can be taken back ("Stay on page?"), and a download fires it too.
  window.addEventListener("beforeunload", () => {
    going = true;
    setTimeout(() => { going = false; }, 3000);
  });
  window.addEventListener("pagehide", () => { going = true; });
  window.addEventListener("pageshow", () => { going = false; });
}

/** Gives their app the same response while `sink` gets a copy of every piece.
    sink: { piece(text), end("done" | "aborted" | "broken") } */
function readAlong(response, sink) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  const quietly = (fn) => { try { fn(); } catch (error) { console.error("[our-agent]", error); } };
  const body = new ReadableStream({
    async start(controller) {
      try {
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          controller.enqueue(value);
          quietly(() => sink.piece(decoder.decode(value, { stream: true })));
        }
        quietly(() => sink.end("done"));
        controller.close();
      } catch (error) {
        // A reload cuts the stream, and their app would write "An error has occurred" into the
        // chat in its last moment. The page is going: it gets no answer instead.
        if (leaving()) await wait(3500);
        quietly(() => sink.end(error?.name === "AbortError" ? "aborted" : "broken"));
        controller.error(error);
      }
    },
    cancel: (reason) => reader.cancel(reason),
  });
  const { status, statusText, headers, url } = response;
  const same = new Response(body, { status, statusText, headers });
  Object.defineProperty(same, "url", { value: url });
  return same;
}

const isEventStream = (response) =>
  response.ok && response.body && /\btext\/event-stream\b/i.test(response.headers.get("content-type") ?? "");

/** The hook that boot.js puts between their app and the relay.
    asks: { before(question): Promise, event(question, name, data), ended(question, how), foreign(name) }
    A question is { relay, target, chat, signal }. All requests of one run carry the same signal; by that
    runs.js knows the next leg of a run from a new question. */
export function createHook(asks) {
  return async ({ url, input, init }, send) => {
    const request = input instanceof Request ? input : null;
    const agent = readRelay(url, init?.headers ?? request?.headers);
    const method = init?.method ?? request?.method ?? "GET";
    const mine = agent && method.toUpperCase() === "POST" && isQuery(agent);
    if (!mine) {
      const response = await send();
      if (agent && !isOurs(agent.target) && isEventStream(response)) {
        const reader = new EventReader();
        return readAlong(response, {
          piece: (text) => reader.read(text).forEach(({ event }) => asks.foreign(event)),
          end() {},
        });
      }
      return response;
    }

    const question = { ...agent, signal: init?.signal ?? request?.signal ?? null };
    // Stopped while our files were still loading: nothing leaves, and no run begins.
    if (question.signal?.aborted) return send();
    await asks.before(question);
    let response;
    try {
      response = await send();
    } catch (error) {
      if (leaving()) await wait(3500);
      asks.ended(question, error?.name === "AbortError" ? "aborted" : "broken");
      throw error;
    }
    if (!isEventStream(response)) {
      asks.ended(question, "broken");
      return response;
    }
    const reader = new EventReader();
    return readAlong(response, {
      piece(text) {
        for (const { event, data } of reader.read(text)) {
          let value;
          try { value = JSON.parse(data); } catch { continue; }
          asks.event(question, event, value);
        }
      },
      end: (how) => asks.ended(question, how),
    });
  };
}
