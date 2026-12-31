"use strict";

// Tools card: JetLink V3 USB accelerator (Jetson Orin Nano / NX) control & telemetry.
// Server endpoints: GET /api/egpu/model, POST /api/egpu/model/library, GET/POST /api/jetlink/wifi.

let lastStatus = null;
let lastWifi = null;
let busy = false;
let pendingModelSha = null;
let wifiTimer = null;

const STATE_LABELS = {
  off: "꺼짐",
  connecting: "연결 중",
  preparing: "준비 중",
  reconnecting: "재연결 중",
  waiting: "대기 중",
  prepared: "준비됨",
  ready: "준비됨",
  active: "실행 중",
  failed: "연결 오류",
  unavailable: "사용 불가",
};

const WIFI_LABELS = {
  off: "꺼짐",
  search: "젯슨 탐색 중",
  confirm: "젯슨 확인 필요",
  paired: "연결됨",
  sent: "전송 완료",
  missing: "콤마 Wi-Fi 미연결",
  unsupported: "WPA2/3 전용",
  different: "다른 젯슨 감지",
  upgrade: "서버 업데이트 필요",
  failed: "전송 실패",
  busy: "젯슨 사용 중",
};

const SERVER_LABELS = {
  installed: "최신",
  updated: "자동 업데이트됨",
  pending: "업데이트 대기",
  confirming: "재시작 확인 중",
  newer: "최신+",
  unsupported: "수동 업데이트 필요",
  unknown: "",
};

function shortServerVersion(version) {
  if (!version) return "";
  const parts = String(version).split("-ssikssik-");
  return parts[parts.length - 1] || version;
}

function modelNameBySha(library, sha) {
  if (!sha || !library) return "";
  const hit = (library.orin_models || []).find(([id, , hash]) => id === sha || hash === sha);
  return hit ? hit[1] : String(sha).slice(0, 12);
}

function populateGroups(select, groups, currentSha) {
  if (!select || document.activeElement === select) return;
  const sig = JSON.stringify((groups || []).map((g) => [g.group, (g.models || []).map((m) => m.sha)]));
  if (select.dataset.sig !== sig) {
    select.dataset.sig = sig;
    const frag = document.createDocumentFragment();
    for (const group of groups || []) {
      const og = document.createElement("optgroup");
      og.label = group.group;
      for (const m of group.models || []) {
        const opt = document.createElement("option");
        opt.value = m.sha;
        const sizeMb = Math.round((Number(m.size) || 0) / 1e6);
        opt.textContent = m.nav ? `${m.name} (NOO · ${sizeMb}MB)` : `${m.name} (${sizeMb}MB)`;
        og.appendChild(opt);
      }
      frag.appendChild(og);
    }
    select.replaceChildren(frag);
  }
  const desired = pendingModelSha || currentSha;
  if (desired && select.value !== desired) select.value = desired;
}

function renderWifi(wifi) {
  lastWifi = wifi;
  const row = document.getElementById("jetlinkWifiRow");
  const label = document.getElementById("jetlinkWifiLabel");
  const actionBtn = document.getElementById("btnJetlinkWifiAction");
  const stopBtn = document.getElementById("btnJetlinkWifiStop");
  if (!row || !label || !actionBtn || !stopBtn) return;

  if (!wifi || !wifi.enabled) {
    row.hidden = true;
    return;
  }
  row.hidden = false;
  const st = wifi.state || "off";
  const peerShort = wifi.peer ? ` (${wifi.peer.slice(0, 8)})` : "";
  label.textContent = `Jetson Wi-Fi: ${WIFI_LABELS[st] || st}${peerShort}`;
  if (wifi.trusted) {
    actionBtn.textContent = "Wi-Fi 동기화";
    actionBtn.dataset.action = "sync";
  } else if (st === "confirm" && wifi.peer) {
    actionBtn.textContent = `신뢰 (${wifi.peer.slice(0, 8)})`;
    actionBtn.dataset.action = "trust";
  } else {
    actionBtn.textContent = "젯슨 찾기";
    actionBtn.dataset.action = "find";
  }
  actionBtn.disabled = busy || !wifi.editable || (st === "different");
  stopBtn.hidden = st === "off";
  stopBtn.disabled = busy || !wifi.editable;
}

function render(status = lastStatus) {
  const card = document.getElementById("jetlinkCard");
  if (!card) return;
  lastStatus = status;
  const lib = status?.library;
  if (!lib || typeof lib.orin_enabled !== "boolean") {
    card.hidden = true;
    return;
  }
  card.hidden = false;

  const enabled = lib.orin_enabled === true;
  const editable = lib.orin_editable === true;
  const canSchedule = lib.orin_can_schedule === true;
  const host = status?.jetlink || null;

  const toggle = document.getElementById("jetlinkUsbToggle");
  if (toggle) {
    toggle.checked = enabled;
    toggle.disabled = busy || !editable;
  }

  const stateEl = document.getElementById("jetlinkState");
  const titleEl = document.getElementById("jetlinkTitle");
  const detailEl = document.getElementById("jetlinkDetail");
  const serverBadge = document.getElementById("jetlinkServerBadge");
  const modelWrap = document.getElementById("jetlinkModelWrap");
  const select = document.getElementById("jetlinkModelSelect");
  const applyBtn = document.getElementById("btnJetlinkModelApply");
  const progressWrap = document.getElementById("jetlinkProgress");
  const progressBar = document.getElementById("jetlinkProgressBar");
  const stats = document.getElementById("jetlinkStats");

  const activeName = modelNameBySha(lib, host?.sha256 || lib.orin_model);
  if (titleEl) {
    titleEl.textContent = enabled && activeName ? `Jetson · ${activeName}` : "Jetson · JetLink USB";
  }

  let cardState = "off";
  let stateText = STATE_LABELS.off;
  if (enabled) {
    if (host?.severity === "error") {
      cardState = "error";
      stateText = STATE_LABELS.failed;
    } else if (host?.active) {
      cardState = "compiled";
      stateText = STATE_LABELS.active;
    } else if (lib.orin_progress) {
      cardState = "running";
      stateText = lib.orin_progress;
    } else {
      const raw = String(host?.state || "waiting");
      cardState = raw === "ready" ? "compiled" : "running";
      stateText = STATE_LABELS[raw] || raw;
    }
  }
  card.dataset.state = cardState;
  card.classList.toggle("is-running", enabled && Boolean(lib.orin_progress));
  if (stateEl) stateEl.textContent = stateText;

  if (serverBadge) {
    const srv = lib.orin_server;
    if (enabled && srv && srv.version) {
      const lbl = SERVER_LABELS[srv.state] || "";
      serverBadge.textContent = `Server ${shortServerVersion(srv.version)}${lbl ? ` · ${lbl}` : ""}`;
      serverBadge.hidden = false;
    } else {
      serverBadge.hidden = true;
    }
  }

  const baseModel = lib.orin_base_model || lib.orin_model;
  const nextBaseModel = lib.orin_next_base_model || lib.orin_next_model;
  if (modelWrap) modelWrap.hidden = !enabled;
  if (enabled && select) {
    if (pendingModelSha === baseModel || pendingModelSha === lib.orin_model) pendingModelSha = null;
    populateGroups(select, lib.orin_groups, baseModel);
    select.disabled = busy || !canSchedule;
  }
  if (applyBtn) {
    const chosen = select?.value;
    const changed = Boolean(chosen && chosen !== baseModel && chosen !== nextBaseModel);
    applyBtn.disabled = busy || !enabled || !canSchedule || !changed;
    applyBtn.textContent = busy ? "적용 중…" : (editable ? "적용" : "다음 주행 예약");
  }

  const lines = [];
  if (!enabled) {
    lines.push(editable
      ? "Jetson Orin Nano를 USB 3 케이블로 연결한 뒤 스위치를 켜면 ONNX 빅모델을 사용할 수 있습니다."
      : "시동 OFF 또는 P단 정차 상태에서만 JetLink USB를 켜거나 끌 수 있습니다.");
  } else {
    if (lib.orin_next_model) {
      lines.push(`다음 전환 대기: ${modelNameBySha(lib, lib.orin_next_model)}`);
    }
    if (lib.orin_progress_msg) {
      lines.push(lib.orin_progress_msg);
    }
    if (host?.reason) {
      lines.push(host.reason);
    }
    if (Array.isArray(host?.addresses) && host.addresses.length) {
      lines.push(`Jetson IP: ${host.addresses.join(", ")}`);
    } else if (host?.active) {
      lines.push("Jetson 추론 정상 동작 중");
    } else if (!editable) {
      lines.push("주행 중에는 다음 주행 모델 예약만 가능합니다.");
    }
  }
  if (detailEl) detailEl.textContent = lines.join(" · ");

  const hasProgress = enabled && Number.isFinite(lib.orin_progress_frac);
  if (progressWrap) progressWrap.hidden = !hasProgress;
  if (progressBar && hasProgress) {
    progressBar.style.width = `${Math.min(100, Math.max(0, lib.orin_progress_frac))}%`;
  }

  const fresh = Boolean(enabled && host && host.fresh === true);
  if (stats) stats.hidden = !fresh;
  if (fresh) {
    const fmt = (v, d, u) => (Number.isFinite(v) ? `${v.toFixed(d)}${u}` : "—");
    document.getElementById("jetlinkStatTemp").textContent = fmt(host.temp_c, 1, " °C");
    document.getElementById("jetlinkStatGpu").textContent = fmt(host.gpu_load_pct, 0, "%");
    document.getElementById("jetlinkStatPower").textContent = fmt(host.power_w, 1, " W");
    document.getElementById("jetlinkStatFan").textContent = fmt(host.fan_rpm, 0, " rpm");
  }

  if (!enabled) renderWifi({ enabled: false });
}

async function postLibrary(action, model) {
  busy = true;
  render();
  try {
    const res = await postJson("/api/egpu/model/library", { action, model });
    if (res?.library && lastStatus) {
      render({ ...lastStatus, library: res.library });
    }
    if (typeof showAppToast === "function") {
      showAppToast(action === "orin_usb"
        ? (model ? "JetLink USB가 활성화되었습니다." : "JetLink USB가 비활성화되었습니다.")
        : "Jetson 모델 선택이 저장되었습니다.");
    }
    if (action === "orin") pendingModelSha = null;
  } catch (err) {
    if (typeof showAppToast === "function") {
      showAppToast(err?.message || "JetLink 설정 변경 실패", { tone: "error", duration: 4500 });
    }
  } finally {
    busy = false;
    await globalThis.CarrotEgpuModel?.refresh?.();
    await refreshWifi();
  }
}

async function refreshWifi() {
  if (!lastStatus?.library?.orin_enabled) return;
  try {
    renderWifi(await getJson("/api/jetlink/wifi"));
  } catch (_err) {
    // ignore transient poll errors
  }
}

async function sendWifiAction(action) {
  if (!lastWifi) return;
  busy = true;
  renderWifi(lastWifi);
  try {
    const res = await requestJson("/api/jetlink/wifi", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action, peer: lastWifi.peer ?? null }),
    });
    renderWifi(res);
  } catch (err) {
    if (typeof showAppToast === "function") {
      showAppToast(err?.message || "Jetson Wi-Fi 요청 실패", { tone: "error", duration: 4000 });
    }
  } finally {
    busy = false;
    await refreshWifi();
  }
}

function init() {
  const toggle = document.getElementById("jetlinkUsbToggle");
  if (toggle && toggle.dataset.bound !== "1") {
    toggle.dataset.bound = "1";
    toggle.addEventListener("change", () => {
      postLibrary("orin_usb", Boolean(toggle.checked));
    });
  }
  const select = document.getElementById("jetlinkModelSelect");
  if (select && select.dataset.bound !== "1") {
    select.dataset.bound = "1";
    select.addEventListener("change", () => {
      pendingModelSha = select.value;
      render();
    });
  }
  const applyBtn = document.getElementById("btnJetlinkModelApply");
  if (applyBtn && applyBtn.dataset.bound !== "1") {
    applyBtn.dataset.bound = "1";
    applyBtn.addEventListener("click", () => {
      const sha = document.getElementById("jetlinkModelSelect")?.value;
      if (sha) postLibrary("orin", sha);
    });
  }
  const wifiBtn = document.getElementById("btnJetlinkWifiAction");
  if (wifiBtn && wifiBtn.dataset.bound !== "1") {
    wifiBtn.dataset.bound = "1";
    wifiBtn.addEventListener("click", () => {
      const action = wifiBtn.dataset.action || "find";
      sendWifiAction(action);
    });
  }
  const wifiStop = document.getElementById("btnJetlinkWifiStop");
  if (wifiStop && wifiStop.dataset.bound !== "1") {
    wifiStop.dataset.bound = "1";
    wifiStop.addEventListener("click", () => sendWifiAction("stop"));
  }
  if (!wifiTimer) {
    wifiTimer = window.setInterval(refreshWifi, 4000);
  }
}

const LxxnaticJetlink = Object.freeze({ init, render, renderWifi, refreshWifi });
globalThis.LxxnaticJetlink = LxxnaticJetlink;

export { LxxnaticJetlink, render, renderWifi };
