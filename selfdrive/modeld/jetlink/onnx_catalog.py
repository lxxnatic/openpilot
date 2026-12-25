"""Curated ONNX driving model catalog and multi-LFS downloader (ported from ssikssik-pilot).

Resolves models from comma's Hugging Face driving-models exports, comma's
Hugging Face / GitLab LFS endpoints, and validated snapshots of the
ssikssik-jetson models.json feed. Never falls back to legacy CarrotPilot NAS
hosts. Omits Parallax/NOO v8 (requires ssikssik-rust V8 runtime).
"""
from __future__ import annotations

from functools import lru_cache
import hashlib
import http.client
import json
import logging
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[3]
VENDOR = ROOT / "third_party" / "jetlink"


def _ensure_vendor() -> None:
  vendor_str = str(VENDOR)
  if vendor_str not in sys.path:
    sys.path.insert(0, vendor_str)


_ensure_vendor()
from jetlink.registry.catalog import NetworkError, RegistryError, VerifyError  # noqa: E402
from jetlink.registry.lfs import LFS_ENDPOINTS, Pointer, lfs_download, lfs_hrefs  # noqa: E402

log = logging.getLogger("lxxnatic.onnx_catalog")

CATALOG_URL = "https://raw.githubusercontent.com/ssikssik/ssikssik-jetson/main/models.json"
CATALOG_LIMIT = 256 * 1024
CATALOG_REFRESH_SECONDS = 6 * 3600
CATALOG_RETRY_SECONDS = 300
_next_check = 0.0

DEFAULT_ONNX_SHA = "09d080f36965bb2a0790500452bd328aa03c484d0222aa79d1ad9f021a522aec"  # Cinque Terre v2

FAIRY = "be6030a8b0c6a5a0d8b77675c6f1bd652ccfc32c818fbb914b2bc4a8799345b7"
SPRINGBOCK = "833d8f965c5db6dcfdf4ef6a5ac29e1470283b3e10bb6c0fd9094c3cca5b6432"
ETCW = "613f7910e59f3053c98a8656da8fe65b0a82d203f744e9926f2033b31c662d4a"
ETCW_URL = (
  "https://huggingface.co/datasets/sunnypilot/sunnypilot_models_v1/resolve/main/models/onnx/"
  "ETCW%20Driving%20%28November%2021%2C%202026%29/big_driving_supercombo.onnx"
)
BEHAVIOR_SOURCE = "ef60867c007aae2da342f84fb5689e2801a1ff9affacecb32acd9f0a89614332"
_BEHAVIOR_OFFSET = 767_063_594
BEHAVIOR = "8850f52401a6a70d0e4666dc0f2040d25fb1c331c87971bd7d659569406b9061"

N16_SHA = "01effc679eb46d6036ce0302673a87fe2dcfcc95a679daeeb929679e53c3647a"
N16_KR5_SHA = "479ab23e959685058272f45bc2b87ff3b2314f92f712ef87a5a8fae2782456c5"
N16_KR8_SHA = "82c9330e32bee3909aff9bd34461c51c2b2b4f5434ec06721b2b3b6332a4392e"
N16_T6W5_SHA = "2cfe2d7873b56a2b7b53b594a9d14fe51afffccdedf6a63dc566c6a25c7f219a"
N16_BYTES = 814_591_107
N16_T6W5_BYTES = 817_151_022

LS2_A0_SHA = "27760d1f4b506c4003d8e9a3b802b5c7eb755762c723b09056dbf0f9ad4cc9f7"
LS2_L10B_SHA = "5f6ce9e2e401edb76171957b3f5d424a3590dc481b49653a327532c8f418f117"
LS2_BYTES = 793_583_033

# Excluded from external catalog parsing (Parallax requires ssikssik-rust V8).
_EXCLUDED_SHAS = frozenset(("74830595ed4276e9b897b3a38bb214f93fa58e684e1d1ccd3ee47241813e8be9",))
_EXCLUDED_BYTES = {"74830595ed4276e9b897b3a38bb214f93fa58e684e1d1ccd3ee47241813e8be9": 766_236_295}
_EXCLUDED_NAMES = frozenset(("springbok + parallax v4.2.20",))


def _kr_export(share: str) -> str:
  # Model links published in Jetlink carrot .71, .87 and .94. The cache verifies the full SHA-256.
  return f"https://lunabox.myqnapcloud.com/share.cgi?ssid={share}&fid={share}&open=normal&ep="


# zoompilot/jetlink-model-index index/v1.json, 2026-12-11. Key by the actual engine SHA.
# A missing export means the original is served by content hash from comma LFS.
MODEL_GROUPS: dict[str, dict[str, tuple[str, int, str | None]]] = {
  "Nov - Dec": {
    FAIRY: ("Fairy Tale v1.1", 766137036, "3f1a78e6-9a79-4d85-b796-1cd573bd5a3a/32768"),
    "d2523a08c8228028358d260368f28c69afbf2b9210a32df4e9afcacb9b528737": ("Fairy Tale 2 (PR)", 749774001, "2e54b310-8aec-4921-940d-050e97d73506/24576"),
    "bc125a9af33033ded89ac1886e27dbbe296da285275b2eb8fc0b5edb35b56c41": ("Fairy Tale", 766137036, "e0623b24-06b0-46e7-9f2b-79d38cfea203/32768"),
    "4372a461bf5f28e4b85d9e9c9606f7c4d20430e195e4bba87b3db7d76c1f776d": ("Impala", 766137036, "c5a2b4de-7dd6-407d-bb01-051c67e1716e/24576"),
    SPRINGBOCK: ("Springbok", 766137036, "96459b27-133d-440c-9c50-3eb0f95bcb58/32768"),
    "4eca9a8288968bf0a7d2e0d783b2d4cf02438ed189b06d25380872f06ec7c772": ("Warthog", 766224136, "f835f455-7196-4230-b07e-b2108db6ffb5/24576"),
    ETCW: ("ETCW Driving", 768748828, ETCW_URL),
    BEHAVIOR: ("Behavior Conditioning", 767337190, "2830994e-d7c2-4b46-83df-48d01d2efcd3/24576"),
    "909a140019050a9d7f00db22dd4f4085928d2af9474a82244672ddab964f95a8": ("Light Speed 2", 768749892, "ea2f516f-f758-42be-a245-913bb818a64f/32768"),
  },
  "N16": {
    N16_SHA: ("N16 Nav", N16_BYTES, "96244b1f-6c4e-4adc-848d-eccd0b44b182/12800"),
    N16_KR5_SHA: ("N16 KR v5", N16_BYTES, _kr_export("ec8b9abb6b5d427b9989c723c326d71e")),
    N16_KR8_SHA: ("N16 KR v8", N16_BYTES, _kr_export("457bbc977e3342c3bb6688927c638312")),
    N16_T6W5_SHA: ("N16 KR T6w5 (v9)", N16_T6W5_BYTES, _kr_export("a23dac96ecbe45f5b3a3d7dbb420dd3f")),
  },
  "LS2 Nav": {
    LS2_A0_SHA: ("LS2 Nav v2 A0", LS2_BYTES, _kr_export("4548806a63b5447f9674e6365772b5b2")),
    LS2_L10B_SHA: ("LS2 Nav L10B", LS2_BYTES, _kr_export("bee3c7ad1c6a4db595ee257c8c4dadcb")),
  },
  "Sep - Oct": {
    "6274eb4a3f3eb7ad1ab341d222bbba2ba709b06645dbbd15ac4971d6cb22ab21": ("Light Speed v1.1", 792305602, "f22b8b34-0983-4185-a453-a87b73798d61/16384"),
    "35976b11be3904eb78e32f7dc55a6abf8e9433ac5aa391a1998f1e9ce001b199": ("Flip Flop", 768750198, "1365126a-e71e-4778-be00-8ab92dc82c09/12864"),
    "ceb38c593005b3338aee4ca057d5ad9ee64c58f8fdba0b41641a9d4cc6c36e36": ("Train Track", 792467570, "6b5b705f-4a05-4f30-9c37-9c51b8dc5ffc/12800"),
    "87fe86ca0813c099efddf9173ba503be2e40ea4c5362c36812a44141f4cb07d4": ("Mountain Dew", 792430559, "8d736683-fed4-4e48-96fd-eae5d9d5bc56/12864"),
    "404a18cfd86d29637d20c697dfde245bb47c666ae016730ab674c65f4d1e1aa4": ("Cinque Terre v3", 766354845, "f78ed37d-afad-4dbc-8050-40ea885eedde/12864"),
    DEFAULT_ONNX_SHA: ("Cinque Terre v2", 766040736, None),
    "e8d821733be15ebe9e27498bc27ad8bbbd741980ece37d77f377294010b8ff28": ("Cinque Terre", 765950064, None),
  },
  "BMRLNAP": {
    "f3669cb7c8a9a8a13fcd6a8575958dd09a9ec76d9c9072ccdc76fad7cfa3a28d": ("BMRLNAP v6", 765955335, None),
    "a086d5249fc308bb73993d1e64630c669d4c7df5bde85f42ad61902543648525": ("BMRLNAP v4", 765953504, None),
    "9ef28165590af9be949230a36336e6d578bc656798e3d17c86656a2105460bea": ("BMRLNAP v3", 1757861459, None),
    "6afb28d58bfa7d7639832db8a61ff9209ef704ce1a9de2cdc20dd9004ec42bec": ("BMRLNAP v2", 1757861459, None),
    "57a3bf0c312dbf14c054b8f7f9282d1bc9216b44476f2c842c18bb9bca0a41f8": ("BMRLNAP", 1764417969, None),
  },
  "Jul - Aug": {
    "3913109713cc782bdb001550a519f1fc6b36dbc7ade1cf6126622f044ff6adfb": ("Sad", 766082665, None),
    "ae90227c1ba51d325a006e95c7c231c988198864a7b59fd1b62b2cc485d176f3": ("Happy Birthday", 1757855836, None),
    "dcd96339cae7ca50a04377be1edd9574d9cba1cbec5ab91b142d77bd5248d6b9": ("I Desire", 1757087312, None),
    "1c90cac0bb2b8f25940b3cca3be41704b90a42857fc9e735b7df1d6983ae2554": ("TTTTFBRLM", 1757101084, None),
    "62345fa8406e318599cb62a8dccc3eb4f7e4cd6750638f2dcf7075c42798cf34": ("Tee Time", 1757103461, None),
    "a501760a9d1d5fef0eab2b8c5d122d06124fc26dc8e0782e0aa94b82a208f0ff": ("Lebowski", 1757355221, None),
  },
  "Archive": {
    "1563b85f6bd00d9e2edf50bdb69646f0d95d5ac0f218d5abe3fe54a13427d71b": ("ResAction", 792485215, None),
    "1791d5940b2c048d0639813426dd2cf1d6f2a6727ed51e17c8bcea8bbe754123": ("TGC", 765950064, None),
    "10926f2c0911821ca0e72439c1c3bf3ec11f0a08789aa14b7ee8f25379b2afa4": ("Be Right Here", 1753235978, None),
    "6fee5937923c74848df4a63f6239eb6331c6274dd4bdb7a5d6ec0388a8b543d5": ("Queue 6fee5937", 766018462, None),
    "471f372751d5931e939320c211e35b7255f8fa8015125b3b3fd48ef43020257e": ("Combined 471f3727", 195490097, None),
  },
  "Exports": {
    "1855f69bc25badbae458dc557b1887bb14499eb04bfd1f2d8636a48af7cb3ed0": ("Export 1855f69b", 749637338, None),
    "1cfd2c45353d876b5b257b24d77537de58ab90a44ae595f15b1f64b6ea3fd770": ("Export 1cfd2c45", 792542056, None),
    "c392ba1aa1b4b89e850366024fa6c1beac1f1fdc3a7182e3c3b0234c55e08eeb": ("Export c392ba1a", 792487890, "870a4823-d2ec-4b9a-8015-b947e9901fc7/12864"),
    "c7b300083b8dd6ce17545ef52edb6b577e3a805e6372f9f9343090604690242f": ("Export c7b30008", 766320181, "1a421175-db71-4e3d-9d62-e2166421b02b/12864"),
    "350a47ea36e554fb71634c7361b2c2a2a3da07ecb211a4c6cff3d2c3013d1d82": ("Export 350a47ea", 69671018, "26ada517-d522-4c97-b358-c91c34bf40b1/16384"),
  },
}
MODELS: dict[str, tuple[str, int, str | None]] = {
  sha: entry for group in MODEL_GROUPS.values() for sha, entry in group.items()
}


def storage_dir() -> Path:
  override = os.getenv("CARROT_BIG_MODEL_DIR")
  if override:
    return Path(override)
  return Path("/data/media/0/carrot/models") if Path("/TICI").is_file() else Path.home() / ".comma" / "models"


def cache_path() -> Path:
  return storage_dir() / "ssikssik-jetlink-v1.json"


def parse_catalog(data: bytes) -> dict[str, tuple[str, int, str | None]]:
  if len(data) > CATALOG_LIMIT:
    raise ValueError("oversized Jetlink catalog")
  rows = json.loads(data)
  if not isinstance(rows, list) or not rows or len(rows) > 512:
    raise ValueError("invalid Jetlink catalog")
  extra: dict[str, tuple[str, int, str | None]] = {}
  prefixes = {sha[:16] for sha in (*MODELS, BEHAVIOR_SOURCE, *_EXCLUDED_SHAS)}
  names = {row[0].casefold() for row in MODELS.values()} | _EXCLUDED_NAMES
  seen: set[str] = set()
  for row in rows:
    if not isinstance(row, dict):
      raise ValueError("invalid Jetlink model")
    sha, size = row.get("sha"), row.get("size")
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha) or sha in seen:
      raise ValueError("invalid or duplicate Jetlink hash")
    seen.add(sha)
    if sha in MODELS:
      if size != MODELS[sha][1]:
        raise ValueError("built-in model size changed")
      continue
    if sha in _EXCLUDED_SHAS:
      if size != _EXCLUDED_BYTES[sha]:
        raise ValueError("built-in model size changed")
      continue
    if row.get("jetlink") != "standard-v1":
      continue
    name, export = row.get("name"), row.get("export")
    if (
      not isinstance(name, str)
      or not 1 <= len(name) <= 64
      or not name.isprintable()
      or name.strip() != name
      or name.casefold() in names
      or name.upper().startswith("N16")
      or any(c in name for c in '<>&"/\\')
      or sha[:16] in prefixes
      or type(size) is not int
      or not 0 < size <= 4 << 30
      or "url" in row
    ):
      raise ValueError("invalid Jetlink entry")
    if export is not None and (
      not isinstance(export, str) or not re.fullmatch(r"[a-f0-9-]{36}/[0-9]{1,10}", export)
    ):
      raise ValueError("invalid export path")
    prefixes.add(sha[:16])
    names.add(name.casefold())
    extra[sha] = (name, size, export)
  if not seen.issuperset(MODELS):
    raise ValueError("incomplete Jetlink catalog")
  return extra


@lru_cache(maxsize=2)
def _read_cached(path: Path, inode: int, mtime_ns: int) -> dict[str, tuple[str, int, str | None]]:
  with path.open("rb") as stream:
    return parse_catalog(stream.read(CATALOG_LIMIT + 1))


def additions() -> dict[str, tuple[str, int, str | None]]:
  path = cache_path()
  try:
    stat = path.stat()
    return _read_cached(path, stat.st_ino, stat.st_mtime_ns)
  except (OSError, ValueError, RecursionError):
    return {}


def refresh_catalog(force: bool = False, opener=None) -> dict[str, tuple[str, int, str | None]]:
  """Fetch and validate the append-only ssikssik-jetson models.json feed."""
  global _next_check
  now = time.monotonic()
  path = cache_path()
  if not force and now < _next_check:
    return additions()
  _next_check = now + CATALOG_RETRY_SECONDS
  opener = opener or urllib.request.urlopen
  try:
    if not force and path.is_file() and 0 <= (age := time.time() - path.stat().st_mtime) < CATALOG_REFRESH_SECONDS:
      stat = path.stat()
      _next_check = now + CATALOG_REFRESH_SECONDS - age
      return _read_cached(path, stat.st_ino, stat.st_mtime_ns)
    with opener(CATALOG_URL, timeout=10) as response:
      data = response.read(CATALOG_LIMIT + 1)
    extra = parse_catalog(data)
    if any(extra.get(sha) != row for sha, row in additions().items()):
      raise ValueError("Jetlink catalog lost or changed a published model")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
      tmp = Path(folder) / path.name
      tmp.write_bytes(data)
      tmp.replace(path)
    _next_check = now + CATALOG_REFRESH_SECONDS
    return extra
  except (OSError, ValueError, RecursionError, http.client.HTTPException) as error:
    log.warning("ONNX catalog update skipped: %s", error)
    return additions()


def model_groups() -> dict[str, dict[str, tuple[str, int, str | None]]]:
  extra = additions()
  return {"New": extra, **MODEL_GROUPS} if extra else MODEL_GROUPS


def available_models() -> dict[str, tuple[str, int, str | None]]:
  return {**MODELS, **additions()}


def lookup(query: str) -> tuple[str, tuple[str, int, str | None]] | None:
  """Find a model by exact SHA-256, unique SHA-256 prefix (>=8 chars), or case-insensitive name."""
  if not isinstance(query, str):
    return None
  q = query.strip()
  if not q:
    return None
  models = available_models()
  q_lower = q.lower()
  if q_lower in models:
    return q_lower, models[q_lower]
  q_fold = q.casefold()
  for sha, entry in models.items():
    if entry[0].casefold() == q_fold:
      return sha, entry
  if re.fullmatch(r"[0-9a-f]{8,63}", q_lower):
    matches = [(sha, entry) for sha, entry in models.items() if sha.startswith(q_lower)]
    if len(matches) == 1:
      return matches[0]
  return None


def _bind_behavior(source: Path, dest: Path, should_stop=None) -> Path:
  """Bind openpilot cb734f8b17's default once, without an ONNX runtime on device."""
  initializer = (
    b'*\xd8\x01\x08\x01\x08\x01\x10\x01"\x04\x00\x00\x80?B\rbehavior_condb\xba\x01'
    + b"ssikssik-pilot: behavior_cond fixed at the upstream default 1.0 for Jetlink.".ljust(186)
  )
  with source.open("r+b") as f:
    f.seek(_BEHAVIOR_OFFSET)
    if f.read(18) != b"Z\xd8\x01\n\rbehavior_cond":
      raise VerifyError("unexpected behavior_cond input")
    f.seek(_BEHAVIOR_OFFSET)
    f.write(initializer)
    f.seek(0)
    digest = hashlib.sha256()
    while chunk := f.read(4 << 20):
      if should_stop and should_stop():
        raise RegistryError("download stopped")
      digest.update(chunk)
    if digest.hexdigest() != BEHAVIOR:
      raise VerifyError("unexpected behavior model hash")
  return source.replace(dest)


def _sha256_file(path: Path, should_stop=None) -> str:
  digest = hashlib.sha256()
  with path.open("rb") as stream:
    for block in iter(lambda: stream.read(4 << 20), b""):
      if should_stop and should_stop():
        raise RegistryError("download stopped")
      digest.update(block)
  return digest.hexdigest()


def _resolve_spec(spec_or_query) -> tuple[Pointer, str | None, str]:
  if isinstance(spec_or_query, Pointer):
    found = available_models().get(spec_or_query.oid)
    if found:
      return Pointer(spec_or_query.oid, spec_or_query.size), found[2], found[0]
    return spec_or_query, None, spec_or_query.oid[:12]
  if isinstance(spec_or_query, str):
    hit = lookup(spec_or_query)
    if hit is None:
      raise RegistryError(f"unknown ONNX model: {spec_or_query}")
    sha, (name, size, export) = hit
    return Pointer(sha, size), export, name
  if isinstance(spec_or_query, tuple) and len(spec_or_query) == 2:
    sha, entry = spec_or_query
    name, size, export = entry
    return Pointer(sha, size), export, name
  raise ValueError(f"unsupported model specification: {spec_or_query!r}")


def _download_with_fallbacks(
  pointer: Pointer,
  dest: Path,
  export: str | None,
  *,
  progress=None,
  should_stop=None,
  opener=None,
  endpoints=LFS_ENDPOINTS,
) -> Path:
  if export and export.startswith("https://"):
    return lfs_download(export, pointer, dest, progress=progress, should_stop=should_stop, opener=opener)

  last_error: Exception | None = None
  if export:
    hf_url = f"https://huggingface.co/commaai/openpilot_driving_models/resolve/main/{export}/big_driving_supercombo.onnx"
    try:
      return lfs_download(hf_url, pointer, dest, progress=progress, should_stop=should_stop, opener=opener)
    except (NetworkError, VerifyError) as exc:
      last_error = exc
      log.warning("HF driving_models export failed for %s (%s); trying LFS endpoints", pointer.oid[:16], exc)

  for _endpoint, href in lfs_hrefs(endpoints, pointer, opener=opener):
    try:
      return lfs_download(href, pointer, dest, progress=progress, should_stop=should_stop, opener=opener)
    except (NetworkError, VerifyError) as exc:
      last_error = exc
      log.warning("LFS download failed from %s for %s: %s", href, pointer.oid[:16], exc)

  if last_error is not None:
    raise last_error
  raise NetworkError(f"no LFS server has {pointer.oid[:16]}")


def download_onnx(
  spec_or_query,
  dest: Path,
  *,
  progress=None,
  should_stop=None,
  opener=None,
  endpoints=LFS_ENDPOINTS,
) -> Path:
  """Download and SHA-256 verify an ONNX driving model via Hugging Face / comma LFS."""
  dest = Path(dest)
  pointer, export, _name = _resolve_spec(spec_or_query)
  if dest.is_file() and dest.stat().st_size == pointer.size:
    if _sha256_file(dest, should_stop=should_stop) == pointer.oid:
      return dest
    raise ValueError(f"existing destination contains a different model: {dest}")

  dest.parent.mkdir(parents=True, exist_ok=True)
  if pointer.oid == BEHAVIOR:
    source = dest.with_suffix(".source")
    try:
      _download_with_fallbacks(
        Pointer(BEHAVIOR_SOURCE, pointer.size),
        source,
        export,
        progress=progress,
        should_stop=should_stop,
        opener=opener,
        endpoints=endpoints,
      )
      return _bind_behavior(source, dest, should_stop=should_stop)
    finally:
      source.unlink(missing_ok=True)

  return _download_with_fallbacks(
    pointer,
    dest,
    export,
    progress=progress,
    should_stop=should_stop,
    opener=opener,
    endpoints=endpoints,
  )
