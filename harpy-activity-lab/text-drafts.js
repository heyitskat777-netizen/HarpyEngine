const editable = 'textarea,input:not([type]),input[type="text"],input[type="number"],input[type="time"]';
const bindings = new WeakMap();
const notices = new WeakMap();
const actionRoots = new WeakMap();
let current;
let request;
let source;
let restoring = false;

export function draftScope(root, ...parts) {
  const scope = JSON.stringify(parts);
  if (root.dataset.textDraft !== scope) root.dataset.textDraft = scope;
  return root;
}

export function draftSource(button, container) {
  actionRoots.set(button, container);
  return button;
}

export function draftDestination(control, ...selectors) {
  const scope = () => draftScope(control, "destination", ...selectors.map(select => select.value));
  for (const select of selectors) select.addEventListener("change", () => {
    const previous = control.dataset.textDraft;
    scope();
    if (control.dataset.textDraft !== previous) control.value = "";
  });
  scope();
}

function fieldKey(control) {
  if (!control.matches(editable) || control.readOnly || control.matches(":disabled") ||
      control.closest("[data-no-text-draft]")) return;
  const scopes = [];
  for (let node = control; node; node = node.parentElement) {
    if (node.dataset.textDraft) scopes.unshift(node.dataset.textDraft);
  }
  if (!scopes.length) return;
  const name = control.dataset.draftField || control.name || control.getAttribute("aria-label")
    || control.labels?.[0]?.textContent.trim();
  if (!name) return;
  const form = control.form;
  const action = form?.dataset.draftAction
    || form?.querySelector('button[type="submit"]')?.textContent.trim() || "";
  const group = control.closest("fieldset")?.querySelector(":scope > legend")?.textContent.trim() || "";
  const key = JSON.stringify([current.perspective, ...scopes, action, group, name]);
  return key.length <= 1200 ? key : undefined;
}

function notice(control, text) {
  const form = control.form ?? control.closest("[data-text-draft]");
  if (!form) return;
  let status = notices.get(form);
  if (!text) {
    status?.remove();
    return;
  }
  if (!status?.isConnected) {
    status = document.createElement("p");
    status.className = "text-draft-status";
    status.setAttribute("role", "status");
    notices.set(form, status);
    form.prepend(status);
  }
  if (status.textContent !== text) status.textContent = text;
}

function bind(control, restore = true) {
  if (!current || !(control instanceof HTMLElement)) return;
  const key = fieldKey(control);
  if (!key) return;
  let binding = bindings.get(control);
  if (binding?.state !== current || binding?.key !== key) {
    binding = {state:current, key, initial:control.value, localOnly:Boolean(control.closest("[data-local-text-draft]"))};
    bindings.set(control, binding);
    control.dataset.draftBound = "";
  }
  const draft = current.fields.get(key);
  if (restore && draft?.value != null && draft.stamp !== binding.applied) {
    binding.applied = draft.stamp;
    if (control.value !== draft.value) {
      control.value = draft.value;
      restoring = true;
      try {
        control.dispatchEvent(new Event("input",{bubbles:true}));
      } finally {
        restoring = false;
      }
      notice(control,draft.conflict ? "Draft restored from this device. A newer copy is on the server." : "Draft restored.");
    }
  } else if (restore && draft?.value === null && binding.applied && binding.applied !== draft.stamp) {
    control.value = binding.initial;
    binding.applied = draft.stamp;
  }
  return binding;
}

function fill(root) {
  if (!current || !root.isConnected) return;
  if (root.matches(editable)) bind(root);
  for (const control of root.querySelectorAll(editable)) bind(control);
}

function persist(state, key, edit, expectedStamp) {
  try {
    const path = state.prefix + key;
    if (expectedStamp && JSON.parse(localStorage.getItem(path))?.stamp !== expectedStamp) return true;
    if (!edit.dirty && edit.value === null) localStorage.removeItem(path);
    else localStorage.setItem(path, JSON.stringify(edit));
    return true;
  } catch {
    return false;
  }
}

function plan(state, delay = 750) {
  if (state !== current || state.syncing || state.awaitingAccess) return;
  clearTimeout(state.timer);
  state.timer = setTimeout(() => synchronize(state),
    Math.max(delay, (state.retryAt ?? 0) - Date.now()));
}

function change(binding, value) {
  const {state,key} = binding;
  const before = state.fields.get(key);
  const entry = {
    revision:before?.revision ?? 0, value, stamp:crypto.randomUUID(),
    localOnly:binding.localOnly, dirty:!binding.localOnly,
  };
  state.fields.set(key, entry);
  binding.applied = entry.stamp;
  const saved = persist(state,key,entry);
  plan(state,saved ? 750 : 0);
  return saved;
}

function deviceStatus(binding) {
  if (binding.local) return "Draft saved on this device.";
  return binding.localOnly ? "Device storage is unavailable." : "Draft sync pending.";
}

export function discardTextDraft(control) {
  const binding = bind(control,false);
  if (binding && binding.state.fields.get(binding.key)?.value != null) change(binding,null);
}

function takeServer(state, key, server, sent) {
  const entry = state.fields.get(key);
  if (sent && entry?.stamp !== sent.stamp) {
    if (entry?.dirty && entry.revision === sent.revision && sent.value === server.value) {
      entry.revision = server.revision;
      persist(state,key,entry,entry.stamp);
    }
    return;
  }
  if (entry?.dirty && entry.value !== server.value) {
    if (entry.revision !== server.revision) {
      entry.revision = server.revision;
      entry.conflict = true;
      persist(state,key,entry,entry.stamp);
    }
    return;
  }
  if (entry?.dirty || !entry || entry.revision !== server.revision) {
    if (entry?.localOnly) return;
    const saved = {...server, stamp:entry?.dirty ? entry.stamp : crypto.randomUUID(), dirty:false};
    state.fields.set(key,saved);
    persist(state,key,saved,entry?.stamp);
  }
}

function pending(state) {
  const entries = [...state.fields].filter(([,entry]) => entry.dirty && !entry.conflict);
  const fields = {};
  let size = 12;
  for (const [key,entry] of entries.slice(0,16)) {
    const value = {revision:entry.revision,value:entry.value};
    size += new TextEncoder().encode(JSON.stringify([key,value])).length;
    if (size > 384 * 1024) break;
    fields[key] = value;
  }
  return fields;
}

function synchronizeStatus(state) {
  for (const control of document.querySelectorAll(editable)) {
    const binding = bindings.get(control);
    if (binding?.state !== state || !binding.notice) continue;
    const entry = state.fields.get(binding.key);
    if (!entry || entry.value === null || entry.stamp !== binding.applied) continue;
    notice(control,entry.localOnly ? deviceStatus(binding)
      : entry.conflict ? "A newer draft is on the server. This edit is kept on this device."
      : entry.dirty ? deviceStatus(binding)
      : "Draft saved.");
  }
}

export function resumeTextDrafts() {
  if (!current) return;
  current.accessVersion++;
  if (current.awaitingAccess) {
    current.awaitingAccess = false;
    plan(current,0);
  }
}

async function synchronize(state) {
  if (state !== current || state.syncing || state.awaitingAccess) return;
  state.syncing = true;
  state.retryAt = 0;
  const accessVersion = state.accessVersion;
  let failed = false;
  try {
    if (!state.loaded) {
      const data = await request();
      if (state !== current) return;
      if (data === null) {
        state.awaitingAccess = accessVersion === state.accessVersion;
        return;
      }
      for (const [key,entry] of Object.entries(data.fields)) takeServer(state,key,entry);
      state.loaded = true;
      fill(document.body);
    }
    const fields = pending(state);
    if (Object.keys(fields).length) {
      const sent = Object.fromEntries(Object.keys(fields).map(key => [key,state.fields.get(key)]));
      const data = await request(fields);
      if (state !== current) return;
      if (data === null) {
        state.awaitingAccess = accessVersion === state.accessVersion;
        return;
      }
      for (const [key,entry] of Object.entries(data.fields)) takeServer(state,key,entry,sent[key]);
    }
    state.failures = 0;
  } catch (error) {
    if (error.retryAfter) state.retryAt = Date.now() + error.retryAfter;
    else failed = true;
  } finally {
    state.syncing = false;
    if (state === current) {
      synchronizeStatus(state);
      if (!failed || ++state.failures <= 2) {
        if (!state.loaded || Object.keys(pending(state)).length) plan(state,failed ? 10000 : 750);
      }
    }
  }
}

export function identifyDrafts(mailbox, perspective) {
  if (current?.mailbox === mailbox && current?.perspective === perspective) return;
  if (current) {
    clearTimeout(current.timer);
    for (const control of document.querySelectorAll("[data-draft-bound]")) {
      const binding = bindings.get(control);
      if (binding?.state === current && binding.applied) control.value = binding.initial;
      bindings.delete(control);
      delete control.dataset.draftBound;
    }
    document.querySelectorAll(".text-draft-status").forEach(status => status.remove());
  }
  current = mailbox ? {
    mailbox, perspective, fields:new Map(), failures:0, accessVersion:0,
    prefix:"foundation-text-draft:" + mailbox + ":",
  } : undefined;
  if (!current) return;
  try {
    for (let index = 0; index < localStorage.length; index++) {
      const path = localStorage.key(index);
      if (!path?.startsWith(current.prefix)) continue;
      const item = JSON.parse(localStorage.getItem(path));
      if (item?.stamp && typeof item.revision === "number" &&
          (typeof item.value === "string" || item.value === null)) {
        current.fields.set(path.slice(current.prefix.length),item);
      }
    }
  } catch {}
  queueMicrotask(() => fill(document.body));
  plan(current,0);
}

// Capture the form that initiated a write, before its handlers await the server.
function action(event) {
  const button = event.type === "submit" ? event.submitter : event.target.closest("button");
  if (event.type === "click" && !button) return;
  const root = actionRoots.get(button) ?? (event.type === "submit" ? event.target
    : button.form ?? button.closest("[data-text-draft]"));
  if (!root) return;
  const snapshot = draftControls(root);
  source = snapshot;
  // A native submit can checkpoint microtasks between capture and form handlers.
  setTimeout(() => { if (source === snapshot) source = undefined; },0);
}

function draftControls(container) {
  return [...container.querySelectorAll(editable)].filter(control => !control.matches(":disabled") && !control.readOnly);
}

function submittedValues(value, values) {
  if (typeof value === "string" || typeof value === "number") values.add(String(value));
  else if (value && typeof value === "object") {
    values.add(JSON.stringify(value));
    if (Array.isArray(value)) {
      if (value.every(item => typeof item === "string")) values.add(value.join("\n"));
      else if (value.every(item => typeof item?.kind === "string" && typeof item?.id === "string")) {
        values.add(value.map(item => item.kind + ":" + item.id).join("\n"));
      }
    }
    for (const child of Object.values(value)) submittedValues(child,values);
  }
}

// A receipt can clear only text included in the write, and only the edit that was sent.
export function draftReceipt(body, container = source) {
  if (!current || !container || typeof body !== "string") return;
  const values = new Set();
  try { submittedValues(JSON.parse(body),values); } catch { return; }
  const state = current;
  const submitted = new Map();
  for (const control of Array.isArray(container) ? container : draftControls(container)) {
    const binding = bindings.get(control);
    if (binding?.state !== state) continue;
    const edit = state.fields.get(binding.key);
    if (edit?.value == null) continue;
    const value = control.value;
    const lines = value.split("\n").map(line => line.trim()).filter(Boolean).join("\n");
    let normalized;
    if (/^\s*[{\[]/.test(value)) {
      try { normalized = JSON.stringify(JSON.parse(value)); } catch {}
    }
    if (value === edit.value &&
        (values.has(value) || values.has(value.trim()) || values.has(lines) || values.has(normalized)
          || control.type === "number" && values.has(String(control.valueAsNumber)))) {
      submitted.set(binding.key,{binding,control,stamp:edit.stamp});
    }
  }
  if (!submitted.size) return;
  return () => {
    if (current !== state) return;
    for (const [key,{binding,control,stamp}] of submitted) {
      if (state.fields.get(key)?.stamp !== stamp) continue;
      change(binding,null);
      notice(control,"");
    }
  };
}

export function installTextDrafts(transport) {
  request = transport;
  document.addEventListener("input",event => {
    const binding = !restoring && event.isTrusted && bind(event.target,false);
    if (!binding) return;
    const {value} = event.target;
    binding.state.failures = 0;
    binding.notice = true;
    binding.local = change(binding,value === "" && binding.initial === "" ? null : value);
    notice(event.target,deviceStatus(binding));
  },true);
  document.addEventListener("click",action,true);
  document.addEventListener("submit",action,true);
  window.addEventListener("online",() => {
    if (!current) return;
    current.failures = 0;
    plan(current,0);
  });
  document.addEventListener("visibilitychange",() => {
    if (current && document.visibilityState === "visible" && (!current.loaded || current.failures)) {
      current.failures = 0;
      plan(current,0);
    }
  });
  new MutationObserver(records => {
    for (const record of records) {
      if (record.type === "attributes") fill(record.target);
      else for (const node of record.addedNodes) if (node.nodeType === Node.ELEMENT_NODE) fill(node);
    }
  }).observe(document.body,{
    subtree:true, childList:true, attributes:true, attributeFilter:["data-text-draft","disabled","readonly"],
  });
}
