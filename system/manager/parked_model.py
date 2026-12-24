"""Prepare and switch the comma GPU driving model (selfdrive/modeld/internal_model.py) in P with the ignition on.

A comma that powers off with the ignition is never offroad for long, so a model chosen in Carrot Web was never downloaded
or compiled there. Applying a model while the car is in P now also works with the ignition on:

  Carrot Web   request_prepare(): one request, good for this stop in P only.
  manager      ParkedModel: decides "parked" at 2 Hz and runs internal_model_manager while a request is open. While that
               job asks for it (hold), modeld and dmonitoringmodeld are stopped; they start again when it lets go.
  the job      downloads and checks with the driving model still running, and takes the hold only to compile (memory, GPU
               and modeld's core) and to switch: a restarted modeld reads the selection (select_for_modeld).

Leaving P, rolling, engaging, or carState going stale ends the request and the hold at once. So does a job that stops
refreshing its hold, so a dead job cannot keep the driving models down. A job that has not let go by itself is killed before
the driving models start again, and its compiler goes with it (compile_internal.bind_to_parent). It may lose its power at any
time anyway, so that leaves nothing half-finished in use.

Nothing may steer or engage from the stop until the restarted driving model has a history of its own: controlsd's Always
Lateral would otherwise follow the last output from before the stop. While InternalModelSwitching (BLOCK_PARAM) is set,
selfdrived refuses to engage and controlsd keeps Always Lateral off. Only the manager writes it (guard): it sets it, reads it
back, and stops the models no earlier than BLOCK_LEAD_S later, with the car still in P and not engaged; it clears it once the
modeld that runs now has reported a full history of its own (modeld.HistoryReport), or the drive ends.

The files live in shared memory: gone with a reboot, no flash wear. Unknown, missing or stale always reads as "no".
"""
import json
import os
import time
from collections.abc import Iterable
from typing import Any

from cereal import car
from openpilot.common.swaglog import cloudlog

GearShifter = car.CarState.GearShifter

MODEL_PROCS = ("modeld", "dmonitoringmodeld")
JOB_PROC = "internal_model_manager"
BLOCK_PARAM = "InternalModelSwitching"

PARKED_HOLD_S = 5.0      # passing through P (a three-point turn) is not parked
MAX_LOOP_GAP_S = 1.5     # the manager loops at 2 Hz; after a longer gap the 5 s start over
MAX_CARSTATE_AGE_S = 0.3
BLOCK_LEAD_S = 0.4       # selfdrived reads the block every 0.1 s; an engagement just before shows in selfdriveState by then
REQUEST_MAX_S = 60 * 60.
HOLD_STALE_S = 10.0      # the job refreshes its hold about once a second
STATE_STALE_S = 3.0      # for the job: the manager rewrites the state every loop
WEB_STALE_S = 1.5        # for Carrot Web, whose request the manager checks again anyway

STATE_NAME = "carrot_model_parked.json"      # manager -> job, Carrot Web
REQUEST_NAME = "carrot_model_prepare.json"   # Carrot Web -> manager
DONE_NAME = "carrot_model_done.json"         # job -> manager, Carrot Web: the request token it is finished with
HOLD_NAME = "carrot_model_hold.json"         # job -> manager
HISTORY_NAME = "carrot_model_history.json"   # modeld -> manager


def _path(name: str) -> str:
  return os.path.join("/dev/shm" if os.path.isdir("/dev/shm") else "/tmp", name)


def _write(name: str, data: dict[str, Any]) -> bool:
  path = _path(name)
  tmp = f"{path}.{os.getpid()}.tmp"
  try:
    with open(tmp, "w") as f:
      json.dump(data, f)
    os.replace(tmp, path)
    return True
  except OSError:
    return False


def _read(name: str) -> dict[str, Any]:
  try:
    with open(_path(name)) as f:
      data = json.load(f)
    return data if isinstance(data, dict) else {}
  except (OSError, ValueError):
    return {}


def _remove(name: str) -> None:
  try:
    os.unlink(_path(name))
  except OSError:
    pass


def _fresh(data: dict[str, Any], now: float, max_age: float) -> bool:
  # one clock for every process (monotonic); a file written after this loop took its time reads slightly in the future
  t = data.get("t")
  return isinstance(t, int | float) and -1.0 <= now - t <= max_age


# --- Carrot Web and the job ------------------------------------------------------------------------------------------
def read_state(max_age: float = STATE_STALE_S, now: float | None = None) -> dict[str, Any] | None:
  """The manager's latest decision, or None when it is missing or older than max_age."""
  data = _read(STATE_NAME)
  return data if _fresh(data, time.monotonic() if now is None else now, max_age) else None


def request_prepare(token: int) -> bool:
  """Carrot Web: prepare and switch to the model of this selection (internal_model.request_token) while the car stays in
  P. False when the manager does not say the car is parked right now."""
  state = read_state(WEB_STALE_S)
  if not state or not state.get("parked"):
    return False
  return _write(REQUEST_NAME, {"token": token, "drive": state.get("drive"), "t": time.monotonic()})


def withdraw_request(token: int) -> None:
  """Carrot Web: the selection of this request could not be saved."""
  if _read(REQUEST_NAME).get("token") == token:
    _remove(REQUEST_NAME)


def request_open(token: int) -> bool:
  """Whether the request for this selection is still being worked on (the manager removes it when the car leaves P)."""
  request = _read(REQUEST_NAME)
  return bool(request) and request.get("token") == token and _read(DONE_NAME).get("token") != token


def finish_request(token: int) -> None:
  """The job: this request is finished, ready or failed. A newer request (another token) stays open."""
  _write(DONE_NAME, {"token": token})


def hold_models(token: int) -> None:
  """The job: keep the driving models stopped. Has to be repeated within HOLD_STALE_S."""
  _write(HOLD_NAME, {"token": token, "t": time.monotonic()})


def release_models() -> None:
  _remove(HOLD_NAME)


def report_history(full: bool) -> bool:
  """modeld: whether the model that publishes now has a full history from this start. False when it could not be written."""
  if _write(HISTORY_NAME, {"pid": os.getpid(), "full": full}):
    return True
  if not full:
    _remove(HISTORY_NAME)   # no report reads as "not full" as well
  return False


# --- manager ---------------------------------------------------------------------------------------------------------
def parked_now(started: bool, sm, now: float) -> bool:
  """This instant: ignition on, carState and selfdriveState current, in P at a standstill, openpilot not engaged and
  nothing actuating."""
  if not started or not (sm.alive['carState'] and sm.valid['carState'] and sm.alive['selfdriveState']):
    return False
  # alive counts from when the manager read it; after a slow loop that may be the last one of a card that is gone
  if any(now - sm.logMonoTime[s] * 1e-9 > MAX_CARSTATE_AGE_S for s in ('carState', 'selfdriveState')):
    return False
  cs, ss, cc = sm['carState'], sm['selfdriveState'], sm['carControl']
  actuating = sm.alive['carControl'] and (cc.enabled or cc.latActive or cc.longActive)
  return bool(cs.gearShifter == GearShifter.park and cs.standstill and abs(cs.vEgoRaw) < 0.05 and
              not (ss.enabled or ss.active or actuating))


class ParkedModel:
  def __init__(self) -> None:
    self.drive: float | None = None      # when this drive started: a request belongs to one drive
    self.since: float | None = None      # in P since
    self.last: float | None = None
    self.parked = False
    self.token: int | None = None        # the open request
    self.hold = False                    # the job asks for MODEL_PROCS to be stopped
    self.end_job = False                 # the job holds the models, or tried to, but may no longer
    self.block = False                   # BLOCK_PARAM has to be set, whatever else clears it
    self.blocked_at: float | None = None # it is known to be set for this hold since
    self.stopping = False                # MODEL_PROCS are kept stopped
    for name in (STATE_NAME, REQUEST_NAME, DONE_NAME, HOLD_NAME, HISTORY_NAME):
      _remove(name)   # left by a manager that was restarted without a reboot

  def update(self, started: bool, sm, now: float) -> None:
    """Every manager loop, before ensure_running. Never raises: any doubt lets the driving models run."""
    try:
      self._update(started, sm, now)
    except Exception:
      cloudlog.exception("parked model state failed")
      self.end_job = self.end_job or self.hold
      self.parked, self.since, self.token, self.hold = False, None, None, False
    global _job_wanted
    _job_wanted = self.token is not None

  def _update(self, started: bool, sm, now: float) -> None:
    if not started:
      self.drive, self.block = None, False   # the next drive starts its models from nothing
    elif self.drive is None:
      self.drive = now

    # What happened in a longer gap is unknown. While parked that ends the stop only when the job has given up by then too.
    gap = self.last is not None and now - self.last > (STATE_STALE_S if self.parked else MAX_LOOP_GAP_S)
    self.last = now
    if not parked_now(started, sm, now):
      self.since = None
    elif self.since is None or gap:
      self.since = now
    parked = self.since is not None and now - self.since >= PARKED_HOLD_S
    if parked != self.parked:
      cloudlog.warning(f"parked with the ignition on: {parked}")
    self.parked = parked

    self.token = self._open_request(now)
    hold = self.token is not None and self._hold_wanted(now)
    if self.hold and not hold and started and _read(HOLD_NAME):
      self.end_job = True   # with the ignition off nothing starts that the compile could be in the way of
      release_models()
    if hold != self.hold:
      cloudlog.warning(f"driving models {'stopped to prepare the selected model' if hold else 'may run again'}")
    self.hold = hold

  def _open_request(self, now: float) -> int | None:
    request = _read(REQUEST_NAME)
    if not request:
      return None
    token = request.get("token")
    if not (self.parked and request.get("drive") == self.drive and isinstance(token, int) and
            _fresh(request, now, REQUEST_MAX_S)):
      _remove(REQUEST_NAME)   # one stop in P only
      return None
    return token if _read(DONE_NAME).get("token") != token else None

  def _hold_wanted(self, now: float) -> bool:
    hold = _read(HOLD_NAME)
    if not hold:
      return False
    if not _fresh(hold, now, HOLD_STALE_S):
      # Its request ends with it. A request for another model selected meanwhile stays, for a new job.
      cloudlog.error("the model preparation stopped answering")
      self.end_job = True
      release_models()
      if hold.get("token") == self.token:
        _remove(REQUEST_NAME)
        self.token = None
      return False
    return hold.get("token") == self.token

  def guard(self, params, processes: dict[str, Any], now: float) -> bool:
    """After update: whether MODEL_PROCS are to be kept stopped in this loop. Never raises."""
    try:
      if self.end_job:
        self.end_job = False
        processes[JOB_PROC].kill_without_waiting()
      return self._guard(params, processes["modeld"], now)
    except Exception:
      cloudlog.exception("driving model block failed")
      self.blocked_at, self.stopping = None, False
      return False

  def _guard(self, params, modeld, now: float) -> bool:
    # put_bool does not say whether it was written: read back, and compared with what is wanted in every loop
    if self.hold:
      self.block = True
    elif self.block and self._history_full(modeld):
      params.put_bool(BLOCK_PARAM, False)
      if not params.get_bool(BLOCK_PARAM):   # else the next loop looks at the modeld that runs then
        self.block = False
        cloudlog.warning("driving model running with a full history again")
    if params.get_bool(BLOCK_PARAM) != self.block:
      self.blocked_at = None
      params.put_bool(BLOCK_PARAM, self.block)
    if not self.hold:
      self.blocked_at, self.stopping = None, False
      return False
    if self.blocked_at is None and params.get_bool(BLOCK_PARAM):
      self.blocked_at = max(now, time.monotonic())   # after the write, which can take a while
    if self.blocked_at is not None and now - self.blocked_at >= BLOCK_LEAD_S:
      self.stopping = True
    return self.stopping

  @staticmethod
  def _history_full(modeld) -> bool:
    proc = modeld.proc
    if proc is None or modeld.shutting_down or proc.exitcode is not None:
      return False
    report = _read(HISTORY_NAME)
    return report.get("full") is True and report.get("pid") == proc.pid

  def publish(self, now: float, stopped: bool) -> None:
    """Every manager loop, after ensure_running. stopped: none of MODEL_PROCS is left. held: and none starts again."""
    _write(STATE_NAME, {"t": now, "parked": self.parked, "drive": self.drive, "token": self.token,
                        "stopped": stopped, "held": self.stopping and stopped})


_job_wanted = False


def offroad_or_requested(started: bool, params, CP) -> bool:
  """process_config, for internal_model_manager: offroad, or in P while a request from Carrot Web is open."""
  return not started or _job_wanted


def models_stopped(processes: dict[str, Any], names: Iterable[str] = MODEL_PROCS) -> bool:
  return all(processes[name].proc is None for name in names if name in processes)
