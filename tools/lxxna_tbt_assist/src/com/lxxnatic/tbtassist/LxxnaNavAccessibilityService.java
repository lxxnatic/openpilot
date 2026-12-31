package com.lxxnatic.tbtassist;

import android.accessibilityservice.AccessibilityService;
import android.graphics.Rect;
import android.util.DisplayMetrics;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;

import com.lxxnatic.tbtassist.Models.NavApp;
import com.lxxnatic.tbtassist.Models.TbtSnapshot;
import com.lxxnatic.tbtassist.Models.ViewNodeHint;

import java.util.ArrayList;
import java.util.Calendar;
import java.util.List;

/**
 * Optional foreground AccessibilityService scoped strictly to TMAP and Naver Map.
 * Reads visible top TBT banners and bottom ETA summaries to enrich TBT fidelity when the nav app is on screen.
 */
public class LxxnaNavAccessibilityService extends AccessibilityService {
    private static final long THROTTLE_MS = 400L;
    private static final int MAX_NODES = 160;

    private long lastScanMs = 0L;

    @Override
    protected void onServiceConnected() {
        super.onServiceConnected();
        BridgeStateStore.get().addLog("접근성 보조 서비스 연결됨 (티맵/네이버지도 전용)");
    }

    @Override
    public void onAccessibilityEvent(AccessibilityEvent event) {
        if (event == null || event.getPackageName() == null) {
            return;
        }
        NavApp app = NavApp.fromPackage(event.getPackageName().toString());
        if (app == null) {
            return;
        }
        long now = System.currentTimeMillis();
        if (now - lastScanMs < THROTTLE_MS) {
            return;
        }
        lastScanMs = now;

        AccessibilityNodeInfo root = null;
        try {
            root = getRootInActiveWindow();
            if (root == null) {
                return;
            }
            DisplayMetrics dm = getResources().getDisplayMetrics();
            int screenH = dm != null ? dm.heightPixels : 2400;
            List<ViewNodeHint> hints = new ArrayList<>();
            collectHints(root, hints, screenH, 0);
            TbtSnapshot snap = NavTextParser.parseAccessibility(app, hints, now, Calendar.getInstance());
            if (snap != null && snap.hasGuidanceSignal()) {
                BridgeStateStore.get().updateTbt(snap);
            }
        } catch (Throwable ignored) {
            // Ignore transient window transitions.
        } finally {
            if (root != null) {
                try {
                    root.recycle();
                } catch (Throwable ignored) {
                }
            }
        }
    }

    private void collectHints(AccessibilityNodeInfo node, List<ViewNodeHint> out, int screenH, int depth) {
        if (node == null || out.size() >= MAX_NODES || depth > 14) {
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
            out.add(new ViewNodeHint(viewId, text, desc, isImage, bounds.top, screenH));
        }
        int childCount = node.getChildCount();
        for (int i = 0; i < childCount && out.size() < MAX_NODES; i++) {
            AccessibilityNodeInfo child = node.getChild(i);
            if (child != null) {
                try {
                    collectHints(child, out, screenH, depth + 1);
                } finally {
                    try {
                        child.recycle();
                    } catch (Throwable ignored) {
                    }
                }
            }
        }
    }

    @Override
    public void onInterrupt() {
        // No-op.
    }
}
