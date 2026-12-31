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
    public static final String ACTION_STOP = "com.lxxnatic.tbtassist.STOP";
    public static final String ACTION_TEST_TBT = "com.lxxnatic.tbtassist.TEST_TBT";
    public static final String ACTION_TEST_CONNECTION = "com.lxxnatic.tbtassist.TEST_CONNECTION";

    private static final String CHANNEL_ID = "lxxna_bridge_channel";
    private static final int NOTIF_ID = 4101;
    private static final int DISCOVERY_PORT = 7705;
    private static final int UDP_TBT_PORT = 7706;
    private static final int HTTP_NAVI_PORT = 7713;
    private static final int HTTP_MEDIA_PORT = 7000;
    private static final Pattern JSON_IP_PATTERN = Pattern.compile("\"ip\"\\s*:\\s*\"([0-9.]+)\"");

    private final AtomicBoolean running = new AtomicBoolean(false);
    private final Object wakeLockObj = new Object();
    private volatile boolean wakePending = false;
    private volatile boolean testTbtRequested = false;
    private volatile boolean testConnRequested = false;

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
    private String lastMediaArtHash = "";
    private String lastMediaIp = "";
    private long lastMediaPostMs = 0L;
    private long lastNotifUpdateMs = 0L;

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
            stopBridge();
            stopSelf();
            return START_NOT_STICKY;
        }
        if (ACTION_TEST_TBT.equals(action)) {
            if (!running.get()) {
                startBridge();
            }
            testTbtRequested = true;
            wakeSender();
            return START_STICKY;
        }
        if (ACTION_TEST_CONNECTION.equals(action)) {
            if (!running.get()) {
                startBridge();
            }
            testConnRequested = true;
            wakeSender();
            return START_STICKY;
        }
        config.setServiceWanted(true);
        startBridge();
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        stopBridge();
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

    private void stopBridge() {
        if (!running.compareAndSet(true, false)) {
            return;
        }
        BridgeStateStore.get().setWakeCallback(null);
        // Best-effort clear packet on background thread when shutting down.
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
                        if (!text.contains("Carrot2") && !text.contains("navi_http_port") && !text.contains("\"ip\"")) {
                            continue;
                        }
                        String ip = "";
                        Matcher m = JSON_IP_PATTERN.matcher(text);
                        if (m.find()) {
                            ip = m.group(1);
                        }
                        if (ip.isEmpty() || "0.0.0.0".equals(ip) || "127.0.0.1".equals(ip)) {
                            ip = pkt.getAddress() != null ? pkt.getAddress().getHostAddress() : "";
                        }
                        if (ip != null && !ip.isEmpty() && !"0.0.0.0".equals(ip)) {
                            BridgeStateStore.get().updateDiscoveredIp(ip, System.currentTimeMillis());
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
        String key = active.contentKey();
        boolean changed = !key.equals(lastTbtKey) || !ip.equals(lastTbtIp);
        long elapsed = now - lastTbtPostMs;
        if ((changed && elapsed >= 250L) || elapsed >= 1000L) {
            String httpJson = NavTextParser.buildTbtHttpPayload(active, now);
            int code = httpPost("http://" + ip + ":" + HTTP_NAVI_PORT + "/api/navi/lxxna", httpJson, 1800, 2000);
            if (code >= 200 && code < 300) {
                sentActiveTbt = true;
                lastTbtKey = key;
                lastTbtIp = ip;
                lastTbtPostMs = now;
                BridgeStateStore.get().recordTbtSend(active.sourceApp.displayName + " HTTP OK", now);
            } else {
                String udpJson = NavTextParser.buildUdpRgdataPayload(active);
                boolean ok = sendUdp(ip, UDP_TBT_PORT, udpJson);
                sentActiveTbt = ok;
                lastTbtKey = key;
                lastTbtIp = ip;
                lastTbtPostMs = now;
                String msg = ok
                        ? active.sourceApp.displayName + " UDP 7706 대체 전송"
                        : "전송 실패 (HTTP " + code + ")";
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
                httpPost("http://" + ip + ":" + HTTP_MEDIA_PORT + "/phone/media", clearJson, 1800, 2000);
                sentActiveMedia = false;
                lastMediaKey = "";
                lastMediaArtHash = "";
                lastMediaIp = ip;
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
        if (!changed && elapsed < heartbeatMs) {
            return;
        }
        boolean includeArt = !media.artBase64.isEmpty()
                && (ipChanged || !media.artHash.equals(lastMediaArtHash) || lastMediaArtHash.isEmpty());
        String payload = NavTextParser.buildMediaPayload(media, includeArt);
        int code = httpPost("http://" + ip + ":" + HTTP_MEDIA_PORT + "/phone/media", payload, 2000, 3500);
        lastMediaPostMs = now;
        if (code >= 200 && code < 300) {
            sentActiveMedia = true;
            lastMediaKey = key;
            lastMediaIp = ip;
            if (includeArt) {
                lastMediaArtHash = media.artHash;
            }
            BridgeStateStore.get().recordMediaSend("HTTP OK" + (includeArt ? " (커버 포함)" : ""), now);
        } else {
            // Re-send album art on next recovery attempt.
            lastMediaArtHash = "";
            BridgeStateStore.get().recordMediaSend("전송 실패 (HTTP " + code + ")", now);
            BridgeStateStore.get().addLog("미디어 전송 실패: HTTP " + code);
        }
    }

    private void sendTbtClear(String ip) {
        long now = System.currentTimeMillis();
        int code = httpPost("http://" + ip + ":" + HTTP_NAVI_PORT + "/api/navi/lxxna",
                NavTextParser.buildTbtClearHttpPayload(now), 1200, 1200);
        if (code < 200 || code >= 300) {
            sendUdp(ip, UDP_TBT_PORT, NavTextParser.buildTbtClearUdpPayload());
        }
    }

    private void runConnectionTest(String ip) {
        if (ip.isEmpty()) {
            BridgeStateStore.get().recordPingResult("연결 테스트 실패: comma IP를 찾지 못했습니다");
            return;
        }
        long t0 = System.currentTimeMillis();
        int naviCode = httpGet("http://" + ip + ":" + HTTP_NAVI_PORT + "/health", 1800, 1800);
        long rtt = System.currentTimeMillis() - t0;
        int mediaCode = httpGet("http://" + ip + ":" + HTTP_MEDIA_PORT + "/health", 1800, 1800);
        String msg = "연결 테스트(" + ip + ", " + rtt + "ms): TBT=" + (naviCode == 200 ? "OK" : "ERR " + naviCode)
                + " · 미디어=" + (mediaCode == 200 ? "OK" : "ERR " + mediaCode);
        BridgeStateStore.get().recordPingResult(msg);
    }

    private void runTestTbt(String ip, long now) {
        if (ip.isEmpty()) {
            BridgeStateStore.get().recordPingResult("테스트 TBT 실패: comma IP를 입력하세요");
            return;
        }
        TbtSnapshot sample = new TbtSnapshot(
                NavApp.TMAP, "test", 13, 350, "테헤란로", "우회전",
                12, 680, 12400, 900, now, "테스트 TBT"
        );
        int code = httpPost("http://" + ip + ":" + HTTP_NAVI_PORT + "/api/navi/lxxna",
                NavTextParser.buildTbtHttpPayload(sample, now), 1800, 2000);
        if (code >= 200 && code < 300) {
            sentActiveTbt = true;
            lastTbtPostMs = now;
            BridgeStateStore.get().recordTbtSend("테스트 TBT 전송 OK", now);
            BridgeStateStore.get().addLog("테스트 TBT 전송 완료 → " + ip + ":7713");
        } else {
            boolean udpOk = sendUdp(ip, UDP_TBT_PORT, NavTextParser.buildUdpRgdataPayload(sample));
            BridgeStateStore.get().recordTbtSend(udpOk ? "테스트 UDP 전송 OK" : "테스트 실패 (" + code + ")", now);
            BridgeStateStore.get().addLog(udpOk ? "테스트 TBT UDP 전송 완료" : "테스트 TBT 실패: HTTP " + code);
        }
    }

    private static int httpPost(String urlStr, String body, int connectTimeoutMs, int readTimeoutMs) {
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
            drainStream(code >= 400 ? conn.getErrorStream() : conn.getInputStream());
            return code;
        } catch (Throwable ignored) {
            return -1;
        } finally {
            if (conn != null) {
                conn.disconnect();
            }
        }
    }

    private static int httpGet(String urlStr, int connectTimeoutMs, int readTimeoutMs) {
        HttpURLConnection conn = null;
        try {
            conn = (HttpURLConnection) new URL(urlStr).openConnection();
            conn.setRequestMethod("GET");
            conn.setConnectTimeout(connectTimeoutMs);
            conn.setReadTimeout(readTimeoutMs);
            int code = conn.getResponseCode();
            drainStream(code >= 400 ? conn.getErrorStream() : conn.getInputStream());
            return code;
        } catch (Throwable ignored) {
            return -1;
        } finally {
            if (conn != null) {
                conn.disconnect();
            }
        }
    }

    private static void drainStream(InputStream is) {
        if (is == null) {
            return;
        }
        try (InputStream in = is) {
            byte[] buf = new byte[512];
            ByteArrayOutputStream sink = new ByteArrayOutputStream();
            while (in.read(buf) != -1 && sink.size() < 4096) {
                sink.write(buf, 0, 1);
            }
        } catch (Throwable ignored) {
        }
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
