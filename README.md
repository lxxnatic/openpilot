# LXXNATIC

**LXXNATIC**은 comma 4 환경을 위해 커스터마이징된 오픈소스 주행 보조 연구용 포크입니다.  
외부 서버로의 자동 텔레메트리·진단 전송을 차단하고 로컬 독립 환경에서 동작하도록 구성되어 있습니다.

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
