import math
import numpy as np
import os
import time
import wave


from cereal import car, messaging
from openpilot.common.basedir import BASEDIR
from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.params import Params
from openpilot.common.realtime import Ratekeeper
from openpilot.common.utils import retry
from openpilot.common.swaglog import cloudlog

from openpilot.system import micd
from openpilot.system.hardware import HARDWARE

SAMPLE_RATE = 48000
SAMPLE_BUFFER = 4096 # (approx 100ms)
MAX_VOLUME = 1.0
MIN_VOLUME = 0.1
SELFDRIVE_STATE_TIMEOUT = 5 # 5 seconds
FILTER_DT = 1. / (micd.SAMPLE_RATE / micd.FFT_SAMPLES)

AMBIENT_DB = 22 # DB where MIN_VOLUME is applied
DB_SCALE = 30 # AMBIENT_DB + DB_SCALE is where MAX_VOLUME is applied

VOLUME_BASE = 20
if HARDWARE.get_device_type() == "tizi":
  AMBIENT_DB = 30
  VOLUME_BASE = 10

AudibleAlert = car.CarControl.HUDControl.AudibleAlert
ENGAGE_VOLUME_ALERTS = frozenset({
  AudibleAlert.engage,
  AudibleAlert.disengage,
  AudibleAlert.reverseGear,
})


sound_list: dict[int, tuple[str, int | None, float]] = {
  # AudibleAlert, file name, play count (none for infinite)
  AudibleAlert.engage: ("engage.wav", 1, MAX_VOLUME),
  AudibleAlert.disengage: ("disengage.wav", 1, MAX_VOLUME),
  AudibleAlert.refuse: ("refuse.wav", 1, MAX_VOLUME),

  AudibleAlert.prompt: ("prompt.wav", 1, MAX_VOLUME),
  AudibleAlert.promptRepeat: ("prompt.wav", None, MAX_VOLUME),
  AudibleAlert.promptDistracted: ("prompt_distracted.wav", None, MAX_VOLUME),

  AudibleAlert.warningSoft: ("warning_soft.wav", None, MAX_VOLUME),
  AudibleAlert.warningImmediate: ("warning_immediate.wav", None, MAX_VOLUME),

  AudibleAlert.longEngaged: ("tici_engaged.wav", None, MAX_VOLUME),
  AudibleAlert.longDisengaged: ("tici_disengaged.wav", None, MAX_VOLUME),
  AudibleAlert.trafficSignGreen: ("traffic_sign_green.wav", None, MAX_VOLUME),
  AudibleAlert.trafficSignChanged: ("traffic_sign_changed.wav", None, MAX_VOLUME),
  AudibleAlert.bsdWarning: ("audio_car_watchout.wav", None, MAX_VOLUME),
  AudibleAlert.laneChange: ("audio_lane_change.wav", None, MAX_VOLUME),
  AudibleAlert.stopStop: ("audio_stopstop.wav", None, MAX_VOLUME),
  AudibleAlert.stopping: ("audio_stopping.wav", None, MAX_VOLUME),
  AudibleAlert.speedDown:  ("audio_speed_down.wav", None, MAX_VOLUME),
  AudibleAlert.audioTurn: ("audio_turn.wav", None, MAX_VOLUME),
  AudibleAlert.reverseGear: ("reverse_gear.wav", 1, MAX_VOLUME),
  AudibleAlert.audio1: ("audio_1.wav", None, MAX_VOLUME),
  AudibleAlert.audio2: ("audio_2.wav", None, MAX_VOLUME),
  AudibleAlert.audio3: ("audio_3.wav", None, MAX_VOLUME),
  AudibleAlert.audio4: ("audio_4.wav", None, MAX_VOLUME),
  AudibleAlert.audio5: ("audio_5.wav", None, MAX_VOLUME),
  AudibleAlert.audio6: ("audio_6.wav", None, MAX_VOLUME),
  AudibleAlert.audio7: ("audio_7.wav", None, MAX_VOLUME),
  AudibleAlert.audio8: ("audio_8.wav", None, MAX_VOLUME),
  AudibleAlert.audio9: ("audio_9.wav", None, MAX_VOLUME),
  AudibleAlert.audio10: ("audio_10.wav", None, MAX_VOLUME),
}
if HARDWARE.get_device_type() == "tizi":
  sound_list.update({
    AudibleAlert.engage: ("engage_tizi.wav", 1, MAX_VOLUME),
    AudibleAlert.disengage: ("disengage_tizi.wav", 1, MAX_VOLUME),
  })


def _param_string(value) -> str:
  if isinstance(value, (bytes, bytearray, memoryview)):
    return bytes(value).decode("utf-8", errors="replace")
  return str(value or "")


def read_volume_adjust(params, key: str, default_pct: int = 100) -> float:
  raw = params.get(key)
  if raw is None or _param_string(raw).strip() == "":
    setting = default_pct
  else:
    try:
      setting = int(_param_string(raw).strip())
    except (ValueError, TypeError):
      setting = default_pct
  if key == "SoundVolumeAdjust" and setting == -1:
    return 1.0
  return max(0.0, min(2.0, float(setting) / 100.0))


def read_sound_language_setting(params) -> str:
  try:
    sound_lang = _param_string(params.get("SoundLanguageSetting")).strip()
    if sound_lang and sound_lang.lower() != "auto":
      return sound_lang
  except Exception:
    pass
  return _param_string(params.get("LanguageSetting")).strip() or "en"


def sound_asset_dir_for_language(lang: str | bytes | None) -> str:
  normalized = _param_string(lang).strip().replace("_", "-").lower()
  if normalized.startswith("main-"):
    normalized = normalized[5:]
  if normalized == "ko" or normalized.startswith("ko-"):
    return "sounds"
  if normalized in ("zh-chs", "zh-hans") or normalized.startswith("zh"):
    return "sounds_chs"
  return "sounds_eng"


def resolve_sound_path(sound_dir: str, fallback_dir: str, filename: str) -> str:
  path = os.path.join(sound_dir, filename)
  if os.path.exists(path):
    return path

  fallback_path = os.path.join(fallback_dir, filename)
  if os.path.exists(fallback_path):
    return fallback_path

  prompt_path = os.path.join(fallback_dir, "prompt.wav")
  if os.path.exists(prompt_path):
    cloudlog.error(f"soundd missing asset {filename}, using prompt.wav")
    return prompt_path

  raise FileNotFoundError(f"soundd missing assets: {path}, {fallback_path}, and {prompt_path}")


def check_selfdrive_timeout_alert(sm):
  ss_missing = time.monotonic() - sm.recv_time['selfdriveState']

  if ss_missing > SELFDRIVE_STATE_TIMEOUT:
    if sm['selfdriveState'].enabled and (ss_missing - SELFDRIVE_STATE_TIMEOUT) < 10:
      return True

  return False


def linear_resample(samples, original_rate, new_rate):
  if original_rate == new_rate:
    return samples

  resampling_factor = float(new_rate) / original_rate
  num_resampled_samples = int(len(samples) * resampling_factor)
  positions = np.arange(num_resampled_samples) / resampling_factor
  resampled = np.interp(positions, np.arange(len(samples)), samples)
  resampled[positions >= len(samples) - 1] = 0.
  return resampled.astype(np.float32)


class Soundd:
  def __init__(self):
    self.params = Params()
    self.soundVolumeAdjust = read_volume_adjust(self.params, "SoundVolumeAdjust", 100)
    self.engageVolumeAdjust = read_volume_adjust(self.params, "SoundVolumeAdjustEngage", 50)
    self.carrot_count_down = 0

    self.lang = read_sound_language_setting(self.params)
    self.next_param_check_time = 0.0
    self.load_sounds()

    self.current_alert = AudibleAlert.none
    self.base_volume = MIN_VOLUME
    self.current_volume = self.base_volume * self.soundVolumeAdjust
    self.current_sound_frame = 0

    self.selfdrive_timeout_alert = False

    self.spl_filter_weighted = FirstOrderFilter(0, 2.5, FILTER_DT, initialized=False)

  def load_sounds(self):
    loaded: dict[int, np.ndarray] = {}
    assets_root = os.path.join(BASEDIR, "selfdrive", "assets")
    lang_dir_name = sound_asset_dir_for_language(self.lang)
    sound_dir = os.path.join(assets_root, lang_dir_name)
    fallback_dir = os.path.join(assets_root, "sounds_eng")

    # Load all sounds
    for sound in sound_list:
      filename, play_count, volume = sound_list[sound]
      path = resolve_sound_path(sound_dir, fallback_dir, filename)
      with wave.open(path, 'r') as wavefile:
        assert wavefile.getsampwidth() == 2
        actual_sample_rate = wavefile.getframerate()
        nchannels = wavefile.getnchannels()
        assert nchannels in [1, 2]
        length = wavefile.getnframes()
        frames = wavefile.readframes(length)

      samples = np.frombuffer(frames, dtype=np.int16)
      if nchannels == 2:
        samples = samples[0::2] / 2 + samples[1::2] / 2

      resampled_samples = linear_resample(samples, actual_sample_rate, SAMPLE_RATE) * volume
      loaded[sound] = resampled_samples.astype(np.float32) / (2**16/2)

    # The audio callback must never see a partially populated table.
    self.loaded_sounds = loaded

  def refresh_params(self) -> None:
    now = time.monotonic()
    if now < self.next_param_check_time:
      return
    self.next_param_check_time = now + 1.0

    self.soundVolumeAdjust = read_volume_adjust(self.params, "SoundVolumeAdjust", 100)
    self.engageVolumeAdjust = read_volume_adjust(self.params, "SoundVolumeAdjustEngage", 50)
    if self.current_alert == AudibleAlert.none:
      self.current_volume = self.base_volume * self.soundVolumeAdjust
      lang = read_sound_language_setting(self.params)
      if lang != self.lang:
        self.lang = lang
        self.load_sounds()

  def get_sound_data(self, frames): # get "frames" worth of data from the current alert sound, looping when required

    ret = np.zeros(frames, dtype=np.float32)
    alert = self.current_alert
    volume = self.current_volume
    engage_scale = self.engageVolumeAdjust if alert in ENGAGE_VOLUME_ALERTS else 1.0

    if alert != AudibleAlert.none and alert in self.loaded_sounds:
      num_loops = sound_list[alert][1]
      sound_data = self.loaded_sounds[alert]
      written_frames = 0

      current_sound_frame = self.current_sound_frame % len(sound_data)
      loops = self.current_sound_frame // len(sound_data)

      while written_frames < frames and (num_loops is None or loops < num_loops):
        available_frames = sound_data.shape[0] - current_sound_frame
        frames_to_write = min(available_frames, frames - written_frames)
        ret[written_frames:written_frames+frames_to_write] = sound_data[current_sound_frame:current_sound_frame+frames_to_write]
        written_frames += frames_to_write
        self.current_sound_frame += frames_to_write
        current_sound_frame = self.current_sound_frame % len(sound_data)
        loops = self.current_sound_frame // len(sound_data)

    return np.clip(ret * (volume * engage_scale), -1.0, 1.0)

  def callback(self, data_out: np.ndarray, frames: int, time, status) -> None:
    if status:
      cloudlog.warning(f"soundd stream over/underflow: {status}")

    data_out[:frames, 0] = self.get_sound_data(frames)

  def update_alert(self, new_alert):
    if new_alert != AudibleAlert.none and new_alert not in self.loaded_sounds:
      cloudlog.error(f"soundd received unsupported alert {new_alert}")
      new_alert = AudibleAlert.none
    current_alert_played_once = (
      self.current_alert == AudibleAlert.none or
      self.current_alert not in self.loaded_sounds or
      self.current_sound_frame >= len(self.loaded_sounds[self.current_alert])
    )
    if self.current_alert != new_alert and (new_alert != AudibleAlert.none or current_alert_played_once):
      self.current_alert = new_alert
      self.current_sound_frame = 0

  def update_carrot_alert(self, sm, new_alert):
    if new_alert == AudibleAlert.none:
      count_down = sm['carrotMan'].leftSec
      if self.carrot_count_down != count_down:
        self.carrot_count_down = count_down
        if count_down == 0:
          new_alert = AudibleAlert.longDisengaged
        elif 0 < count_down <= 10:
          new_alert = getattr(AudibleAlert, f'audio{count_down}')
        elif count_down == 11:
          new_alert = AudibleAlert.promptDistracted

    return new_alert

  def get_audible_alert(self, sm):
    if sm.updated['selfdriveState'] or sm.updated['carrotMan']:
      new_alert = sm['selfdriveState'].alertSound.raw
      new_alert = self.update_carrot_alert(sm, new_alert)
      self.update_alert(new_alert)
    elif check_selfdrive_timeout_alert(sm):
      self.update_alert(AudibleAlert.warningImmediate)
      self.selfdrive_timeout_alert = True
    elif self.selfdrive_timeout_alert:
      self.update_alert(AudibleAlert.none)
      self.selfdrive_timeout_alert = False

  def calculate_volume(self, weighted_db):
    volume = ((weighted_db - AMBIENT_DB) / DB_SCALE) * (MAX_VOLUME - MIN_VOLUME) + MIN_VOLUME
    return math.pow(VOLUME_BASE, (np.clip(volume, MIN_VOLUME, MAX_VOLUME) - 1))

  @retry(attempts=10, delay=3)
  def get_stream(self, sd):
    # reload sounddevice to reinitialize portaudio
    sd._terminate()
    sd._initialize()
    return sd.OutputStream(channels=1, samplerate=SAMPLE_RATE, callback=self.callback, blocksize=SAMPLE_BUFFER)

  def soundd_thread(self):
    # sounddevice must be imported after forking processes
    import sounddevice as sd
    micd.patch_sounddevice(sd)

    sm = messaging.SubMaster(['selfdriveState', 'soundPressure', 'carrotMan'])

    with self.get_stream(sd) as stream:
      rk = Ratekeeper(20)

      cloudlog.info(f"soundd stream started: {stream.samplerate=} {stream.channels=} {stream.dtype=} {stream.device=}, {stream.blocksize=}")
      print(f"soundd stream started: {stream.samplerate=} {stream.channels=} {stream.dtype=} {stream.device=}, {stream.blocksize=}")
      while True:
        sm.update(0)
        self.refresh_params()

        if sm.updated['soundPressure'] and self.current_alert == AudibleAlert.none: # only update volume filter when not playing alert
          self.spl_filter_weighted.update(sm["soundPressure"].soundPressureWeightedDb)
          self.base_volume = self.calculate_volume(float(self.spl_filter_weighted.x))
          self.current_volume = self.base_volume * self.soundVolumeAdjust

        self.get_audible_alert(sm)

        rk.keep_time()

        assert stream.active


def main():
  s = Soundd()
  s.soundd_thread()


if __name__ == "__main__":
  main()
