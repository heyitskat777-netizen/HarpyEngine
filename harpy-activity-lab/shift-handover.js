import {dispatchLabel, dispatchState, dmStatus} from "/mail-spool.js";
import {recordStatus} from "/popup-ui.js";

const markerPrefix = "foundation-handover:";
const seenReceiptLimit = 100;

function element(tag, text, className) {
  const item = document.createElement(tag);
  if (text !== undefined) item.textContent = text;
  if (className) item.className = className;
  return item;
}
function button(label, action, primary = false) {
  const control = element("button", label, primary ? "primary" : undefined);
  control.type = "button";
  control.addEventListener("click", action);
  return control;
}

function entryId(value) {
  return Number.isSafeInteger(value) && value > 0 ? value : 0;
}

function receiptIds(receipts = []) {
  return Array.isArray(receipts) ? receipts.filter(id => typeof id === "string" && id) : [];
}

function marker(entry, receipts) {
  return {entry:entryId(entry), receipts:receiptIds(receipts).slice(-seenReceiptLimit)};
}

function loadMarkers(key) {
  try {
    const saved = JSON.parse(localStorage.getItem(key) ?? "[]");
    return new Map(saved.map(([room, value]) => [room, marker(value.entry, value.receipts)]));
  } catch {
    return new Map();
  }
}

function mergeMarkers(previous, next) {
  return marker(Math.max(previous?.entry ?? 0, next.entry), [
    ...new Set([...(previous?.receipts ?? []), ...next.receipts]),
  ]);
}

function activityTime(value) {
  if (Number.isFinite(value)) return value * 1000;
  const parsed = typeof value === "string" ? Date.parse(value) : NaN;
  return Number.isFinite(parsed) ? parsed : 0;
}

export function sceneStatus(room, pilots, entries, receipts, now = Date.now()) {
  if (!room?.joined || room.archived_at != null || room.kind === "introduction") return;
  const occupants = new Set((room.pilot_ids ?? []).map(String));
  const visible = new Set(pilots.filter(pilot => occupants.has(String(pilot.id))).map(pilot => pilot.callsign));
  if (room.handler_present || room.handler_joined) visible.add("Handler");
  const waiting = new Set();
  let pending = false;
  for (const receipt of receipts) {
    if (["complete", "aborted"].includes(receipt.state)) continue;
    const labels = receipt.waiting_on ?? [];
    pending ||= labels.length > 0 || (receipt.pending ?? []).length > 0;
    for (const label of labels) {
      if (visible.has(label)) waiting.add(label);
    }
  }
  const names = [...waiting].sort((a,b) => a.localeCompare(b));
  const response = names.length ? "Waiting on: " + names.join(", ") :
    pending ? "A response is pending" : "No response pending";
  const latest = Math.max(0,
    ...entries.map(entry => activityTime(entry.created)),
    ...receipts.map(receipt => activityTime(receipt.updated ?? receipt.created)));
  if (!latest) return {text:response + " · No scene activity yet", pending};
  const minutes = Math.max(0, Math.floor((now - latest) / 60000));
  const age = minutes >= 1440 ? Math.floor(minutes / 1440) + "d" :
    minutes >= 60 ? Math.floor(minutes / 60) + "h" : minutes + "m";
  return {text:response + " · " + age + " since last activity", pending};
}

function receiptCursor(receipt) {
  return receipt.id + ":" + (receipt.state ?? "") +
    (Number.isSafeInteger(receipt.revision) ? ":" + receipt.revision : "");
}

export function handoverSceneRows(player, markers = new Map()) {
  const rooms = player?.directory?.rooms ?? [];
  const places = new Map((player?.directory?.locations ?? []).map(place => [place.id, place.name]));
  const receiptsByRoom = new Map();
  for (const receipt of player?.scene_mail ?? []) {
    if (!receiptsByRoom.has(receipt.room)) receiptsByRoom.set(receipt.room, []);
    receiptsByRoom.get(receipt.room).push(receipt);
  }
  return rooms.filter(room => room.joined && room.archived_at == null).map(room => {
    const saved = markers.get(room.id);
    const seenReceipts = new Set(saved?.receipts);
    const receipts = receiptsByRoom.get(room.id) ?? [];
    const entries = player.handover_dialogue?.[room.id] ?? [];
    const more = entries.find(entry => entry.more_unread > 0);
    const timeline = [
      ...entries.filter(entry => entryId(entry.id)).map(entry => ({
        source:entry.more_unread ? {entry:entry.id, reload:true} : {entry:entry.id}, author:entry.callsign, portrait:entry.portrait, portrayedBy:entry.portrayed_by,
        time:activityTime(entry.created), unread:entry.id > (saved?.entry ?? 0),
      })),
      ...receipts.map(receipt => ({
        source:{receipt:receipt.id}, author:"HarpyEngine", bot:true,
        time:activityTime(receipt.updated ?? receipt.created), unread:!seenReceipts.has(receiptCursor(receipt)),
      })),
    ].sort((a,b) => b.time - a.time || (b.source.entry ?? 0) - (a.source.entry ?? 0));
    // The newest preview must never let a reader jump over the next page.
    const unread = timeline.filter(item => item.unread && (!more || item.bot || item.source.entry <= more.id));
    const firstLine = unread.filter(item => !item.bot).sort((a,b) => a.source.entry - b.source.entry)[0];
    const firstPlay = unread.findLast(item => item.bot);
    const next = !firstLine || (firstPlay && firstPlay.time <= firstLine.time) ? firstPlay : firstLine;
    const pending = receipts.flatMap(receipt => (receipt.pending ?? []).map(choice => ({
      receipt:receipt.id, id:choice.id, play:receipt.play, kind:choice.kind,
    })));
    const status = sceneStatus(room, player.scene_pilots ?? [], entries, receipts);
    return {
      id:room.id, name:room.name, artwork:room.artwork, location:room.location_name || places.get(room.location) || "Unassigned",
      latest:timeline[0], firstUnread:next?.source, unread:unread.length + (more?.more_unread ?? 0), pending, status,
    };
  }).sort((a,b) => (b.latest?.time ?? 0) - (a.latest?.time ?? 0) || a.name.localeCompare(b.name));
}

export function createShiftHandover(target, {openScene, artwork, saveRead}) {
  const heading = element("header", undefined, "handover-heading");
  const pilot = element("p", undefined, "eyebrow");
  const title = element("h2", "Shift Handover");
  const intro = element("div", undefined, "handover-section-heading stamped-row");
  const unread = element("span", undefined, "eyebrow");
  const sceneList = element("ul", undefined, "handover-rows");
  const assigned = element("section", undefined, "handover-assigned");
  const assignedRows = element("ul", undefined, "handover-rows");
  heading.append(pilot,title);
  intro.append(element("h3", "Scene activity"), unread);
  assigned.append(element("h3", "Your response required"), assignedRows);
  assigned.hidden = true;
  target.append(heading,assigned,intro,sceneList);
  target.classList.add("handover");
  let player;
  let mailbox;
  let serverReads = new Map();
  let readInFlight = new Set();
  let visible = true;
  let markers = new Map();
  let rendered;
  let assignments = [];

  function portrait(author, art, bot = false) {
    const initials = Array.from(author?.trim() || "").slice(0,2).join("") || "·";
    const image = element("span", bot ? undefined : initials, "handover-portrait dialogue-portrait");
    image.setAttribute("aria-hidden","true");
    if (bot) image.append(element("span", undefined, "handover-insignia"));
    else if (art) artwork?.picture(image, art, {decorative:true,fallback:initials});
    return image;
  }

  function rowFor(room) {
    const row = element("li", undefined, "handover-row stamped-row");
    row.dataset.handoverRoom = room.id;
    if (room.artwork) {
      const art = element("div", undefined, "handover-art");
      art.setAttribute("aria-hidden","true");
      artwork?.picture(art, room.artwork, {decorative:true, thumbnail:true, fallback:""});
      row.append(art);
    }
    const details = element("div", undefined, "handover-details");
    const copy = element("div", undefined, "handover-copy");
    const meta = element("p", room.location, "handover-meta");
    const recent = room.latest;
    if (recent?.author) meta.append(document.createTextNode(" · " + recent.author + (recent.bot ? " · Bot" : "")));
    if (recent?.portrayedBy) meta.append(document.createTextNode(" · Portrayed by " + recent.portrayedBy));
    if (recent?.time) {
      const date = new Date(recent.time);
      const time = element("time", date.toLocaleString(undefined, {month:"short", day:"numeric", hour:"numeric", minute:"2-digit"}));
      time.dateTime = date.toISOString();
      meta.append(document.createTextNode(" · "),time);
    }
    copy.append(element("h4", room.name),meta);
    if (room.unread) copy.append(element("p", room.unread + " new", "record-caption"));
    const awaiting = room.status?.pending;
    const actionable = room.pending.length > 0;
    const status = actionable ? "Your response" : awaiting ? "Waiting" : undefined;
    if (room.status) copy.append(element("p", room.status.text, "record-caption"));
    details.append(portrait(recent?.author,recent?.portrait,recent?.bot),copy);
    const actions = element("div", undefined, "handover-actions");
    const label = room.firstUnread ? "Read from first unread" : room.latest ? "Resume scene" : "Open scene";
    const open = button(label, () => openScene(room.id, room.firstUnread ?? {}), !assignments.length && room.unread > 0);
    open.dataset.handoverAction = "open";
    open.setAttribute("aria-label", label + " · " + room.name);
    actions.append(open);
    row.append(details, recordStatus(status, {actionable}), actions);
    return row;
  }

  function assignmentRow(entry,index) {
    const row = element("li", undefined, "handover-row stamped-row");
    const details = element("div", undefined, "handover-copy");
    const subject = entry.title ?? entry.subject ?? "Dispatch record";
    const date = entry.created == null ? null : new Date(entry.created);
    const time = Number.isFinite(date?.getTime())
      ? date.toLocaleString(undefined, {month:"short", day:"numeric", hour:"numeric", minute:"2-digit"}) : "";
    details.append(element("h4", subject),
      element("p", [entry.sender,entry.location,time].filter(Boolean).join(" · "), "handover-meta"));
    const actionable = Boolean(entry.required && entry.owned !== false);
    const status = actionable ? "Your response" : dispatchLabel(entry);
    if (status === "Waiting") details.append(element("p", dispatchState(entry), "record-caption"));
    const review = button(entry.actionLabel ?? "Review", entry.review, index === 0);
    review.dataset.handoverEntry = entry.id;
    review.setAttribute("aria-label", "Review " + subject + (entry.location ? " · " + entry.location : ""));
    const actions = element("div", undefined, "handover-actions");
    actions.append(review);
    row.append(details, recordStatus(status, {actionable}), actions);
    return row;
  }

  function render() {
    if (!player || !visible) return;
    const rooms = handoverSceneRows(player, markers);
    const label = player.stage === "active"
      ? [player.callsign, player.profile?.status, player.profile?.frame_name ?? player.profile?.frame].filter(Boolean).join(" · ")
      : player.callsign || (player.stage === "handler" ? "Handler" : "");
    const signature = JSON.stringify([player.mailbox, label, rooms, assignments, player.daily_digest_status]);
    if (signature === rendered) return;
    rendered = signature;
    const focused = document.activeElement;
    const focusedRoom = focused?.closest("[data-handover-room]")?.dataset.handoverRoom;
    const focusedAction = focused?.dataset.handoverAction;
    const focusedEntry = focused?.dataset.handoverEntry;
    pilot.textContent = label;
    pilot.hidden = !label;
    const count = rooms.reduce((sum,room) => sum + room.unread,0);
    unread.textContent = count + " unread " + (count === 1 ? "entry" : "entries") +
      (player.daily_digest_status ? " · Daily DM " + dmStatus(player.daily_digest_status) : "");
    intro.hidden = !rooms.length && player.stage === "handler";
    sceneList.hidden = intro.hidden;
    sceneList.replaceChildren(...(rooms.length ? rooms.map(rowFor) : [
      element("li", "Your joined scenes will appear here.", "handover-empty"),
    ]));
    assigned.hidden = !assignments.length && (player.stage !== "handler" || rooms.length > 0);
    assignedRows.replaceChildren(...assignments.map(assignmentRow));
    if (!assigned.hidden && !assignments.length) {
      assignedRows.append(element("li", "No pending Handler assignments.", "handover-empty"));
    }
    if (focusedRoom && focusedAction) {
      const row = [...sceneList.children].find(item => item.dataset.handoverRoom === focusedRoom);
      row?.querySelector(`[data-handover-action="${focusedAction}"]`)?.focus({preventScroll:true});
    } else if (focusedEntry) {
      (assignedRows.querySelector(`[data-handover-entry="${CSS.escape(focusedEntry)}"]`)
        ?? assignedRows.querySelector("button") ?? sceneList.querySelector("button"))?.focus({preventScroll:true});
    }
  }

  function firstUnread(roomId) {
    return handoverSceneRows(player, markers).find(room => room.id === roomId)?.firstUnread;
  }

  async function persistRead(roomId, current) {
    if (saveRead && player.scene_read_positions && current.entry > (serverReads.get(roomId) ?? 0)) {
      const reads = serverReads;
      const inflight = readInFlight;
      if (inflight.has(roomId)) return false;
      inflight.add(roomId);
      try {
        const result = await saveRead(roomId, current.entry);
        if (reads !== serverReads || entryId(result.through) < current.entry) return false;
        reads.set(roomId, Math.max(reads.get(roomId) ?? 0, entryId(result.through)));
        current.entry = reads.get(roomId);
      } catch {
        return false;
      } finally {
        inflight.delete(roomId);
      }
    }
    const previous = markers.get(roomId);
    const combined = mergeMarkers(previous,current);
    if (combined.entry === (previous?.entry ?? 0)
      && combined.receipts.every((id,index) => id === previous?.receipts[index])) return true;
    markers.set(roomId,combined);
    if (mailbox) {
      const key = markerPrefix + mailbox;
      const stored = loadMarkers(key);
      for (const [room, seen] of markers) {
        const merged = mergeMarkers(stored.get(room),seen);
        if (player.scene_read_positions) merged.entry = serverReads.get(room) ?? 0;
        stored.set(room,merged);
      }
      markers = stored;
      try { localStorage.setItem(key,JSON.stringify([...markers])); } catch {}
    }
    render();
    return true;
  }

  return {
    firstUnread,
    update(record) {
      if (mailbox !== record.mailbox) {
        mailbox = record.mailbox;
        markers = mailbox ? loadMarkers(markerPrefix + mailbox) : new Map();
        serverReads = new Map();
        readInFlight = new Set();
        rendered = undefined;
        sceneList.replaceChildren();
        assignedRows.replaceChildren();
        pilot.textContent = "";
      }
      if (record.scene_read_positions) {
        for (const [room, saved] of markers) {
          // A previous browser-only preview must not supersede the server cursor.
          markers.set(room, marker(serverReads.get(room) ?? 0, saved.receipts));
        }
      }
      for (const [room, value] of Object.entries(record.scene_read_positions ?? {})) {
        const through = Math.max(serverReads.get(room) ?? 0, entryId(value));
        serverReads.set(room, through);
        markers.set(room, mergeMarkers(markers.get(room), marker(through, [])));
      }
      player = record;
      render();
    },
    setVisible(value) {
      visible = value;
      if (visible) render();
    },
    updateAssignments(next) {
      assignments = next;
      render();
    },
    async markRead(roomId, source, receipt) {
      // A fetch or scroll is not acknowledgement. Only advance the next unread row.
      const next = firstUnread(roomId);
      if (!next || next.entry !== source.entry || next.receipt !== source.receipt ||
          readInFlight.has(roomId)) return false;
      if (next.receipt) {
        const latest = player.scene_mail?.find(item => item.room === roomId && item.id === next.receipt);
        if (!receipt || !latest || receiptCursor(receipt) !== receiptCursor(latest)) return false;
      }
      const current = marker(next.entry, next.receipt ? [receiptCursor(receipt)] : []);
      return persistRead(roomId, current);
    },
    markTranscriptRead(roomId, entries, receipts) {
      if (!player?.directory?.rooms.some(room => room.id === roomId && room.joined && room.archived_at == null)) return false;
      const through = entries.reduce((last, entry) => Math.max(last, entryId(entry.id)), 0);
      return persistRead(roomId, marker(through, receipts.map(receiptCursor)));
    },
  };
}
