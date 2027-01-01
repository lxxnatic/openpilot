"""Unit tests for Comma -> Jetson USB-NCM automatic HUD code sync and rollback launcher."""
from __future__ import annotations

import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import socket
import sys
import tarfile
import threading
import time
import types

import pytest

BUNDLE = Path(__file__).resolve().parents[1]
ROOT = BUNDLE.parents[2]
JETSON_TOOLS = ROOT / "tools" / "jetson_cluster"
for _p in (BUNDLE, JETSON_TOOLS, ROOT):
  if str(_p) not in sys.path:
    sys.path.insert(0, str(_p))

import cluster_jetson_protocol as PROTO
import cluster_jetson_sync as SYNC


def _load_launcher_module():
  spec = importlib.util.spec_from_file_location("_run_cluster_host_test", JETSON_TOOLS / "run_cluster_host.py")
  mod = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(mod)
  return mod


def _load_jetson_host_module(monkeypatch):
  if importlib.util.find_spec("cluster_renderer") is None:
    fake_renderer = types.ModuleType("cluster_renderer")
    fake_renderer.ClusterUiRenderer = object
    monkeypatch.setitem(sys.modules, "cluster_renderer", fake_renderer)
  else:
    try:
      import cluster_renderer  # noqa: F401
    except Exception:
      fake_renderer = types.ModuleType("cluster_renderer")
      fake_renderer.ClusterUiRenderer = object
      monkeypatch.setitem(sys.modules, "cluster_renderer", fake_renderer)

  spec = importlib.util.spec_from_file_location("_jetson_cluster_host_sync_test", JETSON_TOOLS / "jetson_cluster_host.py")
  mod = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(mod)
  return mod


def _load_comma_bridge_module(monkeypatch):
  monkeypatch.setitem(sys.modules, "openpilot.common.params", types.SimpleNamespace(Params=object))
  spec = importlib.util.spec_from_file_location("_jetson_cluster_comma_sync_test", ROOT / "selfdrive" / "carrot" / "jetson_cluster.py")
  mod = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(mod)
  return mod


def _copy_real_sync_tree(dst_root: Path) -> None:
  for rel, src in SYNC.iter_sync_files(ROOT):
    dst = dst_root / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def _make_minimal_tree(root: Path, marker: str = "v1") -> None:
  for rel in SYNC.REQUIRED_SYNC_FILES:
    src = ROOT / rel
    dst = root / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
  marker_file = root / "selfdrive" / "carrot" / "cluster" / "sync_marker.py"
  marker_file.write_text(f"VERSION = {marker!r}\n", encoding="utf-8")


def _build_raw_tar_gz(entries: list[tuple[str, bytes, int, int]]) -> bytes:
  """Build a raw tar.gz with arbitrary member names/types: (name, data, type_flag, mode)."""
  buf = io.BytesIO()
  with tarfile.open(fileobj=buf, mode="w:gz") as tf:
    for name, data, type_flag, mode in entries:
      info = tarfile.TarInfo(name=name)
      info.type = type_flag
      info.mode = mode
      if type_flag == tarfile.SYMTYPE:
        info.linkname = data.decode("utf-8")
        info.size = 0
        tf.addfile(info)
      else:
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
  return buf.getvalue()


def test_sync_protocol_roundtrips_and_validation():
  s1, s2 = socket.socketpair()
  try:
    h_old = "1" * 64
    h_new = "a" * 64
    raw_bundle = b"\x1f\x8b\x08\x00fake-tar-gz"

    PROTO.send_frame(s1, PROTO.MSG_SYNC_INFO, PROTO.pack_sync_info(h_new, 48))
    PROTO.send_frame(s2, PROTO.MSG_SYNC_REQUEST, PROTO.pack_sync_request(h_old, h_new))
    PROTO.send_frame(s1, PROTO.MSG_SYNC_BUNDLE, PROTO.pack_sync_bundle(h_new, raw_bundle))

    kind, payload = PROTO.read_frame(s2)
    assert kind == PROTO.MSG_SYNC_INFO
    assert PROTO.unpack_sync_info(payload) == (h_new, 48)

    kind, payload = PROTO.read_frame(s1)
    assert kind == PROTO.MSG_SYNC_REQUEST
    assert PROTO.unpack_sync_request(payload) == (h_old, h_new)

    kind, payload = PROTO.read_frame(s2)
    assert kind == PROTO.MSG_SYNC_BUNDLE
    assert PROTO.unpack_sync_bundle(payload) == (h_new, raw_bundle)
  finally:
    s1.close()
    s2.close()

  with pytest.raises(ValueError):
    PROTO.pack_sync_bundle("short", b"abc")
  with pytest.raises(ValueError):
    PROTO.pack_sync_bundle("z" * 64, b"abc")
  with pytest.raises(ValueError):
    PROTO.unpack_sync_bundle(b"too-short")
  with pytest.raises(ValueError):
    PROTO.unpack_sync_info(b"[]")
  with pytest.raises(ValueError):
    PROTO.unpack_sync_request(b"123")


def test_sync_manifest_hash_parity_exclusions_and_exec_bit(tmp_path):
  tree = tmp_path / "app"
  _make_minimal_tree(tree, "v1")
  script = tree / "tools" / "jetson_cluster" / "helper.sh"
  script.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
  os.chmod(script, 0o644)

  # Ignored directories and files must not affect hash or bundle
  (tree / "selfdrive" / "carrot" / "cluster" / "__pycache__").mkdir(parents=True)
  (tree / "selfdrive" / "carrot" / "cluster" / "__pycache__" / "junk.pyc").write_bytes(b"123")
  (tree / "selfdrive" / "carrot" / "cluster" / "tests").mkdir(parents=True)
  (tree / "selfdrive" / "carrot" / "cluster" / "tests" / "test_ignored.py").write_text("x = 1\n", encoding="utf-8")
  (tree / "tools" / "jetson_cluster" / "note.bak").write_text("bak\n", encoding="utf-8")
  (tree / ".sync_pending.json").write_text("{}", encoding="utf-8")

  h1, n1 = SYNC.compute_sync_manifest_summary(tree)
  os.chmod(script, 0o755)
  h2, n2 = SYNC.compute_sync_manifest_summary(tree)
  assert h1 == h2 and n1 == n2

  bh, bn, tar_bytes = SYNC.build_sync_bundle(tree)
  assert (bh, bn) == (h1, n1)
  with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:gz") as tf:
    names = {m.name for m in tf.getmembers()}
    assert "tools/jetson_cluster/helper.sh" in names
    assert all("__pycache__" not in name and "/tests/" not in name and not name.endswith(".bak") for name in names)
    helper_info = tf.getmember("tools/jetson_cluster/helper.sh")
    assert helper_info.mode == 0o755


def test_apply_sync_bundle_end_to_end_and_state_files(tmp_path):
  app_root = tmp_path / "jetson_app"
  comma_root = tmp_path / "comma_repo"
  _copy_real_sync_tree(app_root)
  _copy_real_sync_tree(comma_root)

  # Add a stale file in v1, remove it in v2, modify one file, add one new file
  old_file = app_root / "selfdrive" / "carrot" / "cluster" / "obsolete_v1.py"
  old_file.write_text("OBSOLETE = True\n", encoding="utf-8")
  v1_hash, _ = SYNC.compute_sync_manifest_summary(app_root)

  new_file = comma_root / "selfdrive" / "carrot" / "cluster" / "added_v2.py"
  new_file.write_text("ADDED = 42\n", encoding="utf-8")
  mod_file = comma_root / "tools" / "jetson_cluster" / "jetson_road_video.py"
  mod_file.write_text(mod_file.read_text(encoding="utf-8") + "\n# sync marker v2\n", encoding="utf-8")

  v2_hash, _, bundle_bytes = SYNC.build_sync_bundle(comma_root)
  assert v1_hash != v2_hash

  SYNC.apply_sync_bundle(app_root, v2_hash, bundle_bytes, prev_hash=v1_hash, run_import_check=True)

  assert not old_file.exists()
  assert (app_root / "selfdrive" / "carrot" / "cluster" / "added_v2.py").read_text(encoding="utf-8") == "ADDED = 42\n"
  assert "# sync marker v2" in (app_root / "tools" / "jetson_cluster" / "jetson_road_video.py").read_text(encoding="utf-8")
  after_hash, _ = SYNC.compute_sync_manifest_summary(app_root)
  assert after_hash == v2_hash

  assert (app_root / SYNC.PREV_SYNC_DIR / "selfdrive" / "carrot" / "cluster" / "obsolete_v1.py").is_file()
  pending = json.loads((app_root / SYNC.PENDING_SYNC_FILE).read_text(encoding="utf-8"))
  assert pending["target_hash"] == v2_hash
  assert pending["prev_hash"] == v1_hash
  assert pending["attempts"] == 0
  assert not any(p.name.startswith(".sync_stage.") for p in tmp_path.iterdir())


def test_apply_sync_bundle_rejections_leave_live_tree_untouched(tmp_path):
  app_root = tmp_path / "app"
  _make_minimal_tree(app_root, "v1")
  v1_hash, _ = SYNC.compute_sync_manifest_summary(app_root)

  # 1. Hash mismatch
  src_ok = tmp_path / "src_ok"
  _make_minimal_tree(src_ok, "v2")
  _v2_hash, _, ok_bundle = SYNC.build_sync_bundle(src_ok)
  with pytest.raises(SYNC.SyncValidationError, match="hash mismatch"):
    SYNC.apply_sync_bundle(app_root, "b" * 64, ok_bundle, run_import_check=False)
  assert SYNC.compute_sync_manifest_summary(app_root)[0] == v1_hash

  # 2. Path traversal
  traversal_tar = _build_raw_tar_gz([
    ("../evil.py", b"x=1\n", tarfile.REGTYPE, 0o644),
  ])
  with pytest.raises(SYNC.SyncValidationError, match="unsafe archive path"):
    SYNC.apply_sync_bundle(app_root, "c" * 64, traversal_tar, run_import_check=False)
  assert not (tmp_path / "evil.py").exists()
  assert SYNC.compute_sync_manifest_summary(app_root)[0] == v1_hash

  # 3. Symlink member
  symlink_tar = _build_raw_tar_gz([
    ("selfdrive/carrot/cluster/link.py", b"/etc/passwd", tarfile.SYMTYPE, 0o777),
  ])
  with pytest.raises(SYNC.SyncValidationError, match="unsupported tar member type"):
    SYNC.apply_sync_bundle(app_root, "d" * 64, symlink_tar, run_import_check=False)
  assert SYNC.compute_sync_manifest_summary(app_root)[0] == v1_hash

  # 4. Syntax error
  src_syntax = tmp_path / "src_syntax"
  _make_minimal_tree(src_syntax, "bad_syntax")
  (src_syntax / "selfdrive" / "carrot" / "cluster" / "broken.py").write_text("def oops(:\n", encoding="utf-8")
  bad_syntax_hash, _, bad_syntax_bundle = SYNC.build_sync_bundle(src_syntax)
  with pytest.raises(SYNC.SyncValidationError, match="syntax check failed"):
    SYNC.apply_sync_bundle(app_root, bad_syntax_hash, bad_syntax_bundle, run_import_check=False)
  assert SYNC.compute_sync_manifest_summary(app_root)[0] == v1_hash

  # 5. Import smoke check failure
  src_import = tmp_path / "src_import"
  _make_minimal_tree(src_import, "bad_import")
  (src_import / "selfdrive" / "carrot" / "cluster" / "bad_mod.py").write_text(
    "raise ImportError('missing runtime dep')\n", encoding="utf-8"
  )
  bad_import_hash, _, bad_import_bundle = SYNC.build_sync_bundle(src_import)
  with pytest.raises(SYNC.SyncValidationError, match="import smoke check failed"):
    SYNC.apply_sync_bundle(
      app_root,
      bad_import_hash,
      bad_import_bundle,
      run_import_check=True,
      smoke_modules=("bad_mod",),
    )
  assert SYNC.compute_sync_manifest_summary(app_root)[0] == v1_hash
  assert not any(p.name.startswith(".sync_stage.") for p in tmp_path.iterdir())


def test_can_auto_sync_guard(tmp_path):
  app_root = tmp_path / "app"
  _make_minimal_tree(app_root, "v1")
  assert SYNC.can_auto_sync(app_root) == (True, "ok")

  (app_root / ".git").mkdir()
  eligible, reason = SYNC.can_auto_sync(app_root)
  assert eligible is False and "git" in reason


def test_launcher_prepare_boot_rollback_and_healthy_confirmation(tmp_path):
  launcher = _load_launcher_module()
  app_root = tmp_path / "app"
  src_v2 = tmp_path / "v2"
  _make_minimal_tree(app_root, "v1")
  _make_minimal_tree(src_v2, "v2")
  v1_hash, _ = SYNC.compute_sync_manifest_summary(app_root)
  v2_hash, _, v2_bundle = SYNC.build_sync_bundle(src_v2)

  # Apply v2 -> repeated boot failures trigger rollback to v1 & reject v2
  SYNC.apply_sync_bundle(app_root, v2_hash, v2_bundle, prev_hash=v1_hash, run_import_check=False)
  assert launcher.prepare_boot(app_root) == "pending_attempt"
  assert json.loads((app_root / SYNC.PENDING_SYNC_FILE).read_text(encoding="utf-8"))["attempts"] == 1
  assert launcher.prepare_boot(app_root) == "pending_attempt"
  assert json.loads((app_root / SYNC.PENDING_SYNC_FILE).read_text(encoding="utf-8"))["attempts"] == 2
  assert launcher.prepare_boot(app_root) == "rolled_back"

  assert SYNC.compute_sync_manifest_summary(app_root)[0] == v1_hash
  assert not SYNC.has_pending_sync(app_root)
  assert SYNC.is_sync_hash_rejected(app_root, v2_hash) is True

  # Healthy confirmation clears pending state so next boot is normal
  src_v3 = tmp_path / "v3"
  _make_minimal_tree(src_v3, "v3")
  v3_hash, _, v3_bundle = SYNC.build_sync_bundle(src_v3)
  SYNC.apply_sync_bundle(app_root, v3_hash, v3_bundle, prev_hash=v1_hash, run_import_check=False)
  assert launcher.prepare_boot(app_root) == "pending_attempt"
  assert SYNC.mark_sync_healthy(app_root) is True
  assert launcher.prepare_boot(app_root) == "normal"
  assert SYNC.compute_sync_manifest_summary(app_root)[0] == v3_hash


def _start_fake_comma_server(comma_mod, remote_hash: str, remote_files: int, bundle_bytes: bytes):
  srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
  srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
  srv.bind(("127.0.0.1", 0))
  srv.listen(1)
  port = srv.getsockname()[1]
  events: dict[str, object] = {"requests": [], "bundle_sent": False}

  def _serve():
    try:
      srv.settimeout(5.0)
      conn, _ = srv.accept()
      with conn:
        conn.settimeout(0.5)
        PROTO.send_frame(conn, PROTO.MSG_SYNC_INFO, PROTO.pack_sync_info(remote_hash, remote_files))
        reader = comma_mod._StatusReader()
        conn.setblocking(False)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
          alive = reader.poll(conn)
          req = reader.pop_sync_request()
          if req is not None:
            events["requests"].append(req)
            conn.setblocking(True)
            conn.settimeout(5.0)
            PROTO.send_frame(conn, PROTO.MSG_SYNC_BUNDLE, PROTO.pack_sync_bundle(remote_hash, bundle_bytes))
            events["bundle_sent"] = True
            conn.setblocking(False)
          if not alive:
            break
          time.sleep(0.02)
    finally:
      srv.close()

  th = threading.Thread(target=_serve, daemon=True)
  th.start()
  return port, events, th


def test_bridge_client_sync_match_mismatch_and_rejected(tmp_path, monkeypatch):
  host_mod = _load_jetson_host_module(monkeypatch)
  comma_mod = _load_comma_bridge_module(monkeypatch)
  from jetson_road_video import JetsonRoadVideoHub

  app_root = tmp_path / "app"
  comma_root = tmp_path / "comma"
  _copy_real_sync_tree(app_root)
  _copy_real_sync_tree(comma_root)
  (comma_root / "selfdrive" / "carrot" / "cluster" / "sync_v2_tag.py").write_text("TAG = 'v2'\n", encoding="utf-8")

  v1_hash, v1_files = SYNC.compute_sync_manifest_summary(app_root)
  v2_hash, v2_files, v2_bundle = SYNC.build_sync_bundle(comma_root)

  # 1. Matching hash -> no sync request, no callback
  port, events, th = _start_fake_comma_server(comma_mod, v1_hash, v1_files, b"")
  applied: list[str] = []
  hub = JetsonRoadVideoHub()
  client = host_mod.CommaBridgeClient(
    "127.0.0.1", port, hub,
    app_root=app_root, auto_sync=True, local_sync_hash=v1_hash,
    on_sync_applied=applied.append,
  )
  client.start()
  time.sleep(0.25)
  client.close()
  th.join(timeout=3.0)
  assert events["requests"] == []
  assert applied == []

  # 2. Rejected hash -> skipped without requesting
  SYNC.record_rejected_sync_hash(app_root, v2_hash)
  port, events, th = _start_fake_comma_server(comma_mod, v2_hash, v2_files, v2_bundle)
  client = host_mod.CommaBridgeClient(
    "127.0.0.1", port, hub,
    app_root=app_root, auto_sync=True, local_sync_hash=v1_hash,
    on_sync_applied=applied.append,
  )
  client.start()
  time.sleep(0.25)
  client.close()
  th.join(timeout=3.0)
  assert events["requests"] == []
  assert applied == []

  # 3. Mismatched non-rejected hash -> requests bundle, applies, triggers callback
  (app_root / SYNC.REJECTED_SYNC_FILE).unlink()
  port, events, th = _start_fake_comma_server(comma_mod, v2_hash, v2_files, v2_bundle)
  done = threading.Event()

  def _on_applied(h: str) -> None:
    applied.append(h)
    done.set()

  client = host_mod.CommaBridgeClient(
    "127.0.0.1", port, hub,
    app_root=app_root, auto_sync=True, local_sync_hash=v1_hash,
    on_sync_applied=_on_applied,
  )
  client.start()
  assert done.wait(timeout=10.0), "expected auto-sync bundle to be requested and applied"
  client.close()
  th.join(timeout=3.0)
  hub.close()

  assert events["requests"] == [(v1_hash, v2_hash)]
  assert events["bundle_sent"] is True
  assert applied == [v2_hash]
  assert SYNC.compute_sync_manifest_summary(app_root)[0] == v2_hash
  assert SYNC.has_pending_sync(app_root) is True
