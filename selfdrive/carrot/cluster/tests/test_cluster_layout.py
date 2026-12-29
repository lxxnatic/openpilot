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
