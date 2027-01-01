"""Jetson-side HEVC road video decoder and minimap feeder for ClusterHudDisplayMode 4, 5 & 6.

Implements the exact interface expected by cluster_ar_draw.ArView (latest(), map, shift, failed, close())
without requiring pycapnp or cereal on Jetson Orin Nano.
"""
from __future__ import annotations

from collections import deque
import math
import threading
import time
from typing import Sequence

import numpy as np

try:
  import cluster_ar as AR
  import cluster_map as MAP
  from cluster_vector_tile import decode_mvt_roads
except ModuleNotFoundError:
  from openpilot.selfdrive.carrot.cluster import cluster_ar as AR
  from openpilot.selfdrive.carrot.cluster import cluster_map as MAP
  from openpilot.selfdrive.carrot.cluster.cluster_vector_tile import decode_mvt_roads

_SIZE_NORMALIZE: dict[tuple[int, int], tuple[int, int]] = {
  (1344, 768): (1344, 760),
  (1928, 1216): (1928, 1208),
}


def decoder_available() -> bool:
  """Return True if PyAV HEVC decoding is available on this Jetson."""
  try:
    import av  # type: ignore

    ctx = av.CodecContext.create("hevc", "r")
    return ctx is not None
  except Exception:
    return False


def _unpack_yuv420p_planes(
  y_plane,
  u_plane,
  v_plane,
  y_stride: int,
  u_stride: int,
  v_stride: int,
  size: tuple[int, int],
) -> tuple[np.ndarray, tuple[bytes, bytes, bytes], tuple[int, int, int]]:
  w_out, h_out = size
  cw, ch = w_out // 2, h_out // 2
  luma = np.ascontiguousarray(np.frombuffer(bytes(y_plane), dtype=np.uint8).reshape(-1, y_stride)[:h_out, :w_out])
  u_arr = np.ascontiguousarray(np.frombuffer(bytes(u_plane), dtype=np.uint8).reshape(-1, u_stride)[:ch, :cw])
  v_arr = np.ascontiguousarray(np.frombuffer(bytes(v_plane), dtype=np.uint8).reshape(-1, v_stride)[:ch, :cw])
  return luma, (luma.tobytes(), u_arr.tobytes(), v_arr.tobytes()), (w_out, cw, cw)


class _VideoSession:
  """Lightweight handle returned by AR.open_video(pictures) so ArView.close() never tears down the TCP receiver."""

  def __init__(self, hub: JetsonRoadVideoHub, pictures: bool = True) -> None:
    self._hub = hub
    self.pictures = bool(pictures)
    self._closed = False

  @property
  def map(self) -> MAP.RoadMap:
    return self._hub.map

  @map.setter
  def map(self, value: MAP.RoadMap) -> None:
    if value is not None:
      self._hub.map = value

  @property
  def shift(self) -> float | None:
    return self._hub.shift

  @property
  def failed(self) -> bool:
    return self._closed or self._hub.failed

  def latest(self) -> AR.Picture | None:
    if self._closed or not self.pictures:
      return None
    return self._hub.latest()

  def close(self) -> None:
    self._closed = True


class JetsonRoadVideoHub:
  """Receives raw HEVC packets + GPS/route map packets from comma and decodes frames on a dedicated thread."""

  def __init__(self) -> None:
    self.map = MAP.RoadMap()
    self.shift: float | None = None
    self.failed = False

    self._lock = threading.Lock()
    self._cond = threading.Condition(self._lock)
    self._queue: deque[tuple[int, float, int, int, bool, bytes, float]] = deque()
    self._latest: AR.Picture | None = None
    self._stop = False
    self._steady = AR.Steady()
    self._flow = AR.Flow()
    self._last_t: float | None = None
    self._thread: threading.Thread | None = None

  def start(self) -> None:
    with self._lock:
      if self._thread is not None and self._thread.is_alive():
        return
      self._stop = False
      self.failed = False
      self._thread = threading.Thread(target=self._decode_loop, name="jetson-hevc-dec", daemon=True)
      self._thread.start()

  def attach(self, pictures: bool = True) -> _VideoSession:
    self.start()
    return _VideoSession(self, pictures=pictures)

  def reset_stream(self) -> None:
    """Clear buffered frames on reconnect so stale pictures are never shown."""
    with self._lock:
      self._queue.clear()
      self._latest = None
      self._steady = AR.Steady()
      self._flow = AR.Flow()
      self._last_t = None

  def push_clock(self, comma_boot_s: float, rx_mono: float) -> None:
    """Track (jetson_monotonic - comma_boot_time) using minimum-latency anchoring."""
    if not math.isfinite(comma_boot_s) or comma_boot_s <= 0.0:
      return
    sample = rx_mono - comma_boot_s
    if self.shift is None or abs(sample - self.shift) > 1.5:
      self.shift = sample
    elif sample < self.shift:
      # Faster arrival reveals a tighter lower bound on link offset.
      self.shift = self.shift * 0.7 + sample * 0.3
    else:
      self.shift = self.shift * 0.995 + sample * 0.005

  def push_hevc(
    self,
    frame_id: int,
    t_eof_s: float,
    width: int,
    height: int,
    is_keyframe: bool,
    data: bytes,
    rx_mono: float,
  ) -> None:
    if not data:
      return
    self.push_clock(t_eof_s, rx_mono)
    with self._cond:
      # Bound queue to keep camera glass-to-glass latency low; drop oldest non-keyframe first.
      if len(self._queue) >= 4:
        if is_keyframe:
          self._queue.clear()
        else:
          self._queue.popleft()
      self._queue.append((frame_id, t_eof_s, width, height, is_keyframe, data, rx_mono))
      self._cond.notify()

  def push_map_here(self, t_s: float, lat: float, lon: float, bearing_deg: float, speed_mps: float) -> None:
    try:
      place = MAP.tile_place(lat, lon)
      self.map.at = MAP.Here(
        float(t_s),
        place,
        float(lat),
        float(bearing_deg),
        max(0.0, float(speed_mps)),
        time.monotonic(),
      )
    except Exception:
      pass

  def push_map_way(self, coords: Sequence[tuple[float, float]]) -> None:
    if len(coords) < 2:
      self.map.route = np.empty((0, 2))
      return
    pts = np.array([MAP.tile_place(lat, lon) for lat, lon in coords], dtype=float)
    self.map.route = pts
    self.map.route_at = time.monotonic()

  def push_map_tile(self, z: int, tx: int, ty: int, data: bytes) -> None:
    if not data:
      return
    try:
      roads = decode_mvt_roads(data, z=z)
      self.map.put_tile(z, tx, ty, data, roads)
    except Exception:
      pass

  def latest(self) -> AR.Picture | None:
    with self._lock:
      return self._latest

  def close(self) -> None:
    with self._cond:
      self._stop = True
      self._queue.clear()
      self._cond.notify_all()
    thread = self._thread
    if thread is not None and thread.is_alive():
      thread.join(timeout=2.0)

  def _decode_loop(self) -> None:
    try:
      import av  # type: ignore

      codec = av.CodecContext.create("hevc", "r")
      codec.thread_type = "AUTO"
      codec.thread_count = 2
    except Exception as exc:
      print(f"[jetson_road_video] PyAV HEVC decoder unavailable: {exc}", flush=True)
      self.failed = True
      return

    need_keyframe = True
    while True:
      with self._cond:
        while not self._queue and not self._stop:
          self._cond.wait(timeout=0.5)
        if self._stop:
          return
        item = self._queue.popleft()

      frame_id, t_eof_s, pkt_w, pkt_h, is_key, data, rx_mono = item
      if need_keyframe:
        if not is_key:
          continue
        need_keyframe = False

      try:
        packet = av.Packet(data)
        frames = codec.decode(packet)
      except Exception:
        # Reset decoder and wait for next IDR keyframe
        try:
          codec.flush_buffers()
        except Exception:
          pass
        need_keyframe = True
        continue

      for frame in frames:
        if frame.format.name != "yuv420p":
          frame = frame.reformat(format="yuv420p")
        w, h = int(frame.width or pkt_w), int(frame.height or pkt_h)
        size = _SIZE_NORMALIZE.get((w, h), (w, h))
        if size not in AR.FOCAL:
          continue

        y_plane, u_plane, v_plane = frame.planes[0], frame.planes[1], frame.planes[2]
        y_stride, u_stride, v_stride = int(y_plane.line_size), int(u_plane.line_size), int(v_plane.line_size)
        luma, (y_bytes, u_bytes, v_bytes), (y_stride, u_stride, v_stride) = _unpack_yuv420p_planes(
          y_plane, u_plane, v_plane, y_stride, u_stride, v_stride, size
        )
        dt = 0.0 if self._last_t is None else max(0.0, t_eof_s - self._last_t)
        self._last_t = t_eof_s
        lift = self._steady.update(luma, dt)
        # Road region brightness for smooth night-time gamma boost in CameraPicture shader
        road_patch = luma[size[1] // 2 : int(size[1] * 0.92), size[0] // 4 : (3 * size[0]) // 4]
        light = float(road_patch.mean()) if road_patch.size else 128.0

        now = time.monotonic()
        shift = self.shift if self.shift is not None else (rx_mono - t_eof_s)
        taken = t_eof_s + shift
        until, settled = self._flow.came(t_eof_s, taken, now)

        picture = AR.Picture(
          frame_id=frame_id,
          t=t_eof_s,
          size=size,
          planes=(y_bytes, u_bytes, v_bytes),
          strides=(y_stride, u_stride, v_stride),
          lift=lift,
          light=light,
          taken=taken,
          until=until,
          settled=settled,
        )
        with self._lock:
          self._latest = picture
