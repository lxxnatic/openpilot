#!/usr/bin/env python3
"""LXXNATIC Jetson Orin Nano External Cluster HUD Host.

Connects to comma's lightweight jetson_cluster TCP bridge (192.168.60.1:7720 over JetLink V3 composite USB-NCM),
renders ClusterHudDisplayMode 1..6 (Mode 4 AR camera, Mode 5 AR + Navi HUD, Mode 6 pure vision camera + Option B park screen)
using the exact selfdrive/carrot/cluster renderer on Jetson's GPU, and drives a TURZX 9.2"/12.3" USB monitor plugged
into the Jetson — keeping comma's CPU/GPU completely free of cluster rendering and video re-encoding.
"""
from __future__ import annotations

import argparse
from collections import OrderedDict
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback


def _setup_paths() -> None:
  here = Path(__file__).resolve().parent
  candidates = [
    here,
    here / "cluster",
    here.parents[1] / "selfdrive" / "carrot" / "cluster",
    here.parents[1],
    Path("/opt/lxxnatic-cluster/app/cluster"),
    Path("/opt/lxxnatic-cluster/app"),
  ]
  for path in candidates:
    if path.is_dir():
      text = str(path)
      if text not in sys.path:
        sys.path.insert(0, text)


_setup_paths()

import cluster_ar as AR
from cluster_config import (
  CLUSTER_DISPLAY_MODE_DEFAULT,
  CLUSTER_DISPLAY_MODE_OFF,
  DESIGN_HEIGHT,
  DESIGN_WIDTH,
  normalize_cluster_brightness_percent,
  normalize_cluster_display_mode,
  normalize_cluster_screen_mode,
  normalize_cluster_theme_mode,
)
from cluster_h264_pipeline import (
  DEFAULT_H264_DEVICE,
  DEFAULT_H264_ENCODER_ALIGN,
  DEFAULT_H264_FFMPEG,
  DEFAULT_H264_LIBRARY,
  DEFAULT_H264_RATE_CONTROL,
  DEFAULT_H264_SLICE_MAX_BYTES,
  H264UsbPipeline,
)
from cluster_jetson_protocol import (
  CLIENT_STATUS_AR_READY,
  CLIENT_STATUS_OFF,
  CLIENT_STATUS_PANEL,
  DEFAULT_JETSON_HUD_HOST,
  DEFAULT_JETSON_HUD_PORT,
  MSG_CLIENT_STATUS,
  MSG_MAP_HERE,
  MSG_MAP_TILE,
  MSG_MAP_WAY,
  MSG_MEDIA_ART,
  MSG_ROAD_HEVC,
  MSG_SNAPSHOT,
  pack_client_status,
  read_frame,
  send_frame,
  snapshot_from_payload,
  unpack_map_here,
  unpack_map_tile,
  unpack_map_way,
  unpack_media_art,
  unpack_road_hevc,
)
from cluster_live import standby_state
from cluster_models import ClusterUiState
from cluster_renderer import ClusterUiRenderer
from cluster_usb_display import (
  TuringUsbDisplay,
  find_supported_usb_product,
  product_id_for_hud_mode,
  product_label,
)
from cluster_usb_pipeline import AsyncJpegUsbPipeline
from jetson_road_video import JetsonRoadVideoHub, decoder_available

ART_CACHE_MAX = 16
COMMA_STALE_SLEEP_S = 15.0
BRIGHTNESS_RESEND_S = 5.0


class CommaBridgeClient:
  """Auto-reconnecting TCP receiver feeding snapshots, album art, HEVC road frames, and minimap data."""

  def __init__(self, host: str, port: int, video_hub: JetsonRoadVideoHub) -> None:
    self.host = host
    self.port = int(port)
    self.video_hub = video_hub

    self._lock = threading.Lock()
    self._state: ClusterUiState = standby_state()
    self._meta: dict[str, object] = {
      "hud_mode": 1,
      "display_mode": CLUSTER_DISPLAY_MODE_DEFAULT,
      "theme": "auto",
      "brightness": 80,
      "hud_debug": 0,
      "screen_mode": 0,
      "encoder_mode": 0,
      "live_fps": 0.0,
      "is_onroad": False,
      "is_metric": True,
    }
    self._last_rx_mono = 0.0
    self._connected = False
    self._art_cache: OrderedDict[str, tuple[str, str]] = OrderedDict()
    self._status = CLIENT_STATUS_OFF
    self._status_dirty = True
    self._stop = False
    self._sock: socket.socket | None = None
    self._thread = threading.Thread(target=self._run, name="comma-hud-bridge", daemon=True)

  def start(self) -> None:
    self._thread.start()

  def set_client_status(self, status: int) -> None:
    with self._lock:
      if status != self._status:
        self._status = int(status)
        self._status_dirty = True

  def latest(self) -> tuple[ClusterUiState, dict[str, object], float, bool]:
    with self._lock:
      return self._state, dict(self._meta), self._last_rx_mono, self._connected

  def close(self) -> None:
    self._stop = True
    sock = self._sock
    if sock is not None:
      try:
        sock.shutdown(socket.SHUT_RDWR)
      except OSError:
        pass
      try:
        sock.close()
      except OSError:
        pass
    self._thread.join(timeout=2.0)

  def _send_status_if_needed(self, sock: socket.socket, last_sent_t: float) -> float:
    now = time.monotonic()
    with self._lock:
      dirty = self._status_dirty
      status = self._status
      if dirty:
        self._status_dirty = False
    if dirty or (now - last_sent_t >= 2.0):
      send_frame(sock, MSG_CLIENT_STATUS, pack_client_status(status))
      return now
    return last_sent_t

  def _run(self) -> None:
    while not self._stop:
      sock: socket.socket | None = None
      try:
        sock = socket.create_connection((self.host, self.port), timeout=3.0)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.settimeout(5.0)
        self._sock = sock
        with self._lock:
          self._connected = True
          self._status_dirty = True
        print(f"[jetson_cluster_host] connected to comma bridge {self.host}:{self.port}", flush=True)

        last_status_t = 0.0
        while not self._stop:
          last_status_t = self._send_status_if_needed(sock, last_status_t)
          try:
            frame = read_frame(sock)
          except socket.timeout:
            continue
          if frame is None:
            break
          kind, payload = frame
          rx_mono = time.monotonic()
          if kind == MSG_SNAPSHOT:
            with self._lock:
              art_cache_view = dict(self._art_cache)
            state, meta = snapshot_from_payload(payload, art_cache=art_cache_view)
            sent_boot = meta.get("sent_boot")
            if isinstance(sent_boot, (int, float)):
              self.video_hub.push_clock(float(sent_boot), rx_mono)
            with self._lock:
              self._state = state
              self._meta = meta
              self._last_rx_mono = rx_mono
          elif kind == MSG_MEDIA_ART:
            art_hash, art_mime, art_b64 = unpack_media_art(payload)
            if art_hash and art_b64:
              with self._lock:
                self._art_cache[art_hash] = (art_mime, art_b64)
                self._art_cache.move_to_end(art_hash)
                while len(self._art_cache) > ART_CACHE_MAX:
                  self._art_cache.popitem(last=False)
          elif kind == MSG_ROAD_HEVC:
            frame_id, t_eof_s, width, height, is_key, _flags, data = unpack_road_hevc(payload)
            self.video_hub.push_hevc(frame_id, t_eof_s, width, height, is_key, data, rx_mono)
          elif kind == MSG_MAP_HERE:
            self.video_hub.push_map_here(*unpack_map_here(payload))
          elif kind == MSG_MAP_WAY:
            self.video_hub.push_map_way(unpack_map_way(payload))
          elif kind == MSG_MAP_TILE:
            self.video_hub.push_map_tile(*unpack_map_tile(payload))
      except OSError as exc:
        if not self._stop:
          print(f"[jetson_cluster_host] waiting for comma {self.host}:{self.port} ({exc})", flush=True)
      except Exception:
        traceback.print_exc()
      finally:
        with self._lock:
          self._connected = False
        self.video_hub.reset_stream()
        self._sock = None
        if sock is not None:
          try:
            sock.close()
          except OSError:
            pass
      if not self._stop:
        time.sleep(1.5)


def _ffmpeg_has_encoder(ffmpeg_path: str, encoder: str) -> bool:
  try:
    result = subprocess.run(
      [ffmpeg_path, "-hide_banner", "-encoders"],
      stdout=subprocess.PIPE,
      stderr=subprocess.DEVNULL,
      text=True,
      timeout=5,
      check=False,
    )
    if result.returncode != 0:
      return False
    return any(
      len(parts) >= 2 and parts[1] == encoder
      for line in result.stdout.splitlines()
      for parts in (line.split(),)
    )
  except (OSError, subprocess.SubprocessError):
    return False


def _open_usb_output(
  usb_display: TuringUsbDisplay,
  codec: str,
  fps: int,
) -> tuple[str, H264UsbPipeline | None, AsyncJpegUsbPipeline | None]:
  if codec == "h264":
    if not _ffmpeg_has_encoder(DEFAULT_H264_FFMPEG, "libx264"):
      print(
        f"[jetson_cluster_host] {DEFAULT_H264_FFMPEG} lacks libx264; falling back to async JPEG",
        flush=True,
      )
    else:
      try:
        bitrate = "4M" if fps >= 20 else "3M"
        h264 = H264UsbPipeline(
          usb_display,
          480,
          1920,
          DEFAULT_H264_ENCODER_ALIGN,
          max(1, int(fps)),
          bitrate,
          1,
          "ffmpeg",
          DEFAULT_H264_LIBRARY,
          DEFAULT_H264_FFMPEG,
          "libx264",
          DEFAULT_H264_DEVICE,
          "rgba",
          DEFAULT_H264_SLICE_MAX_BYTES,
          DEFAULT_H264_RATE_CONTROL,
          0,
          0,
          False,
          True,
          None,
          False,
          0.0,
        )
        h264.start()
        print(f"[jetson_cluster_host] TURZX USB H264 (ffmpeg libx264) started at {fps} FPS", flush=True)
        return "h264", h264, None
      except Exception as exc:
        print(f"[jetson_cluster_host] H264 pipeline failed ({exc}); falling back to async JPEG", flush=True)

  jpeg = AsyncJpegUsbPipeline(usb_display)
  jpeg.start()
  print("[jetson_cluster_host] TURZX USB async JPEG pipeline started", flush=True)
  return "jpeg", None, jpeg


def _run_session(args: argparse.Namespace, bridge: CommaBridgeClient, ar_ready: bool, stop_flag: list[bool]) -> None:
  window_mode = bool(args.window)
  usb_display: TuringUsbDisplay | None = None
  h264_pipeline: H264UsbPipeline | None = None
  jpeg_pipeline: AsyncJpegUsbPipeline | None = None
  active_codec = args.codec

  if not window_mode:
    _, meta, _, _ = bridge.latest()
    expected_pid = product_id_for_hud_mode(int(meta.get("hud_mode", 1)))
    found_pid = find_supported_usb_product(expected_pid) or find_supported_usb_product(None)
    if found_pid is None:
      bridge.set_client_status(CLIENT_STATUS_OFF)
      time.sleep(2.0)
      return
    print(f"[jetson_cluster_host] found {product_label(found_pid)} on Jetson USB", flush=True)
    usb_display = TuringUsbDisplay(
      brightness=80,
      display_fps=args.fps if active_codec == "h264" else 0,
      jpeg_quality=args.jpeg_quality,
      expected_product_id=found_pid,
    )
    usb_display.open()

  renderer = ClusterUiRenderer(
    width=DESIGN_WIDTH,
    height=DESIGN_HEIGHT,
    title="LXXNATIC Jetson Cluster",
    target_fps=0,
    theme_mode="auto",
    screen_mode=0,
    display_mode=CLUSTER_DISPLAY_MODE_DEFAULT,
  )

  try:
    renderer.open(hidden=not window_mode)
    if usb_display is not None:
      active_codec, h264_pipeline, jpeg_pipeline = _open_usb_output(usb_display, active_codec, args.fps)
    bridge.set_client_status(CLIENT_STATUS_AR_READY if ar_ready else CLIENT_STATUS_PANEL)

    panel_sleeping = False
    last_brightness = -1
    last_brightness_t = 0.0
    frame_interval = 1.0 / max(1.0, float(args.fps))

    while not stop_flag[0]:
      if window_mode and renderer.should_close():
        stop_flag[0] = True
        break

      frame_t0 = time.perf_counter()
      state, meta, last_rx, connected = bridge.latest()
      now_mono = time.monotonic()

      display_mode = normalize_cluster_display_mode(int(meta.get("display_mode", CLUSTER_DISPLAY_MODE_DEFAULT)))
      theme = normalize_cluster_theme_mode(str(meta.get("theme", "auto")))
      screen_mode = normalize_cluster_screen_mode(int(meta.get("screen_mode", 0)))
      is_onroad = bool(meta.get("is_onroad", False))
      hud_debug = int(meta.get("hud_debug", 0))
      is_metric = bool(meta.get("is_metric", True))
      brightness = normalize_cluster_brightness_percent(int(meta.get("brightness", 80)))

      comma_fresh = connected or (last_rx > 0.0 and (now_mono - last_rx) < COMMA_STALE_SLEEP_S)
      output_allowed = (display_mode != CLUSTER_DISPLAY_MODE_OFF) and (is_onroad or hud_debug >= 1) and comma_fresh

      if not window_mode and not output_allowed:
        if not panel_sleeping and usb_display is not None:
          try:
            usb_display.set_brightness(0, force=True)
          except Exception:
            pass
          panel_sleeping = True
          last_brightness = 0
        time.sleep(0.25)
        continue

      if panel_sleeping:
        panel_sleeping = False
        last_brightness = -1

      renderer.is_metric = is_metric
      if renderer.display_mode != display_mode:
        renderer.set_display_mode(display_mode)
      if renderer.theme_mode != theme:
        renderer.set_theme_mode(theme)
      if renderer.screen_mode != screen_mode:
        renderer.set_screen_mode(screen_mode)

      if usb_display is not None:
        if brightness != last_brightness or (now_mono - last_brightness_t) >= BRIGHTNESS_RESEND_S:
          usb_display.set_brightness(brightness, force=(brightness != last_brightness))
          last_brightness = brightness
          last_brightness_t = now_mono

      if window_mode:
        renderer.render_frame(state)
      elif h264_pipeline is not None:
        with renderer.render_to_rgba_buffer(
          state,
          portrait_upload=True,
          output_width=h264_pipeline.encoder_width,
          output_height=h264_pipeline.encoder_height,
        ) as (rgba, img_w, img_h):
          h264_pipeline.submit_rgba(rgba, img_w, img_h)
      elif jpeg_pipeline is not None:
        jpeg_pipeline.wait_for_capacity(timeout=0.5)
        rgba, img_w, img_h = renderer.render_to_rgba_bytes(state, portrait_upload=True)
        jpeg_pipeline.submit_rgba(rgba, img_w, img_h)

      elapsed = time.perf_counter() - frame_t0
      if elapsed < frame_interval:
        time.sleep(frame_interval - elapsed)
  finally:
    bridge.set_client_status(CLIENT_STATUS_OFF)
    if h264_pipeline is not None:
      try:
        h264_pipeline.close()
      except Exception:
        pass
    if jpeg_pipeline is not None:
      try:
        jpeg_pipeline.close()
      except Exception:
        pass
    try:
      renderer.close()
    except Exception:
      pass
    if usb_display is not None:
      try:
        usb_display.set_brightness(0, force=True)
      except Exception:
        pass
      try:
        usb_display.close()
      except Exception:
        pass


def main() -> None:
  parser = argparse.ArgumentParser(description="LXXNATIC Jetson Orin Nano External Cluster HUD Host")
  parser.add_argument("--host", default=os.environ.get("JETSON_HUD_HOST", DEFAULT_JETSON_HUD_HOST))
  parser.add_argument("--port", type=int, default=int(os.environ.get("JETSON_HUD_PORT", str(DEFAULT_JETSON_HUD_PORT))))
  parser.add_argument("--fps", type=int, default=int(os.environ.get("JETSON_HUD_FPS", "20")))
  parser.add_argument("--codec", choices=("h264", "jpeg"), default=os.environ.get("JETSON_HUD_CODEC", "h264"))
  parser.add_argument("--jpeg-quality", type=int, default=72)
  parser.add_argument("--window", action="store_true", help="Render to local desktop window instead of TURZX USB")
  args = parser.parse_args()

  stop_flag = [False]

  def _handle_signal(_signum, _frame) -> None:
    stop_flag[0] = True

  signal.signal(signal.SIGTERM, _handle_signal)
  signal.signal(signal.SIGINT, _handle_signal)

  ar_ready = decoder_available()
  print(f"[jetson_cluster_host] starting (comma={args.host}:{args.port}, fps={args.fps}, ar_decoder={ar_ready})", flush=True)

  video_hub = JetsonRoadVideoHub()
  if ar_ready:
    AR.open_video = lambda pictures=True: video_hub.attach(pictures)
  else:
    AR.open_video = None

  bridge = CommaBridgeClient(args.host, args.port, video_hub)
  bridge.start()

  try:
    while not stop_flag[0]:
      try:
        _run_session(args, bridge, ar_ready, stop_flag)
      except Exception as exc:
        print(f"[jetson_cluster_host] session error: {exc}; retrying in 2s", flush=True)
        traceback.print_exc()
        time.sleep(2.0)
  finally:
    bridge.close()
    video_hub.close()


if __name__ == "__main__":
  main()
