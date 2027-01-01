package com.lxxnatic.tbtassist;

import android.graphics.Bitmap;

import com.lxxnatic.tbtassist.Models.BridgeStatus;
import com.lxxnatic.tbtassist.Models.MediaSnapshot;
import com.lxxnatic.tbtassist.Models.NavApp;
import com.lxxnatic.tbtassist.Models.NavPriority;
import com.lxxnatic.tbtassist.Models.TbtSnapshot;

import java.text.SimpleDateFormat;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.concurrent.CopyOnWriteArraySet;
import java.util.Date;
import java.util.Deque;
import java.util.List;
import java.util.Locale;

public final class BridgeStateStore {
    public interface Listener {
        void onStateChanged();
    }

    private static final int MAX_LOGS = 60;
    private static final long DISCOVERY_TTL_MS = 30_000L;
    private static final BridgeStateStore INSTANCE = new BridgeStateStore();

    public static BridgeStateStore get() {
        return INSTANCE;
    }

    private final NavPriorityArbitrator arbitrator = new NavPriorityArbitrator();
    private final CopyOnWriteArraySet<Listener> listeners = new CopyOnWriteArraySet<>();
    private final Deque<String> logs = new ArrayDeque<>();
    private final SimpleDateFormat timeFmt = new SimpleDateFormat("HH:mm:ss", Locale.US);

    private volatile boolean serviceRunning = false;
    private volatile String discoveredIp = "";
    private volatile long discoveredAtMs = 0L;
    private volatile String lastTbtResult = "대기";
    private volatile long lastTbtSentMs = 0L;
    private volatile String lastMediaResult = "대기";
    private volatile long lastMediaSentMs = 0L;
    private volatile String lastPingResult = "";
    private volatile String notifDiag = "아직 수집된 내비 알림 없음";
    private volatile String a11yFullDiag = "";
    private volatile String a11yOverlayDiag = "";
    private volatile String a11yVisualDiag = "";
    private volatile String mediaDiag = "아직 감지된 미디어 없음";
    private volatile String autoStartDiag = "대기";
    private volatile MediaSnapshot media = null;
    private volatile Bitmap mediaPreviewBitmap = null;
    private volatile Runnable wakeCallback = null;

    private BridgeStateStore() {}

    public void addListener(Listener l) {
        listeners.add(l);
    }

    public void removeListener(Listener l) {
        listeners.remove(l);
    }

    public void setWakeCallback(Runnable wake) {
        this.wakeCallback = wake;
    }

    private void notifyChanged(boolean wakeNetwork) {
        if (wakeNetwork) {
            Runnable wake = this.wakeCallback;
            if (wake != null) {
                wake.run();
            }
        }
        for (Listener l : listeners) {
            l.onStateChanged();
        }
    }

    public void setServiceRunning(boolean running) {
        this.serviceRunning = running;
        addLog(running ? "전송 서비스 시작" : "전송 서비스 중지");
        notifyChanged(false);
    }

    public boolean isServiceRunning() {
        return serviceRunning;
    }

    public void updateTbt(TbtSnapshot snapshot) {
        if (snapshot == null) {
            return;
        }
        arbitrator.update(snapshot);
        notifyChanged(true);
    }

    public void clearTbtSlot(NavApp app, String slot) {
        arbitrator.clearSlot(app, slot);
        notifyChanged(true);
    }

    public void updateMedia(MediaSnapshot snapshot, Bitmap preview) {
        this.media = snapshot;
        if (preview != null || snapshot == null || snapshot.artBase64.isEmpty()) {
            this.mediaPreviewBitmap = preview;
        }
        notifyChanged(true);
    }

    public Bitmap getMediaPreviewBitmap() {
        return mediaPreviewBitmap;
    }

    public MediaSnapshot getMedia() {
        return media;
    }

    public TbtSnapshot getActiveTbt(NavPriority priority, long nowMs) {
        return arbitrator.selectActive(priority, nowMs);
    }

    public void updateDiscoveredIp(String ip, long nowMs) {
        if (ip == null || ip.trim().isEmpty()) {
            return;
        }
        String clean = ip.trim();
        boolean changed = !clean.equals(this.discoveredIp);
        this.discoveredIp = clean;
        this.discoveredAtMs = nowMs;
        if (changed) {
            addLog("comma 자동 탐색: " + clean);
            notifyChanged(true);
        }
    }

    public String resolveTargetIp(AppConfig config, long nowMs) {
        if (config.isAutoDiscover() && !discoveredIp.isEmpty() && (nowMs - discoveredAtMs) <= DISCOVERY_TTL_MS) {
            return discoveredIp;
        }
        return config.getManualIp();
    }

    public String resolveIpSource(AppConfig config, long nowMs) {
        if (config.isAutoDiscover() && !discoveredIp.isEmpty() && (nowMs - discoveredAtMs) <= DISCOVERY_TTL_MS) {
            return "자동 탐색";
        }
        if (!config.getManualIp().isEmpty()) {
            return "수동 IP";
        }
        return "미연결";
    }

    public void recordTbtSend(String result, long nowMs) {
        this.lastTbtResult = result;
        this.lastTbtSentMs = nowMs;
        notifyChanged(false);
    }

    public void recordMediaSend(String result, long nowMs) {
        this.lastMediaResult = result;
        this.lastMediaSentMs = nowMs;
        notifyChanged(false);
    }

    public void recordPingResult(String result) {
        this.lastPingResult = result;
        addLog(result);
        notifyChanged(false);
    }

    public void setNotifDiag(String diag) {
        if (diag == null || diag.isEmpty()) {
            return;
        }
        this.notifDiag = "[" + timeFmt.format(new Date()) + "] " + diag;
        notifyChanged(false);
    }

    public void setA11yDiag(String diag) {
        setA11yFullDiag(diag);
    }

    public void setA11yFullDiag(String diag) {
        if (diag == null || diag.isEmpty()) {
            return;
        }
        this.a11yFullDiag = "[" + timeFmt.format(new Date()) + "] " + diag;
        notifyChanged(false);
    }

    public void setA11yOverlayDiag(String diag) {
        if (diag == null || diag.isEmpty()) {
            return;
        }
        this.a11yOverlayDiag = "[" + timeFmt.format(new Date()) + "] " + diag;
        notifyChanged(false);
    }

    public void setA11yVisualDiag(String diag) {
        if (diag == null || diag.isEmpty()) {
            return;
        }
        this.a11yVisualDiag = "[" + timeFmt.format(new Date()) + "] " + diag;
        notifyChanged(false);
    }

    private String formatA11yDiag() {
        if (a11yFullDiag.isEmpty() && a11yOverlayDiag.isEmpty() && a11yVisualDiag.isEmpty()) {
            return "아직 수집된 접근성 화면 없음";
        }
        StringBuilder sb = new StringBuilder(512);
        if (!a11yFullDiag.isEmpty()) {
            sb.append("(전체화면)\n").append(a11yFullDiag);
        }
        if (!a11yOverlayDiag.isEmpty()) {
            if (sb.length() > 0) {
                sb.append('\n');
            }
            sb.append("(오버레이)\n").append(a11yOverlayDiag);
        }
        if (!a11yVisualDiag.isEmpty()) {
            if (sb.length() > 0) {
                sb.append('\n');
            }
            sb.append("(아이콘인식) ").append(a11yVisualDiag);
        }
        return sb.toString();
    }

    public void setMediaDiag(String diag) {
        if (diag == null || diag.isEmpty()) {
            return;
        }
        this.mediaDiag = "[" + timeFmt.format(new Date()) + "] " + diag;
        notifyChanged(false);
    }

    public void setAutoStartDiag(String diag) {
        if (diag == null || diag.isEmpty()) {
            return;
        }
        if (diag.equals(this.autoStartDiag)) {
            return;
        }
        this.autoStartDiag = diag;
        notifyChanged(false);
    }

    public String getAutoStartDiag() {
        return autoStartDiag;
    }

    public void addLog(String message) {
        if (message == null || message.isEmpty()) {
            return;
        }
        String line;
        synchronized (logs) {
            String ts = timeFmt.format(new Date());
            line = "[" + ts + "] " + message;
            logs.addFirst(line);
            while (logs.size() > MAX_LOGS) {
                logs.removeLast();
            }
        }
    }

    public void notifySettingsChanged() {
        notifyChanged(true);
    }

    public BridgeStatus snapshot(AppConfig config, long nowMs) {
        List<String> logCopy;
        synchronized (logs) {
            logCopy = new ArrayList<>(logs);
        }
        NavPriority priority = config.getPriority();
        return new BridgeStatus(
                serviceRunning,
                resolveTargetIp(config, nowMs),
                resolveIpSource(config, nowMs),
                arbitrator.isAppActive(NavApp.TMAP, nowMs),
                arbitrator.isAppActive(NavApp.NAVER_MAP, nowMs),
                arbitrator.selectActive(priority, nowMs),
                media,
                lastTbtResult,
                lastTbtSentMs,
                lastMediaResult,
                lastMediaSentMs,
                lastPingResult,
                notifDiag,
                formatA11yDiag(),
                mediaDiag,
                logCopy
        );
    }

    public String buildDiagnosticsReport(AppConfig config, long nowMs) {
        BridgeStatus st = snapshot(config, nowMs);
        StringBuilder sb = new StringBuilder(2048);
        sb.append("=== LXXNA TBT Assist v1.0.3 진단 ===\n");
        sb.append("서비스: ").append(st.serviceRunning ? "실행 중" : "중지됨")
                .append(" | IP: ").append(st.targetIp.isEmpty() ? "(없음)" : st.targetIp)
                .append(" (").append(st.ipSource).append(")\n");
        sb.append("자동 시작 상태: ").append(autoStartDiag).append('\n');
        sb.append("설정: TBT=").append(config.isTbtEnabled() ? "ON" : "OFF")
                .append(", 미디어=").append(config.isMediaEnabled() ? "ON" : "OFF")
                .append(", 자동시작=").append(config.isAutoStartEnabled() ? "ON" : "OFF")
                .append(", 우선순위=").append(config.getPriority().displayName).append('\n');
        sb.append("활성 내비: 티맵=").append(st.tmapActive ? "ON" : "OFF")
                .append(", 네이버=").append(st.naverActive ? "ON" : "OFF").append('\n');
        if (st.activeTbt != null) {
            sb.append("활성 TBT: ").append(st.activeTbt.rawSummary)
                    .append(" (method=").append(st.activeTbt.captureMethod)
                    .append(", type=").append(st.activeTbt.turnType)
                    .append(", dist=").append(st.activeTbt.turnDistanceM).append("m)\n");
        } else {
            sb.append("활성 TBT: 없음\n");
        }
        sb.append("TBT 전송 결과: ").append(st.lastTbtResult).append('\n');
        if (st.media != null && st.media.hasContent()) {
            sb.append("미디어: ").append(st.media.packageName)
                    .append(" | ").append(st.media.title).append(" - ").append(st.media.artist)
                    .append(" | artChars=").append(st.media.artBase64.length())
                    .append(" | src=").append(st.media.artSource).append('\n');
        } else {
            sb.append("미디어: 없음\n");
        }
        sb.append("미디어 전송 결과: ").append(st.lastMediaResult).append('\n');
        if (!st.lastPingResult.isEmpty()) {
            sb.append("연결 테스트: ").append(st.lastPingResult).append('\n');
        }
        sb.append("\n[접근성 TBT 수집]\n").append(st.a11yDiag).append('\n');
        sb.append("\n[알림 TBT 수집]\n").append(st.notifDiag).append('\n');
        sb.append("\n[미디어 커버 진단]\n").append(st.mediaDiag).append('\n');
        sb.append("\n[최근 로그]\n");
        for (String line : st.logs) {
            sb.append(line).append('\n');
        }
        return sb.toString();
    }
}
