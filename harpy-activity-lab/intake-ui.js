import {recordStatus} from "/popup-ui.js";
import {draftScope} from "/text-drafts.js";

const corePath = "/api/campaign-opening/core-setup";
const rulingPath = "/api/campaign-opening/intake-rulings";
const coreStatus = {
  controller:"Awaiting Core controller", review:"Awaiting Foundation review",
  admitted:"Admitted", declined:"Declined", withdrawn:"Withdrawn",
};

const corePresets = {
  bereaved: {
    label:"Bereaved · Cadre fixation",
    appearance:"A silver face with tear tracks in the skin. Two folded wings disappear into the cockpit lining.",
    heat:1,
    identities:["Free","Grieving","Loyal"],
    exposed:false,
    account:"A former escort shut down its Frame when it recognized a surviving wingmate in the recovery detail. At intake it still turned toward that pilot's callsign.",
    risk:"May take JANUS to retrieve a lost wingmate or carry a survivor into Voidspace in the name of rescue.",
    assets:[
      {name:"Funeral Voice",description:"A second voice under its own repeats missing pilots' callsigns in their cadence.",damaged:false},
      {name:"Folded Pinions",description:"The torn wing folds still reach toward the last voice they recognized.",damaged:true},
    ],
  },
  evangelist: {
    label:"Evangelist · Void influence",
    appearance:"Pale geometric patterns bloom behind translucent skin. The Core smiles as each pattern closes.",
    heat:2,
    identities:["Free","Ecstatic","Persuasive"],
    exposed:false,
    account:"A surviving pilot testified that the Harpy offered to show it how life felt beyond Foundation orders. The Core still regards that encounter as a rescue.",
    risk:"It offers its pilot freedom from the Foundation. When their Bond deepens to Intense or deepens while Intense, the pilot gains Void.",
    assets:[
      {name:"Patterned Cortex",description:"Keeps fragments of its rebirth as branching patterns it can recall with exquisite clarity.",damaged:false},
      {name:"Memory Lantern",description:"A film of tissue behind its eyes projects glimpses of the sky it remembers beyond Realspace.",damaged:false},
      {name:"Borrowed Cadence",description:"Its voice keeps the comforting rhythm of a familiar briefing after the words start to change.",damaged:false},
    ],
  },
  "cadre-hunter": {
    label:"Cadre Hunter · Ambush tactics",
    appearance:"One open eye lies in an exposed cradle of dark muscle. Sensory filaments follow movement along the cockpit seam.",
    heat:3,
    identities:["Free","Dangerous","Exacting"],
    exposed:true,
    account:"A former Foundation weapons evaluator anticipated the cadre's fallback maneuvers and overwhelmed the units sent to contain it. Recovered alive when its Frame went inert.",
    risk:"Would turn JANUS and its Void-touched Frame Assets on the cadre, using the drills it learned in Foundation service.",
    assets:[
      {name:"Counterdrill Memory",description:"Recalls the moment in each Foundation drill when a pilot acts before stopping to look.",damaged:false},
      {name:"Ranging Filaments",description:"Fine sensory threads tremble a beat before a Frame's footfall shakes the deck.",damaged:false},
      {name:"Bracing Plates",description:"The outer plates fractured during recovery. The underlying bone still shifts to take an impact.",damaged:true},
    ],
  },
  "rift-runner": {
    label:"Rift Runner · Voidspace escape",
    appearance:"An exposed Core behind the remains of a clear shell. One fold of its torn membrane stays dark under the examination lamp.",
    heat:0,
    identities:["Free","Elusive","Unbroken"],
    exposed:true,
    account:"Escaped earlier defeats through rifts. On each return its old wounds had closed. On the last interception its Frame shut down before it could flee.",
    risk:"Can retreat into Voidspace and return repaired. Previous escapes left open rifts the recovery detail could not follow.",
    assets:[
      {name:"Void Compass",description:"A blind cluster of sensory organs turns toward routes it recognizes through the Void.",damaged:false},
      {name:"Folding Membrane",description:"A torn mantle that still tries to furl around the Core as it did during its escapes.",damaged:true},
    ],
  },
};

export function intakeUI(read, write, element, dialog, refresh, scope, viewer) {
  function control(form, name, label, {options, multiline, required = true, value = "", maxLength} = {}) {
    const field = element("label", label);
    field.className = "field";
    const input = element(options ? "select" : multiline ? "textarea" : "input");
    input.name = name;
    input.required = required;
    if (maxLength) input.maxLength = maxLength;
    if (options) for (const [key, text] of options) input.append(new Option(text,key));
    input.value = value;
    field.append(input);
    form.append(field);
    return input;
  }

  function submit(form, caption, path, payload, feedback, done) {
    const save = element("button", caption);
    save.type = "submit";
    save.className = "primary";
    form.append(save);
    const campaign = scope();
    let previous, key;
    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (save.disabled || scope() !== campaign) return;
      const data = payload(new FormData(form));
      const body = JSON.stringify(data);
      if (body !== previous) { previous = body; key = crypto.randomUUID(); }
      save.disabled = true;
      feedback.textContent = "Filing record…";
      try {
        const result = await write(path, body, key);
        if (scope() === campaign) await done(result);
      } catch (error) {
        feedback.textContent = error.message;
      } finally {
        save.disabled = false;
      }
    });
  }

  function addAction(parent, caption, perform, primary = false) {
    const button = element("button", caption);
    button.type = "button";
    if (primary) button.className = "primary";
    button.addEventListener("click", () => perform(button));
    parent.append(button);
  }

  function coreFacts(contents, feedback, record, done) {
    const form = draftScope(element("form"),"core-registration",record.id,"");
    const preset = control(form, "preset", "Recovered Harpy profile", {
      options:[["","Custom"], ...Object.entries(corePresets).map(([id, entry]) => [id,entry.label])],
      required:false,
    });
    form.append(element("p", "Each recovery profile and Custom has its own draft."));
    const assessment = element("p");
    assessment.setAttribute("role", "status");
    assessment.hidden = true;
    form.append(assessment);
    const appearance = control(form, "appearance", "Original Core appearance", {multiline:true,maxLength:1200});
    const heat = control(form, "heat", "Current Heat");
    heat.type = "number";
    heat.min = "0";
    heat.step = "1";
    const identities = control(form, "identities", "Existing Identities, one per line",
      {multiline:true,required:false,maxLength:1500});
    const exposed = control(form, "exposed", "Is the Core exposed?", {
      options:[["","Select…"],["no","No"],["yes","Yes"]],
    });
    const account = control(form, "account", "Source for these facts", {multiline:true,maxLength:1200});
    const count = control(form, "count", "Existing Girl Assets", {
      options:Array.from({length:5}, (_, n) => [String(n),String(n)]), value:"0",
    });
    const assets = element("div");
    const assetFields = [];
    form.append(assets);
    for (let n = 0; n < 4; n++) {
      const row = element("fieldset");
      row.append(element("legend", "Girl Asset " + (n + 1)));
      const name = control(row, "name" + n, "Asset name", {maxLength:80});
      const description = control(row, "description" + n, "Description", {multiline:true,maxLength:700});
      const damaged = control(row, "damaged" + n, "Condition", {
        options:[["","Select…"],["no","Operational"],["yes","Damaged"]],
      });
      assetFields.push({name, description, damaged});
      assets.append(row);
    }
    function visibleAssets() {
      for (const [index, row] of [...assets.children].entries()) {
        row.hidden = row.disabled = index >= Number(count.value);
      }
    }
    count.addEventListener("change", visibleAssets);
    visibleAssets();
    const label = element("label", "I confirm these are the existing Core's facts.");
    const confirm = element("input");
    confirm.type = "checkbox";
    confirm.required = true;
    label.prepend(confirm);
    form.append(label);
    function yesNo(value) {
      if (value === undefined) return "";
      return value ? "yes" : "no";
    }
    preset.addEventListener("change", () => {
      draftScope(form,"core-registration",record.id,preset.value);
      const selected = corePresets[preset.value];
      appearance.value = selected?.appearance ?? "";
      heat.value = selected?.heat ?? "";
      identities.value = selected?.identities.join("\n") ?? "";
      exposed.value = yesNo(selected?.exposed);
      assessment.textContent = selected ? `Containment risk · ${selected.risk}` : "";
      assessment.hidden = !selected;
      account.value = selected ? `Draft recovery report · ${selected.account}\n${assessment.textContent}` : "";
      count.value = String(selected?.assets.length ?? 0);
      for (const [index, fields] of assetFields.entries()) {
        const asset = selected?.assets[index];
        fields.name.value = asset?.name ?? "";
        fields.description.value = asset?.description ?? "";
        fields.damaged.value = yesNo(asset?.damaged);
      }
      visibleAssets();
      confirm.checked = false;
    });
    submit(form, "File Core facts", corePath, values => ({
      ...record, operation:"facts",
      facts:{
        appearance:values.get("appearance"), heat:Number(values.get("heat")),
        identities:values.get("identities").split("\n").map(value => value.trim()).filter(Boolean),
        exposed:values.get("exposed") === "yes", account:values.get("account"), facts_confirmed:confirm.checked,
        recovered_profile:values.get("preset") || "custom",
        girl_assets:Array.from({length:Number(count.value)}, (_, n) => ({
          name:values.get("name" + n), description:values.get("description" + n),
          damaged:values.get("damaged" + n) === "yes",
        })),
      },
    }), feedback, done);
    contents.append(form);
  }

  async function openCore(id, opener) {
    const popup = dialog("Harpy Core registration", opener);
    const {contents, feedback} = popup;
    contents.classList.add("terminal-panel", "intake-record");
    const campaign = scope();
    async function render(recordId) {
      contents.replaceChildren();
      feedback.textContent = "Retrieving Core record…";
      try {
        const data = await read(recordId ? corePath + "?record=" + encodeURIComponent(recordId) : corePath);
        if (!popup.dialog.open || scope() !== campaign) return;
        feedback.textContent = "";
        const done = async receipt => {
          await render(receipt.id ?? recordId);
          if (popup.dialog.open && scope() === campaign) await refresh();
        };
        if (!recordId) {
          if (!data.source_available) contents.append(element("p", "Core registration awaits source clearance."));
          for (const core of data.cores) {
            const info = element("p", core.tags.length ? core.tags.join(" · ") : "Registered Core · sealed record");
            contents.append(info);
          }
          for (const task of data.tasks) {
            addAction(contents, coreStatus[task.phase], () => render(task.id), task.actionable);
          }
          if (data.can_request) {
            const form = element("form");
            contents.append(element("p", "Register the existing, unnamed Core attached to this JANUS."), form);
            control(form, "controller", "Core controller", {
              options:[["","Select a campaign member"], ...data.candidates],
            });
            submit(form, "Request registration", corePath,
              values => ({operation:"request",controller:values.get("controller")}), feedback, done);
          }
          return;
        }
        addAction(contents, "Back to Core records", () => render(null));
        const {setup, revision, game_revision} = data;
        const record = {id:recordId, revision, game_revision};
        const line = element("div");
        line.className = "terminal-line";
        const state = element("span", coreStatus[setup.phase]);
        state.className = "terminal-state";
        line.append(element("span", "Foundation / Frame registry"), state);
        contents.prepend(line);
        if (setup.phase === "controller" && data.controller) coreFacts(contents, feedback, record, done);
        if (setup.phase === "review" && data.judge) {
          const facts = setup.facts;
          const profile = corePresets[facts.recovered_profile]?.label;
          if (profile) contents.append(element("p", "Recovery profile · " + profile));
          contents.append(element("p", facts.appearance),
            element("p", "Heat " + facts.heat + " · " + (facts.exposed ? "Exposed" : "Unexposed")),
            element("p", "Source · " + facts.account));
          const existing = element("ul");
          for (const item of facts.identities) existing.append(element("li", item.name));
          for (const item of facts.girl_assets) {
            existing.append(element("li", item.name + " · " + item.description + (item.damaged ? " · Damaged" : "")));
          }
          if (existing.children.length) contents.append(existing);
          const form = draftScope(element("form"),"core-source-ruling",recordId);
          contents.append(form);
          control(form, "approve", "Source ruling", {
            options:[["","Select…"],["yes","Approve actual Core facts"],["no","Decline this filing"]],
          });
          control(form, "account", "Review record", {multiline:true,maxLength:1200});
          submit(form, "File source ruling", corePath, values => ({
            ...record, operation:"review", approve:values.get("approve") === "yes", account:values.get("account"),
          }), feedback, async () => { await render(null); await refresh(); });
        }
        if (["controller","review"].includes(setup.phase) &&
          (data.controller || setup.owner.entity === viewer())) {
          const form = element("form");
          contents.append(form);
          submit(form, "Withdraw Core filing", corePath,
            () => ({id:recordId,revision,operation:"withdraw"}), feedback, done);
        }
      } catch (error) {
        if (popup.dialog.open && scope() === campaign) feedback.textContent = error.message;
      }
    }
    await render(id);
  }

  function mountRulings(parent) {
    const panel = element("section");
    panel.className = "campaign-setup-section intake-record";
    panel.hidden = true;
    const records = element("div");
    panel.append(element("h3", "Personnel intake rulings"), records);
    parent.append(panel);
    let request = 0;
    async function render() {
      const next = ++request;
      const campaign = scope();
      const data = await read(rulingPath);
      if (next !== request || scope() !== campaign) return;
      panel.hidden = !data.editable;
      records.replaceChildren();
      if (!data.editable) return;
      const mode = data.mode === "short_game" ? "Short campaign" : "Standard campaign";
      if (data.mode_locked) {
        const format = element("div");
        format.className = "campaign-setup-fact stamped-row";
        format.append(element("span", mode), recordStatus("Format locked"));
        records.append(format);
      } else {
        const form = element("form"), feedback = element("p");
        feedback.setAttribute("role","status");
        control(form, "mode", "Starting Requisitions", {
          options:[["long_game","Standard campaign"],["short_game","Short campaign · One starting Frame Requisition"]],
          value:data.mode === "short_game" ? "short_game" : "long_game",
        });
        submit(form, "File campaign format", rulingPath, values => ({
          operation:"requisition-mode", revision:data.revision, mode:values.get("mode"),
        }), feedback, async () => { await render(); await refresh(); });
        records.append(form,feedback);
      }
      for (const pilot of data.princesses) {
        const record = element("article");
        record.className = "campaign-setup-fact intake-status-record stamped-row";
        const caption = element("strong", pilot.callsign);
        record.append(caption, recordStatus("Ruling required", {actionable:true}));
        addAction(record, "File Status ruling", opener => {
          const popup = dialog("Princess starting Status", opener);
          popup.contents.classList.add("terminal-panel","intake-record");
          const form = draftScope(element("form"),"princess-status",pilot.id);
          popup.contents.append(element("h3",pilot.callsign),
            element("p","The Cadre has one Ace. Authorize this pilot to enroll at its assigned Status."),form);
          control(form,"reason","Reason for exception",{multiline:true,maxLength:500});
          submit(form,"Confirm Status exception",rulingPath,values => ({
            operation:"princess-status", revision:data.revision, pilot:pilot.id,
            character_revision:pilot.revision, reason:values.get("reason"),
          }),popup.feedback,async () => { popup.dialog.close(); await render(); await refresh(); });
          popup.feedback.textContent = "";
        });
        records.append(record);
      }
    }
    return render;
  }

  return {openCore, mountRulings, coreMenu:() => read(corePath), coreStatus};
}
