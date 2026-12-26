#!/usr/bin/env bash
# Pull comma driving logs (/data/media/0/realdata and /data/media/tmux.log) over Tailscale SSH
# into a local folder synced by Google Drive Desktop or Synology Cloud Sync.
#
# Safety defaults:
# - Never passes --delete (archived logs in Google Drive remain after comma deletes old routes).
# - Skips cleanly (exit 0) when comma is offline/sleeping or onroad (unless --allow-onroad).
# - Excludes *.tmp and *.lock files and stages downloads outside DEST before moving into place.
# - Automatically falls back to incremental SSH streaming when rsync is unavailable on either side.
set -euo pipefail

COMMA_HOST="${COMMA_HOST:-}"
GDRIVE_SYNC_DIR="${GDRIVE_SYNC_DIR:-}"
COMMA_USER="${COMMA_USER:-comma}"
COMMA_PORT="${COMMA_PORT:-22}"
COMMA_SSH_KEY="${COMMA_SSH_KEY:-}"
SYNC_BWLIMIT="${SYNC_BWLIMIT:-0}"
LOGS_ONLY=0
NO_TMUX=0
ALLOW_ONROAD=0
DRY_RUN=0

LOCK_DIR="/tmp/lxxnatic_log_sync.lock"
TMP_FILES=()

usage() {
  cat <<'EOF'
Usage: sync_logs_to_gdrive.sh --host <HOST> --dest <DIR> [options]

Options:
  --host <HOST>      Comma Tailscale IP (100.x.x.x) or MagicDNS hostname (env: COMMA_HOST)
  --dest <DIR>       Local folder synced to Google Drive / Cloud Sync (env: GDRIVE_SYNC_DIR)
  --user <USER>      SSH username (default: comma, env: COMMA_USER)
  --port <PORT>      SSH port (default: 22, env: COMMA_PORT)
  --key <PATH>       SSH private key path (optional, env: COMMA_SSH_KEY)
  --bwlimit <KBPS>   Bandwidth limit in KB/s for rsync (default: 0 = unlimited, env: SYNC_BWLIMIT)
  --logs-only        Sync telemetry/log files only (skip *.hevc, *.ts, *.mp4)
  --no-tmux          Skip /data/media/tmux.log
  --allow-onroad     Allow syncing even while driving (default: offroad only)
  --dry-run          Preview files without downloading
  -h, --help         Show this help and exit
EOF
}

cleanup() {
  local f
  for f in "${TMP_FILES[@]:-}"; do
    [[ -n "$f" && -e "$f" ]] && rm -f "$f"
  done
  rmdir "$LOCK_DIR" 2>/dev/null || true
}

shell_quote() {
  printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"
}

file_size_bytes() {
  wc -c < "$1" | tr -d '[:space:]'
}

is_allowed_logs_only() {
  local name lower
  name="${1##*/}"
  lower="$(printf '%s' "$name" | tr '[:upper:]' '[:lower:]')"
  case "$lower" in
    *.hevc|*.ts|*.mp4)
      return 1
      ;;
    rlog*|qlog*|*.json|*.bz2|*.zst)
      return 0
      ;;
    *)
      return 1
      ;;
  esac
}

is_safe_relpath() {
  local rel="$1"
  [[ -n "$rel" ]] || return 1
  [[ "$rel" != /* ]] || return 1
  case "/$rel/" in
    */../*|*/./*) return 1 ;;
  esac
  return 0
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --host)
      [[ $# -ge 2 ]] || { echo "[error] --host requires a value" >&2; exit 2; }
      COMMA_HOST="$2"
      shift 2
      ;;
    --dest)
      [[ $# -ge 2 ]] || { echo "[error] --dest requires a value" >&2; exit 2; }
      GDRIVE_SYNC_DIR="$2"
      shift 2
      ;;
    --user)
      [[ $# -ge 2 ]] || { echo "[error] --user requires a value" >&2; exit 2; }
      COMMA_USER="$2"
      shift 2
      ;;
    --port)
      [[ $# -ge 2 ]] || { echo "[error] --port requires a value" >&2; exit 2; }
      COMMA_PORT="$2"
      shift 2
      ;;
    --key)
      [[ $# -ge 2 ]] || { echo "[error] --key requires a value" >&2; exit 2; }
      COMMA_SSH_KEY="$2"
      shift 2
      ;;
    --bwlimit)
      [[ $# -ge 2 ]] || { echo "[error] --bwlimit requires a value" >&2; exit 2; }
      SYNC_BWLIMIT="$2"
      shift 2
      ;;
    --logs-only)
      LOGS_ONLY=1
      shift
      ;;
    --no-tmux)
      NO_TMUX=1
      shift
      ;;
    --allow-onroad)
      ALLOW_ONROAD=1
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "[error] Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ -z "$COMMA_HOST" || -z "$GDRIVE_SYNC_DIR" ]]; then
  echo "[error] --host (or COMMA_HOST) and --dest (or GDRIVE_SYNC_DIR) are required." >&2
  usage >&2
  exit 2
fi

case "$COMMA_PORT" in
  ''|*[!0-9]*) echo "[error] --port must be numeric: $COMMA_PORT" >&2; exit 2 ;;
esac

case "$SYNC_BWLIMIT" in
  ''|*[!0-9]*) echo "[error] --bwlimit must be numeric: $SYNC_BWLIMIT" >&2; exit 2 ;;
esac

if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  echo "[skip] Another sync instance is already running (${LOCK_DIR})."
  exit 0
fi
trap cleanup EXIT

REMOTE="${COMMA_USER}@${COMMA_HOST}"
SSH_OPTS=(
  -o BatchMode=yes
  -o ConnectTimeout=8
  -o ServerAliveInterval=15
  -o ServerAliveCountMax=3
  -o StrictHostKeyChecking=accept-new
  -p "$COMMA_PORT"
)
if [[ -n "$COMMA_SSH_KEY" ]]; then
  SSH_OPTS+=(-i "$COMMA_SSH_KEY")
fi

PROBE_SCRIPT='
off=$(tr -d "[:space:]" < /data/params/d/IsOffroad 2>/dev/null || true)
on=$(tr -d "[:space:]" < /data/params/d/IsOnroad 2>/dev/null || true)
has_rsync=0
command -v rsync >/dev/null 2>&1 && has_rsync=1
has_tmux=0
[ -f /data/media/tmux.log ] && has_tmux=1
printf "OFF=%s ON=%s RSYNC=%s TMUX=%s\n" "${off:-?}" "${on:-?}" "$has_rsync" "$has_tmux"
'

PROBE_OUT=""
if ! PROBE_OUT="$(ssh -n "${SSH_OPTS[@]}" "$REMOTE" "$PROBE_SCRIPT" 2>/dev/null)"; then
  echo "[skip] Comma is offline or unreachable via SSH (${REMOTE}:${COMMA_PORT})."
  exit 0
fi

IS_OFFROAD="$(printf '%s\n' "$PROBE_OUT" | sed -n 's/.*OFF=\([^ ]*\).*/\1/p' | tail -n 1)"
IS_ONROAD="$(printf '%s\n' "$PROBE_OUT" | sed -n 's/.*ON=\([^ ]*\).*/\1/p' | tail -n 1)"
REMOTE_RSYNC="$(printf '%s\n' "$PROBE_OUT" | sed -n 's/.*RSYNC=\([^ ]*\).*/\1/p' | tail -n 1)"
HAS_TMUX="$(printf '%s\n' "$PROBE_OUT" | sed -n 's/.*TMUX=\([^ ]*\).*/\1/p' | tail -n 1)"

if [[ "$ALLOW_ONROAD" -eq 0 ]]; then
  if [[ "$IS_OFFROAD" != "1" || "$IS_ONROAD" == "1" ]]; then
    echo "[skip] Comma is onroad or state is indeterminate (IsOffroad=${IS_OFFROAD:-?}, IsOnroad=${IS_ONROAD:-?}). Pass --allow-onroad to override."
    exit 0
  fi
fi

LOCAL_RSYNC=0
command -v rsync >/dev/null 2>&1 && LOCAL_RSYNC=1

DEST="${GDRIVE_SYNC_DIR%/}"
COPIED=0
SKIPPED=0
FAILED=0

sync_tmux_ssh() {
  local local_tmux="${DEST}/tmux/tmux.log"
  local tmp_tmux
  if [[ "$NO_TMUX" -eq 1 || "$HAS_TMUX" != "1" ]]; then
    return 0
  fi
  if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "[dry-run] would sync tmux/tmux.log"
    return 0
  fi
  tmp_tmux="$(mktemp "${TMPDIR:-/tmp}/lxxnatic_tmux.XXXXXX")"
  TMP_FILES+=("$tmp_tmux")
  if ssh -n "${SSH_OPTS[@]}" "$REMOTE" "cat -- /data/media/tmux.log" > "$tmp_tmux"; then
    if [[ -f "$local_tmux" ]] && cmp -s "$tmp_tmux" "$local_tmux"; then
      rm -f "$tmp_tmux"
      SKIPPED=$((SKIPPED + 1))
    else
      mkdir -p "${DEST}/tmux"
      mv -f "$tmp_tmux" "$local_tmux"
      COPIED=$((COPIED + 1))
      echo "[ok] tmux/tmux.log"
    fi
  else
    rm -f "$tmp_tmux"
    FAILED=$((FAILED + 1))
    echo "[error] Failed to download /data/media/tmux.log" >&2
  fi
}

if [[ "$LOCAL_RSYNC" -eq 1 && "$REMOTE_RSYNC" == "1" ]]; then
  echo "[info] Syncing via rsync from ${REMOTE} -> ${DEST}"
  RSYNC_SSH="ssh -o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=15 -o ServerAliveCountMax=3 -o StrictHostKeyChecking=accept-new -p $(shell_quote "$COMMA_PORT")"
  if [[ -n "$COMMA_SSH_KEY" ]]; then
    RSYNC_SSH="${RSYNC_SSH} -i $(shell_quote "$COMMA_SSH_KEY")"
  fi
  RSYNC_ARGS=(
    -avh
    --partial
    --append-verify
    --delay-updates
    --exclude='*.tmp'
    --exclude='*.lock'
  )
  if [[ "$SYNC_BWLIMIT" -gt 0 ]]; then
    RSYNC_ARGS+=("--bwlimit=${SYNC_BWLIMIT}")
  fi
  if [[ "$LOGS_ONLY" -eq 1 ]]; then
    RSYNC_ARGS+=(--exclude='*.hevc' --exclude='*.ts' --exclude='*.mp4')
  fi
  if [[ "$DRY_RUN" -eq 1 ]]; then
    RSYNC_ARGS+=(--dry-run)
  else
    mkdir -p "${DEST}/realdata"
  fi
  rsync "${RSYNC_ARGS[@]}" -e "$RSYNC_SSH" "${REMOTE}:/data/media/0/realdata/" "${DEST}/realdata/"
  if [[ "$NO_TMUX" -eq 0 && "$HAS_TMUX" == "1" ]]; then
    TMUX_ARGS=(-avh --partial --delay-updates)
    if [[ "$SYNC_BWLIMIT" -gt 0 ]]; then
      TMUX_ARGS+=("--bwlimit=${SYNC_BWLIMIT}")
    fi
    if [[ "$DRY_RUN" -eq 1 ]]; then
      TMUX_ARGS+=(--dry-run)
    else
      mkdir -p "${DEST}/tmux"
    fi
    rsync "${TMUX_ARGS[@]}" -e "$RSYNC_SSH" "${REMOTE}:/data/media/tmux.log" "${DEST}/tmux/tmux.log"
  fi
  echo "[done] rsync sync finished (destination: ${DEST})"
  exit 0
fi

echo "[info] rsync unavailable on local or comma; using incremental SSH fallback (${REMOTE} -> ${DEST})"
MANIFEST_FILE="$(mktemp "${TMPDIR:-/tmp}/lxxnatic_manifest.XXXXXX")"
TMP_FILES+=("$MANIFEST_FILE")

MANIFEST_CMD="find /data/media/0/realdata -type f ! -name '*.tmp' ! -name '*.lock' -exec stat -c '%s	%n' {} + 2>/dev/null"
if ! ssh -n "${SSH_OPTS[@]}" "$REMOTE" "$MANIFEST_CMD" > "$MANIFEST_FILE"; then
  echo "[error] Failed to list /data/media/0/realdata on ${REMOTE}" >&2
  exit 1
fi

while IFS=$'\t' read -r rsize rpath <&3; do
  [[ -n "$rsize" && -n "$rpath" ]] || continue
  case "$rsize" in
    *[!0-9]*) continue ;;
  esac
  relpath="${rpath#/data/media/0/realdata/}"
  if [[ "$relpath" == "$rpath" ]] || ! is_safe_relpath "$relpath"; then
    continue
  fi
  if [[ "$LOGS_ONLY" -eq 1 ]] && ! is_allowed_logs_only "$relpath"; then
    continue
  fi

  local_path="${DEST}/realdata/${relpath}"
  if [[ -f "$local_path" ]]; then
    lsize="$(file_size_bytes "$local_path")"
    if [[ "$lsize" == "$rsize" ]]; then
      SKIPPED=$((SKIPPED + 1))
      continue
    fi
  fi

  if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "[dry-run] would download ${relpath} (${rsize} bytes)"
    COPIED=$((COPIED + 1))
    continue
  fi

  tmp_file="$(mktemp "${TMPDIR:-/tmp}/lxxnatic_dl.XXXXXX")"
  TMP_FILES+=("$tmp_file")
  remote_cmd="cat -- $(shell_quote "$rpath")"
  if ssh -n "${SSH_OPTS[@]}" "$REMOTE" "$remote_cmd" > "$tmp_file"; then
    dl_size="$(file_size_bytes "$tmp_file")"
    if [[ "$dl_size" == "$rsize" ]]; then
      mkdir -p "$(dirname "$local_path")"
      mv -f "$tmp_file" "$local_path"
      COPIED=$((COPIED + 1))
      echo "[ok] ${relpath} (${rsize} bytes)"
    else
      rm -f "$tmp_file"
      FAILED=$((FAILED + 1))
      echo "[error] Size mismatch for ${relpath}: expected ${rsize}, got ${dl_size}" >&2
    fi
  else
    rm -f "$tmp_file"
    FAILED=$((FAILED + 1))
    echo "[error] SSH download failed for ${relpath}" >&2
  fi
done 3<"$MANIFEST_FILE"

sync_tmux_ssh

echo "[summary] copied=${COPIED} skipped=${SKIPPED} failed=${FAILED} dest=${DEST}"
if [[ "$FAILED" -gt 0 ]]; then
  exit 1
fi
exit 0
