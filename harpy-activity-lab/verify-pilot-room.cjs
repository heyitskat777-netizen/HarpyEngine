// Offline managed composer smoke test. Python owns the synthetic HTTP session.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require(process.env.HARPY_ACTIVITY_TEST_PLAYWRIGHT ?? "playwright-core");
const lines = require("node:readline").createInterface({input:process.stdin})[Symbol.asyncIterator]();
const origin = "https://activity.invalid";
const shell = fs.readFileSync(path.join(__dirname, "index.html"), "utf8").split('<script type="module">')[0];
const pageBody = shell + `<script type="module">
  import {foundationUI} from "/foundation-ui.js";
  const get = path => fetch(path).then(response => response.json());
  const refresh = async () => ui.update(await get("/api/player-setup"));
  const send = (step,data,key) => fetch("/api/player-setup/" + step, {
    method:"POST", headers:{"Idempotency-Key":key,"Content-Type":"application/json"},
    body:JSON.stringify(data)
  }).then(response => response.json());
  const noop = () => {};
  const ui = foundationUI(send, id => get("/api/rooms/" + id + "/transcript"),
    noop, {enabled:()=>false}, noop, refresh, {picture:async()=>{}},
    noop, noop, noop, noop, noop, noop, {saveSceneRead:async()=>{}});
  await refresh();
  ui.openRecordedScene("relay");
</script>`;

(async () => {
  const browser = await chromium.launch({executablePath:process.env.HARPY_ACTIVITY_TEST_CHROME});
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(10000);
    page.on("pageerror", error => console.error(error));
    const writes = [];
    await page.route("**/*", async route => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.origin !== origin) return route.abort();
      const file = url.pathname;
      if (file === "/") return route.fulfill({contentType:"text/html",body:pageBody});
      if (/^\/[\w-]+\.(css|js|json)$/.test(file)) return route.fulfill({path:path.join(__dirname,file)});
      if (!file.startsWith("/api/")) return route.abort();
      const body = request.postDataJSON();
      if (body) writes.push(body);
      process.stdout.write(JSON.stringify([file,body,request.headers()["idempotency-key"]]) + "\n");
      const json = JSON.parse((await lines.next()).value);
      await route.fulfill({json});
    });
    await page.goto(origin);
    await page.getByText("Awaiting first transmission.", {exact:true}).waitFor();
    const text = "I will keep this log.";
    await page.getByLabel("Dialogue or narration").fill(text);
    await page.getByRole("button",{name:"File transmission",exact:true}).click();
    for (let pass=0;pass<2;pass++) {
      if (pass) await page.reload();
      const rows = page.locator("#dialogue-entries .dialogue-entry");
      await rows.getByText("I can check the time.", {exact:true}).waitFor();
      assert.equal(await rows.count(),2);
      assert.equal(await rows.getByText(text,{exact:true}).count(),1);
      assert.match(await rows.first().innerText(),/TALLY/);
    }
    assert.deepEqual(writes,[{target:"relay",text}]);
  } finally {
    await browser.close();
  }
})().catch(error => {console.error(error); process.exitCode = 1;}).finally(() => process.stdin.destroy());
