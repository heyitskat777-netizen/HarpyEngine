// The signed-in seat supplies every route. The menu never issues an action itself.
export const handlerLabels = {
  brief:"Brief", punish:"Punish them", escalate:"Escalate", support:"Introduce the support",
  mess:"Mess with Status, Tags or Assets", expectation:"Place an expectation on them",
  off_duty:"Go Off-Duty", dress_them_down:"Dress Them Down", successor_advice:"Give advice on how to lead",
};
const frameStarts = {janus_start:"living_battery", wyvern_start:"wyvern_rouse"};
const orderHelp = {
  receive_orders:"A superior needs to give you an order first.",
  disobey_orders:"Choose Disobey when you answer an order.",
};
const hints = {
  reject_tag:"You have no Tag to reject.",
  defeat:"Use this when you’re assigned Defeat here.",
  go_off_duty:"Wait for your Handler to open Off-Duty.",
  void_observation:"Available during Off-Duty.",
  living_battery:"Use this on your turn in a joined battle.",
  changeling_blank_slate:"Ask someone in this scene to define you. Both of you need an original body record.",
  all_out_assault:"Use this on your turn with an eligible target.",
  go_for_the_core:"Use this on your turn with a reachable Core.",
};
const pilotHelp = {
  keep_your_head:"What are you trying to get through?",
  put_someone_beneath_you:"Describe the confrontation and choose who’s involved.",
  flirt:"Choose another Pilot in this scene.",
  dive_deep:"Describe how you connect to the Void.",
  engage:"Take a stand and choose your maneuvers.",
  check_sensors:"Find out what’s happening around you.",
  go_off_duty:"Start your recovery.",
  void_observation:"Report what you saw in the Void.",
  receive_orders:"Answer the order you received.",
};
const handlerHelp = {
  brief:"Tell the Pilots what they need to know.",
  punish:"Choose who faces the consequence and who carries it out.",
  escalate:"Raise the stakes or introduce a new threat.",
  support:"Bring in someone who can help.",
  mess:"Change Status, give a Tag or damage an Asset.",
  expectation:"Set a goal and explain what happens if it’s ignored.",
  off_duty:"Set the scene before the Status review.",
};
const answerFirst = (a,b) => Number(!!b.assigned) - Number(!!a.assigned) || Number(!a.route) - Number(!b.route);
function denied(id, state, play, active) {
  if (play.blocked) return "Blocked on your sheet.";
  if (state?.waiting) return "Waiting for the other player’s answer.";
  if (active.locked) return "Finish the current Play first.";
  if (id in orderHelp) return orderHelp[id];
  if (active.tacticalOnly) return hints[id] || "Unavailable on this turn. Check your role and targets on the Battlefield.";
  if (play.reference_reason) return play.reference_reason;
  if (/^(UNSUPPORTED_RULE|M3_REVIEW_PENDING):/.test(state?.reason || "")) return "This Play still needs rules review.";
  if (state?.reason?.includes("no available") && ["mockingbird_person","old_dog_new_pups"].includes(id)) {
    return "This Play isn’t enabled for you in this scene.";
  }
  if (id === "reject_tag" && !state?.choices?.length) return hints[id];
  if (state?.reason && !state.reason.startsWith("HarpyEngine ") && !state.reason.includes("Off-Duty period")) return state.reason;
  return hints[id] || play.trigger || state?.reason || "No current trigger in this scene.";
}
function specialistRoutes(cards, room, handler) {
  return cards.flatMap(card => {
    if (card.room !== room || card.waiting || !card.action) return [];
    const guide = (card.guidance ?? []).map(row => ({...row, group:card.group || "Other"}));
    return guide.concat((card.operations ?? []).map(op => ({
      id:op.id, group:card.group || (card.action === "scene_orders" ? "Orders"
        : op.id.startsWith("red_queen_") || op.id.startsWith("changeling_") ? "Frame" : "Other"),
      label:card.operations.length === 1 && card.id !== "changeling" ? card.instruction : op.label,
      note:op.note || (card.operations.length === 1 ? "" : card.instruction),
      assigned:card.assigned,
      route:{destination:handler ? "handler_scene_specialist" : "scene_specialist",
        room, control:card.id, id:op.id},
    })));
  });
}
export function performanceRows(scope) {
  return (scope.performances ?? []).map(task => ({
    id:task.id,label:task.label,group:"Other",assigned:true,
    route:{destination:"performance",control:task.id},
  }));
}
function take(rows,id) {
  const index = rows.findIndex(row => row.id === id);
  return index >= 0 ? rows.splice(index,1)[0] : null;
}
export function pilotRows(scene, drill = null) {
  const cards = [...performanceRows(scene), ...specialistRoutes(scene.specialist_work ?? [],scene.id,false)];
  const frame = drill?.encounter?.joined ? drill.frame_work ?? [] : [];
  const actions = drill?.encounter?.joined ? drill.actions ?? [] : [];
  const plays = new Map(scene.plays.map(play => [play.id,play]));
  for (const [id,label] of [["receive_orders","Receive Orders"],["disobey_orders","Disobey Orders"]]) {
    if (!plays.has(id)) plays.set(id,{id,label,group:"basic"});
  }
  const rows = [];
  for (const [id,play] of plays) {
    const order = id in orderHelp;
    const control = order ? "receive_orders" : id;
    const state = id === "keep_your_head" ? scene.keep : scene.options?.[control];
    const choices = state?.choices ?? [];
    const answer = id === "disobey_orders" ? choices.find(choice =>
      ["order_response","order_disobey"].includes(choice.kind)) : choices[0];
    const assigned = !!answer;
    const card = take(cards,id);
    const tactical = actions.some(item => item.id === id);
    const frameCard = frame.find(item => item.operations?.length && frameStarts[item.action] === id);
    const label = play.label || (id === "reject_tag" ? "Reject Tag" : id.replaceAll("_"," "));
    const group = ({basic:"Basic",girl:"Girl",frame:"Frame"})[play.group] || "Other";
    let route, note;
    if (assigned) {
      route = {destination:"choice",control:answer.id,
        disobey:id === "disobey_orders" && answer.kind === "order_response"};
      note = route.disobey ? "Review your refusal before you send it." : "Your response";
    } else if (state?.can_start && !play.blocked && !order) {
      route = {destination:"scene",control};
    } else if (card && !play.blocked) {
      route = card.route;
    }
    if (!play.blocked && (tactical || frameCard)) {
      const battle = {destination:frameCard ? "battlefield_frame" : "battlefield",control:frameCard?.id ?? id};
      if (route) rows.push({id:id + "-battlefield",label:label + " · Battlefield",group,route:battle});
      else { route = battle; note = "On the Battlefield"; }
    }
    rows.push({id,label,group,assigned,route,note:route ? note || pilotHelp[id] || play.trigger : denied(id,state,play,scene)});
  }
  for (const effect of scene.effects ?? []) {
    const card = take(cards,effect.id);
    const parent = rows.find(row => row.id === effect.parent && row.route && !row.assigned);
    const work = scene.period_work?.find(row => effect.id.endsWith("." + row.kind.replaceAll("_","-")));
    if (plays.has(effect.id)) continue;
    const route = effect.blocked ? null : work ? {destination:"off_duty_work",control:work.id}
      : card?.route || parent?.route;
    const note = effect.blocked ? "Blocked on your sheet." : work ? "Review your Off-Duty choice."
      : parent && !card ? "Opens " + parent.label + ". " + effect.trigger : effect.trigger;
    rows.push({id:effect.id,label:effect.label,group:"Girl",note,route,assigned:!!work});
  }
  for (const work of scene.period_work ?? []) {
    if (!rows.some(row => row.route?.control === work.id)) rows.push({
      id:work.id,label:work.label,group:"Girl",assigned:true,note:"Review your Off-Duty choice.",
      route:{destination:"off_duty_work",control:work.id},
    });
  }
  const follow = scene.options?.flirt_followthrough;
  if (follow?.can_start || follow?.choices?.length) rows.push({
    id:"flirt_followthrough",label:"Follow through on Flirt",group:"Basic",assigned:true,
    route:{destination:"scene",control:"flirt_followthrough"},
  });
  for (const action of actions) {
    if (action.id === "move" || rows.some(row => row.route?.destination === "battlefield" && row.route.control === action.id)) continue;
    if (plays.has(action.id) || !action.id || !action.label) continue;
    rows.push({id:action.id,label:action.label,group:"Other",note:"On the Battlefield",
      route:{destination:"battlefield",control:action.id}});
  }
  for (const card of frame) {
    if (card.operations?.length && !rows.some(row => row.route?.destination === "battlefield_frame" && row.route.control === card.id)) {
      rows.push({id:card.id,group:"Frame",label:card.instruction,route:{destination:"battlefield_frame",control:card.id}});
    }
  }
  return [...rows,...cards].sort(answerFirst);
}

export function handlerRows(player, room, scope) {
  const book = player.handler_playbook;
  const cards = [...performanceRows(scope), ...specialistRoutes(player.specialist_work ?? [],room,true)];
  const basic = book.plays.filter(item => item.shared);
  const rows = [];
  const generic = scope.busy ? "Finish the current Play first." : !scope.targets.length ? "Ask a Pilot to enter this scene." : "";
  function support(id,label,group,trigger) {
    const reason = generic || scope.blocked?.[id];
    rows.push({id,label,group,note:reason || trigger,route:reason ? null : {destination:"support",id}});
  }
  for (const item of basic) support(item.id,item.label,"Support",handlerHelp[item.id] || item.trigger);
  for (const rule of book.archetype_plays ?? []) {
    const group = rule.book;
    const matches = cards.filter(card => card.id === "signature:" + rule.id ||
      (card.assigned && card.label === rule.title));
    for (const card of matches) {
      cards.splice(cards.indexOf(card),1);
      rows.push({...card,group,label:card.assigned ? card.label : rule.title,
        note:card.assigned ? "Your response" : rule.trigger});
    }
    if (rule.period && (!matches.length || rule.id === "conditioning_phrases")) {
      rows.push({id:rule.id,group,label:matches.length ? "Install a phrase during Off-Duty" : rule.title,
        note:rule.trigger,route:{destination:"off_duty_signature",control:rule.period,id:rule.id}});
    } else if (matches.length) continue;
    else if (book.scene_effects?.[rule.id]) support(rule.id,rule.title,group,rule.trigger);
    else rows.push({id:rule.id,label:rule.title,group,note:rule.trigger,passive:rule.passive});
  }
  for (const id of ["dress_them_down","successor_advice"]) {
    if (book.scene_effects?.[id] && !rows.some(row => row.id === id)) support(id,handlerLabels[id],"Other");
  }
  return [...rows,...cards].sort(answerFirst);
}

function node(tag,copy,cls) {
  const n = document.createElement(tag);
  if (copy) n.textContent = copy;
  if (cls) n.className = cls;
  return n;
}
let visibleMenu;
export function syncPlayMenu(scope, project) {
  if (!visibleMenu?.dialog.open) return;
  if (!scope || scope !== visibleMenu.scope) visibleMenu.dialog.close();
  else visibleMenu.refresh(project());
}

export function openPlayMenu(room,rows,open,subheading,scope) {
  const dialog = node("dialog",null,"scene-play-menu");
  dialog.id = "all-scene-plays";
  dialog.setAttribute("aria-labelledby","all-plays-title");
  const header = node("header");
  const title = node("h3", "Plays · " + room.name);
  title.id = "all-plays-title";
  const close = node("button","Close");
  close.addEventListener("click",() => dialog.close());
  const search = node("input");
  search.type = "search";
  search.placeholder = "Find a Play";
  search.setAttribute("aria-label","Find a Play");
  const filters = node("div",null,"play-menu-filters");
  const results = node("div",null,"play-menu-results");
  const status = node("small");
  status.setAttribute("role","status");
  const order = ["Basic","Girl","Frame","Support","Other"];
  const groups = () => [...new Set(rows.map(row => row.group === "Orders" ? "Other" : row.group))]
    .sort((a,b) => order.indexOf(a) - order.indexOf(b));
  let selected = "All";
  const render = () => {
    for (const item of filters.children) item.setAttribute("aria-pressed",String(item.textContent === selected));
    results.replaceChildren();
    const query = search.value.trim().toLowerCase();
    const matches = rows.filter(row => (selected === "All" || selected === row.group || selected === "Other" && row.group === "Orders")
      && [row.label,row.group,row.note].some(text => text?.toLowerCase().includes(query)));
    const ready = matches.filter(row => row.route).length;
    status.textContent = ready + " of " + matches.length + " available now";
    if (!matches.length) results.append(node("p","No match. Try another word or choose All."));
    let last;
    for (const row of matches) {
      const section = row.assigned && row.route ? "Your response" : row.route ? "Available now" : "When it applies";
      if (section !== last) results.append(node("h4",section));
      last = section;
      const choice = node(row.route ? "button" : "div",null,"play-menu-row");
      choice.dataset.sceneMenuPlay = row.id;
      choice.append(node("strong",row.label),node("span",row.group));
      if (row.note) choice.append(node("small",(row.passive ? "Triggered effect · " : "") + row.note));
      if (row.route) {
        choice.setAttribute("aria-haspopup","dialog");
        choice.addEventListener("click",() => {dialog.close();open(row.route);});
      }
      results.append(choice);
    }
    results.scrollTop = 0;
  };
  function tabs() {
    const names = ["All", ...groups()];
    if (!names.includes(selected)) selected = "All";
    filters.replaceChildren();
    for (const group of names) {
      const filter = node("button",group);
      filter.addEventListener("click",() => {selected = group;render();});
      filters.append(filter);
    }
  }
  // Keep the reader's search, filter and place when another person acts.
  function refresh(next) {
    if (JSON.stringify(rows) === JSON.stringify(next)) return;
    const focused = document.activeElement;
    const prior = results.scrollTop;
    const group = filters.contains(focused) && focused.textContent;
    const choice = results.contains(focused) && focused.dataset.sceneMenuPlay;
    const old = groups().join();
    rows = next;
    if (groups().join() !== old) tabs();
    render();
    results.scrollTop = prior;
    if (choice || group) {
      const target = choice
        ? [...results.querySelectorAll("button")].find(button => button.dataset.sceneMenuPlay === choice)
        : [...filters.children].find(button => button.textContent === group);
      (target || close).focus({preventScroll:true});
    }
  }
  tabs();
  header.append(title,close);
  search.addEventListener("input",render);
  dialog.append(header,node("p",subheading),search,filters,status,results);
  document.body.append(dialog);
  visibleMenu = {dialog,scope,refresh};
  dialog.addEventListener("close",() => {
    if (visibleMenu?.dialog === dialog) visibleMenu = undefined;
    dialog.remove();
  },{once:true});
  render();
  dialog.showModal();
  close.focus({preventScroll:true});
}
