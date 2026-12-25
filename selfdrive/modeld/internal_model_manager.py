#!/usr/bin/env python3
"""Download, check and compile the selected internal driving model, and switch to it: offroad, or in P with the ignition on
while a request from Carrot Web is open (system/manager/parked_model.py).

Offroad the next modeld start uses the result. In P the driving model keeps running during the download and checks. Only to
compile, and to switch to a model that is ready, the manager stops the driving models (hold): the compile gets their memory,
the GPU and the isolated core, and the modeld that starts afterwards reads the selection.

Nothing here touches the stock model. The compiled artifact is written next to the downloaded ONNX outside the
git checkout and only becomes usable (compiled.json) after the compiler validated it; modeld decides at its next
start (internal_model.select_for_modeld).
"""
from __future__ import annotations

import hashlib
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from openpilot.selfdrive.modeld import internal_model as im
from openpilot.selfdrive.modeld.internal_model_onnx import read_metadata
from openpilot.system.manager import parked_model

POLL_SECONDS = 2.0
NETWORK_RETRY_SECONDS = 30.0
COMPILE_TIMEOUT_SECONDS = 45 * 60
STATUS_INTERVAL_SECONDS = 1.0
RETRYABLE = {"network", "waiting_offroad", "build", "memory", "busy"}
PAUSED_RETRY_SECONDS = 3.0
KEEPS_REQUEST = {"network", "waiting_offroad"}  # tried again while the car stays in P; any other end finishes the request
# In P with the ignition on. Compiling takes about 770 MB at its peak (measured on a comma 4) and selfdrived reports low
# memory below about 360 MB. An EV6 with an eGPU and the cluster HUD has about 1.1 GB available while driving, plus what the
# stopped driving models give back (about 0.4-0.6 GB).
PARKED_MIN_AVAILABLE_MB = 450
PARKED_COMPILE_START_MB = PARKED_MIN_AVAILABLE_MB + 800
HOLD_WAIT_SECONDS = 30.0        # for the driving models to stop, and then for their memory to come back
EGPU_LOAD_WAIT_SECONDS = 150.0  # an eGPU model that is still loading is not interrupted
MODELD_DIR = Path(__file__).resolve().parent
QCOM_FLAGS = {"DEV": "QCOM", "IMAGE": "1", "FLOAT16": "1", "NOLOCALS": "1", "JIT_BATCH_SIZE": "0", "OPENPILOT_HACKS": "1"}


class Stop(BaseException):
  """The manager's stop signal. Not an Exception, so no `except Exception` on the way swallows it."""


class Superseded(Exception):
  """The user selected another model (or the same one again) while this one was being prepared."""


class StepError(Exception):
  def __init__(self, code: str, detail: str):
    super().__init__(detail)
    self.code, self.detail = code, detail


def camera_resolutions() -> list[tuple[int, int]]:
  """The road camera resolution of this device: mici (comma 4) or tici/tizi (comma 3/3X)."""
  from openpilot.common.transformations.camera import _ar_ox_fisheye, _os_fisheye
  from openpilot.system.hardware import HARDWARE
  device = HARDWARE.get_device_type()
  if device == "mici":
    return [(_os_fisheye.width, _os_fisheye.height)]
  if device in ("tici", "tizi"):
    return [(_ar_ox_fisheye.width, _ar_ox_fisheye.height)]
  return [(_ar_ox_fisheye.width, _ar_ox_fisheye.height), (_os_fisheye.width, _os_fisheye.height)]


COMPILE_CORE = 7


def compile_core_available() -> bool:
  """Whether the stock build's isolated core can be used. Parked, the comma takes cores 4-7 offline, and the
  manager's processes may not be allowed on it either; then the compiler runs on the allowed cores."""
  try:
    online = Path(f"/sys/devices/system/cpu/cpu{COMPILE_CORE}/online").read_text().strip() == "1"
    return online and COMPILE_CORE in os.sched_getaffinity(0) and Path("/usr/bin/taskset").is_file()
  except (OSError, AttributeError):
    return False


def _request_key() -> tuple[str, int]:
  request = im.read_json(im.request_path())
  return (str(request.get("id")), int(request.get("token") or 0))


def sha256_file(path: Path) -> str:
  h = hashlib.sha256()
  with path.open("rb") as f:
    while chunk := f.read(1 << 20):
      h.update(chunk)
  return h.hexdigest()


def available_mb() -> float | None:
  try:
    for line in Path("/proc/meminfo").read_text().splitlines():
      if line.startswith("MemAvailable:"):
        return int(line.split()[1]) / 1024.0
  except (OSError, ValueError, IndexError):
    pass
  return None


class Manager:
  def __init__(self, params: Any | None = None, cameras: list[tuple[int, int]] | None = None,
               parked: Callable[[], dict[str, Any] | None] = parked_model.read_state):
    self.params = params
    self.parked = parked   # the manager's state, None when stale
    self._cameras = cameras
    self.child: subprocess.Popen | None = None
    self.stopping = False
    self.last_status_write = 0.0
    self.retry_at: dict[int, float] = {}
    self.working: tuple[str, int] | None = None  # (model id, request token) being prepared
    self.holding: int | None = None  # the request token the driving models are stopped for

  # --- state -----------------------------------------------------------------------------------------------
  @property
  def cameras(self) -> list[tuple[int, int]]:
    if self._cameras is None:
      self._cameras = camera_resolutions()
    return self._cameras

  def onroad(self) -> bool:
    """Unknown counts as on: the manager only works while openpilot is known to be offroad. get_bool reads a
    missing key as False, so offroad needs IsOffroad (set at every manager start) as well as no IsOnroad."""
    if self.params is None:
      return True
    try:
      return not (self.params.get_bool("IsOffroad") and not self.params.get_bool("IsOnroad"))
    except Exception:
      return True

  def in_p(self) -> int | None:
    """The token of the open request while the car is in P with the ignition on, as the manager said just now."""
    try:
      state = self.parked()
    except Exception:
      return None
    return state.get("token") if state and state.get("parked") else None

  def param(self, key: str) -> bool:
    try:
      return self.params is not None and bool(self.params.get_bool(key))
    except Exception:
      return False

  def check_continue(self) -> None:
    if self.stopping:
      raise Stop()
    # P first: when the ignition turns off, IsOffroad is written before the manager's state stops saying "parked"
    parked = self.in_p() is not None
    if not parked and self.onroad():
      raise StepError("waiting_offroad", "not offroad and not in P")
    if self.working is not None and self.working != _request_key():
      raise Superseded()
    if self.holding is not None and parked:
      parked_model.hold_models(self.holding)

  # --- the driving models, in P only ---------------------------------------------------------------------------------
  def wait_egpu(self) -> None:
    deadline = time.monotonic() + EGPU_LOAD_WAIT_SECONDS
    while self.param("UsbGpuLoading"):
      self.check_continue()
      if time.monotonic() > deadline:
        raise StepError("busy", "the eGPU model is still loading")
      time.sleep(0.5)

  def stop_models(self, token: int) -> None:
    """Have the manager stop the driving models and wait until they are gone."""
    self.wait_egpu()
    self.holding = token
    self.wait_stopped(token)

  def wait_stopped(self, token: int) -> None:
    deadline = time.monotonic() + HOLD_WAIT_SECONDS
    while True:
      self.check_continue()
      state = self.parked() or {}
      if state.get("held") and state.get("token") == token:
        return
      if state.get("stopped") and not state.get("parked"):
        return   # the ignition was turned off meanwhile
      if time.monotonic() > deadline:
        if self.in_p() is None:
          return   # offroad for a while: only the driver camera view can still use one of them
        raise StepError("busy", "the driving models did not stop")
      time.sleep(0.2)

  def wait_memory(self) -> None:
    deadline = time.monotonic() + HOLD_WAIT_SECONDS
    while (mb := available_mb()) is not None and mb < PARKED_COMPILE_START_MB:
      self.check_continue()
      if time.monotonic() > deadline:
        raise StepError("memory", f"{mb:.0f} MB available, the compile needs {PARKED_COMPILE_START_MB}")
      time.sleep(0.5)

  def start_models(self) -> None:
    if self.holding is not None:
      self.holding = None
      parked_model.release_models()

  def switch_now(self, model: im.InternalModel, token: int) -> None:
    """In P: restart modeld when the selected model is ready but another one runs. With an eGPU model driving, the
    internal model is only its standby, which the next start loads."""
    if self.in_p() != token or not im.running_differs(model):
      return
    self.working = (model.id, token)
    try:
      self.wait_egpu()   # that start may load the model by itself
      if im.running_differs(model) and not self.param("UsbGpuActive"):
        self.stop_models(token)
    finally:
      self.working = None
      self.start_models()

  def status(self, model: im.InternalModel, token: int, phase: str, force: bool = True, **extra: Any) -> None:
    now = time.monotonic()
    if not force and now - self.last_status_write < STATUS_INTERVAL_SECONDS:
      return
    self.last_status_write = now
    previous = im.read_json(im.status_path())
    started = previous.get("started_at") if previous.get("token") == token and previous.get("phase") == phase else None
    im.write_json(im.status_path(), {
      "model_id": model.id, "sha256": model.sha256, "token": token, "phase": phase,
      "started_at": started or time.time(), "updated_at": time.time(), **extra,
    })

  # --- pipeline --------------------------------------------------------------------------------------------
  def download(self, model: im.InternalModel, token: int) -> Path:
    from openpilot.selfdrive.modeld.big_model import BigModelManifest, _download_model
    target = im.onnx_path(model)
    # A file from an earlier run is hashed again: only the pinned ONNX is ever validated and compiled.
    if target.is_file() and target.stat().st_size == model.size:
      self.status(model, token, "verifying", downloaded_bytes=model.size, total_bytes=model.size)
      if sha256_file(target) == model.sha256:
        return target
      target.unlink()
    manifest = BigModelManifest(model_id=model.id, filename=im.ONNX_NAME, size=model.size, sha256=model.sha256, url=str(model.url))

    def progress(_manifest, done: int, total: int) -> None:
      self.check_continue()
      self.status(model, token, "downloading", force=False, downloaded_bytes=done, total_bytes=total)

    def phase(name: str, _manifest) -> None:
      self.status(model, token, name, downloaded_bytes=manifest.size, total_bytes=manifest.size)

    def try_download(target_manifest: BigModelManifest) -> Path:
      return _download_model(target_manifest, im.model_dir(model), progress_callback=progress, phase_callback=phase)

    def fallback_hrefs() -> list[str]:
      vendor = str(MODELD_DIR.parents[1] / "third_party" / "jetlink")
      if vendor not in sys.path:
        sys.path.insert(0, vendor)
      try:
        from jetlink.registry.lfs import LFS_ENDPOINTS, Pointer, lfs_hrefs
        return [href for _ep, href in lfs_hrefs(LFS_ENDPOINTS, Pointer(model.sha256, model.size)) if href != manifest.url]
      except Exception:
        return []

    def classify_error(e: Exception) -> StepError:
      if isinstance(e, OSError):
        text = str(e)
        if "sha256 mismatch" in text or "size mismatch" in text:
          return StepError("sha", text)
        if getattr(e, "errno", None) == 28 or "not enough free space" in text:
          return StepError("storage", text)
        return StepError("network", text)
      return StepError("network", str(e))

    try:
      path = try_download(manifest)
    except (Stop, StepError, Superseded):
      raise
    except Exception as first_error:
      step_err = classify_error(first_error)
      if step_err.code != "network":
        raise step_err from first_error
      path = None
      last_error: Exception = first_error
      for href in fallback_hrefs():
        try:
          alt = BigModelManifest(model_id=model.id, filename=im.ONNX_NAME, size=model.size, sha256=model.sha256, url=href)
          path = try_download(alt)
          break
        except (Stop, StepError, Superseded):
          raise
        except Exception as exc:
          alt_err = classify_error(exc)
          if alt_err.code != "network":
            raise alt_err from exc
          last_error = exc
      if path is None:
        raise classify_error(last_error) from last_error
    os.replace(path, target)
    return target

  def validate(self, model: im.InternalModel, token: int, path: Path) -> None:
    self.status(model, token, "validating")
    try:
      # not get_model_metadata: its tinygrad parser runs scalar initializers on the default device (the GPU)
      errors = im.contract_errors(read_metadata(path))
    except Exception as e:
      raise StepError("contract", f"metadata unreadable: {e}") from e
    if errors:
      raise StepError("contract", "; ".join(errors[:6]))

  def compile(self, model: im.InternalModel, token: int, path: Path, stamp: str) -> None:
    from openpilot.common.transformations.model import MEDMODEL_INPUT_SIZE
    from openpilot.selfdrive.modeld.constants import ModelConstants
    out = im.pkl_path(model)
    tmp = out.with_name(out.name + ".tmp")
    tmp.unlink(missing_ok=True)
    im.compiled_path(model).unlink(missing_ok=True)
    frame_skip = ModelConstants.MODEL_RUN_FREQ // ModelConstants.MODEL_CONTEXT_FREQ
    # compile_internal.py runs compile_modeld.py, or compile_modeld_state.py for a model that keeps its history queues
    # inside the ONNX (validate() accepted its layout), and keeps every QCOM kernel's private memory small
    try:
      kind = im.contract_kind(read_metadata(path))
    except Exception as e:
      raise StepError("contract", f"metadata unreadable: {e}") from e
    cmd = [sys.executable, str(MODELD_DIR / "compile_internal.py"), kind,
           "--model-size", "{}x{}".format(*MEDMODEL_INPUT_SIZE),
           "--camera-resolutions", *(f"{w}x{h}" for w, h in self.cameras),
           "--onnx", str(path), "--output", str(tmp), "--frame-skip", str(frame_skip)]
    if compile_core_available():
      cmd = ["taskset", "-c", str(COMPILE_CORE), *cmd]  # the isolated core the stock build also compiles on
    env = {**os.environ, **QCOM_FLAGS} if Path("/TICI").is_file() else dict(os.environ)
    env[im.COMPILE_PARENT_ENV] = str(os.getpid())
    self.status(model, token, "compiling")
    log_path = im.model_dir(model) / "compile.log"
    started = time.monotonic()
    try:
      with log_path.open("w") as log:
        # The loop owns this reference; the signal handler only kills it (self.child), it never clears it.
        # No preexec_fn, see compile_internal.bind_to_parent.
        proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, env=env, cwd=str(MODELD_DIR))
        self.child = proc
        try:
          while proc.poll() is None:
            if time.monotonic() - started > COMPILE_TIMEOUT_SECONDS:
              raise StepError("compile", "compiler timed out")
            self.check_continue()
            if self.in_p() is not None:
              if not (self.parked() or {}).get("held", True):
                raise StepError("busy", "the driving models started again")
              if (mb := available_mb()) is not None and mb < PARKED_MIN_AVAILABLE_MB:
                raise StepError("memory", f"{mb:.0f} MB available")
            time.sleep(1.0)
          code = proc.returncode
        finally:
          self.kill_child()
          self.child = None
    except (Stop, StepError, Superseded):
      tmp.unlink(missing_ok=True)   # stopped while the compiler ran: keep nothing half-written
      raise
    # Stopped or the ignition turned on while it ran: keep nothing half-finished.
    try:
      self.check_continue()
    except (Stop, StepError, Superseded):
      tmp.unlink(missing_ok=True)
      raise
    if code != 0:
      tmp.unlink(missing_ok=True)
      if code == -signal.SIGKILL and self.holding is not None:
        raise StepError("memory", "compiler killed (out of memory?)")
      tail = log_path.read_text(errors="replace")[-600:].strip().splitlines()
      raise StepError("compile", f"compiler exited {code}: {tail[-1] if tail else ''}")
    # Not loaded back here: that would allocate GPU buffers in this process, outside what stopping the child
    # cancels. compile_modeld_state.py loads it back inside the child, and modeld falls back to the stock model
    # (record_load_failure) if an artifact still does not load.
    try:
      if tmp.stat().st_size <= 8:
        raise OSError("empty compiled model")
    except OSError as e:
      tmp.unlink(missing_ok=True)
      raise StepError("compile", f"compiled model missing: {e}") from e
    os.replace(tmp, out)
    im.write_json(im.compiled_path(model), {
      "sha256": model.sha256, "stamp": stamp, "cameras": [[w, h] for w, h in self.cameras],
      "pkl_size": out.stat().st_size, "compiled_at": time.time(), "seconds": round(time.monotonic() - started, 1),
    })

  def kill_child(self) -> None:
    child = self.child
    if child is not None and child.poll() is None:
      child.kill()
      try:
        child.wait(timeout=0.5 if self.stopping else 10)   # the manager waits for this process while it stops
      except subprocess.TimeoutExpired:
        pass

  # --- loop --------------------------------------------------------------------------------------------------
  def step(self) -> None:
    token = self.in_p()
    self._step()
    if token is None:
      return
    # In P: the request ends once there is nothing left to try, and with it this process (process_config).
    status = im.read_json(im.status_path())
    if _request_key()[1] == token and (im.requested_model().stock or status.get("token") == token) and \
       (status.get("phase") in ("stock", "ready") or
        (status.get("phase") == "error" and status.get("error_code") not in KEEPS_REQUEST)):
      parked_model.finish_request(token)

  def _step(self) -> None:
    request = im.read_json(im.request_path())
    model = im.find(request.get("id")) or im.stock_model()
    token = int(request.get("token") or 0)
    if self.in_p() not in (None, token):
      return   # the manager and the selection are not at the same request yet
    if model.stock:
      if im.read_json(im.status_path()).get("phase") != "stock":
        im.write_json(im.status_path(), {"model_id": model.id, "sha256": model.sha256, "token": token, "phase": "stock",
                                         "updated_at": time.time()})
      self.try_switch(model, token)
      return
    stamp = im.current_build_stamp()
    if stamp and all(im.artifact_problem(model, w, h, stamp) is None for w, h in self.cameras):
      if im.read_json(im.status_path()).get("phase") != "ready" or im.read_json(im.status_path()).get("token") != token:
        self.status(model, token, "ready")
      self.try_switch(model, token)
      return
    previous = im.read_json(im.status_path())
    if previous.get("token") == token and previous.get("phase") == "error":
      if previous.get("error_code") not in RETRYABLE or time.monotonic() < self.retry_at.get(token, 0):
        return
    if not stamp:
      self.status(model, token, "error", error_code="build", detail="modeld build stamp missing")
      return
    self.working = (model.id, token)
    try:
      self.check_continue()
      path = self.download(model, token)
      self.check_continue()
      self.validate(model, token, path)
      self.check_continue()
      if self.in_p() is not None:
        self.status(model, token, "compiling")
        self.stop_models(token)
        self.wait_memory()
      elif (self.parked() or {}).get("stopped") is False:
        self.wait_stopped(token)   # the ignition was turned off a moment ago
      self.compile(model, token, path, stamp)
      self.status(model, token, "ready")
    except Superseded:
      pass  # the next step prepares the new selection
    except StepError as e:
      self.retry_at[token] = time.monotonic() + (PAUSED_RETRY_SECONDS if e.code == "waiting_offroad" else NETWORK_RETRY_SECONDS)
      self.status(model, token, "error", error_code=e.code, detail=e.detail[:500])
    finally:
      self.working = None
      self.start_models()   # ready or not: modeld starts again with whatever is usable now

  def try_switch(self, model: im.InternalModel, token: int) -> None:
    try:
      self.switch_now(model, token)
    except Superseded:
      pass
    except StepError as e:
      if e.code != "waiting_offroad":   # left P: the next modeld start uses it, nothing to report
        self.status(model, token, "error", error_code=e.code, detail=e.detail[:500])

  def mark_paused(self) -> None:
    """Stopped mid-work (the manager stops this process when the car turns on): say it resumes when parked."""
    status = im.read_json(im.status_path())
    model = im.find(status.get("model_id"))
    if model is not None and status.get("phase") in ("downloading", "verifying", "validating", "compiling"):
      self.status(model, int(status.get("token") or 0), "error", error_code="waiting_offroad", detail="stopped")

  def run(self) -> None:
    try:
      while not self.stopping:
        self.step()
        time.sleep(POLL_SECONDS)
    except Stop:
      pass
    finally:
      self.stopping = True
      self.kill_child()
      self.start_models()
    self.mark_paused()


def main() -> None:
  from openpilot.common.params import Params
  manager = Manager(Params())
  parked_model.release_models()   # of a job that was killed: this one starts with the files, not with the compile

  def stop(_signum, _frame):
    # Leave at once wherever this lands: the manager waits for this process, and the car may be leaving P.
    first = not manager.stopping
    manager.stopping = True
    manager.kill_child()
    if first:
      raise Stop()
  signal.signal(signal.SIGTERM, stop)
  signal.signal(signal.SIGINT, stop)
  try:
    manager.run()
  except Stop:   # it landed in the cleanup above
    manager.kill_child()
    parked_model.release_models()


if __name__ == "__main__":
  main()
