import importlib
import os
import signal
import time
import subprocess
import sys
from collections.abc import Callable, Collection, ValuesView
from abc import ABC, abstractmethod
from multiprocessing import Process

from setproctitle import setproctitle

from cereal import car, log
import cereal.messaging as messaging
import openpilot.system.sentry as sentry
from openpilot.common.basedir import BASEDIR
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog


def launcher(proc: str, name: str) -> None:
  try:
    # import the process
    mod = importlib.import_module(proc)

    # rename the process
    setproctitle(proc)

    # create new context since we forked
    messaging.reset_context()

    # add daemon name tag to logs
    cloudlog.bind(daemon=name)
    sentry.set_tag("daemon", name)

    # exec the process
    mod.main()
  except KeyboardInterrupt:
    cloudlog.warning(f"child {proc} got SIGINT")
  except Exception:
    # can't install the crash handler because sys.excepthook doesn't play nice
    # with threads, so catch it here.
    sentry.capture_exception()
    raise


def nativelauncher(pargs: list[str], cwd: str, name: str) -> None:
  os.environ['MANAGER_DAEMON'] = name

  # exec the process
  os.chdir(cwd)
  os.execvp(pargs[0], pargs)


# Forking the live manager once a drive is under way can leave it spinning in the kernel with no child (comma 4, kernel
# 4.9; ported from WIP-FR bfde39c9). The burst of forks that starts a drive has not done it. A process that may start again
# during a drive (exec_in_drive) is therefore executed directly after that burst: Popen uses vfork, which does not copy the
# manager's memory map.
ONROAD_FORK_WINDOW_S = 5.0
_onroad_since: float | None = None


def fork_window_over(started: bool) -> bool:
  """Whether a drive is under way and past its starting burst. Asked once per ensure_running()."""
  global _onroad_since
  if not started:
    _onroad_since = None
    return False
  if _onroad_since is None:
    _onroad_since = time.monotonic()
  return time.monotonic() - _onroad_since > ONROAD_FORK_WINDOW_S


class ExecProcess:
  """A program the manager executes without forking itself, with the parts of multiprocessing.Process it uses."""
  def __init__(self, name: str, args: list[str]):
    self.name = name
    self._popen: subprocess.Popen | None = None
    try:
      # No preexec_fn: Popen would fork. restore_signals: a Python parent ignores SIGPIPE, as a forked child does.
      self._popen = subprocess.Popen(args, env={**os.environ, 'MANAGER_DAEMON': name}, stdin=subprocess.DEVNULL,
                                     restore_signals=False)
    except OSError:
      cloudlog.exception(f"could not execute {name}")   # reads as a child that exited at once

  @property
  def pid(self) -> int | None:
    return self._popen.pid if self._popen is not None else None

  @property
  def exitcode(self) -> int | None:
    return self._popen.poll() if self._popen is not None else 1

  def is_alive(self) -> bool:
    return self.exitcode is None

  def join(self, timeout: float | None = None) -> None:
    if self._popen is not None:
      try:
        self._popen.wait(timeout)
      except subprocess.TimeoutExpired:
        pass


def exec_launcher(proc: str, name: str) -> None:
  """launcher() in a fresh interpreter. A forked child has the manager's SIGTERM handler: exit through Python's cleanup."""
  signal.signal(signal.SIGTERM, lambda signum, frame: sys.exit(1))
  launcher(proc, name)


def exec_python(module: str, name: str) -> ExecProcess:
  return ExecProcess(name, [sys.executable, '-c', f"from {__name__} import exec_launcher; exec_launcher({module!r}, {name!r})"])


def join_process(process: Process | ExecProcess, timeout: float) -> None:
  # Process().join(timeout) will hang due to a python 3 bug: https://bugs.python.org/issue28382
  # We have to poll the exitcode instead
  t = time.monotonic()
  while time.monotonic() - t < timeout and process.exitcode is None:
    time.sleep(0.001)


class ManagerProcess(ABC):
  daemon = False
  sigkill = False
  should_run: Callable[[bool, Params, car.CarParams], bool]
  proc: Process | ExecProcess | None = None
  enabled = True
  name = ""
  shutting_down = False
  shutting_down_since = 0.0
  stop_in_background = False   # being stopped by stop_without_waiting()
  restart_if_crash = False
  exec_in_drive = False   # may start again during a drive, then without forking the manager
  avoid_fork = False      # set by ensure_running() before each start

  @abstractmethod
  def prepare(self) -> None:
    pass

  @abstractmethod
  def start(self) -> None:
    pass

  def restart(self) -> None:
    self.stop(sig=signal.SIGKILL)
    self.start()

  def stop(self, retry: bool = True, block: bool = True, sig: signal.Signals | None = None) -> int | None:
    if self.proc is None:
      return None

    if self.proc.exitcode is None:
      if not self.shutting_down:
        cloudlog.info(f"killing {self.name}")
        if sig is None:
          sig = signal.SIGKILL if self.sigkill else signal.SIGINT
        self.signal(sig)
        self.shutting_down = True
        self.shutting_down_since = time.monotonic()

        if not block:
          return None

      join_process(self.proc, 5)

      # If process failed to die send SIGKILL
      if self.proc.exitcode is None and retry:
        cloudlog.info(f"killing {self.name} with SIGKILL")
        self.signal(signal.SIGKILL)
        self.proc.join()

    ret = self.proc.exitcode
    cloudlog.info(f"{self.name} is dead with {ret}")

    if self.proc.exitcode is not None:
      self.shutting_down = False
      self.stop_in_background = False
      self.proc = None

    return ret

  def stop_without_waiting(self, kill_after: float = 8.0) -> None:
    """Asked every loop until the process is gone. stop(block=False) waits for it when asked a second time, which would
    hold up the manager's loop while modeld closes its GPU (system/manager/parked_model.py)."""
    if self.proc is None:
      return
    self.stop_in_background = True
    if self.proc.exitcode is not None or not self.shutting_down:
      self.stop(block=False)
    elif time.monotonic() - self.shutting_down_since > kill_after:
      cloudlog.error(f"{self.name} did not stop, killing it")
      self.signal(signal.SIGKILL)
      self.shutting_down_since = time.monotonic()

  def kill_without_waiting(self) -> None:
    if self.proc is None:
      return
    self.stop_in_background = True   # ensure_running starts it again, if it should run, once it is gone
    if self.shutting_down:
      self.signal(signal.SIGKILL)
    else:
      self.stop(block=False, sig=signal.SIGKILL)

  def signal(self, sig: int) -> None:
    if self.proc is None:
      return

    # Don't signal if already exited
    if self.proc.exitcode is not None and self.proc.pid is not None:
      return

    # Can't signal if we don't have a pid
    if self.proc.pid is None:
      return

    cloudlog.info(f"sending signal {sig} to {self.name}")
    os.kill(self.proc.pid, sig)

  def get_process_state_msg(self):
    state = log.ManagerState.ProcessState.new_message()
    state.name = self.name
    if self.proc:
      state.running = self.proc.is_alive()
      state.shouldBeRunning = self.proc is not None and not self.shutting_down
      state.pid = self.proc.pid or 0
      state.exitCode = self.proc.exitcode or 0
    return state


class NativeProcess(ManagerProcess):
  def __init__(self, name, cwd, cmdline, should_run, enabled=True, sigkill=False):
    self.name = name
    self.cwd = cwd
    self.cmdline = cmdline
    self.should_run = should_run
    self.enabled = enabled
    self.sigkill = sigkill
    self.launcher = nativelauncher

  def prepare(self) -> None:
    pass

  def start(self) -> None:
    # In case we only tried a non blocking stop we need to stop it before restarting
    if self.shutting_down:
      self.stop()

    if self.proc is not None:
      return

    cwd = os.path.join(BASEDIR, self.cwd)
    cloudlog.info(f"starting process {self.name}")
    self.proc = Process(name=self.name, target=self.launcher, args=(self.cmdline, cwd, self.name))
    self.proc.start()
    self.shutting_down = False


class PythonProcess(ManagerProcess):
  def __init__(self, name, module, should_run, enabled=True, sigkill=False, restart_if_crash=False, exec_in_drive=False):
    self.name = name
    self.module = module
    self.exec_in_drive = exec_in_drive
    self.should_run = should_run
    self.enabled = enabled
    self.sigkill = sigkill
    self.launcher = launcher
    self.restart_if_crash = restart_if_crash

  def prepare(self) -> None:
    if self.enabled:
      cloudlog.info(f"preimporting {self.module}")
      try:
        importlib.import_module(self.module)
      except Exception as e:
        print(f"failed to import {self.module}: {e}")

  def start(self) -> None:
    # In case we only tried a non blocking stop we need to stop it before restarting
    if self.shutting_down:
      self.stop()

    if self.proc is not None:
      return

    # TODO: this is just a workaround for this tinygrad check:
    # https://github.com/tinygrad/tinygrad/blob/ac9c96dae1656dc220ee4acc39cef4dd449aa850/tinygrad/device.py#L26
    name = self.name if "modeld" not in self.name else "MainProcess"

    cloudlog.info(f"starting python {self.module}")
    if self.exec_in_drive and self.avoid_fork:
      self.proc = exec_python(self.module, self.name)
    else:
      self.proc = Process(name=name, target=self.launcher, args=(self.module, self.name))
      self.proc.start()
    self.shutting_down = False


class DaemonProcess(ManagerProcess):
  """Python process that has to stay running across manager restart.
  This is used for athena so you don't lose SSH access when restarting manager."""
  def __init__(self, name, module, param_name, enabled=True):
    self.name = name
    self.module = module
    self.param_name = param_name
    self.enabled = enabled
    self.params = None

  @staticmethod
  def should_run(started, params, CP):
    return True

  def prepare(self) -> None:
    pass

  def start(self) -> None:
    if self.params is None:
      self.params = Params()

    pid = self.params.get(self.param_name)
    if pid is not None:
      try:
        os.kill(int(pid), 0)
        with open(f'/proc/{pid}/cmdline') as f:
          if self.module in f.read():
            # daemon is running
            return
      except (OSError, FileNotFoundError):
        # process is dead
        pass

    cloudlog.info(f"starting daemon {self.name}")
    proc = subprocess.Popen(['python', '-m', self.module],
                               stdin=open('/dev/null'),
                               stdout=open('/dev/null', 'w'),
                               stderr=open('/dev/null', 'w'),
                               preexec_fn=os.setpgrp)

    self.params.put(self.param_name, proc.pid)

  def stop(self, retry=True, block=True, sig=None) -> None:
    pass


def ensure_running(procs: ValuesView[ManagerProcess], started: bool, params=None, CP: car.CarParams=None,
                   not_run: list[str] | None=None, held: Collection[str]=()) -> list[ManagerProcess]:
  """held: processes kept stopped for now, without waiting for them to exit."""
  if not_run is None:
    not_run = []

  late = fork_window_over(started)
  running = []
  for p in procs:
    p.avoid_fork = late
    if p.name in held:
      p.stop_without_waiting()
      continue

    if p.proc is not None and p.proc.exitcode is not None:
      p.avoid_fork = started   # what died in a drive is not forked again either, also early on
      p.stop(block=False)
    elif p.stop_in_background or (started and p.exec_in_drive and p.shutting_down):
      p.stop_without_waiting()   # started again, if it should run, once the old one is gone: start() would wait for it
      if p.proc is not None:
        continue

    if p.enabled and p.name not in not_run and p.should_run(started, params, CP):
      if p.restart_if_crash and p.proc is not None and not p.proc.is_alive():
        cloudlog.error(f'Restarting {p.name} (exitcode {p.proc.exitcode})')
        p.restart()
      running.append(p)
    elif started and p.exec_in_drive:
      p.stop_without_waiting()
    else:
      p.stop(block=False)

  for p in running:
    p.start()

  return running
