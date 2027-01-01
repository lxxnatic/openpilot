#!/usr/bin/env python3
"""Immutable stdlib-only boot launcher with automatic rollback for Jetson Cluster HUD auto-sync.

Installed outside /opt/lxxnatic-cluster/app (at /opt/lxxnatic-cluster/run_cluster_host.py) and
intentionally imports nothing from app/ so a faulty synced update can never break rollback.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys

SYNC_SUBDIRS: tuple[str, ...] = (
  "selfdrive/carrot/cluster",
  "tools/jetson_cluster",
)
PENDING_SYNC_FILE = ".sync_pending.json"
REJECTED_SYNC_FILE = ".sync_rejected.json"
PREV_SYNC_DIR = ".sync_prev"
MAX_PENDING_ATTEMPTS = 2
MAX_REJECTED_HASHES = 16


def _write_json_atomic(path: Path, payload: dict[str, object]) -> None:
  tmp_path = path.with_name(f"{path.name}.tmp.{os.getpid()}")
  tmp_path.write_text(json.dumps(payload, separators=(",", ":"), sort_keys=True), encoding="utf-8")
  os.replace(tmp_path, path)


def _record_rejected_hash(app_root: Path, target_hash: str) -> None:
  if not target_hash:
    return
  rejected_path = app_root / REJECTED_SYNC_FILE
  ordered: list[str] = []
  if rejected_path.is_file():
    try:
      data = json.loads(rejected_path.read_text(encoding="utf-8"))
      items = data.get("rejected_hashes") if isinstance(data, dict) else None
      if isinstance(items, list):
        ordered = [str(h) for h in items if isinstance(h, str) and h and h != target_hash]
    except (OSError, ValueError):
      ordered = []
  ordered.append(target_hash)
  if len(ordered) > MAX_REJECTED_HASHES:
    ordered = ordered[-MAX_REJECTED_HASHES:]
  _write_json_atomic(rejected_path, {"rejected_hashes": ordered})


def resolve_app_root(script_path: Path | None = None) -> Path:
  """Locate the Jetson cluster app root containing selfdrive/carrot/cluster and tools/jetson_cluster."""
  env_root = os.environ.get("JETSON_HUD_APP_ROOT", "").strip()
  if env_root:
    return Path(env_root)
  here = (script_path or Path(__file__)).resolve().parent
  if (here / "app" / "tools" / "jetson_cluster" / "jetson_cluster_host.py").is_file():
    return here / "app"
  if (here / "jetson_cluster_host.py").is_file():
    return here.parents[1]
  return Path("/opt/lxxnatic-cluster/app")


def prepare_boot(app_root: Path) -> str:
  """Track pending sync boot attempts and roll back to .sync_prev after repeated failures."""
  pending_path = app_root / PENDING_SYNC_FILE
  if not pending_path.is_file():
    return "normal"

  try:
    data = json.loads(pending_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
      raise ValueError("pending sync metadata is not a JSON object")
    attempts = int(data.get("attempts", 0))
    target_hash = str(data.get("target_hash", ""))
  except (OSError, ValueError, TypeError):
    try:
      pending_path.unlink()
    except OSError:
      pass
    return "normal"

  if attempts >= MAX_PENDING_ATTEMPTS:
    print(
      f"[run_cluster_host] HUD update {target_hash[:12] or 'unknown'} failed {attempts} boot attempts; rolling back to .sync_prev",
      flush=True,
    )
    prev_dir = app_root / PREV_SYNC_DIR
    failed_dir = app_root / f".sync_failed.{os.getpid()}"
    for sub in SYNC_SUBDIRS:
      prev_sub = prev_dir / sub
      live_sub = app_root / sub
      if not prev_sub.is_dir():
        continue
      live_sub.parent.mkdir(parents=True, exist_ok=True)
      if live_sub.exists():
        moved = failed_dir / sub
        moved.parent.mkdir(parents=True, exist_ok=True)
        os.rename(live_sub, moved)
      os.rename(prev_sub, live_sub)
    if failed_dir.exists():
      shutil.rmtree(failed_dir, ignore_errors=True)
    if prev_dir.exists():
      shutil.rmtree(prev_dir, ignore_errors=True)
    _record_rejected_hash(app_root, target_hash)
    try:
      pending_path.unlink()
    except OSError:
      pass
    return "rolled_back"

  next_attempt = attempts + 1
  data["attempts"] = next_attempt
  _write_json_atomic(pending_path, data)
  print(
    f"[run_cluster_host] starting pending HUD update {target_hash[:12] or 'unknown'} (attempt {next_attempt}/{MAX_PENDING_ATTEMPTS})",
    flush=True,
  )
  return "pending_attempt"


def main() -> None:
  app_root = resolve_app_root()
  prepare_boot(app_root)
  host_script = app_root / "tools" / "jetson_cluster" / "jetson_cluster_host.py"
  os.execv(sys.executable, [sys.executable, str(host_script), *sys.argv[1:]])


if __name__ == "__main__":
  main()
