"""Pure-Python MVT (.pbf) road vector tile decoder & disk-cached tile fetcher for HUD Mode 5 minimap.

Zero external dependencies beyond Python stdlib so it runs identically on comma 4 and Jetson Orin Nano.
Supports:
- OpenMapTiles schema ("transportation" layer, e.g. OpenFreeMap)
- Shortbread schema ("streets" layer, e.g. VersaTiles)
- Mapbox Streets schema ("road" layer)
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import gzip
import json
import math
import os
from pathlib import Path
import struct
import threading
import time
from typing import Any, Callable
import urllib.request
import zlib

HUD_TILE_ZOOM = 14
OPENFREEMAP_TILEJSON_URL = "https://tiles.openfreemap.org/planet"
OPENFREEMAP_FALLBACK_TEMPLATE = "https://tiles.openfreemap.org/planet/latest/{z}/{x}/{y}.pbf"
VERSATILES_TEMPLATE = "https://tiles.versatiles.org/tiles/osm-vector/{z}/{x}/{y}"
DEFAULT_CACHE_DIRS = (
  Path("/data/lxxnatic_hud_tiles"),
  Path("/tmp/lxxnatic_hud_tiles"),
)
MAX_DISK_TILES = 600
MAX_TILE_BYTES = 1_500_000
RETRY_BACKOFF_S = 30.0
FETCH_TIMEOUT_S = 6.0
USER_AGENT = "LXXNATIC-Openpilot-HUD/1.0"

_ACCEPTED_LAYERS = frozenset(("transportation", "streets", "road"))

_CLASS_MAP: dict[str, tuple[str, str]] = {
  "motorway": ("highway", "motorway"),
  "motorway_link": ("highway", "motorway"),
  "highway": ("highway", "motorway"),
  "trunk": ("road", "trunk"),
  "trunk_link": ("road", "trunk"),
  "primary": ("road", "primary"),
  "primary_link": ("road", "primary"),
  "secondary": ("road", "secondary"),
  "secondary_link": ("road", "secondary"),
  "tertiary": ("road", "tertiary"),
  "tertiary_link": ("road", "tertiary"),
  "minor": ("road", "residential"),
  "residential": ("road", "residential"),
  "residential_link": ("road", "residential"),
  "unclassified": ("road", "unclassified"),
  "unclassified_link": ("road", "unclassified"),
  "living_street": ("road", "living_street"),
}


@dataclass(frozen=True)
class VectorRoad:
  kind: str
  detail: str
  points: list[tuple[int, int]]
  extent: float
  tunnel: bool = False


def latlon_to_tile(lat: float, lon: float, z: int = HUD_TILE_ZOOM) -> tuple[int, int]:
  """Convert WGS-84 (lat, lon) degrees to slippy-map tile indices (tx, ty) at zoom z."""
  n = 1 << int(z)
  lat_rad = math.radians(max(-85.0511, min(85.0511, float(lat))))
  tx = int((float(lon) + 180.0) / 360.0 * n)
  ty = int((1.0 - math.asinh(math.tan(lat_rad)) / math.pi) * 0.5 * n)
  return max(0, min(n - 1, tx)), max(0, min(n - 1, ty))


# --- Minimal Protobuf wire decoder (zero third-party deps) --------------------------------------------------------

def _read_varint(buf: bytes | memoryview, pos: int, end: int) -> tuple[int, int]:
  val = 0
  shift = 0
  while pos < end:
    b = buf[pos]
    pos += 1
    val |= (b & 0x7F) << shift
    if not (b & 0x80):
      return val, pos
    shift += 7
    if shift >= 70:
      raise ValueError("varint too long")
  raise ValueError("truncated varint")


def _skip_field(buf: bytes | memoryview, pos: int, end: int, wire: int) -> int:
  if wire == 0:
    _, pos = _read_varint(buf, pos, end)
    return pos
  if wire == 1:
    if pos + 8 > end:
      raise ValueError("truncated fixed64")
    return pos + 8
  if wire == 2:
    length, pos = _read_varint(buf, pos, end)
    if pos + length > end:
      raise ValueError("truncated length-delimited field")
    return pos + length
  if wire == 5:
    if pos + 4 > end:
      raise ValueError("truncated fixed32")
    return pos + 4
  raise ValueError(f"unsupported protobuf wire type: {wire}")


def _iter_fields(buf: bytes | memoryview, pos: int, end: int):
  while pos < end:
    tag, pos = _read_varint(buf, pos, end)
    field_no = tag >> 3
    wire = tag & 0x7
    if wire == 0:
      val, pos = _read_varint(buf, pos, end)
      yield field_no, wire, val
    elif wire == 1:
      if pos + 8 > end:
        raise ValueError("truncated fixed64")
      yield field_no, wire, bytes(buf[pos:pos + 8])
      pos += 8
    elif wire == 2:
      length, pos = _read_varint(buf, pos, end)
      if pos + length > end:
        raise ValueError("truncated bytes")
      yield field_no, wire, buf[pos:pos + length]
      pos += length
    elif wire == 5:
      if pos + 4 > end:
        raise ValueError("truncated fixed32")
      yield field_no, wire, bytes(buf[pos:pos + 4])
      pos += 4
    else:
      raise ValueError(f"unsupported protobuf wire type: {wire}")


def _decode_packed_uints(data: bytes | memoryview) -> list[int]:
  out: list[int] = []
  pos = 0
  end = len(data)
  while pos < end:
    val, pos = _read_varint(data, pos, end)
    out.append(val)
  return out


def _zigzag(u: int) -> int:
  return (u >> 1) ^ -(u & 1)


def _decode_mvt_value(data: bytes | memoryview) -> Any:
  for field_no, wire, val in _iter_fields(data, 0, len(data)):
    if field_no == 1 and wire == 2:
      return bytes(val).decode("utf-8", "ignore")
    if field_no == 2 and wire == 5:
      return struct.unpack("<f", val)[0]
    if field_no == 3 and wire == 1:
      return struct.unpack("<d", val)[0]
    if field_no == 4 and wire == 0:
      # int64 (two's complement if bit 63 set)
      return val - (1 << 64) if val & (1 << 63) else val
    if field_no == 5 and wire == 0:
      return val
    if field_no == 6 and wire == 0:
      return _zigzag(val)
    if field_no == 7 and wire == 0:
      return bool(val)
  return None


def _decode_linestrings(geom: list[int]) -> list[list[tuple[int, int]]]:
  lines: list[list[tuple[int, int]]] = []
  cur: list[tuple[int, int]] = []
  x = 0
  y = 0
  i = 0
  n = len(geom)
  while i < n:
    cmd_int = geom[i]
    i += 1
    cmd_id = cmd_int & 0x7
    count = cmd_int >> 3
    if cmd_id == 1:  # MoveTo
      for _ in range(count):
        if i + 2 > n:
          break
        if len(cur) >= 2:
          lines.append(cur)
        cur = []
        x += _zigzag(geom[i])
        y += _zigzag(geom[i + 1])
        i += 2
        cur.append((x, y))
    elif cmd_id == 2:  # LineTo
      for _ in range(count):
        if i + 2 > n:
          break
        x += _zigzag(geom[i])
        y += _zigzag(geom[i + 1])
        i += 2
        cur.append((x, y))
    elif cmd_id == 7:  # ClosePath
      if cur:
        cur.append(cur[0])
    else:
      break
  if len(cur) >= 2:
    lines.append(cur)
  return lines


def _decompress_tile(raw: bytes) -> bytes:
  if not raw:
    return b""
  if len(raw) >= 2 and raw[0] == 0x1F and raw[1] == 0x8B:
    return gzip.decompress(raw)
  if len(raw) >= 2 and raw[0] == 0x78 and raw[1] in (0x01, 0x5E, 0x9C, 0xDA):
    try:
      return zlib.decompress(raw)
    except zlib.error:
      return raw
  return raw


def _parse_layer(data: bytes | memoryview, z: int) -> list[VectorRoad]:
  name = ""
  keys: list[str] = []
  values: list[Any] = []
  raw_features: list[bytes | memoryview] = []
  raw_extent = 4096

  for field_no, wire, val in _iter_fields(data, 0, len(data)):
    if field_no == 1 and wire == 2:
      name = bytes(val).decode("utf-8", "ignore")
    elif field_no == 2 and wire == 2:
      raw_features.append(val)
    elif field_no == 3 and wire == 2:
      keys.append(bytes(val).decode("utf-8", "ignore"))
    elif field_no == 4 and wire == 2:
      values.append(_decode_mvt_value(val))
    elif field_no == 5 and wire == 0:
      raw_extent = max(1, int(val))

  if name not in _ACCEPTED_LAYERS:
    return []

  effective_extent = float(raw_extent) / float(1 << max(0, 15 - int(z)))
  out: list[VectorRoad] = []

  for feat_data in raw_features:
    feat_type = 0
    tag_ints: list[int] = []
    geom_ints: list[int] = []
    for field_no, wire, val in _iter_fields(feat_data, 0, len(feat_data)):
      if field_no == 2:
        if wire == 2:
          tag_ints.extend(_decode_packed_uints(val))
        elif wire == 0:
          tag_ints.append(val)
      elif field_no == 3 and wire == 0:
        feat_type = val
      elif field_no == 4:
        if wire == 2:
          geom_ints.extend(_decode_packed_uints(val))
        elif wire == 0:
          geom_ints.append(val)

    if feat_type != 2 or not geom_ints:
      continue

    tags: dict[str, Any] = {}
    for j in range(0, len(tag_ints) - 1, 2):
      ki, vi = tag_ints[j], tag_ints[j + 1]
      if ki < len(keys) and vi < len(values):
        tags[keys[ki]] = values[vi]

    cls = str(tags.get("class") or tags.get("kind") or "").strip().lower()
    mapped = _CLASS_MAP.get(cls)
    if mapped is None:
      continue
    kind, detail = mapped

    tunnel = (
      tags.get("brunnel") == "tunnel"
      or tags.get("structure") == "tunnel"
      or tags.get("tunnel") in (True, 1, "1", "true", "yes")
    )
    for pts in _decode_linestrings(geom_ints):
      out.append(VectorRoad(kind=kind, detail=detail, points=pts, extent=effective_extent, tunnel=tunnel))

  return out


def decode_mvt_roads(raw: bytes, *, z: int = HUD_TILE_ZOOM) -> list[VectorRoad]:
  """Decode a raw or gzip/zlib-compressed MVT v2.1 tile into VectorRoad polylines scaled for zoom 15."""
  payload = _decompress_tile(raw)
  if not payload:
    return []
  view = memoryview(payload)
  roads: list[VectorRoad] = []
  for field_no, wire, val in _iter_fields(view, 0, len(view)):
    if field_no == 3 and wire == 2:
      roads.extend(_parse_layer(val, z))
  return roads


def _looks_like_mvt(raw: bytes) -> bool:
  if not raw or len(raw) > MAX_TILE_BYTES:
    return False
  head = raw[:16].lstrip()
  if head.startswith((b"<", b"{", b"[")):
    return False
  if len(raw) >= 2 and raw[0] == 0x1F and raw[1] == 0x8B:
    return True
  # Uncompressed MVT starts with protobuf field 3 (Layer, wire 2 -> tag byte 0x1A)
  return raw[0] == 0x1A


# --- Background Disk-Cached Vector Tile Fetcher (Comma side) ------------------------------------------------------

def _resolve_cache_dir(explicit: Path | None) -> Path:
  if explicit is not None:
    explicit.mkdir(parents=True, exist_ok=True)
    return explicit
  for candidate in DEFAULT_CACHE_DIRS:
    try:
      candidate.mkdir(parents=True, exist_ok=True)
      return candidate
    except OSError:
      continue
  fallback = Path("/tmp/lxxnatic_hud_tiles")
  fallback.mkdir(parents=True, exist_ok=True)
  return fallback


class HudTileFetcher:
  """Background OSM vector tile fetcher with persistent disk LRU cache (runs on comma 4)."""

  def __init__(
    self,
    *,
    cache_dir: Path | None = None,
    zoom: int = HUD_TILE_ZOOM,
    max_disk_tiles: int = MAX_DISK_TILES,
    fetch_fn: Callable[[int, int, int], bytes | None] | None = None,
  ) -> None:
    self.zoom = int(zoom)
    self.max_disk_tiles = max(16, int(max_disk_tiles))
    self._cache_dir = _resolve_cache_dir(cache_dir)
    self._fetch_fn = fetch_fn
    self._tile_template: str | None = None
    self._template_tried_at = 0.0

    self._lock = threading.Lock()
    self._cond = threading.Condition(self._lock)
    self._pending: deque[tuple[int, int, int]] = deque()
    self._pending_set: set[tuple[int, int, int]] = set()
    self._submitted: set[tuple[int, int, int]] = set()
    self._retry_after: dict[tuple[int, int, int], float] = {}
    self._ready: deque[tuple[int, int, int, bytes]] = deque()
    self._stop = False
    self._thread: threading.Thread | None = None

  def _ensure_started(self) -> None:
    with self._lock:
      if self._thread is not None and self._thread.is_alive():
        return
      self._stop = False
      self._thread = threading.Thread(target=self._run, name="hud-tile-fetcher", daemon=True)
      self._thread.start()

  def request_around(self, lat: float, lon: float, radius: int = 1) -> None:
    if not (math.isfinite(lat) and math.isfinite(lon) and abs(lat) > 1e-6 and abs(lon) > 1e-6):
      return
    cx, cy = latlon_to_tile(lat, lon, self.zoom)
    max_idx = (1 << self.zoom) - 1
    offsets = sorted(
      ((dx, dy) for dx in range(-radius, radius + 1) for dy in range(-radius, radius + 1)),
      key=lambda d: d[0] * d[0] + d[1] * d[1],
    )
    now = time.monotonic()
    added = False
    with self._cond:
      for dx, dy in offsets:
        tx, ty = cx + dx, cy + dy
        if not (0 <= tx <= max_idx and 0 <= ty <= max_idx):
          continue
        key = (self.zoom, tx, ty)
        if key in self._submitted or key in self._pending_set:
          continue
        retry_t = self._retry_after.get(key, 0.0)
        if now < retry_t:
          continue
        self._pending.append(key)
        self._pending_set.add(key)
        added = True
      if added:
        self._cond.notify()
    if added:
      self._ensure_started()

  def drain_ready(self, limit: int = 4) -> list[tuple[int, int, int, bytes]]:
    out: list[tuple[int, int, int, bytes]] = []
    with self._lock:
      while self._ready and len(out) < limit:
        out.append(self._ready.popleft())
    return out

  def close(self) -> None:
    with self._cond:
      self._stop = True
      self._pending.clear()
      self._pending_set.clear()
      self._cond.notify_all()
    thread = self._thread
    if thread is not None and thread.is_alive():
      thread.join(timeout=1.5)

  def _cache_path(self, z: int, tx: int, ty: int) -> Path:
    return self._cache_dir / f"{z}_{tx}_{ty}.pbf"

  def _read_cache(self, z: int, tx: int, ty: int) -> bytes | None:
    path = self._cache_path(z, tx, ty)
    try:
      if not path.is_file():
        return None
      data = path.read_bytes()
      if not _looks_like_mvt(data):
        return None
      try:
        os.utime(path, None)
      except OSError:
        pass
      return data
    except OSError:
      return None

  def _write_cache(self, z: int, tx: int, ty: int, data: bytes) -> None:
    path = self._cache_path(z, tx, ty)
    tmp = path.with_suffix(".pbf.tmp")
    try:
      tmp.write_bytes(data)
      os.replace(tmp, path)
    except OSError:
      try:
        if tmp.exists():
          tmp.unlink()
      except OSError:
        pass
      return
    self._prune_cache()

  def _prune_cache(self) -> None:
    try:
      files = list(self._cache_dir.glob("*.pbf"))
      if len(files) <= self.max_disk_tiles:
        return
      files.sort(key=lambda p: p.stat().st_mtime)
      for victim in files[: len(files) - self.max_disk_tiles]:
        try:
          victim.unlink()
        except OSError:
          pass
    except OSError:
      pass

  def _http_get(self, url: str) -> bytes | None:
    req = urllib.request.Request(
      url,
      headers={
        "User-Agent": USER_AGENT,
        "Accept-Encoding": "gzip",
      },
    )
    with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT_S) as resp:
      status = getattr(resp, "status", 200)
      if status != 200:
        return None
      data = resp.read(MAX_TILE_BYTES + 1)
      if len(data) > MAX_TILE_BYTES:
        return None
      return data

  def _resolve_openfreemap_template(self) -> str:
    now = time.monotonic()
    if self._tile_template is not None:
      return self._tile_template
    if now - self._template_tried_at < 60.0:
      return OPENFREEMAP_FALLBACK_TEMPLATE
    self._template_tried_at = now
    try:
      raw = self._http_get(OPENFREEMAP_TILEJSON_URL)
      if raw:
        info = json.loads(_decompress_tile(raw).decode("utf-8"))
        tiles = info.get("tiles")
        if isinstance(tiles, list) and tiles and isinstance(tiles[0], str):
          self._tile_template = tiles[0]
          return self._tile_template
    except Exception:
      pass
    return OPENFREEMAP_FALLBACK_TEMPLATE

  def _fetch_remote(self, z: int, tx: int, ty: int) -> bytes | None:
    if self._fetch_fn is not None:
      return self._fetch_fn(z, tx, ty)
    templates = (
      self._resolve_openfreemap_template(),
      VERSATILES_TEMPLATE,
    )
    for tmpl in templates:
      url = tmpl.format(z=z, x=tx, y=ty)
      try:
        data = self._http_get(url)
        if data and _looks_like_mvt(data):
          return data
      except Exception:
        continue
    return None

  def _run(self) -> None:
    while True:
      with self._cond:
        while not self._pending and not self._stop:
          self._cond.wait(timeout=1.0)
        if self._stop:
          return
        key = self._pending.popleft()
        self._pending_set.discard(key)

      z, tx, ty = key
      data = self._read_cache(z, tx, ty)
      if data is None:
        try:
          fetched = self._fetch_remote(z, tx, ty)
        except Exception:
          fetched = None
        if fetched and _looks_like_mvt(fetched):
          data = fetched
          self._write_cache(z, tx, ty, data)

      with self._lock:
        if data is not None:
          self._submitted.add(key)
          self._retry_after.pop(key, None)
          self._ready.append((z, tx, ty, data))
        else:
          self._retry_after[key] = time.monotonic() + RETRY_BACKOFF_S
