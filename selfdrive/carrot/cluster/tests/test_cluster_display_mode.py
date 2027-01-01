"""ClusterHudDisplayMode: what the external HUD shows. 0 off, 1 ambient, 2 ambient + events, 3 custom cluster,
4 AR camera HUD (Jetson; Mode 3 fallback on comma), 5 AR camera + navi HUD (Jetson; Mode 3 fallback on comma),
6 pure vision camera HUD without AR road overlays (Jetson; Mode 3 fallback on comma)."""
import importlib
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

BUNDLE = Path(__file__).resolve().parents[1]
CARROT = BUNDLE.parent
ROOT = CARROT.parents[1]
if str(BUNDLE) not in sys.path:
  sys.path.insert(0, str(BUNDLE))

from cluster_config import (CLUSTER_DISPLAY_MODE_AR, CLUSTER_DISPLAY_MODE_AR_NAVI, CLUSTER_DISPLAY_MODE_PARAM,
                            CLUSTER_DISPLAY_MODE_VISION, cluster_display_ar_mode, cluster_display_ar_navi_mode,
                            cluster_display_ar_overlays, cluster_display_custom_layout, cluster_display_shows_events,
                            normalize_cluster_display_mode)


def test_mode_values():
  assert [normalize_cluster_display_mode(v) for v in (0, 1, 2, 3, 4, 5, 6)] == [0, 1, 2, 3, 4, 5, 6]
  assert [normalize_cluster_display_mode(v) for v in ("0", b"2", " 5 ", "6")] == [0, 2, 5, 6]
  for bad in (None, -1, 7, 99, "x", b"", True, 2.5j):
    assert normalize_cluster_display_mode(bad) == 1          # unreadable or out of range: the default, 1


def test_events_show_only_in_mode_2():
  assert not cluster_display_shows_events(0)
  assert not cluster_display_shows_events(1)
  assert cluster_display_shows_events(2)
  assert not cluster_display_shows_events(3), "the custom cluster screen shows no comma event in the middle"
  assert not cluster_display_shows_events(4), "Mode 4 AR camera uses layout 3 without ambient event banner"
  assert not cluster_display_shows_events(5), "Mode 5 AR camera + navi uses layout 3 without ambient event banner"
  assert not cluster_display_shows_events(6), "Mode 6 pure vision camera uses layout 3 without ambient event banner"
  assert not cluster_display_shows_events(99)                 # an out-of-range value is the default, 1


def test_modes_3_to_6_use_custom_layout_and_4_to_6_enable_camera():
  assert [m for m in range(-1, 8) if cluster_display_custom_layout(m)] == [3, 4, 5, 6]
  assert all(cluster_display_custom_layout(str(m)) for m in (3, 4, 5, 6))
  assert not cluster_display_custom_layout(None)
  assert (CLUSTER_DISPLAY_MODE_AR, CLUSTER_DISPLAY_MODE_AR_NAVI, CLUSTER_DISPLAY_MODE_VISION) == (4, 5, 6)
  assert [m for m in range(-1, 8) if cluster_display_ar_mode(m)] == [4, 5, 6]
  assert [m for m in range(-1, 8) if cluster_display_ar_overlays(m)] == [4, 5]
  assert [m for m in range(-1, 8) if cluster_display_ar_navi_mode(m)] == [5]


class FakeParams:
  def __init__(self, values):
    self.values = values

  def get_int(self, key):
    if key not in self.values:
      raise KeyError(key)
    return int(self.values[key])

  def get_bool(self, key):
    return bool(self.values.get(key, False))


@pytest.fixture
def autorun(monkeypatch):
  params_mod = ModuleType("openpilot.common.params")
  params_mod.Params = FakeParams
  monkeypatch.setitem(sys.modules, "openpilot.common.params", params_mod)
  monkeypatch.syspath_prepend(str(ROOT))
  sys.modules.pop("selfdrive.carrot.cluster_autorun", None)
  return importlib.import_module("selfdrive.carrot.cluster_autorun")


def test_mode_0_keeps_the_hud_output_off_even_onroad(autorun):
  on = {"IsOnroad": True, "ClusterHudDebug": 0}
  assert autorun._hud_output_allowed(FakeParams({**on, CLUSTER_DISPLAY_MODE_PARAM: 1}))
  assert autorun._hud_output_allowed(FakeParams({**on, CLUSTER_DISPLAY_MODE_PARAM: 2}))
  assert autorun._hud_output_allowed(FakeParams({**on, CLUSTER_DISPLAY_MODE_PARAM: 4}))
  assert autorun._hud_output_allowed(FakeParams({**on, CLUSTER_DISPLAY_MODE_PARAM: 5}))
  assert autorun._hud_output_allowed(FakeParams({**on, CLUSTER_DISPLAY_MODE_PARAM: 6}))
  assert not autorun._hud_output_allowed(FakeParams({**on, CLUSTER_DISPLAY_MODE_PARAM: 0}))
  assert not autorun._hud_output_allowed(FakeParams({"IsOnroad": False, "ClusterHudDebug": 1, CLUSTER_DISPLAY_MODE_PARAM: 0}))
  assert autorun._hud_output_off_reason(FakeParams({**on, CLUSTER_DISPLAY_MODE_PARAM: 0})) == "ClusterHudDisplayMode=0"


def test_a_missing_mode_counts_as_on(autorun):
  assert autorun._hud_output_allowed(FakeParams({"IsOnroad": True, "ClusterHudDebug": 0}))   # an older params build
  assert not autorun._hud_output_allowed(FakeParams({"IsOnroad": False, "ClusterHudDebug": 0}))


def test_the_setting_is_registered_and_in_carrot_web():
  keys = (ROOT / "common" / "params_keys.h").read_text()
  assert '{"ClusterHudDisplayMode", {PERSISTENT, INT, "1"}},' in keys
  catalog = json.loads((ROOT / "selfdrive" / "carrot_settings.json").read_text())
  entry = next(p for p in catalog["params"] if p["name"] == CLUSTER_DISPLAY_MODE_PARAM)
  assert (entry["min"], entry["max"], entry["default"]) == (0, 6, 1)
  for key in ("descr", "edescr", "cdescr"):
    assert all(line in entry[key] for line in ("0:", "1:", "2:", "3:", "4:", "5:", "6:")), key
  sections = [s for c in catalog["menu"] for g in c["groups"] for s in g.get("groups", []) if s.get("id") == "HUD_BASIC"]
  assert sections and CLUSTER_DISPLAY_MODE_PARAM in sections[0]["params"]
