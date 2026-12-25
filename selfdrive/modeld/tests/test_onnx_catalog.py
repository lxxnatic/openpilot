"""Offline unit tests for upgraded jetlink LFS client, onnx_catalog, and download_model CLI."""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import urllib.error

import pytest

ROOT = Path(__file__).resolve().parents[3]
VENDOR = str(ROOT / "third_party" / "jetlink")
if VENDOR not in sys.path:
  sys.path.insert(0, VENDOR)

from jetlink.registry import lfs
from jetlink.registry.catalog import NetworkError, VerifyError
from openpilot.selfdrive.modeld.jetlink import onnx_catalog


class FakeResponse(io.BytesIO):
  def __init__(self, data: bytes, status: int = 200, headers: dict | None = None):
    super().__init__(data)
    self.status = status
    self.headers = headers or {}

  def __enter__(self):
    return self

  def __exit__(self, *args):
    return False


def test_lfs_endpoints_include_bucket_and_pointer_helpers_preserved():
  assert lfs.BUCKET == "https://huggingface.co/buckets/commaai/openpilot-lfs"
  assert len(lfs.LFS_ENDPOINTS) == 4
  assert lfs.LFS_ENDPOINTS[0] == lfs.BUCKET
  pointer_text = (
    "version https://git-lfs.github.com/spec/v1\n"
    f"oid sha256:{'a' * 64}\n"
    "size 12345\n"
  )
  parsed = lfs.parse_pointer_text(pointer_text)
  assert parsed == lfs.Pointer("a" * 64, 12345)
  assert lfs.parse_pointer_text("not a pointer") is None


def test_lfs_resolve_bucket_and_batch_fallback():
  data = b"hello"
  pointer = lfs.Pointer(hashlib.sha256(data).hexdigest(), len(data))

  def bucket_ok(req, timeout=30.0):
    assert req.get_header("Range") == "bytes=0-0"
    assert req.full_url == f"{lfs.BUCKET}/resolve/sha256/{pointer.oid}"
    return FakeResponse(b"h", status=206)

  assert lfs.lfs_resolve(lfs.BUCKET, pointer, opener=bucket_ok) == f"{lfs.BUCKET}/resolve/sha256/{pointer.oid}"

  def batch_ok(req, timeout=30.0):
    return FakeResponse(json.dumps({
      "objects": [{"oid": pointer.oid, "actions": {"download": {"href": "https://cdn.example/obj"}}}]
    }).encode())

  assert lfs.lfs_resolve(lfs.LFS_ENDPOINTS[1], pointer, opener=batch_ok) == "https://cdn.example/obj"

  def fail(req, timeout=30.0):
    raise urllib.error.URLError("down")

  assert lfs.lfs_resolve(lfs.BUCKET, pointer, opener=fail) is None
  assert list(lfs.lfs_hrefs([lfs.BUCKET, lfs.LFS_ENDPOINTS[1]], pointer, opener=lambda r, timeout=30: (
    (_ for _ in ()).throw(urllib.error.URLError("down")) if "/buckets/" in (r.full_url if hasattr(r, "full_url") else r)
    else batch_ok(r, timeout)
  ))) == [(lfs.LFS_ENDPOINTS[1], "https://cdn.example/obj")]


def test_lfs_download_resumes_and_rejects_bad_hash(tmp_path):
  payload = b"0123456789abcdef"
  pointer = lfs.Pointer(hashlib.sha256(payload).hexdigest(), len(payload))
  dest = tmp_path / "model.onnx"
  part = tmp_path / "model.onnx.part"
  part.write_bytes(payload[:6])

  def resume(req, timeout=30.0):
    assert req.get_header("Range") == "bytes=6-"
    return FakeResponse(payload[6:], status=206)

  assert lfs.lfs_download("https://cdn.example/model", pointer, dest, opener=resume) == dest
  assert dest.read_bytes() == payload
  assert not part.exists()

  bad_dest = tmp_path / "bad.onnx"
  with pytest.raises(VerifyError):
    lfs.lfs_download("https://cdn.example/model", pointer, bad_dest, opener=lambda r, timeout=30: FakeResponse(b"X" * len(payload)))
  assert not bad_dest.exists()
  assert not bad_dest.with_name("bad.onnx.part").exists()


def test_onnx_catalog_lookup_and_parse_validation():
  hit = onnx_catalog.lookup("cinque terre v2")
  assert hit is not None and hit[0] == onnx_catalog.DEFAULT_ONNX_SHA
  assert onnx_catalog.lookup(onnx_catalog.DEFAULT_ONNX_SHA[:12]) == hit
  assert onnx_catalog.lookup("does-not-exist") is None

  base_rows = [{"sha": sha, "name": name, "size": size} for sha, (name, size, _exp) in onnx_catalog.MODELS.items()]
  extra_sha = "1" * 64
  rows = base_rows + [
    {"sha": extra_sha, "name": "Future Standard", "size": 1024, "jetlink": "standard-v1", "export": None},
    {"sha": "2" * 64, "name": "Unsupported Runtime", "size": 1024, "jetlink": "v8-only", "export": None},
  ]
  parsed = onnx_catalog.parse_catalog(json.dumps(rows).encode())
  assert parsed == {extra_sha: ("Future Standard", 1024, None)}

  bad_rows = base_rows + [{"sha": "3" * 64, "name": "Bad URL", "size": 1024, "jetlink": "standard-v1", "url": "https://evil.example"}]
  with pytest.raises(ValueError):
    onnx_catalog.parse_catalog(json.dumps(bad_rows).encode())

  incomplete = base_rows[:-1]
  with pytest.raises(ValueError, match="incomplete"):
    onnx_catalog.parse_catalog(json.dumps(incomplete).encode())


def test_onnx_catalog_downloads_export_then_falls_back_to_lfs(tmp_path):
  payload = b"onnx-test-bytes"
  sha = hashlib.sha256(payload).hexdigest()
  dest = tmp_path / "model.onnx"
  seen = []

  def opener(req, timeout=30.0):
    url = req.full_url if hasattr(req, "full_url") else req
    seen.append(url)
    if "openpilot_driving_models" in url:
      raise urllib.error.URLError("export gone")
    if "/buckets/" in url:
      return FakeResponse(b"o", status=206) if hasattr(req, "get_header") and req.get_header("Range") == "bytes=0-0" else FakeResponse(payload)
    raise AssertionError(f"unexpected url: {url}")

  result = onnx_catalog.download_onnx(
    (sha, ("Test Model", len(payload), "3f1a78e6-9a79-4d85-b796-1cd573bd5a3a/32768")),
    dest,
    opener=opener,
  )
  assert result == dest
  assert dest.read_bytes() == payload
  assert any("openpilot_driving_models" in u for u in seen)
  assert any("buckets/commaai/openpilot-lfs" in u for u in seen)
  assert not any("shind0" in u for u in seen)

  # Calling again with identical valid file skips network.
  assert onnx_catalog.download_onnx(
    (sha, ("Test Model", len(payload), None)),
    dest,
    opener=lambda *a, **kw: pytest.fail("cached file must not hit network"),
  ) == dest


def test_download_model_cli_list():
  out = subprocess.check_output(
    [sys.executable, str(ROOT / "tools/jetlink/download_model.py"), "--list"],
    text=True,
  )
  assert "Cinque Terre v2" in out
  assert "Fairy Tale v1.1" in out
  assert "N16 Nav" in out
  assert "shind0" not in out
