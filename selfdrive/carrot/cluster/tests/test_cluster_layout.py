import math

from selfdrive.carrot.cluster.cluster_config import (
  AmbientThemeDetector,
  cluster_theme_brightness_percent,
  current_cluster_theme,
  kst_clock_text_12h,
  normalize_cluster_theme_mode,
)
from selfdrive.carrot.cluster.cluster_layout import (
  ambient_bsm_edges,
  ambient_power_gauge,
  extrapolated_media_position_ms,
  fitted_text_size,
  leftward_loop_marquee_offset,
  smooth_bsm_opacity,
  smooth_ambient_accel,
)


def test_cluster_theme_brightness_uses_fixed_dark_and_light_levels():
  assert cluster_theme_brightness_percent("dark") == 20
  assert cluster_theme_brightness_percent("light") == 60


def test_cluster_theme_brightness_auto_switches_on_kst_schedule():
  assert cluster_theme_brightness_percent("auto", 1_767_301_140) == 20  # 2026-01-02 05:59 KST
  assert cluster_theme_brightness_percent("auto", 1_767_301_200) == 60  # 2026-01-02 06:00 KST
  assert cluster_theme_brightness_percent("auto", 1_767_344_340) == 60  # 2026-01-02 17:59 KST
  assert cluster_theme_brightness_percent("auto", 1_767_344_400) == 20  # 2026-01-02 18:00 KST


def test_cluster_theme_sensor_mode_and_time_auto_separation():
  assert normalize_cluster_theme_mode(0) == "auto"
  assert normalize_cluster_theme_mode(1) == "dark"
  assert normalize_cluster_theme_mode(2) == "light"
  assert normalize_cluster_theme_mode(3) == "sensor"
  assert normalize_cluster_theme_mode("sensor") == "sensor"
  assert normalize_cluster_theme_mode("ambient") == "sensor"

  noon_kst = 1_767_322_800  # 2026-01-02 12:00 KST
  night_kst = 1_767_351_600  # 2026-01-02 20:00 KST
  # Mode 0 ("auto") strictly follows KST 06:00/18:00 and ignores ambient_dark
  assert current_cluster_theme(0, noon_kst, ambient_dark=True).is_dark is False
  assert cluster_theme_brightness_percent("auto", noon_kst, ambient_dark=True) == 60
  assert current_cluster_theme(0, night_kst, ambient_dark=False).is_dark is True
  assert cluster_theme_brightness_percent("auto", night_kst, ambient_dark=False) == 20
  # Mode 3 ("sensor") follows ambient_dark and falls back to KST when None
  assert current_cluster_theme(3, noon_kst, ambient_dark=True).is_dark is True
  assert cluster_theme_brightness_percent("sensor", noon_kst, ambient_dark=True) == 20
  assert current_cluster_theme(3, night_kst, ambient_dark=False).is_dark is False
  assert cluster_theme_brightness_percent("sensor", night_kst, ambient_dark=False) == 60
  assert current_cluster_theme(3, noon_kst, ambient_dark=None).is_dark is False
  assert current_cluster_theme(3, night_kst, ambient_dark=None).is_dark is True
  # Manual dark/light lock ignores sensor
  assert current_cluster_theme(1, noon_kst, ambient_dark=False).is_dark is True
  assert cluster_theme_brightness_percent("dark", noon_kst, ambient_dark=False) == 20
  assert current_cluster_theme(2, night_kst, ambient_dark=True).is_dark is False
  assert cluster_theme_brightness_percent("light", night_kst, ambient_dark=True) == 60


def test_ambient_theme_detector_init_hysteresis_hold_and_stale():
  det = AmbientThemeDetector()
  # Missing or NaN returns None (KST fallback)
  assert det.update(None, now=0.0) is None
  assert det.update(float("nan"), now=1.0) is None

  # Initial reading decides immediately around init_percent (11%)
  assert det.update(5.0, now=10.0) is False
  det.reset()
  assert det.update(11.0, now=10.0) is True
  det.reset()
  assert det.update(5.0, now=10.0) is False

  # Brief dark blip (< 1.5s hold after crossing 14%) must stay light
  det_short = AmbientThemeDetector()
  assert det_short.update(5.0, now=0.0) is False
  t = 0.0
  for _ in range(6):  # 1.2s at 40%
    t += 0.2
    assert det_short.update(40.0, now=t) is False
  # Now sustain dark until it switches
  states = []
  for _ in range(15):
    t += 0.2
    states.append(det_short.update(40.0, now=t))
  assert states[-1] is True

  # Deadband (8% < exp < 14%) never flips in either direction
  for _ in range(25):
    t += 0.2
    assert det_short.update(11.0, now=t) is True
  det_light = AmbientThemeDetector()
  assert det_light.update(5.0, now=0.0) is False
  t = 0.0
  for _ in range(25):
    t += 0.2
    assert det_light.update(12.0, now=t) is False

  # Sustained bright switches dark -> light only after hold
  t = 100.0
  det_b = AmbientThemeDetector()
  assert det_b.update(30.0, now=t) is True
  # Short bright flash (1.0s at 0%) stays dark
  for _ in range(5):
    t += 0.2
    assert det_b.update(0.0, now=t) is True
  # Keep dark briefly to clear pending timer, then sustain bright long enough
  for _ in range(5):
    t += 0.2
    assert det_b.update(30.0, now=t) is True
  for _ in range(30):
    t += 0.2
    last = det_b.update(0.0, now=t)
  assert last is False

  # Short sensor dropout (<= 10s) holds last decision; prolonged dropout (> 10s) resets to None
  assert det_b.update(None, now=t + 5.0) is False
  assert det_b.update(float("nan"), now=t + 9.0) is False
  assert det_b.update(None, now=t + 10.5) is None


def _pack_can_msg(address: int, dat: bytes, src: int = 0):
  import types

  return types.SimpleNamespace(address=address, dat=dat, src=src)


def _with_hkg_crc16(address: int, body_after_crc: bytes) -> bytes:
  from selfdrive.carrot.cluster.vehicle_light_sensor import hkg_canfd_crc16

  raw = bytearray(b"\x00\x00" + body_after_crc)
  crc = hkg_canfd_crc16(address, bytes(raw))
  raw[0:2] = crc.to_bytes(2, "little")
  return bytes(raw)


def _set_le_bits(buf: bytearray, start: int, length: int, value: int) -> None:
  val = int.from_bytes(buf, "little")
  mask = ((1 << length) - 1) << start
  val = (val & ~mask) | ((value << start) & mask)
  buf[:] = val.to_bytes(len(buf), "little")


def _set_be_bits(buf: bytearray, start: int, length: int, value: int) -> None:
  bit = start
  for i in range(length):
    shift = length - 1 - i
    bval = (value >> shift) & 1
    byte_idx = bit // 8
    bit_idx = bit % 8
    if bval:
      buf[byte_idx] |= 1 << bit_idx
    else:
      buf[byte_idx] &= ~(1 << bit_idx)
    bit = bit + 15 if bit_idx == 0 else bit - 1


def test_vehicle_can_light_decoder_hyundai_canfd_priority_and_crc():
  from selfdrive.carrot.cluster.vehicle_light_sensor import VehicleCanLightDecoder

  dec = VehicleCanLightDecoder(brand="hyundai", is_canfd=True)

  # 0x11A FR_CMR_01_10ms: HBA_SysOptSta=0, iHBAref_ILLAmbtSta=0 (Bright) ignored until dark seen
  b11a_base = bytearray(16)
  _set_le_bits(b11a_base, 24, 2, 0)
  _set_le_bits(b11a_base, 37, 2, 0)
  f11a_base = _with_hkg_crc16(0x11A, bytes(b11a_base[2:]))
  assert dec.update_message(0x11A, f11a_base, src=0, now=1.0) is None

  # Invalid CRC on 0x11A rejected
  b11a_dark = bytearray(16)
  _set_le_bits(b11a_dark, 24, 2, 0)
  _set_le_bits(b11a_dark, 37, 2, 1)
  bad_crc = bytearray(_with_hkg_crc16(0x11A, bytes(b11a_dark[2:])))
  bad_crc[0] ^= 0xFF
  assert dec.update_message(0x11A, bytes(bad_crc), src=4, now=1.1) is None

  # Valid CRC 0x11A dark (Red Panda bus offset src=4 accepted; loopback src=128 ignored)
  f11a_dark = _with_hkg_crc16(0x11A, bytes(b11a_dark[2:]))
  assert dec.update_message(0x11A, f11a_dark, src=128, now=1.2) is None
  r = dec.update_message(0x11A, f11a_dark, src=4, now=1.2)
  assert r is not None and r.is_dark is True and r.priority == 20

  # After seeing dark once on 0x11A, amb=0 (bright) is accepted even if HBA_SysOptSta==0
  r = dec.update_message(0x11A, f11a_base, src=4, now=1.5)
  assert r is not None and r.is_dark is False

  # 0x11A with HBA_SysOptSta=1 accepts amb=0 directly on a fresh decoder
  dec_hba = VehicleCanLightDecoder(brand="hyundai", is_canfd=True)
  b11a_hba = bytearray(16)
  _set_le_bits(b11a_hba, 24, 2, 1)
  _set_le_bits(b11a_hba, 37, 2, 0)
  f11a_hba = _with_hkg_crc16(0x11A, bytes(b11a_hba[2:]))
  r_hba = dec_hba.update_message(0x11A, f11a_hba, src=2, now=1.0)
  assert r_hba is not None and r_hba.is_dark is False

  # 0x2BA FR_CMR_04_40ms: IFSref_FR_CMR_Sta must be 1 and CRC valid
  b2ba = bytearray(32)
  _set_le_bits(b2ba, 24, 2, 0)
  _set_le_bits(b2ba, 30, 2, 1)
  assert dec.update_message(0x2BA, _with_hkg_crc16(0x2BA, bytes(b2ba[2:])), src=2, now=2.0) is None
  _set_le_bits(b2ba, 24, 2, 1)
  f2ba_dark = _with_hkg_crc16(0x2BA, bytes(b2ba[2:]))
  dec.update_can_list([[_pack_can_msg(0x2BA, f2ba_dark, src=6)]], now=2.0)
  # Lower-priority 0x2BA (15) does NOT override fresh 0x11A (20) within 3s hold
  assert dec.latest is not None and dec.latest.source == "hyundai_canfd:FR_CMR_01(0x11a)"
  # After >3s hold expires, 0x2BA takes over
  dec.update_can_list([[_pack_can_msg(0x2BA, f2ba_dark, src=6)]], now=5.0)
  assert dec.latest is not None and dec.latest.source == "hyundai_canfd:FR_CMR_04(0x2ba)" and dec.latest.is_dark is True

  # 0x41C LIGHT_SENSOR (priority 30, is_lamp_state=True) overrides 0x11A/0x2BA;
  # all-zero and invalid LIGHT_LEVEL (0, 255, 1023) are rejected.
  assert dec.update_message(0x41C, bytes(8), src=0, now=5.1) is None
  for invalid_lvl in (0, 255, 1023):
    b_inv = bytearray(8)
    _set_be_bits(b_inv, 19, 1, 1)
    _set_le_bits(b_inv, 24, 10, invalid_lvl)
    assert dec.update_message(0x41C, bytes(b_inv), src=0, now=5.15) is None
  assert dec.latest.source == "hyundai_canfd:FR_CMR_04(0x2ba)"

  b41c = bytearray(8)
  _set_be_bits(b41c, 19, 1, 1)
  _set_le_bits(b41c, 24, 10, 280)
  dec.update_message(0x41C, bytes(b41c), src=0, now=5.2)
  assert dec.latest is not None
  assert dec.latest.source == "hyundai_canfd:LIGHT_SENSOR(0x41c)"
  assert dec.latest.is_dark is True
  assert dec.latest.raw_level == 280.0
  assert dec.latest.is_lamp_state is True

  b41c_light = bytearray(8)
  _set_be_bits(b41c_light, 19, 1, 0)
  _set_le_bits(b41c_light, 24, 10, 610)
  dec.update_message(0x41C, bytes(b41c_light), src=0, now=5.5)
  assert dec.latest.is_dark is False and dec.latest.raw_level == 610.0

  # Lower-priority 0x11A does not override fresh 0x41C within 3s
  dec.update_message(0x11A, f11a_dark, src=4, now=6.0)
  assert dec.latest.source == "hyundai_canfd:LIGHT_SENSOR(0x41c)" and dec.latest.is_dark is False

  # 0x41A IBU_HEADLAMP_41A: unconfirmed LOW_BEAM_ON=0 (prio 25) does NOT override fresh 0x41C (prio 30)
  b41a_off = bytearray(8)
  b41a_off[0] = 0x01  # non-zero payload so any(dat) is True
  r_41a_off = dec.update_message(0x41A, bytes(b41a_off), src=0, now=6.1)
  assert r_41a_off is not None and r_41a_off.priority == 25 and r_41a_off.is_dark is False
  assert dec.latest.source == "hyundai_canfd:LIGHT_SENSOR(0x41c)"

  # On a fresh decoder without 0x41C, unconfirmed 0x41A (prio 25) beats 0x11A (prio 20)
  dec_no41c = VehicleCanLightDecoder(brand="hyundai", is_canfd=True)
  dec_no41c.update_message(0x11A, f11a_dark, src=4, now=1.0)
  dec_no41c.update_message(0x41A, bytes(b41a_off), src=0, now=1.1)
  assert dec_no41c.latest is not None
  assert dec_no41c.latest.source == "hyundai_canfd:IBU_HEADLAMP(0x41a)"
  assert dec_no41c.latest.is_dark is False and dec_no41c.latest.is_lamp_state is True

  # Once 0x41A sees LOW_BEAM_ON=1 (bit 46), it latches confirmed (prio 40) and overrides 0x41C
  b41a_on = bytearray(8)
  _set_le_bits(b41a_on, 46, 1, 1)
  dec.update_message(0x41A, bytes(b41a_on), src=0, now=6.2)
  assert dec.latest.source == "hyundai_canfd:IBU_HEADLAMP(0x41a)"
  assert dec.latest.is_dark is True and dec.latest.priority == 40 and dec.latest.is_lamp_state is True
  # Confirmed 0x41A=OFF also stays prio 40 and overrides 0x41C=DARK
  dec.update_message(0x41C, bytes(b41c), src=0, now=6.3)
  assert dec.latest.source == "hyundai_canfd:IBU_HEADLAMP(0x41a)" and dec.latest.is_dark is True
  dec.update_message(0x41A, bytes(b41a_off), src=0, now=6.4)
  assert dec.latest.source == "hyundai_canfd:IBU_HEADLAMP(0x41a)"
  assert dec.latest.is_dark is False and dec.latest.priority == 40

  # 0x4F2 LAMP_MONITOR_4F2 (prio 45): reject (0, 0) and (1, 1); accept mutually exclusive bits 44/45
  b4f2_00 = bytearray(8)
  assert dec.update_message(0x4F2, bytes(b4f2_00), src=0, now=6.5) is None
  b4f2_11 = bytearray(8)
  _set_le_bits(b4f2_11, 44, 1, 1)
  _set_le_bits(b4f2_11, 45, 1, 1)
  assert dec.update_message(0x4F2, bytes(b4f2_11), src=0, now=6.5) is None

  b4f2_night = bytearray(8)
  _set_le_bits(b4f2_night, 45, 1, 1)  # NIGHT_LOWBEAM_MODE=1, DAYTIME_DRL_MODE=0
  dec.update_message(0x4F2, bytes(b4f2_night), src=0, now=6.6)
  assert dec.latest.source == "hyundai_canfd:LAMP_MONITOR(0x4f2)"
  assert dec.latest.is_dark is True and dec.latest.priority == 45 and dec.latest.is_lamp_state is True

  # 0x41A cannot override fresh 0x4F2
  dec.update_message(0x41A, bytes(b41a_off), src=0, now=6.7)
  assert dec.latest.source == "hyundai_canfd:LAMP_MONITOR(0x4f2)" and dec.latest.is_dark is True

  b4f2_day = bytearray(8)
  _set_le_bits(b4f2_day, 44, 1, 1)  # DAYTIME_DRL_MODE=1, NIGHT_LOWBEAM_MODE=0
  dec.update_message(0x4F2, bytes(b4f2_day), src=0, now=6.8)
  assert dec.latest.source == "hyundai_canfd:LAMP_MONITOR(0x4f2)"
  assert dec.latest.is_dark is False and dec.latest.priority == 45


def test_vehicle_can_light_decoder_other_brands():
  from selfdrive.carrot.cluster.vehicle_light_sensor import VehicleCanLightDecoder

  # Hyundai Classic CAN: CGW2 (0x553) fallback vs CGW1 (0x541) actual headlamp state
  hk = VehicleCanLightDecoder(brand="hyundai", is_canfd=False)
  cgw2 = bytearray(8)
  _set_le_bits(cgw2, 54, 1, 1)  # AutoLightOption
  _set_le_bits(cgw2, 16, 1, 1)  # AutoLightValue = dark
  _set_le_bits(cgw2, 20, 1, 1)  # AvTail = on
  hk.update_message(0x553, bytes(cgw2), src=0, now=1.0)
  assert hk.latest is not None
  assert hk.latest.source == "hyundai_can:CGW2_AUTOLIGHT(0x553)"
  assert hk.latest.is_dark is True and hk.latest.priority == 25 and hk.latest.is_lamp_state is False

  # CGW1 with HeadLampLow=0/HeadLampHigh=0 overrides CGW2 AutoLightValue/AvTail
  cgw1 = bytearray(8)
  hk.update_message(0x541, bytes(cgw1), src=0, now=1.1)
  assert hk.latest.source == "hyundai_can:CGW1_HEADLAMP(0x541)"
  assert hk.latest.is_dark is False and hk.latest.priority == 40 and hk.latest.is_lamp_state is True

  # Subsequent CGW2 with AutoLightValue=1 does NOT override fresh CGW1
  hk.update_message(0x553, bytes(cgw2), src=0, now=1.2)
  assert hk.latest.source == "hyundai_can:CGW1_HEADLAMP(0x541)" and hk.latest.is_dark is False

  _set_le_bits(cgw1, 31, 1, 1)  # HeadLampLow=1
  hk.update_message(0x541, bytes(cgw1), src=0, now=1.4)
  assert hk.latest.source == "hyundai_can:CGW1_HEADLAMP(0x541)" and hk.latest.is_dark is True

  # Toyota LIGHT_STALK (0x622)
  ty = VehicleCanLightDecoder(brand="toyota")
  b622 = bytearray(8)
  _set_be_bits(b622, 29, 1, 1)
  ty.update_message(0x622, bytes(b622), src=0, now=1.0)
  assert ty.latest is not None and ty.latest.is_dark is True and ty.latest.is_lamp_state is True
  b622_off = bytearray(8)
  ty.update_message(0x622, bytes(b622_off), src=0, now=1.5)
  assert ty.latest.is_dark is False

  # VW RLS_01 (0x5A0) lux hysteresis + Licht_vorne_01 (0x658, prio 35 overrides immediately)
  vw = VehicleCanLightDecoder(brand="volkswagen")
  rls_dark = bytearray(8)
  _set_le_bits(rls_dark, 8, 10, 20)  # 120 lux <= 150 -> dark
  vw.update_message(0x5A0, bytes(rls_dark), src=0, now=1.0)
  assert vw.latest is not None and vw.latest.is_dark is True and vw.latest.raw_level == 120.0
  assert vw.latest.is_lamp_state is False
  rls_mid = bytearray(8)
  _set_le_bits(rls_mid, 8, 10, 40)  # 240 lux -> hold dark
  vw.update_message(0x5A0, bytes(rls_mid), src=0, now=1.5)
  assert vw.latest.is_dark is True
  rls_light = bytearray(8)
  _set_le_bits(rls_light, 8, 10, 60)  # 360 lux >= 300 -> light
  vw.update_message(0x5A0, bytes(rls_light), src=0, now=2.0)
  assert vw.latest.is_dark is False
  lv = bytearray(8)
  _set_le_bits(lv, 49, 1, 1)
  vw.update_message(0x658, bytes(lv), src=0, now=2.1)
  assert vw.latest.source == "volkswagen:Licht_vorne_01(0x658)"
  assert vw.latest.is_dark is True and vw.latest.priority == 35 and vw.latest.is_lamp_state is True

  # Ford BCM_Lamp_Stat_FD1 (0x3C3, prio 35) overrides ambient LghtAmb_D_Sns (0x083, prio 25)
  fd = VehicleCanLightDecoder(brand="ford")
  amb_light = bytearray(8)
  _set_be_bits(amb_light, 15, 3, 1)  # Light
  fd.update_message(0x083, bytes(amb_light), src=0, now=1.0)
  assert fd.latest is not None and fd.latest.is_dark is False and fd.latest.priority == 25
  assert fd.latest.is_lamp_state is False
  bcm_low_on = bytearray(8)
  _set_be_bits(bcm_low_on, 4, 1, 1)  # HeadLampLoActv_B_Stat = On
  fd.update_message(0x3C3, bytes(bcm_low_on), src=0, now=1.1)
  assert fd.latest.source == "ford:BCM_Lamp_Stat_FD1(0x3c3)"
  assert fd.latest.is_dark is True and fd.latest.priority == 35 and fd.latest.is_lamp_state is True
  bcm_off = bytearray(8)
  fd.update_message(0x3C3, bytes(bcm_off), src=0, now=1.2)
  assert fd.latest.is_dark is False

  # GM Body_Info_FOB (0x310) len==6 only (2-byte ASCMHeadlight ignored)
  gm = VehicleCanLightDecoder(brand="gm")
  assert gm.update_message(0x310, b"\x42\x04", src=0, now=1.0) is None
  gm_night = bytearray(6)
  _set_be_bits(gm_night, 5, 1, 0)  # valid
  _set_be_bits(gm_night, 7, 2, 1)  # Night
  gm.update_message(0x310, bytes(gm_night), src=0, now=1.1)
  assert gm.latest is not None and gm.latest.is_dark is True and gm.latest.is_lamp_state is True
  gm_day = bytearray(6)
  _set_be_bits(gm_day, 5, 1, 0)
  _set_be_bits(gm_day, 7, 2, 2)  # Day
  gm.update_message(0x310, bytes(gm_day), src=0, now=1.2)
  assert gm.latest.is_dark is False


def test_vehicle_light_detector_shm_roundtrip_and_debounce(tmp_path):
  import json
  from selfdrive.carrot.cluster.vehicle_light_sensor import (
    VehicleCanLightDecoder,
    VehicleLightReading,
    VehicleLightThemeDetector,
    read_vehicle_light_shm,
  )

  shm_path = tmp_path / "lxxnatic-vehicle-light.json"
  dec = VehicleCanLightDecoder(brand="hyundai", is_canfd=True, shm_path=shm_path)
  det = VehicleLightThemeDetector(shm_path=shm_path, shm_poll_seconds=0.0)

  # Missing file returns None
  assert det.update_from_shm(now=10.0) is None

  # First valid reading latches immediately; SHM JSON includes is_lamp_state & seen_sources
  b_light = bytearray(8)
  _set_be_bits(b_light, 19, 1, 0)
  _set_le_bits(b_light, 24, 10, 500)
  dec.update_message(0x41C, bytes(b_light), src=0, now=10.0)
  assert dec.publish_shm_if_needed(now=10.0) is True
  assert dec.publish_shm_if_needed(now=10.5) is False  # rate-limited heartbeat
  doc = json.loads(shm_path.read_text(encoding="utf-8"))
  assert doc["is_lamp_state"] is True
  assert doc["seen_sources"] == ["hyundai_canfd:LIGHT_SENSOR(0x41c)"]
  assert det.update_from_shm(now=10.1) is False
  assert det.summary() == "vehicle hyundai_canfd:LIGHT_SENSOR(0x41c) level=500"

  # Lamp/auto-light state uses fast 0.2s glitch filter for Light -> Dark
  b_dark = bytearray(8)
  _set_be_bits(b_dark, 19, 1, 1)
  _set_le_bits(b_dark, 24, 10, 280)
  dec.update_message(0x41C, bytes(b_dark), src=0, now=11.0)
  assert dec.publish_shm_if_needed(now=11.0) is True
  assert det.update_from_shm(now=11.0) is False
  assert det.update_from_shm(now=11.1) is False
  assert det.update_from_shm(now=11.2) is True

  # Lamp/auto-light state also uses 0.2s glitch filter for Dark -> Light
  dec.update_message(0x41C, bytes(b_light), src=0, now=13.0)
  dec.publish_shm_if_needed(now=13.0)
  assert det.update_from_shm(now=13.0) is True
  assert det.update_from_shm(now=13.1) is True
  assert det.update_from_shm(now=13.2) is False

  # Heartbeat after 1s writes again (still carries mono_time=13.0); >10s stale resets to None
  assert dec.publish_shm_if_needed(now=14.1) is True
  assert det.update_from_shm(now=22.5) is False
  assert det.update_from_shm(now=23.5) is None
  dec.clear_shm()
  assert not shm_path.exists()

  # Non-lamp ambient reading keeps full 1.0s dark / 2.0s light debounce
  det_amb = VehicleLightThemeDetector(shm_poll_seconds=0.0)
  assert det_amb.update_reading(VehicleLightReading(False, "test:amb", 20, mono_time=1.0, is_lamp_state=False), now=1.0) is False
  assert det_amb.update_reading(VehicleLightReading(True, "test:amb", 20, mono_time=2.0, is_lamp_state=False), now=2.0) is False
  assert det_amb.update_reading(VehicleLightReading(True, "test:amb", 20, mono_time=2.8, is_lamp_state=False), now=2.8) is False
  assert det_amb.update_reading(VehicleLightReading(True, "test:amb", 20, mono_time=3.0, is_lamp_state=False), now=3.0) is True
  assert det_amb.update_reading(VehicleLightReading(False, "test:amb", 20, mono_time=4.0, is_lamp_state=False), now=4.0) is True
  assert det_amb.update_reading(VehicleLightReading(False, "test:amb", 20, mono_time=5.8, is_lamp_state=False), now=5.8) is True
  assert det_amb.update_reading(VehicleLightReading(False, "test:amb", 20, mono_time=6.0, is_lamp_state=False), now=6.0) is False

  # Backward compatibility: legacy SHM JSON without is_lamp_state defaults to False
  legacy_shm = tmp_path / "legacy.json"
  legacy_shm.write_text(json.dumps({"is_dark": True, "source": "legacy:src", "mono_time": 10.0}), encoding="utf-8")
  legacy_r = read_vehicle_light_shm(legacy_shm)
  assert legacy_r is not None and legacy_r.is_dark is True and legacy_r.is_lamp_state is False


def test_kst_clock_text_12h_omits_period_and_leading_hour_zero():
  assert kst_clock_text_12h(now=0) == "9:00"
  assert kst_clock_text_12h(now=3 * 60 * 60) == "12:00"
  assert kst_clock_text_12h(now=5 * 60 * 60 + 24 * 60) == "2:24"
  assert kst_clock_text_12h(now=15 * 60 * 60 + 5 * 60) == "12:05"


def test_ambient_power_gauge_maps_accel_to_signed_fill():
  assert ambient_power_gauge(0.0) == ("idle", 0.0)
  assert ambient_power_gauge(2.5) == ("power", 0.5)
  assert ambient_power_gauge(5.0) == ("power", 1.0)
  assert ambient_power_gauge(-10.0) == ("brake", 1.0)


def test_smooth_ambient_accel_filters_noise_and_uses_deadband():
  assert smooth_ambient_accel(0.0, 0.05, 0.1) == 0.0
  first = smooth_ambient_accel(0.0, 2.0, 0.1)
  second = smooth_ambient_accel(first, 2.0, 0.1)
  assert 0.0 < first < second < 2.0
  assert math.isfinite(smooth_ambient_accel(float("nan"), None, 0.1))


def test_ambient_bsm_edges_keeps_left_and_right_independent():
  assert ambient_bsm_edges(False, False) == (False, False)
  assert ambient_bsm_edges(True, False) == (True, False)
  assert ambient_bsm_edges(False, True) == (False, True)


def test_smooth_bsm_opacity_fades_in_and_out_over_configured_duration():
  assert smooth_bsm_opacity(0.0, True, 0.175, 0.35) == 0.5
  assert smooth_bsm_opacity(0.5, True, 0.175, 0.35) == 1.0
  assert smooth_bsm_opacity(1.0, False, 0.0875, 0.35) == 0.75
  assert smooth_bsm_opacity(0.25, False, 0.175, 0.35) == 0.0


def test_extrapolated_media_position_advances_only_while_playing():
  assert extrapolated_media_position_ms(10_000, 60_000, True, 100_000, 102_500) == 12_500
  assert extrapolated_media_position_ms(10_000, 60_000, False, 100_000, 102_500) == 10_000
  assert extrapolated_media_position_ms(59_000, 60_000, True, 100_000, 102_500) == 60_000
  assert extrapolated_media_position_ms(None, 60_000, True, 100_000, 102_500) is None


def test_fitted_text_size_shrinks_only_to_configured_minimum():
  assert fitted_text_size(200.0, 274.0, 49.0, 34.0) == 49.0
  assert fitted_text_size(392.0, 274.0, 49.0, 34.0) == 34.25
  assert fitted_text_size(800.0, 274.0, 49.0, 34.0) == 34.0


def test_leftward_loop_marquee_only_moves_right_to_left():
  assert leftward_loop_marquee_offset(1.0, 120.0, 30.0, 1.5) == 0.0
  assert leftward_loop_marquee_offset(2.5, 120.0, 30.0, 1.5) == -30.0
  assert leftward_loop_marquee_offset(5.0, 120.0, 30.0, 1.5) == -105.0
  assert leftward_loop_marquee_offset(5.5, 120.0, 30.0, 1.5) == 0.0
  assert leftward_loop_marquee_offset(7.5, 120.0, 30.0, 1.5) == -15.0
