"""HUD layout 3 (ClusterHudDisplayMode 3): the "1920x462 Openpilot Custom Cluster v14" design, pure logic.

Ported from leehyuk1108/carrotpilot WIP-FR (2026-12-11, v13.2) without its alert banner: this screen shows no comma
event in the middle (modes 2 and 4-6 keep the ambient screen's event line). v14 (2026-12-12) lifts the left group,
the camera sign and the music up out of the steering wheel's shadow and makes the engaged wash taller (132 px).
On this branch (2026-12-14) the album cover is smaller (180 px, the design's 214) and its top lines up with the
speed digits' (top 53, the design's 22), a speed camera's sign carries no caption, as the design, and the engaged
wash reaches higher (180 px, the design's 132) with the same colours.

Left: the speed, the set speed, a 0-200 speed bar (set-speed headroom, set-speed marker, speed-camera notch) and four
follow-distance pills. Next to it, while a speed camera is ahead, its sign: the posted limit in a red ring and the
distance to it under it. The speed turns red above the limit. (This branch's carrotMan has no display-only sign
fields, so the sign comes from the camera carrot slows for: the navigation app's, xSpd*, else the car's own
navigation's, carState.speedLimit, with the real distance carState.naviCameraDistance once the head unit's road
ahead names it, else no distance. The other kinds' drawings, with what they are under the distance, are kept for
when it does.)
A 12-hour clock at the top, the phone's music (cover, title, artist) on the right. Openpilot engaged lights a green
wash along the bottom, a blind spot an orange "horizon" wash on its side, and openpilot's lane change (not a turn
signal alone) an "ambient" curtain along the top half on its side, white. Signalling into an occupied blind spot (a
turn signal is enough) turns both red and pulses them every 1.3 s.
ClusterHudLaneChangeEffectTrigger picks when that effect runs: 0 while a turn signal is on, 1 only during openpilot's
lane change (the default), 2 both, white for a turn signal and ClusterHudLaneChangeColor's colour (yellow, blue or
orange) during openpilot's lane change. ClusterHudLaneChangeEffect picks 0 off, 1 the curtain, or 2 the design's
"shooting star": a glowing head flies out from the centre along the top edge with a tapered tail, shedding sparks.
At the HUD's 10 FPS the head jumps up to ~190 px a frame, so the tail also covers the stretch it swept since the last
frame and the sparks are spread along it.

In P the park screen (cluster_park.py) takes over: the song large over its cover's colours, how long in P, or
without a song a large clock on the left instead of this layout's at the top.

The design is 1920x462; the panel is 1920x480. The washes run the full panel height and the curtain hugs the top edge,
the content keeps the design's own positions shifted down by CONTENT_Y (the design's 462 px centred in the 480).
Fonts are Asta Sans (asked for on this branch instead of WIP-FR's Wanted Sans), cut to the weights WIP-FR used:
Regular where the design asks for 200-400, Medium, SemiBold and Bold.
Everything here is free of raylib so it can be tested on a Mac; cluster_layout3_draw.py does the drawing.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
import random
from dataclasses import dataclass, field

try:
  from cluster_config import kst_clock_text_12h
  from cluster_models import ClusterUiState, RouteGuidance
except ModuleNotFoundError:
  from openpilot.selfdrive.carrot.cluster.cluster_config import kst_clock_text_12h
  from openpilot.selfdrive.carrot.cluster.cluster_models import ClusterUiState, RouteGuidance

KST = timezone(timedelta(hours=9))

Color = tuple[int, int, int, int]

DESIGN_W = 1920.0
PANEL_H = 480.0
DESIGN_H = 462.0
CONTENT_Y = (PANEL_H - DESIGN_H) * 0.5

BG: Color = (6, 9, 15, 255)
WHITE: Color = (255, 255, 255, 255)
ACCENT: Color = WHITE                      # theme "white"
LANE_CHANGE: Color = WHITE                 # the lane change effect: white (asked for, not the theme colour)
# trigger 2's openpilot lane change, by ClusterHudLaneChangeColor (asked for, 2026-12-15; was the engaged wash's green)
LANE_CHANGE_YELLOW: Color = (250, 255, 81, 255)    # #FAFF51, 0 (the default)
LANE_CHANGE_BLUE: Color = (56, 189, 248, 255)      # #38BDF8, 1
LANE_CHANGE_ORANGE: Color = (250, 187, 26, 255)    # #FABB1A, 2
LANE_CHANGE_AUTO_COLORS: tuple[Color, ...] = (LANE_CHANGE_YELLOW, LANE_CHANGE_BLUE, LANE_CHANGE_ORANGE)
TEXT_MUTED: Color = (255, 255, 255, 166)   # rgba(255,255,255,0.65)
OVERSPEED: Color = (255, 92, 108, 255)     # #FF5C6C
DANGER: Color = (239, 68, 68, 255)         # #EF4444
SIGN_RING: Color = (225, 29, 72, 255)      # #E11D48
SIGN_TEXT: Color = (17, 24, 39, 255)       # #111827
TRACK: Color = (255, 255, 255, 36)         # rgba(255,255,255,0.14)
TICK_TEXT: Color = (255, 255, 255, 115)    # rgba(255,255,255,0.45)
CRUISE_OFF: Color = (255, 255, 255, 56)    # rgba(255,255,255,0.22)
COVER_LINE: Color = (255, 255, 255, 36)

# left driving group (design px): left 90, top 40, width 360. v14 lifted it (and the camera and the music) from v13.2's
# top 96 so the steering wheel's rim no longer hides its lower rows.
LEFT_TOP = 40.0
LEFT_X, LEFT_W = 90.0, 360.0
LEFT_CX = LEFT_X + LEFT_W * 0.5
SPEED_CY = LEFT_TOP + 70.0                     # row 1: 140 px
CRUISE_CY = LEFT_TOP + 140.0 + 10.0 + 27.0     # row 2: 54 px after a 10 px gap
BAR_Y = LEFT_TOP + 140.0 + 10.0 + 54.0 + 18.0  # row 3: 6 px bar after an 18 px gap
BAR_H = 6.0
TICK_Y = BAR_Y + BAR_H + 6.0               # tick labels: 16 px row, 6 px below the bar
PILL_Y = TICK_Y + 16.0 + 14.0              # row 4: 13 px pills after a 14 px gap
PILL_H, PILL_GAP = 13.0, 10.0
GAUGE_MAX = 200.0

# speed-camera module: left 486, top 40 (LEFT_TOP), width 152, the same two rows
CAM_CX = 486.0 + 76.0
SIGN_R, SIGN_RING_W = 61.0, 11.0
INFO_RING: Color = (37, 99, 235, 255)      # #2563EB, a facility or traffic-information sign
CAUTION_FILL: Color = (255, 196, 0, 255)   # the warning triangle's yellow
SIGN_INK: Color = (10, 10, 12, 255)        # pictograms
SIGNAL_LAMPS: tuple[Color, Color, Color] = ((239, 48, 84, 255), (250, 204, 21, 255), (34, 197, 94, 255))
TRI_HALF_W, TRI_TOP, TRI_BOTTOM = 76.0, -72.0, 60.0   # the warning triangle around the sign's centre
CAPTION_CY = LEFT_TOP + 140.0 + 10.0 + 54.0 + 21.0     # under the distance, on the speed bar's row
CAPTION_SIZE = 22.0

CLOCK_CY = 26.0 + 21.0

# music: right 90, width 360. The design (v14) has a 214 px cover at top 22 (v13.2 centred it on the stage's middle);
# this branch shrinks the cover to 180 (asked for, 2026-12-14) and puts its top on the speed digits' visible top
# (asked for the same day): Asta Sans Regular 156 px digits centred on SPEED_CY start 53 px down (panel y 62, measured
# in a render). Against the design the cover's centre moves down 14 px, the title and artist up 3 px.
MUSIC_CX = DESIGN_W - 90.0 - 180.0
MUSIC_W = 360.0
COVER = 180.0
TITLE_SIZE, ARTIST_SIZE = 40.0, 28.0
MUSIC_H = COVER + 14.0 + TITLE_SIZE * 1.15 + 6.0 + ARTIST_SIZE * 1.15
COVER_Y = 53.0           # the speed digits' visible top (SPEED_CY 110 less ~57 for the 156 px digits)
TITLE_CY = COVER_Y + COVER + 14.0 + TITLE_SIZE * 1.15 * 0.5
ARTIST_CY = COVER_Y + COVER + 14.0 + TITLE_SIZE * 1.15 + 6.0 + ARTIST_SIZE * 1.15 * 0.5

BSD_W = 320.0
ENGAGE_H = 180.0         # this branch (asked for: v14's 132 hardly showed; 12-14 240, then 200; 12-15 180); the design: v14 132, v13.2 76
CURTAIN_H = 80.0
PULSE_S = 1.3
BSD_FADE_S = 0.24
ENGAGE_FADE_S = 0.32
SIGN_FADE_S = 0.2
MAX_DT_S = 0.25          # one frame's step: real time at the HUD's 5-30 FPS, bounded across a stall
SIGNAL_HOLD_S = 0.7      # bridges the gaps of a flashing turn-signal input
LANE_CHANGE_HOLD_S = 0.3  # bridges a dropped frame between laneChangeStarting and laneChangeFinishing
CURTAIN_LOOP_RATE = 0.82  # ambient curtain loops a second
LANE_EFFECT_OFF = 0
LANE_EFFECT_AMBIENT = 1
LANE_EFFECT_SHOOTING_STAR = 2
LANE_TRIGGER_SIGNAL = 0          # ClusterHudLaneChangeEffectTrigger: a turn signal (or openpilot's lane change), white
LANE_TRIGGER_LANE_CHANGE = 1     # openpilot's lane change under way only, white (the default)
LANE_TRIGGER_BOTH = 2            # a turn signal white, openpilot's lane change under way in its own colour
LANE_COLOR_FADE_S = 0.25         # trigger 2: white <-> that colour as openpilot's lane change starts or ends
# The shooting star (the design's lcEffect 'shooting'), in design px along the top edge from the centre.
STAR_LOOP_RATE = 0.95     # loops a second
STAR_TRAVEL = 1120.0      # over a loop, with an ease-out; past the panel edge so the head leaves the screen
STAR_EASE = 1.8
STAR_TAIL = 280.0
STAR_TAIL_HEAD = 0.18     # the white-to-colour part of the tail, as a fraction of STAR_TAIL
STAR_TAIL_H = 6.0
STAR_HEAD_R = 28.0
STAR_HEAD_Y = 3.0
STAR_CLIP_H = 110.0       # the effect stays in its half, above this
SPARK_RATE = 33.0         # a second: the design's 55% chance a frame at 60 FPS
SPARK_DECAY = 1.9         # life (1 -> 0) lost a second
SPARK_MAX = 48
MARQUEE_GAP = 64.0
MARQUEE_SPEED = 56.0     # px/s
MARQUEE_MIN_S = 6.5
MARQUEE_HOLD = 0.14      # fraction of the loop the text rests at its start

# Renewed LXXNATIC TBT card, optional next-turn card, arrival/traffic strip, and TBT-active clock (modes 3-6, 1920x480)
TBT_Y = 10.0
TBT_W = 590.0
TBT_H = 110.0
TBT_R = 6.0
TBT_PAD = 26.0
TBT_ICON = 52.0
TBT_ICON_GLOW = True
TBT_VALUE_SIZE = 55.0
TBT_UNIT_SIZE = 26.0
TBT_ROAD_SIZE = 36.0
TBT_LABEL_SIZE = 26.0
TBT_BORDER_W = 2.5
TBT_BAR_H = 4.0
TBT_APPROACH_BAR = False
TBT_DIVIDER_W = 1.5
TBT_SHOW_NEXT = False
NEXT_W = 188.0
NEXT_H = 36.0
NEXT_GAP = 8.0
NEXT_R = 14.0
NEXT_FONT_SIZE = 17.0
NEXT_LABEL_SIZE = 15.0
NEXT_ICON_SIZE = 19.0
NEXT_TAB_W = NEXT_W
NEXT_TAB_H = NEXT_H
NEXT_TAB_R = NEXT_R
NEXT_TURN_ICON = NEXT_ICON_SIZE
ARRIVAL_W = 580.0
ARRIVAL_BOTTOM = 14.0
ARRIVAL_FONT_SIZE = 28.0
ARRIVAL_MUTED_SIZE = 24.0
ARRIVAL_BAR_H = 7.0
ARRIVAL_BAR_W = ARRIVAL_W - 36.0
ARRIVAL_STRIP_H = ARRIVAL_FONT_SIZE + 18.0 + ARRIVAL_BAR_H + 6.0
ROUTE_CX = DESIGN_W * 0.5
ROUTE_Y = PANEL_H - ARRIVAL_BOTTOM - ARRIVAL_STRIP_H
ROUTE_W = ARRIVAL_W
ROUTE_H = ARRIVAL_STRIP_H
ROUTE_R = 23.0
TBT_CLOCK_X = 1864.0
TBT_CLOCK_Y = 30.0
TBT_CLOCK_SIZE = 40.0
TBT_CLOCK_COLOR: Color = (255, 255, 255, 235)  # #FFFFFF @ 92%
CARD_FILL: Color = (8, 13, 22, 64)             # #080D16 @ 25%
TBT_CARD_FILL: Color = CARD_FILL
NEXT_CARD_FILL: Color = (8, 13, 22, 209)       # #080D16 @ 82%
CARD_FOOT_FILL: Color = NEXT_CARD_FILL
CARD_LINE: Color = (255, 255, 255, 36)
TBT_BORDER: Color = (255, 255, 255, 255)
TBT_ICON_COLOR: Color = (255, 255, 255, 255)
TBT_TEXT_MAIN: Color = (248, 250, 252, 255)
TBT_TEXT_MUTED: Color = (148, 163, 184, 255)
TBT_LABEL_COLOR: Color = (201, 201, 201, 255)  # #C9C9C9
TBT_BAR_FILL: Color = (138, 218, 255, 255)
TBT_BAR_TRACK: Color = (138, 218, 255, 41)
TBT_DIVIDER: Color = (255, 255, 255, 46)
ARRIVAL_SCRIM_TOP: Color = (4, 7, 13, 0)
ARRIVAL_SCRIM_BOT: Color = (4, 7, 13, 209)
TRAFFIC_SMOOTH: Color = (52, 211, 153, 255)
TRAFFIC_SLOW: Color = (251, 191, 36, 255)
TRAFFIC_CONGESTED: Color = (248, 113, 113, 255)
TRAFFIC_PAST_DIM: Color = (6, 9, 15, 133)
NAV_ACCENT: Color = TBT_BAR_FILL
NAV_FADE_S = 0.28


def tbt_card_x(w: float = TBT_W) -> float:
  """Keep the top TBT card centered while staying clear of the speed-camera sign and right panel."""
  return max(662.0, min(1446.0 - w, (DESIGN_W - w) * 0.5))


def round_half_up(value: float) -> int:
  return int(math.floor(value + 0.5))


def display_speed(state: ClusterUiState, is_metric: bool = True) -> int:
  kph = state.display_speed_kph if state.display_speed_kph is not None else state.speed_kph
  kph = max(0.0, float(kph or 0.0))
  return round_half_up(kph if is_metric else kph / 1.609344)


def to_display(kph: float | int | None, is_metric: bool = True) -> int | None:
  if kph is None or kph <= 0:
    return None
  return round_half_up(kph if is_metric else kph / 1.609344)


def engaged(state: ClusterUiState) -> bool:
  """Openpilot in control: longitudinal (cruise engaged) or lateral (LFA)."""
  return state.cruise_display_state == "engaged" or bool(state.lfa_active)


def cruise_on(state: ClusterUiState) -> bool:
  return state.cruise_display_state == "engaged" and bool(state.cruise_kph and state.cruise_kph > 0)


@dataclass(frozen=True, slots=True)
class SafetySign:
  """What the sign module draws. style: "limit" (red ring around the limit), "enforce" (red ring, a pictogram or a
  camera over a label), "info" (the same, blue) or "caution" (a yellow triangle, a pictogram or "!" over a label).
  icon: "camera", "signal" (a horizontal traffic light), "signal_v" (a vertical one), "bump", "!" or ""."""
  kind: int
  style: str
  distance_m: int | None           # None: no distance to show
  limit: int | None = None
  label: str = ""
  icon: str = ""
  caption: str = ""


# Carrot/TMAP SDI codes (carrot_serv's sdi map) -> what they are. The cameras and section enforcement: their sign is the
# limit and the distance, no caption (as the design); the name only captions a camera without its limit.
LIMIT_SIGNS: dict[int, str] = {
  0: "신호·과속", 1: "과속단속", 2: "구간단속 시작", 3: "구간단속 끝", 4: "구간단속 중", 7: "이동식 단속",
  8: "박스형 단속", 75: "후면 단속", 76: "후면 신호·과속",
}
# A camera the car's own navigation flags (carState, see safety_sign_ahead): no SDI code, the limit and, once the
# head unit's road ahead names it, the real distance.
CAR_NAVI_CAMERA = 1000
_ACCIDENT = ("caution", "사고다발", "!", "")
# the other kinds, as the Navdy HUD drew them: (style, label, icon, caption). Kinds not here have no sign.
SIGNS: dict[int, tuple[str, str, str, str]] = {
  5: ("enforce", "꼬리물기", "camera", ""),
  6: ("enforce", "", "signal", "신호단속"),
  9: ("enforce", "BUS", "camera", "버스전용차로"),
  10: ("enforce", "가변차로", "camera", ""),
  11: ("enforce", "갓길", "camera", "갓길단속"),
  12: ("enforce", "끼어들기", "camera", ""),
  13: ("info", "교통수집", "camera", ""),
  14: ("info", "", "camera", "방범 CCTV"),
  15: ("enforce", "과적", "camera", "과적단속"),
  16: ("enforce", "적재불량", "camera", ""),
  17: ("enforce", "P", "", "주차단속"),
  18: ("caution", "일방통행", "!", ""),
  19: ("caution", "철길", "!", "철길건널목"),
  20: ("caution", "어린이", "!", "어린이보호구역"),
  22: ("caution", "", "bump", "과속방지턱"),
  23: ("info", "LPG", "", "LPG 충전소"),
  24: ("info", "터널", "", ""),
  25: ("info", "휴게소", "", ""),
  26: ("info", "톨게이트", "", ""),
  27: ("caution", "안개", "!", "안개주의"),
  28: ("caution", "유해물질", "!", ""),
  29: _ACCIDENT,
  30: ("caution", "급커브", "!", ""),
  31: ("caution", "급커브", "!", ""),
  32: ("caution", "급경사", "!", ""),
  33: ("caution", "야생동물", "!", ""),
  34: ("caution", "시야불량", "!", ""),
  35: ("caution", "시야불량", "!", ""),
  36: ("caution", "시야불량", "!", ""),
  37: ("caution", "", "signal_v", "신호위반다발"),
  38: ("caution", "과속다발", "!", ""),
  39: ("caution", "교통혼잡", "!", ""),
  40: ("caution", "차로선택", "!", "방향별 차로"),
  41: ("caution", "무단횡단", "!", ""),
  **dict.fromkeys((42, 43, 44, 45, 46, 47, 59, 60, 61, 84), _ACCIDENT),
  48: ("caution", "낙석", "!", "낙석주의"),
  49: ("caution", "결빙", "!", "결빙주의"),
  57: ("info", "LPG", "", "휴게소 LPG"),
  63: ("info", "졸음쉼터", "", ""),
  64: ("enforce", "노후경유", "camera", "노후경유차 단속"),
  65: ("enforce", "터널차로", "camera", "터널 차로변경"),
  66: ("caution", "교통약자", "!", "보호구역"),
  68: ("caution", "교통약자", "!", "보호구역"),
  70: ("caution", "교통약자", "!", "보호구역"),
  77: ("caution", "홍수주의", "!", ""),
  78: ("caution", "댐방류", "!", "댐 방류 주의"),
  79: ("caution", "보행자", "!", "보행자 주의"),
  81: ("caution", "홍수", "!", "홍수 심각"),
  82: ("caution", "산사태", "!", "산사태 위험"),
  83: ("caution", "침수주의", "!", ""),
}


def safety_sign(state: ClusterUiState, is_metric: bool = True) -> SafetySign | None:
  """The sign ahead (carrotMan's sdiType/sdiDist/sdiSpeedLimit) drawn for its kind; None without one, for a kind
  with no sign (an IC, a bridge, a school zone's end), or for a camera kind without its limit. The design shows no
  sign for a plain road limit."""
  kind, distance = state.safety_sign_type, state.safety_sign_distance_m
  if kind == CAR_NAVI_CAMERA:
    limit = to_display(state.safety_sign_limit_kph, is_metric)
    shown = int(distance) if distance is not None and distance > 0 else None
    return None if limit is None else SafetySign(kind, "limit", shown, limit)
  if kind is None or kind < 0 or distance is None or distance <= 0:
    return None
  distance = int(distance)
  if kind in LIMIT_SIGNS:
    limit = to_display(state.safety_sign_limit_kph, is_metric)
    if limit is None:
      return SafetySign(kind, "enforce", distance, icon="camera", caption=LIMIT_SIGNS[kind])
    return SafetySign(kind, "limit", distance, limit)
  spec = SIGNS.get(kind)
  if spec is None:
    return None
  style, label, icon, caption = spec
  return SafetySign(kind, style, distance, label=label, icon=icon, caption=caption)


def overspeed(state: ClusterUiState, is_metric: bool = True) -> bool:
  sign = safety_sign(state, is_metric)
  return sign is not None and sign.limit is not None and display_speed(state, is_metric) > sign.limit


def triangle_points(cx: float, cy: float, inset: float = 0.0) -> tuple[tuple[float, float], ...]:
  """The warning triangle (apex up) around (cx, cy), shrunk by inset towards its incentre on every side."""
  top, bottom, half = cy + TRI_TOP, cy + TRI_BOTTOM, TRI_HALF_W
  pts = ((cx, top), (cx + half, bottom), (cx - half, bottom))
  side = math.hypot(half, bottom - top)
  r_in = (2.0 * half * (bottom - top) * 0.5) / ((2.0 * half + 2.0 * side) * 0.5)   # area / semiperimeter
  ix = cx
  iy = bottom - r_in
  k = max(0.0, (r_in - inset) / r_in)
  return tuple((ix + (x - ix) * k, iy + (y - iy) * k) for x, y in pts)


def triangle_width_at(cx: float, cy: float, y: float, inset: float) -> float:
  """The inner triangle's width at height y (0 above its apex)."""
  (ax, ay), (bx, by), _ = triangle_points(cx, cy, inset)
  if y <= ay:
    return 0.0
  return 2.0 * (bx - ax) * min(1.0, (y - ay) / (by - ay))


def distance_text(distance_m: int, is_metric: bool = True) -> tuple[str, str]:
  """445 -> ("445", "m"); 1234 -> ("1.2", "km"); imperial: feet below 0.1 mi."""
  if is_metric:
    if distance_m >= 1000:
      return f"{distance_m / 1000.0:.1f}", "km"
    return str(int(round(distance_m))), "m"
  miles = distance_m / 1609.344
  if miles >= 0.1:
    return f"{miles:.1f}", "mi"
  return str(int(round(distance_m * 3.28084))), "ft"


def limit_font_size(text: str) -> float:
  return 50.0 if len(text) >= 3 else 58.0


def gauge_fraction(value: float | int | None) -> float:
  if value is None:
    return 0.0
  return min(1.0, max(0.0, float(value) / GAUGE_MAX))


def gap_pills(state: ClusterUiState) -> tuple[bool, bool, bool, bool]:
  gap = int(state.cruise_gap or 0) if cruise_on(state) else 0
  return tuple(level <= gap for level in (1, 2, 3, 4))  # type: ignore[return-value]


def pill_rects() -> list[tuple[float, float, float, float]]:
  width = (LEFT_W - 3 * PILL_GAP) / 4
  return [(LEFT_X + i * (width + PILL_GAP), PILL_Y, width, PILL_H) for i in range(4)]


def clock_text(epoch_s: float | None = None) -> str:
  """12-hour, no AM/PM, Korea time: the cluster's own clock (now, or at epoch_s)."""
  return kst_clock_text_12h(now=epoch_s)


def music(state: ClusterUiState) -> tuple[str, str] | None:
  media = state.phone_media
  if media is None:
    return None
  title, artist = (media.title or "").strip(), (media.artist or "").strip()
  if not title and not artist:
    return None
  return title, artist


def marquee(text_w: float, box_w: float, t: float) -> float | None:
  """Scroll offset (px, <= 0) of a line wider than its box, or None when it fits and stays centred.

  The design's CSS loop: rest at the start for 14% of the loop, then slide one text width plus a 64 px gap to the
  left at 56 px/s (at least 6.5 s a loop); a second copy follows so the loop has no jump."""
  if text_w <= box_w + 2.0:
    return None
  shift = text_w + MARQUEE_GAP
  duration = max(MARQUEE_MIN_S, shift / MARQUEE_SPEED)
  p = (t % duration) / duration
  if p <= MARQUEE_HOLD:
    return 0.0
  return -shift * (p - MARQUEE_HOLD) / (1.0 - MARQUEE_HOLD)


def pulse_alpha(t: float) -> float:
  """The collision pulse, 0.22 .. 1.0 every 1.3 s."""
  return 0.22 + 0.78 * (0.5 + 0.5 * math.sin(t / PULSE_S * 2.0 * math.pi))


def ambient_span(phase: float) -> tuple[float, float]:
  """(length px from the centre, alpha) of the ambient curtain at a loop phase 0..1: grows to 960 px with an
  ease-out, holds, then fades as a whole."""
  if phase < 0.58:
    t = phase / 0.58
    return 960.0 * (1.0 - (1.0 - t) ** 2.1), 1.0
  if phase < 0.72:
    return 960.0, 1.0
  return 960.0, 1.0 - (phase - 0.72) / 0.28


def star_travel(phase: float) -> float:
  """How far the shooting star's head is from the centre at a loop phase 0..1."""
  return STAR_TRAVEL * (1.0 - (1.0 - phase) ** STAR_EASE)


@dataclass(slots=True)
class Spark:
  x: float
  y: float
  vx: float
  vy: float
  size: float
  life: float = 1.0

  def advance(self, dt: float) -> None:
    self.x += self.vx * dt
    self.y += self.vy * dt
    self.life -= dt * SPARK_DECAY


def signal_side(state: ClusterUiState) -> str | None:
  """The side the driver is moving to: a lane change in progress, otherwise a single turn signal (hazards: none)."""
  if state.lane_change in ("left", "right"):
    return state.lane_change
  if state.left_signal and not state.right_signal:
    return "left"
  if state.right_signal and not state.left_signal:
    return "right"
  return None


def lane_change_side(state: ClusterUiState) -> str | None:
  """The side openpilot is steering the car to: its lane change under way (modelV2 laneChangeStarting/Finishing). A
  turn signal alone, or one waiting for its lane change (preLaneChange), is not one."""
  if state.lane_change in ("left", "right") and state.lane_change_phase == "changing":
    return state.lane_change
  return None


def lane_change_auto_color(state: ClusterUiState) -> Color:
  """ClusterHudLaneChangeColor's colour (trigger 2 during openpilot's lane change); an unknown value is yellow."""
  choice = getattr(state, "lane_change_color", 0)
  return LANE_CHANGE_AUTO_COLORS[choice] if isinstance(choice, int) and 0 <= choice < len(LANE_CHANGE_AUTO_COLORS) \
    else LANE_CHANGE_YELLOW


@dataclass(frozen=True, slots=True)
class Layout3View:
  t: float                         # monotonic seconds, for the marquee and the pulse
  lane_side: str | None            # where the curtain (or star) runs (see ClusterHudLaneChangeEffectTrigger), else None
  lane_phase: float
  collision: bool                  # signalling into an occupied blind spot
  pulse: float
  bsd_left: float                  # wash opacities 0..1
  bsd_right: float
  engage: float
  sign: SafetySign | None          # the sign to draw: the current one, or the last one while it fades out
  sign_alpha: float
  lane_effect: int = LANE_EFFECT_AMBIENT
  star_travel: float = 0.0         # the shooting star's head, px from the centre
  star_sweep: float = 0.0          # how far the head moved since the last frame (the tail covers it too)
  sparks: tuple[tuple[float, float, float, float], ...] = field(default=())   # (x, y, radius, life)
  signal_side: str | None = None   # the side signalled to (a turn signal or the lane change), for the collision bar
  lane_color: Color = LANE_CHANGE  # the effect's colour: white, or trigger 2's colour during openpilot's lane change
  guidance: RouteGuidance | None = None   # Mode 3-5: active (or fading-out) turn & arrival guidance
  nav: float = 0.0                        # Mode 3-5: 0..1 opacity for top TBT card & bottom arrival strip
  tbt_mode: int = 1                       # ClusterHudTbt: 0 off, 1 TBT + arrival bar, 2 TBT card only
  route_progress: float = 0.0             # 0..1 route progress for the bottom traffic arrival bar


class Layout3Animator:
  """Frame-to-frame state: the curtain loop, the held lane change and signal sides and the CSS-style fades."""

  def __init__(self, seed: int | None = None) -> None:
    self._last: float | None = None
    self._side: str | None = None          # openpilot's lane change under way
    self._side_seen = -1e9
    self._signal: str | None = None        # the collision's: a turn signal or the lane change
    self._signal_seen = -1e9
    self._effect_side: str | None = None   # where the effect runs, per the trigger setting
    self._auto = 0.0                       # trigger 2: 0 white (a turn signal) .. 1 green (openpilot's lane change)
    self._phase = 0.0
    self._effect = LANE_EFFECT_AMBIENT
    self._sweep = 0.0
    self._sparks: list[Spark] = []
    self._spark_due = 0.0
    self._rng = random.Random(seed)
    self._bsd = [0.0, 0.0]
    self._engage = 0.0
    self._sign: SafetySign | None = None
    self._sign_alpha = 0.0
    self._guidance: RouteGuidance | None = None
    self._nav = 0.0
    self._route_total_m: float | None = None
    self._route_progress = 0.0

  @staticmethod
  def _fade(value: float, target: float, dt: float, seconds: float) -> float:
    step = dt / seconds if seconds > 0 else 1.0
    return min(target, value + step) if target > value else max(target, value - step)

  def update(self, state: ClusterUiState, now: float, is_metric: bool = True) -> Layout3View:
    dt = 0.0 if self._last is None else min(MAX_DT_S, max(0.0, now - self._last))
    self._last = now

    if state.lane_change_effect == LANE_EFFECT_OFF:
      effect = LANE_EFFECT_OFF
    elif state.lane_change_effect == LANE_EFFECT_AMBIENT:
      effect = LANE_EFFECT_AMBIENT
    else:
      effect = LANE_EFFECT_SHOOTING_STAR
    if effect != self._effect:
      self._effect = effect
      self._phase = 0.0
      self._sparks.clear()
    side = lane_change_side(state)
    if side is not None:
      self._side = side
      self._side_seen = now
    elif self._side is not None and now - self._side_seen > LANE_CHANGE_HOLD_S:
      self._side = None
    signal = signal_side(state)
    if signal is not None:
      self._signal = signal
      self._signal_seen = now
    elif self._signal is not None and now - self._signal_seen > SIGNAL_HOLD_S:
      self._signal = None
    left_col = self._signal == "left" and bool(state.left_blindspot)
    right_col = self._signal == "right" and bool(state.right_blindspot)

    trigger = state.lane_change_trigger
    if effect == LANE_EFFECT_OFF:
      effect_side, auto = None, 0.0
    elif trigger == LANE_TRIGGER_SIGNAL or (trigger == LANE_TRIGGER_BOTH and self._side is None):
      effect_side, auto = self._signal, 0.0
    else:   # LANE_TRIGGER_LANE_CHANGE, an unknown value too
      effect_side, auto = self._side, 1.0 if trigger == LANE_TRIGGER_BOTH else 0.0
    if effect_side != self._effect_side:
      if self._effect_side is None:
        self._auto = auto              # a new effect starts in its colour
      self._effect_side = effect_side
      self._phase = 0.0
      self._sparks.clear()
    self._auto = auto if effect_side is None else self._fade(self._auto, auto, dt, LANE_COLOR_FADE_S)

    star = effect == LANE_EFFECT_SHOOTING_STAR
    self._sweep = 0.0
    if self._effect_side is not None and effect != LANE_EFFECT_OFF:
      previous = self._phase
      self._phase = (self._phase + dt * (STAR_LOOP_RATE if star else CURTAIN_LOOP_RATE)) % 1.0
      if star and not (left_col or right_col):
        self._step_star(previous, dt)
      else:
        self._sparks.clear()
    else:
      self._phase = 0.0
      self._sparks.clear()
    pulse = pulse_alpha(now)
    for i, (active, col) in enumerate(((state.left_blindspot, left_col), (state.right_blindspot, right_col))):
      self._bsd[i] = pulse if col else self._fade(self._bsd[i], 1.0 if active else 0.0, dt, BSD_FADE_S)
    self._engage = self._fade(self._engage, 1.0 if engaged(state) else 0.0, dt, ENGAGE_FADE_S)
    sign = safety_sign(state, is_metric)
    if sign is not None:
      self._sign = sign
    self._sign_alpha = self._fade(self._sign_alpha, 1.0 if sign is not None else 0.0, dt, SIGN_FADE_S)
    if self._sign_alpha <= 0.0:
      self._sign = None
    raw_tbt = getattr(state, "tbt_mode", 1)
    try:
      tbt_val = int(raw_tbt)
      tbt_mode = tbt_val if tbt_val in (0, 1, 2) else 1
    except (TypeError, ValueError):
      tbt_mode = 1
    raw_guidance = getattr(state, "route_guidance", None)
    nav_on = (tbt_mode != 0) and guidance_visible(raw_guidance)
    if nav_on:
      self._guidance = raw_guidance
      rem = raw_guidance.remaining_distance_m
      if rem is not None and math.isfinite(float(rem)) and float(rem) > 0.0:
        rem_f = float(rem)
        if self._route_total_m is None or rem_f > max(self._route_total_m * 1.15, self._route_total_m + 500.0):
          self._route_total_m = rem_f
        self._route_progress = max(0.0, min(1.0, 1.0 - rem_f / max(1.0, self._route_total_m)))
    self._nav = self._fade(self._nav, 1.0 if nav_on else 0.0, dt, NAV_FADE_S)
    if self._nav <= 0.0:
      self._guidance = None
      self._route_total_m = None
      self._route_progress = 0.0
    return Layout3View(now, self._effect_side, self._phase, left_col or right_col, pulse,
                       self._bsd[0], self._bsd[1], self._engage, self._sign, self._sign_alpha,
                       lane_effect=effect,
                       star_travel=star_travel(self._phase) if star and self._effect_side is not None else 0.0,
                       star_sweep=self._sweep,
                       sparks=tuple((sp.x, sp.y, sp.size, sp.life) for sp in self._sparks), signal_side=self._signal,
                       lane_color=mix(LANE_CHANGE, lane_change_auto_color(state), self._auto),
                       guidance=self._guidance, nav=self._nav, tbt_mode=tbt_mode, route_progress=self._route_progress)

  def _step_star(self, previous: float, dt: float) -> None:
    """Move the sparks and shed new ones along the stretch the head swept this frame, each already aged by the part
    of the frame since it was shed, so a low frame rate leaves a trail instead of a clump at the head."""
    start = star_travel(previous) if self._phase >= previous else 0.0   # a new loop starts at the centre
    end = star_travel(self._phase)
    self._sweep = max(0.0, end - start)
    for spark in self._sparks:
      spark.advance(dt)
    self._sparks = [spark for spark in self._sparks if spark.life > 0.0]

    out = -1.0 if self._effect_side == "left" else 1.0
    self._spark_due += dt * SPARK_RATE
    count = int(self._spark_due)
    self._spark_due -= count
    rng = self._rng
    for i in range(count):
      along = (i + 1) / count            # 1: shed just now, at the head
      x = DESIGN_W * 0.5 + out * (start + (end - start) * along)
      spark = Spark(x, 3.0 + rng.random() * 5.0, -out * (20.0 + rng.random() * 60.0), 14.0 + rng.random() * 28.0,
                    1.5 + rng.random() * 2.0)
      if not 0.0 <= x <= DESIGN_W:
        continue
      spark.advance((1.0 - along) * dt)
      if spark.life > 0.0:
        self._sparks.append(spark)
    if len(self._sparks) > SPARK_MAX:
      del self._sparks[:len(self._sparks) - SPARK_MAX]


def mix(a: Color, b: Color, t: float) -> Color:
  """a at t 0 to b at t 1."""
  t = max(0.0, min(1.0, t))
  return tuple(round(x + (y - x) * t) for x, y in zip(a, b, strict=True))   # type: ignore[return-value]


def over_bg(color: Color, alpha: float) -> Color:
  """color at alpha (times its own alpha) over BG, opaque. The sign module fades this way so its stacked layers (a
  ring under a face, a triangle's rounded corners) never show through each other; only BG is ever behind it."""
  a = max(0.0, min(1.0, alpha)) * color[3] / 255.0
  return (round(BG[0] + (color[0] - BG[0]) * a), round(BG[1] + (color[1] - BG[1]) * a),
          round(BG[2] + (color[2] - BG[2]) * a), 255)


def with_alpha(color: Color, alpha: float) -> Color:
  return color[0], color[1], color[2], max(0, min(255, int(round(color[3] * alpha))))


def rgba(r: int, g: int, b: int, a: float) -> Color:
  return r, g, b, max(0, min(255, int(round(a * 255))))


# Gradient stops (fraction, colour) of the washes, as the design's CSS backgrounds.
BSD_HORIZON_RADIAL = ((0.0, rgba(255, 152, 0, 0.62)), (0.48, rgba(255, 110, 0, 0.24)), (1.0, rgba(255, 110, 0, 0.0)))
BSD_HORIZON_LINEAR = ((0.0, rgba(255, 138, 0, 0.36)), (0.86, rgba(255, 138, 0, 0.0)))
BSD_HORIZON_RADII = (280.0, 220.0)
COLLISION_LINEAR = ((0.0, rgba(239, 68, 68, 0.92)), (0.36, rgba(239, 68, 68, 0.46)), (0.72, rgba(239, 68, 68, 0.12)),
                    (1.0, rgba(239, 68, 68, 0.0)))
COLLISION_RADIAL = ((0.0, rgba(239, 68, 68, 0.74)), (1.0, rgba(239, 68, 68, 0.0)))
COLLISION_RADII = (300.0, 360.0)
ENGAGE_RADIAL = ((0.0, rgba(116, 255, 108, 0.28)), (0.42, rgba(116, 255, 108, 0.22)), (0.68, rgba(124, 255, 107, 0.10)),
                 (1.0, rgba(116, 255, 108, 0.0)))
ENGAGE_RADII = (DESIGN_W * 0.9, 172.0)   # the design's 126 for 132, stretched with it
ENGAGE_LINEAR = ((0.0, rgba(116, 255, 108, 0.19)), (0.42, rgba(116, 255, 108, 0.15)), (0.72, rgba(124, 255, 107, 0.04)),
                 (1.0, rgba(124, 255, 107, 0.0)))
ENGAGE_LINE = ((0.04, rgba(116, 255, 108, 0.0)), (0.30, rgba(116, 255, 108, 0.85)), (0.50, rgba(124, 255, 107, 0.95)),
               (0.70, rgba(116, 255, 108, 0.85)), (0.96, rgba(116, 255, 108, 0.0)))


def curtain_stops(color: Color, alpha: float):
  """The ambient curtain's top-down gradient and its 4 px luminous top edge."""
  r, g, b, _ = color
  body = ((0.0, rgba(r, g, b, 0.58 * alpha)), (0.26, rgba(r, g, b, 0.28 * alpha)), (0.62, rgba(r, g, b, 0.08 * alpha)),
          (1.0, rgba(r, g, b, 0.0)))
  edge = ((0.0, rgba(r, g, b, 0.92 * alpha)), (1.0, rgba(r, g, b, 0.25 * alpha)))
  return body, edge


def star_tail_stops(color: Color, length: float):
  """The shooting star's tail from the head (0) back to its end (1): white into the colour over the design's first
  50 px, then fading out. A tail stretched past STAR_TAIL (to cover a frame's sweep) keeps that 50 px head and
  stretches the fade."""
  r, g, b, _ = color
  length = max(STAR_TAIL, length)
  head_px = STAR_TAIL_HEAD * STAR_TAIL
  stretch = (length - head_px) / (STAR_TAIL - head_px)
  mid = (head_px + (0.6 * STAR_TAIL - head_px) * stretch) / length
  return ((0.0, rgba(255, 255, 255, 0.96)), (head_px / length, rgba(r, g, b, 0.88)), (mid, rgba(r, g, b, 0.25)),
          (1.0, rgba(r, g, b, 0.0)))


def star_head_stops(color: Color):
  """The head's glow, from its centre out to STAR_HEAD_R."""
  r, g, b, _ = color
  return ((0.0, rgba(255, 255, 255, 1.0)), (0.35, rgba(r, g, b, 0.75)), (1.0, rgba(r, g, b, 0.0)))


def collision_bar_stops(pulse: float):
  body = ((0.0, rgba(239, 68, 68, 0.82 * pulse)), (0.28, rgba(239, 68, 68, 0.34 * pulse)), (1.0, rgba(239, 68, 68, 0.0)))
  return body, rgba(239, 68, 68, pulse)


def stop_color(stops, f: float) -> Color:
  """Colour at fraction f along gradient stops (clamped at both ends)."""
  if f <= stops[0][0]:
    return stops[0][1]
  for (f0, c0), (f1, c1) in zip(stops, stops[1:], strict=False):
    if f <= f1:
      t = 0.0 if f1 <= f0 else (f - f0) / (f1 - f0)
      return tuple(int(round(c0[i] + (c1[i] - c0[i]) * t)) for i in range(4))  # type: ignore[return-value]
  return stops[-1][1]


def fixed_codepoints() -> frozenset[int]:
  # the park screen's and Mode 5 TBT/arrival fixed words too, so the first frame loads them once
  return frozenset(ord(c) for c in (
    "0123456789:.-mkftidTG()| ·지금시정차한분간부터월화수목토요일오전후…"
    "도착다음좌우회전직진유턴교차로요금소목적지왼쪽오른쪽방향안내경로"
  ))


SPEED_BUMP_SDI_TYPE = 22


def _int_attr(obj, name: str, default: int = 0) -> int:
  try:
    return int(getattr(obj, name))
  except Exception:
    return default


def _float_attr(obj, name: str) -> float:
  try:
    value = float(getattr(obj, name))
  except Exception:
    return 0.0
  return value if math.isfinite(value) else 0.0


def _text_attr(obj, name: str) -> str:
  try:
    raw = getattr(obj, name)
  except Exception:
    return ""
  if raw is None:
    return ""
  text = str(raw).strip()
  return "" if text.lower() == "null" else text


def guidance_visible(guidance: RouteGuidance | None) -> bool:
  """Whether Mode 5 has active turn or destination guidance to display."""
  if guidance is None:
    return False
  has_turn = (guidance.turn_distance_m is not None and guidance.turn_distance_m > 0.0) or guidance.turn_info > 0
  has_dest = (guidance.remaining_distance_m is not None and guidance.remaining_distance_m > 0.0) or (
    guidance.remaining_time_s is not None and guidance.remaining_time_s > 0.0
  )
  has_text = bool((guidance.road_name or "").strip() or (guidance.maneuver_label or "").strip())
  return bool(guidance.active or has_turn or has_dest or has_text)


def turn_info_from_maneuver(maneuver_type: str, modifier: str) -> int:
  """Map openpilot NavInstruction maneuverType/modifier strings onto carrot xTurnInfo codes."""
  mtype = (maneuver_type or "").strip().lower()
  mod = (modifier or "").strip().lower()
  if mtype == "arrive":
    return 8
  if "uturn" in mod or mtype == "uturn":
    return 7
  if mtype in ("rotary", "roundabout"):
    return 5
  if mtype in ("off ramp", "fork", "merge"):
    if "left" in mod:
      return 3
    if "right" in mod:
      return 4
  if "slight left" in mod:
    return 3
  if "slight right" in mod:
    return 4
  if "left" in mod:
    return 1
  if "right" in mod:
    return 2
  if mtype in ("notification", "continue", "depart", "straight") or "straight" in mod:
    return 0
  return -1


_TURN_ICON_KINDS: dict[int, str] = {
  0: "straight",
  1: "left",
  2: "right",
  3: "slight_left",
  4: "slight_right",
  5: "roundabout",
  6: "tollgate",
  7: "uturn",
  8: "arrive",
}

_TURN_LABELS_KO: dict[int, str] = {
  0: "직진",
  1: "좌회전",
  2: "우회전",
  3: "왼쪽 방향",
  4: "오른쪽 방향",
  5: "회전교차로",
  6: "요금소",
  7: "유턴",
  8: "목적지 도착",
}


def turn_icon_kind(turn_info: int | None) -> str:
  """Vector icon kind for Mode 5 TBT & on-road turn arrows."""
  if turn_info is None:
    return "straight"
  return _TURN_ICON_KINDS.get(int(turn_info), "straight")


def turn_label_ko(turn_info: int | None) -> str:
  if turn_info is None:
    return ""
  return _TURN_LABELS_KO.get(int(turn_info), "")


def format_turn_distance(distance_m: float | int | None, is_metric: bool = True) -> tuple[str, str]:
  """Distance for TBT cards & next-turn tab (rounds to 10 m above 100 m for readability)."""
  if distance_m is None or not math.isfinite(float(distance_m)) or float(distance_m) <= 0.0:
    return "", ""
  meters = float(distance_m)
  if is_metric:
    if meters >= 10_000.0:
      return f"{round_half_up(meters / 1000.0)}", "km"
    if meters >= 1000.0:
      return f"{meters / 1000.0:.1f}", "km"
    if meters >= 100.0:
      return str(round_half_up(meters / 10.0) * 10), "m"
    return str(max(1, round_half_up(meters))), "m"
  miles = meters / 1609.344
  if miles >= 10.0:
    return f"{round_half_up(miles)}", "mi"
  if miles >= 0.1:
    return f"{miles:.1f}", "mi"
  feet = meters * 3.28084
  if feet >= 100.0:
    return str(round_half_up(feet / 10.0) * 10), "ft"
  return str(max(10, round_half_up(feet))), "ft"


def format_arrival_parts(
  guidance: RouteGuidance,
  epoch_s: float | None = None,
  is_metric: bool = True,
) -> tuple[str, str]:
  """(arrival_eta_text, remaining_distance_text) for Mode 5 bottom route strip."""
  eta_text = ""
  if guidance.remaining_time_s is not None and guidance.remaining_time_s > 0.0:
    total_sec = int(round(guidance.remaining_time_s))
    now_dt = datetime.fromtimestamp(epoch_s, tz=KST) if epoch_s is not None else datetime.now(KST)
    arr_dt = now_dt + timedelta(seconds=total_sec)
    total_min = max(1, int(round(total_sec / 60.0)))
    hours, mins = divmod(total_min, 60)
    dur = f"{hours}시간 {mins}분" if hours > 0 and mins > 0 else (f"{hours}시간" if hours > 0 else f"{mins}분")
    eta_text = f"도착 {arr_dt.strftime('%H:%M')} ({dur})"

  dist_text = ""
  if guidance.remaining_distance_m is not None and guidance.remaining_distance_m > 0.0:
    value, unit = format_turn_distance(guidance.remaining_distance_m, is_metric=is_metric)
    if value:
      dist_text = f"{value} {unit}"
  return eta_text, dist_text


def format_arrival_tokens(
  guidance: RouteGuidance,
  epoch_s: float | None = None,
  is_metric: bool = True,
) -> tuple[str, str, str, str]:
  """(eta_time, eta_dur, dist_val, dist_unit) for the renewed arrival strip."""
  eta_time = ""
  eta_dur = ""
  if guidance.remaining_time_s is not None and guidance.remaining_time_s > 0.0:
    total_sec = int(round(guidance.remaining_time_s))
    now_dt = datetime.fromtimestamp(epoch_s, tz=KST) if epoch_s is not None else datetime.now(KST)
    arr_dt = now_dt + timedelta(seconds=total_sec)
    total_min = max(1, int(round(total_sec / 60.0)))
    hours, mins = divmod(total_min, 60)
    eta_time = arr_dt.strftime("%H:%M")
    eta_dur = f"{hours}시간 {mins}분" if hours > 0 and mins > 0 else (f"{hours}시간" if hours > 0 else f"{mins}분")

  dist_val = ""
  dist_unit = ""
  if guidance.remaining_distance_m is not None and guidance.remaining_distance_m > 0.0:
    dist_val, dist_unit = format_turn_distance(guidance.remaining_distance_m, is_metric=is_metric)
  return eta_time, eta_dur, dist_val, dist_unit


def route_guidance_from_messages(carrot_man, nav_instruction=None) -> RouteGuidance | None:
  """Extract Mode 5 RouteGuidance from openpilot carrotMan and navInstruction(Carrot) messages."""
  active_carrot = _int_attr(carrot_man, "activeCarrot", 0) if carrot_man is not None else 0
  turn_info = _int_attr(carrot_man, "xTurnInfo", -1) if carrot_man is not None else -1
  turn_dist = float(_int_attr(carrot_man, "xDistToTurn", 0)) if carrot_man is not None else 0.0
  rem_dist = float(_int_attr(carrot_man, "nGoPosDist", 0)) if carrot_man is not None else 0.0
  rem_time = float(_int_attr(carrot_man, "nGoPosTime", 0)) if carrot_man is not None else 0.0
  road_name = _text_attr(carrot_man, "szTBTMainText") if carrot_man is not None else ""
  maneuver_label = ""
  next_turn_info: int | None = None
  next_turn_dist: float | None = None

  if nav_instruction is not None:
    nav_dist = _float_attr(nav_instruction, "maneuverDistance")
    if turn_dist <= 0.0 and nav_dist > 0.0:
      turn_dist = nav_dist
    nav_rem_dist = _float_attr(nav_instruction, "distanceRemaining")
    if rem_dist <= 0.0 and nav_rem_dist > 0.0:
      rem_dist = nav_rem_dist
    nav_rem_time = _float_attr(nav_instruction, "timeRemaining")
    if rem_time <= 0.0 and nav_rem_time > 0.0:
      rem_time = nav_rem_time
    primary = _text_attr(nav_instruction, "maneuverPrimaryText")
    secondary = _text_attr(nav_instruction, "maneuverSecondaryText")
    if not road_name and primary:
      road_name = primary
    if secondary and secondary != road_name:
      maneuver_label = secondary
    if turn_info < 0:
      turn_info = turn_info_from_maneuver(
        _text_attr(nav_instruction, "maneuverType"),
        _text_attr(nav_instruction, "maneuverModifier"),
      )
    try:
      maneuvers = list(getattr(nav_instruction, "allManeuvers", ()) or ())
    except Exception:
      maneuvers = []
    if len(maneuvers) >= 2:
      nxt = maneuvers[1]
      nxt_info = turn_info_from_maneuver(_text_attr(nxt, "type"), _text_attr(nxt, "modifier"))
      nxt_dist = _float_attr(nxt, "distance")
      if nxt_info >= 0 and nxt_dist > 0.0:
        next_turn_info = nxt_info
        next_turn_dist = nxt_dist

  if not maneuver_label and turn_info >= 0:
    maneuver_label = turn_label_ko(turn_info)

  has_any = (
    active_carrot > 1
    or turn_info >= 0
    or turn_dist > 0.0
    or rem_dist > 0.0
    or rem_time > 0.0
    or bool(road_name)
  )
  if not has_any:
    return None

  turn_dist_opt = turn_dist if turn_dist > 0.0 else None
  progress = max(0.0, min(1.0, 1.0 - turn_dist / 500.0)) if turn_dist_opt is not None else None
  return RouteGuidance(
    turn_info=max(0, turn_info) if turn_info >= 0 else 0,
    turn_distance_m=turn_dist_opt,
    road_name=road_name[:64],
    maneuver_label=maneuver_label[:48],
    next_turn_info=next_turn_info,
    next_turn_distance_m=next_turn_dist,
    remaining_distance_m=rem_dist if rem_dist > 0.0 else None,
    remaining_time_s=rem_time if rem_time > 0.0 else None,
    turn_progress=progress,
    active=active_carrot > 1 or turn_dist > 0.0 or rem_dist > 0.0,
  )


def safety_sign_ahead(carrot_man, safety_factor: float = 1.0,
                      car_state=None) -> tuple[int | None, int | None, int | None]:
  """(carrot SDI type, distance m, posted limit km/h) of the speed camera Carrot is slowing for, else Nones.

  First the navigation app's camera (carrotMan's xSpd*): xSpdLimit is the target, the posted limit times
  AutoNaviSpeedSafetyFactor; this gives the sign's value back. Speed bumps (type 22) are a set speed, not a limit.
  Section enforcement in progress (type 4) gives the distance left.
  Else, as carrot_serv does, the car's own navigation (Hyundai/Kia: carState.speedLimit while the head unit flags a
  camera, which is when carState.speedLimitDistance runs): CAR_NAVI_CAMERA. Its distance is carState.naviCameraDistance,
  the real one from the head unit's road ahead (CAN-FD 0x4BE, opendbc hyundai/navi_camera.py), or None while that has
  not named the camera: speedLimitDistance is only carrot's virtual distance for slowing down (the limit times 6 m,
  starting over while the flag stays on), and a driver took it for the real one (2026-12-14). The sign follows
  carState.naviCameraWarning, the head unit's warning itself: it stays while the accelerator resets speedLimitDistance,
  and a 30 km/h one on a controlled-access road is none (carrot-wip). An older carState without it falls back to
  speedLimitDistance."""
  if carrot_man is not None:
    limit = _int_attr(carrot_man, "xSpdLimit")
    distance = _int_attr(carrot_man, "xSpdDist")
    kind = _int_attr(carrot_man, "xSpdType", -1)
    if limit > 0 and distance > 0 and kind >= 0 and kind != SPEED_BUMP_SDI_TYPE:
      factor = safety_factor if 0.5 <= safety_factor <= 1.5 else 1.0
      return kind, distance, int(round(limit / factor))
  if car_state is not None:
    limit_kph = _float_attr(car_state, "speedLimit")
    real_m = _float_attr(car_state, "naviCameraDistance")
    try:
      warning = bool(car_state.naviCameraWarning)
    except Exception:
      warning = _float_attr(car_state, "speedLimitDistance") > 0.0
    if 0.0 < limit_kph < 255.0 and (warning or real_m > 0.0):
      return CAR_NAVI_CAMERA, max(1, int(round(real_m))) if real_m > 0.0 else None, int(round(limit_kph))
  return None, None, None
