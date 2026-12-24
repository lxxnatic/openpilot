"""Carrot web: choose the internal (comma GPU) driving model. See selfdrive/modeld/internal_model.py."""
from __future__ import annotations

import contextlib
from typing import Any

from aiohttp import web

from openpilot.selfdrive.modeld import internal_model as im
from openpilot.system.manager import parked_model

from ..services.params import HAS_PARAMS, Params

RUNNING_PHASES = ("downloading", "verifying", "validating", "compiling")


def _params() -> Any | None:
  return Params() if HAS_PARAMS and Params is not None else None


def _params_bool(params: Any | None, key: str) -> bool:
  if params is None:
    return False
  try:
    return bool(params.get_bool(key))
  except Exception:
    return False


def _in_p() -> bool:
  """In P with the ignition on and not engaged, as the manager said within the last second or so (parked_model.py)."""
  state = parked_model.read_state(parked_model.WEB_STALE_S)
  return bool(state and state.get("parked"))


def _offroad(params: Any | None) -> bool:
  """Known to be offroad and disengaged; unknown (no Params, a read error, a missing key) is not parked. get_bool
  reads a missing key as False, so offroad needs IsOffroad (set at every manager start) as well as no IsOnroad."""
  if params is None:
    return False
  try:
    return bool(params.get_bool("IsOffroad")) and not params.get_bool("IsOnroad") and not params.get_bool("IsEngaged")
  except Exception:
    return False


def build_payload(params: Any | None = None) -> dict[str, Any]:
  requested = im.requested_model()
  status = im.read_json(im.status_path())
  if status.get("sha256") != requested.sha256:
    status = {}  # describes an earlier selection
  runtime = im.read_json(im.runtime_path())
  active = im.find(runtime.get("active_id")) or im.stock_model()
  onroad = _params_bool(params, "IsOnroad")
  engaged = _params_bool(params, "IsEngaged")
  offroad, in_p = _offroad(params), _in_p()
  token = im.request_token()
  preparing = parked_model.request_open(token)   # applied in P with the ignition on, and still being worked on
  if preparing and status.get("token") != token:
    status = {}  # the job has not started on this request yet
  phase, error_code = status.get("phase", "waiting"), status.get("error_code")
  if requested.stock:
    if phase != "error" or error_code != "busy" or status.get("token") != token:   # busy: it could not be switched to in P
      phase, error_code = "stock", None
  else:
    if phase == "ready" and not im.compiled_for_build(requested):
      phase = "waiting"  # compiled for an earlier build
    if onroad and not preparing and (phase not in ("ready", "error") or error_code in ("network", "build")):
      # With the ignition on nothing works on it until it is applied again in P. Without this a comma that lost its
      # power in the middle would show "compiling" for good.
      phase = "error"
      error_code = "stale_build" if runtime.get("fallback_reason") == "stale_build" else "waiting_offroad"
  downloaded, total = status.get("downloaded_bytes"), status.get("total_bytes")
  progress = None
  if phase == "downloading" and isinstance(downloaded, int) and isinstance(total, int) and total > 0:
    progress = round(min(100.0, max(0.0, downloaded * 100.0 / total)), 1)
  return {
    "ok": True,
    "models": [{
      "id": m.id, "name": m.name, "size": m.size, "stock": m.stock,
      "recommended": m.recommended, "experimental": m.experimental,
      # nothing left to download or compile; a model that did not load is compiled again when it is applied
      "ready": m.stock or (im.compiled_for_build(m) and
                           not (runtime.get("sha256") == m.sha256 and runtime.get("fallback_reason") == "load_failed")),
    } for m in im.CATALOG],
    "requested": requested.id,
    "phase": phase,
    "error_code": error_code,
    "detail": status.get("detail") if not requested.stock else None,
    "downloaded_bytes": downloaded,
    "total_bytes": total,
    "progress": progress,
    "started_at": status.get("started_at"),
    "updated_at": status.get("updated_at"),
    # what modeld used at its last start, and why it fell back to the stock model if it did
    "active": active.id,
    # the selected model actually produced outputs in the last modeld start (not only waited behind an eGPU/Jetlink)
    "in_use": active.stock or bool(runtime.get("used")),
    "fallback_reason": runtime.get("fallback_reason") if runtime.get("sha256") == requested.sha256 else None,
    "onroad": onroad,
    "engaged": engaged,
    # in P with the ignition on: applying prepares the model and switches to it while the car stays in P
    "in_p": in_p,
    "preparing": preparing,
    # an eGPU model drives; the internal model is the one it falls back to
    "egpu": _params_bool(params, "UsbGpuActive"),
    # offroad or in P, never on the move: modeld reads the selection whenever it starts
    "can_select": offroad or (in_p and not engaged),
  }


async def api_status(_request: web.Request) -> web.Response:
  return web.json_response(build_payload(_params()))


async def api_select(request: web.Request) -> web.Response:
  try:
    body = await request.json()
  except Exception:
    return web.json_response({"ok": False, "error": "invalid json"}, status=400)
  model = im.find(body.get("id") if isinstance(body, dict) else None)
  if model is None:
    return web.json_response({"ok": False, "error": "unknown model"}, status=400)
  params = _params()
  offroad = _offroad(params)
  token = im.new_token()
  # In P the manager has to say so right now; nothing is changed when it does not. It takes up the request in its next loop
  # and the job looks at the selection itself, so opening it before the selection is written is fine.
  if not offroad and (_params_bool(params, "IsEngaged") or not parked_model.request_prepare(token)):
    return web.json_response({"ok": False, "error": "stop in P before changing the driving model"}, status=409)
  runtime = im.read_json(im.runtime_path())
  try:
    im.reset_runtime_block(model)
    im.write_request(model, token=token, in_drive=not offroad)
  except OSError as e:
    parked_model.withdraw_request(token)
    with contextlib.suppress(OSError):
      if im.read_json(im.runtime_path()) != runtime:
        im.write_json(im.runtime_path(), runtime)   # a model blocked after an error stays blocked
    return web.json_response({"ok": False, "error": f"could not save the selection: {e}"}, status=500)
  return web.json_response(build_payload(params))


def register(app: web.Application) -> None:
  app.router.add_get("/api/internal_model", api_status)
  app.router.add_post("/api/internal_model/select", api_select)
