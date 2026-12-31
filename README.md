<div align="center">

# LXXNATIC

> **Moonlit OLED · Ice Sky** — 밤하늘의 고요한 달빛을 닮은 comma 4 커스텀 주행 인터페이스

<img src="selfdrive/assets/boot_anim.gif" alt="LXXNATIC Boot Animation" width="440" />

**LXXNATIC**은 오픈소스 주행 보조 시스템 **openpilot**을 기반으로,  
운전석에서 마주하는 모든 화면과 소리에 **절제된 감성과 높은 시인성**을 담아낸 comma 4 전용 커스텀 브랜치입니다.

불필요한 외부 텔레메트리와 서버 의존성을 덜어낸 독립 로컬 환경 위에서,  
콤마 4 OLED 디스플레이부터 9.2인치 외장 클러스터, 로컬 웹 콘솔까지 하나의 디자인 언어로 완성했습니다.

</div>

---

## 📸 실차 가동 화면

<p align="center">
  <img src="docs/assets/readme/real_c4_onroad_night.jpg" alt="비 오는 밤 실차 주행 중인 comma 4 LXXNATIC 화면" width="760" />
  <br />
  <sub>비 오는 야간 실차 주행 환경에서 가동 중인 comma 4 LXXNATIC 온로드 HUD</sub>
</p>

---

## ✨ Design Identity

| 요소 | 컨셉 & 디테일 |
| :--- | :--- |
| **컬러 팔레트** | 깊은 다크 OLED 배경 위에 은은하게 스며드는 **Ice Sky (`#8ADAFF`)** 포인트와 절제된 경고 옐로우(`#FCFF4D`) |
| **초승달 시그니처** | 부팅 애니메이션부터 스티어링 휠 아이콘, 웹 콘솔 파비콘까지 이어지는 화이트 초승달 모티프 |
| **타이포그래피** | 콤마 4 온로드 HUD와 로컬 웹 콘솔 전반에 적용한 깔끔한 **Asta Sans** 서체 통일 |
| **Nebula Sonar 사운드** | 날카로운 기본 경고음 대신 차분하고 몽환적인 톤으로 다듬은 전용 알림음 & 다국어 음성 안내 |

---

## 🌙 comma 4 Emotional UI

실제 comma 4 OLED(약 52mm) 화면을 운전석 거리에서 바라봤을 때의 비율과 가독성을 기준으로 픽셀 단위로 재설계했습니다.  
주행 중에도 재부팅 없이 **5가지 온로드 화면(`NewUi 0~4`)**을 즉시 전환할 수 있습니다.

### 홈 화면
<p align="center">
  <img src="docs/assets/readme/c4_home.png" alt="comma 4 홈 화면 - Moonlit OLED" width="640" />
</p>

- 깊은 OLED 블랙 위로 은은한 글로우를 머금은 **LXXNATIC 히어로 로고**
- 운전석에서도 한눈에 들어오는 대형 12시간제 시계, 브랜치·커밋 해시 및 로컬 IP 푸터
- 외장 가속기 연결 상태를 상단 중앙에 깔끔하게 띄우는 **`eGPU` / `jetSON` 통합 캡슐 배지**

### 온로드 주행 HUD (`NewUi 0 · 1`)
<p align="center">
  <img src="docs/assets/readme/c4_onroad_hud.png" alt="NewUi 0 표준형 및 NewUi 1 빅폰트형 HUD" width="880" />
</p>

| 모드 | 이름 | 특징 |
| :---: | :--- | :--- |
| **`0`** | **LXXNATIC 표준형 HUD** | Asta Sans 타이포그래피와 라디얼 데이라이트 스크림으로 주간에도 또렷한 균형형 HUD. 속도·설정속도·차간거리·주행모드·NAV·`PX`(Parallax)·`HOLD`·신뢰도 바·토크 바를 여백 있게 배치 |
| **`1`** | **LXXNATIC 빅폰트형 HUD** | 90px 대형 속도계와 큼직한 핵심 인디케이터로 시선 이동을 최소화한 직관적 주행 레이아웃 |
| **`2`** | **Lunar 디지털 시계** | 깊은 우주 라디얼 글로우와 28개의 별빛 스타필드, 주야간 모두 흐르는 60초 베젤 링, 정중앙 12시간제 시계. **태양 고도(KST)에 따라 주·야간 컬러 팔레트가 자연스럽게 전환** |
| **`3`** | **로봇 얼굴 (오리지널)** | 주행 상태에 따라 표정과 눈빛이 살아 움직이는 클래식 컴패니언 모드 |
| **`4`** | **`robot_LXXNA` (Ice Sky)** | LXXNATIC 고유의 Ice Sky 빛감을 입힌 전용 로봇 얼굴 에디션 |

> 모든 온로드 화면에서 외장 가속기 상태(`eGPU` / `jetSON`)가 동일한 캡슐 디자인 언어로 통일되어 표시됩니다.

### Lunar 디지털 시계 (`NewUi 2`)
<p align="center">
  <img src="docs/assets/readme/c4_clock_lunar.png" alt="NewUi 2 Lunar 디지털 시계 주간 및 야간" width="880" />
</p>

- 숫자 초 표시를 덜어내고 시계 정중앙에 **Inter Medium 12시간제 시각**을 배치해 여백의 미를 살렸습니다.
- AM/PM은 시각 정렬에 영향을 주지 않는 좌측 상단 보조 영역에 자리하며, **60초 시계방향 베젤 링**이 주간과 야간 모두 매끄럽게 흐릅니다.

### 로봇 얼굴 모드 (`NewUi 3 · 4 robot_LXXNA`)
<p align="center">
  <img src="docs/assets/readme/c4_robot_modes.png" alt="NewUi 3 오리지널 및 NewUi 4 robot_LXXNA Ice Sky" width="880" />
</p>

- 기존 웜 오렌지/그린 팔레트(`NewUi 3`)를 그대로 보존하면서, Ice Sky 빛감으로 재해석한 **`robot_LXXNA`(`NewUi 4`)**를 함께 제공합니다.

---

## 🖥️ 9.2" External Cluster HUD (Turzx)

대시보드 위 9.2인치 외장 모니터까지 LXXNATIC의 감성으로 확장했습니다.

<p align="center">
  <img src="docs/assets/readme/cluster_park_blur.png" alt="9.2인치 외장 클러스터 Apple Music식 메시 블러 프리뷰" width="820" />
  <br />
  <sub>주차 & 미디어 앰비언트 화면 프리뷰 (Apple Music식 대표색 메시 블러)</sub>
</p>

<p align="center">
  <img src="docs/assets/readme/real_cluster_park.jpg" alt="실차 장착된 9.2인치 외장 클러스터 주차 화면" width="760" />
  <br />
  <sub>실차 9.2인치 외장 클러스터 장착 가동 화면</sub>
</p>

- **Apple Music식 앨범아트 메시 블러**  
  주차 및 미디어 화면에서 현재 재생 중인 곡의 앨범아트 대표색을 추출해 부드러운 앰비언트 메시 블러 배경을 그려냅니다. 긴 곡명도 양 끝 그림자 잘림 없이 깔끔하게 흐릅니다.
- **차량 오토라이트 실시간 테마 동기화 (`ClusterHudTheme = 3`)**  
  기존 시간대 기반 전환(`0`: 06시/18시)에 더해, 차량 CAN 조도센서 기반 **오토라이트 ON/OFF**를 실시간으로 감지합니다. 터널 진입이나 야간 주행 순간 즉각 다크 모드(20%)와 라이트 모드(60%)를 오갑니다.
- **Jetson 오프로딩 AR 카메라 HUD (`ClusterHudDisplayMode = 4, 5`)**  
  Jetson Orin Nano 연결 시 콤마 4의 연산 부담 없이 전방 도로 카메라 영상 위에 AR 차선·주행 경로·선행차(`4`)와 TBT 내비게이션·도착 정보·미니맵/컴팩트 미디어(`5`)를 9.2인치 화면에 펼쳐냅니다.

---

## 🌐 Independent Local Web Console (`IP:7000`)

<p align="center">
  <img src="docs/assets/readme/web_console_preview.png" alt="LXXNATIC 로컬 웹 콘솔 및 Drive HUD 오버레이" width="880" />
</p>

별도 외부 서버 없이 기기 내부에서 바로 접속하는 **LXXNATIC 로컬 웹 콘솔**을 제공합니다.

- Ice Sky 컬러 시스템, Asta Sans 폰트, 화이트 초승달 파비콘으로 통일된 설정 UI
- 실시간 파라미터 조정, 주행 모델(ONNX) 및 JetLink 장치 관리
- 변경 사항을 한눈에 파악할 수 있는 **카테고리별 업데이트 로그**

---

## ⚡ Core Driving & System Highlights

감성적인 인터페이스 뒤에는 안정적이고 독립적인 주행 아키텍처가 받쳐주고 있습니다.

- **JetLink V3 USB AIO (`Jetson Orin Nano`)**  
  USB 3.0 연결을 통한 대형 ONNX 모델 고속 오프로딩, 콤마 4 및 웹 콘솔 통합 모델 선택과 자동 서버 동기화
- **Parallax V4.4.6 (`ParallaxMode 0~3`)**  
  상황에 맞춰 선택할 수 있는 4단계 패럴랙스 제어 및 스티어링 LFA 버튼 원터치 전환(`LfaButtonMode = 2`), 온로드 `PX` 배지 연동
  - `0`: 기능 OFF · `1`: 가감속 적용 · `2`: 가감속 + 조향 적용 · `3`: 필요 구간 자동 감지
- **프라이버시 우선 로컬 독립 구동**  
  외부 자동 텔레메트리·하트비트·웹훅·기본 업로드를 모두 차단하고 **AGNOS 20.8** 기반 로컬 환경에서 독립 동작합니다. 필요 시 Tailscale 기반 개인 Google Drive 오프로드 로그 백업 스크립트를 선택적으로 활용할 수 있습니다.

---

## ⚠️ 법적 안내 및 면책 고지 (Legal Disclaimer)

본 저장소의 모든 소프트웨어는 **연구, 실험 및 시뮬레이션 목적**으로만 제공됩니다.

- 대한민국 **자동차관리법** 등 관련 법령에 따라, 자동차의 안전운행에 영향을 미치는 소프트웨어를 임의로 장착하거나 실제 도로 주행에 사용하는 행위는 제한될 수 있습니다.
- 본 소프트웨어는 어떠한 보증도 없이 **"있는 그대로(AS-IS)"** 제공되며, 실제 차량 적용이나 사용으로 인해 발생하는 모든 법적·물리적 책임은 전적으로 사용자 본인에게 있습니다.

---

## 출처 및 감사의 글 (Upstream & Credits)

본 프로젝트는 아래 오픈소스 프로젝트들과 기여자들의 작업에 기반하고 있으며, 각 원저작자에게 깊이 감사드립니다.

- **[openpilot](https://github.com/commaai/openpilot)** (`Comma.ai, Inc.`) — 핵심 자율주행 프레임워크 및 시스템 기반 (MIT License)
- **[CarrotPilot](https://github.com/ajouatom/openpilot)** (`ajouatom`) 및 커뮤니티 포크 (`huni6/openpilot`, `leehyuk1108/carrotpilot`) — HKG 차량 제어, 로컬 웹 인터페이스, 클러스터 및 온로드 UI 확장 기반 (MIT License)
- **[sunnypilot](https://github.com/sunnypilot/sunnypilot)** (`Haibin Wen, SUNNYPILOT LLC`) — 일부 온로드 UI 컴포넌트(`blind_spot_indicators.py`) 및 주행 모델 생태계 (Custom MIT License)
- **jetlink** (`Zeph Leggett`) & **[ssikssik-pilot](https://github.com/ssikssik/ssikssik-pilot)** (`ssikssik`) — 외장 가속기(eGPU / Jetson) 런타임 연동 및 모델 카탈로그 참조 (MIT License)

---

## 라이선스 (License & Notices)

- **기본 라이선스**: 별도로 명시되지 않은 코드는 [openpilot MIT License](LICENSE)를 따릅니다.
- **비상업적·오픈소스 원칙**: 본 저장소는 영리 또는 상업적 목적으로 배포·판매할 수 없으며, 소스 코드는 오픈소스로 유지됩니다.
- **폰트 라이선스**: Asta Sans, Pretendard, Wanted Sans는 [SIL Open Font License 1.1](selfdrive/assets/fonts/asta/OFL.txt)에 따라 사용됩니다.

### sunnypilot Attribution Notice
> This project uses software from Haibin Wen and SUNNYPILOT LLC and is licensed under a custom license requiring permission for use.  
> This software is licensed under a custom license requiring permission for use.  
> (상세 조건은 [`docs/new_ui.md`](docs/new_ui.md) 내 Custom MIT License 전문을 참고하세요. 상업적·영리·비공개 사용 시 원저작자 서면 허가가 필요합니다.)
