/* Browser portion of the disposable Windows rehearsal. No Discord egress. */
const assert = require("node:assert/strict");
const { chromium } = require("playwright-core");

const relay = "https://100000000000000001.discordsays.com";
const parent = "https://offline-discord.test/";
const backend = "http://127.0.0.1:8799";

async function open(browser, hidden) {
  const page = await browser.newPage();
  const views = {ids: new Set(), heartbeats: 0, configs: 0, authenticated: false};
  await page.route("**/*", async route => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.href === parent) return route.fulfill({
      contentType:"text/html",
      body:`<iframe title="Activity" src="${relay}/" style="height:100vh;width:100%"></iframe>`,
    });
    if (url.origin !== relay) return route.abort();
    const headers = await request.allHeaders();
    const post = request.method() === "POST";
    delete headers.host;
    delete headers["content-length"];
    if (post) headers.origin = relay;
    const view = headers["x-harpy-activity-instance"];
    if (view) views.ids.add(view);
    try {
      const response = await fetch(backend + url.pathname + url.search, {
        method: request.method(), headers, body: post ? request.postData() : undefined,
        signal: AbortSignal.timeout(8000),
      });
      if (response.ok && url.pathname === "/api/activity/config") views.configs++;
      if (response.ok && post && url.pathname === "/api/discord/session") views.authenticated = true;
      if (response.ok && post && url.pathname === "/api/activity/presence" &&
          request.postDataJSON().action === "heartbeat") {
        assert(headers.authorization);
        views.heartbeats++;
      }
      await route.fulfill({status:response.status, contentType:response.headers.get("content-type"),
        body:Buffer.from(await response.arrayBuffer())});
    } catch (error) {
      if (!page.isClosed()) throw error;
    }
  });
  await page.goto(parent);
  const activity = page.frameLocator("iframe");
  if (hidden) {
    await activity.locator("body").evaluate(() => {
      Object.defineProperty(document, "visibilityState", {get:() => "hidden"});
      document.dispatchEvent(new Event("visibilitychange"));
    });
  }
  await activity.getByRole("button", {name:"Present credentials"}).click();
  const picker = activity.locator("#dm-campaign-select");
  await picker.getByRole("option", {name:/Synthetic server 2/}).waitFor({state:"attached"});
  assert(views.authenticated && views.ids.size === 1);
  return {page, activity, picker, views};
}

async function end(view, dialog) {
  const enrollment = view.activity.locator("#enrollment-dialog[open]");
  const locator = dialog ? view.activity.locator("#dm-campaign-dialog")
    : (await enrollment.count()) ? enrollment : view.activity.locator(".campaign-actions");
  await locator.getByRole("button", {name:"End Activity view"}).click();
  await view.activity.getByText("HarpyEngine confirmed this view ended.", {exact:false}).waitFor();
}

(async () => {
  const browser = await chromium.launch({headless:true});
  try {
    const a = await open(browser, true);
    const b = await open(browser, false);
    assert.notEqual([...a.views.ids][0], [...b.views.ids][0]);
    await b.picker.selectOption({index:2});
    await b.activity.getByRole("button", {name:"Open campaign file"}).click();
    const switcher = b.activity.getByRole("combobox", {name:"Switch campaign"});
    await switcher.waitFor();
    const previous = await switcher.inputValue();
    await switcher.selectOption({index:0});
    const changed = Date.now() + 15000;
    while (b.views.configs < 2 && Date.now() < changed) await b.page.waitForTimeout(200);
    assert(b.views.configs >= 2, "Campaign switch did not reload the Activity");
    const signIn = b.activity.getByRole("button", {name:"Present credentials"});
    await switcher.or(signIn).filter({visible:true}).first().waitFor();
    if (await signIn.isVisible()) await signIn.click();
    await switcher.waitFor();
    assert.notEqual(await switcher.inputValue(), previous);
    assert.equal(b.views.ids.size, 1, "Campaign navigation created a new view");
    const deadline = Date.now() + 18000;
    while (a.views.heartbeats < 2 && Date.now() < deadline) await a.page.waitForTimeout(200);
    assert(a.views.heartbeats >= 2, "The hidden, mailbox-free DM picker stopped checking in");
    await end(a, true);
    await end(b, false);
    await a.page.context().close();
    await b.page.context().close();
    console.log("Chromium: signed-in DM picker without mailbox, hidden heartbeat, separate same-account views, campaign navigation and acknowledged departures passed.");
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
