"""Geometry and non-overlap tests for the real-scale comma 4 (536x240) Home and LXXNATIC HUD layouts."""
import importlib.util
import sys
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

MICI = Path(__file__).parents[1]
ONROAD = MICI / "onroad"
LAYOUTS = MICI / "layouts"

Rect = namedtuple("Rectangle", "x y width height")
Vec2 = namedtuple("Vector2", "x y")
Color = namedtuple("Color", "r g b a")


def _make_rl_stub(calls):
  rl = NS(
    Rectangle=Rect,
    Vector2=Vec2,
    Color=Color,
    Texture=object,
    WHITE=Color(255, 255, 255, 255),
    BLACK=Color(0, 0, 0, 255),
    get_time=lambda: 10.0,
    gen_image_gradient_radial=lambda w, h, d, c1, c2: NS(width=w, height=h),
    load_texture_from_image=lambda img: NS(id=1, width=img.width, height=img.height),
    unload_image=lambda img: None,
  )
  for name in (
    "draw_text_ex",
    "draw_texture_pro",
    "draw_texture_ex",
    "draw_rectangle_rounded",
    "draw_rectangle_rounded_lines_ex",
    "draw_rectangle_rec",
    "draw_rectangle_gradient_h",
    "draw_rectangle_gradient_v",
    "draw_circle",
    "draw_circle_v",
    "draw_line_ex",
  ):
    setattr(rl, name, lambda *args, name=name: calls.append((name, *args)))
  rl._orig_draw_text_ex = rl.draw_text_ex
  return rl


def _approx_measure(_font, text, font_size, spacing=0.0, **_kw):
  # Proportional glyph widths calibrated against bundled Inter & AstaSans TTF measurements
  narrow = set(".:ilI1 ")
  wide = set("MW@")
  total = 0.0
  for ch in text:
    if 0xAC00 <= ord(ch) <= 0xD7A3:
      total += 0.90
    elif ch in narrow:
      total += 0.32
    elif ch in wide:
      total += 0.78
    else:
      total += 0.56
  return Vec2(total * font_size + max(0, len(text) - 1) * spacing, font_size * 0.78)


@pytest.fixture
def lxxnatic_env(monkeypatch):
  calls = []
  rl = _make_rl_stub(calls)

  class Filter:
    def __init__(self, x, *_args):
      self.x = x

    def update(self, x):
      self.x = x
      return x

  class SM(dict):
    valid = dict.fromkeys(("carState", "longitudinalPlan", "carrotMan", "deviceState", "liveParameters", "modelV2"), True)
    alive = valid.copy()
    recv_frame = dict.fromkeys(valid, 101)

  cs = NS(
    leftBlinker=False,
    rightBlinker=False,
    leftBlindspot=False,
    rightBlindspot=False,
    brakeHoldActive=False,
    softHoldActive=True,
    gasPressed=False,
    standstill=False,
    cruiseState=NS(standstill=False),
    steeringAngleDeg=12.0,
  )
  sm = SM(
    carState=cs,
    longitudinalPlan=NS(myDrivingMode=3),  # NORM (widest mode text)
    carrotMan=NS(activeCarrot=2),
    deviceState=NS(cpuTempC=[54.0, 54.0]),
    liveParameters=NS(steerRatio=15.2),
    modelV2=NS(meta=NS(disengagePredictions=NS(brakeDisengageProbs=[0.05], steerOverrideProbs=[0.05]))),
  )
  ui_status = NS(DISENGAGED="disengaged", ENGAGED="engaged", OVERRIDE="override")
  ui = NS(
    started=True,
    started_frame=100,
    status=ui_status.ENGAGED,
    lat_active=True,
    is_metric=True,
    show_date_time=1,
    lxxnatic_ui_layout=1,
    egpu_badge=("eGPU", "active"),
    jetlink_badge=None,
    jetlink_detail="",
    jetlink_detail_since=0.0,
    sm=sm,
  )
  gui = NS(
    target_fps=20,
    font=lambda weight: f"font:{weight}",
    texture=lambda name, w, h, **kw: NS(name=name, width=w, height=h),
  )
  font_weight = NS(DISPLAY="display", SEMI_BOLD="semibold", MEDIUM="medium", BOLD="bold")

  for name, mod in {
    "pyray": rl,
    "openpilot.common.filter_simple": NS(FirstOrderFilter=Filter),
    "openpilot.selfdrive.ui.onroad.jetlink_badge": NS(draw_jetlink_detail=lambda *a, **kw: calls.append(("jetlink_detail", *a))),
    "openpilot.selfdrive.ui.ui_state": NS(ui_state=ui, UIStatus=ui_status),
    "openpilot.system.ui.lib.application": NS(gui_app=gui, FontWeight=font_weight),
    "openpilot.system.ui.lib.text_measure": NS(measure_text_cached=_approx_measure),
  }.items():
    monkeypatch.setitem(sys.modules, name, mod)

  spec = importlib.util.spec_from_file_location("_lxxnatic_hud_test", ONROAD / "lxxnatic_hud.py")
  module = importlib.util.module_from_spec(spec)
  monkeypatch.setitem(sys.modules, spec.name, module)
  spec.loader.exec_module(module)

  ov_state = NS(active=True, speed_kph=60.0, label="vturn", speed_color_mode=2)
  hud = NS(
    speed=108.0,
    set_speed=110.0,
    _engaged=True,
    is_cruise_set=True,
    _show_wheel_critical=False,
    _torque_filter=NS(x=0.35),
    _txt_wheel=NS(name="carrot_wheel.png", width=50, height=50),
    _txt_wheel_critical=NS(name="carrot_wheel_critical.png", width=50, height=50),
    _txt_exclamation_point=NS(name="exclamation_point.png", width=9, height=44),
    _turn_intent=NS(render=lambda rect: calls.append(("turn_intent", rect))),
    _set_speed_override=NS(compute=lambda _sm, _sp: ov_state),
    _get_gear_text=lambda: "D",
    _get_cruise_gap=lambda: 3,
  )
  return NS(module=module, hud_renderer=module.LxxnaticHud(), hud=hud, ui=ui, calls=calls, rect=Rect(0, 0, 536, 240))


def _main_text_boxes(calls):
  """Return dict[text -> (x0, y0, x1, y1, font_size)] for final foreground text draw calls."""
  boxes = {}
  for call in calls:
    if call[0] != "draw_text_ex":
      continue
    _fn, _font, text, pos, font_size, spacing, color = call
    # Skip black outline/shadow passes
    if (color.r, color.g, color.b) == (0, 0, 0):
      continue
    sz = _approx_measure(None, text, font_size, spacing)
    boxes[text] = (pos.x, pos.y, pos.x + sz.x, pos.y + sz.y, font_size)
  return boxes


@pytest.mark.parametrize("layout_id", [1, 2])
def test_lxxnatic_hud_realscale_no_overlap_in_worst_case(lxxnatic_env, layout_id):
  env = lxxnatic_env
  env.ui.lxxnatic_ui_layout = layout_id
  env.hud_renderer.draw_main(env.rect, env.hud)
  env.hud_renderer.draw_wheel(env.rect, env.hud)
  badge_rect = env.hud_renderer.draw_ext_badge(env.rect)
  assert badge_rect is not None

  boxes = _main_text_boxes(env.calls)
  assert "108" in boxes and "D" in boxes and "110" in boxes
  assert "NORM" in boxes and "NAV" in boxes and "SOFT HOLD" in boxes
  assert "CPU 54°C" in boxes and "SR 15.2" in boxes and "VTURN 60" in boxes

  # Scrim textures + outlines are drawn for bright daylight readability
  scrim_calls = [c for c in env.calls if c[0] == "draw_texture_pro" and c[-1].r == 0]
  assert len(scrim_calls) == 3

  # Speed and gear stay separated, and gear clears top-center eGPU pill
  sp = boxes["108"]
  gear = boxes["D"]
  assert gear[0] > sp[2]
  assert gear[2] < badge_rect.x

  # Mode and NAV never collide with each other or with set speed
  mode = boxes["NORM"]
  nav = boxes["NAV"]
  set_sp = boxes["110"]
  if layout_id == 1:
    assert nav[0] > mode[2]
    assert boxes["KM/H"][4] == pytest.approx(15.0)
    # Bottom-left SOFT HOLD auto-fits before bottom-center torque bar
    torque_left = 536 * 0.5 - env.module.LXXNATIC_LAYOUT_1.tbar_w * 0.5
    assert boxes["SOFT HOLD"][2] <= torque_left
  else:
    assert "KM/H" not in boxes
    assert mode[0] > set_sp[2]
    assert nav[0] > set_sp[2]
    assert nav[1] > mode[3]

  # Top-right debug sits cleanly below clock (find clock by ':' presence)
  clock = next(v for k, v in boxes.items() if ":" in k)
  assert boxes["CPU 54°C"][1] > clock[3] - 2.0


def test_draw_centered_zero_stroke_keeps_single_foreground_pass(lxxnatic_env):
  env = lxxnatic_env
  env.calls.clear()
  env.hud_renderer._fonts.draw_centered("25m", 100.0, 100.0, 9.5, Color(255, 255, 255, 255), "semibold", 0.02, shadow=False)
  text_calls = [c for c in env.calls if c[0] == "draw_text_ex"]
  assert len(text_calls) == 1


@pytest.mark.parametrize("ip_addr,branch,expect_hash", [
  ("192.168.15.15", "rebrand", True),
  ("192.168.155.155", "rebrand", True),
  ("255.255.255.255", "feature-long", False),
])
def test_home_layout_large_fonts_no_middot_and_footer_autofit(monkeypatch, ip_addr, branch, expect_hash):
  calls = []
  labels = []
  rl = _make_rl_stub(calls)

  class DummyWidget:
    def __init__(self):
      self._rect = Rect(0, 0, 536, 240)
      self.is_pressed = False

    @property
    def rect(self):
      return self._rect

    def set_rect(self, r):
      self._rect = r

    def set_enabled(self, _e):
      pass

    def render(self, r=None):
      if r is not None:
        self._rect = r

  def fake_gui_label(rect, text, font_size, color, weight, alignment=None, elide_right=False):
    labels.append((text, font_size, rect))

  ui = NS(
    egpu_badge=("eGPU", "active"),
    jetlink_badge=None,
    recording_audio=False,
    has_longitudinal_control=True,
    params=NS(get=lambda k: None, get_bool=lambda k: False),
    sm={"deviceState": NS(networkType=1, networkStrength=NS(raw=4))},
  )
  gui = NS(
    font=lambda weight: f"font:{weight}",
    texture=lambda name, w, h, **kw: NS(name=name, width=w, height=h),
  )
  for name, mod in {
    "pyray": rl,
    "cereal": NS(log=NS(DeviceState=NS(NetworkType=NS(none=0, wifi=1, cell2G=2, cell3G=3, cell4G=4, cell5G=5, ethernet=6)))),
    "openpilot.selfdrive.ui.onroad.jetlink_badge": NS(draw_jetlink_badge=lambda st, r, fs: calls.append(("badge", st, r, fs))),
    "openpilot.selfdrive.ui.ui_state": NS(ui_state=ui),
    "openpilot.system.ui.lib.application": NS(
      gui_app=gui,
      FontWeight=NS(SEMI_BOLD="sb", MEDIUM="m", DISPLAY="d"),
      MousePos=Vec2,
      TextAlignment=NS(LEFT="l", CENTER="c", RIGHT="r"),
    ),
    "openpilot.system.ui.lib.text_measure": NS(measure_text_cached=_approx_measure),
    "openpilot.system.ui.widgets": NS(Widget=DummyWidget),
    "openpilot.system.ui.widgets.label": NS(gui_label=fake_gui_label),
    "openpilot.system.ui.widgets.network": NS(WifiManager=lambda: NS(), WifiManagerUI=lambda _m: NS(ip_address=ip_addr, _update_state=lambda: None)),
    "openpilot.system.version": NS(RELEASE_BRANCHES=()),
  }.items():
    monkeypatch.setitem(sys.modules, name, mod)

  spec = importlib.util.spec_from_file_location("_home_test", LAYOUTS / "home.py")
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)

  home = module.MiciHomeLayout()
  home._version_text = ("0.11.1", branch, "878cb02", "2026/12/27")
  home._ip_address = ip_addr
  home._render(None)

  drawn_texts = [t for t, _fs, _r in labels]
  assert "·" not in drawn_texts
  assert "v0.11.1" not in drawn_texts
  assert branch in drawn_texts
  assert ip_addr in drawn_texts
  assert ("878cb02" in drawn_texts) == expect_hash

  # Verify no horizontal overlap in footer labels
  ip_rect = next(r for t, _fs, r in labels if t == ip_addr)
  branch_rect = next(r for t, _fs, r in labels if t == branch)
  assert branch_rect.x + branch_rect.width < ip_rect.x
  if expect_hash:
    hash_rect = next(r for t, _fs, r in labels if t == "878cb02")
    assert hash_rect.x > branch_rect.x + branch_rect.width
    assert hash_rect.x + hash_rect.width < ip_rect.x


def _rects_overlap(a, b) -> bool:
  return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def _render_hold_boxes(env, *, brake_hold=False, soft_hold=0, standstill=False, cruise_standstill=False,
                       gas_pressed=False, speed=0.0, engaged=True, gear="D", cs_valid=True, lcs=None):
  env.calls.clear()
  cs = env.ui.sm["carState"]
  cs.brakeHoldActive = brake_hold
  cs.softHoldActive = soft_hold
  cs.standstill = standstill
  cs.gasPressed = gas_pressed
  cs.cruiseState = NS(standstill=cruise_standstill)
  env.ui.sm.valid["carState"] = cs_valid
  env.hud.speed = speed
  env.hud._engaged = engaged
  env.hud._get_gear_text = lambda: gear
  if lcs is not None:
    env.ui.sm["controlsState"] = NS(longControlState=lcs)
    env.ui.sm.valid["controlsState"] = True
    env.ui.sm.alive["controlsState"] = True
    env.ui.sm.recv_frame["controlsState"] = 101
  env.hud_renderer.draw_main(env.rect, env.hud)
  return _main_text_boxes(env.calls)


def test_hold_badge_standstill_and_invalid_flag(lxxnatic_env):
  env = lxxnatic_env
  # Engaged standstill without brakeHoldActive/softHoldActive still displays HOLD
  assert "HOLD" in _render_hold_boxes(env, standstill=True, speed=0.0, engaged=True)
  # Transient sm.valid['carState'] = False does not hide HOLD while alive & fresh
  assert "HOLD" in _render_hold_boxes(env, standstill=True, speed=0.0, engaged=True, cs_valid=False)
  # cruiseState.standstill shows HOLD even if _engaged is False
  assert "HOLD" in _render_hold_boxes(env, cruise_standstill=True, speed=0.0, engaged=False)
  # Suppressed when disengaged (without cruise standstill), in P, moving, gas pressed, or starting
  assert "HOLD" not in _render_hold_boxes(env, standstill=True, speed=0.0, engaged=False)
  assert "HOLD" not in _render_hold_boxes(env, standstill=True, speed=0.0, engaged=True, gear="P")
  assert "HOLD" not in _render_hold_boxes(env, standstill=False, speed=60.0, engaged=True)
  assert "HOLD" not in _render_hold_boxes(env, standstill=True, speed=0.0, engaged=True, gas_pressed=True)
  assert "HOLD" not in _render_hold_boxes(env, standstill=True, speed=0.0, engaged=True, lcs="starting")


@pytest.mark.parametrize("layout_id", [1, 2])
@pytest.mark.parametrize("lc_state,lc_dir,left_bl,right_bl,left_bsm,right_bsm,expected_label", [
  ("laneChangeStarting", "left", True, False, False, False, "차선변경"),
  ("laneChangeStarting", "right", False, True, False, False, "차선변경"),
  ("preLaneChange", "left", True, False, False, False, "차선변경 대기"),
  ("laneChangeStarting", "left", True, False, True, False, "사각지대 주의"),
  ("off", "none", True, False, False, False, None),
])
def test_lane_change_notification_states_and_no_overlap(
  lxxnatic_env, layout_id, lc_state, lc_dir, left_bl, right_bl, left_bsm, right_bsm, expected_label
):
  env = lxxnatic_env
  env.ui.lxxnatic_ui_layout = layout_id
  cs = env.ui.sm["carState"]
  cs.leftBlinker = left_bl
  cs.rightBlinker = right_bl
  cs.leftBlindspot = left_bsm
  cs.rightBlindspot = right_bsm
  env.ui.sm["modelV2"].meta.laneChangeState = lc_state
  env.ui.sm["modelV2"].meta.laneChangeDirection = lc_dir

  env.hud_renderer.draw_main(env.rect, env.hud)
  badge_rect = env.hud_renderer.draw_ext_badge(env.rect)
  assert badge_rect is not None

  boxes = _main_text_boxes(env.calls)
  lc_labels = {"차선변경", "차선변경 대기", "사각지대 주의"}
  drawn_lc = lc_labels.intersection(boxes)
  chevrons = [c for c in env.calls if c[0] == "draw_line_ex"]

  if expected_label is None:
    assert not drawn_lc
    assert not chevrons
    return

  assert drawn_lc == {expected_label}
  assert len(chevrons) == 6  # 3 chevrons x 2 strokes

  pill_rects = [c[1] for c in env.calls if c[0] == "draw_rectangle_rounded" and c[1].height == pytest.approx(36.0)]
  assert len(pill_rects) == 1
  p = pill_rects[0]
  pill_box = (p.x, p.y, p.x + p.width, p.y + p.height)
  badge_box = (badge_rect.x, badge_rect.y, badge_rect.x + badge_rect.width, badge_rect.y + badge_rect.height)
  clock_box = next(v for k, v in boxes.items() if ":" in k)

  for name, other in (
    ("eGPU", badge_box),
    ("Gear", boxes["D"][:4]),
    ("Clock", clock_box[:4]),
    ("Debug", boxes["CPU 54°C"][:4]),
    ("Mode", boxes["NORM"][:4]),
  ):
    assert not _rects_overlap(pill_box, other), f"layout={layout_id} {expected_label} overlaps {name}: {pill_box} vs {other}"

