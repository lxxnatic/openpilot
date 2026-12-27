import ast
import json
import os
from pathlib import Path
from types import SimpleNamespace


REPO_ROOT = Path(__file__).resolve().parents[3]


def _load_soundd_helpers():
  source = (REPO_ROOT / "selfdrive/ui/soundd.py").read_text(encoding="utf-8")
  tree = ast.parse(source)
  wanted = {"_param_string", "read_volume_adjust", "read_sound_language_setting", "sound_asset_dir_for_language", "resolve_sound_path"}
  nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
  errors = []
  ns = {
    "os": os,
    "cloudlog": SimpleNamespace(error=errors.append),
    "_errors": errors,
  }
  exec(compile(ast.Module(body=nodes, type_ignores=[]), "<soundd>", "exec"), ns)
  return ns


class FakeParams:
  def __init__(self, values=None, raise_keys=()):
    self.values = dict(values or {})
    self.raise_keys = set(raise_keys)

  def get(self, key):
    if key in self.raise_keys:
      raise KeyError(key)
    return self.values.get(key)


def test_read_volume_adjust_handles_auto_unset_and_bounds():
  ns = _load_soundd_helpers()
  read = ns["read_volume_adjust"]

  assert read(FakeParams({"SoundVolumeAdjust": "-1"}), "SoundVolumeAdjust", 100) == 1.0
  assert read(FakeParams({"SoundVolumeAdjust": b"-1"}), "SoundVolumeAdjust", 100) == 1.0
  assert read(FakeParams({"SoundVolumeAdjustEngage": "-1"}), "SoundVolumeAdjustEngage", 50) == 0.0
  assert read(FakeParams({}), "SoundVolumeAdjust", 100) == 1.0
  assert read(FakeParams({"SoundVolumeAdjust": "   "}), "SoundVolumeAdjust", 100) == 1.0
  assert read(FakeParams({"SoundVolumeAdjust": "bad"}), "SoundVolumeAdjust", 100) == 1.0
  assert read(FakeParams({}), "SoundVolumeAdjustEngage", 50) == 0.5
  assert read(FakeParams({"SoundVolumeAdjust": "0"}), "SoundVolumeAdjust", 100) == 0.0
  assert read(FakeParams({"SoundVolumeAdjust": "150"}), "SoundVolumeAdjust", 100) == 1.5
  assert read(FakeParams({"SoundVolumeAdjust": "300"}), "SoundVolumeAdjust", 100) == 2.0


def test_sound_asset_dir_for_language_and_setting_fallback():
  ns = _load_soundd_helpers()
  asset_dir = ns["sound_asset_dir_for_language"]
  read_lang = ns["read_sound_language_setting"]

  assert asset_dir("ko") == "sounds"
  assert asset_dir("main_ko") == "sounds"
  assert asset_dir(b"ko-KR") == "sounds"
  assert asset_dir("zh-CHS") == "sounds_chs"
  assert asset_dir("main_zh-CHS") == "sounds_chs"
  assert asset_dir("zh_Hans") == "sounds_chs"
  assert asset_dir("en") == "sounds_eng"
  assert asset_dir(None) == "sounds_eng"

  assert read_lang(FakeParams({"LanguageSetting": "main_ko"}, raise_keys=("SoundLanguageSetting",))) == "main_ko"
  assert read_lang(FakeParams({"SoundLanguageSetting": "auto", "LanguageSetting": "main_zh-CHS"})) == "main_zh-CHS"
  assert read_lang(FakeParams({"SoundLanguageSetting": "ko", "LanguageSetting": "en"})) == "ko"
  assert read_lang(FakeParams({})) == "en"


def test_resolve_sound_path_fallback_order(tmp_path):
  ns = _load_soundd_helpers()
  resolve = ns["resolve_sound_path"]

  ko_dir = tmp_path / "sounds"
  eng_dir = tmp_path / "sounds_eng"
  ko_dir.mkdir()
  eng_dir.mkdir()
  (eng_dir / "prompt.wav").write_bytes(b"prompt")
  (eng_dir / "only_eng.wav").write_bytes(b"eng")
  (ko_dir / "local.wav").write_bytes(b"ko")

  assert resolve(str(ko_dir), str(eng_dir), "local.wav") == str(ko_dir / "local.wav")
  assert resolve(str(ko_dir), str(eng_dir), "only_eng.wav") == str(eng_dir / "only_eng.wav")
  assert resolve(str(ko_dir), str(eng_dir), "missing.wav") == str(eng_dir / "prompt.wav")
  assert ns["_errors"]


def test_micd_patch_sounddevice_defines_reshape_array():
  source = (REPO_ROOT / "system/micd.py").read_text(encoding="utf-8")
  tree = ast.parse(source)
  fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "patch_sounddevice")

  class FakeArray:
    def reshape(self, rows, cols):
      return (rows, cols)

  class FakeNp:
    @staticmethod
    def frombuffer(buffer, dtype=None):
      assert buffer == b"pcm"
      assert dtype == "float32"
      return FakeArray()

  ns = {"np": FakeNp}
  exec(compile(ast.Module(body=[fn], type_ignores=[]), "<micd>", "exec"), ns)
  sd = SimpleNamespace()
  ns["patch_sounddevice"](sd)
  assert sd._array(b"pcm", 1, "float32") == (-1, 1)

  assert "patch_sounddevice(sd)" in source
  soundd_src = (REPO_ROOT / "selfdrive/ui/soundd.py").read_text(encoding="utf-8")
  assert "micd.patch_sounddevice(sd)" in soundd_src
  assert "AMBIENT_DB = 22" in soundd_src
  assert "current_sound_frame = self.current_sound_frame % len(sound_data)" in soundd_src
  assert "loops = self.current_sound_frame // len(sound_data)" in soundd_src
  assert "Params().get_int(\"SoundVolumeAdjustEngage\")" not in soundd_src


def test_volume_defaults_and_easter_egg_removed():
  params_keys = (REPO_ROOT / "common/params_keys.h").read_text(encoding="utf-8")
  assert '{"SoundVolumeAdjust", {PERSISTENT, INT, "100"}}' in params_keys
  assert '{"SoundVolumeAdjustEngage", {PERSISTENT, INT, "50"}}' in params_keys

  catalog = json.loads((REPO_ROOT / "selfdrive/carrot_settings.json").read_text(encoding="utf-8"))
  by_name = {p["name"]: p for p in catalog["params"]}
  assert by_name["SoundVolumeAdjust"]["min"] == 0
  assert by_name["SoundVolumeAdjust"]["default"] == 100
  assert by_name["SoundVolumeAdjustEngage"]["min"] == 0
  assert by_name["SoundVolumeAdjustEngage"]["default"] == 50

  index_html = (REPO_ROOT / "selfdrive/carrot/web/index.html").read_text(encoding="utf-8")
  assert "effects.js" not in index_html
  assert not (REPO_ROOT / "selfdrive/carrot/web/js/shared/ui/effects.js").exists()
