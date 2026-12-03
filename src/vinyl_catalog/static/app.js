"use strict";

const state = {
  activeStep: "find",
  searchMethod: "barcode",
  searchQuery: null,
  candidates: [],
  comparisonIds: [],
  selectedReleaseId: null,
  releaseDetail: null,
  questions: [],
  preview: null,
  copyValues: null,
  importResult: null,
  loading: false,
};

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

async function apiRequest(path, options = {}) {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 20000);
  try {
    const response = await fetch(path, {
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

function goToStep(step) {
  const allowed = ["find", "candidates", "compare", "preview", "copy", "confirm", "complete", "record"];
  if (!allowed.includes(step)) return;
  state.activeStep = step;
  document.querySelectorAll("[data-step-panel]").forEach((panel) => {
    panel.hidden = panel.dataset.stepPanel !== step;
  });
  document.querySelectorAll("#progress-list li").forEach((item) => {
    if (item.dataset.step === step) item.setAttribute("aria-current", "step");
    else item.removeAttribute("aria-current");
  });
  clearError();
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function invalidateDownstream(through = "preview") {
  const cleared = clearCandidateSelection(state);
  Object.assign(state, cleared);
  document.querySelector("#select-physical-record").disabled = true;
  document.querySelector("#compare-selected").disabled = true;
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
  empty.hidden = state.candidates.length !== 0;

  state.candidates.forEach((candidate) => {
    const releaseId = normalizeDiscogsReleaseId(candidate.discogs_release_id);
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
      ["Country", candidate.country],
      ["Year", candidate.year],
      ["Label", joinValues(candidate.labels)],
      ["Catalog", joinValues(candidate.catalog_numbers)],
      ["Format", joinValues(candidate.formats)],
      ["Barcode", joinValues(candidate.barcode)],
      ["Discogs Release ID", releaseId],
    ].forEach(([label, value]) => {
      if (value !== null && value !== undefined && value !== "") {
        safeText(metadata, "span", `${label}: ${value}`);
      }
    });
    content.appendChild(metadata);

    const actions = document.createElement("div");
    actions.className = "card-actions";

    const radioLabel = document.createElement("label");
    radioLabel.className = "candidate-select";
    const radio = document.createElement("input");
    radio.type = "radio";
    radio.name = "candidate-release";
    radio.value = String(releaseId);
    radio.checked = state.selectedReleaseId === releaseId;
    radio.addEventListener("change", () => selectCandidate(releaseId));
    radioLabel.append(radio, document.createTextNode(" Select"));
    actions.appendChild(radioLabel);

    const compareButton = document.createElement("button");
    compareButton.type = "button";
    compareButton.className = "secondary-button";
    const isCompared = state.comparisonIds.includes(releaseId);
    compareButton.textContent = isCompared ? "Remove from compare" : "Add to compare";
    compareButton.disabled = releaseId === null;
    compareButton.addEventListener("click", () => toggleComparison(releaseId));
    actions.appendChild(compareButton);

    const detailsButton = document.createElement("button");
    detailsButton.type = "button";
    detailsButton.className = "secondary-button";
    detailsButton.textContent = "View details";
    detailsButton.disabled = releaseId === null;
    detailsButton.addEventListener("click", () => viewReleaseDetails(releaseId));
    actions.appendChild(detailsButton);

    content.appendChild(actions);
    card.appendChild(content);
    container.appendChild(card);
  });
}

function selectCandidate(releaseId) {
  const nextState = selectPrimaryCandidate(state, releaseId);
  Object.assign(state, nextState);
  document.querySelector("#select-physical-record").disabled =
    !canSelectPhysicalRecord(state);
  document.querySelectorAll(".candidate-card").forEach((card) => {
    card.classList.toggle(
      "selected",
      normalizeDiscogsReleaseId(card.dataset.releaseId) === state.selectedReleaseId
    );
  });
  clearError();
}

function toggleComparison(releaseId) {
  const normalizedId = normalizeDiscogsReleaseId(releaseId);
  if (
    normalizedId !== null &&
    !state.comparisonIds.includes(normalizedId) &&
    state.comparisonIds.length >= 5
  ) {
    showError("Compare up to five plausible releases at a time.", "comparison_limit");
    return;
  }
  state.comparisonIds = toggleComparisonCandidate(
    state.comparisonIds,
    normalizedId
  );
  document.querySelector("#compare-selected").disabled = state.comparisonIds.length < 2;
  renderCandidates();
}

async function fetchReleaseDetail(releaseId) {
  setStatus("Retrieving release detail...", true);
  try {
    const response = await apiRequest(`/api/cataloging/discogs/releases/${releaseId}`);
    state.selectedReleaseId = releaseId;
    state.releaseDetail = response.detail;
    setStatus("");
    return response.detail;
  } catch (error) {
    setStatus("");
    showError(error.message, error.code);
    throw error;
  }
}

async function viewReleaseDetails(releaseId) {
  const normalizedId = normalizeDiscogsReleaseId(releaseId);
  if (normalizedId !== null) {
    Object.assign(state, selectPrimaryCandidate(state, normalizedId));
  }
  try {
    const detail = await fetchReleaseDetail(normalizedId);
    await fetchQuestions(normalizedId);
    renderDetailAndQuestions(detail);
    goToStep("compare");
  } catch (_error) {
    // The contextual error was already shown.
  }
}

async function fetchQuestions(releaseId) {
  const response = await apiRequest(
    `/api/cataloging/discogs/releases/${releaseId}/questions`
  );
  state.questions = Array.isArray(response.questions) ? response.questions : [];
}

function renderDetailAndQuestions(detail) {
  const container = document.querySelector("#comparison-results");
  container.replaceChildren();
  const card = document.createElement("article");
  card.className = "comparison-card selected";
  safeText(card, "h3", detail.title || "Selected release");

  const metadata = document.createElement("div");
  metadata.className = "metadata";
  const artistNames = (detail.artists || []).map((artist) => artist.name).filter(Boolean);
  const catalogNumbers = joinValues(detail.catalog_numbers);
  const barcodeValues = (detail.identifiers || [])
    .filter((item) => ["Barcode", "EAN", "UPC"].includes(item.type))
    .map((item) => item.value)
    .filter(Boolean);
  const matrixValues = (detail.identifiers || [])
    .filter((item) => item.type === "Matrix / Runout")
    .map((item) => item.value)
    .filter(Boolean);
  [
    ["Artist", artistNames.join(", ")],
    ["Country", detail.country],
    ["Year", detail.year],
    ["Catalog", catalogNumbers],
    ["Barcode", barcodeValues.join(", ")],
    ["Matrix / Runout", matrixValues.join(", ")],
  ].forEach(([label, value]) => {
    if (value) safeText(metadata, "span", `${label}: ${value}`);
  });
  card.appendChild(metadata);

  const tracklist = detail.tracklist?.discs || [];
  if (tracklist.length) {
    const trackHeading = document.createElement("h4");
    trackHeading.textContent = "Track structure";
    card.appendChild(trackHeading);
    const list = document.createElement("ul");
    list.className = "record-list";
    tracklist.forEach((disc) => {
      (disc.sides || []).forEach((side) => {
        (side.tracks || []).forEach((track) => {
          const item = document.createElement("li");
          item.textContent = `${side.side_label}${track.position} - ${track.title}`;
          list.appendChild(item);
        });
      });
    });
    card.appendChild(list);
  }

  const useButton = document.createElement("button");
  useButton.type = "button";
  useButton.className = "primary-button";
  useButton.textContent = "Use this release";
  useButton.addEventListener("click", () => {
    state.selectedReleaseId = detail.discogs_release_id;
    document.querySelector("#continue-comparison").disabled = false;
  });
  card.appendChild(useButton);
  container.appendChild(card);

  const questionList = document.querySelector("#question-list");
  questionList.replaceChildren();
  state.questions.forEach((question) => safeText(questionList, "li", question));
  document.querySelector("#continue-comparison").disabled = false;
}

async function compareSelected() {
  if (state.comparisonIds.length < 2) return;
  setStatus("Comparing releases...", true);
  try {
    const response = await apiRequest("/api/cataloging/discogs/compare", {
      method: "POST",
      body: JSON.stringify({ release_ids: state.comparisonIds }),
    });
    renderComparison(response);
    goToStep("compare");
  } catch (error) {
    showError(error.message, error.code);
  } finally {
    setStatus("");
  }
}

function renderComparison(response) {
  const container = document.querySelector("#comparison-results");
  container.replaceChildren();
  const fields = response.fields || {};
  const releaseIds = [];
  Object.values(fields).forEach((rows) => {
    if (Array.isArray(rows)) {
      rows.forEach((row) => {
        if (row.discogs_release_id && !releaseIds.includes(row.discogs_release_id)) {
          releaseIds.push(row.discogs_release_id);
        }
      });
    }
  });

  releaseIds.forEach((releaseId) => {
    const card = document.createElement("article");
    card.className = "comparison-card";
    card.dataset.releaseId = String(releaseId);
    safeText(card, "h3", `Discogs ${releaseId}`);
    const metadata = document.createElement("div");
    metadata.className = "metadata";
    Object.entries(fields).forEach(([fieldName, rows]) => {
      const row = rows.find((item) => item.discogs_release_id === releaseId);
      const value = row?.value;
      if (value !== null && value !== undefined && value !== "" &&
          !(Array.isArray(value) && value.length === 0)) {
        safeText(metadata, "span", `${fieldName.replaceAll("_", " ")}: ${formatComparisonValue(value)}`);
      }
    });
    card.appendChild(metadata);

    const radioLabel = document.createElement("label");
    radioLabel.className = "confirmation-control";
    const radio = document.createElement("input");
    radio.type = "radio";
    radio.name = "comparison-release";
    radio.value = String(releaseId);
    radio.addEventListener("change", () => {
      state.selectedReleaseId = releaseId;
      document.querySelector("#continue-comparison").disabled = false;
      document.querySelectorAll(".comparison-card").forEach((item) => {
        item.classList.toggle("selected", item.dataset.releaseId === String(releaseId));
      });
    });
    radioLabel.append(radio, document.createTextNode("Use this release"));
    card.appendChild(radioLabel);
    container.appendChild(card);
  });
  document.querySelector("#question-list").replaceChildren();
  document.querySelector("#continue-comparison").disabled = true;
  if (!releaseIds.length) {
    safeText(container, "p", "No meaningful comparison fields were returned.");
  }
}

function formatComparisonValue(value) {
  if (Array.isArray(value)) {
    return value.map((item) => {
      if (typeof item === "object" && item !== null) return JSON.stringify(item);
      return String(item);
    }).join(", ");
  }
  if (typeof value === "object" && value !== null) return JSON.stringify(value);
  return String(value);
}

async function continueToPreview() {
  if (!state.selectedReleaseId) {
    showError("Select one Discogs release before previewing.", "selection_required");
    return;
  }
  setStatus("Creating import preview...", true);
  try {
    const response = await apiRequest("/api/cataloging/discogs/preview", {
      method: "POST",
      body: JSON.stringify({ release_id: state.selectedReleaseId }),
    });
    state.preview = response;
    renderPreview(response);
    goToStep("preview");
  } catch (error) {
    showError(error.message, error.code);
  } finally {
    setStatus("");
  }
}

function previewFieldList(container, title, items) {
  const section = document.createElement("section");
  section.className = "preview-section";
  safeText(section, "h3", title);
  if (!Array.isArray(items) || items.length === 0) {
    safeText(section, "p", "None supplied.");
  } else {
    const list = document.createElement("ul");
    list.className = "preview-list";
    items.forEach((item) => safeText(list, "li", item));
    section.appendChild(list);
  }
  container.appendChild(section);
}

function renderPreview(preview) {
  const container = document.querySelector("#preview-content");
  container.replaceChildren();
  const canonical = preview.canonical_preview || {};
  const source = preview.source || {};

  const albumSection = document.createElement("section");
  albumSection.className = "preview-section";
  safeText(albumSection, "h3", "Proposed catalog data");
  const metadata = document.createElement("div");
  metadata.className = "metadata";
  safeText(metadata, "span", `Album: ${canonical.album?.title || "Unknown"}`);
  safeText(metadata, "span", `Release: ${canonical.release?.release_description || "Not described"}`);
  safeText(metadata, "span", `Discogs Release ID: ${source.discogs_release_id || "Unknown"}`);
  safeText(metadata, "span", `Discogs Master ID: ${source.discogs_master_id || "Not supplied"}`);
  albumSection.appendChild(metadata);
  container.appendChild(albumSection);

  const artists = (canonical.artists || []).map((artist) => artist.canonical_name).filter(Boolean);
  previewFieldList(container, "Artists and credits", artists);

  const discs = (canonical.discs || []).map((disc) => {
    const sides = (disc.sides || []).map((side) => {
      const tracks = (side.tracks || []).map((track) => track.title).filter(Boolean);
      return `Side ${side.side_label}: ${tracks.join("; ") || "No tracks"}`;
    });
    return `Disc ${disc.disc_number}: ${sides.join(" | ")}`;
  });
  previewFieldList(container, "Disc / Side / Track structure", discs);

  const identifiers = (canonical.identifiers || []).map((item) =>
    `${item.identifier_type}: ${item.value} (${item.scope})`
  );
  previewFieldList(container, "Identifiers", identifiers);

  const images = (canonical.images || []).map((image) =>
    `${image.external_url}${image.is_primary ? " (primary)" : ""}`
  );
  previewFieldList(container, "Provider images", images);

  previewFieldList(container, "Unknown Copy fields", preview.unknown_copy_fields || []);

  const warnings = [
    ...(preview.warnings || []),
    ...(preview.mapping_limitations || []),
  ];
  if (warnings.length) {
    const warningSection = document.createElement("section");
    warningSection.className = "preview-section";
    safeText(warningSection, "h3", "Warnings and mapping limitations");
    const list = document.createElement("ul");
    list.className = "warning-list";
    warnings.forEach((warning) => safeText(list, "li", warning));
    warningSection.appendChild(list);
    container.appendChild(warningSection);
  }

  const blocked = (preview.warnings || []).some((warning) =>
    warning.toLowerCase().includes("unsupported position")
  );
  document.querySelector("#continue-preview").disabled = blocked;
  if (blocked) {
    showError("An unsupported track position blocks import until the backend supports it.", "unsupported_mapping");
  }
}

async function loadLocations() {
  try {
    const locations = await apiRequest("/api/locations");
    const select = document.querySelector("#location");
    locations.forEach((location) => {
      const option = document.createElement("option");
      option.value = location.location_id;
      option.textContent = location.name;
      select.appendChild(option);
    });
  } catch (error) {
    showError(error.message, error.code);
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

function renderConfirmation() {
  const container = document.querySelector("#confirmation-summary");
  container.replaceChildren();
  const detail = state.releaseDetail;
  const preview = state.preview;
  const values = state.copyValues;
  const locationSelect = document.querySelector("#location");
  const locationName = locationSelect.options[locationSelect.selectedIndex]?.textContent || "No location";
  const artists = (detail?.artists || preview?.canonical_preview?.artists || [])
    .map((artist) => artist.name || artist.canonical_name)
    .filter(Boolean)
    .join(", ");
  const title = detail?.title || preview?.canonical_preview?.album?.title || "Unknown title";
  const card = document.createElement("div");
  card.className = "confirmation-card";
  [
    ["Artist", artists || "Not supplied"],
    ["Album", title],
    ["Discogs Release ID", state.selectedReleaseId],
    ["Location", locationName === "No location selected" ? "No location" : locationName],
    ["Sealed", values.sealed ? "Yes" : "No"],
    ["Playable status", values.playable_status],
    ["Media grade", values.media_grade || "Ungraded"],
    ["Sleeve grade", values.sleeve_grade || "Ungraded"],
  ].forEach(([label, value]) => safeText(card, "p", `${label}: ${value}`));
  if (values.loaned_to) safeText(card, "p", `Loan recipient: ${values.loaned_to}`);
  container.appendChild(card);
}

async function importSelectedRelease() {
  if (!document.querySelector("#confirm-import").checked) return;
  if (state.loading) return;
  state.loading = true;
  const button = document.querySelector("#import-button");
  button.disabled = true;
  button.textContent = "Importing...";
  setStatus("Importing permanent catalog records...", true);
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
    button.textContent = "Import record";
    button.disabled = !document.querySelector("#confirm-import").checked;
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
  const imageUrl = safeExternalUrl(primaryImage?.external_url);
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

async function viewCompleteRecord() {
  const vinylId = state.importResult?.copy?.vinyl_id;
  if (!vinylId) {
    showError("The VINYL ID is unavailable.", "record_unavailable");
    return;
  }
  setStatus("Loading complete catalog record...", true);
  try {
    const record = await apiRequest(
      `/api/records/${encodeURIComponent(vinylId)}`
    );
    renderRecord(record);
    goToStep("record");
  } catch (error) {
    showError(error.message, error.code);
  } finally {
    setStatus("");
  }
}

function renderRecord(record) {
  const container = document.querySelector("#record-content");
  container.replaceChildren();
  document.querySelector("#record-title").textContent =
    record.album?.title || "Catalog record";

  const identity = document.createElement("section");
  identity.className = "record-section";
  safeText(identity, "h3", record.copy?.vinyl_id || "VINYL ID unavailable");
  const artistNames = (record.album?.artists || [])
    .map((credit) => credit.credited_name || credit.artist?.canonical_name)
    .filter(Boolean);
  if (artistNames.length) safeText(identity, "p", artistNames.join(", "));
  if (record.release?.release_description) {
    safeText(identity, "p", record.release.release_description);
  }
  if (record.location?.name) safeText(identity, "p", `Location: ${record.location.name}`);
  container.appendChild(identity);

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
  container.appendChild(copySection);

  const hierarchy = document.createElement("section");
  hierarchy.className = "record-section";
  safeText(hierarchy, "h3", "Discs and tracks");
  (record.discs || []).forEach((disc) => {
    safeText(hierarchy, "h4", `Disc ${disc.disc_number}`);
    (disc.sides || []).forEach((side) => {
      safeText(hierarchy, "h5", `Side ${side.side_label}`);
      const list = document.createElement("ul");
      list.className = "record-list";
      (side.tracks || []).forEach((track) => {
        const duration = formatDuration(track.catalog_duration_ms);
        const text = `${track.position}. ${track.title}${duration ? ` - ${duration}` : ""}`;
        safeText(list, "li", text);
      });
      hierarchy.appendChild(list);
    });
  });
  container.appendChild(hierarchy);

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

  const primaryImage = (record.album?.images || []).find((image) => image.is_primary);
  const imageUrl = safeExternalUrl(primaryImage?.external_url);
  if (imageUrl) {
    const imageSection = document.createElement("section");
    imageSection.className = "record-section";
    const image = document.createElement("img");
    image.src = imageUrl;
    image.alt = "";
    image.loading = "eager";
    image.addEventListener("error", () => image.remove());
    imageSection.appendChild(image);
    container.appendChild(imageSection);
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
  Object.assign(state, {
    activeStep: "find",
    searchMethod: "barcode",
    searchQuery: null,
    candidates: [],
    comparisonIds: [],
    selectedReleaseId: null,
    releaseDetail: null,
    questions: [],
    preview: null,
    copyValues: null,
    importResult: null,
    loading: false,
  });
  document.querySelectorAll("form").forEach((form) => form.reset());
  document.querySelector("#confirm-import").checked = false;
  document.querySelector("#import-button").disabled = true;
  document.querySelector("#candidate-results").replaceChildren();
  document.querySelector("#submitted-query").textContent = "";
  switchSearchMethod("barcode");
  updateLoanFields();
  goToStep("find");
  setStatus("");
  document.querySelector("#barcode").focus();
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
  try {
    await viewReleaseDetails(releaseId);
  } catch (_error) {
    // The contextual error was already shown.
  }
});

document.querySelectorAll("[data-go-step]").forEach((button) => {
  button.addEventListener("click", () => goToStep(button.dataset.goStep));
});

document.querySelector("#compare-selected").addEventListener("click", compareSelected);
document.querySelector("#select-physical-record").addEventListener("click", async () => {
  if (!canSelectPhysicalRecord(state)) return;
  const releaseId = normalizeDiscogsReleaseId(state.selectedReleaseId);
  try {
    await fetchReleaseDetail(releaseId);
    await fetchQuestions(releaseId);
    renderDetailAndQuestions(state.releaseDetail);
    goToStep("compare");
  } catch (_error) {
    // The contextual error was already shown.
  }
});
document.querySelector("#continue-comparison").addEventListener("click", continueToPreview);
document.querySelector("#continue-preview").addEventListener("click", () => goToStep("copy"));

document.querySelector("#location").addEventListener("change", updateLoanFields);
document.querySelector("#copy-form").addEventListener("submit", (event) => {
  event.preventDefault();
  clearError();
  const values = collectCopyValues();
  if (!validateCopyValues(values)) return;
  state.copyValues = values;
  renderConfirmation();
  document.querySelector("#confirm-import").checked = false;
  document.querySelector("#import-button").disabled = true;
  goToStep("confirm");
});

document.querySelector("#confirm-import").addEventListener("change", (event) => {
  document.querySelector("#import-button").disabled =
    !event.target.checked || state.loading;
  document.querySelector("#confirm-import-error").textContent = "";
});
document.querySelector("#import-button").addEventListener("click", importSelectedRelease);
document.querySelector("#view-record").addEventListener("click", viewCompleteRecord);
document.querySelector("#catalog-another").addEventListener("click", resetWorkflow);
document.querySelector("#record-catalog-another").addEventListener("click", resetWorkflow);

loadLocations();
