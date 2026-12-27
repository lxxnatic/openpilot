import assert from "node:assert/strict";
import test from "node:test";

import { LxxnaticJetlink } from "../src/features/tools/jetlink_model.js";
import { CarrotEgpuModel } from "../src/features/tools/egpu_model.js";

function makeFakeDom() {
  const elements = new Map();
  const makeEl = (tag = "div") => ({
    tagName: tag,
    dataset: {},
    style: {},
    children: [],
    hidden: false,
    disabled: false,
    checked: false,
    value: "",
    textContent: "",
    classList: { toggle() {}, remove() {} },
    appendChild(child) { this.children.push(child); return child; },
    replaceChildren(...items) { this.children = items; },
    after() {},
  });
  return {
    elements,
    doc: {
      activeElement: null,
      getElementById(id) {
        if (!elements.has(id)) elements.set(id, makeEl());
        return elements.get(id);
      },
      createDocumentFragment() {
        return { children: [], appendChild(c) { this.children.push(c); return c; } };
      },
      createElement(tag) { return makeEl(tag); },
    },
  };
}

test("JetLink V3 card renders toggle, grouped models, telemetry, and hides duplicate eGPU card", (t) => {
  const saved = globalThis.document;
  t.after(() => { globalThis.document = saved; });
  const { elements, doc } = makeFakeDom();
  globalThis.document = doc;

  const status = {
    available: false,
    jetlink: {
      label: "jetSON",
      state: "ready",
      active: true,
      severity: "ok",
      reason: "",
      sha256: "be6030a8b0c6a5a0d8b77675c6f1bd652ccfc32c818fbb914b2bc4a8799345b7",
      fresh: true,
      addresses: ["192.168.1.50"],
      temp_c: 54.2,
      gpu_load_pct: 68,
      power_w: 12.4,
      fan_rpm: 2100,
    },
    library: {
      orin_enabled: true,
      orin_editable: true,
      orin_can_schedule: true,
      orin_model: "be6030a8b0c6a5a0d8b77675c6f1bd652ccfc32c818fbb914b2bc4a8799345b7",
      orin_next_model: null,
      orin_models: [
        ["be6030a8b0c6a5a0d8b77675c6f1bd652ccfc32c818fbb914b2bc4a8799345b7", "Fairy Tale v1.1", "be6030a8b0c6a5a0d8b77675c6f1bd652ccfc32c818fbb914b2bc4a8799345b7"],
      ],
      orin_groups: [
        { group: "Nov - Dec", models: [{ sha: "be6030a8b0c6a5a0d8b77675c6f1bd652ccfc32c818fbb914b2bc4a8799345b7", name: "Fairy Tale v1.1", size: 766137036, nav: false }] },
      ],
      orin_server: { version: "0.11.2-ssikssik-0.9.8", state: "installed", target: "0.11.2-ssikssik-0.9.8" },
    },
  };

  CarrotEgpuModel.render(status);
  assert.equal(elements.get("egpuModelCard").hidden, true);
  assert.equal(elements.get("jetlinkCard").hidden, false);
  assert.equal(elements.get("jetlinkTitle").textContent, "Jetson · Fairy Tale v1.1");
  assert.equal(elements.get("jetlinkState").textContent, "실행 중");
  assert.equal(elements.get("jetlinkStatTemp").textContent, "54.2 °C");
  assert.equal(elements.get("jetlinkStatGpu").textContent, "68%");
  assert.equal(elements.get("jetlinkStatPower").textContent, "12.4 W");
  assert.equal(elements.get("jetlinkStatFan").textContent, "2100 rpm");
  assert.equal(elements.get("jetlinkServerBadge").textContent, "Server 0.9.8 · 최신");
  assert.match(elements.get("jetlinkDetail").textContent, /192\.168\.1\.50/);

  LxxnaticJetlink.renderWifi({ enabled: true, editable: true, state: "confirm", trusted: false, peer: "a".repeat(64) });
  assert.equal(elements.get("jetlinkWifiRow").hidden, false);
  assert.match(elements.get("btnJetlinkWifiAction").textContent, /신뢰/);
});
