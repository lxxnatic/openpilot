"""Raylib drawing for layout 3's park screen (cluster_park.py), mixed into ClusterUiRenderer next to layout 3.
Coordinates are layout 3's: design x, panel y (design y + CONTENT_Y).

The screen comes in stages (cluster_park.item_motion): its backdrop eases in over the driving layout, then its groups
rise a little into place one after another; leaving, the groups go first and the backdrop follows."""
from __future__ import annotations

import time
from contextlib import contextmanager

import pyray as rl

try:
  import cluster_layout3 as L3
  import cluster_park as P
except ModuleNotFoundError:
  from openpilot.selfdrive.carrot.cluster import cluster_layout3 as L3
  from openpilot.selfdrive.carrot.cluster import cluster_park as P


def _oy(y: float) -> float:
  return y + L3.CONTENT_Y


class ParkDrawMixin:
  def _pk_color(self, color):
    return (color[0], color[1], color[2], int(round(color[3] * self._pk_alpha)))

  def _draw_park_screen(self, state, screen: P.ParkScreen, now: float) -> None:
    media = state.phone_media
    title = (media.title or "").strip() if media is not None else ""
    artist = (media.artist or "").strip() if media is not None else ""
    has_song = bool(title or artist)
    self._pk_screen, self._pk_now = screen, now
    self._pk_bg = self._pk_alpha = max(0.0, min(1.0, screen.alpha))
    self._pk_dy = 0.0
    mixer = self.__dict__.get("_pk_mixer")
    if mixer is None or screen.t < self.__dict__.get("_pk_t", 0.0):   # a new park screen
      mixer = self._pk_mixer = P.MusicMix()
      self._pk_track = None
    self._pk_t = screen.t
    mix = mixer.update(has_song, bool(has_song and media.is_playing), now)

    # the backdrop: slow drifting light, under the song's art while one plays
    rl.draw_rectangle_rec(rl.Rectangle(0.0, 0.0, L3.DESIGN_W, L3.PANEL_H), rl.Color(*self._pk_color(L3.BG)))
    if mix < 0.999:
      self._pk_alpha = self._pk_bg * (1.0 - mix)
      self._pk_ambient(now)
      self._pk_alpha = self._pk_bg
    art = None
    if has_song and mix > 0.001:
      art, prev, xf = self._pk_art_texture(media)
      if prev is not None:
        self._pk_backdrop(prev, mix)
      if art is not None:
        self._pk_backdrop(art, mix * (xf if prev is not None else 1.0))

    # the song and the clock take turns rather than lie over each other: one goes in the first half of the change while
    # the light behind shifts, the other rises in the second
    song_a = P.ease_in_out_sine((mix - 0.45) / 0.55)
    clock_a = P.ease_in_out_sine((0.55 - mix) / 0.55)
    # one clock at a time: the driving layout's own at the top centre while the song is up (not faded with the screen, so
    # it stands still as the two change), the large one on the left while it is not
    if song_a > 0.001:
      self._l3_clock(state, None, song_a)
    if has_song and song_a > 0.001:
      # the words first: a scrolling title's faded end is the backdrop drawn again, and the cover's shadow reaches it
      self._pk_meta(media, title, artist, art, now, 0.16, song_a)
      with self._pk_item(0.08, extra=song_a, extra_dy=(1.0 - song_a) * 10.0) as visible:
        if visible:
          self._pk_cover(media)
    if clock_a > 0.001:
      with self._pk_item(0.12, extra=clock_a, extra_dy=(1.0 - clock_a) * 10.0) as visible:
        if visible:
          self._pk_idle(media if has_song else None)
    with self._pk_item(0.26) as visible:
      if visible:
        self._pk_parked(screen.parked_s)

  def _close_park_resources(self) -> None:
    for key in ("_pk_cover_cache", "_pk_art_cache"):
      entry = self.__dict__.pop(key, None)
      if entry is not None:
        self._pk_unload(entry[1])
        self._pk_unload(entry[2])
    self._pk_unload(self.__dict__.pop("_pk_shadow", None))

  @contextmanager
  def _pk_item(self, delay: float, extra: float = 1.0, extra_dy: float = 0.0):
    """Draw one group of the screen: faded and lifted as it comes and goes (cluster_park.item_motion)."""
    a, dy = P.item_motion(self._pk_screen.t, self._pk_screen.leave, delay)
    dy += extra_dy
    saved = (self._pk_alpha, self._pk_dy)
    self._pk_alpha = self._pk_bg * a * max(0.0, min(1.0, extra))
    self._pk_dy = saved[1] + dy
    rl.rl_push_matrix()
    rl.rl_translatef(0.0, dy, 0.0)
    try:
      yield self._pk_alpha > 0.004
    finally:
      rl.rl_pop_matrix()
      self._pk_alpha, self._pk_dy = saved

  # --- text ----------------------------------------------------------------------------------------------------------
  def _pk_text(self, text, x, cy, size, color, weight="regular", anchor="left", spacing=-0.02) -> float:
    return self._l3_text(text, x, cy, size, self._pk_color(color), weight, anchor=anchor, spacing_em=spacing)

  def _pk_base(self, text, x, base, size, color, weight="semibold_num", spacing=-0.01) -> float:
    """Text on a baseline (design y); returns its CSS advance (raylib's width plus the trailing letter-spacing)."""
    if not text:
      return 0.0
    return self._l3_text_baseline(text, x, _oy(base), size, self._pk_color(color), weight, spacing) + spacing * size

  def _pk_width(self, text, size, weight, spacing) -> float:
    return self._l3_measure(text, size, weight, spacing)[0] + spacing * size if text else 0.0

  def _pk_fit(self, text, size, weight, spacing, max_w) -> str:
    if self._pk_width(text, size, weight, spacing) <= max_w:
      return text
    while len(text) > 1 and self._pk_width(text + "…", size, weight, spacing) > max_w:
      text = text[:-1]
    return text.rstrip() + "…"

  # --- the right: how long in P --------------------------------------------------------------------------------------
  def _pk_parked(self, parked_s: float) -> None:
    rl.draw_rectangle_rec(rl.Rectangle(P.FIG_LINE_X, _oy(P.FIG_CY - P.FIG_LINE_H * 0.5), 1.0, P.FIG_LINE_H),
                          rl.Color(*self._pk_color(P.HAIRLINE)))
    self._pk_text("정차한지", P.FIG_X, _oy(P.FIG_LABEL_CY), P.FIG_LABEL, P.LABEL)
    runs = [(text, P.FIG_VALUE, "semibold_num", -0.03) if big else (text, P.FIG_UNIT, "regular", 0.0)
            for text, big in P.parked_parts(parked_s)]
    width = sum(self._pk_width(*run) + (P.FIG_UNIT_GAP if run[1] == P.FIG_UNIT else 0.0) for run in runs)
    k = min(1.0, (P.FIG_RIGHT - P.FIG_X) / width)   # ten hours and more: a little smaller, inside the column
    base = P.FIG_BASELINE - (1.0 - k) * P.FIG_VALUE * P.FIG_DIGIT_H * 0.5
    x = P.FIG_X - self._l3_bearing(runs[0][0], P.FIG_VALUE * k, "semibold_num")   # its ink on the label's left edge
    for text, size, weight, spacing in runs:
      unit = size == P.FIG_UNIT
      x += P.FIG_UNIT_GAP * k if unit else 0.0
      x += self._pk_base(text, x, base, size * k, P.LABEL if unit else L3.WHITE, weight, spacing)
    epoch = self._l3_epoch()
    since = (time.time() if epoch is None else epoch) - parked_s   # noqa: TID251  (a time of day)
    self._pk_text(f"{L3.clock_text(since)}부터", P.FIG_X, _oy(P.FIG_NOTE_CY), P.FIG_NOTE, P.SMALL)

  # --- without a song: the clock -------------------------------------------------------------------------------------
  def _pk_ambient(self, now: float) -> None:
    """Soft coloured light drifting slowly behind the clock (minutes per loop, so it reads as still at a glance)."""
    for blob in P.AMBIENT_BLOBS:
      color, alpha, rx, ry = blob[0], blob[1], blob[2], blob[3]
      cx, cy = P.ambient_centre(blob, now)
      c = (color[0], color[1], color[2], 255)
      stops = ((0.0, self._pk_color(L3.with_alpha(c, alpha))), (0.45, self._pk_color(L3.with_alpha(c, alpha * 0.5))),
               (1.0, L3.with_alpha(c, 0.0)))
      self._l3_radial(cx, _oy(cy), rx, ry, stops, 0.0, 360.0, segments=48)

  def _pk_idle(self, media) -> None:
    """The date, beside it a paused song's pause mark and name, and a large clock under them."""
    epoch = self._l3_epoch()
    x, cy = P.IDLE_X, _oy(P.IDLE_LABEL_CY)
    x_name = x + self._pk_text(P.date_text(epoch), x, cy, P.IDLE_LABEL, P.MUTED) + P.IDLE_PAUSE_GAP
    if media is not None:
      name = " · ".join(p for p in ((media.title or "").strip(), (media.artist or "").strip()) if p)
      for bx in (x_name, x_name + P.PAUSE_BAR_W + P.PAUSE_GAP):
        self._l3_rounded(bx, cy - P.PAUSE_BAR_H * 0.5, P.PAUSE_BAR_W, P.PAUSE_BAR_H, 1.5, fill=self._pk_color(P.MUTED))
      x_text = x_name + 2.0 * P.PAUSE_BAR_W + P.PAUSE_GAP + P.IDLE_NAME_GAP
      name = self._pk_fit(name, P.IDLE_LABEL, "regular", -0.02, P.IDLE_NAME_RIGHT - x_text)
      self._pk_text(name, x_text, cy, P.IDLE_LABEL, P.MUTED)
    clock = L3.clock_text(epoch)
    x -= self._l3_bearing(clock, P.IDLE_SIZE, "semibold_num")   # its ink on the label's left edge
    x += self._pk_base(clock, x, P.IDLE_BASELINE, P.IDLE_SIZE, L3.WHITE, spacing=P.IDLE_SPACING) + P.IDLE_AMPM_GAP
    self._pk_base(P.ampm(epoch), x, P.IDLE_BASELINE, P.IDLE_AMPM, P.MUTED, "regular", -0.02)

  # --- the song ------------------------------------------------------------------------------------------------------
  def _pk_cover(self, media) -> None:
    x, y, size = P.COVER_X, _oy(P.COVER_Y), P.COVER
    shadow = self._pk_shadow_texture()
    if shadow is not None:
      side = size + 2.0 * P.SHADOW_REACH
      rl.draw_texture_pro(shadow, rl.Rectangle(0, 0, shadow.width, shadow.height),
                          rl.Rectangle(x - P.SHADOW_REACH, y - P.SHADOW_REACH + P.SHADOW_DY, side, side),
                          rl.Vector2(0, 0), 0.0, rl.Color(*self._pk_color(L3.WHITE)))
    cover, prev, xf = self._pk_cover_texture(media)
    dst = rl.Rectangle(x, y, size, size)
    for texture, a in ((prev, 1.0), (cover, xf if prev is not None else 1.0)):
      if texture is not None:
        rl.draw_texture_pro(texture, rl.Rectangle(0, 0, texture.width, texture.height), dst, rl.Vector2(0, 0), 0.0,
                            rl.Color(*self._pk_color(L3.with_alpha(L3.WHITE, a))))
    if cover is None and prev is None:
      self._l3_rounded(x, y, size, size, P.COVER_R, fill=self._pk_color(P.COVER_EMPTY))
      note = rl.Color(*self._pk_color(P.COVER_NOTE))   # a note: head, stem and flag, as the driving layout's empty cover
      rl.draw_circle_v(rl.Vector2(x + size * 0.44, y + size * 0.64), size * 0.06, note)
      rl.draw_rectangle_rec(rl.Rectangle(x + size * 0.485, y + size * 0.32, size * 0.02, size * 0.32), note)
      rl.draw_rectangle_rec(rl.Rectangle(x + size * 0.505, y + size * 0.32, size * 0.08, size * 0.035), note)
    self._l3_rounded(x, y, size, size, P.COVER_R, line=self._pk_color(P.COVER_LINE), line_width=1.0)

  def _pk_meta(self, media, title, artist, art, now, delay, mix) -> None:
    """The song's title, artist and progress; a new song's rise in as the last one's drift away."""
    key = (title, artist)
    track = self._pk_track
    if track is None:
      track = {"key": key, "prev": None, "since": -1e9, "start": now}
    elif track["key"] != key:
      track = {"key": key, "prev": track["media"], "since": now, "start": now + 0.35}
    track["media"] = media
    self._pk_track = track
    k = now - track["since"]
    if track["prev"] is not None and k < 0.45:
      old = track["prev"]
      with self._pk_item(delay, extra=mix * (1.0 - P.ease_in_out_sine(k / 0.4)),
                         extra_dy=-8.0 * P.ease_in_quad(k / 0.4)) as visible:
        if visible:
          self._pk_meta_body(old, (old.title or "").strip(), (old.artist or "").strip(), art, 0.0)
    come = (k - 0.35) / P.ITEM_IN_S
    with self._pk_item(delay, extra=mix * P.ease_in_out_sine(come),
                       extra_dy=P.ITEM_RISE * (1.0 - P.ease_out_cubic(come))) as visible:
      if visible:
        self._pk_meta_body(media, title, artist, art, max(0.0, now - track["start"]))

  def _pk_meta_body(self, media, title, artist, art, t) -> None:
    self._pk_marquee(title, _oy(P.META_TITLE_CY), P.META_TITLE, L3.WHITE, "semibold", P.META_TITLE_SPACING,
                     P.MARQUEE_TITLE_PX_S, t, art)
    self._pk_marquee(artist, _oy(P.META_ARTIST_CY), P.META_ARTIST, P.ARTIST, "regular", -0.02, P.MARQUEE_ARTIST_PX_S, t,
                     art)
    pos = P.media_position_ms(media, time.time() * 1000.0)   # noqa: TID251  (the phone's report is in wall time)
    if pos is None:
      return
    by = _oy(P.META_BAR_TOP)
    self._l3_rounded(P.META_X, by, P.META_BAR_W, P.META_BAR_H, 3.0, fill=self._pk_color(P.BAR_TRACK))
    done = pos[0] / pos[1] * P.META_BAR_W
    if done >= P.META_BAR_H:
      self._l3_rounded(P.META_X, by, done, P.META_BAR_H, 3.0, fill=self._pk_color(L3.WHITE))
    cy = _oy(P.META_TIME_CY)
    self._pk_text(P.mmss(pos[0]), P.META_X, cy, P.META_TIME, P.SMALL, "semibold_num", spacing=-0.01)
    self._pk_text(P.mmss(pos[1]), P.META_X + P.META_BAR_W, cy, P.META_TIME, P.SMALL, "semibold_num", anchor="right",
                  spacing=-0.01)

  def _pk_backdrop(self, texture, alpha) -> None:
    """The song's art over the whole panel."""
    rl.draw_texture_pro(texture, rl.Rectangle(0, 0, texture.width, texture.height),
                        rl.Rectangle(0.0, 0.0, L3.DESIGN_W, L3.PANEL_H), rl.Vector2(0, 0), 0.0,
                        rl.Color(*self._pk_color(L3.with_alpha(L3.WHITE, alpha))))

  def _pk_marquee(self, text, cy, size, color, weight, spacing, speed, t, art) -> None:
    if not text:
      return
    x, box = P.META_X, P.META_W
    width = self._pk_width(text, size, weight, spacing)
    m = P.marquee(width, box, size, speed, t)
    if m is None:
      self._pk_text(text, x, cy, size, color, weight, spacing=spacing)
      return
    offset, left_fade, right_fade = m
    line_h = size * 1.3
    top = cy - line_h * 0.5
    sx, sy = self._l3_scale
    rl.begin_scissor_mode(int(round(x * sx)), int(round((top + self._pk_dy) * sy)), int(round(box * sx)),
                          int(round(line_h * sy)))
    try:
      self._pk_text(text, x + offset, cy, size, color, weight, spacing=spacing)
      self._pk_text(text, x + offset + width + P.marquee_gap(size), cy, size, color, weight, spacing=spacing)
      if left_fade > 0.5:
        self._pk_fade(x, x + left_fade, top, line_h, art)
      self._pk_fade(x + box, x + box - right_fade, top, line_h, art)
    finally:
      rl.end_scissor_mode()

  def _pk_fade(self, edge, inner, y, h, art) -> None:
    """A marquee's end: the backdrop drawn back over the text, opaque at `edge` and clear at `inner`. In a group lifted
    by _pk_dy it takes the backdrop from where the strip ends up on the panel."""
    xs = [(edge + (inner - edge) * p, 1.0 - opacity) for p, opacity in P.MARQUEE_FADE_STOPS]
    xs.sort()
    if art is None:
      self._l3_grid([x for x, _ in xs], [y, y + h],
                    lambda px, _py: self._pk_color(L3.with_alpha(L3.BG, next(a for x, a in xs if x == px))))
      return
    v0, v1 = (y + self._pk_dy) / L3.PANEL_H, (y + h + self._pk_dy) / L3.PANEL_H
    rl.rl_check_render_batch_limit(4 * (len(xs) - 1))
    rl.rl_set_texture(art.id)
    rl.rl_begin(rl.RL_QUADS)
    for (x0, a0), (x1, a1) in zip(xs, xs[1:], strict=False):
      c0, c1 = self._pk_color(L3.with_alpha(L3.WHITE, a0)), self._pk_color(L3.with_alpha(L3.WHITE, a1))
      for px, py, v, c in ((x0, y, v0, c0), (x0, y + h, v1, c0), (x1, y + h, v1, c1), (x1, y, v0, c1)):
        rl.rl_color4ub(*c)
        rl.rl_tex_coord2f(px / L3.DESIGN_W, v)
        rl.rl_vertex2f(px, py)
    rl.rl_end()
    rl.rl_set_texture(0)

  # --- album art textures --------------------------------------------------------------------------------------------
  def _pk_art_image(self, media):
    try:
      from cluster_renderer import decode_phone_media_art_base64
    except ModuleNotFoundError:
      from openpilot.selfdrive.carrot.cluster.cluster_renderer import decode_phone_media_art_base64
    image, _error = self._load_phone_media_art_image(decode_phone_media_art_base64(media.art_base64), media.art_mime)
    return image if self._is_image_valid(image) else None

  def _pk_unload(self, texture) -> None:
    if texture is None:
      return
    flush = getattr(rl, "rl_draw_render_batch_active", None)   # what this frame already queued still points at it
    if flush is not None:
      flush()
    try:
      rl.unload_texture(texture)
    except Exception:
      pass

  def _pk_cached(self, key, media, build):
    """(texture, the previous song's while it fades out or None, how far this one has come in 0..1) for media's art."""
    art = media.art_base64
    art_hash = (media.art_hash or str(hash(art))) if art else ""
    entry = self.__dict__.get(key)   # (hash, texture, previous texture, since)
    if entry is None or entry[0] != art_hash:
      texture = None
      try:
        texture = build(media) if art else None
      except Exception as exc:
        print(f"park screen {key} failed: {exc}")
      keep = entry is not None and texture is not None and self._pk_screen.t > 1.0
      if entry is not None:
        self._pk_unload(entry[2])
        if not keep:
          self._pk_unload(entry[1])
      entry = self.__dict__[key] = (art_hash, texture, entry[1] if keep else None, self._pk_now)
    _hash, texture, prev, since = entry
    xf = (self._pk_now - since) / P.TRACK_XF_S
    if prev is not None and xf >= 1.0:
      self._pk_unload(prev)
      prev = None
      self.__dict__[key] = (_hash, texture, None, since)
    return texture, prev, P.ease_in_out_sine(xf)

  def _pk_upload(self, image):
    texture = rl.load_texture_from_image(image)
    if not self._is_texture_valid(texture):
      return None
    rl.set_texture_filter(texture, rl.TextureFilter.TEXTURE_FILTER_BILINEAR)
    rl.set_texture_wrap(texture, rl.TextureWrap.TEXTURE_WRAP_CLAMP)
    return texture

  def _pk_rgba_texture(self, rgba):
    out = rl.gen_image_color(rgba.shape[1], rgba.shape[0], rl.Color(0, 0, 0, 0))
    try:
      rl.ffi.memmove(out.data, rgba.tobytes(), rgba.size)
      return self._pk_upload(out)
    finally:
      rl.unload_image(out)

  def _pk_shadow_texture(self):
    """The cover's soft shadow, the same for every song."""
    if "_pk_shadow" not in self.__dict__:
      self._pk_shadow = self._pk_rgba_texture(P.cover_shadow())
    return self._pk_shadow

  def _pk_cover_texture(self, media):
    def build(media):
      image = self._pk_art_image(media)
      if image is None:
        return None
      try:
        side = int(P.COVER)
        rl.image_resize(image, side, side)
        self._apply_rounded_image_alpha(image, int(P.COVER_R))
        return self._pk_upload(image)
      finally:
        rl.unload_image(image)
    return self._pk_cached("_pk_cover_cache", media, build)

  def _pk_art_texture(self, media):
    def build(media):
      import numpy as np
      image = self._pk_art_image(media)
      if image is None:
        return None
      try:
        side = 256
        rl.image_resize(image, side, side)
        if image.format != rl.PixelFormat.PIXELFORMAT_UNCOMPRESSED_R8G8B8A8:
          rl.image_format(image, rl.PixelFormat.PIXELFORMAT_UNCOMPRESSED_R8G8B8A8)
        pixels = np.frombuffer(rl.ffi.buffer(image.data, side * side * 4), dtype=np.uint8).reshape(side, side, 4)
        rgba = P.art_background(pixels[..., :3].astype(np.float32) / 255.0)
      finally:
        rl.unload_image(image)
      return self._pk_rgba_texture(rgba)
    return self._pk_cached("_pk_art_cache", media, build)
