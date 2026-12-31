package com.lxxnatic.tbtassist;

import android.accessibilityservice.AccessibilityService;
import android.graphics.Rect;
import android.os.Handler;
import android.os.Looper;
import android.util.DisplayMetrics;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import android.view.accessibility.AccessibilityWindowInfo;

import com.lxxnatic.tbtassist.Models.NavApp;
import com.lxxnatic.tbtassist.Models.TbtSnapshot;
import com.lxxnatic.tbtassist.Models.ViewNodeHint;

import java.util.ArrayList;
import java.util.Calendar;
import java.util.List;

/**
 * AccessibilityService scoped strictly to TMAP and Naver Map.
 * Scans interactive windows (including floating mini-TBT overlays) and polls every second
 * while a nav app is visible so Canvas/Compose updates never get missed.
 */
public class LxxnaNavAccessibilityService extends AccessibilityService {
    private static final long THROTTLE_MS = 350L;
    private static final long POLL_INTERVAL_MS = 1000L;
    private static final long DIAG_THROTTLE_MS = 1500L;
    private static final int MAX_NODES = 400;
    private static final int MAX_DEPTH = 36;

    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private AppConfig config;
    private volatile boolean serviceConnected = false;
    private long lastScanMs = 0L;
    private long lastDiagMs = 0L;
    private String lastDiagKey = "";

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

    @Override
    protected void onServiceConnected() {
        super.onServiceConnected();
        config = new AppConfig(this);
        serviceConnected = true;
        BridgeStateStore.get().addLog("접근성 보조 서비스 연결됨 (티맵/네이버지도 전용)");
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

        int matchedNavWindows = 0;
        boolean parsedAny = false;
        StringBuilder diagBuf = new StringBuilder();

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
                    matchedNavWindows++;
                    boolean ok = processNavRoot(app, pkg, root, screenH, now, trigger, diagBuf);
                    if (ok) {
                        parsedAny = true;
                    }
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

        if (matchedNavWindows == 0) {
            AccessibilityNodeInfo root = null;
            try {
                root = getRootInActiveWindow();
                if (root != null && root.getPackageName() != null) {
                    String pkg = root.getPackageName().toString();
                    NavApp app = NavApp.fromPackage(pkg);
                    if (app != null) {
                        matchedNavWindows++;
                        parsedAny = processNavRoot(app, pkg, root, screenH, now, trigger, diagBuf);
                    }
                }
            } catch (Throwable ignored) {
            } finally {
                safeRecycle(root);
            }
        }

        if (matchedNavWindows > 0 && diagBuf.length() > 0) {
            String key = (parsedAny ? "ok" : "fail") + ":" + matchedNavWindows;
            if (!key.equals(lastDiagKey) || now - lastDiagMs >= DIAG_THROTTLE_MS) {
                lastDiagKey = key;
                lastDiagMs = now;
                BridgeStateStore.get().setA11yDiag(diagBuf.toString());
            }
        }
    }

    private boolean processNavRoot(NavApp app, String pkg, AccessibilityNodeInfo root,
                                   int screenH, long now, String trigger, StringBuilder diagBuf) {
        Rect winRect = new Rect();
        root.getBoundsInScreen(winRect);
        int winLeft = winRect.left;
        int winTop = winRect.top;
        int winW = Math.max(1, winRect.width());
        int winH = Math.max(1, winRect.height());

        List<ViewNodeHint> hints = new ArrayList<>();
        collectHints(root, hints, winLeft, winTop, winW, winH, screenH, 0);
        NavTextParser.ParseResult res = NavTextParser.parseAccessibilityWithDiag(
                app, hints, now, Calendar.getInstance());
        TbtSnapshot snap = res.snapshot;
        boolean hasSignal = snap != null && snap.hasGuidanceSignal();

        if (diagBuf.length() > 0) {
            diagBuf.append('\n');
        }
        diagBuf.append(app.displayName).append(" (").append(pkg).append(") ")
                .append(trigger).append(' ').append(winW).append('x').append(winH)
                .append(" nodes=").append(hints.size())
                .append(" -> ").append(hasSignal ? snap.rawSummary : "미인식(" + res.reason + ")");
        int sampleCount = 0;
        for (ViewNodeHint h : hints) {
            if (sampleCount >= 10) {
                break;
            }
            if (h.text.isEmpty() && h.contentDescription.isEmpty()) {
                continue;
            }
            if (sampleCount == 0) {
                diagBuf.append('\n');
            } else {
                diagBuf.append(" | ");
            }
            String shortId = shortViewId(h.viewId);
            diagBuf.append('@').append(h.leftPx).append(',').append(h.topPx);
            if (!shortId.isEmpty()) {
                diagBuf.append('[').append(shortId).append(']');
            }
            if (!h.text.isEmpty()) {
                diagBuf.append('"').append(truncate(h.text, 24)).append('"');
            }
            if (!h.contentDescription.isEmpty() && !h.contentDescription.equals(h.text)) {
                diagBuf.append("(desc:").append(truncate(h.contentDescription, 20)).append(')');
            }
            sampleCount++;
        }

        if (hasSignal) {
            BridgeStateStore.get().updateTbt(snap);
            return true;
        }
        return false;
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

        if (!text.isEmpty() || !desc.isEmpty() || (isImage && !viewId.isEmpty())) {
            Rect bounds = new Rect();
            node.getBoundsInScreen(bounds);
            out.add(new ViewNodeHint(
                    viewId, text, desc, isImage,
                    bounds.left - winLeft, bounds.top - winTop,
                    winW, winH, screenH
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
