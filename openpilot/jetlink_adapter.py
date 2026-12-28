"""USB JetLink V3 bridge for comma 4 (mici). Keep heavy imports out of manager/owner."""
from functools import cache
from pathlib import Path

from openpilot import jetlink_park as park

USB_KEY = "JetlinkUSB"
LEGACY_USB_KEYS = ("SsikssikJetlinkUSB", "SsikJetlinkUSB")
MODEL_KEY = "JetlinkModel"
NEXT_MODEL_KEY = "JetlinkNextModel"
WIFI_KEY = "JetlinkWifi"
WIFI_STATUS = "JetlinkWifiStatus"
PROGRESS_KEY = "JetlinkProgress"
SPEC_KEY = "JetlinkSpec"
OWNER = "jetlinkd"


def migrate_jetlink_params(params):
  """Migrate legacy Jetlink param keys on boot before clear_all cleans unknown files."""
  root = Path(params.get_param_path())
  migrations = (
    ("SsikssikJetlinkUSB", USB_KEY),
    ("SsikJetlinkUSB", USB_KEY),
    ("SsikssikJetlinkModel", MODEL_KEY),
    ("SsikJetlinkModel", MODEL_KEY),
    ("SsikssikJetlinkSpec", SPEC_KEY),
    ("SsikJetlinkSpec", SPEC_KEY),
  )
  for legacy, key in migrations:
    old = root / legacy
    if old.is_file() and not old.is_symlink():
      try:
        (root / key).hardlink_to(old)
      except FileExistsError:
        pass


class DriveModelSelection:
  """Only manager promotes a requested JetLink model into the active slot."""

  def __init__(self):
    self.started = None

  def update(self, params, started):
    previous, self.started = self.started, started
    parked = started and park.in_park()
    if (started and previous is True and not parked) or not params.get_bool(USB_KEY):
      return
    from openpilot.jetlink_models import effective_sha, lookup, selected_sha
    request = params.get(NEXT_MODEL_KEY)
    published = False
    if isinstance(request, dict):
      allow_request = True
      if started and previous is None and not parked:
        # A manager restart during the same drive is not a new drive.
        from openpilot.common.big_model_catalog import boot_id
        origin = request.get("boot")
        boot = boot_id()
        if not origin or origin == boot or "desktop" in (origin, boot):
          allow_request = False
      if allow_request:
        sha = request.get("sha256")
        if lookup(sha):
          target = effective_sha(params, sha)
          if (row := lookup(target)) and target != selected_sha(params) and (not parked or park.in_park()):
            params.put(MODEL_KEY, {"sha256": target, "displayName": row[0]})
            if parked:
              park.request()
            published = True
    if not published and not (started and previous is None and not parked):
      current = selected_sha(params)
      target = effective_sha(params, current)
      if target != current and (row := lookup(target)) and (not parked or park.in_park()):
        params.put(MODEL_KEY, {"sha256": target, "displayName": row[0]})
        if parked:
          park.request()


@cache
def _adapter_class():
  from jetlink.openpilot.interface import Keys, OwnerConfig
  from jetlink.openpilot.stock import Stock

  class LxxnaticKeys(Keys):
    wifi_sync = WIFI_KEY
    usb_updates = True
    noo_option = None

    @staticmethod
    def usb_park():
      return None

    @staticmethod
    def usb_recovery(params):
      return (params.raw("IsOffroad") == b"1" and params.raw("IsOnroad") == b"0") or park.in_park()

    @staticmethod
    def park_update():
      if park.in_park():
        from openpilot.jetlink_update import request_in_park
        request_in_park(adapter())

    @staticmethod
    def usb_net(params):
      hud = params.get_int("ClusterHud")
      mode = params.get_int("ClusterHudDisplayMode")
      return hud in (1, 2) and mode != 0

    park_service = staticmethod(park.servicing)
    park_request = staticmethod(park.pending)
    park_done = staticmethod(park.complete)

  class Adapter(Stock):
    ADAPTER_MODULE = "openpilot.jetlink_adapter"
    KEYS = LxxnaticKeys(link=USB_KEY, offroad="IsOffroad", progress=PROGRESS_KEY,
                        spec=SPEC_KEY, big_model=MODEL_KEY)
    WARP_DIR = "selfdrive/modeld/models"
    WARP_NAME = "jetlink_warp_{cam_w}x{cam_h}_{model_w}x{model_h}.pkl"

    def parked_ip_allowed(self):
      return (self.get(USB_KEY) is True and self.get("IsOffroad") is True
              and self.get("IsOnroad") is False and self.get("IsEngaged") is False)

    def observe_server(self, hello):
      from openpilot.jetlink_update import observe_version, trt11_peer
      observe_version(self, hello.get("ssikssik_update_v1"), trt11_peer(hello))

    def update_server(self, client, hello, stopped, progress):
      from openpilot.jetlink_update import update
      return update(self, client, hello, stopped, progress)

    def sync_wifi(self, client, hello, stopped):
      if self.get(WIFI_KEY):
        from openpilot.jetlink_wifi import sync
        sync(self, client, hello, stopped)

    def model_picker(self):
      from openpilot.jetlink_models import DrivingModels
      return DrivingModels(self)

    def camera(self) -> tuple[int, int, int, int]:
      # comma 4 (mici) os04c10 sensor is 1344x760
      from openpilot.common.transformations.camera import _os_fisheye
      from openpilot.common.transformations.model import MEDMODEL_INPUT_SIZE
      return _os_fisheye.width, _os_fisheye.height, *MEDMODEL_INPUT_SIZE

    def small_reset(self, small):
      return getattr(small, "reset", None)

    def put(self, key, value, *, block=False):
      params = self._params()
      (params.put if block else params.put_nonblocking)(key, value)

    def model_root(self):
      from jetlink.comma import root
      from openpilot.system.hardware.hw import Paths
      return Path("/data/media/0/models") if root.AGNOS else Path(Paths.comma_home()) / "media" / "0" / "models"

    def model_warp(self, small, cam_w, cam_h, model_w, model_h):
      from openpilot.selfdrive.modeld.jetlink_warp import CameraWarp
      return CameraWarp(self.warp_path(cam_w, cam_h, model_w, model_h), cam_w, cam_h, model_w, model_h)

    @classmethod
    def owner_config(cls) -> OwnerConfig:
      from openpilot.common.basedir import BASEDIR
      op = cls()
      pydeps = Path(BASEDIR) / "pydeps"
      pythonpath = f"{pydeps}:{BASEDIR}" if pydeps.is_dir() else BASEDIR
      return OwnerConfig(params_dir=op.params_dir(), keys=op.keys, chestnut_ids=cls.CHESTNUT_IDS,
                         adapter=cls.ADAPTER_MODULE or cls.__module__, cwd=Path(BASEDIR),
                         env={"PYTHONPATH": pythonpath}, log_file=cls.OWNER_LOG)

  return Adapter


@cache
def adapter():
  return _adapter_class()()


def owner_config():
  return _adapter_class().owner_config()


def main():
  from jetlink.comma import gadget
  gadget.finish_shutdown()
  _adapter_class().main()


@cache
def hooks():
  from openpilot.common.swaglog import cloudlog
  try:
    from jetlink.openpilot.hooks import Hooks
    return Hooks(4, adapter, log=cloudlog)
  except Exception:
    cloudlog.exception("Jetlink unavailable, retaining stock inference")
    return None


def status_label(offroad: bool) -> str:
  api = hooks()
  status = api.status() if api else None
  if status is None:
    return "unavailable"
  if offroad and status.enabled and status.progress:
    progress = status.progress
    if progress.get("code") == "n16_upgrade":
      return "N16 server needed"
    if progress.get("stage") in ("download", "upload", "build", "load"):
      return f"{progress['stage']} {int(100 * progress.get('frac', 0))}%"
  if offroad and status.enabled and not status.reason and not status.active and status.phase != "failed":
    from jetlink.openpilot.status import owner_record
    _, live = owner_record()
    if live and not live.get("stopping") and live.get("mode") == "usb" and live.get("present"):
      if live.get("dormant"):
        return "USB idle"
      server = live.get("server")
      if isinstance(server, dict) and server.get("sleep_after") == 0 and status.phase == "prepared":
        return "Sleep off"
  return status.phase


def diagnostics():
  op = adapter()
  if not op.get(USB_KEY):
    return None
  api = hooks()
  status = api.status() if api else None
  if status is None:
    return None
  health = status.health if status.active and status.health else {}
  parked_ip = False
  if not status.active and not status.reason and getattr(type(op), "parked_ip_allowed", None) and op.parked_ip_allowed():
    import time
    from jetlink.comma.owner import DORMANT_HOLD
    from jetlink.openpilot.health import host_addresses
    from jetlink.openpilot.status import owner_record
    _, live = owner_record()
    note = live and live.get("parked_ip")
    if (isinstance(note, dict) and live.get("udc") == "configured" and live.get("link") == "usb"
        and not live.get("dormant") and not live.get("stopping") and not live.get("worker")
        and type(note.get("at")) in (int, float) and 0 <= time.monotonic() - note["at"] < DORMANT_HOLD):
      parked_ip = True
      if (addresses := host_addresses(note.get("addresses"))) is not None:
        health = {"addresses": addresses}
  return {
    "label": "jetSON",
    "state": "ready" if status.active or status.ready else status.phase,
    "active": status.active,
    "severity": "error" if status.reason else "ok" if status.active else "unknown",
    "reason": status.reason or "",
    "sha256": status.running_sha256,
    "fresh": bool(health) and not parked_ip,
    "parked_ip": parked_ip,
    "addresses": health.get("addresses", []),
    "reports_ip": "addresses" in health,
    "temp_c": health.get("temp_c"),
    "gpu_load_pct": health.get("gpu_load_pct"),
    "power_w": health.get("power_w"),
    "fan_rpm": health.get("fan_rpm"),
  }


def display_status(params=None) -> tuple[tuple[str, str] | None, str]:
  """Return (badge, detail) compatible with jetlink_badge.COLORS ('active'/'ready'/'loading'/'error')."""
  if params is not None and not params.get_bool(USB_KEY):
    return None, ""
  api = hooks()
  status = api.status() if api else None
  if status is None or not status.enabled:
    return None, ""
  detail = ""
  if status.progress:
    stage = status.progress.get("stage", "")
    frac = status.progress.get("frac")
    msg = status.progress.get("msg", "")
    if stage in ("download", "upload", "build", "load") and isinstance(frac, (int, float)):
      detail = f"{stage} {int(100 * frac)}%"
    elif msg:
      detail = str(msg)
  if status.active:
    return ("jetSON", "active"), ""
  if status.reason or status.phase in ("failed", "unavailable"):
    return ("jetSON ERR", "error"), status.reason or detail
  if status.phase in ("prepared", "waiting"):
    return ("jetSON READY", "ready"), detail
  if status.phase in ("connecting", "preparing", "reconnecting"):
    return ("jetSON", "loading"), detail or status.phase
  return None, ""


def badge():
  health = diagnostics()
  if not health:
    return None
  if health["active"]:
    return "jetSON", "active"
  if health["severity"] == "error":
    return "jetSON ERR", "error"
  if health["state"] == "ready":
    return "jetSON READY", "ready"
  return None


def should_run(started, params, CP):
  if not params.get_bool(USB_KEY):
    return False
  api = hooks()
  return api is not None and api.should_run(started, params, CP)


if __name__ == "__main__":
  main()
