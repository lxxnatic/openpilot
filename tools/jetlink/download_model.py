"""Provision Jetlink ONNX driving models via Hugging Face / comma LFS (ssikssik-pilot catalog)."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
PARENT = str(ROOT.parent)
VENDOR = str(ROOT / "third_party" / "jetlink")
for _entry in (PARENT, VENDOR):
  if _entry not in sys.path:
    sys.path.insert(0, _entry)

from openpilot.selfdrive.modeld.jetlink import onnx_catalog  # noqa: E402

MB = 1 << 20


def list_models() -> None:
  for group, entries in onnx_catalog.model_groups().items():
    print(f"[{group}]")
    for sha, (name, size, export) in entries.items():
      source = "direct-url" if (export and export.startswith("https://")) else ("hf-export" if export else "comma-lfs")
      print(f"  {sha[:12]}  {size // MB:>4} MB  {source:<10}  {name}")


def provision(output: Path, model_query: str = onnx_catalog.DEFAULT_ONNX_SHA) -> Path:
  hit = onnx_catalog.lookup(model_query)
  if hit is None:
    raise SystemExit(f"Unknown ONNX model: {model_query!r} (run with --list to see choices)")
  sha, (name, size, _export) = hit

  def report(frac: float) -> None:
    done = int(frac * size)
    print(f"\r{int(frac * 100):>3}% {done // MB}/{size // MB} MB", end="", file=sys.stderr, flush=True)

  path = onnx_catalog.download_onnx((sha, hit[1]), output, progress=report)
  print("", file=sys.stderr)
  print(f"Verified {name} ({sha[:12]}): {path}")
  return path


def main(argv=None) -> int:
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--list", action="store_true", help="List available ONNX models")
  parser.add_argument("--refresh", action="store_true", help="Refresh ssikssik-jetson models.json cache")
  parser.add_argument("--model", default=onnx_catalog.DEFAULT_ONNX_SHA,
                      help="Model name or SHA-256 (default: Cinque Terre v2)")
  parser.add_argument("--output", type=Path, help="Destination .onnx path")
  args = parser.parse_args(argv)

  if args.refresh:
    extra = onnx_catalog.refresh_catalog(force=True)
    print(f"Catalog cache refreshed ({len(extra)} extra compatible models)")

  if args.list:
    list_models()
    if args.output is None:
      return 0

  if args.output is None:
    if args.refresh:
      return 0
    parser.error("--output is required unless using --list or --refresh")

  provision(args.output, args.model)
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
