"""Lightweight binary + JSON streaming protocol between comma and Jetson Orin Nano HUD host.

Shared by both comma (selfdrive/carrot/jetson_cluster.py) and Jetson (tools/jetson_cluster/jetson_cluster_host.py).
Pure Python standard library + cluster_models (zero pyray, zero cereal/pycapnp required on Jetson).
"""
from __future__ import annotations

import json
import socket
import struct
from typing import Any, Sequence

try:
  from cluster_config import BLUE, DEFAULT_LANE_WIDTH_M
  from cluster_models import ClusterUiState, LaneMarking, PhoneMediaInfo, RouteGuidance
except ModuleNotFoundError:
  from openpilot.selfdrive.carrot.cluster.cluster_config import BLUE, DEFAULT_LANE_WIDTH_M
  from openpilot.selfdrive.carrot.cluster.cluster_models import ClusterUiState, LaneMarking, PhoneMediaInfo, RouteGuidance

DEFAULT_JETSON_HUD_HOST = "192.168.60.1"
DEFAULT_JETSON_HUD_PORT = 7720
MAX_FRAME_PAYLOAD_BYTES = 8 * 1024 * 1024
SYNC_PROTOCOL_VERSION = 1

# Message types (1-byte kind in "!BI" frame header)
MSG_SNAPSHOT = 1        # Comma -> Jetson: JSON state + params + ArInput + RouteGuidance
MSG_MEDIA_ART = 2       # Comma -> Jetson: JSON {h, m, b} sent only on album art hash change
MSG_ROAD_HEVC = 3       # Comma -> Jetson: raw HEVC Annex-B frame from roadEncodeData
MSG_MAP_HERE = 4        # Comma -> Jetson: !5d (t_s, lat, lon, bearing_deg, speed_mps)
MSG_MAP_WAY = 5         # Comma -> Jetson: !I count + 2*N float64 (lat, lon) navRoute points
MSG_CLIENT_STATUS = 6   # Jetson -> Comma: !BB (status: 0=off, 1=panel_ready, 2=panel_ar_ready; reserved=0)
MSG_MAP_TILE = 7        # Comma -> Jetson: !BII (z, tx, ty) + raw/gzipped MVT .pbf bytes
MSG_SYNC_INFO = 8       # Comma -> Jetson: JSON {v, h, n} manifest hash + file count
MSG_SYNC_REQUEST = 9    # Jetson -> Comma: JSON {v, have, want} request code bundle
MSG_SYNC_BUNDLE = 10    # Comma -> Jetson: 32-byte SHA-256 digest + raw gzipped tar bytes

CLIENT_STATUS_OFF = 0
CLIENT_STATUS_PANEL = 1
CLIENT_STATUS_AR_READY = 2

_FRAME_HDR = struct.Struct("!BI")
_HEVC_HDR = struct.Struct("!QdIIBB")
_HERE_STRUCT = struct.Struct("!5d")
_WAY_COUNT = struct.Struct("!I")
_STATUS_STRUCT = struct.Struct("!BB")
_TILE_HDR = struct.Struct("!BII")

_DEFAULT_LANES = (
  LaneMarking(-0.5, BLUE, "solid", width=7),
  LaneMarking(0.5, BLUE, "solid", width=7),
)


def pack_frame(kind: int, payload: bytes) -> bytes:
  if len(payload) > MAX_FRAME_PAYLOAD_BYTES:
    raise ValueError(f"payload too large: {len(payload)} bytes")
  return _FRAME_HDR.pack(int(kind) & 0xFF, len(payload)) + payload


def send_frame(sock: socket.socket, kind: int, payload: bytes) -> None:
  sock.sendall(pack_frame(kind, payload))


def _recv_exact(sock: socket.socket, size: int) -> bytes | None:
  if size == 0:
    return b""
  buf = bytearray(size)
  view = memoryview(buf)
  got = 0
  while got < size:
    chunk = sock.recv_into(view[got:])
    if chunk == 0:
      return None
    got += chunk
  return bytes(buf)


def read_frame(sock: socket.socket) -> tuple[int, bytes] | None:
  """Read one framed message from a blocking socket; returns None on clean EOF."""
  header = _recv_exact(sock, _FRAME_HDR.size)
  if header is None:
    return None
  kind, length = _FRAME_HDR.unpack(header)
  if length > MAX_FRAME_PAYLOAD_BYTES:
    raise ValueError(f"frame payload exceeds cap: {length} bytes")
  payload = _recv_exact(sock, length)
  if payload is None:
    return None
  return kind, payload


def _ar_to_dict(ar: object | None) -> dict[str, Any] | None:
  if ar is None:
    return None
  try:
    from cluster_ar import ar_input_to_dict
  except ModuleNotFoundError:
    from openpilot.selfdrive.carrot.cluster.cluster_ar import ar_input_to_dict
  return ar_input_to_dict(ar)


def _ar_from_dict(data: dict[str, Any] | None) -> object | None:
  if not isinstance(data, dict):
    return None
  try:
    from cluster_ar import ar_input_from_dict
  except ModuleNotFoundError:
    from openpilot.selfdrive.carrot.cluster.cluster_ar import ar_input_from_dict
  return ar_input_from_dict(data)


def _media_to_dict(media: PhoneMediaInfo | None) -> dict[str, Any] | None:
  if media is None:
    return None
  return {
    "t": media.title,
    "a": media.artist,
    "pkg": media.package_name,
    "pl": bool(media.is_playing),
    "dur": media.duration_ms,
    "pos": media.position_ms,
    "ah": media.art_hash,
    "am": media.art_mime,
    "ua": media.updated_at_ms,
    "ra": media.received_at_ms,
  }


def _media_from_dict(
  data: dict[str, Any] | None,
  art_cache: dict[str, tuple[str, str]] | None = None,
) -> PhoneMediaInfo | None:
  if not isinstance(data, dict):
    return None
  art_hash = str(data.get("ah") or "")
  art_mime = str(data.get("am") or "")
  art_base64 = ""
  if art_hash and art_cache and art_hash in art_cache:
    cached_mime, cached_b64 = art_cache[art_hash]
    art_base64 = cached_b64
    if not art_mime:
      art_mime = cached_mime
  return PhoneMediaInfo(
    title=str(data.get("t") or ""),
    artist=str(data.get("a") or ""),
    package_name=str(data.get("pkg") or ""),
    is_playing=bool(data.get("pl", False)),
    duration_ms=data.get("dur"),
    position_ms=data.get("pos"),
    art_base64=art_base64,
    art_mime=art_mime,
    art_hash=art_hash,
    updated_at_ms=data.get("ua"),
    received_at_ms=data.get("ra"),
  )


def _guidance_to_dict(guidance: RouteGuidance | None) -> dict[str, Any] | None:
  if guidance is None:
    return None
  return {
    "ti": int(guidance.turn_info),
    "td": round(float(guidance.turn_distance_m), 1) if guidance.turn_distance_m is not None else None,
    "rn": guidance.road_name,
    "ml": guidance.maneuver_label,
    "nti": int(guidance.next_turn_info) if guidance.next_turn_info is not None else None,
    "ntd": round(float(guidance.next_turn_distance_m), 1) if guidance.next_turn_distance_m is not None else None,
    "rd": round(float(guidance.remaining_distance_m), 1) if guidance.remaining_distance_m is not None else None,
    "rt": round(float(guidance.remaining_time_s), 1) if guidance.remaining_time_s is not None else None,
    "tp": round(float(guidance.turn_progress), 3) if guidance.turn_progress is not None else None,
    "ac": bool(guidance.active),
  }


def _guidance_from_dict(data: dict[str, Any] | None) -> RouteGuidance | None:
  if not isinstance(data, dict):
    return None
  return RouteGuidance(
    turn_info=int(data.get("ti", 0)),
    turn_distance_m=float(data["td"]) if data.get("td") is not None else None,
    road_name=str(data.get("rn") or ""),
    maneuver_label=str(data.get("ml") or ""),
    next_turn_info=int(data["nti"]) if data.get("nti") is not None else None,
    next_turn_distance_m=float(data["ntd"]) if data.get("ntd") is not None else None,
    remaining_distance_m=float(data["rd"]) if data.get("rd") is not None else None,
    remaining_time_s=float(data["rt"]) if data.get("rt") is not None else None,
    turn_progress=float(data["tp"]) if data.get("tp") is not None else None,
    active=bool(data.get("ac", False)),
  )


def snapshot_to_payload(state: ClusterUiState, meta: dict[str, Any]) -> bytes:
  """Encode ClusterUiState + HUD params as compact UTF-8 JSON bytes for MSG_SNAPSHOT."""
  body = {
    "meta": dict(meta),
    "s": {
      "spd": round(float(state.speed_kph), 2),
      "dspd": round(float(state.display_speed_kph), 2) if state.display_speed_kph is not None else None,
      "acc": round(float(state.accel_mps2), 3),
      "str": round(float(state.steering), 3),
      "sl": state.speed_limit_kph,
      "sls": state.speed_limit_source,
      "ck": state.cruise_kph,
      "cs": state.cruise_display_state,
      "gr": state.gear_text,
      "cg": state.cruise_gap,
      "lfa": state.lfa_active,
      "ls": bool(state.left_signal),
      "rs": bool(state.right_signal),
      "lb": bool(state.left_blindspot),
      "rb": bool(state.right_blindspot),
      "lc": state.lane_change,
      "lcp": state.lane_change_phase,
      "lcpr": round(float(state.lane_change_progress), 3),
      "sst": state.safety_sign_type,
      "ssd": state.safety_sign_distance_m,
      "ssl": state.safety_sign_limit_kph,
      "lce": int(state.lane_change_effect),
      "lct": int(state.lane_change_trigger),
      "lcc": int(state.lane_change_color),
      "tbt": int(state.tbt_mode),
      "ev": state.event_text,
      "evd": state.event_detail,
      "evl": state.event_level,
      "pm": _media_to_dict(state.phone_media),
      "rg": _guidance_to_dict(state.route_guidance),
      "ar": _ar_to_dict(state.ar),
    },
  }
  return json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def snapshot_from_payload(
  payload: bytes,
  art_cache: dict[str, tuple[str, str]] | None = None,
) -> tuple[ClusterUiState, dict[str, Any]]:
  """Decode MSG_SNAPSHOT payload back into (ClusterUiState, meta)."""
  raw = json.loads(payload.decode("utf-8"))
  meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
  s = raw.get("s") if isinstance(raw.get("s"), dict) else {}
  cruise_state = s.get("cs")
  if cruise_state not in ("off", "paused", "engaged"):
    cruise_state = "off"
  state = ClusterUiState(
    speed_kph=float(s.get("spd", 0.0)),
    display_speed_kph=float(s["dspd"]) if s.get("dspd") is not None else None,
    accel_mps2=float(s.get("acc", 0.0)),
    steering=float(s.get("str", 0.0)),
    speed_limit_kph=s.get("sl"),
    speed_limit_source=s.get("sls"),
    cruise_kph=s.get("ck"),
    cruise_display_state=cruise_state,
    gear_text=s.get("gr"),
    cruise_gap=s.get("cg"),
    lfa_active=s.get("lfa"),
    left_signal=bool(s.get("ls", False)),
    right_signal=bool(s.get("rs", False)),
    left_blindspot=bool(s.get("lb", False)),
    right_blindspot=bool(s.get("rb", False)),
    lane_change=s.get("lc"),
    lane_change_phase=str(s.get("lcp") or "idle"),
    lane_change_progress=float(s.get("lcpr", 0.0)),
    highlight_lane=None,
    highlight_lane_offset=None,
    ego_lane_offset=0.0,
    road_view_lane_position=0.0,
    camera_lane_center_offset_m=None,
    lane_width_m=DEFAULT_LANE_WIDTH_M,
    steering_angle_deg=None,
    surround_yaw_deg=0.0,
    surround_pitch_deg=0.0,
    surround_view_active=False,
    lanes=_DEFAULT_LANES,
    phone_media=_media_from_dict(s.get("pm"), art_cache=art_cache),
    safety_sign_type=s.get("sst"),
    safety_sign_distance_m=s.get("ssd"),
    safety_sign_limit_kph=s.get("ssl"),
    lane_change_effect=int(s.get("lce", 1)),
    lane_change_trigger=int(s.get("lct", 1)),
    lane_change_color=int(s.get("lcc", 0)),
    tbt_mode=int(s.get("tbt", 1)),
    event_text=str(s.get("ev") or ""),
    event_detail=str(s.get("evd") or ""),
    event_level=str(s.get("evl") or ""),
    ar=_ar_from_dict(s.get("ar")),
    route_guidance=_guidance_from_dict(s.get("rg")),
  )
  return state, meta


def pack_media_art(art_hash: str, art_mime: str, art_base64: str) -> bytes:
  return json.dumps({"h": art_hash, "m": art_mime, "b": art_base64}, separators=(",", ":")).encode("utf-8")


def unpack_media_art(payload: bytes) -> tuple[str, str, str]:
  data = json.loads(payload.decode("utf-8"))
  return str(data.get("h") or ""), str(data.get("m") or ""), str(data.get("b") or "")


def pack_road_hevc(
  frame_id: int,
  t_eof_s: float,
  width: int,
  height: int,
  is_keyframe: bool,
  data: bytes,
  flags: int = 0,
) -> bytes:
  return _HEVC_HDR.pack(
    int(frame_id),
    float(t_eof_s),
    int(width),
    int(height),
    1 if is_keyframe else 0,
    int(flags) & 0xFF,
  ) + data


def unpack_road_hevc(payload: bytes) -> tuple[int, float, int, int, bool, int, bytes]:
  if len(payload) < _HEVC_HDR.size:
    raise ValueError("truncated road HEVC packet")
  frame_id, t_eof_s, width, height, key_u8, flags = _HEVC_HDR.unpack_from(payload, 0)
  return frame_id, t_eof_s, width, height, bool(key_u8), flags, payload[_HEVC_HDR.size:]


def pack_map_here(t_s: float, lat: float, lon: float, bearing_deg: float, speed_mps: float) -> bytes:
  return _HERE_STRUCT.pack(float(t_s), float(lat), float(lon), float(bearing_deg), float(speed_mps))


def unpack_map_here(payload: bytes) -> tuple[float, float, float, float, float]:
  if len(payload) != _HERE_STRUCT.size:
    raise ValueError("invalid map_here payload")
  return _HERE_STRUCT.unpack(payload)


def pack_map_way(coords: Sequence[tuple[float, float]]) -> bytes:
  count = len(coords)
  out = bytearray(_WAY_COUNT.size + count * 16)
  _WAY_COUNT.pack_into(out, 0, count)
  offset = _WAY_COUNT.size
  for lat, lon in coords:
    struct.pack_into("!2d", out, offset, float(lat), float(lon))
    offset += 16
  return bytes(out)


def unpack_map_way(payload: bytes) -> list[tuple[float, float]]:
  if len(payload) < _WAY_COUNT.size:
    raise ValueError("truncated map_way payload")
  (count,) = _WAY_COUNT.unpack_from(payload, 0)
  expected = _WAY_COUNT.size + count * 16
  if len(payload) != expected:
    raise ValueError(f"map_way length mismatch: got {len(payload)}, expected {expected}")
  points: list[tuple[float, float]] = []
  offset = _WAY_COUNT.size
  for _ in range(count):
    lat, lon = struct.unpack_from("!2d", payload, offset)
    points.append((lat, lon))
    offset += 16
  return points


def pack_client_status(status: int) -> bytes:
  return _STATUS_STRUCT.pack(int(status) & 0xFF, 0)


def unpack_client_status(payload: bytes) -> int:
  if len(payload) != _STATUS_STRUCT.size:
    raise ValueError("invalid client_status payload")
  status, _reserved = _STATUS_STRUCT.unpack(payload)
  return int(status)


def pack_map_tile(z: int, tx: int, ty: int, data: bytes) -> bytes:
  return _TILE_HDR.pack(int(z) & 0xFF, int(tx) & 0xFFFFFFFF, int(ty) & 0xFFFFFFFF) + bytes(data)


def unpack_map_tile(payload: bytes) -> tuple[int, int, int, bytes]:
  if len(payload) < _TILE_HDR.size:
    raise ValueError("truncated map_tile payload")
  z, tx, ty = _TILE_HDR.unpack_from(payload, 0)
  return int(z), int(tx), int(ty), payload[_TILE_HDR.size:]


def pack_sync_info(manifest_hash: str, file_count: int) -> bytes:
  return json.dumps(
    {"v": SYNC_PROTOCOL_VERSION, "h": str(manifest_hash), "n": int(file_count)},
    separators=(",", ":"),
  ).encode("utf-8")


def unpack_sync_info(payload: bytes) -> tuple[str, int]:
  data = json.loads(payload.decode("utf-8"))
  if not isinstance(data, dict):
    raise ValueError("invalid sync_info payload")
  manifest_hash = str(data.get("h") or "")
  file_count = int(data.get("n", 0))
  return manifest_hash, file_count


def pack_sync_request(have_hash: str, want_hash: str) -> bytes:
  return json.dumps(
    {"v": SYNC_PROTOCOL_VERSION, "have": str(have_hash), "want": str(want_hash)},
    separators=(",", ":"),
  ).encode("utf-8")


def unpack_sync_request(payload: bytes) -> tuple[str, str]:
  data = json.loads(payload.decode("utf-8"))
  if not isinstance(data, dict):
    raise ValueError("invalid sync_request payload")
  return str(data.get("have") or ""), str(data.get("want") or "")


def pack_sync_bundle(manifest_hash: str, tar_gz_bytes: bytes) -> bytes:
  if len(manifest_hash) != 64:
    raise ValueError("sync bundle hash must be 64 hex characters")
  digest = bytes.fromhex(manifest_hash)
  if len(digest) != 32:
    raise ValueError("sync bundle digest must be 32 bytes")
  return digest + bytes(tar_gz_bytes)


def unpack_sync_bundle(payload: bytes) -> tuple[str, bytes]:
  if len(payload) < 32:
    raise ValueError("truncated sync_bundle payload")
  return payload[:32].hex(), payload[32:]

