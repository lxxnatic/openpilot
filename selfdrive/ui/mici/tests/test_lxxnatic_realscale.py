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
    "draw_circle_gradient",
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
  assert "108" in boxes and "110" in boxes
  assert "NORM" in boxes and "NAV" in boxes and "SOFT HOLD" in boxes
  assert "CPU 54°C" in boxes and "SR 15.2" in boxes and "VTURN 60" in boxes

  # Scrim textures + outlines are drawn for bright daylight readability
  scrim_calls = [c for c in env.calls if c[0] == "draw_texture_pro" and c[-1].r == 0]
  assert len(scrim_calls) == (3 if layout_id == 1 else 2)

  sp = boxes["108"]
  mode = boxes["NORM"]
  nav = boxes["NAV"]
  set_sp = boxes["110"]

  if layout_id == 1:
    # Speed and gear stay separated, and gear clears top-center eGPU pill
    assert "D" in boxes
    gear = boxes["D"]
    assert gear[0] > sp[2]
    assert gear[2] < badge_rect.x
    assert nav[0] > mode[2]
    assert boxes["KM/H"][4] == pytest.approx(15.0)
    # Bottom-left SOFT HOLD auto-fits before bottom-center torque bar
    torque_left = 536 * 0.5 - env.module.LXXNATIC_LAYOUT_1.tbar_w * 0.5
    assert boxes["SOFT HOLD"][2] <= torque_left
  else:
    assert "D" not in boxes
    assert "KM/H" not in boxes
    assert not any(c[0] == "turn_intent" for c in env.calls)
    assert not any(
      c[0] == "draw_texture_pro" and "carrot_wheel" in getattr(c[1], "name", "")
      for c in env.calls
    )
    # Left-edge confidence bar (conf_x=13, w=10, h=180 => x0=8.0, y0=30.0)
    conf_tracks = [
      c[1] for c in env.calls
      if c[0] == "draw_rectangle_rounded"
      and c[1].width == pytest.approx(10.0)
      and c[1].height == pytest.approx(180.0)
    ]
    assert len(conf_tracks) == 1
    assert conf_tracks[0].x == pytest.approx(8.0)
    assert conf_tracks[0].y == pytest.approx(30.0)
    conf_right = conf_tracks[0].x + conf_tracks[0].width
    assert sp[0] > conf_right and set_sp[0] > conf_right
    assert mode[0] > conf_right and nav[0] > conf_right
    assert sp[2] < badge_rect.x
    # Vertical left stack order: speed -> set speed -> mode -> nav
    assert set_sp[1] > sp[3]
    assert mode[1] > set_sp[3]
    assert nav[1] > mode[3]
    # Bottom clearances around torque bar (268 +- 212/2 => 162..374)
    lay2 = env.module.LXXNATIC_LAYOUT_2
    torque_left = 536 * 0.5 - lay2.tbar_w * 0.5
    torque_right = 536 * 0.5 + lay2.tbar_w * 0.5
    assert nav[2] < torque_left
    assert boxes["VTURN 60"][0] > torque_right

  # Top-right debug sits cleanly below clock (find clock by ':' presence)
  clock = next(v for k, v in boxes.items() if ":" in k)
  assert boxes["CPU 54°C"][1] > clock[3] - 2.0
  if layout_id == 2:
    assert boxes["SR 15.2"][1] > boxes["CPU 54°C"][3] - 2.0


def test_draw_centered_zero_stroke_keeps_single_foreground_pass(lxxnatic_env):
  env = lxxnatic_env
  env.calls.clear()
  env.hud_renderer._fonts.draw_centered("25m", 100.0, 100.0, 9.5, Color(255, 255, 255, 255), "semibold", 0.02, shadow=False)
  text_calls = [c for c in env.calls if c[0] == "draw_text_ex"]
  assert len(text_calls) == 1


@pytest.mark.parametrize("ip_addr,branch,expect_date", [
  ("192.168.15.15", "rebrand", True),
  ("192.168.155.155", "rebrand", True),
  ("255.255.255.255", "feature-long", False),
])
def test_home_layout_large_fonts_no_middot_and_footer_autofit(monkeypatch, ip_addr, branch, expect_date):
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
    recording_audio=True,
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

  assert module.HERO_LOGO_SIZE == (420, 146)
  assert module.HERO_CENTER_Y == 105
  assert module.DIVIDER_Y == 175
  assert module.BRANCH_FONT_SIZE == 30
  assert module.BRANCH_PILL_H == 42

  home = module.MiciHomeLayout()
  home._experimental_mode = True
  home._version_text = ("0.11.1", branch, "878cb02", "2026/12/27")
  home._ip_address = ip_addr
  home._render(None)

  drawn_texts = [t for t, _fs, _r in labels]
  assert "·" not in drawn_texts
  assert "v0.11.1" not in drawn_texts
  assert not any(":" in t for t in drawn_texts)
  assert not any(c[0] == "badge" for c in calls)

  drawn_textures = [c[1].name for c in calls if c[0] == "draw_texture_ex"]
  assert drawn_textures == ["img_spinner_comma.png", "icons_mici/settings.png"]
  assert any(c[0] == "draw_line_ex" for c in calls)
  assert any(c[0] == "draw_circle_v" for c in calls)

  assert branch in drawn_texts
  assert ip_addr in drawn_texts
  assert "878cb02" not in drawn_texts
  assert ("12/27" in drawn_texts) == expect_date

  # Verify no horizontal overlap in footer labels
  ip_rect = next(r for t, _fs, r in labels if t == ip_addr)
  branch_rect = next(r for t, _fs, r in labels if t == branch)
  assert branch_rect.x + branch_rect.width < ip_rect.x
  if expect_date:
    date_rect = next(r for t, _fs, r in labels if t == "12/27")
    assert date_rect.x > branch_rect.x + branch_rect.width
    assert date_rect.x + date_rect.width < ip_rect.x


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
@pytest.mark.parametrize("lc_state,lc_dir,left_bl,right_bl,left_bsm,right_bsm", [
  ("laneChangeStarting", "left", True, False, False, False),
  ("laneChangeStarting", "right", False, True, False, False),
  ("preLaneChange", "left", True, False, False, False),
  ("laneChangeStarting", "left", True, False, True, False),
])
def test_hud_omits_custom_lane_change_pill_and_keeps_turn_signal_bar(
  lxxnatic_env, layout_id, lc_state, lc_dir, left_bl, right_bl, left_bsm, right_bsm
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
  boxes = _main_text_boxes(env.calls)
  assert not {"차선변경", "차선변경 대기", "사각지대 주의"}.intersection(boxes)
  assert not [c for c in env.calls if c[0] == "draw_line_ex"]
  assert any(c[0] == "draw_rectangle_gradient_h" for c in env.calls)


def test_mici_events_enable_native_lane_change_toast():
  import ast
  events_path = Path(__file__).resolve().parents[3] / "selfdrived" / "events.py"
  tree = ast.parse(events_path.read_text())

  mici_dict = None
  for node in tree.body:
    if not isinstance(node, ast.If):
      continue
    test_src = ast.unparse(node.test)
    if "HARDWARE.get_device_type() == 'mici'" not in test_src:
      continue
    for stmt in node.body:
      if (
        isinstance(stmt, ast.Expr)
        and isinstance(stmt.value, ast.Call)
        and isinstance(stmt.value.func, ast.Attribute)
        and stmt.value.func.attr == "update"
        and stmt.value.args
        and isinstance(stmt.value.args[0], ast.Dict)
      ):
        mici_dict = stmt.value.args[0]
        break

  assert mici_dict is not None
  entries = {ast.unparse(k): v for k, v in zip(mici_dict.keys, mici_dict.values, strict=True)}
  assert "EventName.laneChange" in entries
  lc_src = ast.unparse(entries["EventName.laneChange"])
  assert "AlertSize.small" in lc_src
  assert "Changing Lanes" in lc_src


def test_alert_renderer_lane_change_icon_side(monkeypatch):
  rl = _make_rl_stub([])
  ui = NS(
    started_frame=100,
    started_time=0.0,
    sm={
      "carState": NS(leftBlinker=True, rightBlinker=False),
      "modelV2": NS(meta=NS(laneChangeDirection="none")),
    },
  )
  class DummyWidget:
    pass
  for name, mod in {
    "pyray": rl,
    "cereal": NS(
      messaging=NS(SubMaster=object),
      log=NS(SelfdriveState=NS(AlertSize=NS(none=0, small=1, mid=2, full=3), AlertStatus=NS(normal=0, userPrompt=1, critical=2))),
      car=NS(CarControl=NS(HUDControl=NS(VisualAlert=NS(none=0)))),
    ),
    "openpilot.selfdrive.ui.ui_state": NS(ui_state=ui),
    "openpilot.common.filter_simple": NS(BounceFilter=object, FirstOrderFilter=object),
    "openpilot.system.hardware": NS(TICI=False),
    "openpilot.system.ui.lib.application": NS(gui_app=NS(target_fps=20), FontWeight=NS(DISPLAY="d", ROMAN="r"), TextAlignment=NS(LEFT="l", RIGHT="r")),
    "openpilot.system.ui.widgets": NS(Widget=DummyWidget),
    "openpilot.system.ui.widgets.label": NS(UnifiedLabel=object),
  }.items():
    monkeypatch.setitem(sys.modules, name, mod)

  spec = importlib.util.spec_from_file_location("_alert_renderer_test", ONROAD / "alert_renderer.py")
  module = importlib.util.module_from_spec(spec)
  monkeypatch.setitem(sys.modules, spec.name, module)
  spec.loader.exec_module(module)

  renderer = object.__new__(module.AlertRenderer)
  renderer._rect = Rect(0, 0, 536, 240)
  renderer._alert_y_filter = NS(x=0.0)
  renderer._turn_signal_timer = 0.0
  renderer._last_icon_side = None
  renderer._txt_turn_signal_left = NS(name="left", width=104, height=96)
  renderer._txt_turn_signal_right = NS(name="right", width=104, height=96)
  renderer._txt_blind_spot_left = NS(name="bsm_left", width=134, height=150)
  renderer._txt_blind_spot_right = NS(name="bsm_right", width=134, height=150)

  alert = module.Alert(text1="Changing Lanes", alert_type="laneChange/warning")

  # First frame of left lane change picks left arrow even when _last_icon_side is None
  layout = renderer._icon_helper(alert)
  assert layout.icon is not None
  assert layout.icon.side == "left"
  assert layout.icon.texture is renderer._txt_turn_signal_left

  # Falls back to modelV2.meta.laneChangeDirection when blinkers are off
  ui.sm["carState"].leftBlinker = False
  ui.sm["carState"].rightBlinker = False
  ui.sm["modelV2"].meta.laneChangeDirection = "right"
  renderer._last_icon_side = None
  layout = renderer._icon_helper(alert)
  assert layout.icon is not None
  assert layout.icon.side == "right"
  assert layout.icon.texture is renderer._txt_turn_signal_right


def test_unified_ext_badge_same_slot_and_style_for_egpu_and_jetson(lxxnatic_env):
  env = lxxnatic_env
  for layout_id, expected_h, expected_y, expected_fs in ((1, 34.0, 22.0, 22.0), (2, 36.0, 23.0, 25.0)):
    env.ui.lxxnatic_ui_layout = layout_id
    rects = {}
    for label, egpu, jetlink in (
      ("egpu", ("eGPU", "active"), None),
      ("jetson_active", None, ("jetSON", "active")),
      ("jetson_ready", None, ("jetSON READY", "ready")),
    ):
      env.calls.clear()
      env.ui.egpu_badge = egpu
      env.ui.jetlink_badge = jetlink
      r = env.hud_renderer.draw_ext_badge(env.rect, align="center")
      assert r is not None
      assert r.height == pytest.approx(expected_h)
      assert (r.y + r.height * 0.5) == pytest.approx(expected_y)
      assert (r.x + r.width * 0.5) == pytest.approx(268.0)
      boxes = _main_text_boxes(env.calls)
      expected_text = (egpu or jetlink)[0]
      assert expected_text in boxes
      assert boxes[expected_text][4] == pytest.approx(expected_fs)
      rects[label] = r
      pill_draws = [c for c in env.calls if c[0] == "draw_rectangle_rounded_lines_ex"]
      assert len(pill_draws) == 1 and pill_draws[0][2] == pytest.approx(1.0) and pill_draws[0][4] == pytest.approx(1.8)
    assert rects["egpu"].y == pytest.approx(rects["jetson_active"].y) == pytest.approx(rects["jetson_ready"].y)
    assert rects["egpu"].height == pytest.approx(rects["jetson_active"].height) == pytest.approx(rects["jetson_ready"].height)


def test_unified_ext_badge_right_aligned_for_face_modes_and_detail(lxxnatic_env):
  env = lxxnatic_env
  env.ui.lxxnatic_ui_layout = 1
  for egpu, jetlink, expected_text in (
    (("eGPU", "active"), None, "eGPU"),
    (None, ("jetSON READY", "ready"), "jetSON READY"),
    (None, ("jetSON", "active"), "jetSON"),
  ):
    env.calls.clear()
    env.ui.egpu_badge = egpu
    env.ui.jetlink_badge = jetlink
    r = env.hud_renderer.draw_ext_badge(env.rect, align="right")
    assert r is not None
    assert (r.x + r.width) == pytest.approx(536.0 - 24.0)
    assert r.y == pytest.approx(12.0)
    assert r.height == pytest.approx(34.0)
    boxes = _main_text_boxes(env.calls)
    assert boxes[expected_text][4] == pytest.approx(22.0)
    pill_draws = [c for c in env.calls if c[0] == "draw_rectangle_rounded_lines_ex"]
    assert len(pill_draws) == 1 and pill_draws[0][2] == pytest.approx(1.0) and pill_draws[0][4] == pytest.approx(1.8)

  # Detail appears right-aligned directly below the top-right pill only when alert is None and source is jetlink.
  env.calls.clear()
  env.ui.egpu_badge = None
  env.ui.jetlink_badge = ("jetSON ERR", "error")
  env.ui.jetlink_detail = "USB disconnected"
  env.ui.jetlink_detail_since = 0.0
  env.hud_renderer.draw_ext_detail(env.rect, None, align="right")
  detail_calls = [c for c in env.calls if c[0] == "jetlink_detail"]
  assert len(detail_calls) == 1
  _tag, text, drect, fs, _elapsed = detail_calls[0]
  assert text == "USB disconnected" and fs == 12
  assert (drect.x + drect.width) == pytest.approx(536.0 - 24.0)
  assert drect.y == pytest.approx(50.0)
  assert drect.height == pytest.approx(40.0)

  env.calls.clear()
  env.hud_renderer.draw_ext_detail(env.rect, NS(status=0), align="right")
  assert [c for c in env.calls if c[0] == "jetlink_detail"] == []


def test_select_external_badge_prefers_live_jetson_over_stale_egpu(lxxnatic_env):
  env = lxxnatic_env
  env.ui.egpu_badge = ("eGPU ERROR", "error")
  env.ui.jetlink_badge = ("jetSON READY", "ready")
  env.ui.usbgpu_active = False
  env.ui.usbgpu_present = False
  assert env.module.select_external_badge_with_source() == (("jetSON READY", "ready"), "jetlink")

  env.ui.usbgpu_active = True
  assert env.module.select_external_badge_with_source() == (("eGPU ERROR", "error"), "egpu")

  env.ui.usbgpu_active = False
  env.ui.usbgpu_present = True
  assert env.module.select_external_badge_with_source() == (("eGPU ERROR", "error"), "egpu")


def test_compact_hud_renderer_routes_unified_badge_and_detail(monkeypatch):
  calls = []
  rl = _make_rl_stub(calls)
  ui = NS(new_ui=False, egpu_badge=None, jetlink_badge=("jetSON READY", "ready"), jetlink_detail="Fetching")
  class DummyWidget:
    pass
  for name, mod in {
    "pyray": rl,
    "numpy": NS(),
    "cereal": NS(log=NS(OnroadEvent=NS(EventName=NS()), SelfdriveState=NS(AlertStatus=NS(normal=0), AlertSize=NS(full=3)))),
    "opendbc.car": NS(ACCELERATION_DUE_TO_GRAVITY=9.81),
    "openpilot.common.constants": NS(CV=NS(MS_TO_KPH=3.6, MS_TO_MPH=2.237)),
    "openpilot.common.filter_simple": NS(FirstOrderFilter=object),
    "openpilot.common.params": NS(Params=object),
    "openpilot.selfdrive.ui.mici.onroad": NS(blend_colors=lambda *a: None),
    "openpilot.selfdrive.ui.ui_state": NS(ui_state=ui, UIStatus=NS()),
    "openpilot.system.ui.lib.application": NS(gui_app=NS(), FontWeight=NS(BOLD="b", MEDIUM="m", SEMI_BOLD="sb", DISPLAY="d")),
    "openpilot.system.ui.lib.multilang": NS(tr=lambda s: s),
    "openpilot.system.ui.lib.text_measure": NS(measure_text_cached=_approx_measure),
    "openpilot.system.ui.lib.text_draw": NS(draw_text_ui_style=lambda *a, **kw: None),
    "openpilot.system.ui.widgets": NS(Widget=DummyWidget),
  }.items():
    monkeypatch.setitem(sys.modules, name, mod)
  spec = importlib.util.spec_from_file_location("_compact_hud_unified_test", ONROAD / "hud_renderer.py")
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  renderer = object.__new__(module.HudRenderer)
  renderer._can_draw_top_icons = True
  renderer._lxxnatic_hud = NS(
    draw_ext_badge=lambda r, *, align="center": calls.append(("badge", r, align)),
    draw_ext_detail=lambda r, alert=None, *, align="center": calls.append(("detail", r, alert, align)),
  )
  rect = Rect(0, 0, 536, 240)
  for new_ui, expected_align in ((False, "center"), (True, "right")):
    calls.clear()
    ui.new_ui = new_ui
    renderer.draw_egpu_status(rect)
    renderer.draw_jetlink_status(rect, None)
    assert calls == [("badge", rect, expected_align), ("detail", rect, None, expected_align)]
    calls.clear()
    renderer._can_draw_top_icons = False
    renderer.draw_egpu_status(rect)
    assert calls == []
    renderer._can_draw_top_icons = True


def test_clock_mode_ext_badge_renders_simplified_dot_with_state_colors_night_and_pulse(lxxnatic_env, monkeypatch):
  env = lxxnatic_env
  env.ui.clock_ui = True
  env.ui.clock_night_blend = 0.0
  expected_colors = {
    "active": (179, 231, 255),
    "ready": (74, 222, 128),
    "loading": (252, 255, 77),
    "not_compiled": (251, 146, 60),
    "error": (239, 68, 68),
  }

  # Disconnected returns None with zero draws
  env.calls.clear()
  env.ui.egpu_badge = None
  env.ui.jetlink_badge = None
  assert env.hud_renderer.draw_ext_badge(env.rect, align="right") is None
  assert env.calls == []

  # Each connected state draws a circular dot with exact RGB, glow r=22.0, specular r=5.5, no pill/text
  monkeypatch.setattr(env.module.time, "monotonic", lambda: 0.4)  # sin(0.5*pi) == 1.0 -> pulse=1.0
  for state, rgb in expected_colors.items():
    env.calls.clear()
    env.ui.egpu_badge = None
    env.ui.jetlink_badge = (f"jetSON {state}", state)
    r = env.hud_renderer.draw_ext_badge(env.rect, align="right")
    assert r == Rect(489.0, 26.0, 20.0, 20.0)
    assert not any(c[0] in ("draw_rectangle_rounded", "draw_rectangle_rounded_lines_ex", "draw_text_ex") for c in env.calls)
    dots = [c for c in env.calls if c[0] == "draw_circle_v"]
    grads = [c for c in env.calls if c[0] == "draw_circle_gradient"]
    assert len(dots) == 1 and dots[0][2] == pytest.approx(10.0)
    assert (dots[0][3].r, dots[0][3].g, dots[0][3].b) == rgb
    assert dots[0][3].a == round(255 * 0.96)
    assert len(grads) == 2
    assert grads[0][1] == Vec2(499.0, 36.0) and grads[0][2] == pytest.approx(22.0)
    assert (grads[0][3].r, grads[0][3].g, grads[0][3].b) == rgb
    assert grads[0][3].a == round(255 * 0.45)
    assert grads[1][2] == pytest.approx(5.5)
    assert (grads[1][3].r, grads[1][3].g, grads[1][3].b) == (255, 255, 255)

  # Night dimming scales alpha by 75%
  env.calls.clear()
  env.ui.clock_night_blend = 1.0
  env.ui.jetlink_badge = ("jetSON", "active")
  env.hud_renderer.draw_ext_badge(env.rect, align="right")
  dot_night = next(c for c in env.calls if c[0] == "draw_circle_v")
  assert dot_night[3].a == round(255 * 0.96 * 0.75)

  # Loading state pulses across time.monotonic()
  env.ui.clock_night_blend = 0.0
  env.ui.jetlink_badge = ("jetSON LOAD", "loading")
  monkeypatch.setattr(env.module.time, "monotonic", lambda: 1.2)  # sin(1.5*pi) == -1.0 -> pulse=0.16
  env.calls.clear()
  env.hud_renderer.draw_ext_badge(env.rect, align="right")
  dot_dim = next(c for c in env.calls if c[0] == "draw_circle_v")
  monkeypatch.setattr(env.module.time, "monotonic", lambda: 0.4)  # sin(0.5*pi) == 1.0 -> pulse=1.0
  env.calls.clear()
  env.hud_renderer.draw_ext_badge(env.rect, align="right")
  dot_bright = next(c for c in env.calls if c[0] == "draw_circle_v")
  assert dot_dim[3].a < dot_bright[3].a

  # Non-clock face mode (robot UI: clock_ui=False) still renders capsule pill
  env.calls.clear()
  env.ui.clock_ui = False
  env.ui.jetlink_badge = ("jetSON READY", "ready")
  pill_rect = env.hud_renderer.draw_ext_badge(env.rect, align="right")
  assert pill_rect is not None and pill_rect.height == pytest.approx(34.0)
  assert any(c[0] == "draw_rectangle_rounded_lines_ex" for c in env.calls)
  assert any(c[0] == "draw_text_ex" for c in env.calls)




