"use strict";

/* 위젯 내부는 클러스터 고정 좌표와 원본 자산을 사용한다.
 * 이 파일은 위젯 간 공통 색과 웹 반응형 배치 하한만 소유한다. */

export const COLORS = Object.freeze({
  white: "#ffffff",
  ink: "#0d1116",
  muted: "#96a0ac",    // DARK_CLUSTER_THEME.muted (150,160,172)
  carrot: "#8adaff",   // Ice Sky primary
  blue: "#1aa7ff",     // Sky blue
  vehicleNavi: "#c77dff", // Vehicle CAN navigation (199,125,255)
  amber: "#fcff4d",    // Star yellow
  override: "#eab308", // Decel override yellow
  limit: "#de4840",    // RED (222,72,64)
  stroke: "#05090c",   // 텍스트 외곽선
});

// 주행모드 배지 색
export const DRIVE_MODE_COLORS = Object.freeze({
  1: "#00ff00",
  2: "#fcff4d",
  3: "#ffffff",
  4: "#ff0000",
});

// 가독성 하한(px): 이 값 아래로는 축소하지 않고 degradation에서 숨긴다.
export const MIN_PX = Object.freeze({
  speedPanel: 150,
  topIcon: 24,
  clock: 18,
  limitSign: 46,
});

// 우선순위(작을수록 오래 생존). layout.js의 degradation이 사용.
export const PRIORITY = Object.freeze({
  speedPanel: 0,
  limitSign: 1,
  clock: 2,
  lfa: 3,
  wifi: 3,
  gauges: 4,
  tpms: 5,
});
