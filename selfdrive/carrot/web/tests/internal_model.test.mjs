import assert from "node:assert/strict";
import test from "node:test";

import { canRetry, confirmKeys, describe, optionLabel } from "../src/features/tools/internal_model.js";

const models = [
  { id: "CD210", name: "CD210", stock: true, recommended: false, experimental: false },
  { id: "SCARAB", name: "Scarab", stock: false, recommended: false, experimental: true },
];
const base = { ok: true, models, requested: "SCARAB", active: "CD210", can_select: true };

test("options name the stock and experimental models", () => {
  const label = (key) => ({ stock: "기본 모델", recommended: "추천", experimental: "실험" })[key];
  assert.equal(optionLabel(models[0], label), "CD210 (기본 모델)");
  assert.equal(optionLabel(models[1], label), "Scarab (실험)");
});

test("stock selection says when the stock model takes over", () => {
  assert.deepEqual(describe({ ...base, requested: "CD210", active: "CD210" }), { state: "stock", detailKey: "stock_detail" });
  assert.deepEqual(describe({ ...base, requested: "CD210", active: "SCARAB" }), { state: "stock", detailKey: "stock_next_detail" });
});

test("a ready model is active only when modeld used it", () => {
  assert.deepEqual(describe({ ...base, phase: "ready", active: "SCARAB" }), { state: "active", detailKey: "active_detail" });
  assert.deepEqual(describe({ ...base, phase: "ready", active: "SCARAB", in_use: false }), { state: "ready", detailKey: "ready_detail" });
  assert.deepEqual(describe({ ...base, phase: "ready" }), { state: "ready", detailKey: "ready_detail" });
  assert.deepEqual(describe({ ...base, phase: "ready", fallback_reason: "crashed" }), { state: "ready", detailKey: "fallback_crashed" });
  assert.deepEqual(describe({ ...base, phase: "ready", fallback_reason: "runtime_failed" }), { state: "ready", detailKey: "fallback_runtime_failed" });
  assert.deepEqual(describe({ ...base, phase: "ready", fallback_reason: "new-reason" }), { state: "ready", detailKey: "ready_detail" });
});

test("progress and failures map to their own messages", () => {
  assert.deepEqual(describe({ ...base, phase: "compiling" }), { state: "compiling", detailKey: "compiling_detail" });
  assert.deepEqual(describe({ ...base, phase: "error", error_code: "contract" }), { state: "error", detailKey: "failure_contract" });
  assert.deepEqual(describe({ ...base, phase: "error", error_code: "odd" }), { state: "error", detailKey: "failure_unknown" });
  assert.deepEqual(describe({ ...base, phase: undefined }), { state: "waiting", detailKey: "waiting_detail" });
});

test("nothing announces a switch while driving: the selection applies from the next drive", () => {
  assert.deepEqual(describe({ ...base, phase: "ready", onroad: true }), { state: "ready", detailKey: "ready_detail" });
  assert.deepEqual(describe({ ...base, requested: "CD210", active: "SCARAB", onroad: true }), { state: "stock", detailKey: "stock_next_detail" });
});

test("the requested model can be applied again only to retry a failure or a crash block", () => {
  assert.equal(canRetry({ ...base, phase: "ready" }), false);
  assert.equal(canRetry({ ...base, phase: "ready", fallback_reason: "crashed" }), true);
  assert.equal(canRetry({ ...base, phase: "ready", fallback_reason: "load_failed" }), true);
  assert.equal(canRetry({ ...base, phase: "ready", fallback_reason: "runtime_failed" }), true);
  assert.equal(canRetry({ ...base, phase: "ready", fallback_reason: "stale_build" }), false);
  assert.equal(canRetry({ ...base, phase: "error", error_code: "compile" }), true);
  assert.equal(canRetry({ ...base, requested: "CD210", phase: "error" }), false);
});

test("in P the card follows the preparation and the switch", () => {
  const inP = { ...base, onroad: true, in_p: true };
  assert.deepEqual(describe({ ...inP, preparing: true, phase: "waiting" }), { state: "starting", detailKey: "starting_detail" });
  assert.deepEqual(describe({ ...inP, preparing: true, phase: "compiling" }), { state: "compiling", detailKey: "compiling_detail" });
  assert.deepEqual(describe({ ...inP, preparing: true, phase: "ready" }), { state: "switching", detailKey: "switching_detail" });
  assert.deepEqual(describe({ ...inP, preparing: true, requested: "CD210", active: "SCARAB", phase: "stock" }),
    { state: "switching", detailKey: "switching_detail" });
  assert.deepEqual(describe({ ...inP, phase: "error", error_code: "memory" }), { state: "error", detailKey: "failure_memory" });
  assert.deepEqual(describe({ ...inP, phase: "error", error_code: "waiting_offroad" }), { state: "paused", detailKey: "failure_waiting_offroad" });
});

test("behind an eGPU the selected model is its standby and is not switched to", () => {
  const egpu = { ...base, onroad: true, in_p: true, egpu: true, phase: "ready" };
  assert.deepEqual(describe({ ...egpu, active: "SCARAB", in_use: false }), { state: "standby", detailKey: "standby_detail" });
  assert.deepEqual(describe({ ...egpu, preparing: true }), { state: "ready", detailKey: "ready_detail" });
  assert.equal(canRetry(egpu), false);
});

test("a ready selection that does not run yet can be applied in P", () => {
  assert.equal(canRetry({ ...base, in_p: true, phase: "ready" }), true);
  assert.equal(canRetry({ ...base, in_p: true, phase: "stock", requested: "CD210", active: "SCARAB" }), true);
  assert.equal(canRetry({ ...base, in_p: true, phase: "error", error_code: "busy", requested: "CD210", active: "SCARAB" }), true);
  assert.deepEqual(describe({ ...base, in_p: true, phase: "error", error_code: "busy", requested: "CD210", active: "SCARAB" }),
    { state: "error", detailKey: "failure_busy" });
  assert.equal(canRetry({ ...base, in_p: true, phase: "ready", active: "SCARAB" }), false);
  assert.equal(canRetry({ ...base, in_p: true, phase: "ready", preparing: true }), false);
});

test("the question names what applying does now", () => {
  const [stock, scarab] = models.map((model) => ({ ...model, ready: model.stock }));
  const ready = { ...scarab, ready: true };
  assert.deepEqual(confirmKeys(base, scarab), ["confirm"]);
  assert.deepEqual(confirmKeys(base, ready), ["confirm_ready"]);
  assert.deepEqual(confirmKeys(base, stock), ["confirm_stock"]);
  assert.deepEqual(confirmKeys({ ...base, in_p: true }, scarab), ["confirm_in_p"]);
  assert.deepEqual(confirmKeys({ ...base, in_p: true }, ready), ["confirm_in_p_ready"]);
  assert.deepEqual(confirmKeys({ ...base, in_p: true }, stock), ["confirm_in_p_ready"]);
  assert.deepEqual(confirmKeys({ ...base, in_p: true, egpu: true }, scarab), ["confirm_in_p", "confirm_egpu"]);
  assert.deepEqual(confirmKeys({ ...base, in_p: true, egpu: true }, ready), ["confirm_ready", "confirm_egpu"]);
});

test("every text of the card is translated", async () => {
  const { readFile } = await import("node:fs/promises");
  const { FALLBACK_STRINGS } = await import("../src/features/tools/internal_model.js");
  for (const language of ["ko", "en", "zh"]) {
    const source = await readFile(new URL(`../js/translations/${language}.js`, import.meta.url), "utf8");
    for (const key of Object.keys(FALLBACK_STRINGS)) {
      assert.equal(source.split(`    internal_model_${key}: `).length - 1, 1, `${language}: ${key}`);
    }
  }
});
