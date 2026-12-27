import ast
import io
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import openpilot.common.spinner as spinner_module
import openpilot.common.text_window as text_window_module


REPO_ROOT = Path(__file__).resolve().parents[2]


class FakePipe:
  def __init__(self, broken_pipe=False):
    self.broken_pipe = broken_pipe
    self.writes = []
    self.flushed = False
    self.closed = False

  def write(self, data):
    if self.broken_pipe:
      raise BrokenPipeError("broken pipe")
    self.writes.append(data)

  def flush(self):
    if self.broken_pipe:
      raise BrokenPipeError("broken pipe")
    self.flushed = True

  def close(self):
    self.closed = True


class FakeProcess:
  def __init__(self, returncode=None, broken_pipe=False):
    self.returncode = returncode
    self.stdin = FakePipe(broken_pipe=broken_pipe)
    self.killed = False
    self.terminated = False

  def poll(self):
    return self.returncode

  def kill(self):
    self.killed = True
    if self.returncode is None:
      self.returncode = -9

  def terminate(self):
    self.terminated = True
    if self.returncode is None:
      self.returncode = -15

  def communicate(self, timeout=None):
    if self.returncode is None:
      self.returncode = 0
    return b"", b""


class PopenFactory:
  def __init__(self, *processes):
    self.processes = list(processes)
    self.calls = []

  def __call__(self, *args, **kwargs):
    self.calls.append((args, kwargs))
    return self.processes.pop(0)


def test_spinner_uses_current_python_and_correct_cwd(monkeypatch):
  proc = FakeProcess()
  popen = PopenFactory(proc)
  monkeypatch.setattr(spinner_module.subprocess, "Popen", popen)

  spinner = spinner_module.Spinner()
  assert spinner.update("building") is True
  spinner.close()

  assert popen.calls[0][0][0] == [sys.executable, "./spinner.py"]
  assert popen.calls[0][1]["cwd"] == os.path.join(spinner_module.BASEDIR, "system", "ui")
  assert proc.stdin.writes == [b"building\n"]


def test_spinner_restarts_after_exit_and_replays_update(monkeypatch):
  exited_proc = FakeProcess(returncode=137)
  replacement_proc = FakeProcess()
  popen = PopenFactory(exited_proc, replacement_proc)
  monkeypatch.setattr(spinner_module.subprocess, "Popen", popen)

  spinner = spinner_module.Spinner()
  assert spinner.update("still building") is True
  spinner.close()

  assert len(popen.calls) == 2
  assert replacement_proc.stdin.writes == [b"still building\n"]


def test_spinner_restarts_after_broken_pipe(monkeypatch):
  broken_proc = FakeProcess(broken_pipe=True)
  replacement_proc = FakeProcess()
  popen = PopenFactory(broken_proc, replacement_proc)
  monkeypatch.setattr(spinner_module.subprocess, "Popen", popen)

  spinner = spinner_module.Spinner()
  assert spinner.update("recover") is True
  spinner.close()

  assert len(popen.calls) == 2
  assert replacement_proc.stdin.writes == [b"recover\n"]


def test_spinner_caps_restart_attempts(monkeypatch):
  procs = [FakeProcess(returncode=1) for _ in range(4)]
  popen = PopenFactory(*procs)
  monkeypatch.setattr(spinner_module.subprocess, "Popen", popen)

  spinner = spinner_module.Spinner()
  assert spinner.update("a") is True
  assert spinner.update("b") is True
  assert spinner.update("c") is False
  assert len(popen.calls) == spinner_module.Spinner.MAX_START_ATTEMPTS


def test_text_window_uses_stdin_for_large_error_text(monkeypatch):
  proc = FakeProcess()
  popen = PopenFactory(proc)
  monkeypatch.setattr(text_window_module.subprocess, "Popen", popen)

  big_text = "x" * 210_000
  with text_window_module.TextWindow(big_text) as tw:
    assert tw.text_proc is proc

  assert popen.calls[0][0][0] == [sys.executable, "./text.py", "--stdin"]
  assert popen.calls[0][1]["cwd"] == os.path.join(text_window_module.BASEDIR, "system", "ui")
  assert proc.stdin.writes == [big_text.encode("utf-8")]
  assert proc.stdin.flushed is True
  assert proc.stdin.closed is True


def test_text_window_wait_for_exit_returns_on_zero_and_nonzero(monkeypatch):
  for rc in (0, 1, -11):
    proc = FakeProcess(returncode=rc)
    monkeypatch.setattr(text_window_module.subprocess, "Popen", PopenFactory(proc))
    with text_window_module.TextWindow("err") as tw:
      tw.wait_for_exit()


def test_ui_text_load_text_from_args_and_truncation():
  source = (REPO_ROOT / "system/ui/text.py").read_text(encoding="utf-8")
  tree = ast.parse(source)
  nodes = [
    n for n in tree.body
    if (isinstance(n, ast.Assign) and any(getattr(t, "id", None) in ("DEMO_TEXT", "MAX_TEXT_CHARS") for t in n.targets))
    or (isinstance(n, ast.FunctionDef) and n.name == "_load_text_from_args")
  ]
  ns = {}
  exec(compile(ast.Module(body=nodes, type_ignores=[]), "<text>", "exec"), ns)
  load = ns["_load_text_from_args"]
  limit = ns["MAX_TEXT_CHARS"]

  assert load(["text.py"], io.StringIO("")) == ns["DEMO_TEXT"]
  assert load(["text.py", "inline"], io.StringIO("ignored")) == "inline"
  assert load(["text.py", "--stdin"], io.StringIO("from stdin")) == "from stdin"

  huge = "A" * 100 + "Z" * limit
  out = load(["text.py", "--stdin"], io.StringIO(huge))
  assert out.startswith("... (truncated)\n")
  assert out.endswith("Z" * limit)
  assert len(out) == len("... (truncated)\n") + limit


def test_build_remove_empty_build_outputs(tmp_path):
  source = (REPO_ROOT / "system/manager/build.py").read_text(encoding="utf-8")
  tree = ast.parse(source)
  fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "remove_empty_build_outputs")
  import stat
  ns = {"os": os, "stat": stat, "Path": Path}
  exec(compile(ast.Module(body=[fn], type_ignores=[]), "<build>", "exec"), ns)
  remove_empty = ns["remove_empty_build_outputs"]

  repo = tmp_path / "repo"
  repo.mkdir()
  for name in ("empty.o", "empty.os", "empty.a", "source.cc"):
    (repo / name).touch()
  (repo / "valid.o").write_bytes(b"obj")
  (repo / ".git").mkdir()
  (repo / ".git/keep.o").touch()
  external = tmp_path / "external"
  external.mkdir()
  (external / "keep.o").touch()
  (repo / "linked.o").symlink_to(external / "keep.o")

  assert remove_empty(repo) == 3
  for name in ("source.cc", "valid.o", ".git/keep.o", "linked.o"):
    assert (repo / name).exists(), name
  assert remove_empty(repo) == 0


def test_bootstrap_uis_use_lightweight_fonts():
  app_src = (REPO_ROOT / "system/ui/lib/application.py").read_text(encoding="utf-8")
  assert "def has_font(self, font_weight: FontWeight) -> bool:" in app_src
  assert "multilang.requires_unifont() and gui_app.has_font(FontWeight.DISPLAY)" in app_src
  assert "font_weights: Iterable[FontWeight] | None = None" in app_src

  spinner_src = (REPO_ROOT / "system/ui/spinner.py").read_text(encoding="utf-8")
  assert 'gui_app.init_window("Spinner", font_weights=(FontWeight.NORMAL, FontWeight.PRETENDARD))' in spinner_src

  tici_updater_src = (REPO_ROOT / "system/ui/tici_updater.py").read_text(encoding="utf-8")
  assert "font_weights=(" in tici_updater_src

  text_src = (REPO_ROOT / "system/ui/text.py").read_text(encoding="utf-8")
  assert 'gui_app.init_window("Text Viewer", font_weights=(FontWeight.NORMAL, FontWeight.PRETENDARD))' in text_src
