"use strict";

// Tools card: choose the internal (comma GPU) driving model. Server: /api/internal_model (features/internal_model.py).
// With an eGPU model driving, the chosen model is the standby the eGPU falls back to.

const POLL_INTERVAL_MS = 3000;
let pollTimer = null;
let lastStatus = null;
let applying = false;
let userChoice = null; // picked in the select but not applied yet; otherwise the select follows the server

const FALLBACK_STRINGS = {
  title: "Driving model",
  stock: "Stock model",
  recommended: "recommended",
  experimental: "experimental",
  apply: "Apply",
  change: "Change",
  pending: "Apply to switch to {name}",
  checking: "Checking",
  active: "In use",
  waiting: "Starts with the ignition off",
  downloading: "Downloading",
  verifying: "Verifying download",
  validating: "Checking compatibility",
  compiling: "Compiling",
  ready: "Next drive",
  error: "Preparation failed",
  stock_detail: "The stock driving model is used.",
  stock_next_detail: "The stock driving model is used from the next drive.",
  active_detail: "{name} is the driving model now.",
  starting: "Starting",
  switching: "Switching",
  standby: "Standby for the eGPU",
  paused: "Paused",
  waiting_detail: "Download and compilation start once the ignition is off.",
  starting_detail: "Starting to prepare {name}. Keep the car in P.",
  switching_detail: "Switching to {name}. Keep the car in P for a moment.",
  standby_detail: "{name} is ready. The eGPU model drives now; this model takes over if the eGPU drops out.",
  downloading_detail: "Downloading {name}. The current driving model keeps running.",
  verifying_detail: "Checking the downloaded file.",
  validating_detail: "Checking that {name} has the inputs and outputs this comma expects.",
  compiling_detail: "Compiling {name} on the comma (about 10-20 minutes). With the ignition on, keep the car in P: openpilot can't be engaged until it finishes, and leaving P stops it.",
  ready_detail: "{name} is ready and is used from the next drive.",
  fallback_crashed: "{name} did not start properly twice in a row, so the stock model was used. Apply it again to retry once.",
  fallback_load_failed: "{name} could not be loaded, so the stock model was used. Apply it again to retry.",
  fallback_runtime_failed: "{name} failed while driving (an error or invalid output), so the stock model is used. Apply it again to retry.",
  fallback_stale_build: "After a software update {name} must be compiled again. This runs automatically while the ignition is off.",
  fallback_not_compiled: "{name} is not compiled yet, so the stock model was used.",
  fallback_camera: "{name} was compiled for another camera, so the stock model was used.",
  fallback_missing: "The compiled file of {name} is missing, so the stock model was used.",
  failure_network: "The download was interrupted. It retries automatically.",
  failure_waiting_offroad: "Stopped before it finished because the car left P or the ignition changed. Press Apply in P to continue; with the ignition off it continues by itself while the comma has power.",
  failure_stale_build: "After a software update {name} must be compiled again. Press Apply in P to start.",
  failure_memory: "The comma ran short of memory, so the compile stopped. Press Apply in P to try again, or reboot the comma first.",
  failure_busy: "The running driving model did not stop, so nothing was changed. Press Apply in P to try again.",
  failure_storage: "Not enough free storage on the comma.",
  failure_sha: "The downloaded file did not match the expected checksum and was discarded.",
  failure_contract: "This model's inputs or outputs differ from what this comma expects, so it cannot be used.",
  failure_compile: "Compilation failed. The model used until now stays in use.",
  failure_build: "Waiting for the openpilot build to finish. It retries automatically.",
  failure_unknown: "Preparation failed. The model used until now stays in use.",
  onroad_note: "The driving model can only be changed while the car is stopped in P.",
  confirm: "Switch the driving model to {name}? It is downloaded and compiled while the ignition is off (about 10-20 minutes) and used from the next drive.",
  confirm_in_p: "Switch the driving model to {name}? It is downloaded and compiled now (about 10-20 minutes) and used right after, without turning the ignition off. Keep the car in P: openpilot can't be engaged while it compiles, and leaving P stops it.",
  confirm_in_p_ready: "Switch the driving model to {name} now? Keep the car in P; openpilot can't be engaged for about 30 seconds.",
  confirm_egpu: "The eGPU model drives now, so {name} becomes the model it falls back to.",
  confirm_ready: "Switch the driving model to {name}? It is already compiled and is used from the next drive.",
  confirm_stock: "Switch back to the stock driving model? It is used from the next drive.",
  applied: "Driving model selection saved.",
};

function t(key, values = {}) {
  const fallback = FALLBACK_STRINGS[key] || key;
  const text = typeof getUIText === "function" ? getUIText(`internal_model_${key}`, fallback) : fallback;
  return text.replace(/\{(\w+)\}/g, (_m, name) => (name in values ? String(values[name]) : ""));
}

function modelById(status, id) {
  return (status?.models || []).find((model) => model.id === id) || null;
}

function optionLabel(model, translate = t) {
  const tags = [];
  if (model.stock) tags.push(translate("stock"));
  if (model.recommended) tags.push(translate("recommended"));
  if (model.experimental) tags.push(translate("experimental"));
  return tags.length ? `${model.name} (${tags.join(", ")})` : model.name;
}

// The selection is ready but modeld still runs another model: with the ignition on, applying it in P switches now.
function canSwitchNow(status) {
  return !!status?.in_p && !status.egpu && !status.preparing && ["ready", "stock", "error"].includes(status.phase)
    && !!status.active && status.active !== status.requested;
}

// Applying the already requested model again retries it after a failure or a crash block.
function canRetry(status) {
  const requested = modelById(status, status?.requested);
  if (requested && canSwitchNow(status)) return true;
  return !!requested && !requested.stock
    && (status.phase === "error" || ["crashed", "load_failed", "runtime_failed"].includes(status.fallback_reason));
}

// What the card shows: { state, detailKey } for a /api/internal_model payload.
function describe(status) {
  const requested = modelById(status, status?.requested);
  const changing = !!status?.active && status.active !== status?.requested;
  const switching = !!status?.preparing && changing && !status.egpu;
  if (requested && switching && ["ready", "stock"].includes(status.phase)) return { state: "switching", detailKey: "switching_detail" };
  if (!requested || (requested.stock && status.phase !== "error")) {
    return { state: "stock", detailKey: changing ? "stock_next_detail" : "stock_detail" };
  }
  const phase = String(status.phase || "waiting");
  if (phase === "error") {
    const key = `failure_${status.error_code}`;
    // interrupted, not failed: applying it again in P goes on
    const state = ["waiting_offroad", "stale_build"].includes(status.error_code) ? "paused" : "error";
    return { state, detailKey: Object.hasOwn(FALLBACK_STRINGS, key) ? key : "failure_unknown" };
  }
  if (phase === "ready") {
    if (status.active === requested.id && status.in_use !== false) return { state: "active", detailKey: "active_detail" };
    const key = `fallback_${status.fallback_reason}`;
    if (status.egpu && status.active === requested.id && !status.fallback_reason) return { state: "standby", detailKey: "standby_detail" };
    if (status.fallback_reason && Object.hasOwn(FALLBACK_STRINGS, key)) return { state: "ready", detailKey: key };
    return { state: "ready", detailKey: "ready_detail" };
  }
  if (["downloading", "verifying", "validating", "compiling"].includes(phase)) return { state: phase, detailKey: `${phase}_detail` };
  return status.preparing ? { state: "starting", detailKey: "starting_detail" } : { state: "waiting", detailKey: "waiting_detail" };
}

// What applying a model does now, as the question to confirm.
function confirmKeys(status, model) {
  if (status?.egpu && model.ready) return [model.stock ? "confirm_stock" : "confirm_ready", "confirm_egpu"];
  if (!status?.in_p) return [model.stock ? "confirm_stock" : (model.ready ? "confirm_ready" : "confirm")];
  const keys = [model.ready ? "confirm_in_p_ready" : "confirm_in_p"];
  return status.egpu ? [...keys, "confirm_egpu"] : keys;
}

function formatBytes(value) {
  const bytes = Math.max(0, Number(value) || 0);
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function elapsedText(startedAt) {
  const elapsed = Math.max(0, Math.floor(Date.now() / 1000 - (Number(startedAt) || Date.now() / 1000)));
  return `${String(Math.floor(elapsed / 60)).padStart(2, "0")}:${String(elapsed % 60).padStart(2, "0")}`;
}

// "CD210 = WMI V12 (기본 모델)" → "CD210 · WMI V12" for the headline.
function shortModelName(name) {
  return String(name || "").replace(/\s*\([^)]*\)\s*$/, "").replace(/\s*=\s*/g, " · ").trim() || String(name || "");
}

function render(status = lastStatus) {
  const card = document.getElementById("internalModelCard");
  if (!card || !status?.ok) return;
  lastStatus = status;
  card.hidden = false;
  const requested = modelById(status, status.requested) || { name: status.requested };
  const { state, detailKey } = describe(status);
  card.dataset.state = ["active", "standby"].includes(state) ? "compiled" : state;
  card.classList.toggle("is-running", ["starting", "downloading", "verifying", "validating", "compiling", "switching"].includes(state));
  document.getElementById("internalModelTitle").textContent = t("title");
  // The model's name is the card's headline; the state reads beneath it ("기본 모델", "준비됨").
  const nameNode = document.getElementById("internalModelName");
  const chosen = userChoice && userChoice !== status.requested ? modelById(status, userChoice) : null;
  if (nameNode) nameNode.textContent = shortModelName(requested.name);
  document.getElementById("internalModelState").textContent = chosen
    ? t("pending", { name: shortModelName(chosen.name) })
    : (state === "stock" ? t("stock") : t(state));
  document.getElementById("internalModelDetail").textContent = t(detailKey, { name: requested.name });
  const changeLabel = document.getElementById("internalModelChangeLabel");
  if (changeLabel) changeLabel.textContent = t("change");

  const select = document.getElementById("internalModelSelect");
  if (userChoice === status.requested || !modelById(status, userChoice)) userChoice = null;
  if (select && document.activeElement !== select) {
    select.replaceChildren(...status.models.map((model) => {
      const option = document.createElement("option");
      option.value = model.id;
      option.textContent = optionLabel(model);
      return option;
    }));
    select.value = userChoice || status.requested;
  }
  if (select) select.disabled = !status.can_select || applying;

  const percent = Number(status.progress);
  const showProgress = state === "downloading" && Number.isFinite(percent);
  document.getElementById("internalModelProgress").hidden = !showProgress;
  document.getElementById("internalModelProgressBar").style.width = `${Math.min(100, Math.max(0, percent || 0))}%`;
  document.getElementById("internalModelAmount").textContent = showProgress
    ? `${formatBytes(status.downloaded_bytes)} / ${formatBytes(status.total_bytes)} · ${percent.toFixed(1)}%`
    : (state === "compiling" ? elapsedText(status.started_at) : (status.can_select ? "" : t("onroad_note")));

  const button = document.getElementById("btnInternalModelApply");
  if (button) {
    button.textContent = applying ? t("checking") : t("apply");
    button.disabled = applying || !status.can_select || !select || (select.value === status.requested && !canRetry(status));
  }
}

async function refresh() {
  try {
    render(await getJson("/api/internal_model"));
  } catch (_error) {
    // keep the last card; the next poll retries
  } finally {
    window.clearTimeout(pollTimer);
    pollTimer = window.setTimeout(refresh, POLL_INTERVAL_MS);
  }
}

async function applySelection() {
  const select = document.getElementById("internalModelSelect");
  const model = modelById(lastStatus, select?.value);
  if (!model || (model.id === lastStatus?.requested && !canRetry(lastStatus))) return;
  const message = confirmKeys(lastStatus, model).map((key) => t(key, { name: shortModelName(model.name) })).join(" ");
  if (typeof appConfirm === "function" && !await appConfirm(message, { title: t("title") })) return;
  applying = true;
  render();
  try {
    const result = await postJson("/api/internal_model/select", { id: model.id });
    userChoice = null;
    render(result);
    if (typeof showAppToast === "function") showAppToast(t("applied"));
  } catch (error) {
    if (typeof showAppToast === "function") showAppToast(`${t("error")}: ${error?.message || error}`, { tone: "error", duration: 5000 });
  } finally {
    applying = false;
    await refresh();
  }
}

function init() {
  const button = document.getElementById("btnInternalModelApply");
  if (button && button.dataset.bound !== "1") {
    button.dataset.bound = "1";
    button.addEventListener("click", applySelection);
  }
  const select = document.getElementById("internalModelSelect");
  if (select && select.dataset.bound !== "1") {
    select.dataset.bound = "1";
    select.addEventListener("change", () => {
      userChoice = select.value;
      render();
    });
  }
  if (!pollTimer) refresh();
}

const CarrotInternalModel = Object.freeze({ init, refresh, render });
globalThis.CarrotInternalModel = CarrotInternalModel;

export { CarrotInternalModel, FALLBACK_STRINGS, canRetry, confirmKeys, describe, optionLabel };
