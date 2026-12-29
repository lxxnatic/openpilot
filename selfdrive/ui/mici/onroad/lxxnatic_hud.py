"""LXXNATIC comma 4 (536x240) onroad HUD (NewUi 0 and 1).

Selected via NewUi (no reboot required):
- 0: Standard high-legibility layout (70px speed, 50px set speed/clock, bottom-right 70px wheel, bottom-center VTURN, bottom-left HOLD)
- 1: Big-font high-legibility layout (90px speed, 50px set speed, 45px clock, bottom-left 70px wheel, bottom-center HOLD, bottom-right VTURN)

Display-only presentation layer calibrated for the physical ~52mm comma 4 OLED:
Asta Sans typography with crisp outline + drop shadow and subtle radial dark scrims for
bright daylight readability, monochrome white + sky-blue (#8ADAFF) + warning yellow (#FCFF4D)
palette, single top-center mutually-exclusive eGPU/jetSON badge, right-edge vertical
confidence bar, bottom-center torque bar, and standalone steering wheel.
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
EXT_CODEPOINTS = tuple(range(0x20, 0x7F)) + (0x00B0, 0x00B7) + tuple(ord(c) for c in "좌우차선변경대기사각지대주의")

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
  speed_x=72.0, speed_y=45.0, speed_size=90.0, speed_left_margin=14.0, unit_size=0.0, unit_y_off=0.0,
  gear_x=142.0, gear_y=36.0, gear_size=40.0, gear_min_gap=10.0,
  set_speed_x=56.0, set_speed_y=112.0, set_speed_size=50.0, set_left_margin=16.0,
  gap_x=56.0, gap_y=143.0, gap_scale=2.0,
  mode_inline_nav=False, mode_x=136.0, mode_y=108.0, mode_size=25.0, nav_x=136.0, nav_y=136.0, nav_size=24.0,
  hold_centered=True, hold_x=0.0, hold_y=194.0, hold_size=35.0,
  clock_right_off=74.0, clock_y=28.0, clock_size=45.0, clock_right_margin=18.0,
  debug_right_off=70.0, debug_y=78.0, debug_size=22.0, debug_right_margin=18.0,
  ext_max_bw_pad=220.0, egpu_size=25.0, egpu_h=37.0, egpu_y=23.0,
  conf_w=6.5, conf_h=82.0, conf_y=144.0,
  tbar_w=180.0, tbar_h=8.0,
  vturn_centered=False, vturn_right_off=86.0, vturn_y=204.0, vturn_size=20.0, vturn_pill_h=30.0,
  wheel_from_right=False, wheel_x_off=56.0, wheel_y_off=46.0, wheel_size=70.0, ex_side=1, ex_h=36.0,
  scrim_alpha=0.58, stroke_width=1.0,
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
    self._lc_dir: str | None = None
    self._lc_dir_at: float = -1e9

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
    self._draw_scrim_ellipse(rect.x + 92.0, rect.y + 118.0, 156.0, 146.0, alpha)
    self._draw_scrim_ellipse(rect.x + rect.width - 82.0, rect.y + 56.0, 114.0, 78.0, alpha * 0.88)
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
    self._draw_lane_change(rect, hud, lay)
    self._draw_speed_and_gear(rect, hud, lay)
    set_cx, set_w = self._draw_set_speed(rect, hud, lay)
    self._draw_gap_bars(rect, hud, lay, set_cx)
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

  def _resolve_lane_change(self, now: float) -> tuple[str, str | None, bool, bool]:
    sm = ui_state.sm
    left_blinker = False
    right_blinker = False
    left_bsm = False
    right_bsm = False
    if _is_fresh(sm, "carState"):
      cs = sm["carState"]
      left_blinker = bool(getattr(cs, "leftBlinker", False))
      right_blinker = bool(getattr(cs, "rightBlinker", False))
      left_bsm = bool(getattr(cs, "leftBlindspot", False))
      right_bsm = bool(getattr(cs, "rightBlindspot", False))

    lc_state = ""
    lc_dir: str | None = None
    if _is_fresh(sm, "modelV2"):
      try:
        meta = getattr(sm["modelV2"], "meta", None)
        s_name, s_raw = self._enum_name_and_int(getattr(meta, "laneChangeState", None))
        d_name, d_raw = self._enum_name_and_int(getattr(meta, "laneChangeDirection", None))
        if s_name == "prelanechange" or s_raw == 1:
          lc_state = "pre"
        elif s_name in ("lanechangestarting", "lanechangefinishing") or s_raw in (2, 3):
          lc_state = "changing"
        if "left" in d_name or d_raw == 1:
          lc_dir = "left"
        elif "right" in d_name or d_raw == 2:
          lc_dir = "right"
      except Exception:
        pass

    ev_names: set[str] = set()
    try:
      if _is_fresh(sm, "onroadEvents"):
        for ev in sm["onroadEvents"]:
          ev_names.add(self._enum_name_and_int(getattr(ev, "name", None))[0])
    except Exception:
      pass

    blocked_ev = "lanechangeblocked" in ev_names
    pre_left_ev = "prelanechangeleft" in ev_names
    pre_right_ev = "prelanechangeright" in ev_names
    changing_ev = "lanechange" in ev_names

    blinker_dir: str | None = None
    if left_blinker and not right_blinker:
      blinker_dir = "left"
    elif right_blinker and not left_blinker:
      blinker_dir = "right"

    active_dir = lc_dir
    if active_dir is None:
      if pre_left_ev and not pre_right_ev:
        active_dir = "left"
      elif pre_right_ev and not pre_left_ev:
        active_dir = "right"
      elif (changing_ev or blocked_ev or lc_state in ("pre", "changing")) and blinker_dir is not None:
        active_dir = blinker_dir

    if active_dir is not None:
      self._lc_dir = active_dir
      self._lc_dir_at = now
    elif (changing_ev or blocked_ev or lc_state in ("pre", "changing")) and self._lc_dir is not None and now - self._lc_dir_at <= 0.35:
      active_dir = self._lc_dir
    elif now - self._lc_dir_at > 0.35:
      self._lc_dir = None

    target_dir = active_dir or blinker_dir
    is_changing = lc_state == "changing" or changing_ev
    is_waiting = lc_state == "pre" or pre_left_ev or pre_right_ev
    bsm_conflict = (target_dir == "left" and left_bsm) or (target_dir == "right" and right_bsm)

    if blocked_ev or (bsm_conflict and (is_changing or is_waiting or blinker_dir is not None)):
      return "blocked", target_dir, left_bsm, right_bsm
    if is_changing and target_dir is not None:
      return "changing", target_dir, left_bsm, right_bsm
    if is_waiting and target_dir is not None:
      return "waiting", target_dir, left_bsm, right_bsm
    if blinker_dir is not None:
      return "blinker", blinker_dir, left_bsm, right_bsm
    return "none", None, left_bsm, right_bsm

  def _draw_lc_chevrons(self, cx: float, cy: float, direction: str, color: rl.Color, now: float) -> None:
    sign = -1.0 if direction == "left" else 1.0
    phase = (now * 2.2) % 1.0
    half_h = 6.2
    tip_dx = 4.6
    spacing = 7.2
    for i in range(3):
      dist = abs(((phase - i * 0.24) % 1.0) - 0.38)
      wave = max(0.0, min(1.0, 1.0 - dist / 0.38))
      alpha = _clamp_byte(color.a * (0.28 + 0.72 * wave))
      col = rl.Color(color.r, color.g, color.b, alpha)
      x_tip = cx + sign * ((i - 1) * spacing + tip_dx * 0.5)
      x_tail = x_tip - sign * tip_dx
      rl.draw_line_ex(rl.Vector2(x_tail, cy - half_h), rl.Vector2(x_tip, cy), 2.4, col)
      rl.draw_line_ex(rl.Vector2(x_tip, cy), rl.Vector2(x_tail, cy + half_h), 2.4, col)

  def _draw_lane_change(self, rect: rl.Rectangle, hud, lay: LxxnaticLayoutSpec) -> None:
    now = time.monotonic()
    mode, direction, left_bsm, right_bsm = self._resolve_lane_change(now)
    pulse = 0.5 + 0.5 * math.sin(now * 2.0 * math.pi * 1.6)

    # Side-edge glow inside vertical borders (blindspot / active lane change)
    gw = 18
    gy = int(round(rect.y + 32))
    gh = max(1, int(round(rect.height - 64)))
    for side, bsm in (("left", left_bsm), ("right", right_bsm)):
      if mode == "blocked" and direction == side:
        edge_col = rl.Color(COLOR_ERROR.r, COLOR_ERROR.g, COLOR_ERROR.b, _clamp_byte(130 + 105 * pulse))
      elif mode == "changing" and direction == side:
        edge_col = rl.Color(COLOR_ACCENT.r, COLOR_ACCENT.g, COLOR_ACCENT.b, _clamp_byte(75 + 55 * pulse))
      elif bsm:
        edge_col = rl.Color(255, 152, 0, 120)
      else:
        continue
      clear_col = rl.Color(edge_col.r, edge_col.g, edge_col.b, 0)
      if side == "left":
        rl.draw_rectangle_gradient_h(int(round(rect.x)), gy, gw, gh, edge_col, clear_col)
      else:
        rl.draw_rectangle_gradient_h(int(round(rect.x + rect.width - gw)), gy, gw, gh, clear_col, edge_col)

    if mode == "none" or direction not in ("left", "right"):
      return

    # Top-side directional bar clear of rounded bezel corners
    bar_w = 152
    bar_h = 5
    y = int(round(rect.y + 6))
    x0 = int(round(rect.x + 34)) if direction == "left" else int(round(rect.x + rect.width - 34 - bar_w))
    if mode == "blocked":
      base_col = COLOR_ERROR
      bar_alpha = _clamp_byte(140 + 115 * pulse)
    elif mode == "changing":
      base_col = COLOR_ACCENT
      bar_alpha = _clamp_byte(185 + 65 * pulse)
    elif mode == "waiting":
      base_col = COLOR_WARN
      bar_alpha = _clamp_byte(135 + 110 * pulse)
    else:
      base_col = COLOR_TEXT
      bar_alpha = 245

    bright = rl.Color(base_col.r, base_col.g, base_col.b, bar_alpha)
    glow = rl.Color(base_col.r, base_col.g, base_col.b, _clamp_byte(bar_alpha * 0.30))
    clear = rl.Color(base_col.r, base_col.g, base_col.b, 0)
    if direction == "left":
      rl.draw_rectangle_gradient_h(x0, y, bar_w, bar_h, bright, clear)
      rl.draw_rectangle_gradient_h(x0, y + bar_h, bar_w, 3, glow, clear)
      if mode == "changing":
        sweep = int(round((1.0 - ((now * 1.4) % 1.0)) * (bar_w - 42)))
        rl.draw_rectangle_gradient_h(x0 + sweep, y, 42, bar_h, rl.Color(255, 255, 255, 220), clear)
    else:
      rl.draw_rectangle_gradient_h(x0, y, bar_w, bar_h, clear, bright)
      rl.draw_rectangle_gradient_h(x0, y + bar_h, bar_w, 3, clear, glow)
      if mode == "changing":
        sweep = int(round(((now * 1.4) % 1.0) * (bar_w - 42)))
        rl.draw_rectangle_gradient_h(x0 + sweep, y, 42, bar_h, clear, rl.Color(255, 255, 255, 220))

    # Upper-center notification pill (clear of eGPU, Gear, Debug, and Mode)
    if mode not in ("changing", "waiting", "blocked") or not getattr(hud, "_can_draw_top_icons", True):
      return
    if mode == "changing":
      label, accent = "차선변경", COLOR_ACCENT
    elif mode == "waiting":
      label, accent = "차선변경 대기", COLOR_WARN
    else:
      label, accent = "사각지대 주의", COLOR_ERROR

    font_sz = 20.0
    tw, _ = self._fonts.measure(label, font_sz, "semibold", 0.02)
    chev_w = 24.0
    gap = 9.0
    pad_x = 13.0
    bw = pad_x * 2.0 + chev_w + gap + tw
    bh = 36.0
    cx = rect.x + rect.width * 0.5
    cy = rect.y + 70.0
    pill = rl.Rectangle(cx - bw * 0.5, cy - bh * 0.5, bw, bh)
    roundness = min(1.0, 16.0 / bh)
    border_alpha = _clamp_byte((160 + 85 * pulse) if mode == "blocked" else 235)
    rl.draw_rectangle_rounded(pill, roundness, 10, rl.Color(0, 0, 0, 214))
    rl.draw_rectangle_rounded_lines_ex(pill, roundness, 10, 1.8, rl.Color(accent.r, accent.g, accent.b, border_alpha))

    inner_x = pill.x + pad_x
    if direction == "left":
      chev_cx = inner_x + chev_w * 0.5
      text_cx = inner_x + chev_w + gap + tw * 0.5
    else:
      text_cx = inner_x + tw * 0.5
      chev_cx = inner_x + tw + gap + chev_w * 0.5
    self._draw_lc_chevrons(chev_cx, cy, direction, accent, now)
    self._fonts.draw_centered(label, text_cx, cy + 0.3, font_sz, COLOR_TEXT, "semibold", 0.02, shadow=False)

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
    sub_stroke = max(0.0, lay.stroke_width * 0.85)

    if lay.mode_inline_nav:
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
    else:
      mw = self._fonts.measure(entry[0], lay.mode_size, "semibold", 0.04)[0] if entry is not None else 0.0
      nw = self._fonts.measure("NAV", lay.nav_size, "semibold", 0.04)[0] if show_nav else 0.0
      col_left = max(rect.x + 112.0, set_right + 12.0)
      col_w = max(mw, nw)
      col_cx = max(rect.x + lay.mode_x, col_left + col_w * 0.5)
      if entry is not None:
        mode_text, mode_color = entry
        self._fonts.draw_centered(mode_text, col_cx, rect.y + lay.mode_y, lay.mode_size, mode_color, "semibold", 0.04, stroke=sub_stroke)
      if show_nav:
        self._fonts.draw_centered("NAV", col_cx, rect.y + lay.nav_y, lay.nav_size, COLOR_ACCENT, "semibold", 0.04, stroke=sub_stroke)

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
    sub_stroke = max(0.0, lay.stroke_width * 0.8)
    self._fonts.draw_centered(cpu_txt, dbg_cx, cy - gap * 0.5, lay.debug_size, COLOR_MUTED, "medium", 0.02, stroke=sub_stroke)
    self._fonts.draw_centered(sr_txt, dbg_cx, cy + gap * 0.5, lay.debug_size, COLOR_MUTED, "medium", 0.02, stroke=sub_stroke)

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
    x0 = rect.x + rect.width - 11.0 - bw * 0.5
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
      cx = min(rect.x + rect.width - lay.vturn_right_off, rect.x + rect.width - 20.0 - bw * 0.5)
    cy = rect.y + lay.vturn_y
    pill = rl.Rectangle(cx - bw * 0.5, cy - bh * 0.5, bw, bh)
    roundness = min(1.0, 14.0 / bh)
    rl.draw_rectangle_rounded(pill, roundness, 8, rl.Color(0, 0, 0, 178))
    rl.draw_rectangle_rounded_lines_ex(pill, roundness, 8, 1.6, rl.Color(accent.r, accent.g, accent.b, 240))
    self._fonts.draw_centered(txt, cx, cy + 0.3, font_sz, accent, "semibold", 0.03, shadow=False)

  def _draw_torque_bar(self, rect: rl.Rectangle, hud, lay: LxxnaticLayoutSpec) -> None:
    cx = rect.x + rect.width * 0.5
    cy = rect.y + 224.0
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
    font_sz = lay.egpu_size
    pad_x = 12.0
    max_bw = max(90.0, rect.width - lay.ext_max_bw_pad)
    shown_text = self._fonts.elide(text, max_bw - pad_x * 2.0, font_sz, "semibold", 0.03)
    tw, _ = self._fonts.measure(shown_text, font_sz, "semibold", 0.03)
    bw = min(max_bw, tw + pad_x * 2.0)
    bh = lay.egpu_h
    cx = rect.x + rect.width * 0.5
    cy = rect.y + lay.egpu_y
    badge_rect = rl.Rectangle(cx - bw * 0.5, cy - bh * 0.5, bw, bh)
    rl.draw_rectangle_rounded(badge_rect, 1.0, 10, rl.Color(0, 0, 0, 202))
    rl.draw_rectangle_rounded_lines_ex(badge_rect, 1.0, 10, 1.8, border_col)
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
    lay = self._layout()
    w = min(240.0, max(80.0, rect.width - 180.0))
    h = 34.0
    x = rect.x + (rect.width - w) * 0.5
    y = rect.y + lay.egpu_y + lay.egpu_h * 0.5 + 4.0
    since = getattr(ui_state, "jetlink_detail_since", 0.0)
    draw_jetlink_detail(detail, rl.Rectangle(x, y, w, h), 10, time.monotonic() - since)
