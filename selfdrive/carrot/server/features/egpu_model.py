from __future__ import annotations

import asyncio
from contextlib import suppress
from typing import Any

from aiohttp import web
from openpilot.common.egpu_recovery_status import read_status as read_egpu_recovery

from openpilot.selfdrive.modeld.big_model import active_manifest, active_model_compiled, model_cache_dir
from openpilot.selfdrive.modeld.big_model_status import read_big_model_status
from openpilot.selfdrive.modeld.egpu_worker_progress import current_failure, saved_failure
from openpilot.selfdrive.modeld.egpu_rejection import rejection_status, request_retry

from ..services.params import HAS_PARAMS, Params


def _params_bool(params: Any, key: str) -> bool:
  try:
    return bool(params.get_bool(key))
  except Exception:
    return False


def build_status_payload(params: Any | None = None) -> dict[str, Any]:
  params = params if params is not None else (Params() if HAS_PARAMS and Params is not None else None)
  hardware_seen = _params_bool(params, "UsbGpuHardwareSeen") if params is not None else False
  if not hardware_seen:
    return {"ok": True, "available": False}

  status = read_big_model_status(model_cache_dir()) or {}
  manifest = active_manifest()
  # Status describes the model being updated; active_manifest can still refer
  # to the previous model until the new download passes verification.
  same_model = manifest is not None and (not status or status.get("sha256") == manifest.sha256)
  phase = status.get("state")
  updating = phase in {"checking", "downloading", "verifying", "compiling", "error", "waiting_for_network", "installing"}
  try:
    compiled = active_model_compiled() if same_model and not updating else False
  except Exception:
    compiled = False
  if updating:
    state = phase
  elif compiled:
    state = "installed" if phase == "installed" else "compiled"
  elif same_model:
    state = "waiting_for_ignition" if phase == "waiting_for_ignition" else "ready"
  else:
    state = "checking"
  fallback_size = manifest.size if same_model else 0
  downloaded = int(status.get("downloaded_bytes", fallback_size))
  total = int(status.get("total_bytes", fallback_size))
  progress = round(min(100.0, max(0.0, downloaded * 100.0 / total)), 1) if total > 0 else None
  engaged = _params_bool(params, "IsEngaged") if params is not None else False
  active = (_params_bool(params, "UsbGpuActive") and not _params_bool(params, "UsbGpuLoading")) if params is not None else False
  error_code, detail = status.get('error_code'), status.get('detail')
  blocked = manifest is not None and (model_cache_dir() / 'precompiled' / manifest.sha256 / 'rejected').exists()
  rejection = rejection_status(model_cache_dir() / 'precompiled' / manifest.sha256) if same_model else {'blocked': False}
  if params is not None and _params_bool(params, 'UsbGpuStartupFailed') and not active:
    failure = current_failure(model_cache_dir(), manifest.sha256) if manifest else {}
    state, error_code = 'error', failure.get('error_code', 'runtime')
    worker = failure.get('worker') or {}
    stage = worker.get('stage')
    detail = f'Last worker stage: {stage}' if isinstance(stage, str) else None

  recovery = read_egpu_recovery() if not active else {}
  if recovery and recovery['state'] in ('waiting', 'recovering', 'ready'):
    state = 'recovery_ready' if recovery['state'] == 'ready' else 'recovering'
    error_code, detail = None, None
  elif recovery.get('state') == 'stopped':
    state, error_code, detail = 'recovery_stopped', None, None

  if blocked and same_model and not active:
    compiled = False
    state, error_code = 'error', 'rejected'
    detail = rejection.get('error')
  rejection['can_request'] = bool(rejection.get('can_request') and same_model and not active and not engaged and
                                 params is not None and _params_bool(params, 'IsOffroad') and
                                 not _params_bool(params, 'IsOnroad') and not _params_bool(params, 'UsbGpuLoading') and
                                 phase not in {'checking', 'downloading', 'verifying', 'compiling', 'installing', 'waiting_for_network'} and
                                 recovery.get('state') not in {'waiting', 'recovering', 'ready'})

  from openpilot.common.big_model_catalog import catalog
  displayed_sha = status.get('sha256') if status else (manifest.sha256 if manifest is not None else None)
  entry = next((row for row in catalog().values() if row['egpu']['sha256'] == displayed_sha), None)
  return {
    "ok": True,
    "available": True,
    "display_name": entry['name'] if entry else None,
    "state": state,
    "model_id": status.get("model_id") if status else (manifest.model_id if manifest is not None else None),
    "sha256": status.get("sha256") if status else (manifest.sha256 if manifest is not None else None),
    "downloaded_bytes": downloaded,
    "total_bytes": total,
    "progress": progress,
    "detail": detail,
    "error_code": error_code,
    "retry_count": status.get("retry_count", 0),
    "retry_in_seconds": status.get("retry_in_seconds", 0),
    "active": active,
    "recovery": recovery,
    "rejection": rejection,
    "started_at": status.get("started_at"),
    "updated_at": status.get("updated_at"),
    "compiled": compiled,
    "engaged": engaged,
    # Catalog models are precompiled packages; there is no local compile/restart action on this branch.
    "can_restart": False,
  }


def jetlink_diagnostics() -> dict[str, Any] | None:
  if not HAS_PARAMS or Params is None:
    return None
  try:
    from openpilot.jetlink_adapter import diagnostics
    return diagnostics()
  except Exception:
    return None


def jetson_library() -> dict[str, Any]:
  from openpilot.selfdrive.modeld.model_library import status
  result = status()
  if HAS_PARAMS and Params is not None:
    try:
      from jetlink.spec import NAV_SHAS
      from openpilot import jetlink_park
      from openpilot.jetlink_adapter import PROGRESS_KEY, USB_KEY, adapter
      from openpilot.jetlink_models import (PARALLAX_ENTRY, PARALLAX_SHA, SPRINGBOCK, available_models, base_sha,
                                            effective_sha, model_groups, parallax_requested, requested_sha, selected_sha)
      from openpilot.jetlink_update import server_status
      params = Params()
      active, requested = selected_sha(params), requested_sha(params)
      parallax_on = parallax_requested(params)
      effective_requested = effective_sha(params, requested) if requested is not None else None
      if effective_requested is not None:
        next_model = effective_requested if effective_requested != active else None
      elif active == SPRINGBOCK and parallax_on:
        next_model = PARALLAX_SHA
      elif active == PARALLAX_SHA and not parallax_on:
        next_model = SPRINGBOCK
      else:
        next_model = None
      orin_models = []
      include_parallax = active == PARALLAX_SHA or next_model == PARALLAX_SHA or (active == SPRINGBOCK and parallax_on)
      for sha, row in available_models().items():
        orin_models.append([sha, row[0], sha])
        if include_parallax and sha == SPRINGBOCK:
          orin_models.append([PARALLAX_SHA, PARALLAX_ENTRY[0], PARALLAX_SHA])
      orin_groups = [
        {"group": group_name, "models": [{"sha": sha, "name": row[0], "size": row[1], "nav": sha in NAV_SHAS}
                                         for sha, row in rows.items()]}
        for group_name, rows in model_groups().items()
      ]
      editable = jetlink_park.editable(params)
      enabled = params.get_bool(USB_KEY)
      if enabled:
        result["orin_server"] = server_status(adapter())
      progress = params.get(PROGRESS_KEY) if editable and enabled else None
      if isinstance(progress, dict) and progress.get("stage") in ("download", "upload", "build", "load"):
        fraction = progress.get("frac")
        if isinstance(fraction, (int, float)) and 0 <= fraction <= 1:
          result["orin_progress"] = f"{progress['stage']} {int(100 * fraction)}%"
          result["orin_progress_frac"] = round(fraction * 100.0, 1)
          result["orin_progress_stage"] = progress["stage"]
          result["orin_progress_msg"] = str(progress.get("msg") or "")
      result.update(
        orin_model=active,
        orin_next_model=next_model,
        orin_base_model=base_sha(active),
        orin_next_base_model=base_sha(next_model) if next_model else None,
        orin_models=orin_models,
        orin_groups=orin_groups,
        orin_noo=sorted(NAV_SHAS),
        orin_enabled=enabled,
        orin_editable=editable,
        orin_can_schedule=editable or params.get_bool("IsOnroad"),
      )
    except Exception:
      pass
  return result


async def api_status(_request: web.Request) -> web.Response:
  payload = await asyncio.to_thread(build_status_payload)
  jetlink = await asyncio.to_thread(jetlink_diagnostics)
  library = await asyncio.to_thread(jetson_library)
  return web.json_response({**payload, "jetlink": jetlink, "library": library})


async def api_diagnostics(_request: web.Request) -> web.Response:
  manifest = active_manifest()
  failure = saved_failure(model_cache_dir(), manifest.sha256) if manifest else {}
  if not failure:
    return web.json_response({'ok': False, 'error': 'No matching saved eGPU failure report.'}, status=404)
  return web.json_response({'model_id': manifest.model_id, 'sha256': manifest.sha256, 'failure': failure},
                           headers={'Cache-Control': 'no-store',
                                    'Content-Disposition': 'attachment; filename="egpu-diagnostics.json"'})


async def api_retry_verification(request: web.Request) -> web.Response:
  """Queue verification after reboot; do not unblock a running session."""
  if not HAS_PARAMS or Params is None:
    return web.json_response({'ok': False, 'error': 'params unavailable'}, status=503)
  try:
    body = await request.json()
    manifest = active_manifest()
    if not isinstance(body, dict) or set(body) != {'sha256'} or manifest is None or body['sha256'] != manifest.sha256:
      raise ValueError('model changed; refresh before requesting verification')
    params = Params()
    status = build_status_payload(params)
    if not status.get('rejection', {}).get('can_request'):
      raise ValueError('turn ignition off and wait for offroad; matching blocked-model diagnostics are required')
    # No await between the fresh gate and the small request write. The actual
    # rejection is retained even if ignition changes immediately afterwards.
    request_retry(model_cache_dir() / 'precompiled' / manifest.sha256)
    return web.json_response({'ok': True, 'reboot_required': True})
  except (OSError, ValueError, KeyError, TypeError) as exc:
    return web.json_response({'ok': False, 'error': str(exc)}, status=409)


async def api_library(request: web.Request) -> web.Response:
  from openpilot.common import big_model_catalog as catalog
  try:
    body = await request.json()
    if not isinstance(body, dict) or set(body) != {'action', 'model'}:
      raise ValueError('invalid model action')
    action, key = body['action'], body['model']
    if action in ('orin', 'orin_usb'):
      if not HAS_PARAMS or Params is None:
        raise ValueError('JetLink settings are unavailable')
      from openpilot import jetlink_park
      from openpilot.jetlink_adapter import USB_KEY
      from openpilot.jetlink_models import FAIRY, N16_KR8_SHA, N16_SHA, choose_model
      params = Params()
      if action == 'orin_usb' and isinstance(key, bool):
        if not jetlink_park.editable(params):
          raise ValueError('JetLink USB requires ignition off or a stationary car in Park')
        params.put_bool(USB_KEY, key)
        if key:
          jetlink_park.request()
      elif action == 'orin' and isinstance(key, str):
        sha = {'default': FAIRY, 'n16': N16_SHA, 'n16-kr-v8': N16_KR8_SHA}.get(key, key)
        if not choose_model(params, sha):
          raise ValueError('Enable JetLink USB and select a listed model')
      else:
        raise ValueError('invalid JetLink setting')
    elif action == 'select' and isinstance(key, str) and key in catalog.available():
      await asyncio.to_thread(catalog.select, key)
    else:
      raise ValueError('unknown model action')
    return web.json_response({'ok': True, 'library': await asyncio.to_thread(jetson_library)})
  except (ValueError, OSError) as exc:
    return web.json_response({'ok': False, 'error': str(exc)}, status=409)


def wifi_view(op) -> dict[str, Any]:
  import re
  from openpilot import jetlink_park, jetlink_wifi
  from openpilot.jetlink_adapter import USB_KEY
  config, status = jetlink_wifi.state(op)
  trusted = bool(config.get("peer"))
  stage = status.get("state")
  if not config:
    stage = "off"
  elif stage not in jetlink_wifi.LABELS or (trusted and stage == "confirm"):
    stage = "paired" if trusted else "search"
  peer = config.get("peer") if trusted else status.get("peer") if stage == "confirm" else None
  if not isinstance(peer, str) or not re.fullmatch("[0-9a-f]{64}", peer):
    peer = None
    if stage == "confirm":
      stage = "failed"
  enabled = op.get(USB_KEY) is True
  editable = enabled and ((op.get("IsOffroad") is True and op.get("IsOnroad") is not True) or jetlink_park.in_park())
  return {"enabled": enabled, "editable": editable, "state": stage, "trusted": trusted, "peer": peer}


async def api_jetlink_wifi(request: web.Request) -> web.Response:
  if not HAS_PARAMS:
    raise web.HTTPServiceUnavailable()
  from openpilot import jetlink_wifi
  from openpilot.jetlink_adapter import adapter
  headers = {"Cache-Control": "no-store"}
  if request.method != "POST":
    return web.json_response(wifi_view(adapter()), headers=headers)

  if request.headers.get("Origin") != f"{request.scheme}://{request.host}" or request.headers.get("Sec-Fetch-Site") == "cross-site":
    raise web.HTTPForbidden()
  if request.content_type != "application/json":
    raise web.HTTPUnsupportedMediaType()
  if request.content_length is None or request.content_length > 1024:
    raise web.HTTPBadRequest()
  try:
    body = await request.json()
  except ValueError:
    raise web.HTTPBadRequest() from None
  if not isinstance(body, dict) or set(body) != {"action", "peer"} or body["action"] not in ("find", "trust", "sync", "stop"):
    raise web.HTTPBadRequest()

  op = adapter()
  view = wifi_view(op)
  action, peer = body["action"], body["peer"]
  accepted = False
  if view["editable"] and peer == view["peer"]:
    if action == "find" and not view["trusted"] and peer is None:
      accepted = jetlink_wifi.select(op)
    elif action == "trust" and view["state"] == "confirm" and peer:
      accepted = jetlink_wifi.select(op, peer)
    elif action == "sync" and view["trusted"] and view["state"] != "different" and peer:
      config, _ = jetlink_wifi.state(op)
      accepted = config.get("peer") == peer and jetlink_wifi.retry(op, config)
    elif action == "stop" and view["state"] != "off":
      accepted = jetlink_wifi.select(op, "")
  if not accepted:
    return web.json_response({"ok": False, **wifi_view(op)}, status=409, headers=headers)
  return web.json_response({"ok": True, **wifi_view(op)}, headers=headers)


def maintain_library_once():
  from openpilot.selfdrive.modeld.model_library import reconcile_retired
  if HAS_PARAMS and Params is not None:
    params = Params()
    result = reconcile_retired(params)
    try:
      from openpilot.jetlink_catalog import refresh
      refresh(params)
    except Exception:
      pass
    return result
  return []


async def library_maintenance(app):
  async def run():
    while True:
      try:
        await asyncio.to_thread(maintain_library_once)
      except (OSError, ValueError):
        pass  # retry on the next offroad pass
      await asyncio.sleep(30)
  task = asyncio.create_task(run())
  try:
    yield
  finally:
    task.cancel()
    with suppress(asyncio.CancelledError):
      await task


def register(app: web.Application) -> None:
  app.cleanup_ctx.append(library_maintenance)
  app.router.add_get("/api/egpu/model", api_status)
  app.router.add_post("/api/egpu/model/library", api_library)
  app.router.add_get("/api/egpu/model/diagnostics", api_diagnostics)
  app.router.add_post("/api/egpu/model/retry-verification", api_retry_verification)
  app.router.add_get("/api/jetlink/wifi", api_jetlink_wifi)
  app.router.add_post("/api/jetlink/wifi", api_jetlink_wifi)
