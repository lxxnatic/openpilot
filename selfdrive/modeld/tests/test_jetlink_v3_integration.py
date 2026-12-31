"""Unit tests for comma 4 JetLink V3 USB integration (jetlink_repo + openpilot adapter)."""
import importlib
import json
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[3]


def _ensure_paths():
  for p in (str(ROOT), str(ROOT.parent)):
    if p not in sys.path:
      sys.path.insert(0, p)


def test_jetlink_symlink_and_core_modules_import():
  _ensure_paths()
  assert (ROOT / "jetlink").is_symlink()
  assert (ROOT / "jetlink" / "comma" / "jetlink-root.sh").is_file()
  import jetlink.protocol as P
  import jetlink.spec as S
  from jetlink.openpilot.events import SwapEvents
  from jetlink.openpilot.hooks import Hooks
  assert P.VERSION == 3
  assert P.MAGIC == 0x4B4E4C4A
  assert S.N16_SHA in S.NAV_SHAS
  assert S.LS2_A0_SHA in S.NAV_SHAS
  assert Hooks is not None and SwapEvents is not None


def test_zero_carrot_nas_urls_in_new_jetlink_files():
  targets = [
    ROOT / "openpilot" / "jetlink_adapter.py",
    ROOT / "openpilot" / "jetlink_models.py",
    ROOT / "openpilot" / "jetlink_catalog.py",
    ROOT / "openpilot" / "jetlink_park.py",
    ROOT / "openpilot" / "jetlink_update.py",
    ROOT / "openpilot" / "jetlink_wifi.py",
    ROOT / "selfdrive" / "modeld" / "jetlink_warp.py",
    ROOT / "selfdrive" / "ui" / "mici" / "layouts" / "settings" / "jetlink.py",
    ROOT / "selfdrive" / "carrot" / "web" / "src" / "features" / "tools" / "jetlink_model.js",
  ]
  targets.extend((ROOT / "jetlink_repo" / "jetlink").rglob("*.py"))
  allowed_parallax = 'PARALLAX_URL = "https://upload.shind0.synology.me/models/carrot-parallax-v35-74830595ed4276e9/big_driving_supercombo.onnx"'
  for path in targets:
    for line in path.read_text(encoding="utf-8").splitlines():
      if "shind0.synology.me" in line:
        assert path == ROOT / "openpilot" / "jetlink_models.py" and line.strip() == allowed_parallax, (
          f"Unexpected Carrot NAS URL in {path}: {line}"
        )


def test_jetlink_models_catalog_integrity():
  _ensure_paths()
  from openpilot import jetlink_models as jm
  assert len(jm.MODELS) >= 40
  assert jm.FAIRY in jm.MODELS
  assert jm.SPRINGBOCK in jm.MODELS
  assert jm.ETCW in jm.MODELS
  assert jm.BEHAVIOR in jm.MODELS
  for sha, (name, size, export) in jm.MODELS.items():
    assert len(sha) == 64
    assert isinstance(name, str) and name
    assert isinstance(size, int) and size > 0
    if isinstance(export, str) and export.startswith("http"):
      assert export.startswith("https://")
      assert "shind0.synology.me" not in export


def test_jetlink_catalog_parse_accepts_standard_additions():
  _ensure_paths()
  from openpilot import jetlink_catalog as jc
  from openpilot import jetlink_models as jm
  rows = [{"sha": sha, "size": size, "name": name} for sha, (name, size, _) in jm.MODELS.items()]
  new_sha = "1" * 64
  rows.append({
    "sha": new_sha,
    "size": 766000000,
    "name": "Future Big Model",
    "jetlink": "standard-v1",
    "export": "11111111-2222-3333-4444-555555555555/12800",
  })
  extra = jc.parse(json.dumps(rows).encode())
  assert extra == {new_sha: ("Future Big Model", 766000000, "11111111-2222-3333-4444-555555555555/12800")}


def test_jetlink_adapter_owner_config_and_display_status(monkeypatch):
  _ensure_paths()
  from openpilot import jetlink_adapter as ja

  cfg = ja.owner_config()
  assert cfg.adapter == "openpilot.jetlink_adapter"
  assert cfg.keys.link == "JetlinkUSB"
  assert cfg.keys.big_model == "JetlinkModel"
  assert str(ROOT) in cfg.env["PYTHONPATH"]
  assert ja._adapter_class().WARP_DIR == "selfdrive/modeld/models"
  assert ja._adapter_class().WARP_NAME == "jetlink_warp_{cam_w}x{cam_h}_{model_w}x{model_h}.pkl"

  # Verify display_status maps phases into jetlink_badge.COLORS states ('active', 'ready', 'loading', 'error')
  valid_states = {"active", "ready", "loading", "error"}
  cases = [
    (SimpleNamespace(enabled=True, active=True, phase="active", reason="", progress=None), ("jetSON", "active"), ""),
    (SimpleNamespace(enabled=True, active=False, phase="prepared", reason="", progress=None), ("jetSON READY", "ready"), ""),
    (SimpleNamespace(enabled=True, active=False, phase="preparing", reason="",
                     progress={"stage": "build", "frac": 0.42, "msg": "building"}), ("jetSON", "loading"), "build 42%"),
    (SimpleNamespace(enabled=True, active=False, phase="failed", reason="USB error", progress=None), ("jetSON ERR", "error"), "USB error"),
    (SimpleNamespace(enabled=False, active=False, phase="off", reason="", progress=None), None, ""),
  ]
  fake_params = SimpleNamespace(get_bool=lambda k: k == "JetlinkUSB")
  for status_obj, exp_badge, exp_detail in cases:
    monkeypatch.setattr(ja, "hooks", lambda s=status_obj: SimpleNamespace(status=lambda: s))
    badge, detail = ja.display_status(fake_params)
    assert badge == exp_badge
    assert detail == exp_detail
    if badge is not None:
      assert badge[1] in valid_states


def test_jetlink_update_trt10_and_trt11_release_paths():
  _ensure_paths()
  from openpilot import jetlink_update as ju
  assert ju.next_release("0.10.4-ssikssik-n16.4", trt11=False) == (ju.BRIDGE, ju.BRIDGE_SHA256)
  assert ju.next_release("0.10.4-ssikssik-0.9.4", trt11=False) == (ju.TARGET, ju.SHA256)
  assert ju.next_release(ju.TARGET, trt11=False) is None
  assert ju.next_release("0.11.2-ssikssik-0.9.5", trt11=True) == (ju.TRT11_TARGET, ju.TRT11_SHA256)
  assert ju.next_release(ju.TRT11_TARGET, trt11=True) is None
  assert ju.trt11_peer({"device": "Orin-sm87", "trt_version": "11.0.1"}) is True
  assert ju.trt11_peer({"device": "Orin-sm87", "trt_version": "10.3.0"}) is False


def test_jetlink_park_monitor_stationary_window(tmp_path, monkeypatch):
  _ensure_paths()
  from openpilot import jetlink_park as jp
  monkeypatch.setattr(jp, "PARK", tmp_path / "park")
  monkeypatch.setattr(jp, "REQUEST", tmp_path / "req")
  monkeypatch.setattr(jp, "DONE", tmp_path / "done")

  clock = [1_000_000_000]
  monkeypatch.setattr(jp.time, "monotonic_ns", lambda: clock[0])

  class FakeSM:
    valid = {"carState": True, "carControl": True, "selfdriveState": True}
    @property
    def logMonoTime(self):
      return {"carState": clock[0], "carControl": clock[0], "selfdriveState": clock[0]}
    def __getitem__(self, k):
      if k == "carState":
        return SimpleNamespace(canValid=True, gearShifter="park", standstill=True, vEgo=0.0)
      return SimpleNamespace(enabled=False, latActive=False, longActive=False, active=False)

  params = SimpleNamespace(get_bool=lambda k: k == "JetlinkUSB")
  mon = jp.ParkMonitor()
  assert mon.update(FakeSM(), params) is False
  assert jp.in_park() is False
  clock[0] += 600_000_000
  assert mon.update(FakeSM(), params) is False
  assert jp.in_park() is True
  jp.request()
  assert jp.servicing() is True
  clock[0] += 200_000_000
  assert mon.update(FakeSM(), params) is True
  token = jp.pending()
  assert token > 0
  jp.complete(token)
  assert jp.pending() == 0


def test_drive_model_selection_promotes_model_offroad():
  _ensure_paths()
  from openpilot.jetlink_adapter import DriveModelSelection, MODEL_KEY, NEXT_MODEL_KEY, USB_KEY
  from openpilot.jetlink_models import SPRINGBOCK

  store = {USB_KEY: True, NEXT_MODEL_KEY: {"sha256": SPRINGBOCK, "boot": "boot-1"}}

  class FakeParams:
    def get_bool(self, k): return bool(store.get(k, False))
    def get(self, k): return store.get(k)
    def put(self, k, v): store[k] = v

  params = FakeParams()
  sel = DriveModelSelection()
  sel.update(params, started=False)
  assert store[MODEL_KEY]["sha256"] == SPRINGBOCK
  assert store[MODEL_KEY]["displayName"] == "Springbok"


def test_swap_events_without_cereal_schema_changes():
  _ensure_paths()
  from jetlink.openpilot.events import SwapEvents
  swaps = SwapEvents(0.01)  # 100 Hz selfdrived loop
  # Small model running initially
  flags = swaps.update(True, False, False, "ready")
  assert not flags.link_lost and not flags.no_entry
  # Promote to Jetson big model
  flags = swaps.update(True, True, False, "running")
  assert flags.no_entry and flags.settling
  # Run through 1 s proving window
  for _ in range(105):
    flags = swaps.update(True, True, False, "running")
  assert not flags.no_entry and not flags.settling
  # Simulate USB cable drop while engaged -> triggers link_lost + settling
  flags = swaps.update(True, False, True, "retrying")
  assert flags.link_lost and flags.settling


def test_params_keys_header_declares_all_jetlink_keys():
  header = (ROOT / "common" / "params_keys.h").read_text(encoding="utf-8")
  for key in ("JetlinkUSB", "JetlinkProgress", "JetlinkSpec", "JetlinkModel",
              "JetlinkNextModel", "JetlinkWifi", "JetlinkWifiStatus"):
    assert f'"{key}"' in header


def test_egpu_model_web_api_jetlink_endpoints(monkeypatch, tmp_path):
  import asyncio
  _ensure_paths()
  fake_aiohttp = types.ModuleType("aiohttp")
  class FakeResponse:
    def __init__(self, data, status=200, headers=None):
      self.data, self.status, self.headers = data, status, headers or {}
  fake_web = SimpleNamespace(
    Request=object,
    Response=object,
    Application=object,
    json_response=lambda data, status=200, headers=None: FakeResponse(data, status, headers),
    HTTPServiceUnavailable=RuntimeError,
    HTTPForbidden=PermissionError,
    HTTPUnsupportedMediaType=ValueError,
    HTTPBadRequest=ValueError,
  )
  fake_aiohttp.web = fake_web
  monkeypatch.setitem(sys.modules, "aiohttp", fake_aiohttp)

  from openpilot import jetlink_park
  from openpilot.jetlink_models import FAIRY, SPRINGBOCK
  monkeypatch.setattr(jetlink_park, "PARK", tmp_path / "park")
  monkeypatch.setattr(jetlink_park, "REQUEST", tmp_path / "req")
  monkeypatch.setattr(jetlink_park, "DONE", tmp_path / "done")

  store = {"IsOffroad": True, "IsOnroad": False, "JetlinkUSB": False}
  class FakeParams:
    def get_bool(self, k): return bool(store.get(k, False))
    def get(self, k): return store.get(k)
    def put_bool(self, k, v): store[k] = bool(v)
    def put(self, k, v, block=False): store[k] = v
    def remove(self, k): store.pop(k, None)

  spec = importlib.util.spec_from_file_location(
    "openpilot.selfdrive.carrot.server.features.egpu_model_jetlink_test",
    ROOT / "selfdrive" / "carrot" / "server" / "features" / "egpu_model.py",
  )
  mod = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(mod)
  monkeypatch.setattr(mod, "HAS_PARAMS", True)
  monkeypatch.setattr(mod, "Params", FakeParams)
  monkeypatch.setattr("openpilot.selfdrive.modeld.model_library.status", lambda: {"models": [], "selected": "stock"})
  monkeypatch.setattr("openpilot.jetlink_adapter.adapter", lambda: SimpleNamespace(
    get=lambda k: store.get(k),
    put=lambda k, v, block=False: store.__setitem__(k, v),
    remove=lambda k: store.pop(k, None),
    model_root=lambda: tmp_path,
  ))

  class FakeReq:
    def __init__(self, body): self._body = body
    async def json(self): return self._body

  # 1. Enable JetlinkUSB offroad
  res = asyncio.run(mod.api_library(FakeReq({"action": "orin_usb", "model": True})))
  assert res.status == 200 and res.data["ok"] is True
  assert store["JetlinkUSB"] is True
  assert res.data["library"]["orin_enabled"] is True
  assert res.data["library"]["orin_model"] == FAIRY
  assert len(res.data["library"]["orin_models"]) >= 40
  assert len(res.data["library"]["orin_groups"]) >= 6

  # 2. Choose Springbok ONNX big model
  res2 = asyncio.run(mod.api_library(FakeReq({"action": "orin", "model": SPRINGBOCK})))
  assert res2.status == 200 and res2.data["ok"] is True
  assert store["JetlinkNextModel"]["sha256"] == SPRINGBOCK
  assert res2.data["library"]["orin_next_model"] == SPRINGBOCK

  # 3. Wi-Fi view reflects enabled/editable state
  wv = mod.wifi_view(FakeParams())
  assert wv == {"enabled": True, "editable": True, "state": "off", "trusted": False, "peer": None}


def test_parallax_model_selection_and_catalog_compat(monkeypatch, tmp_path):
  _ensure_paths()
  from jetlink.spec import PARALLAX_BYTES, PARALLAX_SHA
  from openpilot import jetlink_catalog as jc
  from openpilot import jetlink_models as jm
  from openpilot.jetlink_adapter import DriveModelSelection, MODEL_KEY, NEXT_MODEL_KEY, USB_KEY

  store = {USB_KEY: True, "IsOffroad": True, "IsOnroad": False, "ParallaxMode": 0, MODEL_KEY: {"sha256": jm.SPRINGBOCK}}

  class FakeParams:
    def get_bool(self, k): return bool(store.get(k, False))
    def get_int(self, k): return int(store.get(k, 0))
    def get(self, k): return store.get(k)
    def put(self, k, v, block=False): store[k] = v
    def remove(self, k): store.pop(k, None)

  p = FakeParams()
  assert not jm.parallax_requested(p)
  assert jm.base_sha(PARALLAX_SHA) == jm.SPRINGBOCK
  assert jm.effective_sha(p, jm.SPRINGBOCK) == jm.SPRINGBOCK
  assert jm.effective_sha(p, jm.FAIRY) == jm.FAIRY
  assert jm.lookup(PARALLAX_SHA)[0] == "Springbok + Parallax V4.4.6"

  # Enabling ParallaxMode=3 promotes Springbok -> PARALLAX_SHA offroad, leaves Fairy untouched.
  store["ParallaxMode"] = 3
  assert jm.parallax_requested(p)
  assert jm.effective_sha(p, jm.SPRINGBOCK) == PARALLAX_SHA
  assert jm.effective_sha(p, jm.FAIRY) == jm.FAIRY
  sel = DriveModelSelection()
  sel.update(p, started=False)
  assert store[MODEL_KEY]["sha256"] == PARALLAX_SHA

  # Disabling ParallaxMode demotes PARALLAX_SHA -> SPRINGBOCK.
  store["ParallaxMode"] = 0
  assert jm.effective_sha(p, PARALLAX_SHA) == jm.SPRINGBOCK
  sel.update(p, started=False)
  assert store[MODEL_KEY]["sha256"] == jm.SPRINGBOCK

  # Remote catalog collision guards.
  base = [{"sha": sha, "size": row[1]} for sha, row in jm.MODELS.items()]
  assert jc.parse(json.dumps(base).encode()) == {}
  with_px = base + [{"sha": PARALLAX_SHA, "size": PARALLAX_BYTES, "name": "Springbok + Parallax V4.4.6", "jetlink": "standard-v1"}]
  assert jc.parse(json.dumps(with_px).encode()) == {}
  for bad_row in (
    {"sha": PARALLAX_SHA, "size": PARALLAX_BYTES - 1},
    {"sha": PARALLAX_SHA[:16] + "0" * 48, "size": 123, "name": "Collide", "jetlink": "standard-v1"},
    {"sha": "f" * 64, "size": 123, "name": "Springbok + Parallax V4.4.6", "jetlink": "standard-v1"},
  ):
    with pytest.raises(ValueError):
      jc.parse(json.dumps(base + [bad_row]).encode())

  # egpu_model.jetson_library() exposes Parallax entry right after Springbok plus base SHAs.
  fake_aiohttp = types.ModuleType("aiohttp")
  fake_aiohttp.web = SimpleNamespace(Request=object, Response=object, Application=object, json_response=lambda d, **kw: d)
  monkeypatch.setitem(sys.modules, "aiohttp", fake_aiohttp)
  spec = importlib.util.spec_from_file_location(
    "openpilot.selfdrive.carrot.server.features.egpu_model_px_test",
    ROOT / "selfdrive" / "carrot" / "server" / "features" / "egpu_model.py",
  )
  mod = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(mod)
  monkeypatch.setattr(mod, "HAS_PARAMS", True)
  monkeypatch.setattr(mod, "Params", lambda: p)
  monkeypatch.setattr("openpilot.selfdrive.modeld.model_library.status", lambda: {"models": [], "selected": "stock"})
  monkeypatch.setattr("openpilot.jetlink_adapter.adapter", lambda: SimpleNamespace(model_root=lambda: tmp_path))

  store["ParallaxMode"] = 2
  store[MODEL_KEY] = {"sha256": PARALLAX_SHA}
  store[NEXT_MODEL_KEY] = {"sha256": jm.SPRINGBOCK}
  lib = mod.jetson_library()
  shas = [row[0] for row in lib["orin_models"]]
  assert shas[shas.index(jm.SPRINGBOCK) + 1] == PARALLAX_SHA
  assert lib["orin_model"] == PARALLAX_SHA
  assert lib["orin_base_model"] == jm.SPRINGBOCK
  assert lib["orin_next_model"] is None
  assert lib["orin_next_base_model"] is None


