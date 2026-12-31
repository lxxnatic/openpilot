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
            "(\\d{1,3}(?:,\\d{3})+|\\d+(?:\\.\\d+)?)\\s*(km|킬로미터|킬로|m|미터)(?![a-zA-Z])",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern DURATION_PATTERN = Pattern.compile(
            "(?:(\\d{1,2})\\s*시간)?\\s*(?:(\\d{1,2})\\s*분)");
    private static final Pattern CLOCK_ETA_PREFIX = Pattern.compile(
            "도착\\s*(?:예정)?\\s*(오전|오후|AM|PM)?\\s*(\\d{1,2})\\s*:\\s*(\\d{2})",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern CLOCK_ETA_SUFFIX = Pattern.compile(
            "(오전|오후|AM|PM)?\\s*(\\d{1,2})\\s*:\\s*(\\d{2})\\s*도착",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern CLOCK_ONLY_TIME = Pattern.compile(
            "(오전|오후|AM|PM)?\\s*(\\d{1,2})\\s*:\\s*(\\d{2})",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern RESOURCE_TURN_CODE = Pattern.compile(
            "(?i)(?:tbt|turn|maneuver|arrow|direction|icon)(?:[_\\-][a-z]+)*[_\\-]?(\\d{1,3})(?!\\d)");
    private static final Pattern STANDALONE_CLOCK_CLEAN = Pattern.compile(
            "(?i)(?:오전|오후|AM|PM)?\\s*\\d{1,2}\\s*:\\s*\\d{2}");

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
            "경로 안내 중", "경로안내 중", "내비게이션", "주행 중", "현재 위치", "내 위치"
    };

    public static TbtSnapshot parseNotification(NavApp app, List<String> rawTexts,
                                                List<ViewNodeHint> hints, long nowMs, Calendar nowCal) {
        return parse(app, NavPriorityArbitrator.SLOT_NOTIFICATION, rawTexts, hints, nowMs, nowCal);
    }

    public static TbtSnapshot parseAccessibility(NavApp app, List<ViewNodeHint> hints,
                                                 long nowMs, Calendar nowCal) {
        List<String> texts = new ArrayList<>();
        if (hints != null) {
            for (ViewNodeHint h : hints) {
                if (h == null) {
                    continue;
                }
                if (h.screenHeightPx > 0 && h.topPx > (int) (h.screenHeightPx * 0.42f)) {
                    // Bottom strip may contain ETA/remaining summary, keep only summary lines.
                    String low = h.text.toLowerCase(Locale.ROOT);
                    String idLow = h.viewId.toLowerCase(Locale.ROOT);
                    boolean isEta = low.contains("도착") || low.contains("남음") || low.contains("분")
                            || low.contains("시간") || idLow.contains("eta") || idLow.contains("remain")
                            || idLow.contains("total") || idLow.contains("time") || idLow.contains("goal");
                    if (!isEta) {
                        continue;
                    }
                }
                if (!h.text.isEmpty()) {
                    texts.add(h.text);
                }
            }
        }
        return parse(app, NavPriorityArbitrator.SLOT_ACCESSIBILITY, texts, hints, nowMs, nowCal);
    }

    static TbtSnapshot parse(NavApp app, String captureMethod, List<String> rawTexts,
                             List<ViewNodeHint> hints, long nowMs, Calendar nowCal) {
        if (app == null) {
            return null;
        }
        List<String> lines = new ArrayList<>();
        if (rawTexts != null) {
            for (String s : rawTexts) {
                addSplitLines(lines, s);
            }
        }
        if (hints != null) {
            for (ViewNodeHint h : hints) {
                if (h == null) {
                    continue;
                }
                if (!h.text.isEmpty()) {
                    addSplitLines(lines, h.text);
                }
            }
        }

        // Deduplicate preserving order.
        List<String> unique = new ArrayList<>();
        for (String line : lines) {
            if (!line.isEmpty() && !unique.contains(line)) {
                unique.add(line);
            }
        }

        int turnType = -1;
        int turnDistM = 0;
        String roadName = "";
        String maneuverLabel = "";
        int nextTurnType = -1;
        int nextDistM = 0;
        int remDistM = 0;
        int remTimeS = 0;
        boolean hasStrongPrimary = false;

        // Pass 1: inspect explicit view-ID and image contentDescription hints.
        if (hints != null) {
            for (ViewNodeHint h : hints) {
                if (h == null) {
                    continue;
                }
                String idLow = h.viewId.toLowerCase(Locale.ROOT);
                boolean isNext = idLow.contains("next") || idLow.contains("second") || idLow.contains("sub_tbt")
                        || idLow.contains("subtbt") || idLow.contains("after");
                boolean isRemain = idLow.contains("remain") || idLow.contains("total") || idLow.contains("goal")
                        || idLow.contains("eta") || idLow.contains("arrive");
                boolean isRoadId = idLow.contains("road") || idLow.contains("street") || idLow.contains("main_text")
                        || idLow.contains("tbt_text") || idLow.contains("point_name") || idLow.contains("direction_text");
                boolean isDistId = idLow.contains("dist");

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
                        }
                    }
                }

                if (!h.text.isEmpty()) {
                    if (isNext) {
                        int nd = parseFirstDistanceMeters(h.text);
                        int nt = detectTurnType(h.text);
                        if (nd > 0 && nextDistM == 0) {
                            nextDistM = nd;
                        }
                        if (nt >= 0 && nextTurnType < 0) {
                            nextTurnType = nt;
                        }
                    } else if (isRemain) {
                        int rd = parseFirstDistanceMeters(h.text);
                        int rt = parseRemainingTimeSeconds(h.text, nowCal);
                        if (rd > 0 && remDistM == 0) {
                            remDistM = rd;
                        }
                        if (rt > 0 && remTimeS == 0) {
                            remTimeS = rt;
                        }
                    } else {
                        if (isDistId) {
                            int d = parseFirstDistanceMeters(h.text);
                            if (d > 0 && turnDistM == 0) {
                                turnDistM = d;
                                hasStrongPrimary = true;
                            }
                        }
                        if (isRoadId) {
                            String candidate = cleanRoadCandidate(h.text);
                            if (!candidate.isEmpty() && roadName.isEmpty()) {
                                roadName = candidate;
                            }
                        }
                    }
                }
            }
        }

        // Pass 2: line-by-line semantic extraction across all collected text.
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
                // Check if the summary line ALSO carries a leading turn distance + turn keyword (e.g., "350m 우회전 · 12.4km 남음")
                if (!low.startsWith("도착") && !low.startsWith("남은")) {
                    int leadTurn = detectTurnType(line);
                    if (leadTurn >= 0 && turnType < 0) {
                        turnType = leadTurn;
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
                if (detectedDist > 0) {
                    hasStrongPrimary = true;
                }
            }
            if (detectedTurn >= 0 && maneuverLabel.isEmpty()) {
                maneuverLabel = TbtSnapshot.turnLabelKo(detectedTurn);
            }

            String cleaned = cleanRoadCandidate(line);
            if (!cleaned.isEmpty() && !isPureManeuverText(cleaned)) {
                roadCandidates.add(cleaned);
            }
        }

        if (roadName.isEmpty() && !roadCandidates.isEmpty()) {
            roadName = roadCandidates.get(0);
        }

        if (maneuverLabel.isEmpty() && turnType >= 0) {
            maneuverLabel = TbtSnapshot.turnLabelKo(turnType);
        }

        // Filter out non-navigation promotional notifications.
        String joined = joinLines(unique);
        if (containsNonNavKeyword(joined) && !(turnType >= 0 && turnDistM > 0)) {
            return null;
        }

        if (!hasStrongPrimary && turnType < 0 && remDistM == 0 && remTimeS == 0) {
            return null;
        }
        // Reject lone duration/ETA with no road name and no turn signal (often promotional or arrival-only noise).
        if (turnType < 0 && turnDistM == 0 && roadName.isEmpty()) {
            return null;
        }

        // If we have a maneuver label like "우회전" and a road name identical to it, keep road name blank or maneuver label distinct.
        if (roadName.equals(maneuverLabel)) {
            roadName = "";
        }

        // If only turnDistM was parsed on a non-summary line and it equals remDistM, leave remDistM as-is.
        String summary = buildSummary(app, turnType, turnDistM, roadName, maneuverLabel, remDistM, remTimeS);
        return new TbtSnapshot(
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
        Matcher m = RESOURCE_TURN_CODE.matcher(local);
        if (m.find()) {
            try {
                int code = Integer.parseInt(m.group(1));
                if (VALID_TURN_CODES.contains(code)) {
                    return code;
                }
            } catch (NumberFormatException ignored) {
                // Fall through to keyword match.
            }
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
                || low.contains("좌측 진출") || low.contains("왼쪽 고속도로") || low.contains("slight left")
                || low.contains("ramp left") || low.contains("off ramp left")) {
            return 102;
        }
        if (low.contains("오른쪽 출구") || low.contains("우측 출구") || low.contains("오른쪽 진출")
                || low.contains("우측 진출") || low.contains("오른쪽 고속도로") || low.contains("slight right")
                || low.contains("ramp right") || low.contains("off ramp right")) {
            return 101;
        }
        if (low.contains("왼쪽 방향") || low.contains("좌측 방향") || low.contains("왼쪽")
                || low.contains("좌측") || matchesWord(low, "left")) {
            return 7;
        }
        if (low.contains("오른쪽 방향") || low.contains("우측 방향") || low.contains("오른쪽")
                || low.contains("우측") || matchesWord(low, "right")) {
            return 6;
        }
        if (low.contains("직진") || low.contains("straight") || low.contains("고속도로 진입")) {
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
        Matcher dm = DURATION_PATTERN.matcher(text);
        while (dm.find()) {
            String hStr = dm.group(1);
            String mStr = dm.group(2);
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
                || CLOCK_ONLY_TIME.matcher(line).find()))
                || DURATION_PATTERN.matcher(line).find();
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
        appendJsonString(sb, media.artMime);
        sb.append(",\"artHash\":");
        appendJsonString(sb, media.artHash);
        sb.append(",\"artSource\":");
        appendJsonString(sb, media.artSource);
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
