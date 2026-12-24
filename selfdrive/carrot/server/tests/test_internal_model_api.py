import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

from openpilot.selfdrive.modeld import internal_model as im


@pytest.fixture
def feature(monkeypatch, tmp_path):
  monkeypatch.setenv("CARROT_INTERNAL_MODEL_DIR", str(tmp_path / "internal"))
  spec = importlib.util.spec_from_file_location(
    "openpilot.selfdrive.carrot.server.features.internal_model_test",
    Path(__file__).parents[1] / "features/internal_model.py",
  )
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  monkeypatch.setattr(module.parked_model, "_path", lambda name: str(tmp_path / name))
  module.state = {"onroad": False, "engaged": False, "egpu": False}
  params = SimpleNamespace(get_bool=lambda key: {"IsOnroad": module.state["onroad"], "IsOffroad": not module.state["onroad"],
                                                 "IsEngaged": module.state["engaged"],
                                                 "UsbGpuActive": module.state["egpu"]}.get(key, False))
  monkeypatch.setattr(module, "_params", lambda: params)
  return module


class Request:
  def __init__(self, body):
    self.body = body

  async def json(self):
    if isinstance(self.body, Exception):
      raise self.body
    return self.body


def call(handler, body=None):
  response = asyncio.run(handler(Request(body)))
  import json
  return response.status, json.loads(response.body)


def test_status_lists_the_catalog_and_defaults_to_stock(feature):
  status, payload = call(feature.api_status)
  assert status == 200 and payload["requested"] == im.STOCK_ID and payload["phase"] == "stock"
  assert [m["id"] for m in payload["models"]] == [m.id for m in im.CATALOG]
  assert payload["can_select"] is True and payload["active"] == im.STOCK_ID


def test_select_writes_the_request_offroad(feature):
  status, payload = call(feature.api_select, {"id": "SCARAB"})
  assert status == 200 and payload["requested"] == "SCARAB" and payload["phase"] == "waiting"
  assert im.requested_model().id == "SCARAB"


@pytest.mark.parametrize("key", ["onroad", "engaged"])
def test_select_is_refused_while_driving(feature, key):
  feature.state[key] = True
  status, payload = call(feature.api_select, {"id": "SCARAB"})
  assert status == 409 and not payload["ok"] and im.requested_model().id == im.STOCK_ID
  _, payload = call(feature.api_status)
  assert payload["can_select"] is False and "live_switch" not in payload


@pytest.mark.parametrize("body", [{"id": "NOPE"}, {}, ["SCARAB"], ValueError("bad json")])
def test_select_rejects_unknown_models_and_bad_bodies(feature, body):
  status, payload = call(feature.api_select, body)
  assert status == 400 and not payload["ok"]


def test_status_reports_progress_and_fallback_for_the_requested_model(feature):
  scarab = im.find("SCARAB")
  im.write_request(scarab)
  im.write_json(im.status_path(), {"sha256": scarab.sha256, "phase": "downloading", "downloaded_bytes": 50, "total_bytes": 200})
  im.write_json(im.runtime_path(), {"active_id": im.STOCK_ID, "sha256": scarab.sha256, "fallback_reason": "crashed"})
  _, payload = call(feature.api_status)
  assert payload["phase"] == "downloading" and payload["progress"] == 25.0
  assert payload["fallback_reason"] == "crashed" and payload["active"] == im.STOCK_ID


def test_status_of_an_earlier_selection_is_ignored(feature):
  im.write_request(im.find("SCARAB"))
  im.write_json(im.status_path(), {"sha256": "0" * 64, "phase": "error", "error_code": "compile"})
  _, payload = call(feature.api_status)
  assert payload["phase"] == "waiting" and payload["error_code"] is None


def test_selecting_again_clears_a_crash_block(feature):
  scarab = im.find("SCARAB")
  im.write_json(im.runtime_path(), {"active_id": im.STOCK_ID, "sha256": scarab.sha256, "pending": False, "unhealthy_starts": 2})
  call(feature.api_select, {"id": "SCARAB"})
  assert im.read_json(im.runtime_path())["unhealthy_starts"] == 0


def test_selected_model_is_in_use_only_after_it_produced_outputs(feature):
  scarab = im.find("SCARAB")
  im.write_request(scarab)
  im.write_json(im.status_path(), {"sha256": scarab.sha256, "phase": "ready"})
  im.write_json(im.runtime_path(), {"active_id": "SCARAB", "sha256": scarab.sha256, "used": False})
  assert call(feature.api_status)[1]["in_use"] is False   # loaded as the fallback behind an eGPU/Jetlink model
  im.write_json(im.runtime_path(), {"active_id": "SCARAB", "sha256": scarab.sha256, "used": True})
  assert call(feature.api_status)[1]["in_use"] is True


@pytest.mark.parametrize("params", [None, SimpleNamespace(get_bool=lambda key: 1 / 0), SimpleNamespace(get_bool=lambda key: False)])
def test_an_unknown_drive_state_refuses_the_change(feature, monkeypatch, params):
  monkeypatch.setattr(feature, "_params", lambda: params)
  status, payload = call(feature.api_select, {"id": "SCARAB"})
  assert status == 409 and im.requested_model().id == im.STOCK_ID
  _, payload = call(feature.api_status)
  assert payload["can_select"] is False


def park(feature, parked=True, age=0.0):
  pm = feature.parked_model
  pm._write(pm.STATE_NAME, {"t": pm.time.monotonic() - age, "parked": parked, "drive": 5.0, "token": None, "held": False})


def test_in_p_with_the_ignition_on_a_selection_is_prepared_right_away(feature):
  feature.state["onroad"] = True
  park(feature)
  _, payload = call(feature.api_status)
  assert payload["can_select"] is True and payload["in_p"] is True and payload["preparing"] is False
  status, payload = call(feature.api_select, {"id": "SCARAB"})
  assert status == 200 and payload["preparing"] is True and payload["phase"] == "waiting" and payload["error_code"] is None
  request = feature.parked_model._read(feature.parked_model.REQUEST_NAME)
  assert request["token"] == im.request_token() and request["drive"] == 5.0
  feature.parked_model.finish_request(im.request_token())
  assert call(feature.api_status)[1]["preparing"] is False


@pytest.mark.parametrize("parked,age", [(False, 0.0), (True, 5.0)])
def test_with_the_ignition_on_and_not_known_to_be_in_p_a_selection_is_refused(feature, parked, age):
  feature.state["onroad"] = True
  park(feature, parked, age)
  assert call(feature.api_status)[1]["can_select"] is False
  status, _ = call(feature.api_select, {"id": "SCARAB"})
  assert status == 409 and im.requested_model().id == im.STOCK_ID
  assert not feature.parked_model._read(feature.parked_model.REQUEST_NAME)


def test_offroad_a_selection_needs_no_request(feature):
  _, payload = call(feature.api_select, {"id": "SCARAB"})
  assert payload["preparing"] is False and not feature.parked_model._read(feature.parked_model.REQUEST_NAME)


@pytest.mark.parametrize("saved", [{}, {"phase": "compiling"}, {"phase": "error", "error_code": "network"}])
def test_with_the_ignition_on_unfinished_work_says_how_to_continue(feature, saved):
  scarab = im.find("SCARAB")
  token = im.write_request(scarab)["token"]
  if saved:
    im.write_json(im.status_path(), {"sha256": scarab.sha256, "token": token, **saved})
  assert call(feature.api_status)[1]["phase"] == saved.get("phase", "waiting")   # offroad it goes on by itself
  feature.state["onroad"] = True
  _, payload = call(feature.api_status)
  assert (payload["phase"], payload["error_code"]) == ("error", "waiting_offroad")
  park(feature)
  feature.parked_model.request_prepare(token)
  _, payload = call(feature.api_status)
  assert (payload["phase"], payload["error_code"]) == (saved.get("phase", "waiting"), saved.get("error_code"))


def test_models_compiled_for_this_build_are_marked_ready(feature, monkeypatch, tmp_path):
  scarab = im.find("SCARAB")
  im.write_request(scarab)
  im.write_json(im.status_path(), {"sha256": scarab.sha256, "phase": "ready"})
  im.model_dir(scarab).mkdir(parents=True, exist_ok=True)
  im.pkl_path(scarab).write_bytes(b"x" * 10)
  im.write_json(im.compiled_path(scarab), {"sha256": scarab.sha256, "stamp": "build-1", "cameras": [[1344, 760]], "pkl_size": 10})
  monkeypatch.setattr(im, "current_build_stamp", lambda: "build-1")
  _, payload = call(feature.api_status)
  assert {m["id"]: m["ready"] for m in payload["models"]} == {m.id: m.id in ("SCARAB", im.STOCK_ID) for m in im.CATALOG}
  assert payload["phase"] == "ready"
  monkeypatch.setattr(im, "current_build_stamp", lambda: "build-2")   # after a software update
  assert call(feature.api_status)[1]["phase"] == "waiting"
  im.write_json(im.runtime_path(), {"active_id": im.STOCK_ID, "sha256": scarab.sha256, "fallback_reason": "stale_build"})
  feature.state.update(onroad=True, egpu=True)
  _, payload = call(feature.api_status)
  assert (payload["phase"], payload["error_code"], payload["egpu"]) == ("error", "stale_build", True)


def test_leaving_p_as_it_is_applied_changes_nothing(feature, monkeypatch):
  scarab = im.find("SCARAB")
  im.write_request(im.find("CHEDDAR"), now=1)
  before = {"active_id": im.STOCK_ID, "sha256": scarab.sha256, "unhealthy_starts": 2, "fallback_reason": "crashed"}
  im.write_json(im.runtime_path(), before)
  feature.state["onroad"] = True
  park(feature)
  monkeypatch.setattr(feature.parked_model, "request_prepare", lambda token: False)
  status, payload = call(feature.api_select, {"id": "SCARAB"})
  assert status == 409 and not payload["ok"]
  assert im.requested_model().id == "CHEDDAR" and im.read_json(im.runtime_path()) == before


def test_engaged_in_the_meantime_is_refused_too(feature):
  feature.state.update(onroad=True, engaged=True)
  park(feature)
  assert call(feature.api_status)[1]["can_select"] is False
  assert call(feature.api_select, {"id": "SCARAB"})[0] == 409 and im.requested_model().id == im.STOCK_ID


def test_a_model_that_did_not_load_is_not_called_ready(feature, monkeypatch):
  scarab = im.find("SCARAB")
  im.model_dir(scarab).mkdir(parents=True, exist_ok=True)
  im.pkl_path(scarab).write_bytes(b"x" * 10)
  im.write_json(im.compiled_path(scarab), {"sha256": scarab.sha256, "stamp": "build-1", "cameras": [[1344, 760]], "pkl_size": 10})
  monkeypatch.setattr(im, "current_build_stamp", lambda: "build-1")
  def ready():
    return next(m["ready"] for m in call(feature.api_status)[1]["models"] if m["id"] == "SCARAB")
  assert ready() is True
  im.write_json(im.runtime_path(), {"active_id": im.STOCK_ID, "sha256": scarab.sha256, "fallback_reason": "load_failed"})
  assert ready() is False      # applying it compiles it again


def test_a_failed_switch_back_to_stock_is_reported(feature):
  stock = im.stock_model()
  token = im.write_request(stock)["token"]
  im.write_json(im.status_path(), {"sha256": stock.sha256, "token": token, "phase": "error", "error_code": "busy"})
  _, payload = call(feature.api_status)
  assert (payload["phase"], payload["error_code"]) == ("error", "busy")
  im.write_request(stock, now=9)
  assert call(feature.api_status)[1]["phase"] == "stock"


def test_a_selection_that_cannot_be_saved_takes_its_request_back(feature, monkeypatch):
  im.write_request(im.find("CHEDDAR"), now=1)
  feature.state["onroad"] = True
  park(feature)
  write_json, opened = im.write_json, []
  def full_disk(path, value):
    if path == im.request_path():
      opened.append(feature.parked_model.request_open(value["token"]))
      raise OSError("no space left")
    write_json(path, value)
  monkeypatch.setattr(im, "write_json", full_disk)
  status, payload = call(feature.api_select, {"id": "SCARAB"})
  assert status == 500 and not payload["ok"] and opened == [True]
  assert im.requested_model().id == "CHEDDAR" and feature.parked_model._read(feature.parked_model.REQUEST_NAME) == {}
  feature.parked_model._write(feature.parked_model.REQUEST_NAME, {"token": 5})
  feature.parked_model.withdraw_request(4)           # another one was opened meanwhile: it stays
  assert feature.parked_model.request_open(5)


@pytest.mark.parametrize("onroad", [False, True])
def test_only_a_selection_in_a_drive_keeps_the_model_that_ran(feature, monkeypatch, onroad):
  feature.state["onroad"] = onroad
  park(feature)
  seen, write_request = [], im.write_request
  monkeypatch.setattr(im, "write_request", lambda *a, **k: seen.append(k["in_drive"]) or write_request(*a, **k))
  assert call(feature.api_select, {"id": "SCARAB"})[0] == 200 and seen == [onroad]


def test_applying_a_blocked_model_again_that_cannot_be_saved_leaves_it_blocked(feature, monkeypatch):
  cheddar = im.find("CHEDDAR")
  im.write_request(cheddar, now=1)
  before = {"active_id": im.STOCK_ID, "sha256": cheddar.sha256, "unhealthy_starts": im.MAX_UNHEALTHY_STARTS,
            "fallback_reason": "runtime_failed", "pending": False}
  im.write_json(im.runtime_path(), before)
  write_json = im.write_json
  def fails(path, value):
    if path == im.request_path():
      raise OSError("no space left")
    write_json(path, value)
  monkeypatch.setattr(im, "write_json", fails)
  assert call(feature.api_select, {"id": "CHEDDAR"})[0] == 500 and im.read_json(im.runtime_path()) == before
  monkeypatch.setattr(im, "write_json", write_json)
  assert call(feature.api_select, {"id": "CHEDDAR"})[0] == 200 and im.read_json(im.runtime_path())["unhealthy_starts"] == 0
