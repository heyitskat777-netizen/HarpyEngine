/* Synthetic Discord iframe for the installed Activity launcher. Only loopback is proxied. */
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const {setTimeout:sleep} = require("node:timers/promises");
const {chromium} = require(process.env.HARPY_ACTIVITY_TEST_PLAYWRIGHT ?? "playwright-core");

const policy = "/api/activity/handler-activity";
const filings = "/api/activity/scene-work";
const parent = "https://offline-discord.test/";

async function run(fixture, phase) {
  const {origin, discord_activity_origin:proxy, campaign, otherCampaign, rooms, users} = fixture;
  const backend = new URL(origin);
  assert.equal(backend.hostname, "127.0.0.1");
  assert.equal(backend.protocol, "http:");
  const browser = await chromium.launch({
    executablePath:process.env.HARPY_ACTIVITY_TEST_CHROME || undefined, headless:true,
    args:["--disable-background-networking", "--proxy-server=127.0.0.1:9", "--host-resolver-rules=MAP * ~NOTFOUND"],
  });
  const askKeys = [];
  let loseAck = phase === "play";

  async function enter(role, target = campaign) {
    const page = await browser.newPage();
    page.setDefaultTimeout(9000);
    const url = new URL(proxy);
    url.searchParams.set("guild_id", fixture.guild);
    url.searchParams.set("campaign", target);
    let session;
    await page.route("**/*", async route => {
      const incoming = route.request();
      const address = new URL(incoming.url());
      if (address.href === parent) return route.fulfill({
        contentType:"text/html",
        body:'<iframe title="Activity" style="width:100%;height:95vh;border:0" src="' + url.href + '"></iframe>',
      });
      if (address.origin !== proxy) return route.abort();
      if (address.pathname === "/discord-sdk.js") return route.fulfill({
        contentType:"text/javascript",
        body:"export class DiscordSDK {" +
          "guildId = new URLSearchParams(location.search).get('guild_id'); ready = async () => {};" +
          "commands = {authorize: async () => ({code:" + JSON.stringify(role) +
          "}), authenticate: async () => ({user:{id:" + JSON.stringify(users[role]) + "}})} }",
      });
      const headers = await incoming.allHeaders();
      delete headers.host;
      delete headers["content-length"];
      const post = incoming.method() === "POST";
      if (post) headers.origin = proxy;
      const reply = await fetch(origin + address.pathname + address.search, {
        method:incoming.method(), headers, body:post ? incoming.postData() : undefined,
        signal:AbortSignal.timeout(7000), redirect:"manual",
      });
      const body = Buffer.from(await reply.arrayBuffer());
      if (address.pathname === "/api/discord/session" && reply.ok) {
        const signed = JSON.parse(body);
        assert.equal(signed.discord_user_id, users[role]);
        session = signed.session;
      }
      if (role === "invited" && post && address.pathname === filings + "/ask" && reply.ok) {
        const action = incoming.postDataJSON();
        if (phase === "escalation") {
          assert.equal(action.allow_handler_escalation, true);
          assert.equal(action.cue, "report");
          assert.equal(action.source, rooms.private.transmission);
          assert.equal(action.allow_private_handler_reply, undefined);
        } else assert(action.allow_private_handler_reply);
        askKeys.push(headers["idempotency-key"]);
        if (loseAck) {
          loseAck = false;
          return route.fulfill({status:502, json:{error:"Synthetic acknowledgement lost."}});
        }
      }
      return route.fulfill({status:reply.status, contentType:reply.headers.get("content-type"), body});
    });
    await page.goto(parent);
    const view = page.frameLocator("iframe");
    await view.getByRole("button", {name:"Present credentials"}).click();
    await view.locator('#campaign-switch option[value="' + target + '"]').waitFor({state:"attached"});
    await view.locator("#desk-context").waitFor();
    assert.equal(await view.locator("#campaign-switch").inputValue(), target);
    const closeInbox = view.getByRole("button", {name:"Close inbox"});
    if (await closeInbox.isVisible()) await closeInbox.click();
    async function read(resource) {
      return fetch(origin + resource + "?campaign=" + target, {
        headers:{Authorization:"Bearer " + session}, signal:AbortSignal.timeout(5000), redirect:"manual",
      });
    }
    return {page, view, read};
  }

  async function openRoom(view, room) {
    const scenes = view.getByRole("button", {name:"Scenes", exact:true});
    if (await scenes.getAttribute("aria-current") !== "page") await scenes.click();
    if (await view.locator("#room-pane").isVisible()) {
      if (await view.locator("#room-name").textContent() === room.title) return;
      await view.locator("#back").click();
    }
    await view.getByRole("button", {name:"Open " + room.title, exact:true}).click();
    await view.getByRole("heading", {name:room.title, exact:true}).waitFor();
  }

  async function toggleHandler(view, enabled) {
    await view.getByRole("button", {name:"Facilitator", exact:true}).click();
    await view.locator("#facilitator-handler-activity").click();
    const dialog = view.getByRole("dialog", {name:"AI Handler", exact:true});
    const action = enabled ? "Enable AI Handler" : "Stop AI Handler";
    await dialog.getByRole("button", {name:action, exact:true}).click();
    await dialog.getByText(enabled ? "AI Handler is enabled." : "AI Handler is off.", {exact:true}).waitFor();
    await dialog.getByRole("button", {name:"Close ai handler"}).click();
  }

  async function setClock(seconds) {
    const dest = path.join(fixture.runtime, "ordinary-clock");
    const temp = dest + "-browser-next";
    await fs.writeFile(temp, String(seconds));
    for (let attempt = 0; ; attempt++) {
      try { await fs.rename(temp, dest); return; }
      catch (error) {
        if (attempt === 8 || !["EACCES", "EBUSY", "EPERM"].includes(error.code)) throw error;
        await sleep(25);
      }
    }
  }

  const privateThread = "/api/communications/handler-" + fixture.application;
  const sharedPath = room => policy + "/" + room.id;
  const allow = view => view.getByRole("button", {name:"Allow AI Handler reply in this scene"});
  const withdraw = view => view.getByRole("button", {name:"Withdraw AI Handler consent"});
  async function waitForRead(person, resource, available) {
    const until = Date.now() + 8000;
    do {
      const result = await person.read(resource);
      assert.equal(result.status, 200);
      if (available(await result.json())) return;
      await sleep(250);
    } while (Date.now() < until);
    throw new Error("The scoped reply was not filed.");
  }

  async function sharedConsent(view, consent) {
    const update = view.locator("#scene-handler-reply");
    await (consent ? allow(view) : withdraw(view)).click();
    await (consent ? withdraw(view) : allow(view)).waitFor();
    return update;
  }

  async function question(view, room, retry = false) {
    await openRoom(view, room);
    await view.locator("#dialogue-entries").getByText(fixture.transmission, {exact:true}).waitFor();
    await view.getByRole("button", {name:"Ask Handler", exact:true}).click();
    const dialog = view.getByRole("dialog", {name:"Ask Handler"});
    await dialog.getByLabel("My transmission").selectOption(String(room.transmission));
    await dialog.getByLabel("Message to the Handler").fill(fixture.question);
    const choice = dialog.getByRole("checkbox", {name:"Request a private AI Handler reply"});
    assert.equal(await choice.isChecked(), false);
    await choice.check();
    await dialog.getByRole("button", {name:"Send to Handler", exact:true}).click();
    if (retry) {
      await dialog.getByText("Synthetic acknowledgement lost.").waitFor();
      await dialog.getByRole("button", {name:"Send to Handler", exact:true}).click();
    }
    const filed = view.getByRole("dialog", {name:"Scene filings"});
    await filed.getByRole("button", {name:"Open private Handler communications"}).waitFor();
    return filed;
  }

  try {
    if (phase === "pilot-profile") {
      const owner = await enter("role-pilot");
      await owner.view.getByRole("button", {name:"Pilot Profile", exact:true}).click();
      const profile = owner.view.locator("#profile-data");
      await profile.getByRole("heading", {name:"Special traits", exact:true}).waitFor();
      const bonds = profile.locator(".pilot-bond-summary");
      for (const value of Object.values(fixture.profile)) {
        await bonds.getByText(value, {exact:true}).waitFor();
      }
      assert((await bonds.textContent()).includes(fixture.profile.npcFeelings));
      await profile.getByRole("button", {name:"Bonds", exact:true}).click();
      const dialog = owner.view.getByRole("dialog", {name:"Bonds", exact:true});
      await dialog.getByText(fixture.profile.context, {exact:true}).waitFor();
      await dialog.getByText(fixture.profile.npcFeelings, {exact:true}).waitFor();
      const peer = await enter("invited");
      await peer.view.getByRole("button", {name:"Pilot Profile", exact:true}).click();
      await peer.view.locator("#profile-data").getByText(fixture.profile.context, {exact:true}).waitFor();
      assert.equal(await peer.view.getByText(fixture.profile.npcName, {exact:true}).count(), 0);
      console.log("Signed Pilot profiles display their own traits, shared Bond text and private NPC details.");
      return;
    }
    const pilot = await enter("invited");
    if (phase === "escalation") {
      const {view} = pilot;
      await openRoom(view, rooms.private);
      await view.locator("#dialogue-entries").getByText(fixture.transmission, {exact:true}).waitFor();
      await view.getByRole("button", {name:"Ask Handler", exact:true}).click();
      const dialog = view.getByRole("dialog", {name:"Ask Handler"});
      const choice = dialog.getByRole("checkbox", {name:"Allow one AI Handler escalation for this report"});
      const type = dialog.getByLabel("Request type");
      const source = dialog.getByLabel("My transmission");
      await type.selectOption("report");
      assert.equal(await choice.isVisible(), false);
      await source.selectOption(String(rooms.private.transmission));
      assert.equal(await choice.isChecked(), false);
      await choice.check();
      await type.selectOption("question");
      assert.equal(await choice.isVisible(), false);
      await type.selectOption("report");
      assert.equal(await choice.isChecked(), false);
      await choice.check();
      await dialog.getByRole("button", {name:"Send to Handler", exact:true}).click();
      const filed = view.getByRole("dialog", {name:"Scene filings"});
      await filed.getByText("You authorized one response through the prepared Escalate Play.").waitFor();
      await setClock(fixture.time + 120);
      await waitForRead(pilot, "/api/player-setup", body =>
        body.handler_notices?.some(notice => notice.id === fixture.grant && notice.state === "complete")
      );
      await waitForRead(pilot, filings, body =>
        body.items.some(item => item.handler_escalation && item.status === "filed")
      );
      await filed.getByRole("button", {name:"All filings", exact:true}).click();
      await filed.getByRole("button", {name:"Report · " + rooms.private.title, exact:true}).click();
      await filed.getByText("Escalation filed. Read the effect in your Handler Play notices.").waitFor();
      assert.equal(askKeys.length, 1);
      console.log("Signed Activity report consent filed its one prepared native Escalate Play.");
      return;
    }
    if (phase === "rejoin") {
      const {entries} = await (await pilot.read(privateThread)).json();
      assert.deepEqual(entries.map(entry => entry.body), [fixture.privateLine]);
      assert.equal((await (await pilot.read(policy)).json()).enabled, false);
      await openRoom(pilot.view, rooms.shared);
      assert.equal(await pilot.view.locator("#scene-handler-reply").isVisible(), false);
      console.log("Cold Activity rejoin retained exactly one private reply with the Handler stopped.");
      return;
    }
    const lead = await enter("handler");
    const outsider = await enter("other");
    const neighboring = await enter("invited", otherCampaign);
    assert.equal((await neighboring.read(policy)).status, 404);
    assert(!("handler_activity" in await (await neighboring.read("/api/player-setup")).json()));
    assert.equal(await outsider.view.locator("#facilitator-handler-activity").isVisible(), false);

    await toggleHandler(lead.view, true);
    // Reopen the Pilot's view so it obtains the new campaign policy and fresh room projection.
    await pilot.page.close();
    const member = await enter("invited");
    const receipt = await question(member.view, rooms.private, true);
    assert.equal(askKeys.length, 2);
    assert(askKeys[0] && askKeys[0] === askKeys[1]);
    await setClock(fixture.time + 120);
    await waitForRead(member, privateThread, body => body.entries.length === 1);
    await receipt.getByRole("button", {name:"Open private Handler communications"}).click();
    const history = member.view.locator("#communication-history");
    // The ordinary private thread refresh fetches the signed recipient's response.
    await history.getByText(fixture.privateLine, {exact:true}).waitFor({timeout:16000});
    assert.equal(await history.getByText(fixture.privateLine, {exact:true}).count(), 1);
    await member.view.getByRole("button", {name:"Close private communication"}).click();
    const outsiderThread = await outsider.read(privateThread);
    if (outsiderThread.ok) assert.deepEqual((await outsiderThread.json()).entries, []);
    else assert.equal(outsiderThread.status, 403);

    await openRoom(lead.view, rooms.shared);
    await openRoom(member.view, rooms.shared);
    await sharedConsent(lead.view, true);
    assert.equal((await (await member.read(sharedPath(rooms.shared))).json()).line, null);
    await sharedConsent(member.view, true);
    await setClock(fixture.time + 240);
    await waitForRead(member, sharedPath(rooms.shared), body => body.line);
    for (const person of [member, lead]) {
      await person.view.getByRole("button", {name:"Synchronize terminal"}).click();
      await person.view.locator("#scene-handler-reply").getByText(fixture.sharedLine, {exact:true}).waitFor();
    }
    assert.equal((await outsider.read(sharedPath(rooms.shared))).status, 403);
    assert.equal((await neighboring.read(sharedPath(rooms.shared))).status, 404);

    await member.page.close();
    const rejoined = await enter("invited");
    await openRoom(rejoined.view, rooms.shared);
    await rejoined.view.locator("#scene-handler-reply").getByText(fixture.sharedLine, {exact:true}).waitFor();
    await withdraw(rejoined.view).waitFor();

    await openRoom(lead.view, rooms.revoke);
    await openRoom(rejoined.view, rooms.revoke);
    await sharedConsent(lead.view, true);
    await sharedConsent(rejoined.view, true);
    await sharedConsent(rejoined.view, false);
    await setClock(fixture.time + 360);
    assert.equal((await (await lead.read(sharedPath(rooms.revoke))).json()).line, null);
    const pending = await question(rejoined.view, rooms.stop);
    await pending.getByRole("button", {name:"Close scene filings"}).click();
    await toggleHandler(lead.view, false);
    await setClock(fixture.time + 480);
    assert.equal((await (await rejoined.read(policy)).json()).enabled, false);
    const {entries} = await (await rejoined.read(privateThread)).json();
    assert.deepEqual(entries.map(entry => entry.body), [fixture.privateLine]);
    console.log("Activity UI verified enable, private reply and retry, shared consent, scope, rejoin, withdrawal and Stop.");
  } finally {
    await browser.close();
  }
}

const [fixturePath, phase] = process.argv.slice(2);
(async () => run(JSON.parse(await fs.readFile(fixturePath, "utf-8")), phase))().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
