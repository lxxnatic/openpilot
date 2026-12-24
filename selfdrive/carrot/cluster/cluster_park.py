"""The park screen of HUD layout 3 (ClusterHudDisplayMode 3), pure logic; cluster_park_draw.py draws it.

Ported from leehyuk1108/carrotpilot WIP-FR's cluster_screens (its park screen only, 2026-12-22): with the car in P the
driving layout gives way to the phone's song (cover, title, artist, progress) over the cover's own colours, with how
long the car has been in P on the right. Without a song, or a few seconds after it pauses, a large clock with the date
takes the song's place over slow drifting light. What this branch changes for an EV6 (asked for):
- no "fuel burned idling" figure: an electric car burns none
- no status row (gear, fuel, outside temperature, clock) at the top right; while the song is up the driving layout's
  clock stays in its place at the top centre, and it gives way to the large one on the left when that comes
- Asta Sans, this layout's font, instead of Wanted Sans

It comes PARK_DELAY_S after P is engaged, but not in the first PARK_AFTER_START_S after the car starts (a car just
started sits in P), and leaves as soon as the gear does. The HUD only runs onroad, so WIP-FR's welcome and drive summary
have no place here. Everything is free of raylib so it can be tested on a Mac.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

try:
  import cluster_layout3 as L3
  from cluster_config import kst_time_tuple
except ModuleNotFoundError:
  from openpilot.selfdrive.carrot.cluster import cluster_layout3 as L3
  from openpilot.selfdrive.carrot.cluster.cluster_config import kst_time_tuple

Color = tuple[int, int, int, int]

# --- when ------------------------------------------------------------------------------------------------------------
PARK_DELAY_S = 3.0          # P this long before the park screen takes over (a pass through P while shifting does not)
PARK_AFTER_START_S = 180.0  # nor in the first 3 minutes after the car starts
GEAR_HOLD_S = 3.0           # without a gear (no carState) the last one stands this long; past it the car is off

# transitions: the backdrop eases in first, then each group rises a little into place one after another; leaving, the
# groups go first and the backdrop follows. Times, not frames: the panel runs at 5-30 FPS.
SCREEN_BG_IN_S = 0.7
ITEM_IN_S = 0.9
ITEM_RISE = 14.0            # px a group rises into place
LEAVE_S = 0.55
LEAVE_ITEMS = 0.4           # of a leave: the groups go in its first part, the backdrop from LEAVE_BG_FROM to its end
LEAVE_BG_FROM = 0.4
ITEM_LEAVE_DRIFT = 8.0      # px a group drifts up while it goes
MIX_S = 1.4                 # between the song and the clock (each half: one goes, one comes)
TRACK_XF_S = 0.8            # one song's cover and backdrop into the next
PAUSE_GRACE_S = 4.0         # a song paused this long gives its place to the clock

# --- colours ---------------------------------------------------------------------------------------------------------
LABEL: Color = (255, 255, 255, 179)       # .7
ARTIST: Color = (255, 255, 255, 191)      # .75
SMALL: Color = (255, 255, 255, 153)       # .6
MUTED: Color = (255, 255, 255, 166)       # .65
BAR_TRACK: Color = (255, 255, 255, 56)    # .22
HAIRLINE: Color = (255, 255, 255, 46)     # .18
COVER_LINE: Color = (255, 255, 255, 41)   # .16
COVER_EMPTY: Color = (30, 36, 48, 255)
COVER_NOTE: Color = (226, 232, 240, 150)  # the note on a cover without art

# --- layout (design px) ----------------------------------------------------------------------------------------------
NORMAL_LH = (952 + 241) / 1000   # Asta Sans "normal" line height, em


def line_h(size: float) -> float:
  return size * NORMAL_LH


COVER_X, COVER_Y, COVER = 90.0, 50.0, 360.0
COVER_R = 28.0
SHADOW_REACH, SHADOW_DY = 120.0, 30.0    # the cover's box-shadow 0 30px 70px rgba(0,0,0,.6)
SHADOW_BLUR, SHADOW_ALPHA = 70.0, 0.6
SHADOW_SCALE = 4                         # drawn at a quarter of its size
META_X, META_TOP, META_W = 510.0, 101.5, 760.0     # its ink as far from the top as from the bottom
META_TITLE, META_TITLE_SPACING = 88.0, -0.04
META_ARTIST = 36.0
META_BAR_W, META_BAR_H = 620.0, 6.0
META_TIME = 20.0
META_BLANK = line_h(24.0) + 11.0         # an empty line between the artist and the progress bar
META_TITLE_TOP = META_TOP
META_TITLE_CY = META_TITLE_TOP + META_TITLE * 1.05 * 0.5
META_ARTIST_TOP = META_TITLE_TOP + META_TITLE * 1.05 + 8.0
META_ARTIST_CY = META_ARTIST_TOP + line_h(META_ARTIST) * 0.5
META_BAR_TOP = META_ARTIST_TOP + line_h(META_ARTIST) + META_BLANK + 34.0
META_TIME_CY = META_BAR_TOP + META_BAR_H + 10.0 + line_h(META_TIME) * 0.5

# the right: a hairline and how long in P, in three rows (label, time, since when) centred on the panel's height
FIG_RIGHT, FIG_W, FIG_PAD = L3.DESIGN_W - 90.0, 400.0, 40.0
FIG_LINE_X = FIG_RIGHT - FIG_W
FIG_X = FIG_LINE_X + FIG_PAD
FIG_CY = L3.DESIGN_H * 0.5
FIG_LABEL, FIG_VALUE, FIG_UNIT, FIG_NOTE = 28.0, 112.0, 42.0, 28.0
FIG_LABEL_CY = FIG_CY - 82.0
FIG_BASELINE = FIG_CY + 41.0
FIG_NOTE_CY = FIG_CY + 82.0
FIG_LINE_H = 220.0
FIG_UNIT_GAP = 8.0
FIG_DIGIT_H = 0.71               # em: a digit's height, to keep a smaller time centred between its rows

# without a song: the date over a large clock on the left, as tall as the figure on the right (label on its label's row,
# the digits' feet on its last row's), so both sides leave the same room above and below
IDLE_X = 90.0
IDLE_LABEL = FIG_LABEL
IDLE_LABEL_CY = FIG_LABEL_CY
IDLE_SIZE, IDLE_SPACING = 192.0, -0.05
IDLE_BASELINE = FIG_CY + 91.0
IDLE_AMPM, IDLE_AMPM_GAP = 44.0, 16.0
IDLE_PAUSE_GAP = 22.0        # label to the paused song's pause mark
IDLE_NAME_GAP = 10.0         # pause mark to the song's name
IDLE_NAME_RIGHT = FIG_LINE_X - 60.0
PAUSE_BAR_W, PAUSE_BAR_H, PAUSE_GAP = 5.0, 16.0, 5.0
# (colour, alpha, rx, ry, x, x swing, x period s, y, y swing, y period s, phase): soft light drifting behind the clock
AMBIENT_BLOBS = (
  ((255, 168, 96), 0.22, 760.0, 420.0, 640.0, 170.0, 47.0, 430.0, 50.0, 31.0, 0.0),
  ((86, 132, 255), 0.16, 820.0, 440.0, 1180.0, 210.0, 59.0, 60.0, 60.0, 37.0, 1.7),
  ((164, 112, 255), 0.10, 620.0, 320.0, 900.0, 320.0, 71.0, 260.0, 40.0, 43.0, 3.1),
)


def ambient_centre(blob, t: float) -> tuple[float, float]:
  _c, _a, _rx, _ry, x, ax, px, y, ay, py, phase = blob
  return (x + ax * math.sin(2.0 * math.pi * t / px + phase), y + ay * math.sin(2.0 * math.pi * t / py + phase * 0.7))


# the album art behind it all: its middle, blurred (CSS blur 70 px of a 2160 px wide image), brightened 1.9x and
# saturated 1.7x, under a left-to-right darkening
ART_BG_W, ART_BG_H = 240, 60
ART_BRIGHTNESS, ART_SATURATION = 1.9, 1.7
ART_DIM = ((0.0, 0.35), (0.6, 0.70), (1.0, 0.85))   # BG at these alphas across the panel

# the title and the artist scroll slowly when wider than their column: rest 2 s, then slide left by one text width plus
# a gap of 1.2 em with a second copy following; both ends fade over 1 em (the left end only once the line moves)
MARQUEE_REST_S = 2.0
MARQUEE_TITLE_PX_S = 80.0
MARQUEE_ARTIST_PX_S = 50.0
MARQUEE_GAP_EM = 1.2
MARQUEE_FADE_MIN = 40.0
MARQUEE_FADE_STOPS = ((0.0, 0.0), (0.35, 0.2), (0.7, 0.6), (1.0, 1.0))   # (position across the fade, opacity)


def marquee(text_w: float, box_w: float, size: float, speed: float, t: float) -> tuple[float, float, float] | None:
  """(offset <= 0, left fade px, right fade px) for a line wider than its box, else None (it stays put)."""
  if text_w <= box_w + 2.0:
    return None
  shift = text_w + marquee_gap(size)
  loop = MARQUEE_REST_S + shift / speed
  moved = max(0.0, ((t % loop) - MARQUEE_REST_S) * speed)
  fade = max(MARQUEE_FADE_MIN, round(size))
  return -moved, min(fade, moved, shift - moved), fade


def marquee_gap(size: float) -> float:
  return float(round(size * MARQUEE_GAP_EM))


# --- text ------------------------------------------------------------------------------------------------------------
WEEKDAYS = ("월요일", "화요일", "수요일", "목요일", "금요일", "토요일", "일요일")


def date_text(epoch_s: float | None = None) -> str:
  t = kst_time_tuple(epoch_s)
  return f"{t.tm_mon}월 {t.tm_mday}일 {WEEKDAYS[t.tm_wday]}"


def ampm(epoch_s: float | None = None) -> str:
  return "오전" if kst_time_tuple(epoch_s).tm_hour < 12 else "오후"


def parked_parts(seconds: float) -> list[tuple[str, bool]]:
  """The parked time as (text, big) runs: "12" "분", or "1" "시간" "5" "분"."""
  minutes = max(0, int(seconds // 60))
  if minutes < 60:
    return [(str(minutes), True), ("분", False)]
  parts = [(str(minutes // 60), True), ("시간", False)]
  if minutes % 60:
    parts += [(f" {minutes % 60}", True), ("분", False)]
  return parts


def media_position_ms(media, now_ms: float) -> tuple[int, int] | None:
  """(position, duration) ms, run on from the phone's last report while it plays."""
  duration = getattr(media, "duration_ms", None)
  position = getattr(media, "position_ms", None)
  if not duration or duration <= 0 or position is None:
    return None
  if getattr(media, "is_playing", False):
    updated = getattr(media, "updated_at_ms", None) or getattr(media, "received_at_ms", None)
    if updated:
      position += max(0.0, now_ms - updated)
  return int(max(0, min(duration, position))), int(duration)


def mmss(ms: int) -> str:
  s = int(ms // 1000)
  return f"{s // 60}:{s % 60:02d}"


# --- motion ----------------------------------------------------------------------------------------------------------
def _clamp01(x: float) -> float:
  return 0.0 if x <= 0.0 else (1.0 if x >= 1.0 else x)


def ease_out_cubic(p: float) -> float:
  return 1.0 - (1.0 - _clamp01(p)) ** 3


def ease_in_out_sine(p: float) -> float:
  return 0.5 - 0.5 * math.cos(math.pi * _clamp01(p))


def ease_in_quad(p: float) -> float:
  return _clamp01(p) ** 2


def screen_alpha(t: float, leave: float) -> float:
  """The backdrop's opacity t s after the screen came, leave (0..1) into its going."""
  return ease_in_out_sine(t / SCREEN_BG_IN_S) * (1.0 - ease_in_out_sine((leave - LEAVE_BG_FROM) / (1.0 - LEAVE_BG_FROM)))


def item_motion(t: float, leave: float, delay: float) -> tuple[float, float]:
  """A group's (opacity, y offset px): it rises ITEM_RISE px into place from delay s after the screen came, and drifts
  up and goes as the screen leaves."""
  p = (t - delay) / ITEM_IN_S
  going = leave / LEAVE_ITEMS
  alpha = ease_in_out_sine(p) * (1.0 - ease_in_out_sine(going))
  dy = ITEM_RISE * (1.0 - ease_out_cubic(p)) - ITEM_LEAVE_DRIFT * ease_in_quad(going)
  return alpha, dy


class MusicMix:
  """How much of the screen is the song (1) or the clock (0): the song while it plays (and PAUSE_GRACE_S after it pauses,
  so a short pause does not swap the screen), eased over MIX_S either way."""

  def __init__(self) -> None:
    self._p: float | None = None
    self._last: float | None = None
    self._playing_at: float | None = None

  def update(self, has_song: bool, playing: bool, now: float) -> float:
    if has_song and playing:
      self._playing_at = now
    music = has_song and self._playing_at is not None and now - self._playing_at < PAUSE_GRACE_S
    target = 1.0 if music else 0.0
    if self._p is None:
      self._p = target
    else:
      step = max(0.0, min(0.5, now - (self._last if self._last is not None else now))) / MIX_S
      self._p = min(target, self._p + step) if target > self._p else max(target, self._p - step)
    self._last = now
    return ease_in_out_sine(self._p)


# --- when it shows ---------------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class ParkScreen:
  parked_s: float
  t: float                   # s since the screen came
  leave: float = 0.0         # 0..1 into its going

  @property
  def alpha(self) -> float:
    """The backdrop's opacity; at 1 it covers the driving layout."""
    return screen_alpha(self.t, self.leave)


class ParkDirector:
  """Whether the park screen shows, from the gear, frame by frame. gear is None while the car's state is missing."""

  def __init__(self) -> None:
    self._started: float | None = None      # when the car's gear was first seen
    self._gear: str | None = None
    self._gear_at = 0.0
    self._park_since: float | None = None
    self._parked_s = 0.0
    self._enter_at: float | None = None
    self._leave_at: float | None = None

  def update(self, gear_text: str | None, now: float) -> ParkScreen | None:
    gear = (gear_text or "").strip().upper() or None
    if gear is not None:
      if self._started is None:
        self._started = now
      self._gear, self._gear_at = gear, now
    elif self._gear is not None and now - self._gear_at > GEAR_HOLD_S:   # the car is off: the next start counts anew
      self._gear = self._started = None

    if self._gear == "P":
      if self._park_since is None:
        self._park_since = now
      self._parked_s = now - self._park_since
    else:
      self._park_since = None
    wanted = (self._park_since is not None and self._started is not None and self._parked_s >= PARK_DELAY_S
              and now - self._started >= PARK_AFTER_START_S)

    if self._enter_at is not None:
      if self._leave_at is None and not wanted:
        self._leave_at = now
      if self._leave_at is None:
        return ParkScreen(self._parked_s, now - self._enter_at)
      leave = (now - self._leave_at) / LEAVE_S
      if leave < 1.0:
        return ParkScreen(self._parked_s, now - self._enter_at, leave)
      self._enter_at = self._leave_at = None
    if not wanted:
      return None
    self._enter_at = now
    return ParkScreen(self._parked_s, 0.0)


# --- the background --------------------------------------------------------------------------------------------------
def _blur(a, sigma: float):
  """Three box blurs over the first two axes ~ a gaussian."""
  radius = max(1, int(round(math.sqrt(12.0 * sigma * sigma / 3.0 + 1.0) * 0.5)))
  for _ in range(3):
    a = _box_blur(_box_blur(a, radius, 0), radius, 1)
  return a


def _box_blur(a, radius: int, axis: int):
  import numpy as np
  pad = [(0, 0)] * a.ndim
  pad[axis] = (radius + 1, radius)
  c = np.cumsum(np.pad(a, pad, mode="edge"), axis=axis, dtype=np.float32)
  n = a.shape[axis]
  hi = np.take(c, np.arange(2 * radius + 1, 2 * radius + 1 + n), axis=axis)
  lo = np.take(c, np.arange(0, n), axis=axis)
  return (hi - lo) / float(2 * radius + 1)


def art_background(rgb, out_w: int = ART_BG_W, out_h: int = ART_BG_H):
  """The backdrop from the album art (H x W x 3 floats 0..1, square): blurred, brightened, saturated, darkened left to
  right, as the panel's view of a 2160 px image's middle. Returns out_h x out_w x 4 uint8 RGBA, drawn stretched over
  the whole panel."""
  import numpy as np
  img = np.asarray(rgb, dtype=np.float32)
  size = img.shape[0]
  img = _blur(img, 70.0 / 2160.0 * size)
  img = np.clip(img * ART_BRIGHTNESS, 0.0, 1.0)
  s = ART_SATURATION
  m = np.array([[0.213 + 0.787 * s, 0.715 - 0.715 * s, 0.072 - 0.072 * s],
                [0.213 - 0.213 * s, 0.715 + 0.285 * s, 0.072 - 0.072 * s],
                [0.213 - 0.213 * s, 0.715 - 0.715 * s, 0.072 + 0.928 * s]], dtype=np.float32)
  img = np.clip(img @ m.T, 0.0, 1.0)
  # the panel shows x 120..2040 and y 840..1320 of the 2160 px image
  x0, x1 = 120.0 / 2160.0 * size, 2040.0 / 2160.0 * size
  y0, y1 = 840.0 / 2160.0 * size, 1320.0 / 2160.0 * size
  xs = x0 + (np.arange(out_w, dtype=np.float32) + 0.5) / out_w * (x1 - x0) - 0.5
  ys = y0 + (np.arange(out_h, dtype=np.float32) + 0.5) / out_h * (y1 - y0) - 0.5
  xi = np.clip(np.floor(xs).astype(int), 0, size - 2)
  yi = np.clip(np.floor(ys).astype(int), 0, size - 2)
  fx = np.clip(xs - xi, 0.0, 1.0)[None, :, None]
  fy = np.clip(ys - yi, 0.0, 1.0)[:, None, None]
  a, b = img[yi][:, xi], img[yi][:, xi + 1]
  c, d = img[yi + 1][:, xi], img[yi + 1][:, xi + 1]
  out = (a * (1 - fx) + b * fx) * (1 - fy) + (c * (1 - fx) + d * fx) * fy
  fr = (np.arange(out_w, dtype=np.float32) + 0.5) / out_w
  dim = np.interp(fr, [p for p, _ in ART_DIM], [v for _, v in ART_DIM]).astype(np.float32)[None, :, None]
  bg = np.array(L3.BG[:3], dtype=np.float32)[None, None, :] / 255.0
  out = out * (1.0 - dim) + bg * dim
  rgba = np.empty((out_h, out_w, 4), dtype=np.uint8)
  rgba[..., :3] = np.clip(out * 255.0 + 0.5, 0, 255).astype(np.uint8)
  rgba[..., 3] = 255
  return rgba


def cover_shadow():
  """The cover's shadow as RGBA uint8: a square SHADOW_REACH past the cover on each side, 1/SHADOW_SCALE its size."""
  import numpy as np
  n = int((COVER + 2.0 * SHADOW_REACH) / SHADOW_SCALE)
  reach, r = SHADOW_REACH / SHADOW_SCALE, COVER_R / SHADOW_SCALE
  c = np.abs(np.arange(n, dtype=np.float32) + 0.5 - n * 0.5) - (n * 0.5 - reach - r)
  outside = np.hypot(np.maximum(c[None, :], 0.0), np.maximum(c[:, None], 0.0)) - r
  a = _blur(np.clip(0.5 - outside, 0.0, 1.0), SHADOW_BLUR * 0.5 / SHADOW_SCALE)   # CSS: a blur's sigma is half of it
  rgba = np.zeros((n, n, 4), dtype=np.uint8)
  rgba[..., 3] = np.clip(a * SHADOW_ALPHA * 255.0 + 0.5, 0, 255).astype(np.uint8)
  return rgba
