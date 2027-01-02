"""NewUi=2 LXXNA clock face: bezel geometry, formatting, palettes, night switching, draw calls."""
import ast
import importlib.util
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace as NS
import sys

import pytest

ONROAD = Path(__file__).parents[1] / 'onroad'


@pytest.fixture
def clock(monkeypatch):
  calls = []
  ui = NS(started_frame=10, is_metric=True, sm={})
  rl = NS(
    Color=lambda *c: tuple(c),
    Vector2=lambda x, y: (x, y),
    Rectangle=lambda *r: tuple(r),
    BLACK=(0, 0, 0, 255),
    measure_text_ex=lambda _font, text, size, _spacing: NS(x=len(text) * size * 0.6, y=size),
  )
  for name in ('draw_rectangle_rec', 'draw_circle_gradient', 'draw_circle_v',
               'draw_line_ex', 'draw_text_ex', 'begin_scissor_mode', 'end_scissor_mode'):
    setattr(rl, name, lambda *args, name=name: calls.append((name, *args)))
  gui_app = NS(font=lambda weight: f'font-{weight}', target_fps=20)
  monkeypatch.setitem(sys.modules, 'pyray', rl)
  monkeypatch.setitem(sys.modules, 'openpilot.selfdrive.ui.ui_state', NS(ui_state=ui))
  monkeypatch.setitem(sys.modules, 'openpilot.system.ui.lib.application',
                      NS(gui_app=gui_app, FontWeight=NS(MEDIUM='medium', SEMI_BOLD='semibold', BOLD='bold')))
  spec = importlib.util.spec_from_file_location('_test_clock_face', ONROAD / 'clock_face.py')
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  return NS(m=module, ui=ui, calls=calls)


def _lines(calls):
  return [c for c in calls if c[0] == 'draw_line_ex']


def _gradients(calls):
  return [c for c in calls if c[0] == 'draw_circle_gradient']


def _circles(calls):
  return [c for c in calls if c[0] == 'draw_circle_v']


def _grouped_texts(calls):
  """Group consecutive draw_text_ex calls sharing the same (y, size, color) into strings."""
  groups = []
  for c in calls:
    if c[0] != 'draw_text_ex':
      continue
    _, _font, text, pos, size, _spacing, color = c
    if groups and groups[-1]['y'] == pytest.approx(pos[1]) and groups[-1]['size'] == pytest.approx(size) and groups[-1]['color'] == color:
      groups[-1]['text'] += text
    else:
      groups.append({'text': text, 'y': pos[1], 'size': size, 'color': color})
  return [(g['text'], g['color']) for g in groups]


def _grouped_text_span_list(calls, rl):
  """Group consecutive draw_text_ex calls sharing (y, size, color) into [(text, x0, x1, size, color)]."""
  groups = []
  for c in calls:
    if c[0] != 'draw_text_ex':
      continue
    _, font, text, pos, size, spacing, color = c
    adv = rl.measure_text_ex(font, text, size, spacing).x
    if groups and groups[-1]['y'] == pytest.approx(pos[1]) and groups[-1]['size'] == pytest.approx(size) and groups[-1]['color'] == color:
      groups[-1]['text'] += text
      groups[-1]['x0'] = min(groups[-1]['x0'], pos[0])
      groups[-1]['x1'] = max(groups[-1]['x1'], pos[0] + adv)
    else:
      groups.append({'text': text, 'y': pos[1], 'size': size, 'color': color, 'x0': pos[0], 'x1': pos[0] + adv})
  return [(g['text'], g['x0'], g['x1'], g['size'], g['color']) for g in groups]


def _grouped_text_spans(calls, rl):
  """Group consecutive draw_text_ex calls sharing (y, size, color) and return dict[text -> (x0, x1, color)]."""
  return {txt: (x0, x1, color) for txt, x0, x1, _size, color in _grouped_text_span_list(calls, rl)}


def _kst_ts(year, month, day, hour, minute, second=0):
  return datetime(year, month, day, hour, minute, second, tzinfo=UTC).timestamp() - 9 * 3600


def test_format_12h_time_and_date(clock):
  assert clock.m.format_12h_time(datetime(2026, 12, 26, 0, 5, 9)) == ('12', '05', '09', 'AM')
  assert clock.m.format_12h_time(datetime(2026, 12, 26, 9, 42, 36)) == ('09', '42', '36', 'AM')
  assert clock.m.format_12h_time(datetime(2026, 12, 26, 12, 0, 0)) == ('12', '00', '00', 'PM')
  assert clock.m.format_12h_time(datetime(2026, 12, 26, 13, 42, 5)) == ('01', '42', '05', 'PM')
  assert clock.m.format_date(datetime(2026, 12, 26, 9, 42, 36)) == '2026.12.26 SAT'


def test_bezel_geometry_starts_top_center_clockwise(clock):
  pts_q = clock.m.bezel_arc_points(6, 6, 524, 228, 34, 0.25, steps=30)
  assert pts_q[0][0] == pytest.approx(268.0) and pts_q[0][1] == pytest.approx(6.0)
  assert pts_q[-1][0] > 268.0

  pts_h = clock.m.bezel_arc_points(6, 6, 524, 228, 34, 0.5, steps=60)
  assert pts_h[0][0] == pytest.approx(268.0) and pts_h[0][1] == pytest.approx(6.0)
  assert pts_h[-1][0] == pytest.approx(268.0, abs=0.1) and pts_h[-1][1] == pytest.approx(234.0, abs=0.1)

  pts_full = clock.m.bezel_arc_points(6, 6, 524, 228, 34, 1.0, steps=120)
  assert pts_full[0][0] == pytest.approx(268.0) and pts_full[0][1] == pytest.approx(6.0)
  assert pts_full[-1] == pts_full[0]


def test_kst_is_fixed_offset(clock):
  assert clock.m.kst_now(0).hour == 9


WALL = 1_763_000_000.0  # a set comma clock (2025-11)


def test_night_mode_follows_the_sun_with_hysteresis(clock):
  height = [10.0]
  mode = clock.m.NightMode(sun=lambda wall: height[0])
  assert mode.update(0.0) is False and not mode.known        # clock not set yet: day, undecided
  height[0] = -3.6
  assert mode.update(WALL) is True and mode.known            # first decision uses the midpoint (-3.5)
  mode.reset()
  height[0] = -3.4
  assert mode.update(WALL) is False
  for h, night in ((-3.9, False), (-4.0, True), (-3.5, True), (-3.0, True), (-2.9, False), (-3.9, False)):
    height[0] = h
    assert mode.update(WALL) is night, h
  height[0] = -10.0
  assert mode.update(WALL) is True
  assert mode.update(float('nan')) is True                   # bad clock keeps the last decision
  height[0] = float('nan')
  assert mode.update(WALL) is True


def test_night_mode_real_sun_in_seoul(clock):
  mode = clock.m.NightMode()
  def kst(day, hour, minute):
    return datetime(2026, 11, day, hour, minute).timestamp() - clock.m.KST_OFFSET_SECONDS - \
      (datetime(2026, 1, 1).timestamp() - datetime(2026, 1, 1, tzinfo=UTC).timestamp())
  assert mode.update(kst(17, 12, 0)) is False
  assert mode.update(kst(17, 16, 30)) is False
  assert mode.update(kst(17, 18, 0)) is True                 # sunset ~17:20, -4 deg ~17:40
  assert mode.update(kst(18, 6, 0)) is True
  assert mode.update(kst(18, 7, 30)) is False                # sunrise ~7:15


def test_day_face_draws_lunar_clock_and_bezel(clock):
  face = clock.m.ClockFace()
  ts = _kst_ts(2026, 12, 26, 9, 42, 36)
  rect = NS(x=0, y=0, width=536, height=240)
  face.render(rect, timestamp=ts, night=False)

  assert clock.calls[0] == ('draw_rectangle_rec', rect, (0, 0, 0, 255))
  assert clock.ui.clock_night_blend == pytest.approx(0.0)

  grads = _gradients(clock.calls)
  assert len(grads) == 2
  assert all(g[-2][:3] == (138, 204, 255) for g in grads)
  assert grads[0][1] == (268.0, 120.0) and grads[0][2] == pytest.approx(420.0)
  assert grads[1][1] == (268.0, 108.0) and grads[1][2] == pytest.approx(260.0)

  circles = _circles(clock.calls)
  stars = [c for c in circles if c[-1][:3] == (241, 245, 249)]
  caps = [c for c in circles if c[-1][:3] == (179, 231, 255)]
  assert len(stars) == 80
  assert len(caps) == 2

  drawn_lines = _lines(clock.calls)
  track_lines = [l for l in drawn_lines if l[-1][:3] == (0, 0, 0)]
  active_lines = [l for l in drawn_lines if l[-1][:3] == (179, 231, 255)]
  assert len(track_lines) == 120
  assert len(active_lines) > 0

  texts = _grouped_texts(clock.calls)
  text_map = {txt: col[:3] for txt, col in texts}
  assert '36' not in text_map
  assert '2026.12.26 SAT' not in text_map
  assert text_map['09'] == (255, 255, 255)
  assert text_map[':'] == (255, 255, 255)
  assert text_map['42'] == (255, 255, 255)
  assert text_map['AM'] == (179, 231, 255)


def test_night_face_uses_deep_space_palette_keeps_glow_bezel_and_hides_numeric_seconds(clock):
  face = clock.m.ClockFace()
  ts = _kst_ts(2026, 12, 26, 9, 42, 36)
  face.render(NS(x=0, y=0, width=536, height=240), timestamp=ts, night=True)

  assert clock.ui.clock_night_blend == pytest.approx(1.0)

  grads = _gradients(clock.calls)
  assert len(grads) == 2
  assert all(g[-2][:3] == (138, 204, 255) for g in grads)

  circles = _circles(clock.calls)
  stars = [c for c in circles if c[-1][:3] == (135, 165, 186)]
  caps = [c for c in circles if c[-1][:3] == (179, 224, 244)]
  assert len(stars) == 80
  assert len(caps) == 2

  drawn_lines = _lines(clock.calls)
  track_lines = [l for l in drawn_lines if l[-1][:3] == (0, 0, 0)]
  active_lines = [l for l in drawn_lines if l[-1][:3] == (179, 224, 244)]
  assert len(track_lines) == 120
  assert len(active_lines) > 0

  texts = _grouped_texts(clock.calls)
  text_map = {txt: col[:3] for txt, col in texts}
  assert '36' not in text_map
  assert '2026.12.26 SAT' not in text_map
  assert text_map['09'] == (240, 240, 240)
  assert text_map[':'] == (240, 240, 240)
  assert text_map['42'] == (240, 240, 240)
  assert text_map['AM'] == (179, 224, 244)


def test_first_frame_of_a_drive_shows_night_without_fading(clock):
  face = clock.m.ClockFace()
  face._night = clock.m.NightMode(sun=lambda wall: -20.0)
  face.render(NS(x=0, y=0, width=536, height=240), timestamp=WALL)
  assert face._blend.x == 1.0
  assert clock.ui.clock_night_blend == pytest.approx(1.0)
  text_map = {txt: col[:3] for txt, col in _grouped_texts(clock.calls)}
  assert any(col == (240, 240, 240) for col in text_map.values())
  assert any(col == (179, 224, 244) for col in text_map.values())
  assert len(_lines(clock.calls)) > 120


@pytest.mark.parametrize('hour,minute,hh,mm,ampm', [
  (8, 8, '08', '08', 'AM'),
  (20, 8, '08', '08', 'PM'),
  (17, 36, '05', '36', 'PM'),
  (0, 58, '12', '58', 'AM'),
  (1, 11, '01', '11', 'AM'),
])
def test_ampm_does_not_overlap_widest_time(clock, hour, minute, hh, mm, ampm):
  face = clock.m.ClockFace()
  ts = _kst_ts(2026, 12, 26, hour, minute, 30)
  face.render(NS(x=0, y=0, width=536, height=240), timestamp=ts, night=False)
  span_list = _grouped_text_span_list(clock.calls, clock.m.rl)
  hero_digits = [g for g in span_list if g[3] == pytest.approx(150.0)]
  assert len(hero_digits) == 2 and hero_digits[0][0] == hh and hero_digits[1][0] == mm
  hh_x0 = hero_digits[0][1]
  mm_x1 = hero_digits[1][2]
  ampm_x0, ampm_x1, ampm_size = next((g[1], g[2], g[3]) for g in span_list if g[0] == ampm)
  assert ampm_size == pytest.approx(40.0)
  assert (hh_x0 + mm_x1) * 0.5 == pytest.approx(268.0, abs=0.5)
  assert hh_x0 >= 6.0 and mm_x1 <= 530.0
  assert (ampm_x0 + ampm_x1) * 0.5 == pytest.approx(268.0, abs=0.5)

  hero_calls = [c for c in clock.calls if c[0] == 'draw_text_ex' and c[4] == pytest.approx(150.0)]
  hero_y0 = min(c[3][1] for c in hero_calls)
  ampm_calls = [c for c in clock.calls if c[0] == 'draw_text_ex' and c[4] == pytest.approx(40.0)]
  ampm_y1 = max(c[3][1] + c[4] for c in ampm_calls)
  assert ampm_y1 <= hero_y0 + 0.01

  colon_call = next(c for c in clock.calls if c[0] == 'draw_text_ex' and c[2] == ':')
  assert colon_call[4] == pytest.approx(150.0 * 0.88)
  assert colon_call[3][1] + colon_call[4] * 0.5 == pytest.approx(132.0)


def test_sunset_fades_instead_of_snapping(clock):
  height = [5.0]
  face = clock.m.ClockFace()
  face._night = clock.m.NightMode(sun=lambda wall: height[0])
  rect = NS(x=0, y=0, width=536, height=240)
  face.render(rect, timestamp=WALL)
  assert face._blend.x == 0.0
  height[0] = -5.0
  face.render(rect, timestamp=WALL)
  assert 0.0 < face._blend.x < 0.2
  for _ in range(40):
    face.render(rect, timestamp=WALL)
  assert face._blend.x > 0.9


def new_ui_mode():
  source = Path(__file__).parents[2] / 'ui_state.py'
  tree = ast.parse(source.read_text())
  keep = [n for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], 'id', '').startswith('NEW_UI_')]
  keep += [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'new_ui_mode']
  namespace = {}
  exec(compile(ast.Module(body=keep, type_ignores=[]), str(source), 'exec'), namespace)
  return namespace['new_ui_mode']


@pytest.mark.parametrize('stored,mode', [(None, 0), (0, 0), (1, 1), (2, 2), (3, 3), (4, 4), (5, 0), (-1, 0), (True, 0), (False, 0), ('2', 0),
                                         (2.0, 0)])
def test_new_ui_mode_parsing(stored, mode):
  assert new_ui_mode()(stored) == mode


def test_sun_height_matches_known_seoul_values(clock):
  # NOAA approximation (within about 0.5 deg): solar noon on the winter and summer solstices, and midnight
  def utc(*a):
    return datetime(*a, tzinfo=UTC).timestamp()
  assert clock.m.sun_elevation_deg(utc(2026, 12, 21, 3, 30)) == pytest.approx(90 - 37.5 - 23.44, abs=1.0)
  assert clock.m.sun_elevation_deg(utc(2026, 6, 21, 3, 30)) == pytest.approx(90 - 37.5 + 23.44, abs=1.0)
  assert clock.m.sun_elevation_deg(utc(2026, 6, 21, 15, 30)) < -20


@pytest.mark.parametrize('raylib_major', [6, 5])
def test_draw_circle_gradient_supports_raylib_6_and_5_signatures_without_scissor_leak(clock, monkeypatch, raylib_major):
  recorded = []
  if raylib_major == 6:
    def strict_grad(center, radius, inner, outer):
      assert isinstance(center, tuple) and len(center) == 2
      recorded.append((center, radius, inner, outer))
  else:
    def strict_grad(cx, cy, radius, inner, outer):
      assert isinstance(cx, int) and isinstance(cy, int)
      recorded.append((cx, cy, radius, inner, outer))

  monkeypatch.setattr(clock.m, '_DRAW_CIRCLE_GRADIENT_VECTOR', None)
  monkeypatch.setattr(clock.m.rl, 'draw_circle_gradient', strict_grad)

  face = clock.m.ClockFace()
  ts = _kst_ts(2026, 12, 26, 9, 42, 36)
  face.render(NS(x=0, y=0, width=536, height=240), timestamp=ts, night=False)

  assert len(recorded) == 2
  assert not any(c[0] in ('begin_scissor_mode', 'end_scissor_mode') for c in clock.calls)

