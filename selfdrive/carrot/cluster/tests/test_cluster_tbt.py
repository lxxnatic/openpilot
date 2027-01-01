"""Unit and stub-pyray render tests for ClusterHudTbt and renewed external cluster TBT / arrival strip."""
from __future__ import annotations

import json
import sys
import types
from dataclasses import replace
from pathlib import Path

import pytest

BUNDLE = Path(__file__).resolve().parents[1]
ROOT = BUNDLE.parents[2]
if str(BUNDLE) not in sys.path:
  sys.path.insert(0, str(BUNDLE))

import cluster_jetson_protocol as PROTO
import cluster_layout3 as L3
from cluster_config import (
  CLUSTER_LANE_CHANGE_COLOR_PARAM,
  CLUSTER_TBT_CARD_ONLY,
  CLUSTER_TBT_DEFAULT,
  CLUSTER_TBT_FULL,
  CLUSTER_TBT_OFF,
  CLUSTER_TBT_PARAM,
  normalize_cluster_tbt_mode,
)
from cluster_models import RouteGuidance, SimulatorInput
from cluster_simulator import ClusterSimulator


def _sample_guidance(
  rem_dist: float = 12400.0,
  rem_time: float = 900.0,
  next_info: int | None = 1,
  next_dist: float | None = 680.0,
  turn_progress: float | None = 0.42,
) -> RouteGuidance:
  return RouteGuidance(
    turn_info=2,
    turn_distance_m=245.0,
    road_name="테헤란로",
    maneuver_label="우회전",
    next_turn_info=next_info,
    next_turn_distance_m=next_dist,
    remaining_distance_m=rem_dist,
    remaining_time_s=rem_time,
    turn_progress=turn_progress,
    active=True,
  )


def _base_state(**changes):
  base = ClusterSimulator().update(SimulatorInput(), 0.05)
  quiet = {
    "event_text": "",
    "cruise_display_state": "off",
    "lfa_active": False,
    "left_signal": False,
    "right_signal": False,
    "left_blindspot": False,
    "right_blindspot": False,
    "lane_change": None,
    "safety_sign_type": None,
    "safety_sign_distance_m": None,
    "safety_sign_limit_kph": None,
    "phone_media": None,
  }
  quiet.update(changes)
  return replace(base, **quiet)


def test_cluster_hud_tbt_registered_and_menu_ordered():
  keys = (ROOT / "common" / "params_keys.h").read_text()
  assert '{"ClusterHudTbt", {PERSISTENT, INT, "1"}},' in keys
  catalog = json.loads((ROOT / "selfdrive" / "carrot_settings.json").read_text())
  entry = next(p for p in catalog["params"] if p["name"] == CLUSTER_TBT_PARAM)
  assert (entry["min"], entry["max"], entry["default"], entry["unit"]) == (0, 2, 1, 1)
  for field in ("descr", "edescr", "cdescr"):
    assert "\n0: " in entry[field] and "\n1: " in entry[field] and "\n2: " in entry[field], field
  sections = [s for c in catalog["menu"] for g in c["groups"] for s in g.get("groups", []) if s.get("id") == "HUD_BASIC"]
  params = sections[0]["params"]
  assert params.index(CLUSTER_TBT_PARAM) == params.index(CLUSTER_LANE_CHANGE_COLOR_PARAM) + 1


def test_normalize_cluster_tbt_mode():
  assert (CLUSTER_TBT_OFF, CLUSTER_TBT_FULL, CLUSTER_TBT_CARD_ONLY, CLUSTER_TBT_DEFAULT) == (0, 1, 2, 1)
  for raw, expected in (
    (None, 1),
    (0, 0),
    (1, 1),
    (2, 2),
    ("0", 0),
    (b"0", 0),
    ("1", 1),
    ("2", 2),
    (b"2", 2),
    (3, 1),
    (-1, 1),
    ("bad", 1),
    (True, 1),
    (False, 1),
  ):
    assert normalize_cluster_tbt_mode(raw) == expected, raw


def test_jetson_protocol_tbt_roundtrip_and_fallback():
  base = _base_state()
  for mode in (0, 1, 2):
    payload = PROTO.snapshot_to_payload(replace(base, tbt_mode=mode), {"display_mode": 3})
    decoded, _meta = PROTO.snapshot_from_payload(payload)
    assert decoded.tbt_mode == mode

  # Older sender omitting "tbt" falls back to default 1.
  raw = json.loads(PROTO.snapshot_to_payload(replace(base, tbt_mode=2), {"display_mode": 3}).decode("utf-8"))
  del raw["s"]["tbt"]
  decoded, _meta = PROTO.snapshot_from_payload(json.dumps(raw).encode("utf-8"))
  assert decoded.tbt_mode == 1


def test_layout3_animator_tbt_modes_and_route_progress():
  anim = L3.Layout3Animator(seed=1)
  g_start = _sample_guidance(rem_dist=1000.0)
  v0 = anim.update(_base_state(tbt_mode=0, route_guidance=g_start), 1.0)
  assert v0.tbt_mode == 0 and v0.nav == 0.0 and v0.guidance is None and v0.route_progress == 0.0

  # Mode 1: progress advances as remaining distance decreases (two 0.2s steps stay within MAX_DT_S).
  anim.update(_base_state(tbt_mode=1, route_guidance=g_start), 1.2)
  v1 = anim.update(_base_state(tbt_mode=1, route_guidance=g_start), 1.4)
  assert v1.tbt_mode == 1 and v1.nav == 1.0 and v1.route_progress == pytest.approx(0.0)

  v2 = anim.update(_base_state(tbt_mode=1, route_guidance=_sample_guidance(rem_dist=750.0)), 1.6)
  assert v2.route_progress == pytest.approx(0.25)

  # Reroute (> max(total * 1.15, total + 500)) resets baseline total distance.
  v3 = anim.update(_base_state(tbt_mode=1, route_guidance=_sample_guidance(rem_dist=2000.0)), 1.8)
  assert v3.route_progress == pytest.approx(0.0)

  v4 = anim.update(_base_state(tbt_mode=2, route_guidance=_sample_guidance(rem_dist=1500.0)), 2.0)
  assert v4.tbt_mode == 2 and v4.nav == 1.0 and v4.route_progress == pytest.approx(0.25)

  # Turning TBT off fades nav out and resets route progress.
  anim.update(_base_state(tbt_mode=0, route_guidance=g_start), 2.2)
  v5 = anim.update(_base_state(tbt_mode=0, route_guidance=g_start), 2.4)
  assert v5.tbt_mode == 0 and v5.nav == 0.0 and v5.guidance is None and v5.route_progress == 0.0


def test_format_arrival_tokens_and_parts_compat():
  g = _sample_guidance(rem_dist=12400.0, rem_time=900.0)
  assert L3.format_arrival_tokens(g, epoch_s=0.0, is_metric=True) == ("09:15", "15분", "12", "km")
  assert L3.format_arrival_parts(g, epoch_s=0.0, is_metric=True) == ("도착 09:15 (15분)", "12 km")


def _make_stub_pyray():
  rl = types.ModuleType("pyray")
  rl.WHITE = (255, 255, 255, 255)
  rl.RL_TRIANGLES = 4
  rl.TextureFilter = types.SimpleNamespace(TEXTURE_FILTER_BILINEAR=1)
  rl.Color = lambda *args: tuple(args)
  rl.Rectangle = lambda x, y, w, h: (float(x), float(y), float(w), float(h))
  rl.Vector2 = lambda x, y: (float(x), float(y))
  rl.rl_color4ub = lambda *a: None
  rl.rl_vertex2f = lambda *a: None
  rl.rl_check_render_batch_limit = lambda *a: None
  rl.rl_begin = lambda *a: None
  rl.rl_end = lambda *a: None
  rl.rl_push_matrix = lambda: None
  rl.rl_pop_matrix = lambda: None
  rl.rl_scalef = lambda *a: None
  rl.clear_background = lambda *a: None
  rl.draw_circle_sector = lambda *a: None
  rl.draw_circle_v = lambda *a: None
  rl.draw_rectangle_rec = lambda *a: None
  rl.draw_line_ex = lambda *a: None
  rl.draw_ring = lambda *a: None
  rl.draw_text_ex = lambda *a: None
  rl.begin_scissor_mode = lambda *a: None
  rl.end_scissor_mode = lambda: None
  return rl


@pytest.mark.parametrize("ar_navi_mode", [False, True])
@pytest.mark.parametrize("tbt_mode", [0, 1, 2])
def test_draw_layout3_tbt_geometry_and_gating(monkeypatch, ar_navi_mode, tbt_mode):
  rl = _make_stub_pyray()
  monkeypatch.setitem(sys.modules, "pyray", rl)
  sys.modules.pop("cluster_layout3_draw", None)
  import cluster_layout3_draw as L3D

  recorded = {"steps": [], "rounded": [], "rounded_lines": [], "linear": [], "grid": [], "radial": [], "text": []}

  class Harness(L3D.Layout3DrawMixin):
    def __init__(self):
      self.width = 1920
      self.height = 480
      self.is_metric = True
      self.ar_navi_mode = ar_navi_mode
      self._text_measure_cache = {}
      self._l3_scale = (1.0, 1.0)

    def _l3_now(self):
      return 10.0

    def _l3_epoch(self):
      return 0.0

    def _draw_ambient_step(self, name, fn):
      recorded["steps"].append(name)
      fn()

    def _l3_measure(self, text, size, weight, spacing_em=0.0):
      return (len(text) * size * 0.56, size * 1.19)

    def _l3_text(self, text, x, cy, size, color, weight="regular", anchor="center", spacing_em=0.0):
      recorded["text"].append((text, x, cy, size, color))
      return len(text) * size * 0.56

    def _l3_text_baseline(self, text, x, baseline, size, color, weight, spacing_em=0.0):
      recorded["text"].append((text, x, baseline, size, color))
      return len(text) * size * 0.56

    def _l3_rounded(self, x, y, w, h, radius, fill=None, line=None, line_width=1.0):
      recorded["rounded"].append((x, y, w, h, radius, fill, line, line_width))
      if line is not None:
        recorded["rounded_lines"].append((x, y, w, h, radius, line, line_width))

    def _l3_linear(self, x, y, w, h, stops, horizontal, reverse=False, alpha=1.0):
      recorded["linear"].append((x, y, w, h, stops, horizontal, alpha))

    def _l3_grid(self, xs, ys, color_at):
      recorded["grid"].append((list(xs), list(ys)))

    def _l3_radial(self, cx, cy, rx, ry, stops, a0, a1, alpha=1.0, segments=40):
      recorded["radial"].append((cx, cy, rx, ry, alpha))

    def _l3_pill(self, x, y, w, h, fill=None):
      recorded["rounded"].append((x, y, w, h, h * 0.5, fill, None, 0.0))

    def _l3_fan(self, center, points, center_color, edge_colors):
      pass

    def _l3_polygon(self, points, color):
      pass

    def _draw_park_screen(self, state, park, now):
      pass

    def _l3_left(self, state, view):
      pass

    def _l3_sign(self, state, view):
      pass

    def _l3_music(self, state, view):
      pass

    def _l3_curtain(self, state, view):
      pass

  h = Harness()
  anim = L3.Layout3Animator(seed=1)
  h._l3_anim = anim
  g = _sample_guidance(rem_dist=1000.0, rem_time=900.0)
  st = _base_state(tbt_mode=tbt_mode, route_guidance=g)
  # Warm up animator so nav reaches 1.0 when enabled.
  anim.update(st, 9.0)
  anim.update(st, 9.5)
  h._draw_layout3(st)

  assert ("l3.turn" in recorded["steps"]) == (tbt_mode in (1, 2))
  assert ("l3.route" in recorded["steps"]) == (tbt_mode == 1)

  # Clock sits at top-center (960, 56) when TBT is off, and moves to custom (1864, 30) @ 40px when TBT is active.
  clock_items = [item for item in recorded["text"] if item[0] == L3.clock_text(0.0)]
  assert len(clock_items) == 1
  _, clk_x, clk_y, clk_size, clk_col = clock_items[0]
  if tbt_mode == 0:
    assert clk_x == pytest.approx(960.0) and clk_y == pytest.approx(56.0) and clk_size == pytest.approx(42.0)
  else:
    assert clk_x == pytest.approx(1864.0) and clk_y == pytest.approx(30.0) and clk_size == pytest.approx(40.0)
    assert clk_col == (255, 255, 255, 235)

  if tbt_mode in (1, 2):
    # Main card 590x110 @ (665, 10), radius 6, 25% opacity, topBottom gradient border (2.5px) only.
    main = next(r for r in recorded["rounded"] if r[2] == pytest.approx(590.0) and r[3] == pytest.approx(110.0))
    assert main[0] == pytest.approx(665.0) and main[1] == pytest.approx(10.0) and main[4] == pytest.approx(6.0)
    assert main[5] == (8, 13, 22, 64)
    assert main[6] is None
    # Secondary next-turn card and inner approach progress bar are disabled.
    assert not any(r[2] == pytest.approx(188.0) and r[3] == pytest.approx(36.0) for r in recorded["rounded"])
    assert not any(r[3] == pytest.approx(4.0) for r in recorded["rounded"])
    assert not recorded["rounded_lines"]
    # Horizontal top/bottom border strips for main card only (2 strips, thickness 2.5px).
    tb = [ln for ln in recorded["linear"] if ln[5] is True and ln[3] == pytest.approx(2.5)]
    assert len(tb) == 2
    # Icon glow radial drawn behind icon center (665 + 26 + 26 = 717, cy = 65).
    assert any(cx == pytest.approx(717.0) and cy == pytest.approx(65.0) for cx, cy, _rx, _ry, _a in recorded["radial"])
  if tbt_mode == 1:
    # Bottom frameless feathered gradient scrim + 544px wide, 7px tall arrival bar.
    assert any(xs[-1] - xs[0] >= 700.0 and ys[-1] == pytest.approx(480.0) for xs, ys in recorded["grid"])
    assert any("도착 " in item[0] for item in recorded["text"])
    assert any(item[0] == "09:15" for item in recorded["text"])
    assert L3.ARRIVAL_BAR_W == pytest.approx(544.0) and L3.ARRIVAL_BAR_H == pytest.approx(7.0)


def _load_carrot_serv(monkeypatch):
  """Import CarrotServ cleanly in VM where cereal/params_pyx native extensions may be absent."""
  if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

  class _FakeMsg:
    def __init__(self, kind):
      self.valid = False
      if kind == "carrotMan":
        self.carrotMan = types.SimpleNamespace()
      elif kind == "navInstructionCarrot":
        self.navInstructionCarrot = types.SimpleNamespace()

  class _FakeParams:
    def __init__(self, *args, **kwargs):
      pass

    def get_int(self, key):
      return 0

    def get_float(self, key):
      return 0.0

    def get_bool(self, key):
      return False

    def get(self, key):
      return "0"

  fake_cereal = types.ModuleType("cereal")
  fake_cereal.log = types.SimpleNamespace()
  fake_msg = types.ModuleType("cereal.messaging")
  fake_msg.new_message = _FakeMsg
  monkeypatch.setitem(sys.modules, "cereal", fake_cereal)
  monkeypatch.setitem(sys.modules, "cereal.messaging", fake_msg)

  fake_params = types.ModuleType("openpilot.common.params")
  fake_params.Params = _FakeParams
  monkeypatch.setitem(sys.modules, "openpilot.common.params", fake_params)

  fake_rt = types.ModuleType("openpilot.common.realtime")
  fake_rt.Ratekeeper = object
  monkeypatch.setitem(sys.modules, "openpilot.common.realtime", fake_rt)

  fake_filt = types.ModuleType("openpilot.common.filter_simple")
  fake_filt.MyMovingAverage = lambda *a, **k: types.SimpleNamespace(x=0.0, process=lambda v: v)
  monkeypatch.setitem(sys.modules, "openpilot.common.filter_simple", fake_filt)

  fake_hw = types.ModuleType("openpilot.system.hardware")
  fake_hw.PC = True
  fake_hw.TICI = False
  monkeypatch.setitem(sys.modules, "openpilot.system.hardware", fake_hw)

  fake_navd = types.ModuleType("openpilot.selfdrive.navd.helpers")
  fake_navd.Coordinate = object
  monkeypatch.setitem(sys.modules, "openpilot.selfdrive.navd.helpers", fake_navd)

  fake_gps = types.ModuleType("openpilot.common.gps")
  fake_gps.get_gps_location_service = lambda *a, **k: "gpsLocationExternal"
  monkeypatch.setitem(sys.modules, "openpilot.common.gps", fake_gps)

  sys.modules.pop("openpilot.selfdrive.carrot.carrot_serv", None)
  import openpilot.selfdrive.carrot.carrot_serv as carrot_serv_mod
  return carrot_serv_mod.CarrotServ


def test_carrot_serv_tbt_only_updates_and_preserves_speed_safety(monkeypatch):
  CarrotServ = _load_carrot_serv(monkeypatch)
  serv = CarrotServ()
  serv.autoRoadSpeedLimitOffset = 0  # would clamp to 30 km/h if tbt_only_mode didn't guard it
  serv.is_metric = True
  serv.update_params = lambda: None
  serv._update_gps = lambda *a, **k: 0.0
  serv._update_cmd = lambda: None
  serv.update_nav_instruction = lambda sm: None

  # Send tbtOnly payload without nRoadLimitSpeed; next turn dist < first turn dist on purpose.
  serv.update({
    "tbtOnly": True,
    "tbtActive": True,
    "nTBTTurnType": 13,
    "nTBTDist": 400,
    "szTBTMainText": "테헤란로",
    "szNearDirName": "우회전",
    "nTBTTurnTypeNext": 12,
    "nTBTDistNext": 200,
    "nGoPosDist": 12400,
    "nGoPosTime": 900,
  })
  assert serv.tbt_only_mode is True
  assert serv.active_sdi_count == serv.active_sdi_count_max
  assert serv.xTurnInfo == 2
  assert serv.xDistToTurn == 400
  assert serv.szTBTMainText == "테헤란로"
  assert serv.szNearDirName == "우회전"
  assert serv.nTBTTurnTypeNext == 12
  assert serv.nTBTDistNext == 200
  assert serv.nGoPosDist == 12400
  assert serv.nGoPosTime == 900

  sent = {}
  fake_pm = types.SimpleNamespace(send=lambda name, msg: sent.__setitem__(name, msg))
  fake_cs = types.SimpleNamespace(
    vEgo=20.0,
    speedLimit=80.0,
    speedLimitDistance=0.0,
    steeringPressed=False,
    steeringTorque=0.0,
    gasPressed=False,
    brakePressed=False,
  )
  fake_sd = types.SimpleNamespace(distanceTraveled=0.0)
  fake_model = types.SimpleNamespace(meta=types.SimpleNamespace(modelTurnSpeed=250.0))

  class _SM:
    alive = {"carState": True, "selfdriveState": True}

    def __getitem__(self, key):
      return {"carState": fake_cs, "selfdriveState": fake_sd, "modelV2": fake_model}[key]

  serv.update_navi("192.168.43.2", _SM(), fake_pm, 250, [], [], 250, "gpsLocationExternal")
  # Stock HDA speedLimit (80) preserved and default 30 km/h limit did NOT clamp desiredSpeed!
  assert serv.nRoadLimitSpeed == 80.0
  assert sent["carrotMan"].carrotMan.desiredSpeed > 30
  assert sent["carrotMan"].carrotMan.xTurnInfo == 2
  assert sent["carrotMan"].carrotMan.xDistToTurn == 400
  assert len(sent["navInstructionCarrot"].navInstructionCarrot.allManeuvers) == 2

  # Straight turn (51 -> xTurnInfo=0) also updates xDistToTurn.
  serv.update({"tbtOnly": True, "tbtActive": True, "nTBTTurnType": 51, "nTBTDist": 600})
  assert serv.xTurnInfo == 0 and serv.xDistToTurn == 600

  # Unlabeled turn arrow (nTBTTurnType=-1) with distance/road falls back to straight (xTurnInfo=0).
  serv.update({"tbtOnly": True, "tbtActive": True, "nTBTTurnType": -1, "nTBTDist": 420, "szTBTMainText": "강남대로"})
  assert serv.nTBTTurnType == 51 and serv.xTurnInfo == 0 and serv.xDistToTurn == 420

  # Subsequent tbtOnly packet with zero distance clears stale xDistToTurn (and xDistToTurnNext).
  serv.update({"tbtOnly": True, "tbtActive": True, "nTBTTurnType": 51, "nTBTDist": 0, "nTBTTurnTypeNext": -1, "nTBTDistNext": 0, "szTBTMainText": "강남대로"})
  assert serv.xDistToTurn == 0 and serv.xDistToTurnNext == 0

  # Clear packet disables tbt_only_mode and wipes TBT fields cleanly.
  serv.update({"tbtOnly": True, "tbtActive": False})
  assert serv.tbt_only_mode is False
  assert serv.active_sdi_count == 0
  assert serv.xTurnInfo == -1 and serv.xDistToTurn == 0
  assert serv.szTBTMainText == "" and serv.nGoPosDist == 0 and serv.nGoPosTime == 0


def test_phone_media_normalizes_lxxna_android_payload(monkeypatch):
  if "aiohttp" not in sys.modules:
    fake_aiohttp = types.ModuleType("aiohttp")
    fake_aiohttp.web = types.SimpleNamespace(Request=object, Response=object, Application=object,
                                             RouteTableDef=object, WebSocketResponse=object, json_response=lambda *a, **k: None)
    fake_aiohttp.WSMsgType = types.SimpleNamespace(TEXT=1, BINARY=2, CLOSE=8, ERROR=258)
    monkeypatch.setitem(sys.modules, "aiohttp", fake_aiohttp)
  import importlib.util
  pm_path = ROOT / "selfdrive" / "carrot" / "server" / "features" / "phone_media.py"
  # Register lightweight package parent so relative import ..config resolves cleanly.
  cfg_path = ROOT / "selfdrive" / "carrot" / "server" / "config.py"
  cfg_spec = importlib.util.spec_from_file_location("_lxxna_srv.config", cfg_path)
  cfg_mod = importlib.util.module_from_spec(cfg_spec)
  cfg_spec.loader.exec_module(cfg_mod)
  pkg_srv = types.ModuleType("_lxxna_srv")
  pkg_srv.__path__ = [str(ROOT / "selfdrive" / "carrot" / "server")]
  pkg_feat = types.ModuleType("_lxxna_srv.features")
  pkg_feat.__path__ = [str(ROOT / "selfdrive" / "carrot" / "server" / "features")]
  monkeypatch.setitem(sys.modules, "_lxxna_srv", pkg_srv)
  monkeypatch.setitem(sys.modules, "_lxxna_srv.config", cfg_mod)
  monkeypatch.setitem(sys.modules, "_lxxna_srv.features", pkg_feat)
  pm_spec = importlib.util.spec_from_file_location("_lxxna_srv.features.phone_media", pm_path)
  pm_mod = importlib.util.module_from_spec(pm_spec)
  pm_spec.loader.exec_module(pm_mod)
  _normalize_phone_media = pm_mod._normalize_phone_media
  payload = {
    "title": '밤양갱 "Live"',
    "artist": "비비 (BIBI)",
    "package": "com.melon.app",
    "isPlaying": True,
    "durationMs": 185000,
    "positionMs": 42000,
    "artBase64": "AAAA",
    "artMime": "image/jpeg",
    "artHash": "abc123",
    "artSource": "metadata.album_art",
    "updatedAtMs": 1700000000000,
  }
  norm = _normalize_phone_media(payload)
  assert norm["title"] == '밤양갱 "Live"'
  assert norm["artist"] == "비비 (BIBI)"
  assert norm["package"] == "com.melon.app"
  assert norm["isPlaying"] is True
  assert norm["artBase64"] == "AAAA"
  assert norm["artHash"] == "abc123"

