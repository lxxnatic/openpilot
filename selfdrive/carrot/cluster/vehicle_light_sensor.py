"""Stdlib-only vehicle CAN light sensor decoder and debounced theme detector.

Publishes the latest decoded vehicle ambient light reading from card.py to a
small /dev/shm JSON file (off the real-time loop) so Jetson/HUD processes can
read it with zero cereal CAN subscription overhead and zero pyray/numpy deps.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import time
from typing import Any, Iterable

VEHICLE_LIGHT_SHM_PATH = Path("/dev/shm/lxxnatic-vehicle-light.json")
VEHICLE_LIGHT_LAMP_HOLD_S = 0.2
VEHICLE_LIGHT_DARK_HOLD_S = 1.0
VEHICLE_LIGHT_LIGHT_HOLD_S = 2.0
VEHICLE_LIGHT_STALE_S = 10.0
VEHICLE_LIGHT_SOURCE_PRIORITY_HOLD_S = 3.0
VEHICLE_LIGHT_SHM_HEARTBEAT_S = 1.0
VEHICLE_LIGHT_SHM_POLL_S = 0.2

def _build_crc16_xmodem_table() -> tuple[int, ...]:
    table: list[int] = []
    for i in range(256):
        crc = i << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
        table.append(crc)
    return tuple(table)


_CRC16_XMODEM_TABLE = _build_crc16_xmodem_table()


def dbc_unsigned(data: bytes, start: int, length: int, byte_order: str) -> int:
    if length <= 0:
        return 0
    if byte_order == "le":
        return (int.from_bytes(data, "little") >> start) & ((1 << length) - 1)
    value = 0
    bit = start
    for _ in range(length):
        if bit < 0 or bit // 8 >= len(data):
            return value
        value = (value << 1) | ((data[bit // 8] >> (bit % 8)) & 1)
        bit = bit + 15 if bit % 8 == 0 else bit - 1
    return value


def hkg_canfd_crc16(address: int, data: bytes) -> int:
    crc = 0
    for i in range(2, len(data)):
        crc = ((crc << 8) ^ _CRC16_XMODEM_TABLE[(crc >> 8) ^ data[i]]) & 0xFFFF
    crc = ((crc << 8) ^ _CRC16_XMODEM_TABLE[(crc >> 8) ^ (address & 0xFF)]) & 0xFFFF
    crc = ((crc << 8) ^ _CRC16_XMODEM_TABLE[(crc >> 8) ^ ((address >> 8) & 0xFF)]) & 0xFFFF
    length = len(data)
    if length == 8:
        crc ^= 0x5F29
    elif length == 16:
        crc ^= 0x041D
    elif length == 24:
        crc ^= 0x819D
    elif length == 32:
        crc ^= 0x9F5B
    return crc


@dataclass(frozen=True)
class VehicleLightReading:
    is_dark: bool
    source: str
    priority: int = 10
    raw_level: float | None = None
    mono_time: float = 0.0
    is_lamp_state: bool = False


def _target_addresses_for(brand: str, is_canfd: bool) -> frozenset[int]:
    if brand == "hyundai":
        if is_canfd:
            return frozenset({0x4F2, 0x41A, 0x41C, 0x11A, 0x2BA})
        return frozenset({0x541, 0x553})
    if brand == "toyota":
        return frozenset({0x622})
    if brand == "volkswagen":
        return frozenset({0x5A0, 0x658})
    if brand == "honda":
        return frozenset({0x374, 0x37B})
    if brand == "ford":
        return frozenset({0x3C3, 0x083})
    if brand == "tesla":
        return frozenset({0x3DF})
    if brand == "subaru":
        return frozenset({0x3AC})
    if brand == "gm":
        return frozenset({0x310})
    return frozenset()


class VehicleCanLightDecoder:
    """Extracts auto-light / headlamp and ambient day/night state directly from vehicle CAN frames."""

    def __init__(
        self,
        brand: str = "",
        is_canfd: bool = False,
        shm_path: Path | None = None,
    ) -> None:
        self.brand = str(brand or "").strip().lower()
        self.is_canfd = bool(is_canfd)
        self.shm_path = VEHICLE_LIGHT_SHM_PATH if shm_path is None else Path(shm_path)
        self.target_addresses: frozenset[int] = _target_addresses_for(self.brand, self.is_canfd)

        self._latest: VehicleLightReading | None = None
        self._seen_0x11a_dark = False
        self._seen_0x4f2_valid = False
        self._seen_0x41a_on = False
        self._seen_sources: set[str] = set()
        self._vw_rls_dark: bool | None = None

        self._last_shm_write_t = -1e9
        self._last_shm_sig: tuple[bool, str, bool] | None = None

    @classmethod
    def from_car_params(cls, CP: Any, shm_path: Path | None = None) -> VehicleCanLightDecoder:
        brand = str(getattr(CP, "brand", "") or "").strip().lower()
        is_canfd = False
        if brand == "hyundai":
            try:
                from opendbc.car.hyundai.values import HyundaiFlags

                is_canfd = bool(int(getattr(CP, "flags", 0)) & int(HyundaiFlags.CANFD))
            except Exception:
                is_canfd = False
        return cls(brand=brand, is_canfd=is_canfd, shm_path=shm_path)

    @property
    def latest(self) -> VehicleLightReading | None:
        return self._latest

    def _accept_candidate(self, candidate: VehicleLightReading) -> None:
        self._seen_sources.add(candidate.source)
        current = self._latest
        if (
            current is None
            or candidate.priority >= current.priority
            or (candidate.mono_time - current.mono_time) > VEHICLE_LIGHT_SOURCE_PRIORITY_HOLD_S
        ):
            self._latest = candidate

    def _decode_hyundai_canfd(self, address: int, dat: bytes, t: float) -> VehicleLightReading | None:
        if address == 0x4F2:
            if len(dat) != 8:
                return None
            daytime_drl = dbc_unsigned(dat, 44, 1, "le")
            night_lowbeam = dbc_unsigned(dat, 45, 1, "le")
            if (daytime_drl ^ night_lowbeam) != 1:
                return None
            self._seen_0x4f2_valid = True
            return VehicleLightReading(
                is_dark=bool(night_lowbeam),
                source="hyundai_canfd:LAMP_MONITOR(0x4f2)",
                priority=45,
                mono_time=t,
                is_lamp_state=True,
            )
        if address == 0x41A:
            if len(dat) != 8 or not any(dat):
                return None
            high_beam = dbc_unsigned(dat, 42, 1, "le")
            low_beam = dbc_unsigned(dat, 46, 1, "le")
            lamp_on = bool(low_beam or high_beam)
            if lamp_on:
                self._seen_0x41a_on = True
                prio = 40
            else:
                prio = 40 if (self._seen_0x41a_on or self._seen_0x4f2_valid) else 25
            return VehicleLightReading(
                is_dark=lamp_on,
                source="hyundai_canfd:IBU_HEADLAMP(0x41a)",
                priority=prio,
                mono_time=t,
                is_lamp_state=True,
            )
        if address == 0x41C:
            if len(dat) != 8:
                return None
            raw_level_int = dbc_unsigned(dat, 24, 10, "le")
            if not (256 <= raw_level_int < 1023):
                return None
            is_dark = bool(dbc_unsigned(dat, 19, 1, "be"))
            return VehicleLightReading(
                is_dark=is_dark,
                source="hyundai_canfd:LIGHT_SENSOR(0x41c)",
                priority=30,
                raw_level=float(raw_level_int),
                mono_time=t,
                is_lamp_state=True,
            )
        if address == 0x11A:
            if len(dat) != 16:
                return None
            if int.from_bytes(dat[:2], "little") != hkg_canfd_crc16(0x11A, dat):
                return None
            hba_opt = dbc_unsigned(dat, 24, 2, "le")
            amb = dbc_unsigned(dat, 37, 2, "le")
            if amb == 1:
                self._seen_0x11a_dark = True
                return VehicleLightReading(
                    is_dark=True,
                    source="hyundai_canfd:FR_CMR_01(0x11a)",
                    priority=20,
                    mono_time=t,
                )
            if amb == 0 and (hba_opt == 1 or self._seen_0x11a_dark):
                return VehicleLightReading(
                    is_dark=False,
                    source="hyundai_canfd:FR_CMR_01(0x11a)",
                    priority=20,
                    mono_time=t,
                )
            return None
        if address == 0x2BA:
            if len(dat) != 32:
                return None
            if int.from_bytes(dat[:2], "little") != hkg_canfd_crc16(0x2BA, dat):
                return None
            ifs_sta = dbc_unsigned(dat, 24, 2, "le")
            amb = dbc_unsigned(dat, 30, 2, "le")
            if ifs_sta == 1 and amb in (0, 1):
                return VehicleLightReading(
                    is_dark=(amb == 1),
                    source="hyundai_canfd:FR_CMR_04(0x2ba)",
                    priority=15,
                    mono_time=t,
                )
            return None
        return None

    def _decode_hyundai_can(self, address: int, dat: bytes, t: float) -> VehicleLightReading | None:
        if len(dat) != 8:
            return None
        if address == 0x541:
            head_low = dbc_unsigned(dat, 31, 1, "le")
            head_high = dbc_unsigned(dat, 32, 1, "le")
            return VehicleLightReading(
                is_dark=bool(head_low or head_high),
                source="hyundai_can:CGW1_HEADLAMP(0x541)",
                priority=40,
                mono_time=t,
                is_lamp_state=True,
            )
        if address == 0x553:
            auto_val = dbc_unsigned(dat, 16, 1, "le")
            av_tail = dbc_unsigned(dat, 20, 1, "le")
            auto_opt = dbc_unsigned(dat, 54, 1, "le")
            return VehicleLightReading(
                is_dark=bool(auto_val or av_tail),
                source="hyundai_can:CGW2_AUTOLIGHT(0x553)",
                priority=25 if auto_opt else 15,
                mono_time=t,
                is_lamp_state=False,
            )
        return None

    def _decode_message(self, address: int, dat: bytes, t: float) -> VehicleLightReading | None:
        brand = self.brand
        if brand == "hyundai":
            if self.is_canfd:
                return self._decode_hyundai_canfd(address, dat, t)
            return self._decode_hyundai_can(address, dat, t)
        if brand == "toyota":
            if address == 0x622 and len(dat) == 8:
                low = dbc_unsigned(dat, 29, 1, "be")
                high = dbc_unsigned(dat, 30, 1, "be")
                return VehicleLightReading(
                    is_dark=bool(low or high),
                    source="toyota:LIGHT_STALK(0x622)",
                    priority=20,
                    mono_time=t,
                    is_lamp_state=True,
                )
            return None
        if brand == "volkswagen":
            if address == 0x5A0 and len(dat) == 8:
                lux = float(dbc_unsigned(dat, 8, 10, "le")) * 6.0
                if lux <= 150.0:
                    self._vw_rls_dark = True
                elif lux >= 300.0:
                    self._vw_rls_dark = False
                elif self._vw_rls_dark is None:
                    self._vw_rls_dark = lux < 220.0
                return VehicleLightReading(
                    is_dark=bool(self._vw_rls_dark),
                    source="volkswagen:RLS_01(0x5a0)",
                    priority=25,
                    raw_level=lux,
                    mono_time=t,
                    is_lamp_state=False,
                )
            if address == 0x658 and len(dat) == 8:
                dunkel = dbc_unsigned(dat, 49, 1, "le")
                abblend = dbc_unsigned(dat, 13, 1, "le")
                fern = dbc_unsigned(dat, 14, 1, "le")
                return VehicleLightReading(
                    is_dark=bool(dunkel or abblend or fern),
                    source="volkswagen:Licht_vorne_01(0x658)",
                    priority=35,
                    mono_time=t,
                    is_lamp_state=True,
                )
            return None
        if brand == "honda":
            if address == 0x374 and len(dat) == 8:
                return VehicleLightReading(
                    is_dark=bool(dbc_unsigned(dat, 54, 1, "be")),
                    source="honda:STALK_STATUS(0x374)",
                    priority=20,
                    mono_time=t,
                    is_lamp_state=True,
                )
            if address == 0x37B and len(dat) == 8:
                low = dbc_unsigned(dat, 35, 1, "be")
                high = dbc_unsigned(dat, 34, 1, "be")
                return VehicleLightReading(
                    is_dark=bool(low or high),
                    source="honda:STALK_STATUS_2(0x37b)",
                    priority=18,
                    mono_time=t,
                    is_lamp_state=True,
                )
            return None
        if brand == "ford":
            if address == 0x3C3 and len(dat) == 8:
                low_on = dbc_unsigned(dat, 4, 1, "be")
                high_on = dbc_unsigned(dat, 1, 1, "be")
                return VehicleLightReading(
                    is_dark=bool(low_on or high_on),
                    source="ford:BCM_Lamp_Stat_FD1(0x3c3)",
                    priority=35,
                    mono_time=t,
                    is_lamp_state=True,
                )
            if address == 0x083 and len(dat) == 8:
                sns = dbc_unsigned(dat, 15, 3, "be")
                if sns in (0, 2, 3):
                    return VehicleLightReading(
                        is_dark=True,
                        source="ford:LghtAmb_D_Sns(0x083)",
                        priority=25,
                        raw_level=float(sns),
                        mono_time=t,
                        is_lamp_state=False,
                    )
                if sns in (1, 4):
                    return VehicleLightReading(
                        is_dark=False,
                        source="ford:LghtAmb_D_Sns(0x083)",
                        priority=25,
                        raw_level=float(sns),
                        mono_time=t,
                        is_lamp_state=False,
                    )
            return None
        if brand == "tesla":
            if address == 0x3DF and len(dat) == 8:
                return VehicleLightReading(
                    is_dark=bool(dbc_unsigned(dat, 22, 1, "le")),
                    source="tesla:UI_status2(0x3df)",
                    priority=25,
                    mono_time=t,
                    is_lamp_state=True,
                )
            return None
        if brand == "subaru":
            if address == 0x3AC and len(dat) == 8:
                low = dbc_unsigned(dat, 57, 1, "le")
                high = dbc_unsigned(dat, 58, 1, "le")
                return VehicleLightReading(
                    is_dark=bool(low or high),
                    source="subaru:BodyInfo(0x3ac)",
                    priority=20,
                    mono_time=t,
                    is_lamp_state=True,
                )
            return None
        if brand == "gm":
            # Strictly require len == 6 to avoid 2-byte ASCMHeadlight sharing 0x310.
            if address == 0x310 and len(dat) == 6:
                valid = dbc_unsigned(dat, 5, 1, "be") == 0
                stat = dbc_unsigned(dat, 7, 2, "be")
                if valid and stat in (1, 2):
                    return VehicleLightReading(
                        is_dark=(stat == 1),
                        source="gm:Body_Info_FOB(0x310)",
                        priority=20,
                        mono_time=t,
                        is_lamp_state=True,
                    )
            return None
        return None

    def update_message(
        self,
        address: int,
        dat: bytes,
        src: int = 0,
        now: float | None = None,
    ) -> VehicleLightReading | None:
        if address not in self.target_addresses:
            return None
        if src < 0 or src >= 128:
            return None
        t = time.monotonic() if now is None else float(now)
        raw = bytes(dat) if not isinstance(dat, bytes) else dat
        reading = self._decode_message(address, raw, t)
        if reading is not None:
            self._accept_candidate(reading)
        return reading

    def update_can_list(self, can_list: Iterable[Iterable[Any]], now: float | None = None) -> VehicleLightReading | None:
        if not self.target_addresses:
            return self._latest
        t = time.monotonic() if now is None else float(now)
        target_addresses = self.target_addresses
        for packet in can_list:
            for msg in packet:
                address = getattr(msg, "address", -1)
                if address not in target_addresses:
                    continue
                src = getattr(msg, "src", -1)
                if src < 0 or src >= 128:
                    continue
                dat = getattr(msg, "dat", b"")
                raw = bytes(dat) if not isinstance(dat, bytes) else dat
                reading = self._decode_message(address, raw, t)
                if reading is not None:
                    self._accept_candidate(reading)
        return self._latest

    def publish_shm_if_needed(self, now: float | None = None) -> bool:
        latest = self._latest
        if latest is None:
            return False
        t = time.monotonic() if now is None else float(now)
        if (t - latest.mono_time) > VEHICLE_LIGHT_STALE_S:
            return False
        sig = (latest.is_dark, latest.source, latest.is_lamp_state)
        if sig == self._last_shm_sig and (t - self._last_shm_write_t) < VEHICLE_LIGHT_SHM_HEARTBEAT_S:
            return False
        payload = json.dumps(
            {
                "is_dark": bool(latest.is_dark),
                "source": latest.source,
                "priority": int(latest.priority),
                "raw_level": latest.raw_level,
                "mono_time": float(latest.mono_time),
                "is_lamp_state": bool(latest.is_lamp_state),
                "seen_sources": sorted(self._seen_sources),
            },
            separators=(",", ":"),
        ).encode("utf-8")
        tmp_path = self.shm_path.with_name(f"{self.shm_path.name}.tmp.{os.getpid()}")
        try:
            self.shm_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path.write_bytes(payload)
            os.replace(tmp_path, self.shm_path)
            self._last_shm_write_t = t
            self._last_shm_sig = sig
            return True
        except OSError:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            return False

    def clear_shm(self) -> None:
        self._last_shm_sig = None
        self._last_shm_write_t = -1e9
        try:
            self.shm_path.unlink(missing_ok=True)
        except OSError:
            pass


def read_vehicle_light_shm(shm_path: Path = VEHICLE_LIGHT_SHM_PATH) -> VehicleLightReading | None:
    try:
        doc = json.loads(shm_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(doc, dict):
        return None
    is_dark = doc.get("is_dark")
    source = doc.get("source")
    mono_time = doc.get("mono_time")
    priority = doc.get("priority", 10)
    raw_level = doc.get("raw_level")
    is_lamp_state = bool(doc.get("is_lamp_state", False))
    if type(is_dark) is not bool or not isinstance(source, str) or not source:
        return None
    try:
        mono_f = float(mono_time)
        prio_i = int(priority)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(mono_f):
        return None
    level_f: float | None = None
    if raw_level is not None:
        try:
            cand = float(raw_level)
        except (TypeError, ValueError):
            cand = math.nan
        if math.isfinite(cand):
            level_f = cand
    return VehicleLightReading(
        is_dark=is_dark,
        source=source,
        priority=prio_i,
        raw_level=level_f,
        mono_time=mono_f,
        is_lamp_state=is_lamp_state,
    )


class VehicleLightThemeDetector:
    """Debounces VehicleLightReading samples into a stable day/night boolean."""

    def __init__(
        self,
        *,
        shm_path: Path | None = None,
        lamp_hold_seconds: float = VEHICLE_LIGHT_LAMP_HOLD_S,
        dark_hold_seconds: float = VEHICLE_LIGHT_DARK_HOLD_S,
        light_hold_seconds: float = VEHICLE_LIGHT_LIGHT_HOLD_S,
        stale_seconds: float = VEHICLE_LIGHT_STALE_S,
        shm_poll_seconds: float = VEHICLE_LIGHT_SHM_POLL_S,
    ) -> None:
        self.shm_path = VEHICLE_LIGHT_SHM_PATH if shm_path is None else Path(shm_path)
        self.lamp_hold_seconds = float(lamp_hold_seconds)
        self.dark_hold_seconds = float(dark_hold_seconds)
        self.light_hold_seconds = float(light_hold_seconds)
        self.stale_seconds = float(stale_seconds)
        self.shm_poll_seconds = float(shm_poll_seconds)

        self._is_dark: bool | None = None
        self._source: str | None = None
        self._raw_level: float | None = None
        self._last_valid_mono: float | None = None
        self._pending_target: bool | None = None
        self._pending_since: float | None = None
        self._last_shm_poll_t: float | None = None

    @property
    def is_dark(self) -> bool | None:
        return self._is_dark

    @property
    def source(self) -> str | None:
        return self._source

    @property
    def raw_level(self) -> float | None:
        return self._raw_level

    def summary(self) -> str | None:
        if self._is_dark is None or not self._source:
            return None
        if self._raw_level is not None:
            level_str = f"{int(round(self._raw_level))}" if abs(self._raw_level - round(self._raw_level)) < 0.05 else f"{self._raw_level:.1f}"
            return f"vehicle {self._source} level={level_str}"
        return f"vehicle {self._source}"

    def reset(self) -> None:
        self._is_dark = None
        self._source = None
        self._raw_level = None
        self._last_valid_mono = None
        self._pending_target = None
        self._pending_since = None

    def update_reading(self, reading: VehicleLightReading | None, now: float | None = None) -> bool | None:
        t = time.monotonic() if now is None else float(now)
        valid = False
        if reading is not None and math.isfinite(reading.mono_time):
            age = t - reading.mono_time
            if 0.0 <= age <= self.stale_seconds:
                valid = True

        if not valid or reading is None:
            if (
                self._is_dark is not None
                and self._last_valid_mono is not None
                and 0.0 <= (t - self._last_valid_mono) <= self.stale_seconds
            ):
                self._pending_target = None
                self._pending_since = None
                return self._is_dark
            self.reset()
            return None

        self._source = reading.source
        self._raw_level = reading.raw_level
        self._last_valid_mono = reading.mono_time

        if self._is_dark is None:
            self._is_dark = bool(reading.is_dark)
            self._pending_target = None
            self._pending_since = None
            return self._is_dark

        target = bool(reading.is_dark)
        if target == self._is_dark:
            self._pending_target = None
            self._pending_since = None
            return self._is_dark

        if self._pending_target != target or self._pending_since is None:
            self._pending_target = target
            self._pending_since = t
            return self._is_dark

        if reading.is_lamp_state:
            hold = self.lamp_hold_seconds
        else:
            hold = self.dark_hold_seconds if target else self.light_hold_seconds
        if (t - self._pending_since) + 1e-9 >= hold:
            self._is_dark = target
            self._pending_target = None
            self._pending_since = None
        return self._is_dark

    def update_from_shm(self, now: float | None = None) -> bool | None:
        t = time.monotonic() if now is None else float(now)
        if self._last_shm_poll_t is not None and (t - self._last_shm_poll_t) < self.shm_poll_seconds:
            if (
                self._is_dark is not None
                and self._last_valid_mono is not None
                and (t - self._last_valid_mono) > self.stale_seconds
            ):
                self.reset()
            return self._is_dark
        self._last_shm_poll_t = t
        reading = read_vehicle_light_shm(self.shm_path)
        return self.update_reading(reading, now=t)
