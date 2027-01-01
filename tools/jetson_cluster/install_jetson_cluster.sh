#!/usr/bin/env bash
# LXXNATIC Jetson Orin Nano External Cluster HUD 1-Command Installer (JetPack 6 & 7)
#
# Run on the Jetson Orin Nano from inside the cloned openpilot repo:
#   sudo bash tools/jetson_cluster/install_jetson_cluster.sh
#
# Installs:
# - System packages: Xorg, ffmpeg, libusb-1.0, python3-venv (NO pycapnp/cereal needed!)
# - /opt/lxxnatic-cluster/venv with numpy, raylib, av (PyAV HEVC), Pillow, pyusb, pyserial, pycryptodome
# - /opt/lxxnatic-cluster/app preserving selfdrive/carrot/cluster + fonts + icons + tools/jetson_cluster
# - udev rules for TURZX 9.2" (1cbe:0092) and 12.3" (1cbe:0123)
# - Headless Xorg (:1) using NVIDIA Tegra GPU driver when available (dummy fallback otherwise)
# - systemd units: lxxnatic-cluster-xorg.service + lxxnatic-cluster.service

set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "ERROR: Please run with sudo: sudo bash $0" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
INSTALL_ROOT="/opt/lxxnatic-cluster"
APP_ROOT="${INSTALL_ROOT}/app"
VENV_DIR="${INSTALL_ROOT}/venv"

if [[ ! -d "${REPO_ROOT}/selfdrive/carrot/cluster" ]]; then
  echo "ERROR: Expected openpilot repo root at ${REPO_ROOT} (missing selfdrive/carrot/cluster)" >&2
  exit 1
fi

echo "[1/6] Installing system dependencies..."
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
  python3-venv python3-pip \
  ffmpeg libusb-1.0-0 libgl1 libegl1 libx11-6 libxrandr2 libxinerama1 libxcursor1 libxi6 \
  xserver-xorg-core xserver-xorg-video-dummy rsync

echo "[2/6] Copying LXXNATIC cluster runtime, fonts, and vendor driver to ${APP_ROOT}..."
mkdir -p "${APP_ROOT}/selfdrive/carrot" "${APP_ROOT}/selfdrive/assets" "${APP_ROOT}/tools"
rsync -a --delete --exclude "__pycache__" --exclude "tests" \
  "${REPO_ROOT}/selfdrive/carrot/cluster/" "${APP_ROOT}/selfdrive/carrot/cluster/"
rsync -a --delete \
  "${REPO_ROOT}/selfdrive/assets/fonts/" "${APP_ROOT}/selfdrive/assets/fonts/"
if [[ -d "${REPO_ROOT}/selfdrive/assets/icons_mici" ]]; then
  rsync -a --delete \
    "${REPO_ROOT}/selfdrive/assets/icons_mici/" "${APP_ROOT}/selfdrive/assets/icons_mici/"
fi
rsync -a --delete --exclude "__pycache__" \
  "${REPO_ROOT}/tools/jetson_cluster/" "${APP_ROOT}/tools/jetson_cluster/"

echo "[3/6] Creating Python virtual environment (no pycapnp required)..."
if [[ ! -d "${VENV_DIR}" ]]; then
  python3 -m venv "${VENV_DIR}"
fi
"${VENV_DIR}/bin/pip" install --upgrade pip wheel >/dev/null
"${VENV_DIR}/bin/pip" install --upgrade \
  "numpy>=1.24" \
  "raylib>=5.5" \
  "av>=12.0" \
  "Pillow>=10.0" \
  "pyusb>=1.2" \
  "pyserial>=3.5" \
  "pycryptodome>=3.20"

echo "[4/6] Installing TURZX USB udev rules..."
install -m 0644 "${SCRIPT_DIR}/99-lxxnatic-turzx.rules" /etc/udev/rules.d/99-lxxnatic-turzx.rules
udevadm control --reload-rules || true
udevadm trigger --subsystem-match=usb || true

echo "[5/6] Configuring headless Xorg (:1) for OpenGL rendering..."
if [[ -f /usr/lib/xorg/modules/drivers/nvidia_drv.so ]]; then
  cat > /etc/X11/xorg-lxxnatic-cluster.conf <<'EOF'
Section "Device"
    Identifier "TegraGPU"
    Driver "nvidia"
    Option "AllowEmptyInitialConfiguration" "true"
    Option "UseDisplayDevice" "none"
EndSection

Section "Screen"
    Identifier "HeadlessScreen"
    Device "TegraGPU"
    DefaultDepth 24
    SubSection "Display"
        Depth 24
        Virtual 1920 480
    EndSubSection
EndSection
EOF
  echo "  -> Configured NVIDIA Tegra headless GPU Xorg."
else
  install -m 0644 "${SCRIPT_DIR}/xorg-dummy.conf" /etc/X11/xorg-lxxnatic-cluster.conf
  echo "  -> Configured dummy headless Xorg fallback."
fi

echo "[6/6] Installing and enabling systemd services..."
install -m 0644 "${SCRIPT_DIR}/lxxnatic-cluster-xorg.service" /etc/systemd/system/lxxnatic-cluster-xorg.service
install -m 0644 "${SCRIPT_DIR}/lxxnatic-cluster.service" /etc/systemd/system/lxxnatic-cluster.service
systemctl daemon-reload
systemctl enable lxxnatic-cluster-xorg.service lxxnatic-cluster.service
systemctl restart lxxnatic-cluster-xorg.service
sleep 1
systemctl restart lxxnatic-cluster.service

echo ""
echo "====================================================================="
echo " LXXNATIC Jetson Cluster HUD installed and started!"
echo " - Comma bridge target : 192.168.60.1:7720 (JetLink V3 USB-NCM)"
echo " - Check service logs  : journalctl -u lxxnatic-cluster -f"
echo " - Plug TURZX 9.2\" USB into Jetson and connect comma 4 via USB 3."
echo " - On comma web/settings set:"
echo "     JetlinkUSB = ON, ClusterHud = 1 (TURZX 9.2\"),"
echo "     ClusterHudDisplayMode = 4 (AR 카메라), 5 (AR 카메라+내비), or 6 (순수 비전 카메라)."
echo "====================================================================="
