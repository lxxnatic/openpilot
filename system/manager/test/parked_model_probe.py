"""Run by test_parked_model.py: a model change in P with real processes.

ParkedModel, ensure_running, PythonProcess and internal_model_manager are the production code. Only the device is replaced:
msgq and Params by the stubs below, modeld by a process that records which model it would load and takes 1.5 s to stop, the
download by nothing and the compiler by a script that writes the artifact after a moment.

switch: the car stays in P. leave_p: it shifts to D during the compile. ignition_off: the ignition goes off while modeld is
still stopping, and the comma has its own power. hung_job: internal_model_manager stops responding during the compile.
ignition_cycle: no model change, the ignition goes off and on again while modeld is stopping.
"""
import json
import os
from pathlib import Path
import signal
import sys
import time
from types import SimpleNamespace

SITE = '''
import importlib.machinery, os, sys, types
from pathlib import Path

class Params:
  ROOT = Path(os.environ["PROBE_DIR"]) / "params"
  def __init__(self, *a): self.ROOT.mkdir(parents=True, exist_ok=True)
  def get_bool(self, key, *a):
    try: return (self.ROOT / key).read_text() == "1"
    except OSError: return False
  def put_bool(self, key, value):
    tmp = self.ROOT / f".{key}.{os.getpid()}"
    tmp.write_text("1" if value else "0")
    os.replace(tmp, self.ROOT / key)
  put_bool_nonblocking = put_bool
  def get(self, *a, **k): return None

def stub(name, **attrs):
  module = types.ModuleType(name)
  module.__spec__ = importlib.machinery.ModuleSpec(name, None)
  module.__dict__.update(attrs)
  sys.modules[name] = module

stub("openpilot.common.params_pyx", Params=Params, ParamKeyFlag=object, ParamKeyType=object, UnknownKeyName=KeyError)
stub("cereal.messaging", reset_context=lambda: None)
stub("openpilot.system.sentry", set_tag=lambda *a, **k: None, capture_exception=lambda *a, **k: None, init=lambda *a, **k: None,
     SentryProject=types.SimpleNamespace(SELFDRIVE=0))
'''

COMMON = '''
import os
from pathlib import Path
from openpilot.system.manager import parked_model
DIR = Path(os.environ["PROBE_DIR"])
parked_model._path = lambda name: str(DIR / name)
from openpilot.selfdrive.modeld import internal_model as im
im.MODELS_DIR = DIR / "models"
'''

MODELD = '''
import json, signal, time
from probe_common import DIR, im, parked_model
from openpilot.common.params import Params

def main():
  parked_model.report_history(False)
  reported = False
  running = [True]
  def stop(*_):
    with (DIR / "modeld_stops").open("a") as f: f.write(f"{int(Params().get_bool(parked_model.BLOCK_PARAM))}\\n")
    running[0] = False
  signal.signal(signal.SIGINT, stop)
  selected = im.select_for_modeld(1344, 760)
  if selected is not None: im.mark_loaded(selected)
  with (DIR / "modeld_starts").open("a") as f: f.write(json.dumps([selected.model.id if selected else im.STOCK_ID, time.monotonic()]) + "\\n")
  started = time.monotonic()
  while running[0]:
    time.sleep(0.02)
    if time.monotonic() - started > 0.5 and not reported: reported = parked_model.report_history(True)
  time.sleep(1.5)
  with (DIR / "modeld_ends").open("a") as f: f.write(f"{time.monotonic()}\\n")
'''

JOB = '''
from probe_common import DIR, im, parked_model
from openpilot.selfdrive.modeld import internal_model_manager as imm
imm.POLL_SECONDS = 0.2
imm.camera_resolutions = lambda: [(1344, 760)]
imm.read_metadata = lambda path: {}
im.contract_kind = lambda meta: "state"
imm.MODELD_DIR = DIR
imm.compile_core_available = lambda: False
imm.available_mb = lambda: 2000.0
def download(self, model, token):
  self.status(model, token, "downloading")
  im.model_dir(model).mkdir(parents=True, exist_ok=True)
  return im.onnx_path(model)
imm.Manager.download = download
imm.Manager.validate = lambda self, *a: None
main = imm.main
'''

COMPILER = '''
import os, sys, time
from pathlib import Path
root = Path(__file__).parent
(root / "compiler_started").write_text(str(time.monotonic()))
(root / "compiler_pid").write_text(str(os.getpid()))
parent, until = os.getppid(), time.monotonic() + float((root / "compile_seconds").read_text())
while time.monotonic() < until:
  time.sleep(0.02)
  if os.getppid() != parent:      # what compile_internal.bind_to_parent asks of the kernel, which only Linux does
    (root / "compiler_ended").write_text(str(time.monotonic()))
    sys.exit(1)
Path(sys.argv[sys.argv.index("--output") + 1]).write_bytes(b"compiled model")
'''


def alive(pid: int) -> bool:
  try:
    os.kill(pid, 0)
    return True
  except OSError:
    return False


def main(scenario: str, root: Path) -> dict:
  from cereal import car
  from openpilot.common.params import Params
  from openpilot.system.manager import process
  from openpilot.system.manager.process import ExecProcess, PythonProcess, ensure_running
  import probe_common
  im, pm = probe_common.im, probe_common.parked_model
  im.MODELS_DIR.mkdir()
  (im.MODELS_DIR / ".build_stamp").write_text("stamp")
  (root / "compile_seconds").write_text("2" if scenario in ("switch", "ignition_off") else "60")
  pm.PARKED_HOLD_S = 1.0
  pm.HOLD_STALE_S = 2.0
  process.ONROAD_FORK_WINDOW_S = 0.5

  def only_onroad(started, params, CP):
    return started
  modeld = PythonProcess("modeld", "probe_modeld", only_onroad, exec_in_drive=True)
  job = PythonProcess("internal_model_manager", "probe_job", pm.offroad_or_requested, exec_in_drive=True)
  procs = {p.name: p for p in (modeld, job)}
  params, parked = Params(), pm.ParkedModel()
  params.put_bool("IsOnroad", True)
  gear = car.CarState.GearShifter.park
  longest, seen, selected_at, left_at, started, stopped_job, cycled = 0.0, {}, None, None, True, None, False
  begin = time.monotonic()

  def lines(name):
    path = root / name
    return path.read_text().splitlines() if path.exists() else []

  while time.monotonic() - begin < 40:
    now = time.monotonic()
    sm = SimpleNamespace(alive=dict.fromkeys(("carState", "selfdriveState", "carControl"), True), valid={"carState": True},
                         logMonoTime=dict.fromkeys(("carState", "selfdriveState"), int(now * 1e9)))
    data = {"carState": SimpleNamespace(gearShifter=gear, standstill=True, vEgoRaw=0.0),
            "selfdriveState": SimpleNamespace(enabled=False, active=False),
            "carControl": SimpleNamespace(enabled=False, latActive=False, longActive=False)}
    view = type("SM", (), {"__getitem__": lambda self, key, data=data: data[key], **vars(sm)})()
    # as in manager_thread
    parked.update(started, view, now)
    stop_models = parked.guard(params, procs, now)
    ensure_running(procs.values(), started, params=params, CP=None, held=pm.MODEL_PROCS if stop_models else ())
    parked.publish(now, stopped=pm.models_stopped(procs))
    longest = max(longest, time.monotonic() - now)

    for p in procs.values():
      if p.proc is not None and p.proc.pid is not None:
        seen[p.proc.pid] = (p.name, isinstance(p.proc, ExecProcess), now - begin)
    starts = lines("modeld_starts")
    if scenario == "ignition_cycle":
      started = not (now - begin > 1.5 and started and not cycled)
      cycled = cycled or not started
    elif parked.parked and selected_at is None and now - begin > 2.0 and starts:
      assert pm.request_prepare(im.write_request(im.find("SCARAB"), in_drive=True)["token"])
      selected_at = now
    if scenario == "leave_p" and left_at is None and (root / "compiler_pid").exists():
      gear, left_at = car.CarState.GearShifter.drive, time.monotonic()
    if scenario == "ignition_off" and started and lines("modeld_stops"):
      assert modeld.proc is not None      # still in its 1.5 s
      started = False
      params.put_bool("IsOnroad", False)
      params.put_bool("IsOffroad", True)
      params.put_bool(pm.BLOCK_PARAM, False)   # CLEAR_ON_OFFROAD_TRANSITION
    if scenario == "hung_job" and stopped_job is None and (root / "compiler_pid").exists():
      stopped_job = job.proc.pid
      os.kill(stopped_job, signal.SIGSTOP)
    if scenario == "ignition_cycle":
      done = len(starts) == 2
    elif scenario == "ignition_off":
      done = im.read_json(im.status_path()).get("phase") == "ready"
    else:
      done = len(starts) == 2 and job.proc is None and selected_at is not None and not params.get_bool(pm.BLOCK_PARAM)
    if done:
      break
    time.sleep(0.1)

  if scenario == "ignition_cycle":
    for p in procs.values():
      p.stop(sig=signal.SIGKILL)
    return {"longest_loop": longest, "modeld_models": [json.loads(line)[0] for line in lines("modeld_starts")]}
  compiler = int((root / "compiler_pid").read_text())
  status, starts = im.read_json(im.status_path()), [json.loads(line) for line in lines("modeld_starts")]
  report = {
    "longest_loop": longest,
    "compiled_after_stop": float((root / "compiler_started").read_text()) > float(lines("modeld_ends")[0]),
    "blocked_before_stop": lines("modeld_stops") == ["1"],
    "forked_in_drive": [name for name, executed, at in seen.values() if at > 0.6 and not executed and name != "modeld"] +
                       (["modeld"] if sum(name == "modeld" and not executed for name, executed, _ in seen.values()) > 1 else []),
    "compiler_gone": not alive(compiler), "job_gone": job.proc is None,
    "modeld_models": [model for model, _ in starts], "phase": status.get("phase"), "error_code": status.get("error_code"),
    "blocked_at_end": params.get_bool(pm.BLOCK_PARAM),
    "seconds_to_modeld": starts[1][1] - left_at if left_at is not None and len(starts) > 1 else None,
  }
  ended = root / "compiler_ended"
  report["compiler_ended_first"] = ended.exists() and len(starts) > 1 and float(ended.read_text()) < starts[1][1]
  report["request_open"] = pm.request_open(im.request_token())
  for p in procs.values():
    p.stop(sig=signal.SIGKILL)
  return report


if __name__ == "__main__":
  directory = Path(sys.argv[2])
  stubs = directory / "stubs"
  if "PROBE_DIR" not in os.environ:
    stubs.mkdir()
    for name, text in (("sitecustomize", SITE), ("probe_common", COMMON), ("probe_modeld", MODELD), ("probe_job", JOB)):
      (stubs / f"{name}.py").write_text(text)
    (directory / "compile_internal.py").write_text(COMPILER)
    env = {**os.environ, "PROBE_DIR": str(directory), "CARROT_INTERNAL_MODEL_DIR": str(directory / "internal")}
    os.execve(sys.executable, [sys.executable, *sys.argv], env)
  print(json.dumps(main(sys.argv[1], directory)))
