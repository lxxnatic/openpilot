import datetime
import math
import time
from collections.abc import Callable

from cereal import log
import pyray as rl

from openpilot.selfdrive.ui.onroad.jetlink_badge import draw_jetlink_badge
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app, FontWeight, MousePos, TextAlignment
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.label import gui_label
from openpilot.system.ui.widgets.network import WifiManagerUI, WifiManager
from openpilot.system.version import RELEASE_BRANCHES

# Layout geometry tuned for comma 4 (536x240, real-device driver-seat legibility)
PAD_X = 16

TOP_BAR_Y = 8
TOP_BAR_H = 38
CLOCK_FONT_SIZE = 36
ICON_H = 35
ICON_SPACING = 12
BADGE_FONT_SIZE = 27
BADGE_HEIGHT = 38

HERO_CENTER_Y = 105
HERO_LOGO_SIZE = (420, 146)

DIVIDER_Y = 175
FOOTER_Y = 185
FOOTER_H = 44
BRANCH_FONT_SIZE = 30
BRANCH_PILL_H = 42
BRANCH_PILL_PAD_X = 11
BRANCH_PILL_MIN_W = 64
BRANCH_PILL_MAX_W = 190
FOOTER_HASH_FONT_SIZE = 26
FOOTER_HASH_MIN_FONT_SIZE = 21
IP_FONT_SIZE = 33
IP_MAX_W = 268
DOT_RADIUS = 5.5

# Home element visibility & footer display mode (finalized comma 4 studio spec)
SHOW_CLOCK = False
SHOW_EXT_BADGE = False
SHOW_EXPERIMENTAL_ICON = False
SHOW_MIC_ICON = False
SHOW_NETWORK_ICON = False
SHOW_SETTINGS_ICON = True
SHOW_HERO_GLOW = True
SHOW_HERO_LOGO = True
SHOW_DIVIDER = True
SHOW_BRANCH_PILL = True
SHOW_FOOTER_META = True
SHOW_ONLINE_DOT = True
SHOW_IP = True
FOOTER_META_MODE = "date"  # "date" | "hash" | "date_hash"

# OLED dark moonlit theme colors (Option A)
COLOR_CLOCK = rl.Color(244, 247, 252, 255)
COLOR_MUTED = rl.Color(142, 152, 168, 255)
COLOR_DIVIDER = rl.Color(38, 45, 56, 255)
COLOR_PILL_BG = rl.Color(20, 25, 34, 255)
COLOR_PILL_BORDER = rl.Color(52, 62, 78, 255)
COLOR_PILL_TEXT = rl.Color(232, 238, 248, 255)
COLOR_DATE = rl.Color(138, 148, 164, 255)
COLOR_IP_ONLINE = rl.Color(218, 224, 234, 255)
COLOR_IP_OFFLINE = rl.Color(124, 134, 148, 255)
COLOR_DOT_ONLINE = rl.Color(138, 218, 255, 255)
COLOR_DOT_OFFLINE = rl.Color(110, 118, 132, 255)
COLOR_GLOW_OUTER = rl.Color(44, 58, 86, 105)
COLOR_GLOW_INNER = rl.Color(72, 92, 130, 68)

KST = datetime.timezone(datetime.timedelta(hours=9))

NetworkType = log.DeviceState.NetworkType

NETWORK_TYPES = {
  NetworkType.none: "Offline",
  NetworkType.wifi: "WiFi",
  NetworkType.cell2G: "2G",
  NetworkType.cell3G: "3G",
  NetworkType.cell4G: "LTE",
  NetworkType.cell5G: "5G",
  NetworkType.ethernet: "Ethernet",
}


def kst_now() -> datetime.datetime:
  return datetime.datetime.now(KST)


def format_clock_12h(dt: datetime.datetime) -> str:
  hour_12 = dt.hour % 12 or 12
  return f"{hour_12}:{dt.minute:02d}"


def select_external_badge() -> tuple[str, str] | None:
  egpu = ui_state.egpu_badge
  jetlink = ui_state.jetlink_badge
  if egpu and jetlink:
    # eGPU and Jetson are normally mutually exclusive; if both ever report, prefer active/error or live device.
    if jetlink[1] in ("active", "error") and egpu[1] not in ("active", "error"):
      return jetlink
    if not getattr(ui_state, "usbgpu_active", False) and not getattr(ui_state, "usbgpu_present", False):
      return jetlink
    return egpu
  return egpu or jetlink


class NetworkIcon(Widget):
  def __init__(self, size: tuple[int, int] = (54, 44)):
    super().__init__()
    w, h = size
    self.set_rect(rl.Rectangle(0, 0, float(w), float(h)))
    self.set_enabled(False)
    self._net_type = NetworkType.none
    self._net_strength = 0

    scale = min(w / 54.0, h / 44.0)
    wifi_slash_sz = (max(1, round(50 * scale)), max(1, round(44 * scale)))
    wifi_sz = (max(1, round(50 * scale)), max(1, round(37 * scale)))
    cell_sz = (max(1, round(54 * scale)), max(1, round(36 * scale)))

    self._wifi_slash_txt = gui_app.texture("icons_mici/settings/network/wifi_strength_slash.png", *wifi_slash_sz)
    self._wifi_none_txt = gui_app.texture("icons_mici/settings/network/wifi_strength_none.png", *wifi_sz)
    self._wifi_low_txt = gui_app.texture("icons_mici/settings/network/wifi_strength_low.png", *wifi_sz)
    self._wifi_medium_txt = gui_app.texture("icons_mici/settings/network/wifi_strength_medium.png", *wifi_sz)
    self._wifi_full_txt = gui_app.texture("icons_mici/settings/network/wifi_strength_full.png", *wifi_sz)

    self._cell_none_txt = gui_app.texture("icons_mici/settings/network/cell_strength_none.png", *cell_sz)
    self._cell_low_txt = gui_app.texture("icons_mici/settings/network/cell_strength_low.png", *cell_sz)
    self._cell_medium_txt = gui_app.texture("icons_mici/settings/network/cell_strength_medium.png", *cell_sz)
    self._cell_high_txt = gui_app.texture("icons_mici/settings/network/cell_strength_high.png", *cell_sz)
    self._cell_full_txt = gui_app.texture("icons_mici/settings/network/cell_strength_full.png", *cell_sz)

  def _update_state(self):
    device_state = ui_state.sm['deviceState']
    self._net_type = device_state.networkType
    strength = device_state.networkStrength
    self._net_strength = max(0, min(5, strength.raw + 1)) if strength.raw > 0 else 0

  def _render(self, _):
    if self._net_type == NetworkType.wifi:
      # There is no 1
      draw_net_txt = {0: self._wifi_none_txt,
                      2: self._wifi_low_txt,
                      3: self._wifi_medium_txt,
                      4: self._wifi_full_txt,
                      5: self._wifi_full_txt}.get(self._net_strength, self._wifi_low_txt)
    elif self._net_type in (NetworkType.cell2G, NetworkType.cell3G, NetworkType.cell4G, NetworkType.cell5G):
      draw_net_txt = {0: self._cell_none_txt,
                      2: self._cell_low_txt,
                      3: self._cell_medium_txt,
                      4: self._cell_high_txt,
                      5: self._cell_full_txt}.get(self._net_strength, self._cell_none_txt)
    else:
      draw_net_txt = self._wifi_slash_txt

    draw_x = self._rect.x + (self._rect.width - draw_net_txt.width) / 2
    draw_y = self._rect.y + (self._rect.height - draw_net_txt.height) / 2

    if draw_net_txt == self._wifi_slash_txt:
      # Offset by difference in height between slashless and slash icons to make center align match
      draw_y -= (self._wifi_slash_txt.height - self._wifi_none_txt.height) / 2

    rl.draw_texture_ex(draw_net_txt, rl.Vector2(draw_x, draw_y), 0.0, 1.0, rl.Color(255, 255, 255, int(255 * 0.9)))


class MiciHomeLayout(Widget):
  def __init__(self):
    super().__init__()
    self._on_settings_click: Callable | None = None

    self._last_refresh = -5.0
    self._mouse_down_t: None | float = None
    self._did_long_press = False
    self._is_pressed_prev = False

    self._version_text: tuple[str, str, str, str] | None = None
    self._experimental_mode = False
    self._ip_address = "Offline"

    self.wifi_manager = WifiManager()
    self.wifi_manager_ui = WifiManagerUI(self.wifi_manager)

    self._logo_tex = gui_app.texture("img_spinner_comma.png", HERO_LOGO_SIZE[0], HERO_LOGO_SIZE[1])
    self._settings_tex = gui_app.texture("icons_mici/settings.png", ICON_H, ICON_H)
    self._experimental_tex = gui_app.texture("icons_mici/experimental_mode.png", ICON_H, ICON_H)
    self._mic_tex = gui_app.texture("icons_mici/microphone.png", max(1, round(ICON_H * 0.7)), ICON_H)
    self._network_icon = NetworkIcon((max(1, round(ICON_H * 54 / 44)), ICON_H))
    self._glow_tex: rl.Texture | None = None

  def _get_glow_texture(self) -> rl.Texture:
    if self._glow_tex is None:
      img = rl.gen_image_gradient_radial(128, 128, 0.0, rl.WHITE, rl.Color(255, 255, 255, 0))
      self._glow_tex = rl.load_texture_from_image(img)
      rl.unload_image(img)
    return self._glow_tex

  def _draw_glow(self, cx: float, cy: float, width: float, height: float, color: rl.Color) -> None:
    tex = self._get_glow_texture()
    rl.draw_texture_pro(
      tex,
      rl.Rectangle(0, 0, tex.width, tex.height),
      rl.Rectangle(cx - width / 2.0, cy - height / 2.0, width, height),
      rl.Vector2(0, 0),
      0.0,
      color,
    )

  def show_event(self):
    super().show_event()
    self._version_text = self._get_version_text()
    ip = self.wifi_manager_ui.ip_address
    self._ip_address = ip if ip else "Offline"
    self._update_params()

  def _update_params(self):
    self._experimental_mode = ui_state.params.get_bool("ExperimentalMode")

  def _update_state(self):
    self.wifi_manager_ui._update_state()

    if self.is_pressed and not self._is_pressed_prev:
      self._mouse_down_t = time.monotonic()
    elif not self.is_pressed and self._is_pressed_prev:
      self._mouse_down_t = None
      self._did_long_press = False
    self._is_pressed_prev = self.is_pressed

    if self._mouse_down_t is not None:
      if time.monotonic() - self._mouse_down_t > 0.5:
        # long gating for experimental mode - only allow toggle if longitudinal control is available
        if ui_state.has_longitudinal_control:
          self._experimental_mode = not self._experimental_mode
          ui_state.params.put("ExperimentalMode", self._experimental_mode)
        self._mouse_down_t = None
        self._did_long_press = True

    if rl.get_time() - self._last_refresh > 5.0:
      # Update version text
      self._version_text = self._get_version_text()
      ip = self.wifi_manager_ui.ip_address
      self._ip_address = ip if ip else "Offline"
      self._last_refresh = rl.get_time()
      self._update_params()

  def set_callbacks(self, on_settings: Callable | None = None):
    self._on_settings_click = on_settings

  def _handle_mouse_release(self, mouse_pos: MousePos):
    if not self._did_long_press:
      if self._on_settings_click:
        self._on_settings_click()
    self._did_long_press = False

  def _get_version_text(self) -> tuple[str, str, str, str] | None:
    version = ui_state.params.get("Version")
    branch = ui_state.params.get("GitBranch")
    commit = ui_state.params.get("GitCommit")

    if not all((version, branch, commit)):
      return None

    commit_date_raw = ui_state.params.get("GitCommitDate")
    try:
      unix_ts = int(commit_date_raw.strip("'").split()[0])
      date_str = datetime.datetime.fromtimestamp(unix_ts).strftime("%Y/%m/%d")
    except (ValueError, IndexError, TypeError, AttributeError):
      date_str = ""

    return version, branch, commit[:7], date_str

  def _render_hero(self, rect: rl.Rectangle) -> None:
    cx = rect.x + rect.width / 2.0
    hero_cy = rect.y + HERO_CENTER_Y

    if SHOW_HERO_GLOW:
      self._draw_glow(cx, hero_cy, 460.0, 166.0, COLOR_GLOW_OUTER)
      self._draw_glow(cx - 115.0, hero_cy, 198.0, 148.0, COLOR_GLOW_INNER)

    if SHOW_HERO_LOGO:
      logo_x = rect.x + (rect.width - self._logo_tex.width) / 2.0
      logo_y = hero_cy - self._logo_tex.height / 2.0
      rl.draw_texture_ex(self._logo_tex, rl.Vector2(logo_x, logo_y), 0.0, 1.0, rl.WHITE)

  def _render_top_bar(self, rect: rl.Rectangle) -> None:
    bar_y = rect.y + TOP_BAR_Y
    bar_h = TOP_BAR_H
    bar_cy = bar_y + bar_h / 2.0

    # Left: 12-hour KST clock (large, clean driver-seat readability)
    left_end = rect.x + PAD_X
    if SHOW_CLOCK:
      clock_str = format_clock_12h(kst_now())
      clock_font = gui_app.font(FontWeight.SEMI_BOLD)
      clock_w = math.ceil(measure_text_cached(clock_font, clock_str, CLOCK_FONT_SIZE).x)
      clock_x = rect.x + PAD_X
      gui_label(
        rl.Rectangle(clock_x, bar_y, clock_w + 2, bar_h),
        clock_str,
        CLOCK_FONT_SIZE,
        COLOR_CLOCK,
        FontWeight.SEMI_BOLD,
        alignment=TextAlignment.LEFT,
        elide_right=False,
      )
      left_end = clock_x + clock_w

    # Right: Status icons (drawn right-to-left)
    cursor_x = rect.x + rect.width - PAD_X

    if SHOW_SETTINGS_ICON:
      settings_x = cursor_x - self._settings_tex.width
      settings_y = bar_cy - self._settings_tex.height / 2.0
      settings_alpha = 255 if self.is_pressed else int(255 * 0.88)
      rl.draw_texture_ex(self._settings_tex, rl.Vector2(settings_x, settings_y), 0.0, 1.0,
                         rl.Color(255, 255, 255, settings_alpha))
      cursor_x = settings_x - ICON_SPACING

    if SHOW_NETWORK_ICON:
      net_w = self._network_icon.rect.width
      net_h = self._network_icon.rect.height
      self._network_icon.render(rl.Rectangle(cursor_x - net_w, bar_cy - net_h / 2.0, net_w, net_h))
      cursor_x = cursor_x - net_w - ICON_SPACING

    if SHOW_EXPERIMENTAL_ICON and self._experimental_mode:
      exp_x = cursor_x - self._experimental_tex.width
      exp_y = bar_cy - self._experimental_tex.height / 2.0
      rl.draw_texture_ex(self._experimental_tex, rl.Vector2(exp_x, exp_y), 0.0, 1.0,
                         rl.Color(255, 255, 255, int(255 * 0.95)))
      cursor_x = exp_x - ICON_SPACING

    if SHOW_MIC_ICON and ui_state.recording_audio:
      mic_x = cursor_x - self._mic_tex.width
      mic_y = bar_cy - self._mic_tex.height / 2.0
      rl.draw_texture_ex(self._mic_tex, rl.Vector2(mic_x, mic_y), 0.0, 1.0,
                         rl.Color(255, 255, 255, int(255 * 0.95)))
      cursor_x = mic_x - ICON_SPACING

    icons_left = cursor_x + ICON_SPACING

    # Center: Single external accelerator badge (eGPU or Jetson)
    if SHOW_EXT_BADGE:
      ext_badge = select_external_badge()
      badge_min_x = left_end + 10
      badge_max_x = icons_left - 10
      avail_w = badge_max_x - badge_min_x
      badge_y = bar_cy - BADGE_HEIGHT / 2.0

      if ext_badge and avail_w > 0:
        text = ext_badge[0]
        if text:
          is_ascii = text.isascii()
          weight = FontWeight.SEMI_BOLD if is_ascii else FontWeight.DISPLAY
          font_size = BADGE_FONT_SIZE if is_ascii else min(BADGE_FONT_SIZE, 30)
          pad_x = 10 if font_size <= 22 else 18
          natural_w = math.ceil(measure_text_cached(gui_app.font(weight), text, font_size).x) + 2 * pad_x + 1
          pill_w = min(avail_w, natural_w)
          screen_cx = rect.x + rect.width / 2.0
          pill_x = max(badge_min_x, min(screen_cx - pill_w / 2.0, badge_max_x - pill_w))
          draw_jetlink_badge(
            ext_badge,
            rl.Rectangle(pill_x, badge_y, pill_w, BADGE_HEIGHT),
            BADGE_FONT_SIZE,
          )

  def _render_footer(self, rect: rl.Rectangle) -> None:
    if SHOW_DIVIDER:
      divider_y = rect.y + DIVIDER_Y
      rl.draw_line_ex(
        rl.Vector2(rect.x + PAD_X, divider_y),
        rl.Vector2(rect.x + rect.width - PAD_X, divider_y),
        1.0,
        COLOR_DIVIDER,
      )

    footer_y = rect.y + FOOTER_Y
    footer_h = FOOTER_H
    footer_cy = footer_y + footer_h / 2.0

    # Right: Online/Offline dot and IP address
    is_online = bool(self._ip_address and self._ip_address != "Offline")
    dot_color = COLOR_DOT_ONLINE if is_online else COLOR_DOT_OFFLINE
    ip_color = COLOR_IP_ONLINE if is_online else COLOR_IP_OFFLINE
    right_limit = rect.x + rect.width - PAD_X

    if SHOW_IP:
      ip_font = gui_app.font(FontWeight.SEMI_BOLD)
      ip_w = min(math.ceil(measure_text_cached(ip_font, self._ip_address, IP_FONT_SIZE).x) + 2, IP_MAX_W)
      ip_x = rect.x + rect.width - PAD_X - ip_w
      gui_label(
        rl.Rectangle(ip_x, footer_y, ip_w, footer_h),
        self._ip_address,
        IP_FONT_SIZE,
        ip_color,
        FontWeight.SEMI_BOLD,
        alignment=TextAlignment.RIGHT,
        elide_right=True,
      )
      right_limit = ip_x - 8

    if SHOW_ONLINE_DOT:
      dot_cx = right_limit - DOT_RADIUS
      rl.draw_circle_v(rl.Vector2(dot_cx, footer_cy), DOT_RADIUS, dot_color)
      right_limit = dot_cx - DOT_RADIUS - 10

    # Left: Branch pill + compact commit date/hash (auto-fits without crowding long IPs)
    if self._version_text is not None:
      release_branch = self._version_text[1] in RELEASE_BRANCHES
      branch_name = "release" if release_branch else self._version_text[1]
      commit_short = self._version_text[2]
      date_str = self._version_text[3]
      date_short = date_str[5:] if len(date_str) >= 10 else date_str
      if FOOTER_META_MODE == "date":
        meta_text = date_short or commit_short
      elif FOOTER_META_MODE == "date_hash":
        meta_text = f"{date_short} {commit_short}".strip()
      else:
        meta_text = date_short if release_branch else commit_short

      left_cursor = rect.x + PAD_X
      if SHOW_BRANCH_PILL:
        pill_x = left_cursor
        pill_y = footer_cy - BRANCH_PILL_H / 2.0
        branch_font = gui_app.font(FontWeight.SEMI_BOLD)
        branch_w = math.ceil(measure_text_cached(branch_font, branch_name, BRANCH_FONT_SIZE).x) + 2
        max_pill_w = min(BRANCH_PILL_MAX_W, max(BRANCH_PILL_MIN_W, right_limit - pill_x))
        pill_w = min(max_pill_w, max(BRANCH_PILL_MIN_W, branch_w + 2 * BRANCH_PILL_PAD_X))
        pill_rect = rl.Rectangle(pill_x, pill_y, pill_w, BRANCH_PILL_H)

        rl.draw_rectangle_rounded(pill_rect, 0.42, 8, COLOR_PILL_BG)
        rl.draw_rectangle_rounded_lines_ex(pill_rect, 0.42, 8, 1.5, COLOR_PILL_BORDER)
        gui_label(
          rl.Rectangle(pill_rect.x + BRANCH_PILL_PAD_X, pill_rect.y,
                       pill_rect.width - 2 * BRANCH_PILL_PAD_X, pill_rect.height),
          branch_name,
          BRANCH_FONT_SIZE,
          COLOR_PILL_TEXT,
          FontWeight.SEMI_BOLD,
          alignment=TextAlignment.CENTER,
          elide_right=True,
        )
        left_cursor = pill_rect.x + pill_rect.width + 10

      meta_x = left_cursor
      meta_avail_w = right_limit - meta_x
      if SHOW_FOOTER_META and meta_text and meta_avail_w > 0:
        meta_font = gui_app.font(FontWeight.MEDIUM)
        chosen_size = None
        for candidate_size in (FOOTER_HASH_FONT_SIZE, FOOTER_HASH_MIN_FONT_SIZE):
          if math.ceil(measure_text_cached(meta_font, meta_text, candidate_size).x) + 1 <= meta_avail_w:
            chosen_size = candidate_size
            break
        if chosen_size is not None:
          gui_label(
            rl.Rectangle(meta_x, footer_y, meta_avail_w, footer_h),
            meta_text,
            chosen_size,
            COLOR_DATE,
            FontWeight.MEDIUM,
            alignment=TextAlignment.LEFT,
            elide_right=False,
          )

  def _render(self, _):
    rect = self._rect
    self._render_hero(rect)
    self._render_top_bar(rect)
    self._render_footer(rect)
