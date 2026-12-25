"""LXXNATIC comma 4 (536x240) default onroad HUD (NewUi 0).

Supports two selectable layouts via LxxnaticUiLayout (no reboot required):
- 1: Compact layout (bottom-right 29px wheel, bottom-center VTURN, bottom-left HOLD)
- 2: Bold readable layout (default; large left column, bottom-left 55px wheel, bottom-center HOLD, bottom-right VTURN)

Display-only presentation layer following the finalized studio specifications:
Asta Sans typography, full-width 536x240 layout, monochrome white + sky-blue (#8ADAFF)
+ warning yellow (#FCFF4D) palette, single top-center mutually-exclusive eGPU/jetSON badge,
right-edge vertical confidence bar, bottom-center torque bar, and standalone steering wheel.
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
  ("bold", "ascii"): ("AstaSans-Bold.ttf", 80, ASCII_CODEPOINTS),
  ("semibold", "ascii"): ("AstaSans-SemiBold-Tnum.ttf", 48, ASCII_CODEPOINTS),
  ("medium", "ascii"): ("AstaSans-Medium.ttf", 36, ASCII_CODEPOINTS),
  # 103-glyph cuts lack U+00B0 (degree sign); route ° strings to the full cuts with a compact 97-glyph atlas.
  ("semibold", "ext"): ("AstaSans-SemiBold.ttf", 48, EXT_CODEPOINTS),
  ("medium", "ext"): ("AstaSans-Regular.ttf", 36, EXT_CODEPOINTS),
}

# Exact palette from finalized comma 4 studio spec
COLOR_TEXT = rl.Color(255, 255, 255, 255)        # #FFFFFF
COLOR_MUTED = rl.Color(205, 214, 228, 255)       # #CDD6E4
COLOR_ACCENT = rl.Color(138, 218, 255, 255)      # #8ADAFF
COLOR_WARN = rl.Color(252, 255, 77, 255)         # #FCFF4D
COLOR_HIGH = rl.Color(248, 113, 113, 255)        # #F87171
COLOR_ERROR = rl.Color(239, 68, 68, 255)         # #EF4444
COLOR_ERROR_TEXT = rl.Color(252, 165, 165, 255)  # #FCA5A5

EXT_BADGE_COLORS = {
  "active": rl.Color(138, 218, 255, 240),
  "ready": rl.Color(255, 255, 255, 240),
  "loading": rl.Color(252, 255, 77, 240),
  "not_compiled": rl.Color(252, 255, 77, 240),
  "error": rl.Color(239, 68, 68, 240),
}

DRIVING_MODES = {
  1: ("ECO", COLOR_ACCENT),
  2: ("SAFE", COLOR_WARN),
  3: ("NORM", rl.Color(255, 255, 255, 235)),
  4: ("HIGH", COLOR_HIGH),
}

_ASCII_SET = frozenset(ASCII_CODEPOINTS)
_EXT_SET = frozenset(EXT_CODEPOINTS)


@dataclass(frozen=True)
class LxxnaticLayoutSpec:
  layout_id: int
  speed_x: float
  speed_y: float
  speed_size: float
  speed_left_margin: float
  gear_x: float
  gear_y: float
  gear_size: float
  gear_min_gap: float
  set_speed_x: float
  set_speed_y: float
  set_speed_size: float
  gap_x: float
  gap_y: float
  gap_scale: float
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


LXXNATIC_LAYOUT_1 = LxxnaticLayoutSpec(
  layout_id=1,
  speed_x=28.0, speed_y=25.0, speed_size=30.0, speed_left_margin=6.0,
  gear_x=59.0, gear_y=18.0, gear_size=11.0, gear_min_gap=10.0,
  set_speed_x=28.0, set_speed_y=61.0, set_speed_size=15.0,
  gap_x=29.0, gap_y=73.0, gap_scale=0.9,
  mode_x=29.0, mode_y=85.0, mode_size=9.0,
  nav_x=29.0, nav_y=97.0, nav_size=8.0,
  hold_centered=False, hold_x=39.0, hold_y=226.0, hold_size=10.0,
  clock_right_off=35.0, clock_y=17.0, clock_size=18.0, clock_right_margin=8.0,
  debug_right_off=34.0, debug_y=40.0, debug_size=9.0, debug_right_margin=8.0,
  ext_max_bw_pad=190.0,
  vturn_centered=True, vturn_right_off=46.0, vturn_y=205.0, vturn_size=10.0, vturn_pill_h=18.0,
  wheel_from_right=True, wheel_x_off=20.0, wheel_y_off=20.0, wheel_size=29.0, ex_side=-1, ex_h=26.0,
)

LXXNATIC_LAYOUT_2 = LxxnaticLayoutSpec(
  layout_id=2,
  speed_x=39.0, speed_y=39.0, speed_size=56.0, speed_left_margin=8.0,
  gear_x=87.0, gear_y=28.0, gear_size=24.5, gear_min_gap=14.0,
  set_speed_x=39.0, set_speed_y=100.0, set_speed_size=24.0,
  gap_x=39.0, gap_y=120.0, gap_scale=1.5,
  mode_x=39.0, mode_y=140.0, mode_size=17.0,
  nav_x=39.0, nav_y=160.0, nav_size=15.0,
  hold_centered=True, hold_x=0.0, hold_y=205.0, hold_size=20.5,
  clock_right_off=40.0, clock_y=17.0, clock_size=25.5, clock_right_margin=6.0,
  debug_right_off=40.0, debug_y=45.5, debug_size=13.5, debug_right_margin=12.0,
  ext_max_bw_pad=230.0,
  vturn_centered=False, vturn_right_off=46.0, vturn_y=221.0, vturn_size=15.5, vturn_pill_h=19.0,
  wheel_from_right=False, wheel_x_off=39.0, wheel_y_off=35.0, wheel_size=55.0, ex_side=1, ex_h=34.0,
)

LXXNATIC_LAYOUTS = {
  1: LXXNATIC_LAYOUT_1,
  2: LXXNATIC_LAYOUT_2,
}


def _kst_datetime() -> datetime:
  return datetime.utcfromtimestamp(time.time() + KST_OFFSET_SECONDS)


def _is_fresh(sm, service: str) -> bool:
  try:
    return bool(sm.valid[service] and sm.alive[service] and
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
                    weight: str = "semibold", tracking_em: float = 0.0, shadow: bool = True) -> float:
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
      sh_color = rl.Color(0, 0, 0, _clamp_byte(color.a * 0.65))
      draw_fn(font, text, rl.Vector2(x, y + 1.2), draw_size, spacing, sh_color)
    draw_fn(font, text, rl.Vector2(x, y), draw_size, spacing, color)
    return float(sz.x)


_asta_font_cache: AstaFontCache | None = None


def get_asta_fonts() -> AstaFontCache:
  global _asta_font_cache
  if _asta_font_cache is None:
    _asta_font_cache = AstaFontCache()
  return _asta_font_cache


class LxxnaticHud:
  """Renderer for LXXNATIC comma 4 (536x240) driving HUD layouts 1 (compact) and 2 (bold default)."""

  def __init__(self) -> None:
    fps = getattr(gui_app, "target_fps", 20) or 20
    self._confidence_filter = FirstOrderFilter(0.0, 0.5, 1.0 / fps)
    self._fonts = get_asta_fonts()

  @staticmethod
  def _layout() -> LxxnaticLayoutSpec:
    layout_id = getattr(ui_state, "lxxnatic_ui_layout", 2)
    return LXXNATIC_LAYOUTS.get(layout_id, LXXNATIC_LAYOUT_2)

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
    self._draw_turn_signal(rect)
    self._draw_speed_and_gear(rect, hud, lay)
    self._draw_set_speed(rect, hud, lay)
    self._draw_gap_bars(rect, hud, lay)
    self._draw_mode_and_nav(rect, lay)
    self._draw_hold_badge(rect, lay)
    self._draw_clock(rect, lay)
    self._draw_debug_info(rect, lay)
    self._draw_confidence_vbar(rect)
    self._draw_vturn_pill(rect, hud, lay)
    self._draw_torque_bar(rect, hud)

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
    sw, _ = self._fonts.measure(speed_txt, lay.speed_size, "bold", -0.015)
    speed_cx = max(rect.x + lay.speed_x, rect.x + lay.speed_left_margin + sw * 0.5)
    speed_cy = rect.y + lay.speed_y
    self._fonts.draw_centered(speed_txt, speed_cx, speed_cy, lay.speed_size, COLOR_TEXT, "bold", -0.015)

    unit_txt = "KM/H" if ui_state.is_metric else "MPH"
    unit_sz = max(7.2, lay.speed_size * 0.24)
    self._fonts.draw_centered(unit_txt, speed_cx, speed_cy + lay.speed_size * 0.58 + 3.0, unit_sz, COLOR_MUTED, "medium", 0.06, shadow=False)

    gear_txt = hud._get_gear_text()
    gear_cx = max(rect.x + lay.gear_x, speed_cx + sw * 0.5 + lay.gear_min_gap)
    self._fonts.draw_centered(gear_txt, gear_cx, rect.y + lay.gear_y, lay.gear_size, COLOR_TEXT, "bold", 0.0)

  def _draw_set_speed(self, rect: rl.Rectangle, hud, lay: LxxnaticLayoutSpec) -> None:
    if hud._engaged and hud.is_cruise_set:
      val = hud.set_speed * (1.0 if ui_state.is_metric else KM_TO_MILE)
      txt = str(int(round(val)))
      color = COLOR_ACCENT
    else:
      txt = "--"
      color = rl.Color(205, 214, 228, 175)
    self._fonts.draw_centered(txt, rect.x + lay.set_speed_x, rect.y + lay.set_speed_y, lay.set_speed_size, color, "bold", 0.01)

  def _draw_gap_bars(self, rect: rl.Rectangle, hud, lay: LxxnaticLayoutSpec) -> None:
    raw_gap = hud._get_cruise_gap()
    level = raw_gap if 1 <= raw_gap <= 4 else 2
    scale = lay.gap_scale
    bw = 6.2 * scale
    bh = 4.6 * scale
    gp = 2.6 * scale
    total_w = bw * 4 + gp * 3
    sx = rect.x + lay.gap_x - total_w * 0.5
    sy = rect.y + lay.gap_y - bh * 0.5
    roundness = min(1.0, 4.0 / bh)
    unfilled = rl.Color(255, 255, 255, 64)
    for i in range(4):
      rl.draw_rectangle_rounded(rl.Rectangle(sx + i * (bw + gp), sy, bw, bh), roundness, 6, COLOR_ACCENT if i < level else unfilled)

  def _draw_mode_and_nav(self, rect: rl.Rectangle, lay: LxxnaticLayoutSpec) -> None:
    sm = ui_state.sm
    mode_val = 0
    try:
      mode_val = int(sm["longitudinalPlan"].myDrivingMode)
    except Exception:
      mode_val = 0
    entry = DRIVING_MODES.get(mode_val)
    if entry is not None:
      mode_text, mode_color = entry
      self._fonts.draw_centered(mode_text, rect.x + lay.mode_x, rect.y + lay.mode_y, lay.mode_size, mode_color, "semibold", 0.05)

    try:
      active_carrot = int(sm["carrotMan"].activeCarrot)
    except Exception:
      active_carrot = 0
    if active_carrot >= 2:
      self._fonts.draw_centered("NAV", rect.x + lay.nav_x, rect.y + lay.nav_y, lay.nav_size, COLOR_ACCENT, "semibold", 0.05)

  def _draw_hold_badge(self, rect: rl.Rectangle, lay: LxxnaticLayoutSpec) -> None:
    sm = ui_state.sm
    if not _is_fresh(sm, "carState"):
      return
    cs = sm["carState"]
    if getattr(cs, "brakeHoldActive", False):
      txt, color = "HOLD", COLOR_WARN
    elif getattr(cs, "softHoldActive", False):
      txt, color = "SOFT HOLD", COLOR_ACCENT
    else:
      return
    hw, _ = self._fonts.measure(txt, lay.hold_size, "bold", 0.05)
    hold_cx = rect.x + rect.width * 0.5 if lay.hold_centered else max(rect.x + lay.hold_x, rect.x + 8.0 + hw * 0.5)
    self._fonts.draw_centered(txt, hold_cx, rect.y + lay.hold_y, lay.hold_size, color, "bold", 0.05)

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
    self._fonts.draw_centered(txt, clock_cx, rect.y + lay.clock_y, lay.clock_size, COLOR_TEXT, "semibold", 0.02)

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
    gap = lay.debug_size * 1.25
    cy = rect.y + lay.debug_y
    self._fonts.draw_centered(cpu_txt, dbg_cx, cy - gap * 0.5, lay.debug_size, COLOR_MUTED, "medium", 0.02)
    self._fonts.draw_centered(sr_txt, dbg_cx, cy + gap * 0.5, lay.debug_size, COLOR_MUTED, "medium", 0.02)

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

  def _draw_confidence_vbar(self, rect: rl.Rectangle) -> None:
    pct = self._update_confidence()
    bw = 4.2
    bh = 132.0
    x0 = rect.x + rect.width - 11.0 - bw * 0.5
    y0 = rect.y + 125.0 - bh * 0.5
    rl.draw_rectangle_rounded(rl.Rectangle(x0, y0, bw, bh), 1.0, 6, rl.Color(255, 255, 255, 46))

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
    font_sz = max(7.5, lay.vturn_size * 0.82)
    tw, _ = self._fonts.measure(txt, font_sz, "semibold", 0.03)
    bw = tw + 14.0
    bh = lay.vturn_pill_h
    cx = rect.x + rect.width * 0.5 if lay.vturn_centered else min(rect.x + rect.width - lay.vturn_right_off, rect.x + rect.width - 8.0 - bw * 0.5)
    cy = rect.y + lay.vturn_y
    pill = rl.Rectangle(cx - bw * 0.5, cy - bh * 0.5, bw, bh)
    roundness = min(1.0, 12.0 / bh)
    rl.draw_rectangle_rounded(pill, roundness, 8, rl.Color(accent.r, accent.g, accent.b, 33))
    rl.draw_rectangle_rounded_lines_ex(pill, roundness, 8, 1.0, rl.Color(accent.r, accent.g, accent.b, 224))
    self._fonts.draw_centered(txt, cx, cy + 0.3, font_sz, accent, "semibold", 0.03, shadow=False)

  def _draw_torque_bar(self, rect: rl.Rectangle, hud) -> None:
    cx = rect.x + rect.width * 0.5
    cy = rect.y + 224.0
    bar_w = 200.0
    bar_h = 5.0
    x0 = cx - bar_w * 0.5
    y0 = cy - bar_h * 0.5
    rl.draw_rectangle_rounded(rl.Rectangle(x0, y0, bar_w, bar_h), 1.0, 6, rl.Color(255, 255, 255, 61))
    if getattr(ui_state, "lat_active", False):
      t_val = max(-1.0, min(1.0, float(hud._torque_filter.x)))
      if abs(t_val) > 0.005:
        fw = max(3.0, abs((bar_w * 0.5) * t_val))
        fx = cx if t_val >= 0.0 else cx - fw
        fill_col = COLOR_WARN if abs(t_val) > 0.75 else COLOR_ACCENT
        rl.draw_rectangle_rounded(rl.Rectangle(fx, y0, fw, bar_h), 1.0, 6, fill_col)
    rl.draw_rectangle_rec(rl.Rectangle(cx - 0.7, y0 - 2.2, 1.4, bar_h + 4.4), COLOR_TEXT)

  def draw_wheel(self, rect: rl.Rectangle, hud) -> None:
    lay = self._layout()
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

  def draw_ext_badge(self, rect: rl.Rectangle) -> rl.Rectangle | None:
    lay = self._layout()
    status, _source = select_external_badge_with_source()
    if status is None:
      return None
    text, state = status
    border_col = EXT_BADGE_COLORS.get(state)
    if not text or border_col is None:
      return None
    text_col = COLOR_ERROR_TEXT if state == "error" else COLOR_TEXT
    font_sz = 11.0
    pad_x = 10.0
    max_bw = max(80.0, rect.width - lay.ext_max_bw_pad)
    shown_text = self._fonts.elide(text, max_bw - pad_x * 2.0, font_sz, "semibold", 0.03)
    tw, _ = self._fonts.measure(shown_text, font_sz, "semibold", 0.03)
    bw = min(max_bw, tw + pad_x * 2.0)
    bh = 22.0
    cx = rect.x + rect.width * 0.5
    cy = rect.y + 18.0
    badge_rect = rl.Rectangle(cx - bw * 0.5, cy - bh * 0.5, bw, bh)
    rl.draw_rectangle_rounded(badge_rect, 1.0, 10, rl.Color(0, 0, 0, 199))
    rl.draw_rectangle_rounded_lines_ex(badge_rect, 1.0, 10, 1.45, border_col)
    self._fonts.draw_centered(shown_text, cx, cy + 0.3, font_sz, text_col, "semibold", 0.03, shadow=False)
    return badge_rect

  def draw_ext_detail(self, rect: rl.Rectangle, alert=None) -> None:
    if alert is not None:
      return
    detail = getattr(ui_state, "jetlink_detail", "")
    if not detail:
      return
    _status, source = select_external_badge_with_source()
    if source != "jetlink":
      return
    w = min(240.0, max(80.0, rect.width - 180.0))
    h = 34.0
    x = rect.x + (rect.width - w) * 0.5
    y = rect.y + 33.0
    since = getattr(ui_state, "jetlink_detail_since", 0.0)
    draw_jetlink_detail(detail, rl.Rectangle(x, y, w, h), 10, time.monotonic() - since)
