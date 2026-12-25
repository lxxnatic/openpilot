import pyray as rl
from openpilot.system.ui.lib.application import FONT_SCALE, font_fallback
from openpilot.system.ui.lib.emoji import find_emoji

_cache: dict[int, rl.Vector2] = {}


def measure_text_cached(font: rl.Font, text: str, font_size: int | float, spacing: float = 0,
                        *, use_fallback: bool = True, apply_font_scale: bool = True) -> rl.Vector2:
  """Caches text measurements to avoid redundant calculations."""
  if use_fallback:
    font = font_fallback(font)
  spacing = round(spacing, 4)
  draw_size = font_size * (FONT_SCALE if apply_font_scale else 1.0)
  key = hash((font.texture.id, text, round(draw_size, 4), spacing))
  if key in _cache:
    return _cache[key]

  # Measure normal characters without emojis, then add standard width for each found emoji
  emoji = find_emoji(text)
  if emoji:
    non_emoji_text = ""
    last_index = 0
    for start, end, _ in emoji:
      non_emoji_text += text[last_index:start]
      last_index = end
    non_emoji_text += text[last_index:]
  else:
    non_emoji_text = text

  result = rl.measure_text_ex(font, non_emoji_text, draw_size, spacing)  # noqa: TID251
  if emoji:
    result.x += len(emoji) * draw_size
    # If just emoji assume a single line height
    if result.y == 0:
      result.y = draw_size

  _cache[key] = result
  return result
