#!/usr/bin/env python3
"""Lightweight comma-side TCP bridge streaming HUD telemetry + raw roadEncodeData HEVC to Jetson Orin Nano.

Design goals:
- Zero pyray/OpenGL/video-encoding overhead on comma (all rendering & TURZX USB output run on Jetson).
- Zero CPU when Jetson is not connected (blocked in select() without opening SubMaster or roadEncodeData).
- roadEncodeData HEVC forwarding activates ONLY when Jetson reports AR-ready AND ClusterHudDisplayMode in (4, 5, 6)
  AND (IsOnroad or ClusterHudDebug >= 1).
- Runs over JetLink V3 composite USB-NCM link (comma 192.168.60.1:7720 <-> Jetson 192.168.60.x), or private LAN.
"""
from __future__ import annotations

import errno
import ipaddress
import os
from pathlib import Path
import select
import signal
import socket
import struct
import sys
import time
import traceback

CARROT_DIR = Path(__file__).resolve().parent
CLUSTER_DIR = CARROT_DIR / "cluster"
OPENPILOT_ROOT = CARROT_DIR.parents[1]
for _p in (OPENPILOT_ROOT, CLUSTER_DIR):
  _s = str(_p)
  if _s not in sys.path:
    sys.path.insert(0, _s)

from openpilot.common.params import Params
from cluster_config import (
  CLUSTER_DISPLAY_MODE_AR_NAVI,
  CLUSTER_DISPLAY_MODE_PARAM,
  CLUSTER_ENCODER_PARAM,
  CLUSTER_HUD_DEBUG_PARAM,
  CLUSTER_HUD_PARAM,
  CLUSTER_LIVE_FPS_PARAM,
  CLUSTER_SCREEN_MODE_PARAM,
  CLUSTER_THEME_PARAM,
  cluster_display_ar_mode,
  cluster_theme_brightness_percent,
  current_cluster_theme,
  normalize_cluster_display_mode,
  normalize_cluster_encoder_mode,
  normalize_cluster_live_fps,
  normalize_cluster_screen_mode,
  normalize_cluster_theme_mode,
)
from cluster_jetson_protocol import (
  CLIENT_STATUS_AR_READY,
  CLIENT_STATUS_OFF,
  CLIENT_STATUS_PANEL,
  DEFAULT_JETSON_HUD_PORT,
  MAX_FRAME_PAYLOAD_BYTES,
  MSG_CLIENT_STATUS,
  MSG_MAP_HERE,
  MSG_MAP_TILE,
  MSG_MAP_WAY,
  MSG_MEDIA_ART,
  MSG_ROAD_HEVC,
  MSG_SNAPSHOT,
  MSG_SYNC_BUNDLE,
  MSG_SYNC_INFO,
  MSG_SYNC_REQUEST,
  pack_map_here,
  pack_map_tile,
  pack_map_way,
  pack_media_art,
  pack_road_hevc,
  pack_sync_bundle,
  pack_sync_info,
  send_frame,
  snapshot_to_payload,
  unpack_client_status,
  unpack_sync_request,
)
from cluster_jetson_sync import build_sync_bundle, compute_sync_manifest_summary
from cluster_vector_tile import HudTileFetcher

ACTIVE_MARKER = Path("/dev/shm/lxxnatic-jetson-hud.active")
V4L2_BUF_FLAG_KEYFRAME = 0x8
HEVC_STALE_S = 0.45
PARAM_POLL_S = 0.5
MAP_WAY_RESEND_S = 2.5
MAX_MAP_WAY_POINTS = 2048
_FRAME_HDR = struct.Struct("!BI")


def _boot_time_s() -> float:
  if hasattr(time, "CLOCK_BOOTTIME"):
    return time.clock_gettime(time.CLOCK_BOOTTIME)
  return time.monotonic()


def _allowed_peer(ip_text: str) -> bool:
  try:
    addr = ipaddress.ip_address(ip_text)
  except ValueError:
    return False
  return bool(addr.is_private or addr.is_loopback or addr.is_link_local)


def _set_marker(active: bool) -> None:
  try:
    if active:
      ACTIVE_MARKER.write_text(f"{os.getpid()}\n", encoding="utf-8")
    elif ACTIVE_MARKER.exists():
      ACTIVE_MARKER.unlink()
  except OSError:
    pass


def _read_hud_meta(params: Params) -> dict[str, object]:
  def get_int(key: str, default: int) -> int:
    try:
      return int(params.get_int(key))
    except Exception:
      return default

  def get_bool(key: str, default: bool) -> bool:
    try:
      return bool(params.get_bool(key))
    except Exception:
      return default

  hud_mode = get_int(CLUSTER_HUD_PARAM, 1)
  display_mode = normalize_cluster_display_mode(get_int(CLUSTER_DISPLAY_MODE_PARAM, 1))
  theme = normalize_cluster_theme_mode(get_int(CLUSTER_THEME_PARAM, 0))
  hud_debug = max(0, min(3, get_int(CLUSTER_HUD_DEBUG_PARAM, 0)))
  screen_mode = normalize_cluster_screen_mode(get_int(CLUSTER_SCREEN_MODE_PARAM, 0))
  encoder_mode = normalize_cluster_encoder_mode(get_int(CLUSTER_ENCODER_PARAM, 0))
  live_fps = normalize_cluster_live_fps(get_int(CLUSTER_LIVE_FPS_PARAM, 0))
  is_onroad = get_bool("IsOnroad", False)
  is_metric = get_bool("IsMetric", True)
  return {
    "hud_mode": hud_mode,
    "display_mode": display_mode,
    "theme": theme,
    "brightness": cluster_theme_brightness_percent(theme),
    "hud_debug": hud_debug,
    "screen_mode": screen_mode,
    "encoder_mode": encoder_mode,
    "live_fps": live_fps,
    "is_onroad": is_onroad,
    "is_metric": is_metric,
  }


def _resolve_frame_theme_and_brightness(
  meta: dict[str, object],
  ambient_dark: bool | None,
  *,
  now: float | None = None,
) -> tuple[str, int]:
  mode = normalize_cluster_theme_mode(meta.get("theme", "auto"))
  resolved = current_cluster_theme(mode, now=now, ambient_dark=ambient_dark)
  brightness = cluster_theme_brightness_percent(mode, now=now, ambient_dark=ambient_dark)
  return resolved.name, brightness


class _StatusReader:
  """Non-blocking reader for small control frames sent back from Jetson."""

  def __init__(self) -> None:
    self._buf = bytearray()
    self.status = CLIENT_STATUS_PANEL
    self._sync_request: tuple[str, str] | None = None

  def pop_sync_request(self) -> tuple[str, str] | None:
    req = self._sync_request
    self._sync_request = None
    return req

  def poll(self, sock: socket.socket) -> bool:
    """Drain any incoming bytes; returns False if the peer closed the connection."""
    while True:
      try:
        chunk = sock.recv(1024)
      except BlockingIOError:
        break
      except OSError as exc:
        if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
          break
        return False
      if not chunk:
        return False
      self._buf.extend(chunk)
    while len(self._buf) >= _FRAME_HDR.size:
      kind, length = _FRAME_HDR.unpack_from(self._buf, 0)
      if length > MAX_FRAME_PAYLOAD_BYTES:
        return False
      total = _FRAME_HDR.size + length
      if len(self._buf) < total:
        break
      payload = bytes(self._buf[_FRAME_HDR.size:total])
      del self._buf[:total]
      if kind == MSG_CLIENT_STATUS:
        try:
          self.status = unpack_client_status(payload)
        except ValueError:
          pass
      elif kind == MSG_SYNC_REQUEST:
        try:
          self._sync_request = unpack_sync_request(payload)
        except ValueError:
          pass
    return True


def _downsample_route(coords: tuple[tuple[float, float], ...], limit: int) -> tuple[tuple[float, float], ...]:
  if len(coords) <= limit:
    return coords
  step = (len(coords) - 1) / max(1, limit - 1)
  return tuple(coords[round(i * step)] for i in range(limit))


def _serve_client(conn: socket.socket, peer: tuple[str, int], params: Params, stop_flag: list[bool]) -> None:
  import cereal.messaging as messaging
  from cluster_live import OpenpilotLiveSource

  print(f"[jetson_cluster] Jetson HUD connected from {peer[0]}:{peer[1]}", flush=True)
  _set_marker(True)
  conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
  conn.setblocking(False)

  source = OpenpilotLiveSource(include_can=False, timeout_ms=0, include_ar=True)
  status_reader = _StatusReader()
  road_sock = None
  sent_keyframe = False
  last_art_hash = ""
  last_meta_t = 0.0
  meta = _read_hud_meta(params)
  last_logged_sensor_theme: str | None = None
  last_snapshot_t = 0.0
  last_here: tuple[float, float, float, float, float] | None = None
  last_here_t = 0.0
  last_way_coords: tuple[tuple[float, float], ...] = ()
  last_way_t = 0.0
  tile_fetcher: HudTileFetcher | None = None
  sent_tiles: set[tuple[int, int, int]] = set()
  sent_sync_bundle_hash: str | None = None

  def send_blocking(kind: int, payload: bytes, *, timeout: float = 2.0) -> None:
    conn.setblocking(True)
    conn.settimeout(timeout)
    try:
      send_frame(conn, kind, payload)
    finally:
      conn.setblocking(False)

  def close_road_sock() -> None:
    nonlocal road_sock, sent_keyframe
    road_sock = None
    sent_keyframe = False

  try:
    try:
      sync_hash, sync_file_count = compute_sync_manifest_summary(OPENPILOT_ROOT)
      if sync_hash:
        send_blocking(MSG_SYNC_INFO, pack_sync_info(sync_hash, sync_file_count))
    except Exception as exc:
      print(f"[jetson_cluster] failed to advertise HUD sync manifest: {exc}", flush=True)

    while not stop_flag[0]:
      now = time.monotonic()
      if not status_reader.poll(conn):
        break

      sync_req = status_reader.pop_sync_request()
      if sync_req is not None:
        try:
          bundle_hash, bundle_files, bundle_bytes = build_sync_bundle(OPENPILOT_ROOT)
          if bundle_hash and bundle_hash != sent_sync_bundle_hash:
            send_blocking(MSG_SYNC_BUNDLE, pack_sync_bundle(bundle_hash, bundle_bytes), timeout=10.0)
            sent_sync_bundle_hash = bundle_hash
            print(
              f"[jetson_cluster] sent HUD sync bundle ({bundle_hash[:12]}, {len(bundle_bytes)} bytes, {bundle_files} files) to {peer[0]}",
              flush=True,
            )
        except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
          raise
        except Exception as exc:
          print(f"[jetson_cluster] failed to build/send HUD sync bundle: {exc}", flush=True)

      if now - last_meta_t >= PARAM_POLL_S:
        meta = _read_hud_meta(params)
        last_meta_t = now

      display_mode = int(meta["display_mode"])
      output_allowed = display_mode != 0 and (bool(meta["is_onroad"]) or int(meta["hud_debug"]) >= 1)
      ar_active = cluster_display_ar_mode(display_mode)
      want_video = output_allowed and ar_active and status_reader.status == CLIENT_STATUS_AR_READY

      # 1. Manage roadEncodeData subscription strictly on-demand
      if want_video and road_sock is None:
        road_sock = messaging.sub_sock("roadEncodeData", conflate=False)
        sent_keyframe = False
      elif not want_video and road_sock is not None:
        close_road_sock()

      # 2. Forward fresh HEVC packets straight from encoderd (zero re-encoding on comma)
      if road_sock is not None:
        for _ in range(8):
          raw = messaging.recv_one_or_none(road_sock)
          if raw is None:
            break
          ed = raw.roadEncodeData
          idx = ed.idx
          t_eof_s = float(idx.timestampEof) / 1e9 if idx.timestampEof else float(raw.logMonoTime) / 1e9
          header = bytes(ed.header)
          data = bytes(ed.data)
          if not data:
            continue
          is_key = bool((int(idx.flags) & V4L2_BUF_FLAG_KEYFRAME) or len(header) > 0)
          if not sent_keyframe:
            if not is_key:
              continue
            sent_keyframe = True
          # Drop stale non-keyframes if link momentarily lagged; always keep keyframes so decoder recovers.
          age = _boot_time_s() - t_eof_s
          if not is_key and age > HEVC_STALE_S:
            continue
          pkt = pack_road_hevc(
            frame_id=int(idx.frameId),
            t_eof_s=t_eof_s,
            width=int(ed.width),
            height=int(ed.height),
            is_keyframe=is_key,
            data=(header + data) if header else data,
            flags=int(idx.flags) & 0xFF,
          )
          send_blocking(MSG_ROAD_HEVC, pkt)

      # 3. Stream telemetry snapshot (20 Hz in AR/vision modes for tight overlay sync, 10 Hz otherwise)
      snapshot_period = 0.05 if ar_active else 0.10
      if now - last_snapshot_t >= snapshot_period:
        state = source.update()
        ambient_dark = source.ambient_dark()
        frame_meta = dict(meta)
        resolved_theme, resolved_brightness = _resolve_frame_theme_and_brightness(meta, ambient_dark)
        if normalize_cluster_theme_mode(meta.get("theme", "auto")) == "sensor":
          if resolved_theme != last_logged_sensor_theme:
            summary = source.ambient_sensor_summary() if hasattr(source, "ambient_sensor_summary") else None
            print(
              f"[jetson_cluster] ClusterHudTheme=3 -> {resolved_theme} "
              f"({resolved_brightness}%) ({summary or 'KST fallback'})",
              flush=True,
            )
            last_logged_sensor_theme = resolved_theme
        else:
          last_logged_sensor_theme = None
        frame_meta["theme"] = resolved_theme
        frame_meta["brightness"] = resolved_brightness
        frame_meta["sent_mono"] = round(now, 6)
        frame_meta["sent_boot"] = round(_boot_time_s(), 6)

        media = state.phone_media
        if media is not None and media.art_base64:
          art_hash = media.art_hash or str(hash(media.art_base64))
          if art_hash != last_art_hash:
            send_blocking(MSG_MEDIA_ART, pack_media_art(art_hash, media.art_mime, media.art_base64))
            last_art_hash = art_hash

        send_blocking(MSG_SNAPSHOT, snapshot_to_payload(state, frame_meta))
        last_snapshot_t = now

        # 4. Mode 5 minimap: forward GPS Here, vector road tiles & navRoute Way only while in Mode 5
        if display_mode == CLUSTER_DISPLAY_MODE_AR_NAVI and status_reader.status != CLIENT_STATUS_OFF:
          here = source.latest_gps_here()
          if here is not None:
            if here != last_here:
              send_blocking(MSG_MAP_HERE, pack_map_here(*here))
              last_here = here
              last_here_t = now
            elif now - last_here_t >= 0.5:
              if float(state.speed_kph or 0.0) < 1.8:
                send_blocking(MSG_MAP_HERE, pack_map_here(_boot_time_s(), here[1], here[2], here[3], 0.0))
              else:
                send_blocking(MSG_MAP_HERE, pack_map_here(*here))
              last_here_t = now
            if tile_fetcher is None:
              tile_fetcher = HudTileFetcher()
            tile_fetcher.request_around(here[1], here[2])
          if tile_fetcher is not None:
            for z, tx, ty, tile_bytes in tile_fetcher.drain_ready(limit=4):
              tile_key = (z, tx, ty)
              if tile_key in sent_tiles:
                continue
              send_blocking(MSG_MAP_TILE, pack_map_tile(z, tx, ty, tile_bytes))
              sent_tiles.add(tile_key)
          route = source.latest_nav_route_coords()
          if route and (route != last_way_coords or now - last_way_t >= MAP_WAY_RESEND_S):
            send_blocking(MSG_MAP_WAY, pack_map_way(_downsample_route(route, MAX_MAP_WAY_POINTS)))
            last_way_coords = route
            last_way_t = now

      # Sleep briefly until next tick or incoming client status
      sleep_s = 0.01 if road_sock is not None else 0.025
      try:
        select.select([conn], [], [], sleep_s)
      except (OSError, ValueError):
        break
  except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError) as exc:
    print(f"[jetson_cluster] Jetson HUD disconnected: {exc}", flush=True)
  finally:
    close_road_sock()
    if tile_fetcher is not None:
      tile_fetcher.close()
    source.close()
    _set_marker(False)
    try:
      conn.close()
    except OSError:
      pass


def main() -> None:
  try:
    os.nice(12)
  except OSError:
    pass

  bind_host = os.environ.get("JETSON_CLUSTER_BIND", "0.0.0.0").strip() or "0.0.0.0"
  port = int(os.environ.get("JETSON_CLUSTER_PORT", str(DEFAULT_JETSON_HUD_PORT)))
  stop_flag = [False]

  def _handle_signal(_signum, _frame) -> None:
    stop_flag[0] = True

  signal.signal(signal.SIGTERM, _handle_signal)
  signal.signal(signal.SIGINT, _handle_signal)

  params = Params()
  server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
  server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
  server.bind((bind_host, port))
  server.listen(2)
  server.setblocking(False)
  print(f"[jetson_cluster] listening on {bind_host}:{port} (waiting for Jetson HUD host)", flush=True)

  try:
    while not stop_flag[0]:
      try:
        readable, _, _ = select.select([server], [], [], 2.0)
      except InterruptedError:
        continue
      if not readable:
        continue
      try:
        conn, peer = server.accept()
      except BlockingIOError:
        continue
      if not _allowed_peer(peer[0]):
        print(f"[jetson_cluster] rejected non-local peer {peer[0]}", flush=True)
        conn.close()
        continue
      try:
        _serve_client(conn, peer, params, stop_flag)
      except Exception:
        traceback.print_exc()
        _set_marker(False)
        try:
          conn.close()
        except OSError:
          pass
  finally:
    _set_marker(False)
    try:
      server.close()
    except OSError:
      pass


if __name__ == "__main__":
  main()
