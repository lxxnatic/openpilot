"""Preparing a driving model in P with the ignition on (system/manager/parked_model.py)."""
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

from cereal import car
from openpilot.system.manager import parked_model as pm

P, D = car.CarState.GearShifter.park, car.CarState.GearShifter.drive


@pytest.fixture(autouse=True)
def state_dir(monkeypatch, tmp_path):
  monkeypatch.setattr(pm, "_path", lambda name: str(tmp_path / name))
  return tmp_path


class FakeSM:
  def __init__(self, gear=P, standstill=True, v=0.0, enabled=False, active=False, lat=False, long=False, alive=True,
               valid=True, cc_alive=True, age=0.0, now=1000.0):
    self.data = {
      "carState": SimpleNamespace(gearShifter=gear, standstill=standstill, vEgoRaw=v),
      "selfdriveState": SimpleNamespace(enabled=enabled, active=active),
      "carControl": SimpleNamespace(enabled=False, latActive=lat, longActive=long),
    }
    self.alive = {"carState": alive, "selfdriveState": alive, "carControl": cc_alive}
    self.valid = {"carState": valid, "selfdriveState": valid, "carControl": valid}
    self.age = age
    self.at(now)

  def at(self, now):
    self.logMonoTime = dict.fromkeys(("carState", "selfdriveState"), int((now - self.age) * 1e9))
    return self

  def __getitem__(self, key):
    return self.data[key]


class Loop:
  """The manager's 2 Hz loop on a clock of its own."""
  def __init__(self, monkeypatch, now=1000.0):
    self.now = now
    monkeypatch.setattr(pm.time, "monotonic", lambda: self.now)
    self.model = pm.ParkedModel()

  def run(self, seconds=0.5, sm=None, started=True, stopped=True):
    for _ in range(int(round(seconds / 0.5))):
      self.now += 0.5
      self.model.update(started, (sm or FakeSM()).at(self.now), self.now)
      self.model.publish(self.now, stopped)
    return self.model


@pytest.fixture
def loop(monkeypatch):
  return Loop(monkeypatch)


def test_parked_needs_ignition_p_standstill_and_nothing_engaged():
  assert pm.parked_now(True, FakeSM(), 1000.0)
  assert not pm.parked_now(False, FakeSM(), 1000.0)
  for sm in (FakeSM(gear=D), FakeSM(standstill=False), FakeSM(v=0.2), FakeSM(enabled=True), FakeSM(active=True), FakeSM(lat=True),
             FakeSM(long=True), FakeSM(alive=False), FakeSM(valid=False), FakeSM(age=2.0)):   # the last carState of a dead card
    assert not pm.parked_now(True, sm, 1000.0)
  assert pm.parked_now(True, FakeSM(cc_alive=False), 1000.0)   # controlsd not up yet


def test_parked_takes_five_seconds_in_p_and_any_break_starts_over(loop):
  assert not loop.run(pm.PARKED_HOLD_S).parked
  assert loop.run(0.5).parked
  assert not loop.run(0.5, FakeSM(gear=D)).parked
  assert not loop.run(pm.PARKED_HOLD_S).parked
  assert loop.run(0.5).parked
  assert not loop.run(0.5, started=False).parked


def test_a_stall_before_the_five_seconds_are_over_starts_them_over(loop):
  loop.run(3)
  loop.now += 4.0
  assert not loop.run(4.5).parked
  assert loop.run(1.5).parked


def test_a_gap_after_which_the_job_gave_up_ends_the_request_but_a_slow_loop_does_not(loop):
  loop.run(6)
  pm.request_prepare(7)
  assert loop.run().token == 7
  loop.now += pm.STATE_STALE_S - 0.6
  assert loop.run().token == 7
  loop.now += pm.STATE_STALE_S
  assert loop.run().token is None and not loop.model.parked


def test_a_request_is_taken_only_in_p_and_runs_the_job(loop):
  assert not pm.request_prepare(7) and loop.run(2).token is None            # not parked yet
  loop.run(6)
  assert pm.request_prepare(7) and pm.request_open(7) and not pm.request_open(8)
  assert not pm.offroad_or_requested(True, None, None)
  assert loop.run().token == 7 and pm.offroad_or_requested(True, None, None)
  assert pm.offroad_or_requested(False, None, None)
  assert pm.read_state()["token"] == 7


def test_leaving_p_ends_the_request_and_the_hold_at_once_and_they_do_not_come_back(loop):
  loop.run(6)
  pm.request_prepare(7)
  loop.run()
  pm.hold_models(7)
  assert loop.run().hold
  model = loop.run(0.5, FakeSM(gear=D))
  assert not model.hold and model.token is None and not pm.offroad_or_requested(True, None, None) and not pm.request_open(7)
  pm.hold_models(7)                                                         # the job has not noticed yet
  assert not loop.run(10).hold and loop.model.parked and loop.model.token is None


def test_a_hold_needs_a_request_the_same_token_and_a_live_job(loop):
  loop.run(6)
  pm.hold_models(7)
  assert not loop.run().hold                                                # no request
  pm.request_prepare(7)
  assert loop.run().hold
  pm.request_prepare(8)                                                     # another model was selected meanwhile
  assert not loop.run().hold
  pm.hold_models(8)
  assert loop.run().hold
  assert loop.run(pm.HOLD_STALE_S - 1).hold
  model = loop.run(1.5)                                                     # the job hangs: the driving models start again,
  assert not model.hold and model.token is None                             # and the job is ended with the request
  assert not pm.offroad_or_requested(True, None, None)
  pm.request_prepare(9)
  pm.hold_models(9)
  assert loop.run().hold
  pm.release_models()
  assert not loop.run().hold and loop.model.token == 9


def test_a_finished_request_closes_but_a_newer_one_stays_open(loop):
  loop.run(6)
  pm.request_prepare(7)
  loop.run()
  pm.finish_request(7)
  assert not pm.request_open(7) and loop.run().token is None
  pm.request_prepare(8)
  assert pm.request_open(8) and loop.run().token == 8


def test_a_request_does_not_reach_the_next_drive_and_ends_when_the_ignition_goes_off(loop):
  loop.run(6)
  pm.request_prepare(7)
  assert loop.run().token == 7
  assert loop.run(0.5, started=False).token is None
  pm._write(pm.REQUEST_NAME, {"token": 9, "drive": 1.0, "t": loop.now})     # written for an earlier drive
  assert loop.run(6).parked and loop.model.token is None


def test_held_is_published_only_once_the_models_are_gone(loop):
  loop.run(6)
  pm.request_prepare(7)
  pm.hold_models(7)
  loop.run(stopped=True)
  assert pm.read_state()["held"] is False                                   # not blocked yet
  loop.model.stopping = True
  loop.run(stopped=False)
  assert pm.read_state()["held"] is False
  loop.run(stopped=True)
  assert pm.read_state()["held"] is True
  loop.now += pm.STATE_STALE_S + 0.1                                        # the manager hangs
  assert pm.read_state() is None and not pm.request_prepare(8)


def test_files_of_an_earlier_manager_and_damaged_ones_count_as_nothing(loop, state_dir, monkeypatch):
  for name in (pm.STATE_NAME, pm.REQUEST_NAME, pm.HOLD_NAME, pm.DONE_NAME):
    (state_dir / name).write_text('{"token": 7, "parked": true, "t": 1000.0}')
  Loop(monkeypatch)
  assert not list(state_dir.iterdir())
  loop.run(6)
  for text in ("{", "[]", '{"token": "x", "t": 1e12}', '{"token": 7}'):
    (state_dir / pm.REQUEST_NAME).write_text(text)
    (state_dir / pm.HOLD_NAME).write_text(text)
    model = loop.run()
    assert model.token is None and not model.hold and model.parked


def test_an_error_lets_the_driving_models_run(loop, monkeypatch):
  loop.run(6)
  pm.request_prepare(7)
  pm.hold_models(7)
  assert loop.run().hold
  monkeypatch.setattr(pm, "parked_now", lambda *a: 1 / 0)
  model = loop.run()
  assert not model.hold and not model.parked and not pm.offroad_or_requested(True, None, None)


class Params(dict):
  fails = 0                      # writes that are lost, as put_bool does not say
  written = staticmethod(lambda: None)

  def get_bool(self, key):
    return self.get(key, False)

  def put_bool(self, key, value):
    self.written()
    if self.fails:
      self.fails -= 1
    else:
      self[key] = value


class Job:
  kills = 0

  def kill_without_waiting(self):
    self.kills += 1


class Modeld:
  def __init__(self, pid):
    self.proc, self.shutting_down = SimpleNamespace(pid=pid, exitcode=None), False


def history(pid, full=True):
  pm._write(pm.HISTORY_NAME, {"pid": pid, "full": full})


@pytest.fixture
def guarded(loop):
  loop.run(6)
  pm.request_prepare(7)
  pm.hold_models(7)
  params, modeld, loop.job = Params(), Modeld(100), Job()
  processes = {"modeld": modeld, pm.JOB_PROC: loop.job}
  history(100)

  def step(sm=None, seconds=0.5, hold=True):
    if hold:
      pm.hold_models(7)
    loop.now += seconds - 0.5
    loop.run(0.5, sm)
    return loop.model.guard(params, processes, loop.now)
  return step, params, modeld, loop


def test_the_models_stop_only_after_the_block_was_in_place_for_a_while(guarded):
  step, params, _, _ = guarded
  assert step() is False and params[pm.BLOCK_PARAM] is True       # selfdrived has not read it yet
  assert step() is True
  assert step() is True


def test_a_slow_write_of_the_block_does_not_use_up_the_time_selfdrived_has_to_read_it(guarded):
  step, params, _, loop = guarded
  def slow():
    loop.now += 0.48
  params.written = slow
  assert step() is False and params[pm.BLOCK_PARAM] is True
  params.written = lambda: None
  assert step(seconds=0.02) is False                              # the next loop, 0.5 s after the last began
  assert step(seconds=pm.BLOCK_LEAD_S - 0.05) is False
  assert step(seconds=0.05) is True


def test_a_block_cleared_by_something_else_comes_back(guarded):
  step, params, modeld, _ = guarded
  step(), step()
  modeld.proc = SimpleNamespace(pid=101, exitcode=None)
  del params[pm.BLOCK_PARAM]
  assert step() is True and params[pm.BLOCK_PARAM] is True        # while the models are stopped
  del params[pm.BLOCK_PARAM]
  assert step(FakeSM(gear=D), hold=False) is False and params[pm.BLOCK_PARAM] is True   # while the new history fills
  history(101)
  step(FakeSM(gear=D), hold=False)
  assert params[pm.BLOCK_PARAM] is False


def test_the_block_ends_with_the_drive(guarded):
  step, params, _, loop = guarded
  step(), step()
  loop.run(0.5, started=False)
  assert loop.model.guard(params, {"modeld": Modeld(101)}, loop.now) is False and params[pm.BLOCK_PARAM] is False


def test_a_job_that_hangs_is_killed_as_the_models_may_run_again(guarded):
  step, _, _, loop = guarded
  step(), step()
  assert [step(hold=False) for _ in range(int(pm.HOLD_STALE_S / 0.5) - 1)][-1] is True and loop.job.kills == 0
  while step(hold=False):
    assert loop.job.kills == 0
  assert loop.job.kills == 1 and loop.model.token is None and not pm.request_open(7)
  step(hold=False)
  assert loop.job.kills == 1


@pytest.mark.parametrize("change", ["leave_p", "other_model", "error"])
def test_a_job_that_has_not_let_go_is_killed_in_the_loop_that_starts_the_models_again(guarded, monkeypatch, change):
  step, _, _, loop = guarded
  step(), step()
  if change == "other_model":
    pm.request_prepare(8)
  elif change == "error":
    monkeypatch.setattr(pm, "parked_now", lambda *a: 1 / 0)
  assert step(FakeSM(gear=D) if change == "leave_p" else None) is False and loop.job.kills == 1
  assert loop.model.token == (8 if change == "other_model" else None) and pm.request_open(8) is (change == "other_model")
  step(hold=False)
  assert loop.job.kills == 1


def test_a_job_that_let_go_or_goes_on_with_the_ignition_off_is_not_killed(guarded):
  step, params, modeld, loop = guarded
  step(), step()
  pm.release_models()
  assert step(hold=False) is False and loop.job.kills == 0
  assert step() is False and step() is True
  loop.run(0.5, started=False)
  loop.model.guard(params, {"modeld": modeld, pm.JOB_PROC: loop.job}, loop.now)
  assert loop.job.kills == 0


def test_a_release_that_was_not_written_is_decided_again_for_the_modeld_that_runs_then(guarded):
  step, params, modeld, _ = guarded
  step(), step()
  modeld.proc = SimpleNamespace(pid=101, exitcode=None)
  history(101)
  params.fails = 1
  step(FakeSM(gear=D), hold=False)
  assert params[pm.BLOCK_PARAM] is True
  modeld.proc.exitcode = -11                                      # it died before the next loop
  step(FakeSM(gear=D), hold=False)
  modeld.proc = SimpleNamespace(pid=102, exitcode=None)
  step(FakeSM(gear=D), hold=False)
  assert params[pm.BLOCK_PARAM] is True
  history(102)
  step(FakeSM(gear=D), hold=False)
  assert params[pm.BLOCK_PARAM] is False


def test_a_history_that_cannot_be_reported_reads_as_not_full(state_dir, monkeypatch):
  assert pm.report_history(True)
  monkeypatch.setattr(pm, "_write", lambda *a: False)
  assert not pm.report_history(False) and pm._read(pm.HISTORY_NAME) == {}


def test_an_engagement_just_before_the_block_keeps_the_models_running(guarded):
  step, params, _, loop = guarded
  assert step() is False and params[pm.BLOCK_PARAM] is True
  assert step(FakeSM(gear=D, enabled=True, active=True)) is False
  assert params[pm.BLOCK_PARAM] is False                          # modeld never stopped: its history is full
  assert loop.model.token is None


def test_a_block_that_is_not_written_does_not_stop_the_models_and_is_tried_again(guarded):
  step, params, _, _ = guarded
  params.fails = 3
  assert [step() for _ in range(3)] == [False] * 3
  assert step() is False and params[pm.BLOCK_PARAM] is True
  assert step() is True


def test_only_a_full_history_of_the_modeld_that_runs_now_ends_the_block(guarded):
  step, params, modeld, _ = guarded
  step(), step()
  modeld.shutting_down = True
  D_ = FakeSM(gear=D)
  assert step(D_, hold=False) is False and params[pm.BLOCK_PARAM] is True   # the old one is still leaving, its report is old
  modeld.proc, modeld.shutting_down = None, False
  assert step(D_, hold=False) is False and params[pm.BLOCK_PARAM] is True
  modeld.proc = SimpleNamespace(pid=101, exitcode=None)
  assert step(D_, hold=False) is False and params[pm.BLOCK_PARAM] is True   # the report is of pid 100
  history(101, full=False)
  step(D_, hold=False)
  assert params[pm.BLOCK_PARAM] is True
  history(101)
  params.fails = 1
  step(D_, hold=False)
  assert params[pm.BLOCK_PARAM] is True                                     # not written: again in the next loop
  step(D_, hold=False)
  assert params[pm.BLOCK_PARAM] is False


def test_a_second_change_keeps_the_block_of_the_first(guarded):
  step, params, modeld, _ = guarded
  step(), step()
  pm.release_models()
  assert step(hold=False) is False
  modeld.proc = SimpleNamespace(pid=101, exitcode=None)
  history(101)                       # complete as the second change begins
  assert step() is False and params[pm.BLOCK_PARAM] is True
  assert step() is True and params[pm.BLOCK_PARAM] is True
  modeld.shutting_down = True
  assert step(FakeSM(gear=D), hold=False) is False and params[pm.BLOCK_PARAM] is True


def test_an_error_in_the_guard_lets_the_models_run(guarded):
  step, params, _, _ = guarded
  step(), step()
  params.get_bool = lambda key: 1 / 0
  assert step() is False


SCENARIOS = ("switch", "leave_p", "ignition_off", "hung_job", "ignition_cycle")


@pytest.fixture(scope="module")
def reports(tmp_path_factory):
  """Each scenario of parked_model_probe.py in its own directory, all at the same time (they mostly wait)."""
  root = Path(__file__).resolve().parents[3]
  probe = Path(__file__).with_name("parked_model_probe.py")
  running = {}
  for scenario in SCENARIOS:
    directory = tmp_path_factory.mktemp(scenario)
    env = {**os.environ, "PYTHONPATH": f"{directory / 'stubs'}{os.pathsep}{root}"}
    running[scenario] = subprocess.Popen([sys.executable, str(probe), scenario, str(directory)], cwd=root, text=True, env=env,
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
  try:
    return {scenario: (p.communicate(timeout=60)[0], p.returncode) for scenario, p in running.items()}
  finally:
    for p in running.values():
      p.kill()


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_the_real_processes_through_a_model_change_in_p(reports, scenario):
  """The production manager pieces, internal_model_manager and its compiler child as real processes (parked_model_probe.py)."""
  output, code = reports[scenario]
  assert code == 0, output[-3000:]
  report = json.loads(output.strip().splitlines()[-1])
  assert report["longest_loop"] < 0.8                       # modeld takes 1.5 s to stop: the manager did not wait for it
  if scenario == "ignition_cycle":
    assert report["modeld_models"] == ["CD210", "CD210"]    # an ordinary stop, not one of a model change
    return
  assert report["compiled_after_stop"] is True              # never beside a modeld that still closes its GPU
  assert report["blocked_before_stop"] is True
  assert report["forked_in_drive"] == []                    # modeld and the job were executed, not forked, during the drive
  assert report["compiler_gone"]
  if scenario == "ignition_off":
    assert report["modeld_models"] == ["CD210"] and report["phase"] == "ready"   # it went on offroad, for the next start
    return
  assert report["job_gone"] and report["request_open"] is False
  if scenario == "switch":
    assert report["modeld_models"] == ["CD210", "SCARAB"]   # one restart, and it loaded the new model
    assert report["phase"] == "ready" and report["blocked_at_end"] is False
  else:
    assert report["modeld_models"] == ["CD210", "CD210"] and report["blocked_at_end"] is False
    assert report["compiler_ended_first"] is True           # before the restarted modeld could load anything
  if scenario == "leave_p":
    assert report["seconds_to_modeld"] < 4.0
