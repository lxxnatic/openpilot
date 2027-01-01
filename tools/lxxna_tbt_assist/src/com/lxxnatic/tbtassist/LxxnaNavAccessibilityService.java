package com.lxxnatic.tbtassist;

import android.accessibilityservice.AccessibilityService;
import android.graphics.Bitmap;
import android.graphics.ColorSpace;
import android.graphics.Rect;
import android.hardware.HardwareBuffer;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.util.DisplayMetrics;
import android.view.Display;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityWindowInfo;

import com.lxxnatic.tbtassist.Models.NavApp;
import com.lxxnatic.tbtassist.Models.TbtSnapshot;
import com.lxxnatic.tbtassist.Models.ViewNodeHint;

import java.util.ArrayList;
import java.util.Calendar;
import java.util.EnumMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * AccessibilityService scoped strictly to TMAP and Naver Map.
 * Scans interactive windows (including floating mini-TBT overlays), merges multi-window data,
 * and visually classifies unlabeled turn-arrow icons via API 30+ takeScreenshot().
 */
public class LxxnaNavAccessibilityService extends AccessibilityService {
    private static final long THROTTLE_MS = 350L;
    private static final long POLL_INTERVAL_MS = 1000L;
    private static final long DIAG_THROTTLE_MS = 1500L;
    private static final long SCREENSHOT_MIN_INTERVAL_MS = 1150L;
    private static final long VISUAL_CACHE_TTL_MS = 4500L;
    private static final int MAX_NODES = 400;
    private static final int MAX_DEPTH = 36;

    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final ExecutorService screenshotExecutor = Executors.newSingleThreadExecutor();
    private AppConfig config;
    private volatile boolean serviceConnected = false;
    private long lastScanMs = 0L;
    private long lastFullDiagMs = 0L;
    private long lastOverlayDiagMs = 0L;
    private String lastFullDiagKey = "";
    private String lastOverlayDiagKey = "";

    private volatile NavApp visualApp = null;
    private volatile int visualPrimaryTurn = -1;
    private volatile int visualNextTurn = -1;
    private volatile int visualPrimaryDistM = 0;
    private volatile long visualUpdatedAtMs = 0L;
    private volatile long lastScreenshotReqMs = 0L;
    private volatile boolean screenshotInFlight = false;
    private volatile long lastScreenshotErrDiagMs = 0L;

    private final Runnable pollRunnable = new Runnable() {
        @Override
        public void run() {
            if (!serviceConnected) {
                return;
            }
            scanNavWindows("poll");
            mainHandler.postDelayed(this, POLL_INTERVAL_MS);
        }
    };

    private static final class WindowCapture {
        final NavApp app;
        final String pkg;
        final boolean isCompactOverlay;
        final int winW;
        final int winH;
        final Rect winRect;
        final List<ViewNodeHint> hints;
        final NavTextParser.ParseResult result;
        final String diagText;

        WindowCapture(NavApp app, String pkg, boolean isCompactOverlay, int winW, int winH,
                      Rect winRect, List<ViewNodeHint> hints,
                      NavTextParser.ParseResult result, String diagText) {
            this.app = app;
            this.pkg = pkg;
            this.isCompactOverlay = isCompactOverlay;
            this.winW = winW;
            this.winH = winH;
            this.winRect = winRect;
            this.hints = hints;
            this.result = result;
            this.diagText = diagText;
        }
    }

    @Override
    protected void onServiceConnected() {
        super.onServiceConnected();
        config = new AppConfig(this);
        serviceConnected = true;
        BridgeStateStore.get().addLog("접근성 보조 서비스 연결됨 (티맵/네이버지도 전용)");
        AutoStartManager.get().ensureStarted(this);
        mainHandler.removeCallbacks(pollRunnable);
        mainHandler.postDelayed(pollRunnable, 400L);
    }

    @Override
    public boolean onUnbind(android.content.Intent intent) {
        serviceConnected = false;
        mainHandler.removeCallbacks(pollRunnable);
        return super.onUnbind(intent);
    }

    @Override
    public void onDestroy() {
        serviceConnected = false;
        mainHandler.removeCallbacks(pollRunnable);
        screenshotExecutor.shutdownNow();
        super.onDestroy();
    }

    @Override
    public void onAccessibilityEvent(AccessibilityEvent event) {
        if (event == null) {
            return;
        }
        CharSequence pkgCs = event.getPackageName();
        if (pkgCs != null && NavApp.fromPackage(pkgCs.toString()) == null) {
            return;
        }
        long now = System.currentTimeMillis();
        if (now - lastScanMs < THROTTLE_MS) {
            return;
        }
        scanNavWindows("event");
    }

    private void scanNavWindows(String trigger) {
        if (config == null) {
            config = new AppConfig(this);
        }
        if (!config.isTbtEnabled()) {
            return;
        }
        long now = System.currentTimeMillis();
        lastScanMs = now;

        DisplayMetrics dm = getResources().getDisplayMetrics();
        int screenH = dm != null ? dm.heightPixels : 2400;

        List<WindowCapture> captures = new ArrayList<>();
        List<AccessibilityWindowInfo> windows = null;
        try {
            windows = getWindows();
        } catch (Throwable ignored) {
            windows = null;
        }

        if (windows != null && !windows.isEmpty()) {
            for (AccessibilityWindowInfo win : windows) {
                if (win == null) {
                    continue;
                }
                AccessibilityNodeInfo root = null;
                try {
                    root = win.getRoot();
                    if (root == null || root.getPackageName() == null) {
                        continue;
                    }
                    String pkg = root.getPackageName().toString();
                    NavApp app = NavApp.fromPackage(pkg);
                    if (app == null) {
                        continue;
                    }
                    captures.add(captureNavRoot(app, pkg, root, screenH, now, trigger));
                } catch (Throwable ignored) {
                    // Ignore transient window transitions.
                } finally {
                    safeRecycle(root);
                    try {
                        win.recycle();
                    } catch (Throwable ignored) {
                    }
                }
            }
        }

        if (captures.isEmpty()) {
            AccessibilityNodeInfo root = null;
            try {
                root = getRootInActiveWindow();
                if (root != null && root.getPackageName() != null) {
                    String pkg = root.getPackageName().toString();
                    NavApp app = NavApp.fromPackage(pkg);
                    if (app != null) {
                        captures.add(captureNavRoot(app, pkg, root, screenH, now, trigger));
                    }
                }
            } catch (Throwable ignored) {
            } finally {
                safeRecycle(root);
            }
        }

        if (captures.isEmpty()) {
            return;
        }
        if (!BridgeStateStore.get().isServiceRunning()) {
            AutoStartManager.get().nudgeCheck(this);
        }

        Map<NavApp, List<WindowCapture>> byApp = new EnumMap<>(NavApp.class);
        for (WindowCapture wc : captures) {
            byApp.computeIfAbsent(wc.app, k -> new ArrayList<>()).add(wc);
            boolean hasSignal = wc.result.snapshot != null && wc.result.snapshot.hasGuidanceSignal();
            String key = (hasSignal ? "ok:" : "fail:") + wc.winW + "x" + wc.winH;
            if (wc.isCompactOverlay) {
                if (!key.equals(lastOverlayDiagKey) || now - lastOverlayDiagMs >= DIAG_THROTTLE_MS) {
                    lastOverlayDiagKey = key;
                    lastOverlayDiagMs = now;
                    BridgeStateStore.get().setA11yOverlayDiag(wc.diagText);
                }
            } else {
                if (!key.equals(lastFullDiagKey) || now - lastFullDiagMs >= DIAG_THROTTLE_MS) {
                    lastFullDiagKey = key;
                    lastFullDiagMs = now;
                    BridgeStateStore.get().setA11yFullDiag(wc.diagText);
                }
            }
        }

        for (Map.Entry<NavApp, List<WindowCapture>> entry : byApp.entrySet()) {
            handleAppCaptures(entry.getKey(), entry.getValue(), now);
        }
    }

    private WindowCapture captureNavRoot(NavApp app, String pkg, AccessibilityNodeInfo root,
                                         int screenH, long now, String trigger) {
        Rect winRect = new Rect();
        root.getBoundsInScreen(winRect);
        int winLeft = winRect.left;
        int winTop = winRect.top;
        int winW = Math.max(1, winRect.width());
        int winH = Math.max(1, winRect.height());
        boolean isCompactOverlay = winH > 0 && screenH > 0 && winH < (int) (screenH * 0.55f);

        List<ViewNodeHint> hints = new ArrayList<>();
        collectHints(root, hints, winLeft, winTop, winW, winH, screenH, 0);
        NavTextParser.ParseResult res = NavTextParser.parseAccessibilityWithDiag(
                app, hints, now, Calendar.getInstance());
        TbtSnapshot snap = res.snapshot;
        boolean hasSignal = snap != null && snap.hasGuidanceSignal();

        StringBuilder diag = new StringBuilder();
        diag.append(app.displayName).append(" (").append(pkg).append(") ")
                .append(trigger).append(' ').append(winW).append('x').append(winH)
                .append(" nodes=").append(hints.size())
                .append(" -> ").append(hasSignal ? snap.rawSummary : "미인식(" + res.reason + ")");

        int sampleCount = 0;
        for (ViewNodeHint h : hints) {
            if (sampleCount >= 16) {
                break;
            }
            if (h.text.isEmpty() && h.contentDescription.isEmpty() && !h.isImage) {
                continue;
            }
            diag.append(sampleCount == 0 ? '\n' : " | ");
            String shortId = shortViewId(h.viewId);
            diag.append('@').append(h.leftPx).append(',').append(h.topPx);
            if (!shortId.isEmpty()) {
                diag.append('[').append(shortId).append(']');
            }
            if (h.isImage && h.text.isEmpty() && h.contentDescription.isEmpty()) {
                diag.append("IMG(").append(h.screenWidth()).append('x').append(h.screenHeight()).append(')');
            } else {
                if (!h.text.isEmpty()) {
                    diag.append('"').append(truncate(h.text, 24)).append('"');
                }
                if (!h.contentDescription.isEmpty() && !h.contentDescription.equals(h.text)) {
                    diag.append("(desc:").append(truncate(h.contentDescription, 20)).append(')');
                }
            }
            sampleCount++;
        }

        return new WindowCapture(app, pkg, isCompactOverlay, winW, winH, winRect, hints, res, diag.toString());
    }

    private void handleAppCaptures(NavApp app, List<WindowCapture> list, long now) {
        WindowCapture primary = null;
        TbtSnapshot mergedSnap = null;
        boolean primaryTurnExplicit = false;

        for (WindowCapture wc : list) {
            TbtSnapshot s = wc.result.snapshot;
            if (s == null || !s.hasGuidanceSignal()) {
                continue;
            }
            if (primary == null) {
                primary = wc;
                mergedSnap = s;
                primaryTurnExplicit = wc.result.turnTypeExplicit;
            } else {
                mergedSnap = mergeWindowSnapshots(mergedSnap, primaryTurnExplicit, s, wc.result.turnTypeExplicit);
                if (wc.result.turnTypeExplicit && !primaryTurnExplicit) {
                    primaryTurnExplicit = true;
                }
                if (wc.result.primaryDistHint != null && primary.result.primaryDistHint == null) {
                    primary = wc;
                }
            }
        }

        if (primary == null || mergedSnap == null) {
            return;
        }

        boolean needPrimaryVisual = !primaryTurnExplicit;
        boolean needNextVisual = mergedSnap.nextTurnDistanceM > 0 && mergedSnap.nextTurnType < 0;

        if (needPrimaryVisual || needNextVisual) {
            // Apply fresh visual cache if same app, recent, and maneuver distance did not jump up sharply.
            boolean cacheFresh = visualApp == app
                    && (now - visualUpdatedAtMs) <= VISUAL_CACHE_TTL_MS
                    && (mergedSnap.turnDistanceM <= 0 || visualPrimaryDistM <= 0
                    || mergedSnap.turnDistanceM <= visualPrimaryDistM + 80);
            if (cacheFresh) {
                mergedSnap = applyVisualTurns(mergedSnap,
                        needPrimaryVisual ? visualPrimaryTurn : -1,
                        needNextVisual ? visualNextTurn : -1);
            }

            Rect primaryIconRect = needPrimaryVisual
                    ? findIconRectNear(primary.hints, primary.result.primaryDistHint, primary.winRect, false)
                    : null;
            Rect nextIconRect = needNextVisual
                    ? findIconRectNear(primary.hints, primary.result.nextDistHint, primary.winRect, true)
                    : null;

            if (Build.VERSION.SDK_INT >= 30
                    && !screenshotInFlight
                    && (now - lastScreenshotReqMs) >= SCREENSHOT_MIN_INTERVAL_MS
                    && (primaryIconRect != null || nextIconRect != null)) {
                requestVisualClassification(app, mergedSnap, primaryIconRect, nextIconRect, now);
            }
        }

        BridgeStateStore.get().updateTbt(mergedSnap);
    }

    private static TbtSnapshot mergeWindowSnapshots(TbtSnapshot a, boolean aExplicit,
                                                    TbtSnapshot b, boolean bExplicit) {
        int turnType = a.turnType;
        String label = a.maneuverLabel;
        if (!aExplicit && bExplicit && b.turnType >= 0) {
            turnType = b.turnType;
            label = b.maneuverLabel;
        } else if (turnType < 0 && b.turnType >= 0) {
            turnType = b.turnType;
            label = b.maneuverLabel;
        }
        int turnDist = a.turnDistanceM > 0 ? a.turnDistanceM : b.turnDistanceM;
        String road = !a.roadName.isEmpty() ? a.roadName : b.roadName;
        int nextType = a.nextTurnType >= 0 ? a.nextTurnType : b.nextTurnType;
        int nextDist = a.nextTurnDistanceM > 0 ? a.nextTurnDistanceM : b.nextTurnDistanceM;
        int remDist = a.remainingDistanceM > 0 ? a.remainingDistanceM : b.remainingDistanceM;
        int remTime = a.remainingTimeS > 0 ? a.remainingTimeS : b.remainingTimeS;
        long ts = Math.max(a.capturedAtMs, b.capturedAtMs);
        String summary = buildSummaryKo(a.sourceApp, turnType, turnDist, road, label, remDist, remTime);
        return new TbtSnapshot(a.sourceApp, a.captureMethod, turnType, turnDist, road, label,
                nextType, nextDist, remDist, remTime, ts, summary);
    }

    private static TbtSnapshot applyVisualTurns(TbtSnapshot base, int vPrimary, int vNext) {
        int turn = vPrimary >= 0 ? vPrimary : base.turnType;
        String label = vPrimary >= 0 ? TbtSnapshot.turnLabelKo(vPrimary) : base.maneuverLabel;
        int nextTurn = vNext >= 0 ? vNext : base.nextTurnType;
        if (turn == base.turnType && nextTurn == base.nextTurnType && label.equals(base.maneuverLabel)) {
            return base;
        }
        String summary = buildSummaryKo(base.sourceApp, turn, base.turnDistanceM,
                base.roadName, label, base.remainingDistanceM, base.remainingTimeS);
        return new TbtSnapshot(
                base.sourceApp, base.captureMethod, turn, base.turnDistanceM,
                base.roadName, label, nextTurn, base.nextTurnDistanceM,
                base.remainingDistanceM, base.remainingTimeS, base.capturedAtMs, summary
        );
    }

    private static String buildSummaryKo(NavApp app, int turnType, int turnDistM, String roadName,
                                         String maneuverLabel, int remDistM, int remTimeS) {
        StringBuilder sb = new StringBuilder();
        sb.append('[').append(app.displayName).append("] ");
        if (turnDistM > 0) {
            sb.append(NavTextParser.formatDist(turnDistM)).append(' ');
        }
        if (maneuverLabel != null && !maneuverLabel.isEmpty()) {
            sb.append(maneuverLabel);
        } else if (turnType >= 0) {
            sb.append(TbtSnapshot.turnLabelKo(turnType));
        }
        if (roadName != null && !roadName.isEmpty()) {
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
                sb.append(NavTextParser.formatDist(remDistM));
            }
            sb.append(')');
        }
        return sb.toString();
    }

    private static Rect findIconRectNear(List<ViewNodeHint> hints, ViewNodeHint distHint,
                                         Rect winRect, boolean isNext) {
        if (distHint == null || distHint.screenWidth() <= 0 || distHint.screenHeight() <= 0) {
            return null;
        }
        ViewNodeHint bestImg = null;
        int bestScore = Integer.MAX_VALUE;
        for (ViewNodeHint h : hints) {
            if (h == null || !h.isImage) {
                continue;
            }
            int iw = h.screenWidth();
            int ih = h.screenHeight();
            if (iw < 24 || iw > 340 || ih < 24 || ih > 340) {
                continue;
            }
            float aspect = iw / (float) Math.max(1, ih);
            if (aspect < 0.45f || aspect > 2.2f) {
                continue;
            }
            if (h.screenRight > distHint.screenLeft + 28 || h.screenLeft < distHint.screenLeft - 360) {
                continue;
            }
            if (h.screenBottom < distHint.screenTop - 45 || h.screenTop > distHint.screenBottom + 65) {
                continue;
            }
            int dx = Math.max(0, distHint.screenLeft - h.screenRight);
            String idLow = h.viewId.toLowerCase(Locale.ROOT);
            boolean likelyTurn = idLow.contains("turn") || idLow.contains("tbt") || idLow.contains("arrow")
                    || idLow.contains("icon") || idLow.contains("dir") || idLow.contains("guide")
                    || idLow.contains("img");
            int score = dx + (likelyTurn ? 0 : 120);
            if (score < bestScore) {
                bestScore = score;
                bestImg = h;
            }
        }
        if (bestImg != null) {
            return new Rect(bestImg.screenLeft, bestImg.screenTop, bestImg.screenRight, bestImg.screenBottom);
        }
        // Fallback synthetic square box immediately left of the distance text, clamped to window bounds.
        int distH = Math.max(24, distHint.screenHeight());
        int size = isNext
                ? Math.max(48, Math.min(120, Math.round(distH * 1.35f)))
                : Math.max(76, Math.min(180, Math.round(distH * 1.55f)));
        int right = distHint.screenLeft - 8;
        int left = Math.max(winRect.left + 8, right - size);
        int top = Math.max(winRect.top + 8, distHint.screenTop - 8);
        int bottom = Math.min(winRect.bottom - 8, top + size);
        if (right - left < 24 || bottom - top < 24) {
            return null;
        }
        return new Rect(left, top, right, bottom);
    }

    private void requestVisualClassification(final NavApp app, final TbtSnapshot baseSnap,
                                             final Rect primaryRect, final Rect nextRect,
                                             final long reqMs) {
        if (Build.VERSION.SDK_INT < 30) {
            return;
        }
        screenshotInFlight = true;
        lastScreenshotReqMs = reqMs;
        takeScreenshot(Display.DEFAULT_DISPLAY, screenshotExecutor, new TakeScreenshotCallback() {
            @Override
            public void onSuccess(ScreenshotResult sr) {
                HardwareBuffer hb = null;
                Bitmap hwBmp = null;
                Bitmap softBmp = null;
                try {
                    hb = sr.getHardwareBuffer();
                    ColorSpace cs = sr.getColorSpace();
                    hwBmp = Bitmap.wrapHardwareBuffer(hb, cs);
                    if (hwBmp == null) {
                        return;
                    }
                    softBmp = hwBmp.copy(Bitmap.Config.ARGB_8888, false);
                    if (softBmp == null) {
                        return;
                    }
                    TurnIconClassifier.Result pRes = primaryRect != null
                            ? classifyCrop(softBmp, primaryRect) : null;
                    TurnIconClassifier.Result nRes = nextRect != null
                            ? classifyCrop(softBmp, nextRect) : null;

                    int pTurn = (pRes != null && pRes.turnType >= 0) ? pRes.turnType : -1;
                    int nTurn = (nRes != null && nRes.turnType >= 0) ? nRes.turnType : -1;

                    if (pTurn >= 0 || nTurn >= 0) {
                        visualApp = app;
                        if (pTurn >= 0) {
                            visualPrimaryTurn = pTurn;
                        }
                        if (nTurn >= 0) {
                            visualNextTurn = nTurn;
                        }
                        visualPrimaryDistM = baseSnap.turnDistanceM;
                        visualUpdatedAtMs = System.currentTimeMillis();
                        TbtSnapshot updated = applyVisualTurns(baseSnap, pTurn, nTurn);
                        BridgeStateStore.get().updateTbt(updated);
                    }
                    String diag = "primary=" + (pRes == null ? "-" : (pRes.turnType + "(" + pRes.debug + ")"))
                            + " | next=" + (nRes == null ? "-" : (nRes.turnType + "(" + nRes.debug + ")"));
                    BridgeStateStore.get().setA11yVisualDiag(diag);
                } catch (Throwable t) {
                    BridgeStateStore.get().setA11yVisualDiag("err:" + t.getClass().getSimpleName());
                } finally {
                    if (softBmp != null && !softBmp.isRecycled()) {
                        softBmp.recycle();
                    }
                    if (hwBmp != null && !hwBmp.isRecycled()) {
                        hwBmp.recycle();
                    }
                    if (hb != null) {
                        try {
                            hb.close();
                        } catch (Throwable ignored) {
                        }
                    }
                    screenshotInFlight = false;
                }
            }

            @Override
            public void onFailure(int errorCode) {
                screenshotInFlight = false;
                long now = System.currentTimeMillis();
                if (now - lastScreenshotErrDiagMs >= 4000L) {
                    lastScreenshotErrDiagMs = now;
                    if (errorCode == ERROR_TAKE_SCREENSHOT_NO_ACCESSIBILITY_ACCESS) {
                        BridgeStateStore.get().setA11yVisualDiag(
                                "회전 아이콘 인식 대기: 설정에서 접근성 서비스를 껐다 켜주세요 (err=2)");
                    } else if (errorCode != ERROR_TAKE_SCREENSHOT_INTERVAL_TIME_SHORT) {
                        BridgeStateStore.get().setA11yVisualDiag("스크린샷 실패 (err=" + errorCode + ")");
                    }
                }
            }
        });
    }

    private static TurnIconClassifier.Result classifyCrop(Bitmap bmp, Rect rect) {
        int bw = bmp.getWidth();
        int bh = bmp.getHeight();
        int left = Math.max(0, Math.min(bw - 1, rect.left));
        int top = Math.max(0, Math.min(bh - 1, rect.top));
        int right = Math.max(left, Math.min(bw, rect.right));
        int bottom = Math.max(top, Math.min(bh, rect.bottom));
        int cw = right - left;
        int ch = bottom - top;
        if (cw < 12 || ch < 12) {
            return new TurnIconClassifier.Result(-1, "crop_small:" + cw + "x" + ch);
        }
        int[] pixels = new int[cw * ch];
        bmp.getPixels(pixels, 0, cw, left, top, cw, ch);
        return TurnIconClassifier.classifyArgb(pixels, cw, ch);
    }

    private void collectHints(AccessibilityNodeInfo node, List<ViewNodeHint> out,
                              int winLeft, int winTop, int winW, int winH, int screenH, int depth) {
        if (node == null || out.size() >= MAX_NODES || depth > MAX_DEPTH) {
            return;
        }
        CharSequence textCs = node.getText();
        CharSequence descCs = node.getContentDescription();
        String viewId = node.getViewIdResourceName() != null ? node.getViewIdResourceName() : "";
        String className = node.getClassName() != null ? node.getClassName().toString() : "";
        boolean isImage = className.contains("ImageView") || className.contains("Image");
        String text = textCs != null ? textCs.toString().trim() : "";
        String desc = descCs != null ? descCs.toString().trim() : "";
        if (Build.VERSION.SDK_INT >= 30) {
            CharSequence stateCs = node.getStateDescription();
            if (stateCs != null) {
                String stateDesc = stateCs.toString().trim();
                if (!stateDesc.isEmpty() && !stateDesc.equals(text) && !stateDesc.equals(desc)) {
                    desc = desc.isEmpty() ? stateDesc : (desc + " " + stateDesc);
                }
            }
        }

        Rect bounds = new Rect();
        node.getBoundsInScreen(bounds);
        int bw = Math.max(0, bounds.width());
        int bh = Math.max(0, bounds.height());
        boolean keepIconImage = isImage && bw >= 24 && bw <= 360 && bh >= 24 && bh <= 360;

        if (!text.isEmpty() || !desc.isEmpty() || (isImage && !viewId.isEmpty()) || keepIconImage) {
            out.add(new ViewNodeHint(
                    viewId, text, desc, isImage,
                    bounds.left - winLeft, bounds.top - winTop,
                    winW, winH, screenH,
                    bounds.left, bounds.top, bounds.right, bounds.bottom
            ));
        }
        int childCount = node.getChildCount();
        for (int i = 0; i < childCount && out.size() < MAX_NODES; i++) {
            AccessibilityNodeInfo child = null;
            try {
                child = node.getChild(i);
                if (child != null) {
                    collectHints(child, out, winLeft, winTop, winW, winH, screenH, depth + 1);
                }
            } finally {
                safeRecycle(child);
            }
        }
    }

    private static void safeRecycle(AccessibilityNodeInfo node) {
        if (node == null) {
            return;
        }
        try {
            node.recycle();
        } catch (Throwable ignored) {
        }
    }

    private static String shortViewId(String viewId) {
        if (viewId == null || viewId.isEmpty()) {
            return "";
        }
        int slash = viewId.lastIndexOf('/');
        return (slash >= 0 && slash + 1 < viewId.length()) ? viewId.substring(slash + 1) : viewId;
    }

    private static String truncate(String s, int max) {
        if (s == null) {
            return "";
        }
        String flat = s.replace('\n', ' ').replace('\r', ' ').trim();
        return flat.length() <= max ? flat : flat.substring(0, max) + "…";
    }

    @Override
    public void onInterrupt() {
        // No-op.
    }
}
