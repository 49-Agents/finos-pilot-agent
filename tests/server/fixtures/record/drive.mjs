// A browser kept open for recording: each request to the unix socket is a piece of JavaScript that runs
// with `page` in hand. A unix socket, not a port, so that only this user can drive the signed-in browser.
//
//   PLAYWRIGHT_FROM=<a folder with node_modules/playwright>/ STATE=<dir>/state.json SOCK=<dir>/drive.sock \
//     node drive.mjs &
//   curl -s --unix-socket <dir>/drive.sock http://d/ --data-binary 'return page.url()'
//
// STATE is the shared signed-in Playwright state, which is only read here. LOGIN names the script that renews it in
// place, given the folder of STATE as its argument; without LOGIN nothing renews the sign-in, as it must be for an
// account that is never to be signed in anew. Our page add-on in front of the shared copy is switched off for this
// browser, so the app behaves as released.
//
// DEFAULT_AGENT=http://<address of the recorder>:6060 puts the recorder in the place of the deployment's default
// agent, in this browser only: what the setting AI_API_URL does for everyone. A plain user can reach no other
// agent. Its answers then arrive in one piece, so this is for what the app sends, not for how text streams.
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import { createRequire } from 'node:module';
import { dirname } from 'node:path';

const { PLAYWRIGHT_FROM, STATE, SOCK, BASE = 'http://localhost:3000', LOGIN,
  DEFAULT_AGENT, AI_API = 'http://localhost:7777' } = process.env;
if (!PLAYWRIGHT_FROM || !STATE || !SOCK) {
  console.error('set PLAYWRIGHT_FROM (a folder whose node_modules hold playwright, with a / at its end), STATE and SOCK');
  process.exit(2);
}
const { chromium } = createRequire(PLAYWRIGHT_FROM)('playwright');

const browser = await chromium.launch({ channel: 'chrome', headless: true });
const context = await browser.newContext({ viewport: { width: 1500, height: 950 }, storageState: STATE, baseURL: BASE });
await context.route('**/our-agent/**', (route) => route.fulfill({ status: 200, contentType: 'text/javascript', body: '' }));
if (DEFAULT_AGENT) {
  const allow = {
    'access-control-allow-origin': BASE, 'access-control-allow-methods': '*',
    'access-control-allow-headers': 'authorization, content-type, x-trace-id',
  };
  await context.route(`${AI_API}/**`, async (route) => {
    if (route.request().method() === 'OPTIONS') return route.fulfill({ status: 204, headers: allow });
    const { pathname, search } = new URL(route.request().url());
    const answer = await route.fetch({ url: DEFAULT_AGENT + pathname + search, timeout: 90000 });
    return route.fulfill({ status: answer.status(), headers: { ...answer.headers(), ...allow }, body: await answer.body() });
  });
}
const page = await context.newPage();
const logs = [];
page.on('console', (m) => logs.push(`${m.type()}: ${m.text()}`.slice(0, 300)));
page.on('pageerror', (e) => logs.push(`pageerror: ${e.message}`.slice(0, 300)));

const panel = () => page.locator('[data-panel-id="right-panel"]');
const helpers = {
  logs,
  panel,
  // Signing in deletes every other session of the user, so all browsers must share one state file:
  // take its cookie again when this one has been signed out.
  adopt: async () => context.addCookies(JSON.parse(fs.readFileSync(STATE, 'utf8')).cookies),
  // If this browser has been signed out, comes back to `path`: with the shared cookie first, and with a fresh
  // sign-in in place only if that one is dead too and LOGIN is set. Answers false, doing nothing, when it is still
  // signed in.
  ensure: async (path) => {
    for (const renew of [false, true]) {
      if (!page.url().includes('/login') && !renew) return false;
      if (renew && !LOGIN) break;
      if (renew) execFileSync('node', [LOGIN, dirname(STATE)], { timeout: 80000, stdio: 'ignore' });
      await context.clearCookies();
      await helpers.adopt();
      await page.goto(path, { waitUntil: 'networkidle' });
      await page.waitForTimeout(12000);
      if (!page.url().includes('/login')) return true;
    }
    throw new Error('still signed out');
  },
  sleep: (ms) => new Promise((r) => setTimeout(r, ms)),
  chatText: async (chars = 600) => (await panel().innerText()).slice(-chars),
  ask: async (text) => {
    const box = panel().locator('[contenteditable=true], textarea').last();
    await box.click();
    await page.keyboard.insertText(text);
    await page.waitForTimeout(300);
    await page.keyboard.press('Enter');
  },
};

const AsyncFunction = Object.getPrototypeOf(async () => {}).constructor;
const server = http.createServer((req, res) => {
  let code = '';
  req.on('data', (chunk) => { code += chunk; });
  req.on('end', async () => {
    let out;
    try {
      out = { ok: true, result: await new AsyncFunction('page', 'context', 'h', code)(page, context, helpers) };
    } catch (error) {
      out = { ok: false, error: String(error).slice(0, 1500) };
    }
    res.end(JSON.stringify(out) + '\n');
  });
});
fs.rmSync(SOCK, { force: true });
server.listen(SOCK, () => { fs.chmodSync(SOCK, 0o600); console.log('driver ready'); });
for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, async () => { await browser.close(); fs.rmSync(SOCK, { force: true }); process.exit(0); });
