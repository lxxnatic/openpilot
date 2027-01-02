import com.lxxnatic.tbtassist.AutoStartPolicy;
import com.lxxnatic.tbtassist.AutoStartPolicy.Ipv4Prefix;
import com.lxxnatic.tbtassist.Models.MediaSnapshot;
import com.lxxnatic.tbtassist.Models.NavApp;
import com.lxxnatic.tbtassist.Models.NavPriority;
import com.lxxnatic.tbtassist.Models.TbtSnapshot;
import com.lxxnatic.tbtassist.Models.ViewNodeHint;
import com.lxxnatic.tbtassist.NavPriorityArbitrator;
import com.lxxnatic.tbtassist.NavTextParser;
import com.lxxnatic.tbtassist.NavTextParser.ParseResult;
import com.lxxnatic.tbtassist.TurnIconClassifier;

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

        // 16. Replay exact user Naver Map 478x317 overlay log (unlabeled arrows, two turns).
        List<ViewNodeHint> naverOverlay = Arrays.asList(
                new ViewNodeHint("com.nhn.android.nmap:id/tv_distance", "49", "", false, 186, 24, 478, 317, 2400),
                new ViewNodeHint("com.nhn.android.nmap:id/tv_distance_unit", "m", "", false, 310, 64, 478, 317, 2400),
                new ViewNodeHint("com.nhn.android.nmap:id/tv_distance", "194", "", false, 187, 185, 478, 317, 2400),
                new ViewNodeHint("com.nhn.android.nmap:id/tv_distance_unit", "m", "", false, 306, 210, 478, 317, 2400)
        );
        ParseResult overlayRes = NavTextParser.parseAccessibilityWithDiag(NavApp.NAVER_MAP, naverOverlay, nowMs, nowCal);
        check(overlayRes.snapshot != null, "naver overlay replay should parse");
        eq(overlayRes.snapshot.turnDistanceM, 49, "naver overlay primary 49m");
        eq(overlayRes.snapshot.nextTurnDistanceM, 194, "naver overlay next 194m");
        eq(overlayRes.turnTypeExplicit, false, "naver overlay arrow is unlabeled");
        eq(overlayRes.snapshot.turnType, 51, "naver overlay fallback straight before visual icon");
        eq(overlayRes.snapshot.maneuverLabel, "", "naver overlay fallback blank label");

        // 17. Reversed Z-order full-screen Naver Map: 194m before 49m, "주유소" button vs "죽전길", bottom ETA.
        List<ViewNodeHint> reversedFull = Arrays.asList(
                new ViewNodeHint("com.nhn.android.nmap:id/tv_next_distance", "194m", "", false, 186, 260, 1080, 2400, 2400),
                new ViewNodeHint("com.nhn.android.nmap:id/btn_poi_gas", "주유소", "", false, 850, 50, 1080, 2400, 2400),
                new ViewNodeHint("com.nhn.android.nmap:id/tv_distance", "49m", "", false, 186, 80, 1080, 2400, 2400),
                new ViewNodeHint("com.nhn.android.nmap:id/tv_road", "죽전길", "", false, 186, 155, 1080, 2400, 2400),
                new ViewNodeHint("", "5.7 km", "", false, 100, 2150, 1080, 2400, 2400),
                new ViewNodeHint("", "오후 7:15", "", false, 300, 2150, 1080, 2400, 2400)
        );
        TbtSnapshot fullSnap = NavTextParser.parseAccessibility(NavApp.NAVER_MAP, reversedFull, nowMs, nowCal);
        check(fullSnap != null, "reversed Z-order naver full screen should parse");
        eq(fullSnap.turnDistanceM, 49, "topmost 49m beats earlier 194m");
        eq(fullSnap.nextTurnDistanceM, 194, "secondary 194m preserved");
        eq(fullSnap.roadName, "죽전길", "spatially anchored road beats 주유소");
        eq(fullSnap.remainingDistanceM, 5700, "bottom bar 5.7 km parsed");
        eq(fullSnap.remainingTimeS, 18900, "standalone 오후 7:15 parsed (19:15 - 14:00)");

        // 18. Naver Map stock service notification with left_icon must be rejected.
        List<ViewNodeHint> stockNotifHints = Arrays.asList(
                new ViewNodeHint("android:id/left_icon", "", "", true, 0, 0),
                new ViewNodeHint("android:id/right_icon", "", "", true, 0, 0)
        );
        TbtSnapshot stockNotif = NavTextParser.parseNotification(
                NavApp.NAVER_MAP,
                Arrays.asList("네이버지도", "내비게이션 - 안내 중"),
                stockNotifHints,
                nowMs,
                nowCal
        );
        check(stockNotif == null, "generic service notification must be rejected");
        eq(NavTextParser.detectTurnFromResourceId("android:id/left_icon"), -1, "left_icon rejected");
        eq(NavTextParser.detectTurnFromResourceId("android:id/right_icon"), -1, "right_icon rejected");

        // 19. NavPriorityArbitrator must NOT borrow mismatched maneuverLabel from fallback notification.
        NavPriorityArbitrator labelArb = new NavPriorityArbitrator();
        TbtSnapshot a11yPrimary = new TbtSnapshot(
                NavApp.NAVER_MAP, NavPriorityArbitrator.SLOT_ACCESSIBILITY,
                51, 49, "죽전길", "", -1, 194, 5700, 0, nowMs, "a11y"
        );
        TbtSnapshot notifFallback = new TbtSnapshot(
                NavApp.NAVER_MAP, NavPriorityArbitrator.SLOT_NOTIFICATION,
                7, 49, "", "왼쪽 방향", -1, 0, 0, 900, nowMs, "notif"
        );
        labelArb.update(a11yPrimary);
        labelArb.update(notifFallback);
        TbtSnapshot merged = labelArb.selectActive(NavPriority.NAVER_FIRST, nowMs);
        check(merged != null, "merged snapshot should exist");
        eq(merged.turnType, 51, "primary turn type preserved");
        eq(merged.maneuverLabel, "", "mismatched fallback label must not be copied");
        eq(merged.remainingTimeS, 900, "missing remainingTimeS still borrowed");

        // Same turn type SHOULD still borrow missing label.
        TbtSnapshot matchingNotif = new TbtSnapshot(
                NavApp.NAVER_MAP, NavPriorityArbitrator.SLOT_NOTIFICATION,
                51, 49, "", "직진", -1, 0, 0, 900, nowMs, "notif"
        );
        labelArb.update(matchingNotif);
        eq(labelArb.selectActive(NavPriority.NAVER_FIRST, nowMs).maneuverLabel, "직진",
                "matching turnType label borrowed");

        // 20. Exact hours, standalone minutes, and Korean clock ETA parsing.
        eq(NavTextParser.parseRemainingTimeSeconds("1시간", nowCal), 3600, "exact 1시간 = 3600s");
        eq(NavTextParser.parseRemainingTimeSeconds("25분", nowCal), 1500, "standalone 25분 = 1500s");
        eq(NavTextParser.parseRemainingTimeSeconds("오후 7시 15분", nowCal), 18900, "오후 7시 15분 = 18900s");
        eq(NavTextParser.parseRemainingTimeSeconds("오후 7시 15분 도착", nowCal), 18900, "오후 7시 15분 도착 = 18900s");

        // 21. TurnIconClassifier geometric checks on synthetic ARGB bitmaps.
        eq(classifySynthetic("straight"), 51, "TurnIconClassifier straight");
        eq(classifySynthetic("left"), 12, "TurnIconClassifier left");
        eq(classifySynthetic("right"), 13, "TurnIconClassifier right");
        eq(classifySynthetic("slight_left"), 7, "TurnIconClassifier slight_left");
        eq(classifySynthetic("slight_right"), 6, "TurnIconClassifier slight_right");
        eq(classifySynthetic("uturn"), 14, "TurnIconClassifier uturn");
        eq(classifySynthetic("roundabout"), 131, "TurnIconClassifier roundabout");
        eq(classifySynthetic("blank"), -1, "TurnIconClassifier blank");

        // 22. AutoStartPolicy pure-Java tests.
        eq(AutoStartPolicy.parseDiscoveryPacketIp("{\"server\":\"Carrot2\",\"ip\":\"192.168.15.15\"}", "192.168.15.20"),
                "192.168.15.15", "discovery valid JSON IP");
        eq(AutoStartPolicy.parseDiscoveryPacketIp("{\"navi_http_port\":7713,\"ip\":\"0.0.0.0\"}", "192.168.43.88"),
                "192.168.43.88", "discovery fallback on 0.0.0.0");
        eq(AutoStartPolicy.parseDiscoveryPacketIp("{\"navi_http_port\":7713,\"ip\":\"127.0.0.1\"}", "192.168.43.88"),
                "192.168.43.88", "discovery fallback on 127.0.0.1");
        eq(AutoStartPolicy.parseDiscoveryPacketIp("{\"hello\":\"world\"}", "192.168.15.20"),
                "", "discovery rejects non-comma payload");
        eq(AutoStartPolicy.parseDiscoveryPacketIp("{\"ip\":\"999.1.1.1\"}", "127.0.0.1"),
                "", "discovery rejects invalid and loopback IP");

        check(AutoStartPolicy.isPrivateLanIpv4("10.0.0.5"), "10.x private");
        check(AutoStartPolicy.isPrivateLanIpv4("172.16.4.2"), "172.16.x private");
        check(AutoStartPolicy.isPrivateLanIpv4("192.168.15.15"), "192.168.x private");
        check(!AutoStartPolicy.isPrivateLanIpv4("172.32.0.1"), "172.32.x not RFC1918");
        check(!AutoStartPolicy.isPrivateLanIpv4("100.64.1.1"), "CGNAT not private LAN");
        check(!AutoStartPolicy.isPrivateLanIpv4("8.8.8.8"), "public IP not private LAN");

        check(AutoStartPolicy.isLocalLanInterfaceName("wlan0"), "wlan0 LAN");
        check(AutoStartPolicy.isLocalLanInterfaceName("ap0"), "ap0 LAN");
        check(AutoStartPolicy.isLocalLanInterfaceName("swlan0"), "swlan0 LAN");
        check(AutoStartPolicy.isLocalLanInterfaceName("rndis0"), "rndis0 LAN");
        check(AutoStartPolicy.isLocalLanInterfaceName("eth0"), "eth0 LAN");
        check(!AutoStartPolicy.isLocalLanInterfaceName("rmnet_data0"), "rmnet excluded");
        check(!AutoStartPolicy.isLocalLanInterfaceName("tun0"), "tun excluded");
        check(!AutoStartPolicy.isLocalLanInterfaceName("lo"), "lo excluded");
        check(!AutoStartPolicy.isLocalLanInterfaceName("ccmni0"), "ccmni excluded");
        check(AutoStartPolicy.isExcludedInterfaceName("rmnet_data1"), "rmnet is excluded");

        Ipv4Prefix pHome = Ipv4Prefix.fromBytes(new byte[]{(byte) 192, (byte) 168, 15, 22}, 24);
        Ipv4Prefix pHotspot = Ipv4Prefix.fromBytes(new byte[]{10, 10, 0, 1}, 24);
        Ipv4Prefix pDup = Ipv4Prefix.fromBytes(new byte[]{(byte) 192, (byte) 168, 15, 99}, 24);
        List<Ipv4Prefix> singleList = Collections.singletonList(pHome);
        check(AutoStartPolicy.isSameSubnet("192.168.15.15", singleList), "same /24 matches");
        check(!AutoStartPolicy.isSameSubnet("192.168.16.15", singleList), "different /24 rejected");
        eq(AutoStartPolicy.computeNetworkSignature(Arrays.asList(pHome, pHotspot, pDup)),
                "10.10.0.0/24,192.168.15.0/24", "signature sorted and deduplicated");
        eq(AutoStartPolicy.computeNetworkSignature(Collections.emptyList()), "", "empty signature");

        check(AutoStartPolicy.shouldAutoStart(true, false, "192.168.15.0/24", ""), "auto-start allowed");
        check(!AutoStartPolicy.shouldAutoStart(false, false, "192.168.15.0/24", ""), "auto-start disabled");
        check(!AutoStartPolicy.shouldAutoStart(true, true, "192.168.15.0/24", ""), "already running");
        check(!AutoStartPolicy.shouldAutoStart(true, false, "192.168.15.0/24", "192.168.15.0/24"),
                "suppressed on same network");
        check(AutoStartPolicy.shouldAutoStart(true, false, "10.10.0.0/24", "192.168.15.0/24"),
                "allowed on new network after leaving suppressed one");

        long t0 = 1_000_000L;
        check(!AutoStartPolicy.shouldAutoStop(false, false, t0 + 120_000L, t0, t0),
                "manual start never auto-stops");
        check(!AutoStartPolicy.shouldAutoStop(true, false, t0 + 14_999L, t0, t0),
                "auto-stop waits full 15s after net loss");
        check(AutoStartPolicy.shouldAutoStop(true, false, t0 + 15_000L, t0, t0),
                "auto-stop triggers at 15s net loss");
        check(!AutoStartPolicy.shouldAutoStop(true, true, t0 + 89_999L, t0, 0L),
                "auto-stop waits full 90s unreachable");
        check(AutoStartPolicy.shouldAutoStop(true, true, t0 + 90_000L, t0, 0L),
                "auto-stop triggers at 90s unreachable");

        // 23. Arrival pin detection & U-turn false-positive regressions.
        eq(NavTextParser.detectTurnFromResourceId("com.skt.tmap.ku:id/tbt_goal_icon"), 201,
                "resource id tbt_goal_icon -> arrive (201)");
        eq(classifyArrivalPinScene("tmap_blue_pin", 0xFF245643, 0xFF1F90FF, true), 201,
                "TMAP blue arrival pin on dark green banner");
        eq(classifyArrivalPinScene("tmap_blue_pin", 0xFF181E28, 0xFF1F90FF, true), 201,
                "TMAP blue arrival pin on dark banner");
        eq(classifyArrivalPinScene("tmap_blue_pin", 0xFFF5F5F5, 0xFF1F90FF, true), 201,
                "TMAP blue arrival pin on light banner");
        eq(classifyArrivalPinScene("over_spilled_banner", 0xFF120607, 0xFF1F90FF, true), 201,
                "TMAP blue arrival pin when crop spills past green banner onto dark bezel");
        eq(classifyArrivalPinScene("naver_red_pin", 0xFF245643, 0xFFE53935, false), 201,
                "Naver red arrival pin with white inner dot");
        eq(classifyArrivalPinScene("mono_white_pin", 0xFF181E28, 0xFFFFFFFF, false), 201,
                "Monochrome white arrival pin with dark hole");
        check(classifyArrivalPinScene("wide_hangul_only", 0xFF245643, 0xFFFFFFFF, false) != 14,
                "Wide isolated white glyphs must not classify as U-turn");
        eq(classifyArrivalPinScene("wide_hangul_only", 0xFF245643, 0xFFFFFFFF, false), -1,
                "Wide isolated white glyphs return unknown (-1)");
        check(classifyArrivalPinScene("blue_circle", 0xFF245643, 0xFF1F90FF, false) != 201,
                "Filled blue circle must not classify as arrival pin");
        check(classifyArrivalPinScene("blue_square", 0xFF245643, 0xFF1F90FF, false) != 201,
                "Filled blue square must not classify as arrival pin");

        // Print media payload line for optional cross-language Python check.
        System.out.println("ALL_PASSED:" + passed);
    }

    private static int classifyArrivalPinScene(String kind, int bg, int fg, boolean drawWhiteText) {
        int w = "over_spilled_banner".equals(kind) ? 154 : 96;
        int h = "over_spilled_banner".equals(kind) ? 178 : 120;
        int[] px = new int[w * h];
        Arrays.fill(px, bg);

        if ("over_spilled_banner".equals(kind)) {
            drawRect(px, w, h, 14, 16, 154, 164, 0xFF245643);
            double cx = 77.0;
            double cy = 66.0;
            double r = 36.0;
            drawCircle(px, w, h, cx, cy, r, fg);
            drawTriangle(px, w, h, cx - 32.0, cy + 15.0, cx + 32.0, cy + 15.0, cx, 134.0, fg);
            int white = 0xFFFFFFFF;
            drawRect(px, w, h, 54, 58, 72, 63, white);
            drawRect(px, w, h, 54, 63, 59, 74, white);
            drawRect(px, w, h, 52, 74, 74, 78, white);
            drawRect(px, w, h, 79, 58, 96, 62, white);
            drawRect(px, w, h, 82, 62, 93, 72, white);
            drawRect(px, w, h, 80, 74, 96, 78, white);
        } else if ("tmap_blue_pin".equals(kind) || "naver_red_pin".equals(kind) || "mono_white_pin".equals(kind)) {
            double cx = 48.0;
            double cy = 44.0;
            double r = 34.0;
            drawCircle(px, w, h, cx, cy, r, fg);
            drawTriangle(px, w, h, cx - 31.0, cy + 14.0, cx + 31.0, cy + 14.0, cx, 108.0, fg);
            if (drawWhiteText) {
                int white = 0xFFFFFFFF;
                // Two horizontal glyph-like white blocks ("도착" silhouette inside the blue teardrop).
                drawRect(px, w, h, 26, 36, 44, 41, white);
                drawRect(px, w, h, 26, 41, 31, 52, white);
                drawRect(px, w, h, 24, 52, 46, 56, white);
                drawRect(px, w, h, 51, 36, 68, 40, white);
                drawRect(px, w, h, 54, 40, 65, 50, white);
                drawRect(px, w, h, 52, 52, 68, 56, white);
            } else {
                drawCircle(px, w, h, cx, cy, 12.0, "mono_white_pin".equals(kind) ? bg : 0xFFFFFFFF);
            }
        } else if ("wide_hangul_only".equals(kind)) {
            // Wide horizontal two-character white strokes (~aspect 1.8) simulating bare "도착" text.
            drawRect(px, w, h, 24, 47, 72, 52, fg);
            drawRect(px, w, h, 24, 52, 31, 72, fg);
            drawRect(px, w, h, 65, 52, 72, 72, fg);
            drawRect(px, w, h, 38, 53, 44, 62, fg);
            drawRect(px, w, h, 52, 53, 58, 62, fg);
        } else if ("blue_circle".equals(kind)) {
            drawCircle(px, w, h, 48.0, 60.0, 32.0, fg);
        } else if ("blue_square".equals(kind)) {
            drawRect(px, w, h, 18, 28, 78, 92, fg);
        }
        return TurnIconClassifier.classifyArgb(px, w, h).turnType;
    }

    private static void drawCircle(int[] px, int w, int h, double cx, double cy, double r, int color) {
        double r2 = r * r;
        for (int y = 0; y < h; y++) {
            for (int x = 0; x < w; x++) {
                double dx = x - cx;
                double dy = y - cy;
                if (dx * dx + dy * dy <= r2) {
                    px[y * w + x] = color;
                }
            }
        }
    }

    private static void drawRect(int[] px, int w, int h, int x0, int y0, int x1, int y1, int color) {
        for (int y = Math.max(0, y0); y < Math.min(h, y1); y++) {
            for (int x = Math.max(0, x0); x < Math.min(w, x1); x++) {
                px[y * w + x] = color;
            }
        }
    }

    private static int classifySynthetic(String kind) {
        int w = 64;
        int h = 64;
        int bg = 0xFF181E28;
        int fg = 0xFFFFFFFF;
        int[] px = new int[w * h];
        Arrays.fill(px, bg);

        switch (kind) {
            case "straight":
                drawLine(px, w, h, 32, 54, 32, 16, 4.5, fg);
                drawTriangle(px, w, h, 32, 8, 20, 24, 44, 24, fg);
                break;
            case "left":
                drawLine(px, w, h, 42, 54, 42, 24, 4.5, fg);
                drawLine(px, w, h, 42, 24, 20, 24, 4.5, fg);
                drawTriangle(px, w, h, 10, 24, 24, 12, 24, 36, fg);
                break;
            case "right":
                drawLine(px, w, h, 22, 54, 22, 24, 4.5, fg);
                drawLine(px, w, h, 22, 24, 44, 24, 4.5, fg);
                drawTriangle(px, w, h, 54, 24, 40, 12, 40, 36, fg);
                break;
            case "slight_left":
                drawLine(px, w, h, 40, 54, 40, 34, 4.2, fg);
                drawLine(px, w, h, 40, 34, 20, 18, 4.2, fg);
                drawTriangle(px, w, h, 12, 12, 28, 13, 17, 27, fg);
                break;
            case "slight_right":
                drawLine(px, w, h, 24, 54, 24, 34, 4.2, fg);
                drawLine(px, w, h, 24, 34, 44, 18, 4.2, fg);
                drawTriangle(px, w, h, 52, 12, 36, 13, 47, 27, fg);
                break;
            case "uturn":
                drawLine(px, w, h, 44, 52, 44, 22, 4.0, fg);
                drawLine(px, w, h, 18, 38, 18, 22, 4.0, fg);
                drawArc(px, w, h, 31, 22, 13, 4.0, Math.PI, 2.0 * Math.PI, fg);
                drawTriangle(px, w, h, 18, 48, 8, 34, 28, 34, fg);
                break;
            case "roundabout":
                drawLine(px, w, h, 32, 55, 32, 42, 4.0, fg);
                drawArc(px, w, h, 32, 30, 13, 4.0, 0.0, 2.0 * Math.PI, fg);
                drawLine(px, w, h, 32, 17, 32, 11, 4.0, fg);
                drawTriangle(px, w, h, 32, 5, 23, 14, 41, 14, fg);
                break;
            case "blank":
            default:
                break;
        }
        return TurnIconClassifier.classifyArgb(px, w, h).turnType;
    }

    private static void drawLine(int[] px, int w, int h, double x1, double y1, double x2, double y2,
                                 double r, int color) {
        double dx = x2 - x1;
        double dy = y2 - y1;
        double len2 = dx * dx + dy * dy;
        double r2 = r * r;
        for (int y = 0; y < h; y++) {
            for (int x = 0; x < w; x++) {
                double t = len2 > 0 ? ((x - x1) * dx + (y - y1) * dy) / len2 : 0.0;
                if (t < 0.0) {
                    t = 0.0;
                } else if (t > 1.0) {
                    t = 1.0;
                }
                double cx = x1 + t * dx;
                double cy = y1 + t * dy;
                double dist2 = (x - cx) * (x - cx) + (y - cy) * (y - cy);
                if (dist2 <= r2) {
                    px[y * w + x] = color;
                }
            }
        }
    }

    private static void drawArc(int[] px, int w, int h, double cx, double cy, double rad, double strokeR,
                                double startRad, double endRad, int color) {
        int steps = 120;
        double px0 = cx + Math.cos(startRad) * rad;
        double py0 = cy + Math.sin(startRad) * rad;
        for (int i = 1; i <= steps; i++) {
            double ang = startRad + (endRad - startRad) * (i / (double) steps);
            double px1 = cx + Math.cos(ang) * rad;
            double py1 = cy + Math.sin(ang) * rad;
            drawLine(px, w, h, px0, py0, px1, py1, strokeR, color);
            px0 = px1;
            py0 = py1;
        }
    }

    private static void drawTriangle(int[] px, int w, int h, double x1, double y1, double x2, double y2,
                                     double x3, double y3, int color) {
        for (int y = 0; y < h; y++) {
            for (int x = 0; x < w; x++) {
                double d1 = edgeSign(x, y, x1, y1, x2, y2);
                double d2 = edgeSign(x, y, x2, y2, x3, y3);
                double d3 = edgeSign(x, y, x3, y3, x1, y1);
                boolean hasNeg = (d1 < 0) || (d2 < 0) || (d3 < 0);
                boolean hasPos = (d1 > 0) || (d2 > 0) || (d3 > 0);
                if (!(hasNeg && hasPos)) {
                    px[y * w + x] = color;
                }
            }
        }
    }

    private static double edgeSign(double px, double py, double x1, double y1, double x2, double y2) {
        return (px - x2) * (y1 - y2) - (x1 - x2) * (py - y2);
    }
}
