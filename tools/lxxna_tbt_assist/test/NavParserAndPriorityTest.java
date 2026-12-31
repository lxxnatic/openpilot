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
        check(mediaWithArt.contains("\"title\":\"밤양갱 \\\"Live\\\"\""), "media title escaped");

        // Print media payload line for optional cross-language Python check.
        System.out.println("ALL_PASSED:" + passed);
    }
}
