import asyncio
import json
import os
import socket
import time
import urllib.error
import urllib.request

from aiohttp import web

from .params import HAS_PARAMS, Params


def get_local_ip() -> str:
  try:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
      s.connect(("8.8.8.8", 80))
      return s.getsockname()[0]
  except Exception:
    # fallback: hostname 방식(가끔 127.0.1.1 나올 수 있음)
    try:
      return socket.gethostbyname(socket.gethostname())
    except Exception:
      return "0.0.0.0"


def register_my_ip_sync(params: "Params") -> tuple[bool, str]:
  """Optional IP heartbeat; disabled unless CARROT_HEARTBEAT_URL is configured."""
  url = os.environ.get("CARROT_HEARTBEAT_URL", "").strip()
  if not url:
    return False, "heartbeat disabled"
  try:
    token = os.environ.get("CARROT_HEARTBEAT_TOKEN", "").strip()
    local_ip = get_local_ip()
    version = params.get("Version")
    github_id = params.get("GithubUsername")
    port = 7000
    is_onroad = params.get_bool("IsOnroad")
    timeout_s = 3.5

    payload = {
      "github_id": github_id,
      "token": token,
      "local_ip": local_ip,
      "port": int(port),
      "version": version,
      "is_onroad": bool(is_onroad),
      "ts": int(time.time()),
    }

    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
      url=url,
      data=data,
      headers={"Content-Type": "application/json"},
      method="POST",
    )

    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
      body = resp.read().decode("utf-8", errors="replace")
      return (200 <= resp.status < 300), body

  except urllib.error.HTTPError as e:
    try:
      body = e.read().decode("utf-8", errors="replace")
    except Exception:
      body = ""
    return False, f"HTTPError {e.code}: {body}"
  except Exception as e:
    return False, f"Exception: {e}"


async def heartbeat_loop(app: web.Application):
  """Optional background heartbeat loop; exits immediately unless CARROT_HEARTBEAT_URL is set."""
  if not HAS_PARAMS:
    app["hb_last"] = {"ok": False, "msg": "Params not available"}
    return
  if not os.environ.get("CARROT_HEARTBEAT_URL", "").strip():
    app["hb_last"] = {"ok": False, "disabled": True, "msg": "heartbeat disabled", "ts": time.time()}
    return

  params = Params()
  interval_s = 30.0  # 기존: frame%(20*30) = 30초
  while True:
    try:
      ok, msg = await asyncio.to_thread(register_my_ip_sync, params)
      app["hb_last"] = {
        "ok": bool(ok),
        "msg": str(msg)[:800],
        "ts": time.time(),
        "local_ip": get_local_ip(),
      }
    except asyncio.CancelledError:
      break
    except Exception as e:
      app["hb_last"] = {"ok": False, "msg": f"Exception: {e}", "ts": time.time()}
    await asyncio.sleep(interval_s)
