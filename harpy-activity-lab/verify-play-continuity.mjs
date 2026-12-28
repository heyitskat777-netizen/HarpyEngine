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
const {missionBlocker} = load("/mission-desk.js").namespace;
const {workflow} = load("/campaign-setup-progress.js").namespace;
const {createShiftHandover} = load("/shift-handover.js").namespace;
const {dmStatus} = load("/mail-spool.js").namespace;
const {automaticReplyNotice} = load("/foundation-ui.js").namespace;
const mission = {phase:"offered", offered:2, answered:1, accepted:1, actions:["cancel"],
  blocked:{dispatch:"Finish the pending scene Play before dispatching a mission."}};
assert.match(missionBlocker(mission), /one invited Pilot/);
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
assert.equal(automaticReplyNotice("x".repeat(1000)+"  ",true),"");
assert.match(automaticReplyNotice("x".repeat(1000)+"🦋",true),/1001/);
assert.equal(automaticReplyNotice("x".repeat(1001),false),"");
assert.equal(dmStatus("sent"),"Accepted by Discord");
assert.match(dmStatus("unconfirmed"), /unconfirmed/);
assert.match(dmStatus("unavailable"), /unavailable/);
assert.match(dmStatus("skipped"), /Skipped/);
assert.match(dmStatus("queued"), /Queued/);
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
console.log("Activity actions, setup, post limits, delivery and 7-entry catch-up passed.");
