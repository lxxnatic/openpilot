from __future__ import annotations

import math
import time
from dataclasses import dataclass

DESIGN_WIDTH = 1920
DESIGN_HEIGHT = 480
KST_OFFSET_SECONDS = 9 * 60 * 60

Color3 = tuple[int, int, int]
Color4 = tuple[int, int, int, int]


@dataclass(frozen=True, slots=True)
class ClusterTheme:
    name: str
    is_dark: bool
    bg: Color3
    panel_bg: Color3
    text: Color3
    muted: Color3
    faint: Color3
    road: Color3
    road_edge: Color3
    lane_marking_border: Color4
    road_edge_backing: Color4
    path_shadow: Color4
    path_uncertainty: Color4
    path_body: Color4
    path_highlight: Color4
    world_label_shadow: Color3
    world_label_text: Color3
    clock_bg: Color4
    clock_outline: Color4
    clock_text: Color3
    gauge_bg: Color3
    gauge_midline: Color3
    inactive_signal_fill: Color4
    inactive_signal_outline: Color3
    route_panel_bg: Color3
    route_video_bg: Color3
    route_video_status: Color3
    primary_vehicle: Color3
    model_vehicle: Color3
    default_vehicle: Color3


CLUSTER_THEME_AUTO = 0
CLUSTER_THEME_DARK = 1
CLUSTER_THEME_LIGHT = 2
CLUSTER_THEME_SENSOR = 3
CLUSTER_DARK_BRIGHTNESS_PERCENT = 20
CLUSTER_LIGHT_BRIGHTNESS_PERCENT = 60
CLUSTER_ENCODER_AUTO = 0
CLUSTER_ENCODER_JPEG = 1
CLUSTER_ENCODER_HARDWARE = 2
CLUSTER_ENCODER_SOFTWARE = 3
CLUSTER_HUD_PARAM = "ClusterHud"
CLUSTER_HUD_DEBUG_PARAM = "ClusterHudDebug"
CLUSTER_ENCODER_PARAM = "ClusterHudEncoder"
CLUSTER_CORE_MODE_PARAM = "ClusterHudCoreMode"
CLUSTER_PRIORITY_PARAM = "ClusterHudPriority"
CLUSTER_THEME_PARAM = "ClusterHudTheme"
CLUSTER_LIVE_FPS_PARAM = "ClusterHudLiveFps"
CLUSTER_RADAR_INFO_PARAM = "ClusterHudRadarInfo"
CLUSTER_RADAR_DISPLAY_PARAM = "ClusterHudRadarDisplay"
CLUSTER_RADAR_SOURCE_COLOR_PARAM = "ClusterHudRadarSourceColor"
CLUSTER_CORE_MODE_DEDICATED = 0
CLUSTER_CORE_MODE_ALL = 1
CLUSTER_PRIORITY_DEFAULT = 10
CLUSTER_PRIORITY_MIN = 1
CLUSTER_PRIORITY_MAX = 99
CLUSTER_CAMERA_VIEW_MODE_DEFAULT = 0
CLUSTER_CAMERA_VIEW_MODE_EGO_BOTTOM = 1
CLUSTER_CAMERA_VIEW_MODE_PARAM = "ClusterHudCameraViewMode"
CLUSTER_SCREEN_MODE_DEFAULT = 0
CLUSTER_SCREEN_MODE_DEBUG = 1
CLUSTER_SCREEN_MODE_DEBUG_SYSTEM = 2
CLUSTER_SCREEN_MODE_DEBUG_GRAPH = 3
CLUSTER_SCREEN_MODE_DEBUG_GRAPH_RIGHT = 4
CLUSTER_SCREEN_MODE_NAVI_DEBUG = 5
CLUSTER_SCREEN_MODE_PARAM = "ClusterHudScreenMode"
# ClusterHudDisplayMode: what the external HUD shows. 0 off (the panel stays dark, as with ignition off), 1 the
# ambient screen as it was, 2 that plus the comma's current alert at the top centre, 3 the "custom cluster v13.2"
# speed / speed camera / clock / music screen (cluster_layout3.py, from WIP-FR) with no comma event in the middle,
# 4 layout 3 over the comma's forward road camera + AR lane/path/lead (Jetson-hosted only; falls back to 3 on comma),
# 5 mode 4 plus top navigation TBT card, bottom arrival bar, and right minimap/compact music auto-switch (Jetson only;
# falls back to 3 on comma); 6 layout 3 over the clean forward road camera with no AR lanes/path/lead overlays (Jetson
# only; falls back to 3 on comma).
CLUSTER_DISPLAY_MODE_PARAM = "ClusterHudDisplayMode"
CLUSTER_DISPLAY_MODE_OFF = 0
CLUSTER_DISPLAY_MODE_BASIC = 1
CLUSTER_DISPLAY_MODE_EVENTS = 2
CLUSTER_DISPLAY_MODE_CUSTOM = 3
CLUSTER_DISPLAY_MODE_AR = 4
CLUSTER_DISPLAY_MODE_AR_NAVI = 5
CLUSTER_DISPLAY_MODE_VISION = 6
CLUSTER_DISPLAY_MODE_MAX = 6
CLUSTER_DISPLAY_MODE_DEFAULT = CLUSTER_DISPLAY_MODE_BASIC
# ClusterHudLaneChangeEffect: what display modes 3-6 draw along the top on the side openpilot changes lanes to.
# 0 off (blind-spot collision warning stays on), 1 the "ambient" curtain, 2 the design's "shooting star" (default).
CLUSTER_LANE_CHANGE_EFFECT_PARAM = "ClusterHudLaneChangeEffect"
CLUSTER_LANE_CHANGE_EFFECT_OFF = 0
CLUSTER_LANE_CHANGE_EFFECT_AMBIENT = 1
CLUSTER_LANE_CHANGE_EFFECT_SHOOTING_STAR = 2
CLUSTER_LANE_CHANGE_EFFECT_DEFAULT = CLUSTER_LANE_CHANGE_EFFECT_SHOOTING_STAR
# ClusterHudLaneChangeEffectTrigger: when display mode 3 runs that effect (asked for, 2026-12-14). 0 while a turn
# signal is on (white), 1 only while openpilot's lane change is under way (white; the default, as since 2026-12-12),
# 2 both: white for a turn signal, ClusterHudLaneChangeColor's colour once openpilot's lane change is under way.
CLUSTER_LANE_CHANGE_TRIGGER_PARAM = "ClusterHudLaneChangeEffectTrigger"
CLUSTER_LANE_CHANGE_TRIGGER_SIGNAL = 0
CLUSTER_LANE_CHANGE_TRIGGER_LANE_CHANGE = 1
CLUSTER_LANE_CHANGE_TRIGGER_BOTH = 2
CLUSTER_LANE_CHANGE_TRIGGER_DEFAULT = CLUSTER_LANE_CHANGE_TRIGGER_LANE_CHANGE
# ClusterHudLaneChangeColor: that colour (asked for, 2026-12-15, in place of the engaged wash's green): 0 yellow #FAFF51
# (the default), 1 blue #38BDF8, 2 orange #FABB1A.
CLUSTER_LANE_CHANGE_COLOR_PARAM = "ClusterHudLaneChangeColor"
CLUSTER_LANE_CHANGE_COLOR_YELLOW = 0
CLUSTER_LANE_CHANGE_COLOR_BLUE = 1
CLUSTER_LANE_CHANGE_COLOR_ORANGE = 2
CLUSTER_LANE_CHANGE_COLOR_DEFAULT = CLUSTER_LANE_CHANGE_COLOR_YELLOW
# ClusterHudTbt: renewed external HUD TBT card & bottom arrival strip (modes 3-6).
# 0 off, 1 top TBT + secondary next-turn + bottom arrival/traffic bar (default), 2 top TBT cards only.
CLUSTER_TBT_PARAM = "ClusterHudTbt"
CLUSTER_TBT_OFF = 0
CLUSTER_TBT_FULL = 1
CLUSTER_TBT_CARD_ONLY = 2
CLUSTER_TBT_DEFAULT = CLUSTER_TBT_FULL
CLUSTER_RADAR_INFO_NONE = 0
CLUSTER_RADAR_INFO_VEHICLE_SPEED = 1
CLUSTER_RADAR_INFO_VEHICLE_SPEED_DISTANCE = 2
CLUSTER_RADAR_INFO_ALL_SPEED = 3
CLUSTER_RADAR_INFO_ALL_SPEED_DISTANCE = 4
CLUSTER_RADAR_DISPLAY_MERGED = 0
CLUSTER_RADAR_DISPLAY_DETAIL = 1
CLUSTER_RADAR_SOURCE_COLOR_DEFAULT = 0
CLUSTER_RADAR_SOURCE_COLOR_BY_SOURCE = 1
SHOW_PLOT_MODE_PARAM = "ShowPlotMode"
AUTO_DARK_START_HOUR = 18
AUTO_LIGHT_START_HOUR = 6
# wideRoadCameraState.exposureValPercent (0%=brightest daylight, 100%=darkest)
AUTO_DARK_EXPOSURE_INIT_PERCENT = 11.0
AUTO_DARK_EXPOSURE_ON_PERCENT = 14.0
AUTO_DARK_EXPOSURE_OFF_PERCENT = 8.0
AUTO_DARK_EMA_TAU_SECONDS = 0.8
AUTO_DARK_HOLD_SECONDS = 1.5
AUTO_LIGHT_HOLD_SECONDS = 2.5
AUTO_DARK_STALE_SECONDS = 10.0
CLUSTER_LIVE_FPS_BY_MODE = {
    0: 0.0,
    1: 10.0,
    2: 20.0,
    3: 30.0,
    4: 40.0,
    5: 50.0,
    6: 60.0,
}

LIGHT_CLUSTER_THEME = ClusterTheme(
    name="light",
    is_dark=False,
    bg=(244, 246, 248),
    panel_bg=(250, 251, 252),
    text=(20, 24, 28),
    muted=(104, 112, 120),
    faint=(214, 220, 226),
    road=(218, 222, 226),
    road_edge=(108, 122, 138),
    lane_marking_border=(54, 62, 70, 205),
    road_edge_backing=(72, 82, 92, 118),
    path_shadow=(56, 72, 88, 70),
    path_uncertainty=(112, 169, 255, 74),
    path_body=(34, 126, 255, 220),
    path_highlight=(222, 239, 255, 238),
    world_label_shadow=(245, 248, 252),
    world_label_text=(8, 10, 12),
    clock_bg=(8, 10, 12, 150),
    clock_outline=(255, 255, 255, 72),
    clock_text=(255, 255, 255),
    gauge_bg=(232, 236, 240),
    gauge_midline=(88, 96, 104),
    inactive_signal_fill=(195, 202, 209, 92),
    inactive_signal_outline=(168, 176, 184),
    route_panel_bg=(248, 250, 252),
    route_video_bg=(18, 20, 22),
    route_video_status=(212, 218, 224),
    primary_vehicle=(50, 66, 82),
    model_vehicle=(88, 100, 112),
    default_vehicle=(70, 78, 88),
)

DARK_CLUSTER_THEME = ClusterTheme(
    name="dark",
    is_dark=True,
    bg=(7, 10, 14),
    panel_bg=(18, 23, 29),
    text=(238, 242, 247),
    muted=(150, 160, 172),
    faint=(66, 76, 88),
    road=(30, 36, 43),
    road_edge=(118, 138, 158),
    lane_marking_border=(3, 6, 10, 205),
    road_edge_backing=(4, 8, 12, 196),
    path_shadow=(0, 0, 0, 110),
    path_uncertainty=(92, 154, 255, 82),
    path_body=(48, 146, 255, 230),
    path_highlight=(220, 238, 255, 245),
    world_label_shadow=(0, 0, 0),
    world_label_text=(238, 242, 247),
    clock_bg=(0, 0, 0, 172),
    clock_outline=(238, 242, 247, 72),
    clock_text=(255, 255, 255),
    gauge_bg=(18, 23, 29),
    gauge_midline=(98, 112, 128),
    inactive_signal_fill=(74, 86, 100, 92),
    inactive_signal_outline=(94, 108, 124),
    route_panel_bg=(16, 20, 25),
    route_video_bg=(5, 8, 12),
    route_video_status=(184, 194, 206),
    primary_vehicle=(92, 112, 134),
    model_vehicle=(108, 122, 138),
    default_vehicle=(84, 96, 110),
)


def normalize_cluster_theme_mode(value: object) -> str:
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in ("auto", "dark", "light", "sensor"):
            return normalized
        if normalized in ("ambient", "light_sensor"):
            return "sensor"
        try:
            value = int(normalized)
        except ValueError:
            return "auto"
    if value == CLUSTER_THEME_DARK:
        return "dark"
    if value == CLUSTER_THEME_LIGHT:
        return "light"
    if value == CLUSTER_THEME_SENSOR:
        return "sensor"
    return "auto"


def normalize_cluster_live_fps(value: object) -> float:
    if isinstance(value, str):
        normalized = value.strip()
        try:
            value = int(normalized)
        except ValueError:
            return 0.0
    try:
        mode = int(value)
    except (TypeError, ValueError):
        return 0.0
    return CLUSTER_LIVE_FPS_BY_MODE.get(mode, 0.0)


def normalize_cluster_encoder_mode(value: object) -> int:
    if isinstance(value, str):
        normalized = value.strip().lower()
        aliases = {
            "auto": CLUSTER_ENCODER_AUTO,
            "jpeg": CLUSTER_ENCODER_JPEG,
            "jpg": CLUSTER_ENCODER_JPEG,
            "hardware": CLUSTER_ENCODER_HARDWARE,
            "hw": CLUSTER_ENCODER_HARDWARE,
            "h264": CLUSTER_ENCODER_HARDWARE,
            "native": CLUSTER_ENCODER_HARDWARE,
            "software": CLUSTER_ENCODER_SOFTWARE,
            "sw": CLUSTER_ENCODER_SOFTWARE,
            "ffmpeg": CLUSTER_ENCODER_SOFTWARE,
        }
        if normalized in aliases:
            return aliases[normalized]
        try:
            value = int(normalized)
        except ValueError:
            return CLUSTER_ENCODER_AUTO
    try:
        mode = int(value)
    except (TypeError, ValueError):
        return CLUSTER_ENCODER_AUTO
    if mode in (
        CLUSTER_ENCODER_AUTO,
        CLUSTER_ENCODER_JPEG,
        CLUSTER_ENCODER_HARDWARE,
        CLUSTER_ENCODER_SOFTWARE,
    ):
        return mode
    return CLUSTER_ENCODER_AUTO


def normalize_cluster_core_mode(value: object) -> int:
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in ("all", "all-cores", "all_cores"):
            return CLUSTER_CORE_MODE_ALL
        if normalized in ("dedicated", "default", "cluster", "1,2,3,4"):
            return CLUSTER_CORE_MODE_DEDICATED
        try:
            value = int(normalized)
        except ValueError:
            return CLUSTER_CORE_MODE_DEDICATED
    try:
        mode = int(value)
    except (TypeError, ValueError):
        return CLUSTER_CORE_MODE_DEDICATED
    if mode == CLUSTER_CORE_MODE_ALL:
        return CLUSTER_CORE_MODE_ALL
    return CLUSTER_CORE_MODE_DEDICATED


def normalize_cluster_priority(value: object) -> int:
    if isinstance(value, str):
        normalized = value.strip()
        try:
            value = int(normalized)
        except ValueError:
            return CLUSTER_PRIORITY_DEFAULT
    try:
        priority = int(value)
    except (TypeError, ValueError):
        return CLUSTER_PRIORITY_DEFAULT
    if priority < CLUSTER_PRIORITY_MIN:
        return CLUSTER_PRIORITY_DEFAULT
    return min(CLUSTER_PRIORITY_MAX, priority)


def normalize_cluster_camera_view_mode(value: object) -> int:
    if isinstance(value, str):
        normalized = value.strip().lower()
        aliases = {
            "default": CLUSTER_CAMERA_VIEW_MODE_DEFAULT,
            "mode0": CLUSTER_CAMERA_VIEW_MODE_DEFAULT,
            "mode-0": CLUSTER_CAMERA_VIEW_MODE_DEFAULT,
            "rear": CLUSTER_CAMERA_VIEW_MODE_EGO_BOTTOM,
            "bottom": CLUSTER_CAMERA_VIEW_MODE_EGO_BOTTOM,
            "ego-bottom": CLUSTER_CAMERA_VIEW_MODE_EGO_BOTTOM,
            "ego_bottom": CLUSTER_CAMERA_VIEW_MODE_EGO_BOTTOM,
            "mode1": CLUSTER_CAMERA_VIEW_MODE_EGO_BOTTOM,
            "mode-1": CLUSTER_CAMERA_VIEW_MODE_EGO_BOTTOM,
            "legacy": CLUSTER_CAMERA_VIEW_MODE_EGO_BOTTOM,
        }
        if normalized in aliases:
            return aliases[normalized]
        try:
            value = int(normalized)
        except ValueError:
            return CLUSTER_CAMERA_VIEW_MODE_DEFAULT
    try:
        mode = int(value)
    except (TypeError, ValueError):
        return CLUSTER_CAMERA_VIEW_MODE_DEFAULT
    if mode == CLUSTER_CAMERA_VIEW_MODE_EGO_BOTTOM:
        return CLUSTER_CAMERA_VIEW_MODE_EGO_BOTTOM
    return CLUSTER_CAMERA_VIEW_MODE_DEFAULT


def normalize_cluster_brightness_percent(value: object) -> int:
    if isinstance(value, str):
        normalized = value.strip()
        try:
            value = int(normalized)
        except ValueError:
            return 0
    try:
        brightness = int(value)
    except (TypeError, ValueError):
        return 0
    return min(100, max(0, brightness))


def normalize_cluster_display_mode(value: object) -> int:
    """ClusterHudDisplayMode as an int 0-6; anything else (missing, unreadable, out of range) is the default, 1."""
    if isinstance(value, bytes):
        value = value.decode("utf-8", "ignore")
    if isinstance(value, bool):
        return CLUSTER_DISPLAY_MODE_DEFAULT
    try:
        mode = int(str(value).strip()) if isinstance(value, str) else int(value)
    except (TypeError, ValueError):
        return CLUSTER_DISPLAY_MODE_DEFAULT
    if CLUSTER_DISPLAY_MODE_OFF <= mode <= CLUSTER_DISPLAY_MODE_MAX:
        return mode
    return CLUSTER_DISPLAY_MODE_DEFAULT


def _normalize_choice(value: object, choices: tuple[int, ...], default: int) -> int:
    """An int Param read (int, str or bytes) as one of choices; anything else (None, a bool, junk) is default."""
    if isinstance(value, bytes):
        value = value.decode("utf-8", "ignore")
    if isinstance(value, bool):
        return default
    try:
        choice = int(str(value).strip()) if isinstance(value, str) else int(value)
    except (TypeError, ValueError):
        return default
    return choice if choice in choices else default


def normalize_cluster_lane_change_effect(value: object) -> int:
    """ClusterHudLaneChangeEffect as 0 (off), 1 (ambient) or 2 (shooting star); anything else is the default, 2."""
    return _normalize_choice(
        value,
        (CLUSTER_LANE_CHANGE_EFFECT_OFF, CLUSTER_LANE_CHANGE_EFFECT_AMBIENT, CLUSTER_LANE_CHANGE_EFFECT_SHOOTING_STAR),
        CLUSTER_LANE_CHANGE_EFFECT_DEFAULT,
    )


def normalize_cluster_lane_change_trigger(value: object) -> int:
    """ClusterHudLaneChangeEffectTrigger as 0 (turn signal), 1 (openpilot's lane change) or 2 (both, coloured apart);
    anything else is the default, 1."""
    return _normalize_choice(value, (CLUSTER_LANE_CHANGE_TRIGGER_SIGNAL, CLUSTER_LANE_CHANGE_TRIGGER_LANE_CHANGE,
                                     CLUSTER_LANE_CHANGE_TRIGGER_BOTH), CLUSTER_LANE_CHANGE_TRIGGER_DEFAULT)


def normalize_cluster_lane_change_color(value: object) -> int:
    """ClusterHudLaneChangeColor as 0 (yellow), 1 (blue) or 2 (orange); anything else is the default, 0."""
    return _normalize_choice(value, (CLUSTER_LANE_CHANGE_COLOR_YELLOW, CLUSTER_LANE_CHANGE_COLOR_BLUE,
                                     CLUSTER_LANE_CHANGE_COLOR_ORANGE), CLUSTER_LANE_CHANGE_COLOR_DEFAULT)


def normalize_cluster_tbt_mode(value: object) -> int:
    """ClusterHudTbt as 0 (off), 1 (TBT + arrival bar) or 2 (TBT card only); anything else is the default, 1."""
    return _normalize_choice(value, (CLUSTER_TBT_OFF, CLUSTER_TBT_FULL, CLUSTER_TBT_CARD_ONLY), CLUSTER_TBT_DEFAULT)


def cluster_display_shows_events(mode: int) -> bool:
    """Only mode 2 shows the comma's current alert on the ambient screen; modes 3-6 draw the custom cluster / camera
    screen without it."""
    return normalize_cluster_display_mode(mode) == CLUSTER_DISPLAY_MODE_EVENTS


def cluster_display_custom_layout(mode: int) -> bool:
    """Modes 3-6 draw the custom cluster layout (with forward camera on Jetson for 4-6, falling back to 3 on comma)."""
    return normalize_cluster_display_mode(mode) in (
        CLUSTER_DISPLAY_MODE_CUSTOM,
        CLUSTER_DISPLAY_MODE_AR,
        CLUSTER_DISPLAY_MODE_AR_NAVI,
        CLUSTER_DISPLAY_MODE_VISION,
    )


def cluster_display_ar_mode(mode: int) -> bool:
    """Modes 4, 5 and 6 show the comma forward road camera when rendered on Jetson (4-5 with AR overlays, 6 pure vision)."""
    return normalize_cluster_display_mode(mode) in (
        CLUSTER_DISPLAY_MODE_AR,
        CLUSTER_DISPLAY_MODE_AR_NAVI,
        CLUSTER_DISPLAY_MODE_VISION,
    )


def cluster_display_ar_overlays(mode: int) -> bool:
    """Modes 4 and 5 draw AR lane/path/lead overlays over the camera picture; Mode 6 is pure vision without them."""
    return normalize_cluster_display_mode(mode) in (
        CLUSTER_DISPLAY_MODE_AR,
        CLUSTER_DISPLAY_MODE_AR_NAVI,
    )


def cluster_display_ar_navi_mode(mode: int) -> bool:
    """Mode 5 adds the top navigation TBT card, bottom arrival bar, and right minimap/compact music switch."""
    return normalize_cluster_display_mode(mode) == CLUSTER_DISPLAY_MODE_AR_NAVI


def normalize_cluster_screen_mode(value: object) -> int:
    if isinstance(value, str):
        normalized = value.strip().lower()
        aliases = {
            "default": CLUSTER_SCREEN_MODE_DEFAULT,
            "debug": CLUSTER_SCREEN_MODE_DEBUG,
            "system": CLUSTER_SCREEN_MODE_DEBUG_SYSTEM,
            "debug-system": CLUSTER_SCREEN_MODE_DEBUG_SYSTEM,
            "debug_system": CLUSTER_SCREEN_MODE_DEBUG_SYSTEM,
            "graph": CLUSTER_SCREEN_MODE_DEBUG_GRAPH,
            "graph-full": CLUSTER_SCREEN_MODE_DEBUG_GRAPH,
            "graph_full": CLUSTER_SCREEN_MODE_DEBUG_GRAPH,
            "graph-right": CLUSTER_SCREEN_MODE_DEBUG_GRAPH_RIGHT,
            "graph_right": CLUSTER_SCREEN_MODE_DEBUG_GRAPH_RIGHT,
            "debug-graph": CLUSTER_SCREEN_MODE_DEBUG_GRAPH,
            "debug_graph": CLUSTER_SCREEN_MODE_DEBUG_GRAPH,
            "debug-graph-right": CLUSTER_SCREEN_MODE_DEBUG_GRAPH_RIGHT,
            "debug_graph_right": CLUSTER_SCREEN_MODE_DEBUG_GRAPH_RIGHT,
            "navi-debug": CLUSTER_SCREEN_MODE_NAVI_DEBUG,
            "navi_debug": CLUSTER_SCREEN_MODE_NAVI_DEBUG,
            "navigation-debug": CLUSTER_SCREEN_MODE_NAVI_DEBUG,
            "navigation_debug": CLUSTER_SCREEN_MODE_NAVI_DEBUG,
        }
        if normalized in aliases:
            return aliases[normalized]
        try:
            value = int(normalized)
        except ValueError:
            return CLUSTER_SCREEN_MODE_DEFAULT
    try:
        mode = int(value)
    except (TypeError, ValueError):
        return CLUSTER_SCREEN_MODE_DEFAULT
    if mode in (
        CLUSTER_SCREEN_MODE_DEFAULT,
        CLUSTER_SCREEN_MODE_DEBUG,
        CLUSTER_SCREEN_MODE_DEBUG_SYSTEM,
        CLUSTER_SCREEN_MODE_DEBUG_GRAPH,
        CLUSTER_SCREEN_MODE_DEBUG_GRAPH_RIGHT,
        CLUSTER_SCREEN_MODE_NAVI_DEBUG,
    ):
        return mode
    return CLUSTER_SCREEN_MODE_DEFAULT


def normalize_cluster_radar_info_mode(value: object) -> int:
    if isinstance(value, str):
        normalized = value.strip().lower()
        aliases = {
            "none": CLUSTER_RADAR_INFO_NONE,
            "off": CLUSTER_RADAR_INFO_NONE,
            "vehicle-speed": CLUSTER_RADAR_INFO_VEHICLE_SPEED,
            "vehicle_speed": CLUSTER_RADAR_INFO_VEHICLE_SPEED,
            "vehicle-speed-distance": CLUSTER_RADAR_INFO_VEHICLE_SPEED_DISTANCE,
            "vehicle_speed_distance": CLUSTER_RADAR_INFO_VEHICLE_SPEED_DISTANCE,
            "all-speed": CLUSTER_RADAR_INFO_ALL_SPEED,
            "all_speed": CLUSTER_RADAR_INFO_ALL_SPEED,
            "all-speed-distance": CLUSTER_RADAR_INFO_ALL_SPEED_DISTANCE,
            "all_speed_distance": CLUSTER_RADAR_INFO_ALL_SPEED_DISTANCE,
        }
        if normalized in aliases:
            return aliases[normalized]
        try:
            value = int(normalized)
        except ValueError:
            return CLUSTER_RADAR_INFO_ALL_SPEED_DISTANCE
    try:
        mode = int(value)
    except (TypeError, ValueError):
        return CLUSTER_RADAR_INFO_ALL_SPEED_DISTANCE
    if CLUSTER_RADAR_INFO_NONE <= mode <= CLUSTER_RADAR_INFO_ALL_SPEED_DISTANCE:
        return mode
    return CLUSTER_RADAR_INFO_ALL_SPEED_DISTANCE


def normalize_cluster_radar_display_mode(value: object) -> int:
    if isinstance(value, str):
        normalized = value.strip().lower()
        aliases = {
            "default": CLUSTER_RADAR_DISPLAY_MERGED,
            "merge": CLUSTER_RADAR_DISPLAY_MERGED,
            "merged": CLUSTER_RADAR_DISPLAY_MERGED,
            "detail": CLUSTER_RADAR_DISPLAY_DETAIL,
            "detailed": CLUSTER_RADAR_DISPLAY_DETAIL,
            "raw": CLUSTER_RADAR_DISPLAY_DETAIL,
        }
        if normalized in aliases:
            return aliases[normalized]
        try:
            value = int(normalized)
        except ValueError:
            return CLUSTER_RADAR_DISPLAY_MERGED
    try:
        mode = int(value)
    except (TypeError, ValueError):
        return CLUSTER_RADAR_DISPLAY_MERGED
    if mode == CLUSTER_RADAR_DISPLAY_DETAIL:
        return CLUSTER_RADAR_DISPLAY_DETAIL
    return CLUSTER_RADAR_DISPLAY_MERGED


def normalize_cluster_radar_source_color_mode(value: object) -> int:
    if isinstance(value, str):
        normalized = value.strip().lower()
        aliases = {
            "default": CLUSTER_RADAR_SOURCE_COLOR_DEFAULT,
            "off": CLUSTER_RADAR_SOURCE_COLOR_DEFAULT,
            "source": CLUSTER_RADAR_SOURCE_COLOR_BY_SOURCE,
            "on": CLUSTER_RADAR_SOURCE_COLOR_BY_SOURCE,
        }
        if normalized in aliases:
            return aliases[normalized]
        try:
            value = int(normalized)
        except ValueError:
            return CLUSTER_RADAR_SOURCE_COLOR_DEFAULT
    try:
        mode = int(value)
    except (TypeError, ValueError):
        return CLUSTER_RADAR_SOURCE_COLOR_DEFAULT
    if mode == CLUSTER_RADAR_SOURCE_COLOR_BY_SOURCE:
        return CLUSTER_RADAR_SOURCE_COLOR_BY_SOURCE
    return CLUSTER_RADAR_SOURCE_COLOR_DEFAULT


def kst_clock_text(*, include_seconds: bool = False, now: float | None = None) -> str:
    timestamp = time.time() if now is None else float(now)
    fmt = "%H:%M:%S" if include_seconds else "%H:%M"
    return time.strftime(fmt, time.gmtime(timestamp + KST_OFFSET_SECONDS))


def kst_time_tuple(now: float | None = None) -> time.struct_time:
    timestamp = time.time() if now is None else float(now)
    return time.gmtime(timestamp + KST_OFFSET_SECONDS)


def kst_clock_text_12h(*, include_seconds: bool = False, now: float | None = None) -> str:
    local_time = kst_time_tuple(now)
    hour = local_time.tm_hour % 12 or 12
    seconds = f":{local_time.tm_sec:02d}" if include_seconds else ""
    return f"{hour}:{local_time.tm_min:02d}{seconds}"


class AmbientThemeDetector:
    """Real-time day/night detector driven by camera exposureValPercent (0%=bright, 100%=dark)."""

    def __init__(
        self,
        *,
        init_percent: float = AUTO_DARK_EXPOSURE_INIT_PERCENT,
        dark_on_percent: float = AUTO_DARK_EXPOSURE_ON_PERCENT,
        light_off_percent: float = AUTO_DARK_EXPOSURE_OFF_PERCENT,
        ema_tau_seconds: float = AUTO_DARK_EMA_TAU_SECONDS,
        dark_hold_seconds: float = AUTO_DARK_HOLD_SECONDS,
        light_hold_seconds: float = AUTO_LIGHT_HOLD_SECONDS,
        stale_seconds: float = AUTO_DARK_STALE_SECONDS,
    ) -> None:
        self.init_percent = float(init_percent)
        self.dark_on_percent = float(dark_on_percent)
        self.light_off_percent = float(light_off_percent)
        self.ema_tau_seconds = float(ema_tau_seconds)
        self.dark_hold_seconds = float(dark_hold_seconds)
        self.light_hold_seconds = float(light_hold_seconds)
        self.stale_seconds = float(stale_seconds)
        self._is_dark: bool | None = None
        self._filtered_exposure: float | None = None
        self._last_valid_t: float | None = None
        self._pending_since: float | None = None

    @property
    def is_dark(self) -> bool | None:
        return self._is_dark

    @property
    def filtered_exposure(self) -> float | None:
        return self._filtered_exposure

    def reset(self) -> None:
        self._is_dark = None
        self._filtered_exposure = None
        self._last_valid_t = None
        self._pending_since = None

    def update(self, exposure_percent: float | None, now: float | None = None) -> bool | None:
        t = time.monotonic() if now is None else float(now)
        if exposure_percent is None:
            valid_value = None
        else:
            try:
                raw_value = float(exposure_percent)
            except (TypeError, ValueError):
                valid_value = None
            else:
                valid_value = raw_value if math.isfinite(raw_value) else None

        if valid_value is None:
            if (
                self._is_dark is not None
                and self._last_valid_t is not None
                and (t - self._last_valid_t) <= self.stale_seconds
            ):
                self._pending_since = None
                return self._is_dark
            self.reset()
            return None

        value = max(0.0, min(100.0, valid_value))
        if self._filtered_exposure is None:
            self._filtered_exposure = value
            self._is_dark = value >= self.init_percent
            self._last_valid_t = t
            self._pending_since = None
            return self._is_dark

        dt = max(0.0, t - (self._last_valid_t if self._last_valid_t is not None else t))
        if self.ema_tau_seconds <= 0.0:
            self._filtered_exposure = value
        elif dt > 0.0:
            alpha = 1.0 - math.exp(-dt / self.ema_tau_seconds)
            self._filtered_exposure += alpha * (value - self._filtered_exposure)
        self._last_valid_t = t

        if not self._is_dark:
            if self._filtered_exposure >= self.dark_on_percent:
                if self._pending_since is None:
                    self._pending_since = t
                if (t - self._pending_since) >= self.dark_hold_seconds:
                    self._is_dark = True
                    self._pending_since = None
            else:
                self._pending_since = None
        else:
            if self._filtered_exposure <= self.light_off_percent:
                if self._pending_since is None:
                    self._pending_since = t
                if (t - self._pending_since) >= self.light_hold_seconds:
                    self._is_dark = False
                    self._pending_since = None
            else:
                self._pending_since = None
        return self._is_dark


def current_cluster_theme(
    mode: object = "auto",
    now: float | None = None,
    *,
    ambient_dark: bool | None = None,
) -> ClusterTheme:
    normalized = normalize_cluster_theme_mode(mode)
    if normalized == "dark":
        return DARK_CLUSTER_THEME
    if normalized == "light":
        return LIGHT_CLUSTER_THEME
    if normalized == "sensor" and ambient_dark is not None:
        return DARK_CLUSTER_THEME if ambient_dark else LIGHT_CLUSTER_THEME

    local_hour = kst_time_tuple(now).tm_hour
    if local_hour >= AUTO_DARK_START_HOUR or local_hour < AUTO_LIGHT_START_HOUR:
        return DARK_CLUSTER_THEME
    return LIGHT_CLUSTER_THEME


def cluster_theme_brightness_percent(
    mode: object = "auto",
    now: float | None = None,
    *,
    ambient_dark: bool | None = None,
) -> int:
    theme = current_cluster_theme(mode, now, ambient_dark=ambient_dark)
    return CLUSTER_DARK_BRIGHTNESS_PERCENT if theme.is_dark else CLUSTER_LIGHT_BRIGHTNESS_PERCENT


try:
    from vehicle_light_sensor import (
        VEHICLE_LIGHT_SHM_PATH,
        VehicleCanLightDecoder,
        VehicleLightReading,
        VehicleLightThemeDetector,
    )
except ModuleNotFoundError:
    from openpilot.selfdrive.carrot.cluster.vehicle_light_sensor import (
        VEHICLE_LIGHT_SHM_PATH,
        VehicleCanLightDecoder,
        VehicleLightReading,
        VehicleLightThemeDetector,
    )


BG = LIGHT_CLUSTER_THEME.bg
PANEL_BG = LIGHT_CLUSTER_THEME.panel_bg
TEXT = LIGHT_CLUSTER_THEME.text
MUTED = LIGHT_CLUSTER_THEME.muted
FAINT = LIGHT_CLUSTER_THEME.faint
ROAD = LIGHT_CLUSTER_THEME.road
ROAD_EDGE = LIGHT_CLUSTER_THEME.road_edge
WHITE = (255, 255, 255)
BLUE = (38, 132, 255)
BLUE_SOFT = (168, 207, 255)
YELLOW = (218, 202, 37)
GREEN = (20, 188, 104)
AMBER = (244, 172, 54)
RED = (222, 72, 64)
PURPLE = (156, 92, 255)
EGO = (32, 89, 179)
CAR_DARK = LIGHT_CLUSTER_THEME.default_vehicle

MAX_SPEED_KPH = 260.0
MAX_ACCEL_MPS2 = 5.0
AMBIENT_MAX_ACCEL_MPS2 = 5.0
AMBIENT_ACCEL_DEADBAND_MPS2 = 0.08
AMBIENT_ACCEL_SMOOTH_TAU_SECONDS = 0.30
CONTROLLER_ACCEL_MPS2 = 3.2
CONTROLLER_BRAKE_MPS2 = 5.0
COAST_DECEL_MPS2 = 0.18
DRAG_DECEL_PER_MPS = 0.012
LANE_CHANGE_SECONDS = 4.2
LANE_CHANGE_MIN_SECONDS = 2.2
LANE_CHANGE_MAX_SECONDS = 4.8
LANE_RECENTER_SECONDS = 1.35
MODEL_DIRECT_LANE_RECENTER_SECONDS = 0.85
DEFAULT_LANE_WIDTH_M = 3.6
MAX_STEERING_ANGLE_DEG = 45.0
TURN_SIGNAL_SECONDS = 5.4
TURN_SIGNAL_BLINK_PERIOD_SECONDS = 1.0
TURN_SIGNAL_BLINK_ON_SECONDS = TURN_SIGNAL_BLINK_PERIOD_SECONDS * 0.5

CAMERA_CENTER_X = 1050.0
CAMERA_HORIZON_Y = 30.0
CAMERA_HEIGHT_M = 1.45
CAMERA_FOCAL_X = 240.0
CAMERA_FOCAL_Y = 1050.0
ROAD_NEAR_M = 0.75
ROAD_FAR_M = 90.0
ROAD_CURVE_M_PER_M2 = 0.0042
EGO_FORWARD_M = 4.18
PATH_START_M = EGO_FORWARD_M
PATH_END_M = 72.0
PATH_HEIGHT_M = 0.10
PATH_LANE_CHANGE_CURVE_START_M = 6.70
PATH_LANE_CHANGE_CURVE_END_M = 15.50
SURROUND_MAX_YAW_DEG = 180.0
SURROUND_MAX_PITCH_DEG = 18.0
SURROUND_VIEW_SMOOTH_SECONDS = 0.16
SURROUND_CAMERA_DISTANCE_M = 6.3
SURROUND_CAMERA_HEIGHT_M = 2.65
SURROUND_TARGET_FORWARD_M = 7.6
SURROUND_TARGET_HEIGHT_M = 0.25
SURROUND_CENTER_Y = 265.0
SURROUND_FOCAL_X = 315.0
SURROUND_FOCAL_Y = 355.0
SURROUND_ROAD_REAR_M = -70.0
SURROUND_ROAD_FRONT_M = 115.0
SURROUND_ROAD_STEPS = 96
SURROUND_ROAD_NEAR_DEPTH_M = 0.75
VEHICLE_WIDTH_M = 1.82
VEHICLE_LENGTH_M = 4.35
VEHICLE_SURROUND_WIDTH_M = 1.05
VEHICLE_SURROUND_LENGTH_M = 1.85
VEHICLE_HEIGHT_M = 1.35
VEHICLE_SURROUND_HEIGHT_MULTIPLIER = 3.0
VEHICLE_LANE_CHANGE_SLOPE = 0.0
VEHICLE_AA_SCALE = 3
VEHICLE_CORNER_RADIUS_PX = 7.5
