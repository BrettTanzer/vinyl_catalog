"use strict";

const state = {
  activeStep: "collection",
  searchMethod: "photo",
  searchQuery: null,
  candidates: [],
  matchExplanation: null,
  photoFile: null,
  photoUrl: null,
  photoRapidMode: true,
  comparisonIds: [],
  selectedReleaseId: null,
  selectedCandidate: null,
  releaseDetail: null,
  questions: [],
  preview: null,
  copyValues: null,
  importResult: null,
  currentRecord: null,
  collection: [],
  playbackVinylId: null,
  playbackSelectionKnown: false,
  locations: [],
  devices: [],
  currentDevice: null,
  loading: false,
};

const COLLECTION_SORT_KEY = "vinyl-catalog.collection-sort";
const APPEARANCE_KEY = "vinyl-catalog.appearance";

function applyAppearance(theme) {
  const normalized = theme === "70s" ? "70s" : "modern";
  document.documentElement.dataset.theme = normalized;
  window.localStorage.setItem(APPEARANCE_KEY, normalized);
  document.querySelectorAll("[data-theme-choice]").forEach((button) => {
    const selected = button.dataset.themeChoice === normalized;
    button.setAttribute("aria-pressed", selected ? "true" : "false");
  });
}

export function sortCollectionItems(items, sort) {
  const primary = sort.startsWith("artist_") ? "artist_names" : "album_title";
  const secondary = primary === "artist_names" ? "album_title" : "artist_names";
  const direction = sort.endsWith("_desc") ? -1 : 1;
  const compareText = (left, right) => String(left || "").localeCompare(
    String(right || ""),
    undefined,
    { sensitivity: "base", numeric: true },
  );
  return [...items].sort((left, right) => {
    const primaryResult = compareText(left[primary], right[primary]) * direction;
    return primaryResult
      || compareText(left[secondary], right[secondary])
      || compareText(left.vinyl_id, right.vinyl_id);
  });
}

export function normalizeDiscogsReleaseId(value) {
  if (typeof value === "number" && Number.isInteger(value) && value > 0) {
    return value;
  }
  if (typeof value === "string" && /^\d+$/.test(value.trim())) {
    const releaseId = Number(value);
    return Number.isInteger(releaseId) && releaseId > 0 ? releaseId : null;
  }
  return null;
}

export function selectPrimaryCandidate(selectionState, releaseId) {
  const normalizedId = normalizeDiscogsReleaseId(releaseId);
  return {
    ...selectionState,
    selectedReleaseId: normalizedId,
    releaseDetail: null,
    preview: null,
    copyValues: null,
  };
}

export function clearCandidateSelection(selectionState) {
  return {
    ...selectionState,
    comparisonIds: [],
    selectedReleaseId: null,
    releaseDetail: null,
    questions: [],
    preview: null,
    copyValues: null,
    importResult: null,
  };
}

export function canSelectPhysicalRecord(selectionState) {
  return normalizeDiscogsReleaseId(selectionState.selectedReleaseId) !== null;
}

export function toggleComparisonCandidate(comparisonIds, releaseId) {
  const normalizedId = normalizeDiscogsReleaseId(releaseId);
  if (normalizedId === null) return [...comparisonIds];
  if (comparisonIds.includes(normalizedId)) {
    return comparisonIds.filter((id) => id !== normalizedId);
  }
  if (comparisonIds.length >= 5) return [...comparisonIds];
  return [...comparisonIds, normalizedId];
}

const statusRegion = document.querySelector("#app-status");
const errorSummary = document.querySelector("#app-error");

function setStatus(message, loading = false) {
  statusRegion.textContent = message || "";
  statusRegion.classList.toggle("loading", loading);
}

function showError(message, code = null) {
  errorSummary.hidden = false;
  errorSummary.textContent = code ? `${code}: ${message}` : message;
  errorSummary.scrollIntoView({ block: "nearest" });
}

function clearError() {
  errorSummary.hidden = true;
  errorSummary.textContent = "";
}

function safeText(parent, tag, text, className = "") {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== null && text !== undefined && text !== "") {
    element.textContent = String(text);
  }
  parent.appendChild(element);
  return element;
}

function safeExternalUrl(value) {
  if (typeof value !== "string") return null;
  try {
    const url = new URL(value, window.location.origin);
    if (url.origin === "null") return null;
    if (url.protocol !== "https:" && url.protocol !== "http:") return null;
    return url.href;
  } catch (_error) {
    return null;
  }
}

async function setHomeViewGroup(device, joined) {
  clearError();
  setStatus(joined ? "Adding player to HomeView..." : "Returning player to its queue...", true);
  try {
    await apiRequest("/api/playback/group", {
      method: "POST",
      body: JSON.stringify({
        entity_id: device.home_assistant_entity_id,
        joined,
      }),
    });
    await showDevices();
    setStatus(joined ? `${device.name} added to HomeView.` : `${device.name} removed from HomeView.`);
  } catch (error) {
    showError(error.message, error.code);
    setStatus("");
  }
}

function catalogImageUrl(image) {
  const externalUrl = safeExternalUrl(image?.external_url);
  if (externalUrl) return externalUrl;
  if (image?.image_id && image?.local_file_ref) {
    return safeExternalUrl(
      `/api/images/${encodeURIComponent(image.image_id)}/content`,
    );
  }
  return null;
}

async function apiRequest(path, options = {}, timeoutMs = 20000) {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(new URL(path.replace(/^\//, ""), document.baseURI), {
      ...options,
      signal: controller.signal,
      headers: {
        ...(options.body ? { "Content-Type": "application/json" } : {}),
        ...(options.headers || {}),
      },
    });
    let payload = null;
    const contentType = response.headers.get("content-type") || "";
    try {
      payload = contentType.includes("application/json")
        ? await response.json()
        : { message: await response.text() };
    } catch (_error) {
      payload = { message: "The server returned an unreadable response." };
    }
    if (!response.ok) {
      const apiError = payload?.error;
      const error = new Error(apiError?.message || payload?.message || "The request failed.");
      error.code = apiError?.code || `http_${response.status}`;
      error.details = apiError?.details || [];
      throw error;
    }
    return payload;
  } catch (error) {
    if (error.name === "AbortError") {
      const timeoutError = new Error("The request timed out. Try again.");
      timeoutError.code = "request_timeout";
      throw timeoutError;
    }
    if (error instanceof TypeError) {
      const networkError = new Error("Could not reach Vinyl Catalog. Check your local connection.");
      networkError.code = "network_error";
      throw networkError;
    }
    throw error;
  } finally {
    window.clearTimeout(timeout);
  }
}

async function prepareCoverUpload(file) {
  if (!file.type.startsWith("image/")) return file;
  const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
  const scale = Math.min(1, 1600 / Math.max(bitmap.width, bitmap.height));
  if (scale === 1) {
    bitmap.close();
    return file;
  }
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(bitmap.width * scale));
  canvas.height = Math.max(1, Math.round(bitmap.height * scale));
  const context = canvas.getContext("2d");
  context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close();
  const type = file.type === "image/png" ? "image/png" : "image/jpeg";
  return new Promise((resolve, reject) => {
    canvas.toBlob(
      (blob) => blob ? resolve(blob) : reject(new Error("Could not prepare the image.")),
      type,
      0.9,
    );
  });
}

function goToStep(step) {
  const allowed = [
    "collection", "devices", "device", "find", "candidates", "copy", "complete", "record",
  ];
  if (!allowed.includes(step)) return;
  state.activeStep = step;
  document.querySelectorAll("[data-step-panel]").forEach((panel) => {
    panel.hidden = panel.dataset.stepPanel !== step;
  });
  document.querySelectorAll("#progress-list li").forEach((item) => {
    if (item.dataset.step === step) item.setAttribute("aria-current", "step");
    else item.removeAttribute("aria-current");
  });
  document.querySelector(".progress").hidden =
    step === "collection"
    || step === "record"
    || step === "devices"
    || step === "device";
  clearError();
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function invalidateDownstream(through = "preview") {
  const cleared = clearCandidateSelection(state);
  Object.assign(state, cleared);
  document.querySelector("#select-album").disabled = true;
  if (through === "search") {
    state.candidates = [];
  }
}

function switchSearchMethod(method) {
  state.searchMethod = method;
  document.querySelectorAll("[data-search-method]").forEach((tab) => {
    tab.setAttribute("aria-selected", tab.dataset.searchMethod === method ? "true" : "false");
  });
  document.querySelectorAll("[data-method-panel]").forEach((panel) => {
    panel.hidden = panel.dataset.methodPanel !== method;
  });
}

function getSearchFormValues(method) {
  if (method === "barcode") {
    return { barcode: document.querySelector("#barcode").value.trim() };
  }
  if (method === "artist_title") {
    return {
      artist: document.querySelector("#artist").value.trim(),
      title: document.querySelector("#release-title").value.trim(),
    };
  }
  return {
    catalog_number: document.querySelector("#catalog-number").value.trim(),
    label: document.querySelector("#label-name").value.trim(),
  };
}

function validateSearch(method, values) {
  document.querySelectorAll(".field-error").forEach((element) => {
    element.textContent = "";
  });
  let valid = true;
  const requireField = (fieldId, value, message) => {
    if (!value) {
      document.querySelector(`#${fieldId}-error`).textContent = message;
      valid = false;
    }
  };
  if (method === "barcode") requireField("barcode", values.barcode, "Enter a barcode.");
  if (method === "artist_title") {
    requireField("artist", values.artist, "Enter an artist.");
    requireField("release-title", values.title, "Enter an album or release title.");
  }
  if (method === "catalog_number") {
    requireField("catalog-number", values.catalog_number, "Enter a catalog number.");
  }
  return valid;
}

async function submitSearch(method, values) {
  clearError();
  if (!validateSearch(method, values)) return;
  invalidateDownstream("search");
  state.searchQuery = values;
  setStatus("Searching Discogs...", true);

  let path;
  let payload;
  if (method === "barcode") {
    path = "/api/cataloging/discogs/search/barcode";
    payload = { barcode: values.barcode };
  } else if (method === "artist_title") {
    path = "/api/cataloging/discogs/search/artist-title";
    payload = values;
  } else {
    path = "/api/cataloging/discogs/search/catalog-number";
    payload = values;
  }

  try {
    const response = await apiRequest(path, {
      method: "POST",
      body: JSON.stringify(payload),
    });
    state.candidates = Array.isArray(response.candidates) ? response.candidates : [];
    state.matchExplanation = null;
    renderMatchExplanation(null, state.candidates.length > 0);
    document.querySelector("#submitted-query").textContent =
      `Query: ${formatSubmittedQuery(method, values)}`;
    renderCandidates();
    goToStep("candidates");
  } catch (error) {
    showError(error.message, error.code);
  } finally {
    setStatus("");
  }
}

function selectSleevePhoto(event) {
  const file = event.target.files[0];
  if (!file) return;
  event.target.value = "";
  if (state.photoUrl) URL.revokeObjectURL(state.photoUrl);
  state.photoFile = file;
  state.photoUrl = URL.createObjectURL(file);
  const preview = document.querySelector("#sleeve-preview");
  preview.src = state.photoUrl;
  preview.hidden = false;
  document.querySelector(".scan-art").hidden = true;
  document.querySelector("#identify-sleeve").hidden = false;
  setStatus("Photo selected. Preparing it for cover lookup.");
  if (document.querySelector("#rapid-scan").checked) {
    identifySleeve();
  }
}

async function jpegFromSleevePhoto(file) {
  const image = new Image();
  image.src = state.photoUrl;
  try {
    await image.decode();
  } catch (_error) {
    throw new Error("This browser could not open the photo. Try the camera again.");
  }
  const scale = Math.min(
    1,
    1500 / Math.max(image.naturalWidth, image.naturalHeight),
  );
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
  canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
  const context = canvas.getContext("2d", { alpha: false });
  if (!context) throw new Error("This browser could not prepare the photo.");
  context.drawImage(image, 0, 0, canvas.width, canvas.height);
  const jpeg = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.85));
  if (!jpeg || jpeg.size > 3_000_000) {
    throw new Error(`Could not prepare ${file.name}. Try another photo.`);
  }
  return jpeg;
}

async function identifySleeve() {
  if (!state.photoFile || state.loading) return;
  state.loading = true;
  clearError();
  invalidateDownstream("search");
  state.matchExplanation = null;
  document.querySelector("#identify-sleeve").disabled = true;
  setStatus("Analyzing the sleeve with Google and checking Discogs…", true);
  try {
    const photo = await jpegFromSleevePhoto(state.photoFile);
    const response = await apiRequest(
      "/api/cataloging/sleevescan/photo",
      {
        method: "POST",
        headers: { "Content-Type": "image/jpeg" },
        body: photo,
      },
      30000,
    );
    state.candidates = Array.isArray(response.matches) ? response.matches : [];
    state.matchExplanation = response.explanation || null;
    state.searchMethod = "photo";
    document.querySelector("#submitted-query").textContent =
      response.hint ? `Photo hint: ${response.hint}` : "Photo lookup";
    renderMatchExplanation(
      state.matchExplanation,
      state.candidates.length > 0,
    );
    renderCandidates();
    goToStep("candidates");
  } catch (error) {
    showError(error.message, error.code);
  } finally {
    state.loading = false;
    document.querySelector("#identify-sleeve").disabled = false;
    setStatus("");
  }
}

function resetPhotoCapture() {
  if (state.photoUrl) URL.revokeObjectURL(state.photoUrl);
  state.photoFile = null;
  state.photoUrl = null;
  state.candidates = [];
  state.matchExplanation = null;
  Object.assign(state, clearCandidateSelection(state));
  document.querySelector("#sleeve-camera").value = "";
  document.querySelector("#sleeve-library").value = "";
  document.querySelector("#sleeve-preview").hidden = true;
  document.querySelector(".scan-art").hidden = false;
  document.querySelector("#identify-sleeve").hidden = true;
  document.querySelector("#candidate-results").replaceChildren();
  document.querySelector("#rapid-actions").hidden = true;
  switchSearchMethod("photo");
  goToStep("find");
  document.querySelector("#sleeve-camera").focus();
}

async function rapidCreateCopy(needsReview) {
  if (state.loading || !canSelectPhysicalRecord(state)) return;
  state.loading = true;
  document.querySelector("#rapid-accept").disabled = true;
  document.querySelector("#rapid-review").disabled = true;
  setStatus(needsReview ? "Saving Copy for review later…" : "Creating new Copy…", true);
  try {
    const response = await apiRequest("/api/cataloging/discogs/import", {
      method: "POST",
      body: JSON.stringify({
        release_id: state.selectedReleaseId,
        confirmed: true,
        copy: {
          needs_review: needsReview,
          location_id: null,
          sealed: false,
          playable_status: "unknown",
        },
      }),
    });
    const vinylId = response.copy?.vinyl_id || "The Copy";
    resetPhotoCapture();
    setStatus(
      needsReview
        ? `${vinylId} saved to Needs review. Ready for the next sleeve.`
        : `${vinylId} created. Ready for the next sleeve.`,
    );
  } catch (error) {
    showError(error.message, error.code);
  } finally {
    state.loading = false;
    document.querySelector("#rapid-accept").disabled = false;
    document.querySelector("#rapid-review").disabled = false;
  }
}

function formatSubmittedQuery(method, values) {
  if (method === "barcode") return values.barcode;
  if (method === "artist_title") return `${values.artist} - ${values.title}`;
  return values.label ? `${values.catalog_number} (${values.label})` : values.catalog_number;
}

function joinValues(values) {
  return Array.isArray(values) ? values.filter(Boolean).join(", ") : "";
}

function renderCandidates() {
  const container = document.querySelector("#candidate-results");
  container.replaceChildren();
  const empty = document.querySelector("#candidate-empty");
  const seenAlbums = new Set();
  const albums = state.candidates.filter((candidate) => {
    const masterId = normalizeDiscogsReleaseId(candidate.master_id);
    const releaseId = normalizeDiscogsReleaseId(candidate.discogs_release_id);
    const key = masterId ? `master-${masterId}` : `release-${releaseId}`;
    if (!releaseId || seenAlbums.has(key)) return false;
    seenAlbums.add(key);
    return true;
  });
  empty.hidden = albums.length !== 0;

  const rapid = state.searchMethod === "photo"
    && document.querySelector("#rapid-scan").checked
    && albums.length > 0;
  const visibleAlbums = rapid ? albums.slice(0, 1) : albums;

  visibleAlbums.forEach((candidate) => {
    const releaseId = normalizeDiscogsReleaseId(candidate.discogs_release_id);
    const masterId = normalizeDiscogsReleaseId(candidate.master_id);
    const card = document.createElement("article");
    card.className = "candidate-card";
    card.dataset.releaseId = releaseId ?? "";

    const thumbUrl = safeExternalUrl(candidate.thumbnail);
    if (thumbUrl) {
      const image = document.createElement("img");
      image.src = thumbUrl;
      image.alt = "";
      image.loading = "lazy";
      image.addEventListener("error", () => image.remove());
      card.appendChild(image);
    }

    const content = document.createElement("div");
    safeText(content, "h3", candidate.title || "Untitled release");
    const metadata = document.createElement("div");
    metadata.className = "metadata";
    [
      ["Artist", candidate.artist_display],
      [masterId ? "Discogs Album Master" : "Representative Release",
        masterId || releaseId],
    ].forEach(([label, value]) => {
      if (value !== null && value !== undefined && value !== "") {
        safeText(metadata, "span", `${label}: ${value}`);
      }
    });
    content.appendChild(metadata);

    const reference = candidate.reference_release;
    if (reference) {
      const referencePanel = document.createElement("section");
      referencePanel.className = "reference-triage";
      safeText(referencePanel, "h4", "Reference Release");
      const referenceDetails = document.createElement("div");
      referenceDetails.className = "metadata";
      [
        ["Release", reference.discogs_release_id],
        ["Year", reference.year],
        ["Country", reference.country],
        ["Catalog no.", joinValues(reference.catalog_numbers)],
      ].forEach(([label, value]) => {
        if (value !== null && value !== undefined && value !== "") {
          safeText(referenceDetails, "span", `${label}: ${value}`);
        }
      });
      referencePanel.appendChild(referenceDetails);
      renderTriage(referencePanel, reference.triage);
      content.appendChild(referencePanel);
    }

    const actions = document.createElement("div");
    actions.className = "card-actions";
    const radioLabel = document.createElement("label");
    radioLabel.className = "candidate-select";
    const radio = document.createElement("input");
    radio.type = "radio";
    radio.name = "candidate-album";
    radio.value = String(releaseId);
    radio.checked = state.selectedReleaseId === releaseId;
    radio.addEventListener("change", () => selectCandidate(releaseId));
    radioLabel.append(radio, document.createTextNode(" Select"));
    actions.appendChild(radioLabel);

    content.appendChild(actions);
    card.appendChild(content);
    container.appendChild(card);
  });

  document.querySelector("#rapid-actions").hidden = !rapid;
  document.querySelector("#standard-candidate-actions").hidden = rapid;
  if (rapid) {
    selectCandidate(releaseIdForCandidate(albums[0]));
  }
}

function releaseIdForCandidate(candidate) {
  return normalizeDiscogsReleaseId(candidate?.discogs_release_id);
}

function renderTriage(parent, triage) {
  if (!triage) return;
  const tracks = Array.isArray(triage.tracks) ? triage.tracks : [];
  if (tracks.length) {
    safeText(parent, "h4", "Tracks and timings");
    const list = safeText(parent, "ol", "", "triage-tracks");
    list.replaceChildren();
    tracks.forEach((track) => {
      safeText(
        list,
        "li",
        `${track.position ? `${track.position} ` : ""}${track.title || "Untitled"}${track.duration ? ` — ${track.duration}` : ""}`,
      );
    });
  }
  const matrix = Array.isArray(triage.matrix_runout) ? triage.matrix_runout : [];
  safeText(parent, "h4", "Runout / matrix");
  safeText(
    parent,
    "p",
    matrix.length
      ? matrix.map((item) => item.description
        ? `${item.description}: ${item.value}`
        : item.value).join("\n")
      : "Discogs did not provide runout text for this reference release.",
    matrix.length ? "triage-lines" : "metadata",
  );
  const spineClues = Array.isArray(triage.spine_clues) ? triage.spine_clues : [];
  safeText(parent, "h4", "Sleeve / spine clues");
  safeText(
    parent,
    "p",
    spineClues.length
      ? spineClues.join("\n")
      : "No spine-specific wording was present in the Discogs release notes.",
    spineClues.length ? "triage-lines" : "metadata",
  );
}

function renderMatchExplanation(explanation, hasMatches) {
  const panel = document.querySelector("#match-explanation");
  const body = document.querySelector("#match-evidence");
  const photoSummary = document.querySelector("#photo-text-summary");
  photoSummary.replaceChildren();
  photoSummary.hidden = !(explanation && explanation.recognizedText);
  if (!photoSummary.hidden) {
    safeText(photoSummary, "h3", "Photo text to compare");
    safeText(
      photoSummary,
      "p",
      explanation.recognizedText,
      "recognized-text",
    );
  }
  body.replaceChildren();
  panel.hidden = !explanation;
  panel.open = false;
  if (!explanation) return;
  safeText(body, "h3", "What Google Cloud Vision found");
  safeText(
    body,
    "p",
    `Best guesses: ${(explanation.labels || []).join("; ") || "None returned."}`,
  );
  safeText(body, "p", "Text Gemini read from the photo (including visible spine wording):");
  safeText(
    body,
    "p",
    explanation.recognizedText
      ? `${explanation.recognizedText}${explanation.textTruncated ? "…" : ""}`
      : "No readable text returned.",
    "recognized-text",
  );
  safeText(body, "h3", "What Vinyl Catalog checked on Discogs");
  if ((explanation.pages || []).length) {
    const pages = document.createElement("ul");
    explanation.pages.forEach((url) => {
      const safeUrl = safeExternalUrl(url);
      if (!safeUrl) return;
      const item = document.createElement("li");
      const link = document.createElement("a");
      link.href = safeUrl;
      link.target = "_blank";
      link.rel = "noopener";
      link.textContent = new URL(safeUrl).pathname.replace(/^\//, "");
      item.appendChild(link);
      pages.appendChild(item);
    });
    body.appendChild(pages);
  }
  if ((explanation.searches || []).length) {
    const searches = document.createElement("ul");
    explanation.searches.forEach((item) => {
      const source = item.source === "gemini"
        ? "Gemini"
        : item.source === "gemini_text"
          ? "Gemini text"
          : item.authoritative || item.source === "ocr" ? "OCR" : "image clue";
      safeText(
        searches,
        "li",
        `${source}: “${item.query}” — ${item.count} candidate albums`,
      );
    });
    body.appendChild(searches);
  } else {
    safeText(
      body,
      "p",
      hasMatches
        ? "A Discogs image page led to an album."
        : "No text search was run because Google returned no usable text or guesses.",
    );
  }
  if (explanation.geminiUsed) {
    safeText(body, "p", "Gemini reviewed the sleeve photo and supplied Discogs search clues.");
  } else if (explanation.geminiAttempted && explanation.geminiWarning) {
    safeText(body, "p", `Gemini reviewed the photo but could not complete: ${explanation.geminiWarning}`, "field-error");
  } else if (explanation.geminiAttempted) {
    safeText(body, "p", "Gemini was called but returned no usable album search clues.");
  } else {
    safeText(body, "p", "Gemini was not configured for this scan.");
  }
}

function selectCandidate(releaseId) {
  const nextState = selectPrimaryCandidate(state, releaseId);
  Object.assign(state, nextState);
  state.selectedCandidate = state.candidates.find(
    (candidate) =>
      normalizeDiscogsReleaseId(candidate.discogs_release_id) === releaseId
  ) || null;
  document.querySelector("#select-album").disabled =
    !canSelectPhysicalRecord(state);
  document.querySelectorAll(".candidate-card").forEach((card) => {
    card.classList.toggle(
      "selected",
      normalizeDiscogsReleaseId(card.dataset.releaseId) === state.selectedReleaseId
    );
  });
  clearError();
}

async function loadSelectedAlbum() {
  if (!state.selectedCandidate) {
    showError("Select an album before continuing.", "selection_required");
    return;
  }
  const releaseId = normalizeDiscogsReleaseId(
    state.selectedCandidate.discogs_release_id
  );
  const masterId = normalizeDiscogsReleaseId(state.selectedCandidate.master_id);
  setStatus("Loading album details...", true);
  try {
    const response = await apiRequest("/api/cataloging/discogs/album-selection", {
      method: "POST",
      body: JSON.stringify({ release_id: releaseId, master_id: masterId }),
    });
    state.releaseDetail = response.detail;
    state.selectedReleaseId = response.detail.discogs_release_id;
    const artistNames = (response.detail.artists || [])
      .map((artist) => artist.name)
      .filter(Boolean)
      .join(", ");
    document.querySelector("#selected-album").textContent =
      `${artistNames ? `${artistNames} - ` : ""}${response.detail.title || "Selected album"}`;
    goToStep("copy");
    setStatus("");
  } catch (error) {
    setStatus("");
    showError(error.message, error.code);
  }
}

async function loadLocations() {
  try {
    const locations = await apiRequest("/api/locations");
    state.locations = locations;
    const select = document.querySelector("#location");
    locations.forEach((location) => {
      const option = document.createElement("option");
      option.value = location.location_id;
      option.textContent = location.name;
      select.appendChild(option);

      const filterOption = document.createElement("option");
      filterOption.value = location.location_id;
      filterOption.textContent = location.name;
      document.querySelector("#collection-location-filter").appendChild(filterOption);
    });
  } catch (error) {
    showError(error.message, error.code);
  }
}

function renderCollection() {
  const query = document.querySelector("#collection-search").value.trim().toLocaleLowerCase();
  const locationId = document.querySelector("#collection-location-filter").value;
  const pressingStatus = document.querySelector("#collection-pressing-filter").value;
  const reviewFilter = document.querySelector("#collection-review-filter").value;
  const sort = document.querySelector("#collection-sort").value;
  const results = document.querySelector("#collection-results");
  results.replaceChildren();

  const matches = sortCollectionItems(state.collection.filter((item) => {
    const searchable = [
      item.album_title,
      item.artist_names,
      item.vinyl_id,
      item.release_year,
      item.location_name,
    ].filter(Boolean).join(" ").toLocaleLowerCase();
    return (!query || searchable.includes(query))
      && (!locationId || item.location_id === locationId)
      && (!pressingStatus || item.pressing_status === pressingStatus)
      && (!reviewFilter || String(Boolean(item.needs_review)) === reviewFilter);
  }), sort);

  const count = document.querySelector("#collection-count");
  count.textContent = `${matches.length} of ${state.collection.length} ${state.collection.length === 1 ? "copy" : "copies"}`;
  const empty = document.querySelector("#collection-empty");
  empty.hidden = matches.length > 0;
  if (!matches.length) {
    const isEmpty = state.collection.length === 0;
    document.querySelector("#collection-empty-title").textContent =
      isEmpty ? "Your collection is empty" : "No matching records";
    document.querySelector("#collection-empty-message").textContent =
      isEmpty
        ? "Add a record to start building your catalog."
        : "Try another search or clear the filters.";
    document.querySelector("#collection-add-first").hidden = !isEmpty;
    document.querySelector("#collection-clear-empty").hidden = isEmpty;
    return;
  }

  matches.forEach((item) => {
    const card = document.createElement("article");
    card.className = "collection-card";
    const imageUrl = safeExternalUrl(item.cover_art_url);
    if (imageUrl) {
      const image = document.createElement("img");
      image.className = "collection-cover";
      image.src = imageUrl;
      image.alt = `Cover art for ${item.album_title}`;
      image.loading = "lazy";
      image.addEventListener("error", () => image.remove());
      card.appendChild(image);
    } else {
      const placeholder = document.createElement("div");
      placeholder.className = "collection-cover cover-placeholder";
      safeText(placeholder, "span", "No cover art");
      card.appendChild(placeholder);
    }

    const details = document.createElement("div");
    details.className = "collection-card-details";
    safeText(details, "h3", item.album_title);
    safeText(details, "p", item.artist_names || "Artist unknown", "collection-artist");
    safeText(details, "p", item.release_year ? `Release year: ${item.release_year}` : "Release year not listed", "metadata");
    safeText(details, "p", `VINYL ID: ${item.vinyl_id}`, "metadata");
    safeText(details, "p", `Location: ${item.location_name || "Not set"}`, "metadata");
    safeText(details, "p", `Pressing: ${item.pressing_status}`, "metadata");
    if (item.needs_review) {
      safeText(details, "p", "Needs review", "review-badge");
    }

    const actions = document.createElement("div");
    actions.className = "card-actions";
    const isSelected = state.playbackVinylId === item.vinyl_id;
    const playbackButton = safeText(
      actions, "button",
      "Select",
      "secondary-button"
    );
    playbackButton.type = "button";
    playbackButton.disabled = !state.playbackSelectionKnown;
    playbackButton.addEventListener("click", () => selectForPlayback(item.vinyl_id, isSelected));
    const viewButton = safeText(actions, "button", "Details", "secondary-button");
    viewButton.type = "button";
    viewButton.addEventListener("click", () => openCatalogRecord(item.vinyl_id));
    const refineButton = safeText(actions, "button", "Refine", "secondary-button");
    refineButton.type = "button";
    refineButton.addEventListener("click", () => openCatalogRecord(item.vinyl_id, true));
    const deleteButton = safeText(actions, "button", "Delete", "danger-button");
    deleteButton.type = "button";
    deleteButton.addEventListener("click", () => deleteCatalogCopy(item));
    details.appendChild(actions);
    card.appendChild(details);
    results.appendChild(card);
  });
}

async function showCollection() {
  clearError();
  setStatus("Loading your collection...", true);
  try {
    state.collection = await apiRequest("/api/collection");
    try {
      const selection = await apiRequest("/api/playback/selection");
      state.playbackVinylId = selection.record?.copy?.vinyl_id || null;
      state.playbackSelectionKnown = true;
    } catch (error) {
      state.playbackVinylId = null;
      state.playbackSelectionKnown = false;
      showError(`Could not load the playback selection: ${error.message}`, error.code);
    }
    renderCollection();
    goToStep("collection");
  } catch (error) {
    showError(error.message, error.code);
  } finally {
    setStatus("");
  }
}

const DEVICE_STATUS_LABELS = {
  missing: "Not discovered",
  discovered: "Discovered — pair in Home Assistant",
  needs_music_assistant: "HA paired — pair in Music Assistant",
  disabled: "Paired — disabled",
  ready: "Ready for playback",
};

async function showDevices() {
  clearError();
  setStatus("Discovering playback devices...", true);
  try {
    state.devices = await apiRequest("/api/playback/devices/discover", {
      method: "POST",
    });
    renderDevices();
    goToStep("devices");
  } catch (error) {
    try {
      state.devices = await apiRequest("/api/playback/devices");
      renderDevices();
      goToStep("devices");
    } catch (loadError) {
      showError(loadError.message, loadError.code);
    }
    showError(error.message, error.code);
  } finally {
    setStatus("");
  }
}

async function updateDevice(device, fields, message) {
  clearError();
  setStatus("Updating device...", true);
  try {
    const updated = await apiRequest(
      `/api/playback/devices/${encodeURIComponent(device.device_id)}`,
      { method: "PATCH", body: JSON.stringify(fields) },
    );
    state.devices = state.devices.map((item) =>
      item.device_id === updated.device_id ? updated : item
    );
    if (state.activeStep === "device") {
      state.currentDevice = updated;
      renderDeviceDetail(updated);
    } else {
      renderDevices();
    }
    setStatus(message);
  } catch (error) {
    showError(error.message, error.code);
    setStatus("");
  }
}

async function deletePlaybackDevice(device) {
  if (!window.confirm(`Remove ${device.name} from the playback device list?`)) return;
  clearError();
  setStatus("Removing device...", true);
  try {
    await apiRequest(
      `/api/playback/devices/${encodeURIComponent(device.device_id)}`,
      { method: "DELETE" },
    );
    state.devices = state.devices.filter((item) => item.device_id !== device.device_id);
    await showDevices();
    setStatus(`${device.name} removed.`);
  } catch (error) {
    showError(error.message, error.code);
    setStatus("");
  }
}

function addDeviceToggle(actions, device, field, label) {
  const button = safeText(
    actions,
    "button",
    `${label}: ${device[field] ? "Yes" : "No"}`,
    "secondary-button",
  );
  button.type = "button";
  button.setAttribute("aria-pressed", device[field] ? "true" : "false");
  button.addEventListener("click", () => updateDevice(
    device,
    { [field]: !device[field] },
    `${device.name} updated.`,
  ));
  return button;
}

function deviceIcon(type) {
  const shapes = {
    television: [["rect", {x: 3, y: 4, width: 18, height: 13, rx: 2}], ["path", {d: "M8 21h8M12 17v4"}]],
    apple_tv: [["rect", {x: 5, y: 3, width: 14, height: 14, rx: 3}], ["path", {d: "M9 21h6"}]],
    homepod: [["ellipse", {cx: 12, cy: 5, rx: 7, ry: 3}], ["path", {d: "M5 5v14c0 1.7 14 1.7 14 0V5M8 10h8M8 14h8"}]],
    soundbar: [["rect", {x: 2, y: 8, width: 20, height: 8, rx: 3}], ["path", {d: "M6 12h.01M10 12h.01M14 12h.01M18 12h.01"}]],
    computer: [["rect", {x: 3, y: 4, width: 18, height: 13, rx: 2}], ["path", {d: "M2 21h20M9 17v4M15 17v4"}]],
    homeview: [["rect", {x: 4, y: 4, width: 16, height: 15, rx: 3}], ["circle", {cx: 12, cy: 11.5, r: 4}], ["path", {d: "M8 21h8"}]],
    speaker: [["rect", {x: 6, y: 3, width: 12, height: 18, rx: 3}], ["circle", {cx: 12, cy: 14, r: 3}], ["path", {d: "M10 7h4"}]],
  };
  const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  icon.setAttribute("viewBox", "0 0 24 24");
  icon.setAttribute("aria-hidden", "true");
  (shapes[type] || shapes.speaker).forEach(([tag, attributes]) => {
    const shape = document.createElementNS("http://www.w3.org/2000/svg", tag);
    Object.entries(attributes).forEach(([name, value]) => {
      shape.setAttribute(name, String(value));
    });
    icon.appendChild(shape);
  });
  return icon;
}

function deviceKindLabel(device) {
  if (device.device_type === "television") {
    const brand = (device.manufacturer || "Unknown brand")
      .replace(/ electronics$/i, "")
      .replace(/^\\[?LG\\]?$/i, "LG");
    return `${brand} Television`;
  }
  return {
    apple_tv: "Apple TV",
    homepod: "HomePod Mini",
    soundbar: "Soundbar",
    computer: "Computer",
    homeview: "HomeView player",
    speaker: "Speaker",
  }[device.device_type] || device.device_type || "Media player";
}

function openDevice(device) {
  state.currentDevice = device;
  renderDeviceDetail(device);
  goToStep("device");
}

function renderDeviceDetail(device) {
  const container = document.querySelector("#device-detail");
  container.replaceChildren();
  const hero = document.createElement("section");
  hero.className = "device-detail-hero";
  const icon = document.createElement("div");
  icon.className = `device-icon device-icon-${device.device_type || "speaker"}`;
  icon.appendChild(deviceIcon(device.device_type));
  hero.appendChild(icon);
  const heading = document.createElement("div");
  safeText(heading, "p", device.room_name || "Room not assigned", "device-room-label");
  safeText(heading, "h2", device.name);
  safeText(heading, "p", deviceKindLabel(device), "device-kind");
  hero.appendChild(heading);
  safeText(
    hero,
    "span",
    DEVICE_STATUS_LABELS[device.status] || device.status,
    `device-status device-status-${device.status}`,
  );
  container.appendChild(hero);

  const overview = document.createElement("section");
  overview.className = "record-section";
  safeText(overview, "h3", "HomeView");
  if (device.usable && device.home_assistant_entity_id !== "media_player.living_room_homeview") {
    const groupButton = safeText(
      overview,
      "button",
      device.in_homeview_group ? "Remove from HomeView" : "Add to HomeView",
      device.in_homeview_group ? "secondary-button" : "primary-button",
    );
    groupButton.type = "button";
    groupButton.addEventListener("click", async () => {
      await setHomeViewGroup(device, !device.in_homeview_group);
      const refreshed = state.devices.find((item) => item.device_id === device.device_id);
      if (refreshed) openDevice(refreshed);
    });
  } else if (device.home_assistant_entity_id === "media_player.living_room_homeview") {
    safeText(overview, "p", "HomeView is the fixed Turntable coordinator.");
  } else {
    safeText(overview, "p", DEVICE_STATUS_LABELS[device.status] || device.status);
  }
  container.appendChild(overview);

  const details = document.createElement("section");
  details.className = "record-section";
  safeText(details, "h3", "Details and pairing");
  safeText(details, "p", `Room: ${device.room_name || "Not assigned"}`, "metadata");
  safeText(details, "p", `Type: ${deviceKindLabel(device)}`, "metadata");
  if (device.manufacturer) safeText(details, "p", `Brand: ${device.manufacturer}`, "metadata");
  if (device.model && device.device_type !== "television") {
    safeText(details, "p", `Model: ${device.model}`, "metadata");
  }
  safeText(details, "p", `Home Assistant: ${device.home_assistant_entity_id || "Not linked"}`, "metadata");
  safeText(details, "p", `Music Assistant: ${device.music_assistant_player_id || "Not linked"}`, "metadata");
  if (device.notes) safeText(details, "p", device.notes);
  const roomForm = document.createElement("form");
  roomForm.className = "inline-room-editor";
  const roomLabel = safeText(roomForm, "label", "Room");
  roomLabel.htmlFor = "device-detail-room";
  const roomInput = document.createElement("input");
  roomInput.id = "device-detail-room";
  roomInput.name = "room_name";
  roomInput.type = "text";
  roomInput.value = device.room_name || "";
  roomInput.placeholder = "e.g. Living Room";
  roomForm.appendChild(roomInput);
  const saveRoom = safeText(roomForm, "button", "Save room", "secondary-button");
  saveRoom.type = "submit";
  roomForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    await updateDevice(
      device,
      {room_name: roomInput.value.trim() || null},
      "Room updated.",
    );
  });
  details.appendChild(roomForm);
  const actions = document.createElement("div");
  actions.className = "card-actions";
  addDeviceToggle(actions, device, "discovered", "Discovered");
  addDeviceToggle(actions, device, "home_assistant_paired", "HA paired");
  addDeviceToggle(actions, device, "music_assistant_paired", "MA paired");
  addDeviceToggle(actions, device, "enabled", "Enabled");
  const remove = safeText(actions, "button", "Remove", "danger-button");
  remove.type = "button";
  remove.addEventListener("click", () => deletePlaybackDevice(device));
  details.appendChild(actions);
  container.appendChild(details);
}

function renderDevices() {
  const results = document.querySelector("#device-results");
  results.replaceChildren();
  document.querySelector("#device-count").textContent =
    `${state.devices.filter((device) => device.usable).length} of ${state.devices.length} devices ready`;
  document.querySelector("#device-empty").hidden = state.devices.length > 0;
  state.devices.forEach((device) => {
    const card = document.createElement("article");
    card.className = "device-card";
    card.tabIndex = 0;
    card.setAttribute("role", "button");
    card.setAttribute("aria-label", `Open ${device.name} details`);
    card.addEventListener("click", () => openDevice(device));
    card.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        openDevice(device);
      }
    });
    const icon = document.createElement("div");
    icon.className = `device-icon device-icon-${device.device_type || "speaker"}`;
    icon.appendChild(deviceIcon(device.device_type));
    card.appendChild(icon);
    const heading = document.createElement("div");
    heading.className = "device-card-heading";
    safeText(heading, "p", device.room_name || "Room not assigned", "device-room-label");
    safeText(heading, "h3", device.name);
    const status = document.createElement("span");
    status.className = `device-status-icon device-status-${device.status}`;
    status.setAttribute("aria-label", DEVICE_STATUS_LABELS[device.status] || device.status);
    status.title = DEVICE_STATUS_LABELS[device.status] || device.status;
    status.textContent = device.in_homeview_group ? "●" : "○";
    heading.appendChild(status);
    card.appendChild(heading);
    if (
      device.usable
      && device.home_assistant_entity_id !== "media_player.living_room_homeview"
    ) {
      const groupButton = safeText(
        card,
        "button",
        device.in_homeview_group ? "Remove from HomeView" : "Add to HomeView",
        device.in_homeview_group ? "secondary-button" : "primary-button",
      );
      groupButton.type = "button";
      groupButton.setAttribute("aria-pressed", device.in_homeview_group ? "true" : "false");
      groupButton.addEventListener(
        "click",
        (event) => {
          event.stopPropagation();
          setHomeViewGroup(device, !device.in_homeview_group);
        },
      );
    }
    results.appendChild(card);
  });
}

async function createPlaybackDevice(form) {
  clearError();
  const data = new FormData(form);
  const optional = (field) => data.get(field)?.toString().trim() || null;
  setStatus("Adding playback device...", true);
  try {
    const created = await apiRequest("/api/playback/devices", {
      method: "POST",
      body: JSON.stringify({
        name: data.get("name").toString().trim(),
        room_name: optional("room_name"),
        home_assistant_entity_id: optional("home_assistant_entity_id"),
        music_assistant_player_id: optional("music_assistant_player_id"),
        discovery_source: data.get("discovery_source"),
        discovered: data.has("discovered"),
        home_assistant_paired: data.has("home_assistant_paired"),
        music_assistant_paired: data.has("music_assistant_paired"),
        enabled: data.has("enabled"),
        notes: optional("notes"),
      }),
    });
    state.devices.push(created);
    form.reset();
    document.querySelector("#device-discovered").checked = true;
    document.querySelector("#device-enabled").checked = true;
    renderDevices();
    setStatus(`${created.name} added. Pairing is still tracked separately.`);
  } catch (error) {
    showError(error.message, error.code);
    setStatus("");
  }
}

async function selectForPlayback(vinylId, clear) {
  clearError();
  setStatus("Updating playback selection...", true);
  try {
    const selection = await apiRequest("/api/playback/selection", clear
      ? { method: "DELETE" }
      : { method: "PUT", body: JSON.stringify({ vinyl_id: vinylId }) });
    state.playbackVinylId = selection.record?.copy?.vinyl_id || null;
    renderCollection();
    setStatus(clear ? "Playback selection cleared." : `${vinylId} selected for playback.`);
  } catch (error) {
    state.playbackVinylId = null;
    state.playbackSelectionKnown = false;
    renderCollection();
    showError(error.message, error.code);
    setStatus("");
  }
}

function updateLoanFields() {
  const select = document.querySelector("#location");
  const selected = select.options[select.selectedIndex];
  const isOnLoan = selected?.textContent === "On Loan";
  const loanFields = document.querySelector("#loan-fields");
  loanFields.hidden = !isOnLoan;
  if (!isOnLoan) {
    document.querySelector("#loaned-to").value = "";
    document.querySelector("#loaned-at").value = "";
    document.querySelector("#loan-notes").value = "";
  }
  document.querySelector("#loaned-to-error").textContent = "";
}

function collectCopyValues() {
  const form = document.querySelector("#copy-form");
  const data = new FormData(form);
  const locationSelect = document.querySelector("#location");
  const locationName = locationSelect.options[locationSelect.selectedIndex]?.textContent || "";
  const values = {
    location_id: data.get("location_id") || null,
    sealed: data.get("sealed") === "true",
    playable_status: data.get("playable_status"),
  };
  const optionalFields = {
    media_grade: data.get("media_grade"),
    sleeve_grade: data.get("sleeve_grade"),
    media_condition_notes: data.get("media_condition_notes"),
    sleeve_condition_notes: data.get("sleeve_condition_notes"),
  };
  Object.entries(optionalFields).forEach(([key, value]) => {
    if (value) values[key] = value;
  });
  if (locationName === "On Loan") {
    values.loaned_to = data.get("loaned_to")?.trim() || null;
    if (data.get("loaned_at")) values.loaned_at = data.get("loaned_at").trim();
    if (data.get("loan_notes")) values.loan_notes = data.get("loan_notes").trim();
  }
  return values;
}

function validateCopyValues(values) {
  document.querySelector("#loaned-to-error").textContent = "";
  const locationSelect = document.querySelector("#location");
  const locationName = locationSelect.options[locationSelect.selectedIndex]?.textContent || "";
  if (locationName === "On Loan" && !values.loaned_to) {
    document.querySelector("#loaned-to-error").textContent =
      "Loaned to is required when the location is On Loan.";
    document.querySelector("#loaned-to").focus();
    return false;
  }
  return true;
}

async function importSelectedRelease() {
  if (state.loading) return;
  state.loading = true;
  const button = document.querySelector("#copy-form button[type='submit']");
  button.disabled = true;
  button.textContent = "Saving...";
  setStatus("Saving album and Copy...", true);
  clearError();

  try {
    const response = await apiRequest("/api/cataloging/discogs/import", {
      method: "POST",
      body: JSON.stringify({
        release_id: state.selectedReleaseId,
        confirmed: true,
        copy: state.copyValues,
      }),
    });
    state.importResult = response;
    renderComplete(response);
    goToStep("complete");
  } catch (error) {
    showError(error.message, error.code);
  } finally {
    state.loading = false;
    button.textContent = "Save Copy";
    button.disabled = false;
    setStatus("");
  }
}

function renderComplete(record) {
  const container = document.querySelector("#complete-content");
  container.replaceChildren();
  const card = document.createElement("article");
  card.className = "complete-card";
  const vinylId = record.copy?.vinyl_id;
  safeText(card, "p", "Assigned VINYL ID", "eyebrow");
  safeText(card, "p", vinylId || "Unknown", "vinyl-id");
  safeText(card, "h3", record.album?.title || "Unknown album");
  safeText(card, "p", `Pressing: ${record.copy?.pressing_status || "unresolved"}`);
  const artistNames = (record.album?.artists || [])
    .map((credit) => credit.credited_name || credit.artist?.canonical_name)
    .filter(Boolean)
    .join(", ");
  if (artistNames) safeText(card, "p", artistNames);
  if (record.release?.release_description) {
    safeText(card, "p", record.release.release_description);
  }
  if (record.location?.name) safeText(card, "p", `Location: ${record.location.name}`);

  const images = record.album?.images || [];
  const primaryImage = images.find((image) => image.is_primary) || images[0];
  const imageUrl = catalogImageUrl(primaryImage);
  if (imageUrl) {
    const image = document.createElement("img");
    image.src = imageUrl;
    image.alt = "";
    image.loading = "eager";
    image.addEventListener("error", () => image.remove());
    card.appendChild(image);
  }
  container.appendChild(card);
  statusRegion.textContent = `Successfully imported ${vinylId || "the record"}.`;
  statusRegion.setAttribute("aria-live", "assertive");
}

async function viewCompleteRecord(startPressing = false) {
  const vinylId = state.importResult?.copy?.vinyl_id;
  if (!vinylId) {
    showError("The VINYL ID is unavailable.", "record_unavailable");
    return;
  }
  await openCatalogRecord(vinylId, startPressing);
}

async function openCatalogRecord(vinylId, startPressing = false) {
  clearError();
  setStatus("Loading complete catalog record...", true);
  try {
    const record = await apiRequest(
      `/api/records/${encodeURIComponent(vinylId)}`
    );
    state.currentRecord = record;
    renderRecord(record);
    goToStep("record");
    if (startPressing) {
      const section = document.querySelector(".pressing-identification");
      if (section) await openPressingRefinement(record.copy.copy_id, section);
    }
  } catch (error) {
    showError(error.message, error.code);
  } finally {
    setStatus("");
  }
}

async function fillMissingDurations(record, button, statusElement) {
  clearError();
  button.disabled = true;
  setStatus("Checking MusicBrainz for an exact release and tracklist match...", true);
  let statusMessage = "";
  try {
    const result = await apiRequest(
      `/api/releases/${encodeURIComponent(record.release.release_id)}/durations/musicbrainz`,
      { method: "POST" },
      120000,
    );
    statusMessage = result.message || "MusicBrainz lookup completed.";
    if (result.status === "updated" || result.status === "no_missing_durations") {
      const refreshed = await apiRequest(
        `/api/records/${encodeURIComponent(record.copy.vinyl_id)}`,
      );
      renderRecord(refreshed);
    } else {
      statusElement.textContent =
        result.status === "ambiguous"
          ? `${result.candidates?.length || "Several"} MusicBrainz editions matched, but their master timing did not agree. No durations or pressing data were changed.`
          : statusMessage;
      if (result.status === "ambiguous" || result.status === "no_match") {
        const geminiButton = safeText(
          statusElement,
          "button",
          "Ask Gemini for reviewed timings",
          "secondary-button",
        );
        geminiButton.type = "button";
        geminiButton.addEventListener("click", () =>
          proposeGeminiDurations(record, geminiButton, statusElement),
        );
      }
    }
  } catch (error) {
    statusMessage =
      error.message ||
      "MusicBrainz duration lookup failed. No durations or pressing data changed.";
    statusElement.textContent = statusMessage;
    showError(error.message, error.code);
  } finally {
    button.disabled = false;
    setStatus(statusMessage);
  }
}

async function proposeGeminiDurations(record, button, statusElement) {
  button.disabled = true;
  setStatus("Asking Gemini for review-only track timings...", true);
  try {
    const proposal = await apiRequest(
      `/api/releases/${encodeURIComponent(record.release.release_id)}/durations/gemini`,
      { method: "POST" },
      120000,
    );
    const panel = document.createElement("div");
    panel.className = "gemini-duration-review";
    safeText(panel, "p", proposal.message, "timing-status");
    if (proposal.tracks?.length) {
      const list = document.createElement("ul");
      list.className = "record-list";
      proposal.tracks.forEach((track) => {
        const note = track.notes ? ` — ${track.notes}` : "";
        safeText(
          list,
          "li",
          `${track.title}: ${formatDuration(track.duration_ms)} (${track.confidence || "unknown"} confidence)${note}`,
        );
      });
      panel.appendChild(list);
      safeText(
        panel,
        "p",
        "These timings are proposals. Applying them will mark their source as Gemini reviewed and will not change pressing identification.",
      );
      const applyButton = safeText(
        panel,
        "button",
        "Apply reviewed timings",
        "primary-button",
      );
      applyButton.type = "button";
      applyButton.addEventListener("click", async () => {
        applyButton.disabled = true;
        setStatus("Applying reviewed Gemini timings...", true);
        try {
          const result = await apiRequest(
            `/api/releases/${encodeURIComponent(record.release.release_id)}/durations/gemini/apply`,
            {
              method: "POST",
              body: JSON.stringify({
                tracks: proposal.tracks.map((track) => ({
                  track_id: track.track_id,
                  duration_ms: track.duration_ms,
                })),
              }),
            },
          );
          setStatus(result.message);
          await openCatalogRecord(record.copy.vinyl_id);
        } catch (error) {
          applyButton.disabled = false;
          showError(error.message, error.code);
        } finally {
          setStatus("");
        }
      });
    }
    statusElement.replaceChildren(panel);
    setStatus(proposal.message);
  } catch (error) {
    statusElement.textContent =
      `${error.message || "Gemini timing lookup failed."} No durations or pressing data changed.`;
    showError(error.message, error.code);
  } finally {
    button.disabled = false;
    setStatus("");
  }
}

function renderCoverPicker(record, container) {
  const seen = new Set();
  const uniqueImages = (record.album?.images || []).filter((image) => {
    const url = image.external_url || image.local_file_ref;
    if (!url || seen.has(url)) return false;
    seen.add(url);
    return Boolean(catalogImageUrl(image));
  });
  const images = [
    ...uniqueImages.filter((image) => !image.external_url),
    ...uniqueImages.filter((image) => image.external_url).slice(0, 10),
  ];

  const section = document.createElement("section");
  section.className = "record-section cover-picker";
  safeText(section, "h3", "Cover art");
  safeText(
    section,
    "p",
    "Choose the primary cover from up to 10 provider images, or add your own JPEG or PNG.",
    "metadata",
  );

  const choices = document.createElement("div");
  choices.className = "cover-picker-grid";
  images.forEach((cover) => {
    const choice = document.createElement("article");
    choice.className = "cover-choice";
    const image = document.createElement("img");
    image.src = catalogImageUrl(cover);
    image.alt = `Cover option for ${record.album?.title || "record"}`;
    image.loading = "lazy";
    image.addEventListener("error", () => image.remove());
    choice.appendChild(image);
    safeText(
      choice,
      "p",
      cover.local_file_ref ? "Your upload" : "Provider image",
      "metadata",
    );
    const select = safeText(
      choice,
      "button",
      cover.is_primary ? "Primary cover" : "Use this cover",
      cover.is_primary ? "primary-button" : "secondary-button",
    );
    select.type = "button";
    select.disabled = Boolean(cover.is_primary);
    select.addEventListener("click", async () => {
      clearError();
      select.disabled = true;
      setStatus("Saving the primary cover...", true);
      try {
        await apiRequest(`/api/images/${encodeURIComponent(cover.image_id)}/primary`, {
          method: "PUT",
        });
        const refreshed = await apiRequest(
          `/api/records/${encodeURIComponent(record.copy.vinyl_id)}`,
        );
        state.collection = await apiRequest("/api/collection");
        renderRecord(refreshed);
        setStatus("Primary cover updated.");
      } catch (error) {
        showError(error.message, error.code);
        select.disabled = false;
        setStatus("");
      }
    });
    choice.appendChild(select);
    if (cover.local_file_ref) {
      const remove = safeText(choice, "button", "Remove upload", "danger-button");
      remove.type = "button";
      remove.addEventListener("click", async () => {
        if (!window.confirm("Remove this uploaded cover from the catalog?")) return;
        clearError();
        remove.disabled = true;
        setStatus("Removing uploaded cover...", true);
        try {
          await apiRequest(`/api/images/${encodeURIComponent(cover.image_id)}`, {
            method: "DELETE",
          });
          const refreshed = await apiRequest(
            `/api/records/${encodeURIComponent(record.copy.vinyl_id)}`,
          );
          state.collection = await apiRequest("/api/collection");
          renderRecord(refreshed);
          setStatus("Uploaded cover removed.");
        } catch (error) {
          showError(error.message, error.code);
          remove.disabled = false;
          setStatus("");
        }
      });
    }
    choices.appendChild(choice);
  });
  section.appendChild(choices);

  const uploadLabel = safeText(section, "label", "Add your own cover");
  const uploadId = `record-cover-upload-${record.album.album_id}`;
  uploadLabel.htmlFor = uploadId;
  const upload = document.createElement("input");
  upload.type = "file";
  upload.id = uploadId;
  upload.accept = "image/jpeg,image/png";
  upload.addEventListener("change", async () => {
    const file = upload.files?.[0];
    if (!file) return;
    clearError();
    upload.disabled = true;
    setStatus("Uploading cover image...", true);
    try {
      const prepared = await prepareCoverUpload(file);
      const preview = document.createElement("img");
      preview.className = "cover-upload-preview";
      preview.src = URL.createObjectURL(prepared);
      preview.alt = `Upload preview for ${record.album?.title || "record"}`;
      preview.addEventListener("load", () => URL.revokeObjectURL(preview.src), { once: true });
      upload.before(preview);
      await apiRequest(
        `/api/albums/${encodeURIComponent(record.album.album_id)}/images/upload`,
        {
          method: "POST",
          body: prepared,
          headers: { "Content-Type": prepared.type },
        },
      );
      const refreshed = await apiRequest(
        `/api/records/${encodeURIComponent(record.copy.vinyl_id)}`,
      );
      renderRecord(refreshed);
      setStatus("Cover uploaded. Choose it as the primary cover.");
    } catch (error) {
      showError(error.message, error.code);
      upload.disabled = false;
      setStatus("");
    }
  });
  section.appendChild(upload);
  container.appendChild(section);
}

function renderRecord(record) {
  state.currentRecord = record;
  const container = document.querySelector("#record-content");
  container.replaceChildren();
  document.querySelector("#record-title").textContent =
    record.album?.title || "Catalog record";

  const identity = document.createElement("section");
  identity.className = "record-section record-identity";
  const primaryImage = (record.album?.images || []).find((image) => image.is_primary);
  const imageUrl = catalogImageUrl(primaryImage);
  if (imageUrl) {
    identity.classList.add("has-cover");
    const image = document.createElement("img");
    image.className = "record-cover";
    image.src = imageUrl;
    image.alt = `Cover art for ${record.album?.title || "record"}`;
    image.loading = "lazy";
    image.addEventListener("error", () => {
      image.remove();
      identity.classList.remove("has-cover");
    });
    identity.appendChild(image);
  }
  const identityDetails = document.createElement("div");
  identityDetails.className = "record-identity-details";
  safeText(identityDetails, "h3", record.copy?.vinyl_id || "VINYL ID unavailable");
  const artistNames = (record.album?.artists || [])
    .map((credit) => credit.credited_name || credit.artist?.canonical_name)
    .filter(Boolean);
  if (artistNames.length) safeText(identityDetails, "p", artistNames.join(", "));
  if (record.release?.release_description) {
    safeText(identityDetails, "p", record.release.release_description);
  }
  identity.appendChild(identityDetails);
  container.appendChild(identity);
  renderCoverPicker(record, container);

  const identifiers = [
    ...(record.album?.identifiers || []).map((item) => `${item.identifier_type}: ${item.value}`),
    ...(record.release?.identifiers || []).map((item) => `${item.identifier_type}: ${item.value}`),
  ];
  if (identifiers.length) {
    const identifierSection = document.createElement("section");
    identifierSection.className = "record-section";
    safeText(identifierSection, "h3", "Identifiers");
    const list = document.createElement("ul");
    list.className = "record-list";
    identifiers.forEach((identifier) => safeText(list, "li", identifier));
    identifierSection.appendChild(list);
    container.appendChild(identifierSection);
  }

  const locationSection = document.createElement("section");
  locationSection.className = "record-section";
  safeText(locationSection, "h3", "Location");
  const locationForm = document.createElement("form");
  locationForm.className = "location-editor";
  const locationSelectId = `record-location-${record.copy.copy_id}`;
  const locationLabel = safeText(locationForm, "label", "Location");
  locationLabel.htmlFor = locationSelectId;
  const locationSelect = document.createElement("select");
  locationSelect.id = locationSelectId;
  const noLocation = document.createElement("option");
  noLocation.value = "";
  noLocation.textContent = "No location";
  locationSelect.appendChild(noLocation);
  state.locations.forEach((location) => {
    const option = document.createElement("option");
    option.value = location.location_id;
    option.textContent = location.name;
    option.dataset.locationType = location.location_type;
    option.selected = location.location_id === record.copy.location_id;
    locationSelect.appendChild(option);
  });
  locationForm.appendChild(locationSelect);

  const loanFields = document.createElement("div");
  loanFields.className = "record-loan-fields";
  const borrowerId = `record-loaned-to-${record.copy.copy_id}`;
  const borrowerLabel = safeText(loanFields, "label", "Loaned to");
  borrowerLabel.htmlFor = borrowerId;
  const borrowerInput = document.createElement("input");
  borrowerInput.id = borrowerId;
  borrowerInput.type = "text";
  borrowerInput.value = record.copy.loaned_to || "";
  borrowerInput.autocomplete = "name";
  loanFields.appendChild(borrowerInput);
  loanFields.hidden =
    locationSelect.selectedOptions[0]?.dataset.locationType !== "on_loan";
  locationSelect.addEventListener("change", () => {
    loanFields.hidden =
      locationSelect.selectedOptions[0]?.dataset.locationType !== "on_loan";
  });
  locationForm.appendChild(loanFields);

  const saveLocationButton = safeText(
    locationForm,
    "button",
    "Save location",
    "secondary-button",
  );
  saveLocationButton.type = "submit";
  locationForm.addEventListener("submit", (event) => {
    saveRecordLocation(
      event,
      record,
      locationSelect,
      borrowerInput,
    );
  });
  locationSection.appendChild(locationForm);
  container.appendChild(locationSection);

  const copySection = document.createElement("section");
  copySection.className = "record-section";
  safeText(copySection, "h3", "Copy");
  const copyMetadata = document.createElement("div");
  copyMetadata.className = "metadata";
  [
    ["Media grade", record.copy?.media_grade],
    ["Sleeve grade", record.copy?.sleeve_grade],
    ["Sealed", record.copy?.sealed ? "Yes" : "No"],
    ["Playable status", record.copy?.playable_status],
    ["Media notes", record.copy?.media_condition_notes],
    ["Sleeve notes", record.copy?.sleeve_condition_notes],
  ].forEach(([label, value]) => {
    if (value) safeText(copyMetadata, "span", `${label}: ${value}`);
  });
  copySection.appendChild(copyMetadata);
  if (record.copy?.needs_review) {
    safeText(copySection, "p", "Needs review", "review-badge");
    const reviewedButton = safeText(
      copySection,
      "button",
      "Mark review complete",
      "secondary-button",
    );
    reviewedButton.type = "button";
    reviewedButton.addEventListener("click", async () => {
      clearError();
      reviewedButton.disabled = true;
      setStatus("Removing this Copy from the review queue…", true);
      try {
        await apiRequest(`/api/copies/${encodeURIComponent(record.copy.copy_id)}`, {
          method: "PATCH",
          body: JSON.stringify({ needs_review: false }),
        });
        await openCatalogRecord(record.copy.vinyl_id);
      } catch (error) {
        reviewedButton.disabled = false;
        showError(error.message, error.code);
      } finally {
        setStatus("");
      }
    });
  }

  const pressingSection = document.createElement("section");
  pressingSection.className = "copy-pressing pressing-identification";
  safeText(pressingSection, "h4", "Pressing");
  safeText(
    pressingSection,
    "p",
    `Status: ${record.copy?.pressing_status || "unresolved"}`,
  );
  const refineButton = safeText(
    pressingSection,
    "button",
    record.copy?.pressing_status === "unresolved" ? "Refine pressing" : "Change pressing",
    "secondary-button",
  );
  refineButton.type = "button";
  refineButton.addEventListener("click", () => {
    openPressingRefinement(record.copy.copy_id, pressingSection);
  });
  const refinementPanel = document.createElement("div");
  refinementPanel.className = "pressing-refinement";
  pressingSection.appendChild(refinementPanel);
  copySection.appendChild(pressingSection);
  container.appendChild(copySection);

  const hierarchy = document.createElement("section");
  hierarchy.className = "record-section";
  safeText(hierarchy, "h3", "Discs and tracks");
  const missingDurationCount = (record.discs || []).reduce(
    (missing, disc) =>
      missing +
      (disc.sides || []).reduce(
        (sideMissing, side) =>
          sideMissing +
          (side.tracks || []).filter(
            (track) => track.catalog_duration_ms === null,
          ).length,
        0,
      ),
    0,
  );
  if (missingDurationCount > 0) {
    const fillButton = safeText(
      hierarchy,
      "button",
      "Fill missing durations from MusicBrainz",
      "secondary-button",
    );
    fillButton.type = "button";
    const timingStatus = safeText(hierarchy, "p", "", "timing-status");
    timingStatus.setAttribute("role", "status");
    timingStatus.setAttribute("aria-live", "polite");
    fillButton.addEventListener("click", () =>
      fillMissingDurations(record, fillButton, timingStatus),
    );
  }
  (record.discs || []).forEach((disc) => {
    safeText(hierarchy, "h4", `Disc ${disc.disc_number}`);
    (disc.sides || []).forEach((side) => {
      safeText(hierarchy, "h5", `Side ${side.side_label}`);
      const list = document.createElement("ul");
      list.className = "record-list";
      (side.tracks || []).forEach((track) => {
        const item = document.createElement("li");
        item.className = "track-item";
        list.appendChild(item);
        const trackDuration = formatDuration(
          track.verified_duration_ms ??
            track.catalog_duration_ms ??
            track.printed_duration_ms,
        );
        safeText(
          item,
          "span",
          `${track.position}. ${track.title}${trackDuration ? ` (${trackDuration})` : ""}`,
          "track-title",
        );

        const details = [];
        if (track.transition_type || track.transition_notes) {
          if (track.transition_type) {
            const transition = track.transition_type.replace(/_/g, " ");
            details.push(
              `Transition: ${transition}${track.transition_notes ? ` — ${track.transition_notes}` : ""}`,
            );
          } else {
            details.push(`Transition notes: ${track.transition_notes}`);
          }
        }
        const trackIdentifiers = (track.identifiers || []).map(
          (identifier) => `${identifier.identifier_type}: ${identifier.value}`,
        );
        if (trackIdentifiers.length) {
          details.push(`Identifiers: ${trackIdentifiers.join(", ")}`);
        }
        if (details.length) {
          safeText(item, "span", details.join(" · "), "track-details");
        }

        const artistCredits = (track.artists || [])
          .map((credit) => {
            const name = credit.credited_name || credit.artist?.canonical_name;
            if (!name) return "";
            const role = credit.role?.trim();
            return role ? `${role}: ${name}` : name;
          })
          .filter(Boolean);
        if (artistCredits.length) {
          safeText(
            item,
            "small",
            `Credits: ${artistCredits.join(" · ")}`,
            "track-credits",
          );
        }
      });
      hierarchy.appendChild(list);
    });
  });
  container.appendChild(hierarchy);

  const deleteSection = document.createElement("section");
  deleteSection.className = "record-section delete-copy-section";
  safeText(deleteSection, "h3", "Remove this copy");
  safeText(
    deleteSection,
    "p",
    "This deletes the copy from your collection. The action cannot be undone.",
  );
  const deleteButton = safeText(
    deleteSection,
    "button",
    "Delete copy",
    "danger-button",
  );
  deleteButton.type = "button";
  deleteButton.addEventListener("click", () => deleteCatalogCopy(record.copy));
  container.appendChild(deleteSection);
}

async function saveRecordLocation(event, record, locationSelect, borrowerInput) {
  event.preventDefault();
  clearError();
  const selectedLocation = state.locations.find(
    (location) => location.location_id === locationSelect.value,
  );
  const body = { location_id: locationSelect.value || null };
  if (selectedLocation?.location_type === "on_loan") {
    body.loaned_to = borrowerInput.value.trim();
    if (!body.loaned_to) {
      showError("Enter who borrowed this Copy.", "loaned_to_required");
      borrowerInput.focus();
      return;
    }
  }

  setStatus("Saving location...", true);
  try {
    await apiRequest(`/api/copies/${encodeURIComponent(record.copy.copy_id)}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
    const updated = await apiRequest(
      `/api/records/${encodeURIComponent(record.copy.vinyl_id)}`,
    );
    state.currentRecord = updated;
    renderRecord(updated);
    state.collection = await apiRequest("/api/collection");
    setStatus(`Saved location for ${record.copy.vinyl_id}.`);
  } catch (error) {
    showError(error.message, error.code);
    setStatus("");
  }
}

async function deleteCatalogCopy(copy) {
  if (!window.confirm(`Delete ${copy.vinyl_id} from your collection? This cannot be undone.`)) {
    return;
  }
  clearError();
  setStatus("Deleting Copy...", true);
  try {
    await apiRequest(`/api/copies/${encodeURIComponent(copy.copy_id)}`, {
      method: "DELETE",
    });
    state.currentRecord = null;
    await showCollection();
    setStatus(`${copy.vinyl_id} was removed from your collection.`);
  } catch (error) {
    showError(error.message, error.code);
    setStatus("");
  }
}

async function openPressingRefinement(copyId, section) {
  const panel = section.querySelector(".pressing-refinement");
  clearError();
  setStatus("Loading pressing candidates...", true);
  try {
    let refinement = await apiRequest(
      `/api/copies/${encodeURIComponent(copyId)}/pressing/refine/state`
    );
    if (!refinement.active) {
      refinement = await apiRequest(
        `/api/copies/${encodeURIComponent(copyId)}/pressing/refine`,
        { method: "POST" },
      );
    }
    renderPressingRefinement(panel, copyId, refinement);
  } catch (error) {
    showError(error.message, error.code);
  } finally {
    setStatus("");
  }
}

function renderPressingRefinement(panel, copyId, refinement) {
  panel.replaceChildren();
  const closeButton = safeText(
    panel,
    "button",
    "Close refinement",
    "secondary-button",
  );
  closeButton.type = "button";
  closeButton.addEventListener("click", () => panel.replaceChildren());
  safeText(
    panel,
    "p",
    "Answer from your copy. Missing Discogs details stay in the candidate set; at most two questions are asked.",
  );
  if (refinement.active) {
    const restartButton = safeText(
      panel,
      "button",
      "Start a new comparison",
      "secondary-button",
    );
    restartButton.type = "button";
    restartButton.addEventListener("click", () => {
      startNewPressingRefinement(copyId, panel);
    });
  }
  const outcome = refinement.outcome || { status: "unresolved", candidate_ids: [] };
  safeText(
    panel,
    "p",
    `${outcome.candidate_ids.length} candidate release(s) remain. Outcome: ${outcome.status}.`,
    "metadata",
  );

  if (refinement.active && refinement.question) {
    const questionPanel = document.createElement("div");
    questionPanel.className = "question-panel";
    safeText(questionPanel, "h4", refinement.question.label);
    const answerSelect = document.createElement("select");
    answerSelect.setAttribute("aria-label", "Pressing answer");
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = "Choose an answer";
    answerSelect.appendChild(placeholder);
    refinement.question.choices.forEach((choice) => {
      const option = document.createElement("option");
      option.value = String(choice.value);
      option.textContent = `${choice.value} (${choice.count} release${choice.count === 1 ? "" : "s"})`;
      answerSelect.appendChild(option);
    });
    questionPanel.appendChild(answerSelect);

    const actions = document.createElement("div");
    actions.className = "card-actions";
    const answerButton = safeText(actions, "button", "Answer", "primary-button");
    answerButton.type = "button";
    answerButton.addEventListener("click", () => {
      if (!answerSelect.value) {
        showError("Choose an answer or select Not sure.", "pressing_answer_required");
        return;
      }
      submitPressingAnswer(
        copyId,
        panel,
        refinement.question.attribute,
        answerSelect.value,
      );
    });
    const notSureButton = safeText(actions, "button", "Not sure", "secondary-button");
    notSureButton.type = "button";
    notSureButton.addEventListener("click", () => {
      submitPressingAnswer(
        copyId,
        panel,
        refinement.question.attribute,
        "not_sure",
      );
    });
    const stopButton = safeText(actions, "button", "Stop here", "secondary-button");
    stopButton.type = "button";
    stopButton.addEventListener("click", () => stopPressingRefinement(copyId, panel));
    questionPanel.appendChild(actions);
    panel.appendChild(questionPanel);
  }

  if (!refinement.active && refinement.selected_discogs_release_id) {
    safeText(
      panel,
      "p",
      `This Copy is linked to Discogs release ${refinement.selected_discogs_release_id}.`,
    );
  }

  const shouldShowCandidates =
    refinement.active &&
    (!refinement.question || refinement.stopped || refinement.candidates.length <= 6);
  if (shouldShowCandidates) {
    const list = document.createElement("div");
    list.className = "pressing-candidates";
    refinement.candidates.forEach((candidate) => {
      const card = document.createElement("article");
      card.className = "record-section";
      safeText(card, "h4", candidate.title || "Untitled release");
      const attributes = candidate.attributes || {};
      const details = [
        `Discogs release: ${candidate.discogs_release_id}`,
        [candidate.country, candidate.year].filter(Boolean).join(", "),
        [candidate.label, candidate.catalog_number].filter(Boolean).join(" · "),
        candidate.format,
        attributes.disc_count ? `${attributes.disc_count} vinyl disc(s)` : null,
        attributes.color ? `Color: ${attributes.color}` : null,
      ].filter(Boolean);
      details.forEach((detail) => safeText(card, "p", detail, "metadata"));

      const actions = document.createElement("div");
      actions.className = "card-actions";
      ["probable", "exact"].forEach((pressingStatus) => {
        const label = pressingStatus === "exact" ? "Use as exact pressing" : "Use as probable";
        const button = safeText(
          actions,
          "button",
          label,
          pressingStatus === "exact" ? "primary-button" : "secondary-button",
        );
        button.type = "button";
        button.addEventListener("click", () => {
          selectCopyPressing(copyId, panel, candidate.discogs_release_id, pressingStatus);
        });
      });
      card.appendChild(actions);
      list.appendChild(card);
    });
    panel.appendChild(list);
  } else if (refinement.active && refinement.candidates.length > 6) {
    safeText(
      panel,
      "p",
      "Use the questions to narrow the list. You can stop at any time to review the remaining releases.",
      "metadata",
    );
  }
}

async function startNewPressingRefinement(copyId, panel) {
  clearError();
  setStatus("Starting a new pressing comparison...", true);
  try {
    const refinement = await apiRequest(
      `/api/copies/${encodeURIComponent(copyId)}/pressing/refine`,
      { method: "POST" },
    );
    renderPressingRefinement(panel, copyId, refinement);
  } catch (error) {
    showError(error.message, error.code);
  } finally {
    setStatus("");
  }
}

async function submitPressingAnswer(copyId, panel, attribute, value) {
  clearError();
  setStatus("Applying pressing evidence...", true);
  try {
    const refinement = await apiRequest(
      `/api/copies/${encodeURIComponent(copyId)}/pressing/refine/answer`,
      {
        method: "POST",
        body: JSON.stringify({ attribute, value }),
      },
    );
    renderPressingRefinement(panel, copyId, refinement);
  } catch (error) {
    showError(error.message, error.code);
  } finally {
    setStatus("");
  }
}

async function stopPressingRefinement(copyId, panel) {
  clearError();
  setStatus("Keeping the current candidates...", true);
  try {
    const refinement = await apiRequest(
      `/api/copies/${encodeURIComponent(copyId)}/pressing/refine/stop`,
      { method: "POST" },
    );
    renderPressingRefinement(panel, copyId, refinement);
  } catch (error) {
    showError(error.message, error.code);
  } finally {
    setStatus("");
  }
}

async function selectCopyPressing(copyId, panel, releaseId, pressingStatus) {
  clearError();
  const confirmation = pressingStatus === "exact"
    ? "Confirm that your physical copy matches this exact Discogs release?"
    : "Save this as the most likely pressing? You can refine it later.";
  if (!window.confirm(confirmation)) return;
  setStatus("Updating this Copy to the selected pressing...", true);
  let succeeded = false;
  try {
    const record = await apiRequest(
      `/api/copies/${encodeURIComponent(copyId)}/pressing/refine/select`,
      {
        method: "POST",
        body: JSON.stringify({
          discogs_release_id: releaseId,
          pressing_status: pressingStatus,
        }),
      },
    );
    renderRecord(record);
    succeeded = true;
    setStatus(`Updated ${record.copy?.vinyl_id || "Copy"} to Discogs release ${releaseId}.`);
  } catch (error) {
    showError(error.message, error.code);
  } finally {
    if (!succeeded) setStatus("");
  }
}

function formatDuration(milliseconds) {
  if (!Number.isInteger(milliseconds) || milliseconds < 0) return "";
  const totalSeconds = Math.floor(milliseconds / 1000);
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = String(totalSeconds % 60).padStart(2, "0");
  return `${minutes}:${seconds}`;
}

function resetWorkflow() {
  if (state.photoUrl) URL.revokeObjectURL(state.photoUrl);
  Object.assign(state, {
    activeStep: "find",
    searchMethod: "photo",
    searchQuery: null,
    candidates: [],
    matchExplanation: null,
    photoFile: null,
    photoUrl: null,
    comparisonIds: [],
    selectedReleaseId: null,
    selectedCandidate: null,
    releaseDetail: null,
    questions: [],
    preview: null,
    copyValues: null,
    importResult: null,
    currentRecord: null,
    loading: false,
  });
  document.querySelector("#sleeve-preview").removeAttribute("src");
  document.querySelectorAll("form").forEach((form) => form.reset());
  document.querySelector("#sleeve-camera").value = "";
  document.querySelector("#sleeve-library").value = "";
  document.querySelector("#sleeve-preview").hidden = true;
  document.querySelector(".scan-art").hidden = false;
  document.querySelector("#identify-sleeve").hidden = true;
  document.querySelector("#rapid-scan").checked = true;
  document.querySelector("#candidate-results").replaceChildren();
  document.querySelector("#submitted-query").textContent = "";
  document.querySelector("#selected-album").textContent = "";
  renderMatchExplanation(null, false);
  switchSearchMethod("photo");
  updateLoanFields();
  goToStep("find");
  setStatus("");
  document.querySelector("#sleeve-camera").focus();
}

document.querySelectorAll("[data-search-method]").forEach((tab) => {
  tab.addEventListener("click", () => switchSearchMethod(tab.dataset.searchMethod));
});

document.querySelector("#barcode-form").addEventListener("submit", (event) => {
  event.preventDefault();
  submitSearch("barcode", getSearchFormValues("barcode"));
});
document.querySelector("#artist-title-form").addEventListener("submit", (event) => {
  event.preventDefault();
  submitSearch("artist_title", getSearchFormValues("artist_title"));
});
document.querySelector("#catalog-number-form").addEventListener("submit", (event) => {
  event.preventDefault();
  submitSearch("catalog_number", getSearchFormValues("catalog_number"));
});
document.querySelector("#release-id-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const releaseId = Number(document.querySelector("#release-id").value);
  const error = document.querySelector("#release-id-error");
  error.textContent = "";
  if (!Number.isInteger(releaseId) || releaseId < 1) {
    error.textContent = "Enter a positive Discogs Release ID.";
    return;
  }
  invalidateDownstream("search");
  state.candidates = [{ discogs_release_id: releaseId, master_id: null }];
  state.selectedReleaseId = releaseId;
  state.selectedCandidate = state.candidates[0];
  await loadSelectedAlbum();
});
document.querySelector("#record-lookup-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const vinylId = document.querySelector("#record-lookup-id").value.trim().toUpperCase();
  const error = document.querySelector("#record-lookup-error");
  error.textContent = "";
  if (!/^VINYL-\d{4,}$/.test(vinylId)) {
    error.textContent = "Enter a VINYL ID such as VINYL-0001.";
    return;
  }
  await openCatalogRecord(vinylId);
});

document.querySelectorAll("[data-go-step]").forEach((button) => {
  button.addEventListener("click", () => goToStep(button.dataset.goStep));
});

document.querySelector("#nav-collection").addEventListener("click", showCollection);
document.querySelector("#nav-settings").addEventListener("click", showDevices);
document.querySelector("#refresh-devices").addEventListener("click", showDevices);
document.querySelectorAll("[data-theme-choice]").forEach((button) => {
  button.addEventListener("click", () => applyAppearance(button.dataset.themeChoice));
});
document.querySelector("#nav-add-record").addEventListener("click", resetWorkflow);
document.querySelector("#collection-add-first").addEventListener("click", resetWorkflow);
document.querySelector("#collection-filter-form").addEventListener("submit", (event) => {
  event.preventDefault();
  renderCollection();
});
document.querySelector("#collection-filter-form").addEventListener("reset", () => {
  window.setTimeout(renderCollection, 0);
});
document.querySelector("#collection-clear-empty").addEventListener("click", () => {
  document.querySelector("#collection-filter-form").reset();
});
document.querySelector("#collection-location-filter").addEventListener("change", renderCollection);
document.querySelector("#collection-pressing-filter").addEventListener("change", renderCollection);
document.querySelector("#collection-review-filter").addEventListener("change", renderCollection);
document.querySelector("#collection-sort").addEventListener("change", (event) => {
  window.localStorage.setItem(COLLECTION_SORT_KEY, event.target.value);
  renderCollection();
});
document.querySelector("#device-form").addEventListener("submit", (event) => {
  event.preventDefault();
  createPlaybackDevice(event.currentTarget);
});
document.querySelector("#sleeve-camera").addEventListener("change", selectSleevePhoto);
document.querySelector("#sleeve-library").addEventListener("change", selectSleevePhoto);
document.querySelector("#identify-sleeve").addEventListener("click", identifySleeve);
document.querySelector("#rapid-accept").addEventListener("click", () => rapidCreateCopy(false));
document.querySelector("#rapid-review").addEventListener("click", () => rapidCreateCopy(true));

document.querySelector("#select-album").addEventListener("click", async () => {
  if (!canSelectPhysicalRecord(state)) return;
  await loadSelectedAlbum();
});

document.querySelector("#location").addEventListener("change", updateLoanFields);
document.querySelector("#copy-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  clearError();
  const values = collectCopyValues();
  if (!validateCopyValues(values)) return;
  state.copyValues = values;
  await importSelectedRelease();
});

document.querySelector("#view-record").addEventListener("click", () => viewCompleteRecord());
document.querySelector("#refine-pressing-after-save").addEventListener(
  "click",
  () => viewCompleteRecord(true),
);
document.querySelector("#return-to-collection").addEventListener("click", showCollection);
document.querySelector("#record-back-to-collection").addEventListener("click", showCollection);
document.querySelector("#catalog-another").addEventListener("click", resetWorkflow);
document.querySelector("#record-catalog-another").addEventListener("click", resetWorkflow);
document.querySelector("#device-back-to-settings").addEventListener("click", showDevices);

const savedCollectionSort = window.localStorage.getItem(COLLECTION_SORT_KEY);
if ([
  "title_asc",
  "title_desc",
  "artist_asc",
  "artist_desc",
].includes(savedCollectionSort)) {
  document.querySelector("#collection-sort").value = savedCollectionSort;
}

loadLocations();
applyAppearance(window.localStorage.getItem(APPEARANCE_KEY));
showCollection();
