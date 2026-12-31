package com.lxxnatic.tbtassist;

import com.lxxnatic.tbtassist.Models.NavApp;
import com.lxxnatic.tbtassist.Models.NavPriority;
import com.lxxnatic.tbtassist.Models.TbtSnapshot;

import java.util.EnumMap;
import java.util.Map;

/**
 * Pure Java arbitrator that maintains per-app notification & accessibility slots
 * and resolves the active navigation source using the user's priority setting.
 */
public final class NavPriorityArbitrator {
    public static final long ACTIVE_TTL_MS = 18_000L;
    public static final String SLOT_NOTIFICATION = "notification";
    public static final String SLOT_ACCESSIBILITY = "accessibility";

    private static final class AppSlots {
        TbtSnapshot notification;
        TbtSnapshot accessibility;
    }

    private final Map<NavApp, AppSlots> slots = new EnumMap<>(NavApp.class);

    public NavPriorityArbitrator() {
        for (NavApp app : NavApp.values()) {
            slots.put(app, new AppSlots());
        }
    }

    public synchronized void update(TbtSnapshot snapshot) {
        if (snapshot == null || snapshot.sourceApp == null) {
            return;
        }
        AppSlots appSlots = slots.get(snapshot.sourceApp);
        if (appSlots == null) {
            return;
        }
        if (SLOT_ACCESSIBILITY.equals(snapshot.captureMethod)) {
            appSlots.accessibility = snapshot;
        } else {
            appSlots.notification = snapshot;
        }
    }

    public synchronized void clearSlot(NavApp app, String captureMethod) {
        if (app == null) {
            return;
        }
        AppSlots appSlots = slots.get(app);
        if (appSlots == null) {
            return;
        }
        if (SLOT_ACCESSIBILITY.equals(captureMethod)) {
            appSlots.accessibility = null;
        } else {
            appSlots.notification = null;
        }
    }

    public synchronized void clearAll() {
        for (AppSlots appSlots : slots.values()) {
            appSlots.notification = null;
            appSlots.accessibility = null;
        }
    }

    private static boolean isFresh(TbtSnapshot snapshot, long nowMs) {
        if (snapshot == null) {
            return false;
        }
        long age = nowMs - snapshot.capturedAtMs;
        return age >= -2_000L && age <= ACTIVE_TTL_MS;
    }

    private TbtSnapshot bestForApp(NavApp app, long nowMs) {
        AppSlots appSlots = slots.get(app);
        if (appSlots == null) {
            return null;
        }
        TbtSnapshot a11y = isFresh(appSlots.accessibility, nowMs) ? appSlots.accessibility : null;
        TbtSnapshot notif = isFresh(appSlots.notification, nowMs) ? appSlots.notification : null;
        if (a11y != null && notif != null) {
            // Prefer accessibility when it is recent because it carries full foreground TBT + next-turn details;
            // if notification is strictly newer by > 3 s (app backgrounded), switch seamlessly to notification.
            if (notif.capturedAtMs - a11y.capturedAtMs > 3_000L) {
                return notif;
            }
            return mergeMissingFromFallback(a11y, notif);
        }
        return a11y != null ? a11y : notif;
    }

    private static TbtSnapshot mergeMissingFromFallback(TbtSnapshot primary, TbtSnapshot fallback) {
        int nextTurn = primary.nextTurnType >= 0 ? primary.nextTurnType : fallback.nextTurnType;
        int nextDist = primary.nextTurnDistanceM > 0 ? primary.nextTurnDistanceM : fallback.nextTurnDistanceM;
        int remDist = primary.remainingDistanceM > 0 ? primary.remainingDistanceM : fallback.remainingDistanceM;
        int remTime = primary.remainingTimeS > 0 ? primary.remainingTimeS : fallback.remainingTimeS;
        String road = !primary.roadName.isEmpty() ? primary.roadName : fallback.roadName;
        boolean canBorrowLabel = primary.turnType < 0 || fallback.turnType == primary.turnType;
        String label = !primary.maneuverLabel.isEmpty()
                ? primary.maneuverLabel
                : (canBorrowLabel ? fallback.maneuverLabel : "");
        int turn = primary.turnType >= 0 ? primary.turnType : fallback.turnType;
        int dist = primary.turnDistanceM > 0 ? primary.turnDistanceM : fallback.turnDistanceM;
        if (nextTurn == primary.nextTurnType && nextDist == primary.nextTurnDistanceM
                && remDist == primary.remainingDistanceM && remTime == primary.remainingTimeS
                && road.equals(primary.roadName) && label.equals(primary.maneuverLabel)
                && turn == primary.turnType && dist == primary.turnDistanceM) {
            return primary;
        }
        return new TbtSnapshot(primary.sourceApp, primary.captureMethod, turn, dist, road, label,
                nextTurn, nextDist, remDist, remTime, primary.capturedAtMs, primary.rawSummary);
    }

    public synchronized boolean isAppActive(NavApp app, long nowMs) {
        return bestForApp(app, nowMs) != null;
    }

    public synchronized TbtSnapshot selectActive(NavPriority priority, long nowMs) {
        TbtSnapshot tmap = bestForApp(NavApp.TMAP, nowMs);
        TbtSnapshot naver = bestForApp(NavApp.NAVER_MAP, nowMs);
        if (tmap != null && naver != null) {
            return priority == NavPriority.NAVER_FIRST ? naver : tmap;
        }
        return tmap != null ? tmap : naver;
    }
}
