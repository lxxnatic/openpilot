# LXXNATIC 주행 로그 Google Drive 자동 백업 가이드 (1안: Tailscale + PC/NAS)

콤마 내부에 OAuth 토큰이나 추가 백그라운드 부하를 두지 않고, 집 PC/NAS가 **Tailscale SSH**로 `/data/media/0/realdata/` 및 `/data/media/tmux.log`를 가져와 **Google Drive 동기화 폴더**에 저장하는 방식입니다.

- **스크립트**
  - macOS / Linux / Synology NAS / WSL: [sync_logs_to_gdrive.sh](sync_logs_to_gdrive.sh)
  - Windows 10/11 (PowerShell): [sync_logs_to_gdrive.ps1](sync_logs_to_gdrive.ps1)
- **기본 안전장치**
  - **시동 OFF(오프로드) 전용**: `IsOffroad=1`이고 `IsOnroad!=1`일 때만 내려받습니다. (주행 중·오프라인·절전 상태에서는 오류 없이 정상 종료 `exit 0`)
  - **증분 백업 & 삭제 안 함**: `--delete`를 사용하지 않아 콤마가 오래된 주행 로그를 지워도 Google Drive 백업은 그대로 남습니다.
  - **반쪽 파일 업로드 방지**: 임시 폴더에 먼저 내려받아 바이트 크기를 검증한 뒤 Google Drive 폴더로 이동합니다. (`*.tmp`, `*.lock` 제외)
  - **`rsync` 자동 폴백**: 콤마(순정 AGNOS)나 로컬에 `rsync`가 없어도 SSH 스트리밍 증분 복사로 자동 전환됩니다.

---

## 1단계 — 콤마 Tailscale 연결
1. 주차·시동 OFF 상태에서 PC/휴대폰을 콤마와 같은 Wi-Fi(또는 핫스팟)에 연결합니다.
2. 브라우저로 `http://<콤마IP>:7000`에 접속합니다.
3. **`설정` → `기기` → `원격지원`** 메뉴로 이동합니다.
4. **`설치`** → 완료 후 **`로그인`** (`본인 계정으로 로그인`)을 눌러 본인 Tailscale 계정에 연결합니다.
5. 화면에 표시되는 **`접속 주소` (`100.x.x.x`)** 또는 기기명을 확인합니다. (집 PC/NAS에도 같은 Tailscale 계정이 로그인되어 있어야 합니다.)

---

## 2단계 — SSH 활성화 및 키 등록
1. PC/NAS에 SSH 키가 없다면 생성합니다 (이미 `~/.ssh/id_ed25519.pub`가 있으면 생략):
   ```bash
   ssh-keygen -t ed25519 -C "lxxnatic-log-sync"
   ```
2. 콤마 웹 UI → **`설정` → `기기` → `Developer`** → **`Enable SSH`**를 켭니다.
3. 공개키 등록 (둘 중 하나):
   - **`설정` → `기기` → `원격지원` → `지원용 SSH 키`** 입력란에 `~/.ssh/id_ed25519.pub` 내용을 붙여넣고 **`키 확인 및 등록`** 클릭
   - 또는 **`설정` → `기기` → `Developer`**의 GitHub SSH 키 가져오기 사용
4. 비밀번호 입력 없이 접속되는지 확인합니다:
   ```bash
   ssh comma@100.x.x.x hostname
   ```

---

## 3단계 — Google Drive 동기화 폴더 지정 및 테스트

환경별 Google Drive 동기화 폴더 경로 예시:
- **Windows (Google Drive 데스크톱)**: `G:\내 드라이브\lxxnatic-logs`
- **macOS (Google Drive 데스크톱)**: `~/Library/CloudStorage/GoogleDrive-<이메일>/내 드라이브/lxxnatic-logs`
- **Synology NAS (Cloud Sync 연동 폴더)**: `/volume1/gdrive/lxxnatic-logs`

먼저 미리보기(`--dry-run` / `-DryRun`)로 대상을 확인한 뒤 실제 실행합니다.

### macOS / Linux / Synology NAS / WSL
```bash
# 미리보기
./tools/lxxnatic/sync_logs_to_gdrive.sh \
  --host 100.x.x.x \
  --dest "$HOME/Library/CloudStorage/GoogleDrive-me@gmail.com/내 드라이브/lxxnatic-logs" \
  --dry-run

# 실제 동기화 (영상 포함 전체)
./tools/lxxnatic/sync_logs_to_gdrive.sh \
  --host 100.x.x.x \
  --dest "$HOME/Library/CloudStorage/GoogleDrive-me@gmail.com/내 드라이브/lxxnatic-logs"

# 용량 절약: 로그 파일(rlog/qlog/json/bz2/zst)만 받기 (*.hevc, *.ts, *.mp4 제외)
./tools/lxxnatic/sync_logs_to_gdrive.sh \
  --host 100.x.x.x \
  --dest "/volume1/gdrive/lxxnatic-logs" \
  --logs-only
```
추가 옵션: `--user`, `--port`, `--key`, `--bwlimit <KB/s>`, `--no-tmux`, `--allow-onroad`

### Windows (PowerShell)
```powershell
# 미리보기
powershell -ExecutionPolicy Bypass -File .\tools\lxxnatic\sync_logs_to_gdrive.ps1 `
  -CommaHost 100.x.x.x `
  -DestDir "G:\내 드라이브\lxxnatic-logs" `
  -DryRun

# 실제 동기화 (영상 제외 시 -LogsOnly 추가)
powershell -ExecutionPolicy Bypass -File .\tools\lxxnatic\sync_logs_to_gdrive.ps1 `
  -CommaHost 100.x.x.x `
  -DestDir "G:\내 드라이브\lxxnatic-logs"
```

---

## 4단계 — 자동 스케줄 등록 (예: 30분마다)
오프라인·절전·주행 중에는 스크립트가 자동으로 건너뛰고 정상 종료(`exit 0`)되므로 안심하고 주기 실행할 수 있습니다.

### Windows 작업 스케줄러 (`schtasks`)
```powershell
schtasks /Create /TN "LXXNATIC Log Sync" /SC MINUTE /MO 30 `
  /TR "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File C:\path\to\openpilot\tools\lxxnatic\sync_logs_to_gdrive.ps1 -CommaHost 100.x.x.x -DestDir \"G:\내 드라이브\lxxnatic-logs\""
```

### Linux / Synology NAS / macOS (`crontab -e`)
```cron
*/30 * * * * /path/to/openpilot/tools/lxxnatic/sync_logs_to_gdrive.sh --host 100.x.x.x --dest "/volume1/gdrive/lxxnatic-logs" >> /tmp/lxxnatic_log_sync.log 2>&1
```
- **Synology DSM**: `제어판` → `작업 스케줄러` → `생성` → `예약된 작업` → `사용자 정의 스크립트`에 위 명령(리다이렉션 제외 가능)을 등록하면 됩니다.
- **macOS (`launchd`)**: 백그라운드 권한(`Google Drive` 폴더 접근 허용)이 필요한 경우 터미널 대신 `~/Library/LaunchAgents/` plist로 등록하고 로그 확인 후 사용하세요.
