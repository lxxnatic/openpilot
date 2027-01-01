"""Stdlib-only code bundle hashing, safe extraction, verification, and atomic swap for Jetson HUD auto-sync.

Shared by comma (selfdrive/carrot/jetson_cluster.py) and Jetson (tools/jetson_cluster/jetson_cluster_host.py).
Compatible with Python 3.10+ (JetPack 6) and Python 3.12 (JetPack 7); zero third-party dependencies.
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tarfile
import time

SYNC_SUBDIRS: tuple[str, ...] = (
  "selfdrive/carrot/cluster",
  "tools/jetson_cluster",
)
EXCLUDED_DIR_NAMES = frozenset({
  "__pycache__",
  "tests",
  ".pytest_cache",
  ".mypy_cache",
  ".git",
})
EXCLUDED_FILE_SUFFIXES = (".pyc", ".pyo", ".tmp", ".orig", ".rej", ".swp", ".bak")
EXCLUDED_FILE_NAMES = frozenset({".DS_Store"})

PENDING_SYNC_FILE = ".sync_pending.json"
REJECTED_SYNC_FILE = ".sync_rejected.json"
PREV_SYNC_DIR = ".sync_prev"

MAX_SYNC_FILES = 1000
MAX_SYNC_UNCOMPRESSED_BYTES = 32 * 1024 * 1024
MAX_REJECTED_HASHES = 16

REQUIRED_SYNC_FILES: tuple[str, ...] = (
  "selfdrive/carrot/cluster/cluster_jetson_protocol.py",
  "selfdrive/carrot/cluster/cluster_jetson_sync.py",
  "tools/jetson_cluster/jetson_cluster_host.py",
)
SMOKE_IMPORT_CORE: tuple[str, ...] = (
  "cluster_config",
  "cluster_models",
  "cluster_jetson_protocol",
  "cluster_jetson_sync",
  "cluster_layout3",
  "cluster_map",
  "cluster_vector_tile",
  "jetson_road_video",
)
SMOKE_IMPORT_UI: tuple[str, ...] = (
  "cluster_renderer",
  "cluster_layout3_draw",
  "cluster_ar_draw",
  "cluster_park_draw",
  "jetson_cluster_host",
)


class SyncValidationError(RuntimeError):
  """Raised when a received sync bundle fails safety, integrity, syntax, or import verification."""


def iter_sync_files(root: Path) -> list[tuple[str, Path]]:
  """Return sorted (relative_posix, absolute_path) entries for synced subtrees."""
  files: list[tuple[str, Path]] = []
  for sub in SYNC_SUBDIRS:
    base = root / sub
    if not base.is_dir():
      continue
    for dirpath, dirnames, filenames in os.walk(base):
      dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_DIR_NAMES)
      for filename in sorted(filenames):
        if filename in EXCLUDED_FILE_NAMES or filename.endswith(EXCLUDED_FILE_SUFFIXES):
          continue
        full = Path(dirpath) / filename
        if full.is_symlink() or not full.is_file():
          continue
        rel = full.relative_to(root).as_posix()
        files.append((rel, full))
  files.sort(key=lambda item: item[0])
  return files


def _update_manifest_hash(hasher: "hashlib._Hash", rel_posix: str, data: bytes) -> None:
  digest = hashlib.sha256(data).hexdigest()
  hasher.update(f"{rel_posix}\0{len(data)}\0{digest}\n".encode("utf-8"))


def compute_sync_manifest_summary(root: Path) -> tuple[str, int]:
  """Compute deterministic (sha256_hex, file_count) ignoring file modes and mtimes."""
  files = iter_sync_files(root)
  if not files:
    return "", 0
  hasher = hashlib.sha256()
  for rel_posix, full_path in files:
    data = full_path.read_bytes()
    _update_manifest_hash(hasher, rel_posix, data)
  return hasher.hexdigest(), len(files)


def build_sync_bundle(root: Path) -> tuple[str, int, bytes]:
  """Build a deterministic gzipped tar bundle and return (sha256_hex, file_count, tar_gz_bytes)."""
  files = iter_sync_files(root)
  if not files:
    return "", 0, b""
  hasher = hashlib.sha256()
  buf = io.BytesIO()
  with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=6) as tf:
    for rel_posix, full_path in files:
      data = full_path.read_bytes()
      _update_manifest_hash(hasher, rel_posix, data)
      info = tarfile.TarInfo(name=rel_posix)
      info.size = len(data)
      info.mode = 0o755 if (full_path.stat().st_mode & 0o111) else 0o644
      info.mtime = 0
      info.uid = 0
      info.gid = 0
      info.uname = ""
      info.gname = ""
      tf.addfile(info, io.BytesIO(data))
  return hasher.hexdigest(), len(files), buf.getvalue()


def can_auto_sync(app_root: Path) -> tuple[bool, str]:
  """Return (eligible, reason) indicating whether app_root may be updated automatically."""
  if (app_root / ".git").exists():
    return False, "git checkout detected"
  for sub in SYNC_SUBDIRS:
    if not (app_root / sub).is_dir():
      return False, f"missing {sub}"
  if not os.access(app_root, os.W_OK) or not os.access(app_root.parent, os.W_OK):
    return False, "app_root not writable"
  return True, "ok"


def _write_json_atomic(path: Path, payload: dict[str, object]) -> None:
  tmp_path = path.with_name(f"{path.name}.tmp.{os.getpid()}")
  tmp_path.write_text(json.dumps(payload, separators=(",", ":"), sort_keys=True), encoding="utf-8")
  os.replace(tmp_path, path)


def has_pending_sync(app_root: Path) -> bool:
  return (app_root / PENDING_SYNC_FILE).is_file()


def mark_sync_healthy(app_root: Path) -> bool:
  pending_path = app_root / PENDING_SYNC_FILE
  if not pending_path.exists():
    return False
  try:
    pending_path.unlink()
  except FileNotFoundError:
    return False
  return True


def load_rejected_sync_hashes(app_root: Path) -> set[str]:
  rejected_path = app_root / REJECTED_SYNC_FILE
  if not rejected_path.is_file():
    return set()
  try:
    data = json.loads(rejected_path.read_text(encoding="utf-8"))
  except (OSError, ValueError):
    return set()
  items = data.get("rejected_hashes") if isinstance(data, dict) else None
  if not isinstance(items, list):
    return set()
  return {str(h) for h in items if isinstance(h, str) and h}


def is_sync_hash_rejected(app_root: Path, bundle_hash: str) -> bool:
  return bool(bundle_hash) and bundle_hash in load_rejected_sync_hashes(app_root)


def record_rejected_sync_hash(app_root: Path, bundle_hash: str) -> None:
  if not bundle_hash:
    return
  rejected_path = app_root / REJECTED_SYNC_FILE
  ordered: list[str] = []
  if rejected_path.is_file():
    try:
      data = json.loads(rejected_path.read_text(encoding="utf-8"))
      items = data.get("rejected_hashes") if isinstance(data, dict) else None
      if isinstance(items, list):
        ordered = [str(h) for h in items if isinstance(h, str) and h and h != bundle_hash]
    except (OSError, ValueError):
      ordered = []
  ordered.append(bundle_hash)
  if len(ordered) > MAX_REJECTED_HASHES:
    ordered = ordered[-MAX_REJECTED_HASHES:]
  _write_json_atomic(rejected_path, {"rejected_hashes": ordered})


def cleanup_stale_stage_dirs(parent_dir: Path, max_age_s: float = 60.0) -> None:
  if not parent_dir.is_dir():
    return
  now = time.time()
  try:
    entries = list(parent_dir.iterdir())
  except OSError:
    return
  for entry in entries:
    if not entry.name.startswith(".sync_stage."):
      continue
    try:
      age_s = now - entry.stat().st_mtime
    except OSError:
      continue
    if age_s >= max_age_s:
      shutil.rmtree(entry, ignore_errors=True)


def _validate_rel_member_path(name: str) -> PurePosixPath:
  if not name or name.startswith("/") or "\\" in name or "\x00" in name:
    raise SyncValidationError(f"invalid archive path: {name!r}")
  rel = PurePosixPath(name)
  if rel.is_absolute():
    raise SyncValidationError(f"absolute archive path rejected: {name!r}")
  parts = rel.parts
  if not parts or any(part in ("..", ".", "") for part in parts):
    raise SyncValidationError(f"unsafe archive path rejected: {name!r}")
  norm = rel.as_posix()
  allowed = any(norm == sub or norm.startswith(f"{sub}/") for sub in SYNC_SUBDIRS)
  if not allowed:
    raise SyncValidationError(f"archive path outside allowed sync subdirs: {name!r}")
  return rel


def _extract_bundle_safely(tar_gz_bytes: bytes, stage_dir: Path) -> int:
  file_count = 0
  total_bytes = 0
  try:
    tf_ctx = tarfile.open(fileobj=io.BytesIO(tar_gz_bytes), mode="r:gz")
  except (tarfile.TarError, OSError) as exc:
    raise SyncValidationError(f"invalid tar.gz bundle: {exc}") from exc

  with tf_ctx as tf:
    try:
      members = tf.getmembers()
    except (tarfile.TarError, OSError) as exc:
      raise SyncValidationError(f"corrupt tar archive: {exc}") from exc

    stage_resolved = stage_dir.resolve()
    for member in members:
      rel = _validate_rel_member_path(member.name)
      if not (member.isfile() or member.isdir()):
        raise SyncValidationError(f"unsupported tar member type rejected: {member.name!r}")
      dst = stage_dir.joinpath(*rel.parts)
      dst_resolved = dst.resolve(strict=False)
      try:
        dst_resolved.relative_to(stage_resolved)
      except ValueError as exc:
        raise SyncValidationError(f"archive path escapes staging dir: {member.name!r}") from exc

      if member.isdir():
        dst.mkdir(parents=True, exist_ok=True)
        continue

      file_count += 1
      if file_count > MAX_SYNC_FILES:
        raise SyncValidationError(f"bundle exceeds max file count ({MAX_SYNC_FILES})")
      if member.size < 0:
        raise SyncValidationError(f"negative file size in archive: {member.name!r}")
      total_bytes += member.size
      if total_bytes > MAX_SYNC_UNCOMPRESSED_BYTES:
        raise SyncValidationError(f"bundle exceeds max uncompressed size ({MAX_SYNC_UNCOMPRESSED_BYTES} bytes)")

      src_obj = tf.extractfile(member)
      if src_obj is None:
        raise SyncValidationError(f"failed to extract member: {member.name!r}")
      dst.parent.mkdir(parents=True, exist_ok=True)
      with src_obj, dst.open("wb") as out_f:
        shutil.copyfileobj(src_obj, out_f)
      os.chmod(dst, 0o755 if (member.mode & 0o111) else 0o644)

  for required in REQUIRED_SYNC_FILES:
    if not (stage_dir / required).is_file():
      raise SyncValidationError(f"required file missing from bundle: {required}")
  return file_count


def _verify_stage_syntax(stage_dir: Path) -> None:
  for sub in SYNC_SUBDIRS:
    base = stage_dir / sub
    if not base.is_dir():
      continue
    for py_path in sorted(base.rglob("*.py")):
      try:
        source = py_path.read_bytes()
        compile(source, str(py_path), "exec")
      except (OSError, SyntaxError, ValueError) as exc:
        raise SyncValidationError(f"syntax check failed for {py_path.relative_to(stage_dir)}: {exc}") from exc


def _verify_stage_imports(
  stage_dir: Path,
  python_executable: str | None = None,
  modules: tuple[str, ...] | None = None,
  timeout_s: float = 15.0,
) -> None:
  if modules is None:
    target_modules = list(SMOKE_IMPORT_CORE)
    if importlib.util.find_spec("pyray") is not None:
      target_modules.extend(SMOKE_IMPORT_UI)
  else:
    target_modules = list(modules)
  if not target_modules:
    return

  env = os.environ.copy()
  env["PYTHONPATH"] = os.pathsep.join([
    str(stage_dir / "selfdrive" / "carrot" / "cluster"),
    str(stage_dir / "tools" / "jetson_cluster"),
    str(stage_dir),
  ])
  env["PYTHONDONTWRITEBYTECODE"] = "1"

  script = (
    "import importlib, json, sys\n"
    "for mod in json.loads(sys.argv[1]):\n"
    "  importlib.import_module(mod)\n"
  )
  try:
    result = subprocess.run(
      [python_executable or sys.executable, "-c", script, json.dumps(target_modules)],
      cwd=str(stage_dir),
      env=env,
      stdout=subprocess.PIPE,
      stderr=subprocess.PIPE,
      text=True,
      timeout=timeout_s,
      check=False,
    )
  except subprocess.TimeoutExpired as exc:
    raise SyncValidationError(f"import smoke check timed out after {timeout_s}s") from exc
  except OSError as exc:
    raise SyncValidationError(f"import smoke check failed to spawn: {exc}") from exc

  if result.returncode != 0:
    detail = (result.stderr or result.stdout or "").strip()
    if len(detail) > 600:
      detail = detail[-600:]
    raise SyncValidationError(f"import smoke check failed: {detail or f'exit {result.returncode}'}")


def _is_valid_sha256_hex(value: str) -> bool:
  if len(value) != 64:
    return False
  try:
    bytes.fromhex(value)
  except ValueError:
    return False
  return True


def apply_sync_bundle(
  app_root: Path,
  expected_hash: str,
  tar_gz_bytes: bytes,
  *,
  prev_hash: str = "",
  run_import_check: bool = True,
  smoke_modules: tuple[str, ...] | None = None,
) -> Path:
  """Validate tar_gz_bytes against expected_hash and atomically swap into app_root."""
  cleanup_stale_stage_dirs(app_root.parent)
  if not _is_valid_sha256_hex(expected_hash):
    raise SyncValidationError(f"invalid expected hash: {expected_hash!r}")
  if not tar_gz_bytes:
    raise SyncValidationError("empty sync bundle")

  stage_dir = app_root.parent / f".sync_stage.{os.getpid()}.{int(time.time() * 1000)}"
  stage_dir.mkdir(parents=True, exist_ok=False)
  backup_tmp = app_root / f".sync_prev.tmp.{os.getpid()}"
  try:
    _extract_bundle_safely(tar_gz_bytes, stage_dir)
    actual_hash, _file_count = compute_sync_manifest_summary(stage_dir)
    if actual_hash != expected_hash:
      raise SyncValidationError(f"manifest hash mismatch: expected {expected_hash[:12]}, got {actual_hash[:12]}")
    _verify_stage_syntax(stage_dir)
    if run_import_check:
      _verify_stage_imports(stage_dir, modules=smoke_modules)

    if backup_tmp.exists():
      shutil.rmtree(backup_tmp, ignore_errors=True)
    backup_tmp.mkdir(parents=True, exist_ok=True)

    swapped: list[tuple[Path, Path, bool]] = []
    try:
      for sub in SYNC_SUBDIRS:
        dst = app_root / sub
        src = stage_dir / sub
        bak = backup_tmp / sub
        if not src.is_dir():
          raise SyncValidationError(f"staged subdir missing: {sub}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        bak.parent.mkdir(parents=True, exist_ok=True)
        had_existing = dst.exists()
        if had_existing:
          os.rename(dst, bak)
        os.rename(src, dst)
        swapped.append((dst, bak, had_existing))
    except Exception:
      for dst, bak, had_existing in reversed(swapped):
        if dst.exists():
          rollback_dst = stage_dir / dst.relative_to(app_root)
          rollback_dst.parent.mkdir(parents=True, exist_ok=True)
          try:
            os.rename(dst, rollback_dst)
          except OSError:
            shutil.rmtree(dst, ignore_errors=True)
        if had_existing and bak.exists():
          os.rename(bak, dst)
      shutil.rmtree(backup_tmp, ignore_errors=True)
      raise

    prev_dir = app_root / PREV_SYNC_DIR
    old_prev = app_root / f".sync_prev.old.{os.getpid()}"
    if old_prev.exists():
      shutil.rmtree(old_prev, ignore_errors=True)
    if prev_dir.exists():
      os.rename(prev_dir, old_prev)
    os.rename(backup_tmp, prev_dir)
    if old_prev.exists():
      shutil.rmtree(old_prev, ignore_errors=True)

    _write_json_atomic(
      app_root / PENDING_SYNC_FILE,
      {
        "target_hash": expected_hash,
        "prev_hash": prev_hash,
        "applied_at": round(time.time(), 3),
        "attempts": 0,
      },
    )
    return app_root
  finally:
    if backup_tmp.exists():
      shutil.rmtree(backup_tmp, ignore_errors=True)
    if stage_dir.exists():
      shutil.rmtree(stage_dir, ignore_errors=True)
