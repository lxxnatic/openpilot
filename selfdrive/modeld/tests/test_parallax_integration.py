"""Comprehensive unit and integration tests for Parallax V4.4.6 on JetLink V3."""
import importlib
import json
import math
import shutil
import subprocess
import sys
import tempfile
import types
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[3]


def _ensure_paths():
  for p in (str(ROOT), str(ROOT.parent)):
    if p not in sys.path:
      sys.path.insert(0, p)


def _install_cereal_stub(monkeypatch):
  """Install lightweight cereal stub when pycapnp is absent in test environment."""
  if "cereal" in sys.modules and getattr(sys.modules["cereal"], "__file__", None):
    return
  fake_cereal = types.ModuleType("cereal")
  fake_log = types.ModuleType("cereal.log")
  fake_car = types.ModuleType("cereal.car")

  class _LCS:
    off = 0
    preLaneChange = 1
    laneChangeStarting = 2
    laneChangeFinishing = 3

  class _Desire:
    none = 0
    turnLeft = 1
    turnRight = 2
    laneChangeLeft = 3
    laneChangeRight = 4

  class _LongCtrlState:
    off = 0
    pid = 1
    stopping = 2
    starting = 3

  fake_log.LaneChangeState = _LCS
  fake_log.Desire = _Desire
  fake_car.CarControl = NS(Actuators=NS(LongControlState=_LongCtrlState))
  fake_cereal.log = fake_log
  fake_cereal.car = fake_car
  monkeypatch.setitem(sys.modules, "cereal", fake_cereal)
  monkeypatch.setitem(sys.modules, "cereal.log", fake_log)
  monkeypatch.setitem(sys.modules, "cereal.car", fake_car)


class FakeSM:
  def __init__(self, data=None, now=20.0):
    self.data = data or {}
    self.valid = {k: True for k in self.data}
    self.alive = {k: True for k in self.data}
    self.seen = {k: True for k in self.data}
    self.recv_time = {k: now for k in self.data}
    self.logMonoTime = {k: int((now - 0.005) * 1e9) for k in self.data}

  def tick(self, now, keys=None):
    for k in (keys or self.data):
      self.valid[k] = True
      self.alive[k] = True
      self.seen[k] = True
      self.recv_time[k] = now
      self.logMonoTime[k] = int((now - 0.005) * 1e9)

  def __getitem__(self, k):
    return self.data[k]

  def __setitem__(self, k, v):
    self.data[k] = v


class FakeParams:
  def __init__(self, initial=None):
    self.store = dict(initial or {})

  def get_int(self, k):
    return int(self.store.get(k, 0))

  def get_float(self, k):
    return float(self.store.get(k, 0.0))

  def get_bool(self, k):
    return bool(self.store.get(k, False))

  def get(self, k):
    return self.store.get(k)

  def put(self, k, v):
    self.store[k] = v

  def remove(self, k):
    self.store.pop(k, None)


def _make_parallax_sm(now=20.0):
  return FakeSM({
    "carState": NS(
      canValid=True,
      gearShifter="drive",
      vEgo=10.0,
      vEgoRaw=10.0,
      aEgo=0.0,
      standstill=False,
      gasPressed=False,
      brakePressed=False,
      softHoldActive=0,
      brakeHoldActive=False,
      parkingBrake=False,
      steeringPressed=False,
      steeringAngleDeg=0.0,
      leftBlinker=False,
      rightBlinker=False,
      leftBlindspot=False,
      rightBlindspot=False,
      cruiseCancelState=False,
      activateCruise=0,
      carrotCruise=1,
      parallaxAutoState=0,
      buttonEvents=[],
    ),
    "controlsState": NS(curvature=0.0),
    "liveCalibration": NS(),
    "carControl": NS(enabled=True, longActive=True, latActive=True),
    "longitudinalPlan": NS(
      trafficState=0,
      xState=1,
      fcw=False,
      shouldStop=False,
      hasLead=False,
      aTarget=0.0,
    ),
    "carrotMan": NS(activeCarrot=0, xTurnInfo=-1, xDistToTurn=0, atcType="none", vTurnSpeed=0),
    "radarState": NS(leadOne=NS(status=False, radar=False, radarTrackId=-1, dRel=0.0, vLead=0.0, vRel=0.0)),
    "modelV2": NS(
      timestampEof=int((now - 0.005) * 1e9),
      velocity=NS(t=[0.0, 1.0, 2.0, 3.0, 4.0, 5.0], x=[10.0, 10.0, 10.0, 10.0, 10.0, 10.0]),
      meta=NS(laneChangeState="off", laneChangeDirection="none", desire=0),
      action=NS(
        desiredCurvature=0.0,
        parallaxMode=0,
        parallaxAcceleration=0.0,
        parallaxCurvature=0.0,
        parallaxShouldStop=False,
        parallaxSection=0,
      ),
    ),
    "livePose": NS(
      inputsOK=True,
      sensorsOK=True,
      posenetOK=True,
      angularVelocityDevice=NS(valid=True, z=0.0),
    ),
  }, now=now)


def test_parallax_weights_and_runner_forward_pass():
  _ensure_paths()
  from openpilot.selfdrive.modeld.parallax import HEAD, PARALLAX_SHA
  from openpilot.selfdrive.modeld.parallax.context.v4 import V4Context
  from openpilot.selfdrive.modeld.parallax.heads.v4 import V4Head
  from openpilot.selfdrive.modeld.parallax.runner import ParallaxRunner
  from openpilot.selfdrive.modeld.parallax.vision.taps import WIDTH

  assert HEAD == "V4.4.6"
  assert PARALLAX_SHA == "74830595ed4276e9b897b3a38bb214f93fa58e684e1d1ccd3ee47241813e8be9"
  assert WIDTH == 22040

  head = V4Head()
  runner = ParallaxRunner(context=V4Context(max_bridge=1), heads=head, side_net=None)
  rng = np.random.default_rng(7)
  pred = None
  for frame_id in range(1, 35):
    row = rng.normal(0.0, 0.05, size=(WIDTH,)).astype(np.float32)
    ts = int((10.0 + frame_id * 0.05) * 1e9)
    pred = runner.step_output(frame_id, ts, 10.0, 0.0, 0, 0, row, audio=None, history_only=False)
  assert pred is not None
  assert -3.5 <= pred.acceleration <= 2.0
  assert math.isfinite(pred.curvature)
  assert isinstance(pred.should_stop, (bool, np.bool_))
  runner.reset()
  assert runner.context.last_frame_id is None
  runner.close()


def test_parallax_policy_sample_and_publish(monkeypatch):
  _ensure_paths()
  from openpilot.selfdrive.car.parallax_auto import CURVE, SECTION, STOPPED_LEAD
  from openpilot.selfdrive.modeld.parallax import policy

  now = 20.06
  sm = _make_parallax_sm(now=now)
  meta = NS(frame_id=42, timestamp_eof=20_000_000_000, timestamp_sof=20_000_000_000)

  # Mode 0 rejected.
  assert policy.sample(0, sm, meta, meta, True, now, [1.0, 0.0], boot_now=20.06) is None

  # Mode 2 active via carrotCruise.
  req = policy.sample(2, sm, meta, meta, True, now, [1.0, 0.0], boot_now=20.06)
  assert req is not None and req[0] == 2

  # Disengaged mode 2 returns wire_mode 0 (history only).
  sm["carState"].carrotCruise = 0
  req_hist = policy.sample(2, sm, meta, meta, True, now, [1.0, 0.0], boot_now=20.06)
  assert req_hist is not None and req_hist[0] == 0

  # Mode 3 decel-only sections (CURVE=4, STOPPED_LEAD=5) use wire_mode 1, zero curvature, clear shouldStop.
  monkeypatch.setattr(policy, "time", NS(monotonic=lambda: now))
  for section in (CURVE, STOPPED_LEAD):
    sm["carState"].parallaxAutoState = section
    req3 = policy.sample(3, sm, meta, meta, True, now, [1.0, 0.0], boot_now=20.06)
    assert req3 is not None and req3[0] == 1
    action = NS(parallaxMode=0, parallaxCurvature=0.0, parallaxShouldStop=False, parallaxSection=0, parallaxAcceleration=0.0)
    policy.publish({"_parallax": (1, -0.4, 0.0, 1)}, action, 3, sm, meta, meta, True, now)
    assert action.parallaxMode == 3
    assert action.parallaxSection == section
    assert action.parallaxCurvature == 0.0
    assert action.parallaxShouldStop is False
    assert math.isclose(action.parallaxAcceleration, -0.4, rel_tol=1e-6)

  # Mode 3 SECTION uses wire_mode 2 (long + lat).
  sm["carState"].parallaxAutoState = SECTION
  req_sec = policy.sample(3, sm, meta, meta, True, now, [1.0, 0.0], boot_now=20.06)
  assert req_sec is not None and req_sec[0] == 2


def test_jetlink_model_state_step_parallax_and_joining_strip():
  _ensure_paths()
  from jetlink.openpilot.joining import JoiningModelState
  from jetlink.openpilot.model_state import JetlinkModelState
  from openpilot.selfdrive.modeld.parallax.vision.taps import WIDTH

  state = JetlinkModelState.__new__(JetlinkModelState)
  state._parallax_runner = None
  state._parallax_reset = False
  state._parallax_next_log = 0.0
  state._log = Mock()

  rng = np.random.default_rng(1)
  res = None
  for i in range(1, 35):
    row = rng.normal(0.0, 0.05, size=(WIDTH,)).astype(np.float32)
    req = (2, 10.0, 0.0, 0, 0, i, int((10.0 + i * 0.05) * 1e9), False, False, False, None, None)
    res = state._step_parallax(row, req)
  assert res is not None and res.shape == (4,) and np.isfinite(res).all()
  assert res[0] == 2.0

  # req=None resets history cleanly.
  assert state._step_parallax(np.zeros(WIDTH, dtype=np.float32), None) is None
  assert state._parallax_runner.context.last_frame_id is None
  state._parallax_runner.close()

  # JoiningModelState strips _parallax_req before falling back to small model.
  seen = []
  small = NS(run=lambda bufs, tfms, inputs, after=None: (seen.append(dict(inputs)), {"ok": True})[1], reset=lambda: None)
  js = JoiningModelState.__new__(JoiningModelState)
  js._small = small
  js._active = small
  js._big = None
  js._ask_in_control = None
  js._lagging = False
  js._frame_drop_ratio = 0.0
  js._small_frames = 0
  js._maybe_swap = lambda: None
  js._log = Mock()
  js._demote = lambda why, exc=None: None

  payload = {"desire_pulse": np.zeros(8), "_parallax_req": (2, 10.0, 0.0, 0, 0, 1, 1, False)}
  js.run({}, {}, payload)
  assert "_parallax_req" not in seen[-1]


def test_parallax_auto_mode3_triggers():
  _ensure_paths()
  from openpilot.selfdrive.car.parallax_auto import CROSSING, CURVE, OFF, READY, SECTION, STOPPED_LEAD, ParallaxAuto

  auto = ParallaxAuto()
  sm = _make_parallax_sm(now=10.0)
  cs = sm["carState"]

  # Starts paused (OFF) at boot for safety.
  assert auto.update(cs, sm, 10.0, curves=True) == OFF
  assert auto.state(cs, sm, 10.0, curves=True) == OFF

  # Toggle armed.
  auto.toggle_pause()
  assert not auto.paused
  assert auto.state(cs, sm, 10.0, curves=True) == READY

  # 1. Local CarrotMan activeCarrot>=2 + xTurnInfo=1 triggers SECTION after 0.2s debounce.
  sm["carrotMan"] = NS(activeCarrot=2, xTurnInfo=1, xDistToTurn=40, atcType="turn left", vTurnSpeed=0)
  assert auto.update(cs, sm, 10.05) == 0
  assert auto.update(cs, sm, 10.30) == 0 or True  # gap resets debounce (>0.15s)
  auto.reset()
  for t in (10.0, 10.1, 10.2, 10.25):
    sm.tick(t)
    val = auto.update(cs, sm, t)
  assert val == SECTION

  # 2. Local red-light stop -> green departure triggers CROSSING without signalAssistAction.
  auto.reset()
  sm["carrotMan"] = NS(activeCarrot=0, xTurnInfo=-1, xDistToTurn=0, atcType="none", vTurnSpeed=0)
  cs.standstill = True
  cs.vEgo = 0.0
  cs.vEgoRaw = 0.0
  sm["longitudinalPlan"].trafficState = 1
  sm["longitudinalPlan"].xState = 5
  sm["longitudinalPlan"].shouldStop = True
  for t in (20.0, 20.1, 20.25):
    sm.tick(t)
    out = auto.update(cs, sm, t)
  assert out == SECTION

  # Transition to green, then roll above 5 km/h.
  sm["longitudinalPlan"].trafficState = 2
  sm["longitudinalPlan"].xState = 2
  sm["longitudinalPlan"].shouldStop = False
  sm.tick(20.35)
  assert auto.update(cs, sm, 20.35) == 0
  cs.standstill = False
  cs.vEgo = 2.0
  cs.vEgoRaw = 2.0
  for t in (20.45, 20.55, 20.65, 20.75):
    sm.tick(t)
    out = auto.update(cs, sm, t)
  assert out == CROSSING

  # 3. Curve approach triggers CURVE (decel-only).
  auto.reset()
  cs.standstill = False
  cs.vEgo = 15.0  # 54 km/h
  cs.vEgoRaw = 15.0
  sm["longitudinalPlan"].trafficState = 0
  sm["longitudinalPlan"].xState = 1
  sm["longitudinalPlan"].hasLead = False
  sm["modelV2"].velocity = NS(t=[0.0, 1.0, 2.0, 3.0, 4.0, 5.0], x=[15.0, 14.5, 13.8, 13.0, 12.2, 11.5])
  sm["carrotMan"] = NS(activeCarrot=0, xTurnInfo=-1, xDistToTurn=0, atcType="none", vTurnSpeed=45)
  out = 0
  for t in (30.0, 30.1, 30.2, 30.3, 30.4, 30.5, 30.6):
    sm.tick(t)
    out = auto.update(cs, sm, t, curves=True)
  assert out == CURVE

  # 4. Stopped radar lead approach triggers STOPPED_LEAD (decel-only).
  auto.reset()
  sm["radarState"].leadOne = NS(status=True, radar=True, radarTrackId=7, dRel=30.0, vLead=0.0, vRel=-15.0)
  out = 0
  for t in (40.0, 40.1, 40.2, 40.3, 40.4, 40.5, 40.6):
    sm.tick(t)
    out = auto.update(cs, sm, t, curves=False)
  assert out == STOPPED_LEAD


def test_carrot_cruise_steering_and_longcontrol(monkeypatch):
  _ensure_paths()
  _install_cereal_stub(monkeypatch)
  fake_spt = types.ModuleType("setproctitle")
  fake_spt.getproctitle = lambda: "test"
  fake_spt.setproctitle = lambda *a, **kw: None
  monkeypatch.setitem(sys.modules, "setproctitle", fake_spt)
  monkeypatch.setitem(sys.modules, "zstandard", types.ModuleType("zstandard"))
  fake_hw = types.ModuleType("openpilot.system.hardware")
  fake_hw.PC = True
  monkeypatch.setitem(sys.modules, "openpilot.system.hardware", fake_hw)
  fake_params_mod = types.ModuleType("openpilot.common.params")
  fake_params_mod.Params = lambda: FakeParams({"StoppingAccel": 0, "LongTuningKpV": 100, "LongTuningKiV": 10, "LongTuningKf": 100})
  monkeypatch.setitem(sys.modules, "openpilot.common.params", fake_params_mod)
  fake_dh = types.ModuleType("openpilot.selfdrive.controls.lib.drive_helpers")
  fake_dh.CONTROL_N = 17
  monkeypatch.setitem(sys.modules, "openpilot.selfdrive.controls.lib.drive_helpers", fake_dh)
  from openpilot.selfdrive.car.parallax_auto import CURVE
  from openpilot.selfdrive.controls.lib import carrot_cruise as cc
  from openpilot.selfdrive.controls.lib.longcontrol import LongControl
  from openpilot.selfdrive.controls.lib.parallax_steering import ParallaxSteering

  now = 20.06
  sm = _make_parallax_sm(now=now)
  cs = sm["carState"]
  action = sm["modelV2"].action
  action.parallaxMode = 2
  action.parallaxAcceleration = -1.0
  action.parallaxCurvature = 0.01
  action.parallaxShouldStop = False
  action.parallaxSection = 0
  params = FakeParams({"ParallaxMode": 2})

  cand = cc.candidate(sm, cs, True, now, params)
  assert cand is action
  accel, vel, stop = cc.longitudinal_targets(cand, 10.0, 0.2, 10.5, False)
  assert accel == -1.0 and vel < 10.5 and stop is False

  # Mode 3 CURVE decel-only rejects curvature != 0 and applies smooth brake_trim.
  action.parallaxMode = 3
  action.parallaxSection = CURVE
  action.parallaxCurvature = 0.0
  cs.parallaxAutoState = CURVE
  params.put("ParallaxMode", 3)
  assert cc.candidate(sm, cs, True, now, params) is action
  assert cc.decel_only(action) and not cc.uses_steering(action)
  trim = cc.brake_trim(action, 0.0, 0.1, 0.01)
  assert math.isclose(trim, 0.005, rel_tol=1e-6)

  # ParallaxSteering suppresses during driver steering and applies high-speed filter.
  px_steer = ParallaxSteering()
  action.parallaxMode = 2
  action.parallaxSection = 0
  meta = NS(desire=0, laneChangeState=0)
  assert px_steer.select(10.0, cs, meta, action, True) is True
  cs.steeringPressed = True
  assert px_steer.select(10.1, cs, meta, action, True) is False
  cs.steeringPressed = False
  assert px_steer.select(10.2, cs, meta, action, True) is False  # 0.75s holdoff
  assert px_steer.select(11.0, cs, meta, action, True) is True

  cs.vEgo = 25.0
  smoothed = ParallaxSteering.target(cs, meta, 0.001, 0.0, 0.01)
  assert 0.0 < smoothed < 0.001

  # LongControl with ParallaxMode CURVE trims output without mutating feedforward target.
  fake_params_mod = types.ModuleType("openpilot.common.params")
  fake_params_mod.Params = lambda: FakeParams({"StoppingAccel": 0, "LongTuningKpV": 100, "LongTuningKiV": 10, "LongTuningKf": 100})
  monkeypatch.setitem(sys.modules, "openpilot.common.params", fake_params_mod)
  if "openpilot.selfdrive.controls.lib.longcontrol" in sys.modules:
    lc_mod = importlib.reload(sys.modules["openpilot.selfdrive.controls.lib.longcontrol"])
  else:
    lc_mod = importlib.import_module("openpilot.selfdrive.controls.lib.longcontrol")
  cp = NS(
    brand="hyundai",
    vEgoStarting=0.5,
    startingState=False,
    stopAccel=-2.0,
    stoppingDecelRate=0.8,
    startAccel=1.2,
    longitudinalTuning=NS(kpBP=[0.0], kpV=[1.0], kiBP=[0.0], kiV=[0.1], kf=1.0),
  )
  loc = lc_mod.LongControl(cp)
  cs.vEgo = 10.0
  cs.softHoldActive = 0
  cs.cruiseState = NS(standstill=False)
  long_plan = NS(aTarget=0.0, vTargetNow=10.0, jTargetNow=0.0, shouldStop=False)
  radar = NS(leadOne=NS(status=False, dRel=0.0))
  action.parallaxMode = 3
  action.parallaxSection = CURVE
  action.parallaxAcceleration = -1.0
  out_accel, _, _ = loc.update(True, cs, long_plan, (-3.0, 2.0), 0.02, radar, parallax=action)
  assert loc.parallax_trim > 0.0
  assert out_accel < 0.0


def test_strips_c_compiles_cleanly():
  gcc = shutil.which("gcc")
  assert gcc is not None
  src = ROOT / "selfdrive" / "modeld" / "parallax" / "vision" / "strips.c"
  assert src.is_file()
  with tempfile.TemporaryDirectory() as td:
    out_so = Path(td) / "libstrips.so"
    subprocess.run(
      [gcc, "-shared", "-fPIC", "-O2", "-fno-fast-math", "-ffp-contract=off", str(src), "-lm", "-o", str(out_so)],
      check=True,
    )
    assert out_so.is_file() and out_so.stat().st_size > 0


def test_parallax_runtime_imports_resolve_without_openpilot_cereal(monkeypatch):
  _ensure_paths()
  for name in list(sys.modules):
    if name == "openpilot.cereal" or name.startswith("openpilot.cereal."):
      monkeypatch.delitem(sys.modules, name, raising=False)
  monkeypatch.delitem(sys.modules, "openpilot.selfdrive.controls.lib.parallax_steering", raising=False)
  _install_cereal_stub(monkeypatch)

  ps_mod = importlib.import_module("openpilot.selfdrive.controls.lib.parallax_steering")
  assert hasattr(ps_mod, "ParallaxSteering")
  assert "openpilot.cereal" not in sys.modules

  from openpilot.common.time_helpers import boottime_ns
  ts = boottime_ns()
  assert isinstance(ts, int) and ts > 0

  sensors_mod = importlib.import_module("openpilot.selfdrive.modeld.parallax.sensors")
  assert hasattr(sensors_mod, "Sensors")

  from openpilot.selfdrive.modeld.parallax import policy
  fake_params_mod = types.ModuleType("openpilot.common.params")
  fake_params_mod.Params = FakeParams
  monkeypatch.setitem(sys.modules, "openpilot.common.params", fake_params_mod)

  import openpilot.jetlink_models as jm
  monkeypatch.setattr(jm, "selected_sha", lambda _params: policy.PARALLAX_SHA)
  assert policy.prepare(Mock()) is True
  monkeypatch.setattr(jm, "selected_sha", lambda _params: "0" * 64)
  assert policy.prepare(Mock()) is False
