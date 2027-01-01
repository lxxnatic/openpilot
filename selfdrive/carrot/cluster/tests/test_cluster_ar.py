"""Unit tests for Modes 4 & 5 AR camera HUD, Mode 5 TBT/minimap, Jetson bridge protocol, and JetLink USB+NCM."""
from __future__ import annotations

from dataclasses import replace
import math
import socket
import sys
from pathlib import Path
import types

import numpy as np
import pytest

BUNDLE = Path(__file__).resolve().parents[1]
ROOT = BUNDLE.parents[2]
JETSON_TOOLS = ROOT / "tools" / "jetson_cluster"
JETLINK_REPO = ROOT / "jetlink_repo"
for _p in (BUNDLE, JETSON_TOOLS, JETLINK_REPO, ROOT):
  if str(_p) not in sys.path:
    sys.path.insert(0, str(_p))

import cluster_ar as AR
import cluster_jetson_protocol as PROTO
import cluster_layout3 as L3
import cluster_map as MAP
from cluster_models import PhoneMediaInfo, RouteGuidance, SimulatorInput
from cluster_simulator import ClusterSimulator


def _sample_ar_input(frame_id: int = 100, t: float = 10.0, lead_d: float | None = 18.0, stop: float | None = None) -> AR.ArInput:
  xs = np.linspace(0.0, 90.0, 33)
  path = (xs, np.zeros_like(xs), np.zeros_like(xs))
  lanes = tuple((xs, np.full_like(xs, y), np.zeros_like(xs)) for y in (-5.0, -1.75, 1.75, 5.0))
  probs = (0.3, 0.95, 0.92, 0.25)
  lead = (lead_d, 0.2, -3.5) if lead_d is not None else None
  return AR.ArInput(
    frame_id=frame_id,
    t=t,
    path=path,
    lanes=lanes,
    probs=probs,
    rpy=(0.002, -0.015, 0.004),
    height=1.34,
    speed=22.0,
    yaw_rate=0.01,
    side_speed=0.05,
    lead=lead,
    lead_middle=0.1,
    stop=stop,
    yaw_known=True,
  )


def test_ar_camera_focal_and_comma_default_disabled():
  assert AR.FOCAL[(1344, 760)] == pytest.approx(1141.5)
  assert AR.FOCAL[(1928, 1208)] == pytest.approx(2648.0)
  assert AR.open_video is None, "comma must never open AR video by default"


def test_ar_input_json_roundtrip():
  src = _sample_ar_input(frame_id=42, t=123.456789, lead_d=14.2, stop=24.5)
  encoded = AR.ar_input_to_dict(src)
  assert encoded is not None
  restored = AR.ar_input_from_dict(encoded)
  assert restored is not None
  assert restored.frame_id == 42
  assert restored.t == pytest.approx(123.456789, abs=1e-5)
  assert restored.probs == pytest.approx(src.probs, abs=1e-3)
  assert restored.rpy == pytest.approx(src.rpy, abs=1e-4)
  assert restored.lead == pytest.approx(src.lead, abs=1e-2)
  assert restored.lead_middle == pytest.approx(0.1, abs=1e-2)
  assert restored.stop == pytest.approx(24.5, abs=1e-1)
  assert restored.yaw_known is True
  assert len(restored.lanes) == 4 and len(restored.path) == 3


def test_road_filter_prediction_lead_and_stop_line():
  rf = AR.RoadFilter()
  road1 = rf.update(_sample_ar_input(frame_id=1, t=1.0, lead_d=None, stop=30.0))
  assert road1.lanes.shape == (4, AR.POINTS)
  assert road1.stop_alpha == 0.0   # needs STOP_CONFIRM_S = 0.3 s
  for i in range(2, 12):
    road = rf.update(_sample_ar_input(frame_id=i, t=1.0 + i * 0.05, lead_d=None, stop=max(5.0, 30.0 - i * 1.0)))
  assert road.stop_alpha > 0.0
  # Extrapolated view slightly ahead of last frame
  pred = rf.at(1.0 + 11 * 0.05 + 0.04)
  assert pred is not None and pred.stop < road.stop


def test_steady_detects_vertical_shift():
  rng = np.random.default_rng(7)
  base = np.repeat(rng.integers(20, 230, size=(760, 1), dtype=np.uint8), 1344, axis=1)
  steady = AR.Steady()
  assert steady.update(base, 0.05) == 0.0
  shifted = np.roll(base, 4, axis=0)
  off = steady.update(shifted, 0.05)
  assert 2.0 < off < 6.0


def test_flow_hold_and_settle():
  flow = AR.Flow()
  until = 0.0
  settled = False
  for i in range(30):
    t = 10.0 + i * 0.05
    until, settled = flow.came(t, t, t + 0.04)
  assert until > 11.45
  assert settled is True
  # Stale jump breaks settled state
  _, settled_after = flow.came(13.0, 12.0, 13.5)
  assert settled_after is False


def test_alert_light_supports_event_level():
  assert AR.alert_light(None, "critical", "Take over") == "red"
  assert AR.alert_light(None, "warning", "FCW warning") == "red"
  assert AR.alert_light(None, "warning", "Pay attention") == "orange"
  assert AR.alert_light(None, "info", "Engaged") is None


def test_map_tile_place_and_route_only_minimap():
  seoul = MAP.tile_place(37.5665, 126.9780)
  assert 0.0 < seoul[0] < MAP.TILES and 0.0 < seoul[1] < MAP.TILES
  road_map = MAP.RoadMap()
  assert not road_map.known(seoul)
  p2 = MAP.tile_place(37.5680, 126.9780)
  road_map.route = np.array([seoul, p2], dtype=float)
  assert road_map.known(seoul), "route-only polyline should allow Mode 5 minimap without offline map tiles"
  car = MAP.CarOnMap()
  assert car.update(MAP.Here(10.0, seoul, 37.5665, 0.0, 12.0, 10.0), 10.0, 10.0, 12.0, 0.0, road_map.route)
  ahead = MAP.route_ahead(car, road_map.route)
  assert ahead is not None and len(ahead) >= 2


def test_mode5_route_guidance_logic_and_animator():
  carrot_man = types.SimpleNamespace(
    activeCarrot=2,
    xTurnInfo=2,
    xDistToTurn=245,
    nGoPosDist=12400,
    nGoPosTime=900,
    szTBTMainText="테헤란로",
  )
  nav_inst = types.SimpleNamespace(
    maneuverDistance=245.0,
    distanceRemaining=12400.0,
    timeRemaining=900.0,
    maneuverPrimaryText="테헤란로",
    maneuverSecondaryText="강남역 방면",
    maneuverType="turn",
    maneuverModifier="right",
    allManeuvers=[
      types.SimpleNamespace(distance=245.0, type="turn", modifier="right"),
      types.SimpleNamespace(distance=680.0, type="turn", modifier="left"),
    ],
  )
  g = L3.route_guidance_from_messages(carrot_man, nav_inst)
  assert g is not None and L3.guidance_visible(g)
  assert L3.turn_icon_kind(g.turn_info) == "right"
  assert g.road_name == "테헤란로" and g.maneuver_label == "강남역 방면"
  assert g.next_turn_info == 1 and g.next_turn_distance_m == pytest.approx(680.0)
  assert L3.format_turn_distance(245) == ("250", "m")
  assert L3.format_turn_distance(12400) == ("12", "km")
  eta, dist = L3.format_arrival_parts(g, epoch_s=0.0, is_metric=True)
  assert eta == "도착 09:15 (15분)"
  assert dist == "12 km"

  anim = L3.Layout3Animator(seed=1)
  base = ClusterSimulator().update(SimulatorInput(), 0.05)
  v0 = anim.update(replace(base, route_guidance=None), 1.0)
  assert v0.nav == 0.0 and v0.guidance is None
  v1 = anim.update(replace(base, route_guidance=g), 1.2)
  assert 0.0 < v1.nav < 1.0 and v1.guidance == g
  v2 = anim.update(replace(base, route_guidance=g), 1.4)
  assert v2.nav == 1.0 and v2.guidance == g
  v3 = anim.update(replace(base, route_guidance=None), 1.6)
  assert 0.0 < v3.nav < 1.0 and v3.guidance == g
  v4 = anim.update(replace(base, route_guidance=None), 1.8)
  assert v4.nav == 0.0 and v4.guidance is None


def test_ar_mixin_safe_fallback_when_open_video_is_none(monkeypatch):
  """When AR.open_video is None (on comma), Modes 4 & 5 stay at amount == 0.0 (Mode 3 fallback)."""
  if "pyray" not in sys.modules:
    fake_rl = types.ModuleType("pyray")
    monkeypatch.setitem(sys.modules, "pyray", fake_rl)
  import cluster_ar_draw as ARD

  class DummyRenderer(ARD.ArDrawMixin):
    def _l3_now(self):
      return 10.0

  r = DummyRenderer()
  r.set_ar_mode(True, navi=True)
  assert r.ar_mode is True and r.ar_navi_mode is True
  assert r.ar_possible is False
  r._ar_begin(ClusterSimulator().update(SimulatorInput(), 0.05))
  assert r._ar_amount() == 0.0
  assert r._ar_map_amount() == 0.0
  assert r._ar_curtain(False) is True

  r.set_ar_mode(True, navi=False)
  assert r.ar_mode is True and r.ar_navi_mode is False


def test_jetson_protocol_framing_and_roundtrips():
  s1, s2 = socket.socketpair()
  try:
    base = ClusterSimulator().update(SimulatorInput(), 0.05)
    media = PhoneMediaInfo(title="Starlight", artist="Muse", art_hash="abc123", art_mime="image/jpeg", art_base64="AAAA")
    guidance = RouteGuidance(turn_info=1, turn_distance_m=180.0, road_name="강남대로", active=True)
    ar = _sample_ar_input(frame_id=7, t=55.5)
    state = replace(base, speed_kph=82.5, cruise_kph=90, cruise_display_state="engaged",
                    phone_media=media, route_guidance=guidance, ar=ar)
    meta = {"display_mode": 5, "theme": "dark", "brightness": 75, "is_onroad": True, "is_metric": True, "sent_boot": 55.6}

    # Album art sent once out-of-band, then snapshot references hash
    PROTO.send_frame(s1, PROTO.MSG_MEDIA_ART, PROTO.pack_media_art("abc123", "image/jpeg", "AAAA"))
    PROTO.send_frame(s1, PROTO.MSG_SNAPSHOT, PROTO.snapshot_to_payload(state, meta))
    PROTO.send_frame(s1, PROTO.MSG_ROAD_HEVC, PROTO.pack_road_hevc(7, 55.5, 1344, 760, True, b"\x00\x00\x00\x01\x40\x01", 8))
    PROTO.send_frame(s1, PROTO.MSG_MAP_HERE, PROTO.pack_map_here(55.5, 37.5665, 126.9780, 90.0, 22.0))
    PROTO.send_frame(s1, PROTO.MSG_MAP_WAY, PROTO.pack_map_way([(37.5665, 126.9780), (37.5680, 126.9790)]))
    PROTO.send_frame(s2, PROTO.MSG_CLIENT_STATUS, PROTO.pack_client_status(PROTO.CLIENT_STATUS_AR_READY))

    art_cache = {}
    kind, payload = PROTO.read_frame(s2)
    assert kind == PROTO.MSG_MEDIA_ART
    ah, am, ab = PROTO.unpack_media_art(payload)
    art_cache[ah] = (am, ab)

    kind, payload = PROTO.read_frame(s2)
    assert kind == PROTO.MSG_SNAPSHOT
    dec_state, dec_meta = PROTO.snapshot_from_payload(payload, art_cache=art_cache)
    assert dec_meta["display_mode"] == 5 and dec_meta["is_onroad"] is True
    assert dec_state.speed_kph == pytest.approx(82.5)
    assert dec_state.phone_media is not None and dec_state.phone_media.art_base64 == "AAAA"
    assert dec_state.route_guidance == guidance
    assert isinstance(dec_state.ar, AR.ArInput) and dec_state.ar.frame_id == 7

    kind, payload = PROTO.read_frame(s2)
    assert kind == PROTO.MSG_ROAD_HEVC
    fid, t_eof, w, h, key, flags, data = PROTO.unpack_road_hevc(payload)
    assert (fid, w, h, key, flags) == (7, 1344, 760, True, 8)
    assert t_eof == pytest.approx(55.5) and data.startswith(b"\x00\x00\x00\x01")

    kind, payload = PROTO.read_frame(s2)
    assert kind == PROTO.MSG_MAP_HERE
    assert PROTO.unpack_map_here(payload) == pytest.approx((55.5, 37.5665, 126.9780, 90.0, 22.0))

    kind, payload = PROTO.read_frame(s2)
    assert kind == PROTO.MSG_MAP_WAY
    assert PROTO.unpack_map_way(payload) == [(37.5665, 126.9780), (37.5680, 126.9790)]

    kind, payload = PROTO.read_frame(s1)
    assert kind == PROTO.MSG_CLIENT_STATUS
    assert PROTO.unpack_client_status(payload) == PROTO.CLIENT_STATUS_AR_READY
  finally:
    s1.close()
    s2.close()


def test_jetson_road_video_hub_session_and_map():
  from jetson_road_video import JetsonRoadVideoHub

  hub = JetsonRoadVideoHub()
  hub.push_clock(100.0, 250.0)
  assert hub.shift == pytest.approx(150.0)
  hub.push_map_here(100.0, 37.5665, 126.9780, 45.0, 10.0)
  hub.push_map_way([(37.5665, 126.9780), (37.5690, 126.9800)])
  assert hub.map.at is not None and len(hub.map.route) == 2

  session = hub.attach(pictures=True)
  assert session.shift == pytest.approx(150.0)
  assert session.map is hub.map
  session.close()
  assert session.failed is True
  assert hub.failed is False, "closing a display session must not tear down the receiver hub"
  hub.close()


def test_jetlink_composite_usb_net_detection(tmp_path, monkeypatch):
  from jetlink.comma import gadget

  mode_file = tmp_path / "jetlink-gadget-mode"
  fake_gadget = tmp_path / "jetlink"
  fake_ncm = fake_gadget / "configs" / "c.1" / gadget.NET_FUNCTION
  fake_ncm.parent.mkdir(parents=True)
  monkeypatch.setattr(gadget, "GADGET_MODE", mode_file)
  monkeypatch.setattr(gadget, "GADGET_PATH", fake_gadget)

  # Composite usb+net: has NCM network function, NOT iOS cable mode!
  fake_ncm.mkdir()
  mode_file.write_text("usb+net\n")
  assert gadget.has_net_function() is True
  assert gadget.built_for_ios() is False

  # Pure iOS mode
  mode_file.write_text("ios\n")
  assert gadget.has_net_function() is True
  assert gadget.built_for_ios() is True

  # Plain USB (no NCM)
  fake_ncm.rmdir()
  mode_file.write_text("usb\n")
  assert gadget.has_net_function() is False
  assert gadget.built_for_ios() is False


def test_lxxnatic_keys_usb_net():
  from openpilot import jetlink_adapter

  cls = jetlink_adapter._adapter_class()
  usb_net = cls.KEYS.usb_net

  class StubParams:
    def __init__(self, vals):
      self.vals = vals

    def get_int(self, key):
      return self.vals.get(key)

  assert usb_net(StubParams({"ClusterHud": 1, "ClusterHudDisplayMode": 4})) is True
  assert usb_net(StubParams({"ClusterHud": 2, "ClusterHudDisplayMode": 5})) is True
  assert usb_net(StubParams({"ClusterHud": 1, "ClusterHudDisplayMode": None})) is True
  assert usb_net(StubParams({"ClusterHud": 1, "ClusterHudDisplayMode": 0})) is False
  assert usb_net(StubParams({"ClusterHud": 0, "ClusterHudDisplayMode": 4})) is False


def test_jetson_resolve_frame_theme_and_brightness(monkeypatch):
  import importlib.util

  monkeypatch.setitem(sys.modules, "openpilot.common.params", types.SimpleNamespace(Params=object))
  spec = importlib.util.spec_from_file_location("_jetson_cluster_test", ROOT / "selfdrive" / "carrot" / "jetson_cluster.py")
  mod = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(mod)

  noon_kst = 1_767_322_800  # 2026-01-02 12:00 KST
  night_kst = 1_767_351_600  # 2026-01-02 20:00 KST
  # Mode 0 ("auto") follows KST 06:00/18:00 even when sensor differs
  assert mod._resolve_frame_theme_and_brightness({"theme": "auto"}, True, now=noon_kst) == ("light", 60)
  assert mod._resolve_frame_theme_and_brightness({"theme": 0}, False, now=night_kst) == ("dark", 20)
  # Mode 3 ("sensor") follows ambient_dark and falls back to KST when None
  assert mod._resolve_frame_theme_and_brightness({"theme": "sensor"}, True, now=noon_kst) == ("dark", 20)
  assert mod._resolve_frame_theme_and_brightness({"theme": 3}, False, now=night_kst) == ("light", 60)
  assert mod._resolve_frame_theme_and_brightness({"theme": "sensor"}, None, now=noon_kst) == ("light", 60)
  assert mod._resolve_frame_theme_and_brightness({"theme": 3}, None, now=night_kst) == ("dark", 20)
  # Manual dark/light lock
  assert mod._resolve_frame_theme_and_brightness({"theme": "dark"}, False, now=noon_kst) == ("dark", 20)
  assert mod._resolve_frame_theme_and_brightness({"theme": "light"}, True, now=night_kst) == ("light", 60)


def test_live_source_ambient_dark_from_camera_exposure(monkeypatch):
  import cluster_config as CFG
  import cluster_live as LIVE

  class StubSM(dict):
    def __init__(self, exposure: float, alive: bool = True, valid: bool = True):
      super().__init__({"wideRoadCameraState": types.SimpleNamespace(exposureValPercent=exposure)})
      self.alive = {"wideRoadCameraState": alive}
      self.valid = {"wideRoadCameraState": valid}
      self.updated = {}
      self.logMonoTime = {}

    def update(self, _timeout_ms: int = 0) -> None:
      pass

  clock = [10.0]
  monkeypatch.setattr(LIVE.time, "monotonic", lambda: clock[0])

  source = object.__new__(LIVE.OpenpilotLiveSource)
  source.services = []
  source.timeout_ms = 0
  source.sm = StubSM(5.0)
  source._ambient_theme = CFG.AmbientThemeDetector()
  source._update_current_speed = lambda: None
  source._with_phone_media = lambda state: state
  source._with_route_guidance = lambda state: state
  source._with_debug_state = lambda state: state
  source._standby_state = LIVE.standby_state()
  source.profile_enabled = False
  source._profile_samples = []

  source.update()
  assert source.ambient_dark() is False
  assert source.ambient_exposure_percent() == pytest.approx(5.0)
  assert source._camera_brightness_percent() is not None

  # Sustained high exposure switches live source to dark
  source.sm["wideRoadCameraState"].exposureValPercent = 40.0
  for _ in range(25):
    clock[0] += 0.2
    source.update()
  assert source.ambient_dark() is True

  # Invalid camera state immediately keeps last decision within stale_seconds, resets after
  source.sm.valid["wideRoadCameraState"] = False
  assert source._camera_exposure_percent() is None
  clock[0] += 5.0
  source.update()
  assert source.ambient_dark() is True
  clock[0] += 11.0
  source.update()
  assert source.ambient_dark() is None


def test_live_source_vehicle_light_priority_over_camera_exposure(monkeypatch, tmp_path):
  import importlib.util
  import cluster_config as CFG
  import cluster_live as LIVE
  from vehicle_light_sensor import VehicleCanLightDecoder, VehicleLightThemeDetector

  monkeypatch.setitem(sys.modules, "openpilot.common.params", types.SimpleNamespace(Params=object))
  jc_spec = importlib.util.spec_from_file_location("_jetson_cluster_prio_test", ROOT / "selfdrive" / "carrot" / "jetson_cluster.py")
  jc_mod = importlib.util.module_from_spec(jc_spec)
  jc_spec.loader.exec_module(jc_mod)

  class StubSM(dict):
    def __init__(self, exposure: float):
      super().__init__({"wideRoadCameraState": types.SimpleNamespace(exposureValPercent=exposure)})
      self.alive = {"wideRoadCameraState": True}
      self.valid = {"wideRoadCameraState": True}
      self.updated = {}
      self.logMonoTime = {}

    def update(self, _timeout_ms: int = 0) -> None:
      pass

  clock = [100.0]
  monkeypatch.setattr(LIVE.time, "monotonic", lambda: clock[0])

  shm_path = tmp_path / "lxxnatic-vehicle-light.json"
  decoder = VehicleCanLightDecoder(brand="hyundai", is_canfd=True, shm_path=shm_path)

  source = object.__new__(LIVE.OpenpilotLiveSource)
  source.services = []
  source.timeout_ms = 0
  source.sm = StubSM(2.0)  # Very bright camera exposure (would pick light)
  source._ambient_theme = CFG.AmbientThemeDetector()
  source._vehicle_light = VehicleLightThemeDetector(shm_path=shm_path, shm_poll_seconds=0.0)
  source._direct_can_light_decoder = None
  source._update_current_speed = lambda: None
  source._with_phone_media = lambda state: state
  source._with_route_guidance = lambda state: state
  source._with_debug_state = lambda state: state
  source._standby_state = LIVE.standby_state()
  source.profile_enabled = False
  source._profile_samples = []

  noon_kst = 1_767_322_800  # 2026-01-02 12:00 KST

  # Vehicle sensor says dark -> overrides bright camera (2.0%) -> ("dark", 20)
  b_dark = bytearray(8)
  b_dark[2] = 0x08  # BE bit 19 = 1 (IS_DARK=1)
  b_dark[3] = 280 & 0xFF
  b_dark[4] = (280 >> 8) & 0x03  # LE 10-bit LIGHT_LEVEL=280 (valid range 256..1022)
  decoder.update_message(0x41C, bytes(b_dark), src=0, now=clock[0])
  decoder.publish_shm_if_needed(now=clock[0])
  source.update()
  assert source.ambient_dark() is True
  assert source.ambient_sensor_summary() == "vehicle hyundai_canfd:LIGHT_SENSOR(0x41c) level=280"
  assert jc_mod._resolve_frame_theme_and_brightness({"theme": 3}, source.ambient_dark(), now=noon_kst) == ("dark", 20)

  # Vehicle sensor says light -> overrides dark camera (40.0%) -> ("light", 60)
  source.sm["wideRoadCameraState"].exposureValPercent = 40.0
  b_light = bytearray(8)
  b_light[2] = 0x00  # IS_DARK=0
  b_light[3] = 520 & 0xFF
  b_light[4] = (520 >> 8) & 0x03  # LE 10-bit LIGHT_LEVEL=520
  decoder.update_message(0x41C, bytes(b_light), src=0, now=clock[0])
  decoder.publish_shm_if_needed(now=clock[0])
  for _ in range(15):
    clock[0] += 0.2
    source.update()
  assert source.ambient_dark() is False
  assert jc_mod._resolve_frame_theme_and_brightness({"theme": 3}, source.ambient_dark(), now=noon_kst) == ("light", 60)

  # Vehicle sensor becomes stale (>10s) -> falls back to camera exposure (40.0% -> dark)
  clock[0] += 11.0
  source.update()
  assert source._vehicle_light.is_dark is None
  assert source.ambient_dark() is True
  assert source.ambient_sensor_summary().startswith("camera exp=")

  # Camera also becomes invalid & stale (>10s) -> None (KST fallback)
  source.sm.valid["wideRoadCameraState"] = False
  clock[0] += 11.0
  source.update()
  assert source.ambient_dark() is None
  assert source.ambient_sensor_summary() is None
  assert jc_mod._resolve_frame_theme_and_brightness({"theme": 3}, source.ambient_dark(), now=noon_kst) == ("light", 60)


def test_hud_publisher_sensor_theme_snapshot_roundtrip():
  import cluster_config as CFG
  import cluster_live as LIVE
  from tools.jetlink import hud_protocol

  noon_kst = 1_767_322_800  # 2026-01-02 12:00 KST
  night_kst = 1_767_351_600  # 2026-01-02 20:00 KST
  state = LIVE.standby_state()

  for ambient_dark, wall_now, expected in (
    (True, noon_kst, 1),
    (False, night_kst, 2),
    (None, noon_kst, 2),
    (None, night_kst, 1),
  ):
    settings = dict(hud_protocol.PARAM_DEFAULTS)
    settings["ClusterHudTheme"] = 3
    if CFG.normalize_cluster_theme_mode(settings.get("ClusterHudTheme", 0)) == "sensor":
      resolved = CFG.current_cluster_theme("sensor", now=wall_now, ambient_dark=ambient_dark)
      settings["ClusterHudTheme"] = 1 if resolved.is_dark else 2
    payload, artwork = hud_protocol.encode_snapshot(state, settings, wall_now)
    assert artwork == b""
    _, decoded_params, decoded_wall, _, _ = hud_protocol.decode_snapshot(hud_protocol.HEADER.pack(0.01) + payload)
    assert decoded_params["ClusterHudTheme"] == expected
    assert decoded_wall == float(wall_now)


def test_process_config_single_jetlinkd_per_device(monkeypatch):
  import importlib.util

  class _StubProc:
    def __init__(self, name, *args, enabled=True, **kwargs):
      self.name = name
      self.args = args
      self.enabled = enabled
      self.kwargs = kwargs

  class _NativeProc(_StubProc):
    pass

  class _PythonProc(_StubProc):
    pass

  class _DaemonProc(_StubProc):
    pass

  fake_cereal = types.ModuleType("cereal")
  fake_cereal.car = types.SimpleNamespace(CarParams=object)
  fake_params = types.ModuleType("openpilot.common.params")
  fake_params.Params = object
  fake_parked = types.ModuleType("openpilot.system.manager.parked_model")
  fake_parked.offroad_or_requested = lambda *a, **k: False
  fake_process = types.ModuleType("openpilot.system.manager.process")
  fake_process.NativeProcess = _NativeProc
  fake_process.PythonProcess = _PythonProc
  fake_process.DaemonProcess = _DaemonProc

  monkeypatch.setitem(sys.modules, "cereal", fake_cereal)
  monkeypatch.setitem(sys.modules, "openpilot.common.params", fake_params)
  monkeypatch.setitem(sys.modules, "openpilot.system.manager.parked_model", fake_parked)
  monkeypatch.setitem(sys.modules, "openpilot.system.manager.process", fake_process)

  for device_type, expected_cls in (("mici", _NativeProc), ("tizi", _PythonProc)):
    fake_hw = types.ModuleType("openpilot.system.hardware")
    fake_hw.HARDWARE = types.SimpleNamespace(get_device_type=lambda dt=device_type: dt)
    fake_hw.PC = False
    fake_hw.TICI = True
    monkeypatch.setitem(sys.modules, "openpilot.system.hardware", fake_hw)

    spec = importlib.util.spec_from_file_location(
      f"_process_config_test_{device_type}", ROOT / "system" / "manager" / "process_config.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    assert len(mod.procs) == len(mod.managed_processes)
    entry = mod.managed_processes["jetlinkd"]
    assert isinstance(entry, expected_cls)
    assert entry.enabled is True
    if device_type == "tizi":
      assert entry.args[0] == "selfdrive.modeld.jetlink.daemon"


def test_turzx_jpeg_resize_and_rotate_180(monkeypatch):
  import io
  from PIL import Image
  from cluster_usb_display import TuringUsbDisplay

  def _fail_turbojpeg(*_args, **_kwargs):
    raise AssertionError("auto turbojpeg must be bypassed when resize or rotation is needed")

  fake_turbojpeg = types.ModuleType("turbojpeg")
  fake_turbojpeg.TurboJPEG = _fail_turbojpeg
  fake_turbojpeg.compress = _fail_turbojpeg
  monkeypatch.setitem(sys.modules, "turbojpeg", fake_turbojpeg)

  display = TuringUsbDisplay()
  display.landscape_width = 1920
  display.landscape_height = 462

  frame = np.zeros((1920, 480, 4), dtype=np.uint8)
  frame[:, :, 3] = 255
  frame[0:40, 0:40, 0] = 255  # bright red block at top-left

  monkeypatch.setenv("JETSON_HUD_ROTATE", "0")
  jpeg_normal = display.encode_jpeg(frame.tobytes(), 480, 1920)
  img_normal = Image.open(io.BytesIO(jpeg_normal))
  assert img_normal.size == (462, 1920)
  r_tl, _, b_tl = img_normal.getpixel((10, 10))
  r_br, _, b_br = img_normal.getpixel((451, 1909))
  assert r_tl > 200 and b_tl < 40
  assert r_br < 40

  monkeypatch.setenv("JETSON_HUD_ROTATE", "180")
  jpeg_rot = display.encode_jpeg(frame.tobytes(), 480, 1920)
  img_rot = Image.open(io.BytesIO(jpeg_rot))
  assert img_rot.size == (462, 1920)
  r_tl2, _, _ = img_rot.getpixel((10, 10))
  r_br2, _, b_br2 = img_rot.getpixel((451, 1909))
  assert r_tl2 < 40
  assert r_br2 > 200 and b_br2 < 40


def test_jetson_road_video_unpack_strips_uv_stride_padding():
  from jetson_road_video import _unpack_yuv420p_planes

  y_plane = np.full((768, 1344), 0x40, dtype=np.uint8)
  y_plane[760:, :] = 0xFF
  u_plane = np.full((384, 704), 0x80, dtype=np.uint8)
  u_plane[:, 672:] = 0xFF
  u_plane[380:, :] = 0xFF
  v_plane = np.full((384, 704), 0x80, dtype=np.uint8)
  v_plane[:, 672:] = 0xFF
  v_plane[380:, :] = 0xFF

  luma, (y_bytes, u_bytes, v_bytes), strides = _unpack_yuv420p_planes(
    y_plane.tobytes(), u_plane.tobytes(), v_plane.tobytes(), 1344, 704, 704, (1344, 760)
  )
  assert luma.shape == (760, 1344)
  assert luma.flags.c_contiguous
  assert strides == (1344, 672, 672)
  assert len(y_bytes) == 1344 * 760 and set(y_bytes) == {0x40}
  assert len(u_bytes) == 672 * 380 and set(u_bytes) == {0x80}
  assert len(v_bytes) == 672 * 380 and set(v_bytes) == {0x80}


def test_jetson_cluster_host_ffmpeg_encoder_probe_and_fallback(monkeypatch):
  import importlib.util
  import subprocess

  if importlib.util.find_spec("cluster_renderer") is None:
    fake_renderer = types.ModuleType("cluster_renderer")
    fake_renderer.ClusterUiRenderer = object
    monkeypatch.setitem(sys.modules, "cluster_renderer", fake_renderer)
  else:
    try:
      import cluster_renderer  # noqa: F401
    except Exception:
      fake_renderer = types.ModuleType("cluster_renderer")
      fake_renderer.ClusterUiRenderer = object
      monkeypatch.setitem(sys.modules, "cluster_renderer", fake_renderer)

  spec = importlib.util.spec_from_file_location("_jetson_cluster_host_test", JETSON_TOOLS / "jetson_cluster_host.py")
  mod = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(mod)

  monkeypatch.setattr(
    subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a[0], 0, stdout=" V....D libx264  H.264\n")
  )
  assert mod._ffmpeg_has_encoder("ffmpeg", "libx264") is True

  monkeypatch.setattr(
    subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a[0], 0, stdout=" V....D libx264rgb  H.264 RGB\n")
  )
  assert mod._ffmpeg_has_encoder("ffmpeg", "libx264") is False

  monkeypatch.setattr(
    subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a[0], 1, stdout=" V....D libx264  H.264\n")
  )
  assert mod._ffmpeg_has_encoder("ffmpeg", "libx264") is False

  def _raise_oserror(*_a, **_k):
    raise OSError("ffmpeg not found")

  monkeypatch.setattr(subprocess, "run", _raise_oserror)
  assert mod._ffmpeg_has_encoder("ffmpeg", "libx264") is False

  class _FailH264:
    def __init__(self, *args, **kwargs):
      raise AssertionError("H264UsbPipeline must not be instantiated when libx264 is absent")

  class _StubJpeg:
    def __init__(self, usb_display):
      self.usb_display = usb_display
      self.started = False

    def start(self):
      self.started = True

  monkeypatch.setattr(mod, "_ffmpeg_has_encoder", lambda *_a: False)
  monkeypatch.setattr(mod, "H264UsbPipeline", _FailH264)
  monkeypatch.setattr(mod, "AsyncJpegUsbPipeline", _StubJpeg)

  dummy_display = object()
  codec, h264, jpeg = mod._open_usb_output(dummy_display, "h264", 20)
  assert codec == "jpeg"
  assert h264 is None
  assert isinstance(jpeg, _StubJpeg) and jpeg.started is True and jpeg.usb_display is dummy_display
