// Exercise the shipped modules offline. No Discord SDK, credentials or real messages.
import assert from "node:assert/strict";
import vm from "node:vm";
import fs from "node:fs";

const modules = new Map();
const stub = "export const closePopup=()=>{}, popupAction=()=>{}, recordStatus=()=>{}, draftScope=()=>{}, discardTextDraft=()=>{};";
function load(name) {
  if (!modules.has(name)) {
    const source = ["/popup-ui.js", "/text-drafts.js"].includes(name)
      ? stub : fs.readFileSync(new URL("." + name, import.meta.url), "utf8");
    assert.ok(source, name);
    modules.set(name, new vm.SourceTextModule(source, {identifier:name}));
  }
  return modules.get(name);
}
const node = () => ({append(){}, replaceChildren(){}, classList:{add(){}}});
globalThis.document = {createElement:node};
globalThis.fetch = async () => ({ok:true, json:async () => []});
const entry = new vm.SourceTextModule('import "/foundation-ui.js"; import "/campaign-setup-progress.js"; import "/mission-desk.js"');
await entry.link(load);
await entry.evaluate();
const {missionBlocker, myScenePlay} = load("/mission-desk.js").namespace;
const {workflow} = load("/campaign-setup-progress.js").namespace;
const {createShiftHandover, sceneStatus} = load("/shift-handover.js").namespace;
const {dmStatus} = load("/mail-spool.js").namespace;
const {automaticReplyNotice, postLengthError} = load("/foundation-ui.js").namespace;
const mission = {phase:"offered", offered:2, answered:1, accepted:1, actions:["cancel"],
  blocked:{dispatch:"Finish the pending scene Play before dispatching a mission."}};
assert.match(missionBlocker(mission), /pending scene Play/);
assert.match(missionBlocker({...mission,blocked:{dispatch:"Every offered player must answer"}}), /one invited Pilot/);
const play = {room:"r", id:"p", pending:[{owner:"handler",id:"h"}]};
assert.equal(myScenePlay({stage:"active", scene_mail:[play]}), undefined);
assert.deepEqual(myScenePlay({stage:"handler", handler_choices:[{room:"r",root:"p",choice:{id:"h"}}]}), ["r","p","h"]);
assert.deepEqual(myScenePlay({stage:"active",scene_mail:[{...play,pending:[{owner:"pilot",id:"m"}]}]}), ["r","p","m"]);
assert.match(missionBlocker({...mission,answered:2}), /pending scene Play/);
assert.equal(missionBlocker({...mission,actions:["dispatch"]}), undefined);
assert.equal(missionBlocker({...mission,actions:undefined}), undefined);
assert.match(missionBlocker({phase:"awaiting_consequences", actions:[],
  blocked:{advance:"Resolve outstanding choices."}}), /Close debrief.*outstanding choices/);
const intro = {opening:{single_intro_scene:true}, setup_progress:{
  introduction:"complete", pilot_sheets:{required:1,attached:1}, ai_sheets:{registered:0,active:0},
}};
assert.match(workflow({...intro,campaign_bible:{status:"draft",consent:true}}).current.title,/bible/);
assert.equal(workflow({...intro,campaign_bible:{status:"ready"}}).current, undefined);
const limited = workflow({...intro,campaign_bible:{status:"awaiting_review",consent:true}});
assert.equal(limited.current,undefined);
assert.match(limited.notices.join(" "),/your Inbox/);
const reviewed = {...intro,campaign_bible:{status:"ready",consent:true}};
assert.match(workflow({...reviewed,first_briefing:{ready:true}}).action.label,/first mission briefing/);
assert.match(workflow({...reviewed,first_briefing:{offered:true}}).notices[0],/offer is filed/);
const legacy = {...intro, opening:{single_intro_scene:false}, intro_scene_flow:true,
  can_advance_introduction:true, setup_progress:{...intro.setup_progress,introduction:"open"}};
assert.match(workflow(legacy).notices.join(" "),/Advance the introductory day/);
assert.equal(automaticReplyNotice("x".repeat(1000)+"  ",true),"");
assert.match(automaticReplyNotice("x".repeat(1000)+"🦋",true),/1001/);
assert.equal(automaticReplyNotice("x".repeat(1001),false),"");
assert.equal(postLengthError("🦋".repeat(1200)+" ",false),"");
assert.match(postLengthError("🦋".repeat(1201),false), /full draft.*Remove 1 /);
assert.match(postLengthError("x".repeat(1001),true), /1,000/);
assert.equal(postLengthError("x".repeat(1000),true),"");
assert.equal(dmStatus("sent"),"Accepted by Discord");
assert.match(dmStatus("unconfirmed"), /unconfirmed/);
assert.match(dmStatus("unavailable"), /unavailable/);
assert.match(dmStatus("skipped"), /Skipped/);
assert.match(dmStatus("queued"), /Queued/);
const scene = {id:"r",joined:true,pilot_ids:["1","2"]};
const visiblePilots = [{id:"1",callsign:"KITE"},{id:"2",callsign:"RIME"},{id:"3",callsign:"PRIVATE"}];
const pending = {state:"rolled",waiting_on:["PRIVATE","RIME","KITE"]};
const authorizedEntry = [{created:3600}];
const after18h = 19 * 3600 * 1000;
assert.equal(sceneStatus(scene, visiblePilots, authorizedEntry, [pending], after18h).text,
  "Waiting on: KITE, RIME · 18h since last activity");
assert.equal(sceneStatus(scene, visiblePilots, authorizedEntry, [{...pending,state:"complete"}], after18h).text,
  "No response pending · 18h since last activity");
assert.equal(sceneStatus({...scene,joined:false}, visiblePilots, authorizedEntry, [pending], after18h), undefined);
let fail = true;
const saved = [];
const handover = createShiftHandover(node(), {saveRead:async (id,through) => {
  saved.push(through);
  if (fail) throw new Error("offline");
  return {through};
}});
handover.setVisible(false);
const player = {mailbox:"a",directory:{rooms:[{id:"r",joined:true}]},scene_read_positions:{},
  handover_dialogue:{r:Array.from({length:7},(_,i)=>({id:10+i,created:i+1}))}};
handover.update(player);
assert.deepEqual(handover.firstUnread("r"), {entry:10});
assert.equal(await handover.markRead("r",{entry:16}),false);
assert.deepEqual(saved, []);
assert.equal(await handover.markRead("r",{entry:10}),false);
assert.deepEqual(handover.firstUnread("r"), {entry:10});
fail=false;
assert.equal(await handover.markRead("r",{entry:10}),true);
assert.deepEqual(handover.firstUnread("r"), {entry:11});
assert.deepEqual(saved, [10,10]);
handover.update({...player,mailbox:"b"});
assert.deepEqual(handover.firstUnread("r"), {entry:10});
const busy = {...player,mailbox:"c",scene_read_positions:{r:74},handover_dialogue:{r:[
  {id:75, created:75, more_unread:78},{id:153,created:153}
]}};
handover.update(busy);
assert.deepEqual(handover.firstUnread("r"), {entry:75, reload:true});
assert.equal(await handover.markRead("r", {entry:75, reload:true}),true);
assert.equal(handover.firstUnread("r"), undefined);
assert.equal(await handover.markRead("r",{entry:153}),false);
handover.update({...busy,scene_read_positions:{r:75},handover_dialogue:{r:[{id:76, created:76}]}});
assert.deepEqual(handover.firstUnread("r"), {entry:76});
console.log("Activity actions, setup, post limits, delivery and paged catch-up passed.");
