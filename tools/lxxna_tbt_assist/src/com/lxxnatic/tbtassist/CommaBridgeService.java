package com.lxxnatic.tbtassist;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.IBinder;

import com.lxxnatic.tbtassist.Models.MediaSnapshot;
import com.lxxnatic.tbtassist.Models.NavApp;
import com.lxxnatic.tbtassist.Models.TbtSnapshot;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.HttpURLConnection;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Foreground service discovering comma via UDP 7705 and pushing TBT (HTTP 7713 / UDP 7706 fallback)
 * and phone media metadata + album art (HTTP 7000 /phone/media).
 */
public class CommaBridgeService extends Service {
    public static final String ACTION_START = "com.lxxnatic.tbtassist.START";
    public static final String ACTION_AUTO_START = "com.lxxnatic.tbtassist.AUTO_START";
    public static final String ACTION_STOP = "com.lxxnatic.tbtassist.STOP";
    public static final String ACTION_TEST_TBT = "com.lxxnatic.tbtassist.TEST_TBT";
    public static final String ACTION_TEST_CONNECTION = "com.lxxnatic.tbtassist.TEST_CONNECTION";

    private static final String CHANNEL_ID = "lxxna_bridge_channel";
    private static final int NOTIF_ID = 4101;
    private static final int DISCOVERY_PORT = 7705;
    private static final int UDP_TBT_PORT = 7706;
    private static final int HTTP_NAVI_PORT = 7713;
    private static final int HTTP_MEDIA_PORT = 7000;
    private static final long IDLE_HEALTH_AFTER_MS = 30_000L;
    private static final long IDLE_HEALTH_INTERVAL_MS = 20_000L;

    private static final class HttpResult {
        final int code;
        final String body;

        HttpResult(int code, String body) {
            this.code = code;
            this.body = body == null ? "" : body;
        }
    }

    private final AtomicBoolean running = new AtomicBoolean(false);
    private final Object wakeLockObj = new Object();
    private volatile boolean wakePending = false;
    private volatile boolean testTbtRequested = false;
    private volatile boolean testConnRequested = false;
    private volatile TbtSnapshot activeTestTbt = null;
    private volatile long activeTestTbtUntilMs = 0L;
    private volatile boolean startedByAuto = false;
    private volatile long lastCommaSeenMs = 0L;
    private volatile long netLostAtMs = 0L;
    private long lastIdleHealthCheckMs = 0L;
    private long lastNaviTimestampMs = 0L;

    private AppConfig config;
    private Thread discoveryThread;
    private Thread senderThread;
    private DatagramSocket discoverySocket;
    private WifiManager.MulticastLock multicastLock;

    private boolean sentActiveTbt = false;
    private String lastTbtKey = "";
    private long lastTbtPostMs = 0L;
    private String lastTbtIp = "";

    private boolean sentActiveMedia = false;
    private String lastMediaKey = "";
    private String lastMediaIp = "";
    private long lastMediaPostMs = 0L;
    private long nextMediaArtRetryMs = 0L;
    private long lastNotifUpdateMs = 0L;

    private synchronized long nextNaviTimestampMs(long nowMs) {
        long ts = Math.max(nowMs, lastNaviTimestampMs + 1L);
        lastNaviTimestampMs = ts;
        return ts;
    }

    @Override
    public void onCreate() {
        super.onCreate();
        this.config = new AppConfig(this);
        ensureChannel();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent != null ? intent.getAction() : ACTION_START;
        if (ACTION_STOP.equals(action)) {
            config.setServiceWanted(false);
            stopBridge(true);
            stopSelf();
            return START_NOT_STICKY;
        }
        if (ACTION_AUTO_START.equals(action)) {
            if (!running.get()) {
                startedByAuto = true;
                lastCommaSeenMs = System.currentTimeMillis();
                netLostAtMs = 0L;
                lastIdleHealthCheckMs = 0L;
                AutoStartManager.get().onBridgeServiceStarting(false);
                startBridge();
            } else {
                wakeSender();
            }
            return START_STICKY;
        }
        if (ACTION_TEST_TBT.equals(action)) {
            if (!running.get()) {
                startedByAuto = false;
                AutoStartManager.get().onBridgeServiceStarting(true);
                startBridge();
            }
            testTbtRequested = true;
            wakeSender();
            return START_STICKY;
        }
        if (ACTION_TEST_CONNECTION.equals(action)) {
            if (!running.get()) {
                startedByAuto = false;
                AutoStartManager.get().onBridgeServiceStarting(true);
                startBridge();
            }
            testConnRequested = true;
            wakeSender();
            return START_STICKY;
        }
        startedByAuto = false;
        config.setServiceWanted(true);
        AutoStartManager.get().onBridgeServiceStarting(true);
        startBridge();
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        stopBridge(false);
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    private void startBridge() {
        startForegroundCompat("comma 연결 대기 중");
        if (!running.compareAndSet(false, true)) {
            wakeSender();
            return;
        }
        BridgeStateStore.get().setWakeCallback(this::wakeSender);
        BridgeStateStore.get().setServiceRunning(true);

        acquireMulticastLock();
        discoveryThread = new Thread(this::runDiscoveryLoop, "lxxna-udp-discovery");
        discoveryThread.setDaemon(true);
        discoveryThread.start();

        senderThread = new Thread(this::runSenderLoop, "lxxna-sender");
        senderThread.setDaemon(true);
        senderThread.start();
    }

    private void stopBridge(boolean manualStop) {
        if (!running.compareAndSet(true, false)) {
            return;
        }
        activeTestTbt = null;
        activeTestTbtUntilMs = 0L;
        startedByAuto = false;
        BridgeStateStore.get().setWakeCallback(null);
        final String clearIp = BridgeStateStore.get().resolveTargetIp(config, System.currentTimeMillis());
        if (!clearIp.isEmpty() && sentActiveTbt) {
            new Thread(() -> sendTbtClear(clearIp), "lxxna-clear").start();
        }
        if (discoverySocket != null) {
            try {
                discoverySocket.close();
            } catch (Throwable ignored) {
            }
            discoverySocket = null;
        }
        releaseMulticastLock();
        wakeSender();
        if (discoveryThread != null) {
            discoveryThread.interrupt();
        }
        if (senderThread != null) {
            senderThread.interrupt();
        }
        BridgeStateStore.get().setServiceRunning(false);
        stopForeground(STOP_FOREGROUND_REMOVE);
        AutoStartManager.get().onBridgeServiceStopped(this, manualStop);
    }

    private void wakeSender() {
        synchronized (wakeLockObj) {
            wakePending = true;
            wakeLockObj.notifyAll();
        }
    }

    private void runDiscoveryLoop() {
        byte[] buf = new byte[4096];
        while (running.get()) {
            try {
                DatagramSocket sock = new DatagramSocket(null);
                sock.setReuseAddress(true);
                sock.setBroadcast(true);
                sock.setSoTimeout(3000);
                sock.bind(new InetSocketAddress(DISCOVERY_PORT));
                discoverySocket = sock;
                while (running.get()) {
                    try {
                        DatagramPacket pkt = new DatagramPacket(buf, buf.length);
                        sock.receive(pkt);
                        String text = new String(pkt.getData(), pkt.getOffset(), pkt.getLength(), StandardCharsets.UTF_8);
                        String senderIp = pkt.getAddress() != null ? pkt.getAddress().getHostAddress() : "";
                        String ip = AutoStartPolicy.parseDiscoveryPacketIp(text, senderIp);
                        if (!ip.isEmpty()) {
                            long now = System.currentTimeMillis();
                            lastCommaSeenMs = now;
                            config.setLastKnownIp(ip);
                            BridgeStateStore.get().updateDiscoveredIp(ip, now);
                        }
                    } catch (java.net.SocketTimeoutException ignored) {
                        // Continue waiting for UDP 7705 broadcast.
                    }
                }
            } catch (Throwable t) {
                if (running.get()) {
                    try {
                        Thread.sleep(2000L);
                    } catch (InterruptedException ignored) {
                        break;
                    }
                }
            } finally {
                if (discoverySocket != null) {
                    try {
                        discoverySocket.close();
                    } catch (Throwable ignored) {
                    }
                    discoverySocket = null;
                }
            }
        }
    }

    private void runSenderLoop() {
        while (running.get()) {
            try {
                long now = System.currentTimeMillis();
                String ip = BridgeStateStore.get().resolveTargetIp(config, now);
                if (startedByAuto) {
                    boolean hasLocalNet = AutoStartManager.hasLocalLanNetwork(this);
                    if (hasLocalNet) {
                        netLostAtMs = 0L;
                        if (!ip.isEmpty()
                                && (now - lastCommaSeenMs) >= IDLE_HEALTH_AFTER_MS
                                && (now - lastIdleHealthCheckMs) >= IDLE_HEALTH_INTERVAL_MS) {
                            lastIdleHealthCheckMs = now;
                            HttpResult naviHealth = httpGet("http://" + ip + ":" + HTTP_NAVI_PORT + "/health", 1000, 1000);
                            boolean ok = naviHealth.code == 200;
                            if (!ok) {
                                HttpResult mediaHealth = httpGet("http://" + ip + ":" + HTTP_MEDIA_PORT + "/health", 1000, 1000);
                                ok = mediaHealth.code == 200;
                            }
                            if (ok) {
                                lastCommaSeenMs = System.currentTimeMillis();
                                config.setLastKnownIp(ip);
                            }
                        }
                    } else if (netLostAtMs == 0L) {
                        netLostAtMs = now;
                    }
                    if (AutoStartPolicy.shouldAutoStop(startedByAuto, hasLocalNet, now, lastCommaSeenMs, netLostAtMs)) {
                        BridgeStateStore.get().addLog("comma 네트워크 연결 해제됨 → 자동 대기 전환");
                        stopBridge(false);
                        stopSelf();
                        break;
                    }
                }
                if (testConnRequested) {
                    testConnRequested = false;
                    runConnectionTest(ip);
                }
                if (testTbtRequested) {
                    testTbtRequested = false;
                    runTestTbt(ip, now);
                }
                if (!ip.isEmpty()) {
                    handleTbtTick(ip, now);
                    handleMediaTick(ip, now);
                }
                if (now - lastNotifUpdateMs >= 2000L) {
                    lastNotifUpdateMs = now;
                    updateOngoingNotification(ip, now);
                }
            } catch (Throwable t) {
                BridgeStateStore.get().addLog("전송 루프 오류: " + t.getMessage());
            }

            synchronized (wakeLockObj) {
                if (!wakePending && running.get()) {
                    try {
                        wakeLockObj.wait(400L);
                    } catch (InterruptedException ignored) {
                        break;
                    }
                }
                wakePending = false;
            }
        }
    }

    private void handleTbtTick(String ip, long now) {
        boolean enabled = config.isTbtEnabled();
        TbtSnapshot active = enabled ? BridgeStateStore.get().getActiveTbt(config.getPriority(), now) : null;
        boolean usingTest = false;
        TbtSnapshot test = activeTestTbt;
        if (test != null) {
            if (now < activeTestTbtUntilMs) {
                if (active == null) {
                    active = test;
                    usingTest = true;
                }
            } else {
                activeTestTbt = null;
                activeTestTbtUntilMs = 0L;
            }
        }
        if (active == null) {
            if (sentActiveTbt) {
                sendTbtClear(ip);
                sentActiveTbt = false;
                lastTbtKey = "";
                lastTbtIp = ip;
                BridgeStateStore.get().recordTbtSend("안내 종료(초기화)", now);
                BridgeStateStore.get().addLog("TBT 초기화 전송");
            }
            return;
        }
        String key = active.contentKey() + (usingTest ? "|TEST" : "");
        boolean changed = !key.equals(lastTbtKey) || !ip.equals(lastTbtIp);
        long elapsed = now - lastTbtPostMs;
        if ((changed && elapsed >= 250L) || elapsed >= 1000L) {
            long ts = nextNaviTimestampMs(now);
            String httpJson = NavTextParser.buildTbtHttpPayload(active, ts);
            HttpResult res = httpPost("http://" + ip + ":" + HTTP_NAVI_PORT + "/api/navi/lxxna", httpJson, 1800, 2000);
            if (res.code >= 200 && res.code < 300) {
                sentActiveTbt = true;
                lastTbtKey = key;
                lastTbtIp = ip;
                lastTbtPostMs = now;
                lastCommaSeenMs = now;
                config.setLastKnownIp(ip);
                String statusMsg;
                if (usingTest) {
                    int remSec = Math.max(1, (int) Math.ceil((activeTestTbtUntilMs - now) / 1000.0));
                    statusMsg = "테스트 TBT HTTP OK (" + remSec + "초 남음)";
                } else {
                    statusMsg = active.sourceApp.displayName + " HTTP OK";
                }
                BridgeStateStore.get().recordTbtSend(statusMsg, now);
            } else {
                String udpJson = NavTextParser.buildUdpRgdataPayload(active);
                boolean ok = sendUdp(ip, UDP_TBT_PORT, udpJson);
                sentActiveTbt = ok;
                lastTbtKey = key;
                lastTbtIp = ip;
                lastTbtPostMs = now;
                String msg = ok
                        ? (usingTest ? "테스트 TBT UDP 7706 대체 전송" : active.sourceApp.displayName + " UDP 7706 대체 전송")
                        : "전송 실패 (HTTP " + res.code + ")";
                BridgeStateStore.get().recordTbtSend(msg, now);
                if (!ok) {
                    BridgeStateStore.get().addLog("TBT 전송 실패: " + msg);
                }
            }
        }
    }

    private void handleMediaTick(String ip, long now) {
        boolean enabled = config.isMediaEnabled();
        MediaSnapshot media = enabled ? BridgeStateStore.get().getMedia() : null;
        if (media == null || !media.hasContent()) {
            if (sentActiveMedia) {
                String clearJson = NavTextParser.buildMediaClearPayload(now);
                httpPost("http://" + ip + ":" + HTTP_MEDIA_PORT + "/phone/media", clearJson, 2000, 3000);
                sentActiveMedia = false;
                lastMediaKey = "";
                lastMediaIp = ip;
                nextMediaArtRetryMs = 0L;
                BridgeStateStore.get().recordMediaSend("전송 중지(초기화)", now);
                BridgeStateStore.get().addLog("미디어 초기화 전송");
            }
            return;
        }
        String key = media.contentKey();
        boolean ipChanged = !ip.equals(lastMediaIp);
        boolean changed = !key.equals(lastMediaKey) || ipChanged;
        long elapsed = now - lastMediaPostMs;
        long heartbeatMs = media.isPlaying ? 8000L : 15000L;
        boolean retryDue = nextMediaArtRetryMs > 0L && now >= nextMediaArtRetryMs;
        if (!changed && !retryDue && elapsed < heartbeatMs) {
            return;
        }
        // Always include art on every change and heartbeat (320px JPEG Q82 is ~20-40KB base64),
        // eliminating client/server cache desync across restarts or transient overwrites.
        boolean includeArt = !media.artBase64.isEmpty();
        String payload = NavTextParser.buildMediaPayload(media, includeArt);
        HttpResult res = httpPost("http://" + ip + ":" + HTTP_MEDIA_PORT + "/phone/media", payload, 3000, 6000);
        lastMediaPostMs = now;
        if (res.code >= 200 && res.code < 300) {
            sentActiveMedia = true;
            lastMediaKey = key;
            lastMediaIp = ip;
            lastCommaSeenMs = now;
            config.setLastKnownIp(ip);
            String artStatus = extractJsonString(res.body, "artStatus");
            int artBytes = extractJsonInt(res.body, "artBytes");
            boolean artPreserved = extractJsonBool(res.body, "artPreserved");
            if (artStatus.isEmpty()) {
                artStatus = includeArt ? "unknown" : "missing";
            }
            String sendSummary;
            if (artBytes > 0) {
                sendSummary = "HTTP OK · 커버 " + Math.max(1, (artBytes + 512) / 1024) + "KB (" + artStatus + ")";
                nextMediaArtRetryMs = 0L;
            } else {
                sendSummary = "HTTP OK · 커버 없음 (" + artStatus + ")";
                if (includeArt && !"ok".equals(artStatus) && !"preserved".equals(artStatus)) {
                    BridgeStateStore.get().addLog("미디어 커버 서버 경고: " + artStatus);
                    nextMediaArtRetryMs = now + 2500L;
                } else {
                    nextMediaArtRetryMs = 0L;
                }
            }
            BridgeStateStore.get().recordMediaSend(sendSummary, now);
            BridgeStateStore.get().setMediaDiag(
                    media.packageName + " | " + truncate(media.title, 28)
                            + " | appSrc=" + (media.artSource.isEmpty() ? "none" : media.artSource)
                            + " appB64=" + media.artBase64.length()
                            + " -> srv=" + artStatus + " bytes=" + artBytes + " preserved=" + artPreserved
            );
        } else {
            nextMediaArtRetryMs = now + 2500L;
            BridgeStateStore.get().recordMediaSend("전송 실패 (HTTP " + res.code + ")", now);
            BridgeStateStore.get().addLog("미디어 전송 실패: HTTP " + res.code);
        }
    }

    private void sendTbtClear(String ip) {
        long ts = nextNaviTimestampMs(System.currentTimeMillis());
        HttpResult res = httpPost("http://" + ip + ":" + HTTP_NAVI_PORT + "/api/navi/lxxna",
                NavTextParser.buildTbtClearHttpPayload(ts), 1200, 1200);
        if (res.code < 200 || res.code >= 300) {
            sendUdp(ip, UDP_TBT_PORT, NavTextParser.buildTbtClearUdpPayload());
        }
    }

    private void runConnectionTest(String ip) {
        if (ip.isEmpty()) {
            BridgeStateStore.get().recordPingResult("연결 테스트 실패: comma IP를 찾지 못했습니다");
            return;
        }
        long t0 = System.currentTimeMillis();
        HttpResult naviRes = httpGet("http://" + ip + ":" + HTTP_NAVI_PORT + "/health", 1800, 1800);
        long rtt = System.currentTimeMillis() - t0;
        HttpResult mediaHealth = httpGet("http://" + ip + ":" + HTTP_MEDIA_PORT + "/health", 1800, 1800);
        HttpResult mediaDiag = httpGet("http://" + ip + ":" + HTTP_MEDIA_PORT + "/phone/media/diagnostics", 1800, 1800);
        if (naviRes.code == 200 || mediaHealth.code == 200) {
            lastCommaSeenMs = System.currentTimeMillis();
            config.setLastKnownIp(ip);
        }
        StringBuilder sb = new StringBuilder();
        sb.append("연결 테스트(").append(ip).append(", ").append(rtt).append("ms): ");
        sb.append("TBT=").append(naviRes.code == 200 ? "OK" : "ERR " + naviRes.code);
        if (naviRes.code == 200) {
            String lastType = extractJsonString(naviRes.body, "type");
            int lastDist = extractJsonInt(naviRes.body, "tbtDist");
            if (!lastType.isEmpty()) {
                sb.append('(').append(lastType);
                if (lastDist > 0) {
                    sb.append(' ').append(lastDist).append('m');
                }
                sb.append(')');
            }
        }
        sb.append(" · 미디어=").append(mediaHealth.code == 200 ? "OK" : "ERR " + mediaHealth.code);
        if (mediaDiag.code == 200) {
            String artStatus = extractJsonString(mediaDiag.body, "artStatus");
            int artBytes = extractJsonInt(mediaDiag.body, "artBytes");
            if (!artStatus.isEmpty()) {
                sb.append("(커버:").append(artStatus);
                if (artBytes > 0) {
                    sb.append(' ').append(Math.max(1, (artBytes + 512) / 1024)).append("KB");
                }
                sb.append(')');
            }
        }
        BridgeStateStore.get().recordPingResult(sb.toString());
    }

    private void runTestTbt(String ip, long now) {
        if (ip.isEmpty()) {
            BridgeStateStore.get().recordPingResult("테스트 TBT 실패: comma IP를 입력하세요");
            return;
        }
        activeTestTbt = new TbtSnapshot(
                NavApp.TMAP, "test", 13, 350, "테헤란로", "우회전",
                12, 680, 12400, 900, now, "테스트 TBT"
        );
        activeTestTbtUntilMs = now + 10_000L;
        lastTbtPostMs = 0L;
        lastTbtKey = "";
        BridgeStateStore.get().addLog("테스트 TBT 10초간 전송 시작 → " + ip + ":7713");
    }

    private static HttpResult httpPost(String urlStr, String body, int connectTimeoutMs, int readTimeoutMs) {
        HttpURLConnection conn = null;
        try {
            conn = (HttpURLConnection) new URL(urlStr).openConnection();
            conn.setRequestMethod("POST");
            conn.setDoOutput(true);
            conn.setConnectTimeout(connectTimeoutMs);
            conn.setReadTimeout(readTimeoutMs);
            conn.setRequestProperty("Content-Type", "application/json; charset=utf-8");
            byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
            conn.setFixedLengthStreamingMode(bytes.length);
            try (OutputStream os = conn.getOutputStream()) {
                os.write(bytes);
            }
            int code = conn.getResponseCode();
            String respBody = readBody(code >= 400 ? conn.getErrorStream() : conn.getInputStream());
            return new HttpResult(code, respBody);
        } catch (Throwable ignored) {
            return new HttpResult(-1, "");
        } finally {
            if (conn != null) {
                conn.disconnect();
            }
        }
    }

    private static HttpResult httpGet(String urlStr, int connectTimeoutMs, int readTimeoutMs) {
        HttpURLConnection conn = null;
        try {
            conn = (HttpURLConnection) new URL(urlStr).openConnection();
            conn.setRequestMethod("GET");
            conn.setConnectTimeout(connectTimeoutMs);
            conn.setReadTimeout(readTimeoutMs);
            int code = conn.getResponseCode();
            String respBody = readBody(code >= 400 ? conn.getErrorStream() : conn.getInputStream());
            return new HttpResult(code, respBody);
        } catch (Throwable ignored) {
            return new HttpResult(-1, "");
        } finally {
            if (conn != null) {
                conn.disconnect();
            }
        }
    }

    private static String readBody(InputStream is) {
        if (is == null) {
            return "";
        }
        try (InputStream in = is) {
            byte[] buf = new byte[1024];
            ByteArrayOutputStream sink = new ByteArrayOutputStream();
            int n;
            while ((n = in.read(buf)) != -1 && sink.size() < 8192) {
                sink.write(buf, 0, Math.min(n, 8192 - sink.size()));
            }
            return new String(sink.toByteArray(), StandardCharsets.UTF_8);
        } catch (Throwable ignored) {
            return "";
        }
    }

    private static String extractJsonString(String json, String key) {
        if (json == null || json.isEmpty()) {
            return "";
        }
        Pattern p = Pattern.compile("\"" + Pattern.quote(key) + "\"\\s*:\\s*\"([^\"]*)\"");
        Matcher m = p.matcher(json);
        return m.find() ? m.group(1) : "";
    }

    private static int extractJsonInt(String json, String key) {
        if (json == null || json.isEmpty()) {
            return 0;
        }
        Pattern p = Pattern.compile("\"" + Pattern.quote(key) + "\"\\s*:\\s*(-?\\d+)");
        Matcher m = p.matcher(json);
        if (!m.find()) {
            return 0;
        }
        try {
            return Integer.parseInt(m.group(1));
        } catch (NumberFormatException e) {
            return 0;
        }
    }

    private static boolean extractJsonBool(String json, String key) {
        if (json == null || json.isEmpty()) {
            return false;
        }
        Pattern p = Pattern.compile("\"" + Pattern.quote(key) + "\"\\s*:\\s*(true|false)");
        Matcher m = p.matcher(json);
        return m.find() && "true".equals(m.group(1));
    }

    private static String truncate(String s, int max) {
        if (s == null) {
            return "";
        }
        return s.length() <= max ? s : s.substring(0, max) + "…";
    }

    private static boolean sendUdp(String ip, int port, String json) {
        try (DatagramSocket sock = new DatagramSocket()) {
            byte[] data = json.getBytes(StandardCharsets.UTF_8);
            InetAddress addr = InetAddress.getByName(ip);
            sock.send(new DatagramPacket(data, data.length, addr, port));
            return true;
        } catch (Throwable ignored) {
            return false;
        }
    }

    private void acquireMulticastLock() {
        try {
            WifiManager wm = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
            if (wm != null) {
                multicastLock = wm.createMulticastLock("lxxna_tbt_discovery");
                multicastLock.setReferenceCounted(false);
                multicastLock.acquire();
            }
        } catch (Throwable ignored) {
        }
    }

    private void releaseMulticastLock() {
        if (multicastLock != null) {
            try {
                if (multicastLock.isHeld()) {
                    multicastLock.release();
                }
            } catch (Throwable ignored) {
            }
            multicastLock = null;
        }
    }

    private void ensureChannel() {
        NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm == null) {
            return;
        }
        NotificationChannel ch = new NotificationChannel(
                CHANNEL_ID,
                getString(R.string.notif_channel_name),
                NotificationManager.IMPORTANCE_LOW
        );
        ch.setDescription(getString(R.string.notif_channel_desc));
        ch.setShowBadge(false);
        nm.createNotificationChannel(ch);
    }

    private void startForegroundCompat(String text) {
        Notification n = buildNotification(text);
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(NOTIF_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        } else {
            startForeground(NOTIF_ID, n);
        }
    }

    private void updateOngoingNotification(String ip, long now) {
        NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm == null) {
            return;
        }
        TbtSnapshot active = BridgeStateStore.get().getActiveTbt(config.getPriority(), now);
        String text;
        if (ip.isEmpty()) {
            text = "comma 탐색 대기 중 (Wi-Fi / 핫스팟 확인)";
        } else if (active != null && config.isTbtEnabled()) {
            text = ip + " · " + active.rawSummary;
        } else {
            text = ip + " 연결됨 · TBT " + (config.isTbtEnabled() ? "ON" : "OFF")
                    + " / 미디어 " + (config.isMediaEnabled() ? "ON" : "OFF");
        }
        try {
            nm.notify(NOTIF_ID, buildNotification(text));
        } catch (Throwable ignored) {
        }
    }

    private Notification buildNotification(String text) {
        Intent launch = new Intent(this, MainActivity.class);
        launch.addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent pi = PendingIntent.getActivity(
                this, 0, launch, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);

        Intent stop = new Intent(this, CommaBridgeService.class);
        stop.setAction(ACTION_STOP);
        PendingIntent stopPi = PendingIntent.getService(
                this, 1, stop, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);

        return new Notification.Builder(this, CHANNEL_ID)
                .setContentTitle(getString(R.string.app_name))
                .setContentText(text)
                .setSmallIcon(R.drawable.ic_notif_moon)
                .setOngoing(true)
                .setContentIntent(pi)
                .addAction(new Notification.Action.Builder(null, "중지", stopPi).build())
                .build();
    }
}
