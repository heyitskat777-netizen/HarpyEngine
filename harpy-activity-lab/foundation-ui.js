import {closePopup, popupAction, recordStatus} from "/popup-ui.js";
import {handlerRows, openPlayMenu, performanceRows, pilotRows, syncPlayMenu} from "/scene-menu.js";
import {createShiftHandover, sceneStatus} from "/shift-handover.js";
import {discardTextDraft, draftScope} from "/text-drafts.js";

// Native limits count trimmed Unicode code points. A textarea maxlength counts
// UTF-16 units and could silently drop the end of a pasted post before review.
export function postLengthError(text, direct) {
  const count = Array.from(text.trim()).length;
  const maximum = direct ? 1000 : 1200;
  if (count <= maximum) return "";
  return count + " characters. Your full draft is still here. Remove " +
    (count - maximum) + " to send within the " + (direct ? "1,000" : "1,200") + " character limit.";
}

export function automaticReplyNotice(text, ordinary) {
  const body = text.trim();
  const count = Array.from(body).length;
  if (!ordinary || count <= 1000 || /^\/play(?:[ \t]+[^\r\n]+)?$/i.test(body)) return "";
  return count + " characters. This post will be saved in full. " +
    "Shorten it to 1,000 characters or fewer to allow an automatic AI reply.";
}

function element(tag, text, className) {
  const item = document.createElement(tag);
  if (text !== undefined) item.textContent = text;
  if (className) item.className = className;
  return item;
}

function button(label, action, className) {
  const item = element("button", label, className);
  item.type = "button";
  item.addEventListener("click", action);
  return item;
}

export function renderRecordMetadata(target, {location, state, owner, room = false}) {
  const values = [
    ["Location",location,room && "room-location","location"],
    ["Record state",state,room && "room-access","state"],
    ["Action owner",owner,undefined,"owner"],
  ];
  const visible = values.filter(([,value]) => value);
  target.hidden = !visible.length;
  const signature = JSON.stringify(visible);
  if (target.dataset.record === signature) return;
  target.dataset.record = signature;
  target.replaceChildren(...visible.map(([label,value,id,kind]) => {
    const row = element("div", undefined, "record-register-" + kind);
    const detail = element("dd", value, label === "Record state" ? "record-state" : undefined);
    if (id) detail.id = id;
    row.append(element("dt", label), detail);
    return row;
  }));
}

function sceneEndTime(archivedAt) {
  const date = new Date(archivedAt * 1000);
  const time = element("time", "Ended " + date.toLocaleString(undefined, {
    year:"numeric", month:"short", day:"numeric", hour:"numeric", minute:"2-digit", timeZoneName:"short",
  }), "scene-end-time");
  time.dateTime = date.toISOString();
  return time;
}

function locationName(directory, room) {
  return room.location_name ?? directory.locations.find(place => place.id === room.location)?.name ?? "Unassigned";
}

function sceneLocationGroups(directory, rooms) {
  const groups = new Map();
  for (const room of rooms) {
    const id = room.location ?? null;
    if (!groups.has(id)) groups.set(id, {id, name:locationName(directory, room), rooms:[]});
    groups.get(id).rooms.push(room);
  }
  return [...groups.values()].sort((left, right) => {
    if (left.id === null) return 1;
    if (right.id === null) return -1;
    return left.name.localeCompare(right.name);
  });
}

export function playName(id) {
  return {check_sensors:"Check Sensors", keep_your_head:"Keep Your Head",
    flirt_followthrough:"Flirt Follow-through", go_off_duty:"Go Off-Duty", void_observation:"Void Observation",
    put_someone_beneath_you:"Put Someone Beneath You", dive_deep:"Dive Deep", all_out_assault:"All-Out Assault",
    go_for_the_core:"Go for the Core", living_battery:"Living Battery",
    receive_orders:"Receive Orders", disobey_orders:"Disobey Orders",
    mockingbird_person:"Bad at Being a Person", reject_tag:"Reject Tag",
    changeling_blank_slate:"Blank Slate", changeling_body_of_clay:"Body of Clay", red_queen_memory:"Memory Extraction"}[id]
    ?? id.replaceAll("_", " ").replace(/^./, letter => letter.toUpperCase());
}

export function decisionName(kind) {
  return {tag_window:"Tag window", actor_keep:"Pilot response", handler_keep:"Handler ruling",
    actor_sensors:"Sensor questions", handler_sensors:"Sensor answers", actor_engage:"Engage maneuvers",
    target_flirt:"Pilot response", followthrough_confirm:"Follow-through response",
    order_response:"Answer the order", order_disobey:"Roll Disobey Orders",
    actor_disobey:"Refusal outcome", handler_disobey:"Handler refusal ruling"}[kind]
    ?? kind.replaceAll("_", " ").replace(/^./, letter => letter.toUpperCase());
}

export function focusDecision(root, id) {
  if (!id) return false;
  const link = root.querySelector(`[data-play-decisions~="${CSS.escape(id)}"]`);
  if (link) link.click();
  const container = link ? document.getElementById("scene-action-fields") : root;
  const record = container?.querySelector(`[data-scene-choice="${CSS.escape(id)}"]`);
  if (!record) return false;
  const details = record.closest("details[data-play]");
  if (details) revealPlay(details);
  const control = record.querySelector(":is(input,select,textarea,button):not(:disabled)");
  control?.focus();
  return Boolean(control);
}

function readFile(panel, rows) {
  const list = element("dl", undefined, "data-list");
  for (const [label, value] of rows) {
    const detail = element("dd");
    detail.append(value ?? "Unassigned");
    list.append(element("dt", label), detail);
  }
  panel.append(list);
  return list;
}

const playSymbols = {
  engage:"⚔", all_out_assault:"✦", go_for_the_core:"⊙", check_sensors:"⌁",
  keep_your_head:"◉", flirt:"♡", receive_orders:"⌃", disobey_orders:"↶", dive_deep:"⋈",
};

export function playCard(play, caption, activate) {
  const card = activate ? button("", activate, "play-card") : element("span", undefined, "play-card");
  card.dataset.group = play.group ?? (["engage", "all_out_assault", "go_for_the_core"].includes(play.id) ? "combat" : "basic");
  if (activate) card.setAttribute("aria-label", play.label);
  const icon = element("span", playSymbols[play.id] ?? (play.group === "frame" ? "▣" : "◇"), "play-icon");
  icon.setAttribute("aria-hidden", "true");
  const copy = element("span");
  copy.append(element("strong", play.label));
  if (caption) copy.append(element("small", caption));
  card.append(icon, copy);
  return card;
}

const playCategories = [["talk", "Talk", "◫"], ["scan", "Scan", "⌁"],
  ["fight", "Fight", "⚔"], ["recover", "Recover", "◉"]];
export function playRail(entries, preferred) {
  const rail = element("div", undefined, "play-rail");
  const register = element("div", undefined, "play-rail-register");
  const groups = new Map(playCategories.map(([id]) => [id, []]));
  for (const {play, row} of entries) {
    const id = groups.has(play.category) ? play.category : "other";
    if (!groups.has(id)) groups.set(id, []);
    groups.get(id).push(row);
  }
  const categories = groups.has("other") ? [...playCategories, ["other", "Other", "◇"]] : playCategories;
  for (const [category, title, symbol] of categories) {
    const rows = groups.get(category);
    if (!rows.length) continue;
    const heading = element("h4", undefined, "play-category-heading");
    const icon = element("span", symbol, "play-category-icon");
    icon.setAttribute("aria-hidden", "true");
    heading.append(icon, document.createTextNode(title));
    const panel = element("div", undefined, "play-rail-list");
    panel.dataset.playPanel = category;
    panel.setAttribute("role", "group");
    panel.setAttribute("aria-label", title + " Plays");
    panel.append(heading,...rows);
    register.append(panel);
  }
  rail.append(register);
  return rail;
}

export function sheetPlayCaption(play, caption) {
  const source = {girl:"Girl playbook", frame:"Frame playbook"}[play.group];
  return [source, caption].filter(Boolean).join(" · ");
}

function revealPlay(details) {
  const panel = details.closest("[data-play-panel]");
  if (panel?.hidden) {
    panel.closest(".play-rail").querySelector(`[data-play-category="${panel.dataset.playPanel}"]`)?.click();
  }
  if (details.matches("details")) details.open = true;
}

function textField(label, maxLength, value = "") {
  const wrapper = element("label", label, "field");
  const input = element("input");
  input.required = true;
  input.maxLength = maxLength;
  input.value = value;
  wrapper.append(input);
  return {wrapper, input};
}

const facilities = await fetch("/facility-plans.json").then(response => {
  if (!response.ok) throw new Error("Could not load the facility plans.");
  return response.json();
});

export const terrainNames = {w:"Wall", d:"Doorway", c:"Cover", ".":"Open floor"};

export function markTerrain(tile, row, x) {
  const type = row[x];
  tile.classList.add("terrain");
  tile.dataset.tile = type;
  if (type === "w" && row[x + 1] === "w") tile.classList.add("wall-join-next");
  if (type === "w" && row[x - 1] === "w") tile.classList.add("wall-join-previous");
  if (type === "d" && (row[x - 1] === "w" || row[x + 1] === "w")) tile.dataset.threshold = "horizontal";
}

export function facilityLabels(rooms) {
  return rooms.map(([name, area]) => {
    const marker = element("span", name, "map-room-label");
    marker.style.gridArea = area;
    return marker;
  });
}
const signs = [
  "Record all deviations before shift handover.",
  "Pilot classification determines reporting obligations.",
  "Equipment discrepancies require a signed exception.",
  "Unlogged overtime remains chargeable to the cadre.",
  "Use its issued callsign in every pilot record.",
  "An unresolved discrepancy rolls forward to the next shift.",
  "A verbal exception must be entered in the ledger.",
  "Authorization expires at the end of the assigned watch.",
  "One incident per report. Attach further incidents separately.",
  "Pilot classification confers no civilian personnel benefits.",
  "Training hours remain chargeable to the cadre budget.",
  "Personnel movements require an entry in the duty register.",
  "A delayed acknowledgement does not extend a deadline.",
];

const folderNotices = {
  profile:"Use its issued callsign in every pilot record.",
  scenes:"Record all deviations before shift handover.",
  battlefield:"Report equipment damage before leaving the field.",
  missions:"File mission receipts before requesting reassignment.",
  cadre:"Pilot classification determines reporting obligations.",
  frame:"Log equipment variances before handover.",
};

export function foundationUI(send, readTranscript, showBattlefield, battlefield, renderRoomPlays, refreshPlayer, artwork, renderPilotBonds, resumeEnrollment, openSheetReset, requestCancellation, openCore, openHandlerSpeech, roleActions) {
  let openCampaignSetup;
  let setDossierVisible;
  let dossierAccess;
  const folderBar = document.querySelector(".folders");
  const folders = [...folderBar.querySelectorAll("[data-folder]")];
  function revealActiveFolder() {
    const active = folderBar.querySelector('[aria-current="page"]:not([hidden])');
    if (!active) return;
    const tab = active.getBoundingClientRect();
    const bar = folderBar.getBoundingClientRect();
    const delta = tab.left < bar.left ? tab.left - bar.left : Math.max(0, tab.right - bar.right);
    if (delta) folderBar.scrollLeft += delta;
  }
  new ResizeObserver(revealActiveFolder).observe(folderBar);
  const panes = [...document.querySelectorAll("[data-pane]")];
  const back = document.getElementById("back");
  const directory = document.getElementById("directory");
  const directoryHeader = element("div");
  const directoryRooms = element("div");
  const archivePanel = element("div");
  archivePanel.hidden = true;
  const locationDecks = new Map();
  const recordArtworks = new Map();
  const archiveLabel = element("label", "Search archive", "field archive-search");
  const archiveSearch = element("input");
  archiveSearch.type = "search";
  archiveSearch.placeholder = "Scene name, location, or pilot";
  const archiveResults = element("div");
  archiveLabel.append(archiveSearch);
  archivePanel.append(archiveLabel, archiveResults);
  directory.append(directoryHeader, directoryRooms, archivePanel);
  const deskContext = document.getElementById("desk-context");
  const roomPane = document.getElementById("room-pane");
  const roomArtwork = document.getElementById("room-artwork");
  let sceneArtwork;
  const setup = document.getElementById("setup");
  const offDutyDialog = document.getElementById("off-duty-panel");
  const punishmentDialog = document.getElementById("punishment-work");
  document.getElementById("open-off-duty").addEventListener("click",() => offDutyDialog.showModal());
  document.getElementById("open-punishment-work").addEventListener("click",() => punishmentDialog.showModal());
  const invite = document.getElementById("invite-dialog");
  const startScene = document.getElementById("start-scene-dialog");
  const sceneAccess = document.getElementById("scene-access-dialog");
  const endScene = document.getElementById("end-scene-dialog");
  const shareIntel = document.getElementById("share-intel-dialog");
  const intelStatus = document.getElementById("scene-intel-status");
  const playDialog = document.getElementById("profile-play-dialog");
  const playDialogTitle = document.getElementById("profile-play-title");
  const playDialogContent = document.getElementById("profile-play-context");
  const playDialogState = document.getElementById("profile-play-state");
  const scenePlayPanel = document.getElementById("scene-play-panel");
  const scenePlayTitle = document.getElementById("scene-play-title");
  const scenePlayOptions = document.getElementById("scene-play-options");
  const scenePlayFeedback = document.getElementById("scene-play-feedback");
  const enterScene = document.getElementById("enter-scene-controls");
  const sceneCommands = document.getElementById("scene-command-rail");
  const categories = sceneCommands.querySelector(".scene-play-categories");
  const reply = document.getElementById("scene-reply");
  const profileButton = document.getElementById("scene-profile");
  const drawer = document.getElementById("scene-profile-drawer");
  const owner = document.getElementById("scene-profile-owner");
  const traits = document.getElementById("scene-traits");
  const bonds = document.getElementById("scene-bonds");
  const sections = drawer.querySelectorAll("button[aria-controls]");
  let drawerSource;
  const emptyCategory = element("p", "No Plays are available in this category.", "terminal-feedback");
  scenePlayOptions.after(emptyCategory);
  emptyCategory.hidden = true;
  let selectedCategory;
  for (const [id, label, symbol] of playCategories) {
    const command = dialogButton(label, () => openRoomPlays(view.room, "", false, null, id));
    const icon = element("span", symbol, "play-category-icon");
    icon.setAttribute("aria-hidden", "true");
    command.prepend(icon);
    command.dataset.playCategory = id;
    categories.append(command);
  }
  const otherPlays = dialogButton("Other", () => openRoomPlays(view.room, "", false, null, "other"));
  otherPlays.hidden = true;
  categories.append(otherPlays);
  const locationsToggle = document.getElementById("locations-toggle");
  const communicationsToggle = document.getElementById("communications-toggle");
  const communicationsDesk = document.getElementById("communications-desk");
  for (const [trigger,content,id] of [
    [locationsToggle,document.getElementById("location-list"),"mobile-locations"],
    [communicationsToggle,document.getElementById("communications-scene-list"),"communications-desk"],
  ]) {
    const dialog = document.getElementById(id);
    trigger.addEventListener("click",() => dialog.showModal());
    dialog.addEventListener("close",() => {
      if (!document.querySelector("dialog[open]")) trigger.focus();
    });
    content.addEventListener("click",event => {
      if (event.target.closest("button") && dialog.open) dialog.close();
    });
  }
  communicationsToggle.addEventListener("click", () => refreshPlayer().catch(() => {}));
  const trail = [];
  const initialView = {folder:"scenes", location:"hangar", mode:"locations", room:null, pilot:null, tacticalPilot:null};
  let view = {...initialView};
  let lastRoom;
  let player;
  let tacticalRoster;
  let notice = 0;
  let noticeFolder;
  let transcriptRoom;
  let transcriptArchived = false;
  let transcriptFetch = 0;
  let transcriptSnapshot;
  let updateSceneComposer;
  let handlerSources = [];
  let latestHandlerSource;
  let sharedHandlerChange;
  const handlerReplyPanel = document.getElementById("scene-handler-reply");
  let sceneCast = [];
  let transcriptTarget;
  let pickerRevision = 0;
  let playSelection = {room:null};
  let playProjection;
  const sceneDrafts = new Map();
  const rolePositions = new Map();
  let workspace;
  let roleFallback = false;
  let restoreScroll;
  const handover = createShiftHandover(document.querySelector('[data-pane="handover"]'), {
    saveRead: roleActions.saveSceneRead,
    openScene:openHandoverScene, artwork,
  });

  function sceneDraft(id) {
    const key = JSON.stringify([player.mailbox, player.perspective, id]);
    if (!sceneDrafts.has(key)) sceneDrafts.set(key,{
      text:"", version:0, intent:null, pending:false, filed:false, collapsed:false, feedback:"",
    });
    return sceneDrafts.get(key);
  }

  reply.addEventListener("click", () => {
    const form = roomPane.querySelector("form.scene-composer:not([hidden])");
    if (!form) return;
    form.querySelector('[aria-controls="scene-composer-fields"][aria-expanded="false"]')?.click();
    const input = form.querySelector("textarea");
    input.focus({preventScroll:true});
    input.scrollIntoView({block:"center"});
  });

  function selectSection(id) {
    for (const control of sections) {
      const section = document.getElementById(control.getAttribute("aria-controls"));
      section.hidden = section.id !== id;
      control.setAttribute("aria-pressed", String(!section.hidden));
    }
  }
  for (const control of sections) {
    control.addEventListener("click", () => selectSection(control.getAttribute("aria-controls")));
  }

  // Hold a visible row, not just a scroll offset. New transmissions prepend while the drawer is open.
  function readingPosition() {
    const history = document.getElementById("dialogue-entries");
    const top = Math.max(0, history.getBoundingClientRect().top,
      document.querySelector(".activity-header").getBoundingClientRect().bottom);
    const row = [...history.children].find(item => item.getBoundingClientRect().bottom > top);
    if (!row) return;
    const key = row.dataset.dialogueEntry ? "data-dialogue-entry" : "data-scene-receipt";
    const value = row.getAttribute(key);
    if (!value) return;
    const y = row.getBoundingClientRect().top;
    return () => {
      const current = history.querySelector(`[${key}="${CSS.escape(value)}"]`);
      if (!current) return;
      const delta = () => current.getBoundingClientRect().top - y;
      if (history.scrollHeight > history.clientHeight) history.scrollTop += delta();
      window.scrollBy({top:delta(), behavior:"instant"});
    };
  }

  function ownPilot() {
    if (sceneCommands.hidden || player.stage !== "active" || !player.profile) return;
    return player.cadre?.find(pilot => pilot.own);
  }

  function updateDrawer() {
    const pilot = ownPilot();
    profileButton.hidden = !pilot;
    if (!drawerSource) return;
    if (!pilot || drawerSource.workspace !== workspace || drawerSource.room !== view.room ||
        drawerSource.pilot !== pilot.id || drawerSource.mailbox !== player.mailbox) {
      drawerSource = undefined;
      drawer.close();
      clearDrawer();
      return;
    }
    const {profile,live_bonds} = player;
    const signature = JSON.stringify([pilot.callsign, pilot.artwork, profile.traits, profile.status,
      profile.frame_name, profile.frame, live_bonds]);
    if (drawerSource.signature === signature) return;
    drawerSource.signature = signature;
    const initials = Array.from(pilot.callsign).slice(0,2).join("");
    const portrait = element("span", initials, "dialogue-portrait");
    portrait.setAttribute("aria-hidden","true");
    if (pilot.artwork) artwork.picture(portrait, pilot.artwork, {decorative:true,thumbnail:true,fallback:initials});
    const identity = element("div");
    identity.append(element("strong", pilot.callsign),
      element("p", [profile.status, profile.frame_name || profile.frame].filter(Boolean).join(" · "), "eyebrow"));
    owner.replaceChildren(portrait,identity);
    traits.replaceChildren();
    renderSpecialTraits(traits, profile.traits);
    if (!traits.childElementCount) traits.append(element("p","No Special traits on file."));
    bonds.replaceChildren();
    renderPilotBonds(bonds, player, true);
    if (!bonds.childElementCount) bonds.append(element("p","No Bond records available."));
  }

  function clearDrawer() {
    for (const panel of [owner,traits,bonds]) panel.replaceChildren();
  }

  profileButton.addEventListener("click", () => {
    const pilot = ownPilot();
    if (!pilot || drawer.open) return;
    drawerSource = {workspace, room:view.room, pilot:pilot.id, mailbox:player.mailbox, restore:readingPosition()};
    updateDrawer();
    selectSection(traits.id);
    drawer.showModal();
    traits.scrollTop = bonds.scrollTop = 0;
  });
  drawer.addEventListener("close", () => {
    if (drawer.open) return;
    clearDrawer();
    if (drawerSource && !document.querySelector("dialog[open]")) {
      profileButton.focus({preventScroll:true});
      drawerSource.restore?.();
    }
    drawerSource = undefined;
  });

  function navigate(change) {
    roleFallback = false;
    restoreScroll = undefined;
    trail.push(view);
    view = {...view, ...change};
    render();
  }

  back.addEventListener("click", () => {
    roleFallback = false;
    restoreScroll = undefined;
    if (trail.length) view = trail.pop();
    render();
  });
  const deskButton = document.getElementById("open-handler-desk");
  deskButton.addEventListener("click", () => navigate({folder:"scenes", mode:"handler-work", room:null}));

  function clearedView(candidate, record) {
    if (!candidate) return null;
    const handler = record.stage === "handler";
    if (handler && ["profile", "frame", "cadre"].includes(candidate.folder)) return null;
    if (!handler && candidate.folder === "scenes" && candidate.mode === "handler-work") return null;
    if (candidate.folder === "handover" && !handler && record.stage !== "active") return null;
    if (candidate.folder === "dossiers" && !(record.can_review_dossiers || record.can_review_plan)) return null;
    if (candidate.folder === "battlefield" && !battlefield.enabled()) return null;
    if (candidate.folder === "scenes" && candidate.room) {
      const room = record.directory?.rooms.find(item => item.id === candidate.room && item.joined);
      if (!room) return null;
      return {...candidate, location:room.location, mode:room.archived_at != null ? "archive" : candidate.mode};
    }
    return candidate;
  }

  function restorePosition(record) {
    const left = {
      view, trail:[...trail], lastRoom, y:window.scrollY,
      transcriptTop:document.getElementById("dialogue-entries")?.scrollTop ?? 0,
    };
    const saved = rolePositions.get(record.perspective);
    const samePlace = clearedView(view, record);
    const savedView = clearedView(saved?.view, record);
    const savedPlace = roleFallback || !samePlace ? savedView : null;
    const position = savedPlace ? saved : left;
    const next = savedPlace ?? samePlace;
    const returned = next && savedView && Object.keys(initialView).every(key => next[key] === savedView[key]);
    const history = returned ? saved : position;
    rolePositions.set(player.perspective, left);
    roleFallback = !next;
    const admitted = record.stage === "active" || record.stage === "handler";
    view = next ?? {...initialView, folder:admitted ? "handover" : "scenes"};
    const previous = history.trail.map(item => clearedView(item, record)).filter(Boolean);
    trail.splice(0, trail.length, ...previous);
    lastRoom = record.directory?.rooms.find(room =>
      room.id === history.lastRoom && room.joined && room.archived_at == null)?.id;
    restoreScroll = {view, y:next ? position.y : 0, transcriptTop:next ? position.transcriptTop : 0};
  }

  function restoreViewport(folder) {
    const position = restoreScroll;
    if (!position || position.view !== view || view.folder !== folder) return;
    window.scrollTo({top:position.y, behavior:"instant"});
    restoreScroll = undefined;
  }

  for (const folder of folders) folder.addEventListener("click", () => {
    const name = folder.dataset.folder;
    if (name === "scenes") {
      const resume = player?.directory?.rooms.find(room => room.id === lastRoom && room.joined && room.archived_at == null);
      navigate({folder:name, mode:"locations", room:resume?.id ?? null, tacticalPilot:null});
    }
    else if (name === "profile") navigate({folder:name, pilot:null, tacticalPilot:null});
    else if (name === "frame") navigate({folder:name, pilot:null, tacticalPilot:null});
    else navigate({folder:name, tacticalPilot:null});
    if (name === "campaign-setup") openCampaignSetup?.();
  });

  function nextNotice() {
    notice = (notice + 1) % signs.length;
    showNotice(signs[notice]);
  }

  function showNotice(text) {
    document.getElementById("notice").textContent = text;
  }

  document.getElementById("next-notice").addEventListener("click", nextNotice);

  function selectedRoom() {
    return player?.directory?.rooms.find(room => room.id === view.room);
  }

  function syncPlaySelection(room = null) {
    if (room === playSelection.room) return;
    const selection = {room};
    playSelection = selection;
    playProjection = room ? refreshPlayer().catch(error => {
      if (selection !== playSelection) return;
      scenePlayFeedback.textContent = error.message;
      scenePlayFeedback.hidden = false;
    }) : undefined;
  }

  function viewingScene(room) {
    return view.folder === "scenes" && view.room === room;
  }

  function dialogButton(label, action, className) {
    const control = button(label, action, className);
    control.setAttribute("aria-haspopup", "dialog");
    return control;
  }

  function cancellationControl(source, room, caption = "Cancel pending Play") {
    if (!source.can_cancel) {
      return source.can_request ? dialogButton("Request cancellation",() => requestCancellation(source,room)) : null;
    }
    const key = "cancel-play:" + source.id;
    const form = element("form");
    form.append(element("p",playName(source.play) + " · " + room.name),
      element("p","The original roll stays on file. HarpyEngine will withdraw the pending choices and release this Play."));
    const label = element("label");
    const confirmed = element("input");
    confirmed.type = "checkbox";
    confirmed.required = true;
    label.append(confirmed,document.createTextNode(" I confirm cancellation of this pending Play."));
    const submit = element("button","Confirm cancellation","primary");
    const result = element("p");
    result.setAttribute("role","status");
    form.append(label,submit,result);
    const requestKey = crypto.randomUUID();
    form.addEventListener("submit",async event => {
      event.preventDefault();
      submit.disabled = true;
      try {
        await send("scene-cancel",{room:room.id,id:source.id,confirmed:confirmed.checked},requestKey);
        closePopup(key);
      } catch (error) {
        result.textContent = error.message;
      } finally {
        submit.disabled = false;
      }
    });
    return popupAction(caption,form,key);
  }

  function openSceneAccess() {
    const room = selectedRoom();
    if (!room) return;
    const panel = document.getElementById("scene-access-record");
    panel.replaceChildren(element("h3", room.name));
    readFile(panel, [
      ["Membership", room.joined ? "Participant" : "Not joined"],
      ["Transcript", room.archived_at != null ? "Archived · Read-only" : room.joined ? "Participant transcript" : "Join for participant access"],
      ["Room invitation", room.can_invite ? "Available" : "Unavailable"],
    ]);
    sceneAccess.showModal();
  }

  function openSceneInvitation(record) {
    document.getElementById("invite-title").textContent = "Scene invitation";
    const content = document.getElementById("invite-content");
    const result = element("p");
    result.setAttribute("role","status");
    const controls = ["accept","decline"].map(decision => button(
      decision === "accept" ? "Accept invitation" : "Decline invitation",
      async () => {
        for (const control of controls) control.disabled = true;
        try {
          const saved = await send("scene-invite-decision", {id:record.id,decision});
          invite.close();
          if (saved.decision === "accept") {
            const room = player?.directory?.rooms.find(item => item.id === saved.room);
            if (room) openDirectoryRoom(room);
          }
        } catch (error) {
          result.textContent = error.message;
          for (const control of controls) control.disabled = false;
        }
      },
      decision === "accept" ? "primary" : undefined,
    ));
    const actions = element("div", undefined, "actions");
    actions.append(...controls);
    const included = player?.directory?.rooms.find(room => room.id === record.room)?.handler_present;
    content.replaceChildren(element("p", record.name),
      ...(included ? [recordStatus("Handler present")] : []), actions, result);
    if (!invite.open) invite.showModal();
  }

  function openDirectoryRoom(room) {
    navigate({
      folder:"scenes", mode:room.archived_at != null ? "archive" : "locations",
      location:room.location ?? null, room:room.id, tacticalPilot:null,
    });
  }

  function sceneInvitation(room) {
    return player?.scene_invites?.find(record => record.room === room.id);
  }

  function sceneDirectoryState(room, invitation) {
    if (room.archived_at != null) return "Archived";
    if (room.joined) return room.play_active ? "Channel active" : "Joined";
    if (invitation) return "Invited";
    return room.kind === "lobby" ? "Invitation required" : "Admission open";
  }

  function openRelayPlays(name = "", focusForm = false) {
    openRoomPlays("relay", name, focusForm);
  }

  function filterScenePlays() {
    let matching = false;
    const categories = scenePlayOptions.querySelectorAll("[data-play-panel]");
    for (const group of categories) {
      group.hidden = Boolean(selectedCategory && group.dataset.playPanel !== selectedCategory);
      matching ||= !group.hidden;
    }
    emptyCategory.hidden = scenePlayOptions.hidden || !selectedCategory || matching;
    otherPlays.hidden = !scenePlayOptions.querySelector('[data-play-panel="other"]');
  }

  function showScenePlayPicker(room, category) {
    selectedCategory = category;
    const label = playCategories.find(([id]) => id === category)?.[1];
    scenePlayTitle.textContent = label ? label + " Plays" : "Scene Plays";
    document.getElementById("scene-play-location").textContent = room.name;
    filterScenePlays();
    if (!scenePlayPanel.open) scenePlayPanel.showModal();
    scenePlayTitle.focus({preventScroll:true});
  }

  async function openRoomPlays(roomId, name = "", focusForm = false, source = null, category) {
    const room = player?.directory?.rooms.find(item => item.id === roomId);
    if (!room || room.archived_at != null) return;
    if (!viewingScene(roomId)) {
      navigate({folder:"scenes", room:roomId});
    }
    const selection = playSelection;
    if (player.active_scene?.id !== roomId) await playProjection;
    if (!viewingScene(roomId) || selection !== playSelection) return;
    if (player.active_scene?.id !== roomId) {
      if (room.joined) showScenePlayPicker(room, category);
      else setup.querySelector("button")?.focus();
      return;
    }
    const requestedPlay = name.toLowerCase().replace(/[ _-]+/g, "_");
    const id = requestedPlay === "flirt_followthrough" ? "flirt" : requestedPlay;
    const choice = [...scenePlayOptions.querySelectorAll("[data-play]")]
      .find(row => row.dataset.play === id);
    scenePlayFeedback.textContent = id && !choice ? "That Play is unavailable in this scene." : "";
    scenePlayFeedback.hidden = !scenePlayFeedback.textContent;
    if (choice?.matches("button")) {
      choice.click();
      const fields = document.getElementById("scene-action-fields");
      const target = fields.querySelector("select[name=target]");
      if (source && target && [...target.options].some(option => option.value === source)) {
        target.value = source;
        fields.querySelector("textarea, input[name=context]")?.focus();
      } else if (focusForm) {
        fields.querySelector("form :is(select, input, textarea, button)")?.focus();
      }
      return;
    }
    showScenePlayPicker(room, category);
  }

  function openHandoverScene(room, target = {}) {
    const scene = player?.directory?.rooms.find(item => item.id === room && item.joined && item.archived_at == null);
    if (!scene) return;
    transcriptTarget = target.entry != null || target.receipt
      ? {room, entry:target.entry, receipt:target.receipt}
      : undefined;
    navigate({folder:"scenes", mode:"locations", room, location:scene.location, tacticalPilot:null});
  }

  async function reviewSceneChoice(room, choice) {
    if (!choice || player?.stage !== "active" || !viewingScene(room)) return;
    const selection = playSelection;
    if (player.active_scene?.id !== room) await playProjection;
    if (!viewingScene(room) || selection !== playSelection) return;
    if (player.active_scene?.id === room && focusDecision(scenePlayOptions, choice)) return;
    if (!scenePlayFeedback.hidden) return;
    scenePlayFeedback.textContent = player.active_scene?.id === room
      ? "This response is no longer available."
      : "Enter this scene or synchronize the terminal to retrieve its Plays.";
    scenePlayFeedback.hidden = false;
    const scene = selectedRoom();
    if (scene) showScenePlayPicker(scene);
  }

  function openSceneReceipt(room, receipt, choice) {
    const scene = player?.directory?.rooms.find(item => item.id === room && item.joined);
    const handler = player?.stage === "handler";
    if (!scene) {
      if (!handler || !choice) return false;
      if (view.folder !== "scenes" || view.mode !== "handler-work") {
        navigate({folder:"scenes", mode:"handler-work", room:null, tacticalPilot:null});
      }
      return focusDecision(document.getElementById("handler-choices"), choice);
    }
    const archived = scene.archived_at != null;
    const mode = archived ? "archive" : viewingScene(room) ? view.mode : "locations";
    transcriptTarget = {room, receipt};
    if (view.folder !== "scenes" || view.room !== room || view.mode !== mode) navigate({folder:"scenes", mode, room});
    else render();
    if (archived || !choice) return true;
    if (handler) return focusDecision(document.getElementById("handler-choices"), choice);
    reviewSceneChoice(room, choice);
    return true;
  }

  function playLocation(label, details, radio) {
    const row = element("li", undefined, "record-row");
    const copy = element("div");
    const name = radio ? element("label", undefined, "play-destination-choice") : element("strong");
    if (radio) name.append(radio);
    name.append(label);
    copy.append(name, ...details.map(detail => element("p", detail)));
    row.append(copy);
    return row;
  }

  async function pickPlayScene(pilot, play, remembered, source = null) {
    const revision = ++pickerRevision;
    playDialogTitle.textContent = play.label;
    playDialogState.textContent = "CHECKING AVAILABILITY";
    playDialogContent.replaceChildren();
    if (play.trigger) playDialogContent.append(element("p", play.trigger));
    if (!playDialog.open) playDialog.showModal();
    if (!pilot.own) {
      playDialogState.textContent = "OWNER REQUIRED";
      playDialogContent.append(element("p", "Only this pilot’s player can start its Plays."));
      return;
    }

    playDialogContent.append(element("h3", "Which scene is this Play for?"));
    const locations = element("ul", undefined, "records");
    const feedback = element("p", undefined, "terminal-feedback");
    feedback.setAttribute("role", "status");
    const actions = element("div", undefined, "actions terminal-actions");
    const destinations = new Map();
    let selected;
    const confirm = button("Open Play", async () => {
      if (!selected) return;
      await selected.open();
    }, "primary");
    confirm.disabled = true;
    function choose(key) {
      selected = destinations.get(key);
      if (!selected) return;
      selected.radio.checked = true;
      confirm.disabled = false;
      confirm.textContent = selected.actionLabel;
      playDialogState.textContent = "DESTINATION SELECTED";
    }
    function addDestination(key, label, details, actionLabel, open) {
      let radio;
      if (actionLabel) {
        radio = element("input");
        radio.type = "radio";
        radio.name = "play-destination";
        radio.addEventListener("change", () => choose(key));
        destinations.set(key, {key, radio, actionLabel, open});
      }
      const row = playLocation(label, details, radio);
      locations.append(row);
      return row;
    }
    const refresh = button("Refresh scene availability", async () => {
      refresh.disabled = true;
      playDialogState.textContent = "CHECKING AVAILABILITY";
      try {
        await refreshPlayer();
        if (!playDialog.open || revision !== pickerRevision) return;
        const latestPilot = player.cadre?.find(item => item.id === pilot.id);
        const latestPlay = source && latestPilot ? play : latestPilot?.plays?.find(item => item.id === play.id);
        if (latestPlay) pickPlayScene(latestPilot, latestPlay, selected?.key, source);
        else {
          confirm.disabled = true;
          playDialogState.textContent = "PLAY UNAVAILABLE";
          feedback.textContent = "This Play is no longer on your sheet.";
        }
      } catch (error) {
        feedback.textContent = error.message;
        playDialogState.textContent = "REFRESH FAILED";
      } finally {
        refresh.disabled = false;
      }
    });
    actions.append(refresh, confirm);
    playDialogContent.append(locations, feedback, actions);
    for (const room of player?.directory?.rooms ?? []) {
      if (!room.play_availability) continue;
      const option = room.play_availability[play.id];
      if (source && !option?.sources?.includes(source)) continue;
      const issues = option?.reasons.map(reason => reason.message)
        ?? [play.blocked ? "This Play is blocked on your sheet." : "The Activity does not have controls to run this Play in a scene yet."];
      const detail = room.play_active ? "Active scene" : "Enter this scene to continue";
      const label = !option || option.state === "unavailable" ? null : option.state === "resume"
        ? "Open pending Play" : room.play_active ? "Continue in " + room.name
        : "Enter scene and open Play";
      const needsPilot = option?.reasons.some(reason => reason.code === "needs_pilot");
      if (needsPilot && !room.can_invite) issues.push("The scene host can send an invitation.");
      const row = addDestination(room.id, room.name, issues.length ? issues : [detail], label, async () => {
          if (!room.play_active) {
            const controls = [...playDialog.querySelectorAll(":is(button,input):not(:disabled)")];
            const hold = closeEvent => closeEvent.preventDefault();
            playDialog.addEventListener("cancel", hold);
            playDialogState.textContent = "OPENING SCENE";
            for (const control of controls) control.disabled = true;
            try {
              await send("enter-scene", {room:room.id,play:play.id});
            } catch (error) {
              if (!playDialog.open || revision !== pickerRevision) return;
              playDialogState.textContent = "COULD NOT OPEN SCENE";
              feedback.textContent = error.message;
              return;
            } finally {
              for (const control of controls) control.disabled = false;
              playDialog.removeEventListener("cancel", hold);
            }
          }
          if (!playDialog.open || revision !== pickerRevision) return;
          playDialog.close();
          await openRoomPlays(room.id, play.id, true, source);
      });
      if (needsPilot && room.can_invite) row.append(button("Invite another pilot", () => showInvite(room.id, room.name, true)));
    }
    playDialogState.textContent = destinations.size ? "SELECT DESTINATION" : "CHECKING AVAILABILITY";
    const preferred = [remembered, lastRoom, player.active_scene?.id].find(room => destinations.has(room));
    if (destinations.has(preferred)) choose(preferred);
    if (source) {
      if (!selected && destinations.size === 1) choose(destinations.keys().next().value);
      if (!selected) playDialogState.textContent = destinations.size ? "SELECT DESTINATION" : "NO ELIGIBLE DESTINATION";
      if (!locations.children.length) feedback.textContent = "HarpyEngine found no scene for this assignment. Refresh to check its current state.";
      return;
    }
    try {
      const drill = await battlefield.view();
      if (!playDialog.open || revision !== pickerRevision) return;
      if (drill) {
        const ready = drill.actions.some(item => item.id === play.id);
        const detail = ready ? (drill.encounter ? "Current Battlefield encounter" : "Separate Battlefield test encounter")
          : play.blocked ? "This Play is blocked on your sheet."
          : drill.busy ? "Resolve the pending Battlefield Play first."
          : play.id === "go_for_the_core" && drill.core_exposure_targets?.length ? "The Core must be exposed."
          : "This Play is unavailable in the current Battlefield encounter.";
        addDestination("battlefield", drill.title, [detail],
          ready ? "Continue in Battlefield" : null, () => {
            playDialog.close();
            navigate({folder:"battlefield"});
            battlefield.open(play.id);
          });
      }
      if (!selected && destinations.has(remembered)) choose(remembered);
      else if (!selected && destinations.size === 1) choose(destinations.keys().next().value);
      if (!selected) playDialogState.textContent = destinations.size ? "SELECT DESTINATION" : "NO ELIGIBLE DESTINATION";
      feedback.textContent = locations.children.length ? "" : "Join a scene to see its Play availability.";
    } catch (error) {
      if (playDialog.open && revision === pickerRevision) {
        if (!selected) playDialogState.textContent = destinations.size ? "SELECT DESTINATION" : "CHECK FAILED";
        feedback.textContent = "Battlefield availability could not be checked. Reopen this picker to try again.";
      }
    }
  }

  function pilotRecord(pilot, compact, readOnly) {
    const status = pilot.status || "Unassigned";
    const title = pilot.callsign + " | " + status;
    const card = readOnly ? element("div", undefined, "presence-file")
      : button(title, () => navigate({folder:"profile", pilot:pilot.id, tacticalPilot:null}), "presence-file");
    card.dataset.pilot = pilot.id;
    if (!readOnly) card.setAttribute("aria-label", title);
    const initials = Array.from(pilot.callsign).slice(0, 2).join("");
    const portrait = element("span", initials, "dialogue-portrait presence-portrait");
    portrait.setAttribute("aria-hidden", "true");
    if (pilot.artwork) artwork.picture(portrait, pilot.artwork, {decorative:true, thumbnail:true, fallback:initials});
    const details = element("span", undefined, "presence-details");
    const heading = element("span", undefined, "stamped-row");
    const identity = element("span");
    identity.append(element("strong", pilot.callsign));
    if (!compact) identity.append(element("small", pilot.frame_name || pilot.frame));
    heading.append(identity, recordStatus(status, {stamp:true}));
    details.append(heading);
    if (!compact) {
      if (pilot.relationships?.length) {
        const relationships = element("span", undefined, "cadre-relationships");
        for (const link of pilot.relationships) {
          const row = element("span", undefined, "stamped-row");
          const peer = element("span");
          peer.append(element("span", link.callsign, "cadre-bond-peer"));
          if (link.roles.length) peer.append(element("small", link.roles.join(" · "), "record-caption"));
          row.append(peer, recordStatus(link.depth, {stamp:true}));
          relationships.append(row);
        }
        details.append(relationships);
      }
    }
    card.replaceChildren(portrait, details);
    return card;
  }

  function renderPilotList(list, pilots, compact = false, readOnly = false) {
    const current = new Map([...list.querySelectorAll("[data-pilot]")].map(card => [card.dataset.pilot, card]));
    const focused = list.contains(document.activeElement) ? document.activeElement.dataset.pilot : null;
    list.replaceChildren(...pilots.map(pilot => {
      const signature = JSON.stringify([
        pilot.callsign, pilot.status, pilot.frame_name, pilot.frame, pilot.artwork,
        compact ? null : pilot.relationships, readOnly,
      ]);
      const previous = current.get(pilot.id);
      if (previous?.dataset.record === signature) return previous.parentElement;
      const row = element("li");
      const card = pilotRecord(pilot, compact, readOnly);
      card.dataset.record = signature;
      row.append(card);
      return row;
    }));
    if (focused) list.querySelector(`[data-pilot="${CSS.escape(focused)}"]`)?.focus({preventScroll:true});
  }

  function openTacticalPilot(id) {
    if (tacticalRoster?.some(pilot => pilot.id === id)) navigate({folder:"profile", tacticalPilot:id});
  }

  function renderScenePersonnel(room) {
    const panel = document.getElementById("present-pilots");
    const castPanel = document.getElementById("scene-cast");
    const current = (["active", "handler"].includes(player.stage) || room?.restricted_group) &&
      view.folder === "scenes" && room?.joined && room.archived_at == null;
    const active = current && player.active_scene?.id === room.id ? player.active_scene : null;
    const relay = current && room.id === "relay" ? player.scene?.pilot_ids : undefined;
    const ids = current ? active?.pilot_ids ?? relay ?? room.pilot_ids ?? [] : [];
    const pilots = (player.scene_pilots ?? player.cadre ?? []).filter(pilot => ids.includes(pilot.id));
    panel.hidden = !pilots.length;
    renderPilotList(document.getElementById("present-pilot-list"), pilots, true, player.stage === "handler");
    const cast = current && room.id === transcriptRoom ? sceneCast : [];
    castPanel.hidden = !cast.length;
    document.getElementById("scene-cast-list").replaceChildren(...cast.map(actor => {
      const row = element("li", undefined, "presence-file stamped-row");
      const role = actor.kind === "npc" ? "NPC" : actor.kind === "gorgon" ? "Gorgon" : "External pilot";
      row.append(element("strong", actor.name), recordStatus(role));
      return row;
    }));
  }

  function renderCommunicationsScenes(record) {
    const list = document.getElementById("communications-scene-list");
    const rooms = new Map(record.directory?.rooms.map(room => [room.id, room]) ?? []);
    const scenes = record.scene_activity ?? [];
    list.replaceChildren(...scenes.map(scene => {
      const row = element("li", undefined, "communications-scene");
      const room = rooms.get(scene.id);
      row.append(room
        ? button(scene.name, () => openDirectoryRoom(room), "link-button")
        : element("strong", scene.name));
      row.append(element("span", scene.location_name || "Location unassigned", "eyebrow"));
      row.append(element("p", "Present pilots · " + scene.pilots.join(", ")));
      return row;
    }));
    if (!scenes.length) list.append(element("li", "No active scenes."));
  }

  function showInvite(target, label, forPlay = false) {
    document.getElementById("invite-title").textContent = "Invite · " + label;
    const content = document.getElementById("invite-content");
    content.replaceChildren();
    const feedback = element("p");
    feedback.setAttribute("role", "status");
    const candidates = (player.scene_invite_targets ?? []).filter(row => !forPlay || row.pilot);
    const form = element("form");
    const field = element("label", "Recipient", "field");
    const pilot = element("select");
    pilot.required = true;
    pilot.append(new Option("Select pilot", ""), ...candidates.map(row => new Option(row.name,row.id)));
    field.append(pilot);
    const submit = element("button", "File scene invitation", "primary");
    submit.disabled = candidates.length === 0;
    form.append(field, submit);
    let intent;
    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (submit.disabled || !pilot.value) return;
      if (intent?.recipient !== pilot.value) intent = {recipient:pilot.value, key:crypto.randomUUID()};
      submit.disabled = pilot.disabled = true;
      try {
        await send("scene-invite", {room:target,recipient:intent.recipient}, intent.key);
        feedback.textContent = "Invitation filed in the recipient’s Inbox.";
      } catch (error) {
        feedback.textContent = error.message;
      } finally {
        submit.disabled = pilot.disabled = false;
      }
    });
    if (!candidates.length) feedback.textContent = "No eligible recipients are available.";
    content.append(form);
    content.append(feedback);
    if (!invite.open) invite.showModal();
  }

  function sceneForm(dialog, fields, label, action) {
    const form = element("form");
    form.className = "terminal-form";
    const feedback = element("p", "", "terminal-feedback");
    feedback.setAttribute("role", "status");
    const submit = element("button", label, "primary");
    submit.type = "submit";
    const actions = element("div", undefined, "actions terminal-actions");
    actions.append(submit);
    const close = dialog.querySelector("header button");
    form.append(...fields, feedback, actions);
    const hold = event => { if (submit.disabled) event.preventDefault(); };
    dialog.addEventListener("cancel", hold);
    dialog.addEventListener("close", () => dialog.removeEventListener("cancel", hold), {once:true});
    form.addEventListener("submit", async event => {
      event.preventDefault();
      submit.disabled = close.disabled = true;
      feedback.textContent = "";
      try {
        const destination = await action();
        dialog.close();
        if (destination) navigate(destination);
      } catch (error) {
        feedback.textContent = error.message;
      } finally {
        submit.disabled = close.disabled = false;
      }
    });
    return form;
  }

  function openStartScene() {
    if (startScene.open) return;
    draftScope(startScene,"start-scene");
    const name = textField("Scene name", 80);
    const location = textField("Location (optional)", 80);
    location.input.required = false;
    location.input.placeholder = "Choose or enter a location";
    location.input.setAttribute("list", "active-scene-location-names");
    const suggestions = element("datalist");
    suggestions.id = "active-scene-location-names";
    for (const place of player.directory.locations) {
      const option = element("option");
      option.value = place.name;
      suggestions.append(option);
    }
    const fields = [name.wrapper, location.wrapper, suggestions];
    const includeHandler = element("input");
    includeHandler.type = "checkbox";
    const briefKind = element("select");
    const requestAI = element("input");
    requestAI.type = "checkbox";
    const notes = element("textarea");
    notes.maxLength = 1200;
    const briefFields = element("div", undefined, "terminal-panel");
    const briefText = {};
    const briefInputs = {};
    const briefNotes = element("label", "Shared direction for the draft", "field");
    briefNotes.append(notes);
    const aiLabel = element("label");
    aiLabel.append(requestAI, " Request an AI draft");
    const voices = () => briefKind.value === "both" ? ["gm", "handler"]
      : briefKind.value ? [briefKind.value] : [];
    if (player.directory.can_include_handler) {
      const attendance = element("fieldset", undefined, "intel-recipients");
      const label = element("label");
      label.append(includeHandler, " Include Handler");
      attendance.append(element("legend", "Handler attendance"), label);
      fields.push(attendance);
      const briefLabel = element("label", "Opening brief", "field");
      for (const [value, label] of [["", "No opening brief"], ["gm", "GM framing"],
        ["handler", "Handler briefing"], ["both", "GM and Handler"]]) {
        const option = element("option", label);
        option.value = value;
        briefKind.append(option);
      }
      briefLabel.append(briefKind);
      for (const [voice, label] of [["gm", "GM framing"], ["handler", "Handler briefing"]]) {
        const field = element("label", label, "field");
        const text = element("textarea");
        text.rows = 4;
        text.maxLength = 1200;
        field.append(text);
        briefText[voice] = field;
        briefInputs[voice] = text;
      }
      briefFields.append(aiLabel, briefNotes, ...Object.values(briefText));
      fields.push(briefLabel, briefFields);
    }
    const invitees = (player?.scene_invite_targets ?? []).map(pilot => {
      const label = element("label");
      const box = element("input");
      box.type = "checkbox";
      box.value = pilot.id;
      label.append(box, " " + pilot.name);
      return {label, box};
    });
    if (invitees.length) {
      const roster = element("fieldset", undefined, "intel-recipients");
      roster.append(element("legend", "Invite pilots (optional)"), ...invitees.map(row => row.label));
      fields.push(roster);
    }
    let intent;
    let filedWork;
    let includeRequested = false;
    const opener = document.activeElement;
    const updateBrief = () => {
      const chosen = voices();
      briefFields.hidden = !chosen.length;
      briefNotes.hidden = !requestAI.checked;
      includeHandler.disabled = chosen.includes("handler");
      includeHandler.checked = includeRequested || includeHandler.disabled;
      for (const voice of Object.keys(briefText)) {
        briefText[voice].hidden = !chosen.includes(voice);
        briefInputs[voice].required = chosen.includes(voice) && !requestAI.checked;
      }
      form.querySelector('button[type="submit"]').textContent = chosen.length
        ? player.can_review_dossiers ? "Review opening brief" : "Send brief for review"
        : "Create room";
    };
    const form = sceneForm(startScene, fields, "Create room", async () => {
      const recipients = invitees.filter(row => row.box.checked).map(row => row.box.value);
      const payload = {name:name.input.value.trim(), location:location.input.value.trim(),
        recipients, include_handler:includeHandler.checked || voices().includes("handler")};
      if (voices().length) payload.brief = {
        texts:Object.fromEntries(voices().map(voice => [voice,briefInputs[voice].value.trim()])),
        notes:requestAI.checked ? notes.value.trim() : "", request_ai:requestAI.checked,
      };
      const signature = JSON.stringify(payload);
      if (signature !== intent?.signature) intent = {signature,key:crypto.randomUUID()};
      name.input.readOnly = location.input.readOnly = true;
      includeHandler.disabled = briefKind.disabled = requestAI.disabled = true;
      notes.readOnly = true;
      for (const input of Object.values(briefInputs)) input.readOnly = true;
      for (const {box} of invitees) box.disabled = true;
      try {
        const result = await send("room-create", payload, intent.key);
        if (result.work) {
          filedWork = result.work;
          return;
        }
        const room = player?.directory?.rooms.find(item => item.id === result.room);
        return {folder:"scenes",mode:"locations",location:room?.location ?? null,room:result.room,tacticalPilot:null};
      } finally {
        name.input.readOnly = location.input.readOnly = false;
        briefKind.disabled = requestAI.disabled = false;
        notes.readOnly = false;
        for (const input of Object.values(briefInputs)) input.readOnly = false;
        for (const {box} of invitees) box.disabled = false;
        updateBrief();
      }
    });
    briefKind.addEventListener("change", updateBrief);
    requestAI.addEventListener("change", updateBrief);
    includeHandler.addEventListener("change", () => { includeRequested = includeHandler.checked; });
    updateBrief();
    startScene.addEventListener("close", () => {
      if (filedWork) roleActions.openSceneWork(opener, filedWork);
    }, {once:true});
    document.getElementById("start-scene-fields").replaceChildren(form);
    startScene.showModal();
    name.input.focus();
  }

  function openEndScene(room) {
    if (endScene.open) return;
    const key = crypto.randomUUID();
    const form = sceneForm(endScene, [
      element("p", room.name),
      element("p", "Ending this scene saves its transcript and Play receipts in the read-only Archive."),
    ], "End and archive scene", async () => {
      const result = await send("room-end", {room:room.id}, key);
      return {mode:"archive",room:result.room};
    });
    document.getElementById("end-scene-fields").replaceChildren(form);
    endScene.showModal();
  }

  function openShareIntel(room) {
    if (shareIntel.open) return;
    draftScope(shareIntel,"share-intel",room.id);
    intelStatus.textContent = "";
    const targets = element("fieldset", undefined, "intel-recipients");
    targets.append(element("legend", "Pilot recipients"));
    for (const pilot of player.intel_targets) {
      const label = element("label");
      const check = element("input");
      check.type = "checkbox";
      check.value = pilot.id;
      label.append(check, pilot.callsign);
      targets.append(label);
    }
    const field = element("label", "Discovery", "field");
    const text = element("textarea");
    text.required = true;
    text.maxLength = 1200;
    text.rows = 4;
    field.append(text);
    const instructions = element("p", "Selected pilots receive your report in their Inbox. The scene transcript stays private.");
    let intent;
    const line = element("div", undefined, "terminal-line");
    line.append(element("span", "Foundation / Communications"), element("span", room.name, "terminal-state"));
    const form = sceneForm(shareIntel, [line, field, targets, instructions], "Send Intel", async () => {
      const recipients = [...targets.querySelectorAll("input:checked")].map(option => option.value);
      if (!recipients.length) throw new Error("Choose at least one recipient.");
      const payload = {room:room.id, recipients, text:text.value.trim()};
      const signature = JSON.stringify(payload);
      if (signature !== intent?.signature) intent = {signature,key:crypto.randomUUID()};
      targets.disabled = text.readOnly = true;
      try {
        await send("share-intel", payload, intent.key, false);
        intelStatus.textContent = "Intel sent.";
      } finally {
        targets.disabled = text.readOnly = false;
      }
    });
    document.getElementById("share-intel-fields").replaceChildren(form);
    shareIntel.showModal();
    text.focus();
  }

  function renderLocationRail(data) {
    const target = document.getElementById("location-list");
    const rooms = data.rooms.filter(room => room.archived_at == null);
    const count = element("p", rooms.length + (rooms.length === 1 ? " active scene" : " active scenes"), "eyebrow location-count");
    const groups = sceneLocationGroups(data, rooms).map(group => {
      const section = element("section", undefined, "scene-location-group");
      section.setAttribute("aria-label", group.name);
      const heading = element("h3", group.name, "scene-location-heading");
      const list = element("div", undefined, "location-scenes");
      for (const room of group.rooms) {
        const invitation = sceneInvitation(room);
        const choice = button("", () => invitation ? openSceneInvitation(invitation) : openDirectoryRoom(room), "location location-scene");
        choice.append(element("strong", room.name), element("span", sceneDirectoryState(room, invitation), "eyebrow"));
        if (invitation) {
          choice.setAttribute("aria-haspopup", "dialog");
          choice.setAttribute("aria-label", "Review invitation for " + room.name);
        }
        if (view.folder === "scenes" && view.room === room.id) choice.setAttribute("aria-current", "location");
        list.append(choice);
      }
      section.append(heading, list);
      return section;
    });
    target.replaceChildren(count, ...groups);
    if (data.can_create) {
      const start = button("Start Scene", openStartScene, "location-start");
      start.setAttribute("aria-haspopup", "dialog");
      target.append(start);
    }
    target.append(button("Scene Archive", () => navigate({
      folder:"scenes", mode:"archive", room:null, tacticalPilot:null,
    }), "location-archive"));
  }

  function locationDeck(data, group) {
    const id = facilities[group.id]?.artwork;
    if (!id) return element("h3", group.name, "scene-location-heading");
    let deck = locationDecks.get(group.id);
    if (!deck) {
      deck = element("div", undefined, "deck location-deck");
      const photo = element("div", undefined, "deck-artwork");
      const caption = element("div", undefined, "deck-caption");
      const area = data.locations.find(place => place.id === group.id)?.area;
      if (area) caption.append(element("span", area, "eyebrow"));
      caption.append(element("h3", group.name));
      deck.append(photo, caption);
      artwork.picture(photo, id, {decorative:true, fallback:""});
      locationDecks.set(group.id, deck);
    }
    return deck;
  }

  function renderDirectory(data) {
    const archived = view.mode === "archive";
    const tabs = element("div", undefined, "subtabs");
    for (const [id, label] of [["locations", "Locations"], ["mine", "My scene files"], ["archive", "Archive"]]) {
      const tab = button(label, () => navigate({mode:id, room:null}));
      tab.setAttribute("aria-pressed", String(view.mode === id));
      tabs.append(tab);
    }
    directoryHeader.replaceChildren(tabs);
    const heading = element("div", undefined, "record-heading");
    heading.append(element("h2", view.mode === "archive" ? "Closed scene files" : view.mode === "mine" ? "Assigned scene files" : "Open scene files"));
    if (!archived && data.can_create) {
      const actions = element("div", undefined, "actions");
      if (data.can_include_handler) {
        const filings = dialogButton("Scene filings", () => roleActions.openSceneWork(filings));
        actions.append(filings);
      }
      actions.append(dialogButton("Start Scene", openStartScene, "primary"));
      heading.append(actions);
    }
    directoryHeader.append(heading);
    archivePanel.hidden = !archived;
    directoryRooms.hidden = archived;

    const rooms = data.rooms.filter(room => archived ? room.joined && room.archived_at != null
      : room.archived_at == null && (view.mode !== "mine" || room.joined));
    const placeName = room => locationName(data, room);
    const rowFor = room => {
      const row = element("article", undefined, "record-row scene-directory-entry stamped-row");
      const details = element("div");
      details.append(element("strong", room.name));
      if (view.mode !== "locations") details.append(element("p", placeName(room)));
      if (archived) {
        if (room.archived_pilots?.length) {
          details.append(element("p", "Pilots · " + room.archived_pilots.join(", ")));
        }
      }
      const actions = element("div", undefined, "scene-row-actions");
      const invitation = archived ? null : sceneInvitation(room);
      const action = invitation
        ? dialogButton("Review invitation", () => openSceneInvitation(invitation))
        : button(archived ? "Read file" : "Open file", () => openDirectoryRoom(room), room.joined ? "primary" : undefined);
      if (!invitation) action.setAttribute("aria-label", "Open " + room.name);
      actions.append(action);
      const status = archived ? sceneEndTime(room.archived_at) : recordStatus(
        sceneDirectoryState(room, invitation), {stamp:true, actionable:Boolean(invitation)},
      );
      if (room.handler_present && !archived) {
        const badges = element("div", undefined, "scene-row-actions");
        badges.append(recordStatus("Handler present"), status);
        row.append(details, badges, actions);
      } else row.append(details, status, actions);
      return row;
    };
    if (!archived) {
      const rows = view.mode === "locations" ? sceneLocationGroups(data, rooms).map(group => {
        const section = element("section", undefined, "scene-location-group");
        section.append(locationDeck(data, group), ...group.rooms.map(rowFor));
        return section;
      }) : rooms.map(rowFor);
      directoryRooms.replaceChildren(...(rows.length ? rows : [element("p", "No open scene files.")]));
      return;
    }
    rooms.sort((left, right) => right.archived_at - left.archived_at);
    archiveSearch.oninput = () => {
      const query = archiveSearch.value.trim().toLocaleLowerCase();
      const tokens = query ? query.split(/\s+/) : [];
      const matches = rooms.filter(room => {
        const searchable = [room.name, placeName(room), ...(room.archived_pilots ?? [])].join(" ").toLocaleLowerCase();
        return tokens.every(token => searchable.includes(token));
      });
      archiveResults.replaceChildren(...(matches.length ? matches.map(rowFor)
        : [element("p", query ? "No archived scene files match this search." : "No closed scene files on record.")]));
    };
    archiveSearch.oninput();
  }

  function renderSceneComposer(room) {
    const composer = document.getElementById("scene-composer-host");
    const introduction = room.kind === "introduction";
    const handler = player.stage === "handler";
    const roomId = room.id;
    updateSceneComposer = undefined;
    composer.replaceChildren();
    if (room.archived_at != null || (handler && !introduction && !room.can_post)) return;

    const status = element("p", undefined, "scene-composer-status");
    status.setAttribute("role", "status");
    const portray = dialogButton("Impersonate", () => roleActions.impersonate(room, portray));
    portray.dataset.sceneImpersonation = "dialogue";
    const actions = element("div", undefined, "scene-compose-actions");
    if (room.restricted_group && !room.can_post) {
      const portrayalOnly = element("div", undefined, "scene-composer");
      portrayalOnly.dataset.portrayalOnly = "";
      actions.append(portray);
      portrayalOnly.append(actions, status);
      composer.append(portrayalOnly);
      return;
    }

    const scope = workspace;
    const perspective = player.perspective;
    const draft = sceneDraft(roomId);
    reply.hidden = false;
    const form = draftScope(element("form", undefined, "scene-composer"), "scene-composer", roomId);
    form.dataset.draftAction = "transmit";
    const identity = handler ? (player.callsign === "Handler" ? "Handler" : player.callsign + " · Handler")
      : player.callsign + " · Pilot";
    const bar = element("div", undefined, "scene-composer-bar");
    bar.append(element("p", "Acting as " + identity, "eyebrow"), actions);

    const fields = element("div", undefined, "scene-composer-fields");
    fields.id = "scene-composer-fields";
    const label = element("label", "Dialogue or narration", "field");
    const input = element("textarea");
    input.required = true;
    input.rows = 2;
    input.placeholder = "Record words or actions…";
    input.value = draft.text;
    label.append(input);
    const mode = element("select");
    mode.id = "director-fictional-channel";
    mode.hidden = true;
    mode.setAttribute("aria-label", "What can the Handler hear?");
    for (const [value, text] of [["scene", "Narration for review"], ["comms", "Public scene speech"]]) {
      const option = element("option", text);
      option.value = value;
      mode.append(option);
    }
    const pilotComms = element("input");
    pilotComms.type = "checkbox";
    pilotComms.id = "scene-pilot-comms";
    const pilotCommsLabel = element("label", "Send as in-character comms to AI Pilots", "field");
    pilotCommsLabel.prepend(pilotComms);
    pilotCommsLabel.hidden = true;
    const pilotSettings = element("div");
    pilotSettings.id = "scene-pilot-comms-settings";
    pilotSettings.hidden = true;
    const limit = element("p", undefined, "record-caption");
    limit.setAttribute("role", "status");
    limit.id = "scene-reply-limit";
    input.setAttribute("aria-describedby", limit.id);
    const showLimit = () => {
      const direct = Boolean(mode.dataset.revision || pilotComms.checked);
      const issue = postLengthError(input.value, direct);
      input.setCustomValidity(issue);
      limit.textContent = issue || automaticReplyNotice(input.value, !handler && !introduction && !direct);
      limit.hidden = !limit.textContent;
      return !issue;
    };
    pilotComms.addEventListener("change", updateControls);
    form.addEventListener("scene-limits-changed", updateControls);
    fields.append(label, limit, mode, pilotCommsLabel, pilotSettings);

    const share = dialogButton("Share Intel", () => openShareIntel(selectedRoom()));
    share.id = "compose-share-intel";
    share.hidden = true;
    actions.append(share);
    if (!handler && room.joined && (room.restricted_group || room.handler_present)) {
      const ask = dialogButton("Ask Handler", () => roleActions.askHandler(
        selectedRoom(), handlerSources, ask, latestHandlerSource
      ));
      actions.append(ask);
    }
    const playAs = dialogButton("Impersonate (Plays)", () => roleActions.impersonate(room, playAs, true));
    playAs.dataset.sceneImpersonation = "plays";
    actions.append(portray, playAs);

    const submit = element("button", undefined, "primary");
    submit.type = "submit";
    submit.setAttribute("aria-live", "polite");
    const toggle = button("", () => {
      if (fields.contains(document.activeElement) || document.activeElement === submit) {
        toggle.focus({preventScroll:true});
      }
      draft.collapsed = !draft.collapsed;
      updateControls();
    });
    toggle.setAttribute("aria-controls", fields.id);
    actions.append(toggle);
    const filing = element("div", undefined, "actions");
    const audience = element("p", undefined, "record-caption");
    filing.append(audience, submit);
    fields.append(filing);
    const updateAudience = () => {
      const visibility = mode.hidden ? "Scene participants" : mode.selectedOptions[0].textContent;
      audience.textContent = identity + " / " + room.name + " / " + visibility;
    };
    mode.addEventListener("change", updateAudience);
    updateAudience();
    form.append(bar, status, fields);
    composer.append(form);

    function updateControls() {
      const valid = Boolean(input.value.trim());
      const fileLabel = handler ? "File as Handler"
        : selectedRoom()?.joined || draft.filed ? "File transmission" : "Join and transmit";
      toggle.setAttribute("aria-expanded", String(!draft.collapsed));
      toggle.textContent = draft.collapsed ? "Open composer" : "Collapse composer";
      fields.hidden = submit.hidden = draft.collapsed;
      submit.disabled = !showLimit() || draft.pending || !valid;
      submit.textContent = draft.pending ? "Filing…" : draft.filed && !valid ? "Transmission filed" : fileLabel;
      status.textContent = draft.feedback;
    }

    // The same draft may have a new form if the pilot left and reopened the scene while filing.
    updateSceneComposer = (owner, cleared = false) => {
      if (owner !== draft || !form.isConnected) return;
      if (cleared) input.value = draft.text;
      updateControls();
    };
    updateControls();

    input.addEventListener("input", () => {
      draft.text = input.value;
      draft.version++;
      draft.feedback = "";
      updateControls();
    });
    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (draft.pending || draft.collapsed || form.hidden || !input.value.trim() || !showLimit()) return;
      const command = /^\/play(?:[ \t]+([^\r\n]+))?$/i.exec(input.value.trim());
      if (command && !introduction && !handler) {
        discardTextDraft(input);
        input.value = draft.text = draft.feedback = "";
        updateControls();
        openRoomPlays(roomId, command[1]);
        return;
      }
      const payload = {target:roomId,text:input.value};
      if (mode.dataset.revision) {
        payload.fictional_channel = mode.value;
        payload.scene_revision = Number(mode.dataset.revision);
      } else if (pilotComms.checked && pilotComms.dataset.revision) {
        payload.pilot_comms = true;
        payload.scene_revision = Number(pilotComms.dataset.revision);
      }
      const version = draft.version;
      const intent = JSON.stringify(payload);
      if (draft.intent?.payload !== intent) draft.intent = {payload:intent,key:crypto.randomUUID()};
      draft.pending = true;
      draft.feedback = "";
      if (document.activeElement === submit) toggle.focus({preventScroll:true});
      updateControls();

      let filed = false;
      let cleared = false;
      try {
        const receipt = handler
          ? await roleActions.transmitHandler(roomId, payload.text, draft.intent.key)
          : await send("room-post", payload, draft.intent.key);
        filed = draft.filed = true;
        if (!introduction && receipt?.automatic_reply === "too_long" && draft.version === version) {
          draft.feedback = "Saved in the scene. No automatic AI reply was queued for this long post.";
        }
        if (draft.version === version && draft.text === payload.text) {
          draft.text = "";
          cleared = true;
        }
        if (pilotComms.checked) {
          pilotComms.checked = false;
        }
        draft.intent = null;
      } catch (error) {
        draft.feedback = error.message;
      } finally {
        draft.pending = false;
        updateSceneComposer?.(draft, cleared);
      }
      if (!filed || workspace !== scope || player.perspective !== perspective) return;

      // A failed read after a successful write is a refresh failure, never a filing failure.
      try {
        if (transcriptRoom === roomId) document.getElementById("dialogue-entries").scrollTop = 0;
        await refreshPlayer();
      } catch (error) {
        if (!draft.pending && draft.version === version) {
          draft.feedback = [draft.feedback, "Scene refresh failed.", error.message].filter(Boolean).join(" ");
          updateSceneComposer?.(draft);
        }
      }
    });
  }

  function clearHandlerReply() {
    handlerReplyPanel.hidden = true;
    handlerReplyPanel.replaceChildren();
  }

  function renderHandlerReply(roomId, reply) {
    if (sharedHandlerChange?.roomId === roomId && sharedHandlerChange.workspace === workspace) return;
    const previous = handlerReplyPanel.querySelector("details[open]");
    const wasOpen = previous?.dataset.room === roomId;
    const restoreFocus = handlerReplyPanel.contains(document.activeElement) && wasOpen;
    clearHandlerReply();
    if (!reply) return;
    const feedback = element("p", undefined, "terminal-feedback");
    feedback.setAttribute("role", "status");
    const allow = reply.brief ? "Allow this shared Brief" : "Share the earlier opening";
    const control = button(reply.consent ? "Withdraw AI Handler consent" : allow, async () => {
      if (!viewingScene(roomId) || !control.isConnected || control.disabled) return;
      const change = {roomId, workspace};
      sharedHandlerChange = change;
      control.disabled = true;
      if (reply.consent) handlerReplyPanel.querySelector(".dialogue-entry")?.remove();
      const current = () => viewingScene(roomId) && workspace === change.workspace;
      let errorMessage;
      try {
        await roleActions.consentToSharedHandler(roomId, reply.scope, !reply.consent, reply.brief);
      } catch (error) {
        errorMessage = error.message;
      }
      if (sharedHandlerChange === change) sharedHandlerChange = undefined;
      if (!current()) return;
      transcriptSnapshot = undefined;
      try {
        await refreshTranscript(roomId);
        const result = handlerReplyPanel.querySelector("[role=status]");
        if (errorMessage && current() && result) result.textContent = errorMessage;
      } catch {
        if (current()) clearHandlerReply();
      }
    });
    let panel = handlerReplyPanel;
    if (!reply.brief) {
      // Historical openings are never sent automatically. Keep the old signed release
      // separate from new dialogue and from the native Brief grant.
      panel = element("details");
      panel.dataset.room = roomId;
      panel.open = wasOpen || !!reply.line || !!reply.consent;
      panel.append(element("summary", "Earlier opening"));
      handlerReplyPanel.append(panel);
    } else {
      panel.append(element("h3", "Shared Brief"));
    }
    if (!reply.line) panel.append(element("p", reply.brief
      ? "Each Pilot addressed by the opening must consent before the Handler can file it as a Brief."
      : "This earlier opening stays out of automatic replies. Sharing it separately requires all original recipients."));
    panel.append(control, feedback);
    if (reply.line) {
      const record = element("div", undefined, "dialogue-entry");
      record.append(element("strong", reply.line.callsign), element("p", reply.line.line));
      handlerReplyPanel.append(record);
    }
    handlerReplyPanel.hidden = false;
    if (restoreFocus) control.focus({preventScroll:true});
  }

  function renderTranscript(room) {
    const panel = document.getElementById("room-dialogue");
    const composer = document.getElementById("scene-composer-host");
    const opening = document.getElementById("scene-opening-brief");
    const introduction = room?.kind === "introduction";
    const handler = player.stage === "handler";
    const visible = (room?.joined || room?.id === "relay") &&
      (player.stage === "active" || room?.restricted_group || handler && room?.joined) && view.folder === "scenes";
    panel.hidden = !visible;
    if (!visible || transcriptTarget?.room !== room?.id) transcriptTarget = undefined;
    if (!visible) {
      transcriptRoom = undefined;
      sceneCast = [];
      handlerSources = [];
      latestHandlerSource = undefined;
      clearHandlerReply();
      updateSceneComposer = undefined;
      composer.replaceChildren();
      opening.hidden = true;
      opening.replaceChildren();
      return;
    }
    const roomId = room.id;
    const archived = room.archived_at != null;
    const isNew = transcriptRoom !== roomId || archived !== transcriptArchived;
    transcriptRoom = roomId;
    transcriptArchived = archived;
    if (isNew) {
      transcriptSnapshot = undefined;
      handlerSources = [];
      latestHandlerSource = undefined;
      clearHandlerReply();
      sceneCast = [];
      scenePlayFeedback.hidden = true;
      const history = element("ol", undefined, "records");
      history.id = "dialogue-entries";
      opening.hidden = true;
      opening.replaceChildren();
      opening.parentElement.scrollTop = 0;
      renderSceneComposer(room);
      const status = element("p", undefined, "record-caption");
      status.dataset.sceneStatus = "";
      status.hidden = true;
      panel.replaceChildren(element("h3", "Scene transcript"), status, history);
    }
    for (const control of composer.querySelectorAll("[data-scene-impersonation]")) {
      control.hidden = !player.can_impersonate || !room.joined || archived ||
        (introduction && control.dataset.sceneImpersonation === "plays");
    }
    const portrayalOnly = composer.querySelector("[data-portrayal-only]");
    if (portrayalOnly) portrayalOnly.hidden = !player.can_impersonate || !room.joined || archived;
    if (!player.handler_activity?.enabled) clearHandlerReply();
    const refresh = refreshTranscript(roomId, isNew);
    const request = transcriptFetch;
    refresh.catch(() => {
      if (request !== transcriptFetch || transcriptRoom !== roomId) return;
      const status = panel.querySelector("[data-scene-status]");
      if (status) {
        status.hidden = true;
        status.textContent = "";
      }
      transcriptSnapshot = undefined;
      handlerSources = [];
      latestHandlerSource = undefined;
      clearHandlerReply();
      opening.hidden = true;
      opening.replaceChildren();
      const settings = document.getElementById("scene-pilot-comms-settings");
      if (settings) {
        settings.hidden = false;
        settings.replaceChildren(element("p", "AI status unavailable. Refresh the scene."));
      }
      document.getElementById("dialogue-entries").replaceChildren(
        element("li", room.joined ? "Refresh records to retrieve the transmission log." : "Transmit to register participation and retrieve this log.")
      );
    });
  }

  function focusTranscriptReceipt(room) {
    if (transcriptTarget?.room !== room) return;
    const {entry, receipt} = transcriptTarget;
    const target = roomPane.querySelector(entry != null
      ? `[data-dialogue-entry="${CSS.escape(String(entry))}"]`
      : `[data-scene-receipt="${CSS.escape(receipt)}"]`);
    transcriptTarget = undefined;
    if (target) {
      roomPane.querySelector(".transcript-target")?.classList.remove("transcript-target");
      target.classList.add("transcript-target");
      if (!document.querySelector("dialog[open]")) target.focus({preventScroll:true});
      target.scrollIntoView({block:"nearest"});
    }
  }

  function directedComms(host, room, settings, campaign) {
    // An explicitly configured comms channel can outlive its ordinary reply connection.
    if (!settings || campaign?.paused || (campaign && !settings.configured)) return;
    if (!settings.configured && !settings.manage) return;
    const panel = element("details", undefined, "campaign-reply-controls");
    panel.append(element("summary", "Directed Pilot comms"));
    const feedback = element("span");
    feedback.setAttribute("role","status");
    function change(text, action, revision) {
      const control = button(text, async () => {
        if (control.disabled || !control.isConnected || !viewingScene(room)) return;
        const current = workspace;
        control.disabled = true;
        try {
          await send("pilot-comms-settings", {target:room,action,revision}, crypto.randomUUID(), false);
          if (workspace === current && viewingScene(room)) await refreshTranscript(room);
        } catch (error) {
          if (workspace === current && viewingScene(room)) feedback.textContent = error.message;
        } finally {
          control.disabled = false;
        }
      });
      panel.append(control);
    }
    panel.append(element("p", "This separate channel sends only selected in-character comms to the configured AI provider."));
    const original = settings.original_revision ?? settings.campaign_revision;
    if (settings.manage && !settings.running) change("Enable directed comms", "enable", original);
    if (settings.manage && settings.running && !settings.configured) change("Open directed comms", "prepare", settings.revision);
    if (settings.configured) change(settings.consent ? "Leave directed comms" : "Join directed comms",
      settings.consent ? "withdraw" : "consent", settings.revision);
    if (settings.manage && settings.running) change("Turn off directed comms", "off", original);
    panel.append(feedback);
    host.hidden = false;
    host.append(panel);
  }

  function questionRows(details, room, questions, feedback) {
    if (!Array.isArray(questions) || !questions.length) return;
    const draft = sceneDraft(room);
    draft.questions ??= new Map();
    for (const id of draft.questions.keys()) {
      if (!questions.some(item => item.entry === id)) draft.questions.delete(id);
    }
    for (const item of questions) {
      const card = element("details");
      const status = {
        incoming:"asked you a question",
        held:"reply held · no automatic retry",
        waiting:"chose to wait",
        pending:"waiting for a quiet turn",
        interrupted:"question still open",
        unconfirmed:"reply unconfirmed · do not resend",
      }[item.status] ?? "status unavailable";
      const earlier = item.earlier_scene ? " · earlier scene" : "";
      card.append(element("summary", item.label + " · " + status + earlier));
      card.append(element("p", item.text));
      details.append(card);
      if (!["waiting", "interrupted", "incoming", "held"].includes(item.status)) continue;
      if (item.status === "held") card.append(element("p", "No reply was posted. Start a new post with one callsign or address the Handler directly.", "record-caption"));
      const current = workspace;
      const active = () => workspace === current && card.isConnected && viewingScene(room);
      if (!draft.questions.has(item.entry)) draft.questions.set(item.entry, {text:""});
      const state = draft.questions.get(item.entry);
      card.open = Boolean(state.text);
      const remaining = 1000 - Array.from(item.text).length - 1;
      const follow = element("input");
      follow.type = "text";
      follow.placeholder = item.status === "incoming" ? "Write your answer" : "Add a follow-up";
      follow.setAttribute("aria-label", "New follow-up for " + item.label);
      follow.value = state.text;
      follow.dataset.replyAction = "question-" + item.entry;
      follow.addEventListener("keydown", event => {
        if (event.key === "Enter") event.preventDefault();
      });
      follow.addEventListener("input", () => {
        state.text = follow.value;
        update();
      });
      async function submit(close) {
        if (!active() || state.pending) return;
        const data = {target:room, question:item.entry};
        if (!close) {
          if (!state.text.trim() || Array.from(state.text.trim()).length > remaining) return;
          data.text = item.text + " " + state.text.trim();
        }
        const intent = JSON.stringify(data);
        if (state.intent !== intent) {
          state.intent = intent;
          state.key = crypto.randomUUID();
        }
        state.pending = true;
        update();
        try {
          await send(close ? "close-question" : "room-post", data, state.key, false);
          draft.questions.delete(item.entry);
          if (workspace !== current || !viewingScene(room)) return;
          card.remove();
          transcriptSnapshot = undefined;
          try {
            await refreshTranscript(room, !close);
          } catch {
            feedback.textContent = "Saved. Refresh the scene to see the latest status.";
          }
        } catch (error) {
          if (active()) feedback.textContent = error.message;
        } finally {
          state.pending = false;
          if (active()) update();
        }
      }
      const sendFollow = button(item.status === "incoming" ? "Answer in this scene" : "Send question and follow-up here", () => submit(false));
      const dismiss = button(item.status === "held" ? "Dismiss notice" : item.status === "incoming" ? "Dismiss without answering" : "Close my question", () => submit(true));
      function update() {
        const length = Array.from(state.text.trim()).length;
        follow.disabled = dismiss.disabled = Boolean(state.pending);
        sendFollow.disabled = Boolean(state.pending) || !length || length > remaining;
        follow.setAttribute("aria-invalid", String(length > remaining));
        count.textContent = length > remaining ? "Remove " + (length - remaining) + " characters." : "";
      }
      const count = element("span", undefined, "record-caption");
      count.setAttribute("role", "status");
      if (remaining > 0 && item.status !== "held") {
        card.append(element("p", "This will post the quoted context above and your new words to this scene. " +
          "Only send if you want a fresh turn. Up to " + remaining + " more characters.", "record-caption"),
          follow, count, sendFollow);
      }
      card.append(dismiss);
      update();
    }
  }

  function replyPanel(host, room, campaign, background) {
    const opened = host.querySelector("details[open]")?.dataset.room === room;
    const focused = host.contains(document.activeElement) ? document.activeElement.dataset.replyAction : null;
    host.replaceChildren();
    host.hidden = !campaign;
    if (!campaign) return;

    const details = element("details", undefined, "campaign-reply-controls");
    details.dataset.room = room;
    details.open = opened;
    const handler = campaign.handler_here;
    const active = !!(background?.ready || campaign.handler_here);
    const status = campaign.paused ? "Paused by facilitator"
      : !campaign.enabled ? "Off"
      : active ? "On for this scene"
      : campaign.pilot_stop || campaign.handler_stop ? "A role is off"
      : !campaign.handler_available && !campaign.pilot_available ? "Waiting for connection"
      : "No eligible turn here";
    const openQuestions = campaign.questions?.length ?? 0;
    const summary = openQuestions === 1 ? " · 1 open question" : openQuestions ? " · " + openQuestions + " open questions" : "";
    const title = element("summary", "AI replies · " + status + summary);
    title.dataset.replyAction = "summary";
    details.append(title);
    const feedback = element("span", undefined, "terminal-feedback");
    feedback.setAttribute("role", "status");

    function command(label, step, data, action) {
      const trigger = button(label, async () => {
        if (trigger.disabled || !trigger.isConnected || !viewingScene(room)) return;
        const current = workspace;
        trigger.disabled = true;
        try {
          await send(step, data, crypto.randomUUID(), false);
          if (workspace !== current || !viewingScene(room)) return;
          transcriptSnapshot = undefined;
          await refreshTranscript(room);
        } catch (error) {
          if (workspace === current && viewingScene(room)) feedback.textContent = error.message;
        } finally {
          if (trigger.isConnected) trigger.disabled = false;
        }
      });
      trigger.dataset.replyAction = action;
      details.append(trigger);
    }

    if (campaign.enabled) {
      const guidance = active
        ? "A new post of up to 1,000 characters can receive one reply after two quiet minutes. "
          + (handler ? "Start with “Handler,” to address the Handler." : "Start with a callsign to address a Pilot.")
        : "Only connected AI characters in this scene can respond. A withdrawal or safety pause blocks new turns.";
      details.append(element("p", guidance));
      if (campaign.questions === null) details.append(element("p", "Question status unavailable. Refresh this scene."));
      questionRows(details, room, campaign.questions, feedback);
      if (campaign.pilot_stop) details.append(element("p", "Pilot replies were turned off separately."));
      if (campaign.handler_opt_out) details.append(element("p", "You opted out of Handler replies in this scene."));
    } else {
      details.append(element("p", campaign.paused
        ? "Resuming applies to new turns. Earlier posts and decisions stay on hold."
        : "Turn on replies once for enrolled AI Pilots and the AI Handler. Human seats stay under player control."));
    }
    if (campaign.manage) {
      command(campaign.enabled ? "Pause AI replies" : campaign.paused ? "Resume AI replies" : "Enable AI replies",
        "campaign-replies", {enabled: !campaign.enabled, revision: campaign.revision}, "switch");
      if (campaign.pilot_stop && background && !campaign.paused) {
        command("Resume Pilot replies", "pilot-background-settings",
          {target:room, action:"enable", revision:background.original_revision}, "pilots");
      }
      if (campaign.handler_stop) details.append(element("p", "The Handler is off. Review AI Handler in Facilitator tools."));
    }
    if (background?.configured) {
      command(background.consent ? "Opt out in this scene" : "Undo my opt-out", "pilot-background-settings",
        {target:room, action:background.consent ? "withdraw" : "consent", revision:background.revision}, "membership");
    }
    if (Number.isInteger(campaign.handler_memory_revision) && (campaign.handler_here || campaign.handler_memory)) {
      details.append(element("p", "The AI Handler remembers up to four recent public replies and tracks commitments to each pilot separately by default. Anyone in the cast can turn this off. Delivered words or a clear pilot receipt can settle a promise. Turning memory off prevents reuse even after rejoining. Transcripts stay intact."));
      command(campaign.handler_memory ? "Turn off my Handler memory permission" : "Allow Handler memory for this character",
        "handler-scene-preference", {target:room, memory:!campaign.handler_memory, revision:campaign.handler_memory_revision,
          ...(!campaign.handler_memory ? {automatic:true} : {})}, "memory");
    }
    if (campaign.handler_here && campaign.handler_memory && campaign.handler_automatic === false) {
      command("Add automatic tracking to my existing memory", "handler-scene-preference",
        {target:room, memory:true, automatic:true, revision:campaign.handler_memory_revision}, "automatic");
    }
    if (campaign.handler_promises?.length) {
      details.append(element("p", "Check your promises here. You can track a missed commitment, reopen an incorrect automatic completion or release a promise. Manual completion and release are final."));
      for (const card of campaign.handler_promises) {
        details.append(element("p", card.status + (card.automatic ? " · auto-tracked" : "") +
          (card.asked ? " · followed up" : "") + (card.settled_by === "spoken" ? " · words delivered" :
            card.settled_by === "pilot" ? " · receipt detected" : "") + " — " + card.line));
        const options = card.status === "recent" ? [["open", "Track promise"]] :
          card.status === "open" ? [["fulfilled", "Confirm fulfilled"], ["released", "Release promise"]] :
          card.settled_by ? [["reopen", "Reopen promise"]] : [];
        for (const [status, label] of options) {
          command(label, "handler-scene-preference",
            {target:room, promise:card.reply, status, revision:card.revision}, status + card.reply);
        }
      }
    }
    if (Number.isInteger(campaign.handler_quiet_revision)) {
      details.append(element("p", "After two quiet minutes the Handler may start one public conversation about an open promise. Speaking first or opting out cancels it."));
      command(campaign.handler_quiet ? "Keep the Handler quiet here" : "Allow the Handler to speak first here",
        "handler-scene-preference", {target:room, quiet:!campaign.handler_quiet, revision:campaign.handler_quiet_revision}, "quiet");
    }
    if (Number.isInteger(campaign.handler_stop_revision) && (campaign.handler_opt_out || (!background?.configured && campaign.handler_here))) {
      command(campaign.handler_opt_out ? "Undo my Handler opt-out" : "Opt out of Handler replies here",
        "handler-scene-preference", {target:room, participate:campaign.handler_opt_out, revision:campaign.handler_stop_revision}, "handler");
    }
    details.append(feedback);
    host.append(details);
    if (campaign.enabled || (campaign.manage && !campaign.paused)) {
      host.append(element("p", "With AI replies on, shared scene text may go to the configured AI provider.", "ai-disclosure"));
    }
    if (focused) (Array.from(details.querySelectorAll("[data-reply-action]"))
      .find(item => item.dataset.replyAction === focused) || title).focus({preventScroll:true});
  }

  async function refreshTranscript(roomId, followLatest = false) {
    const request = ++transcriptFetch;
    const {entries:recent, earlier_unread = [], receipts = [], cast = [], director, pilot_comms, pilot_settings, pilot_background_settings, campaign_replies, brief = [],
      reply_sources = [], shared_handler} = await readTranscript(roomId);
    const entries = [...earlier_unread, ...recent];
    if (request !== transcriptFetch || transcriptRoom !== roomId || view.folder !== "scenes") return;
    const history = document.getElementById("dialogue-entries");
    const status = document.querySelector("#room-dialogue [data-scene-status]");
    if (status) {
      const summary = sceneStatus(selectedRoom(), player.scene_pilots ?? [], [...brief, ...entries], receipts);
      status.hidden = !summary;
      status.textContent = summary?.text ?? "";
    }
    const mode = document.getElementById("director-fictional-channel");
    if (mode) {
      mode.hidden = !director;
      mode.dataset.revision = director?.revision ?? "";
      mode.dispatchEvent(new Event("change"));
      const composer = mode.closest("form");
      composer.hidden = director?.open === false;
      reply.hidden = composer.hidden;
    }
    const handler = player.stage === "handler";
    const pilotComms = document.getElementById("scene-pilot-comms");
    if (pilotComms) {
      const available = !handler && pilot_comms !== undefined;
      pilotComms.closest("label").hidden = !available;
      pilotComms.dataset.revision = available ? pilot_comms : "";
      if (!available) pilotComms.checked = false;
    }
    mode?.closest("form")?.dispatchEvent(new Event("scene-limits-changed"));
    const handlerChoices = (player.handler_choices ?? []).filter(card => card.room === roomId);
    const reviewLinks = (player.handler_review_links ?? []).filter(link => link.room === roomId);
    const snapshot = JSON.stringify([entries, receipts, cast, director, pilot_settings, pilot_background_settings, campaign_replies, handlerChoices, reviewLinks, brief, reply_sources, shared_handler]);
    if (snapshot === transcriptSnapshot) {
      showUnread(roomId, receipts);
      focusTranscriptReceipt(roomId);
      return;
    }
    transcriptSnapshot = snapshot;
    const settingsPanel = document.getElementById("scene-pilot-comms-settings");
    if (settingsPanel) {
      replyPanel(settingsPanel, roomId, campaign_replies, pilot_background_settings);
      directedComms(settingsPanel, roomId, pilot_settings, campaign_replies);
    }
    sceneCast = cast;
    renderScenePersonnel(selectedRoom());
    const scrollTop = history.scrollTop;
    const entryRow = entry => {
      const row = element("li", undefined, "dialogue-entry");
      row.dataset.dialogueEntry = entry.id;
      row.tabIndex = -1;
      const content = element("p", entry.body);
      if (!transcriptArchived && !entry.portrayed_by && entry.body.trim().toLowerCase() === "/play") {
        const link = button("/play", () => openRoomPlays(roomId), "link-button");
        link.setAttribute("aria-label", "Open Scene Plays from transcript");
        content.replaceChildren(link);
      }
      const author = element("div", undefined, "dialogue-author");
      const initials = Array.from(entry.callsign.trim()).slice(0, 2).join("");
      const avatar = element("span", initials, "dialogue-portrait");
      avatar.setAttribute("aria-hidden", "true");
      if (entry.portrait) artwork.picture(avatar, entry.portrait, {decorative:true, thumbnail:true, fallback:initials});
      const heading = transcriptHeading(entry.callsign, entry.created * 1000);
      if (entry.portrayed_by) heading.append(element("span", "Portrayed by " + entry.portrayed_by));
      author.append(avatar, heading);
      row.append(author, content);
      if (entry.action) row.append(element("p", entry.action));
      return {date:entry.created * 1000, id:entry.id, row};
    };
    const pinnedIds = new Set(brief.map(entry => entry.id));
    const opening = document.getElementById("scene-opening-brief");
    opening.hidden = !brief.length;
    const pinned = element("ol", undefined, "records");
    pinned.append(...brief.map(entry => entryRow(entry).row));
    const title = element("h3", "Opening brief");
    title.id = "scene-opening-title";
    opening.replaceChildren(...(brief.length ? [title, pinned] : []));
    handlerSources = entries.filter(entry => reply_sources.includes(entry.id)).reverse();
    latestHandlerSource = entries.at(-1)?.id;
    renderHandlerReply(roomId, shared_handler);
    const rows = entries.filter(entry => !pinnedIds.has(entry.id)).map(entryRow);
    for (const receipt of receipts) {
      const date = Date.parse(receipt.created);
      const choices = handler
        ? handlerChoices.filter(card => card.receipt === receipt.id).map(card => card.choice)
        : receipt.pending;
      const link = reviewLinks.find(link => link.receipt === receipt.id);
      rows.push({date:Number.isFinite(date) ? date : 0, id:0, row:receiptRow(receipt, date, choices, link)});
    }
    rows.sort((first, second) => second.date - first.date || second.id - first.id);
    if (!rows.length) rows.push({row:element("li","Awaiting first transmission.")});
    const marked = history.querySelector(".transcript-target");
    if (marked) {
      const key = marked.dataset.dialogueEntry ? "dialogueEntry" : "sceneReceipt";
      rows.find(item => item.row.dataset[key] === marked.dataset[key])?.row.classList.add("transcript-target");
    }
    history.replaceChildren(...rows.map(item => item.row));
    showUnread(roomId, receipts);
    document.getElementById("mark-transcript-read")?.remove();
    if (!transcriptArchived && selectedRoom()?.joined && (entries.length || receipts.length)) {
      const mark = button("Mark this transcript as read", async () => {
        if (document.hidden || transcriptRoom !== roomId || view.folder !== "scenes") return;
        mark.disabled = true;
        const saved = await handover.markTranscriptRead(roomId, entries, receipts);
        mark.textContent = saved ? "Marked read" : "Could not save read position. Try again.";
        mark.disabled = saved;
      });
      mark.id = "mark-transcript-read";
      history.after(mark);
    }
    const position = restoreScroll?.view === view ? restoreScroll : undefined;
    history.scrollTop = position?.transcriptTop ?? (followLatest ? 0 : scrollTop);
    if (position) restoreViewport("scenes");
    focusTranscriptReceipt(roomId);
  }

  function showUnread(roomId, receipts, advance = false) {
    const scope = workspace;
    const current = () => workspace === scope && viewingScene(roomId) && !transcriptArchived && selectedRoom()?.joined;
    if (!current()) return;
    const next = handover.firstUnread(roomId);
    const old = roomPane.querySelector("[data-read-next]");
    const row = next && roomPane.querySelector(next.entry != null
      ? `[data-dialogue-entry="${CSS.escape(String(next.entry))}"]`
      : `[data-scene-receipt="${CSS.escape(next.receipt)}"]`);
    if (old && row?.contains(old)) return;
    old?.remove();
    if (!row) return;
    const receipt = next.receipt && receipts.find(item => item.id === next.receipt);
    const mark = button("Mark this entry read", async () => {
      if (!current() || document.hidden || !mark.isConnected || mark.disabled) return;
      mark.disabled = true;
      const saved = await handover.markRead(roomId, next, receipt);
      if (!current() || !mark.isConnected) return;
      if (!saved) {
        mark.textContent = "Read position not saved. Retry";
        mark.disabled = false;
        return;
      }
      if (next.reload) {
        mark.textContent = "Read position saved. Loading more entries…";
        try {
          await refreshPlayer();
          if (!current()) return;
          transcriptTarget = {room:roomId, ...handover.firstUnread(roomId)};
          await refreshTranscript(roomId);
        } catch {
          if (current() && mark.isConnected) mark.textContent = "Read position saved. Refresh the scene to continue.";
        }
        return;
      }
      mark.remove();
      showUnread(roomId, receipts, true);
    });
    mark.dataset.readNext = "";
    row.append(mark);
    if (advance) {
      transcriptTarget = {room:roomId, ...next};
      focusTranscriptReceipt(roomId);
    }
  }

  function transcriptHeading(label, date) {
    const header = element("header", undefined, "transcript-heading");
    header.append(element("strong", label));
    if (Number.isFinite(date)) {
      const time = element("time", new Date(date).toLocaleString(undefined, {month:"short", day:"numeric", hour:"numeric", minute:"2-digit"}));
      time.dateTime = new Date(date).toISOString();
      header.append(time);
    }
    return header;
  }

  function receiptRow(receipt, date, choices, reviewLink) {
    const row = element("li", undefined, "scene-receipt");
    row.dataset.sceneReceipt = receipt.id;
    row.tabIndex = -1;
    const author = element("div", undefined, "dialogue-author");
    const mark = element("i", undefined, "insignia notice-insignia");
    mark.setAttribute("aria-hidden", "true");
    const heading = transcriptHeading("HARPYENGINE · BOT", date);
    if (receipt.filed_by) heading.append(element("span", "Filed by " + receipt.filed_by));
    author.append(mark, heading);
    const header = element("header", undefined, "stamped-row");
    const actionable = !transcriptArchived && choices.length > 0;
    const waiting = !transcriptArchived && receipt.waiting_on?.length
      ? "Waiting on " + receipt.waiting_on.join(", ") : "";
    const filed = {complete:"Filed", aborted:"Voided", awaiting_choices:"Waiting",
      awaiting_response:"Waiting", tag_window:"Waiting"};
    const status = actionable ? "Your response" : waiting ? "Waiting" : filed[receipt.state] ?? "Processing";
    header.append(element("h4", playName(receipt.play)), recordStatus(status, {actionable}));
    row.append(author, header);
    if (waiting) row.append(element("p", waiting, "record-caption"));
    if (receipt.pilot && receipt.pilot !== "Scene operations") {
      row.append(element("p", receipt.pilot, "receipt-pilot"));
    }
    if (receipt.roll) row.append(element("p", `Original roll · ${receipt.roll.faces.join(" + ")} · Total ${receipt.roll.pre_total}`, "receipt-roll"));
    if (receipt.result) {
      const result = receipt.result;
      if (result.total !== undefined && result.total !== receipt.roll?.pre_total)
        row.append(element("p", "Final total · " + result.total));
      if (typeof result.enough === "boolean")
        row.append(element("p", result.enough ? "Ruling · Yes" : "Ruling · No"));
      if (typeof result.ruling === "string" && result.ruling)
        row.append(element("p", result.ruling));
      if (typeof result.response === "string" && result.response)
        row.append(element("p", result.response));
      for (const answer of Object.values(result.answers ?? {})) {
        if (typeof answer === "string") row.append(element("p", answer));
      }
    }
    if (actionable) {
      const decisions = element("div", undefined, "actions");
      for (const choice of choices) decisions.append(button(decisionName(choice.kind), () => {
        if (player.stage === "handler") openSceneReceipt(receipt.room, receipt.id, choice.id);
        else reviewSceneChoice(receipt.room, choice.id);
      }, "link-button"));
      row.append(decisions);
    }
    if (reviewLink && !transcriptArchived) {
      const review = button("Review as Handler", () => roleActions.review(reviewLink));
      review.dataset.roleSwitch = "";
      row.append(review);
    }
    return row;
  }

  function artworkButton(kind, target, id, label, subject) {
    const action = button((id ? "Change " : "Select ") + kind + " artwork", () => {
      artwork.open(kind, target, id, label, undefined, subject);
    }, "link-button");
    action.setAttribute("aria-haspopup", "dialog");
    return action;
  }

  function recordArtwork(container, kind, target, id, canEdit, label, fallback = "", subject) {
    if (!id && !canEdit && !fallback) return;
    const key = JSON.stringify([kind,target]);
    let record = recordArtworks.get(key);
    if (!record) {
      const panel = element("div",undefined,"record-artwork record-artwork--" + kind);
      const figure = element("figure",fallback);
      panel.append(figure);
      record = {panel,figure};
      recordArtworks.set(key,record);
    }
    if (record.id !== id || record.fallback !== fallback) {
      record.id = id;
      record.fallback = fallback;
      if (id) artwork.picture(record.figure,id,{fallback:fallback || "Artwork unavailable."});
      else {
        artwork.picture(record.figure,null);
        record.figure.textContent = fallback;
      }
    }
    const signature = JSON.stringify([id,canEdit,label,subject]);
    if (record.signature !== signature) {
      record.control?.remove();
      record.control = canEdit ? artworkButton(kind,target,id,label,subject) : null;
      if (record.control) record.panel.append(record.control);
      record.signature = signature;
    }
    container.append(record.panel);
  }

  function renderSceneArtwork(room) {
    if (view.folder !== "scenes" || !room?.joined || (!room.artwork && !room.can_invite)) {
      if (sceneArtwork) roomArtwork.replaceChildren();
      sceneArtwork = undefined;
      return;
    }
    if (sceneArtwork?.room !== room.id) {
      const panel = element("div", undefined, "record-artwork record-artwork--scene");
      const figure = element("figure", undefined, "scene-artwork-frame");
      panel.append(figure);
      roomArtwork.replaceChildren(panel);
      sceneArtwork = {room:room.id, panel, figure};
    }
    const record = sceneArtwork;
    const id = room.artwork ?? null;
    if (id !== record.id || room.can_invite !== record.canEdit || room.name !== record.name) {
      record.control?.remove();
      record.control = room.can_invite ? artworkButton("scene", room.id, id, room.name) : null;
      if (record.control) record.panel.append(record.control);
      record.canEdit = room.can_invite;
      record.name = room.name;
    }
    if (id === record.id) return;
    record.id = id;
    record.figure.hidden = !id;
    record.pending = null;
    if (!id) {
      record.figure.replaceChildren();
      return;
    }
    // Decode off-screen and swap only the latest selection for the current room.
    if (!record.figure.querySelector("img")) record.figure.textContent = "Loading scene artwork…";
    const pending = element("figure");
    record.pending = pending;
    artwork.picture(pending, id).then(() => {
      if (sceneArtwork === record && record.pending === pending) {
        record.figure.replaceChildren(...pending.childNodes);
      }
    });
  }

  function sceneNotice(message) {
    const status = document.getElementById("scene-direct-feedback");
    status.textContent = message;
    status.hidden = !message;
  }

  // Use the same forms, validation and idempotency keys as the full Play list.
  // Only the audience-filtered projection decides which actions belong here.
  function sceneShortcut(label, room, open) {
    const control = dialogButton(label, async () => {
      if (!viewingScene(room.id) || !control.isConnected) return;
      sceneNotice("");
      try {
        await open();
      } catch (error) {
        if (viewingScene(room.id)) sceneNotice(error.message);
      }
    });
    return control;
  }

  // Being on the board doesn't mean it's your turn. Only the current signed
  // Battlefield view can offer an action or an assigned response.
  async function battlefieldShortcut(room, row) {
    let drill;
    try {
      drill = await battlefield.view();
    } catch {
      // The Battlefield tab still provides manual refresh and error details.
      return;
    }
    if (!drill || !viewingScene(room.id) || !row.isConnected || !drill.encounter?.joined) return;
    const assigned = drill.choices.find(choice => !["order_response", "order_disobey"].includes(choice.kind));
    if (assigned) {
      const label = assigned.kind === "engage_maneuvers" ? "Choose maneuvers"
        : assigned.kind === "tag_window" ? "Answer Tag" : "Review your choice";
      const respond = sceneShortcut(label + " · Battlefield", room, () => {
        navigate({folder:"battlefield"});
        return battlefield.openAssigned();
      });
      respond.classList.add("primary");
      row.append(respond);
    } else if (drill.actions.some(action => ["receive_orders","disobey_orders"].includes(action.id))) {
      const action = drill.actions.find(item => ["receive_orders","disobey_orders"].includes(item.id));
      row.append(sceneShortcut((action.id === "receive_orders" ? "Answer order" : "Disobey Orders") + " · Battlefield",room,
        () => roleActions.nativePlay({destination:"battlefield",control:action.id})));
    } else if (drill.actions.some(action => action.id === "engage")) {
      const engage = sceneShortcut("Engage · Battlefield", room,
        () => roleActions.nativePlay({destination:"battlefield",control:"engage"}));
      engage.dataset.sceneStart = "engage";
      row.append(engage);
    }
  }

  async function openSceneRoute(room, route) {
    if (!viewingScene(room.id)) return;
    try {
      if (route.destination === "choice") {
        await reviewSceneChoice(room.id,route.control);
        if (route.disobey) {
          const fields = document.getElementById("scene-action-fields");
          const source = [...fields.querySelectorAll("[data-scene-choice]")].find(el => el.dataset.sceneChoice === route.control);
          const answer = source?.querySelector("select[name=options]");
          if (answer?.querySelector('option[value="disobey"]')) {
            answer.value = "disobey";
            answer.dispatchEvent(new Event("change",{bubbles:true}));
            source.querySelector('[aria-pressed="true"]')?.focus();
          }
        }
      } else if (route.destination === "support") roleActions.handlerScenePlay(room.id,route.id);
      else if (route.destination === "scene") await openRoomPlays(room.id,route.control,true);
      else await roleActions.nativePlay(route);
    } catch (error) {
      if (viewingScene(room.id)) sceneNotice(error.message);
    }
  }

  function sceneResponses(room, active) {
    return (active?.specialist_work ?? player.specialist_work ?? [])
      .filter(card => card.room === room.id && card.assigned && !card.waiting && card.operations?.length);
  }

  function renderShortcuts(room, active, handler, tacticalEntry) {
    const row = document.getElementById("scene-shortcuts");
    row.replaceChildren();
    const menuScope = room && JSON.stringify([room.id,player.workspace,player.mailbox,player.perspective,player.stage]);
    if (!room || (!active && !handler && !tacticalEntry)) {
      syncPlayMenu(null);
      return;
    }
    const note = text => row.append(element("p", text, "scene-hint"));
    const paused = active?.safety?.paused || handler?.paused;
    if (paused) {
      syncPlayMenu(null);
      note("Safety pause. Resume together when everyone is ready.");
      return;
    }
    // Joining a battle can release the ordinary scene cast. Retain only the
    // current seat's signed tactical routes until that cast returns.
    const battleSeat = tacticalEntry && player.stage === "active";
    if (!battleSeat) {
      syncPlayMenu((active || handler) && menuScope, () => handler
        ? handlerRows(player,room.id,handler) : pilotRows(active));
    }
    if (active || handler || battleSeat) {
      const all = sceneShortcut("All Plays",room,async () => {
        let drill;
        if (battleSeat) {
          try { drill = await battlefield.view(); }
          catch { sceneNotice("Couldn’t check your turn. Refresh the Battlefield to try again."); }
        }
        if (!viewingScene(room.id) || !all.isConnected || document.getElementById("all-scene-plays")) return;
        const mine = player.cadre?.find(pilot => pilot.own);
        const rows = handler ? handlerRows(player,room.id,handler) : pilotRows(
          active || {id:room.id,plays:mine?.plays ?? [],tacticalOnly:true},drill);
        const subheading = !handler ? [mine?.girl,mine?.frame].filter(Boolean).join(" · ")
          : [player.callsign,player.handler_playbook.archetype].filter(Boolean).join(" · ");
        openPlayMenu(room,rows,route => openSceneRoute(room,route),subheading,menuScope);
      });
      all.classList.add("primary");
      all.dataset.sceneMenu = "";
      row.append(all);
      for (const item of performanceRows(active || handler || {})) {
        const respond = sceneShortcut(item.label,room,() => openSceneRoute(room,item.route));
        respond.classList.add("primary");
        row.append(respond);
      }
      for (const card of sceneResponses(room, active)) {
        const respond = sceneShortcut(card.instruction,room,() => openSceneRoute(room,{
          destination:handler ? "handler_scene_specialist" : "scene_specialist",
          room:room.id,control:card.id,id:card.operations[0].id,
        }));
        respond.classList.add("primary");
        row.append(respond);
      }
    }
    if (active) {
      const starts = new Map([["keep_your_head",active.keep], ...Object.entries(active.options ?? {})]);
      for (const [id, state] of starts) {
        const held = roleActions.heldPlay(room.id, id);
        if (!state?.can_start) {
          if (held) note(playName(id) + " is on hold. " + (active.locked
            ? "Review it after this Play." : state?.reason || "Check the scene before trying again."));
          continue;
        }
        if (!active.plays.some(play => play.id === id)) continue;
        if (!held && !["keep_your_head", "check_sensors", "reject_tag"].includes(id)) continue;
        const start = sceneShortcut((held ? "Resume " : "") + playName(id), room,
          () => openRoomPlays(room.id, id, true));
        start.dataset.sceneStart = id;
        if (held || id === "reject_tag") start.classList.add("primary");
        row.append(start);
      }
    }
    if (tacticalEntry) {
      const slot = element("div", undefined, "battlefield-shortcut");
      row.append(slot);
      battlefieldShortcut(room, slot).finally(() => { if (!slot.childElementCount) slot.remove(); });
    }
    if (!handler) return;

    const book = player.handler_playbook;
    const pending = book.tasks.filter(task => handler.tasks.includes(task.id) && task.state === "pending");
    for (const task of pending) {
      const names = task.targets.map(target => target.label).join(", ");
      const label = roleActions.handlerTaskName(task.id) || "Play";
      row.append(sceneShortcut("Resume " + label + (names ? " · " + names : ""), room,
        () => roleActions.handlerScenePlay(room.id, "", task.id)));
    }
    if (handler.busy) {
      note("Finish the current Play before starting another.");
      return;
    }
    if (!handler.targets.length) {
      note("A Pilot needs to enter this scene before you can send them a Play.");
      return;
    }
    for (const [id, label] of [["brief","Brief"],["escalate","Escalate"]]) {
      if (!book.plays.some(play => play.id === id && play.playable)) continue;
      const start = sceneShortcut(label, room, () => roleActions.handlerScenePlay(room.id, id));
      start.dataset.sceneStart = id;
      row.append(start);
    }
    const orders = player.specialist_work?.find(card => card.room === room.id && card.action === "scene_orders"
      && card.operations?.some(op => op.id === "direct"));
    if (orders) {
      const direct = sceneShortcut("Give an order", room, () => roleActions.nativePlay({
        destination:"handler_scene_specialist", room:room.id, control:orders.id, id:"direct",
      }));
      direct.dataset.sceneStart = "direct";
      row.append(direct);
    }
  }

  async function openAssigned(room, choice, tag, number) {
    if (choice.frameCard) {
      roleActions.openBeneathWork(choice.frameCard);
    } else if (player.stage === "handler") {
      if (!focusDecision(document.getElementById("handler-choices"), choice.id)) {
        sceneNotice("That decision has changed. Refresh the scene.");
        return;
      }
    } else await reviewSceneChoice(room.id, choice.id);
    if (!tag || !viewingScene(room.id)) return;
    const record = choice.frameCard
      ? document.getElementById("scene-beneath-work").querySelector('[data-punishment-case="' + CSS.escape(choice.id) + '"]')
      : document.getElementById("scene-action-fields").querySelector('[data-scene-choice="' + CSS.escape(choice.id) + '"]');
    if (!record) return;
    // Preselect a proposal. A player still explains it and submits it themselves.
    for (const [name,value] of [["options","tag"],["denied",tag],["number",number]]) {
      const select = record.querySelector('select[name="' + name + '"]');
      if (!select || ![...select.options].some(option => option.value === value)) return;
      select.value = value;
      select.dispatchEvent(new Event("change", {bubbles:true}));
    }
    record.querySelector("form")?.dispatchEvent(new Event("review-tag"));
    record.querySelector('[name="text"]')?.focus();
  }

  function renderAssigned(controls, room, choices, waiting, paused) {
    if (waiting) {
      const summary = element("div", undefined, "scene-assignment-copy");
      summary.append(element("strong", playName(waiting.play)),
        element("span", "Waiting for " + waiting.waiting_on.join(", "), "record-caption"));
      controls.append(summary);
    }
    for (const choice of choices) {
      const line = element("div", undefined, "scene-reply");
      const isTag = choice.kind === "tag_window";
      const label = playName(choice.play);
      const summary = element("div", undefined, "scene-assignment-copy");
      const roll = choice.roll ?? player.scene_mail?.find(item => item.room === room.id
        && item.pending?.some(pending => pending.id === choice.id))?.roll;
      const who = choice.own_roll ? "You rolled " : choice.roller ? choice.roller + " rolled " : "Roll · ";
      const title = isTag ? (roll ? who + roll.pre_total + " before Tags" : choice.own_roll
        ? "Tags for your roll" : choice.roller ? "Tags for " + choice.roller : "Tag window")
        : choice.kind === "order_response" && choice.prompt ? choice.prompt
        : decisionName(choice.kind) + (choice.roller ? " · " + choice.roller : "");
      summary.append(element("strong", label), element("span", title, "record-caption"));
      line.append(summary);
      if (isTag && !paused) {
        const pass = button("Pass", async () => {
          if (!viewingScene(room.id) || !pass.isConnected) return;
          pass.disabled = true;
          try {
            const frame = choice.frameCard;
            await roleActions.savePlay(choice.step, frame ? {
              root:frame.root, id:frame.id, revision:frame.revision, action:frame.action,
              answer:{operation:"tag_window",values:{}},
            } : {
              room:room.id, id:choice.id, revision:choice.revision, role:choice.role,
              answer:{options:["pass"]},
            });
          } finally {
            pass.disabled = false;
          }
        });
        pass.setAttribute("aria-label", "Pass on Tags for " + label);
        line.append(pass);
        const options = key => choice.schema?.find(field => field.key === key)?.options ?? [];
        const tags = options("denied");
        if (!choice.own_roll && tags.length <= 2 && options("options").some(([id]) => id === "tag")) {
          for (const [tag,name] of tags) {
            for (const [number,text] of [["1","+1"],["-1","−1"]]) {
              if (options("number").some(([id]) => id === number)) {
                line.append(sceneShortcut(name + " " + text, room, () => openAssigned(room, choice, tag, number)));
              }
            }
          }
        }
      }
      const response = {order_response:"Answer order", handler_sensors:"Answer questions",
        actor_sensors:"Choose questions", tag_resolution:"Decide on this Tag"}[choice.kind];
      const review = sceneShortcut(isTag ? "Tag options" : response || "Review " + label,
        room, () => openAssigned(room, choice));
      if (!isTag) review.classList.add("primary");
      if (!choice.frameCard || choice.schema.length) line.append(review);
      controls.append(line);
    }
  }

  function renderRoom(room) {
    roomPane.hidden = !room;
    setup.hidden = player?.stage === "handler" || player?.stage === "active" && (room?.id !== "relay" || room.joined);
    const roomActions = document.getElementById("room-actions");
    roomActions.replaceChildren();
    if (intelStatus.dataset.room !== room?.id) {
      document.getElementById("scene-direct-feedback").hidden = true;
      intelStatus.dataset.room = room?.id ?? "";
      intelStatus.textContent = "";
    }
    renderSceneArtwork(room);
    document.getElementById("room-name").textContent = room?.name ?? "";
    renderRecordMetadata(document.getElementById("scene-room-location"), {
      room:true, location:room && locationName(player.directory, room),
    });
    renderTranscript(room);
    renderScenePersonnel(room);
    const hasComposer = room?.joined && room.kind !== "introduction" &&
      room.archived_at == null && player.stage === "active" && view.folder === "scenes";
    const activeScene = hasComposer && player.active_scene?.id === room.id ? player.active_scene : null;
    const handlerHere = room?.joined && room.kind !== "introduction" && room.archived_at == null
      && player.stage === "handler" && view.folder === "scenes";
    const handler = handlerHere && player.handler_playbook && player.handler_scene_actions?.[room.id];
    const tacticalEntry = ((hasComposer && room.battlefield_joined) || handler?.battlefield_joined)
      && battlefield.enabled() && !activeScene?.locked;
    renderShortcuts(room, activeScene, handler, tacticalEntry);
    sceneCommands.hidden = !hasComposer;
    roomPane.classList.toggle("daily-scene", hasComposer);
    updateDrawer();
    if (!hasComposer && scenePlayPanel.open) scenePlayPanel.close();
    scenePlayOptions.hidden = !activeScene;
    renderRoomPlays(activeScene, roomActions);
    filterScenePlays();
    enterScene.replaceChildren();
    if (hasComposer && !activeScene && room.play_active) {
      if (scenePlayFeedback.hidden) enterScene.append(element("p", "Retrieving this scene’s Plays."));
    } else if (hasComposer && !activeScene) {
      const status = element("p");
      status.setAttribute("role", "status");
      const open = button("Enter scene for Plays", async () => {
        const selection = playSelection;
        open.disabled = true;
        try {
          await send("enter-scene", {room:room.id});
          if (selection === playSelection && viewingScene(room.id)) {
            await openRoomPlays(room.id, "", false, null, selectedCategory);
          }
        } catch (error) {
          if (selection === playSelection) status.textContent = error.message;
        } finally {
          open.disabled = false;
        }
      }, "primary");
      enterScene.append(open, status);
    }
    if (!room) {
      renderRecordMetadata(document.getElementById("room-record"), {});
      document.getElementById("scene-assigned-controls").replaceChildren();
      return;
    }
    if (room.kind === "introduction") roomActions.append(recordStatus("Roleplay only"));
    else if (player.stage === "active") roomActions.append(dialogButton("Scene access", openSceneAccess));
    if (room.handler_present && room.archived_at == null) roomActions.append(recordStatus("Handler present"));
    if (hasComposer && player.handler_speech_rooms?.some(scene => scene.id === room.id)) {
      const speak = dialogButton("Speak as Handler", () => openHandlerSpeech(room.id, speak));
      roomActions.append(speak);
    }
    if (room.can_invite) roomActions.append(button("Invite to room", () => showInvite(room.id, room.name)));
    const share = document.getElementById("compose-share-intel");
    if (share) share.hidden = !hasComposer || !player.intel_targets?.length;
    if (room.closure_requested) roomActions.append(recordStatus("Closure suggested · waiting for host"));
    if (room.can_suggest_close) {
      const suggest = button("Suggest closure", async () => {
        suggest.disabled = true;
        try {
          await send("room-suggest-close", {room:room.id}, crypto.randomUUID());
        } finally { suggest.disabled = false; }
      });
      roomActions.append(suggest);
    }
    if (room.can_end) {
      const end = button("End Scene", () => openEndScene(room), "warning-outline");
      end.setAttribute("aria-haspopup", "dialog");
      roomActions.append(end);
    }
    if (room.archived_at != null) roomActions.append(sceneEndTime(room.archived_at));
    const choices = [
      ["keep_your_head", activeScene?.keep], ...Object.entries(activeScene?.options ?? {}),
    ].flatMap(([play,record]) => (record?.choices ?? []).map(choice => ({
      ...choice, play, step:play === "keep_your_head" ? "keep-choice" : "scene-choice",
    })));
    if (handlerHere) {
      for (const card of player.handler_choices ?? []) {
        if (card.room === room.id && card.choice.role === "handler") {
          choices.push({...card.choice, play:card.play, step:card.step});
        }
      }
    }
    const followups = [];
    if (hasComposer || handlerHere) {
      for (const card of player.scene_beneath_work ?? []) {
        if (card.room !== room.id || !card.action || card.read_only) continue;
        const tagControl = card.tag_window && card.operations?.find(item => item.id === "tag_window");
        if (tagControl && card.action === "specialist_choice") {
          if (!choices.some(item => item.id === card.id)) {
            choices.push({...card.tag_window,id:card.id,kind:"tag_window",step:"scene-beneath-work",
              schema:tagControl.fields ?? [],frameCard:card});
          }
        } else followups.push(card);
      }
    }
    const hasWork = followups.length > 0 || ((activeScene || handler) &&
      (sceneResponses(room,activeScene).length > 0 || performanceRows(activeScene || handler).length > 0));
    const assigned = room.archived_at == null && room.joined && (choices.length || hasWork);
    const waiting = !assigned && room.joined && room.archived_at == null
      ? player.scene_mail?.find(receipt => receipt.room === room.id && receipt.waiting_on?.length &&
        !["complete","aborted"].includes(receipt.state))
      : undefined;
    const assignedControls = document.getElementById("scene-assigned-controls");
    assignedControls.replaceChildren();
    const paused = activeScene?.safety?.paused || handler?.paused;
    renderAssigned(assignedControls, room, choices, waiting, paused);
    for (const card of followups) {
      const line = element("div", undefined, "scene-reply");
      line.append(element("strong", card.instruction || "Your follow-up"));
      if (!paused) {
        const review = sceneShortcut(roleActions.workLabel(card.action), room, () => roleActions.openBeneathWork(card));
        review.classList.add("primary");
        line.append(review);
      }
      assignedControls.append(line);
    }
    if (activeScene?.cancellation) {
      const cancel = cancellationControl(activeScene.cancellation,room);
      if (cancel) assignedControls.append(cancel);
    }
    const owners = new Set(choices.map(choice => choice.role === "handler" ? "Handler" : player.callsign));
    if (followups.length) owners.add(player.callsign);
    renderRecordMetadata(document.getElementById("room-record"), {
      room:true,
      state:room.archived_at != null ? "Archived · Read-only" : activeScene?.safety?.paused || handler?.paused ? "Safety pause"
        : assigned ? "Your response" : activeScene?.locked ? "Play in progress" : activeScene ? "Scene active"
        : room.joined ? "Joined" : room.kind === "lobby" ? "Invitation required" : "Join required",
      owner:assigned ? [...owners].filter(Boolean).join(" · ") : undefined,
    });
  }

  function pilotFile(pilots) {
    if (view.tacticalPilot) {
      const pilot = tacticalRoster?.find(item => item.id === view.tacticalPilot);
      return {pilot:pilot && {...pilot, callsign:pilot.label}, profile:pilot?.profile, tactical:true};
    }
    const pilot = pilots.find(item => item.id === view.pilot) ?? pilots.find(item => item.own);
    return {pilot, profile:pilot?.own ? player.profile : null, tactical:false};
  }

  function renderDossier(panel, kind, name, status, pilot, tactical, facts) {
    const dossier = element("div", undefined, "dossier-grid");
    const header = element("header", undefined, "dossier-header dossier-header--" + kind);
    header.append(element("h3", name));
    if (!tactical) {
      const image = kind === "pilot" ? pilot.artwork : pilot.frame_artwork;
      const fallback = kind === "pilot" ? Array.from(name).slice(0, 2).join("") : "▣";
      const subject = kind === "pilot" ? pilot.artwork_subject : pilot.frame_artwork_subject;
      recordArtwork(header, kind, pilot.id, image, pilot.own, name, fallback, subject);
    }
    dossier.append(header);
    readFile(dossier, [["Status", element("span", status, "file-stamp")], ...facts]);
    panel.append(dossier);
  }

  function assetStamps(asset) {
    const group = element("span", undefined, "asset-stamps");
    const condition = element("span", asset.damaged ? "Damaged" : "Operational", "file-stamp");
    if (asset.damaged) condition.dataset.condition = "damaged";
    group.append(condition);
    if (asset.void) {
      const exposure = element("span", "Void-touched", "file-stamp");
      exposure.dataset.condition = "void";
      group.append(exposure);
    }
    return group;
  }

  function sheetMarks(records) {
    if (!records?.length) return "None";
    const list = element("ul", undefined, "records sheet-marks");
    for (const {name, marked} of records) {
      const row = element("li", undefined, "stamped-row");
      row.append(element("span", name));
      if (marked) {
        const stamp = element("span", "Marked", "file-stamp");
        stamp.dataset.condition = "marked";
        row.append(stamp);
      }
      list.append(row);
    }
    return list;
  }

  function renderCharacterDirection(direction) {
    const section = element("section", undefined, "profile-direction");
    section.append(element("h3", "Character Direction"));
    const summary = readFile(section, [
      ["Current goal", direction.notes.goal.trim() || "No entry"],
      ["Relationships", direction.notes.relationships?.trim() || "No entry"],
    ]);
    summary.classList.add("profile-direction-summary");
    const hasDraft = direction.draft_update.trim() && direction.draft_update !== direction.shared_update?.text;
    const update = element("div", undefined, "stamped-row profile-direction-update");
    update.append(element("span", "Handler update"), recordStatus(
      direction.shared_update ? hasDraft ? "Shared note + private draft" : "Shared with Handler"
        : hasDraft ? "Private draft" : "No entry", {stamp:true},
    ));
    section.append(update);

    const actions = element("div", undefined, "profile-actions");
    const key = "character-direction:" + direction.character;
    const editor = element("form", undefined, "profile-direction-editor");
    const revision = element("input");
    revision.type = "hidden";
    revision.name = "revision";
    revision.value = direction.revision;
    editor.append(revision, element("p", "Your Session Zero group can read filed direction in its worksheet."));
    const entries = element("div", undefined, "profile-direction-fields");
    function directionField(parent, name, label, value) {
      const field = element("label", label, "field");
      const input = element("textarea");
      input.name = name;
      input.value = value ?? "";
      input.rows = name === "draft_update" ? 4 : 3;
      input.maxLength = direction.limit * 2;
      function validate() {
        input.setCustomValidity([...input.value].length > direction.limit
          ? "Use " + direction.limit.toLocaleString() + " characters or fewer." : "");
      }
      input.addEventListener("input", validate);
      input.addEventListener("change", validate);
      field.append(input);
      parent.append(field);
      return input;
    }
    const fields = [
      ["goal", "Character goal"], ["hook", "Story hook"],
      ["relationships", "Relationships"], ["spotlight", "Desired spotlight"],
      ["portrayal", "Portrayal notes"],
    ].map(([name, label]) => [name, directionField(entries, name, label, direction.notes[name])]);
    editor.append(entries);
    const sharing = element("section", undefined, "profile-direction-sharing");
    sharing.append(element("h3", "Handler update"));
    const note = directionField(sharing, "draft_update", "What changed and why?", direction.draft_update);
    const consent = element("label", undefined, "profile-direction-consent");
    const share = element("input");
    share.type = "checkbox";
    share.name = "share";
    share.checked = Boolean(direction.shared_update?.text === direction.draft_update);
    consent.append(share, document.createTextNode(" Include this note in the Handler brief"));
    sharing.append(consent, element("p", "Drafts stay on your sheet. The latest shared note stays in the brief until you replace or clear it."));
    editor.append(sharing);
    const sync = () => {
      share.disabled = !note.value.trim();
      if (share.disabled) share.checked = false;
    };
    note.addEventListener("input", () => {
      share.checked = false;
      sync();
    });
    note.addEventListener("change", sync);
    sync();
    const save = element("button", "Save direction", "primary");
    save.type = "submit";
    editor.append(save);
    editor.addEventListener("submit", async event => {
      event.preventDefault();
      if (save.disabled) return;
      save.disabled = true;
      try {
        await send("character-direction", {
          character:direction.character, revision:revision.value,
          notes:Object.fromEntries(fields.map(([name, input]) => [name, input.value])),
          draft_update:note.value, sharing:share.checked ? "share" : "keep",
        });
        closePopup(key);
      } catch (error) {
        save.disabled = false;
        if (editor.isConnected) document.getElementById("utility-feedback").textContent = error.message;
      }
    });
    const edit = popupAction("Character Direction", editor, key);
    edit.textContent = "Edit direction";
    edit.classList.add("primary");
    actions.append(edit);

    const brief = element("div", undefined, "profile-handler-brief");
    if (direction.shared_update) {
      const date = element("time", "Filed " + new Date(direction.shared_update.filed_at).toLocaleDateString());
      date.dateTime = direction.shared_update.filed_at;
      brief.append(date, element("p", direction.shared_update.text, "profile-handler-note"));
      const clear = button("Clear shared update", async () => {
        if (clear.disabled) return;
        clear.disabled = true;
        try {
          await send("character-direction", {
            character:direction.character, revision:direction.revision,
            notes:direction.notes, draft_update:direction.draft_update, sharing:"clear",
          });
        } catch (error) {
          clear.disabled = false;
          if (brief.isConnected) document.getElementById("utility-feedback").textContent = error.message;
        }
      });
      brief.append(clear);
    } else {
      brief.append(element("p", "No update shared with the Handler."));
    }
    const preview = popupAction("Handler brief", brief, key + ":brief", {compact:true});
    preview.textContent = "Preview Handler brief";
    actions.append(preview);
    section.append(actions);
    return section;
  }

  function renderSpecialTraits(panel, traits) {
    if (!traits?.length) return;
    const section = element("section", undefined, "pilot-special-traits");
    section.append(element("h3", "Special traits"));
    const list = element("ul", undefined, "records");
    for (const trait of traits) {
      const entry = element("li");
      entry.append(element("strong", trait.name));
      if (trait.description) entry.append(element("p", trait.description));
      if (trait.group_title) entry.append(element("h4", trait.group_title));
      if (trait.selections?.length) {
        const choices = element("dl");
        for (const choice of trait.selections) {
          choices.append(element("dt", choice.label), element("dd", choice.text, "bond-wording"));
        }
        entry.append(choices);
      }
      list.append(entry);
    }
    section.append(list);
    panel.append(section);
  }

  function renderPeople(pilots) {
    const {pilot:selected, profile, tactical} = pilotFile(pilots);
    const file = document.getElementById("profile-data");
    const previousRail = file.querySelector(".play-rail");
    file.replaceChildren();
    if (selected) {
      const frameName = profile?.frame_name || selected.frame_name || selected.frame;
      const records = [["Frame", frameName ? button(frameName, () => navigate({folder:"frame"}), "link-button") : "Unassigned"],
        ["Girl", selected.girl ?? "Unassigned"]];
      if (profile) {
        const tags = profile.tag_states ?? profile.tags.map(name => ({name}));
        records.push(["Heat", String(profile.heat)], ["Tags", sheetMarks(tags)]);
        if (profile.identities?.length) {
          records.push(["Identities", sheetMarks(profile.identities)]);
        }
      }
      if (view.folder === "profile") {
        renderDossier(file, "pilot", selected.callsign, "PILOT | " + (selected.status || "Unassigned"),
          selected, tactical, records);
      } else {
        readFile(file, records);
      }
      const direction = view.folder === "profile" && selected.own && !tactical
        ? profile?.character_direction : null;
      const assets = direction ? element("section", undefined, "profile-girl-assets") : file;
      if (profile) {
        renderAssetRecords(assets, "Girl", profile.girl_assets ?? [], selected.own && !tactical);
        renderSpecialTraits(assets, profile.traits);
      }
      if (selected.own && !tactical) {
        const actions = element("div", undefined, "profile-actions");
        actions.setAttribute("role", "group");
        actions.setAttribute("aria-label", "Pilot file actions");
        renderPilotBonds(actions, player);
        if (player.sheet_reset) {
          const restart = button("Restart character", () => openSheetReset(player.sheet_reset), "warning-outline");
          restart.setAttribute("aria-haspopup","dialog");
          actions.append(restart);
        }
        if (actions.childElementCount) assets.append(actions);
      }
      if (!selected.own && !tactical && view.folder === "profile" &&
          player.live_bonds?.options?.some(pilot => pilot.pilot === selected.id && pilot.ai_pilot)) {
        const bonds = (selected.relationships ?? []).filter(link => link.depth);
        const section = element("section");
        section.append(element("h3", "Pilot Bonds"));
        if (bonds.length) {
          const list = element("ul", undefined, "records live-bond-list");
          for (const bond of bonds) {
            const row = element("li", undefined, "stamped-row");
            row.append(element("strong", bond.callsign), recordStatus(bond.depth, {stamp:true}));
            list.append(row);
          }
          section.append(list);
        } else section.append(element("p", "No Pilot Bonds on file."));
        file.append(section);
      }
      if (direction) {
        const details = element("div", undefined, "profile-detail-grid");
        details.append(assets, renderCharacterDirection(direction));
        file.append(details);
      }
      const specialistPlays = selected.plays?.filter(play => play.group === "girl" || play.group === "frame") ?? [];
      if (specialistPlays.length) {
        const entries = specialistPlays.map(play => {
          const activate = tactical ? selected.controlled ? () => {
            navigate({folder:"battlefield"});
            battlefield.open(play.id);
          } : undefined : () => pickPlayScene(selected, play);
          const row = playCard(play, sheetPlayCaption(play,
            play.blocked ? "Blocked on this sheet" : play.trigger), activate);
          if (activate && !tactical) row.setAttribute("aria-haspopup", "dialog");
          return {play, row};
        });
        const rail = playRail(entries, previousRail?.dataset.playPilot === selected.id
          ? previousRail.dataset.selectedPlayCategory : undefined);
        rail.dataset.playPilot = selected.id;
        const sheet = element("section");
        sheet.append(element("h3", "Girl and Frame Plays"), rail);
        file.append(sheet);
      }
    } else if (player.enrollment && !tactical) {
      const header = element("div", undefined, "stamped-row");
      header.append(element("h3", player.callsign || "Pilot intake"), recordStatus("Enrollment pending"));
      file.append(header, button("Resume enrollment", resumeEnrollment, "primary"));
    } else {
      file.append(element("p", "Complete character setup to open this file."));
    }
    const cadre = document.getElementById("cadre-data");
    renderPilotList(cadre, pilots);
    const cores = player.cadre_cores ?? [];
    for (const core of cores) {
      const row = element("li", undefined, "presence-file cadre-core");
      const symbol = element("span", "JC", "dialogue-portrait presence-portrait");
      symbol.setAttribute("aria-hidden", "true");
      const details = element("span", undefined, "presence-details stamped-row");
      const identity = element("span");
      identity.append(
        element("strong", core.name),
        element("small", core.frame_name ? core.frame + " · " + core.frame_name : core.frame),
        element("small", "Frame owner · " + core.frame_owner),
      );
      details.append(identity, recordStatus(core.attached ? "JANUS Core" : "Detached Core", {
        stamp:true, detail:core.alive ? undefined : "Inactive",
      }));
      row.append(symbol, details);
      cadre.append(row);
    }
    if (!pilots.length && !cores.length) cadre.append(element("li", "No active pilots."));
  }

  function renderFrame(pilots) {
    const {pilot, profile, tactical} = pilotFile(pilots);
    const panel = document.getElementById("frame-data");
    panel.replaceChildren();
    if (!pilot) {
      panel.append(element("p", "No Frame assigned."));
      return;
    }
    const name = profile?.frame_name || pilot.frame_name || profile?.frame || pilot.frame;
    const facts = [["Pilot", pilot.callsign], ["Frame playbook", profile?.frame ?? pilot.frame]];
    if (pilot.frame_class) {
      const frameClass = pilot.frame_class === "legion" ? "LEGION"
        : pilot.frame_class[0].toUpperCase() + pilot.frame_class.slice(1);
      facts.push(["Frame class", frameClass]);
    }
    if (profile?.starting_requisition) facts.push(["Starting Requisition", profile.starting_requisition]);
    if (view.folder === "frame") renderDossier(panel, "frame", name, "Assigned", pilot, tactical, facts);
    else readFile(panel, facts);
    if (!profile) return;
    if (pilot.own && !tactical && profile.frame === "JANUS" && player.core_setup) {
      const registration = element("button", "Harpy Core registration");
      registration.type = "button";
      registration.setAttribute("aria-haspopup", "dialog");
      registration.addEventListener("click", () => openCore(registration));
      panel.append(registration);
    }
    renderAssetRecords(panel, "Frame", profile.assets, pilot.own && !tactical);
    panel.append(element("h3", "Upgrades"));
    for (const upgrade of profile.upgrades ?? []) {
      const content = element("p", upgrade.description || "No description recorded.");
      const trigger = popupAction(upgrade.name, content, "frame-upgrade:" + upgrade.id, {compact:true});
      trigger.classList.add("link-button");
      panel.append(trigger);
    }
    if (!profile.upgrades?.length) panel.append(element("p", "None recorded."));
    if (pilot.own && !tactical && view.folder === "frame" && player.frame_purchase) {
      renderFramePurchases(panel, player.frame_purchase);
    }
  }

  function renderAssetRecords(panel, family, assets, editable) {
    panel.append(element("h3", family + " assets"));
    if (!assets.length) {
      panel.append(element("p", "No " + family + " assets listed."));
      return;
    }
    const records = element("ul", undefined, "records asset-records");
    for (const asset of assets) {
      const row = element("li", undefined, "record-row asset-record stamped-row");
      const key = family.toLowerCase() + "-asset:" + asset.id;
      row.append(assetPopup(asset, key, editable), assetStamps(asset));
      records.append(row);
    }
    panel.append(records);
  }

  function assetPopup(asset, key, editable) {
    const content = element("div");
    const condition = element("div", undefined, "asset-condition");
    const row = element("div", undefined, "stamped-row");
    row.append(element("span", "Condition", "record-caption"), assetStamps(asset));
    condition.append(row);
    content.append(condition);
    if (editable) {
      const form = element("form");
      const label = element("label", "Description", "field");
      const description = element("textarea");
      description.maxLength = 700;
      description.rows = 3;
      description.value = asset.description;
      label.append(description);
      const status = element("p", "", "terminal-feedback");
      status.setAttribute("role", "status");
      const submit = element("button", "Save description", "primary");
      form.append(label, submit, status);
      form.addEventListener("submit", async event => {
        event.preventDefault();
        if (submit.disabled) return;
        submit.disabled = true;
        try {
          await send("asset-description", {asset:asset.id, description:description.value, revision:asset.description_revision});
          closePopup(key);
        } catch (error) {
          status.textContent = error.message;
          submit.disabled = false;
        }
      });
      content.append(form);
    } else {
      content.append(element("p", asset.description || "No description recorded."));
    }
    const trigger = popupAction(asset.name, content, key, {compact:true});
    trigger.classList.add("link-button");
    return trigger;
  }

  function renderFramePurchases(panel, purchase) {
    const details = element("div");
    panel.append(popupAction("Requisition a Frame Asset",details,"frame-purchase:" + purchase.actor));
    if (purchase.reason) {
      details.append(element("p", purchase.reason));
      return;
    }
    const price = purchase.asset_installment_price;
    details.append(element("p", `Cost ${price} Permission · Available ${purchase.permissions}`));
    const cap = purchase.asset_count === purchase.frame_capacity;
    const unavailable = purchase.permissions < price ? "Insufficient Permissions."
      : purchase.asset_count > purchase.frame_capacity || cap && !purchase.replacement_options.length
        ? "HarpyEngine found no legal replacement slot." : null;
    if (unavailable) details.append(element("p", unavailable));
    else {
      const form = element("form");
      const values = {};
      const field = (key, caption, input) => {
        const wrapper = element("label", caption, "field");
        wrapper.append(input);
        form.append(wrapper);
        values[key] = input;
        return input;
      };
      const source = field("source", "Asset source", element("select"));
      source.add(new Option("Custom Asset", ""));
      for (const asset of purchase.catalog) source.add(new Option(asset.frame + " · " + asset.name, asset.key));
      const name = field("name", "Custom Asset name", element("input"));
      name.maxLength = 80;
      name.required = true;
      source.addEventListener("change", () => {
        name.disabled = Boolean(source.value);
        name.required = !name.disabled;
        name.parentElement.hidden = name.disabled;
      });
      const description = field("description", "Description", element("textarea"));
      description.required = true;
      description.maxLength = 700;
      const account = field("account", "Describe the installation", element("textarea"));
      account.required = true;
      account.maxLength = 1200;
      if (cap) {
        const replace = field("replace", "Replace an Asset", element("select"));
        replace.add(new Option("Choose an Asset", ""));
        for (const [id, label] of purchase.replacement_options) replace.add(new Option(label, id));
        replace.required = true;
      }
      const confirmation = field("confirm", "I approve spending " + price + " Permission", element("input"));
      confirmation.type = "checkbox";
      confirmation.required = true;
      const submit = element("button", "Install Frame Asset", "primary");
      const status = element("p");
      status.setAttribute("role", "status");
      form.append(submit, status);
      let requestKey;
      form.addEventListener("input", () => { requestKey = undefined; });
      form.addEventListener("submit", async event => {
        event.preventDefault();
        requestKey ||= crypto.randomUUID();
        const printed = purchase.catalog.find(asset => asset.key === source.value);
        const choice = {
          ...(printed ? {from_frame:printed.frame,index:printed.index} : {name:name.value}),
          description:description.value, account:account.value, trigger_confirmed:confirmation.checked,
          ...(cap ? {replace:values.replace.value} : {}),
        };
        submit.disabled = true;
        try {
          await send("frame-purchase", {actor:purchase.actor,expected:purchase.source_sha256,choice}, requestKey);
          closePopup("frame-purchase:" + purchase.actor);
        } catch (error) {
          status.textContent = error.message;
        } finally {
          submit.disabled = false;
        }
      });
      details.append(form);
    }
    if (purchase.receipts.length) {
      details.append(element("h3", "Filed installations"));
      const receipts = element("ul");
      for (const receipt of purchase.receipts) receipts.append(element("li", receipt.name));
      details.append(receipts);
    }
    renderFrameAcquisition(panel, purchase.abilities, purchase.permissions);
  }

  function renderFrameAcquisition(panel, offer, permissions) {
    if (!offer.rules.length && !offer.enforcer_rules.length) return;
    const details = element("div");
    const title = offer.kind === "ability_unlock" ? "Ability Unlock" : "Frame Grafting";
    details.append(element("p", `Cost ${offer.price} Permissions · Available ${permissions}`));
    panel.append(popupAction(title,details,"frame-acquire:" + offer.actor + ":" + offer.kind));
    if (offer.enforcer_rules.length) {
      const held = element("ul");
      for (const rule of offer.enforcer_rules) {
        held.append(element("li", rule.label + (rule.active ? " · Active" : " · Inactive")));
      }
      details.append(held);
    }
    if (!offer.rules.length || permissions < offer.price) {
      details.append(element("p", offer.rules.length ? "Insufficient Permissions." : "No additional reviewed abilities are available."));
      return;
    }
    const form = element("form");
    const rule = element("select");
    rule.add(new Option("Choose an ability", ""));
    rule.required = true;
    for (const entry of offer.rules) rule.add(new Option(entry.label, entry.id));
    const selection = element("label", "Ability", "field");
    selection.append(rule);
    const account = textField("Describe the acquisition", 1200);
    const approval = element("label", "I approve spending " + offer.price + " Permissions", "field");
    const confirmed = element("input");
    confirmed.type = "checkbox";
    confirmed.required = true;
    approval.append(confirmed);
    const submit = element("button", "File acquisition", "primary");
    const status = element("p");
    status.setAttribute("role", "status");
    form.append(selection, account.wrapper, approval, submit, status);
    details.append(form);
    let requestKey;
    form.addEventListener("input", () => { requestKey = undefined; });
    form.addEventListener("submit", async event => {
      event.preventDefault();
      requestKey ||= crypto.randomUUID();
      submit.disabled = true;
      try {
        await send("frame-acquire-rule", {
          actor:offer.actor, expected:offer.source_sha256, kind:offer.kind,
          rule:rule.value, account:account.input.value, confirmed:confirmed.checked,
        }, requestKey);
        closePopup("frame-acquire:" + offer.actor + ":" + offer.kind);
      } catch (error) {
        status.textContent = error.message;
      } finally {
        submit.disabled = false;
      }
    });
  }

  function renderBattlefield() {
    const board = document.getElementById("battlefield-map");
    const location = player.directory?.locations.find(place => place.id === view.location);
    const facility = facilities[location?.id];
    if (!facility || board.dataset.location === location.id) return;
    board.dataset.location = location.id;
    document.getElementById("briefing-site").textContent = location.name + " · Facility plan";
    board.setAttribute("aria-label", `Top-down ${location.name} plan. ${facility.rooms.map(([name]) => name).join(", ")}. Walls, doorways and cover are marked.`);
    board.replaceChildren();
    board.style.setProperty("--columns", facility.floor[0].length);
    for (const [y, row] of facility.floor.entries()) {
      for (const [x, tile] of [...row].entries()) {
        const cell = element("span");
        markTerrain(cell, row, x);
        cell.title = terrainNames[tile];
        cell.style.gridArea = `${y + 1} / ${x + 1}`;
        board.append(cell);
      }
    }
    board.append(...facilityLabels(facility.rooms));
  }

  function render() {
    const handler = player?.stage === "handler";
    if (handler && scenePlayPanel.open) scenePlayPanel.close();
    const canHandover = handler || player?.stage === "active";
    const canCampaignSetup = Boolean(player && openCampaignSetup);
    const canReviewDossiers = Boolean(player?.can_review_dossiers && setDossierVisible);
    const canFacilitate = canReviewDossiers || Boolean(player?.can_review_plan);
    const handlerFolders = ["handover", "scenes", "missions", ...(battlefield.enabled() ? ["battlefield"] : []),
      ...(canCampaignSetup ? ["campaign-setup"] : []), ...(canFacilitate ? ["dossiers"] : [])];
    if (handler && !handlerFolders.includes(view.folder)) {
      view = {...view, folder:"scenes", tacticalPilot:null};
    }
    if (view.folder === "dossiers" && !canFacilitate) view = {...view, folder:"scenes"};
    const root = document.documentElement;
    const folderChanged = root.dataset.activityFolder !== view.folder;
    root.dataset.activityFolder = view.folder;
    const showDossiers = view.folder === "dossiers";
    const access = !showDossiers ? "closed" : canReviewDossiers ? "approved" : "plan";
    if (access !== dossierAccess) {
      dossierAccess = access;
      setDossierVisible?.(showDossiers, canReviewDossiers);
    }
    for (const folder of folders) {
      const name = folder.dataset.folder;
      folder.hidden = name === "handover" ? !canHandover
        : name === "campaign-setup" ? !canCampaignSetup
        : name === "dossiers" ? !canFacilitate : handler && !handlerFolders.includes(name);
      if (name === view.folder) folder.setAttribute("aria-current", "page");
      else folder.removeAttribute("aria-current");
    }
    if (folderChanged) revealActiveFolder();
    if (folderChanged && view.folder === "campaign-setup") window.scrollTo(0, 0);
    back.hidden = !trail.length;
    locationsToggle.hidden = !player?.directory || view.folder === "scenes" && !handler;
    communicationsToggle.hidden = !player || (player.stage !== "active" && player.stage !== "handler");
    handover.setVisible(canHandover && view.folder === "handover");
    const data = player?.directory ?? {locations:[], rooms:[]};
    const handlerWork = handler && view.folder === "scenes"
      && (view.mode === "handler-work" || !data.rooms.length);
    const handlerDesk = document.getElementById("handler-desk");
    handlerDesk.hidden = !handlerWork;
    deskButton.hidden = !handler || handlerWork;
    if (noticeFolder !== view.folder) {
      noticeFolder = view.folder;
      showNotice(folderNotices[view.folder] ?? signs[0]);
    }
    document.getElementById("open-off-duty").hidden = !player?.off_duty || view.folder !== "scenes";
    document.getElementById("open-punishment-work").hidden = !player?.handler_punishments?.length || view.folder !== "scenes";
    if (punishmentDialog.open && !player?.handler_punishments?.length) punishmentDialog.close();
    for (const item of panes) item.hidden = handlerWork || item.dataset.pane !== view.folder;
    showBattlefield(view.folder === "battlefield");
    if (!player) return;
    const pilots = player.cadre ?? [];
    const location = data.locations.find(item => item.id === view.location);
    renderLocationRail(data);
    const room = selectedRoom();
    syncPlaySelection(view.folder === "scenes" && player.stage === "active" && room?.joined && room.archived_at == null ? room.id : null);
    if (view.folder === "scenes" && room?.joined && room.archived_at == null) lastRoom = room.id;
    const folderLabel = folders.find(folder => folder.dataset.folder === view.folder)?.textContent.trim();
    const sectionLabel = view.folder === "scenes" ? (room?.name ?? (view.mode === "archive" ? "Archive" : view.mode === "mine" ? "My scenes" : location?.name)) : null;
    deskContext.textContent = handlerWork ? "Handler desk" : [folderLabel, sectionLabel].filter(Boolean).join(" / ");
    deskContext.hidden = false;
    directory.hidden = Boolean(room);
    if (!room) renderDirectory(data);
    renderRoom(handlerWork ? null : room);
    renderPeople(pilots);
    renderFrame(pilots);
    renderBattlefield();
    if (restoreScroll && !transcriptRoom && view.folder !== "battlefield") {
      const folder = view.folder;
      requestAnimationFrame(() => restoreViewport(folder));
    }
  }

  return {
    updateHandoverAssignments:handover.updateAssignments,
    setCampaignSetup(open) { openCampaignSetup = open; if (player) render(); },
    openSetupSection(section) {
      if (view.folder !== "campaign-setup") navigate({folder:"campaign-setup", tacticalPilot:null});
      return openCampaignSetup?.(section);
    },
    openRecordedScene(id) {
      const room = player?.directory?.rooms.find(item => item.id === id && item.joined);
      if (room) openDirectoryRoom(room);
    },
    setDossierReview(setVisible) { setDossierVisible = setVisible; if (player) render(); },
    workspaceRoom() { return view.folder === "scenes" ? selectedRoom()?.id : null; },
    restoreViewport,
    playSelection() { return playSelection; },
    watchedRoom() {
      const room = selectedRoom();
      if (view.folder !== "scenes" || !room?.joined || room.archived_at != null
          || room.kind === "introduction" || room.battlefield_joined) return;
      if (player.stage === "handler") return player.handler_scene_actions?.[room.id] ? room.id : null;
      if (player.stage === "active" && player.active_scene?.id === room.id && !player.active_scene.locked) return room.id;
    },
    renderCancellations(target,records) {
      target.replaceChildren(...records.filter(source => source.can_cancel).map(source =>
        cancellationControl(source,{id:source.room,name:source.room_name},
          "Cancel " + playName(source.play) + " · " + source.room_name)));
    },
    update(record) {
      const admitted = record.stage === "active" || record.stage === "handler";
      const sameWorkspace = workspace === record.workspace;
      const roleChanged = sameWorkspace && player?.perspective !== record.perspective;
      if (roleChanged) restorePosition(record);
      else if (!sameWorkspace || player?.stage !== record.stage) {
        trail.length = 0;
        lastRoom = undefined;
        roleFallback = false;
        restoreScroll = undefined;
        view = {...initialView, folder:admitted ? "handover" : "scenes"};
      }
      if (!sameWorkspace || roleChanged || player?.stage !== record.stage) {
        transcriptTarget = undefined;
        transcriptRoom = undefined;
        transcriptFetch++;
      }
      if (!sameWorkspace) {
        sceneDrafts.clear();
        rolePositions.clear();
        recordArtworks.clear();
        locationDecks.clear();
        workspace = record.workspace;
      }
      player = record;
      handover.update(record);
      renderCommunicationsScenes(record);
      render();
    },
    updateTacticalRoster(roster) { tacticalRoster = roster; },
    openTacticalPilot,
    openSceneInvitation,
    openOffDuty() {
      if (view.folder !== "scenes") navigate({folder:"scenes"});
      if (!offDutyDialog.open) offDutyDialog.showModal();
      document.getElementById("off-duty-title").focus();
    },
    openMissionWork() {
      if (view.folder !== "scenes") navigate({folder:"scenes"});
      if (!punishmentDialog.open) punishmentDialog.showModal();
      document.querySelector("[data-punishment-case]")?.focus();
    },
    openMissionRecord(id, work) {
      if (view.folder !== "missions") navigate({folder:"missions"});
      const record = document.getElementById("mission-desk")
        .querySelector(`[data-mission-id="${CSS.escape(id)}"]`);
      record?.scrollIntoView({block:"nearest"});
      record?.focus();
      if (work) record?.querySelector(`[data-mission-work="${CSS.escape(work)}"]`)?.click();
    },
    openAssignedDefeat(source) {
      const owner = player?.cadre?.find(pilot => pilot.own);
      if (owner) return pickPlayScene(owner, {id:"defeat",label:"Defeat"}, undefined, source);
    },
    openPunishmentCase(id) {
      if (view.folder !== "scenes") navigate({folder:"scenes"});
      if (!punishmentDialog.open) punishmentDialog.showModal();
      const record = [...punishmentDialog.querySelectorAll("[data-punishment-case]")]
        .find(item => item.dataset.punishmentCase === id);
      record?.scrollIntoView({block:"nearest"});
      record?.focus();
    },
    openBattlefieldPlay(id) {
      navigate({folder:"battlefield"});
      return battlefield.open(id);
    },
    openBattlefieldFramePlay(id) {
      navigate({folder:"battlefield"});
      return battlefield.openFrame(id);
    },
    openRelayPlays,
    openRoomPlays,
    openSceneReceipt,
  };
}
