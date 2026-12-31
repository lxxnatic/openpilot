package com.lxxnatic.tbtassist;

import java.util.List;

public final class Models {
    private Models() {}

    public enum NavApp {
        TMAP("티맵", "tmap", "com.skt.tmap.ku", "com.skt.skaf.l001mtm091"),
        NAVER_MAP("네이버지도", "naver", "com.nhn.android.nmap");

        public final String displayName;
        public final String wireName;
        public final String[] packages;

        NavApp(String displayName, String wireName, String... packages) {
            this.displayName = displayName;
            this.wireName = wireName;
            this.packages = packages;
        }

        public static NavApp fromPackage(String pkg) {
            if (pkg == null || pkg.isEmpty()) {
                return null;
            }
            for (NavApp app : values()) {
                for (String p : app.packages) {
                    if (p.equals(pkg)) {
                        return app;
                    }
                }
            }
            if (pkg.startsWith("com.skt.tmap.")) {
                return TMAP;
            }
            if (pkg.startsWith("com.nhn.android.nmap") || pkg.startsWith("com.nhn.android.navermap")) {
                return NAVER_MAP;
            }
            return null;
        }
    }

    public enum NavPriority {
        TMAP_FIRST("티맵 우선"),
        NAVER_FIRST("네이버지도 우선");

        public final String displayName;

        NavPriority(String displayName) {
            this.displayName = displayName;
        }

        public static NavPriority fromName(String raw) {
            if ("NAVER_FIRST".equals(raw)) {
                return NAVER_FIRST;
            }
            return TMAP_FIRST;
        }
    }

    public static final class ViewNodeHint {
        public final String viewId;
        public final String text;
        public final String contentDescription;
        public final boolean isImage;
        public final int leftPx;
        public final int topPx;
        public final int windowWidthPx;
        public final int windowHeightPx;
        public final int screenHeightPx;
        public final int screenLeft;
        public final int screenTop;
        public final int screenRight;
        public final int screenBottom;

        public ViewNodeHint(String viewId, String text, String contentDescription,
                            boolean isImage, int topPx, int screenHeightPx) {
            this(viewId, text, contentDescription, isImage, 0, topPx, 1080, screenHeightPx, screenHeightPx);
        }

        public ViewNodeHint(String viewId, String text, String contentDescription,
                            boolean isImage, int leftPx, int topPx,
                            int windowWidthPx, int windowHeightPx, int screenHeightPx) {
            this(viewId, text, contentDescription, isImage, leftPx, topPx,
                    windowWidthPx, windowHeightPx, screenHeightPx,
                    leftPx, topPx, leftPx, topPx);
        }

        public ViewNodeHint(String viewId, String text, String contentDescription,
                            boolean isImage, int leftPx, int topPx,
                            int windowWidthPx, int windowHeightPx, int screenHeightPx,
                            int screenLeft, int screenTop, int screenRight, int screenBottom) {
            this.viewId = viewId == null ? "" : viewId;
            this.text = text == null ? "" : text;
            this.contentDescription = contentDescription == null ? "" : contentDescription;
            this.isImage = isImage;
            this.leftPx = leftPx;
            this.topPx = topPx;
            this.windowWidthPx = windowWidthPx;
            this.windowHeightPx = windowHeightPx;
            this.screenHeightPx = screenHeightPx;
            this.screenLeft = screenLeft;
            this.screenTop = screenTop;
            this.screenRight = screenRight;
            this.screenBottom = screenBottom;
        }

        public int screenWidth() {
            return Math.max(0, screenRight - screenLeft);
        }

        public int screenHeight() {
            return Math.max(0, screenBottom - screenTop);
        }
    }

    public static final class TbtSnapshot {
        public final NavApp sourceApp;
        public final String captureMethod;
        public final int turnType;
        public final int turnDistanceM;
        public final String roadName;
        public final String maneuverLabel;
        public final int nextTurnType;
        public final int nextTurnDistanceM;
        public final int remainingDistanceM;
        public final int remainingTimeS;
        public final long capturedAtMs;
        public final String rawSummary;

        public TbtSnapshot(NavApp sourceApp, String captureMethod, int turnType, int turnDistanceM,
                           String roadName, String maneuverLabel, int nextTurnType, int nextTurnDistanceM,
                           int remainingDistanceM, int remainingTimeS, long capturedAtMs, String rawSummary) {
            this.sourceApp = sourceApp;
            this.captureMethod = captureMethod == null ? "notification" : captureMethod;
            this.turnType = turnType;
            this.turnDistanceM = Math.max(0, turnDistanceM);
            this.roadName = roadName == null ? "" : roadName.trim();
            this.maneuverLabel = maneuverLabel == null ? "" : maneuverLabel.trim();
            this.nextTurnType = nextTurnType;
            this.nextTurnDistanceM = Math.max(0, nextTurnDistanceM);
            this.remainingDistanceM = Math.max(0, remainingDistanceM);
            this.remainingTimeS = Math.max(0, remainingTimeS);
            this.capturedAtMs = capturedAtMs;
            this.rawSummary = rawSummary == null ? "" : rawSummary;
        }

        public String contentKey() {
            return sourceApp.wireName + "|" + turnType + "|" + turnDistanceM + "|" + roadName + "|"
                    + maneuverLabel + "|" + nextTurnType + "|" + nextTurnDistanceM + "|"
                    + remainingDistanceM + "|" + remainingTimeS;
        }

        public boolean hasGuidanceSignal() {
            return turnType >= 0 || turnDistanceM > 0 || remainingDistanceM > 0 || remainingTimeS > 0;
        }

        public static String turnLabelKo(int turnType) {
            switch (turnType) {
                case 51:
                case 52:
                case 53:
                case 54:
                case 55:
                    return "직진";
                case 12:
                    return "좌회전";
                case 16:
                    return "급좌회전";
                case 13:
                    return "우회전";
                case 19:
                    return "급우회전";
                case 7:
                case 17:
                case 44:
                case 75:
                case 76:
                case 118:
                case 102:
                case 105:
                case 112:
                case 115:
                    return "왼쪽 방향";
                case 6:
                case 43:
                case 73:
                case 74:
                case 117:
                case 123:
                case 124:
                case 101:
                case 104:
                case 111:
                case 114:
                    return "오른쪽 방향";
                case 131:
                case 132:
                case 133:
                case 134:
                case 135:
                case 136:
                case 137:
                case 138:
                case 139:
                case 140:
                case 141:
                case 142:
                    return "회전교차로";
                case 14:
                    return "유턴";
                case 153:
                case 154:
                case 249:
                    return "요금소";
                case 201:
                    return "목적지 도착";
                default:
                    return "";
            }
        }
    }

    public static final class MediaSnapshot {
        public final String title;
        public final String artist;
        public final String packageName;
        public final boolean isPlaying;
        public final long durationMs;
        public final long positionMs;
        public final String artBase64;
        public final String artMime;
        public final String artHash;
        public final String artSource;
        public final long updatedAtMs;

        public MediaSnapshot(String title, String artist, String packageName, boolean isPlaying,
                             long durationMs, long positionMs, String artBase64, String artMime,
                             String artHash, String artSource, long updatedAtMs) {
            this.title = title == null ? "" : title.trim();
            this.artist = artist == null ? "" : artist.trim();
            this.packageName = packageName == null ? "" : packageName.trim();
            this.isPlaying = isPlaying;
            this.durationMs = Math.max(0L, durationMs);
            this.positionMs = Math.max(0L, positionMs);
            this.artBase64 = artBase64 == null ? "" : artBase64;
            this.artMime = artMime == null ? "" : artMime;
            this.artHash = artHash == null ? "" : artHash;
            this.artSource = artSource == null ? "" : artSource;
            this.updatedAtMs = updatedAtMs;
        }

        public boolean hasContent() {
            return !title.isEmpty() || !artist.isEmpty() || !artBase64.isEmpty();
        }

        public String contentKey() {
            return packageName + "|" + title + "|" + artist + "|" + isPlaying + "|" + durationMs + "|" + artHash;
        }
    }

    public static final class BridgeStatus {
        public final boolean serviceRunning;
        public final String targetIp;
        public final String ipSource;
        public final boolean tmapActive;
        public final boolean naverActive;
        public final TbtSnapshot activeTbt;
        public final MediaSnapshot media;
        public final String lastTbtResult;
        public final long lastTbtSentMs;
        public final String lastMediaResult;
        public final long lastMediaSentMs;
        public final String lastPingResult;
        public final String notifDiag;
        public final String a11yDiag;
        public final String mediaDiag;
        public final List<String> logs;

        public BridgeStatus(boolean serviceRunning, String targetIp, String ipSource,
                            boolean tmapActive, boolean naverActive, TbtSnapshot activeTbt,
                            MediaSnapshot media, String lastTbtResult, long lastTbtSentMs,
                            String lastMediaResult, long lastMediaSentMs, String lastPingResult,
                            String notifDiag, String a11yDiag, String mediaDiag,
                            List<String> logs) {
            this.serviceRunning = serviceRunning;
            this.targetIp = targetIp == null ? "" : targetIp;
            this.ipSource = ipSource == null ? "" : ipSource;
            this.tmapActive = tmapActive;
            this.naverActive = naverActive;
            this.activeTbt = activeTbt;
            this.media = media;
            this.lastTbtResult = lastTbtResult == null ? "대기" : lastTbtResult;
            this.lastTbtSentMs = lastTbtSentMs;
            this.lastMediaResult = lastMediaResult == null ? "대기" : lastMediaResult;
            this.lastMediaSentMs = lastMediaSentMs;
            this.lastPingResult = lastPingResult == null ? "" : lastPingResult;
            this.notifDiag = notifDiag == null ? "" : notifDiag;
            this.a11yDiag = a11yDiag == null ? "" : a11yDiag;
            this.mediaDiag = mediaDiag == null ? "" : mediaDiag;
            this.logs = logs;
        }
    }
}
