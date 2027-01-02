package com.lxxnatic.tbtassist;

import com.lxxnatic.tbtassist.Models.MediaSnapshot;
import com.lxxnatic.tbtassist.Models.NavApp;
import com.lxxnatic.tbtassist.Models.TbtSnapshot;
import com.lxxnatic.tbtassist.Models.ViewNodeHint;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Calendar;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Pure Java parser for TMAP & Naver Map notifications and accessibility banners,
 * plus dependency-free JSON payload builders matching comma's carrot_man and phone_media APIs.
 */
public final class NavTextParser {
    private NavTextParser() {}

    private static final Pattern DIST_PATTERN = Pattern.compile(
            "(\\d{1,3}(?:,\\d{3})+|\\d+(?:\\.\\d+)?)\\s*(km|킬로미터|킬로|m|미터)(?![a-zA-Z/]|\\s*/\\s*[a-zA-Z])",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern SPEED_LINE_PATTERN = Pattern.compile(
            "(?i)\\d+(?:\\.\\d+)?\\s*(?:km\\s*/\\s*h|m\\s*/\\s*s|kph|mph)");
    private static final Pattern DURATION_PATTERN = Pattern.compile(
            "(?:(\\d{1,2})\\s*시간(?:\\s*(\\d{1,2})\\s*분)?|(\\d{1,2})\\s*분)");
    private static final Pattern CLOCK_KO_PATTERN = Pattern.compile(
            "(오전|오후)?\\s*(\\d{1,2})\\s*시\\s*(\\d{1,2})\\s*분");
    private static final Pattern CLOCK_ETA_PREFIX = Pattern.compile(
            "도착\\s*(?:예정)?\\s*(오전|오후|AM|PM)?\\s*(\\d{1,2})\\s*:\\s*(\\d{2})",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern CLOCK_ETA_SUFFIX = Pattern.compile(
            "(오전|오후|AM|PM)?\\s*(\\d{1,2})\\s*:\\s*(\\d{2})\\s*도착",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern CLOCK_ONLY_TIME = Pattern.compile(
            "(오전|오후|AM|PM)?\\s*(\\d{1,2})\\s*:\\s*(\\d{2})",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern CLOCK_DIR_PATTERN = Pattern.compile(
            "(?<!\\d)(1[0-2]|[1-9])\\s*시(?:\\s*방향)?(?!간|분|\\d)");
    private static final Pattern RESOURCE_TURN_CODE = Pattern.compile(
            "(?i)(?:tbt|turn|maneuver|arrow|direction|icon)(?:[_\\-][a-z]+)*[_\\-]?(\\d{1,3})(?!\\d)");
    private static final Pattern STANDALONE_CLOCK_CLEAN = Pattern.compile(
            "(?i)(?:오전|오후|AM|PM)?\\s*\\d{1,2}\\s*:\\s*\\d{2}");

    private static final Pattern PURE_NUM = Pattern.compile("^(?:\\d{1,3}(?:,\\d{3})+|\\d{1,4}(?:\\.\\d+)?)$");
    private static final Pattern PURE_DIST_UNIT = Pattern.compile("^(?i)(km|m|킬로미터|킬로|미터)$");
    private static final Pattern PURE_SMALL_INT = Pattern.compile("^\\d{1,2}$");
    private static final Pattern PURE_DUR_UNIT = Pattern.compile("^(시간|분)$");
    private static final Pattern PURE_HOURS = Pattern.compile("^\\d{1,2}\\s*시간$");
    private static final Pattern PURE_MINS = Pattern.compile("^\\d{1,2}\\s*분$");
    private static final Pattern PURE_AMPM = Pattern.compile("^(?i)(오전|오후|AM|PM)$");
    private static final Pattern PURE_CLOCK = Pattern.compile("^\\d{1,2}\\s*:\\s*\\d{2}$");
    private static final Pattern PURE_ARRIVE_WORD = Pattern.compile("^(도착|도착\\s*예정)$");

    public static final class ParseResult {
        public final TbtSnapshot snapshot;
        public final String reason;
        public final ViewNodeHint primaryDistHint;
        public final ViewNodeHint nextDistHint;
        public final boolean turnTypeExplicit;

        public ParseResult(TbtSnapshot snapshot, String reason) {
            this(snapshot, reason, null, null, false);
        }

        public ParseResult(TbtSnapshot snapshot, String reason,
                           ViewNodeHint primaryDistHint, ViewNodeHint nextDistHint,
                           boolean turnTypeExplicit) {
            this.snapshot = snapshot;
            this.reason = reason == null ? "" : reason;
            this.primaryDistHint = primaryDistHint;
            this.nextDistHint = nextDistHint;
            this.turnTypeExplicit = turnTypeExplicit;
        }
    }

    private static final Set<Integer> VALID_TURN_CODES = new HashSet<>(Arrays.asList(
            6, 7, 12, 13, 14, 16, 17, 19,
            43, 44, 51, 52, 53, 54, 55,
            73, 74, 75, 76,
            101, 102, 104, 105, 111, 112, 114, 115, 117, 118, 123, 124,
            131, 132, 133, 134, 135, 136, 137, 138, 139, 140, 141, 142,
            153, 154, 201, 249
    ));

    private static final String[] NON_NAV_KEYWORDS = {
            "이벤트", "쿠폰", "할인", "혜택", "업데이트", "광고", "포인트", "결제",
            "보험", "주유", "주차권", "공지", "프로모션", "대리운전", "택시",
            "리뷰", "적립", "배달", "예약", "운전점수", "주행리포트", "추천"
    };

    private static final String[] UI_NOISE_LINES = {
            "안내 종료", "안내종료", "경로 재탐색", "경로재탐색", "재탐색", "경로 상세",
            "경로 옵션", "경로옵션", "검색", "주변", "음소거", "취소", "닫기", "공유",
            "즐겨찾기", "모의주행", "지도", "전체경로", "전체 경로", "메뉴", "설정",
            "티맵", "TMAP", "네이버지도", "네이버 지도", "길안내 중", "길 안내 중",
            "경로 안내 중", "경로안내 중", "내비게이션", "주행 중", "현재 위치", "내 위치",
            "내비게이션 - 안내 중", "내비게이션 안내 중", "안내 중", "안전운전", "안전운전 중",
            "안전운전 중입니다", "경로 안내 중입니다", "실행 중",
            "주유소", "LPG", "LPG충전소", "충전소", "전기차충전소", "전기차 충전소",
            "주차장", "휴게소", "음식점", "카페", "편의점", "세차장", "정비소",
            "병원", "약국", "마트", "은행", "화장실",
            "추천경로", "무료도로", "최소시간", "큰길우선", "고속도로우선", "교통정보",
            "경유지", "경로비교", "경로변경", "경로요약", "경로안내", "음성안내",
            "음성검색", "블랙박스", "CCTV", "신고", "제보", "마이페이지", "최근목적지",
            "집으로", "회사로", "더보기", "전체보기", "주변검색", "주변 시설", "주변시설"
    };

    public static TbtSnapshot parseNotification(NavApp app, List<String> rawTexts,
                                                List<ViewNodeHint> hints, long nowMs, Calendar nowCal) {
        return parseNotificationWithDiag(app, rawTexts, hints, nowMs, nowCal).snapshot;
    }

    public static ParseResult parseNotificationWithDiag(NavApp app, List<String> rawTexts,
                                                        List<ViewNodeHint> hints, long nowMs, Calendar nowCal) {
        List<String> rawLines = new ArrayList<>();
        if (rawTexts != null) {
            for (String s : rawTexts) {
                addSplitLines(rawLines, s);
            }
        }
        collectHintLines(hints, rawLines);
        List<String> merged = dedupeLines(mergeSplitTokens(rawLines));
        return parseCore(app, NavPriorityArbitrator.SLOT_NOTIFICATION, merged, hints, 0, 0, nowMs, nowCal);
    }

    public static TbtSnapshot parseAccessibility(NavApp app, List<ViewNodeHint> hints,
                                                 long nowMs, Calendar nowCal) {
        return parseAccessibilityWithDiag(app, hints, nowMs, nowCal).snapshot;
    }

    public static ParseResult parseAccessibilityWithDiag(NavApp app, List<ViewNodeHint> hints,
                                                         long nowMs, Calendar nowCal) {
        List<ViewNodeHint> tbtHints = new ArrayList<>();
        List<ViewNodeHint> etaHints = new ArrayList<>();
        if (hints != null) {
            for (ViewNodeHint h : hints) {
                if (h == null) {
                    continue;
                }
                boolean isCompactOverlay = isCompactOverlayHint(h);
                if (isCompactOverlay) {
                    tbtHints.add(h);
                    if (looksLikeEtaHint(h)) {
                        etaHints.add(h);
                    }
                } else if (h.windowWidthPx > h.windowHeightPx && h.windowHeightPx > 0) {
                    boolean inTbt = (h.leftPx <= (int) (h.windowWidthPx * 0.52f)
                            && h.topPx <= (int) (h.windowHeightPx * 0.72f))
                            || h.topPx <= (int) (h.windowHeightPx * 0.35f);
                    boolean inEta = h.topPx >= (int) (h.windowHeightPx * 0.68f);
                    if (inTbt) {
                        tbtHints.add(h);
                    }
                    if (inEta) {
                        etaHints.add(h);
                    }
                } else {
                    boolean inTbt = h.windowHeightPx <= 0 || h.topPx <= (int) (h.windowHeightPx * 0.45f);
                    boolean inEta = h.windowHeightPx > 0 && h.topPx >= (int) (h.windowHeightPx * 0.65f);
                    if (inTbt) {
                        tbtHints.add(h);
                    }
                    if (inEta) {
                        etaHints.add(h);
                    }
                }
            }
        }

        List<ViewNodeHint> fusedTbt = fuseSpatialSplitHints(tbtHints);
        sortHintsReadingOrder(fusedTbt);
        List<String> tbtRaw = new ArrayList<>();
        collectHintLines(fusedTbt, tbtRaw);
        List<String> tbtLines = dedupeLines(mergeSplitTokens(tbtRaw));

        List<ViewNodeHint> fusedEta = fuseSpatialSplitHints(etaHints);
        sortHintsReadingOrder(fusedEta);
        List<String> etaRaw = new ArrayList<>();
        collectHintLines(fusedEta, etaRaw);
        List<String> etaLines = dedupeLines(mergeSplitTokens(etaRaw));
        int[] eta = parseEtaZone(fusedEta, etaLines, nowCal);

        return parseCore(app, NavPriorityArbitrator.SLOT_ACCESSIBILITY, tbtLines, fusedTbt,
                eta[0], eta[1], nowMs, nowCal);
    }

    private static boolean isCompactOverlayHint(ViewNodeHint h) {
        return h.windowHeightPx > 0 && h.screenHeightPx > 0
                && h.windowHeightPx < (int) (h.screenHeightPx * 0.55f);
    }

    private static void sortHintsReadingOrder(List<ViewNodeHint> list) {
        list.sort((a, b) -> {
            int cmpY = Integer.compare(a.topPx, b.topPx);
            if (cmpY != 0) {
                return cmpY;
            }
            return Integer.compare(a.leftPx, b.leftPx);
        });
    }

    private static boolean hasHintCoords(List<ViewNodeHint> hints) {
        for (ViewNodeHint h : hints) {
            if (h != null && h.windowWidthPx > 0 && (h.leftPx > 0 || h.topPx > 0)) {
                return true;
            }
        }
        return false;
    }

    static List<ViewNodeHint> fuseSpatialSplitHints(List<ViewNodeHint> hints) {
        List<ViewNodeHint> out = new ArrayList<>();
        if (hints == null || hints.isEmpty()) {
            return out;
        }
        boolean hasCoords = hasHintCoords(hints);
        int n = hints.size();
        boolean[] used = new boolean[n];

        // Pass A: pair PURE_NUM + PURE_DIST_UNIT, PURE_SMALL_INT + PURE_DUR_UNIT, PURE_AMPM + PURE_CLOCK, clock + 도착.
        for (int i = 0; i < n; i++) {
            if (used[i]) {
                continue;
            }
            ViewNodeHint a = hints.get(i);
            if (a == null || a.isImage) {
                if (a != null) {
                    out.add(a);
                }
                used[i] = true;
                continue;
            }
            String ta = primaryHintText(a);
            if (ta.isEmpty()) {
                out.add(a);
                used[i] = true;
                continue;
            }

            int distJ = PURE_NUM.matcher(ta).matches()
                    ? findSpatialPartner(hints, used, i, hasCoords, PURE_DIST_UNIT)
                    : -1;
            int durJ = PURE_SMALL_INT.matcher(ta).matches()
                    ? findSpatialPartner(hints, used, i, hasCoords, PURE_DUR_UNIT)
                    : -1;
            int bestUnitJ = -1;
            if (distJ >= 0 && durJ >= 0) {
                int distScore = spatialScore(a, hints.get(distJ));
                int durScore = spatialScore(a, hints.get(durJ));
                bestUnitJ = durScore <= distScore ? durJ : distJ;
            } else if (durJ >= 0) {
                bestUnitJ = durJ;
            } else if (distJ >= 0) {
                bestUnitJ = distJ;
            }
            if (bestUnitJ >= 0) {
                ViewNodeHint b = hints.get(bestUnitJ);
                used[i] = true;
                used[bestUnitJ] = true;
                out.add(mergeTwoHints(a, b, ta + primaryHintText(b)));
                continue;
            }
            if (PURE_AMPM.matcher(ta).matches()) {
                int bestJ = findSpatialPartner(hints, used, i, hasCoords, PURE_CLOCK);
                if (bestJ >= 0) {
                    ViewNodeHint b = hints.get(bestJ);
                    used[i] = true;
                    used[bestJ] = true;
                    out.add(mergeTwoHints(a, b, ta + " " + primaryHintText(b)));
                    continue;
                }
            }
            used[i] = true;
            out.add(a);
        }

        // Pass B: merge fused "N시간" + "M분" and clock + "도착".
        List<ViewNodeHint> out2 = new ArrayList<>();
        boolean[] used2 = new boolean[out.size()];
        for (int i = 0; i < out.size(); i++) {
            if (used2[i]) {
                continue;
            }
            ViewNodeHint a = out.get(i);
            if (a == null || a.isImage) {
                if (a != null) {
                    out2.add(a);
                }
                used2[i] = true;
                continue;
            }
            String ta = primaryHintText(a);
            if (PURE_HOURS.matcher(ta).matches()) {
                int bestJ = findSpatialPartner(out, used2, i, hasCoords, PURE_MINS);
                if (bestJ >= 0) {
                    ViewNodeHint b = out.get(bestJ);
                    used2[i] = true;
                    used2[bestJ] = true;
                    out2.add(mergeTwoHints(a, b, ta + " " + primaryHintText(b)));
                    continue;
                }
            }
            if (PURE_CLOCK.matcher(ta).matches() || STANDALONE_CLOCK_CLEAN.matcher(ta).matches()) {
                int bestJ = findSpatialPartner(out, used2, i, hasCoords, PURE_ARRIVE_WORD);
                if (bestJ >= 0) {
                    ViewNodeHint b = out.get(bestJ);
                    used2[i] = true;
                    used2[bestJ] = true;
                    out2.add(mergeTwoHints(a, b, ta + " " + primaryHintText(b)));
                    continue;
                }
            }
            used2[i] = true;
            out2.add(a);
        }
        return out2;
    }

    private static int spatialScore(ViewNodeHint a, ViewNodeHint b) {
        int dx = b.leftPx - a.leftPx;
        int dy = Math.abs(b.topPx - a.topPx);
        return dy * 4 + Math.max(0, dx);
    }

    private static boolean hasInterveningNumber(List<ViewNodeHint> hints, boolean[] used, int i, int j) {
        ViewNodeHint a = hints.get(i);
        ViewNodeHint b = hints.get(j);
        int minX = Math.min(a.leftPx, b.leftPx);
        int maxX = Math.max(a.leftPx, b.leftPx);
        for (int k = 0; k < hints.size(); k++) {
            if (k == i || k == j || used[k]) {
                continue;
            }
            ViewNodeHint m = hints.get(k);
            if (m == null || m.isImage) {
                continue;
            }
            if (m.leftPx > minX && m.leftPx < maxX
                    && Math.abs(m.topPx - a.topPx) <= 45
                    && PURE_NUM.matcher(primaryHintText(m)).matches()) {
                return true;
            }
        }
        return false;
    }

    private static int findSpatialPartner(List<ViewNodeHint> hints, boolean[] used, int i,
                                          boolean hasCoords, Pattern targetPattern) {
        ViewNodeHint a = hints.get(i);
        if (!hasCoords) {
            if (i + 1 < hints.size() && !used[i + 1]) {
                ViewNodeHint b = hints.get(i + 1);
                if (b != null && !b.isImage && targetPattern.matcher(primaryHintText(b)).matches()) {
                    return i + 1;
                }
            }
            return -1;
        }
        boolean isUnit = (targetPattern == PURE_DIST_UNIT || targetPattern == PURE_DUR_UNIT);
        int bestJ = -1;
        int bestScore = Integer.MAX_VALUE;
        for (int j = 0; j < hints.size(); j++) {
            if (j == i || used[j]) {
                continue;
            }
            ViewNodeHint b = hints.get(j);
            if (b == null || b.isImage) {
                continue;
            }
            String tb = primaryHintText(b);
            if (!targetPattern.matcher(tb).matches()) {
                continue;
            }
            int dx = b.leftPx - a.leftPx;
            int dy = Math.abs(b.topPx - a.topPx);
            if (dx >= -10 && dx <= 320 && dy <= 75) {
                if (isUnit && hasInterveningNumber(hints, used, i, j)) {
                    continue;
                }
                int score = spatialScore(a, b);
                if (score < bestScore) {
                    bestScore = score;
                    bestJ = j;
                }
            }
        }
        return bestJ;
    }

    private static String primaryHintText(ViewNodeHint h) {
        if (h == null) {
            return "";
        }
        if (!h.text.isEmpty()) {
            return h.text.trim();
        }
        return h.contentDescription.trim();
    }

    private static ViewNodeHint mergeTwoHints(ViewNodeHint a, ViewNodeHint b, String combinedText) {
        int sLeft = Math.min(a.screenLeft, b.screenLeft);
        int sTop = Math.min(a.screenTop, b.screenTop);
        int sRight = Math.max(a.screenRight, b.screenRight);
        int sBottom = Math.max(a.screenBottom, b.screenBottom);
        return new ViewNodeHint(
                a.viewId, combinedText, "", false,
                a.leftPx, a.topPx, a.windowWidthPx, a.windowHeightPx, a.screenHeightPx,
                sLeft, sTop, sRight, sBottom
        );
    }

    private static boolean looksLikeEtaHint(ViewNodeHint h) {
        String combined = (h.text + " " + h.contentDescription).toLowerCase(Locale.ROOT);
        String idLow = h.viewId.toLowerCase(Locale.ROOT);
        return combined.contains("도착") || combined.contains("남음") || combined.contains("남은")
                || combined.contains("분") || combined.contains("시간")
                || idLow.contains("eta") || idLow.contains("remain") || idLow.contains("total")
                || idLow.contains("time") || idLow.contains("goal") || idLow.contains("arrive")
                || idLow.contains("arrival") || idLow.contains("dest");
    }

    private static boolean isUiWidgetId(String idLow) {
        return idLow.contains("btn") || idLow.contains("button") || idLow.contains("chip")
                || idLow.contains("poi") || idLow.contains("category") || idLow.contains("search")
                || idLow.contains("tab") || idLow.contains("menu") || idLow.contains("speed")
                || idLow.contains("camera") || idLow.contains("sdi");
    }

    private static void collectHintLines(List<ViewNodeHint> hints, List<String> out) {
        if (hints == null) {
            return;
        }
        for (ViewNodeHint h : hints) {
            if (h == null) {
                continue;
            }
            if (!h.text.isEmpty()) {
                addSplitLines(out, h.text);
            }
            if (!h.contentDescription.isEmpty() && !h.contentDescription.equals(h.text)) {
                addSplitLines(out, h.contentDescription);
            }
        }
    }

    static List<String> mergeSplitTokens(List<String> rawLines) {
        List<String> out = new ArrayList<>();
        if (rawLines == null || rawLines.isEmpty()) {
            return out;
        }
        int n = rawLines.size();
        int i = 0;
        while (i < n) {
            String a = rawLines.get(i).trim();
            String b = (i + 1 < n) ? rawLines.get(i + 1).trim() : "";
            String c = (i + 2 < n) ? rawLines.get(i + 2).trim() : "";
            String d = (i + 3 < n) ? rawLines.get(i + 3).trim() : "";

            if (PURE_NUM.matcher(a).matches() && PURE_DIST_UNIT.matcher(b).matches()) {
                out.add(a + b);
                i += 2;
                continue;
            }
            if (PURE_SMALL_INT.matcher(a).matches() && PURE_DUR_UNIT.matcher(b).matches()) {
                String first = a + b;
                if ("시간".equals(b)) {
                    if (PURE_SMALL_INT.matcher(c).matches() && "분".equals(d)) {
                        out.add(first + " " + c + d);
                        i += 4;
                        continue;
                    }
                    if (PURE_MINS.matcher(c).matches()) {
                        out.add(first + " " + c);
                        i += 3;
                        continue;
                    }
                }
                out.add(first);
                i += 2;
                continue;
            }
            if (PURE_HOURS.matcher(a).matches() && PURE_MINS.matcher(b).matches()) {
                out.add(a + " " + b);
                i += 2;
                continue;
            }
            if (PURE_AMPM.matcher(a).matches() && PURE_CLOCK.matcher(b).matches()) {
                if (PURE_ARRIVE_WORD.matcher(c).matches()) {
                    out.add(a + " " + b + " " + c);
                    i += 3;
                    continue;
                }
                out.add(a + " " + b);
                i += 2;
                continue;
            }
            if (PURE_CLOCK.matcher(a).matches() && PURE_ARRIVE_WORD.matcher(b).matches()) {
                out.add(a + " " + b);
                i += 2;
                continue;
            }
            if (STANDALONE_CLOCK_CLEAN.matcher(a).matches() && PURE_ARRIVE_WORD.matcher(b).matches()) {
                out.add(a + " " + b);
                i += 2;
                continue;
            }
            out.add(a);
            i++;
        }
        return out;
    }

    private static List<String> dedupeLines(List<String> lines) {
        List<String> unique = new ArrayList<>();
        for (String line : lines) {
            if (!line.isEmpty() && !unique.contains(line)) {
                unique.add(line);
            }
        }
        return unique;
    }

    private static int[] parseEtaZone(List<ViewNodeHint> etaHints, List<String> etaLines, Calendar nowCal) {
        int remDistM = 0;
        int remTimeS = 0;
        for (String line : etaLines) {
            if (isNoiseLine(line) || SPEED_LINE_PATTERN.matcher(line).find()) {
                continue;
            }
            if (remTimeS == 0) {
                int rt = parseRemainingTimeSeconds(line, nowCal);
                if (rt == 0) {
                    Matcher cm = CLOCK_ONLY_TIME.matcher(line);
                    if (cm.find()) {
                        rt = clockEtaToSeconds(cm.group(1), cm.group(2), cm.group(3), nowCal);
                    }
                }
                if (rt > 0) {
                    remTimeS = rt;
                }
            }
            if (remDistM == 0) {
                int rd = parseSummaryDistanceMeters(line);
                if (rd == 0) {
                    rd = parseFirstDistanceMeters(line);
                }
                if (rd > 0) {
                    remDistM = rd;
                }
            }
        }
        return new int[]{remDistM, remTimeS};
    }

    static TbtSnapshot parse(NavApp app, String captureMethod, List<String> rawTexts,
                             List<ViewNodeHint> hints, long nowMs, Calendar nowCal) {
        List<String> rawLines = new ArrayList<>();
        if (rawTexts != null) {
            for (String s : rawTexts) {
                addSplitLines(rawLines, s);
            }
        }
        collectHintLines(hints, rawLines);
        return parseCore(app, captureMethod, dedupeLines(mergeSplitTokens(rawLines)), hints,
                0, 0, nowMs, nowCal).snapshot;
    }

    private static ParseResult parseCore(NavApp app, String captureMethod, List<String> unique,
                                         List<ViewNodeHint> hints, int etaRemDistM, int etaRemTimeS,
                                         long nowMs, Calendar nowCal) {
        if (app == null) {
            return new ParseResult(null, "no_app");
        }

        boolean isA11y = NavPriorityArbitrator.SLOT_ACCESSIBILITY.equals(captureMethod);
        int turnType = -1;
        int turnDistM = 0;
        String roadName = "";
        String maneuverLabel = "";
        int nextTurnType = -1;
        int nextDistM = 0;
        int remDistM = 0;
        int remTimeS = 0;
        boolean hasStrongPrimary = false;
        boolean turnFromTextOrCode = false;
        boolean turnTypeExplicit = false;
        ViewNodeHint primaryDistHint = null;
        ViewNodeHint nextDistHint = null;

        // Pass 1: inspect explicit view-ID, image contentDescription, and ordered accessibility distances.
        if (hints != null) {
            for (ViewNodeHint h : hints) {
                if (h == null) {
                    continue;
                }
                String idLow = h.viewId.toLowerCase(Locale.ROOT);
                boolean isNext = idLow.contains("next") || idLow.contains("second") || idLow.contains("sub_tbt")
                        || idLow.contains("subtbt") || idLow.contains("after");
                boolean isRemain = idLow.contains("remain") || idLow.contains("total") || idLow.contains("goal")
                        || idLow.contains("eta") || idLow.contains("arrive") || idLow.contains("arrival")
                        || idLow.contains("dest");
                boolean isWidget = isUiWidgetId(idLow);
                boolean isRoadId = !isWidget && !isRemain && !isNext
                        && !idLow.contains("dist") && !idLow.contains("unit") && !idLow.contains("time")
                        && (idLow.contains("road") || idLow.contains("street") || idLow.contains("main_text")
                        || idLow.contains("tbt_text") || idLow.contains("point_name") || idLow.contains("direction")
                        || idLow.contains("turn_name") || idLow.contains("guide") || idLow.contains("tv_name")
                        || idLow.contains("tv_road") || idLow.contains("tv_sub") || idLow.contains("tv_desc")
                        || idLow.contains("first_tbt"));
                boolean isDistId = !isWidget && !isRemain && idLow.contains("dist");

                String hintText = primaryHintText(h);
                if (h.isImage || idLow.contains("icon") || idLow.contains("arrow") || idLow.contains("tbt")) {
                    int code = detectTurnFromResourceId(h.viewId);
                    if (code < 0 && !h.contentDescription.isEmpty()) {
                        code = detectTurnType(h.contentDescription);
                    }
                    if (code >= 0) {
                        if (isNext) {
                            if (nextTurnType < 0) {
                                nextTurnType = code;
                            }
                        } else if (turnType < 0) {
                            turnType = code;
                            turnFromTextOrCode = true;
                            turnTypeExplicit = true;
                        }
                    }
                }

                if (!hintText.isEmpty()) {
                    if (isNext) {
                        int nd = parseFirstDistanceMeters(hintText);
                        int nt = detectTurnType(hintText);
                        if (nd > 0 && nextDistM == 0) {
                            nextDistM = nd;
                            nextDistHint = h;
                        }
                        if (nt >= 0 && nextTurnType < 0) {
                            nextTurnType = nt;
                        }
                    } else if (isRemain) {
                        int rd = parseFirstDistanceMeters(hintText);
                        int rt = parseRemainingTimeSeconds(hintText, nowCal);
                        if (rd > 0 && remDistM == 0) {
                            remDistM = rd;
                        }
                        if (rt > 0 && remTimeS == 0) {
                            remTimeS = rt;
                        }
                    } else if (!isWidget) {
                        if (isA11y) {
                            if (!isNoiseLine(hintText) && !SPEED_LINE_PATTERN.matcher(hintText).find()
                                    && (isDistId || !isSummaryEtaLine(hintText))) {
                                int d = parseFirstDistanceMeters(hintText);
                                if (d > 0) {
                                    if (turnDistM == 0) {
                                        turnDistM = d;
                                        primaryDistHint = h;
                                        hasStrongPrimary = true;
                                    } else if (nextDistM == 0 && h != primaryDistHint) {
                                        boolean belowPrimary = primaryDistHint != null
                                                && h.topPx >= primaryDistHint.topPx + 30
                                                && (isCompactOverlayHint(h)
                                                || Math.abs(h.leftPx - primaryDistHint.leftPx) <= 180);
                                        if ((isDistId && (belowPrimary || d != turnDistM)) || belowPrimary) {
                                            nextDistM = d;
                                            nextDistHint = h;
                                        }
                                    }
                                }
                            }
                        } else if (isDistId) {
                            int d = parseFirstDistanceMeters(hintText);
                            if (d > 0 && turnDistM == 0) {
                                turnDistM = d;
                                primaryDistHint = h;
                                hasStrongPrimary = true;
                            }
                        }
                        if (isRoadId && !isNoiseLine(hintText) && !isSummaryEtaLine(hintText)
                                && !isNextTurnLine(hintText)) {
                            String candidate = cleanRoadCandidate(hintText);
                            if (!candidate.isEmpty() && roadName.isEmpty()) {
                                roadName = candidate;
                            }
                        }
                    }
                }
            }
        }

        // Pass 2: line-by-line semantic extraction across merged, zone-filtered text.
        List<String> roadCandidates = new ArrayList<>();
        for (String line : unique) {
            String low = line.toLowerCase(Locale.ROOT);
            if (isNoiseLine(line)) {
                continue;
            }

            if (isNextTurnLine(line)) {
                int nd = parseFirstDistanceMeters(line);
                int nt = detectTurnType(line);
                if (nd > 0 && nextDistM == 0) {
                    nextDistM = nd;
                }
                if (nt >= 0 && nextTurnType < 0) {
                    nextTurnType = nt;
                }
                continue;
            }

            if (isSummaryEtaLine(line)) {
                int rt = parseRemainingTimeSeconds(line, nowCal);
                if (rt > 0 && remTimeS == 0) {
                    remTimeS = rt;
                }
                int rd = parseSummaryDistanceMeters(line);
                if (rd > 0 && remDistM == 0) {
                    remDistM = rd;
                }
                if (!low.startsWith("도착") && !low.startsWith("남은")) {
                    int leadTurn = detectTurnType(line);
                    if (leadTurn >= 0 && turnType < 0) {
                        turnType = leadTurn;
                        turnFromTextOrCode = true;
                        turnTypeExplicit = true;
                        String beforeSep = splitBeforeSeparator(line);
                        int leadDist = parseFirstDistanceMeters(beforeSep);
                        if (leadDist > 0 && turnDistM == 0) {
                            turnDistM = leadDist;
                            hasStrongPrimary = true;
                        }
                    }
                }
                continue;
            }

            int detectedTurn = detectTurnType(line);
            int detectedDist = parseFirstDistanceMeters(line);
            if (detectedDist > 0 && turnDistM == 0) {
                turnDistM = detectedDist;
                hasStrongPrimary = true;
            }
            if (detectedTurn >= 0 && turnType < 0) {
                turnType = detectedTurn;
                turnFromTextOrCode = true;
                turnTypeExplicit = true;
                if (detectedDist > 0) {
                    hasStrongPrimary = true;
                }
            }
            if (detectedTurn >= 0 && maneuverLabel.isEmpty()) {
                maneuverLabel = TbtSnapshot.turnLabelKo(detectedTurn);
            }

            if (!isA11y) {
                String cleaned = cleanRoadCandidate(line);
                if (!cleaned.isEmpty() && !isPureManeuverText(cleaned)) {
                    roadCandidates.add(cleaned);
                }
            }
        }

        // For accessibility, rank road-name candidates spatially anchored to primaryDistHint (Tiers 2 & 3).
        if (isA11y && roadName.isEmpty() && hints != null) {
            String tier2 = "";
            String tier3 = "";
            for (ViewNodeHint h : hints) {
                if (h == null || h.isImage || h == primaryDistHint || h == nextDistHint) {
                    continue;
                }
                String idLow = h.viewId.toLowerCase(Locale.ROOT);
                if (isUiWidgetId(idLow) || idLow.contains("remain") || idLow.contains("eta")
                        || idLow.contains("total") || idLow.contains("arrive") || idLow.contains("arrival")
                        || idLow.contains("dest") || idLow.contains("unit")) {
                    continue;
                }
                String ht = primaryHintText(h);
                if (ht.isEmpty() || isNoiseLine(ht) || isSummaryEtaLine(ht) || isNextTurnLine(ht)
                        || SPEED_LINE_PATTERN.matcher(ht).find()) {
                    continue;
                }
                String cleaned = cleanRoadCandidate(ht);
                if (cleaned.isEmpty() || isPureManeuverText(cleaned)) {
                    continue;
                }
                if (primaryDistHint != null) {
                    boolean onNextRow = nextDistHint != null
                            && Math.abs(h.topPx - nextDistHint.topPx) < 28
                            && h.topPx > primaryDistHint.topPx + 60;
                    boolean nearPrimary = !onNextRow
                            && h.topPx >= primaryDistHint.topPx - 40
                            && h.topPx <= primaryDistHint.topPx + 220
                            && Math.abs(h.leftPx - primaryDistHint.leftPx) <= 240;
                    if (nearPrimary && tier2.isEmpty()) {
                        tier2 = cleaned;
                    }
                }
                boolean inTopZone = isCompactOverlayHint(h) || h.windowHeightPx <= 0
                        || h.topPx <= (int) (h.windowHeightPx * 0.30f);
                if (inTopZone && tier3.isEmpty()) {
                    tier3 = cleaned;
                }
            }
            roadName = !tier2.isEmpty() ? tier2 : tier3;
        }

        if (remDistM == 0 && etaRemDistM > 0) {
            remDistM = etaRemDistM;
        }
        if (remTimeS == 0 && etaRemTimeS > 0) {
            remTimeS = etaRemTimeS;
        }

        if (!isA11y && roadName.isEmpty() && !roadCandidates.isEmpty()) {
            roadName = roadCandidates.get(0);
        }

        if (maneuverLabel.isEmpty() && turnType >= 0) {
            maneuverLabel = TbtSnapshot.turnLabelKo(turnType);
        }

        // Filter out non-navigation promotional notifications ONLY (never accessibility screen captures).
        if (NavPriorityArbitrator.SLOT_NOTIFICATION.equals(captureMethod)) {
            String joined = joinLines(unique);
            if (containsNonNavKeyword(joined) && !(turnType >= 0 && turnDistM > 0)) {
                return new ParseResult(null, "filtered:non_nav_keyword");
            }
            // Reject generic service notifications (e.g., "네이버지도 | 내비게이션 - 안내 중").
            if (turnDistM == 0 && !turnFromTextOrCode && remDistM == 0 && remTimeS == 0) {
                return new ParseResult(null, "notif_no_real_guidance");
            }
        }

        if (!hasStrongPrimary && turnType < 0 && remDistM == 0 && remTimeS == 0) {
            return new ParseResult(null, "no_signal(lines=" + unique.size() + ")");
        }
        if (turnType < 0 && turnDistM == 0 && roadName.isEmpty()) {
            return new ParseResult(null, "eta_only_no_turn_or_road");
        }

        // Allow unlabeled turn arrows when distance or road+ETA provides a strong TBT signal.
        if (turnType < 0 && (turnDistM > 0
                || (isA11y && !roadName.isEmpty() && (remDistM > 0 || remTimeS > 0)))) {
            turnType = 51;
            maneuverLabel = "";
            turnTypeExplicit = false;
        }

        if (roadName.equals(maneuverLabel)) {
            roadName = "";
        }

        String summary = buildSummary(app, turnType, turnDistM, roadName, maneuverLabel, remDistM, remTimeS);
        TbtSnapshot snap = new TbtSnapshot(
                app,
                captureMethod,
                turnType,
                turnDistM,
                limitChars(roadName, 64),
                limitChars(maneuverLabel, 48),
                nextTurnType,
                nextDistM,
                remDistM,
                remTimeS,
                nowMs,
                summary
        );
        return new ParseResult(snap, "ok", primaryDistHint, nextDistHint, turnTypeExplicit);
    }

    public static int detectTurnFromResourceId(String viewId) {
        if (viewId == null || viewId.isEmpty()) {
            return -1;
        }
        String local = viewId;
        int slash = local.lastIndexOf('/');
        if (slash >= 0 && slash + 1 < local.length()) {
            local = local.substring(slash + 1);
        }
        String low = local.toLowerCase(Locale.ROOT);
        if (low.equals("left_icon") || low.equals("right_icon") || low.contains("icon_group")
                || low.startsWith("action_") || low.startsWith("notification_") || low.contains("status_bar")) {
            return -1;
        }
        Matcher m = RESOURCE_TURN_CODE.matcher(local);
        if (m.find()) {
            try {
                int code = Integer.parseInt(m.group(1));
                if (VALID_TURN_CODES.contains(code)) {
                    return code;
                }
            } catch (NumberFormatException ignored) {
                // Fall through to strict keyword check.
            }
        }
        boolean hasNavPrefix = low.contains("tbt") || low.contains("turn") || low.contains("maneuver")
                || low.contains("arrow") || low.contains("direction") || low.contains("guide")
                || low.contains("guidance") || low.contains("navi");
        if (!hasNavPrefix) {
            return -1;
        }
        if (low.contains("goal") || low.contains("dest") || low.contains("arrive")) {
            return 201;
        }
        return detectTurnType(local.replace('_', ' ').replace('-', ' '));
    }

    public static int detectTurnType(String text) {
        if (text == null || text.isEmpty()) {
            return -1;
        }
        String low = text.toLowerCase(Locale.ROOT);
        if (low.contains("유턴") || low.contains("u-turn") || low.contains("uturn")) {
            return 14;
        }
        if (low.contains("요금소") || low.contains("하이패스") || low.contains("톨게이트")
                || low.contains("tollgate") || matchesWord(low, "tg")) {
            return 153;
        }
        if (low.contains("회전교차로") || low.contains("로터리") || low.contains("roundabout") || low.contains("rotary")) {
            return 131;
        }
        if (low.contains("목적지") || low.contains("arrive") || low.contains("destination")
                || (low.contains("도착") && !CLOCK_ETA_PREFIX.matcher(text).find() && !CLOCK_ETA_SUFFIX.matcher(text).find())) {
            return 201;
        }
        if (low.contains("급좌회전") || low.contains("크게 좌회전") || low.contains("sharp left")) {
            return 16;
        }
        if (low.contains("급우회전") || low.contains("크게 우회전") || low.contains("sharp right")) {
            return 19;
        }
        if (low.contains("좌회전") || low.contains("turn left")) {
            return 12;
        }
        if (low.contains("우회전") || low.contains("turn right")) {
            return 13;
        }
        if (low.contains("왼쪽 출구") || low.contains("좌측 출구") || low.contains("왼쪽 진출")
                || low.contains("좌측 진출") || low.contains("왼쪽 옆길") || low.contains("좌측 옆길")
                || low.contains("왼쪽 고속도로") || low.contains("좌측 고속도로")
                || low.contains("slight left") || low.contains("ramp left") || low.contains("off ramp left")) {
            return 102;
        }
        if (low.contains("오른쪽 출구") || low.contains("우측 출구") || low.contains("오른쪽 진출")
                || low.contains("우측 진출") || low.contains("오른쪽 옆길") || low.contains("우측 옆길")
                || low.contains("오른쪽 고속도로") || low.contains("우측 고속도로")
                || low.contains("slight right") || low.contains("ramp right") || low.contains("off ramp right")) {
            return 101;
        }
        if (low.contains("왼쪽 방향") || low.contains("좌측 방향")
                || low.contains("왼쪽 차로") || low.contains("좌측 차로")
                || low.contains("왼쪽 도로") || low.contains("좌측 도로")
                || low.contains("왼쪽") || low.contains("좌측") || matchesWord(low, "left")) {
            return 7;
        }
        if (low.contains("오른쪽 방향") || low.contains("우측 방향")
                || low.contains("오른쪽 차로") || low.contains("우측 차로")
                || low.contains("오른쪽 도로") || low.contains("우측 도로")
                || low.contains("오른쪽") || low.contains("우측") || matchesWord(low, "right")) {
            return 6;
        }
        if (!text.contains("오전") && !text.contains("오후") && !text.contains("도착")) {
            Matcher cm = CLOCK_DIR_PATTERN.matcher(text);
            if (cm.find()) {
                int hr = parseSafeInt(cm.group(1));
                if (hr == 10 || hr == 11) {
                    return 7;
                }
                if (hr == 1 || hr == 2) {
                    return 6;
                }
                if (hr == 8 || hr == 9) {
                    return 12;
                }
                if (hr == 3 || hr == 4) {
                    return 13;
                }
                if (hr == 12) {
                    return 51;
                }
            }
        }
        if (low.contains("출구") || low.contains("진출") || low.contains("옆길")
                || low.contains("분기점") || matchesWord(low, "ic") || matchesWord(low, "jc")) {
            return 101;
        }
        if (low.contains("직진") || low.contains("straight")
                || low.contains("고속도로 진입") || low.contains("고가도로 진입")
                || low.contains("지하차도 진입") || low.contains("터널 진입")) {
            return 51;
        }
        return -1;
    }

    public static int parseFirstDistanceMeters(String text) {
        if (text == null || text.isEmpty()) {
            return 0;
        }
        Matcher m = DIST_PATTERN.matcher(text);
        if (!m.find()) {
            return 0;
        }
        return matchToMeters(m.group(1), m.group(2));
    }

    static int parseSummaryDistanceMeters(String text) {
        if (text == null || text.isEmpty()) {
            return 0;
        }
        // Prefer the last distance in summary strings like "350m 우회전 · 12.4km 남음" when multiple exist.
        Matcher m = DIST_PATTERN.matcher(text);
        int last = 0;
        int count = 0;
        while (m.find()) {
            int val = matchToMeters(m.group(1), m.group(2));
            if (val > 0) {
                last = val;
                count++;
            }
        }
        if (count >= 2) {
            return last;
        }
        String low = text.toLowerCase(Locale.ROOT);
        if (low.contains("남음") || low.contains("남은") || low.contains("도착") || low.contains("총")
                || low.contains("예정") || low.contains("·") || low.contains("|") || low.contains("분")) {
            return last;
        }
        return 0;
    }

    private static int matchToMeters(String numStr, String unitRaw) {
        if (numStr == null || unitRaw == null) {
            return 0;
        }
        try {
            String normalized = numStr.replace(",", "");
            double val = Double.parseDouble(normalized);
            if (!Double.isFinite(val) || val <= 0.0) {
                return 0;
            }
            String u = unitRaw.toLowerCase(Locale.ROOT);
            if (u.startsWith("km") || u.startsWith("킬로")) {
                return (int) Math.round(val * 1000.0);
            }
            return (int) Math.round(val);
        } catch (NumberFormatException e) {
            return 0;
        }
    }

    public static int parseRemainingTimeSeconds(String text, Calendar nowCal) {
        if (text == null || text.isEmpty()) {
            return 0;
        }
        Matcher km = CLOCK_KO_PATTERN.matcher(text);
        if (km.find()) {
            int kSec = clockEtaToSeconds(km.group(1), km.group(2), km.group(3), nowCal);
            if (kSec > 0) {
                return kSec;
            }
        }
        Matcher dm = DURATION_PATTERN.matcher(text);
        while (dm.find()) {
            String hStr = dm.group(1);
            String mStr = dm.group(2) != null ? dm.group(2) : dm.group(3);
            if (hStr == null && mStr == null) {
                continue;
            }
            int hours = hStr != null ? parseSafeInt(hStr) : 0;
            int mins = mStr != null ? parseSafeInt(mStr) : 0;
            int totalSec = hours * 3600 + mins * 60;
            if (totalSec > 0 && totalSec <= 24 * 3600) {
                return totalSec;
            }
        }
        Matcher pm = CLOCK_ETA_PREFIX.matcher(text);
        if (pm.find()) {
            return clockEtaToSeconds(pm.group(1), pm.group(2), pm.group(3), nowCal);
        }
        Matcher sm = CLOCK_ETA_SUFFIX.matcher(text);
        if (sm.find()) {
            return clockEtaToSeconds(sm.group(1), sm.group(2), sm.group(3), nowCal);
        }
        if (text.contains("도착")) {
            Matcher cm = CLOCK_ONLY_TIME.matcher(text);
            if (cm.find()) {
                return clockEtaToSeconds(cm.group(1), cm.group(2), cm.group(3), nowCal);
            }
        }
        return 0;
    }

    private static int clockEtaToSeconds(String ampm, String hourStr, String minStr, Calendar nowCal) {
        int hour = parseSafeInt(hourStr);
        int min = parseSafeInt(minStr);
        if (hour < 0 || hour > 23 || min < 0 || min > 59) {
            return 0;
        }
        if (ampm != null) {
            String ap = ampm.trim().toUpperCase(Locale.ROOT);
            if ((ap.equals("오후") || ap.equals("PM")) && hour < 12) {
                hour += 12;
            } else if ((ap.equals("오전") || ap.equals("AM")) && hour == 12) {
                hour = 0;
            }
        }
        Calendar base = nowCal != null ? (Calendar) nowCal.clone() : Calendar.getInstance();
        Calendar target = (Calendar) base.clone();
        target.set(Calendar.HOUR_OF_DAY, hour);
        target.set(Calendar.MINUTE, min);
        target.set(Calendar.SECOND, 0);
        target.set(Calendar.MILLISECOND, 0);
        long diffMs = target.getTimeInMillis() - base.getTimeInMillis();
        if (diffMs < -5 * 60_000L) {
            target.add(Calendar.DAY_OF_MONTH, 1);
            diffMs = target.getTimeInMillis() - base.getTimeInMillis();
        }
        if (diffMs <= 0L) {
            return 60;
        }
        long sec = diffMs / 1000L;
        return sec <= 24 * 3600L ? (int) sec : 0;
    }

    private static boolean isNextTurnLine(String line) {
        String trimmed = line.trim();
        return trimmed.startsWith("다음") || trimmed.startsWith("이후")
                || trimmed.startsWith("그 다음") || trimmed.toLowerCase(Locale.ROOT).startsWith("next");
    }

    private static boolean isSummaryEtaLine(String line) {
        String low = line.toLowerCase(Locale.ROOT);
        return low.contains("남은 거리") || low.contains("남은거리") || low.contains("총 거리")
                || low.contains("총거리") || low.contains("남음") || low.contains("소요")
                || (low.contains("도착") && (CLOCK_ETA_PREFIX.matcher(line).find()
                || CLOCK_ETA_SUFFIX.matcher(line).find() || DURATION_PATTERN.matcher(line).find()
                || CLOCK_ONLY_TIME.matcher(line).find() || CLOCK_KO_PATTERN.matcher(line).find()))
                || DURATION_PATTERN.matcher(line).find()
                || CLOCK_KO_PATTERN.matcher(line).find();
    }

    private static boolean isNoiseLine(String line) {
        String trimmed = line.trim();
        if (trimmed.isEmpty()) {
            return true;
        }
        for (String noise : UI_NOISE_LINES) {
            if (trimmed.equalsIgnoreCase(noise)) {
                return true;
            }
        }
        return false;
    }

    private static boolean containsNonNavKeyword(String text) {
        for (String kw : NON_NAV_KEYWORDS) {
            if (text.contains(kw)) {
                return true;
            }
        }
        return false;
    }

    private static String cleanRoadCandidate(String line) {
        String s = DIST_PATTERN.matcher(line).replaceAll(" ");
        s = STANDALONE_CLOCK_CLEAN.matcher(s).replaceAll(" ");
        s = s.replaceAll("(?i)\\b(turn|left|right|straight|uturn|u-turn)\\b", " ");
        s = s.replaceAll("(급좌회전|급우회전|크게 좌회전|크게 우회전|좌회전|우회전|직진|유턴|회전교차로|로터리|요금소|하이패스|톨게이트|목적지 도착|목적지|도착|남음|남은 거리|방면|후|앞)", " ");
        s = s.replaceAll("[·|•/]+", " ").replaceAll("\\s+", " ").trim();
        if (s.length() < 2 || s.matches("^[\\d\\s:.,()%\\-]+$")) {
            return "";
        }
        for (String noise : UI_NOISE_LINES) {
            if (s.equalsIgnoreCase(noise)) {
                return "";
            }
        }
        return s;
    }

    private static boolean isPureManeuverText(String s) {
        String trimmed = s.trim();
        return trimmed.equals("왼쪽") || trimmed.equals("오른쪽") || trimmed.equals("좌측")
                || trimmed.equals("우측") || trimmed.equals("방향") || trimmed.equals("진출")
                || trimmed.equals("출구") || trimmed.equals("안내");
    }

    private static String splitBeforeSeparator(String s) {
        int idx = s.indexOf('·');
        if (idx < 0) {
            idx = s.indexOf('|');
        }
        return idx > 0 ? s.substring(0, idx) : s;
    }

    private static void addSplitLines(List<String> out, String raw) {
        if (raw == null || raw.trim().isEmpty()) {
            return;
        }
        String[] parts = raw.split("\\r?\\n");
        for (String part : parts) {
            String t = part.replaceAll("\\s+", " ").trim();
            if (!t.isEmpty()) {
                out.add(t);
            }
        }
    }

    private static String joinLines(List<String> lines) {
        StringBuilder sb = new StringBuilder();
        for (String l : lines) {
            if (sb.length() > 0) {
                sb.append(' ');
            }
            sb.append(l);
        }
        return sb.toString();
    }

    private static boolean matchesWord(String lowerText, String word) {
        Pattern p = Pattern.compile("(?<![a-z])" + Pattern.quote(word) + "(?![a-z])");
        return p.matcher(lowerText).find();
    }

    private static int parseSafeInt(String s) {
        try {
            return Integer.parseInt(s);
        } catch (NumberFormatException e) {
            return -1;
        }
    }

    private static String limitChars(String s, int max) {
        if (s == null) {
            return "";
        }
        return s.length() <= max ? s : s.substring(0, max);
    }

    private static String buildSummary(NavApp app, int turnType, int turnDistM, String roadName,
                                       String maneuverLabel, int remDistM, int remTimeS) {
        StringBuilder sb = new StringBuilder();
        sb.append('[').append(app.displayName).append("] ");
        if (turnDistM > 0) {
            sb.append(formatDist(turnDistM)).append(' ');
        }
        if (!maneuverLabel.isEmpty()) {
            sb.append(maneuverLabel);
        } else if (turnType >= 0) {
            sb.append(TbtSnapshot.turnLabelKo(turnType));
        }
        if (!roadName.isEmpty()) {
            sb.append(" · ").append(roadName);
        }
        if (remDistM > 0 || remTimeS > 0) {
            sb.append(" (");
            if (remTimeS > 0) {
                sb.append(Math.max(1, Math.round(remTimeS / 60f))).append("분");
            }
            if (remDistM > 0 && remTimeS > 0) {
                sb.append(", ");
            }
            if (remDistM > 0) {
                sb.append(formatDist(remDistM));
            }
            sb.append(')');
        }
        return sb.toString();
    }

    public static String formatDist(int meters) {
        if (meters >= 10_000) {
            return Math.round(meters / 1000.0) + "km";
        }
        if (meters >= 1000) {
            return String.format(Locale.US, "%.1fkm", meters / 1000.0);
        }
        return meters + "m";
    }

    // --- Dependency-free JSON builders ----------------------------------------------------------------------------

    public static String buildTbtHttpPayload(TbtSnapshot tbt, long nowMs) {
        StringBuilder sb = new StringBuilder(384);
        sb.append("{\"tbtOnly\":true,\"tbtActive\":true,\"source\":");
        appendJsonString(sb, tbt.sourceApp.wireName);
        sb.append(",\"timestamp_ms\":").append(nowMs);
        sb.append(",\"rgdata\":");
        sb.append(buildUdpRgdataPayload(tbt));
        sb.append('}');
        return sb.toString();
    }

    public static String buildUdpRgdataPayload(TbtSnapshot tbt) {
        StringBuilder sb = new StringBuilder(256);
        sb.append("{\"tbtOnly\":true,\"tbtActive\":true,\"source\":");
        appendJsonString(sb, tbt.sourceApp.wireName);
        sb.append(",\"nTBTTurnType\":").append(tbt.turnType);
        sb.append(",\"nTBTDist\":").append(tbt.turnDistanceM);
        sb.append(",\"szTBTMainText\":");
        appendJsonString(sb, tbt.roadName);
        sb.append(",\"szNearDirName\":");
        appendJsonString(sb, tbt.maneuverLabel);
        sb.append(",\"szFarDirName\":\"\"");
        sb.append(",\"nTBTTurnTypeNext\":").append(tbt.nextTurnType);
        sb.append(",\"nTBTDistNext\":").append(tbt.nextTurnDistanceM);
        sb.append(",\"szTBTMainTextNext\":\"\"");
        sb.append(",\"nGoPosDist\":").append(tbt.remainingDistanceM);
        sb.append(",\"nGoPosTime\":").append(tbt.remainingTimeS);
        sb.append('}');
        return sb.toString();
    }

    public static String buildTbtClearHttpPayload(long nowMs) {
        return "{\"tbtOnly\":true,\"tbtActive\":false,\"timestamp_ms\":" + nowMs
                + ",\"rgdata\":{\"tbtOnly\":true,\"tbtActive\":false}}";
    }

    public static String buildTbtClearUdpPayload() {
        return "{\"tbtOnly\":true,\"tbtActive\":false}";
    }

    public static String buildMediaPayload(MediaSnapshot media, boolean includeArt) {
        StringBuilder sb = new StringBuilder(includeArt ? media.artBase64.length() + 320 : 320);
        sb.append("{\"title\":");
        appendJsonString(sb, limitChars(media.title, 160));
        sb.append(",\"artist\":");
        appendJsonString(sb, limitChars(media.artist, 160));
        sb.append(",\"package\":");
        appendJsonString(sb, limitChars(media.packageName, 120));
        sb.append(",\"isPlaying\":").append(media.isPlaying);
        sb.append(",\"durationMs\":").append(media.durationMs);
        sb.append(",\"positionMs\":").append(media.positionMs);
        sb.append(",\"artBase64\":");
        appendJsonString(sb, includeArt ? media.artBase64 : "");
        sb.append(",\"artMime\":");
        appendJsonString(sb, includeArt ? media.artMime : "");
        sb.append(",\"artHash\":");
        appendJsonString(sb, includeArt ? media.artHash : "");
        sb.append(",\"artSource\":");
        appendJsonString(sb, includeArt ? media.artSource : "");
        sb.append(",\"updatedAtMs\":").append(media.updatedAtMs);
        sb.append('}');
        return sb.toString();
    }

    public static String buildMediaClearPayload(long nowMs) {
        return "{\"title\":\"\",\"artist\":\"\",\"package\":\"\",\"isPlaying\":false,\"artBase64\":\"\",\"updatedAtMs\":"
                + nowMs + '}';
    }

    public static void appendJsonString(StringBuilder sb, String value) {
        if (value == null) {
            sb.append("\"\"");
            return;
        }
        sb.append('"');
        for (int i = 0; i < value.length(); i++) {
            char c = value.charAt(i);
            switch (c) {
                case '"':
                    sb.append("\\\"");
                    break;
                case '\\':
                    sb.append("\\\\");
                    break;
                case '\b':
                    sb.append("\\b");
                    break;
                case '\f':
                    sb.append("\\f");
                    break;
                case '\n':
                    sb.append("\\n");
                    break;
                case '\r':
                    sb.append("\\r");
                    break;
                case '\t':
                    sb.append("\\t");
                    break;
                default:
                    if (c < 0x20) {
                        sb.append(String.format(Locale.US, "\\u%04x", (int) c));
                    } else {
                        sb.append(c);
                    }
                    break;
            }
        }
        sb.append('"');
    }
}
