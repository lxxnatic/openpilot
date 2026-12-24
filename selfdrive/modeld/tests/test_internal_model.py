"""Selectable internal driving model: catalog, contract check, modeld selection/fallback and the parked manager."""
import json
import os
from pathlib import Path

import pytest

from openpilot.selfdrive.modeld import internal_model as im
from openpilot.selfdrive.modeld import internal_model_manager as imm

CHEDDAR = im.find("CHEDDAR")
CAM = (1344, 760)


@pytest.fixture(autouse=True)
def model_dirs(monkeypatch, tmp_path):
  monkeypatch.setenv("CARROT_INTERNAL_MODEL_DIR", str(tmp_path / "internal"))
  models_dir = tmp_path / "models"
  models_dir.mkdir()
  (models_dir / ".build_stamp").write_text("stamp-1")
  monkeypatch.setattr(im, "MODELS_DIR", models_dir)
  return tmp_path


def stock_metadata(**changes):
  widths = {**im.REQUIRED_HEADS, **im.OPTIONAL_HEADS}
  slices, start = {}, 0
  for name, width in widths.items():
    slices[name] = slice(start, start + width)
    start += width
  slices["pad"] = slice(-2, None)
  meta = {"input_shapes": dict(im.REQUIRED_INPUTS), "output_shapes": {"outputs": (1, start + 2)}, "output_slices": slices}
  meta.update(changes)
  return meta


def compile_ok(model, stamp="stamp-1", cameras=(CAM,)):
  im.model_dir(model).mkdir(parents=True, exist_ok=True)
  im.pkl_path(model).write_bytes(b"x" * 10)
  im.write_json(im.compiled_path(model), {"sha256": model.sha256, "stamp": stamp, "cameras": [list(c) for c in cameras], "pkl_size": 10})


def test_catalog_has_one_stock_model_and_pinned_https_downloads():
  assert im.stock_model().id == im.STOCK_ID and sum(m.stock for m in im.CATALOG) == 1
  assert len({m.id for m in im.CATALOG}) == len(im.CATALOG)
  for m in im.CATALOG:
    assert len(m.sha256) == 64 and int(m.sha256, 16) >= 0 and m.size > 0
    assert m.stock or m.url.startswith("https://")


def test_contract_accepts_stock_layout_with_or_without_action():
  assert im.contract_errors(stock_metadata()) == []
  meta = stock_metadata()
  del meta["output_slices"]["action"]
  assert im.contract_errors(meta) == []


@pytest.mark.parametrize("change,expected", [
  ({"input_shapes": {**im.REQUIRED_INPUTS, "features_buffer": (1, 28, 512)}}, "input features_buffer shape"),
  # a 32-frame history needs the matching 33-entry desire_pulse
  ({"input_shapes": {**im.REQUIRED_INPUTS, "features_buffer": (1, 32, 512)}}, "input desire_pulse shape (1, 25, 8) != (1, 33, 8)"),
  ({"input_shapes": {**im.REQUIRED_INPUTS, "lateral_control_params": (1, 2)}}, "unexpected input lateral_control_params"),
  ({"output_shapes": {"a": (1, 10), "b": (1, 10)}}, "expected one output"),
])
def test_contract_rejects_other_inputs_and_outputs(change, expected):
  assert any(expected in e for e in im.contract_errors(stock_metadata(**change)))


def state_metadata(history=32, **changes):
  meta = stock_metadata()
  inputs = im.state_history_inputs(history)
  meta["input_shapes"] = dict(inputs)
  meta["output_shapes"] = {**meta["output_shapes"], **{f"next_{k}": v for k, v in inputs.items() if k.startswith("state_")}}
  meta.update(changes)
  return meta


@pytest.mark.parametrize("history", im.QUEUE_HISTORIES)
def test_contract_accepts_the_queue_layout_with_a_24_or_32_frame_history(history):
  meta = stock_metadata(input_shapes=im.queue_history_inputs(history))
  assert im.contract_kind(meta) == "queue" and im.contract_errors(meta) == []


@pytest.mark.parametrize("history", im.QUEUE_HISTORIES)
def test_contract_accepts_the_state_queue_layout(history):
  meta = state_metadata(history)
  assert im.contract_kind(meta) == "state" and im.contract_errors(meta) == []
  assert meta["input_shapes"]["state_feat_q"] == (4 * history, 1, 512)
  assert meta["input_shapes"]["state_desire_q"] == (4 * (history + 1), 1, 8)


def test_contract_rejects_broken_state_layouts():
  meta = state_metadata()
  del meta["output_shapes"]["next_state_feat_q"]
  assert "missing output next_state_feat_q" in im.contract_errors(meta)
  meta = state_metadata()
  meta["output_shapes"]["next_state_desire_q"] = (100, 1, 8)
  assert any("output next_state_desire_q shape" in e for e in im.contract_errors(meta))
  meta = state_metadata()
  meta["input_shapes"]["state_img_q"] = (2, 9, 6, 128, 256)
  assert any("input state_img_q shape" in e for e in im.contract_errors(meta))
  meta = state_metadata()
  meta["input_shapes"]["state_feat_q"] = (112, 1, 512)   # 28 frames: not a history modeld knows
  assert any("input state_feat_q shape" in e for e in im.contract_errors(meta))
  meta = state_metadata()
  meta["output_shapes"]["debug"] = (1, 3)
  meta["input_shapes"]["lateral_control_params"] = (1, 2)
  errors = im.contract_errors(meta)
  assert "unexpected output debug" in errors and "unexpected input lateral_control_params" in errors
  meta = state_metadata()
  meta["output_slices"]["plan"] = slice(0, 900)
  assert any("head plan width 900" in e for e in im.contract_errors(meta))


def test_contract_rejects_wrong_head_width_missing_head_and_unknown_head():
  meta = stock_metadata()
  meta["output_slices"]["meta"] = slice(0, 53)
  del meta["output_slices"]["plan"]
  meta["output_slices"]["mystery"] = slice(0, 1)
  errors = im.contract_errors(meta)
  assert any("head meta width 53" in e for e in errors)
  assert any("missing head plan" in e for e in errors)
  assert any("unexpected head mystery" in e for e in errors)


def test_stock_request_or_garbage_uses_stock():
  assert im.select_for_modeld(*CAM) is None
  im.request_path().write_text("{not json")
  assert im.select_for_modeld(*CAM) is None
  im.write_json(im.request_path(), {"id": "NOPE"})
  assert im.select_for_modeld(*CAM) is None
  assert im.read_json(im.runtime_path())["active_id"] == im.STOCK_ID


@pytest.mark.parametrize("prepare,reason", [
  (lambda: None, "not_compiled"),
  (lambda: compile_ok(CHEDDAR, stamp="old"), "stale_build"),
  (lambda: compile_ok(CHEDDAR, cameras=((1928, 1208),)), "camera"),
  (lambda: (compile_ok(CHEDDAR), im.pkl_path(CHEDDAR).write_bytes(b"short")), "missing"),
])
def test_unusable_artifact_falls_back_with_a_reason(prepare, reason):
  im.write_request(CHEDDAR)
  prepare()
  assert im.select_for_modeld(*CAM) is None
  runtime = im.read_json(im.runtime_path())
  assert runtime["active_id"] == im.STOCK_ID and runtime["fallback_reason"] == reason


def test_missing_build_stamp_never_uses_a_custom_model():
  im.write_request(CHEDDAR)
  compile_ok(CHEDDAR)
  (im.MODELS_DIR / ".build_stamp").unlink()
  assert im.select_for_modeld(*CAM) is None


def start(internal_runs=True, loaded=True):
  """One modeld start that stops (or crashes) without reaching healthy."""
  selected = im.select_for_modeld(*CAM)
  if selected is not None and loaded:
    im.mark_loaded(selected)
    im.HealthTracker(selected).attempt(internal_runs)
  return selected


def test_ready_model_is_selected_and_tracked_from_its_first_inference_until_healthy():
  im.write_request(CHEDDAR)
  compile_ok(CHEDDAR)
  selected = im.select_for_modeld(*CAM)
  assert selected is not None and selected.pkl_path == im.pkl_path(CHEDDAR)
  assert im.read_json(im.runtime_path())["loading"] is True
  im.mark_loaded(selected)
  runtime = im.read_json(im.runtime_path())
  assert runtime["loading"] is False and runtime["pending"] is False and runtime["used"] is False
  health = im.HealthTracker(selected)
  health.attempt()
  assert im.read_json(im.runtime_path())["pending"] is True and im.read_json(im.runtime_path())["used"] is False
  health.publish()
  assert im.read_json(im.runtime_path())["used"] is True
  for _ in range(im.HEALTHY_PUBLISHES - 1):
    health.publish()
  runtime = im.read_json(im.runtime_path())
  assert runtime["pending"] is False and runtime["unhealthy_starts"] == 0 and runtime["active_id"] == "CHEDDAR"


def test_two_unhealthy_starts_block_the_model_until_selected_again():
  im.write_request(CHEDDAR)
  compile_ok(CHEDDAR)
  assert start() is not None        # start 1, crashes before healthy
  assert start() is not None        # start 2 (1 unhealthy so far), crashes again
  assert im.select_for_modeld(*CAM) is None       # 2 unhealthy starts: stock
  assert im.read_json(im.runtime_path())["fallback_reason"] == "crashed"
  assert im.select_for_modeld(*CAM) is None       # stays blocked
  im.reset_runtime_block(CHEDDAR)
  assert im.select_for_modeld(*CAM) is not None


def test_native_crash_while_loading_counts_as_unhealthy():
  im.write_request(CHEDDAR)
  compile_ok(CHEDDAR)
  assert start(loaded=False) is not None
  assert start(loaded=False) is not None
  assert im.select_for_modeld(*CAM) is None
  assert im.read_json(im.runtime_path())["fallback_reason"] == "crashed"


def test_starts_where_only_an_external_model_ran_never_block_the_selected_model():
  im.write_request(CHEDDAR)
  compile_ok(CHEDDAR)
  for _ in range(4):
    assert start(internal_runs=False) is not None
  runtime = im.read_json(im.runtime_path())
  assert runtime["unhealthy_starts"] == 0 and runtime["used"] is False


def test_load_failure_blocks_immediately():
  im.write_request(CHEDDAR)
  compile_ok(CHEDDAR)
  selected = im.select_for_modeld(*CAM)
  im.record_load_failure(selected)
  assert im.select_for_modeld(*CAM) is None
  assert im.read_json(im.runtime_path())["fallback_reason"] == "load_failed"


def test_select_for_modeld_never_raises(monkeypatch):
  monkeypatch.setattr(im, "requested_model", lambda: 1 / 0)
  assert im.select_for_modeld(*CAM) is None


# --- parked manager ------------------------------------------------------------------------------------------
class FakeParams:
  def __init__(self, onroad=False):
    self.onroad = onroad

  def get_bool(self, key):
    return {"IsOnroad": self.onroad, "IsOffroad": not self.onroad}.get(key, False)


def manager(onroad=False):
  return imm.Manager(FakeParams(onroad), cameras=[CAM])


def test_manager_pipeline_downloads_validates_compiles_then_reports_ready(monkeypatch):
  im.write_request(CHEDDAR)
  calls = []
  m = manager()
  monkeypatch.setattr(m, "download", lambda model, token: calls.append("download") or im.onnx_path(model))
  monkeypatch.setattr(m, "validate", lambda model, token, path: calls.append("validate"))
  monkeypatch.setattr(m, "compile", lambda model, token, path, stamp: (calls.append(("compile", stamp)), compile_ok(model)))
  m.step()
  assert calls == ["download", "validate", ("compile", "stamp-1")]
  assert im.read_json(im.status_path())["phase"] == "ready"
  m.step()   # already compiled for this build: nothing to do
  assert len(calls) == 3


def test_manager_contract_failure_is_not_retried_until_selected_again(monkeypatch):
  im.write_request(CHEDDAR, now=1)
  m = manager()
  calls = []
  monkeypatch.setattr(m, "download", lambda model, token: im.onnx_path(model))
  def bad(model, token, path):
    calls.append(1)
    raise imm.StepError("contract", "missing head plan")
  monkeypatch.setattr(m, "validate", bad)
  m.step()
  m.step()
  status = im.read_json(im.status_path())
  assert status["phase"] == "error" and status["error_code"] == "contract" and calls == [1]
  im.write_request(CHEDDAR, now=2)   # a new selection retries
  m.step()
  assert calls == [1, 1]


def test_manager_stops_work_when_the_ignition_turns_on(monkeypatch):
  im.write_request(CHEDDAR)
  m = manager(onroad=True)
  monkeypatch.setattr(m, "download", lambda *a: pytest.fail("must not download onroad"))
  m.step()
  status = im.read_json(im.status_path())
  assert status["phase"] == "error" and status["error_code"] == "waiting_offroad"


def test_manager_recompiles_after_a_build_change(monkeypatch):
  im.write_request(CHEDDAR)
  compile_ok(CHEDDAR, stamp="stamp-0")
  m = manager()
  monkeypatch.setattr(m, "download", lambda model, token: im.onnx_path(model))
  monkeypatch.setattr(m, "validate", lambda *a: None)
  compiled = []
  monkeypatch.setattr(m, "compile", lambda model, token, path, stamp: (compiled.append(stamp), compile_ok(model, stamp=stamp)))
  m.step()
  assert compiled == ["stamp-1"] and im.artifact_problem(CHEDDAR, *CAM) is None


def test_manager_writes_stock_status_for_stock_selection():
  im.write_request(im.stock_model())
  manager().step()
  assert im.read_json(im.status_path())["phase"] == "stock"


def test_real_download_checks_the_pinned_size_and_hash(monkeypatch):
  im.write_request(CHEDDAR)
  m = manager()

  def fake_download(manifest, cache_dir, progress_callback=None, phase_callback=None):
    assert manifest.sha256 == CHEDDAR.sha256 and manifest.size == CHEDDAR.size and manifest.url == CHEDDAR.url
    raise OSError(f"model sha256 mismatch: expected {CHEDDAR.sha256}, got {'0' * 64}")

  import openpilot.selfdrive.modeld.big_model as big_model
  monkeypatch.setattr(big_model, "_download_model", fake_download)
  with pytest.raises(imm.StepError) as e:
    m.download(CHEDDAR, 1)
  assert e.value.code == "sha"


def test_compile_command_uses_the_stock_build_flags(monkeypatch, tmp_path):
  m = manager()
  seen = {}

  class FakeProc:
    returncode = 0
    def __init__(self, cmd, **kw):
      seen.update(cmd=cmd, env=kw["env"])
      Path(cmd[cmd.index("--output") + 1]).write_bytes(b"compiled-pkl")
    def poll(self):
      return 0
  monkeypatch.setattr(imm.subprocess, "Popen", FakeProc)
  monkeypatch.setattr(imm.Path, "is_file", lambda self: str(self) == "/TICI" or Path.exists(self))
  monkeypatch.setattr(imm, "compile_core_available", lambda: False)   # parked comma: cores 4-7 offline
  monkeypatch.setattr(imm, "read_metadata", lambda path: stock_metadata())
  im.model_dir(CHEDDAR).mkdir(parents=True)
  m.compile(CHEDDAR, 1, im.onnx_path(CHEDDAR), "stamp-1")
  cmd = seen["cmd"]
  assert cmd[0] != "taskset" and Path(cmd[1]).name == "compile_internal.py" and cmd[2] == "queue"
  assert cmd[cmd.index("--camera-resolutions") + 1] == "1344x760" and cmd[cmd.index("--frame-skip") + 1] == "4"
  assert cmd[cmd.index("--model-size") + 1] == "512x256"
  assert all(seen["env"][k] == v for k, v in imm.QCOM_FLAGS.items())
  compiled = json.loads(im.compiled_path(CHEDDAR).read_text())
  assert compiled["stamp"] == "stamp-1" and compiled["cameras"] == [list(CAM)] and im.pkl_path(CHEDDAR).read_bytes() == b"compiled-pkl"


def test_a_state_queue_model_is_compiled_with_its_own_compiler(monkeypatch):
  m = manager()
  seen = {}

  class FakeProc:
    returncode = 0
    def __init__(self, cmd, **kw):
      seen.update(cmd=cmd)
      Path(cmd[cmd.index("--output") + 1]).write_bytes(b"compiled-pkl")
    def poll(self):
      return 0
  monkeypatch.setattr(imm.subprocess, "Popen", FakeProc)
  monkeypatch.setattr(imm, "compile_core_available", lambda: False)
  monkeypatch.setattr(imm, "read_metadata", lambda path: state_metadata())
  model = im.find("SCARAB")
  im.model_dir(model).mkdir(parents=True)
  m.compile(model, 1, im.onnx_path(model), "stamp-1")
  assert Path(seen["cmd"][1]).name == "compile_internal.py" and seen["cmd"][2] == "state"
  assert all((imm.MODELD_DIR / f).is_file() for f in ("compile_internal.py", "compile_modeld_state.py", "compile_modeld.py"))


def test_compile_internal_keeps_kernels_with_large_private_memory_out(monkeypatch):
  import struct
  import tinygrad.engine.realize as realize
  from types import SimpleNamespace as NS
  from openpilot.selfdrive.modeld import compile_internal as ci

  def lib(pvt):
    b = bytearray(0x400)
    struct.pack_into("<I", b, 0x110, 0x200)
    struct.pack_into("<I", b, 0x200 + 0xc8, pvt)
    return bytes(b)
  assert ci.qcom_pvtmem(lib(3232)) == 3232 and ci.qcom_pvtmem(b"short") is None

  from tinygrad.helpers import NOOPT
  calls = []
  def orig(ast, renderer):
    noopt = bool(NOOPT.value)
    calls.append((ast, noopt))
    pvt = {"big": 3232 if not noopt else 120, "small": 60, "worse": 400}[ast]
    return NS(src=(None, None, None, None, NS(arg=lib(pvt))), arg=NS(name=ast))
  monkeypatch.setattr(realize, "to_program", orig)
  qcom = type("QCOMCLRenderer", (), {})()
  qcom.target = NS(device="QCOM")
  logs = []
  ci.keep_kernels_small(log=lambda *a, **k: logs.append(a[0]))
  assert ci.qcom_pvtmem(realize.to_program("small", qcom).src[4].arg) == 60          # small kernels: compiled once
  assert ci.qcom_pvtmem(realize.to_program("big", qcom).src[4].arg) == 120           # recompiled without optimizations
  assert calls[-2:] == [("big", False), ("big", True)] and "needs 3232 B" in logs[-1]
  cpu = type("ClangRenderer", (), {})()
  cpu.target = NS(device="CPU")
  assert ci.qcom_pvtmem(realize.to_program("big", cpu).src[4].arg) == 3232           # other devices untouched


def test_unreadable_metadata_at_compile_is_a_contract_error(monkeypatch):
  def broken(path):
    raise ValueError("truncated")
  monkeypatch.setattr(imm, "read_metadata", broken)
  im.model_dir(CHEDDAR).mkdir(parents=True)
  with pytest.raises(imm.StepError) as e:
    manager().compile(CHEDDAR, 1, im.onnx_path(CHEDDAR), "stamp-1")
  assert e.value.code == "contract"


def test_scarab_of_openpilot_1_0_fits_the_state_contract_as_read_from_its_onnx():
  # Inputs, outputs and output slices exactly as read from commaai/openpilot 5df3948e driving_supercombo.onnx
  # (586696c9…, 69,699,274 B): the state-queue layout with a 32-frame history and an action head.
  inputs = {"new_img": (2, 6, 128, 256), "desire": (8,), "traffic_convention": (1, 2), "action_t": (1, 2),
            "state_img_q": (2, 5, 6, 128, 256), "state_desire_q": (132, 1, 8), "state_feat_q": (128, 1, 512)}
  outputs = {"outputs": (1, 2580), "next_state_img_q": (2, 5, 6, 128, 256), "next_state_desire_q": (132, 1, 8),
             "next_state_feat_q": (128, 1, 512)}
  widths = [("lane_lines", 528), ("lane_lines_prob", 8), ("road_edges", 264), ("meta", 55), ("desire_pred", 32), ("pose", 12),
            ("wide_from_device_euler", 6), ("road_transform", 12), ("plan", 990), ("lead", 144), ("lead_prob", 3),
            ("desire_state", 8), ("action", 4), ("hidden_state", 512)]
  slices, start = {}, 0
  for name, width in widths:
    slices[name] = slice(start, start + width)
    start += width
  slices["pad"] = slice(start, start + 2)
  assert start + 2 == outputs["outputs"][1]
  meta = {"input_shapes": inputs, "output_shapes": outputs, "output_slices": slices}
  assert im.contract_kind(meta) == "state" and im.contract_errors(meta) == []
  scarab = im.find("SCARAB")
  assert scarab is not None and not scarab.stock and scarab.experimental
  assert scarab.sha256 in scarab.url and scarab.size == 69_699_274
  assert im.model_dir(scarab).name == f"SCARAB-{scarab.sha256[:16]}"


@pytest.mark.parametrize("model_id,env", [("CHEDDAR", "CARROT_TEST_CHEDDAR_ONNX"), ("SCARAB", "CARROT_TEST_SCARAB_ONNX")])
def test_new_catalog_models_match_a_contract_when_available(model_id, env):
  path = Path(os.getenv(env, "/nonexistent"))
  if not path.is_file():
    pytest.skip(f"{env} not set")
  from openpilot.selfdrive.modeld.internal_model_onnx import read_metadata
  meta = read_metadata(path)
  model = im.find(model_id)
  assert im.contract_errors(meta) == [] and meta["model_checkpoint"] == model.checkpoint
  assert path.stat().st_size == model.size


def test_runtime_failure_after_healthy_blocks_the_model_with_its_reason():
  im.write_request(CHEDDAR)
  compile_ok(CHEDDAR)
  selected = im.select_for_modeld(*CAM)
  health = im.HealthTracker(selected)
  for _ in range(im.HEALTHY_PUBLISHES):
    health.publish()
  im.record_runtime_failure(selected)   # modeld is about to stop on an inference error
  assert im.select_for_modeld(*CAM) is None
  assert im.read_json(im.runtime_path())["fallback_reason"] == "runtime_failed"
  assert im.select_for_modeld(*CAM) is None   # still blocked, same reason
  assert im.read_json(im.runtime_path())["fallback_reason"] == "runtime_failed"


def test_outputs_of_an_external_model_do_not_make_the_selected_model_healthy():
  im.write_request(CHEDDAR)
  compile_ok(CHEDDAR)
  im.write_json(im.runtime_path(), {"sha256": CHEDDAR.sha256, "unhealthy_starts": 1})   # one earlier bad start
  selected = im.select_for_modeld(*CAM)
  im.mark_loaded(selected)
  health = im.HealthTracker(selected)
  health.attempt()                      # it ran once, then an external model took over
  for _ in range(im.HEALTHY_PUBLISHES * 2):
    health.publish(produced_by_internal=False)
  runtime = im.read_json(im.runtime_path())
  assert runtime["unhealthy_starts"] == 1 and health.selected is selected   # not reset to healthy


class FakeChild:
  def __init__(self, polls_before_exit=1000, returncode=0, on_poll=None):
    self.polls, self.returncode, self.on_poll, self.killed = polls_before_exit, None, on_poll, False
    self._code = returncode

  def poll(self):
    if self.on_poll:
      self.on_poll(self)
    if self.killed:
      self.returncode = -9
    elif self.polls <= 0:
      self.returncode = self._code
    self.polls -= 1
    return self.returncode

  def kill(self):
    self.killed = True

  def wait(self, timeout=None):
    return self.returncode


def run_compile(monkeypatch, m, child):
  monkeypatch.setattr(imm.subprocess, "Popen", lambda *a, **k: child)
  monkeypatch.setattr(imm.time, "sleep", lambda s: None)
  im.model_dir(CHEDDAR).mkdir(parents=True, exist_ok=True)
  return m.compile(CHEDDAR, 1, im.onnx_path(CHEDDAR), "stamp-1")


def test_stop_signal_during_compile_kills_the_child_and_leaves_a_resumable_status(monkeypatch):
  monkeypatch.setattr(imm, "read_metadata", lambda path: stock_metadata())   # the compiler is faked, the ONNX absent
  im.write_request(CHEDDAR)
  m = manager()
  def signal_arrives(child):
    if child.polls == 998 and not m.stopping:
      m.stopping = True      # what the SIGTERM handler does
      m.kill_child()
  child = FakeChild(on_poll=signal_arrives)
  m.status(CHEDDAR, 1, "compiling")
  with pytest.raises(imm.Stop):
    run_compile(monkeypatch, m, child)
  assert child.killed and m.child is None
  assert not im.compiled_path(CHEDDAR).exists() and not im.pkl_path(CHEDDAR).exists()
  m.mark_paused()
  status = im.read_json(im.status_path())
  assert status["phase"] == "error" and status["error_code"] == "waiting_offroad"


def test_ignition_on_as_the_compiler_exits_does_not_finish_the_artifact(monkeypatch):
  monkeypatch.setattr(imm, "read_metadata", lambda path: stock_metadata())   # the compiler is faked, the ONNX absent
  im.write_request(CHEDDAR)
  params = FakeParams()
  m = imm.Manager(params, cameras=[CAM])
  out = im.pkl_path(CHEDDAR).with_name(im.PKL_NAME + ".tmp")
  def exits_while_ignition_turns_on(child):
    if child.polls == 0:
      out.write_bytes(b"compiled-pkl")
      params.onroad = True
  with pytest.raises(imm.StepError) as e:
    run_compile(monkeypatch, m, FakeChild(polls_before_exit=0, on_poll=exits_while_ignition_turns_on))
  assert e.value.code == "waiting_offroad"
  assert not out.exists() and not im.pkl_path(CHEDDAR).exists() and not im.compiled_path(CHEDDAR).exists()


def test_a_handover_to_an_external_model_then_a_normal_stop_is_not_a_failure():
  im.write_request(CHEDDAR)
  compile_ok(CHEDDAR)
  for _ in range(4):   # each start: 3 internal outputs, then Jetlink takes over, then the manager stops modeld
    selected = im.select_for_modeld(*CAM)
    assert selected is not None
    im.mark_loaded(selected)
    health = im.HealthTracker(selected)
    for _ in range(3):
      health.attempt(True)
      health.publish(True)
    health.attempt(False)
    health.publish(False)
    assert im.read_json(im.runtime_path())["used"] is False   # the card does not claim it is running
    im.mark_clean_stop()
  assert im.read_json(im.runtime_path())["unhealthy_starts"] == 0


def test_a_crash_when_the_internal_model_takes_back_over_is_counted():
  im.write_request(CHEDDAR)
  compile_ok(CHEDDAR)
  for _ in range(2):   # internal, Jetlink, then the internal model crashes modeld natively as it takes over again
    selected = im.select_for_modeld(*CAM)
    assert selected is not None
    im.mark_loaded(selected)
    health = im.HealthTracker(selected)
    health.attempt(True)
    health.publish(True)
    health.attempt(False)
    health.publish(False)
    health.attempt(True)   # JoiningModel may still look active here; pending was never cleared anyway
  assert im.select_for_modeld(*CAM) is None
  assert im.read_json(im.runtime_path())["fallback_reason"] == "crashed"


def test_a_normal_stop_before_healthy_is_not_counted():
  im.write_request(CHEDDAR)
  compile_ok(CHEDDAR)
  for _ in range(3):   # short drives
    selected = im.select_for_modeld(*CAM)
    im.mark_loaded(selected)
    health = im.HealthTracker(selected)
    for _ in range(10):
      health.attempt(True)
      health.publish(True)
    im.mark_clean_stop()
  assert im.select_for_modeld(*CAM) is not None
  assert im.read_json(im.runtime_path())["unhealthy_starts"] == 0


def test_in_use_follows_the_producing_model_after_healthy():
  im.write_request(CHEDDAR)
  compile_ok(CHEDDAR)
  selected = im.select_for_modeld(*CAM)
  im.mark_loaded(selected)
  health = im.HealthTracker(selected)
  for _ in range(im.HEALTHY_PUBLISHES):
    health.attempt(True)
    health.publish(True)
  assert im.read_json(im.runtime_path())["used"] is True and im.read_json(im.runtime_path())["pending"] is False
  health.publish(False)
  assert im.read_json(im.runtime_path())["used"] is False
  health.publish(True)
  runtime = im.read_json(im.runtime_path())
  assert runtime["used"] is True and runtime["unhealthy_starts"] == 0


def test_modeld_marks_the_managers_sigint_as_a_clean_stop_before_loading_the_model():
  import ast
  tree = ast.parse((Path(im.__file__).parent / "modeld.py").read_text())
  function = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "main")
  body = ast.unparse(function)
  assert body.index("install_clean_stop_handler(") < body.index("create_internal_model(vipc_client_main")
  block = next(n for n in ast.walk(function) if isinstance(n, ast.If) and "install_clean_stop_handler" in ast.unparse(n.body))
  installer = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "install_clean_stop_handler")
  frame_stop = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == "FrameStop")
  handlers, stops = {}, []
  def default_int_handler(signum, frame):
    raise KeyboardInterrupt
  fake_signal = type("S", (), {"SIGINT": 2, "signal": staticmethod(lambda sig, fn: handlers.__setitem__(sig, fn)),
                               "default_int_handler": staticmethod(default_int_handler)})
  for stock, egpu, installed in ((True, False, False), (True, True, True), (False, False, True)):
    handlers.clear()
    internal = type("I", (), {"mark_clean_stop": staticmethod(lambda: stops.append(1)),
                              "requested_model": staticmethod(lambda stock=stock: type("M", (), {"stock": stock}))})
    switching = []
    scope = {"signal": fake_signal, "internal_model": internal, "usbgpu_model_loaded": egpu, "BLOCK_PARAM": "InternalModelSwitching",
             "params": type("P", (), {"get_bool": staticmethod(lambda key, s=switching: key == "InternalModelSwitching" and bool(s))})}
    build = ast.parse("frame_stop = FrameStop(params)").body
    exec(compile(ast.fix_missing_locations(ast.Module(body=[installer, frame_stop, *build, block], type_ignores=[])),
                 "<sigint>", "exec"), scope)
    assert (2 in handlers) == installed   # the stock model without an eGPU keeps the default SIGINT behaviour
  with pytest.raises(KeyboardInterrupt):
    handlers[2](2, None)
  assert stops == [1]

  # With an eGPU model running, a stop to prepare another model in P is left to the main loop; every other stop is not.
  stop = scope["frame_stop"]
  stop.armed = True
  with pytest.raises(KeyboardInterrupt):
    handlers[2](2, None)
  switching.append(1)
  handlers[2](2, None)
  assert stop.requested and stops == [1, 1, 1]
  with pytest.raises(KeyboardInterrupt):   # asked twice: do not wait for the frame
    handlers[2](2, None)


def test_modeld_reports_a_full_history_of_the_one_model_that_publishes():
  import ast
  tree = ast.parse((Path(im.__file__).parent / "modeld.py").read_text())
  cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "HistoryReport")
  written, lost = [], []
  def report_history(full):
    written.append(full)
    return not (lost and lost.pop())
  scope = {"report_history": report_history}
  exec(compile(ast.Module(body=[cls], type_ignores=[]), "<history>", "exec"), scope)
  history = scope["HistoryReport"]()
  outputs = history.OUTPUTS
  longest = max(shape[0] for h in im.QUEUE_HISTORIES for name, shape in im.state_history_inputs(h).items() if name == "state_desire_q")
  assert outputs > longest >= 132 and written == [False]
  for _ in range(500):
    history.output(False, "eGPU")       # outputs before the calibration is known do not count
  for _ in range(outputs - 1):
    history.output(True, "eGPU")
  history.output(True, "internal")      # the eGPU failed: the internal model starts from nothing
  for _ in range(outputs - 2):
    history.output(True, "internal")
  assert written == [False]
  lost.append(True)
  history.output(True, "internal")
  assert written == [False, True] and history.reported is None
  history.output(True, "internal")      # it was not written: again
  history.output(True, "internal")
  assert written == [False, True, True] and history.reported is True
  history.output(True, "internal")
  assert len(written) == 3                 # written once
  lost.append(True)
  history.restart()                        # the model failed: reported before another one runs
  assert written[-1] is False and history.reported is None
  history.output(True, "internal")
  assert written[-2:] == [False, False] and history.reported is False and len(written) == 5
  for _ in range(outputs):
    history.output(True, "internal")
  assert written[-1] is True
  history.report = lambda full: False      # no write works until after the next model's history is full
  history.restart()
  for _ in range(outputs - 1):
    history.output(True, "internal")
  history.report = report_history
  history.output(True, "internal")
  assert history.reported is True
  history.output(True, "eGPU")             # back to a recovered eGPU
  assert written[-2:] == [True, False]


def test_modeld_reports_the_history_before_it_sends_and_as_soon_as_a_model_fails():
  source = (Path(im.__file__).parent / "modeld.py").read_text()
  assert source.index("history_report.output(") < source.index("pm.send('modelV2', modelv2_send)\n      pm.send('drivingModelData'")
  run = source.index("model_output = model.run(")
  handler = source[source.index("except Exception as exc:\n", run):].splitlines()[1]
  assert handler.strip().startswith("history_report.restart()")   # before anything that takes time
  # and an eGPU model says so itself, before it waits for its worker; set in the loop, so also for a recovered one
  assert source.index("while True:\n    if frame_stop.requested") < source.index("model.on_failure = history_report.restart") < run


def test_a_normal_stop_while_loading_is_not_counted():
  im.write_request(CHEDDAR)
  compile_ok(CHEDDAR)
  for _ in range(3):
    assert im.select_for_modeld(*CAM) is not None   # loading=True
    im.mark_clean_stop()                            # the manager stopped modeld during the load
  assert im.select_for_modeld(*CAM) is not None
  assert im.read_json(im.runtime_path())["unhealthy_starts"] == 0


def _run_standby_warmup_block(monkeypatch, warm, selected):
  import ast
  import sys
  import types
  from openpilot.selfdrive.modeld.internal_model_warmup import WarmupCameraUnavailable
  tree = ast.parse((Path(im.__file__).parent / "modeld.py").read_text())
  block = next(n for n in ast.walk(tree) if isinstance(n, ast.If) and isinstance(n.test, ast.Name)
               and n.test.id == "usbgpu_model_loaded" and any(isinstance(b, ast.ImportFrom) and b.module and
               b.module.endswith("internal_model_warmup") for b in n.body))
  monkeypatch.setitem(sys.modules, "openpilot.selfdrive.modeld.internal_model_warmup",
                      types.SimpleNamespace(warm_internal_model_from_camera=warm, WarmupCameraUnavailable=WarmupCameraUnavailable))
  logged = []
  scope = {"usbgpu_model_loaded": True, "internal_selected": selected, "internal_model": im,
           "small_model": object(), "vipc_client_main": object(),
           "cloudlog": types.SimpleNamespace(exception=lambda *a, **k: logged.append(a))}
  exec(compile(ast.fix_missing_locations(ast.Module(body=[block], type_ignores=[])), "<warmup>", "exec"), scope)
  return logged


def test_egpu_standby_warmup_failure_blocks_the_selected_model(monkeypatch):
  im.write_request(CHEDDAR)
  compile_ok(CHEDDAR)
  selected = im.select_for_modeld(*CAM)
  im.mark_loaded(selected)
  def warm(model, client):
    assert im.read_json(im.runtime_path())["loading"] is True   # a native crash here would count
    raise RuntimeError("selected internal model output is not finite")
  with pytest.raises(RuntimeError):
    _run_standby_warmup_block(monkeypatch, warm, selected)
  assert im.select_for_modeld(*CAM) is None
  assert im.read_json(im.runtime_path())["fallback_reason"] == "runtime_failed"


def test_egpu_standby_warmup_without_a_camera_frame_keeps_the_selected_model_and_the_egpu(monkeypatch):
  from openpilot.selfdrive.modeld.internal_model_warmup import WarmupCameraUnavailable
  im.write_request(CHEDDAR)
  compile_ok(CHEDDAR)
  selected = im.select_for_modeld(*CAM)
  im.mark_loaded(selected)
  def warm(model, client):
    raise WarmupCameraUnavailable("camera buffer unavailable for internal standby warmup")
  logged = _run_standby_warmup_block(monkeypatch, warm, selected)   # no raise: modeld keeps the eGPU model
  runtime = im.read_json(im.runtime_path())
  assert logged and runtime["loading"] is False and runtime["fallback_reason"] is None and runtime["unhealthy_starts"] == 0
  im.mark_clean_stop()
  assert im.select_for_modeld(*CAM) is not None


def test_compile_core_needs_the_core_online_and_allowed(monkeypatch, tmp_path):
  states = {"online": "0\n", "affinity": {0, 1, 2, 3, 7}}
  real_read_text = Path.read_text
  monkeypatch.setattr(imm.Path, "read_text", lambda self, *a, **k: states["online"] if "cpu7/online" in str(self) else real_read_text(self, *a, **k))
  monkeypatch.setattr(imm.os, "sched_getaffinity", lambda pid: states["affinity"], raising=False)
  real_is_file = Path.is_file
  monkeypatch.setattr(imm.Path, "is_file", lambda self: True if str(self) == "/usr/bin/taskset" else real_is_file(self))
  assert imm.compile_core_available() is False          # offline while parked
  states["online"] = "1\n"
  assert imm.compile_core_available() is True
  states["affinity"] = {0, 1, 2, 3, 4, 5}
  assert imm.compile_core_available() is False          # not allowed for the manager's processes



def _vint(v: int) -> bytes:
  out = bytearray()
  while True:
    out.append((v & 0x7f) | (0x80 if v > 0x7f else 0))
    v >>= 7
    if not v:
      return bytes(out)


def _ld(fid: int, payload: bytes) -> bytes:
  return _vint(fid << 3 | 2) + _vint(len(payload)) + payload


def _vi(fid: int, value: int) -> bytes:
  return _vint(fid << 3) + _vint(value)


def tiny_onnx(path, inputs, outputs, slices, checkpoint="ck/1"):
  import codecs
  import pickle

  def value_info(name, shape):
    dims = b"".join(_ld(1, _vi(1, d) if isinstance(d, int) else _ld(2, d.encode())) for d in shape)
    return _ld(1, name.encode()) + _ld(2, _ld(1, _vi(1, 10) + _ld(2, dims)))

  graph = _ld(1, _ld(4, b"Relu")) + _ld(5, _ld(8, b"w") + _ld(9, b"\x00" * 8))   # a node and an initializer to skip
  graph += b"".join(_ld(11, value_info(n, s)) for n, s in inputs.items())
  graph += b"".join(_ld(12, value_info(n, s)) for n, s in outputs.items())
  meta = lambda k, v: _ld(14, _ld(1, k.encode()) + _ld(2, v.encode()))
  path.write_bytes(_vi(1, 8) + _ld(7, graph) + meta("model_checkpoint", checkpoint)
                   + meta("output_slices", codecs.encode(pickle.dumps(slices), "base64").decode()))


def test_read_metadata_reads_inputs_outputs_and_metadata_without_initializers(tmp_path):
  from openpilot.selfdrive.modeld.internal_model_onnx import read_metadata
  meta = stock_metadata()
  path = tmp_path / "m.onnx"
  tiny_onnx(path, {**meta["input_shapes"], "dyn": ("batch", 3)}, meta["output_shapes"], meta["output_slices"])
  got = read_metadata(path)
  assert got["input_shapes"] == {**meta["input_shapes"], "dyn": (0, 3)} and got["output_shapes"] == meta["output_shapes"]
  assert got["output_slices"] == meta["output_slices"] and got["model_checkpoint"] == "ck/1"


def test_validate_never_uses_the_tinygrad_metadata_parser(monkeypatch, tmp_path):
  import openpilot.selfdrive.modeld.get_model_metadata as gmm
  monkeypatch.setattr(gmm, "make_metadata_dict", lambda *a: pytest.fail("tinygrad parser touches the default device"))
  meta = stock_metadata()
  path = tmp_path / "m.onnx"
  tiny_onnx(path, meta["input_shapes"], meta["output_shapes"], meta["output_slices"])
  manager().validate(CHEDDAR, 1, path)
  tiny_onnx(path, {**meta["input_shapes"], "features_buffer": (1, 32, 512)}, meta["output_shapes"], meta["output_slices"])
  with pytest.raises(imm.StepError) as e:
    manager().validate(CHEDDAR, 1, path)
  assert e.value.code == "contract"


@pytest.mark.parametrize("env", ["CARROT_TEST_STOCK_ONNX", "CARROT_TEST_CHEDDAR_ONNX", "CARROT_TEST_SCARAB_ONNX"])
def test_read_metadata_matches_get_model_metadata_on_real_models_when_available(env):
  path = Path(os.getenv(env, "/nonexistent"))
  if not path.is_file():
    pytest.skip(f"{env} not set")
  from openpilot.selfdrive.modeld.get_model_metadata import make_metadata_dict
  from openpilot.selfdrive.modeld.internal_model_onnx import read_metadata
  assert read_metadata(path) == make_metadata_dict(str(path))


@pytest.mark.parametrize("shape,axis,n_idx", [((1, 33, 8), 1, 300), ((33, 8), 0, 225), ((2, 5, 40), -1, 64), ((3, 50), 1, 10)])
def test_large_constant_gathers_become_a_matmul_with_the_same_values(monkeypatch, shape, axis, n_idx):
  import numpy as np
  import tinygrad.nn.onnx as onnx
  from tinygrad.tensor import Tensor
  from openpilot.selfdrive.modeld import compile_internal as ci
  monkeypatch.setitem(onnx.onnx_ops, "Gather", onnx.onnx_ops["Gather"])   # restored after the test
  orig = onnx.onnx_ops["Gather"]
  rng = np.random.default_rng(1)
  x = rng.standard_normal(shape).astype(np.float16)
  n = shape[axis]
  idx = [int(i) for i in rng.integers(-n, n, n_idx)]
  want = orig(Tensor(x), idx, axis).numpy()
  ci.gather_large_constant_indices_by_matmul()
  got = onnx.onnx_ops["Gather"](Tensor(x), idx, axis).numpy()
  assert got.shape == want.shape and got.dtype == want.dtype and np.array_equal(got, want)
  with pytest.raises(Exception):
    onnx.onnx_ops["Gather"](Tensor(x), [-2 * n] * 40, axis).numpy()   # out of range: rejected, as before
  ints, int_idx = Tensor(np.arange(12, dtype=np.int32)), list(range(-5, 7)) * 4   # integer data: tinygrad's own gather
  assert np.array_equal(onnx.onnx_ops["Gather"](ints, int_idx, 0).numpy(), orig(ints, int_idx, 0).numpy())


# --- review fixes (2026-12-16) --------------------------------------------------------------------------------
def compiled_at(model, when):
  compiled = im.read_json(im.compiled_path(model))
  im.write_json(im.compiled_path(model), {**compiled, "compiled_at": when})


@pytest.mark.parametrize("block", ["load_failed", "crashed"])
def test_a_camera_mismatch_keeps_a_crash_block_until_selected_again(block):
  im.write_request(CHEDDAR)
  compile_ok(CHEDDAR)
  if block == "load_failed":
    im.record_load_failure(im.select_for_modeld(*CAM))
  else:
    for _ in range(im.MAX_UNHEALTHY_STARTS):   # two starts that crash while loading
      assert im.select_for_modeld(*CAM) is not None
  compile_ok(CHEDDAR, cameras=((1928, 1208),))   # the same artifact read with another camera
  assert im.select_for_modeld(*CAM) is None
  assert im.read_json(im.runtime_path())["fallback_reason"] == block
  compile_ok(CHEDDAR)
  assert im.select_for_modeld(*CAM) is None
  runtime = im.read_json(im.runtime_path())
  assert runtime["fallback_reason"] == block and runtime["unhealthy_starts"] >= im.MAX_UNHEALTHY_STARTS


def test_a_block_ends_with_a_new_compilation_also_when_the_manager_compiles_before_modeld_starts():
  im.write_request(CHEDDAR)
  compile_ok(CHEDDAR)
  compiled_at(CHEDDAR, 1)
  im.record_runtime_failure(im.select_for_modeld(*CAM))
  compiled_at(CHEDDAR, 2)   # build change, compiled again while parked, before any modeld start saw it stale
  assert im.select_for_modeld(*CAM) is not None
  assert im.read_json(im.runtime_path())["unhealthy_starts"] == 0


def test_applying_again_after_the_recompile_does_not_compile_once_more():
  im.write_request(CHEDDAR)
  compile_ok(CHEDDAR)
  im.record_load_failure(im.select_for_modeld(*CAM))
  im.reset_runtime_block(CHEDDAR)
  assert im.read_json(im.runtime_path())["fallback_reason"] is None
  compile_ok(CHEDDAR)
  im.reset_runtime_block(CHEDDAR)   # applied once more before the next drive
  assert im.artifact_problem(CHEDDAR, *CAM) is None


def test_a_start_that_only_warped_is_pending_but_not_in_use():
  im.write_request(CHEDDAR)
  compile_ok(CHEDDAR)
  selected = im.select_for_modeld(*CAM)
  im.mark_loaded(selected)
  health = im.HealthTracker(selected)
  health.attempt(True)   # a dropped first frame: warp (and a state model's policy) ran, nothing published
  runtime = im.read_json(im.runtime_path())
  assert runtime["pending"] is True and runtime["used"] is False
  health.publish(True)
  assert im.read_json(im.runtime_path())["used"] is True


def test_manager_removes_the_partial_artifact_when_stopped_while_compiling(monkeypatch):
  scarab = im.find("SCARAB")
  im.write_request(scarab, now=1)
  m = manager()

  class SlowProc:
    returncode = None
    def __init__(self, cmd, **kw):
      self.out = Path(cmd[cmd.index("--output") + 1])
      self.out.write_bytes(b"half")
    def poll(self):
      im.write_request(im.stock_model(), now=2)   # the user picks another model while it compiles
      return None
    def kill(self):
      pass
    def wait(self, timeout=None):
      return 0
  monkeypatch.setattr(imm.subprocess, "Popen", SlowProc)
  monkeypatch.setattr(imm, "compile_core_available", lambda: False)
  monkeypatch.setattr(imm, "read_metadata", lambda path: state_metadata())
  monkeypatch.setattr(imm.time, "sleep", lambda s: None)
  im.model_dir(scarab).mkdir(parents=True)
  m.working = imm._request_key()   # the request it started for
  with pytest.raises(imm.Superseded):
    m.compile(scarab, 1, im.onnx_path(scarab), "stamp-1")
  assert not im.pkl_path(scarab).with_name(im.pkl_path(scarab).name + ".tmp").exists()


def test_a_new_artifact_after_a_build_change_gets_a_fresh_try():
  im.write_request(CHEDDAR)
  compile_ok(CHEDDAR)
  compiled_at(CHEDDAR, 1)
  im.record_runtime_failure(im.select_for_modeld(*CAM))
  compile_ok(CHEDDAR, stamp="stamp-0")   # the blocked artifact, now from an older build
  compiled_at(CHEDDAR, 1)
  assert im.select_for_modeld(*CAM) is None and im.read_json(im.runtime_path())["fallback_reason"] == "runtime_failed"
  compile_ok(CHEDDAR)   # compiled again for this build
  compiled_at(CHEDDAR, 2)
  assert im.select_for_modeld(*CAM) is not None


def test_applying_a_model_again_after_a_load_failure_compiles_it_again():
  im.write_request(CHEDDAR)
  compile_ok(CHEDDAR)
  im.record_load_failure(im.select_for_modeld(*CAM))
  im.write_request(CHEDDAR)
  im.reset_runtime_block(CHEDDAR)
  assert im.artifact_problem(CHEDDAR, *CAM) == "not_compiled"   # the manager compiles it again
  compile_ok(CHEDDAR)
  assert im.select_for_modeld(*CAM) is not None


def test_a_crash_block_is_retried_without_compiling_again():
  im.write_request(CHEDDAR)
  compile_ok(CHEDDAR)
  im.record_runtime_failure(im.select_for_modeld(*CAM))
  im.reset_runtime_block(CHEDDAR)
  assert im.artifact_problem(CHEDDAR, *CAM) is None and im.select_for_modeld(*CAM) is not None


def test_manager_drops_a_model_the_user_replaced_while_it_was_prepared(monkeypatch):
  scarab = im.find("SCARAB")
  im.write_request(scarab, now=1)
  m = manager()
  calls = []
  def download(model, token):
    calls.append(("download", model.id))
    im.write_request(im.stock_model(), now=2)   # the user went back to the stock model meanwhile
    m.check_continue()                          # as the download progress callback does
    return im.onnx_path(model)
  monkeypatch.setattr(m, "download", download)
  monkeypatch.setattr(m, "validate", lambda *a: calls.append("validate"))
  monkeypatch.setattr(m, "compile", lambda *a: calls.append("compile"))
  m.step()
  assert calls == [("download", "SCARAB")] and m.working is None
  m.step()
  assert im.read_json(im.status_path())["phase"] == "stock"


@pytest.mark.parametrize("params", [None, type("Broken", (), {"get_bool": lambda self, key: 1 / 0})(),
                                    type("NoKeys", (), {"get_bool": lambda self, key: False})()])
def test_manager_treats_an_unknown_ignition_as_on(params):
  im.write_request(CHEDDAR)
  m = imm.Manager(params, cameras=[CAM])
  assert m.onroad() is True
  with pytest.raises(imm.StepError):
    m.check_continue()


def _model_state_class():
  """modeld.ModelState as written, without modeld's native imports; pickle/files are faked by the caller."""
  import ast
  import numpy as np
  from tinygrad.tensor import Tensor
  from openpilot.selfdrive.modeld import compile_modeld_state
  from openpilot.selfdrive.modeld.compile_modeld import make_input_queues, WARP_INPUTS, POLICY_INPUTS
  from openpilot.selfdrive.modeld.constants import ModelConstants
  from openpilot.selfdrive.modeld.parse_model_outputs import Parser
  from openpilot.system.camerad.cameras.nv12_info import get_nv12_info
  tree = ast.parse((Path(im.__file__).parent / "modeld.py").read_text())
  cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ModelState")
  scope = {"np": np, "Tensor": Tensor, "compile_modeld_state": compile_modeld_state, "make_input_queues": make_input_queues,
           "WARP_INPUTS": WARP_INPUTS, "POLICY_INPUTS": POLICY_INPUTS, "ModelConstants": ModelConstants, "Parser": Parser,
           "get_nv12_info": get_nv12_info, "SEND_RAW_PRED": None, "VisionBuf": object, "PROCESS_NAME": "modeld",
           "modeld_pkl_path": lambda usbgpu: "unused", "read_file_chunked": lambda path: b"",
           "get_tg_input_devices": lambda name, usbgpu: {"WARP_DEV": "CPU", "QUEUE_DEV": "CPU"}}
  exec(compile(ast.Module(body=[cls], type_ignores=[]), "<modeld.ModelState>", "exec"), scope)
  return scope


@pytest.mark.parametrize("state_model", [True, False])
def test_after_dropped_frames_a_state_model_still_runs_its_policy_but_publishes_nothing(state_model):
  import numpy as np
  from tinygrad.tensor import Tensor
  scope = _model_state_class()
  meta = state_metadata() if state_model else stock_metadata()
  calls = []
  def warp(**kw):
    calls.append("warp")
    if state_model:
      return Tensor(np.zeros((2, 6, 128, 256), np.uint8))
    return Tensor(np.zeros((1, 12, 128, 256), np.uint8)), Tensor(np.zeros((1, 12, 128, 256), np.uint8))
  def policy(**kw):
    calls.append("policy")
    return (Tensor(np.zeros((1, meta["output_shapes"]["outputs"][1]), np.float32)),)
  jits = {"metadata": meta, "run_policy": policy, CAM: warp}
  if state_model:
    jits["state_dtypes"] = {"state_img_q": "|u1", "state_desire_q": "<f4", "state_feat_q": "<f4"}
  scope["pickle"] = type("P", (), {"loads": staticmethod(lambda data: jits)})
  ms = scope["ModelState"](*CAM, False, pkl_path="x.pkl", check_finite=True)
  assert ms.state_model is state_model
  buf = type("Buf", (), {"data": np.zeros(ms.frame_buf_params["img"][3], np.uint8)})()
  inputs = {"desire_pulse": np.zeros(8, np.float32), "traffic_convention": np.array([1., 0.], np.float32),
            "action_t": np.zeros(2, np.float32)}
  assert ms.run({"img": buf, "big_img": buf}, {"img": np.eye(3), "big_img": np.eye(3)}, inputs, True) is None
  # the stock warp pushed the frame into its image queue; a state model's history moves only in its policy
  assert calls == (["warp", "policy"] if state_model else ["warp"])


# --- in P with the ignition on (system/manager/parked_model.py) ---------------------------------------------------------
class Parked:
  """The manager's side: the state it publishes, stopping the driving models as soon as the job asks for it."""
  def __init__(self, monkeypatch, tmp_path, token, stops=True):
    self.parked, self.token, self.stops, self.holds, self.now = True, token, stops, [], 1000.0
    self.stopped = False   # offroad: the models are gone
    monkeypatch.setattr(imm.parked_model, "_path", lambda name: str(tmp_path / name))
    monkeypatch.setattr(imm.time, "monotonic", lambda: self.now)
    monkeypatch.setattr(imm.time, "sleep", self.sleep)
    monkeypatch.setattr(imm, "available_mb", lambda: 2000.0)
    hold, release = imm.parked_model.hold_models, imm.parked_model.release_models
    monkeypatch.setattr(imm.parked_model, "hold_models", lambda token: (self.holds.append(token), hold(token)))
    monkeypatch.setattr(imm.parked_model, "release_models", lambda: (self.holds.append(None), release()))

  def sleep(self, seconds):
    self.now += seconds

  def held(self):
    return bool(self.holds) and self.holds[-1] is not None

  def __call__(self):
    held = self.held() and self.stops
    return {"parked": self.parked, "token": self.token, "held": held, "stopped": held or self.stopped}


class DriveParams(dict):
  def get_bool(self, key):
    return {"IsOnroad": True, **self}.get(key, False)


@pytest.fixture
def in_p(monkeypatch, tmp_path):
  token = im.write_request(CHEDDAR)["token"]
  parked = Parked(monkeypatch, tmp_path, token)
  params = DriveParams()
  m = imm.Manager(params, cameras=[CAM], parked=parked)
  m.calls = []
  monkeypatch.setattr(m, "download", lambda model, token: m.calls.append(("download", parked.held())) or im.onnx_path(model))
  monkeypatch.setattr(m, "validate", lambda *a: m.calls.append(("validate", parked.held())))
  monkeypatch.setattr(m, "compile", lambda model, *a: (m.calls.append(("compile", parked.held())), compile_ok(model)))
  return m, parked, params, token


def finished(token):
  return imm.parked_model._read(imm.parked_model.DONE_NAME).get("token") == token


def status():
  value = im.read_json(im.status_path())
  return value.get("phase"), value.get("error_code")


def test_in_p_the_driving_model_stops_only_for_the_compile_and_then_starts_again(in_p):
  m, parked, _, token = in_p
  m.step()
  assert m.calls == [("download", False), ("validate", False), ("compile", True)]
  assert status() == ("ready", None) and not parked.held() and m.holding is None and finished(token)


def test_leaving_p_before_the_compile_stops_the_job_and_keeps_the_request_unfinished(in_p, monkeypatch):
  m, parked, _, token = in_p
  monkeypatch.setattr(m, "validate", lambda *a: setattr(parked, "parked", False))
  m.step()
  assert m.calls == [("download", False)] and parked.holds == [] and status() == ("error", "waiting_offroad") and not finished(token)


@pytest.mark.parametrize("change", ["leave_p", "models_back", "low_memory", "killed"])
def test_a_compile_in_p_ends_with_the_reason_it_was_stopped_for(in_p, monkeypatch, change):
  m, parked, _, token = in_p
  monkeypatch.delattr(m, "compile")
  monkeypatch.setattr(imm, "read_metadata", lambda path: stock_metadata())
  im.model_dir(CHEDDAR).mkdir(parents=True)
  def on_poll(child):
    if child.polls == 995:
      if change == "leave_p":
        parked.parked = False
      elif change == "models_back":
        parked.stops = False
      elif change == "low_memory":
        monkeypatch.setattr(imm, "available_mb", lambda: imm.PARKED_MIN_AVAILABLE_MB - 1)
      else:
        child.killed = True      # by the kernel
  child = FakeChild(on_poll=on_poll)
  monkeypatch.setattr(imm.subprocess, "Popen", lambda *a, **k: child)
  m.step()
  code = {"leave_p": "waiting_offroad", "models_back": "busy", "low_memory": "memory", "killed": "memory"}[change]
  assert status() == ("error", code) and child.killed and not parked.held() and not im.pkl_path(CHEDDAR).exists()
  assert finished(token) == (change != "leave_p")


def test_turning_the_ignition_off_during_the_compile_lets_it_go_on(in_p, monkeypatch):
  m, parked, params, _ = in_p
  def compile_model(model, *a):
    parked.parked, params["IsOnroad"], params["IsOffroad"] = False, False, True   # the comma has its own power
    m.check_continue()
    compile_ok(model)
  monkeypatch.setattr(m, "compile", compile_model)
  m.step()
  assert status() == ("ready", None)


def test_turning_the_ignition_off_while_the_models_stop_still_waits_until_they_are_gone(in_p):
  m, parked, params, _ = in_p
  parked.stops = False
  sleep, compiled_at = parked.sleep, []
  def ignition_off(seconds):
    sleep(seconds)
    parked.parked, params["IsOnroad"], params["IsOffroad"] = False, False, True
    parked.stopped = parked.now >= 1003.0    # modeld closes its GPU for 3 s
  imm.time.sleep = ignition_off              # the fixture's monkeypatch restores it
  compile_model = m.compile
  m.compile = lambda *a: (compiled_at.append(parked.now), compile_model(*a))
  m.step()
  assert status() == ("ready", None) and compiled_at[0] >= 1003.0


def test_the_ignition_off_before_the_models_were_asked_to_stop_waits_for_them_too(in_p, monkeypatch):
  m, parked, params, _ = in_p
  sleep, compiled_at, compile_model = parked.sleep, [], m.compile
  def ignition_off(*a):                      # as the download is being checked
    parked.parked, params["IsOnroad"], params["IsOffroad"] = False, False, True
  def closing(seconds):
    sleep(seconds)
    parked.stopped = parked.now >= 1003.0
  monkeypatch.setattr(m, "validate", ignition_off)
  imm.time.sleep = closing
  m.compile = lambda *a: (compiled_at.append(parked.now), compile_model(*a))
  m.step()
  assert status() == ("ready", None) and compiled_at[0] >= 1003.0 and parked.holds == []


def test_a_selection_that_is_not_the_request_yet_is_left_alone(in_p):
  m, parked, _, token = in_p
  parked.token = token + 1                   # opened, but its selection is not saved (yet)
  m.step()
  assert m.calls == [] and status() == (None, None) and not finished(token) and not finished(token + 1)


def test_an_egpu_start_that_loads_the_ready_model_by_itself_is_not_stopped(in_p):
  m, parked, params, token = in_p
  compile_ok(CHEDDAR)
  params["UsbGpuLoading"] = True
  sleep = parked.sleep
  def loaded(seconds):
    sleep(seconds)
    im.mark_loaded(im.select_for_modeld(*CAM))
    params.update(UsbGpuLoading=False, UsbGpuActive=True)
  imm.time.sleep = loaded
  m.step()
  assert parked.holds.count(token) == 0 and status() == ("ready", None) and finished(token)


def test_the_models_that_do_not_stop_or_too_little_memory_leave_everything_as_it_was(in_p, monkeypatch):
  m, parked, _, token = in_p
  parked.stops = False
  m.step()
  assert status() == ("error", "busy") and not parked.held() and ("compile", True) not in m.calls and finished(token)
  parked.stops, parked.token = True, im.write_request(CHEDDAR, now=5)["token"]
  monkeypatch.setattr(imm, "available_mb", lambda: imm.PARKED_COMPILE_START_MB - 1)
  m.step()
  assert status() == ("error", "memory") and not parked.held() and ("compile", True) not in m.calls and finished(parked.token)


def test_a_network_error_in_p_keeps_the_request_for_the_next_try(in_p, monkeypatch):
  m, parked, _, token = in_p
  def no_network(*a):
    raise imm.StepError("network", "timed out")
  download = m.download
  monkeypatch.setattr(m, "download", no_network)
  m.step()
  assert status() == ("error", "network") and not finished(token)
  monkeypatch.setattr(m, "download", download)
  m.step()
  assert m.calls == []                       # not before the retry time
  parked.now += imm.NETWORK_RETRY_SECONDS
  m.step()
  assert status() == ("ready", None) and finished(token)


def test_an_egpu_that_is_still_loading_is_not_interrupted(in_p):
  m, parked, params, _ = in_p
  params["UsbGpuLoading"] = True
  held_while_loading = []
  sleep = parked.sleep
  def loading(seconds):
    sleep(seconds)
    held_while_loading.append(parked.held())
    if len(held_while_loading) == 20:
      params["UsbGpuLoading"] = False
  imm.time.sleep = loading                   # the fixture's monkeypatch restores it
  m.step()
  assert not any(held_while_loading[:20]) and status() == ("ready", None)


@pytest.mark.parametrize("model_id", ["CHEDDAR", im.STOCK_ID])
def test_a_ready_model_is_switched_to_in_p_with_one_restart(in_p, model_id):
  m, parked, params, _ = in_p
  model = im.find(model_id)
  compile_ok(CHEDDAR)
  im.write_request(im.stock_model() if not model.stock else CHEDDAR, now=1)
  im.select_for_modeld(*CAM)                 # what runs now
  parked.token = im.write_request(model, now=2)["token"]
  params["UsbGpuActive"] = True              # an eGPU drives: the internal model is only its standby
  m._step()
  assert parked.holds == []
  params["UsbGpuActive"] = False
  m.step()
  assert m.calls == [] and set(parked.holds) == {parked.token, None} and not parked.held() and finished(parked.token)
  im.select_for_modeld(*CAM)                 # modeld started again
  parked.holds.clear()
  parked.token = im.write_request(model, now=3)["token"]
  m.step()
  assert parked.holds == [] and finished(parked.token)   # it runs already


def test_selecting_another_model_during_the_compile_lets_the_driving_models_start(in_p, monkeypatch):
  m, parked, _, token = in_p
  def compile_model(*a):
    im.write_request(im.find("SCARAB"), now=9)
    m.check_continue()
    pytest.fail("the compile of the old selection went on")
  monkeypatch.setattr(m, "compile", compile_model)
  m.step()
  assert not parked.held() and m.working is None and not finished(token)


@pytest.mark.parametrize("driver_view", [False, True])   # dmonitoringmodeld runs offroad for the driver camera view
def test_offroad_nothing_asks_for_the_driving_models(monkeypatch, tmp_path, driver_view):
  im.write_request(CHEDDAR)
  m = manager()
  parked = Parked(monkeypatch, tmp_path, None)
  parked.parked, parked.stopped = False, not driver_view
  m.parked = parked
  monkeypatch.setattr(m, "download", lambda model, token: im.onnx_path(model))
  monkeypatch.setattr(m, "validate", lambda *a: None)
  monkeypatch.setattr(m, "compile", lambda model, *a: compile_ok(model))
  m.step()
  assert status() == ("ready", None) and parked.holds == []


def test_the_compiler_ends_with_its_parent_and_without_preexec_fn(monkeypatch):
  import ast
  from openpilot.selfdrive.modeld import compile_internal as ci
  assert ci.PARENT_ENV == im.COMPILE_PARENT_ENV
  tree = ast.parse(Path(imm.__file__).read_text())
  popen = next(n for n in ast.walk(tree) if isinstance(n, ast.Call) and ast.unparse(n.func) == "subprocess.Popen")
  assert "preexec_fn" not in {k.arg for k in popen.keywords}   # Popen would fork
  monkeypatch.delenv(ci.PARENT_ENV, raising=False)
  ci.bind_to_parent()                                          # the build runs it without a parent to follow
  monkeypatch.setenv(ci.PARENT_ENV, str(os.getppid()))
  monkeypatch.setattr("builtins.open", lambda *a, **k: (_ for _ in ()).throw(OSError()))
  ci.bind_to_parent()
  monkeypatch.setenv(ci.PARENT_ENV, "1234567")
  with pytest.raises(SystemExit):
    ci.bind_to_parent()


def test_a_switch_that_did_not_happen_says_why(in_p):
  m, parked, _, token = in_p
  compile_ok(CHEDDAR)
  parked.stops = False
  m.step()
  assert status() == ("error", "busy") and finished(token) and not parked.held()


def test_little_memory_does_not_stop_a_switch_that_compiles_nothing(in_p, monkeypatch):
  m, parked, _, token = in_p
  compile_ok(CHEDDAR)
  monkeypatch.setattr(imm, "available_mb", lambda: 100.0)
  m.step()
  assert token in parked.holds and status() == ("ready", None)


# --- the model used until now, while another one is prepared --------------------------------------------------------------
SCARAB = im.find("SCARAB")


def test_until_the_new_model_is_compiled_modeld_keeps_the_one_used_before():
  im.write_request(CHEDDAR, now=1)
  compile_ok(CHEDDAR)
  assert im.select_for_modeld(*CAM).model is CHEDDAR
  im.write_request(SCARAB, now=2, in_drive=True)
  im.write_request(SCARAB, now=3, in_drive=True)   # applied again after leaving P
  assert im.select_for_modeld(*CAM).model is CHEDDAR
  runtime = im.read_json(im.runtime_path())
  assert runtime["active_id"] == "CHEDDAR" and runtime["sha256"] == CHEDDAR.sha256 and im.running_differs(SCARAB)
  compile_ok(SCARAB)
  assert im.select_for_modeld(*CAM).model is SCARAB


def test_a_model_that_failed_does_not_come_back_through_another_selection():
  im.write_request(CHEDDAR, now=1)
  compile_ok(CHEDDAR)
  im.record_runtime_failure(im.select_for_modeld(*CAM))
  im.write_request(SCARAB, now=2, in_drive=True)
  assert im.select_for_modeld(*CAM) is None          # stock ran when it was applied, so stock it stays
  compile_ok(SCARAB)
  im.record_load_failure(im.select_for_modeld(*CAM))
  im.reset_runtime_block(SCARAB)
  im.write_request(SCARAB, now=3, in_drive=True)     # tried again; the failure of the first is no longer on record
  im.compiled_path(SCARAB).unlink(missing_ok=True)
  assert im.select_for_modeld(*CAM) is None and im.read_json(im.runtime_path())["active_id"] == im.STOCK_ID


def test_the_model_that_ran_is_kept_only_for_a_selection_in_a_drive_and_while_it_is_usable():
  im.write_request(CHEDDAR, now=1)
  compile_ok(CHEDDAR)
  assert im.select_for_modeld(*CAM).model is CHEDDAR
  im.write_request(SCARAB, now=2)                    # offroad, as before: the next start uses stock until it is ready
  assert "previous" not in im.read_json(im.request_path()) and im.select_for_modeld(*CAM) is None
  im.write_request(CHEDDAR, now=3)
  assert im.select_for_modeld(*CAM).model is CHEDDAR
  im.write_request(SCARAB, now=4, in_drive=True)
  im.compiled_path(CHEDDAR).unlink()
  assert im.select_for_modeld(*CAM) is None and im.read_json(im.runtime_path())["fallback_reason"] == "not_compiled"


def test_a_model_for_another_camera_does_not_bring_the_one_before_back():
  im.write_request(CHEDDAR, now=1)
  compile_ok(CHEDDAR)
  im.select_for_modeld(*CAM)
  im.write_request(SCARAB, now=2, in_drive=True)
  assert im.read_json(im.request_path())["previous"] == "CHEDDAR"
  compile_ok(SCARAB, cameras=((1928, 1208),))
  assert im.select_for_modeld(*CAM) is None and im.read_json(im.runtime_path())["fallback_reason"] == "camera"
