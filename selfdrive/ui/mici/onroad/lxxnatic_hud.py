"""LXXNATIC comma 4 (536x240) onroad HUD (NewUi 0 and 1).

Selected via NewUi (no reboot required):
- 0: Standard high-legibility layout (70px speed, 50px set speed/clock, bottom-right 70px wheel, bottom-center VTURN, bottom-left HOLD)
- 1: Big-font high-legibility layout (90px speed, 66px set speed, 50px clock, left 10x180 confidence bar, 212x12 torque bar, bottom-center HOLD, bottom-right VTURN, gear & wheel hidden)

Display-only presentation layer calibrated for the physical ~52mm comma 4 OLED:
Asta Sans typography with crisp outline + drop shadow and subtle radial dark scrims for
bright daylight readability, monochrome white + sky-blue (#8ADAFF) + warning yellow (#FCFF4D)
palette, single top-center mutually-exclusive eGPU/jetSON badge, vertical confidence bar,
bottom-center torque bar, and standalone steering wheel (Layout 1).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import math
from pathlib import Path
import time

import pyray as rl

from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.selfdrive.ui.onroad.jetlink_badge import draw_jetlink_detail
from openpilot.selfdrive.ui.ui_state import ui_state, UIStatus
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.text_measure import measure_text_cached

KM_TO_MILE = 0.621371
KST_OFFSET_SECONDS = 9 * 60 * 60

ASTA_FONT_DIR = Path(__file__).resolve().parents[3] / "assets" / "fonts" / "asta"
# raylib sizes fonts by ascent+descent; CSS sizes the em square. Asta Sans: (952 + 241) / 1000.
ASTA_EM_TO_RAYLIB = (952 + 241) / 1000.0
ASCII_CODEPOINTS = tuple(range(0x20, 0x7F)) + (0x00B7,)
EXT_CODEPOINTS = tuple(range(0x20, 0x7F)) + (0x00B0, 0x00B7)

# (weight, charset) -> (filename, base_px, codepoints)
ASTA_FONT_SPECS = {
  ("bold", "ascii"): ("AstaSans-Bold.ttf", 112, ASCII_CODEPOINTS),
  ("semibold", "ascii"): ("AstaSans-SemiBold-Tnum.ttf", 64, ASCII_CODEPOINTS),
  ("medium", "ascii"): ("AstaSans-Medium.ttf", 36, ASCII_CODEPOINTS),
  # 103-glyph cuts lack U+00B0 (degree sign); route ° strings to the full cuts with a compact 97-glyph atlas.
  ("semibold", "ext"): ("AstaSans-SemiBold.ttf", 48, EXT_CODEPOINTS),
  ("medium", "ext"): ("AstaSans-Regular.ttf", 36, EXT_CODEPOINTS),
}

# Exact palette from finalized comma 4 studio spec
COLOR_TEXT = rl.Color(255, 255, 255, 255)        # #FFFFFF
COLOR_MUTED = rl.Color(220, 230, 245, 255)       # #DCE6F5
COLOR_ACCENT = rl.Color(138, 218, 255, 255)      # #8ADAFF
COLOR_WARN = rl.Color(252, 255, 77, 255)         # #FCFF4D
COLOR_HIGH = rl.Color(248, 113, 113, 255)        # #F87171
COLOR_ERROR = rl.Color(239, 68, 68, 255)         # #EF4444
COLOR_ERROR_TEXT = rl.Color(252, 165, 165, 255)  # #FCA5A5

EXT_BADGE_COLORS = {
  "active": rl.Color(138, 218, 255, 245),
  "ready": rl.Color(255, 255, 255, 240),
  "loading": rl.Color(252, 255, 77, 245),
  "not_compiled": rl.Color(252, 255, 77, 245),
  "error": rl.Color(239, 68, 68, 245),
}

# Simplified circular external device indicator for NewUi=2 (LXXNA clock).
CLOCK_EXT_ENABLED = True
CLOCK_EXT_X = 499.0
CLOCK_EXT_Y = 36.0
CLOCK_EXT_DOT_SIZE = 20.0
CLOCK_EXT_GLOW_OPACITY = 0.45
CLOCK_EXT_GLOW_RADIUS = 2.2
CLOCK_EXT_NIGHT_OPACITY = 0.75
CLOCK_EXT_SHOW_DISCONNECTED = False
CLOCK_EXT_PULSE_LOADING = True
CLOCK_EXT_PULSE_PERIOD_S = 1.6
CLOCK_EXT_STATE_COLORS = {
  "active": (179, 231, 255),       # #B3E7FF
  "ready": (74, 222, 128),         # #4ADE80
  "loading": (252, 255, 77),       # #FCFF4D
  "not_compiled": (251, 146, 60),  # #FB923C
  "error": (239, 68, 68),          # #EF4444
  "disconnected": (71, 85, 105),   # #475569
}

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

DRIVING_MODES = {
  1: ("ECO", COLOR_ACCENT),
  2: ("SAFE", COLOR_WARN),
  3: ("NORM", rl.Color(255, 255, 255, 240)),
  4: ("HIGH", COLOR_HIGH),
}

_ASCII_SET = frozenset(ASCII_CODEPOINTS)
_EXT_SET = frozenset(EXT_CODEPOINTS)
_OUTLINE_DIRS = tuple(
  (math.cos(math.radians(deg)), math.sin(math.radians(deg)))
  for deg in range(0, 360, 45)
)


@dataclass(frozen=True)
class LxxnaticLayoutSpec:
  layout_id: int
  speed_x: float
  speed_y: float
  speed_size: float
  speed_left_margin: float
  unit_size: float
  unit_y_off: float
  gear_x: float
  gear_y: float
  gear_size: float
  gear_min_gap: float
  set_speed_x: float
  set_speed_y: float
  set_speed_size: float
  set_left_margin: float
  gap_x: float
  gap_y: float
  gap_scale: float
  mode_inline_nav: bool
  mode_x: float
  mode_y: float
  mode_size: float
  nav_x: float
  nav_y: float
  nav_size: float
  hold_centered: bool
  hold_x: float
  hold_y: float
  hold_size: float
  clock_right_off: float
  clock_y: float
  clock_size: float
  clock_right_margin: float
  debug_right_off: float
  debug_y: float
  debug_size: float
  debug_right_margin: float
  ext_max_bw_pad: float
  egpu_size: float
  egpu_h: float
  egpu_y: float
  conf_w: float
  conf_h: float
  conf_y: float
  tbar_w: float
  tbar_h: float
  vturn_centered: bool
  vturn_right_off: float
  vturn_y: float
  vturn_size: float
  vturn_pill_h: float
  wheel_from_right: bool
  wheel_x_off: float
  wheel_y_off: float
  wheel_size: float
  ex_side: int  # -1 = left of wheel, +1 = right of wheel
  ex_h: float
  scrim_alpha: float
  stroke_width: float
  show_gear: bool = True
  show_wheel: bool = True
  gap_follow_set: bool = True
  mode_explicit_pos: bool = False
  px_x: float = 0.0
  px_y: float = 0.0
  px_size: float = 0.0
  debug_cpu_y: float | None = None
  debug_sr_y: float | None = None
  conf_x: float | None = None
  tbar_y: float = 224.0


LXXNATIC_LAYOUT_1 = LxxnaticLayoutSpec(
  layout_id=1,
  speed_x=62.0, speed_y=40.0, speed_size=70.0, speed_left_margin=18.0, unit_size=15.0, unit_y_off=34.0,
  gear_x=134.0, gear_y=36.0, gear_size=44.0, gear_min_gap=12.0,
  set_speed_x=54.0, set_speed_y=108.0, set_speed_size=50.0, set_left_margin=18.0,
  gap_x=54.0, gap_y=139.0, gap_scale=1.8,
  mode_inline_nav=True, mode_x=18.0, mode_y=166.0, mode_size=25.0, nav_x=96.0, nav_y=166.0, nav_size=25.0,
  hold_centered=False, hold_x=58.0, hold_y=204.0, hold_size=32.0,
  clock_right_off=66.0, clock_y=27.0, clock_size=50.0, clock_right_margin=18.0,
  debug_right_off=66.0, debug_y=79.0, debug_size=24.0, debug_right_margin=18.0,
  ext_max_bw_pad=220.0, egpu_size=22.0, egpu_h=34.0, egpu_y=22.0,
  conf_w=6.0, conf_h=80.0, conf_y=152.0,
  tbar_w=184.0, tbar_h=7.0,
  vturn_centered=True, vturn_right_off=60.0, vturn_y=194.0, vturn_size=22.0, vturn_pill_h=32.0,
  wheel_from_right=True, wheel_x_off=56.0, wheel_y_off=46.0, wheel_size=70.0, ex_side=-1, ex_h=36.0,
  scrim_alpha=0.55, stroke_width=1.0,
)

LXXNATIC_LAYOUT_2 = LxxnaticLayoutSpec(
  layout_id=2,
  speed_x=105.0, speed_y=45.0, speed_size=90.0, speed_left_margin=26.0, unit_size=0.0, unit_y_off=0.0,
  gear_x=176.0, gear_y=36.0, gear_size=40.0, gear_min_gap=10.0,
  set_speed_x=78.0, set_speed_y=113.0, set_speed_size=66.0, set_left_margin=24.0,
  gap_x=76.0, gap_y=150.0, gap_scale=2.8,
  mode_inline_nav=False, mode_x=75.0, mode_y=181.0, mode_size=27.0, nav_x=54.0, nav_y=215.0, nav_size=25.0,
  hold_centered=True, hold_x=0.0, hold_y=194.0, hold_size=35.0,
  clock_right_off=76.0, clock_y=30.0, clock_size=50.0, clock_right_margin=14.0,
  debug_right_off=76.0, debug_y=82.5, debug_size=25.0, debug_right_margin=14.0,
  ext_max_bw_pad=220.0, egpu_size=25.0, egpu_h=36.0, egpu_y=23.0,
  conf_w=10.0, conf_h=180.0, conf_y=120.0,
  tbar_w=212.0, tbar_h=12.0,
  vturn_centered=False, vturn_right_off=81.0, vturn_y=215.0, vturn_size=25.0, vturn_pill_h=30.0,
  wheel_from_right=False, wheel_x_off=56.0, wheel_y_off=46.0, wheel_size=70.0, ex_side=1, ex_h=36.0,
  scrim_alpha=0.58, stroke_width=1.0,
  show_gear=False, show_wheel=False, gap_follow_set=False,
  mode_explicit_pos=True, px_x=104.0, px_y=215.0, px_size=25.0,
  debug_cpu_y=67.0, debug_sr_y=98.0,
  conf_x=13.0,
)

LXXNATIC_LAYOUTS = {
  1: LXXNATIC_LAYOUT_1,
  2: LXXNATIC_LAYOUT_2,
}


def _kst_datetime() -> datetime:
  return datetime.utcfromtimestamp(time.time() + KST_OFFSET_SECONDS)


def _is_fresh(sm, service: str) -> bool:
  try:
    return bool(sm.alive[service] and
                sm.recv_frame[service] > 0 and sm.recv_frame[service] >= ui_state.started_frame)
  except Exception:
    return False


def _clamp_byte(value: float) -> int:
  return max(0, min(255, int(round(value))))


def select_external_badge_with_source() -> tuple[tuple[str, str] | None, str | None]:
  """Select a single mutually-exclusive external accelerator badge (eGPU or jetSON) and its source."""
  egpu = getattr(ui_state, "egpu_badge", None)
  jetlink = getattr(ui_state, "jetlink_badge", None)
  if egpu and jetlink:
    if jetlink[1] in ("active", "error") and egpu[1] not in ("active", "error"):
      return jetlink, "jetlink"
    if not getattr(ui_state, "usbgpu_active", False) and not getattr(ui_state, "usbgpu_present", False):
      return jetlink, "jetlink"
    return egpu, "egpu"
  if egpu:
    return egpu, "egpu"
  if jetlink:
    return jetlink, "jetlink"
  return None, None


def select_external_badge() -> tuple[str, str] | None:
  return select_external_badge_with_source()[0]


class AstaFontCache:
  """Lazy raylib loader for bundled Asta Sans static cuts, bypassing Korean font_fallback & FONT_SCALE."""

  def __init__(self) -> None:
    self._loaded: dict[tuple[str, str], rl.Font | None] = {}

  @staticmethod
  def _classify_charset(text: str) -> str:
    ords = [ord(ch) for ch in text]
    if all(o in _ASCII_SET for o in ords):
      return "ascii"
    if all(o in _EXT_SET for o in ords):
      return "ext"
    return "fallback"

  def _get_font(self, weight: str, charset: str) -> rl.Font | None:
    norm_weight = weight if weight in ("bold", "semibold", "medium") else "semibold"
    if charset == "ext" and norm_weight == "bold":
      norm_weight = "semibold"
    key = (norm_weight, charset)
    if key in self._loaded:
      return self._loaded[key]

    spec = ASTA_FONT_SPECS.get(key)
    if spec is None:
      self._loaded[key] = None
      return None

    file_name, base_px, codepoints = spec
    path = ASTA_FONT_DIR / file_name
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

  def _resolve(self, text: str, css_size: float, weight: str, tracking_em: float):
    charset = self._classify_charset(text)
    if charset != "fallback":
      font = self._get_font(weight, charset)
      if font is not None:
        return font, css_size * ASTA_EM_TO_RAYLIB, tracking_em * css_size, True
    # Non-ASCII (e.g. Hangul) or missing TTF: use system display font with standard scaling/fallback.
    return gui_app.font(FontWeight.DISPLAY), css_size, tracking_em * css_size, False

  def measure(self, text: str, css_size: float, weight: str = "semibold", tracking_em: float = 0.0) -> tuple[float, float]:
    if not text:
      return 0.0, 0.0
    font, draw_size, spacing, is_asta = self._resolve(text, css_size, weight, tracking_em)
    if is_asta:
      sz = measure_text_cached(font, text, draw_size, spacing, use_fallback=False, apply_font_scale=False)
    else:
      sz = measure_text_cached(font, text, draw_size, spacing)
    return float(sz.x), float(sz.y)

  def elide(self, text: str, max_width: float, css_size: float, weight: str = "semibold", tracking_em: float = 0.0) -> str:
    if not text or self.measure(text, css_size, weight, tracking_em)[0] <= max_width:
      return text
    ellipsis = "..."
    ell_w = self.measure(ellipsis, css_size, weight, tracking_em)[0]
    if ell_w >= max_width:
      return ellipsis
    trimmed = text
    while trimmed and self.measure(trimmed + ellipsis, css_size, weight, tracking_em)[0] > max_width:
      trimmed = trimmed[:-1]
    return (trimmed.rstrip() + ellipsis) if trimmed else ellipsis

  def draw_centered(self, text: str, cx: float, cy: float, css_size: float, color: rl.Color,
                    weight: str = "semibold", tracking_em: float = 0.0, shadow: bool = True,
                    stroke: float = 0.0) -> float:
    if not text or color.a <= 0:
      return 0.0
    font, draw_size, spacing, is_asta = self._resolve(text, css_size, weight, tracking_em)
    if is_asta:
      sz = measure_text_cached(font, text, draw_size, spacing, use_fallback=False, apply_font_scale=False)
      draw_fn = getattr(rl, "_orig_draw_text_ex", rl.draw_text_ex)
    else:
      sz = measure_text_cached(font, text, draw_size, spacing)
      draw_fn = rl.draw_text_ex
    x = cx - float(sz.x) * 0.5
    y = cy - float(sz.y) * 0.5
    if shadow:
      sh_alpha = 0.75 if stroke > 0.0 else 0.65
      sh_y = 1.8 if stroke > 0.0 else 1.2
      sh_color = rl.Color(0, 0, 0, _clamp_byte(color.a * sh_alpha))
      draw_fn(font, text, rl.Vector2(x, y + sh_y), draw_size, spacing, sh_color)
    if stroke > 0.0:
      ol_color = rl.Color(0, 0, 0, _clamp_byte(color.a * 0.72))
      for dx, dy in _OUTLINE_DIRS:
        draw_fn(font, text, rl.Vector2(x + dx * stroke, y + dy * stroke), draw_size, spacing, ol_color)
    draw_fn(font, text, rl.Vector2(x, y), draw_size, spacing, color)
    return float(sz.x)


_asta_font_cache: AstaFontCache | None = None


def get_asta_fonts() -> AstaFontCache:
  global _asta_font_cache
  if _asta_font_cache is None:
    _asta_font_cache = AstaFontCache()
  return _asta_font_cache


class LxxnaticHud:
  """Renderer for LXXNATIC comma 4 (536x240) driving HUD: NewUi 0 = standard (1), NewUi 1 = big font (2)."""

  def __init__(self) -> None:
    fps = getattr(gui_app, "target_fps", 20) or 20
    self._confidence_filter = FirstOrderFilter(0.0, 0.5, 1.0 / fps)
    self._fonts = get_asta_fonts()
    self._scrim_tex: rl.Texture | None = None
    self._scrim_init_done = False

  @staticmethod
  def _layout() -> LxxnaticLayoutSpec:
    layout_id = getattr(ui_state, "lxxnatic_ui_layout", 1)
    return LXXNATIC_LAYOUTS.get(layout_id, LXXNATIC_LAYOUT_1)

  def _get_scrim_texture(self) -> rl.Texture | None:
    if self._scrim_init_done:
      return self._scrim_tex
    self._scrim_init_done = True
    gen_grad = getattr(rl, "gen_image_gradient_radial", None)
    load_tex = getattr(rl, "load_texture_from_image", None)
    unload_img = getattr(rl, "unload_image", None)
    if gen_grad is None or load_tex is None:
      return None
    try:
      img = gen_grad(128, 128, 0.15, rl.WHITE, rl.Color(255, 255, 255, 0))
      tex = load_tex(img)
      if unload_img is not None:
        unload_img(img)
      if int(getattr(tex, "id", 0)) > 0:
        self._scrim_tex = tex
    except Exception:
      self._scrim_tex = None
    return self._scrim_tex

  def _draw_scrim_ellipse(self, cx: float, cy: float, rx: float, ry: float, alpha: float) -> None:
    if alpha <= 0.0:
      return
    tex = self._get_scrim_texture()
    if tex is None:
      return
    tint = rl.Color(0, 0, 0, _clamp_byte(alpha * 255.0))
    rl.draw_texture_pro(
      tex,
      rl.Rectangle(0, 0, tex.width, tex.height),
      rl.Rectangle(cx - rx, cy - ry, rx * 2.0, ry * 2.0),
      rl.Vector2(0, 0),
      0.0,
      tint,
    )

  def _draw_scrims(self, rect: rl.Rectangle, lay: LxxnaticLayoutSpec) -> None:
    alpha = lay.scrim_alpha
    if alpha <= 0.0:
      return
    # Soft dark radial scrims behind text/wheel clusters for midday bright-road readability
    self._draw_scrim_ellipse(rect.x + max(92.0, lay.speed_x + 4.0), rect.y + 118.0, 156.0, 146.0, alpha)
    self._draw_scrim_ellipse(rect.x + rect.width - 82.0, rect.y + 56.0, 114.0, 78.0, alpha * 0.88)
    if lay.show_wheel:
      wcx = (rect.x + rect.width - lay.wheel_x_off) if lay.wheel_from_right else (rect.x + lay.wheel_x_off)
      wcy = rect.y + rect.height - lay.wheel_y_off
      self._draw_scrim_ellipse(wcx, wcy, 64.0, 58.0, alpha * 0.74)

  def _get_wheel_texture(self, critical: bool, fallback):
    attr = "_wheel_critical_tex" if critical else "_wheel_tex"
    if attr not in self.__dict__:
      rel = "icons_mici/carrot_wheel_critical.png" if critical else "icons_mici/carrot_wheel.png"
      loaded = None
      try:
        loaded = gui_app.texture(rel, 110, 110)
      except Exception:
        loaded = None
      self.__dict__[attr] = loaded
    return self.__dict__[attr] or fallback

  def draw_main(self, rect: rl.Rectangle, hud) -> None:
    lay = self._layout()
    self._draw_scrims(rect, lay)
    self._draw_turn_signal(rect)
    self._draw_speed_and_gear(rect, hud, lay)
    set_cx, set_w = self._draw_set_speed(rect, hud, lay)
    gap_cx = set_cx if lay.gap_follow_set else (rect.x + lay.gap_x)
    self._draw_gap_bars(rect, hud, lay, gap_cx)
    self._draw_mode_and_nav(rect, lay, set_cx + set_w * 0.5)
    self._draw_hold_badge(rect, hud, lay)
    self._draw_clock(rect, lay)
    self._draw_debug_info(rect, lay)
    self._draw_confidence_vbar(rect, lay)
    self._draw_vturn_pill(rect, hud, lay)
    self._draw_torque_bar(rect, hud, lay)

  @staticmethod
  def _enum_name_and_int(value) -> tuple[str, int | None]:
    if value is None:
      return "", None
    raw = None
    if isinstance(value, bool):
      raw = int(value)
    elif isinstance(value, int):
      raw = value
    elif hasattr(value, "raw"):
      try:
        raw = int(value.raw)
      except Exception:
        raw = None
    try:
      name = str(value).split(".")[-1].strip().lower()
    except Exception:
      name = ""
    return name, raw

  def _draw_turn_signal(self, rect: rl.Rectangle) -> None:
    sm = ui_state.sm
    if not _is_fresh(sm, "carState"):
      return
    cs = sm["carState"]
    left = bool(getattr(cs, "leftBlinker", False))
    right = bool(getattr(cs, "rightBlinker", False))
    if not (left or right):
      return
    bar_w = 148
    bar_h = 4
    y = int(round(rect.y + 2))
    bright = rl.Color(255, 255, 255, 245)
    glow = rl.Color(255, 255, 255, 65)
    clear = rl.Color(255, 255, 255, 0)
    if left:
      x0 = int(round(rect.x + 10))
      rl.draw_rectangle_gradient_h(x0, y, bar_w, bar_h, bright, clear)
      rl.draw_rectangle_gradient_h(x0, y + bar_h, bar_w, 2, glow, clear)
    if right:
      x0 = int(round(rect.x + rect.width - 10 - bar_w))
      rl.draw_rectangle_gradient_h(x0, y, bar_w, bar_h, clear, bright)
      rl.draw_rectangle_gradient_h(x0, y + bar_h, bar_w, 2, clear, glow)

  def _draw_speed_and_gear(self, rect: rl.Rectangle, hud, lay: LxxnaticLayoutSpec) -> None:
    speed_txt = str(int(round(hud.speed)))
    tracking = -0.045 if (lay.layout_id == 2 and len(speed_txt) >= 3) else -0.015
    sw, _ = self._fonts.measure(speed_txt, lay.speed_size, "bold", tracking)
    speed_cx = max(rect.x + lay.speed_x, rect.x + lay.speed_left_margin + sw * 0.5)
    speed_cy = rect.y + lay.speed_y
    self._fonts.draw_centered(speed_txt, speed_cx, speed_cy, lay.speed_size, COLOR_TEXT, "bold", tracking, stroke=lay.stroke_width)

    if lay.unit_size > 0.0:
      unit_txt = "KM/H" if ui_state.is_metric else "MPH"
      self._fonts.draw_centered(unit_txt, speed_cx, speed_cy + lay.unit_y_off, lay.unit_size, COLOR_MUTED, "semibold", 0.05,
                                stroke=max(0.0, lay.stroke_width * 0.75))

    if lay.show_gear:
      gear_txt = hud._get_gear_text()
      gw, _ = self._fonts.measure(gear_txt, lay.gear_size, "bold", 0.0)
      gear_cx = max(rect.x + lay.gear_x, speed_cx + sw * 0.5 + lay.gear_min_gap + gw * 0.5)
      self._fonts.draw_centered(gear_txt, gear_cx, rect.y + lay.gear_y, lay.gear_size, COLOR_TEXT, "bold", 0.0, stroke=lay.stroke_width)

  def _draw_set_speed(self, rect: rl.Rectangle, hud, lay: LxxnaticLayoutSpec) -> tuple[float, float]:
    if hud._engaged and hud.is_cruise_set:
      val = hud.set_speed * (1.0 if ui_state.is_metric else KM_TO_MILE)
      txt = str(int(round(val)))
      color = COLOR_ACCENT
    else:
      txt = "--"
      color = rl.Color(205, 214, 228, 195)
    tw, _ = self._fonts.measure(txt, lay.set_speed_size, "bold", 0.01)
    set_cx = max(rect.x + lay.set_speed_x, rect.x + lay.set_left_margin + tw * 0.5)
    self._fonts.draw_centered(txt, set_cx, rect.y + lay.set_speed_y, lay.set_speed_size, color, "bold", 0.01, stroke=lay.stroke_width)
    return set_cx, tw

  def _draw_gap_bars(self, rect: rl.Rectangle, hud, lay: LxxnaticLayoutSpec, center_x: float) -> None:
    raw_gap = hud._get_cruise_gap()
    level = raw_gap if 1 <= raw_gap <= 4 else 2
    scale = lay.gap_scale
    bw = 6.2 * scale
    bh = 4.6 * scale
    gp = 2.6 * scale
    total_w = bw * 4 + gp * 3
    sx = center_x - total_w * 0.5
    sy = rect.y + lay.gap_y - bh * 0.5
    roundness = min(1.0, 4.0 / bh)
    unfilled = rl.Color(255, 255, 255, 86)
    backing = rl.Color(0, 0, 0, 125)
    for i in range(4):
      bx = sx + i * (bw + gp)
      if lay.scrim_alpha > 0.0:
        rl.draw_rectangle_rounded(rl.Rectangle(bx - 1.0, sy - 1.0, bw + 2.0, bh + 2.0), roundness, 6, backing)
      rl.draw_rectangle_rounded(rl.Rectangle(bx, sy, bw, bh), roundness, 6, COLOR_ACCENT if i < level else unfilled)

  def _resolve_parallax_badge(self) -> tuple[str, rl.Color] | None:
    sm = ui_state.sm
    if not _is_fresh(sm, "carState"):
      return None
    cs = sm["carState"]
    try:
      auto_state = int(getattr(cs, "parallaxAutoState", 0) or 0)
    except Exception:
      auto_state = 0
    if auto_state in (1, 3, 4, 5):
      return "PX", rl.Color(74, 222, 128, 255)
    if auto_state == 6:
      return "PX", rl.Color(156, 168, 184, 225)
    try:
      carrot_cruise = int(getattr(cs, "carrotCruise", 0) or 0) > 0
    except Exception:
      carrot_cruise = False
    if not carrot_cruise:
      return None
    try:
      px_mode = ui_state.params.get_int("ParallaxMode")
    except Exception:
      px_mode = 0
    if px_mode not in (1, 2):
      return None
    active = False
    try:
      if _is_fresh(sm, "carControl"):
        active = bool(getattr(sm["carControl"].actuators, "parallaxActive", False))
    except Exception:
      pass
    if not active:
      try:
        if _is_fresh(sm, "modelV2"):
          active = int(getattr(sm["modelV2"].action, "parallaxMode", 0) or 0) in (1, 2)
      except Exception:
        pass
    return ("PX", rl.Color(74, 222, 128, 255)) if active else ("PX", rl.Color(156, 168, 184, 225))

  def _draw_mode_and_nav(self, rect: rl.Rectangle, lay: LxxnaticLayoutSpec, set_right: float) -> None:
    sm = ui_state.sm
    mode_val = 0
    try:
      mode_val = int(sm["longitudinalPlan"].myDrivingMode)
    except Exception:
      mode_val = 0
    entry = DRIVING_MODES.get(mode_val)

    try:
      active_carrot = int(sm["carrotMan"].activeCarrot)
    except Exception:
      active_carrot = 0
    show_nav = active_carrot >= 2
    px_badge = self._resolve_parallax_badge()
    sub_stroke = max(0.0, lay.stroke_width * 0.85)

    if lay.mode_explicit_pos:
      if entry is not None:
        mode_text, mode_color = entry
        self._fonts.draw_centered(mode_text, rect.x + lay.mode_x, rect.y + lay.mode_y, lay.mode_size, mode_color, "semibold", 0.04,
                                  stroke=sub_stroke)
      if show_nav:
        self._fonts.draw_centered("NAV", rect.x + lay.nav_x, rect.y + lay.nav_y, lay.nav_size, COLOR_ACCENT, "semibold", 0.04,
                                  stroke=sub_stroke)
      if px_badge is not None:
        px_text, px_color = px_badge
        self._fonts.draw_centered(px_text, rect.x + lay.px_x, rect.y + lay.px_y, lay.px_size or lay.nav_size, px_color, "semibold", 0.04,
                                  stroke=sub_stroke)
    elif lay.mode_inline_nav:
      cursor_x = rect.x + lay.mode_x
      if entry is not None:
        mode_text, mode_color = entry
        mw, _ = self._fonts.measure(mode_text, lay.mode_size, "semibold", 0.04)
        self._fonts.draw_centered(mode_text, cursor_x + mw * 0.5, rect.y + lay.mode_y, lay.mode_size, mode_color, "semibold", 0.04,
                                  stroke=sub_stroke)
        cursor_x += mw + 12.0
      if show_nav:
        nw, _ = self._fonts.measure("NAV", lay.nav_size, "semibold", 0.04)
        self._fonts.draw_centered("NAV", cursor_x + nw * 0.5, rect.y + lay.nav_y, lay.nav_size, COLOR_ACCENT, "semibold", 0.04,
                                  stroke=sub_stroke)
        cursor_x += nw + 12.0
      if px_badge is not None:
        px_text, px_color = px_badge
        pw, _ = self._fonts.measure(px_text, lay.nav_size, "semibold", 0.04)
        self._fonts.draw_centered(px_text, cursor_x + pw * 0.5, rect.y + lay.nav_y, lay.nav_size, px_color, "semibold", 0.04,
                                  stroke=sub_stroke)
    else:
      mw = self._fonts.measure(entry[0], lay.mode_size, "semibold", 0.04)[0] if entry is not None else 0.0
      nw = self._fonts.measure("NAV", lay.nav_size, "semibold", 0.04)[0] if show_nav else 0.0
      pw = self._fonts.measure(px_badge[0], lay.nav_size, "semibold", 0.04)[0] if px_badge is not None else 0.0
      row_gap = 10.0 if (show_nav and px_badge is not None) else 0.0
      row_w = nw + row_gap + pw
      col_left = max(rect.x + 112.0, set_right + 12.0)
      col_w = max(mw, row_w)
      col_cx = max(rect.x + lay.mode_x, col_left + col_w * 0.5)
      if entry is not None:
        mode_text, mode_color = entry
        self._fonts.draw_centered(mode_text, col_cx, rect.y + lay.mode_y, lay.mode_size, mode_color, "semibold", 0.04, stroke=sub_stroke)
      if show_nav or px_badge is not None:
        rx = col_cx - row_w * 0.5
        if show_nav:
          self._fonts.draw_centered("NAV", rx + nw * 0.5, rect.y + lay.nav_y, lay.nav_size, COLOR_ACCENT, "semibold", 0.04, stroke=sub_stroke)
          rx += nw + row_gap
        if px_badge is not None:
          px_text, px_color = px_badge
          self._fonts.draw_centered(px_text, rx + pw * 0.5, rect.y + lay.nav_y, lay.nav_size, px_color, "semibold", 0.04, stroke=sub_stroke)

  def _resolve_hold_badge(self, hud) -> tuple[str, rl.Color] | None:
    sm = ui_state.sm
    if not _is_fresh(sm, "carState"):
      return None
    cs = sm["carState"]

    ev_names: set[str] = set()
    try:
      if _is_fresh(sm, "onroadEvents"):
        for ev in sm["onroadEvents"]:
          ev_names.add(self._enum_name_and_int(getattr(ev, "name", None))[0])
    except Exception:
      pass

    if bool(getattr(cs, "brakeHoldActive", False)) or "brakehold" in ev_names:
      return "HOLD", COLOR_WARN
    try:
      soft_hold = int(getattr(cs, "softHoldActive", 0) or 0) > 0
    except Exception:
      soft_hold = bool(getattr(cs, "softHoldActive", False))
    if soft_hold or "softhold" in ev_names:
      return "SOFT HOLD", COLOR_ACCENT

    try:
      gear_txt = hud._get_gear_text()
    except Exception:
      gear_txt = ""
    gear_ok = gear_txt not in ("P", "R", "N")
    gas_pressed = bool(getattr(cs, "gasPressed", False))
    cruise_state = getattr(cs, "cruiseState", None)
    cruise_standstill = bool(getattr(cruise_state, "standstill", False))
    at_standstill = bool(getattr(cs, "standstill", False)) or float(getattr(hud, "speed", 99.0)) < 0.4

    lcs_val = None
    try:
      if _is_fresh(sm, "carControl"):
        act = getattr(sm["carControl"], "actuators", None)
        lcs_val = getattr(act, "longControlState", None)
    except Exception:
      lcs_val = None
    if lcs_val is None:
      try:
        if _is_fresh(sm, "controlsState"):
          lcs_val = getattr(sm["controlsState"], "longControlState", None)
      except Exception:
        lcs_val = None
    lcs_name, lcs_raw = self._enum_name_and_int(lcs_val)
    is_starting = (lcs_name == "starting" or lcs_raw == 3)

    if gear_ok and not gas_pressed and (
      cruise_standstill or (bool(getattr(hud, "_engaged", False)) and at_standstill and not is_starting)
    ):
      return "HOLD", COLOR_WARN
    return None

  def _draw_hold_badge(self, rect: rl.Rectangle, hud, lay: LxxnaticLayoutSpec) -> None:
    resolved = self._resolve_hold_badge(hud)
    if resolved is None:
      return
    txt, color = resolved
    hold_size = lay.hold_size
    hw, _ = self._fonts.measure(txt, hold_size, "bold", 0.04)
    if lay.hold_centered:
      hold_cx = rect.x + rect.width * 0.5
    else:
      # Fit inside bottom-left region without colliding with the bottom-center torque bar
      torque_left = rect.x + rect.width * 0.5 - lay.tbar_w * 0.5
      max_w = max(60.0, torque_left - 10.0 - (rect.x + 18.0))
      if hw > max_w and hw > 0.0:
        hold_size = max(18.0, hold_size * (max_w / hw))
        hw, _ = self._fonts.measure(txt, hold_size, "bold", 0.04)
      hold_cx = max(rect.x + lay.hold_x, rect.x + 18.0 + hw * 0.5)
    self._fonts.draw_centered(txt, hold_cx, rect.y + lay.hold_y, hold_size, color, "bold", 0.04, stroke=lay.stroke_width)

  def _draw_clock(self, rect: rl.Rectangle, lay: LxxnaticLayoutSpec) -> None:
    try:
      show_date_time = int(getattr(ui_state, "show_date_time", 1))
    except Exception:
      show_date_time = 1
    if show_date_time == 0:
      return
    now = _kst_datetime()
    txt = f"{now.hour % 12 or 12}:{now.minute:02d}"
    cw, _ = self._fonts.measure(txt, lay.clock_size, "semibold", 0.02)
    clock_cx = min(rect.x + rect.width - lay.clock_right_off, rect.x + rect.width - lay.clock_right_margin - cw * 0.5)
    self._fonts.draw_centered(txt, clock_cx, rect.y + lay.clock_y, lay.clock_size, COLOR_TEXT, "semibold", 0.02, stroke=lay.stroke_width)

  def _draw_debug_info(self, rect: rl.Rectangle, lay: LxxnaticLayoutSpec) -> None:
    sm = ui_state.sm
    cpu_txt = "CPU --°C"
    try:
      cpu_temps = getattr(sm["deviceState"], "cpuTempC", None)
      if cpu_temps is not None and len(cpu_temps) > 0:
        valid_temps = [float(t) for t in cpu_temps]
        if valid_temps:
          cpu_txt = f"CPU {sum(valid_temps) / float(len(valid_temps)):.0f}°C"
    except Exception:
      pass

    sr_txt = "SR --.-"
    try:
      steer_ratio = float(sm["liveParameters"].steerRatio)
      if math.isfinite(steer_ratio):
        sr_txt = f"SR {steer_ratio:.1f}"
    except Exception:
      pass

    w1, _ = self._fonts.measure(cpu_txt, lay.debug_size, "medium", 0.02)
    w2, _ = self._fonts.measure(sr_txt, lay.debug_size, "medium", 0.02)
    dbg_cx = min(rect.x + rect.width - lay.debug_right_off, rect.x + rect.width - lay.debug_right_margin - max(w1, w2) * 0.5)
    gap = lay.debug_size * 1.16
    cy = rect.y + lay.debug_y
    cpu_cy = (rect.y + lay.debug_cpu_y) if lay.debug_cpu_y is not None else (cy - gap * 0.5)
    sr_cy = (rect.y + lay.debug_sr_y) if lay.debug_sr_y is not None else (cy + gap * 0.5)
    sub_stroke = max(0.0, lay.stroke_width * 0.8)
    self._fonts.draw_centered(cpu_txt, dbg_cx, cpu_cy, lay.debug_size, COLOR_MUTED, "medium", 0.02, stroke=sub_stroke)
    self._fonts.draw_centered(sr_txt, dbg_cx, sr_cy, lay.debug_size, COLOR_MUTED, "medium", 0.02, stroke=sub_stroke)

  def _update_confidence(self) -> float:
    if ui_state.status == UIStatus.DISENGAGED:
      self._confidence_filter.update(0.0)
    else:
      try:
        preds = ui_state.sm["modelV2"].meta.disengagePredictions
        brake_probs = preds.brakeDisengageProbs or [1.0]
        steer_probs = preds.steerOverrideProbs or [1.0]
        raw = (1.0 - max(brake_probs)) * (1.0 - max(steer_probs))
        raw = max(0.0, min(1.0, float(raw)))
      except Exception:
        raw = 0.0
      self._confidence_filter.update(raw)
    return max(0.0, min(1.0, float(self._confidence_filter.x)))

  def _draw_confidence_vbar(self, rect: rl.Rectangle, lay: LxxnaticLayoutSpec) -> None:
    pct = self._update_confidence()
    bw = lay.conf_w
    bh = lay.conf_h
    bar_cx = (rect.x + lay.conf_x) if lay.conf_x is not None else (rect.x + rect.width - 11.0)
    x0 = bar_cx - bw * 0.5
    y0 = rect.y + lay.conf_y - bh * 0.5
    if lay.scrim_alpha > 0.0:
      rl.draw_rectangle_rounded(rl.Rectangle(x0 - 1.0, y0 - 1.0, bw + 2.0, bh + 2.0), 1.0, 6, rl.Color(0, 0, 0, 120))
    rl.draw_rectangle_rounded(rl.Rectangle(x0, y0, bw, bh), 1.0, 6, rl.Color(255, 255, 255, 68))

    fh = bh * pct
    if fh <= 1.0 or ui_state.status == UIStatus.DISENGAGED:
      return
    fill_y = y0 + bh - fh
    if ui_state.status == UIStatus.OVERRIDE:
      rl.draw_rectangle_rounded(rl.Rectangle(x0, fill_y, bw, fh), 1.0, 6, COLOR_MUTED)
    elif pct > 0.5:
      if fh <= bw + 1.0:
        rl.draw_rectangle_rounded(rl.Rectangle(x0, fill_y, bw, fh), 1.0, 6, COLOR_ACCENT)
      else:
        r = bw * 0.5
        cx_i = int(round(x0 + r))
        rl.draw_circle(cx_i, int(round(fill_y + r)), r, COLOR_TEXT)
        rl.draw_circle(cx_i, int(round(y0 + bh - r)), r, COLOR_ACCENT)
        body_y = int(round(fill_y + r))
        body_h = max(1, int(round(y0 + bh - r)) - body_y)
        rl.draw_rectangle_gradient_v(int(round(x0)), body_y, max(1, int(round(bw))), body_h, COLOR_TEXT, COLOR_ACCENT)
    elif pct > 0.2:
      rl.draw_rectangle_rounded(rl.Rectangle(x0, fill_y, bw, fh), 1.0, 6, COLOR_WARN)
    else:
      rl.draw_rectangle_rounded(rl.Rectangle(x0, fill_y, bw, fh), 1.0, 6, COLOR_ERROR)

  def _draw_vturn_pill(self, rect: rl.Rectangle, hud, lay: LxxnaticLayoutSpec) -> None:
    if not (hud._engaged and hud.is_cruise_set):
      return
    ov = hud._set_speed_override.compute(ui_state.sm, float(hud.set_speed))
    if not ov.active:
      return
    ov_speed = ov.speed_kph * (1.0 if ui_state.is_metric else KM_TO_MILE)
    txt = f"{ov.label.upper()} {int(round(ov_speed))}"
    accent = COLOR_ACCENT if ov.speed_color_mode == 1 else COLOR_WARN
    font_sz = lay.vturn_size
    tw, _ = self._fonts.measure(txt, font_sz, "semibold", 0.03)
    bw = tw + 18.0
    bh = lay.vturn_pill_h
    if lay.vturn_centered:
      cx = rect.x + rect.width * 0.5
    else:
      cx = min(rect.x + rect.width - lay.vturn_right_off, rect.x + rect.width - 16.0 - bw * 0.5)
    cy = rect.y + lay.vturn_y
    pill = rl.Rectangle(cx - bw * 0.5, cy - bh * 0.5, bw, bh)
    roundness = min(1.0, 14.0 / bh)
    rl.draw_rectangle_rounded(pill, roundness, 8, rl.Color(0, 0, 0, 178))
    rl.draw_rectangle_rounded_lines_ex(pill, roundness, 8, 1.6, rl.Color(accent.r, accent.g, accent.b, 240))
    self._fonts.draw_centered(txt, cx, cy + 0.3, font_sz, accent, "semibold", 0.03, shadow=False)

  def _draw_torque_bar(self, rect: rl.Rectangle, hud, lay: LxxnaticLayoutSpec) -> None:
    cx = rect.x + rect.width * 0.5
    cy = rect.y + lay.tbar_y
    bar_w = lay.tbar_w
    bar_h = lay.tbar_h
    x0 = cx - bar_w * 0.5
    y0 = cy - bar_h * 0.5
    if lay.scrim_alpha > 0.0:
      rl.draw_rectangle_rounded(rl.Rectangle(x0 - 1.0, y0 - 1.0, bar_w + 2.0, bar_h + 2.0), 1.0, 6, rl.Color(0, 0, 0, 125))
    rl.draw_rectangle_rounded(rl.Rectangle(x0, y0, bar_w, bar_h), 1.0, 6, rl.Color(255, 255, 255, 76))
    if getattr(ui_state, "lat_active", False):
      t_val = max(-1.0, min(1.0, float(hud._torque_filter.x)))
      if abs(t_val) > 0.005:
        fw = max(3.0, abs((bar_w * 0.5) * t_val))
        fx = cx if t_val >= 0.0 else cx - fw
        fill_col = COLOR_WARN if abs(t_val) > 0.75 else COLOR_ACCENT
        rl.draw_rectangle_rounded(rl.Rectangle(fx, y0, fw, bar_h), 1.0, 6, fill_col)
    rl.draw_rectangle_rec(rl.Rectangle(cx - 0.8, y0 - 2.2, 1.6, bar_h + 4.4), COLOR_TEXT)

  def draw_wheel(self, rect: rl.Rectangle, hud) -> None:
    lay = self._layout()
    if not lay.show_wheel:
      return
    cx = (rect.x + rect.width - lay.wheel_x_off) if lay.wheel_from_right else (rect.x + lay.wheel_x_off)
    cy = rect.y + rect.height - lay.wheel_y_off
    sz = lay.wheel_size
    fallback_txt = hud._txt_wheel_critical if hud._show_wheel_critical else hud._txt_wheel
    wheel_txt = self._get_wheel_texture(hud._show_wheel_critical, fallback_txt) if sz > 40.0 else fallback_txt
    try:
      rotation = -float(ui_state.sm["carState"].steeringAngleDeg)
    except Exception:
      rotation = 0.0

    margin = 12.0
    hud._turn_intent.render(rl.Rectangle(cx - sz * 0.5 - margin, cy - sz * 0.5 - margin, sz + margin * 2.0, sz + margin * 2.0))

    if hud._show_wheel_critical:
      tint = rl.WHITE
    elif getattr(ui_state, "lat_active", False) or hud._engaged:
      tint = rl.Color(255, 255, 255, 245)
    else:
      tint = rl.Color(255, 255, 255, 165)

    src = rl.Rectangle(0, 0, wheel_txt.width, wheel_txt.height)
    dst = rl.Rectangle(cx, cy, sz, sz)
    rl.draw_texture_pro(wheel_txt, src, dst, rl.Vector2(sz * 0.5, sz * 0.5), rotation, tint)

    if hud._show_wheel_critical:
      ex_txt = hud._txt_exclamation_point
      ex_h = lay.ex_h
      ex_w = ex_h * (ex_txt.width / max(1.0, float(ex_txt.height)))
      ex_cx = cx + lay.ex_side * (sz * 0.5 + 8.0 + ex_w * 0.5)
      ex_src = rl.Rectangle(0, 0, ex_txt.width, ex_txt.height)
      ex_dst = rl.Rectangle(ex_cx, cy, ex_w, ex_h)
      rl.draw_texture_pro(ex_txt, ex_src, ex_dst, rl.Vector2(ex_w * 0.5, ex_h * 0.5), 0.0, rl.WHITE)

  def _draw_clock_ext_dot(self, rect: rl.Rectangle, status: tuple[str, str] | None) -> rl.Rectangle | None:
    if not CLOCK_EXT_ENABLED:
      return None
    if status is None:
      if not CLOCK_EXT_SHOW_DISCONNECTED:
        return None
      state = "disconnected"
    else:
      text, state = status
      if not text or state not in CLOCK_EXT_STATE_COLORS:
        return None
    cr, cg, cb = CLOCK_EXT_STATE_COLORS[state]
    night_t = max(0.0, min(1.0, float(getattr(ui_state, "clock_night_blend", 0.0) or 0.0)))
    night_factor = 1.0 - (1.0 - CLOCK_EXT_NIGHT_OPACITY) * night_t
    if state == "loading" and CLOCK_EXT_PULSE_LOADING:
      phase = (time.monotonic() / CLOCK_EXT_PULSE_PERIOD_S) % 1.0
      pulse = 0.58 + 0.42 * math.sin(phase * math.pi * 2.0)
    else:
      pulse = 1.0
    alpha = max(0.05, min(1.0, night_factor * pulse))

    sx = rect.width / 536.0
    sy = rect.height / 240.0
    s = min(sx, sy)
    cx = rect.x + CLOCK_EXT_X * sx
    cy = rect.y + CLOCK_EXT_Y * sy
    d = CLOCK_EXT_DOT_SIZE * s
    r = d * 0.5

    if CLOCK_EXT_GLOW_OPACITY > 0.0 and CLOCK_EXT_GLOW_RADIUS > 1.0:
      glow_r = r * CLOCK_EXT_GLOW_RADIUS
      glow_a = CLOCK_EXT_GLOW_OPACITY * alpha
      _draw_circle_gradient(
        cx, cy, glow_r,
        rl.Color(cr, cg, cb, _clamp_byte(255.0 * glow_a)),
        rl.Color(cr, cg, cb, 0),
      )

    rl.draw_circle_v(rl.Vector2(cx, cy), r, rl.Color(cr, cg, cb, _clamp_byte(255.0 * 0.96 * alpha)))
    # Keep specular gradient strictly inside dot (0.41r + 0.55r = 0.96r < r) so nothing bleeds outside.
    _draw_circle_gradient(
      cx - r * 0.28, cy - r * 0.30, max(1.0, r * 0.55),
      rl.Color(255, 255, 255, _clamp_byte(255.0 * 0.35 * alpha)),
      rl.Color(255, 255, 255, 0),
    )
    return rl.Rectangle(cx - r, cy - r, d, d)

  def draw_ext_badge(self, rect: rl.Rectangle, *, align: str = "center") -> rl.Rectangle | None:
    lay = self._layout()
    status, _source = select_external_badge_with_source()
    if align == "right" and getattr(ui_state, "clock_ui", False):
      return self._draw_clock_ext_dot(rect, status)
    if status is None:
      return None
    text, state = status
    border_col = EXT_BADGE_COLORS.get(state)
    if not text or border_col is None:
      return None
    text_col = COLOR_ERROR_TEXT if state == "error" else COLOR_TEXT
    pad_x = 12.0
    if align == "right":
      font_sz = 22.0
      bh = 34.0
      max_bw = min(220.0, max(90.0, rect.width - 48.0))
    else:
      font_sz = lay.egpu_size
      bh = lay.egpu_h
      max_bw = max(90.0, rect.width - lay.ext_max_bw_pad)
    shown_text = self._fonts.elide(text, max_bw - pad_x * 2.0, font_sz, "semibold", 0.03)
    tw, _ = self._fonts.measure(shown_text, font_sz, "semibold", 0.03)
    bw = min(max_bw, tw + pad_x * 2.0)
    if align == "right":
      badge_rect = rl.Rectangle(rect.x + rect.width - 24.0 - bw, rect.y + 12.0, bw, bh)
      cx = badge_rect.x + bw * 0.5
      cy = badge_rect.y + bh * 0.5
    else:
      cx = rect.x + rect.width * 0.5
      cy = rect.y + lay.egpu_y
      badge_rect = rl.Rectangle(cx - bw * 0.5, cy - bh * 0.5, bw, bh)
    rl.draw_rectangle_rounded(badge_rect, 1.0, 10, rl.Color(0, 0, 0, 202))
    rl.draw_rectangle_rounded_lines_ex(badge_rect, 1.0, 10, 1.8, border_col)
    self._fonts.draw_centered(shown_text, cx, cy + 0.3, font_sz, text_col, "semibold", 0.03, shadow=False)
    return badge_rect

  def draw_ext_detail(self, rect: rl.Rectangle, alert=None, *, align: str = "center") -> None:
    if alert is not None:
      return
    detail = getattr(ui_state, "jetlink_detail", "")
    if not detail:
      return
    _status, source = select_external_badge_with_source()
    if source != "jetlink":
      return
    lay = self._layout()
    if align == "right":
      w = min(220.0, max(80.0, rect.width - 48.0))
      h = 40.0
      x = rect.x + rect.width - 24.0 - w
      y = rect.y + 12.0 + 34.0 + 4.0
    else:
      w = min(240.0, max(80.0, rect.width - 180.0))
      h = 40.0
      x = rect.x + (rect.width - w) * 0.5
      y = rect.y + lay.egpu_y + lay.egpu_h * 0.5 + 4.0
    since = getattr(ui_state, "jetlink_detail_since", 0.0)
    draw_jetlink_detail(detail, rl.Rectangle(x, y, w, h), 12, time.monotonic() - since)
