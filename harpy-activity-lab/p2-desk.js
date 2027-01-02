/** Private work for the current authenticated Activity scene. */
import {captureFields, closePopup, popupAction, recordStatus, restoreFields} from "/popup-ui.js";
import {aiPilotProfiles} from "/ai-pilot-profiles.js";
import {catalog, renderCreationFields} from "/character-draft-ui.js";
import {renderProjection} from "/character-sheet-ui.js";
import {openAIPilotEnrollment} from "/player-setup.js";
import {discardTextDraft, draftDestination, draftReceipt, draftScope, draftSource} from "/text-drafts.js";

const characterInput = [
  ["goal", "Character goal"], ["hook", "Story hook"], ["spotlight", "Desired spotlight"],
  ["relationships", "Relationships with other characters"],
];

const handlerSheetStatus = {
  awaiting_appointment: "Awaiting appointment",
  unfiled: "Enrollment required",
  draft: "Enrollment in progress",
  active: "Active",
};

function element(tag, text) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  return node;
}

function campaignFacts(rows) {
  const list = element("dl");
  list.className = "campaign-setup-facts";
  for (const [name, value] of rows) {
    const row = element("div");
    row.className = "campaign-setup-fact stamped-row";
    row.append(element("dt", name), element("dd", value));
    list.append(row);
  }
  return list;
}

function missionDirection(parent, job) {
  parent.append(element("h4", job.structure + " · Intensity " + job.intensity + "/10"));
  parent.append(campaignFacts([
    ...(job.only_if ? [["Only if", job.only_if], ["Possible objective", job.objective]] : []),
    ["Foundation priority", job.foundation_priority], ["Opposition", job.opposition],
    ["Hard choice", job.hard_choice], ["What success can secure", job.reward],
    ...(job.completion ? [["Way out", job.way_out], ["Completion", job.completion]] : []),
  ]));
}

function missionRevision(parent, review) {
  const arc = review.decision.arc_revision;
  if (!arc) return;
  const panel = element("section");
  panel.append(element("h4", "Private arc revision · " + (review.fronts?.[arc.front] ?? arc.front)),
    element("p", "Planning advice only. The Handler reviews a separate briefing before any offer."));
  const rhythm = review.rhythm;
  if (rhythm) {
    const high = rhythm.high_strain?.join(", ") || (rhythm.high_strain ? "none" : "unknown");
    panel.append(element("p", "At drafting · High Strain " + high
      + " · Suggested Off-Duty " + rhythm.quiet_beat + "/10 and next mission "
      + rhythm.next_mission + "/10. Follow the outcome if it changes the pace."));
  }
  panel.append(campaignFacts([
    ["What changed", arc.changed], ["Keep", arc.preserve], ["Drop", arc.drop],
    ["Off-Duty · " + arc.quiet_intensity + "/10", arc.off_duty_question],
  ]));
  if (arc.next_job) missionDirection(panel, arc.next_job);
  else panel.append(element("p", "Leave the next mission open."));
  panel.append(element("p", "If declined · " + arc.if_declined));
  const sources = element("details");
  sources.append(element("summary", "Evidence for this revision"));
  for (const id of arc.evidence) sources.append(element("p", review.evidence?.[id] ?? id));
  panel.append(sources);
  parent.append(panel);
}

function worksheetPilot(pilot, ai = false) {
  const row = element("li");
  const callsign = pilot.callsign || pilot.discord_name || "Unregistered pilot";
  const label = element("span", callsign);
  if (!pilot.callsign && pilot.discord_name) {
    const source = element("small", "Discord name");
    source.className = "worksheet-identity";
    label.append(source);
  } else if (ai && pilot.concept) {
    label.append(element("small", pilot.concept));
  }
  const filing = recordStatus(ai ? "AI pilot" : pilot.answers ? "Filed" : "Pending", {stamp:true});
  let entry;
  if (pilot.answers) {
    const record = element("article");
    const answers = element("dl");
    answers.className = "worksheet-answers";
    for (const [key, label] of [...characterInput, ["portrayal", "Portrayal notes"]]) {
      const value = pilot.answers[key];
      if (key === "portrayal" && !value?.trim()) continue;
      answers.append(element("dt", label), element("dd", value?.trim() ? value : "No answer filed"));
    }
    record.append(
      element("p", pilot.girl + " / " + pilot.frame),
      element("p", pilot.kind === "active" ? "Active character sheet" : "Saved character review"),
      answers,
    );
    entry = popupAction(callsign + " · Session Zero", record, "worksheet-pilot:" + pilot.id);
    entry.setAttribute("aria-label", "View " + callsign + "’s filed answers");
    const arrow = element("span", "›");
    arrow.setAttribute("aria-hidden", "true");
    entry.replaceChildren(label, filing, arrow);
  } else {
    entry = element("div");
    entry.append(label, filing);
  }
  entry.className = "worksheet-pilot";
  row.append(entry);
  return row;
}

function field(label, value) {
  const row = element("label", label);
  const input = element("input");
  input.required = true;
  input.value = value ?? "";
  row.append(input);
  return [row, input];
}

function textArea(panel, label, value, maxLength, required = true) {
  const row = element("label", label);
  const text = element("textarea");
  text.value = value ?? "";
  text.maxLength = maxLength;
  text.required = required;
  row.append(text);
  panel.append(row);
  return text;
}

function choiceField(label, choices, value) {
  const row = element("label", label);
  const control = element("select");
  control.setAttribute("aria-label", label);
  for (const [id, name] of [["", "Choose…"], ...choices]) {
    const option = element("option", name);
    option.value = id;
    control.append(option);
  }
  control.value = value ?? "";
  row.append(control);
  return [row, control];
}

function sheetVoiceOption(parent, current) {
  const label = element("label");
  label.className = "field ai-pilot-lock";
  const input = element("input");
  input.type = "checkbox";
  input.checked = current.voice_mode === "sheet-v1";
  label.append(input, document.createTextNode("Use individual voice from this portrayal"));
  parent.append(label, element("p",
    "Keep the written voice and traits. Use consistent phrasing cues without a generated rewrite. " +
    "Describe rhythm, everyday words and how this Pilot asks a friend for help."));
  return input;
}

function startingKit(generator, girl, frame, variant) {
  const girlKit = generator.girl_kits?.[girl]?.[variant];
  const frameKit = generator.frame_kits?.[frame]?.[variant];
  return {...structuredClone(girlKit), ...structuredClone(frameKit),
    girl_playbook:girl, frame_playbook:frame};
}

function editAIPilot(panel, generator, controllers, draft, editing, registered, onFile, shared = false) {
  const dialog = document.getElementById("ai-pilot-enrollment");
  const fields = document.getElementById("ai-pilot-enrollment-fields");
  const feedback = document.getElementById("ai-pilot-enrollment-feedback");
  const form = draftScope(element("form"),"ai-pilot-plan",draft.id ?? (editing ? draft.callsign : "new"));
  form.className = "terminal-form";
  const current = draft.portrayal ?? {};
  const [girlLabel, girl] = choiceField("Girl playbook",
    Object.entries(generator.girl_types ?? {}), current.girl_playbook);
  const [frameLabel, frame] = choiceField("Frame playbook",
    Object.entries(generator.frame_types ?? {}), current.frame_playbook);
  girl.disabled = frame.disabled = registered;
  girlLabel.className = frameLabel.className = "field";
  const pairing = element("div");
  pairing.className = "ai-pilot-pair";
  pairing.append(girlLabel, frameLabel);
  const [presetLabel, preset] = choiceField("Starting profile", []);
  presetLabel.className = "field";
  const load = element("button", "Load profile");
  load.type = "button";
  const picker = element("div");
  picker.className = "ai-pilot-profile-picker";
  picker.append(presetLabel, load);
  const note = element("p");
  note.className = "ai-pilot-profile-status";
  note.setAttribute("role", "status");
  const profiles = () => aiPilotProfiles(girl.value, frame.value);
  let creation = draft.creation ? structuredClone(draft.creation) : undefined;
  const kitMatchesPair = () => creation?.girl_playbook === girl.value && creation?.frame_playbook === frame.value;
  function refreshProfiles(selected) {
    const choices = profiles();
    preset.replaceChildren(new Option("Choose…", ""),
      ...choices.map(({portrayal}, i) => new Option(portrayal.archetype, String(i))),
      new Option("Custom · Blank profile", "custom"));
    const match = choices.findIndex(({portrayal}) => portrayal.archetype === selected);
    preset.value = match < 0 ? "" : String(match);
    load.disabled = !preset.value;
    note.textContent = choices.length ? "" : "Choose a Girl and Frame to see their presets.";
  }
  for (const select of [girl, frame]) select.addEventListener("change", () => {
    refreshProfiles();
    reroll.disabled = !profiles().length;
    drawKit();
  });
  preset.addEventListener("change", () => {
    load.disabled = !preset.value;
    note.textContent = preset.value ? "Load the profile to replace the current fields." : "";
  });

  const dossier = element("section");
  const kit = element("section");
  const portrayal = element("section");
  const tabs = element("nav");
  tabs.className = "enrollment-steps";
  tabs.setAttribute("aria-label", "AI Pilot enrollment sections");
  const sections = [["Dossier", dossier], ["Starting kit", kit], ["Portrayal", portrayal]].map(([name, page]) => {
    page.className = "ai-pilot-fields";
    page.id = "ai-pilot-page-" + name.toLowerCase().replace(" ", "-");
    const tab = element("button", name);
    tab.type = "button";
    tab.setAttribute("aria-controls", page.id);
    tab.addEventListener("click", () => openSection(page));
    tabs.append(tab);
    return {page, tab};
  });
  function openSection(active) {
    for (const {page, tab} of sections) {
      page.hidden = page !== active;
      if (page === active) tab.setAttribute("aria-current", "step");
      else tab.removeAttribute("aria-current");
    }
  }

  function drawKit() {
    kit.replaceChildren();
    if (registered) {
      kit.append(element("p", "Use the AI Pilot’s personnel file to review its filed kit."));
      return;
    }
    if (!girl.value || !frame.value) {
      kit.append(element("p", "Choose a Girl and a Frame before editing their kit."));
      return;
    }
    if (creation && !kitMatchesPair()) {
      kit.append(element("p", "Load a preset or Custom for the selected Girl and Frame to replace the previous kit."));
      return;
    }
    creation ??= startingKit(generator, girl.value, frame.value, "custom");
    const update = (key, value) => { creation[key] = value; };
    if (girl.value === "BONDED") kit.append(element("p", "Pair Asset choices are filed during enrollment."));
    draftScope(kit,"starting-kit",girl.value,frame.value);
    renderCreationFields(kit, kit, girl.value, frame.value, creation, update, () => {}, drawKit, {includePair:false});
  }

  const edits = {};
  function inputRow(container, key, label, value, limit, {singleLine = false, lockable = false} = {}) {
    const row = element("div");
    row.className = "ai-pilot-form-field";
    const heading = element("div");
    heading.className = "ai-pilot-field-heading";
    const title = element("label", label);
    title.className = "field";
    const input = element(singleLine ? "input" : "textarea");
    input.dataset.draftField = key;
    input.id = title.htmlFor = "ai-pilot-field-" + key;
    input.value = value ?? "";
    input.maxLength = limit;
    if (!singleLine) input.rows = 3;
    heading.append(title);
    let lock;
    if (lockable) {
      const keep = element("label");
      keep.className = "field ai-pilot-lock";
      lock = element("input");
      lock.type = "checkbox";
      lock.setAttribute("aria-label", "Keep " + label.toLowerCase() + " on reroll");
      keep.append(lock, "Keep");
      heading.append(keep);
    }
    row.append(heading, input);
    container.append(row);
    return {input, lock};
  }
  const callsignPair = element("div");
  callsignPair.className = "ai-pilot-pair";
  const {input:callsign} = inputRow(callsignPair, "callsign", "Callsign", draft.callsign, 32, {singleLine:true});
  callsign.readOnly = registered;
  callsign.required = true;
  edits.vibe = inputRow(callsignPair, "vibe", "Vibe", current.vibe, 60, {singleLine:true, lockable:true});
  dossier.append(callsignPair);
  const [controllerLabel, controller] = choiceField("AI Pilot controller", controllers, draft.controller_id);
  controllerLabel.className = "field";
  controller.options[0].textContent = "Use Facilitator";
  if (shared) {
    dossier.append(element("p", "The facilitator reviews the campaign plan before this pilot can enter play."));
  } else {
    dossier.append(controllerLabel, element("p",
      "AI Pilots make their own Bond choices once their portrayal is filed and AI is enabled."),
      element("p", "AI Pilots reply by default once the host connects a provider, the campaign approves replies and everyone in the scene agrees. A human controller keeps the turn."));
  }
  const {input:concept} = inputRow(dossier, "concept", "Background", draft.concept, 400);
  const voicePair = element("div");
  voicePair.className = "ai-pilot-pair";
  edits.initiative = inputRow(voicePair, "initiative", "When it steps in", current.initiative, 400);
  edits.voice = inputRow(voicePair, "voice", "Voice", current.voice, 1000, {lockable:true});
  dossier.append(voicePair);
  const sheetVoice = sheetVoiceOption(dossier, current);
  const reroll = element("button", "Reroll unlocked traits");
  reroll.type = "button";
  const tools = element("div");
  tools.className = "ai-pilot-reroll";
  const rerollNote = element("p", "Keep selected traits when rerolling.");
  rerollNote.className = "ai-pilot-profile-status";
  tools.append(rerollNote, reroll);
  portrayal.append(tools);
  edits.archetype = inputRow(portrayal, "archetype", "Archetype", current.archetype, 60, {singleLine:true});
  const traits = element("div");
  traits.className = "ai-pilot-pair";
  for (const [key, label, limit] of [
    ["approach", "Typical first move", 1000], ["pressure", "Under pressure", 500],
    ["repair", "After a mistake", 400], ["value", "What it values", 500],
    ["fear", "What it fears", 500], ["contradiction", "Contradiction", 500], ["goal", "Personal goal", 400],
  ]) edits[key] = inputRow(traits, key, label, current[key], limit, {lockable:true});
  portrayal.append(traits);
  load.addEventListener("click", () => {
    const profile = profiles()[preset.value];
    if (!profile && !registered) {
      discardTextDraft(callsign);
      callsign.value = "";
    }
    discardTextDraft(concept);
    concept.value = profile?.concept ?? "";
    for (const [key, {input, lock}] of Object.entries(edits)) {
      discardTextDraft(input);
      input.value = profile?.portrayal[key] ?? "";
      if (lock) lock.checked = false;
    }
    if (!registered && girl.value && frame.value) {
      creation = startingKit(generator, girl.value, frame.value, preset.value);
      drawKit();
    }
    note.textContent = profile ? profile.portrayal.archetype + " loaded" : "Custom draft opened";
    feedback.textContent = "";
  });
  reroll.addEventListener("click", () => {
    const pool = profiles();
    for (const [key, {input, lock}] of Object.entries(edits)) {
      if (!lock || lock.checked) continue;
      const alternatives = [...new Set(pool.map(({portrayal}) => portrayal[key]))]
        .filter(value => input.value !== value);
      if (alternatives.length) {
        discardTextDraft(input);
        input.value = pickPilotOption(alternatives);
      }
    }
    note.textContent = "Unlocked traits rerolled.";
  });
  const file = element("button", shared ? "File AI Pilot draft"
    : editing ? "Update campaign plan draft" : "Add to campaign plan");
  file.type = "submit";
  file.className = "primary";
  let intent;
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (file.disabled) return;
    if (!panel.isConnected) {
      feedback.textContent = "Campaign Setup changed. Reopen the pilot draft to continue.";
      return;
    }
    const name = callsign.value.trim();
    if (!name) {
      openSection(dossier);
      feedback.textContent = "Enter the Pilot’s callsign.";
      callsign.focus();
      return;
    }
    if (!registered && (!girl.value || !frame.value || (creation && !kitMatchesPair()))) {
      feedback.textContent = "Choose a Girl and Frame, then load a kit for that pairing.";
      (!girl.value ? girl : !frame.value ? frame : preset).focus();
      return;
    }
    const traits = {
      girl_playbook: girl.value, frame_playbook: frame.value,
      ...(sheetVoice.checked ? {voice_mode:"sheet-v1"} : {}),
      ...Object.fromEntries(Object.entries(edits).map(([key, {input}]) => [key, input.value.trim()])),
    };
    const record = {callsign:name, concept:concept.value,
      ...(Object.values(traits).some(Boolean) ? {portrayal:traits} : {}),
      ...(creation ? {creation} : {}),
      ...(!shared && controller.value ? {controller_id:controller.value} : {}),
    };
    const body = JSON.stringify(record);
    if (intent?.body !== body) intent = {body, key:crypto.randomUUID()};
    file.disabled = true;
    try {
      const filed = await onFile(record, intent.key);
      if (!dialog.open || form.parentElement !== fields) return;
      if (!filed) {
        openSection(dossier);
        feedback.textContent = "Choose a callsign that isn’t already in the AI Pilot list.";
        callsign.focus();
        return;
      }
      dialog.close();
    } catch (error) {
      if (dialog.open && form.parentElement === fields) feedback.textContent = error.message;
    } finally {
      file.disabled = false;
    }
  });
  form.addEventListener("invalid", event => {
    if (event.target === callsign) {
      openSection(dossier);
      feedback.textContent = "Enter the Pilot’s callsign.";
    }
  }, true);
  form.addEventListener("input", () => { feedback.textContent = ""; });
  form.append(pairing, picker, note, tabs, dossier, kit, portrayal, file);
  fields.replaceChildren(form);
  feedback.textContent = "";
  document.getElementById("ai-pilot-enrollment-state").textContent = editing ? "Editing draft" : "Draft";
  refreshProfiles(current.archetype);
  drawKit();
  reroll.disabled = !profiles().length;
  openSection(dossier);
  dialog.addEventListener("close", () => {
    if (!dialog.open && form.parentElement === fields) {
      fields.replaceChildren();
      feedback.textContent = "";
    }
  }, {once:true});
  dialog.showModal();
}

function pickPilotOption(options) {
  return options[Math.floor(Math.random() * options.length)];
}

function plannedPilotSheet(pilot) {
  const {creation, portrayal} = pilot;
  const girl = portrayal?.girl_playbook;
  const frame = portrayal?.frame_playbook;
  const assets = [
    ...(creation?.girl_assets ?? []).map(asset => ({...asset, family:"girl", void:asset.name === creation.void_asset})),
    ...(creation?.pair_asset_descriptions ?? []).map(asset => ({...asset, family:"girl"})),
    ...(creation?.frame_assets ?? []).map(asset => ({...asset, family:"frame"})),
  ];
  return renderProjection({audience:creation ? "owner" : "public", sheet:{
    state:"draft_rules_unverified", callsign:pilot.callsign, girl_playbook:girl, frame_playbook:frame,
    appearance:creation?.girl_appearance, frame_name:creation?.frame_name,
    frame_appearance:creation?.frame_appearance, assets, starting_setup:creation,
    identities:creation ? catalog.playbooks[girl]?.identities : [],
  }}, false, {embedded:true});
}

function aiPilotDossierRow(pilot, state, {readSheet, openEnrollment, register, edit, remove, removeFiled}) {
  const file = state.ai_enrollment?.pilots.find(record => record.callsign === pilot.callsign);
  const filedPlan = state.seats?.ai_pilots.find(seat => seat === pilot);
  const stage = file?.active ? "Active sheet" : file?.registered ? "Enrollment pending" : "Planned";
  const key = "ai-pilot-dossier:" + state.campaign_id + ":" + (file?.id ?? pilot.callsign);
  const content = element("section");
  const terminal = element("div");
  terminal.className = "terminal-line";
  const stamp = element("span", stage);
  stamp.className = "terminal-state";
  terminal.append(element("span", "Foundation / AI Pilot dossier"), stamp);
  const commands = element("div");
  commands.className = "actions";
  const feedback = element("p");
  feedback.className = "terminal-feedback";
  feedback.setAttribute("role", "status");
  const sheet = element("div");
  if (!file?.registered) sheet.append(plannedPilotSheet(pilot));
  content.append(terminal, commands, feedback, sheet);

  if (state.ai_enrollment?.can_control && file && !file.active) {
    if (file.registered) {
      for (const [label, step] of [["Open enrollment", undefined], ["Set starting Bonds", "bond"]]) {
        const control = deskButton(feedback, label, async () => {
          await openEnrollment(file, step);
          closePopup(key);
        });
        control.setAttribute("aria-haspopup", "dialog");
        commands.append(control);
      }
    } else if (file.playbooks_filed && filedPlan) {
      commands.append(deskButton(feedback, "Register pilot", async command => {
        await register(file, command);
        closePopup(key);
      }));
    } else content.append(element("p", filedPlan ? "File a Girl and Frame to register this pilot."
      : "Save the campaign plan before registering this pilot."));
  } else if (file && !file.registered && !state.plan_approved) {
    content.append(element("p", "The facilitator can register this pilot after approving the campaign plan."));
  }
  if (edit) {
    const control = deskButton(feedback, "Edit plan draft", () => {
      closePopup(key);
      edit();
    });
    control.setAttribute("aria-haspopup", "dialog");
    commands.append(control);
  }
  if (file?.removal) {
    const removalKey = key + ":remove:" + state.revision + ":" + file.removal;
    const confirmation = element("section");
    confirmation.append(element("p", file.active
      ? "Remove " + pilot.callsign + " from the Cadre and archive its sheet."
      : "Remove " + pilot.callsign + " from the AI Pilot roster."));
    const [label, callsign] = field("Type " + pilot.callsign + " to confirm");
    callsign.required = true;
    callsign.autocomplete = "off";
    const result = element("p");
    result.setAttribute("role", "status");
    const confirm = deskButton(result, "Confirm removal", async command => {
      callsign.setCustomValidity(callsign.value.trim() === pilot.callsign
        ? "" : "Enter the current callsign exactly.");
      if (!callsign.reportValidity()) return;
      await removeFiled(file, callsign.value.trim(), command);
      closePopup(removalKey);
    }, () => callsign.value);
    callsign.addEventListener("input", () => callsign.setCustomValidity(""));
    confirmation.append(label, confirm, result);
    const trigger = popupAction("Remove AI Pilot", confirmation, removalKey, {compact:true});
    trigger.addEventListener("click", () => { callsign.value = ""; });
    commands.append(trigger);
  } else if (remove) commands.append(deskButton(feedback, "Remove from plan draft", () => {
    closePopup(key);
    remove();
  }));

  const portrayal = pilot.portrayal ?? {};
  const traits = [
    ["Controller", state.status_names?.[pilot.controller_id] ?? state.member_names?.[pilot.controller_id]],
    ["Archetype", portrayal.archetype], ["Vibe", portrayal.vibe], ["Voice", portrayal.voice],
    ["Individual voice", portrayal.voice_mode === "sheet-v1" ? "From approved portrayal" : ""],
    ["First move", portrayal.approach], ["When they step in", portrayal.initiative],
    ["Under pressure", portrayal.pressure], ["After a mistake", portrayal.repair],
    ["Values", portrayal.value], ["Fears", portrayal.fear],
    ["Contradiction", portrayal.contradiction], ["Personal goal", portrayal.goal],
  ].filter(([, value]) => value);
  if (pilot.concept || traits.length) {
    const profile = element("section");
    profile.append(element("h3", "Portrayal"));
    if (pilot.concept) profile.append(element("p", pilot.concept));
    if (traits.length) profile.append(campaignFacts(traits));
    content.append(profile);
  }
  const trigger = popupAction(pilot.callsign, content, key);
  if (file?.registered) {
    let visit = 0;
    trigger.addEventListener("click", async () => {
      const request = ++visit;
      sheet.replaceChildren();
      feedback.textContent = "Retrieving pilot sheet…";
      try {
        const projection = await readSheet(file.id);
        if (request !== visit || !content.isConnected) return;
        sheet.append(renderProjection(projection, false, {embedded:true}));
        feedback.textContent = "";
      } catch (error) {
        if (request === visit && content.isConnected) feedback.textContent = error.message;
      }
    });
  }
  const row = element("li");
  row.className = "facilitator-entry stamped-row";
  row.append(trigger, recordStatus(stage, {stamp:true, detail:"AI Pilot"}));
  return row;
}

function mountAIPilotRoster(panel, state, pilotName, renderDossier, {manage, fileDraft}) {
  const pilots = [...(state.seats?.ai_pilots ?? [])];
  const generator = state.pilot_generator ?? {};
  const girlTypes = generator.girl_types ?? {};
  const frameTypes = generator.frame_types ?? {};
  const registered = new Set((state.ai_enrollment?.pilots ?? [])
    .filter(pilot => pilot.registered).map(pilot => pilot.callsign));
  const controllers = state.members.map(id => [id, pilotName(id)]);
  const roster = element("section");
  roster.className = "ai-pilot-roster";
  const list = element("ol");
  list.setAttribute("aria-label", "AI Pilot dossiers");
  const actions = element("div");
  actions.className = "actions";
  const add = element("button", "Add AI Pilot");
  const generate = element("button", "Generate AI Pilot");
  for (const button of [add, generate]) {
    button.type = "button";
    button.setAttribute("aria-haspopup", "dialog");
  }
  function open(index, draft) {
    editAIPilot(panel, generator, controllers, draft, manage && index < pilots.length,
      registered.has(draft.callsign), fileDraft ?? (record => {
        if (pilots.some((pilot, i) => i !== index && pilot.callsign.toLowerCase() === record.callsign.toLowerCase())) {
          return false;
        }
        pilots[index] = record;
        render();
        return true;
      }), Boolean(fileDraft));
  }
  function render() {
    list.replaceChildren(...pilots.map((pilot, i) => {
      return renderDossier(pilot, manage ? {
        edit:() => open(i, pilot),
        remove:registered.has(pilot.callsign) ? undefined : () => {
          pilots.splice(i, 1);
          render();
          add.focus();
        },
      } : {});
    }));
    list.hidden = !pilots.length;
    add.disabled = generate.disabled = pilots.length >= state.limit;
  }
  add.addEventListener("click", () => open(pilots.length, {}));
  generate.addEventListener("click", () => {
    const girl = pickPilotOption(Object.keys(girlTypes)), frame = pickPilotOption(Object.keys(frameTypes));
    const profiles = aiPilotProfiles(girl, frame);
    const used = new Set(pilots.map(pilot => pilot.callsign.toLowerCase()));
    const available = (generator.callsigns ?? []).filter(name => !used.has(name.toLowerCase()));
    let number = 1;
    while (used.has("pilot " + number)) number += 1;
    const callsign = pickPilotOption(available) ?? "Pilot " + number;
    const profile = pickPilotOption(profiles);
    open(pilots.length, {...profile, callsign, creation:startingKit(generator, girl, frame, profiles.indexOf(profile))});
  });
  actions.append(add);
  if (Object.keys(girlTypes).length && Object.keys(frameTypes).length) actions.append(generate);
  roster.append(element("h4", "AI Pilot dossiers"), list);
  if (manage || fileDraft) roster.append(actions);
  panel.append(roster);
  render();
  return () => pilots;
}

function setupSection(parent, title, id) {
  const section = element("section");
  section.className = "campaign-setup-section";
  section.id = id;
  section.append(element("h3", title));
  parent.append(section);
  return section;
}

function setupChoices(name, title, choices, selected, required = true) {
  const group = element("fieldset");
  group.className = "campaign-setup-choices";
  group.append(element("legend", title));
  const options = element("div");
  for (const [value, label] of choices) {
    const row = element("label");
    const input = element("input");
    input.type = "radio";
    input.name = name;
    input.value = value;
    input.checked = value === selected;
    input.required = required;
    row.append(input, element("span", label));
    options.append(row);
  }
  group.append(options);
  return group;
}

function startingScenarioFacts(info) {
  if (!info?.label) return [];
  const facts = [["Starting scenario", info.label + (info.filed ? " · Filed" : "")]];
  if (info.levels) {
    const titles = value => value[0].toUpperCase() + value.slice(1);
    const levels = Object.entries(info.levels).map(([track, severity]) =>
      titles(track) + " " + titles(severity));
    facts.push(["Opening Strain", levels.join(" · ")]);
  }
  return facts;
}

function startingScenarioForm(panel, state) {
  const {scenarios, tracks} = state.starting_scenario_options;
  const saved = state.starting_scenario.selection;
  const sizes = ["All Low", "1 High", "2 High", "All High"];
  const options = setupChoices("setup-starting-scenario", "Starting scenario",
    Object.entries(scenarios).map(([id, rule]) => [id, rule.label + " · " + sizes[rule.high_count]]),
    saved?.scenario, false);
  const selected = () => options.querySelector("input:checked")?.value ?? "";
  const explanation = element("p");
  const opening = element("fieldset");
  opening.className = "campaign-setup-choices";
  const inputs = element("div");
  const instruction = element("p");
  const checkboxes = Object.entries(tracks).map(([id, name]) => {
    const row = element("label");
    const input = element("input");
    input.type = "checkbox";
    input.value = id;
    input.setAttribute("aria-label", name);
    const level = recordStatus("Low", {stamp:true});
    row.append(input, element("span", name), level);
    inputs.append(row);
    return {input, level};
  });
  opening.append(element("legend", "Opening Strain"), instruction, inputs);
  panel.append(options, explanation, opening);

  const high = () => checkboxes.filter(({input}) => input.checked).map(({input}) => input.value);
  function renderTracks() {
    const rule = scenarios[selected()];
    opening.hidden = !rule;
    explanation.hidden = !rule;
    if (!rule) {
      for (const {input} of checkboxes) input.disabled = true;
      return;
    }
    const count = high().length;
    const fixed = rule.high_count === 0 || rule.high_count === checkboxes.length;
    instruction.hidden = fixed;
    const prompt = "Choose " + rule.high_count + (rule.high_count === 1 ? " High table." : " High tables.");
    instruction.textContent = prompt;
    explanation.textContent = rule.description;
    for (const {input, level} of checkboxes) {
      input.disabled = fixed || (!input.checked && count >= rule.high_count);
      level.textContent = input.checked ? "High" : "Low";
    }
    checkboxes[0].input.setCustomValidity(count === rule.high_count ? "" : prompt);
  }
  function loadTracks(previous = []) {
    const allHigh = scenarios[selected()]?.high_count === checkboxes.length;
    for (const {input} of checkboxes) input.checked = allHigh || previous.includes(input.value);
    renderTracks();
  }
  options.addEventListener("change", () => loadTracks());
  opening.addEventListener("change", renderTracks);
  loadTracks(saved?.high);
  return () => selected() ? {starting_scenario:{scenario:selected(), high:high()}} : {};
}

export function openSheetPortrayal({activityFetch, scene, kind, actorToken}) {
  const root = scene ? "/api/director/" + encodeURIComponent(scene) + "/" : "/api/campaign-opening/";
  const dialog = element("dialog");
  dialog.className = "activity-dialog terminal-dialog";
  const body = element("section");
  const status = element("p");
  status.setAttribute("role", "status");
  const heading = kind === "alternate" ? "Character sheets" : "Character portrayal";
  dialog.setAttribute("aria-label", heading);
  const close = element("button", "Close");
  close.type = "button";
  close.addEventListener("click", () => dialog.close());
  dialog.append(element("h2", heading), close, status, body);
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
  const active = new AbortController();
  dialog.addEventListener("close", () => active.abort());
  let token = actorToken;
  const traits = [
    ["archetype", "Archetype", 60], ["vibe", "Vibe", 60], ["voice", "How they speak", 1000],
    ["approach", "What they do first", 1000], ["pressure", "Under pressure", 500],
    ["repair", "After a mistake", 400], ["value", "What they value", 500],
    ["fear", "What they fear", 500], ["contradiction", "Contradiction", 500],
    ["goal", "Personal goal", 400], ["initiative", "When they step in", 400],
  ];
  const handlerLabels = {
    voice:"Voice", priority:"What they protect first", intervention:"When they step in or wait",
    repair:"How they repair trust", concern:"Current concern", promise:"Current promise",
    obligation:"Obligation",
  };
  const memoryLabels = {
    experiences:"Experience", promises:"Promise", relationships:"View of someone",
    pressures:"Personal pressure", obligations:"Obligation", beliefs:"Belief", terms:"Relationship term",
  };
  const continuityLabels = {
    intention:"Intention", commitment:"Commitment", relationship:"View of someone",
  };
  const pressureLabels = {open:"Open", deferred:"Set aside", resolved:"Resolved", withdrawn:"Withdrawn"};

  async function request(route, data, key) {
    const response = await activityFetch(root + route, {
      signal: active.signal,
      ...(data ? {method:"POST", headers:{"Content-Type":"application/json", "Idempotency-Key":key},
        body:JSON.stringify(data)} : {}),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "The current portrayal is unavailable.");
    return result;
  }

  function action(parent, label, run, intent = () => "") {
    const button = element("button", label);
    button.type = "button";
    let key = crypto.randomUUID();
    let previous;
    button.addEventListener("click", async () => {
      const current = intent();
      if (current !== previous) key = crypto.randomUUID();
      previous = current;
      button.disabled = true;
      status.textContent = "";
      try {
        await run(key);
        key = crypto.randomUUID();
      } catch (error) {
        if (!active.signal.aborted) status.textContent = error.message;
      } finally {
        button.disabled = false;
      }
    });
    parent.append(button);
    return button;
  }

  function area(parent, name, value, maxLength) {
    const label = element("label", name);
    const input = element("textarea");
    input.rows = 2;
    input.maxLength = maxLength;
    input.value = value ?? "";
    label.append(input);
    parent.append(label);
    return input;
  }

  function details(parent, name) {
    const panel = element("details");
    panel.append(element("summary", name));
    parent.append(panel);
    return panel;
  }

  function writeConfirm(parent, sheet, id, label, openPreview = false) {
    return action(parent, label, async key => {
      await request("portrayal-confirm", {actor:sheet.actor, id}, key);
      await load(openPreview);
      status.textContent = "Approved and saved.";
    });
  }

  function editPortrayal(parent, sheet, catalogs) {
    const pending = sheet.pending?.kind === "portrayal" && !sheet.pending.stale
      ? sheet.pending : null;
    const values = pending?.portrayal ?? sheet.portrayal ?? {};
    const main = element("div");
    parent.append(main);
    const labels = {};
    if (sheet.actor.kind === "npc") {
      for (const [key, label, options] of [
        ["girl_playbook", "Girl playbook for portrayal", catalogs.girl_types],
        ["frame_playbook", "Frame for portrayal", catalogs.frame_types],
      ]) {
        const [field, select] = choiceField(label, Object.entries(options ?? {}), values[key]);
        labels[key] = select;
        main.append(field);
      }
    }
    const extra = details(parent, "Identity and motivations");
    const sheetVoice = kind === "pilot" || values.voice_mode === "sheet-v1"
      ? sheetVoiceOption(main, values) : null;
    const featured = new Set(["voice", "approach", "pressure", "repair"]);
    const inputs = traits.map(([key, label, limit]) => [
      key, area(featured.has(key) ? main : extra, label, values[key], limit),
    ]);
    const save = () => ({
      actor:sheet.actor, version:sheet.version,
      portrayal:{
        ...Object.fromEntries([...inputs, ...Object.entries(labels)]
          .map(([key, input]) => [key, input.value.trim()])),
        ...(sheet.actor.kind === "pilot" && values.girl_playbook ? {girl_playbook:values.girl_playbook} : {}),
        ...(sheet.actor.kind === "pilot" && values.frame_playbook ? {frame_playbook:values.frame_playbook} : {}),
        ...(sheetVoice?.checked ? {voice_mode:"sheet-v1"} : {}),
      },
    });
    action(parent, "Save portrayal draft", async key => {
      await request("portrayal-draft", save(), key);
      await load();
      status.textContent = "Draft saved for your approval.";
    }, () => JSON.stringify(save()));
    if (pending) {
      const approve = writeConfirm(parent, sheet, pending.id, "Approve saved portrayal");
      sheetVoice?.addEventListener("change", () => { approve.disabled = true; });
      for (const [, input] of inputs) input.addEventListener("input", () => { approve.disabled = true; });
      for (const select of Object.values(labels)) select.addEventListener("change", () => { approve.disabled = true; });
    }
  }

  const setupLabels = [
    ["drive", "What they want right now", 500],
    ["fear", "What they are afraid of losing", 500],
    ["contradiction", "Where their duty and instincts pull apart", 500],
    ["default_approach", "What they try first", 500],
    ["resources", "People, access or tools they can lean on (one per line)", 1600],
    ["limits", "What they will refuse or protect (one per line)", 1600],
    ["voice_at_ease", "Voice in routine conversation", 500],
    ["voice_under_pressure", "Voice when challenged", 500],
    ["voice_on_repair", "Voice when repairing trust", 500],
  ];

  function editCharacterSetup(parent, sheet, view) {
    const panel = details(parent, kind === "alternate" ? "Character direction" : "Session Zero · Character direction");
    const pending = sheet.pending?.kind === "character_setup" && !sheet.pending.stale
      ? sheet.pending : null;
    const values = pending?.character_setup ?? sheet.character_setup ?? {};
    panel.open = !!pending || !sheet.character_setup;
    const inputs = setupLabels.map(([key, label, length]) => {
      const value = values[key];
      return [key, area(panel, label, Array.isArray(value) ? value.join("\n") : value, length)];
    });
    let speech;
    let recovered;
    if (sheet.native_record?.core && view.recovered_profiles?.length) {
      const profiles = view.recovered_profiles;
      const [caption, select] = choiceField("Recovered Harpy profile",
        profiles.map(item => [item.id, item.label]), values.recovered_profile ?? sheet.native_record.profile);
      select.remove(0);
      recovered = select;
      panel.prepend(caption);
      recovered.addEventListener("change", () => {
        const direction = profiles.find(item => item.id === recovered.value)?.direction;
        if (!direction) return;
        for (const [key, input] of inputs) {
          const value = direction[key];
          discardTextDraft(input);
          input.value = Array.isArray(value) ? value.join("\n") : value ?? "";
        }
      });
    }
    if (sheet.actor.kind === "gorgon") {
      const caption = element("label", "Allow spoken replies for this Gorgon");
      speech = element("input");
      speech.type = "checkbox";
      speech.checked = values.gorgon_speech === true;
      caption.prepend(speech);
      panel.append(caption);
    }
    const save = () => ({
      actor: sheet.actor, version: sheet.version,
      character_setup: {
        ...Object.fromEntries(inputs.map(([key, input]) => [
          key, ["resources", "limits"].includes(key)
            ? input.value.split("\n").map(line => line.trim()).filter(Boolean)
            : input.value.trim(),
        ])),
        ...(speech ? {gorgon_speech: speech.checked} : {}),
        ...(recovered ? {recovered_profile: recovered.value} : {}),
      },
    });
    action(panel, "File direction for review", async key => {
      await request("portrayal-draft", save(), key);
      await load();
      status.textContent = "Awaiting controller approval.";
    }, () => JSON.stringify(save()));
    if (pending) {
      const approve = writeConfirm(panel, sheet, pending.id, "Approve character direction");
      for (const [, input] of inputs) input.addEventListener("input", () => { approve.disabled = true; });
      speech?.addEventListener("change", () => { approve.disabled = true; });
      recovered?.addEventListener("change", () => { approve.disabled = true; });
    }
  }

  function approvedProfile(parent, preview) {
    const profile = preview.profile;
    if (profile?.pilot_portrayal) {
      for (const [key, label] of [["girl_playbook", "Girl playbook"], ["frame_playbook", "Frame"]]) {
        if (profile.pilot_portrayal[key]) parent.append(element("p", label + " · " + profile.pilot_portrayal[key]));
      }
      for (const [key, label] of traits) {
        if (profile.pilot_portrayal[key]) parent.append(element("p", label + " · " + profile.pilot_portrayal[key]));
      }
    } else if (profile) {
      for (const [key, label] of [["voice","Voice"], ["behavior","Behavior"], ["background","Background"]]) {
        if (profile[key]) parent.append(element("p", label + " · " + profile[key]));
      }
      for (const key of ["values", "fears", "contradictions", "reaction_tendencies", "limits"]) {
        for (const value of profile[key]) parent.append(element("p", value));
      }
    }
    if (preview.playbook_profile) parent.append(element("p", "Handler playbook · " + preview.playbook_profile.playbook));
    const relationship = preview.handler_identity?.starting_relationship;
    if (relationship) parent.append(element("p", "Approved starting relationship · " + relationship.shared_history));
    for (const [key, value] of Object.entries(preview.character_notes ?? {})) {
      parent.append(element("p", (handlerLabels[key] ?? key) + " · " + value));
    }
    if (profile?.character_setup) {
      for (const [key, label] of setupLabels) {
        const value = profile.character_setup[key];
        const summary = Array.isArray(value) ? value.join(" · ") : value;
        if (summary) parent.append(element("p", label.split(" (")[0] + " · " + summary));
      }
    }
  }

  function editMemory(parent, sheet, preview) {
    const form = details(parent, "Record a character memory");
    const [kindField, memoryKind] = choiceField("Type", Object.entries(memoryLabels), "experiences");
    const [subjectField, subject] = choiceField("About whom?", preview.memory_subjects.map(
      person => [JSON.stringify(person.actor), person.label]));
    const [sourceField, reference] = choiceField("Scene source", preview.context.references.map(
      item => [item.id, item.text]));
    const [termField, term] = choiceField("What happened?", [
      ["agreement", "Agreement"], ["refusal", "Refusal"], ["condition", "Condition offered"],
    ]);
    form.append(kindField, subjectField, termField, sourceField);
    const input = area(form, "What does this character remember or want?", "", 800);
    const pressures = new Map((preview.state?.pressures ?? [])
      .filter(entry => entry.pressure_id && ["open", "deferred"].includes(entry.pressure.status))
      .map(entry => [entry.pressure_id, entry]));
    const pressureFields = element("fieldset");
    pressureFields.append(element("legend", "Personal agenda"));
    const [existingField, existing] = choiceField("Existing pressure", [...pressures].map(
      ([id, entry]) => [id, entry.text]));
    existing.options[0].textContent = "Start a new pressure";
    const [statusField, pressureStatus] = choiceField("Status", Object.entries(pressureLabels), "open");
    pressureStatus.remove(0);
    pressureFields.append(existingField, statusField);
    const stake = area(pressureFields, "What do they want and why?", "", 500);
    const step = area(pressureFields, "Possible next step", "", 500);
    const blocker = area(pressureFields, "What stands in the way?", "", 500);
    const trigger = area(pressureFields, "What would make them act?", "", 500);
    const fallback = area(pressureFields, "What will they try if refused?", "", 500);
    const account = area(pressureFields, "What changed?", "", 800);
    const consequence = area(pressureFields, "What consequence did they witness?", "", 800);
    form.append(pressureFields);
    input.required = true;
    memoryKind.required = true;
    function sync() {
      term.required = memoryKind.value === "terms";
      termField.hidden = !term.required;
      subject.required = term.required || memoryKind.value === "relationships";
      subjectField.hidden = !subject.required;
      const editingPressure = memoryKind.value === "pressures";
      const prior = pressures.get(existing.value);
      const transition = editingPressure && prior && prior.pressure.status !== pressureStatus.value;
      pressureFields.hidden = !editingPressure;
      pressureStatus.disabled = !prior;
      stake.required = editingPressure;
      step.required = editingPressure && ["open", "deferred"].includes(pressureStatus.value);
      step.parentElement.hidden = !step.required;
      account.required = editingPressure && (transition || pressureStatus.value !== "open");
      reference.required = term.required || ["promises", "experiences"].includes(memoryKind.value)
        || Boolean(transition || (editingPressure && consequence.value.trim()));
    }
    memoryKind.addEventListener("change", sync);
    pressureStatus.addEventListener("change", sync);
    consequence.addEventListener("input", sync);
    existing.addEventListener("change", () => {
      const prior = pressures.get(existing.value);
      input.value = prior?.text ?? "";
      pressureStatus.value = prior?.pressure.status ?? "open";
      stake.value = prior?.pressure.stake ?? "";
      step.value = prior?.pressure.next_step ?? "";
      blocker.value = prior?.pressure.blocker ?? "";
      trigger.value = prior?.pressure.trigger ?? "";
      fallback.value = prior?.pressure.fallback ?? "";
      account.value = prior?.pressure.account ?? "";
      reference.value = "";
      sync();
    });
    const memoryDestination = () => draftScope(form,"memory",memoryKind.value,subject.value,existing.value);
    for (const choice of [memoryKind,subject,existing]) choice.addEventListener("change",memoryDestination);
    memoryDestination();
    sync();
    const save = () => ({actor:sheet.actor, version:sheet.version, memory:{
      kind:memoryKind.value, text:input.value.trim(),
      knowledge_refs:reference.value ? [reference.value] : [],
      ...(subject.required && subject.value ? {subject:JSON.parse(subject.value)} : {}),
      ...(term.required ? {term:term.value} : {}),
      ...(memoryKind.value === "pressures" ? {
        ...(existing.value ? {pressure_id:existing.value} : {}),
        pressure:{status:pressureStatus.value, stake:stake.value.trim(),
          ...(step.required ? {next_step:step.value.trim()} : {}),
          ...Object.fromEntries([["blocker", blocker], ["trigger", trigger], ["fallback", fallback],
            ["consequence", consequence]].filter(([, input]) => input.value.trim())
            .map(([key, input]) => [key, input.value.trim()])),
          ...(account.value.trim() ? {account:account.value.trim()} : {}),
        },
      } : {}),
    }});
    action(form, "Save memory draft", async key => {
      if (![memoryKind, subject, term, reference, input, stake, step, account].every(control => control.reportValidity())) return;
      await request("portrayal-memory", save(), key);
      await load(true);
    }, () => JSON.stringify(save()));
  }

  function showContinuity(parent, sheet, preview) {
    const entries = preview.state?.continuity ?? [];
    const pending = preview.pending_continuity;
    const sources = preview.continuity_sources ?? [];
    if (entries.length) {
      const saved = details(parent, "Saved character changes");
      saved.open = true;
      for (const entry of entries) {
        saved.append(element("p", continuityLabels[entry.kind] + " · " + entry.text));
      }
    }
    if (!pending && !sources.length) return;
    const panel = details(parent, "What changed this scene");
    panel.open = true;
    if (pending) {
      const review = details(panel, "Proposed changes");
      review.open = true;
      const evidence = new Map(sources.map(item => [item.id, item.text]));
      for (const entry of pending.entries) {
        review.append(element("p", continuityLabels[entry.kind] + " · " + entry.text));
        for (const ref of entry.knowledge_refs) {
          if (evidence.has(ref)) review.append(element("blockquote", evidence.get(ref)));
        }
      }
      writeConfirm(review, sheet, pending.id, "Approve character changes", true);
    }
    if (!sources.length || preview.pending_memory || preview.pending_experience) return;
    const subjects = preview.continuity_subjects ?? [];
    const form = details(panel, pending ? "Draft a replacement" : "Draft a character change");
    const kinds = Object.entries(continuityLabels).filter(([kind]) => kind !== "relationship" || subjects.length);
    const [kindLabel, kind] = choiceField("Type of change", kinds, "intention");
    kind.required = true;
    const [subjectLabel, subject] = choiceField("Relationship with",
      subjects.map(item => [JSON.stringify(item.actor), item.label]));
    const evidenceLabel = element("label", "Heard evidence (select up to three)");
    const evidence = element("select");
    evidence.multiple = true;
    evidence.required = true;
    evidence.size = Math.min(sources.length, 4);
    for (const source of sources) {
      const option = element("option", source.text);
      option.value = source.id;
      evidence.append(option);
    }
    evidenceLabel.append(evidence);
    form.append(kindLabel, subjectLabel, evidenceLabel);
    const input = area(form, "How has this character changed?", "", 320);
    input.required = true;
    function syncKind() {
      subject.required = kind.value === "relationship";
      subjectLabel.hidden = !subject.required;
    }
    kind.addEventListener("change", syncKind);
    syncKind();
    const selectedRefs = () => [...evidence.selectedOptions].map(option => option.value);
    evidence.addEventListener("change", () =>
      evidence.setCustomValidity(selectedRefs().length > 3 ? "Select at most three heard lines." : ""));
    const save = () => ({actor:sheet.actor, version:sheet.version, updates:[{
      kind:kind.value,
      text:input.value.trim(),
      knowledge_refs:selectedRefs(),
      ...(subject.required && subject.value ? {subject:JSON.parse(subject.value)} : {}),
    }]});
    action(form, "Save character change draft", async key => {
      if (![kind, subject, evidence, input].every(control => control.reportValidity())) return;
      await request("portrayal-continuity", save(), key);
      await load(true);
    }, () => JSON.stringify(save()));
  }

  async function showPreview(panel, changes, sheet) {
    panel.replaceChildren(element("summary", "What the AI can see"));
    changes.replaceChildren(element("summary", "What changed in play"));
    panel.open = true;
    let preview;
    try {
      preview = await request("portrayal-preview/" + encodeURIComponent(sheet.token));
    } catch (error) {
      panel.append(element("p", error.message));
      action(panel, "Refresh scene context", () => showPreview(panel, changes, sheet));
      return;
    }
    approvedProfile(panel, preview);
    action(panel, "Refresh scene context", () => showPreview(panel, changes, sheet));
    const refs = preview.context.references;
    const reports = preview.closed_scene_reports ?? [];
    panel.append(element("h3", "Known in this scene"));
    if (!refs.length) panel.append(element("p", "No shared references are available to this character."));
    for (const ref of refs) panel.append(element("p", ref.text));
    showContinuity(changes, sheet, preview);
    for (const [key, label] of Object.entries(memoryLabels)) {
      for (const entry of preview.state?.[key] ?? []) {
        changes.append(element("p", label + " · " + entry.text));
        if (entry.pressure) {
          const plan = entry.pressure;
          changes.append(element("p", [pressureLabels[plan.status], plan.stake,
            plan.next_step, plan.account].filter(Boolean).join(" · ")));
        }
      }
    }
    for (const experience of preview.handler_experiences ?? []) {
      changes.append(element("p", experience.reported_text));
    }
    if (reports.length) {
      const debrief = details(changes, "Approved debrief reports");
      for (const ref of reports) debrief.append(element("p", ref.text));
    }
    if (preview.pending_experience) {
      changes.open = true;
      changes.append(element("p", "Awaiting approval · " + preview.pending_experience.entry.text));
      writeConfirm(changes, sheet, preview.pending_experience.id, "Approve experience", true);
    }
    if (preview.pending_memory) {
      const entry = preview.pending_memory.entry;
      changes.append(element("p", ["Awaiting approval", entry.text, pressureLabels[entry.pressure?.status],
        entry.pressure?.account].filter(Boolean).join(" · ")));
      writeConfirm(changes, sheet, preview.pending_memory.id, "Approve memory", true);
    }
    if (preview.memory_subjects) {
      editMemory(changes, sheet, preview);
    } else if (refs.length) {
      const form = details(changes, "Record an experience");
      const [label, reference] = choiceField("What happened?",
        refs.map(ref => [ref.id, ref.text]));
      reference.setAttribute("aria-label", "Source for the experience");
      reference.required = true;
      form.append(label);
      const input = area(form, "How does this change what you do?", "", 800);
      input.required = true;
      const save = () => ({
        actor:sheet.actor, version:sheet.version, reference:reference.value, text:input.value.trim(),
      });
      action(form, "Save experience draft", async key => {
        if (!reference.reportValidity() || !input.reportValidity()) return;
        await request("portrayal-experience", save(), key);
        await load(true);
      }, () => JSON.stringify(save()));
    }
    changes.open = true;
  }

  function nativeRecord(parent, record) {
    const label = value => value.replaceAll("_", " ");
    const harpy = record.kind === "harpy";
    const panel = element("section");
    panel.append(element("h4", record.core ? "Harpy Core service record"
      : harpy ? "Harpy service record" : "Gorgon specimen record"));
    const fields = element("dl");
    const state = record.setup ? [
      ["Frame", record.frame?.toUpperCase()],
      ["Setup", record.setup],
    ] : harpy ? [
      ["Frame", record.frame?.toUpperCase() ?? "Unlinked"],
      ["Heat", record.heat],
      ["Body", record.incapacitated ? "Incapacitated" : "Active"],
      ["Frame state", record.frame_shutdown ? "Shut down" : record.piloting ? "Piloting" : "Idle"],
      ["Custody", label(record.custody)],
      ["Recovery profile", record.profile_label],
    ] : [
      ["Class", label(record.gorgon_class)],
      ["Types", record.types.map(label).join(" · ")],
      ["Core conditions", record.core_conditions.join(" · ")],
      ["Core weakness", record.core_weakness],
      ["Protected Asset", record.protected_asset],
      ["Leviathan layers", record.flesh_layers?.length
        ? record.flesh_layers.join(" · ") + (record.layers_clear ? " (pierced)" : " (protecting Core)") : ""],
      ["Sentinel shell", record.shell_asset
        ? record.shell_asset + (record.shell_intact ? " (protecting Core)" : " (breached)") : ""],
    ];
    state.push(["Core", record.core_exposed ? "Exposed" : "Covered"]);
    for (const [name, value] of state) {
      if (value != null && value !== "") fields.append(element("dt", name), element("dd", value));
    }
    panel.append(fields);
    if (record.appearance) panel.append(element("p", record.appearance));
    if (record.assets.length) {
      const assets = details(panel, "Assets");
      assets.open = true;
      for (const asset of record.assets) {
        const row = element("p");
        row.append(element("strong", asset.name), document.createTextNode(" · " + [
          asset.family, asset.destroyed ? "Destroyed" : asset.damaged ? "Damaged" : "Intact",
          asset.void ? "Void-touched" : "",
        ].filter(Boolean).join(" · ")));
        assets.append(row);
        if (asset.description) assets.append(element("p", asset.description));
      }
    }
    const notes = [
      ["Identities", record.identities?.map(x => x.name + (x.marked ? " (marked)" : ""))],
      ["Tags", record.tags.map(x => x.label + (x.marked ? " (marked)" : ""))],
      ["Advancements", record.advancements],
      ["Retained Plays", record.retained_plays?.map(label)],
      ["Blocked Plays", record.blocked_plays?.map(label)],
    ];
    for (const [name, values] of notes) {
      if (!values?.length) continue;
      panel.append(element("h5", name), element("p", values.join(" · ")));
    }
    parent.append(panel);
  }

  async function load(openPreview = false) {
    const view = await request("portrayal-sheets");
    const kinds = kind === "alternate" ? ["npc", "gorgon", "external_pilot"] : ["handler"];
    const sheets = view.sheets.filter(sheet => kind === "pilot"
      ? sheet.token === actorToken && ["pilot", "npc"].includes(sheet.actor.kind)
      : kinds.includes(sheet.actor.kind));
    const sheet = sheets.find(sheet => sheet.token === token) ?? sheets.find(x => x.actor.kind === kind) ?? sheets[0];
    body.replaceChildren();
    if (!sheet) {
      body.append(element("p", "No active owned character sheet is available."));
      return;
    }
    token = sheet.token;
    draftScope(body,"portrayal",scene,token);
    if (sheets.length > 1) {
      const [label, select] = choiceField("Your character", sheets.map(x => [x.token, x.label]), token);
      select.remove(0);
      select.addEventListener("change", () => { token = select.value; load().catch(fail); });
      body.append(label);
    }
    body.append(
      element("h3", sheet.label),
      element("p", sheet.approved ? "Approved portrayal · Revision " + sheet.approved
        : sheet.actor.kind === "handler" ? "Handler portrayal comes from your private sheet notes."
        : sheet.native_record?.core ? "Portrayal comes from its approved recovery record."
        : "Portrayal awaits your approval."),
    );
    if (sheet.native_record) nativeRecord(body, sheet.native_record);
    if (sheet.pending?.stale) body.append(element("p", "The saved draft is stale. Reopen the current sheet before editing."));
    else if (["experience", "memory", "continuity"].includes(sheet.pending?.kind)) body.append(element("p", "A character change awaits your approval in its source scene."));
    else if (sheet.pending) body.append(element("p", "A portrayal draft awaits your approval."));
    if (sheet.actor.kind !== "handler") editPortrayal(body, sheet, view);
    editCharacterSetup(body, sheet, view);
    const preview = details(body, "What the AI can see");
    const changes = details(body, "What changed in play");
    if (scene) {
      action(preview, "Load current scene context", () => showPreview(preview, changes, sheet));
      changes.append(element("p", "Load current scene context to review available experiences."));
      if (openPreview) await showPreview(preview, changes, sheet);
    } else {
      preview.append(element("p", "Scene context requires a current consented Director scene."));
      changes.append(element("p", "Open a consented scene to record an experience."));
    }
  }

  function fail(error) {
    if (!active.signal.aborted) status.textContent = error.message;
  }
  load().catch(fail);
}

function deskButton(status, label, operation, currentIntent = () => "") {
  const node = element("button", label);
  node.type = "button";
  let key = crypto.randomUUID();
  let intent;
  node.addEventListener("click", async () => {
    node.disabled = true;
    status.textContent = "";
    try {
      const next = currentIntent();
      if (intent !== next) key = crypto.randomUUID();
      intent = next;
      await operation(key);
      key = crypto.randomUUID();
    } catch (error) {
      status.textContent = error.message;
    } finally {
      node.disabled = false;
    }
  });
  return node;
}

function startingPilotBonds(parent, setup, playbook) {
  const {draft, pilots} = setup.sheet;
  const rules = () => setup.starting_bonds[playbook.value];
  const existingDepths = setup.starting_bonds[draft.playbook]?.depths ?? [];
  const first = draft.starting.find(item =>
    existingDepths.includes(2) ? item.depth === 1 : item.rank === "ace") ?? draft.starting[0];
  const second = draft.starting.find(item => item !== first);
  const rankOptions = [["ace", "Ace"], ["dog", "Dog"]];
  const [rankLabel, rank] = choiceField("Personal Bond rank", rankOptions, first?.rank ?? "ace");
  rank.options[0].remove();
  const requirement = element("p");
  parent.append(requirement, rankLabel);
  const slots = [first, second].map((item, index) => {
    const group = draftScope(element("fieldset"),"pilot-bond-slot",index);
    const legend = element("legend");
    const actor = pilots.find(x => x.ref.entity === item?.pilot.entity
      && x.ref.incarnation === item?.pilot.incarnation);
    const [pilotLabel, pilot] = choiceField("Girl", pilots.map(x =>
      [x.token, x.pending ? x.label + " · Enrollment pending" : x.label]), actor?.token);
    const [promptLabel, prompt] = choiceField("Relationship prompt", []);
    group.append(legend, pilotLabel, promptLabel);
    const history = textArea(group, "Bond history", item?.history, 1200, false);
    draftDestination(history,pilot);
    prompt.addEventListener("change", () => {
      if (prompt.value) {
        discardTextDraft(history);
        history.value = rules().histories[Number(prompt.value)].text;
      }
    });
    parent.append(group);
    return {group, legend, pilotLabel, pilot, prompt, history, savedPrompt: item?.prompt};
  });

  function updateRoster() {
    for (const slot of slots) {
      for (const option of slot.pilot.options) {
        option.disabled = option.value !== "" && slots.some(other =>
          other !== slot && !other.group.hidden && other.pilot.value === option.value);
      }
    }
  }

  function showRoles() {
    const depths = rules()?.depths ?? [];
    const intense = depths.includes(2);
    const flexible = intense || depths.length === 1;
    const firstRank = flexible ? rank.value : "ace";
    rankLabel.hidden = !flexible;
    requirement.hidden = !depths.length;
    requirement.textContent = intense ? "Choose one Personal Bond and one Intense Bond."
      : depths.length === 1 ? "Choose one Girl for a Personal Bond." : "Choose two Girls for Personal Bonds.";
    for (const [index, slot] of slots.entries()) {
      slot.group.hidden = index >= depths.length;
      slot.depth = depths[index];
      slot.rank = index === 0 ? firstRank : firstRank === "ace" ? "dog" : "ace";
      const status = slot.rank === "ace" ? "Ace" : "Dog";
      const bond = slot.depth === 2 ? "Intense Bond" : "Personal Bond";
      const label = flexible ? "Girl for " + bond : "Starting " + status;
      slot.legend.textContent = status + " · " + bond;
      slot.pilotLabel.firstChild.nodeValue = label;
      slot.pilot.setAttribute("aria-label", label);
    }
    updateRoster();
  }

  function showPlaybook(initial = false) {
    for (const slot of slots) {
      const custom = element("option", "Custom history");
      custom.value = "";
      slot.prompt.replaceChildren(custom);
      for (const [index, choice] of (rules()?.histories ?? []).entries()) {
        const option = element("option", choice.label);
        option.value = String(index);
        slot.prompt.append(option);
      }
      slot.prompt.value = initial && slot.savedPrompt != null ? String(slot.savedPrompt) : "";
    }
    showRoles();
  }

  showPlaybook(true);
  rank.addEventListener("change", showRoles);
  playbook.addEventListener("change", () => showPlaybook());
  for (const slot of slots) slot.pilot.addEventListener("change", updateRoster);
  return () => slots.filter(slot => !slot.group.hidden && slot.pilot.value).map(slot => ({
    pilot: pilots.find(x => x.token === slot.pilot.value).ref,
    rank: slot.rank, depth: slot.depth, history: slot.history.value,
    prompt: slot.prompt.value === "" ? null : Number(slot.prompt.value),
  }));
}

function renderHandlerSheet(body, setup, {scene, activityFetch, approvedProfile, button, write, refresh, facilitator = false, dialog = false, enrollment, artwork, artworkChanged}) {
  function timeForm(parent, label) {
    const panel = draftScope(element(scene ? "details" : "section"),label);
    panel.append(element(scene ? "summary" : "h4", label));
    parent.append(panel);
    return panel;
  }

  const compactReference = scene || dialog;

  function renderHandlerProfile(parent, profile) {
    parent.replaceChildren();
    parent.hidden = !profile;
    if (!profile) return;
    const guidance = [];
    if (profile.stakes) {
      guidance.push(["Foundation assignment", profile.stakes.assignment],
        ["What they want", profile.stakes.self_interest], ["Director leverage", profile.stakes.director_leverage]);
    }
    if (profile.advancement) guidance.push(["Advancement agenda", profile.advancement.approach]);
    guidance.push(["Routine voice", profile.voice], ["When to step in", profile.initiative]);
    if (profile.behavior) {
      guidance.push(["When to hold back", profile.behavior.wait], ["Under pressure", profile.behavior.under_pressure],
        ["After a mistake", profile.behavior.recovery], ["Strength", profile.behavior.strength],
        ["Blind spot", profile.behavior.blind_spot]);
    }
    parent.append(element(compactReference ? "summary" : "h4", "Playbook guidance"));
    for (const [label, detail] of guidance) parent.append(element("p", label + " · " + detail));
  }

  function renderHandlerRules(parent, rules) {
    parent.append(element(compactReference ? "summary" : "h4", "Plays and advancement"), element("h5", "Shared Plays"));
    for (const rule of rules.shared) parent.append(element("p", rule.title + " · " + rule.trigger));
    const access = {draft: "On creation", owned: "Check the native trigger", gated: "Release or ownership required"};
    for (const rule of rules.playbook) {
      parent.append(element("h5", `${rule.title} · ${rule.book}`),
        element("p", `${rule.kind} · ${access[rule.access]}`), element("p", rule.trigger));
    }
    for (const [label, triggers] of [["Shared advancement triggers", rules.shared_advancement_triggers],
      ["Playbook advancement triggers", rules.advancement_triggers]]) {
      if (!triggers.length) continue;
      const list = element("ul");
      for (const trigger of triggers) list.append(element("li", trigger));
      parent.append(element("h5", label), list);
    }
  }

  function renderHandlerNotes(parent, sheet) {
    const notes = timeForm(parent, "Private roleplay notes");
    if (enrollment) notes.append(element("p", sheet.activated
      ? "Optional prompts for portraying your Handler."
      : "Optional. You can file these notes after activation."));
    if (scene) notes.open = sheet.editable;
    const current = sheet.draft.notes ?? {};
    const personalities = sheet.personalities ?? {};
    if (!sheet.editable && !sheet.notes_editable) {
      const personality = personalities[current.personality];
      if (personality) notes.append(element("p", personality.label + " · " + personality.prompt));
      for (const [key, label] of sheet.note_fields) {
        if (current[key]) notes.append(element("p", label + " · " + current[key]));
      }
      return null;
    }
    const options = Object.entries(personalities);
    const [personalityLabel, personality] = choiceField(
      "Personality", options.map(([key, value]) => [key, value.label]), current.personality);
    personality.options[0].textContent = "Use my roleplay notes";
    const prompt = element("p");
    function showPersonality() {
      prompt.textContent = personalities[personality.value]?.prompt ?? "";
      prompt.hidden = !personality.value;
    }
    personality.addEventListener("change", showPersonality);
    showPersonality();
    if (options.length) {
      notes.append(personalityLabel, prompt, button("Roll personality", () => {
        const eligible = options.filter(([key]) => key !== personality.value);
        const draw = crypto.getRandomValues(new Uint32Array(1))[0];
        personality.value = eligible[draw % eligible.length][0];
        showPersonality();
      }));
    }
    const fields = sheet.note_fields.map(([key, name]) => {
      const label = element("label", name);
      const input = element("textarea");
      input.value = current[key] ?? "";
      input.rows = 2;
      input.maxLength = key === "off_duty_cue" ? 80 : 400;
      label.append(input);
      notes.append(label);
      return [key, input];
    });
    function values() {
      const saved = Object.fromEntries(fields.map(([key, input]) => [key, input.value.trim()]).filter(([, value]) => value));
      if (personality.value) saved.personality = personality.value;
      return Object.keys(saved).length ? saved : null;
    }
    function fill(value = {}) {
      personality.value = value.personality ?? "";
      showPersonality();
      for (const [key, input] of fields) input.value = value[key] ?? "";
    }
    if (sheet.notes_editable) {
      notes.append(button("Save roleplay notes", async key => {
        await write("persona-notes", {revision: sheet.revision, persona_id: sheet.persona_id, notes: values()}, key);
        await refresh();
      }, () => JSON.stringify(values())));
    }
    return {values, fill};
  }

  const sheet = setup.sheet;
  if (!sheet) return;
  const row = draftScope(element("section"),"handler-sheet",sheet.persona_id ?? sheet.artwork_subject);
  if (!dialog) row.append(element(scene ? "h4" : "h3", "Handler character sheet"));
  body.append(row);
  let sections;
  function select(section) {
    enrollment.section = section;
    for (const [key, {content, tab}] of Object.entries(sections)) {
      const active = key === section;
      content.hidden = !active;
      if (active) tab.setAttribute("aria-current", "step");
      else tab.removeAttribute("aria-current");
    }
    body.scrollTop = 0;
  }
  if (enrollment) {
    const tabs = element("nav");
    tabs.className = "enrollment-steps handler-sheet-tabs";
    tabs.setAttribute("aria-label", "Handler sheet sections");
    row.append(tabs);
    const labels = sheet.editable && !sheet.activated
      ? [["dossier", "Dossier"], ["bonds", "Bonds"], ["review", "Review"], ["roleplay", "Roleplay"]]
      : [["dossier", "Dossier"], ["roleplay", "Roleplay"]];
    sections = Object.fromEntries(labels.map(([key, label]) => {
      const content = element("section");
      content.id = "handler-sheet-" + key;
      const tab = element("button", label);
      tab.type = "button";
      tab.setAttribute("aria-controls", content.id);
      tab.addEventListener("click", () => select(key));
      row.append(content);
      tabs.append(tab);
      return [key, {content, tab}];
    }));
    select(Object.hasOwn(sections, enrollment.section) ? enrollment.section : "dossier");
    enrollment.actions.replaceChildren();
  }
  const dossier = sections?.dossier.content ?? row;
  if (artwork && sheet.artwork_subject && (sheet.editable || sheet.activated)) {
    const name = sheet.draft.name || "Handler";
    const initials = Array.from(name).slice(0, 2).join("").toUpperCase();
    const header = element("div");
    header.className = "dossier-header handler-sheet-portrait";
    const art = element("div");
    art.className = "record-artwork";
    const figure = element("figure");
    const choose = element("button");
    choose.type = "button";
    choose.className = "link-button";
    choose.setAttribute("aria-haspopup", "dialog");
    choose.addEventListener("click", () => {
      artwork.open("handler", sheet.artwork_subject, sheet.artwork, name, id => {
        updatePortrait(id);
        artworkChanged();
      }, sheet.artwork_subject);
    });
    function updatePortrait(id) {
      sheet.artwork = id;
      choose.textContent = id ? "Change Handler artwork" : "Select Handler artwork";
      artwork.picture(figure, id, {fallback:initials});
      if (!id) figure.textContent = initials;
    }
    updatePortrait(sheet.artwork);
    art.append(figure, choose);
    header.append(art);
    dossier.append(header);
  }
  const roleplay = sections?.roleplay.content ?? row;
  const review = sections?.review?.content ?? row;
  const guidance = element(compactReference ? "details" : "section");
  const rules = element(compactReference ? "details" : "section");
  renderHandlerProfile(guidance, sheet.playbook_profile);
  renderHandlerRules(rules, sheet.rules);
  const decisions = setup.requests.filter(item => !item.stale && !item.incoming && item.kind !== "handler_creation");
  if (sheet.activated || !sheet.editable) {
    const title = [sheet.draft.name, sheet.playbook].filter(Boolean).join(" · ");
    dossier.append(element(dialog ? "h3" : "p", title));
    const notes = sheet.draft.notes ?? {};
    if (!dialog) {
      for (const key of ["voice", "priority", "intervention", "repair", "concern", "promise"]) {
        const field = sheet.note_fields.find(([name]) => name === key);
        if (notes[key] && field) row.append(element("p", field[1] + " · " + notes[key]));
      }
    }
    if (!facilitator && sheet.activated && activityFetch) roleplay.append(button("Open Handler portrayal", () =>
      openSheetPortrayal({activityFetch, scene, kind:"handler"})));
    renderHandlerNotes(roleplay, sheet);
    if (enrollment) {
      const facts = [["Appearance", sheet.draft.appearance], ["Outfit", sheet.draft.outfit],
        ["Background", sheet.draft.background]].filter(([, value]) => value);
      if (facts.length) dossier.append(campaignFacts(facts));
      const gear = timeForm(dossier, "Gear");
      const names = new Map(setup.gear);
      for (const item of sheet.draft.gear) {
        gear.append(element("p", (names.get(item.kind) ?? item.kind) + " · " + item.description));
      }
      roleplay.append(guidance);
      dossier.append(rules, button("Synchronize Handler sheet", refresh));
      for (const label of row.querySelectorAll("label")) label.classList.add("field");
    } else {
      row.append(guidance, rules);
      for (const value of [sheet.draft.appearance, sheet.draft.outfit, sheet.draft.background]) {
        if (value) row.append(element("p", value));
      }
      for (const gear of sheet.draft.gear) row.append(element("p", gear.description));
    }
    return;
  }
  const draft = sheet.draft;
  const pilotCountersigns = sheet.pilot_countersigns_required !== false;
  const npcCountersigns = sheet.npc_countersigns_required !== false;
  const initialPlaybook = draft.playbook ?? approvedProfile?.archetype;
  const [playbookLabel, playbook] = choiceField(
    "Handler playbook", setup.playbooks.map(x => [x, x]), initialPlaybook);
  const profiles = facilitator ? timeForm(row, "Profile presets") : null;
  if (!draft.playbook && initialPlaybook) {
    renderHandlerProfile(guidance, setup.profiles[initialPlaybook]);
  }
  dossier.append(playbookLabel);
  if (!enrollment) row.append(guidance, rules);
  playbook.addEventListener("change", () => {
    renderHandlerProfile(guidance, setup.profiles[playbook.value]);
    rules.hidden = (playbook.value || null) !== sheet.playbook;
  });
  const details = Object.fromEntries([
    ["name", "Handler name"], ["appearance", "Handler appearance"],
    ["outfit", "Handler outfit"], ["background", "Handler background"],
  ].map(([key, label]) => {
    if (dialog && key !== "name") {
      return [key, textArea(dossier, label, draft[key] || approvedProfile?.[key], 1200, false)];
    }
    const [inputLabel, input] = field(label, draft[key] || approvedProfile?.[key]);
    input.maxLength = key === "name" ? 120 : 1200;
    dossier.append(inputLabel);
    return [key, input];
  }));
  const gear = enrollment ? timeForm(dossier, "Starting gear") : row;
  if (enrollment) gear.className = "handler-starting-gear";
  const gearInputs = [0, 1].map(i => {
    const item = draft.gear[i];
    const [pick, kind] = choiceField(`Gear ${i+1}`, setup.gear, item?.kind);
    const [descriptionLabel, description] = field(`Gear ${i+1} description`, item?.description);
    description.maxLength = 700;
    if (enrollment) {
      const slot = element("div");
      const update = () => { descriptionLabel.hidden = !kind.value; };
      kind.addEventListener("change", update);
      update();
      slot.append(pick, descriptionLabel);
      gear.append(slot);
    } else gear.append(pick, descriptionLabel);
    return {kind, description};
  });
  const notes = renderHandlerNotes(roleplay, sheet);
  if (enrollment) roleplay.append(guidance);
  if (profiles) {
    const [label, preset] = choiceField("Starting profile", [["custom", "Custom · Blank profile"]]);
    for (const book of setup.playbooks) {
      const group = element("optgroup");
      group.label = book;
      for (const profile of setup.presets.filter(item => item.playbook === book)) {
        const option = element("option", profile.name + " · " + sheet.personalities[profile.notes.personality].label);
        option.value = profile.name;
        group.append(option);
      }
      preset.append(group);
    }
    const load = button("Load profile", () => {
      const profile = setup.presets.find(item => item.name === preset.value) ?? {};
      const bookChanged = playbook.value !== (profile.playbook ?? "");
      playbook.value = profile.playbook ?? "";
      if (bookChanged) playbook.dispatchEvent(new Event("change"));
      for (const [key, input] of Object.entries(details)) input.value = profile[key] ?? "";
      gearInputs.forEach(({kind, description}, i) => {
        kind.value = profile.gear?.[i]?.kind ?? "";
        description.value = profile.gear?.[i]?.description ?? "";
      });
      notes.fill(profile.notes);
      row.dispatchEvent(new Event("input"));
    });
    load.disabled = true;
    preset.addEventListener("change", () => { load.disabled = !preset.value; });
    profiles.append(label, load, element("p", "Edit any loaded field before filing the draft. Loading a profile replaces the dossier, gear and portrayal fields."));
  }
  const relationships = timeForm(sections?.bonds?.content ?? row, "Starting Bonds");
  if (!sheet.pilots.length) relationships.append(element("p", "Pilots appear here after they file a callsign."));
  if (!pilotCountersigns && sheet.pilots.length) {
    relationships.append(element("p", "HarpyEngine files your selections when you activate the Handler."));
  }
  const startingBonds = startingPilotBonds(relationships, setup, playbook);
  const npcFields = element("section");
  npcFields.append(element("h5", "Starting NPC Bonds"),
    element("p", "Choose one or two Surveilled NPC Bonds and one Sympathizer."));
  const npcChoices = sheet.npcs.map(x => [x.id, x.name]);
  if (!npcChoices.length) npcFields.append(element("p", "Introduce a known living NPC to file these Bonds."));
  const npcInputs = ["Surveilled NPC", "Second Surveilled NPC (optional)", "Sympathizer"].map((label, i) => {
    const id = i === 2 ? draft.sympathizer : draft.surveilled[i];
    const saved = draft.npc_starting.find(x => x.npc.entity === id);
    const [npcLabel, npc] = choiceField(label, npcChoices, id);
    npcFields.append(npcLabel);
    const history = textArea(npcFields, label + " history", saved?.history, 1200, false);
    draftDestination(history,npc);
    return {npc, history};
  });
  const showNpcLabels = () => { npcFields.hidden = !setup.starting_bonds[playbook.value]?.npc_labels; };
  showNpcLabels();
  playbook.addEventListener("change", showNpcLabels);
  const [surveilled, secondSurveilled] = npcInputs.map(input => input.npc);
  for (const [npc, other] of [[surveilled, secondSurveilled], [secondSurveilled, surveilled]]) {
    const exclude = () => {
      for (const option of other.options) option.disabled = option.value !== "" && option.value === npc.value;
    };
    exclude();
    npc.addEventListener("change", exclude);
  }
  relationships.append(npcFields);
  function values() {
    const selected = npcFields.hidden ? [] : npcInputs.map(x => x.npc.value);
    const npcStarting = new Map();
    for (const {npc, history} of npcInputs) {
      if (!selected.includes(npc.value) || !npc.value || !history.value.trim()) continue;
      const actual = sheet.npcs.find(x => x.id === npc.value);
      npcStarting.set(actual.id, {npc: {kind: "npc", entity: actual.id}, controller: actual.controller, history: history.value});
    }
    return {
      playbook: playbook.value || null,
      ...Object.fromEntries(Object.entries(details).map(([key, input]) => [key, input.value])),
      gear: gearInputs.filter(x => x.kind.value).map(x => ({kind: x.kind.value, description: x.description.value})),
      starting: startingBonds(),
      surveilled: selected.slice(0, 2).filter(Boolean), sympathizer: selected[2] || null,
      npc_starting: [...npcStarting.values()],
      notes: notes.values(),
    };
  }
  const save = button("Save Handler draft", async key => {
    const draft = values();
    const incompleteBond = draft.starting.find(bond => !bond.history.trim());
    if (incompleteBond) {
      if (enrollment) select("bonds");
      throw new Error("Choose or write a Bond history for the selected " + (incompleteBond.rank === "ace" ? "Ace." : "Dog."));
    }
    await write("persona-save", {
      revision: sheet.revision, generation: sheet.generation, appointment: sheet.appointment, draft,
    }, key);
    await refresh();
  }, () => JSON.stringify(values()));
  if (enrollment) {
    save.classList.add("primary");
    enrollment.actions.append(draftSource(save,row));
    review.append(element("h4", "Activation review"));
  } else row.append(save);
  if (facilitator && decisions.length) {
    const status = timeForm(row, "Starting relationship dispatches");
    for (const request of decisions) {
      const entry = element("div");
      entry.className = "stamped-row";
      entry.append(element("strong", request.assignee), recordStatus(
        {accepted:"Countersigned", declined:"Declined", pending:"Awaiting reply"}[request.state], {stamp:true}));
      status.append(entry);
    }
  }
  if (sheet.missing.length) {
    if (enrollment) {
      const pending = element("ul");
      const labels = {"name":"Handler name", "playbook":"Handler playbook"};
      for (const item of sheet.missing) pending.append(element("li", labels[item] ?? item[0].toUpperCase() + item.slice(1)));
      review.append(element("p", "Still required on the filed draft"), pending);
    } else row.append(element("p", "Still needed · " + sheet.missing.join(", ")));
  } else {
    const reviewed = JSON.stringify(values());
    const requiredCountersigns = (pilotCountersigns ? draft.starting.length : 0)
      + (npcCountersigns ? draft.npc_starting.length : 0);
    const propose = requiredCountersigns ? button(pilotCountersigns
      ? "Send starting relationship requests" : "Send NPC relationship requests", async key => {
        await write("persona-propose", {revision: sheet.revision, generation: sheet.generation}, key);
        await refresh();
      }) : null;
    if (propose) review.append(propose);
    const confirmation = enrollment ? review : timeForm(row, "Review Handler activation");
    confirmation.append(element("p", "Activation files the Handler and applies the starting Bonds and ranks."));
    const pendingPilots = sheet.waiting_for_pilots ?? [];
    const waitingForPilots = pendingPilots.length > 0;
    if (waitingForPilots) confirmation.append(element("p", "Awaiting pilot activation · " + pendingPilots.join(", ")));
    const activate = button(requiredCountersigns ? "Activate approved Handler" : "Activate Handler", async key => {
      await write("persona-activate", {revision: sheet.revision, game_revision: sheet.game_revision, confirmed: true}, key);
      await refresh();
    });
    confirmation.append(activate);
    const waitingForOwners = facilitator && requiredCountersigns > 0
      && decisions.filter(item => item.state === "accepted").length !== requiredCountersigns;
    if (waitingForOwners) confirmation.prepend(element("p", decisions.some(item => item.state === "declined")
      ? "A relationship was declined. Revise that proposal and dispatch it again."
      : pilotCountersigns ? "Waiting for the selected relationship owners to countersign."
      : "Waiting for the selected NPC controllers to answer."));
    const update = () => {
      const changed = JSON.stringify(values()) !== reviewed;
      if (propose) propose.disabled = changed || waitingForPilots;
      activate.disabled = changed || waitingForOwners || waitingForPilots;
    };
    update();
    row.addEventListener("input", update);
    row.addEventListener("change", update);
  }
  if (enrollment) {
    const filed = JSON.stringify(values());
    const reminder = element("p", "Save the draft to review your changes.");
    reminder.hidden = true;
    const synchronize = button("Synchronize Handler sheet", refresh);
    review.prepend(reminder);
    review.append(rules, synchronize);
    const sync = () => {
      synchronize.disabled = JSON.stringify(values()) !== filed;
      reminder.hidden = !synchronize.disabled;
    };
    row.addEventListener("input", sync);
    row.addEventListener("change", sync);
    for (const label of row.querySelectorAll("label")) label.classList.add("field");
  }
}

export async function mountHandlerSheet(contents, feedback, request, current, changed, {facilitator, approvedProfile, activityFetch, artwork}) {
  const root = "/api/campaign-opening/" + (facilitator ? "facilitator-" : "");
  let enrollment;
  if (!facilitator) {
    const dialog = contents.closest("dialog");
    const footer = element("footer");
    const messages = element("div");
    const actions = element("span");
    dialog.classList.add("dialog-with-actions");
    contents.classList.add("dialog-action-body");
    footer.className = "dialog-action-footer handler-sheet-footer";
    actions.className = "handler-sheet-action";
    feedback.className = "terminal-feedback";
    messages.append(feedback);
    footer.append(messages, actions);
    dialog.append(footer);
    enrollment = {section:"dossier", actions};
  }
  let receipt = "";
  const labels = {
    "persona-save": "Handler draft filed.",
    "persona-propose": "Starting relationship requests dispatched.",
    "persona-activate": "Handler sheet active.",
    "persona-notes": "Roleplay notes filed.",
  };
  async function write(route, data, key) {
    if (!current()) throw new Error("Reopen the current campaign's Handler sheet.");
    await request(root + route, {
      method: "POST",
      headers: {"Content-Type": "application/json", "Idempotency-Key": key},
      body: JSON.stringify(data),
    });
    receipt = labels[route];
    changed();
  }
  const button = (label, action, intent) => deskButton(feedback, label, action, intent);
  async function refresh() {
    const setup = await request(root + (facilitator ? "handler-sheet" : "persona-setup"));
    if (!current()) return;
    if (!setup.sheet) throw new Error("Only the current appointed Handler can open this file.");
    const line = element("div");
    line.className = "terminal-line";
    const state = element("span", setup.sheet.activated ? "Active" : setup.sheet.id ? "Draft filed" : "Unfiled");
    state.className = "terminal-state";
    line.append(element("span", facilitator ? "Foundation / Handler registry"
      : setup.sheet.activated ? "Foundation / Personnel records" : "Foundation / Personnel intake"), state);
    contents.replaceChildren(line);
    renderHandlerSheet(contents, setup, {dialog:true, facilitator, activityFetch, approvedProfile, button, write, refresh,
      enrollment, artwork, artworkChanged:changed});
    if (facilitator) contents.append(button("Synchronize Handler sheet", refresh));
    feedback.textContent = receipt;
    receipt = "";
  }
  await refresh();
}

export function mountDirectorDesk(parent, scene, activityFetch, activityShadow = false, liveTrial = false, reviewOnly = false, openNativePlay, picture, openRecordedScene, handlerEnrollment, setupPresentation) {
  const desk = draftScope(element(scene ? "details" : "div"),"director-desk",scene);
  if (scene) desk.append(element("summary", "Director work"));
  const body = element("div");
  if (!scene) body.className = "campaign-setup-flow";
  const status = element("p");
  status.setAttribute("role", "status");
  desk.append(status, body);
  parent.append(desk);
  const sceneHeader = element("section");
  sceneHeader.hidden = true;
  if (scene) desk.before(sceneHeader);
  const root = scene ? "/api/director/" + encodeURIComponent(scene) + "/" : "/api/campaign-opening/";
  const routeId = id => encodeURIComponent(id).replaceAll("%3A", ":");
  let briefingExpanded = false;
  let openWorksheetFor;
  let setupRequest = 0;

  async function read(route, optional = false) {
    const response = await activityFetch(root + route);
    if (optional && [401, 403, 404, 409].includes(response.status)) return null;
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Unable to read scene work.");
    return result;
  }

  function renderShadow(policy, observation, review, signatures) {
    if (!observation) return;
    const row = card(body, liveTrial ? "Private AI review" : "Private shadow review");
    const attendance = observation.attendance_consent === true;
    if (liveTrial && !attendance) row.append(element("p", "Once every human participant consents, eligible in-character turns can be sent to the configured model for private review. Scene records are stored in this campaign."));
    const phase = attendance && observation.phase === "awaiting_consent"
      ? "on hold" : observation.phase.replaceAll("_", " ");
    row.append(element("p", "Scene observation · " + phase));
    if (policy && !liveTrial) {
      row.append(button(policy.enabled ? "Disable campaign observation" : "Enable campaign observation", async key => {
        await write("activity-policy-save", {revision: policy.revision, enabled: !policy.enabled}, key);
        await refresh();
      }));
    }
    if (policy) {
      if (policy.enabled) row.append(button(attendance ? "Enable Handler review" : "Refresh scene consent notice", async key => {
        await write("configure", {revision: observation.policy_revision}, key);
        await refresh();
      }));
    }
    if (observation.policy_revision && !reviewOnly && !attendance) {
      for (const [consent, label] of [[true, "Grant my observation consent"], [false, "Withdraw my observation consent"]]) {
        row.append(button(label, async key => {
          await write("consent", {policy_revision: observation.policy_revision, consent}, key);
          await refresh();
        }));
      }
    }
    if (!review) return;
    if (liveTrial && policy && !policy.enabled) {
      row.append(element("p", "AI assistance is off. Turn it on in Campaign Setup."));
    } else {
      row.append(button("Review eligible batch", async key => {
        const result = await write("activity-review-run", {}, key);
        await refresh();
        if (!result.batch) status.textContent = "No batch is ready.";
      }));
    }
    for (const batch of review.batches) {
      const group = element("details");
      const outcome = batch.model_outcome;
      group.append(element("summary", outcome?.status === "stale"
        ? `Stale batch through event ${batch.frontier}`
        : `Reviewed through event ${batch.frontier}`));
      if (outcome) {
        const label = {
          wait: outcome.pilot ? "AI Pilot stayed silent" : "Handler stayed silent",
          pilot_review: "AI Pilot proposal ready for controller review",
          draft: "Handler draft ready for review",
          world_review: "World proposal ready for review",
          native_signature: "Signature Play flagged for its original controller",
          escalated: "Facilitator review needed",
          rejected: "Model decision rejected",
          failed: "Model call failed",
          stale: "Context changed while reviewing",
        }[outcome.status];
        if (label) group.append(element("p", `${label} · ${outcome.reason.replaceAll("_", " ")}`));
        if (outcome.play) group.append(element("p", handlerPlayTitles[outcome.play] ?? outcome.play));
        if (outcome.status === "native_signature" && outcome.control && signatures?.handler) {
          const pending = outcome.destination === "signature_choice"
            ? signatures.choices.some(item => item.id === outcome.control)
            : outcome.destination === "conditioning_phrase"
            ? signatures.targets.some(item => item.id === outcome.control)
            : outcome.destination === "off_duty_signature" && openNativePlay;
          if (pending) group.append(button("Open assigned Signature Play", async () => {
            if (outcome.destination === "off_duty_signature") {
              await openNativePlay({id:outcome.play, destination:outcome.destination,
                control:outcome.control, target:outcome.target});
              return;
            }
            const row = [...body.querySelectorAll("[data-native-signature]")]
              .find(item => item.dataset.nativeSignature === (
                outcome.destination === "signature_choice" ? outcome.control : "conditioning_phrase"
              ));
            if (!row) throw new Error("Refresh the original Signature Play.");
            if (outcome.destination === "conditioning_phrase") {
              const target = row.querySelector("[data-signature-target]");
              target.value = outcome.control;
              target.dispatchEvent(new Event("change"));
            }
            row.focus();
          }));
        }
        if (outcome.status === "escalated" && outcome.source && !reviewOnly) {
          group.append(button("File facilitator review", async key => {
            const filed = await write("activity-review-refer", {run: batch.run}, key);
            status.textContent = filed.status === "configuration_required"
              ? "Review filed. Awaiting facilitator assignment."
              : "Review filed to the facilitator’s Inbox.";
          }));
        }
      }
      if (batch.initiative) {
        if (batch.initiative.prompt) {
          const heading = batch.initiative.prompt.replaceAll("_", " ");
          const origin = batch.initiative.inspired_by;
          group.append(element("h4", origin ? heading + " · inspired by " + origin : heading));
        }
        group.append(element("p", batch.initiative.opportunity));
        const play = batch.initiative.possible_play;
        if (play) group.append(element("p", `Check native Play · ${play.title}. ${play.trigger}`));
      }
      for (const item of batch.items) {
        const description = item.decision ? `${item.decision.action} · ${item.decision.reason.replaceAll("_", " ")}`
          : item.kind === "completed_play" ? "Completed Play · human GM review" : "Source changed. Review a current batch.";
        group.append(element("p", description));
        for (const fact of item.facts ?? []) group.append(element("p", fact.text));
      }
      row.append(group);
    }
  }

  function renderCanon(canon, booking) {
    const [window, own, knowledge, publication, queue, staffWindow, world, witnesses, briefings] = canon;
    if (booking?.joined && booking.status === "open") {
      const safety = card(body, "Scene safety");
      timeSave(safety, "Pause this scene", "scene-safety", () => ({pause: true}));
      if (booking.paused) timeSave(safety, "Clear my pause", "scene-safety", () => ({pause: false}));
    }
    if (!window && !own && !knowledge && !publication && !queue) return;
    const panel = timeForm(body, "Campaign canon");
    const statementForm = (label, route, sceneWindow) => {
      const labelNode = element("label", "Setting statement");
      const textarea = element("textarea");
      textarea.maxLength = 600;
      labelNode.append(textarea);
      panel.append(labelNode);
      timeSave(panel, label, route, () => ({window: sceneWindow, statement: textarea.value}));
    };
    if (window) statementForm("Submit for canon review", "canon-submit", window);
    for (const proposal of own?.proposals ?? []) {
      if (proposal.window.scene_id === scene)
        panel.append(element("p", `${proposal.status} · ${proposal.statement}`));
    }
    const known = knowledge?.facts ?? [];
    if (known.length) {
      const group = timeForm(panel, "My character’s known facts");
      for (const fact of known) group.append(element("p", `${fact.statement} · ${fact.status.replaceAll("_", " ")}`));
      const active = known.filter(fact => fact.status === "current");
      const reportable = active.filter(fact => fact.method === "witnessed");
      if (window && reportable.length) {
        const [label, fact] = choiceField("Witnessed fact", reportable.map(x => [x.fact_id, x.statement]), "");
        group.append(label);
        timeSave(group, "Report to the Handler", "canon-report", () => ({window, fact: fact.value}));
      }
      if (briefings && active.length) {
        const [label, facts] = choiceField("Briefing facts", active.map(x => [x.fact_id, x.statement]), "");
        facts.options[0].remove();
        facts.multiple = true;
        group.append(label);
        timeSave(group, "Save briefing draft", "canon-briefing", () => ({facts: [...facts.selectedOptions].map(x => x.value)}));
        for (const draft of briefings.drafts) {
          group.append(element("p", draft.needs_review ? `Needs review · ${draft.id}` : `Draft ID · ${draft.id}`));
        }
      }
    }
    if (publication?.facts.length) {
      const group = timeForm(panel, "Published reference");
      for (const fact of publication.facts) group.append(element("p", `${fact.statement} · ${fact.status.replaceAll("_", " ")}`));
    }
    if (queue) {
      const group = timeForm(panel, "Facilitator review");
      for (const proposal of queue.proposals.filter(x => x.status === "pending")) {
        group.append(element("p", proposal.statement));
        for (const [label, approve, published] of [
          ["Approve privately", true, false], ["Approve and publish", true, true], ["Decline", false, false],
        ]) {
          timeSave(group, label, "canon-review", () => ({id: proposal.id, approve, public: published}));
        }
      }
      if (staffWindow) statementForm("Establish private canon", "canon-establish", staffWindow);
      const current = world?.facts.filter(fact => fact.status !== "superseded") ?? [];
      if (current.length) {
        const [label, fact] = choiceField("Established fact", current.map(x => [x.fact_id, x.statement]), "");
        group.append(label);
        const [correction, text] = field("Corrected statement", "");
        text.maxLength = 600;
        draftDestination(text,fact);
        group.append(correction);
        timeSave(group, "Save correction", "canon-correct", () => ({fact: fact.value, statement: text.value}));
        if (staffWindow && witnesses?.pilots.length) {
          const [pilotLabel, pilot] = choiceField("Witness", witnesses.pilots.map(x => [x.id, x.label]), "");
          group.append(pilotLabel);
          timeSave(group, "Record witness", "canon-witness", () => ({window: staffWindow, fact: fact.value, pilot: pilot.value}));
        }
      }
    }
  }

  async function write(route, data, key) {
    const response = await activityFetch(root + route, {
      method: "POST",
      headers: {"Content-Type": "application/json", "Idempotency-Key": key},
      body: JSON.stringify(data),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Scene work could not be saved.");
    return result;
  }

  function button(label, operation, currentIntent) {
    return deskButton(status, label, operation, currentIntent);
  }

  function card(container, title, id = title) {
    const row = draftScope(element("section"),"record",id);
    row.append(element(!scene && container === body ? "h3" : "h4", title));
    container.append(row);
    return row;
  }

  function sessionZeroSave(panel, label, route, values) {
    const action = button(label, async key => {
      if (Array.from(panel.querySelectorAll("input, select, textarea"))
        .some(input => !input.reportValidity())) return;
      await write(route, values(), key);
      await refresh();
      if (["session-zero-plan", "session-zero-plan-vote",
           "session-zero-status-order", "session-zero-wing-placement"].includes(route)) {
        window.dispatchEvent(new Event("campaign-setup-changed"));
      }
    }, () => JSON.stringify(values()));
    action.classList.add("primary");
    panel.append(draftSource(action,panel));
  }

  function handlerPicker(picker, handover = false) {
    const form = element("div");
    form.className = "worksheet-handler-picker";
    const [label, select] = choiceField(
      handover ? "Handler controller" : "Handler",
      picker.options.map(option => [option.id, option.label]),
      picker.current,
    );
    const submit = button(handover ? "Save Handler controller" : "Set Handler", async key => {
      if (!select.value || select.value === picker.current) return;
      if (handover) {
        await write("session-zero-handler-control", {revision:picker.revision, controller:select.value}, key);
      } else await write("session-zero-handler-select", {revision:picker.revision, handler:select.value}, key);
      await refresh();
      if (handover) window.dispatchEvent(new Event("campaign-setup-changed"));
      status.textContent = handover ? "Handler controller filed." : "Handler filed. Reopen the Activity to load its desk.";
    }, () => select.value);
    const sync = () => { submit.disabled = !select.value || select.value === picker.current; };
    select.addEventListener("change", sync);
    sync();
    form.append(label, submit);
    if (handover) form.append(element("p",
      "With HarpyEngine in control, AI Handler replies default to on after connection and campaign approval. Choosing a player keeps the Handler under human control. Changing control preserves Stop and consent settings."));
    return form;
  }

  function worksheetView(result) {
    const record = element("section");
    record.className = "worksheet-record";
    const heading = element("h4", "Campaign and pilot records");
    heading.tabIndex = -1;
    const columns = element("div");
    columns.className = "worksheet-grid";
    const details = element("section");
    const pilots = element("section");
    const info = result.handler;
    details.append(element("h5", "Campaign details"));
    if (!result.handler_controller && result.handler_picker) details.append(handlerPicker(result.handler_picker));
    details.append(campaignFacts([
      ...(result.handler_controller ? [["Current Handler controller", result.handler_controller.label]]
      : result.handler_picker ? [] : [["Handler",
        info ? (info.name || "Player Handler") + (info.kind === "bot" ? " · Bot" : "") : "Unassigned"]]),
      ["Difficulty", result.difficulty],
      ["Human players", result.human_players],
      ["AI players", result.ai_pilots.length],
      ...startingScenarioFacts(result.starting_scenario),
      ...(info?.sheet ? [["Handler sheet", [info.sheet.playbook, handlerSheetStatus[info.sheet.status]]
        .filter(Boolean).join(" · ")]] : []),
    ]));
    const replies = result.reply_connections;
    if (replies && result.ai_pilots.length && !replies.pilots) {
      details.append(element("p",
        "AI Pilot replies are unavailable. Ask the host to check the approved roster, connection and reply setting."));
    }
    if (replies?.handler_ai && !replies.handler) {
      details.append(element("p",
        "AI Handler replies are unavailable. Check the assigned Handler, connection and reply setting before approving them."));
    }
    const goals = element("div");
    goals.className = "worksheet-line";
    goals.append(element("h5", "Short-term goals"),
      recordStatus(result.goals ? (result.plan_approved ? "Approved" : "Draft") : "Not filed",
        {stamp:true}));
    details.append(goals, element("p", result.goals ||
      "Use the pilots’ goals and hooks to agree on a shared objective."));
    if (info?.profile) {
      details.append(element("h5", "Handler profile"),
        element("p", info.profile.playbook),
        element("p", info.profile.appearance),
        element("p", info.profile.personality));
    }
    const pilotHeading = element("div");
    pilotHeading.className = "worksheet-line";
    const count = element("span", result.pilots.filter(pilot => pilot.answers).length +
      " of " + result.pilots.length + " human inputs filed");
    count.className = "campaign-setup-count";
    pilotHeading.append(element("h5", "Pilots"), count);
    const roster = element("ul");
    roster.className = "worksheet-roster";
    roster.append(...result.pilots.map(pilot => worksheetPilot(pilot)),
      ...result.ai_pilots.map(pilot => worksheetPilot(pilot, true)));
    pilots.append(pilotHeading, roster);
    columns.append(details, pilots);
    record.append(heading, columns);
    if (result.introduction) {
      record.append(element("h5", "Cadre introduction"), element("p", result.introduction.text),
        element("p", "First mission opens on Day " + result.introduction.first_mission_day + "."));
    }
    return record;
  }

  function mountWorksheet(row, state) {
    const scope = state.campaign_id;
    let worksheet;
    async function show(focus) {
      const result = await read("session-zero-worksheet");
      if (!row.isConnected || result.campaign_id !== scope) return;
      const next = worksheetView(result);
      if (worksheet) worksheet.replaceWith(next);
      else trigger.after(next);
      worksheet = next;
      openWorksheetFor = scope;
      if (focus) worksheet.querySelector("h4").focus();
    }
    const trigger = button("View group worksheet", () => show(true));
    row.append(trigger);
    if (scope && openWorksheetFor === scope) {
      show(false).catch(error => { if (row.isConnected) status.textContent = error.message; });
    }
  }

  function prepareIntroduction(state) {
    const dialog = element("dialog");
    dialog.className = "activity-dialog terminal-dialog";
    dialog.setAttribute("aria-label", "Prepare Cadre introduction");
    dialog.addEventListener("close", () => dialog.remove(), {once:true});
    const form = draftScope(element("section", undefined, "campaign-setup-flow"),"prepare-introduction");
    const note = element("p");
    note.setAttribute("role", "status");
    let draft = state.intro_ai_suggestion?.id;
    const briefing = textArea(form, "Handler brief", state.intro_ai_suggestion?.text ?? "", 1200);
    const [locationLabel, location] = field("Scene location", "Foundation briefing room");
    location.maxLength = 80;
    const [daysLabel, days] = field("Introductory days", "3");
    days.type = "number";
    days.min = "2";
    days.max = "7";
    days.required = true;
    form.prepend(locationLabel);
    if (!state.single_intro_scene) locationLabel.after(daysLabel);
    const values = () => ({
      revision:state.revision, introduction:briefing.value.trim(),
      ...(state.single_intro_scene ? {} : {days:Number(days.value)}),
      location:location.value.trim(), ...(draft ? {draft} : {}),
    });
    const approve = button("Approve and open scene", async key => {
      if (!briefing.reportValidity() || (!state.single_intro_scene && !days.reportValidity())) return;
      note.textContent = "";
      try {
        const result = await write("session-zero-open", values(), key);
        dialog.close();
        await refresh();
        await openRecordedScene?.(result.room);
      } catch (error) {
        note.textContent = error.message;
        throw error;
      }
    }, () => JSON.stringify(values()));
    approve.classList.add("primary");
    if (state.intro_ai_available) {
      const generate = button("Draft with AI Handler", async key => {
        approve.disabled = true;
        briefing.readOnly = true;
        note.textContent = "Handler drafting…";
        try {
          const result = await write("session-zero-intro-draft", {revision:state.revision}, key);
          if (result.status === "ready") {
            draft = result.id;
            briefing.value = result.text;
            note.textContent = "Draft ready. Edit the brief before approving it.";
          } else {
            note.textContent = result.status === "drafting"
              ? "The draft is still being prepared." : "Draft unavailable. You can write the brief here.";
          }
        } catch (error) {
          note.textContent = error.message;
          throw error;
        } finally {
          briefing.readOnly = false;
          approve.disabled = false;
        }
      });
      form.append(element("p", "A draft request sends the shared worksheet, opening Strain, and Handler profile to the configured Handler model."), generate);
    } else if (state.intro_ai_blocker) form.append(element("p", state.intro_ai_blocker));
    form.append(note, approve, button("Close", () => dialog.close()));
    dialog.append(element("h2", "Prepare Cadre introduction"), form);
    document.body.append(dialog);
    dialog.showModal();
  }

  function renderIntroductionDay(parent, state) {
    if (state.intro_advance_blocker) {
      parent.append(element("p", state.intro_advance_blocker));
      return;
    }
    if (!state.can_advance_introduction) return;
    if (state.intro_ai_available) {
      parent.append(button("Request Handler day proposal", async key => {
        const result = await write("session-zero-day-proposal", {anchor:state.opening_anchor}, key);
        await refresh();
        if (result.status !== "ready") status.textContent = "Handler proposal unavailable.";
      }));
    }
    const proposal = state.intro_ai_suggestion;
    if (proposal) {
      parent.append(element("h5", "Handler day proposal"), element("p", proposal.text),
        recordStatus("Facilitator review"));
    }
    const advance = button(proposal ? "Approve and advance one day" : "Advance one introductory day", async key => {
      await write("session-zero-advance", {
        anchor:state.opening_anchor, ...(proposal ? {proposal:proposal.id} : {}),
      }, key);
      await refresh();
    });
    advance.classList.add("primary");
    parent.append(advance);
  }

  function canOpenPlayerHandlerSheet(state) {
    return state?.profile?.sheet && state.profile.member === state.viewer &&
      state.appointed === state.viewer && handlerEnrollment?.available();
  }

  function renderEnrollmentStatus(state) {
    const status = state.enrollment_status;
    if (!status) return;
    const panel = setupSection(body, "Enrollment Status", "campaign-setup-enrollment-status");
    const setup_revision = state.setup_revision;
    if (status.waiting) panel.append(element("p", status.waiting));
    if (status.pilots) {
      const choices = status.pilots.map(pilot => [pilot.owner, pilot.callsign]);
      const [aceLabel, ace] = choiceField("Starting Ace", choices, status.order[0] ?? choices[0][0]);
      const [dogLabel, dog] = choiceField("Starting Dog", choices, status.order.at(-1) ?? choices.at(-1)[0]);
      const note = element("p");
      note.setAttribute("role", "status");
      const references = new Map(status.pilots.map(({owner, character_revision}) =>
        [owner, {owner, character_revision}]));
      const base = [...new Set([...status.order, ...references.keys()])];
      const wings = () => base.filter(id => id !== ace.value && id !== dog.value);
      const names = new Map(choices);
      const showWings = () => {
        dog.setCustomValidity(ace.value === dog.value ? "Choose distinct pilots for Ace and Dog." : "");
        const placed = wings().map(id => names.get(id));
        note.textContent = placed.length ? "Wings · " + placed.join(", ") : "No Wing seats in this roster.";
      };
      for (const select of [ace, dog]) {
        select.required = true;
        select.addEventListener("change", showWings);
      }
      showWings();
      panel.append(aceLabel, dogLabel, note);
      sessionZeroSave(panel, "Confirm starting Status", "session-zero-status-order", () => ({
        setup_revision, order:[ace.value, ...wings(), dog.value].map(id => references.get(id)),
      }));
    }
    for (const {owner, character_revision, callsign} of status.late_wings ?? []) {
      const row = element("div");
      row.className = "facilitator-entry stamped-row";
      row.append(element("strong", callsign), recordStatus("Wing placement pending", {stamp:true}));
      sessionZeroSave(row, "File Wing placement", "session-zero-wing-placement", () => ({
        setup_revision, pilot:{owner, character_revision},
      }));
      panel.append(row);
    }
  }

  function renderSessionZero(state) {
    const nameFor = id => state.member_names?.[id] ?? "Recruit";
    const missing = Object.entries(state.sheets ?? {}).filter(([,status]) => status !== "attached");
    let next;
    let destination = "campaign-setup-session-zero";
    if (!state.setup_progress && !state.opening && !state.owner_preview) {
      if (!state.members.length && state.can_set_group) next = "Choose the Session Zero group";
      else if (state.is_pilot && missing.some(([id]) => id === state.viewer)) next = "Attach your current pilot sheet";
      else if (state.plan_proposal && !state.plan_approved) {
        const remaining = state.plan_approval_required - state.plan_approvals;
        next = state.can_approve_plan && !state.own_plan_approval ? "Review the campaign plan"
          : state.facilitator ? "Waiting on " + nameFor(state.facilitator) + " to approve the plan"
          : state.shared_campaign_setup ? "Assign a facilitator for plan approval"
          : remaining === 1 ? "One plan approval outstanding" : remaining + " plan approvals outstanding";
        destination = "campaign-setup-plan";
      } else if (missing.length) {
        next = missing.length === 1 ? "Waiting on " + nameFor(missing[0][0]) + "’s sheet"
          : "Waiting on " + missing.length + " pilot sheets";
      } else if (state.can_edit_plan && !state.plan_proposal) {
        next = "File the campaign plan";
        destination = "campaign-setup-plan";
      }
    }
    if (next) {
      const summary = element("a", next + " →");
      summary.className = "campaign-setup-next";
      summary.href = "#" + destination;
      body.append(summary);
    }
    const row = setupSection(body, "Session Zero", "campaign-setup-session-zero");
    if (state.owner_preview) {
      const plan = {approved:"Approved", pending:"Awaiting approval", not_filed:"Not filed"};
      if (state.handler_picker) row.append(handlerPicker(state.handler_picker));
      row.append(
        element("p", state.handler_picker ? "Campaign owner" : "Campaign owner preview · Read only"),
        campaignFacts([
          ...(state.handler_picker ? [] : [["Handler", "HarpyEngine bot"]]),
          ["Session Zero group", state.group_configured ? "Filed" : "Not set"],
          ["Campaign plan", plan[state.plan_status]],
          ["Facilitator", state.facilitator_appointed ? "Appointed" : "Unassigned"],
        ]),
      );
      return;
    }
    if (!state.in_group || !state.members.length) {
      if (state.handler_controller?.options.length) row.append(handlerPicker(state.handler_controller, true));
      else if (state.handler_picker) row.append(handlerPicker(state.handler_picker));
    }
    const revision = state.revision;
    const member = id => id === state.viewer
      ? (state.member_names?.[id] ? state.member_names[id] + " · You" : "You")
      : state.member_names?.[id] ?? "Discord member " + id;
    const isHandler = state.handler_ready === state.viewer;
    if (state.bot_managed) row.append(campaignFacts([["Handler", state.handler_controller?.label ?? "HarpyEngine bot"]]));
    const profile = state.profile;
    const open = state.opening;
    const inIntro = open && (open.single_intro_scene
      ? !state.introduction_room?.archived_at : state.opening_day < open.first_mission_day);
    const control = profile?.control ?? "player";
    function vote(panel, title, route, proposal, approved) {
      sessionZeroSave(panel, (approved ? "Withdraw approval of " : "Approve ") + title,
        route, () => ({proposal, approve: !approved}));
    }
    if (state.can_set_group) {
      const panel = timeForm(row, "Session Zero group");
      const roster = element("div");
      roster.className = "campaign-setup-roster";
      const count = element("output");
      count.className = "campaign-setup-count";
      count.setAttribute("aria-live", "polite");
      row.firstElementChild.after(count);
      panel.append(roster);
      const required = state.bot_managed ? state.required_group_member : state.appointed;
      const choices = state.group_options.map(id => {
        const label = element("label");
        const input = element("input");
        input.type = "checkbox";
        input.checked = state.members.includes(id) || id === required;
        input.disabled = id === required;
        const initials = Array.from(nameFor(id)).slice(0,2).join("").toUpperCase();
        const portrait = element("span", initials);
        portrait.className = "dialogue-portrait";
        portrait.setAttribute("aria-hidden", "true");
        if (state.member_portraits?.[id]) picture?.(portrait, state.member_portraits[id], {decorative:true,fallback:initials});
        label.append(input, portrait, element("span", member(id)));
        const sheet = state.sheets?.[id];
        if (!open && sheet && !state.setup_progress) label.append(element("small", sheet === "attached" ? "Sheet attached" : "Sheet " + sheet));
        roster.append(label);
        return {id, input};
      });
      const showCount = () => { count.textContent = choices.filter(choice => choice.input.checked).length + " selected"; };
      roster.addEventListener("change", showCount);
      showCount();
      if (state.members.length) panel.append(element("p", "Changing the group starts a new approval round."));
      sessionZeroSave(panel, "Save group", "session-zero-group", () => ({
        revision, members: choices.filter(x => x.input.checked).map(x => x.id),
      }));
    }
    if (!open && !state.bot_managed && state.handler_review?.status === "unassigned") {
      row.append(element("p", "No Facilitator is assigned. Ask the campaign owner to run /activity-campaign create with the existing name, channel and role, and select a human Facilitator."));
    }
    if (profile && !state.bot_managed) {
      const handler = card(row, "Handler");
      if (profile.sheet) {
        const sheet = profile.sheet;
        handler.append(campaignFacts([
          ["Played by", member(profile.member)],
          ...(sheet.name ? [["Handler name", sheet.name]] : []),
          ...(sheet.playbook ? [["Handler playbook", sheet.playbook]] : []),
          ["Handler sheet", handlerSheetStatus[sheet.status]],
        ]));
        if (canOpenPlayerHandlerSheet(state)) {
          const link = button(sheet.status === "active" ? "Open Handler sheet" : "Open Handler enrollment",
            () => handlerEnrollment.open(link));
          link.setAttribute("aria-haspopup", "dialog");
          handler.append(link);
        }
      } else {
        handler.append(
          element("p", profile.name + " · " + profile.archetype),
          element("p", (control === "ai" ? "AI-assisted · Reviewed by " : "Played by ") +
            (profile.player_name || member(profile.member))),
          element("p", profile.appearance), element("p", profile.personality),
        );
      }
      if (!open) {
        const review = state.handler_review;
        if (review) {
          if (review.status !== "unassigned") handler.append(element("p", review.status === "approved"
            ? "Approved by Facilitator" : "Awaiting Facilitator approval"));
          if (review.can_decide) sessionZeroSave(handler,
            review.status === "approved" ? "Withdraw Handler approval" : "Approve Handler proposal",
            "session-zero-handler-vote", () => ({
              proposal: state.proposal, appointment: review.appointment, approve: review.status !== "approved",
            }));
        } else {
          handler.append(element("p", state.approvals + "/" + state.members.length + " approvals"));
          vote(handler, "the Handler", "session-zero-handler-vote", state.proposal, state.own_approval);
        }
        if (state.can_appoint) sessionZeroSave(handler, "Appoint approved Handler", "session-zero-appoint", () => ({
          setup_revision: state.setup_revision, proposal: state.proposal, nominee: state.nominee,
        }));
      }
    }
    if (!state.in_group && !state.shared_campaign_setup) return;
    if (state.shared_campaign_setup && !state.can_set_group && state.members.length) {
      row.append(campaignFacts([["Session Zero group", state.members.map(member).join(", ")]]));
    }
    renderEnrollmentStatus(state);
    if (state.in_group && !open && !state.bot_managed) {
      const panel = timeForm(row, profile ? "Edit Handler proposal" : "Propose the Handler");
      const options = state.appointed ? [state.appointed] : state.members;
      const [controllerLabel, controller] = choiceField("Handler controller",
        options.map(id => [id, member(id)]), profile?.member ?? state.appointed);
      const [modeLabel, mode] = choiceField("Who portrays the Handler?",
        [["player", "Player"], ["ai", "AI with human review"]], control);
      const [nameLabel, name] = field("Handler name", profile?.name);
      const [bookLabel, book] = choiceField("Handler playbook",
        state.playbooks.map(value => [value, value]), profile?.archetype);
      for (const input of [controller, mode, book]) input.required = true;
      name.maxLength = 100;
      const details = element("div");
      const aiFields = element("section");
      aiFields.append(nameLabel, bookLabel);
      const appearance = textArea(aiFields, "Appearance", profile?.appearance, 400);
      const personality = textArea(aiFields, "Personality", profile?.personality, 400);
      const playerRecord = element("p", "The selected player’s Handler sheet supplies their character details.");
      const showDetails = () => details.replaceChildren(mode.value === "ai" ? aiFields : playerRecord);
      mode.addEventListener("change", showDetails);
      showDetails();
      panel.append(controllerLabel, modeLabel, details);
      sessionZeroSave(panel, "Save Handler proposal", "session-zero-propose", () => ({
        revision, profile: {member: controller.value, control: mode.value,
          ...(mode.value === "ai" ? {name: name.value.trim(), archetype: book.value,
            appearance: appearance.value.trim(), personality: personality.value.trim()} : {})},
      }));
    }
    if (state.handler_ready === null && !state.bot_managed && !state.shared_campaign_setup) return;
    const sheets = Object.entries(state.sheets ?? {});
    const filings = Object.entries(state.input_status ?? {});
    if (filings.length) {
      const checklist = card(row, "Character Direction");
      checklist.append(element("p", "Pilots can file direction from their profile before or after the introduction."));
      const list = element("dl");
      list.className = "campaign-setup-facts";
      for (const [id, filing] of filings) {
        const entry = element("div");
        entry.className = "campaign-setup-fact stamped-row";
        const stamp = element("dd", filing === "filed" ? "✓ Filed" : "No entry");
        stamp.className = "campaign-setup-input-status";
        stamp.dataset.status = filing;
        entry.append(element("dt", state.status_names?.[id] ?? member(id)), stamp);
        list.append(entry);
      }
      checklist.append(list);
    }
    const sheetSection = state.setup_progress ? setupSection(body, "Pilot sheets", "campaign-setup-sheets") : null;
    if (sheetSection) {
      const {pilot_sheets:human, ai_sheets:ai} = state.setup_progress;
      sheetSection.append(campaignFacts([
        ["Current pilot sheets", human.attached + " of " + human.required + " attached"],
        ...(ai.registered ? [["Registered AI pilots", ai.active + " of " + ai.registered + " active"]] : []),
      ]));
    }
    if (!open || sheetSection) {
      const separateSheets = sheetSection ? sheets : sheets.filter(([id]) => !state.can_set_group || !state.group_options.includes(id));
      const eligible = !open && state.in_group && (state.is_pilot ?? !isHandler);
      const canAttach = eligible && (state.setup_progress?.can_attach_sheet ?? true);
      const attached = state.sheets?.[state.viewer] === "attached";
      const panel = sheetSection ?? (separateSheets.length || canAttach ? card(row, "Pilot sheets") : null);
      if (separateSheets.length) {
        panel.append(campaignFacts(separateSheets.map(([id, value]) => [member(id), "Sheet " + value])));
      }
      if (sheetSection && eligible && !canAttach && !attached) {
        panel.append(element("p", "Complete enrollment and file your sheet review from Pilot Profile."));
      }
      if (canAttach) {
        if (!sheetSection || !attached) {
          sessionZeroSave(panel, "Attach my current sheet", "session-zero-attach", () => ({revision}));
        }
        if (attached && !state.direction_on_profile) {
          const notes = setupSection(body, "My character input", "campaign-setup-input");
          const limit = state.character_notes_limit ?? 400;
          notes.append(element("p", "Up to " + limit.toLocaleString() + " characters per field. "
            + "These notes appear in your group’s Session Zero worksheet."));
          const inputs = characterInput.map(([key, label]) => {
            // HTML counts UTF-16 units. Validate Unicode characters against the engine's limit.
            const input = textArea(notes, label, state.own_notes?.[key], limit * 2, false);
            input.rows = 4;
            const validate = () => input.setCustomValidity([...input.value].length > limit
              ? "Use " + limit.toLocaleString() + " characters or fewer." : "");
            input.addEventListener("input", validate);
            validate();
            return [key, input];
          });
          const values = () => Object.fromEntries(inputs.map(([key, input]) => [key, input.value]));
          const saved = JSON.stringify(values());
          const feedback = element("output");
          feedback.className = "campaign-setup-input-status";
          const updateStatus = () => {
            const dirty = JSON.stringify(values()) !== saved;
            const filed = state.input_status?.[state.viewer] === "filed";
            feedback.textContent = dirty ? "Unsaved changes" : filed ? "✓ Saved" : "Pending";
            feedback.dataset.status = !dirty && filed ? "filed" : "pending";
          };
          notes.append(feedback);
          notes.addEventListener("input", updateStatus);
          updateStatus();
          sessionZeroSave(notes, "Save my input", "session-zero-notes", () => ({
            revision, notes: values(),
          }));
        }
      }
    }
    const worksheet = setupSection(body, "Group worksheet", "campaign-setup-plan");
    if (sheetSection) worksheet.after(sheetSection);
    if (state.handler_controller?.options.length) worksheet.append(handlerPicker(state.handler_controller, true));
    if (state.in_group && state.members.length) mountWorksheet(worksheet, state);
    if (!state.in_group && state.shared_campaign_setup) {
      worksheet.append(element("p", state.members.length
        ? "The Session Zero group drafts the plan and shares character answers here."
        : "The setup organizer files the Session Zero group."));
    }
    const plan = card(worksheet, "Campaign plan");
    const title = value => value[0].toUpperCase() + value.slice(1);
    const players = state.seats?.player_count ?? state.player_count;
    plan.append(
      element("p", title(state.difficulty) + " · " + players + (players === 1 ? " human player" : " human players")),
      element("p", state.difficulty_options[state.difficulty]),
    );
    const scenarioFacts = startingScenarioFacts(state.starting_scenario);
    if (scenarioFacts.length) plan.append(campaignFacts(scenarioFacts));
    if (state.goals) plan.append(element("p", state.goals));
    const pilotName = id => state.status_names?.[id] ?? member(id);
    if (state.starting_status) {
      plan.append(
        element("p", "Starting Ace · " + pilotName(state.starting_status.ace)),
        element("p", "Starting Dog · " + pilotName(state.starting_status.dog)),
      );
      const wings = state.starting_wings ?? [];
      if (wings.length) plan.append(element("p", "Starting Wings · " + wings.map(pilotName).join(", ")));
    }
    if (state.facilitator) plan.append(element("p", (state.bot_managed && !state.plan_approved ? "Proposed facilitator · " : "Facilitator · ") + member(state.facilitator) +
      (state.facilitator === state.handler_ready ? " · Also controls the Handler" :
        state.facilitator_only ? " · Facilitator only" : " · Also plays a Pilot")));
    const canDraftPlan = (state.can_edit_plan ?? isHandler) && !open;
    const canManagePlanSettings = state.can_manage_plan_settings ?? canDraftPlan;
    if (state.plan_proposal && !open) {
      plan.append(element("p", state.facilitator
        ? (state.plan_approved ? "Approved by " : "Awaiting approval from ") + member(state.facilitator)
        : state.shared_campaign_setup
          ? state.plan_approved ? "Approved" : "Awaiting facilitator appointment"
          : state.plan_approvals + "/" + state.plan_approval_required + " plan approvals"));
      if (state.can_approve_plan) {
        const voting = element("div");
        plan.append(voting);
        vote(voting, "the campaign plan", "session-zero-plan-vote", state.plan_proposal, state.own_plan_approval);
      }
    }
    const renderDossier = (pilot, edits = {}) => aiPilotDossierRow(pilot, state, {
      readSheet:async id => {
        const response = await activityFetch("/api/ai-pilot-dossiers/" + id);
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || "Pilot sheet could not be retrieved.");
        return result;
      },
      openEnrollment:(pilot, initialStep) => openAIPilotEnrollment(pilot, activityFetch, refresh, {initialStep}),
      register:async (pilot, key) => {
        const response = await activityFetch("/api/ai-pilot-enrollment/" + pilot.id, {method:"POST",
          headers:{"Content-Type":"application/json", "Idempotency-Key":key},
          body:JSON.stringify({step:"register", payload:{}})});
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || "AI Pilot could not be registered.");
        await refresh();
      },
      removeFiled:async (pilot, callsign, key) => {
        await write("session-zero-ai-pilot-remove", {
          revision, pilot:pilot.id, callsign, context:pilot.removal,
        }, key);
        await refresh();
        window.dispatchEvent(new Event("campaign-setup-changed"));
      },
      ...edits,
    });
    const managePilots = canDraftPlan && canManagePlanSettings;
    const fileDraft = !managePilots && state.can_file_ai_pilot ? async (pilot, key) => {
      await write("session-zero-ai-pilot-draft", {revision, pilot}, key);
      const fields = captureFields(worksheet);
      await refresh();
      const reopened = body.querySelector("#campaign-setup-plan");
      if (reopened) restoreFields(reopened, fields);
      const receipt = element("p", pilot.callsign + " filed for facilitator review.");
      receipt.className = "record-caption";
      receipt.setAttribute("role", "status");
      (reopened?.querySelector(".ai-pilot-roster") ?? body).append(receipt);
      return true;
    } : undefined;
    const plannedPilots = managePilots || fileDraft || state.seats?.ai_pilots.length
      ? mountAIPilotRoster(plan, state, pilotName, renderDossier, {manage:managePilots, fileDraft})
      : null;
    if (canDraftPlan) {
      const panel = timeForm(plan, "Draft campaign plan");
      const facilitator = canManagePlanSettings ? setupChoices("setup-facilitator", "Facilitator",
        state.members.map(id => [id, member(id) + (id === state.handler_ready ? " · Handler controller" : "")]),
        state.facilitator ?? state.handler_ready) : null;
      const facilitatorId = () => facilitator?.querySelector("input:checked")?.value
        ?? state.facilitator ?? "";
      const onlyLabel = element("label", "Facilitator only");
      const only = element("input");
      only.type = "checkbox";
      only.checked = state.facilitator_only === true;
      onlyLabel.prepend(only);
      const difficulty = setupChoices("setup-difficulty", "Difficulty",
        Object.keys(state.difficulty_options).map(key => [key, title(key)]),
        state.difficulty);
      difficulty.classList.add("campaign-setup-difficulty");
      const difficultyId = () => difficulty.querySelector("input:checked")?.value ?? state.difficulty;
      const difficultyNote = element("p", state.difficulty_options[difficultyId()]);
      difficulty.addEventListener("change", () => { difficultyNote.textContent = state.difficulty_options[difficultyId()]; });
      const seatCount = () => state.members.length - Number(!state.bot_managed && control === "ai") - Number(only.checked);
      const seatNote = element("p");
      const updateSeats = () => {
        only.disabled = facilitatorId() === state.handler_ready || state.members.length <= 2;
        if (only.disabled) only.checked = false;
        onlyLabel.hidden = only.disabled;
        const count = seatCount();
        seatNote.textContent = count + " human player " + (count === 1 ? "seat" : "seats") + ".";
      };
      if (facilitator) {
        facilitator.addEventListener("change", updateSeats);
        only.addEventListener("change", updateSeats);
        updateSeats();
        panel.append(facilitator, onlyLabel,
          element("p", "The facilitator reviews AI drafts and can also play a Pilot or control the Handler."));
      }
      panel.append(difficulty, difficultyNote);
      if (facilitator) panel.append(seatNote);
      if (state.shared_campaign_setup) {
        panel.append(element("p", "Changes need a new sign-off from the facilitator.", "record-caption"));
      }
      const startingScenario = state.starting_scenario_options
        ? startingScenarioForm(panel, state) : null;
      let startingStatus;
      if (!state.status_locked) {
        const status = element("fieldset");
        status.append(element("legend", "Starting Status"));
        const [aceLabel, ace] = choiceField("Starting Ace", [], "");
        const [dogLabel, dog] = choiceField("Starting Dog", [], "");
        const note = element("p");
        note.setAttribute("role", "status");
        const registeredAI = (state.ai_enrollment?.pilots ?? []).filter(pilot => pilot.registered)
          .map(pilot => pilot.id);
        const placement = () => [...state.members.filter(id => id !== state.nominee
          && !(only.checked && id === facilitatorId())), ...registeredAI];
        const scored = () => (state.status_recommendation ?? []).filter(row => placement().includes(row.owner));
        function useRecommendation() {
          const ranked = scored();
          ace.value = ranked[0].owner;
          dog.value = ranked.at(-1).owner;
          showWings();
        }
        const useRecommended = button("Use recommended Status", useRecommendation);
        function showWings() {
          const invalid = Boolean(ace.value || dog.value) && (
            !ace.value || !dog.value || ace.value === dog.value);
          ace.setCustomValidity(invalid && (!ace.value || ace.value === dog.value)
            ? "Choose a different pilot for Ace." : "");
          dog.setCustomValidity(invalid && (!dog.value || ace.value === dog.value)
            ? "Choose a different pilot for Dog." : "");
          if (!ace.value || !dog.value || ace.value === dog.value) {
            note.textContent = "Choose distinct pilots for Ace and Dog. The other pilots are Wings.";
            return;
          }
          const ranked = new Set([...scored().map(row => row.owner), ...placement()]);
          const wings = [...ranked].filter(id => id !== ace.value && id !== dog.value);
          note.textContent = wings.length ? "Wings · " + wings.map(pilotName).join(", ") : "No Wing seats in this group.";
        }
        function refreshOptions() {
          const eligible = placement();
          const weights = new Map(scored().map(row => [row.owner, row]));
          for (const control of [ace, dog]) {
            const value = control.value;
            control.replaceChildren(new Option("Choose…", ""),
              ...eligible.map(id => new Option(pilotName(id) + (weights.has(id)
                ? " · Girl " + weights.get(id).girl_weight + " / Frame " + weights.get(id).frame_weight : ""), id)));
            control.value = eligible.includes(value) ? value : "";
          }
          useRecommended.disabled = eligible.length < 2 || weights.size !== eligible.length;
          showWings();
        }
        status.append(aceLabel, dogLabel, useRecommended, note);
        panel.append(status);
        refreshOptions();
        if (state.starting_status) {
          ace.value = state.starting_status.ace;
          dog.value = state.starting_status.dog;
        } else if (!useRecommended.disabled) useRecommendation();
        showWings();
        for (const control of [ace, dog]) control.addEventListener("change", showWings);
        if (facilitator) {
          for (const control of [facilitator, only]) control.addEventListener("change", refreshOptions);
        }
        startingStatus = () => ace.value && dog.value
          ? {starting_status:{ace:ace.value,dog:dog.value}} : {};
      }
      const goals = textArea(panel, "Shared short-term goals", state.goals, 800);
      sessionZeroSave(panel, "Save campaign plan for approval", "session-zero-plan", () => ({
        revision, difficulty: difficultyId(), goals: goals.value,
        ...(facilitator && facilitatorId() ? {
          facilitator: facilitatorId(), facilitator_only: only.checked,
        } : {}),
        ...(managePilots ? {seats: {player_count: seatCount(), ai_pilots: plannedPilots()}} : {}),
        ...startingScenario?.(),
        ...startingStatus?.(),
      }));
    }
    const introduction = state.setup_progress ? setupSection(body, "Cadre introduction", "campaign-setup-intro") : row;
    if (state.can_open_introduction && state.intro_scene_flow) {
      const prepare = button("Prepare introduction", () => prepareIntroduction(state));
      prepare.classList.add("primary");
      introduction.append(prepare);
    } else if (state.can_open_introduction) {
      const launch = timeForm(introduction, "Open the approved introduction");
      const introduction = textArea(launch, "Handler introduction", "", 1200);
      const [daysLabel, days] = field("Introductory days", "3");
      days.type = "number";
      days.min = "2";
      days.max = "7";
      launch.append(daysLabel);
      sessionZeroSave(launch, "Open introduction", "session-zero-open", () => ({
        revision, introduction: introduction.value, days: Number(days.value),
      }));
    }
    if (open) {
      const intro = state.setup_progress ? introduction : card(row, "Cadre introduction");
      intro.append(element("p", open.single_intro_scene
        ? (inIntro ? "End the introductory scene when the group finishes roleplay." : "Introduction closed.")
        : (inIntro
          ? "Roleplay only · Day " + state.opening_day + ". First mission opens on Day " + open.first_mission_day + "."
          : "The first mission can be offered in the Mission Desk.")));
      const room = state.introduction_room;
      if (room) {
        intro.append(button(room.archived_at ? "Open archived introduction" : "Open introduction scene",
          () => openRecordedScene?.(room.id)));
      } else {
        intro.append(element("p", open.introduction));
        for (const post of state.opening_posts ?? []) intro.append(element("p", post.author + " · " + post.text));
        if (state.can_file_introduction) intro.append(button("File introduction in Scenes", async key => {
          const result = await write("session-zero-intro-file", {}, key);
          await refresh();
          await openRecordedScene?.(result.room);
        }));
      }
      if (!state.intro_scene_flow && inIntro && (isHandler || (state.is_pilot ?? true))) {
        const composer = element("div");
        intro.append(composer);
        const text = textArea(composer, "Introductory roleplay", "", 1200);
        sessionZeroSave(composer, "Post roleplay", "session-zero-post", () => ({
          anchor: state.opening_anchor, text: text.value,
        }));
      }
      if (open.single_intro_scene) renderCampaignBible(intro, state);
      else if (!state.intro_scene_flow || room) renderIntroductionDay(intro, state);
      if (state.first_briefing?.offered) {
        intro.append(element("p", "First mission offered."));
        if (state.first_briefing.ai_on && state.first_briefing.paired_ai_ready) {
          intro.append(element("p", "AI GM and Handler enabled. New shared scene text may go to the configured AI provider. Rules reviews still apply."));
        }
      }
      if (state.first_briefing?.ready) renderFirstMissionBriefing(intro, state);
    } else if (state.setup_progress && !state.can_open_introduction) {
      const phase = state.setup_progress.introduction;
      introduction.append(element("p", phase === "complete" ? "The Cadre introduction is complete."
        : phase === "open" ? "The Cadre introduction is under way for the approved group."
        : "The introduction opens after the campaign plan and pilot sheets are ready."));
    }
  }

  function renderOpening(opening) {
    const row = card(body, "Campaign opening");
    if (opening.launched) {
      row.append(element("p", "The campaign opening has been launched."));
      const notes = timeForm(row, "Facilitator opening notes");
      if (opening.draft.gm_pressure) notes.append(element("p", opening.draft.gm_pressure));
      for (const fact of opening.draft.facts) {
        const names = opening.roles.filter(x => fact.known_by.includes(x.id)).map(x => x.label);
        notes.append(element("p", fact.text + " · " + fact.learned_from + " · " + (names.join(", ") || "GM only")));
      }
      return;
    }
    const draft = opening.draft ?? {};
    const [locationLabel, location] = field("Opening location", draft.location);
    const [situationLabel, situation] = field("Opening situation", draft.situation);
    const [choiceLabel, choice] = field("First player decision", draft.first_choice);
    const [pressureLabel, pressure] = field("GM-only pressure", draft.gm_pressure);
    pressure.required = false;
    row.append(locationLabel, situationLabel, choiceLabel, pressureLabel);
    const session = timeForm(row, "Briefing guidance");
    const [toneLabel, tone] = field("Campaign tone", draft.session_zero?.tone);
    const [offscreenLabel, offscreen] = field("What stays offscreen?", draft.session_zero?.offscreen);
    const [fallbackLabel, fallback] = field("Human fallback", draft.session_zero?.human_fallback);
    for (const input of [tone, offscreen, fallback]) input.required = false;
    const initiativeLabel = element("label", "Handler initiative");
    const initiative = element("select");
    for (const value of ["respond when called", "also offer help when needed"]) {
      const opt = element("option", value);
      opt.value = value;
      opt.selected = value === draft.session_zero?.handler_initiative;
      initiative.append(opt);
    }
    initiativeLabel.append(initiative);
    session.append(toneLabel, offscreenLabel, initiativeLabel, fallbackLabel);
    const npcLabel = element("label", "NPC pilots played by their verified controllers");
    const npcPilots = element("select");
    npcPilots.multiple = true;
    for (const role of opening.roles.filter(x => x.kind === "pilot")) {
      const option = element("option", role.label);
      option.value = role.id;
      option.selected = draft.npc_pilots?.includes(role.id) ?? false;
      npcPilots.append(option);
    }
    npcLabel.append(npcPilots);
    row.append(npcLabel, element("p", "Add a Pilot through character setup and join them to the opening scene to assign this role."));
    const facts = element("div");
    const editors = [];
    let nextEditor = 0;
    let changed = () => {};
    row.append(facts);

    function addFact(fact = {}) {
      const editor = draftScope(element("fieldset"),"starting-fact",fact.id ?? nextEditor++);
      editor.append(element("legend", "Starting fact"));
      const [textLabel, factText] = field("Fact to share", fact.text);
      const [sourceLabel, source] = field("How it was learned (GM notes)", fact.learned_from);
      editor.append(textLabel, sourceLabel);
      const recipients = element("select");
      recipients.multiple = true;
      const audience = element("label", "Who knows this? Leave empty for GM only.");
      for (const role of opening.roles) {
        const option = element("option", role.label);
        option.value = role.id;
        option.selected = fact.known_by?.includes(role.id) ?? false;
        recipients.append(option);
      }
      audience.append(recipients);
      const entry = {factText, source, recipients};
      editors.push(entry);
      editor.append(audience, button("Remove fact", () => {
        editors.splice(editors.indexOf(entry), 1);
        editor.remove();
        changed();
      }));
      facts.append(editor);
    }

    for (const fact of draft.facts ?? []) addFact(fact);
    if (opening.stale_audience) {
      row.append(element("p", "The cast has changed. Review each audience before saving again."));
    }
    const fields = () => ({
      location: location.value, situation: situation.value, first_choice: choice.value,
      gm_pressure: pressure.value,
      npc_pilots: Array.from(npcPilots.selectedOptions, option => option.value),
      session_zero: {
        tone: tone.value, offscreen: offscreen.value, handler_initiative: initiative.value,
        human_fallback: fallback.value,
      },
      facts: editors.map(({factText, source, recipients}) => ({
        text: factText.value, learned_from: source.value,
        known_by: Array.from(recipients.selectedOptions, option => option.value),
      })),
    });
    row.append(button("Add starting fact", () => {
      if (editors.length >= 16) throw new Error("An opening can include up to 16 facts.");
      addFact();
      changed();
    }), button("Save opening draft", async key => {
      if (Array.from(row.querySelectorAll("input")).some(input => !input.reportValidity())) return;
      await write("opening-save", {revision: opening.revision, draft: fields()}, key);
      await refresh();
    }, () => JSON.stringify(fields())));

    if (opening.draft) {
      const preview = card(row, "Who knows what");
      preview.append(element("p", "The opening location, situation and first decision are planned for the full cast."));
      for (const role of opening.previews) {
        const list = element("ul");
        for (const fact of role.facts) list.append(element("li", fact));
        preview.append(element("h5", role.label), role.facts.length ? list : element("p", "No assigned facts."));
      }
      for (const blocker of opening.blockers) preview.append(element("p", blocker));
      if (!opening.blockers.length) {
        const launch = button("Launch reviewed opening", async key => {
          await write("opening-launch", {review: opening.review}, key);
          await refresh();
        });
        const confirm = timeForm(preview, "Review & launch");
        confirm.append(element("p", "Launch publishes the saved draft to the approved cast."), launch);
        // Compare the live fields with the reviewed values in their form order.
        const reviewedFields = JSON.stringify(fields());
        changed = () => { launch.disabled = JSON.stringify(fields()) !== reviewedFields; };
        row.addEventListener("input", changed);
      }
    }
  }

  function renderBrief(brief) {
    const row = card(body, "Your opening brief");
    row.append(element("p", brief.location), element("p", brief.situation), element("p", brief.first_choice));
    for (const role of brief.roles) {
      if (!role.facts.length) continue;
      const list = element("ul");
      for (const fact of role.facts) list.append(element("li", fact));
      row.append(element("h5", role.label), list);
    }
    const settings = brief.session_zero;
    const agreement = card(row, "Session Zero notes");
    if (settings.tone) agreement.append(element("p", "Tone · " + settings.tone));
    if (settings.offscreen) agreement.append(element("p", "Offscreen · " + settings.offscreen));
    agreement.append(element("p", "Handler · " + settings.handler_initiative));
    if (settings.human_fallback) agreement.append(element("p", "Human fallback · " + settings.human_fallback));
  }

  const timeSlots = [["morning", "Morning"], ["afternoon", "Afternoon"], ["night", "Night"]];
  const slotText = position => `Day ${position.day} · ${position.slot}`;
  const minuteText = minute => `${String(Math.floor(minute / 60)).padStart(2, "0")}:${String(minute % 60).padStart(2, "0")}`;

  function timeField(parent, label) {
    const [row, input] = field(label, "");
    input.type = "time";
    parent.append(row);
    return () => {
      if (!/^\d\d:\d\d$/.test(input.value)) throw new Error("Enter a fictional time.");
      const [hour, minute] = input.value.split(":").map(Number);
      return hour * 60 + minute;
    };
  }

  function positionFields(parent, label, at) {
    const [dayLabel, day] = field(`${label} day`, at?.day);
    day.type = "number";
    day.min = "1";
    const [slotLabel, slot] = choiceField(`${label} slot`, timeSlots, at?.slot);
    parent.append(dayLabel, slotLabel);
    return () => ({day: Number(day.value), slot: slot.value});
  }

  function timeForm(parent, label) {
    const panel = draftScope(element(scene ? "details" : "section"),label);
    panel.append(element(scene ? "summary" : "h4", label));
    parent.append(panel);
    return panel;
  }

  function timeSave(parent, label, route, values) {
    const action = button(label, async key => {
      const result = await write(route, values(), key);
      await refresh();
      if (result.reason) status.textContent = "Waiting for the Handler to review the timing.";
      if (result.action_id) status.textContent = "Timed Play opened. Continue with the scene’s Play controls.";
    }, () => {
      try { return JSON.stringify(values()); } catch { return ""; }
    });
    parent.append(draftSource(action,parent));
  }

  function renderCalendar(row, view, controls) {
    if (view.mode === "legacy") {
      if (!controls) return;
      const form = timeForm(row, "Set the fictional calendar");
      const [title, chapter] = field("Opening chapter", "");
      const position = positionFields(form, "Opening", {day: 1, slot: "morning"});
      form.append(title);
      timeSave(form, "Initialize calendar", "time-initialize", () => ({anchor: {chapter: chapter.value, position: position()}}));
      return;
    }
    row.append(element("p", `${view.anchor.chapter} · ${slotText(view.anchor.position)}`));
    for (const booking of view.scenes) {
      const line = [booking.chapter, booking.location, `${slotText(booking.start)} to ${slotText(booking.end)}`,
        booking.status, booking.dependency_pending ? "Waiting for required outcomes" : null].filter(Boolean).join(" · ");
      row.append(element("p", line));
      for (const entry of booking.entries) row.append(element("p", entry.account));
      if (booking.status === "late" && (booking.joined || controls)) {
        const form = timeForm(row, "Late debrief");
        draftScope(form,"late-debrief",booking.id,booking.late_cut);
        const [entryLabel, entry] = field("Debrief account", "");
        form.append(entryLabel);
        const submission = kind => ({scene: booking.id, cut: booking.late_cut, entry: {kind, account: entry.value}});
        timeSave(form, "Request review", "time-late", () => submission("uncertain"));
        if (controls) {
          timeSave(form, "Record narration", "time-late", () => submission("narration"));
          timeSave(form, "Close late debrief", "time-late-close", () => ({scene: booking.id, cut: booking.late_cut}));
        }
      }
    }
    if (!controls) return;
    const scenes = [...view.unscheduled_scenes, ...view.scenes.filter(s => ["open", "scheduled"].includes(s.status))];
    if (scenes.length && controls.pilots.length) {
      const form = timeForm(row, "Schedule a scene");
      const [selectLabel, select] = choiceField("Scene to schedule", scenes.map(s => [s.id, s.chapter ?? `Channel ${s.channel}`]), "");
      const [pilotsLabel, pilots] = choiceField("Scheduled Pilots", controls.pilots.map(p => [p.id, p.label]), "");
      pilots.options[0].remove();
      pilots.multiple = true;
      const [lateLabel, late] = field("Allow a late debrief", "");
      late.type = "checkbox";
      const [locationLabel, location] = field("Scene location", "");
      location.maxLength = 100;
      const dependencies = element("textarea");
      const bookingDraft = () => draftScope(form,"scene-booking",select.value);
      const dependencyLabel = element("label", "Required receipts, one per line as choice:id, work:id, play_receipt:id, or fact:id");
      dependencyLabel.append(dependencies);
      select.addEventListener("change", () => {
        const booking = scenes.find(item => item.id === select.value);
        location.value = booking?.location ?? "";
        dependencies.value = (booking?.requires ?? []).map(item => `${item.kind}:${item.id}`).join("\n");
        bookingDraft();
      });
      bookingDraft();
      form.append(selectLabel, pilotsLabel, locationLabel, dependencyLabel);
      const start = positionFields(form, "Scene starts", view.anchor.position);
      const end = positionFields(form, "Scene ends", view.anchor.position);
      form.append(lateLabel);
      timeSave(form, "Save scene booking", "time-schedule", () => {
        const booking = scenes.find(s => s.id === select.value);
        if (!booking) throw new Error("Choose a scene to schedule.");
        const requires = dependencies.value.split("\n").map(line => line.trim()).filter(Boolean).map(line => {
          const colon = line.indexOf(":");
          if (colon < 1 || colon === line.length - 1) throw new Error("Enter a receipt type and its ID.");
          return {kind: line.slice(0, colon), id: line.slice(colon + 1)};
        });
        return {scene: booking.id, channel: booking.channel, revision: booking.scene_revision ?? booking.revision,
          anchor: view.anchor_receipt, plan: {start: start(), end: end(),
            participants: [...pilots.selectedOptions].map(p => p.value), allow_late_narration: late.checked,
            location: location.value.trim() || null, requires}};
      });
    }
    const form = timeForm(row, "Review a chapter cut");
    const position = positionFields(form, "Cut to", view.anchor.position);
    const [title, chapter] = field("Next chapter", view.anchor.chapter);
    const review = element("div");
    form.append(title, button("Preview chapter cut", async key => {
      const cut = {target: {chapter: chapter.value, position: position()}};
      const preview = await write("time-preview", {cut}, key);
      review.replaceChildren();
      for (const blocker of preview.blockers) {
        review.append(element("p", blocker.kind.replaceAll("_", " ") + (blocker.id ? ` · ${blocker.id}` : "")));
      }
      if (!preview.blockers.length) timeSave(review, "Confirm chapter cut", "time-cut", () => ({cut, token: preview.token}));
    }), review);
    form.addEventListener("input", () => review.replaceChildren());
  }

  const timingLabels = {
    unknown_duration: "Decide how long the option takes",
    unknown_consequence: "Define the missed-cutoff consequence",
    missed_cutoff: "Missed cutoff",
  };

  function renderTimingReviews(parent, items) {
    if (!items?.length) return;
    const group = card(parent, "Timing review");
    for (const item of items) {
      const work = element("section");
      work.append(element("h5", timingLabels[item.kind]),
        element("p", item.kind === "missed_cutoff"
          ? `${minuteText(item.from_minute)} to ${minuteText(item.minute)} · Cutoff ${minuteText(item.deadline)}`
          : `${minuteText(item.minute)} · Waiting for the Handler`));
      const proof = timeForm(work, "Source receipt");
      proof.append(element("code", item.source_receipt));
      if (item.kind === "missed_cutoff") {
        work.append(element("p", item.consequence));
        timeSave(work, "Acknowledge cutoff", "time-acknowledge", () => ({scene: item.scene_id, source_receipt: item.source_receipt}));
      } else {
        if (item.option_label) work.append(element("p", item.option_label));
        if (item.attempted_minute !== null) work.append(element("p", `Proposed arrival ${minuteText(item.attempted_minute)}`));
      }
      group.append(work);
    }
  }

  function renderMissionClock(row, view, controls) {
    const clock = view.mission_timing;
    if (!clock) {
      const mission = controls?.active_mission;
      const rooms = view.scenes.filter(s => s.status === "open");
      if (!mission || !rooms.length) return;
      const form = timeForm(row, "Open a timed mission scene");
      const [roomLabel, room] = choiceField("Timed scene", rooms.map(s => [s.id, `${s.chapter} · ${slotText(s.start)}`]), "");
      form.append(roomLabel);
      const minute = timeField(form, "Clock starts");
      const deadline = timeField(form, "Deadline time");
      const [boundaryLabel, boundary] = choiceField("Cutoff", [["before", "Before this time"], ["by", "By this time"]], "before");
      const [labelRow, label] = field("Deadline label", "");
      form.append(boundaryLabel, labelRow);
      timeSave(form, "Open mission clock", "time-open", () => {
        const selected = rooms.find(s => s.id === room.value);
        if (!selected) throw new Error("Choose an open scheduled scene.");
        return {mission: mission.id, revision: mission.revision, channel: selected.channel, scene: selected.id,
          anchor: view.anchor_receipt, start: {minute: minute(), deadline: {minute: deadline(), boundary: boundary.value, label: label.value}}};
      });
      return;
    }
    const head = `${minuteText(clock.minute)} · ${clock.deadline.label} ${clock.deadline.boundary} ${minuteText(clock.deadline.minute)}`;
    row.append(element("h5", "Mission clock"), element("p", `${head} · ${clock.deadline_status.replaceAll("_", " ")}`));
    if (clock.consequence_receipt) row.append(element("p", clock.deadline.consequence));
    if (clock.ruling) row.append(element("p", clock.ruling.reason.replaceAll("_", " ")));
    const own = clock.options.filter(option => option.pilot === view.viewer);
    const chosen = own.some(option => clock.selected.some(choice => choice.option === option.id));
    for (const option of own) {
      const picked = clock.selected.find(choice => choice.option === option.id);
      const quote = option.arrival_minute === null ? "Duration needs review" : `${option.estimated ? "Estimated arrival" : "Arrival"} ${minuteText(option.arrival_minute)}`;
      row.append(element("p", `${option.label} · ${quote}${picked ? " · Selected" : ""}`));
      if (!clock.ruling && !chosen) {
        timeSave(row, `Choose ${option.label}`, "time-choose", () => ({id: clock.id, menu: clock.menu_receipt, option: option.id}));
      }
      if (picked && option.play) {
        const play = timeForm(row, "Begin timed Keep Your Head");
        const [contextLabel, context] = field("Describe what you do", "");
        const [heatLabel, heat] = field("Heat to spend", 0);
        heat.type = "number";
        play.append(contextLabel, heatLabel);
        timeSave(play, "Confirm and open native Play", "time-begin-play", () => ({channel: clock.channel,
          sheet_revision: view.sheet_revision, selection: picked.receipt, context: context.value, heat: Number(heat.value)}));
        timeSave(play, "Withdraw timed choice", "time-withdraw", () => ({id: clock.id, selection: picked.receipt}));
      }
    }
    if (!controls) return;
    const ruling = view.timing_ruling;
    if (ruling) {
      const link = element("a", timingLabels[ruling.kind]);
      link.href = "#" + ruling.next_action;
      link.addEventListener("click", () => document.getElementById(ruling.next_action)?.setAttribute("open", ""));
      row.append(link);
    }
    const revision = () => ({id: clock.id, revision: clock.revision});
    if (!clock.deadline.consequence) {
      const form = timeForm(row, "Define the missed-deadline consequence");
      form.id = "define_consequence";
      const [label, answer] = field("Fictional consequence", "");
      form.append(label);
      timeSave(form, "Save consequence", "time-consequence", () => ({...revision(), account: answer.value}));
    }
    if (!clock.selected.length && controls.clock_pilots.length) {
      const form = timeForm(row, "Publish Pilot options");
      form.id = "publish_options";
      const [modeLabel, mode] = choiceField("Exchange", [["single", "One Pilot"], ["parallel", "Parallel Pilots"]], "single");
      const list = element("div");
      const choices = controls.pilots.filter(p => controls.clock_pilots.includes(p.id)).map(p => [p.id, p.label]);
      const options = [];
      const add = () => {
        const id = crypto.randomUUID();
        const group = element("fieldset");
        const [pilotLabel, pilot] = choiceField("Option Pilot", choices, "");
        const [labelRow, label] = field("Option", "");
        const [minutesLabel, minutes] = field("Option minutes", "");
        minutes.type = "number";
        const [estimateLabel, estimate] = field("Estimated duration", "");
        estimate.type = "checkbox";
        const [playLabel, play] = field("Use Keep Your Head", "");
        play.type = "checkbox";
        group.append(pilotLabel, labelRow, minutesLabel, estimateLabel, playLabel);
        list.append(group);
        options.push(() => ({id, pilot: pilot.value, label: label.value, minutes: minutes.value === "" ? null : Number(minutes.value),
          estimated: estimate.checked, play: play.checked ? "keep_your_head" : null}));
      };
      add();
      form.append(modeLabel, list, button("Add option", async () => { if (options.length < 25) add(); }));
      timeSave(form, "Publish options", "time-publish", () => ({...revision(), options: {mode: mode.value, available: options.map(read => read())}}));
    }
    if (clock.mode === "parallel" && clock.selected.length) {
      const form = timeForm(row, "Resolve the parallel exchange");
      const minute = timeField(form, "Common ending time");
      const [label, account] = field("What brought the Pilots back together", "");
      form.append(label);
      timeSave(form, "Confirm parallel ending", "time-rejoin", () => ({...revision(), rejoin: {minute: minute(), account: account.value}}));
    }
    timeSave(row, "Close mission clock", "time-close", revision);
  }

  function renderPersona(setup, approvedProfile, linkedSheet) {
    for (const request of setup.requests.filter(x => x.kind !== "handler_creation" && !x.stale)) {
      const row = card(body, request.label);
      if (!request.actionable) {
        row.append(element("p", "Waiting for " + request.assignee + " to answer."));
        continue;
      }
      row.append(button("Review starting relationship", async () => {
        const review = await read("persona-agreement/" + routeId(request.id));
        const choice = review.proposal.bond ?? review.proposal.relationship;
        const response = element("div");
        response.append(element("p", choice.history));
        if (choice.rank) response.append(element("p", `Starting rank · ${choice.rank}. Bond depth · ${choice.depth}`));
        if (review.proposal.phrases?.length) response.append(element("p", review.proposal.phrases.join(", ")));
        for (const [accept, label] of [[true, "Accept relationship"], [false, "Decline relationship"]]) {
          const action = button(label, async key => {
            await write("persona-answer", {id: request.id, revision: review.revision, accept}, key);
            await refresh();
          });
          action.disabled = !review.can_answer;
          response.append(action);
        }
        row.replaceChildren(response);
      }));
    }
    if (setup.sheet && handlerEnrollment) {
      if (linkedSheet || !handlerEnrollment.available()) return;
      const row = card(body, "Handler character sheet");
      const link = button(setup.sheet.activated ? "Open Handler sheet" : "Open Handler enrollment",
        () => handlerEnrollment.open(link, approvedProfile));
      link.setAttribute("aria-haspopup", "dialog");
      row.append(link);
    } else renderHandlerSheet(body, setup, {scene, activityFetch, approvedProfile, button, write, refresh});
  }

  function renderPilotDossiers(options, work) {
    const pending = work.dossiers.filter(item => item.generated_pilot);
    if (!options.attached?.length && !pending.length && (!options.pilots.length || !options.actors.length)) return;
    const row = card(body, "AI Pilot dossiers");
    for (const owned of options.attached ?? []) {
      row.append(button("Edit portrayal · " + owned.label, () =>
        openSheetPortrayal({activityFetch, scene, kind:"pilot", actorToken:owned.token})));
    }
    if (options.pilots.length && options.actors.length) {
      const form = element("section");
      form.append(element("h5", "Attach a planned Pilot"));
      row.append(form);
      if (liveTrial) form.append(element("p", "Individual voice keeps the filed portrayal. Other drafts may use Handler suggestions. The controller reviews each draft."));
      const [pilotLabel, pilot] = choiceField("Approved AI Pilot", []);
      const [actorLabel, actor] = choiceField("Your character in this scene",
        options.actors.map(item => [item.actor.entity, item.label]));
      pilot.required = actor.required = true;
      const selected = () => options.actors.find(item => item.actor.entity === actor.value);
      function filter() {
        const allowed = selected()?.eligible_pilots ?? [];
        pilot.replaceChildren(new Option("Choose…", ""),
          ...allowed.map(callsign => new Option(callsign, callsign)));
      }
      actor.addEventListener("change", filter);
      form.append(actorLabel, pilotLabel);
      const values = () => ({
        actor: selected()?.actor,
        version: selected()?.version ?? 0,
        origin: {plan: options.plan, callsign: pilot.value},
      });
      const prepare = button("Prepare dossier for review", async key => {
        if (!actor.reportValidity() || !pilot.reportValidity()) return;
        status.textContent = "Preparing personnel dossier…";
        const receipt = await write("pilot-dossier-propose", values(), key);
        await refresh();
        status.textContent = receipt.portrayal_status === "preparing"
          ? "Dossier preparation is in progress. Refresh Director work to check its status."
          : "Dossier ready for controller review.";
      }, () => JSON.stringify(values()));
      prepare.classList.add("primary");
      form.append(prepare);
    }
    for (const item of pending) {
      const panel = card(row, "Pilot dossier review");
      if (item.status !== "awaiting_controller_confirmation") {
        panel.append(element("p", "The actor or scene changed. Prepare a fresh dossier."));
        continue;
      }
      panel.append(alternatePopup("Review Pilot dossier", async (file, save) => {
        const review = await read("dossier-review/" + routeId(item.id));
        const profile = review.profile;
        const traits = profile.pilot_portrayal;
        const fields = [
          ["Girl / Frame", [traits?.girl_playbook, traits?.frame_playbook].filter(Boolean).join(" / ")],
          ["Background", profile.background], ["Voice", profile.voice],
          ["Individual voice", traits?.voice_mode === "sheet-v1" ? "Use the written portrayal" : ""],
          ["Behavior", profile.behavior], ["Under pressure", profile.reaction_tendencies.join(" · ")],
          ["Values", profile.values.join(" · ")], ["Fears", profile.fears.join(" · ")],
          ["Contradictions", profile.contradictions.join(" · ")], ["When they step in", traits?.initiative],
        ];
        file.append(element("h3", review.pilot_origin.callsign),
          element("p", review.portrayal_source === "handler" ? "Handler draft" : "Approved plan draft"));
        for (const [label, value] of fields) if (value) file.append(element("p", label + " · " + value));
        save("Confirm Pilot dossier", "dossier-confirm", () => ({id: item.id}), () => true);
      }));
    }
  }

  function renderCampaignBible(parent, state) {
    const bible = state.campaign_bible;
    if (!bible) return;
    const panel = card(parent, "Campaign bible");
    panel.append(element("p", "New Activity introductions use the configured AI for a private campaign proposal. This includes the final intro and selected sheet fields. You can opt out before the scene closes."));
    sessionZeroSave(panel, bible.consent ? "Exclude my intro and sheet sources" : "Allow my intro and sheet sources",
      "session-zero-bible-consent", () => ({scene:state.opening.scene, allow:!bible.consent}));
    panel.append(element("p", "Story sources include your goal, story hook and desired spotlight. "
      + "A shared starting Bond history and its current depth are excluded if either pilot opts out. "
      + "The model and private reviewers can use these sources for the Bible and later plans. "
      + "Changing permission invalidates the previous review."));
    sessionZeroSave(panel, bible.shares_hooks ? "Stop sharing story sources" : "Allow intro, sheets and story sources",
      "session-zero-bible-consent", () => ({scene:state.opening.scene, allow:true, hooks:!bible.shares_hooks, cast_bonds:!!bible.shares_cast_bonds}));
    panel.append(element("p", "NPC and Handler Bonds can share the linked, revealed NPC’s name and role, your starting perspective, accepted Handler history and current depths with the Director model and private reviewers. Either participant can exclude a shared history. Changing permissions invalidates the review."));
    sessionZeroSave(panel, bible.shares_cast_bonds ? "Stop sharing NPC and Handler Bonds" : "Allow intro, sheets and NPC / Handler Bonds",
      "session-zero-bible-consent", () => ({scene:state.opening.scene, allow:true, hooks:!!bible.shares_hooks, cast_bonds:!bible.shares_cast_bonds}));
    const status = {
      awaiting_close:"Waiting for the authorized scene close.",
      awaiting_review:"The intro is closed. Any invitation for you will appear in Missions and your Inbox.",
      queued:"The intro closed. The campaign bible is queued.",
      running:"Preparing the private campaign bible.",
      unavailable:"The model could not prepare a valid bible. Check the campaign AI settings and retry.",
      retry:"The previous generation did not finish. You can retry.",
      draft:"The campaign bible is ready for private review.",
      ready:"Campaign bible reviewed. The Handler can prepare the first mission offer.",
    };
    panel.append(element("p", bible.reason ?? status[bible.status]));
    if (bible.can_retry) sessionZeroSave(panel, "Generate campaign bible", "session-zero-bible-retry", () => ({}));
    if (!bible.draft) return;
    const proposal = bible.draft;
    const mission = proposal.first_mission;
    panel.append(element("h4", "Proposed first mission"));
    panel.append(campaignFacts([
      ["Objective", mission.objective], ["Opening situation", mission.opening_situation],
      ["Location or contact", mission.location_or_contact], ["Stakes", mission.stakes],
      ["First decision", mission.immediate_choice], ["Briefing options", mission.briefing_options.join(" · ")],
      ["Approaches", mission.approaches.join(" · ")], ["Way out", mission.way_out],
      ["End condition", mission.end_condition], ["Sources", mission.sheet + " · " + mission.intro],
    ]));
    if (proposal.direction) missionDirection(panel, proposal.direction);
    for (const hook of proposal.hooks ?? []) {
      const source = bible.sources.character_sources?.find(item => item.ref === hook.source);
      if (!source) continue;
      panel.append(element("h4", source.cast.join(" / ") + " · " + hook.kind),
        campaignFacts([["Sources", hook.source + " · " + hook.intro],
          ["Approved input", source.notes ? Object.values(source.notes).join(" · ") : source.history + " · Depth " + source.depth],
          ["When", hook.trigger], ["Opportunity", hook.opportunity],
          ["Potential payoff", hook.payoff], ["Boundary", hook.boundary]]));
    }
    panel.append(element("h4", "Proposed themes"));
    for (const theme of proposal.themes) {
      panel.append(element("p", theme.tension + " " + theme.counterpoint + " (" + theme.sheet + ", " + theme.intro + ")"));
    }
    panel.append(element("h4", "Flexible arcs"));
    for (const arc of proposal.arcs) {
      panel.append(campaignFacts([
        ["Opening", arc.trigger], ["Player decision", arc.player_choice],
        ["Possible consequences", arc.possible_consequences.join(" · ")],
        ["If declined", arc.if_declined], ["Sources", arc.sheet + " · " + arc.intro],
      ]));
    }
    const sources = element("details");
    sources.append(element("summary", "Source statements and sheet fields"));
    for (const sheet of bible.sources.characters) {
      sources.append(element("p", sheet.ref + " · " + sheet.callsign + " · "
        + sheet.girl_playbook + " · " + sheet.frame_playbook));
    }
    for (const line of bible.sources.finalized_intro) {
      sources.append(element("p", line.ref + " · " + line.speaker + " said: " + line.statement));
    }
    panel.append(sources);
    if (bible.status === "draft") {
      sessionZeroSave(panel, "Approve bible for mission preparation", "session-zero-bible-approve",
        () => ({draft:bible.receipt}));
    }
  }

  function renderFirstMissionBriefing(parent, state) {
    const view = state.first_briefing;
    const section = card(parent, "First mission briefing");
    if (view.review) {
      section.append(element("p", view.review.objective),
        element("p", view.pilots.filter(pilot => view.review.pilots.includes(pilot.id))
          .map(pilot => pilot.name).join(", ")));
      const enable = element("input");
      enable.type = "checkbox";
      if (view.paired_ai_ready && !view.ai_on) {
        enable.checked = true;
        const label = element("label", "Enable AI GM and Handler after the offer");
        label.prepend(enable);
        section.append(label, element("p", "New shared scene text may go to the configured AI provider. Rules reviews still apply."));
      } else if (!view.paired_ai_ready) {
        section.append(element("p", "Configure both models in AI setup to enable the AI GM and Handler."));
      }
      section.append(button("Offer approved briefing", async key => {
        await write("session-zero-briefing-offer", {review: view.review.id, enable_ai: enable.checked}, key);
        await refresh();
      }, () => String(enable.checked)));
    }
    const review = button(view.review ? "Revise briefing" : "Review first mission briefing", () => {
      const dialog = element("dialog");
      dialog.className = "activity-dialog terminal-dialog";
      dialog.setAttribute("aria-label", "Review first mission briefing");
      dialog.addEventListener("close", () => dialog.remove(), {once: true});
      const note = element("p");
      note.setAttribute("role", "status");
      const form = draftScope(element("section"),"first-mission",state.opening_anchor);
      if (state.opening?.single_intro_scene) {
        form.append(element("p", "The selected Pilots will see this objective. Include what changed in the intro, why it matters now and their first decision. Leave private notes out."));
      }
      const objective = textArea(form, "First mission objective",
        view.review?.objective ?? view.proposed_objective, 1200);
      const recipients = element("fieldset");
      recipients.append(element("legend", "Pilots receiving the offer"));
      const checks = view.pilots.map(pilot => {
        const label = element("label", pilot.name);
        const input = element("input");
        input.type = "checkbox";
        input.checked = view.review?.pilots.includes(pilot.id) ?? true;
        label.prepend(input);
        recipients.append(label);
        return {input, id: pilot.id};
      });
      const values = () => ({
        anchor: state.opening_anchor, objective: objective.value.trim(),
        pilots: checks.filter(pilot => pilot.input.checked).map(pilot => pilot.id),
      });
      const close = element("button", "Close");
      close.type = "button";
      close.addEventListener("click", () => dialog.close());
      const approve = button("Approve briefing", async key => {
        if (!objective.reportValidity()) return;
        if (!values().pilots.length) {
          note.textContent = "Select at least one Pilot.";
          return;
        }
        try {
          await write("session-zero-briefing-review", values(), key);
          dialog.close();
          await refresh();
        } catch (error) {
          note.textContent = error.message;
        }
      }, () => JSON.stringify(values()));
      form.append(recipients, approve, close, note);
      dialog.append(element("h2", "Review first mission briefing"), form);
      document.body.append(dialog);
      dialog.showModal();
    });
    review.disabled = !view.pilots.length;
    section.append(review);
  }

  function renderOwn(work) {
    const owned = card(body, "Your pending decisions");
    if (work.next_plan?.status === "ready") {
      const next = timeForm(owned, "Prepare a character's next move");
      next.append(element("p", work.next_plan.text), element("p", work.next_plan.why));
      for (const [decision, label] of [["prepare", "Prepare"], ["decline", "Decline"]]) {
        timeSave(next, label, "front-preparation", () => ({move: work.next_plan.id, decision}));
      }
    }
    if (work.gm_requests?.length) {
      const rules = timeForm(body, "Private GM requests");
      for (const request of work.gm_requests) {
        rules.append(element("p", request.text));
        if (request.reply) rules.append(element("p", request.reply));
        else timeSave(rules, "Get GM answer", "gm-answer", () => ({
          source: request.source, revision: request.revision,
        }));
      }
    }
    for (const item of work.declarations.filter(row => row.keep)) {
      const declaration = timeForm(owned, "Keep Your Head");
      draftScope(declaration,"keep-declaration",item.id);
      declaration.append(element("p", item.keep.intent));
      const [label, heat] = field("Heat to spend", item.keep.available_heat >= 5 ? item.keep.available_heat : 0);
      heat.type = "number";
      heat.min = 0;
      heat.max = item.keep.available_heat;
      declaration.append(label);
      timeSave(declaration, "Open Keep Your Head", "open-declared-keep", () => ({
        review: item.id, sheet_revision: item.keep.sheet_revision, heat: Number(heat.value),
      }));
    }
    if (work.native.choices.length) {
      owned.append(element("p", "Open Scene Plays or the Inbox for your native choices."));
    }
    for (const item of work.proposals.filter(x => x.status === "awaiting_confirmation")) {
      const row = card(owned, "Review " + item.operation.replaceAll("_", " "),item.id);
      row.append(button("Preview ruling", async () => {
        const review = await read("owner-review/" + routeId(item.id));
        const decision = review.decision;
        const summary = decision.narration ?? Object.values(decision.answers ?? {}).join("\n");
        if (summary) row.append(element("p", summary));
        const structured = element("pre", JSON.stringify(decision, null, 2));
        const fields = element("details");
        fields.append(element("summary", "Ruling details"), structured);
        row.append(fields, button("Confirm ruling", async key => {
          await write("ruling-confirm", {proposal: item.id}, key);
          await refresh();
        }));
      }));
    }
    if (!work.native.choices.length && !owned.querySelector("button")) {
      owned.append(element("p", "No pending decisions."));
    }
  }

  const handlerPlayTitles = {
    brief: "Brief Them on the Situation", support: "Introduce the Support",
    punish: "Punish Them", escalate: "Escalate the Situation",
    mess: "Mess with Status, Tags or Assets", off_duty: "Go Off-Duty",
    expectation: "Place an Expectation on Them", dress_them_down: "Dress Them Down",
    tracker_intercept: "Intercept Them", tracker_voyeur: "Play Voyeur to a Private Moment",
    contaminant_warp: "Warp the Quarantined Area", successor_advice: "Give Advice on How to Lead",
    get_them_alone: "Get Them Alone", break_down: "Break Down",
    catch_more_flies_with_honey: "Catch More Flies With Honey",
    head_to_the_lab: "Head to the Lab", rebel_sympathizers: "Rebel Sympathizers",
    conditioning_phrases: "Conditioning Phrases",
  };

  function renderHandler(work) {
    for (const offer of work.handler_play_offers ?? []) {
      const title = handlerPlayTitles[offer.play];
      if (!title) continue;
      const row = card(body, title, offer.id);
      if (offer.native_text) row.append(element("p", offer.native_text));
      const payload = {draft: offer.id, game_revision: offer.game_revision, play: offer.play};
      let choice = null;
      if (offer.requires_native_grant) {
        const label = element("label", "Original Handler Play");
        choice = element("select");
        choice.required = true;
        choice.append(new Option("Choose the original Play", ""));
        for (const grant of offer.native_grants ?? []) {
          choice.append(new Option(grant, grant));
        }
        if (offer.native_grants?.length === 1) choice.value = offer.native_grants[0];
        label.append(choice);
        row.append(label);
      } else if (offer.play === "get_them_alone") {
        const label = element("label", "Order offered by the Handler");
        choice = element("select");
        choice.required = true;
        for (const [value, text] of [["", "Choose an Order"], ["amuse", "Amuse"], ["silence", "Silence"]]) {
          const option = element("option", text);
          option.value = value;
          choice.append(option);
        }
        label.append(choice);
        row.append(label);
      } else if (offer.play === "break_down") {
        choice = textArea(row, "What happens when you break down?", "", 1200, true);
      }
      const request = () => ({...payload,
        ...(offer.requires_native_grant ? {native_grant: choice.value} : {}),
        ...(offer.play === "get_them_alone" ? {advocate_order: choice.value} : {}),
        ...(offer.play === "break_down" ? {breakdown_account: choice.value.trim()} : {}),
      });
      row.append(button(offer.requires_native_grant ? "Open original Play" : "Start native Play", async key => {
        if (choice && !choice.reportValidity()) return;
        const receipt = await write("handler-start-play", request(), key);
        await refresh();
        if (openNativePlay && receipt.id && !["get_them_alone", "break_down"].includes(offer.play)) {
          await openNativePlay({id:"handler_" + offer.play, destination:"handler_effect", control:receipt.id});
        }
      }, () => JSON.stringify(request())));
    }
    if (!work.handler_deliveries.length) return;
    const queue = card(body, "Handler delivery");
    for (const item of work.handler_deliveries) {
      const row = card(queue, "Approved scene reply");
      row.append(button("Preview Handler reply", async () => {
        const preview = await read("handler-preview/" + routeId(item.id));
        const content = element("div");
        content.append(element("p", preview.text));
        if (preview.action) content.append(element("p", preview.action));
        content.append(button("Deliver Handler reply", async key => {
          await write("handler-deliver", {draft: item.id}, key);
          await refresh();
        }));
        row.replaceChildren(element("h4", "Approved scene reply"), content);
      }));
    }
  }

  function renderNativeHandler(native) {
    if (!native) return;
    function confirm(row, label, action, item, payload, fields) {
      row.append(button(label, async key => {
        if (fields.some(field => !field.reportValidity())) return;
        await write("handler-native", {action, id: item.id, revision: item.revision, ...payload()}, key);
        await refresh();
      }, () => JSON.stringify(payload())));
    }
    for (const item of native.advocate) {
      const row = card(body, "Get Them Alone",item.id);
      row.append(element("p", item.question));
      if (!item.handler) {
        const answer = textArea(row, "Your answer", "", 1200);
        confirm(row, "Send private answer", "advocate-answer", item,
          () => ({text: answer.value}), [answer]);
      } else if (item.answer && !item.issued) {
        row.append(element("p", item.answer));
        const tag = textArea(row, "Private Tag", "", 120);
        const message = item.order === "amuse" ? textArea(row, "Amuse Order", "", 1200) : null;
        confirm(row, "Issue private Order", "advocate-issue", item,
          () => ({tag: tag.value, message: message?.value ?? ""}), message ? [tag, message] : [tag]);
      }
    }
    for (const item of native.orders) {
      const empathy = item.kind === "advocate_empathy";
      const row = card(body, empathy ? "Conditional Empathy" : "Private Order",item.id);
      row.append(element("p", item.order));
      const choices = empathy
        ? [["pass", "Pass"], ["apologize", "Apologize"], ["apologize_profusely", "Apologize profusely"],
          ["compliment_tag", "Compliment and tag"], ["raise_status", "Raise status"]]
        : [["obedient", "Obedient"], ["immediate", "Immediate"], ["hesitant", "Hesitant"],
          ["mouthing_off", "Mouthing off"], ["gritted_teeth", "Through gritted teeth"], ["disobey", "Disobey"]];
      const [label, choice] = choiceField("Your response", choices);
      choice.required = true;
      row.append(label);
      const text = empathy ? textArea(row, "What do you say?", "", 1200, false) : null;
      const tag = empathy ? textArea(row, "Tag", "", 120, false) : null;
      function sync() {
        if (!text || !tag) return;
        text.required = ["apologize", "apologize_profusely", "compliment_tag"].includes(choice.value);
        tag.required = choice.value === "compliment_tag";
        text.parentElement.hidden = !text.required;
        tag.parentElement.hidden = !tag.required;
      }
      choice.addEventListener("change", sync);
      sync();
      confirm(row, "Confirm response", "private-order", item, () => ({choice: choice.value,
        text: text?.required ? text.value : "", tag: tag?.required ? tag.value : "",
      }), empathy ? [choice, text, tag] : [choice]);
    }
    for (const item of native.dress) {
      const row = card(body, "Dress Them Down",item.id);
      const text = textArea(row, "Address the Girl’s competency", "", 1200);
      const tag = textArea(row, "Tag to record", "", 120);
      confirm(row, "Confirm competency step", "dress-submit", item,
        () => ({text: text.value, tag: tag.value, target: item.target}), [text, tag]);
    }
    for (const item of native.frantic) {
      const row = card(body, "Break Down",item.id);
      row.append(element("p", item.account), element("p", `Saved roll ${item.total}`));
      if (item.choose) {
        const options = element("select");
        options.multiple = options.required = true;
        for (const [value, label] of item.options) {
          const option = element("option", label);
          option.value = value;
          options.append(option);
        }
        const label = element("label", `Choose ${item.choose} effects`);
        label.append(options);
        const targets = item.targets.map(target => [JSON.stringify(target.ref), target.name]);
        const [officeLabel, office] = choiceField("Girl who may find the Handler", targets);
        const [moderateLabel, moderate] = choiceField("Girl for Moderate Punishment", targets);
        const selected = () => Array.from(options.selectedOptions, x => x.value);
        function sync() {
          office.required = selected().includes("office");
          moderate.required = selected().includes("moderate_one");
          officeLabel.hidden = !office.required;
          moderateLabel.hidden = !moderate.required;
          options.setCustomValidity(selected().length === item.choose ? "" : `Select ${item.choose} effects.`);
        }
        options.addEventListener("change", sync);
        sync();
        row.append(label, officeLabel, moderateLabel);
        confirm(row, "Confirm breakdown effects", "frantic-choose", item, () => ({options: selected(),
          office: office.required && office.value ? JSON.parse(office.value) : null,
          moderate: moderate.required && moderate.value ? JSON.parse(moderate.value) : null,
        }), [options, office, moderate]);
      }
      if (item.discover) {
        const text = textArea(row, "What did you find?", "", 1200);
        confirm(row, "Confirm office discovery", "frantic-discover", item, () => ({text: text.value}), [text]);
      }
    }
    renderAdditionalSignatures(native.signatures);
  }

  function menu(parent, label, choices) {
    const [caption, control] = choiceField(label, choices);
    parent.append(caption);
    return control;
  }

  function nativeInputs(row, fields) {
    return fields.map(spec => {
      const input = spec.options.length ? menu(row, spec.label, spec.options)
        : textArea(row, spec.label, "", 1200, spec.required);
      input.required = spec.required;
      if (spec.maximum > 1 && input.tagName === "SELECT") {
        input.multiple = true;
        input.options[0].remove();
        input.addEventListener("change", () => input.setCustomValidity(
          input.selectedOptions.length > spec.maximum || input.selectedOptions.length < spec.minimum
          ? "Choose the required number of entries." : ""
        ));
      }
      return [spec.key,input];
    });
  }

  function nativeChoiceForm(row, fields) {
    const controls = nativeInputs(row, fields);
    function answerFields() {
      const answer = {fields:{}};
      for (const [name, control] of controls) {
        const values = control.tagName === "SELECT" ? [...control.selectedOptions].map(x => x.value).filter(Boolean)
          : control.value ? [control.value] : [];
        if (!values.length) continue;
        if (name === "options" || name === "denied") answer[name] = values;
        else if (name === "flag") answer.flag = values[0] === "yes";
        else if (name === "number") answer.number = Number(values[0]);
        else if (name.startsWith("fields.")) answer.fields[name.slice(7)] = values.join(",");
        else answer[name] = values[0];
      }
      return answer;
    }
    return [answerFields, () => controls.every(([,control]) => control.reportValidity())];
  }

  function renderAdditionalSignatures(native) {
    if (!native || (!native.choices.length && !native.targets.length && !native.seated.length
      && !native.direct_targets.length && !native.hunts.length)) return;
    const section = card(body, "Signature Play decisions");
    for (const item of native.choices) {
      const kind = item.kind;
      if (kind === "trainer_hunt_play" && native.hunts.some(hunt => hunt.choice === item.id)) continue;
      const title = item.direct_order ? "Receive Orders"
        : item.fields ? kind.replaceAll("_", " ")
        : kind.startsWith("mistress_") ? handlerPlayTitles.catch_more_flies_with_honey
        : kind.startsWith("insurgent_") ? handlerPlayTitles.rebel_sympathizers
        : handlerPlayTitles.conditioning_phrases;
      const row = card(section, title,item.id);
      row.dataset.nativeSignature = item.id;
      row.tabIndex = -1;
      if (item.text) row.append(element("p", item.text));
      function confirm(label, answer, validate = () => true) {
        row.append(button(label, async key => {
          if (!validate()) return;
          await write("handler-native", {
            id:item.id, revision:item.revision, action:"signature-response", answer:answer(),
          }, key);
          await refresh();
        }, () => JSON.stringify(answer())));
      }
      if (item.fields?.length) {
        const [answerFields, validate] = nativeChoiceForm(row, item.fields);
        confirm("Confirm my choice", () => {
          const answer = answerFields();
          if (kind === "tag_window" && answer.options?.[0] === "tag" && item.tag_marker && !answer.fields.marker)
            answer.fields.marker = item.tag_marker;
          if (kind === "tag_window" && answer.options?.[0] === "gender_man" && answer.denied)
            answer.denied = answer.denied.map(x => x.replace(/^gender-partner:/, ""));
          if (kind === "battle_counter" && answer.options?.length === 1 && answer.options[0] === "pass")
            return {flag:false};
          return answer;
        }, validate);
      } else if (kind === "mistress_honey_offer") {
        const rewards = [["praise","Praise or sympathy"], ["pet_name","A pet name"], ["raise_status","Raise Status"]];
        const picks = rewards.map(([value,label]) => {
          const caption = element("label", label);
          const check = element("input");
          check.type = "checkbox";
          caption.prepend(check);
          row.append(caption);
          return [value,check];
        });
        const praise = textArea(row, "What do you say in praise or sympathy?", "", 1200, false);
        const name = textArea(row, "What pet name do you offer?", "", 1200, false);
        const tag = textArea(row, "Optional matching Tag", "", 120, false);
        const selected = () => picks.filter(([,control]) => control.checked).map(([value]) => value);
        const sync = () => {
          for (const [control, value] of [[praise,"praise"], [name,"pet_name"], [tag,"pet_name"]]) {
            control.parentElement.hidden = !selected().includes(value);
            control.required = control !== tag && !control.parentElement.hidden;
          }
        };
        for (const [,control] of picks) control.addEventListener("change", sync);
        sync();
        confirm("Offer selected rewards", () => ({options:selected(), fields:{
          ...(praise.required ? {praise:praise.value} : {}),
          ...(name.required ? {pet_name:name.value, tag:tag.value} : {}),
        }}), () => {
          if (selected().length < 1 || selected().length > 2) {
            status.textContent = "Choose one or two rewards.";
            return false;
          }
          return praise.reportValidity() && name.reportValidity();
        });
        confirm("Pass", () => ({options:["pass"]}));
      } else if (kind === "mistress_honey_reply") {
        const reward = item.reward;
        row.append(element("p", reward.label));
        if (reward.account) row.append(element("p", reward.account));
        if (reward.tag) row.append(element("p", "Matching Tag · " + reward.tag));
        confirm("Accept reward", () => ({flag:true}));
        confirm("Decline reward", () => ({flag:false}));
      } else if (kind === "mistress_honey_rejection") {
        confirm("Smile and let it go", () => ({options:["smile"]}));
        confirm("Choose Punishment", () => ({options:["punish"]}));
      } else if (kind.startsWith("insurgent_")) {
        const watch = kind === "insurgent_surveillance";
        const account = textArea(row, watch ? "What did you witness?" : "What sympathy do you disclose?", "", 1200);
        confirm(watch ? "Record witnessed lapse" : "Disclose my Girl’s sympathies",
          () => ({flag:true, text:account.value}), () => account.reportValidity());
        confirm("Pass", () => ({flag:false}));
      } else if (kind === "order_response") {
        const selected = menu(row, "Receive Orders", [
          ["obedient", "Obedient"], ["immediate", "Immediate"], ["hesitant", "Hesitant"],
          ["mouthing_off", "Mouthing off"], ["gritted_teeth", "Through gritted teeth"], ["disobey", "Disobey"],
        ]);
        selected.required = true;
        confirm("Confirm my response", () => ({options:[selected.value]}), () => selected.reportValidity());
      } else if (["trainer_speak_answer","trainer_sit","trainer_heel_response","trainer_protect_response"].includes(kind)) {
        const text = textArea(row, kind === "trainer_speak_answer" ? "Your actual answer" : "What does your Girl do?", "", 1200);
        confirm("Confirm my response", () => ({text:text.value}), () => text.reportValidity());
      } else if (["trainer_speak_heard","trainer_rough_heard"].includes(kind)) {
        confirm("Confirm I heard", () => ({flag:true}));
      } else if (kind === "trainer_rough_offer" || kind === "trainer_rough_reply") {
        confirm(kind === "trainer_rough_offer" ? "Extend invitation" : "Accept invitation", () => ({flag:true}));
        confirm("Decline", () => ({flag:false}));
      } else if (kind === "trainer_flirt_play" || kind === "order_disobey") {
        const child = kind === "trainer_flirt_play" ? "Flirt" : "Disobey Orders";
        const account = textArea(row, "What does your Girl do?", "", 1200);
        const [heatLabel, heat] = field("Heat to spend", "0");
        Object.assign(heat, {type:"number", min:"0", step:"1"});
        row.append(heatLabel);
        const witnessed = kind === "order_disobey" ? menu(row, "Was the refusal witnessed?", [
          ["yes","Yes"], ["no","No"],
        ]) : null;
        if (witnessed) witnessed.required = true;
        const request = () => ({action:"signature-child", id:item.id, revision:item.revision,
          sheet_revision:item.sheet_revision, text:account.value, heat:Number(heat.value),
          witnessed:witnessed?.value === "yes"});
        row.append(button("Start " + child, async key => {
          if ([account,heat,witnessed].some(x => x && !x.reportValidity())) return;
          await write("handler-native", request(), key);
          await refresh();
        }, () => JSON.stringify(request())));
      } else if (kind === "trainer_hunt_play") {
        row.append(button("Prepare the original Hunt", async () => {
          const preparation = await read("handler-hunt/" + routeId(item.id));
          const [actor,opponent] = preparation.actors;
          row.replaceChildren(element("h4", "Hunt · All Out Assault"));
          const attacking = menu(row, "Your attacking Asset", actor.assets.map(x => [x.id,x.name]));
          const target = menu(row, opponent.name + "’s Asset", opponent.assets.map(x => [x.id,x.name]));
          const text = textArea(row, "What is your opening?", "", 1200);
          attacking.required = target.required = true;
          const request = () => ({action:"hunt-declare", id:item.id, revision:preparation.revision,
            attacking_asset:attacking.value, target_asset:target.value, text:text.value});
          row.append(button("File Hunt declaration", async key => {
            if ([attacking,target,text].some(x => !x.reportValidity())) return;
            await write("handler-native", request(), key);
            await refresh();
          }, () => JSON.stringify(request())));
        }));
      }
    }
    for (const item of native.hunts) {
      const row = card(section, "Hunt · All Out Assault",item.choice);
      row.append(element("p", item.text));
      function check(name) {
        const label = element("label", name);
        const input = element("input");
        input.type = "checkbox";
        label.prepend(input);
        row.append(label);
        return input;
      }
      if (item.can_confirm) {
        const opening = check("The opening is established");
        const reach = check("The target is in reach");
        const outside = check("Outside-Frame permission applies");
        const indirect = check("Use an indirect approach");
        const text = textArea(row, "Confirm the actual opening and reach", "", 1200);
        const request = () => ({action:"hunt-confirm", id:item.id, revision:native.game_revision,
          opening:opening.checked, reach:reach.checked, outside_permission:outside.checked,
          indirect:indirect.checked, text:text.value});
        row.append(button("Confirm Hunt facts", async key => {
          if (!text.reportValidity()) return;
          await write("handler-native", request(), key);
          await refresh();
        }, () => JSON.stringify(request())));
      } else if (item.can_roll) {
        const [label, heat] = field("Heat to spend", "0");
        Object.assign(heat,{type:"number",min:"0",step:"1"});
        row.append(label);
        const piloting = check("My Girl is piloting");
        const request = () => ({action:"hunt-roll", id:item.id, revision:native.game_revision,
          sheet_revision:item.sheet_revision, heat:Number(heat.value), piloting:piloting.checked});
        row.append(button("Start Hunt’s All Out Assault", async key => {
          if (!heat.reportValidity()) return;
          await write("handler-native", request(), key);
          await refresh();
        }, () => JSON.stringify(request())));
      } else row.append(element("p", "Waiting for the original adjudicator."));
    }
    for (const [target,name] of native.seated) {
      section.append(button("Grant " + name + " leave to stand", async key => {
        await write("handler-native", {action:"conditioning-leave", id:scene,
          revision:native.game_revision, target}, key);
        await refresh();
      }));
    }
    if (native.direct_targets.length) {
      const row = card(section, "Issue a direct Order");
      const target = menu(row, "Girl", native.direct_targets);
      const order = textArea(row, "What do you order?", "", 1200);
      draftDestination(order,target);
      target.required = true;
      const request = () => ({action:"signature-direct-order", id:scene,
        revision:native.game_revision, target:target.value, text:order.value});
      row.append(button("Issue Order", async key => {
        if (!target.reportValidity() || !order.reportValidity()) return;
        await write("handler-native", request(), key);
        await refresh();
      }, () => JSON.stringify(request())));
    }
    if (!native.targets.length) return;
    const row = card(section, "Issue a Conditioning Phrase");
    row.dataset.nativeSignature = "conditioning_phrase";
    row.tabIndex = -1;
    const target = menu(row, "Girl", native.targets.map(x => [x.id,x.name]));
    target.dataset.signatureTarget = "";
    const phrase = menu(row, "Phrase", []);
    const counterpart = menu(row, "Other Girl", []);
    const actor = menu(row, "Battlefield target", []);
    const text = textArea(row, "What do you say?", "", 1200);
    function options(control, values) {
      const previous = control.value;
      control.replaceChildren(new Option("Choose…",""), ...values.map(([id,name]) => new Option(name,id)));
      if (values.some(([id]) => id === previous)) control.value = previous;
    }
    function sync() {
      const selected = native.targets.find(x => x.id === target.value);
      options(phrase, selected?.phrases ?? []);
      counterpart.required = ["play_gentle","play_rough"].includes(phrase.value);
      actor.required = ["hunt","protect"].includes(phrase.value);
      options(counterpart,native.present.filter(([id]) => id !== target.value));
      options(actor,selected?.actors?.[phrase.value] ?? []);
      counterpart.parentElement.hidden = !counterpart.required;
      actor.parentElement.hidden = !actor.required;
    }
    target.required = phrase.required = true;
    sync();
    target.addEventListener("change",sync);
    phrase.addEventListener("change",sync);
    draftDestination(text,target,phrase,counterpart,actor);
    const order = () => ({action:"conditioning-order", id:scene, revision:native.game_revision,
      target:target.value, phrase:phrase.value, text:text.value,
      counterpart:counterpart.required ? counterpart.value : null, actor:actor.required ? actor.value : null});
    row.append(button("Issue owned phrase", async key => {
      if ([target,phrase,text,counterpart,actor].some(control => !control.reportValidity())) return;
      await write("handler-native", order(), key);
      await refresh();
    }, () => JSON.stringify(order())));
  }

  function renderAIPilotReview(work) {
    const items = (work.reactions ?? []).filter(item => item.ai_pilot || item.ai_alternate);
    if (!items.length) return;
    const list = card(body, "AI contributions");
    for (const item of items) {
      const described = item.kind === "NARRATION";
      const contribution = described || item.kind === "DIALOGUE";
      const action = described ? "Gorgon action" : item.ai_alternate
        ? (item.kind === "DIALOGUE"
          ? ({gorgon:"Gorgon", external_pilot:"Harpy", npc:"NPC"}[item.actor.kind] + " dialogue")
          : "Alternate actor initiative")
        : item.kind === "DIALOGUE" ? "Pilot dialogue" : item.initiative ? "Pilot initiative" : "Pilot intent";
      const row = card(list, action,item.id);
      if (item.status === "stale_reopen_source") {
        row.append(element("p", "The scene changed. Review a fresh batch."));
        continue;
      }
      row.append(button("Preview " + action.toLowerCase(), async () => {
        const draft = await read("npc-owner-review/" + routeId(item.id));
        if (draft.receipt) {
          row.replaceChildren(element("p", "Native start saved. Any outstanding choices remain with their owners."));
          return;
        }
        if (!draft.proposal) {
          row.replaceChildren(element("p", "The scene changed. Review a fresh batch."));
          return;
        }
        row.replaceChildren(element("h4", action));
        if (draft.source_quote) {
          row.append(element("p", "Heard on comms"), element("blockquote", draft.source_quote));
        }
        row.append(element("p", draft.proposal.text));
        if (draft.native_play) row.append(element("p", "Native Play · " + draft.native_play.label));
        if (draft.native_play_approved) {
          if (draft.native_play.alternate) {
            const native = draft.native_play.alternate;
            row.append(alternatePopup("Open " + draft.native_play.label, (form, save) => {
              if (native.reach === "requires_judge") form.append(element("p", "The original judge will review reach."));
              const fields = native.fields ? nativeInputs(form, native.fields)
                : Object.entries(native.choices).map(([field, values]) => {
                    const options = field === "heat" ? values.map(value => [String(value), String(value)]) : Object.entries(values);
                    const labels = {heat:"Own Heat to spend", asset:"Own attacking Asset", item:"Your offered item"};
                    const select = menu(form, labels[field], options);
                    select.required = true;
                    return [field, select];
                  });
              const values = () => ({
                proposal:item.id,
                choices:Object.fromEntries(fields.filter(([, input]) => input.value).map(([field, input]) => [
                  field, field === "heat" ? Number(input.value)
                    : input.multiple ? [...input.selectedOptions].map(option => option.value) : input.value,
                ])),
              });
              save("Start approved Play", "scene-alternate-start", values,
                () => fields.every(([, input]) => input.reportValidity()));
            }));
          } else if (openNativePlay) row.append(button("Open approved Play", () => openNativePlay(draft.native_play)));
          return;
        }
        if (draft.proposal.fiction?.own_action) {
          row.append(element("p", draft.proposal.fiction.own_action));
        }
        if (item.status === "awaiting_delivery") {
          timeSave(row, described ? "File approved action" : "Deliver approved dialogue",
            "npc-deliver", () => ({proposal: item.id}));
          return;
        }
        const reason = textArea(row, "Reason for review", "", 1200, true);
        const candidates = draft.delivery_candidates ?? [];
        const intended = draft.proposal.intended_recipients ?? [];
        const listeners = [];
        if (intended.length && candidates.length === intended.length) {
          row.append(element("p", "Intended listeners · " + candidates.map(item => item.label).join(", ")));
        } else if (!intended.length) {
          for (const listener of candidates) {
            const option = element("label");
            const check = element("input");
            check.type = "checkbox";
            option.append(check, document.createTextNode(listener.label));
            row.append(option);
            listeners.push([check, listener.actor]);
          }
        }
        const payload = decision => ({
          proposal: item.id, decision, reason: reason.value,
          recipients: decision === "approve"
            ? intended.length ? intended
              : listeners.filter(([check]) => check.checked).map(([, actor]) => actor)
            : [],
        });
        if (!contribution || (candidates.length && candidates.length >= intended.length)) {
          if (draft.native_play && !draft.native_play.alternate && openNativePlay) {
            row.append(button("Approve intent and open Play", async key => {
              if (!reason.reportValidity()) return;
              await write("npc-review", payload("approve"), key);
              await openNativePlay(draft.native_play);
              await refresh();
            }, () => JSON.stringify(payload("approve"))));
          } else {
            timeSave(row, described ? "Approve action" : item.kind === "DIALOGUE" ? "Approve dialogue" : "Accept intent",
              "npc-review", () => payload("approve"));
          }
        }
        timeSave(row, "Decline contribution", "npc-review", () => payload("reject"));
      }));
    }
  }

  function renderAlternateControls(actors) {
    if (!actors?.length) return;
    const panel = card(body, "Controlled scene cast");
    for (const actor of actors) {
      const row = card(panel, actor.label);
      row.append(button("Open character sheet", () =>
        openSheetPortrayal({activityFetch, scene, kind:"alternate", actorToken:actor.token})));
      if (actor.plays?.length) {
        const plays = element("ul");
        for (const play of actor.plays) {
          plays.append(element("li", play.label + (play.reach === "requires_judge" ? " · Reach review required" : "")));
        }
        row.append(plays);
      }
      row.append(button(actor.enabled ? "Return to manual control" : "Allow AI initiative in this scene", async key => {
        await write("scene-alternate-control", {actor:actor.actor, enabled:!actor.enabled,
          revision:actor.revision ?? null}, key);
        await refresh();
      }));
      if (actor.enabled && actor.referral) row.append(button("Refer " + actor.referral, async key => {
        await write("scene-alternate-refer", {actor:actor.actor}, key);
        status.textContent = "Filed for the assigned facilitator.";
      }));
    }
  }

  function renderNativeHandovers(handovers) {
    if (!handovers?.length) return;
    const panel = card(body, "Your handover decisions");
    for (const item of handovers) {
      const row = card(panel, "Handover");
      row.append(element("p", item.account));
      const prompt = item.job === "fan" ? "Item to hand over" : "Item to accept";
      const [label, select] = choiceField(prompt, Object.entries(item.items));
      if (Object.keys(item.items).length) {
        row.append(label);
        timeSave(row, "Accept handover", "scene-alternate-handover-answer", () => ({
          id:item.id, revision:item.revision, item:select.value,
        }));
      }
      timeSave(row, "Decline handover", "scene-alternate-handover-answer", () => ({
        id:item.id, revision:item.revision, item:null,
      }));
    }
  }

  function alternatePopup(name, form, id) {
    const trigger = button(name, async () => {
      const dialog = element("dialog");
      dialog.className = "activity-dialog terminal-dialog";
      dialog.setAttribute("aria-label", name);
      const close = element("button", "Close");
      close.type = "button";
      close.addEventListener("click", () => dialog.close());
      const feedback = element("p");
      feedback.setAttribute("role", "status");
      const row = draftScope(element("section"),"alternate-actor",scene,id);
      dialog.append(element("h2", name), close, row, feedback);
      dialog.addEventListener("close", () => dialog.remove());
      const save = (label, route, values, valid) => {
        row.append(button(label, async key => {
          if (!valid()) return;
          try {
            await write(route, values(), key);
            dialog.close();
            await refresh();
          } catch (error) {
            if (dialog.open) feedback.textContent = error.message;
            else throw error;
          }
        }, () => JSON.stringify(values())));
      };
      await form(row, save);
      document.body.append(dialog);
      dialog.showModal();
    });
    trigger.setAttribute("aria-haspopup", "dialog");
    return trigger;
  }

  function renderAlternateInquiries(inquiries) {
    if (!inquiries?.length) return;
    const panel = card(body, "Private intelligence");
    for (const item of inquiries) {
      if (item.step === "unavailable") {
        panel.append(element("p", "The original inquiry is unavailable. Recheck the current cast."));
        continue;
      }
      const name = item.step === "review" ? "Review an intelligence inquiry" : "Open the private finding";
      panel.append(alternatePopup(name, (row, save) => {
        row.append(element("p", item.inquiry));
        if (item.step === "report") {
          row.append(element("h4", item.learned), element("p", item.finding));
          return;
        }
        const choice = menu(row, "Verified affiliation", [["declined", "No verified affiliation"],
          ...Object.entries(item.factions).map(([id, label]) => ["faction/" + id, label])]);
        choice.required = true;
        const finding = textArea(row, "Record what the Agent can learn", "", 1200);
        save("File private finding", "scene-alternate-inquiry-review", () => ({
          id:item.id, revision:item.revision, faction:choice.value === "declined" ? null : choice.value.slice(8),
          finding:finding.value,
        }), () => [choice, finding].every(input => input.reportValidity()));
      },item.id));
    }
  }

  function renderAlternateNativeChoices(choices) {
    if (!choices?.length) return;
    const panel = card(body, "Your alternate Play decisions");
    for (const item of choices) {
      const name = item.title ?? item.kind.replaceAll("_", " ");
      panel.append(alternatePopup(name, (row, save) => {
        if (item.account) row.append(element("p", item.account));
        if (item.response) {
          const play = menu(row, "Your actual response Play", item.plays);
          const heat = menu(row, "Your Heat to spend", item.heat.map(n => [String(n), String(n)]));
          play.required = heat.required = true;
          const account = textArea(row, "Describe the actual response", "", 1200);
          save("Begin my response Play", "scene-alternate-response",
            () => ({id:item.id, revision:item.revision, play:play.value,
              heat:Number(heat.value), account:account.value}),
            () => [play, heat, account].every(input => input.reportValidity()));
        } else {
          const [answer, validate] = nativeChoiceForm(row, item.fields);
          const route = item.native_work ? "scene-alternate-work" : "scene-alternate-answer";
          save("Confirm my choice", route,
            () => ({id:item.id, revision:item.revision, answer:answer(),
              ...(item.native_work ? {game_revision:item.game_revision} : {})}), validate);
        }
      },item.id));
    }
  }

  function renderAlternateBattles(view) {
    if (!view || (!view.battles.length && !view.advances.length && !view.pursuits?.length)) return;
    const panel = card(body, "Alternate Play declarations");
    for (const item of view.battles) {
      const row = card(panel, item.play.replaceAll("_", " "),item.id);
      row.append(element("p", item.account));
      if (item.review) row.append(alternatePopup("Review opening and reach", (form, save) => {
        const labels = [
          ["opening", "The opening was established"], ["reach", "The target can be reached"],
          ["outside_permission", "Approve an out-of-Frame strike"], ["indirect", "Indirect approach"],
          ...(item.play === "go_for_the_core" ? [["core_capability_confirmed", "Confirm the Asset can strike the Core"]] : []),
          ...(item.dormant ? [["dormant_awakened", "The Dormant Gorgon awakens"], ["dormant_close", "Actual close contact"]] : []),
        ];
        const decisions = labels.map(([name, label]) => [name, menu(form, label, [["yes", "Yes"], ["no", "No"]])]);
        const evidence = textArea(form, "Establish the actual circumstances", "", 1200);
        const data = () => ({id:item.id, revision:item.revision, evidence:evidence.value,
          ...Object.fromEntries(decisions.map(([name, input]) => [name, input.value === "yes"]))});
        for (const [name, input] of decisions) input.required = name === "opening" || name === "reach";
        save("File the judge’s ruling", "scene-alternate-battle-review", data,
          () => [...decisions.map(([, input]) => input), evidence].every(input => input.reportValidity()));
      }, item.id));
      else if (item.commit) row.append(alternatePopup("Confirm the Harpy’s Play", (form, save) => {
        const heat = menu(form, "Your actual Heat to spend", item.heat.map(value => [String(value), String(value)]));
        heat.required = true;
        save("Confirm", "scene-alternate-battle-commit", () => ({id:item.id, heat:Number(heat.value)}),
          () => heat.reportValidity());
      }));
      else row.append(element("p", item.state === "proposed" ? "Waiting for the original judge." : "The opening was declined."));
    }
    for (const item of view.advances) {
      const row = card(panel, item.play.replaceAll("_", " "));
      if (item.ready) timeSave(row, item.diceless ? "Advance Play" : "Roll this Play",
        "scene-alternate-advance", () => ({id:item.id}));
      else row.append(element("p", "Waiting for the scene lock."));
    }
    for (const {revision, event, action} of view.pursuits ?? []) {
      timeSave(panel, "Complete the Erratic pursuit", "scene-alternate-erratic-catch",
        () => ({revision, event, action}));
    }
  }

  function renderSceneInitiatives(gm, options) {
    const choices = options?.options ?? [];
    const pending = gm?.scene_initiatives ?? [];
    if (!gm || (!choices.length && !pending.length)) return;
    const panel = card(body, "Character initiatives");
    for (const item of choices) {
      const row = card(panel, item.label + " · " + item.subject);
      const comms = item.source.kind === "comms";
      row.append(element("p", item.source.kind === "opening" ? "Approved opening"
        : item.source.kind === "native" ? "Eligible native Play"
          : comms ? "Heard on comms · " + item.speaker : "Witnessed outcome"));
      if (comms) row.append(element("blockquote", item.quote));
      if (!item.model_configured) {
        row.append(element("p", "Model unassigned for this role."));
        continue;
      }
      row.append(button(comms ? "Draft reply" : "Prepare initiative", async key => {
        const request = await write("scene-initiative-open", {option: item.id}, key + ".open");
        if (!request.proposal) await write("reaction-generate", {request: request.id}, key + ".generate");
        await refresh();
        status.textContent = "Filed for private review.";
      }));
    }
    for (const item of pending) {
      const row = card(panel, "Handler initiative",item.id);
      if (item.status === "stale_reopen_source") {
        row.append(element("p", "Source changed. Prepare a new initiative."));
        continue;
      }
      row.append(button("Review Handler initiative", async () => {
        const draft = await read("scene-initiative-review/" + routeId(item.id));
        if (!draft.proposal) {
          row.replaceChildren(element("p", "Source changed. Prepare a new initiative."));
          return;
        }
        row.replaceChildren(element("h4", "Handler initiative"), element("p", draft.proposal.text));
        if (draft.native_play) row.append(element("p", "Native Play · " + draft.native_play.label));
        if (draft.native_play_approved) {
          row.append(element("p", "Approved for the Handler’s native controls."));
          if (!reviewOnly && openNativePlay) row.append(button("Open Handler Plays", () => openNativePlay(draft.native_play)));
          return;
        }
        const reason = textArea(row, "Reason for review", "", 1200);
        for (const [decision, label] of [["approve", "Approve intent"], ["reject", "Decline intent"]]) {
          row.append(button(label, async key => {
            if (!reason.reportValidity()) return;
            await write("scene-initiative-review", {proposal:item.id, decision, reason:reason.value}, key);
            await refresh();
          }, () => reason.value));
        }
      }));
    }
  }

  function renderPlanning(queue, gm) {
    const planning = gm.planning;
    if (!planning || (!planning.enabled && !planning.items.length)) return;
    const panel = timeForm(queue, "Private ensemble planning");
    panel.open = planning.items.some(item => item.status === "pending");
    if (planning.enabled && planning.sources.length) {
      const [label, source] = choiceField("Planning source", planning.sources.map(
        (item, index) => [String(index), item.label],
      ));
      source.required = true;
      panel.append(label, button("Draft ensemble plan", async key => {
        if (!source.reportValidity()) return;
        const {kind, scene: source_scene, source: selected} = planning.sources[Number(source.value)];
        await write("plan-generate", {kind, source_scene, source: selected}, key);
        await refresh();
      }, () => source.value));
    } else if (!planning.items.length) {
      panel.append(element("p", "Ensemble planning needs a completed outcome or approved scene closeout."));
    }
    const statusLabels = {
      pending: "Awaiting review", approved: "Approved", rejected: "Declined", stale: "Source changed",
      held: "Request in progress or outcome unconfirmed. Check the prior attempt before continuing.",
    };
    for (const item of planning.items) {
      const row = card(panel, item.label ?? "Ensemble plan");
      row.append(element("p", statusLabels[item.status] ?? item.status));
      if (item.status === "stale" || item.status === "held") continue;
      row.append(button("Open ensemble plan", async () => {
        const review = await read("plan-review/" + routeId(item.id));
        row.replaceChildren(element("h4", item.label ?? "Ensemble plan"),
          element("p", statusLabels[review.status] ?? review.status));
        const decision = review.decision;
        if (review.status === "stale" || !decision) return;
        if (decision.reasoning) row.append(element("p", decision.reasoning));
        for (const [key, id] of Object.entries(review.front_corrections ?? {})) {
          row.append(element("p", "Check the proposed Front correction before approval. "
            + key + " → " + (review.fronts?.[id] ?? "Front") + " (" + id + ")"));
        }
        for (const context of review.character_hooks ?? []) {
          row.append(element("p", "Private hook · " + context.cast.join(" / ") + " · "
            + context.hook.source + " · " + context.hook.opportunity + " · " + context.hook.boundary));
        }
        if (review.arc_outdated) row.append(element("p", "Planning context changed. Earlier arc advice is hidden."));
        missionRevision(row, review);
        if (!decision.moves.length) row.append(element("p",
          decision.arc_revision ? "No character move proposed." : "No follow-up proposed."));
        for (const move of decision.moves) {
          const actor = gm.response_targets.find(target => target.actor.kind === move.actor.kind
            && target.actor.entity === move.actor.entity && target.actor.incarnation === move.actor.incarnation);
          const name = actor?.label ?? gm.npc_roster.find(npc => npc.id === move.actor.entity)?.name ?? move.actor.entity;
          const changed = card(row, name);
          changed.append(element("p", move.text), element("p", move.why));
          const handlerMove = review.handler_moves?.[move.front];
          if (handlerMove) {
            const listeners = handlerMove.eligible_listeners.map(listener => listener.label).join(", ");
            if (handlerMove.status === "delivered") {
              changed.append(element("p", "Delivered"));
            } else if (handlerMove.status === "waiting") {
              changed.append(element("p", listeners
                ? "Waiting for an eligible turn from " + listeners + "."
                : "Waiting for a Pilot who shares all cited evidence."));
            } else {
              changed.append(element("p", listeners
                ? "Eligible after approval · " + listeners
                : "No current Pilot shares all cited evidence."));
            }
          }
          const evidence = timeForm(changed, "Front and evidence");
          evidence.append(element("p", review.fronts?.[move.front] ?? move.front));
          for (const ref of move.evidence) evidence.append(element("p", review.evidence?.[ref] ?? ref));
        }
        if (review.status === "pending") {
          for (const [value, label] of [["approve", "Approve ensemble plan"], ["reject", "Decline ensemble plan"]]) {
            row.append(button(label, async key => {
              await write("plan-review", {proposal: item.id, decision: value}, key);
              await refresh();
            }));
          }
        }
      }));
    }
  }

  function renderFacilitator(gm) {
    const queue = card(body, "Facilitator review");
    renderTimingReviews(queue, gm.timing_reviews);
    renderPlanning(queue, gm);
    if (liveTrial && gm.can_generate_handler_need && !reviewOnly) {
      queue.append(button("Review a Handler cue", async () => {
        const timeline = await read("timeline");
        const sources = timeline.entries.filter(x => x.kind === "input" && x.actor.kind === "pilot"
          && ["scene", "comms"].includes(x.channel)).slice(-12).reverse();
        const cues = card(queue, "Choose heard dialogue");
        if (!sources.length) cues.append(element("p", "No eligible Pilot dialogue."));
        for (const entry of sources) {
          const row = card(cues, entry.speaker ?? "Pilot");
          row.append(element("p", entry.text), button("Draft response-need review", async key => {
            const request = await write("handler-need-open", {source_id: entry.id}, key + "-open");
            await write("handler-need-generate", {request: request.id}, key + "-draft");
            await refresh();
          }));
        }
      }));
    }
    for (const pending of gm.handler_needs ?? []) {
      const row = card(queue, "Handler response-need proposal",pending.id);
      row.append(button("Open response-need proposal", async () => {
        const review = await read("handler-need/" + routeId(pending.id));
        row.replaceChildren(element("h4", "Handler response-need proposal"));
        if (review.status === "stale_reopen_source") {
          row.append(element("p", "This source changed. Reopen the current dialogue to review it."));
        } else {
          row.append(element("p", review.packet.request.question),
            element("p", [review.proposal.action, review.proposal.kind.replaceAll("_", " ")].join(" · ")));
          if (review.proposal.speech_quote) row.append(element("blockquote", review.proposal.speech_quote));
          for (const fact of review.packet.request.context.references) {
            if (review.proposal.source_refs.includes(fact.id)) row.append(element("p", fact.text));
          }
        }
        const reason = textArea(row, "Review note", "", 1200);
        for (const decision of ["approve", "reject"]) {
          if (decision === "approve" && review.status !== "awaiting_gm_review") continue;
          row.append(button(decision === "approve" ? "Approve cue" : "Reject cue", async key => {
            if (!reason.reportValidity()) return;
            await write("handler-need-review", {proposal: pending.id, decision, reason: reason.value}, key);
            await refresh();
          }, () => reason.value));
        }
      }));
    }
    const next = gm.next_plan;
    if (next?.status === "ready") {
      queue.append(element("p", next.text), element("p", next.why),
        element("p", "Awaiting the character’s controller."));
    } else if (next?.status === "waiting") {
      queue.append(element("p", "Waiting for the invited Pilot’s answer."));
    } else if (next?.status === "available") {
      queue.append(element("p", next.text), element("p", next.why));
    }
    if (scene) {
      const closeout = element("div");
      queue.append(closeout);
      closeout.append(button("Review scene closeout", async () => {
        const review = await read("closeout");
        const reports = review.reports.map(report => {
          const label = element("label");
          const checkbox = element("input");
          checkbox.type = "checkbox";
          label.append(checkbox, report.text);
          return {id: report.id, label, checkbox};
        });
        const [sourceLabel, source] = choiceField(
          "Carry one Pilot experience forward (optional)",
          review.reports.map(report => [report.id, report.text]),
        );
        const [kindLabel, kind] = choiceField("What did the Pilot report?", [
          ...(review.offers?.length ? [["accepted_help", "They accepted a Handler offer"]] : []),
          ["declined_help", "They declined help"],
          ["completed_handoff", "A handoff was completed"],
          ["kept_promise", "A promise was kept"],
        ]);
        const [offerLabel, offer] = choiceField("Which delivered offer?", [
          ["", "No linked offer"], ...(review.offers ?? []).map(item => [item.reference, item.text]),
        ]);
        kindLabel.hidden = true;
        const updateOffer = () => {
          offerLabel.hidden = !source.value || !review.offers?.length
            || !["accepted_help", "declined_help"].includes(kind.value);
          offer.required = !offerLabel.hidden && kind.value === "accepted_help";
        };
        source.addEventListener("change", () => {
          kindLabel.hidden = !source.value;
          kind.required = Boolean(source.value);
          updateOffer();
        });
        kind.addEventListener("change", updateOffer);
        updateOffer();
        const payload = () => ({
          revision: review.revision,
          reports: reports.filter(report => report.checkbox.checked || report.id === source.value)
            .map(report => report.id),
          ...(source.value ? {experience: {reference_id: source.value, kind: kind.value,
            ...(!offerLabel.hidden && offer.value ? {offer_reference: offer.value} : {})}} : {}),
        });
        const confirm = button("Close scene and file selected reports", async key => {
          if (!kind.reportValidity() || !offer.reportValidity()) return;
          await write("close", payload(), key);
          await refresh();
        }, () => JSON.stringify(payload()));
        closeout.replaceChildren(element("h4", "Approved Handler reports"));
        for (const report of reports) closeout.append(report.label);
        if (reports.length) closeout.append(sourceLabel, kindLabel, offerLabel);
        closeout.append(confirm);
      }));
      if (activityShadow) {
        const commitments = element("div");
        queue.append(commitments);
        commitments.append(button("Review Handler commitments", async () => {
          const response = await read("handler-commitments");
          commitments.replaceChildren(element("h4", "Handler commitments"));
          if (!response.items.length) commitments.append(element("p", "No pending commitments."));
          for (const item of response.items) {
            commitments.append(element("p", item.offer), element("p", item.choice));
            if (!item.results.length) {
              commitments.append(element("p", "Confirm and disclose a world result to the original participants first."));
              continue;
            }
            const [label, result] = choiceField("Reviewed world result",
              item.results.map(value => [value.id, value.text]));
            result.required = true;
            const payload = () => ({commitment: item.id, reference: result.value});
            commitments.append(label, button("Link result for Handler review", async key => {
              if (!result.reportValidity()) return;
              await write("handler-commitment-link", payload(), key);
              await refresh();
            }, () => JSON.stringify(payload())));
          }
        }));
      }
    }
    if (gm.fictional_time?.clock) {
      const clock = gm.fictional_time.clock;
      queue.append(element("p", `Saved scene clock · ${minuteText(clock.minute)} ${clock.boundary} ${minuteText(clock.deadline)} · ${clock.status.replaceAll("_", " ")}`));
    }
    if (!gm.handler_drafts.length && !gm.outcome_sources.length && !gm.timing_reviews?.length
      && !gm.planning?.items.some(item => item.status === "pending")) {
      queue.append(element("p", "No pending reviews."));
    }
    for (const item of gm.handler_drafts) {
      const row = card(queue, "Handler draft",item.id);
      if (item.status === "stale_reopen_source") {
        row.append(element("p", "Source changed. Review the current message."));
        continue;
      }
      row.append(button("Review Handler draft", async () => {
        const draft = await read("handler-draft/" + routeId(item.id));
        if (draft.status === "stale_reopen_source") {
          await refresh();
          status.textContent = "Source changed. Review the current message.";
          return;
        }
        const [label, reason] = field("Review reason");
        const listeners = (draft.additional_listeners ?? []).map(listener => {
          const option = element("label");
          const input = element("input");
          input.type = "checkbox";
          input.checked = true;
          option.append(input, document.createTextNode("Also deliver to " + listener.label));
          return {option, input, actor: listener.actor};
        });
        const intended = draft.intended_listeners;
        const recipients = () => intended?.map(listener => listener.actor) ?? [
          draft.source_actor, ...listeners.filter(listener => listener.input.checked).map(x => x.actor),
        ];
        const approve = button("Approve Handler draft", async key => {
          if (!reason.reportValidity()) return;
          await write("handler-approve", {
            draft: item.id, reason: reason.value, recipients: recipients(),
          }, key);
          await refresh();
        }, () => JSON.stringify([reason.value, recipients()]));
        const reject = button("Reject Handler draft", async key => {
          if (!reason.reportValidity()) return;
          await write("handler-reject", {draft: item.id, reason: reason.value}, key);
          await refresh();
        }, () => reason.value);
        row.replaceChildren(element("h4", "Handler draft"), element("p", draft.reply.text));
        if (draft.reply.handler_action) row.append(element("p", draft.reply.handler_action));
        if (draft.reply.handler_play_offer) {
          const play = draft.reply.handler_play_offer;
          row.append(element("p", "Suggested Play · " + (handlerPlayTitles[play] ?? play.replaceAll("_", " "))));
        }
        if (intended) row.append(element("p", "Intended listeners · " + intended.map(x => x.label).join(", ")));
        if (draft.heard_reports?.length) {
          row.append(element("h5", "Heard reports"));
          for (const report of draft.heard_reports) {
            row.append(element("blockquote", `${report.speaker} · ${report.text}`));
          }
          row.append(element("p", "Check that the reply preserves what each speaker meant and what remains uncertain."));
        }
        if (draft.initiative) {
          if (!draft.heard_reports?.length) row.append(element("blockquote", draft.initiative.heard));
          const play = draft.initiative.possible_play;
          if (play) row.append(element("p", `Check native Play · ${play.title}. ${play.trigger}`));
        }
        row.append(...listeners.map(listener => listener.option), label, approve, reject);
      }));
    }
    for (const item of gm.outcome_sources) {
      const row = card(queue, item.operation.replaceAll("_", " "),item.id);
      if (item.operation === "table") {
        row.append(element("p", "Use the native GM choice to select the table outcome."));
        continue;
      }
      row.append(element("p", item.action_id ? "Pending on the native Play." : "Pending native work."));
      if (!gm.model_rulings) continue;
      const [stakesLabel, stakes] = field("What is at stake?");
      const [demandLabel, demand] = field("What must the attempt accomplish?");
      const scopeLabel = element("label", "Whose response determines the goal?");
      const scope = element("select");
      for (const [value, label] of [["unresolved", "Unclear"], ["self", "Acting Pilot"]]) {
        const option = element("option", label);
        option.value = value;
        scope.append(option);
      }
      for (const target of gm.response_targets) {
        const option = element("option", target.label + " (other actor)");
        option.value = JSON.stringify(target.actor);
        scope.append(option);
      }
      scopeLabel.append(scope);
      if (item.frame_required) row.append(stakesLabel, demandLabel, scopeLabel);
      row.append(button("Generate ruling for review", async key => {
        let frame = null;
        if (item.frame_required) {
          if (!stakes.reportValidity() || !demand.reportValidity()) return;
          frame = {
            stakes: stakes.value,
            demands: [{id: "goal", question: demand.value}],
            response_scope: scope.value.startsWith("{") ? "other" : scope.value,
          };
          if (frame.response_scope === "other") frame.response_target = JSON.parse(scope.value);
        }
        const opened = await write("ruling-open", {
          source_kind: item.source_kind, source_id: item.source_id, frame,
        }, key + ".open");
        await write("ruling-generate", {request: opened.id}, key + ".generate");
        await refresh();
      }, () => JSON.stringify([stakes.value, demand.value, scope.value])));
    }
    if (gm.npc_roster.length) {
      const roster = card(queue, "Campaign NPCs");
      const list = element("ul");
      for (const npc of gm.npc_roster) {
        list.append(element("li", npc.name + (npc.support_play ? " · Handler support" : "") +
          (npc.present ? " · In this scene" : "")));
      }
      roster.append(list);
    }
  }

  function renderMissionDrafts(view, known, pilots) {
    if (!view || (!view.enabled && !view.drafts.length)) return;
    const panel = timeForm(body, "Draft mission briefing");
    panel.open = briefingExpanded;
    panel.addEventListener("toggle", () => {
      if (panel.isConnected) briefingExpanded = panel.open;
    });
    if (view.enabled && view.can_request) {
      panel.append(element("p", "Generation sends the approved goals, difficulty, mission stage and selected facts to the configured provider. The draft stays with the Handler and facilitator until offered."));
      const facts = (known?.facts ?? []).filter(f => f.status === "current");
      const [label, select] = choiceField("Facts to include", facts.map(f => [f.fact_id, f.statement]), "");
      select.multiple = true;
      if (facts.length) panel.append(label);
      timeSave(panel, "Queue draft", "mission-briefing-queue", () => ({
        facts: [...select.selectedOptions].map(option => option.value).filter(Boolean),
      }));
    }
    for (const draft of view.drafts) {
      const heading = {
        queued: "Queued briefing", running: "Generating briefing", interrupted: "Generation interrupted",
        failed: "Generation failed", stale: "Campaign context changed", ready: "Ready for review",
        approved: "Approved briefing", declined: "Declined briefing",
      }[draft.status];
      const row = card(panel, heading ?? draft.status);
      if (view.enabled && draft.own_request && draft.status === "queued") {
        timeSave(row, "Generate briefing", "mission-briefing-run", () => ({id: draft.id}));
      }
      if (draft.status === "failed" && view.can_request) {
        row.append(element("p", "Check the provider settings, then queue a new draft."));
      }
      if (!draft.proposal) continue;
      row.append(element("p", draft.proposal.objective));
      if (draft.proposal.terms) {
        const terms = element("dl");
        terms.append(
          element("dt", "Boundary"), element("dd", draft.proposal.terms.scope),
          element("dt", "What to confirm"), element("dd", draft.proposal.terms.completion),
        );
        row.append(terms);
      }
      if (draft.proposal.hard_stake) row.append(element("p", draft.proposal.hard_stake));
      if (view.facilitator && draft.status === "ready") {
        timeSave(row, "Approve exact briefing", "mission-briefing-review", () => ({
          id: draft.id, result: draft.result_id, approve: true,
        }));
        timeSave(row, "Decline draft", "mission-briefing-review", () => ({
          id: draft.id, result: draft.result_id, approve: false,
        }));
      }
      if (view.can_request && draft.own_request && draft.status === "approved" && pilots?.length) {
        const [label, invitees] = choiceField("Invite Pilots", pilots.map(x => [x.id, x.label]), "");
        invitees.multiple = true;
        row.append(label);
        timeSave(row, "Send approved briefing", "mission-briefing-offer", () => ({
          briefing_draft: draft.briefing_draft,
          pilots: [...invitees.selectedOptions].map(option => option.value).filter(Boolean),
        }));
      }
    }
  }

  function showSceneOpening(opening) {
    sceneHeader.replaceChildren();
    sceneHeader.hidden = !opening;
    if (!opening) return;
    sceneHeader.append(element("h3", opening.position
      ? opening.location + " · " + slotText(opening.position) : opening.location));
    for (const detail of opening.details) sceneHeader.append(element("p", detail.text));
    if (opening.intro) sceneHeader.append(element("p", opening.intro));
  }

  function renderSceneOpening(view) {
    const {opening, draft} = view;
    showSceneOpening(opening);
    if (!draft) return;
    const row = card(body, "Scene opening");
    const form = timeForm(row, opening ? "Edit scene opening" : "Frame this scene");
    form.open = !opening;
    if (draft.position) form.append(element("p", slotText(draft.position)));
    const [locationLabel, location] = field("Location", draft.location);
    location.maxLength = 120;
    form.append(locationLabel);
    const intro = textArea(form, "Opening line", draft.intro, 600, false);
    const offDuty = element("input");
    offDuty.type = "checkbox";
    offDuty.checked = draft.off_duty === true;
    const offDutyLabel = element("label");
    offDutyLabel.append(offDuty, document.createTextNode("Off-Duty portrayal"));
    form.append(offDutyLabel);
    const choices = draft.suggestions.map(detail => {
      const input = element("input");
      input.type = "checkbox";
      input.checked = draft.selected.includes(detail.id);
      const label = element("label");
      label.append(input, document.createTextNode(detail.text));
      form.append(label);
      return {id: detail.id, input};
    });
    const intent = () => ({
      revision: draft.revision,
      draft: {
        location: location.value, intro: intro.value, off_duty: offDuty.checked,
        details: choices.filter(choice => choice.input.checked).map(choice => choice.id),
      },
    });
    form.append(button("Publish scene opening", async key => {
      if (!location.reportValidity()) return;
      const payload = intent();
      if (payload.draft.details.length > 2) throw new Error("Choose up to two scene details.");
      if (!payload.draft.details.length && !intro.value.trim()) {
        throw new Error("Enter a short opening line or choose a scene detail.");
      }
      await write("scene-opening-publish", payload, key);
      await refresh();
    }, () => JSON.stringify(intent())));
    if (!view.memory?.length) return;
    const memory = timeForm(row, "Private memory review");
    memory.open = !opening;
    const kinds = {promise: "Promise", pressure: "Pressure", corrected_report: "Corrected report", relationship_term: "Relationship term"};
    for (const suggestion of view.memory) {
      const item = timeForm(memory, [kinds[suggestion.kind], suggestion.character].filter(Boolean).join(" · "));
      if (suggestion.kind !== "corrected_report") item.append(element("p", suggestion.text));
      item.append(element("p", "Source scene · " + suggestion.source_label));
      for (const source of suggestion.sources) {
        item.append(element("p", source.text));
        item.append(element("p", "Known to " + source.audience.join(", ")));
      }
      item.append(button("Carry into this scene", async key => {
        try {
          await write("scene-memory-carry", {source_scene: suggestion.source_scene, review: suggestion.review}, key);
        } catch (error) {
          if (/^(STALE_SCENE_MEMORY|OBSERVATION_DISABLED):/.test(error.message)) await refresh();
          throw error;
        }
        await refresh();
        status.textContent = "Memory carried for the approved characters.";
      }));
    }
  }

  async function refresh() {
    if (reviewOnly) {
      const [gm, policy, observation, review, sceneOpening, initiatives] = await Promise.all([
        read("gm-work", true), read("activity-policy", true), read("status", true),
        read("activity-review", true), read("scene-opening", true), read("scene-initiative", true),
      ]);
      body.replaceChildren();
      renderSceneOpening(sceneOpening ?? {});
      renderShadow(policy, observation, review);
      renderSceneInitiatives(gm, initiatives);
      if (gm) renderFacilitator(gm);
      body.append(button("Refresh Director work", refresh));
      return;
    }
    const request = ++setupRequest;
    const workspace = setupPresentation?.context();
    const [work, gm, opening, brief, persona, policy, observation, review, time, timingReview, sessionZero, pilotDossiers, canon, missionDrafts, sceneOpening, nativeHandler, initiatives, alternate, handovers, alternateChoices, alternateBattles] = await Promise.all([
      scene ? read("work", true) : null, scene ? read("gm-work", true) : null,
      read("opening", true), read("opening-brief", true), read("persona-setup", true),
      activityShadow ? read("activity-policy", true) : null,
      activityShadow ? read("status", true) : null,
      activityShadow ? read("activity-review", true) : null,
      read("fictional-time", true),
      scene ? read("timing-review", true) : null,
      !scene ? read("session-zero", true) : null,
      scene ? read("pilot-dossiers", true) : null,
      scene ? Promise.all([
        "canon-window", "canon-proposals", "canon-known", "canon-public", "canon-review",
        "canon-review-window", "canon-world", "canon-witnesses", "canon-briefing",
      ].map(route => read(route, true))) : null,
      scene ? read("mission-briefing", true) : null,
      scene ? read("scene-opening", true) : null,
      scene ? read("handler-native-work", true) : null,
      scene && liveTrial ? read("scene-initiative", true) : null,
      scene && liveTrial ? read("scene-alternate-actors", true) : null,
      scene && liveTrial ? read("scene-alternate-handovers", true) : null,
      scene && liveTrial ? read("scene-alternate-choices", true) : null,
      scene && liveTrial ? read("scene-alternate-battles", true) : null,
    ]);
    if (setupPresentation && (request !== setupRequest || workspace !== setupPresentation.context())) return;
    const active = document.activeElement;
    const previousFocus = body.contains(active) ? active.closest(".campaign-setup-section")?.id : undefined;
    body.replaceChildren();
    if (scene) renderSceneOpening(sceneOpening ?? {});
    if (activityShadow) renderShadow(policy, observation, review, nativeHandler?.signatures);
    renderSceneInitiatives(gm, initiatives);
    renderAlternateControls(alternate?.actors);
    renderNativeHandovers(handovers?.handovers);
    renderAlternateNativeChoices(alternateChoices?.choices);
    renderAlternateInquiries(handovers?.inquiries);
    renderAlternateBattles(alternateBattles);
    if (nativeHandler) renderNativeHandler(nativeHandler);
    if (canon) renderCanon(canon, time?.scenes?.find(booking => booking.id === scene));
    renderMissionDrafts(missionDrafts, canon?.[2], time?.handler_controls?.pilots);
    if (sessionZero && (sessionZero.shared_campaign_setup || sessionZero.owner_preview || sessionZero.can_set_group ||
        sessionZero.in_group || sessionZero.handler_review?.can_decide)) renderSessionZero(sessionZero);
    if (opening) renderOpening(opening);
    if (brief?.launched) renderBrief(brief);
    if (persona) renderPersona(persona, sessionZero?.handler_ready === sessionZero?.viewer &&
      sessionZero?.profile?.control === "ai" ? sessionZero.profile : null,
      canOpenPlayerHandlerSheet(sessionZero));
    const inIntro = sessionZero?.opening && (sessionZero.opening.single_intro_scene
      ? !sessionZero.introduction_room?.archived_at
      : sessionZero.opening_day < sessionZero.opening.first_mission_day);
    if (time && !inIntro && (time.mode === "asynchronous" || time.handler_controls)) {
      const row = card(body, "Fictional time");
      renderCalendar(row, time, time.handler_controls);
      if (time.mode === "asynchronous") renderMissionClock(row, time, time.handler_controls);
      renderTimingReviews(row, time.timing_reviews);
    }
    if (!work && scene) {
      body.append(element("p", "Scene work is unavailable. Check scene membership and consent."));
    } else if (work) {
      renderHandler(work);
      if (activityShadow) renderAIPilotReview(work);
      if (gm) renderFacilitator(gm);
      if (pilotDossiers) renderPilotDossiers(pilotDossiers, work);
      body.append(button("Open Harpy, Gorgon and NPC sheets", () =>
        openSheetPortrayal({activityFetch, scene, kind:"alternate"})));
      renderOwn(work);
    }
    if (!work || !gm) renderTimingReviews(body, timingReview?.items);
    body.append(button(scene ? "Refresh Director work" : "Refresh campaign setup", refresh));
    setupPresentation?.render(sessionZero, previousFocus);
  }

  const loadDesk = () =>
    refresh().catch(error => {
      body.replaceChildren();
      setupPresentation?.render(null);
      status.textContent = error.message;
    });
  if (!scene) return loadDesk;
  desk.addEventListener("toggle", () => {
    if (desk.open) loadDesk();
  });
  read("scene-opening", true).then(view => showSceneOpening(view?.opening)).catch(error => {
    status.textContent = error.message;
  });
  return () => {
    if (desk.open) loadDesk();
    else desk.open = true;
  };
}

async function activityAIRequest(activityFetch, path, options) {
  const response = await activityFetch(path, options);
  const result = await response.json();
  if (!response.ok) {
    const error = new Error(result.error || "AI setup or review is unavailable.");
    error.httpStatus = response.status;
    throw error;
  }
  return result;
}

export function mountActivityAISetup(parent, activityFetch, openReview, showState, context = () => "") {
  const panel = setupSection(parent, "AI setup", "campaign-setup-ai");
  draftScope(panel,"ai-setup");
  panel.hidden = true;
  const setup = element("section");
  const providerBody = element("div");
  const providerStatus = element("p");
  providerStatus.setAttribute("role", "status");
  const refresh = element("button", "Refresh AI setup");
  refresh.type = "button";
  panel.append(setup, providerStatus, providerBody, refresh);
  const probeKeys = new Map();
  let testing = false;
  let loading;
  const roleLabels = {handler:"Handler", pilot:"AI Pilots", director:"Director"};
  const providerLabels = {
    unchecked: "Connection unchecked",
    checking: "Checking connection",
    unused: "Awaiting first response",
    ok: "Response received",
    authentication: "The provider rejected the API key",
    model_access: "The project could not access this model",
    rate_limit: "The provider returned a rate or quota limit",
    timeout: "The provider timed out",
    incomplete: "The provider returned an incomplete response",
    invalid_response: "The response did not match the expected format",
    unavailable: "The provider request failed",
    attempt_limit: "This campaign has reached its daily attempt limit",
    host_attempt_limit: "The Activity host has reached its daily attempt limit",
  };
  const providerUrl = "/api/activity/ai-provider";

  function renderModelSelection(selection) {
    const form = element("form");
    const inputs = new Map();
    for (const [role, labelText] of Object.entries(roleLabels)) {
      const [label, input] = field(labelText + " model ID", selection.models[role] ?? "");
      input.maxLength = 128;
      input.required = role === "handler";
      input.autocomplete = "off";
      form.append(label);
      inputs.set(role, input);
    }
    const limits = new Map();
    for (const [name, text, min, max] of [
      ["attempts", "Campaign attempts per day (UTC)", 1, 1000],
      ["output_tokens", "Maximum output tokens per call", 128, 8000],
    ]) {
      const [label, input] = field(text, String(selection.limits[name]));
      Object.assign(input, {type: "number", min, max, required: true});
      form.append(label);
      limits.set(name, input);
    }
    const save = element("button", "Save model selection and limits");
    save.type = "submit";
    form.append(element("p", "Leave AI Pilots or Director blank to disable that role's model."), save);
    let previous;
    let key;
    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (testing) return;
      const models = Object.fromEntries([...inputs].map(([role, input]) => [role, input.value.trim()]));
      const body = JSON.stringify({
        revision: selection.revision, models,
        limits: Object.fromEntries([...limits].map(([name, input]) => [name, input.valueAsNumber])),
      });
      if (body !== previous) {
        previous = body;
        key = crypto.randomUUID();
      }
      testing = save.disabled = true;
      try {
        const result = await activityAIRequest(activityFetch, "/api/activity/ai-models", {
          method: "POST",
          headers: {"Content-Type": "application/json", "Idempotency-Key": key},
          body,
        });
        renderSetup(result);
        providerStatus.textContent = "Model selection and limits saved.";
      } catch (error) {
        providerStatus.textContent = error.message;
      } finally {
        testing = save.disabled = false;
      }
    });
    setup.append(form);
  }

  function renderProviders(view, enabled) {
    providerBody.replaceChildren();
    const entries = new Map();
    for (const [role, config] of Object.entries(view.roles)) {
      if (!config) continue;
      if (!entries.has(config.model)) entries.set(config.model, {role, config, labels: []});
      entries.get(config.model).labels.push(roleLabels[role]);
    }
    providerBody.append(element("p", "A connection check sends a synthetic request and uses API credits."));
    const {attempts, attempt_limit: limit} = view.usage;
    const reachedLimit = attempts !== null && attempts >= limit;
    providerBody.append(element("p", attempts === null
      ? "Campaign usage is unavailable."
      : attempts + " of " + limit + " campaign attempts used today (UTC)."));
    const tokens = view.tokens_today;
    if (tokens && attempts !== null && attempts > 0) {
      const reported = tokens.reported_usage_calls;
      providerBody.append(element("p",
        "Token totals today (UTC) · " + reported + " of " + attempts + " attempts reported" +
        (reported ? " · " + tokens.input_tokens + " input · " + tokens.output_tokens + " output" : "")));
      if (reported) {
        const part = (count, calls) => calls ? count + (calls < reported ? " (partial)" : "") : "unknown";
        providerBody.append(element("p",
          "Included in input · Cached " + part(tokens.cached_tokens, tokens.cached_calls) +
          " · Written " + part(tokens.cache_write_tokens, tokens.write_calls) +
          " · 30m " + part(tokens.ttl_30m_tokens, tokens.split_calls) +
          " · 12h " + part(tokens.ttl_12h_tokens, tokens.split_calls)));
        providerBody.append(element("p",
          "Included in output · Reasoning " + part(tokens.reasoning_tokens, tokens.reasoning_calls)));
      }
    } else if (tokens === null) {
      providerBody.append(element("p", "Daily token details unavailable."));
    }
    for (const [role, config] of Object.entries(view.roles)) {
      if (!config) providerBody.append(element("p", roleLabels[role] + " · No model selected"));
    }
    for (const {role, config, labels} of entries.values()) {
      const row = element("section");
      row.append(element("h3", labels.join(" · ")), element("p", config.model));
      if (config.reported_usage_calls) {
        row.append(element("p", "Reported tokens · Since startup for this model and limit · " + config.input_tokens + " input · " + config.output_tokens + " output"));
      }
      const connection = providerLabels[config.connection];
      if (connection) row.append(element("p", connection));
      if (!["unused", config.connection].includes(config.last_status)) {
        row.append(element("p", "Latest API call · " + providerLabels[config.last_status]));
      }
      if (reachedLimit) row.append(element("p", providerLabels.attempt_limit));
      const test = element("button", "Check " + labels.join(" / ") + " connection");
      test.type = "button";
      test.disabled = !enabled || config.connection === "checking" || (reachedLimit && !probeKeys.has(role));
      test.addEventListener("click", async () => {
        if (testing) return;
        testing = true;
        test.disabled = true;
        providerStatus.textContent = providerLabels.checking;
        if (!probeKeys.has(role)) probeKeys.set(role, crypto.randomUUID());
        try {
          const result = await activityAIRequest(activityFetch, providerUrl, {method:"POST",
            headers:{"Content-Type":"application/json", "Idempotency-Key":probeKeys.get(role)},
            body:JSON.stringify({role}),
          });
          if (result.result !== "checking") probeKeys.delete(role);
          providerStatus.textContent = providerLabels[result.result];
          renderProviders(result, enabled);
        } catch (error) {
          if ([401, 403, 404].includes(error.httpStatus)) panel.hidden = true;
          else providerStatus.textContent = error.message;
          test.disabled = false;
        } finally {
          testing = false;
        }
      });
      row.append(test);
      providerBody.append(row);
    }
  }

  function renderSetup(view) {
    showState?.(view);
    const [label, uuid] = field("Campaign UUID", view.campaign_id);
    uuid.required = false;
    uuid.readOnly = true;
    const copy = element("button", "Copy campaign UUID");
    copy.type = "button";
    const feedback = element("p");
    feedback.setAttribute("role", "status");
    copy.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(view.campaign_id);
        feedback.textContent = "Campaign UUID copied.";
      } catch {
        uuid.focus();
        uuid.select();
        feedback.textContent = "Campaign UUID selected. Use your copy shortcut.";
      }
    });
    setup.replaceChildren();
    providerBody.replaceChildren();
    if (view.setup_preview) {
      setup.append(element("p", "Facilitator setup status · Read only"));
      setup.append(campaignFacts([
        ["Model provider", view.configured ? "Configured" : "Unconfigured"],
        ...(view.configured ? [["AI assistance", view.ai_on ? "On" : "Off"]] : []),
      ]));
    } else if (!view.configured) {
      setup.append(element("p", "Model connection needs server setup."),
        element("pre", "GIRLFRAME_ACTIVITY_AI_CAMPAIGNS=" + view.campaign_id + ",…"),
        element("p", "Ask the Activity host operator to add this UUID to the existing list. OPENAI_API_KEY stays on the host."));
    } else if (!view.provider) {
      setup.append(element("p", "Server configured. AI controls open for the facilitator after plan sign-off."));
    }
    if (view.policy && !view.setup_preview) {
      const enabled = view.policy.enabled;
      setup.append(campaignFacts([[
        view.configured ? "AI assistance" : "Saved AI assistance", enabled ? "On" : "Off",
      ]]));
      if (view.provider || enabled) {
        const toggle = element("button", enabled ? "Turn AI assistance off" : "Turn AI assistance on");
        toggle.type = "button";
        toggle.addEventListener("click", async () => {
          if (testing) return;
          testing = toggle.disabled = true;
          try {
            renderSetup(await activityAIRequest(activityFetch, "/api/activity/ai-settings", {
              method: "POST",
              headers: {"Content-Type": "application/json", "Idempotency-Key": crypto.randomUUID()},
              body: JSON.stringify({enabled: !enabled, revision: view.policy.revision}),
            }));
            providerStatus.textContent = enabled ? "AI assistance is off." : "AI assistance is on.";
          } catch (error) {
            providerStatus.textContent = error.message;
            toggle.disabled = false;
          } finally {
            testing = false;
          }
        });
        setup.append(toggle);
      }
      if (view.provider) {
        setup.append(element("p", "New shared scene text can go to the configured AI provider for enrolled AI seats. Facilitators can pause campaign replies. Private requests and rules reviews keep their own permissions."));
        renderModelSelection(view.model_selection);
        if (openReview) {
          const review = element("button", "Review Handler and Director Plays");
          review.type = "button";
          review.addEventListener("click", openReview);
          setup.append(review);
        }
        renderProviders(view.provider, enabled);
      }
    }
    const reference = element("div");
    reference.className = "campaign-setup-reference";
    reference.append(label, copy, feedback);
    setup.append(reference);
    panel.hidden = false;
  }

  async function loadSetup() {
    const request = context();
    if (testing || loading === request) return;
    loading = request;
    try {
      const view = await activityAIRequest(activityFetch, "/api/activity/ai-setup");
      if (request === context()) renderSetup(view);
    } catch (error) {
      if (request !== context()) return;
      if ([401, 403, 404].includes(error.httpStatus)) panel.hidden = true;
      else providerStatus.textContent = error.message;
    } finally {
      if (loading === request) loading = undefined;
    }
  }

  refresh.addEventListener("click", loadSetup);
  return loadSetup;
}

export function mountStartFresh(parent, activityFetch, openCampaign) {
  const path = "/api/activity/start-fresh";
  const launch = element("button", "Start fresh");
  launch.type = "button";
  launch.setAttribute("aria-haspopup", "dialog");
  const section = setupSection(parent, "Campaign maintenance", "campaign-setup-maintenance");
  section.hidden = true;
  section.append(launch);
  const dialog = element("dialog");
  dialog.setAttribute("aria-labelledby", "start-fresh-title");
  const title = element("h2", "Start fresh");
  title.id = "start-fresh-title";
  const form = draftScope(element("form"),"start-fresh");
  const [nameLabel, name] = field("New campaign name", "");
  name.maxLength = 80;
  const [confirmationLabel, confirmation] = field("Type the current campaign name", "");
  confirmation.maxLength = 80;
  confirmation.dataset.noTextDraft = "";
  const explanation = element("p");
  const feedback = element("p");
  feedback.setAttribute("role", "status");
  const cancel = element("button", "Cancel");
  cancel.type = "button";
  const confirm = element("button", "Archive and start fresh");
  confirm.type = "submit";
  form.append(explanation, nameLabel, confirmationLabel, confirm, cancel, feedback);
  dialog.append(title, form);
  document.body.append(dialog);
  let current;
  let filing = false;
  let intent;
  let key;
  launch.addEventListener("click", () => {
    if (!current || dialog.open) return;
    form.reset();
    intent = undefined;
    feedback.textContent = "";
    explanation.textContent = `Archive ${current} in a private backup and open a new campaign in this channel with empty scene, character, and Session Zero records.`;
    dialog.showModal();
    name.focus();
  });
  cancel.addEventListener("click", () => { if (!filing) dialog.close(); });
  dialog.addEventListener("cancel", event => { if (filing) event.preventDefault(); });
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (filing) return;
    if (confirmation.value !== current || !name.value.trim()) {
      feedback.textContent = "Enter a new name and type the exact current campaign name.";
      return;
    }
    const body = JSON.stringify({name:name.value, confirmation:confirmation.value});
    if (body !== intent) {
      intent = body;
      key = crypto.randomUUID();
    }
    filing = confirm.disabled = cancel.disabled = true;
    feedback.textContent = "Verifying the backup and creating the new campaign…";
    try {
      const result = await activityAIRequest(activityFetch, path, {method:"POST",
        headers:{"Content-Type":"application/json","Idempotency-Key":key}, body});
      for (let remaining = 90; remaining > 0; remaining--) {
        await new Promise(resolve => setTimeout(resolve, 1000));
        const progress = await activityAIRequest(activityFetch, path + "/" + encodeURIComponent(result.job));
        if (progress.state === "failed") throw new Error(progress.error);
        if (progress.state === "complete") {
          dialog.close();
          openCampaign(progress.campaign_id);
          return;
        }
      }
      throw new Error("The reset is still running. Reopen the Activity from this channel to check its progress.");
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      filing = confirm.disabled = cancel.disabled = false;
    }
  });
  return async () => {
    section.hidden = true;
    try {
      current = (await activityAIRequest(activityFetch, path)).current_name;
      section.hidden = !current;
    } catch {
      current = undefined;
    }
  };
}

export function mountActivityAITrial(parent, activityFetch, openNativePlay) {
  const panel = setupSection(parent, "Reviewed AI scenes", "campaign-setup-reviewed");
  const status = element("p");
  status.setAttribute("role", "status");
  const workspace = element("section");
  const [sceneLabel, scene] = choiceField("Scene", []);
  const refresh = element("button", "Refresh scenes");
  refresh.type = "button";
  sceneLabel.hidden = true;
  panel.append(status, sceneLabel, refresh, workspace);
  let selectedScenes = [];
  let visit = 0;
  let discovery = 0;

  async function openScene() {
    const generation = ++visit;
    workspace.replaceChildren();
    const selection = selectedScenes.find(x => x.id === scene.value);
    if (!selection) return;
    const root = "/api/director/" + encodeURIComponent(selection.id) + "/";
    const reviewOnly = selection.speaker === null;
    mountDirectorDesk(workspace, selection.id, activityFetch, true, true, reviewOnly, openNativePlay);
    if (reviewOnly) return;
    const room = element("section");
    const transcript = element("ol");
    const form = draftScope(element("form"),"reviewed-scene-composer",selection.id);
    const note = element("p");
    const reload = element("button", "Refresh scene dialogue");
    reload.type = "button";
    const text = textArea(form, "In-character dialogue", "", 1000);
    const [channelLabel, channel] = choiceField("Audience", [["comms", "Scene comms"], ["scene", "Scene"], ["private", "Private note"]], "comms");
    const send = element("button", "Send scene dialogue");
    const cancel = element("button", "Cancel correction");
    cancel.type = "button";
    cancel.hidden = true;
    note.setAttribute("role", "status");
    form.append(channelLabel, send, cancel);
    room.append(element("h3", selection.label), reload, note, transcript, form);
    workspace.append(room);
    let correction;
    let pending;

    function clear() {
      correction = undefined;
      pending = undefined;
      text.value = "";
      draftScope(form,"reviewed-scene-composer",selection.id);
      channel.value = "comms";
      channel.disabled = false;
      cancel.hidden = true;
      send.textContent = "Send scene dialogue";
    }

    async function load() {
      const state = await activityAIRequest(activityFetch, root + "status");
      if (generation !== visit) return;
      form.hidden = !(state.consented && state.mode === "shadow");
      transcript.replaceChildren();
      if (form.hidden) {
        note.textContent = state.attendance_consent
          ? "Handler review is on hold."
          : "Scene dialogue opens when observation is enabled and every human participant consents.";
        return;
      }
      note.textContent = state.phase === "ready" ? "A batch is ready for private review." : "";
      const view = await activityAIRequest(activityFetch, root + "timeline");
      if (generation !== visit) return;
      for (const entry of view.entries) {
        const speaker = entry.speaker ?? ({gm:"GM", handler:"Handler", pilot:"Pilot", npc:"NPC",
          external_pilot:"Harpy", gorgon:"Gorgon"}[entry.actor.kind]);
        const item = element("li");
        item.append(element("strong", speaker), element("p", entry.text));
        if (entry.action) item.append(element("p", entry.action));
        if (entry.own_input) {
          const edit = element("button", "Correct my dialogue");
          edit.type = "button";
          edit.addEventListener("click", () => {
            correction = entry;
            pending = undefined;
            text.value = entry.text;
            draftScope(form,"reviewed-scene-correction",selection.id,entry.id);
            channel.value = entry.channel;
            channel.disabled = true;
            cancel.hidden = false;
            send.textContent = "Save correction";
            text.focus();
          });
          item.append(edit);
        }
        transcript.append(item);
      }
    }

    cancel.addEventListener("click", clear);
    reload.addEventListener("click", () => load().catch(error => { note.textContent = error.message; }));
    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (!text.value.trim()) return;
      send.disabled = true;
      try {
        const turn = {
          speaker: selection.speaker, text: text.value.trim(), fictional_channel: channel.value,
          ...(correction ? {source_id: correction.id, expected_source_revision: correction.revision} : {}),
        };
        const signature = JSON.stringify(turn);
        const draftConfirm = draftReceipt(signature,form);
        if (pending?.signature !== signature) {
          const state = await activityAIRequest(activityFetch, root + "status");
          pending = {signature, key: crypto.randomUUID(), body: {...turn, expected_scene_revision: state.scene_revision}};
        }
        if (generation !== visit) return;
        await activityAIRequest(activityFetch, root + "input", {method: "POST", headers: {"Content-Type": "application/json", "Idempotency-Key": pending.key},
          body: JSON.stringify(pending.body), draftConfirm});
        clear();
        await load();
      } catch (error) {
        if (error.httpStatus === 409) pending = undefined;
        note.textContent = error.message;
      } finally {
        send.disabled = false;
      }
    });
    await load();
  }

  async function discover() {
    const count = ++discovery;
    const previous = scene.value;
    const result = await activityAIRequest(activityFetch, "/api/activity/review-scenes");
    if (count !== discovery) return;
    panel.hidden = false;
    selectedScenes = result.scenes;
    scene.replaceChildren(element("option", "Choose…"));
    scene.firstChild.value = "";
    for (const row of selectedScenes) {
      const option = element("option", row.label);
      option.value = row.id;
      scene.append(option);
    }
    status.textContent = selectedScenes.length ? "" : "No open reviewed scenes are available to you.";
    sceneLabel.hidden = !selectedScenes.length;
    scene.value = selectedScenes.some(x => x.id === previous) ? previous
      : selectedScenes.length === 1 ? selectedScenes[0].id : "";
    if (scene.value !== previous) await openScene();
  }

  const showError = error => {
    if ([401, 403, 404].includes(error.httpStatus)) panel.hidden = true;
    else status.textContent = error.message;
  };
  const refreshScenes = () => discover().catch(showError);
  scene.addEventListener("change", () => openScene().catch(showError));
  refresh.addEventListener("click", refreshScenes);
  return {refresh:refreshScenes, open:() => panel.scrollIntoView({block:"start"})};
}
