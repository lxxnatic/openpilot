import com.lxxnatic.tbtassist.Models.MediaSnapshot;
import com.lxxnatic.tbtassist.Models.NavApp;
import com.lxxnatic.tbtassist.Models.NavPriority;
import com.lxxnatic.tbtassist.Models.TbtSnapshot;
import com.lxxnatic.tbtassist.Models.ViewNodeHint;
import com.lxxnatic.tbtassist.NavPriorityArbitrator;
import com.lxxnatic.tbtassist.NavTextParser;

import java.util.Arrays;
import java.util.Calendar;
import java.util.Collections;
import java.util.List;
import java.util.TimeZone;

public class NavParserAndPriorityTest {
    private static int passed = 0;

    private static void check(boolean cond, String msg) {
        if (!cond) {
            throw new AssertionError("FAIL: " + msg);
        }
        passed++;
    }

    private static void eq(Object actual, Object expected, String msg) {
        if (!java.util.Objects.equals(actual, expected)) {
            throw new AssertionError("FAIL [" + msg + "]: expected=" + expected + " actual=" + actual);
        }
        passed++;
    }

    private static Calendar fixedNow(int hour, int minute) {
        Calendar c = Calendar.getInstance(TimeZone.getTimeZone("Asia/Seoul"));
        c.set(2026, Calendar.DECEMBER, 31, hour, minute, 0);
        c.set(Calendar.MILLISECOND, 0);
        return c;
    }

    public static void main(String[] args) {
        Calendar nowCal = fixedNow(14, 0);
        long nowMs = nowCal.getTimeInMillis();

        // 1. TMAP notification with primary turn, next turn, and remaining distance/time.
        TbtSnapshot tmap = NavTextParser.parseNotification(
                NavApp.TMAP,
                Arrays.asList("350m 우회전", "테헤란로", "다음 680m 좌회전", "12.4km 남음 · 1시간 20분"),
                Collections.emptyList(),
                nowMs,
                nowCal
        );
        check(tmap != null, "tmap should parse");
        eq(tmap.sourceApp, NavApp.TMAP, "tmap source");
        eq(tmap.turnType, 13, "tmap right turn code");
        eq(tmap.turnDistanceM, 350, "tmap turn distance");
        eq(tmap.roadName, "테헤란로", "tmap road name");
        eq(tmap.maneuverLabel, "우회전", "tmap maneuver label");
        eq(tmap.nextTurnType, 12, "tmap next left turn");
        eq(tmap.nextTurnDistanceM, 680, "tmap next turn distance");
        eq(tmap.remainingDistanceM, 12400, "tmap remaining dist");
        eq(tmap.remainingTimeS, 4800, "tmap remaining time 1h20m");

        // 2. Naver Map notification with clock ETA and Korean distance units.
        TbtSnapshot naver = NavTextParser.parseNotification(
                NavApp.NAVER_MAP,
                Arrays.asList("1.2km 좌회전", "강남대로 방면", "오후 2:35 도착 · 15.6km 남음"),
                Collections.emptyList(),
                nowMs,
                nowCal
        );
        check(naver != null, "naver should parse");
        eq(naver.sourceApp, NavApp.NAVER_MAP, "naver source");
        eq(naver.turnType, 12, "naver left turn");
        eq(naver.turnDistanceM, 1200, "naver 1.2km");
        eq(naver.remainingDistanceM, 15600, "naver remaining 15.6km");
        eq(naver.remainingTimeS, 2100, "naver clock ETA 14:35 - 14:00 = 35m");

        // 3. Resource ID numeric turn extraction + image contentDescription.
        List<ViewNodeHint> hints = Arrays.asList(
                new ViewNodeHint("com.skt.tmap.ku:id/tbt_icon_101", "", "", true, 100, 2400),
                new ViewNodeHint("com.skt.tmap.ku:id/tbt_dist", "500m", "", false, 100, 2400),
                new ViewNodeHint("com.skt.tmap.ku:id/tbt_main_text", "올림픽대로", "", false, 150, 2400),
                new ViewNodeHint("com.skt.tmap.ku:id/next_tbt_icon", "", "유턴", true, 220, 2400),
                new ViewNodeHint("com.skt.tmap.ku:id/next_tbt_dist", "1.5km", "", false, 220, 2400)
        );
        TbtSnapshot fromA11y = NavTextParser.parseAccessibility(NavApp.TMAP, hints, nowMs, nowCal);
        check(fromA11y != null, "a11y should parse");
        eq(fromA11y.turnType, 101, "resource id 101");
        eq(fromA11y.turnDistanceM, 500, "dist from id");
        eq(fromA11y.roadName, "올림픽대로", "road from id");
        eq(fromA11y.nextTurnType, 14, "next uturn from desc");
        eq(fromA11y.nextTurnDistanceM, 1500, "next dist 1.5km");

        // 4. Filter out non-navigation promotional notifications.
        TbtSnapshot promo = NavTextParser.parseNotification(
                NavApp.TMAP,
                Arrays.asList("주유 할인 쿠폰 이벤트", "지금 결제하고 5000 포인트 적립하세요"),
                Collections.emptyList(),
                nowMs,
                nowCal
        );
        check(promo == null, "promo notification must be filtered");

        // 5. Priority arbitration: single active, both active with switch, TTL expiry, slot isolation.
        NavPriorityArbitrator arb = new NavPriorityArbitrator();
        arb.update(tmap);
        eq(arb.selectActive(NavPriority.NAVER_FIRST, nowMs).sourceApp, NavApp.TMAP,
                "single active TMAP wins even when NAVER_FIRST");
        arb.update(naver);
        check(arb.isAppActive(NavApp.TMAP, nowMs) && arb.isAppActive(NavApp.NAVER_MAP, nowMs),
                "both apps active");
        eq(arb.selectActive(NavPriority.TMAP_FIRST, nowMs).sourceApp, NavApp.TMAP, "TMAP_FIRST");
        eq(arb.selectActive(NavPriority.NAVER_FIRST, nowMs).sourceApp, NavApp.NAVER_MAP, "NAVER_FIRST");

        // Foreground accessibility snapshot enriches and isn't removed when notification slot clears.
        arb.update(fromA11y);
        arb.clearSlot(NavApp.TMAP, NavPriorityArbitrator.SLOT_NOTIFICATION);
        eq(arb.selectActive(NavPriority.TMAP_FIRST, nowMs).captureMethod,
                NavPriorityArbitrator.SLOT_ACCESSIBILITY, "a11y survives notification removal");

        // TTL expiry clears both.
        long expiredMs = nowMs + NavPriorityArbitrator.ACTIVE_TTL_MS + 1000L;
        check(arb.selectActive(NavPriority.TMAP_FIRST, expiredMs) == null, "expired snapshots return null");

        // 6. JSON escaping & payload schema validation (tbtOnly=true, NO nRoadLimitSpeed).
        TbtSnapshot special = new TbtSnapshot(
                NavApp.TMAP, "notification", 14, 200, "강남\"대로\\1", "유턴\n앞",
                -1, 0, 5000, 600, nowMs, "raw"
        );
        String tbtJson = NavTextParser.buildTbtHttpPayload(special, nowMs);
        check(tbtJson.contains("\"tbtOnly\":true"), "tbtOnly true");
        check(!tbtJson.contains("nRoadLimitSpeed"), "must never emit nRoadLimitSpeed");
        check(tbtJson.contains("강남\\\"대로\\\\1"), "json escaping quotes and backslash");
        check(tbtJson.contains("유턴\\n앞"), "json escaping newline");

        String clearJson = NavTextParser.buildTbtClearHttpPayload(nowMs);
        check(clearJson.contains("\"tbtOnly\":true") && clearJson.contains("\"tbtActive\":false"),
                "clear payload flags");

        MediaSnapshot media = new MediaSnapshot(
                "밤양갱 \"Live\"", "비비 (BIBI)", "com.melon.app",
                true, 185000L, 42000L, "AAAA", "image/jpeg", "abc123", "metadata.album_art", nowMs
        );
        String mediaWithArt = NavTextParser.buildMediaPayload(media, true);
        String mediaNoArt = NavTextParser.buildMediaPayload(media, false);
        check(mediaWithArt.contains("\"artBase64\":\"AAAA\""), "art included when requested");
        check(mediaNoArt.contains("\"artBase64\":\"\""), "art omitted on heartbeat");
        check(mediaNoArt.contains("\"artMime\":\"\"")
                && mediaNoArt.contains("\"artHash\":\"\"")
                && mediaNoArt.contains("\"artSource\":\"\""), "art metadata cleared when omitted");
        check(mediaWithArt.contains("\"title\":\"밤양갱 \\\"Live\\\"\""), "media title escaped");

        // 7. Split distance & ETA tokens + bottom bar without "남음".
        List<ViewNodeHint> splitHints = Arrays.asList(
                new ViewNodeHint("", "350", "", false, 20, 120, 1080, 2400, 2400),
                new ViewNodeHint("", "m", "", false, 140, 120, 1080, 2400, 2400),
                new ViewNodeHint("", "테헤란로 우회전", "", false, 20, 220, 1080, 2400, 2400),
                new ViewNodeHint("", "1", "", false, 40, 2100, 1080, 2400, 2400),
                new ViewNodeHint("", "시간", "", false, 80, 2100, 1080, 2400, 2400),
                new ViewNodeHint("", "20", "", false, 150, 2100, 1080, 2400, 2400),
                new ViewNodeHint("", "분", "", false, 210, 2100, 1080, 2400, 2400),
                new ViewNodeHint("", "14.2", "", false, 300, 2100, 1080, 2400, 2400),
                new ViewNodeHint("", "km", "", false, 380, 2100, 1080, 2400, 2400)
        );
        TbtSnapshot splitSnap = NavTextParser.parseAccessibility(NavApp.TMAP, splitHints, nowMs, nowCal);
        check(splitSnap != null, "split tokens should parse");
        eq(splitSnap.turnDistanceM, 350, "split 350 + m");
        eq(splitSnap.turnType, 13, "split right turn");
        eq(splitSnap.remainingDistanceM, 14200, "bottom bar 14.2 + km without 남음");
        eq(splitSnap.remainingTimeS, 4800, "split 1시간 20분");

        // 8. Split clock ETA ("오후 3:15" + "도착").
        List<ViewNodeHint> splitEtaHints = Arrays.asList(
                new ViewNodeHint("", "500m 좌회전", "", false, 20, 100, 1080, 2400, 2400),
                new ViewNodeHint("", "오후 3:15", "", false, 100, 2100, 1080, 2400, 2400),
                new ViewNodeHint("", "도착", "", false, 260, 2100, 1080, 2400, 2400)
        );
        TbtSnapshot splitEta = NavTextParser.parseAccessibility(NavApp.NAVER_MAP, splitEtaHints, nowMs, nowCal);
        check(splitEta != null, "split clock eta should parse");
        eq(splitEta.remainingTimeS, 4500, "15:15 - 14:00 = 75m");

        // 9. Speed strings (km/h, m/s) must never parse as distances.
        eq(NavTextParser.parseFirstDistanceMeters("60km/h"), 0, "60km/h rejected");
        eq(NavTextParser.parseFirstDistanceMeters("80 km/h"), 0, "80 km/h rejected");
        eq(NavTextParser.parseFirstDistanceMeters("12 m/s"), 0, "12 m/s rejected");
        eq(NavTextParser.parseFirstDistanceMeters("1.2km"), 1200, "1.2km still accepted");

        // 10. Bottom buttons containing promo words must NOT reject accessibility TBT.
        List<ViewNodeHint> promoBtns = Arrays.asList(
                new ViewNodeHint("", "250m", "", false, 20, 120, 1080, 2400, 2400),
                new ViewNodeHint("", "올림픽대로", "", false, 20, 220, 1080, 2400, 2400),
                new ViewNodeHint("", "주유 추천 운전점수 예약", "", false, 20, 2200, 1080, 2400, 2400)
        );
        TbtSnapshot promoA11y = NavTextParser.parseAccessibility(NavApp.TMAP, promoBtns, nowMs, nowCal);
        check(promoA11y != null, "a11y must ignore non-nav keywords on bottom buttons");
        eq(promoA11y.turnDistanceM, 250, "unlabeled turn distance parsed");
        eq(promoA11y.turnType, 51, "unlabeled turn icon falls back to straight (51)");
        eq(promoA11y.maneuverLabel, "", "fallback straight leaves maneuverLabel blank");

        // 11. contentDescription-only turn and distance nodes + unlabeled road/dist.
        List<ViewNodeHint> descOnly = Arrays.asList(
                new ViewNodeHint("", "", "420m", true, 20, 100, 1080, 2400, 2400),
                new ViewNodeHint("", "", "강남대로", false, 20, 200, 1080, 2400, 2400)
        );
        TbtSnapshot descSnap = NavTextParser.parseAccessibility(NavApp.NAVER_MAP, descOnly, nowMs, nowCal);
        check(descSnap != null, "contentDescription-only nodes should parse");
        eq(descSnap.turnDistanceM, 420, "desc distance 420m");
        eq(descSnap.roadName, "강남대로", "desc road name");
        eq(descSnap.turnType, 51, "desc unlabeled arrow fallback 51");
        eq(descSnap.maneuverLabel, "", "desc fallback blank maneuverLabel");

        // 12. Floating Mini-TBT overlay window (height < 55% of screen).
        List<ViewNodeHint> overlayHints = Arrays.asList(
                new ViewNodeHint("", "180m 좌회전", "", false, 20, 240, 600, 320, 2400),
                new ViewNodeHint("", "선릉로", "", false, 20, 280, 600, 320, 2400)
        );
        TbtSnapshot overlaySnap = NavTextParser.parseAccessibility(NavApp.TMAP, overlayHints, nowMs, nowCal);
        check(overlaySnap != null, "compact overlay window should parse");
        eq(overlaySnap.turnType, 12, "overlay left turn");
        eq(overlaySnap.turnDistanceM, 180, "overlay 180m");
        eq(overlaySnap.remainingDistanceM, 0, "overlay turn dist must not leak to remaining dist");

        // 13. Landscape full window (left TBT panel & bottom ETA).
        List<ViewNodeHint> landscapeHints = Arrays.asList(
                new ViewNodeHint("", "600m 우회전", "", false, 40, 600, 2400, 1080, 1080),
                new ViewNodeHint("", "도산대로", "", false, 40, 680, 2400, 1080, 1080),
                new ViewNodeHint("", "추천 주유", "", false, 1900, 500, 2400, 1080, 1080),
                new ViewNodeHint("", "8.5km 25분", "", false, 1800, 920, 2400, 1080, 1080)
        );
        TbtSnapshot landSnap = NavTextParser.parseAccessibility(NavApp.TMAP, landscapeHints, nowMs, nowCal);
        check(landSnap != null, "landscape layout should parse");
        eq(landSnap.turnType, 13, "landscape right turn");
        eq(landSnap.turnDistanceM, 600, "landscape 600m");
        eq(landSnap.remainingDistanceM, 8500, "landscape remaining dist");
        eq(landSnap.remainingTimeS, 1500, "landscape remaining time 25m");

        // 14. Package prefix matching.
        eq(NavApp.fromPackage("com.skt.tmap.ku"), NavApp.TMAP, "tmap ku exact");
        eq(NavApp.fromPackage("com.skt.tmap.s"), NavApp.TMAP, "tmap prefix");
        eq(NavApp.fromPackage("com.skt.skaf.l001mtm091"), NavApp.TMAP, "tmap skaf exact");
        eq(NavApp.fromPackage("com.nhn.android.nmap"), NavApp.NAVER_MAP, "naver nmap exact");
        eq(NavApp.fromPackage("com.nhn.android.navermap.beta"), NavApp.NAVER_MAP, "naver prefix");

        // 15. Clock direction detection (and no false positive on arrival time).
        eq(NavTextParser.detectTurnType("10시 방향"), 7, "10 o'clock slight left");
        eq(NavTextParser.detectTurnType("2시 방향"), 6, "2 o'clock slight right");
        eq(NavTextParser.detectTurnType("9시 방향"), 12, "9 o'clock left");
        eq(NavTextParser.detectTurnType("3시 방향"), 13, "3 o'clock right");
        eq(NavTextParser.detectTurnType("12시 방향"), 51, "12 o'clock straight");
        eq(NavTextParser.detectTurnType("오후 2시 도착"), 201, "arrival text not misread as 2 o'clock");

        // Print media payload line for optional cross-language Python check.
        System.out.println("ALL_PASSED:" + passed);
    }
}
