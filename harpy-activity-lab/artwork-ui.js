const customArtwork = id => /^upload-[0-9a-f]{32}$/.test(id ?? "");
const maxFileBytes = 8 * 1024 * 1024;

function readImage(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result.split(",", 2)[1]);
    reader.onerror = () => reject(new Error("Read the image again before filing."));
    reader.readAsDataURL(file);
  });
}

export function artworkUI(send, request, scopeKey) {
  const dialog = document.getElementById("artwork-dialog");
  const title = dialog.querySelector("h2");
  const status = dialog.querySelector("#artwork-state");
  const catalogField = dialog.querySelector("[data-artwork-catalog]");
  const select = catalogField.querySelector("select");
  const uploadField = dialog.querySelector("[data-artwork-upload]");
  const fileInput = uploadField.querySelector("input");
  const preview = dialog.querySelector(".artwork-preview");
  const thumbnail = dialog.querySelector(".artwork-thumbnail");
  const thumbnailImage = thumbnail.querySelector("span");
  const crop = dialog.querySelector(".artwork-crop");
  const cropX = crop.querySelector("[data-crop-x]");
  const cropY = crop.querySelector("[data-crop-y]");
  const feedback = dialog.querySelector("[role=status]");
  const save = dialog.querySelector("[data-save-artwork]");
  const images = new Map();
  const pictures = new WeakMap();
  let catalogRequest;
  let editing;
  let pending;
  let imageScope;

  function artworkScope() {
    const next = scopeKey();
    if (next !== imageScope) {
      for (const image of images.values()) image.then(url => URL.revokeObjectURL(url), () => {});
      images.clear();
      imageScope = next;
    }
    return next;
  }

  function catalog() {
    catalogRequest ??= request("catalog").then(response => response.json()).catch(error => {
      catalogRequest = undefined;
      throw error;
    });
    return catalogRequest;
  }

  function imageURL(id, thumbnail) {
    const key = JSON.stringify([id, thumbnail]);
    if (!images.has(key)) {
      const loading = request(id, thumbnail).then(async response => {
        if (response.headers.get("Content-Type") !== "image/webp") {
          throw new Error("Artwork image is unavailable.");
        }
        return URL.createObjectURL(await response.blob());
      }).catch(error => {
        if (images.get(key) === loading) images.delete(key);
        throw error;
      });
      images.set(key, loading);
    }
    return images.get(key);
  }

  function picture(target, id, {decorative = false, thumbnail = false, fallback = "Artwork unavailable."} = {}) {
    const scope = artworkScope();
    const small = thumbnail && customArtwork(id);
    const previous = pictures.get(target);
    if (previous && previous.id === id && previous.scope === scope && previous.small === small
        && previous.decorative === decorative && !previous.failed
        && (!previous.image || previous.image.parentNode === target)) return previous.ready;
    const current = {id, decorative, scope, small};
    pictures.set(target, current);
    if (!id) {
      target.replaceChildren();
      current.ready = Promise.resolve();
      return current.ready;
    }
    if (!target.querySelector("img")) target.textContent = decorative ? fallback : "";
    current.ready = (async () => {
      const image = document.createElement("img");
      try {
        const label = customArtwork(id) ? "Uploaded artwork" : (await catalog()).find(item => item.id === id)?.label;
        if (!label) throw new Error("Artwork is no longer in the catalog.");
        if (scope !== artworkScope()) return;
        image.alt = decorative ? "" : label;
        image.src = await imageURL(id, small);
        await image.decode();
        if (pictures.get(target) === current && scope === artworkScope()) {
          current.image = image;
          target.replaceChildren(image);
        }
      } catch {
        current.failed = true;
        if (pictures.get(target) === current && scope === artworkScope()) target.textContent = fallback;
      }
    })();
    return current.ready;
  }

  const isCurrent = current => current && editing === current && dialog.open && current.scope === scopeKey();

  function controls(current) {
    select.disabled = current.saving || !current.catalogReady;
    fileInput.disabled = Boolean(current.saving);
    crop.disabled = Boolean(current.saving);
    save.disabled = current.saving || (pending ? !pending.ready : !current.catalogReady);
  }

  function clearPreview(resetFile = true) {
    if (pending) URL.revokeObjectURL(pending.url);
    pending = undefined;
    if (resetFile) fileInput.value = "";
    delete preview.dataset.fit;
    crop.hidden = true;
    thumbnail.hidden = true;
    // Invalidate any catalog image that is still decoding before showing a local file.
    picture(preview, null);
    picture(thumbnailImage, null);
    preview.replaceChildren();
    thumbnailImage.replaceChildren();
  }

  function showSelection() {
    const id = select.value;
    if (customArtwork(id)) {
      preview.dataset.fit = editing.kind;
      thumbnail.hidden = editing.kind === "frame";
      if (!thumbnail.hidden) picture(thumbnailImage, id, {thumbnail:true});
    }
    picture(preview, id);
  }

  select.addEventListener("change", () => {
    clearPreview();
    showSelection();
    status.textContent = select.value ? "READY TO FILE" : "CLEAR SELECTION";
    feedback.textContent = "";
    controls(editing);
  });

  function positionPreview() {
    const position = cropX.value + "% " + cropY.value + "%";
    for (const image of [preview.querySelector("img"), thumbnailImage.querySelector("img")]) {
      if (image) image.style.objectPosition = position;
    }
  }

  crop.addEventListener("input", positionPreview);
  fileInput.addEventListener("change", async () => {
    const current = editing;
    const file = fileInput.files[0];
    clearPreview(false);
    if (!file || file.size > maxFileBytes) {
      showSelection();
      if (file) {
        fileInput.value = "";
        status.textContent = "IMAGE TOO LARGE";
        feedback.textContent = "Choose an image up to 8 MB.";
      }
      controls(current);
      return;
    }
    const chosen = {file, url:URL.createObjectURL(file)};
    pending = chosen;
    status.textContent = "PREPARING PREVIEW";
    feedback.textContent = "";
    controls(current);
    const image = document.createElement("img");
    image.alt = current.kind === "frame" ? "Frame artwork preview" : "Portrait preview";
    image.src = chosen.url;
    try {
      await image.decode();
      if (!isCurrent(current) || pending !== chosen) return;
      if (image.naturalWidth * image.naturalHeight > 24_000_000) {
        throw new Error("Choose an image of 24 megapixels or less.");
      }
      preview.dataset.fit = current.kind;
      preview.replaceChildren(image);
      if (current.kind !== "frame") {
        const small = image.cloneNode();
        small.alt = "";
        thumbnailImage.replaceChildren(small);
        thumbnail.hidden = false;
        cropX.value = cropY.value = "50";
        crop.hidden = false;
        positionPreview();
      }
      chosen.ready = true;
      status.textContent = "READY TO FILE";
    } catch (error) {
      if (!isCurrent(current) || pending !== chosen) return;
      clearPreview();
      showSelection();
      status.textContent = "IMAGE UNAVAILABLE";
      feedback.textContent = image.naturalWidth ? error.message : "Choose a readable JPEG, PNG, or WebP image.";
    } finally {
      if (isCurrent(current)) controls(current);
    }
  });

  save.addEventListener("click", async () => {
    const current = editing;
    if (!isCurrent(current) || current.saving || save.disabled) return;
    current.saving = true;
    controls(current);
    status.textContent = "FILING IMAGE";
    feedback.textContent = "";
    try {
      const data = {kind:current.kind, target:current.target, previous:current.previous};
      if (current.subject) data.subject = current.subject;
      const step = pending ? "artwork-upload" : "artwork";
      if (pending) {
        data.crop = current.kind === "frame" ? null : [Number(cropX.value), Number(cropY.value)];
        data.image = await readImage(pending.file);
      } else {
        data.artwork = select.value || null;
      }
      if (!isCurrent(current)) return;
      const result = await send(step, data, undefined, !current.onSave);
      if (current.scope === scopeKey()) current.onSave?.(result.artwork);
      if (isCurrent(current)) dialog.close();
    } catch (error) {
      if (isCurrent(current)) {
        status.textContent = "SAVE FAILED";
        feedback.textContent = error.message;
      }
    } finally {
      if (isCurrent(current)) {
        current.saving = false;
        controls(current);
      }
    }
  });

  dialog.addEventListener("close", () => {
    if (dialog.open) return;
    clearPreview();
    editing = undefined;
  });

  async function open(kind, target, previous, label, onSave, subject) {
    const current = {kind, target, subject, previous:previous ?? null, onSave, scope:artworkScope()};
    editing = current;
    title.textContent = "Artwork / " + label;
    clearPreview();
    uploadField.hidden = !subject || kind === "scene";
    catalogField.hidden = kind === "handler" && !previous;
    select.replaceChildren(new Option("No artwork", ""));
    if (customArtwork(previous)) select.append(new Option("Uploaded image", previous));
    status.textContent = "READING CATALOG";
    feedback.textContent = "";
    controls(current);
    dialog.showModal();
    try {
      const entries = kind === "handler" ? [] : await catalog();
      if (!isCurrent(current)) return;
      const groups = new Map();
      for (const entry of entries.filter(item => item.kind === kind)) {
        if (!groups.has(entry.group)) {
          const group = document.createElement("optgroup");
          group.label = entry.group;
          groups.set(entry.group, group);
          select.append(group);
        }
        groups.get(entry.group).append(new Option(entry.label, entry.id));
      }
      if (previous && (customArtwork(previous) || entries.some(item => item.id === previous))) {
        select.value = previous;
      }
      if (!pending) {
        showSelection();
        status.textContent = select.value ? "IMAGE ON FILE" : "SELECT IMAGE";
      }
      current.catalogReady = true;
      controls(current);
      if (catalogField.hidden) fileInput.focus();
      else select.focus();
    } catch (error) {
      if (isCurrent(current)) {
        status.textContent = "CATALOG UNAVAILABLE";
        feedback.textContent = error.message;
      }
    }
  }

  return {picture, open};
}
