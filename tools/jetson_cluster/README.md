# LXXNATIC Jetson Orin Nano 외부 클러스터 HUD (AR/비전 카메라 모드 4·5·6)

콤마 4(mici)의 연산 부하를 막기 위해 **TURZX 모니터를 Jetson Orin Nano에 직접 연결**하고,
콤마는 경량 TCP 브리지(`192.168.60.1:7720`)로 차량 상태 JSON과 이미 인코딩된 `roadEncodeData`(HEVC)만 전달합니다.
영상 디코딩·AR 3D 오버레이·미니맵·Raylib GPU 렌더링·TURZX H.264/JPEG USB 전송은 모두 Jetson이 담당합니다.

---

## 배선 구성

1. **콤마 4 ↔ Jetson Orin Nano**: 기존 JetLink V3 USB 3.0 케이블 1개 그대로 사용
   - Interface 0 (`ffs.jetlink`): 기존 빅모델(TensorRT) 추론 유지
   - Interface 1/2 (`ncm.usb0`): 콤마 `192.168.60.1/24` ↔ Jetson `192.168.60.x` 자동 DHCP (Wi-Fi 인터넷 경로 미간섭)
2. **Jetson Orin Nano ↔ TURZX 9.2" / 12.3"**: TURZX USB 케이블을 Jetson USB 포트에 연결

> **안전 폴백**: Jetson이 연결되지 않은 상태에서 TURZX를 콤마에 직접 꽂은 경우, 콤마의 `carrot_cluster`는 카메라/AR을 절대 열지 않으며 모드 4·5·6 선택 시 자동으로 **모드 3(커스텀 클러스터)**으로 안전하게 폴백합니다.

---

## 콤마 4 설정 (웹 메뉴 또는 기기 설정)

- `JetlinkUSB`: **ON** (Jetson 연결 활성화)
- `ClusterHud`: **1** (`TURZX 9.2"`) 또는 **2** (`TURZX 12.3"`)
- `ClusterHudDisplayMode`:
  - **4**: **AR 카메라 HUD** (모드 3 기반 + 전방 카메라 AR 차선/주행경로/선행차 거리/정지선/사각지대 조명, 시계·우측 음악 카드 유지)
  - **5**: **AR 카메라 + 내비 HUD** (모드 4 + 상단 TBT 턴 카드 + 하단 도착시간/거리 바 + 노면 턴 화살표 + 우측 미니맵·1줄 음악 자동 전환)
  - **6**: **순수 비전 카메라 HUD** (모드 3 기반 + 차선·주행경로·차간거리 UI 없이 전방 카메라 영상만 깔끔하게 표시)

---

## Jetson Orin Nano 원클릭 설치 (JetPack 6 / 7 공용)

Jetson Orin Nano 터미널에서 본 저장소를 받아 아래 한 줄만 실행하면 됩니다 (`pycapnp` 빌드 불필요):

```bash
git clone -b rebrand https://github.com/lxxnatic/openpilot.git ~/lxxnatic-openpilot
cd ~/lxxnatic-openpilot
sudo bash tools/jetson_cluster/install_jetson_cluster.sh
```

설치 후 Jetson이 부팅되면 `lxxnatic-cluster-xorg.service`와 `lxxnatic-cluster.service`가 자동 시작됩니다.

---

## 자동 코드 동기화 (Comma → Jetson USB-NCM)

초기 설치(또는 1회 `sudo bash tools/jetson_cluster/install_jetson_cluster.sh --code-only`) 이후에는 **Jetson에 인터넷/Wi-Fi나 SSH 연결이 없어도** 콤마 4를 업데이트(`git pull`)하면 기존 USB-NCM 브리지(`192.168.60.1:7720`)로 HUD 코드(`selfdrive/carrot/cluster/`, `tools/jetson_cluster/`)가 자동 동기화됩니다.

- 접속 직후 해시가 다르면 압축 번들을 수신해 SHA-256 검증, 문법·임포트 검사 통과 후 원자적으로 교체합니다.
- `run_cluster_host.py` 런처가 재시작하며, 새 버전이 반복 실패하면 `.sync_prev`로 자동 롤백하고 해당 해시를 재요청하지 않습니다.
- `apt`/`pip` 패키지, 폰트/아이콘, `udev`, `systemd` 유닛이 바뀐 경우에만 수동으로 `install_jetson_cluster.sh` (코드만 빠르게 반영할 때는 `--code-only`)를 실행하면 됩니다.

---

## 상태 확인 및 문제 해결

```bash
# 서비스 상태 및 실시간 로그 확인
sudo systemctl status lxxnatic-cluster-xorg lxxnatic-cluster
journalctl -u lxxnatic-cluster -f

# 콤마 USB-NCM 연결 확인 (콤마가 켜져 있을 때)
ping -c 3 192.168.60.1

# TURZX USB 인식 확인 (1cbe:0092 또는 1cbe:0123)
lsusb | grep 1cbe
```

### 설정 커스터마이즈 (선택)
`/etc/systemd/system/lxxnatic-cluster.service`의 환경 변수를 수정한 뒤 `sudo systemctl daemon-reload && sudo systemctl restart lxxnatic-cluster` 실행:
- `JETSON_HUD_FPS=20` (기본 20 FPS, 15~30 조절 가능)
- `JETSON_HUD_CODEC=h264` (`h264` 실패 시 자동 `jpeg` 폴백, 강제 JPEG는 `jpeg`)
- `JETSON_HUD_HOST=192.168.60.1` (Wi-Fi 테스트 시 콤마 IP로 임시 변경 가능)
- `JETSON_HUD_ROTATE=0` (모니터가 180° 뒤집혀 장착된 경우 systemd drop-in으로 `180` 설정)
- `JETSON_HUD_AUTO_SYNC=1` (`0`으로 설정 시 Comma → Jetson 자동 코드 동기화 비활성화)
