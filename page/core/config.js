// What this installation is: version, address, and what the installer writes into config.json:
// the agent's name, the address of its server, and whether the page may invite to connect it.

export const PROTOCOL = "1.0";
export const PROTOCOL_MAJOR = 1;
export const BUILD = "2026.12.29-1";
export const BASE = new URL("../", import.meta.url);

export const config = {
  /** The agent's name, for texts the user reads. Never used in paths, keys or class names. */
  name: "49 Pilot",
  /** Address of the agent server. "" accepts any agent the user picked (development);
      null, when config.json could not be read, accepts none. */
  agent_base: null,
  /** May the page invite a user who has not met the agent yet to connect it? `false`, 0 or "off" in the file says no. */
  invite: true,
};

let settled;
/** Ends when config.json is read or could not be read, and never fails. Until then `config` holds only what
    stands above, and isOurs() is false for every address. The parts start before that. */
export const configured = new Promise((done) => { settled = done; });

/** Reads config.json into `config`. */
export async function loadConfig(fetch) {
  try {
    const answer = await fetch(new URL("config.json", BASE), { cache: "no-cache" });
    if (!answer.ok) throw new Error(`config.json: HTTP ${answer.status}`);
    const { name, agent_base, invite } = await answer.json();
    if (typeof name === "string" && name.trim()) config.name = name.trim();
    // The install writes a number; who writes the file by hand may write a text.
    config.invite = !/^(0|false|off)$/i.test(String(invite).trim());
    if (typeof agent_base !== "string") throw new Error("config.json: agent_base must be a text");
    if (agent_base) new URL(agent_base);
    config.agent_base = agent_base;
  } catch (error) {
    console.warn("[our-agent] no agent is accepted until config.json is right:", error);
  }
  settled();
}

/** Do these two lead to the same place? The same address can be written in several ways: with capitals in the
    name of the server, with its usual port, with a slash at the end. */
export function sameAddress(a, b) {
  if (!URL.canParse(a) || !URL.canParse(b)) return false;
  const [one, other] = [new URL(a), new URL(b)];
  const path = (url) => url.pathname.replace(/\/+$/, "") + url.search;
  return one.origin === other.origin && path(one) === path(other);
}

/** Does this address belong to our agent server? Compares origin and whole path segments, so
    http://agent:6070 does not let http://agent:60700 or http://agent:6070.evil.example in. */
export function isOurs(address, base = config.agent_base) {
  if (base === null) return false;
  let url;
  try { url = new URL(address); } catch { return false; }
  if (base === "") return true;
  const own = new URL(base);
  const path = own.pathname.replace(/\/+$/, "");
  return url.origin === own.origin && (url.pathname === path || url.pathname.startsWith(`${path}/`));
}
