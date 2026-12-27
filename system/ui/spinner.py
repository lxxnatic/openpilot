#!/usr/bin/env python3
from io import BytesIO
from pathlib import Path
import pyray as rl
import select
import sys

from openpilot.common.network_info import start_ip_monitor, label_with_port
from openpilot.system.ui.lib.application import ASSETS_DIR, FONT_SCALE, FontWeight, gui_app
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.text import wrap_text
from openpilot.system.ui.widgets import Widget

# Constants
if gui_app.big_ui():
  PROGRESS_BAR_WIDTH = 1000
  PROGRESS_BAR_HEIGHT = 20
  TEXTURE_SIZE = 360
  WRAPPED_SPACING = 50
  CENTERED_SPACING = 150
  MARGIN_H = 100
  FONT_SIZE = 96
  LINE_HEIGHT = 104
  IP_FONT_SIZE = 72
  IP_TOP_MARGIN = 36
  STATUS_FONT_SIZE = 48
  STATUS_LINE_MARGIN = 14
else:
  PROGRESS_BAR_WIDTH = 268
  PROGRESS_BAR_HEIGHT = 10
  TEXTURE_SIZE = 140
  WRAPPED_SPACING = 10
  CENTERED_SPACING = 20
  MARGIN_H = 20
  FONT_SIZE = 28
  LINE_HEIGHT = 32
  IP_FONT_SIZE = 36
  IP_TOP_MARGIN = 12
  STATUS_FONT_SIZE = 28
  STATUS_LINE_MARGIN = 4
RECOVERY_PORT = 6999
DARKGRAY = (55, 55, 55, 255)


def clamp(value, min_value, max_value):
  return max(min(value, max_value), min_value)


def fit_single_line(text: str, font: rl.Font, font_size: float, max_width: float) -> str:
  text = " ".join(text.split())
  if not text:
    return ""
  if rl.measure_text_ex(font, text, font_size, 0.0).x <= max_width:
    return text

  suffix = "..."
  lo, hi = 0, len(text)
  while lo < hi:
    mid = (lo + hi + 1) // 2
    candidate = text[:mid].rstrip() + suffix
    if rl.measure_text_ex(font, candidate, font_size, 0.0).x <= max_width:
      lo = mid
    else:
      hi = mid - 1
  return text[:lo].rstrip() + suffix


def _load_boot_animation(asset_path: str, max_width: int, target_height: int) -> tuple[list[tuple[rl.Texture, float]], int, int]:
  path = Path(ASSETS_DIR) / asset_path
  if not path.is_file():
    return [], 0, 0

  frames: list[tuple[rl.Texture, float]] = []
  try:
    from PIL import Image

    with Image.open(path) as im:
      src_w, src_h = im.size
      if src_w <= 0 or src_h <= 0:
        return [], 0, 0

      draw_h = max(1, target_height)
      draw_w = max(1, round(draw_h * src_w / src_h))
      if draw_w > max_width:
        draw_w = max(1, max_width)
        draw_h = max(1, round(draw_w * src_h / src_w))

      scale = float(getattr(gui_app, "_scale", 1.0))
      upload_w = min(max(1, round(draw_w * scale)), src_w)
      upload_h = min(max(1, round(draw_h * scale)), src_h)

      n_frames = max(1, int(getattr(im, "n_frames", 1)))
      for idx in range(n_frames):
        im.seek(idx)
        duration_s = max(float(im.info.get("duration", 100)) / 1000.0, 0.02)
        rgba = im.convert("RGBA")
        if rgba.size != (upload_w, upload_h):
          rgba = rgba.resize((upload_w, upload_h), Image.Resampling.LANCZOS)
        buf = BytesIO()
        rgba.save(buf, format="PNG", compress_level=1)
        png_bytes = buf.getvalue()
        rl_img = rl.load_image_from_memory(".png", png_bytes, len(png_bytes))
        if rl_img.width <= 0 or rl_img.height <= 0:
          if getattr(rl_img, "data", None):
            rl.unload_image(rl_img)
          continue
        try:
          tex = gui_app._load_texture_from_image(rl_img)
        except Exception:
          if getattr(rl_img, "data", None):
            rl.unload_image(rl_img)
          raise
        frames.append((tex, duration_s))

    if not frames:
      return [], 0, 0
    return frames, draw_w, draw_h
  except Exception as exc:
    print(f"[spinner] failed to load {asset_path}: {exc}", file=sys.stderr)
    if rl.is_window_ready():
      for tex, _ in frames:
        rl.unload_texture(tex)
    return [], 0, 0


class Spinner(Widget):
  def __init__(self):
    super().__init__()
    self._anim_frames, self._anim_width, self._anim_height = _load_boot_animation(
      "boot_anim.gif", gui_app.width, gui_app.height
    )
    self._anim_index = 0
    self._anim_elapsed = 0.0
    if not self._anim_frames:
      self._comma_texture: rl.Texture | None = gui_app.texture("img_spinner_comma.png", TEXTURE_SIZE, TEXTURE_SIZE)
      self._anim_width = self._comma_texture.width
      self._anim_height = self._comma_texture.height
    else:
      self._comma_texture = None
    self._progress: int | None = None
    self._status_line = ""
    self._wrapped_lines: list[str] = []
    start_ip_monitor()

  def close(self) -> None:
    if self._anim_frames and rl.is_window_ready():
      for tex, _ in self._anim_frames:
        rl.unload_texture(tex)
    self._anim_frames = []

  def set_text(self, text: str) -> None:
    text = text.strip()
    if text.isdigit():
      self._progress = clamp(int(text), 0, 100)
      self._wrapped_lines = []
    else:
      self._status_line = text
      if self._progress is None:
        self._wrapped_lines = wrap_text(text, FONT_SIZE, gui_app.width - MARGIN_H)

  def _render(self, rect: rl.Rectangle):
    anim_w = self._anim_width or TEXTURE_SIZE
    anim_h = self._anim_height or TEXTURE_SIZE
    layout_h = TEXTURE_SIZE if self._anim_frames else anim_h
    if self._wrapped_lines:
      # Anchor layout to TEXTURE_SIZE so full-height boot animation keeps text and progress bar onscreen
      spacing = WRAPPED_SPACING
      total_height = layout_h + spacing + len(self._wrapped_lines) * LINE_HEIGHT
      center_y = (rect.height - total_height) / 2.0 + layout_h / 2.0
    else:
      # Center boot animation vertically
      spacing = CENTERED_SPACING
      center_y = rect.height / 2.0
    y_pos = center_y + layout_h / 2.0 + spacing

    center = rl.Vector2(rect.width / 2.0, center_y)
    anim_center_y = rect.height / 2.0 if self._anim_frames else center_y

    if self._anim_frames:
      delta_time = min(max(rl.get_frame_time(), 0.0), 0.25)
      self._anim_elapsed += delta_time
      while self._anim_elapsed >= self._anim_frames[self._anim_index][1]:
        self._anim_elapsed -= self._anim_frames[self._anim_index][1]
        self._anim_index = (self._anim_index + 1) % len(self._anim_frames)
      tex = self._anim_frames[self._anim_index][0]
    else:
      tex = self._comma_texture

    # Draw boot animation first so its outer glow stays behind the recovery IP and progress bar
    if tex is not None:
      rl.draw_texture_pro(
        tex,
        rl.Rectangle(0, 0, tex.width, tex.height),
        rl.Rectangle(center.x - anim_w / 2.0, anim_center_y - anim_h / 2.0, anim_w, anim_h),
        rl.Vector2(0, 0),
        0.0,
        rl.WHITE,
      )

    # Recovery IP label at top-center.
    ip_label = label_with_port(RECOVERY_PORT)
    ip_font = gui_app.font(FontWeight.PRETENDARD)
    ip_scaled_size = IP_FONT_SIZE * FONT_SCALE
    ip_size = rl.measure_text_ex(ip_font, ip_label, ip_scaled_size, 0.0)
    ip_x = rect.x + rect.width / 2.0 - ip_size.x / 2.0
    draw_text_ex = getattr(rl, "_orig_draw_text_ex", rl.draw_text_ex)
    draw_text_ex(ip_font, ip_label, rl.Vector2(round(ip_x), rect.y + IP_TOP_MARGIN),
                 ip_scaled_size, 0.0, rl.Color(230, 230, 230, 235))

    # Display the progress bar or text based on user input
    if self._progress is not None:
      bar = rl.Rectangle(center.x - PROGRESS_BAR_WIDTH / 2.0, y_pos, PROGRESS_BAR_WIDTH, PROGRESS_BAR_HEIGHT)
      rl.draw_rectangle_rounded(bar, 1, 10, DARKGRAY)

      bar.width *= self._progress / 100.0
      rl.draw_rectangle_rounded(bar, 1, 10, rl.WHITE)

      if self._status_line:
        status_font = gui_app.font(FontWeight.PRETENDARD)
        status_scaled_size = STATUS_FONT_SIZE * FONT_SCALE
        status_line = fit_single_line(self._status_line, status_font, status_scaled_size, gui_app.width - MARGIN_H)
        status_size = rl.measure_text_ex(status_font, status_line, status_scaled_size, 0.0)
        status_y = y_pos - STATUS_LINE_MARGIN - status_size.y
        draw_text_ex = getattr(rl, "_orig_draw_text_ex", rl.draw_text_ex)
        draw_text_ex(status_font, status_line, rl.Vector2(round(center.x - status_size.x / 2), status_y),
                     status_scaled_size, 0.0, rl.LIGHTGRAY)
    elif self._wrapped_lines:
      for i, line in enumerate(self._wrapped_lines):
        text_size = measure_text_cached(gui_app.font(), line, FONT_SIZE)
        rl.draw_text_ex(gui_app.font(), line, rl.Vector2(center.x - text_size.x / 2, y_pos + i * LINE_HEIGHT),
                        FONT_SIZE, 0.0, rl.WHITE)


def _read_stdin():
  """Non-blocking read of available lines from stdin."""
  lines = []
  while True:
    rlist, _, _ = select.select([sys.stdin], [], [], 0.0)
    if not rlist:
      break
    line = sys.stdin.readline().strip()
    if line == "":
      break
    lines.append(line)
  return lines


def main():
  # The source-build spinner starts before SCons has generated every font atlas.
  # Loading only these fonts avoids loading the large CJK atlases in parallel
  # with the build.
  gui_app.init_window("Spinner", font_weights=(FontWeight.NORMAL, FontWeight.PRETENDARD))
  spinner = Spinner()
  try:
    for _ in gui_app.render():
      text_list = _read_stdin()
      for text in text_list:
        spinner.set_text(text)

      spinner.render(rl.Rectangle(0, 0, gui_app.width, gui_app.height))
  finally:
    spinner.close()


if __name__ == "__main__":
  main()
