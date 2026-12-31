// What the page tests do again and again.

export const pause = (ms) => new Promise((done) => setTimeout(done, ms));

/** Waits until `test()` is true. */
export async function until(test, ms, what) {
  const end = Date.now() + ms;
  while (!(await test())) {
    if (Date.now() > end) throw new Error(`waited ${ms} ms in vain for ${what}`);
    await pause(50);
  }
}

/** Opens the account's first dashboard, which must have tabs, on its second tab:
    { id, tab, tabName }. Their app is loaded once; the rest is clicks. */
export async function firstDashboard(b) {
  await b.open("/app");
  const { page } = b;
  const entry = page.locator('#sidebar [id^="tab-"]:not([id$="-tooltip"])').first();
  await entry.waitFor();
  const id = (await entry.getAttribute("id")).replace("tab-", "");
  await entry.click();
  await page.waitForURL((url) => url.pathname === `/app/${id}`);
  const tab = page.locator("#workarea .group\\/widget.overflow-auto > button").nth(1);
  await tab.click();
  await page.waitForURL((url) => url.searchParams.has("tab"));
  await page.locator("[data-widget-id]").nth(1).waitFor();
  return { id, tab: new URL(page.url()).searchParams.get("tab"), tabName: (await tab.innerText()).trim() };
}

let lastChat = Promise.resolve();
/** Starts a new chat, with the panel open. One at a time in all windows of a run, some ms apart: their app
    knows a chat by the millisecond it was made in, takes two of one account with the same one for one chat,
    and from then on does not load for that account any more. */
export function newChat(b) {
  const made = lastChat.then(async () => {
    await b.page.evaluate(() => window.dispatchEvent(new CustomEvent("expandCopilotIfHidden")));
    // Out of the way of a light that still stands, the box is a pill although their panel is open.
    if (await b.page.locator("html[data-oa-aside]").count()) await b.page.locator(".pill-main").click();
    await b.page.getByLabel("Create a new chat").first().click();
    await pause(5);
  });
  lastChat = made.catch(() => {});
  return made;
}

/** Waits until every widget in view shows its content instead of their loading logo. */
export const widgetsLoaded = (b) => b.page.waitForFunction(() =>
  [...document.querySelectorAll("[data-widget-id] :is(.logo-stage, .logo-fade)")].every((logo) => {
    const { top, bottom } = logo.getBoundingClientRect();
    return bottom <= 0 || top >= window.innerHeight;
  }));
