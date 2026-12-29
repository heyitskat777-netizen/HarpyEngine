import {closePopup, popupAction, recordStatus} from "/popup-ui.js";

const PHASES = {
  offered: "Offer filed",
  active: "Dispatched",
  ending: "Post-mission review",
  awaiting_consequences: "Debrief and consequences",
  complete: "Debrief filed",
  cancelled: "Cancelled",
};
const WAITING = {
  viewer: "Your response required",
  invitees: "Awaiting invited pilots",
  dispatch: "Awaiting Handler dispatch",
  handler_review: "Awaiting Handler review",
};
export const missionStatus = mission => mission.response === "decline" ? "You declined"
  : WAITING[mission.waiting_on] ?? PHASES[mission.phase] ?? mission.phase;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function field(form, label, input) {
  const wrapper = element("label", label, "field");
  input.setAttribute("aria-label",label);
  wrapper.append(input);
  form.append(wrapper);
}

function button(label, run, primary = false) {
  const result = element("button", label, primary ? "primary" : "");
  result.type = "button";
  result.addEventListener("click", () => run(result));
  return result;
}

function submit(form, label, send, payload) {
  const control = element("button", label, "primary");
  control.type = "submit";
  form.append(control);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const key = form.dataset.popupKey;
    if (await send(payload(new FormData(form)), control)) closePopup(key);
  });
}

function offerForm(desk, send) {
  const captureTargets = desk.capture_targets;
  const form = element("form");
  const objective = element("textarea");
  objective.name = "objective";
  objective.required = true;
  objective.maxLength = 1200;
  const label = desk.introductory ? "One clear introductory objective"
    : captureTargets ? "Mission plan" : "Mission objective";
  field(form, label, objective);
  if (desk.requires_hard_stake) {
    const extra = element("textarea");
    extra.name = "hard_stake";
    extra.required = true;
    extra.maxLength = 300;
    field(form, "Extra Hard-mode obstacle", extra);
  }
  if (captureTargets) {
    const target = element("select");
    target.name = "capture_target";
    target.required = true;
    const prompt = element("option", "Select a Harpy");
    prompt.value = "";
    target.append(prompt);
    for (const [id, name] of captureTargets) {
      const option = element("option", name);
      option.value = id;
      target.append(option);
    }
    field(form, "Harpy to capture and convert", target);
  }
  const choices = element("fieldset");
  choices.append(element("legend", "Invite Pilots"));
  for (const [id, callsign] of desk.pilots) {
    const input = element("input");
    input.type = "checkbox";
    input.name = "pilots";
    input.value = id;
    const label = element("label");
    label.append(input, document.createTextNode(" " + callsign));
    const line = element("div");
    line.append(label);
    choices.append(line);
  }
  form.append(choices, element("p", "Everyone invited must reply. The Handler dispatches volunteers separately."));
  const validate = () => {
    const first = choices.querySelector("input");
    first?.setCustomValidity(choices.querySelector("input:checked") ? "" : "Assign at least one pilot.");
  };
  choices.addEventListener("change",validate);
  validate();
  submit(form, "Send offer", send, values => ({
    action: "offer", objective: values.get("objective"), pilots: values.getAll("pilots"),
    ...(captureTargets ? {capture_target: values.get("capture_target")} : {}),
    ...(desk.requires_hard_stake ? {hard_stake: values.get("hard_stake")} : {}),
  }));
  return form;
}

function debriefForm(ref, send) {
  const form = element("form");
  const outcome = element("select");
  outcome.name = "outcome";
  outcome.required = true;
  for (const [value, label] of [["", "Select outcome"], ["success", "Objective achieved"], ["failure", "Objective failed"]]) {
    const option = element("option", label);
    option.value = value;
    outcome.append(option);
  }
  field(form, "Mission outcome", outcome);
  const report = element("textarea");
  report.name = "debrief";
  report.maxLength = 1200;
  form.append(element("p", "The current Handler and all invited Pilots can read this debrief, including those who declined."));
  field(form, "Shared debrief", report);
  submit(form, "File outcome", send, values => ({
    ...ref, action: "debrief", success: values.get("outcome") === "success", debrief: values.get("debrief"),
  }));
  return popupAction("File debrief",form,"debrief:" + ref.id);
}

function reactionForm(reaction, send) {
  const form = element("form");
  const payload = {
    action: "reaction", id: reaction.id, revision: reaction.revision,
    game_revision: reaction.game_revision,
  };
  if (reaction.kind === "doctor_obsolescence") {
    form.append(element("p", reaction.callsign + " · Planned Obsolescence " + reaction.obsolescence_marked + "/8"));
    submit(form, "File Obsolescence mark", send, () => ({...payload, answer: {confirm: true}}));
  } else {
    form.append(element("h3", reaction.callsign + " · Standards review"));
    for (const standard of reaction.standards) form.append(element("p", standard.label));
    const finding = element("select");
    finding.name = "finding";
    for (const [value, label] of [["no", "Standards were not upheld"], ["yes", "Standards upheld"]]) {
      const option = element("option", label);
      option.value = value;
      option.disabled = value === "yes" && !reaction.ruling_ready;
      finding.append(option);
    }
    const rationale = element("textarea");
    rationale.name = "rationale";
    rationale.required = true;
    rationale.maxLength = 1200;
    field(form, "Finding", finding);
    field(form, "Factual review", rationale);
    submit(form, "File Standards review", send, values => ({
      ...payload, answer: {upheld: values.get("finding") === "yes", rationale: values.get("rationale")},
    }));
  }
  return form;
}

// Reasons come from the same native readiness checks as the action itself.
// Only the Handler gets the detailed blockers. Never turn one into permission.
export function missionBlocker(mission) {
  const action = {offered:"dispatch", active:"debrief", ending:"advance",
    awaiting_consequences:"advance"}[mission.phase];
  if (!action || !mission.actions || mission.actions.includes(action)) return;
  const reason = mission.blocked?.[action];
  if (typeof reason !== "string" || !reason.trim()) return "Status unavailable. Refresh Missions before continuing.";
  if (action === "dispatch" && /every offered player must answer/i.test(reason) && mission.answered < mission.offered) {
    const left = mission.offered - mission.answered;
    return "Dispatch is waiting for " + (left === 1 ? "one invited Pilot" : left + " invited Pilots") +
      " to accept or decline. The Handler can dispatch after every response and eligibility check.";
  }
  if (action === "dispatch" && /requires accepted/i.test(reason) && mission.accepted === 0) {
    return "No Pilot accepted. The Handler can review the offer and cancel it when allowed.";
  }
  const label = action === "dispatch" ? "Dispatch" : action === "debrief" ? "Debrief"
    : mission.phase === "ending" ? "Mission rewards" : "Close debrief";
  const explanation = reason.replace(/^[A-Z][A-Z0-9_]+:\s*/, "");
  return label + " is on hold. " + explanation +
    (/[.!?]$/.test(explanation) ? " " : ". ") +
    "The Handler can continue once the requirement clears.";
}

export function myScenePlay(player) {
  if (player?.stage === "handler") {
    const card = player.handler_choices?.find(item => item.choice?.id);
    if (card) return [card.room, card.receipt ?? card.root, card.choice.id];
  } else {
    for (const record of player?.scene_mail ?? []) {
      if (record.archived_at != null) continue;
      const choice = record.pending?.find(item => item.id && item.owner !== "handler");
      if (choice) return [record.room, record.id, choice.id];
    }
  }
}

export function renderMissions(target, data, {send, respond, responding, checkReplies, openOffDuty, openWork, player, openPlay, openInbox}) {
  target.replaceChildren();
  if (data.desk) {
    if (data.desk.off_duty) {
      target.append(button("Open current Off-Duty", openOffDuty, true));
    } else {
      if (data.desk.can_begin_off_duty) {
        target.append(button("Prepare Off-Duty", control => send({action: "off_duty"}, control), true));
      }
      if (data.desk.can_offer ?? data.desk.pilots.length > 0) {
        target.append(popupAction("New mission offer",offerForm(data.desk,send),"mission-offer"));
      } else if (data.desk.offer_blocker) {
        target.append(element("p", data.desk.offer_blocker));
      }
    }
  }
  if (!data.offers.length) target.append(element("p", data.desk
    ? "No missions yet. Send an offer when the crew is ready."
    : "No missions yet. Your next invitation will appear here."));
  for (const mission of data.offers) {
    const card = element("article");
    card.dataset.missionId = mission.id;
    card.tabIndex = -1;
    const ref = {id: mission.id, revision: mission.revision};
    const heading = element("header", undefined, "stamped-row mission-heading");
    heading.append(element("h3", mission.objective), recordStatus(PHASES[mission.phase] ?? mission.phase, {
      actionable:mission.needs_response,
      detail:mission.needs_response ? "Reply needed" : WAITING[mission.waiting_on],
    }));
    card.append(heading);
    if (mission.introductory) card.append(element("p", "Introductory mission"));
    if (mission.hard_stake) card.append(element("p", mission.hard_stake));
    if (mission.response) {
      card.append(element("p", mission.response === "accept" ? "RESPONSE FILED · Accepted" : "RESPONSE FILED · Declined"));
      if (!data.desk && mission.phase === "offered" && mission.response === "accept") {
        card.append(element("p", mission.waiting_on === "invitees"
          ? "Waiting for the other invited Pilots to answer. The Handler dispatches next."
          : "Waiting for the Handler to dispatch. Your place is still pending.", "record-caption"));
      }
    }
    if (mission.response === "decline") {
      card.append(element("p", "You declined this invitation and are not on the mission."));
    } else if (mission.response === "accept" && mission.phase === "offered") {
      card.append(element("p", "You volunteered. The Handler has not dispatched the mission."));
    }
    if (mission.success !== null) {
      card.append(element("p", mission.success ? "Objective achieved" : "Objective failed"));
    }
    if (mission.debrief) card.append(element("p", mission.debrief));
    if (mission.pending_count) {
      card.append(element("p", "Still to do · " + mission.pending_count));
      for (const followup of mission.followups ?? []) {
        card.append(button(followup.label, () => openWork(followup)));
      }
      if (data.desk && (mission.reactions?.length || mission.followups?.length)) card.append(button("Open assigned work", () => openWork()));
    }
    const actions = element("div", undefined, "actions");
    if (mission.needs_response) {
      card.append(element("p", "The Handler will see your answer. You can reply at the same time as the other Pilots."));
      for (const choice of ["accept", "decline"]) {
        const control = button(choice === "accept" ? "Accept invitation" : "Decline invitation",
          () => respond(mission, choice), choice === "accept");
        control.dataset.missionResponse = mission.id;
        control.disabled = responding(mission.id);
        actions.append(control);
      }
    }
    const blocker = data.desk && missionBlocker(mission);
    if (blocker) card.append(element("p", blocker, "record-caption"));
    const play = myScenePlay(player);
    const playRelevant = data.desk ? /pending scene Play/i.test(blocker || "") :
      mission.response === "accept" && ["offered", "active", "ending", "awaiting_consequences"].includes(mission.phase);
    const ownsWork = mission.reactions?.length || mission.followups?.length;
    if (play && playRelevant && openPlay) {
      card.append(element("p", "Your scene Play needs a response before the Handler can continue.", "record-caption"));
      card.append(button("Open my pending Play", () => openPlay(...play)));
    }
    if (openInbox && (ownsWork || (play && playRelevant))) {
      card.append(button("Review my assignments in Inbox", openInbox));
    }
    if (mission.actions) {
      card.append(element("p", `${mission.answered}/${mission.offered} responses · ${mission.accepted} accepted`));
      if (mission.phase === "offered" && mission.answered < mission.offered) {
        actions.append(button("Check replies", control => checkReplies(control, mission.id)));
      }
      for (const action of mission.actions) {
        if (action === "debrief") {
          card.append(debriefForm(ref, send));
        } else {
          const label = action === "dispatch" ? "Dispatch accepted pilots"
            : action === "cancel" ? "Cancel offer"
            : mission.phase === "ending" ? "Commit mission rewards" : "Close debrief";
          actions.append(button(label, control => send({...ref, action}, control), action !== "cancel"));
        }
      }
      for (const reaction of mission.reactions) {
        const open = popupAction("Review " + reaction.callsign,reactionForm(reaction,send),"mission-reaction:" + reaction.id);
        open.dataset.missionWork = reaction.id;
        card.append(open);
      }
    }
    card.append(actions);
    target.append(card);
  }
}
