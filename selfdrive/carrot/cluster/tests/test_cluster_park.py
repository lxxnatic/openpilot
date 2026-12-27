"""HUD layout 3's park screen (cluster_park.py): when it comes and goes, its words, and its frames."""
import base64
import importlib
import importlib.util
import io
import os
import sys
import time
import types
from dataclasses import replace
from pathlib import Path

import pytest

BUNDLE = Path(__file__).resolve().parents[1]     # the cluster modules import each other by bare name, as they run
for path in (str(BUNDLE), str(BUNDLE / "tests")):
  if path not in sys.path:
    sys.path.insert(0, path)

import cluster_layout3 as L3
import cluster_park as P
from cluster_models import PhoneMediaInfo
from test_cluster_layout3 import base_state, renderer_class  # noqa: F401  (a fixture)


def drive(director, gear, start, seconds, step=0.1):
  """Feed one gear for a while; the last frame's screen."""
  screen = None
  for i in range(int(round(seconds / step)) + 1):
    screen = director.update(gear, start + i * step)
  return screen


def test_it_comes_after_3_s_in_p_and_leaves_with_the_gear():
  director = P.ParkDirector()
  assert drive(director, "D", 0.0, 200.0, 1.0) is None
  assert director.update("P", 201.0) is None
  assert director.update("P", 203.9) is None, "a pass through P does not bring it up"
  screen = director.update("P", 204.0)
  assert screen is not None and screen.alpha == 0.0 and screen.parked_s == pytest.approx(3.0)
  screen = director.update("P", 204.0 + 60.0)
  assert screen.alpha == 1.0 and screen.parked_s == pytest.approx(63.0), "it covers the driving layout"
  leaving = director.update("R", 264.1)
  assert leaving is not None and leaving.leave == 0.0 and leaving.parked_s == pytest.approx(63.0)
  assert 0.0 < director.update("R", 264.1 + P.LEAVE_S * 0.8).alpha < 1.0
  assert director.update("R", 264.1 + P.LEAVE_S) is None
  assert director.update("P", 270.0) is None, "P counts from its start again"
  assert director.update("P", 273.0).parked_s == pytest.approx(3.0)


def test_a_car_just_started_keeps_the_driving_layout_for_3_minutes():
  director = P.ParkDirector()
  assert drive(director, None, 0.0, 20.0, 1.0) is None, "no car yet"
  assert drive(director, "P", 21.0, 179.0, 1.0) is None
  screen = director.update("P", 201.0)
  assert screen is not None and screen.parked_s == pytest.approx(180.0)


def test_a_dropped_car_state_does_not_blink_it_but_a_stopped_car_starts_over():
  director = P.ParkDirector()
  drive(director, "P", 0.0, 200.0, 1.0)
  screen = director.update(None, 202.0)
  assert screen is not None and screen.leave == 0.0 and screen.parked_s == pytest.approx(202.0)
  assert director.update("P", 202.5).alpha == 1.0
  drive(director, None, 203.0, 10.0, 0.5)
  assert director.update(None, 214.0) is None, "the car is off"
  assert drive(director, "P", 300.0, 170.0, 1.0) is None, "the next start has its own 3 minutes"


def test_a_song_gives_way_to_the_clock_only_after_a_real_pause():
  mix = P.MusicMix()
  assert mix.update(True, True, 0.0) == 1.0
  assert mix.update(True, False, 2.0) == 1.0 and mix.update(True, True, 3.0) == 1.0, "a short pause changes nothing"
  values = [mix.update(True, False, 3.0 + 0.1 * i) for i in range(1, 70)]
  assert values[30] == 1.0 and values[-1] == 0.0
  assert values == sorted(values, reverse=True)
  assert P.MusicMix().update(False, False, 0.0) == 0.0


def test_words():
  assert P.parked_parts(12 * 60 + 59) == [("12", True), ("분", False)]
  assert P.parked_parts(0) == [("0", True), ("분", False)]
  assert P.parked_parts(3600) == [("1", True), ("시간", False)]
  assert P.parked_parts(65 * 60) == [("1", True), ("시간", False), (" 5", True), ("분", False)]
  assert P.date_text(1797925500.0) == "12월 22일 화요일", "Korea time"
  assert P.ampm(1797925500.0) == "오후" and P.ampm(1797925500.0 - 5 * 3600) == "오전"
  assert P.mmss(214_900) == "3:34"
  loaded = {chr(c) for c in L3.fixed_codepoints()}
  for text in ("정차한지", "시간", "분", "부터", "월", "일", "오전", "오후", *P.WEEKDAYS):
    assert set(text) <= loaded, ("loaded with the font, not on the screen's first frame", text)


def test_song_position_runs_on_while_it_plays():
  song = PhoneMediaInfo(title="a", artist="b", is_playing=True, duration_ms=200_000, position_ms=10_000,
                        updated_at_ms=1_000_000)
  assert P.media_position_ms(song, 1_005_000) == (15_000, 200_000)
  assert P.media_position_ms(replace(song, is_playing=False), 1_005_000) == (10_000, 200_000)
  assert P.media_position_ms(song, 9_000_000) == (200_000, 200_000)
  assert P.media_position_ms(replace(song, duration_ms=None), 1_005_000) is None


def test_long_titles_rest_then_scroll():
  assert P.marquee(700.0, 760.0, 88.0, 80.0, 5.0) is None
  assert P.marquee(1000.0, 760.0, 88.0, 80.0, 1.0) == (0.0, 0.0, 88)
  offset, left, right = P.marquee(1000.0, 760.0, 88.0, 80.0, 4.0)
  assert (offset, left, right) == (pytest.approx(-160.0), 88, 88)


def _load_draw_module(monkeypatch, filename: str, fake_rl):
  if "pyray" not in sys.modules:
    try:
      importlib.import_module("pyray")
    except ModuleNotFoundError:
      monkeypatch.setitem(sys.modules, "pyray", fake_rl)
  spec = importlib.util.spec_from_file_location(f"_test_{filename}", BUNDLE / f"{filename}.py")
  mod = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(mod)
  monkeypatch.setattr(mod, "rl", fake_rl)
  return mod


def test_marquee_clips_without_edge_fade_shadows(monkeypatch):
  calls: list[tuple] = []
  fake_rl = types.SimpleNamespace(
    begin_scissor_mode=lambda *args: calls.append(("scissor_begin", args)),
    end_scissor_mode=lambda: calls.append(("scissor_end",)),
    rl_begin=lambda *args: calls.append(("rl_begin", args)),
    rl_set_texture=lambda *args: calls.append(("rl_set_texture", args)),
    rl_color4ub=lambda *args: None,
    rl_vertex2f=lambda *args: None,
    rl_push_matrix=lambda: None,
    rl_pop_matrix=lambda: None,
    rl_translatef=lambda *args: None,
    draw_rectangle_rec=lambda *args: None,
    Rectangle=lambda *args: args,
    Color=lambda *args: args,
  )
  park_mod = _load_draw_module(monkeypatch, "cluster_park_draw", fake_rl)
  monkeypatch.setitem(sys.modules, "cluster_park_draw", park_mod)
  layout3_mod = _load_draw_module(monkeypatch, "cluster_layout3_draw", fake_rl)

  # Park screen marquee: clips with scissor mode, draws two scrolling copies, and draws no edge fade overlay
  park = park_mod.ParkDrawMixin()
  park._l3_scale = (1.0, 1.0)
  park._pk_dy = 0.0
  park._pk_width = lambda text, size, weight, spacing: 1000.0
  park._pk_text = lambda text, x, cy, size, color, weight="regular", anchor="left", spacing=-0.02: (
    calls.append(("pk_text", text, x)) or 1000.0
  )
  park._l3_grid = lambda *args, **kwargs: calls.append(("l3_grid",))
  assert not hasattr(park, "_pk_fade")
  park._pk_marquee("Rocket Power (로켓파워)", 150.0, 88.0, L3.WHITE, "semibold", -0.04, 80.0, 4.0,
                   types.SimpleNamespace(id=7))
  assert [c[0] for c in calls] == ["scissor_begin", "pk_text", "pk_text", "scissor_end"]

  # Cover and its drop shadow draw before song metadata so the shadow stays behind scrolling text
  order: list[str] = []
  park._pk_screen = P.ParkScreen(parked_s=60.0, t=5.0)
  park._pk_art_texture = lambda media: (None, None, 1.0)
  park._l3_clock = lambda *args: None
  park._pk_cover = lambda media: order.append("cover")
  park._pk_meta = lambda *args: order.append("meta")
  park._pk_parked = lambda parked_s: order.append("parked")
  park._draw_park_screen(base_state(phone_media=PhoneMediaInfo(title="Long Title", artist="Artist", is_playing=True)),
                         P.ParkScreen(parked_s=60.0, t=5.0), 10.0)
  assert order.index("cover") < order.index("meta")

  # Driving layout 3 marquee: clips with scissor mode, draws two scrolling copies, and calls no _l3_linear fade
  calls.clear()
  l3 = layout3_mod.Layout3DrawMixin()
  l3._l3_scale = (1.0, 1.0)
  l3._l3_measure = lambda text, size, weight: (520.0, size)
  l3._l3_text = lambda text, x, cy, size, color, weight, anchor="center": calls.append(("l3_text", text, x)) or 520.0
  l3._l3_linear = lambda *args, **kwargs: calls.append(("l3_linear",))
  l3._l3_marquee("Rocket Power (로켓파워)", 1650.0, 290.0, 32.0, L3.WHITE, "semibold", 5.0)
  assert [c[0] for c in calls] == ["scissor_begin", "l3_text", "l3_text", "scissor_end"]


def test_the_columns_keep_apart_and_inside_the_panel():
  assert P.META_X + P.META_W < P.FIG_LINE_X < P.FIG_X < P.FIG_RIGHT <= L3.DESIGN_W - 90.0
  assert P.FIG_CY == L3.DESIGN_H * 0.5 and P.COVER_Y + P.COVER < L3.DESIGN_H


def test_backdrop_and_shadow_images():
  np = pytest.importorskip("numpy")
  art = np.zeros((64, 64, 3), dtype=np.float32)
  art[..., 0] = 0.5
  rgba = P.art_background(art)
  assert rgba.shape == (P.ART_BG_H, P.ART_BG_W, 4) and (rgba[..., 3] == 255).all()
  assert rgba[30, 2, 0] > rgba[30, -3, 0] > rgba[30, -3, 1], "the song's colour, darker to the right"

  # Extreme covers (pitch black, bright pastel, half-black/half-violet) stay in a consistent brightness envelope
  black_rgba = P.art_background(np.zeros((64, 64, 3), dtype=np.float32))
  pale_rgba = P.art_background(np.full((64, 64, 3), [0.85, 0.92, 0.98], dtype=np.float32))
  split = np.zeros((64, 64, 3), dtype=np.float32)
  split[:, 32:] = [0.6, 0.5, 0.9]
  split_rgba = P.art_background(split)
  for out in (black_rgba, pale_rgba, split_rgba):
    mean_luma = float((0.2126 * out[..., 0] + 0.7152 * out[..., 1] + 0.0722 * out[..., 2]).mean() / 255.0)
    assert 0.14 <= mean_luma <= 0.42
  assert split_rgba[30, 2, 2] > 60, "half-black cover still fills the left half with ambient violet glow"

  shadow = P.cover_shadow()
  n = shadow.shape[0]
  assert (shadow[..., :3] == 0).all() and shadow[n // 2, n // 2, 3] >= 150
  assert shadow[0].max() <= 2 and shadow[:, 0].max() <= 2, "nothing left at its edge"


def test_mesh_palette_normalizes_hsv_and_handles_fallbacks():
  # Pure-black fallback -> ice-blue harmonic triad within configured HSV envelope
  fallback = P._select_mesh_palette([0.0] * 24, [0.0] * 24, [0.0] * 24, [0.0] * 24, 0.0, (0.0, 0.0, 0.0))
  assert len(fallback) == 3
  for col in fallback:
    _h, s, v = P._rgb_to_hsv(*col)
    assert P.ART_MESH_MIN_SAT - 1e-4 <= s <= P.ART_MESH_MAX_SAT + 1e-4
    assert 0.55 <= v <= 0.67

  # Distinct hue bins stay separated and single-point mesh dims toward the right
  bw, br, bg, bb = [0.0] * 24, [0.0] * 24, [0.0] * 24, [0.0] * 24
  bw[0], br[0] = 10.0, 8.0      # red
  bw[8], bg[8] = 6.0, 5.0       # green
  bw[16], bb[16] = 5.0, 4.5     # blue
  pal = P._select_mesh_palette(bw, br, bg, bb, 21.0, (8.0, 5.0, 4.5))
  hues = [P._rgb_to_hsv(*col)[0] for col in pal]
  assert abs(hues[0] - hues[1]) > 0.1 and abs(hues[1] - hues[2]) > 0.1
  left_px = P._mesh_color_at(0.15, 0.5, pal)
  right_px = P._mesh_color_at(0.95, 0.5, pal)
  assert sum(left_px) > sum(right_px)


@pytest.mark.skipif(os.environ.get("CLUSTER_RENDER_TESTS") != "1", reason="needs a GL window; set CLUSTER_RENDER_TESTS=1")
def test_park_screen_frames(renderer_class):  # noqa: F811
  """Real raylib frames: the clock at the top beside a song, a large one without, the driving layout after P."""
  from PIL import Image
  now_ms = int(time.time() * 1000)   # noqa: TID251  (the phone reports wall time)
  buf = io.BytesIO()
  Image.new("RGB", (300, 300), (40, 90, 200)).save(buf, "JPEG")
  song = PhoneMediaInfo(title="밤하늘을 가로지르는 아주 긴 노래 제목입니다", artist="아이유", is_playing=True, duration_ms=200_000,
                        position_ms=60_000, updated_at_ms=now_ms, received_at_ms=now_ms)
  with_art = replace(song, art_base64=base64.b64encode(buf.getvalue()).decode(), art_mime="image/jpeg", art_hash="a")
  drive_state = base_state(gear_text="D", speed_kph=0, display_speed_kph=0, phone_media=song)
  park_state = replace(drive_state, gear_text="P")
  renderer = renderer_class(display_mode=3)
  clock = [0.0]
  renderer._l3_now = lambda: clock[0]
  renderer._l3_epoch = lambda: 1797925500.0

  def frame(state, seconds, steps=4):
    for _ in range(steps):
      clock[0] += seconds / steps
      png = renderer.render_to_png_bytes(state)
    return Image.open(io.BytesIO(png)).convert("RGB")

  def centred(image, left, right):
    rows = [y for y in range(480) if ink(image, (left, y, right, y + 1)) > 0]
    assert abs(rows[0] - (479 - rows[-1])) <= 3, ("as far from the top as from the bottom", rows[0], 479 - rows[-1])
    return rows

  def ink(image, box):
    data = image.crop(box).tobytes()
    return sum(1 for i in range(0, len(data), 3) if min(data[i:i + 3]) > 150)
  try:
    renderer.open(hidden=True)
    driving = frame(drive_state, 400.0)
    parked = frame(park_state, 20.0, 40)
    clock_box, top_right = (880, 20, 1040, 90), (1300, 0, 1920, 110)
    assert ink(driving, clock_box) > 100
    assert parked.crop(clock_box).tobytes() == driving.crop(clock_box).tobytes(), "beside a song, the same clock in its place"
    assert ink(parked, top_right) == 0, "no gear, fuel, temperature or clock at the top right"
    assert ink(driving, (1500, 60, 1800, 110)) == 0
    assert ink(parked, (510, 150, 1270, 260)) > 500, "the song's title"
    assert ink(parked, (1470, 190, 1830, 290)) > 400, "how long in P"
    rows = centred(parked, 1450, 1920)
    centred(parked, 505, clock_box[0])   # the song's column, left of the clock
    assert max(b - a for a, b in zip(rows, rows[1:], strict=False)) < 45, "one group: no fuel, no battery under it"
    art = frame(replace(park_state, phone_media=with_art), 5.0, 20)
    r, _g, b = art.getpixel((20, 460))
    assert b > r + 40, ("the album's colour behind it all", art.getpixel((20, 460)))
    idle = frame(replace(park_state, phone_media=None), 5.0, 20)
    assert ink(idle, (90, 190, 460, 340)) > 6000, "without a song, a large clock on the left"
    assert ink(idle, (90, 140, 300, 175)) > 100, "under the date"
    assert ink(idle, top_right) == 0 and ink(idle, clock_box) == 0, "one clock at a time"
    centred(idle, 60, 1000)
    back = frame(park_state, 5.0, 20)
    assert back.crop(clock_box).tobytes() == driving.crop(clock_box).tobytes(), "the song again, and the clock at the top"
    again = frame(replace(drive_state, phone_media=None), 5.0, 20)
    assert ink(again, (180, 54, 370, 184)) > 300, "back to the speed"
    assert renderer._ambient_step_errors_logged == set() and not renderer._l3_park_failed

    # a park screen that cannot be drawn leaves the driving layout up
    def broken(*args):
      raise RuntimeError("boom")
    renderer._pk_parked = broken
    renderer._append_ambient_diag = lambda *args: None
    failed = frame(replace(park_state, phone_media=None), 20.0, 40)
    assert ink(failed, (180, 54, 370, 184)) > 300 and ink(failed, (90, 200, 700, 360)) < 2000
  finally:
    renderer.close()
