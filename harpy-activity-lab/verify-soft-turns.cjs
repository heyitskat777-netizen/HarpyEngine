// Invoked by verify_soft_turns.py. All browser requests are intercepted in memory.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const readline = require("node:readline");
const { chromium } = require(process.env.HARPY_ACTIVITY_TEST_PLAYWRIGHT ?? "playwright-core");

const input = readline.createInterface({input: process.stdin});
const lines = input[Symbol.asyncIterator]();
const origin = "https://activity.invalid";
const head = fs.readFileSync(path.join(__dirname, "index.html"), "utf8")
  .split('<link rel="stylesheet" href="/foundation-ova.css">')[0];
const pageBody = head + `<link rel="stylesheet" href="/foundation-ova.css">
  <main id="campaign-setup-panels"></main>
  <script type="module">
    import {mountActivityAITrial} from "/p2-desk.js";
    await mountActivityAITrial(document.querySelector("main"), fetch).refresh();
  </script>`;

async function run(browser) {
  const errors = [];
  const writes = [];
  async function seat(name, width) {
    const page = await browser.newPage({viewport:{width, height:850}});
    page.setDefaultTimeout(7000);
    page.on("pageerror", error => { console.error(error); errors.push(error); });
    await page.route("**/*", async route => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.origin !== origin) return route.abort();
      const file = url.pathname;
      if (file === "/") return route.fulfill({contentType:"text/html", body:pageBody});
      if (/^\/[\w/-]+\.(css|m?js|json)$/.test(file)) {
        return route.fulfill({path:path.join(__dirname, file)});
      }
      if (!/\/(review-scenes|status|timeline|input)$/.test(file)) return route.fulfill({status:404});
      const data = request.postDataJSON();
      if (data) writes.push(data);
      process.stdout.write(JSON.stringify([name, file, request.headers()["idempotency-key"], data]) + "\n");
      const [status, json] = JSON.parse((await lines.next()).value);
      await route.fulfill({status, json});
    });
    await page.goto(origin);
    await page.getByLabel("In-character dialogue").waitFor();
    return page;
  }

  const sender = await seat("sender", 1280);
  const target = sender.getByLabel("Ask a Pilot to take point");
  const message = sender.getByLabel("In-character dialogue");
  const ask = async question => {
    assert.equal(await target.locator("option").count(), 2);
    await target.selectOption({index:1});
    await message.fill(question);
    await sender.getByText("Send scene dialogue").click();
    await sender.getByText(question, {exact:true}).waitFor();
    assert.equal(await target.inputValue(), "");
    assert.equal(await sender.getByLabel("Take point?", {exact:true}).count(), 0);
  };
  await ask("Can you take point?");
  await sender.getByText("I can keep the log.", {exact:true}).waitFor();
  const owner = await seat("owner", 360);
  const answer = owner.getByLabel("Take point?", {exact:true});
  const reply = owner.getByLabel("In-character reply on scene comms");
  const send = owner.getByText("Send my answer");
  assert.equal(await answer.inputValue(), "");
  for (const page of [sender, owner]) {
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  }
  await owner.getByLabel("Audience").selectOption("private");
  await owner.getByLabel("In-character dialogue").fill("Keep this draft private.");
  await answer.selectOption("refuse");
  await reply.fill("No, I need to stay here.");
  await send.click();
  await owner.getByText("No, I need to stay here.", {exact:true}).waitFor();
  assert.equal(await owner.getByLabel("In-character dialogue").inputValue(), "Keep this draft private.");
  assert.equal(await owner.getByLabel("Audience").inputValue(), "private");
  await owner.reload();
  await owner.getByText("No, I need to stay here.", {exact:true}).waitFor();
  assert.equal(await answer.count(), 0);

  await message.fill("I see the watch change.");
  await sender.getByText("Send scene dialogue").click();
  await sender.getByText("I see the watch change.", {exact:true}).waitFor();
  assert.deepEqual(Object.keys(writes.at(-1)).sort(),
    ["expected_scene_revision", "fictional_channel", "speaker", "text"]);
  await ask("Take point next time?");
  await owner.reload();
  await answer.selectOption("accept");
  await reply.fill("Yes, next time.");
  const item = sender.getByRole("listitem").filter({hasText:"Take point next time?"});
  await item.getByText("Correct my dialogue").click();
  assert.ok(await target.isHidden());
  await sender.getByText(/Saving replaces this request/).waitFor();
  await message.fill("I will take the next watch.");
  await sender.getByText("Save correction").click();
  await sender.getByText("I will take the next watch.", {exact:true}).waitFor();
  await send.click();
  await owner.getByText(/PEER_TURN_UNAVAILABLE/).waitFor();
  assert.equal(await reply.inputValue(), "Yes, next time.");
  assert.equal(writes.at(-1).point_answer, "accept");
  assert.ok(!("reserve_point_for" in writes.at(-2)));

  await target.selectOption({index:1});
  await sender.getByLabel("Audience").selectOption("private");
  assert.ok(await target.isHidden());
  await message.fill("Private watch notes.");
  await sender.getByText("Send scene dialogue").click();
  await sender.getByText(/every human participant consents/).waitFor();
  assert.equal(writes.at(-1).fictional_channel, "private");
  for (const key of ["reserve_point_for", "covers_turn", "point_answer", "source_id"]) {
    assert.ok(!(key in writes.at(-1)));
  }
  await owner.getByRole("button", {name:"Refresh scene dialogue"}).click();
  await owner.getByText(/every human participant consents/).waitFor();
  assert.equal(await answer.count(), 0);
  assert.ok(await owner.getByLabel("In-character dialogue").isHidden());
  assert.deepEqual(errors, []);
}

(async () => {
  const browser = await chromium.launch({executablePath:process.argv[2], headless:true});
  try { await run(browser); } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; }).finally(() => input.close());
