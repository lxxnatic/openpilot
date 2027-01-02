"""LXXNA clock digital clock face that replaces the C4 onroad view when NewUi is 2.

Display only: alerts are still drawn on top by AugmentedRoadView, and nothing
here reads or changes driving control.

Reference layout is 536x240 (comma 4 panel), scaled proportionally into the
target rectangle:
- Deep-space radial glow (420/260) and 80-star field (glow and stars remain
  active at night with the night palette).
- 60-second rounded bezel progress ring starting at top-center clockwise
  (active day and night with dimmer night opacity).
- 12-hour Inter Medium hero time (150px HH:MM centered at 268,140 with +0.05
  tracking) with solid colon, centered 40px AM/PM badge above the digits
  (268,45), and numeric seconds/date hidden.

Darkness follows the sun, not the camera: on the Traverse the road camera's
light estimate (100 - exposure %) reads 81-86 at night and also about 87 in
some daytime driving, so it cannot tell the two apart. The sun height for
Seoul is the rule WIP-FR's Navdy ambient light uses (selfdrive/navdy/ambient_dark.py
there); this branch has no Navdy bridge, so the few lines it needs live here.
"""
import math
from pathlib import Path
import time
from datetime import UTC, datetime

import pyray as rl

from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app, FontWeight

KST_OFFSET_SECONDS = 9 * 60 * 60

# Night: the sun at least SUN_DOWN_DEG below the horizon in Seoul (within about 1.5 degrees anywhere in Korea),
# day again once it is above SUN_UP_DEG. A wall clock before MIN_VALID_WALL is not set yet.
SUN_DOWN_DEG = -4.0
SUN_UP_DEG = -3.0
SEOUL_LAT_LON = (37.5, 127.0)
MIN_VALID_WALL = 1_700_000_000.0  # 2023-11-14

REF_W = 536.0
REF_H = 240.0

WEEKDAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")

INTER_FONT_DIR = Path(__file__).resolve().parents[3] / "assets" / "fonts"
# Inter TTF metrics: unitsPerEm=2816, hhea ascent=2728, descent=-680, lineGap=0.
# Cap height (~2048) sits symmetrically at 0.500 of draw_size = css_size * INTER_EM_TO_RAYLIB.
INTER_EM_TO_RAYLIB = (2728 + 680) / 2816.0
_HERO_CHARS = frozenset("0123456789:")
INTER_FONT_SPECS = {
  ("medium", "hero"): ("Inter-Medium.ttf", 184, tuple(ord(c) for c in "0123456789:")),
  ("medium", "ui"): ("Inter-Medium.ttf", 52, tuple(range(0x20, 0x7F))),
  ("semibold", "ui"): ("Inter-SemiBold.ttf", 52, tuple(range(0x20, 0x7F))),
}

# Finalized LXXNA clock palettes (day / night).
DAY = {
  "time": (255, 255, 255),      # #FFFFFF
  "colon": (255, 255, 255),     # #FFFFFF
  "accent": (179, 231, 255),    # #B3E7FF
  "text": (241, 245, 249),      # #F1F5F9
  "muted": (0, 0, 0),           # #000000
  "bg_glow": (138, 204, 255),   # #8ACCFF
  "star": (241, 245, 249),      # #F1F5F9
  "sec": (184, 232, 255),       # #B8E8FF
}
NIGHT = {
  "time": (240, 240, 240),      # #F0F0F0
  "colon": (240, 240, 240),     # #F0F0F0
  "accent": (179, 224, 244),    # #B3E0F4
  "text": (135, 165, 186),      # #87A5BA
  "muted": (0, 0, 0),           # #000000
  "bg_glow": (138, 204, 255),   # #8ACCFF
  "star": (135, 165, 186),      # #87A5BA
  "sec": (155, 199, 223),       # #9BC7DF
}

# Night visibility toggles
HIDE_SEC_NIGHT = False
HIDE_GLOW_NIGHT = False
HIDE_STARFIELD_NIGHT = False

# Element visibility toggles
SHOW_TIME_MAIN = True
SHOW_COLON = True
SHOW_AMPM = True
SHOW_SECONDS = False
SHOW_DATE = False
SHOW_BEZEL_RING = True
SHOW_BG_GLOW = True
SHOW_STARFIELD = True

# bgGlow
BG_GLOW_X = 268.0
BG_GLOW_Y = 120.0
BG_GLOW_RADIUS = 420.0
BG_GLOW_INNER_RADIUS = 260.0
BG_GLOW_OPACITY = 0.20

# starfield
STAR_COUNT = 80
STAR_SIZE_SCALE = 1.0
STAR_OPACITY = 0.50

# bezelRing
BEZEL_PAD_X = 6.0
BEZEL_PAD_Y = 6.0
BEZEL_RADIUS = 34.0
BEZEL_LINE_WIDTH = 3.0
BEZEL_OPACITY = 0.90
BEZEL_NIGHT_SCALE = 0.78
BEZEL_SHOW_TRACK = True
BEZEL_TRACK_OPACITY = 0.20
BEZEL_SHOW_TIP_DOT = False

# timeMain
TIME_X = 268.0
TIME_Y = 140.0
TIME_SIZE = 150.0
TIME_TRACKING = 0.05
TIME_FORMAT_24H = False
TIME_OPACITY = 1.0

# colon
COLON_SIZE_RATIO = 0.88
COLON_Y_OFFSET = -8.0
COLON_GAP = 6.0
COLON_BLINK = False
COLON_OPACITY = 1.0

# ampm
AMPM_AUTO_ANCHOR = False
AMPM_X = 268.0
AMPM_Y = 45.0
AMPM_SIZE = 40.0
AMPM_TRACKING = 0.08
AMPM_OPACITY = 0.88


def _build_starfield(count: int = STAR_COUNT) -> tuple[tuple[float, float, float, float], ...]:
  stars = []
  for i in range(count):
    s1 = math.sin(i * 12.9898 + 4.1414) * 43758.5453
    r1 = s1 - math.floor(s1)
    s2 = math.sin(i * 78.233 + 1.234) * 19283.475
    r2 = s2 - math.floor(s2)
    s3 = math.sin(i * 39.425 + 9.876) * 28471.123
    r3 = s3 - math.floor(s3)
    stars.append((24.0 + r1 * 488.0, 16.0 + r2 * 208.0, 0.7 + r3 * 1.15, 0.16 + r3 * 0.42))
  return tuple(stars)


_STARS = _build_starfield()


class _SmoothFilter:
  """Pure-Python scalar first-order low-pass filter matching common.filter_simple.FirstOrderFilter."""

  def __init__(self, x0: float, rc: float, dt: float) -> None:
    self.x = float(x0)
    self._alpha = dt / (rc + dt)

  def update(self, x: float) -> float:
    self.x = (1.0 - self._alpha) * self.x + self._alpha * float(x)
    return self.x


def sun_elevation_deg(wall: float, lat: float = SEOUL_LAT_LON[0], lon: float = SEOUL_LAT_LON[1]) -> float:
  """Sun height above the horizon in degrees at Unix time wall (NOAA approximation, within about 0.5 deg)."""
  t = datetime.fromtimestamp(wall, UTC)
  hours = t.hour + t.minute / 60.0 + t.second / 3600.0
  days = 366.0 if t.year % 4 == 0 and (t.year % 100 != 0 or t.year % 400 == 0) else 365.0   # NOAA: 366 in leap years
  g = 2.0 * math.pi / days * (t.timetuple().tm_yday - 1 + (hours - 12.0) / 24.0)
  declination = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
                 + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
  equation_min = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g) - 0.014615 * math.cos(2 * g)
                           - 0.040849 * math.sin(2 * g))
  hour_angle = math.radians((hours * 60.0 + equation_min + 4.0 * lon) / 4.0 - 180.0)
  latitude = math.radians(lat)
  return math.degrees(math.asin(math.sin(latitude) * math.sin(declination)
                                + math.cos(latitude) * math.cos(declination) * math.cos(hour_angle)))


def kst_now(timestamp: float) -> datetime:
  return datetime.fromtimestamp(timestamp + KST_OFFSET_SECONDS, UTC).replace(tzinfo=None)


def format_12h_time(local: datetime) -> tuple[str, str, str, str]:
  """Return (HH, MM, SS, AM/PM) in 12-hour format."""
  h12 = local.hour % 12 or 12
  return f"{h12:02d}", f"{local.minute:02d}", f"{local.second:02d}", "PM" if local.hour >= 12 else "AM"


def format_date(local: datetime) -> str:
  """Return date formatted as 'YYYY.MM.DD DAY'."""
  return f"{local.year:04d}.{local.month:02d}.{local.day:02d} {WEEKDAYS[local.weekday()]}"


def point_on_rounded_rect(d: float, x: float, y: float, w: float, h: float,
                          r: float, sw: float, sh: float, al: float) -> tuple[float, float]:
  """Point at arc-length d clockwise from the left end of the top straight edge."""
  if d <= sw:
    return x + r + d, y
  d -= sw
  if d <= al:
    a = -math.pi / 2.0 + (d / r)
    return x + w - r + math.cos(a) * r, y + r + math.sin(a) * r
  d -= al
  if d <= sh:
    return x + w, y + r + d
  d -= sh
  if d <= al:
    a = d / r
    return x + w - r + math.cos(a) * r, y + h - r + math.sin(a) * r
  d -= al
  if d <= sw:
    return x + w - r - d, y + h
  d -= sw
  if d <= al:
    a = math.pi / 2.0 + (d / r)
    return x + r + math.cos(a) * r, y + h - r + math.sin(a) * r
  d -= al
  if d <= sh:
    return x, y + h - r - d
  d -= sh
  a = math.pi + (d / r)
  return x + r + math.cos(a) * r, y + r + math.sin(a) * r


def bezel_arc_points(x: float, y: float, w: float, h: float, r: float,
                     progress: float, steps: int = 120) -> list[tuple[float, float]]:
  """Sample points clockwise along a rounded rectangle perimeter starting at top-center."""
  p = max(0.0, min(1.0, progress))
  rr = min(r, w / 2.0, h / 2.0)
  sw = w - 2.0 * rr
  sh = h - 2.0 * rr
  al = math.pi * rr / 2.0
  perim = 2.0 * sw + 2.0 * sh + 4.0 * al
  start = sw / 2.0
  target_len = p * perim
  count = max(1, steps)
  pts: list[tuple[float, float]] = []
  for i in range(count + 1):
    if p >= 1.0 and i == count:
      pts.append(pts[0])
    else:
      d = (start + (i / count) * target_len) % perim
      pts.append(point_on_rounded_rect(d, x, y, w, h, rr, sw, sh, al))
  return pts


def _clamp_byte(value: float) -> int:
  return max(0, min(255, int(round(value))))


def mix(day: tuple[int, int, int], night: tuple[int, int, int], t: float, alpha: float = 1.0) -> rl.Color:
  t = min(max(t, 0.0), 1.0)
  return rl.Color(*(_clamp_byte(d + (n - d) * t) for d, n in zip(day, night, strict=True)), _clamp_byte(255.0 * alpha))


class NightMode:
  """Night after the sun is SUN_DOWN_DEG below the horizon (Seoul), day again above SUN_UP_DEG."""

  def __init__(self, sun=sun_elevation_deg):
    self._sun = sun
    self.night = False
    self._known = False

  @property
  def known(self) -> bool:
    return self._known

  def reset(self) -> None:
    self.night = False
    self._known = False

  def update(self, wall: float) -> bool:
    if not math.isfinite(wall) or wall < MIN_VALID_WALL:
      # The comma clock is not set yet: keep the last decision (day before the first one).
      return self.night
    try:
      elevation = float(self._sun(wall))
    except (ValueError, OverflowError):
      return self.night
    if not math.isfinite(elevation):
      return self.night
    if not self._known:
      self.night = elevation <= (SUN_DOWN_DEG + SUN_UP_DEG) / 2
      self._known = True
    elif self.night:
      self.night = elevation <= SUN_UP_DEG
    else:
      self.night = elevation <= SUN_DOWN_DEG
    return self.night


class InterClockFontCache:
  """Lazy raylib loader for bundled Inter static TTFs with bilinear filtering and FONT_SCALE bypass."""

  def __init__(self) -> None:
    self._loaded: dict[tuple[str, str], object | None] = {}
    self._char_widths: dict[tuple[tuple[str, str], bool, str, float], float] = {}

  def _get_font(self, weight: str, tier: str):
    key = (weight, tier)
    if key in self._loaded:
      return self._loaded[key]

    spec = INTER_FONT_SPECS.get(key)
    if spec is None:
      self._loaded[key] = None
      return None

    file_name, base_px, codepoints = spec
    path = INTER_FONT_DIR / file_name
    font = None
    if path.exists():
      try:
        ffi = getattr(rl, "ffi", None)
        load_font_ex = getattr(rl, "load_font_ex", None)
        if ffi is not None and load_font_ex is not None:
          cp_buf = ffi.new("int[]", list(codepoints))
          loaded = load_font_ex(str(path), base_px, ffi.cast("int *", cp_buf), len(codepoints))
          if int(loaded.texture.id) > 0:
            set_filter = getattr(rl, "set_texture_filter", None)
            tex_filter = getattr(rl, "TextureFilter", None)
            if set_filter is not None and tex_filter is not None:
              set_filter(loaded.texture, tex_filter.TEXTURE_FILTER_BILINEAR)
            font = loaded
          elif hasattr(rl, "unload_font"):
            rl.unload_font(loaded)
      except Exception:
        font = None

    self._loaded[key] = font
    return font

  def _resolve(self, text: str, css_size: float, weight: str):
    norm_weight = "semibold" if weight == "semibold" else "medium"
    tier = "hero" if norm_weight == "medium" and css_size >= 64.0 and all(ch in _HERO_CHARS for ch in text) else "ui"
    font = self._get_font(norm_weight, tier)
    if font is not None:
      return font, css_size * INTER_EM_TO_RAYLIB, True, (norm_weight, tier)

    if norm_weight == "semibold":
      weight_enum = getattr(FontWeight, "SEMI_BOLD", FontWeight.BOLD)
    else:
      weight_enum = getattr(FontWeight, "MEDIUM", getattr(FontWeight, "NORMAL", FontWeight.BOLD))
    return gui_app.font(weight_enum), css_size, False, ("fallback", norm_weight)

  @staticmethod
  def _measure_raw(font, text: str, draw_size: float, is_inter: bool) -> float:
    measure_fn = getattr(rl, "_orig_measure_text_ex", rl.measure_text_ex) if is_inter else rl.measure_text_ex
    return float(measure_fn(font, text, draw_size, 0.0).x)

  def _measure_char(self, font, font_key: tuple[str, str], is_inter: bool, ch: str, draw_size: float) -> float:
    cache_key = (font_key, is_inter, ch, round(draw_size, 2))
    cached = self._char_widths.get(cache_key)
    if cached is not None:
      return cached
    width = self._measure_raw(font, ch, draw_size, is_inter)
    self._char_widths[cache_key] = width
    return width

  def measure(self, text: str, css_size: float, weight: str = "medium", tracking_em: float = 0.0) -> float:
    if not text:
      return 0.0
    font, draw_size, is_inter, font_key = self._resolve(text, css_size, weight)
    px_track = css_size * tracking_em
    if len(text) <= 1 or abs(px_track) < 0.05:
      return self._measure_raw(font, text, draw_size, is_inter)
    total = sum(self._measure_char(font, font_key, is_inter, ch, draw_size) for ch in text)
    return total + px_track * (len(text) - 1)

  def draw(self, text: str, x: float, cy: float, css_size: float, color: rl.Color,
           weight: str = "medium", tracking_em: float = 0.0, align: str = "center") -> float:
    alpha = color[3] if isinstance(color, tuple) else color.a
    if not text or alpha <= 0:
      return 0.0
    font, draw_size, is_inter, font_key = self._resolve(text, css_size, weight)
    draw_fn = getattr(rl, "_orig_draw_text_ex", rl.draw_text_ex) if is_inter else rl.draw_text_ex
    px_track = css_size * tracking_em
    top_y = cy - draw_size * 0.5

    if len(text) <= 1 or abs(px_track) < 0.05:
      total_w = self._measure_raw(font, text, draw_size, is_inter)
      left_x = x - total_w * 0.5 if align == "center" else (x - total_w if align == "right" else x)
      draw_fn(font, text, rl.Vector2(left_x, top_y), draw_size, 0.0, color)
      return total_w

    widths = [self._measure_char(font, font_key, is_inter, ch, draw_size) for ch in text]
    total_w = sum(widths) + px_track * (len(text) - 1)
    cx = x - total_w * 0.5 if align == "center" else (x - total_w if align == "right" else x)
    for ch, cw in zip(text, widths, strict=True):
      draw_fn(font, ch, rl.Vector2(cx, top_y), draw_size, 0.0, color)
      cx += cw + px_track
    return total_w


_DRAW_CIRCLE_GRADIENT_VECTOR: bool | None = None


def _draw_circle_gradient(center_x: float, center_y: float, radius: float,
                          inner: rl.Color, outer: rl.Color) -> None:
  """Call raylib DrawCircleGradient across raylib 6.0 (Vector2) and 5.5 (int, int) signatures."""
  global _DRAW_CIRCLE_GRADIENT_VECTOR
  if _DRAW_CIRCLE_GRADIENT_VECTOR is not False:
    try:
      rl.draw_circle_gradient(rl.Vector2(center_x, center_y), radius, inner, outer)
      _DRAW_CIRCLE_GRADIENT_VECTOR = True
      return
    except TypeError:
      _DRAW_CIRCLE_GRADIENT_VECTOR = False
  rl.draw_circle_gradient(int(round(center_x)), int(round(center_y)), radius, inner, outer)


class ClockFace:
  def __init__(self):
    self._fonts = InterClockFontCache()
    self._night = NightMode()
    self._blend = _SmoothFilter(0.0, 0.7, 1.0 / gui_app.target_fps)
    self._started_frame = -1
    self._snap_blend = True

  def _draw_background(self, rect: rl.Rectangle, ox: float, oy: float, sx: float, sy: float, s: float, t: float) -> None:
    rl.draw_rectangle_rec(rect, rl.BLACK)
    glow_alpha = (1.0 - t) if HIDE_GLOW_NIGHT else 1.0
    if SHOW_BG_GLOW and glow_alpha > 0.01:
      # AugmentedRoadView already holds scissor clipping on _content_rect; do not call end_scissor_mode() here.
      _draw_circle_gradient(ox + BG_GLOW_X * sx, oy + BG_GLOW_Y * sy,
                            max(1.0, BG_GLOW_RADIUS * s),
                            mix(DAY["bg_glow"], NIGHT["bg_glow"], t, BG_GLOW_OPACITY * glow_alpha),
                            mix(DAY["bg_glow"], NIGHT["bg_glow"], t, 0.0))
      _draw_circle_gradient(ox + BG_GLOW_X * sx, oy + (BG_GLOW_Y - 12.0) * sy,
                            max(1.0, BG_GLOW_INNER_RADIUS * s),
                            mix(DAY["bg_glow"], NIGHT["bg_glow"], t, BG_GLOW_OPACITY * 0.94 * glow_alpha),
                            mix(DAY["bg_glow"], NIGHT["bg_glow"], t, 0.0))

    star_alpha = (1.0 - t) if HIDE_STARFIELD_NIGHT else 1.0
    if SHOW_STARFIELD and star_alpha > 0.01:
      for star_x, star_y, star_r, star_a in _STARS:
        rl.draw_circle_v(rl.Vector2(ox + star_x * sx, oy + star_y * sy), star_r * STAR_SIZE_SCALE * s,
                         mix(DAY["star"], NIGHT["star"], t, star_a * STAR_OPACITY * star_alpha))

  def _draw_bezel_sec_bar(self, ox: float, oy: float, w: float, h: float,
                          sx: float, sy: float, s: float, t: float, progress: float, sec_alpha: float) -> None:
    if not SHOW_BEZEL_RING or sec_alpha <= 0.02:
      return
    op = BEZEL_OPACITY * (1.0 - (1.0 - BEZEL_NIGHT_SCALE) * t) * sec_alpha
    pad_x = BEZEL_PAD_X * sx
    pad_y = BEZEL_PAD_Y * sy
    bx = ox + pad_x
    by = oy + pad_y
    bw = w - 2.0 * pad_x
    bh = h - 2.0 * pad_y
    br = BEZEL_RADIUS * s
    line_w = BEZEL_LINE_WIDTH * s

    if BEZEL_SHOW_TRACK:
      track_color = mix(DAY["muted"], NIGHT["muted"], t, BEZEL_TRACK_OPACITY * op)
      track_pts = bezel_arc_points(bx, by, bw, bh, br, 1.0, steps=120)
      for i in range(len(track_pts) - 1):
        rl.draw_line_ex(rl.Vector2(*track_pts[i]), rl.Vector2(*track_pts[i + 1]), line_w, track_color)

    p = max(0.0, min(1.0, progress))
    if p > 0.0:
      active_color = mix(DAY["accent"], NIGHT["accent"], t, op)
      steps = max(2, int(math.ceil(120 * p)))
      arc_pts = bezel_arc_points(bx, by, bw, bh, br, p, steps=steps)
      for i in range(len(arc_pts) - 1):
        rl.draw_line_ex(rl.Vector2(*arc_pts[i]), rl.Vector2(*arc_pts[i + 1]), line_w, active_color)
      cap_r = line_w * 0.5
      rl.draw_circle_v(rl.Vector2(*arc_pts[0]), cap_r, active_color)
      rl.draw_circle_v(rl.Vector2(*arc_pts[-1]), cap_r, active_color)
      if BEZEL_SHOW_TIP_DOT:
        rl.draw_circle_v(rl.Vector2(*arc_pts[-1]), max(2.0 * s, line_w * 0.9),
                         rl.Color(255, 255, 255, _clamp_byte(255.0 * op)))

  def render(self, rect: rl.Rectangle, timestamp: float | None = None, night: bool | None = None) -> None:
    if self._started_frame != ui_state.started_frame:
      self._started_frame = ui_state.started_frame
      self._night.reset()
      self._snap_blend = True

    ts = time.time() if timestamp is None else timestamp  # noqa: TID251  the face shows the wall clock
    if night is None:
      is_night = self._night.update(ts)
      known = self._night.known
    else:
      is_night, known = night, True
    if known and (self._snap_blend or night is not None):
      # The first decision of a drive (or a forced preview) shows at once, without a fade.
      self._blend.x = float(is_night)
      self._snap_blend = False
    t = self._blend.update(float(is_night))
    ui_state.clock_night_blend = t

    ox, oy, w, h = float(rect.x), float(rect.y), float(rect.width), float(rect.height)
    sx = w / REF_W
    sy = h / REF_H
    s = min(sx, sy)

    local = kst_now(ts)
    frac = ts - math.floor(ts)
    sec_progress = (local.second + frac) / 60.0
    sec_alpha = (1.0 - t) if HIDE_SEC_NIGHT else 1.0

    self._draw_background(rect, ox, oy, sx, sy, s, t)
    self._draw_bezel_sec_bar(ox, oy, w, h, sx, sy, s, t, sec_progress, sec_alpha)

    hh, mm, _ss, ampm = format_12h_time(local)
    if TIME_FORMAT_24H:
      hh = f"{local.hour:02d}"

    # timeMain: HH:MM centered at (TIME_X, TIME_Y)
    tm_size = TIME_SIZE * s
    tm_x = ox + TIME_X * sx
    tm_y = oy + TIME_Y * sy
    colon_size = tm_size * COLON_SIZE_RATIO
    gap = COLON_GAP * s if SHOW_COLON else 0.0
    w_h = self._fonts.measure(hh, tm_size, weight="medium", tracking_em=TIME_TRACKING)
    w_m = self._fonts.measure(mm, tm_size, weight="medium", tracking_em=TIME_TRACKING)
    w_colon = self._fonts.measure(":", colon_size, weight="medium", tracking_em=0.0) if SHOW_COLON else 0.0
    total_w = w_h + (gap + w_colon + gap if SHOW_COLON else gap * 2.0) + w_m
    start_x = tm_x - total_w * 0.5

    if SHOW_TIME_MAIN:
      time_color = mix(DAY["time"], NIGHT["time"], t, TIME_OPACITY)
      self._fonts.draw(hh, start_x + w_h * 0.5, tm_y, tm_size, time_color,
                       weight="medium", tracking_em=TIME_TRACKING, align="center")
      if SHOW_COLON:
        blink_factor = (1.0 if frac < 0.55 else 0.22) if COLON_BLINK else 1.0
        colon_color = mix(DAY["colon"], NIGHT["colon"], t, COLON_OPACITY * blink_factor)
        self._fonts.draw(":", start_x + w_h + gap + w_colon * 0.5, tm_y + COLON_Y_OFFSET * sy, colon_size,
                         colon_color, weight="medium", tracking_em=0.0, align="center")
      mm_offset = w_h + (gap + w_colon + gap if SHOW_COLON else gap * 2.0) + w_m * 0.5
      self._fonts.draw(mm, start_x + mm_offset, tm_y, tm_size, time_color,
                       weight="medium", tracking_em=TIME_TRACKING, align="center")

    # ampm: centered at (AMPM_X, AMPM_Y) when auto-anchor is disabled
    if SHOW_AMPM and not TIME_FORMAT_24H:
      ampm_size = AMPM_SIZE * s
      ampm_color = mix(DAY["accent"], NIGHT["accent"], t, AMPM_OPACITY)
      if AMPM_AUTO_ANCHOR:
        w_ampm = self._fonts.measure(ampm, ampm_size, weight="semibold", tracking_em=AMPM_TRACKING)
        ampm_right = max(ox + 20.0 * sx + w_ampm, start_x - 12.0 * sx)
        self._fonts.draw(ampm, ampm_right, oy + 76.0 * sy, ampm_size, ampm_color,
                         weight="semibold", tracking_em=AMPM_TRACKING, align="right")
      else:
        self._fonts.draw(ampm, ox + AMPM_X * sx, oy + AMPM_Y * sy, ampm_size, ampm_color,
                         weight="semibold", tracking_em=AMPM_TRACKING, align="center")

    # seconds and date are hidden in the finalized layout (SHOW_SECONDS=False, SHOW_DATE=False)
    if SHOW_SECONDS:
      self._fonts.draw(_ss, ox + 432.0 * sx, oy + 136.0 * sy, 32.0 * s,
                       mix(DAY["sec"], NIGHT["sec"], t, 0.82), weight="medium", align="center")

    if SHOW_DATE:
      self._fonts.draw(format_date(local), ox + 268.0 * sx, oy + 196.0 * sy, 20.0 * s,
                       mix(DAY["text"], NIGHT["text"], t, 0.9),
                       weight="medium", tracking_em=0.05, align="center")
