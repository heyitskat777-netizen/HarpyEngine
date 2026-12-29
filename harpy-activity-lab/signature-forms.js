/** Shared human Play forms. The caller supplies the signed scene and transport. */
import {draftDestination} from "/text-drafts.js";

function element(tag, text) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  return node;
}

export function field(label, value) {
  const row = element("label", label);
  const input = element("input");
  input.required = true;
  input.value = value ?? "";
  row.append(input);
  return [row, input];
}

export function textArea(panel, label, value, maxLength, required = true) {
  const row = element("label", label);
  const text = element("textarea");
  text.value = value ?? "";
  text.maxLength = maxLength;
  text.required = required;
  row.append(text);
  panel.append(row);
  return text;
}

export function choiceField(label, choices, value) {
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

export const handlerPlayTitles = {
  brief: "Brief Them on the Situation", support: "Introduce the Support",
  expectation: "Place an Expectation on Them", dress_them_down: "Dress Them Down",
  get_them_alone: "Get Them Alone", break_down: "Break Down",
  catch_more_flies_with_honey: "Catch More Flies With Honey",
  head_to_the_lab: "Head to the Lab", rebel_sympathizers: "Rebel Sympathizers",
  conditioning_phrases: "Conditioning Phrases",
};

export function menu(parent, label, choices) {
  const [caption, control] = choiceField(label, choices);
  parent.append(caption);
  return control;
}

export function nativeInputs(row, fields) {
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

export function nativeChoiceForm(row, fields) {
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

export function renderNativeHandler(native, {
  body, scene, write, refresh, button, card, status, read, routeId,
}) {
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
          const preparation = item.preparation ?? await read("handler-hunt/" + routeId(item.id));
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

}
