// The other end of the relay, for tests: a small server that speaks the agent server's contract
// (docs/contracts/agent-server.md sections 2, 3, 5, 6) and plays what a test tells it to.

import http from "node:http";

const json = (response, value, status = 200) => {
  response.writeHead(status, { "content-type": "application/json" });
  response.end(JSON.stringify(value));
};

const body = async (request) => {
  const parts = [];
  for await (const part of request) parts.push(part);
  return parts.length ? JSON.parse(Buffer.concat(parts).toString()) : null;
};

export async function startAgent() {
  const agent = {
    /** Every page message in order: { type, … , at }. */
    messages: [],
    /** Every question: { chat, question, at }. */
    questions: [],
    /** Ids of the runs the page asked to resume. */
    resumed: [],
    /** What hello is answered with; a function, so a test can delay or refuse it. */
    hello: async () => ({ ok: true, agent: { name: "49 Pilot", version: "test" }, protocol: "1.0", runs: [] }),
    /** Plays an answer: async (turn) => {…}. */
    play: async (turn) => { turn.say("Nothing to do."); },
    port: 0,
  };
  const waiting = new Map();
  let count = 0;

  /** One answer stream. */
  const play = async (request, question, response) => {
    const run = `r_test${++count}`;
    let lastRun = null;
    let called = false;
    let cut = false;
    const send = (name, data) => {
      if (name === "screenState" && data?.kind === "run") lastRun = data;
      called = name === "copilotFunctionCall";
      if (!response.writableEnded) response.write(`event: ${name}\ndata: ${JSON.stringify(data)}\n\n`);
    };
    const turn = {
      run, question, chat: request.headers["x-trace-id"], messages: question.messages, send,
      raw: (text) => response.write(text),
      /** Leave the relay with no final run state, as when the server vanishes. */
      cut() { cut = true; },
      say: (delta) => send("copilotMessageChunk", { delta }),
      step: (message) => send("copilotStatusUpdate", { eventType: "INFO", message, group: "reasoning" }),
      state: (kind, data) => send("screenState", { v: 1, run, kind, data }),
      /** Sends a command and resolves with the page's result, or null after `patience` ms. */
      command(name, args = {}, { patience = 12000, ...envelope } = {}) {
        const id = `c_${run}_${++count}`;
        const full = { v: 1, id, run, name, args, reply_path: "/v1/screen", timeout_ms: 10000, ...envelope };
        const answer = new Promise((done) => {
          waiting.set(full.id, done);
          setTimeout(done, patience, null);
        });
        send("screenCommand", full);
        return answer;
      },
      wait: (ms) => new Promise((done) => setTimeout(done, ms)),
      /** Resolves when the browser lets go of the stream. */
      gone: new Promise((done) => response.on("close", done)),
    };
    await agent.play(turn);
    if (lastRun && !cut && !called && !["done", "stopped", "failed"].includes(lastRun.data?.state)) {
      send("screenState", { ...lastRun, data: { ...lastRun.data, state: "done" } });
    }
    response.end();
  };

  const server = http.createServer(async (request, response) => {
    // The page and Workspace's API are two origins; the API allows the page, so we do.
    response.setHeader("Access-Control-Allow-Origin", request.headers.origin ?? "*");
    response.setHeader("Access-Control-Allow-Credentials", "true");
    if (request.method === "OPTIONS") {
      response.setHeader("Access-Control-Allow-Methods", "GET, POST");
      response.setHeader("Access-Control-Allow-Headers", request.headers["access-control-request-headers"] ?? "");
      return response.writeHead(204).end();
    }
    try {
      const { pathname } = new URL(request.url, "http://agent");
      const at = Date.now();
      if (pathname.endsWith("/v1/query")) {
        const question = await body(request);
        const last = question.messages.findLast((message) => message.role === "human");
        agent.questions.push({ chat: request.headers["x-trace-id"], question: last?.content, messages: question.messages, at });
        response.writeHead(200, { "content-type": "text/event-stream", "cache-control": "no-cache" });
        response.flushHeaders();
        await play(request, question, response);
      } else if (pathname.endsWith("/v1/screen")) {
        const message = await body(request);
        agent.messages.push({ ...message, at });
        if (message.type === "hello") {
          const answer = await agent.hello(message);
          json(response, answer ?? {}, answer ? 200 : 404);
        } else {
          waiting.get(message.id)?.(message);
          json(response, { ok: true });
        }
      } else if (/\/v1\/runs\/[^/]+\/resume$/.test(pathname)) {
        await body(request);
        agent.resumed.push(pathname.split("/").at(-2));
        json(response, { ok: true });
      } else json(response, { ok: false, error: "not_found" }, 404);
    } catch (error) {
      if (!response.headersSent) json(response, { ok: false, error: String(error) }, 500);
      else response.end();
    }
  });
  await new Promise((done) => server.listen(0, "127.0.0.1", done));
  agent.port = server.address().port;
  agent.of = (type) => agent.messages.filter((message) => message.type === type);
  agent.close = () => { server.closeAllConnections(); server.close(); };
  return agent;
}
