package com.lxxnatic.tbtassist;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.NetworkRequest;
import android.net.wifi.WifiManager;
import android.os.Build;

import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Enumeration;
import java.util.List;

/**
 * Lightweight background watcher that detects comma on the same local Wi-Fi / hotspot network
 * and starts CommaBridgeService automatically while honoring manual stops and battery health.
 */
public final class AutoStartManager {
    private static final int DISCOVERY_PORT = 7705;
    private static final int HTTP_NAVI_PORT = 7713;
    private static final int HTTP_MEDIA_PORT = 7000;
    private static final long HEALTH_PROBE_INTERVAL_MS = 8_000L;
    private static final long MULTICAST_BURST_MS = 20_000L;
    private static final long NUDGE_THROTTLE_MS = 2_000L;
    private static final long START_FAIL_BACKOFF_MS = 15_000L;
    private static final String ACTION_WIFI_AP_STATE_CHANGED = "android.net.wifi.WIFI_AP_STATE_CHANGED";

    private static final AutoStartManager INSTANCE = new AutoStartManager();

    public static AutoStartManager get() {
        return INSTANCE;
    }

    private final Object watchLock = new Object();
    private final Object socketLock = new Object();

    private Context appCtx;
    private AppConfig config;
    private boolean callbacksRegistered = false;
    private boolean receiverRegistered = false;
    private Thread watchThread;

    private volatile DatagramSocket watchSocket;
    private volatile WifiManager.MulticastLock burstMulticastLock;
    private volatile String suppressedNetSig = "";
    private volatile long lastStartFailMs = 0L;
    private volatile long nextHealthProbeMs = 0L;
    private volatile long multicastBurstUntilMs = 0L;
    private volatile long lastNudgeMs = 0L;
    private volatile boolean wakePending = false;

    private final ConnectivityManager.NetworkCallback wifiCallback = new ConnectivityManager.NetworkCallback() {
        @Override
        public void onAvailable(Network network) {
            onNetworkEvent();
        }

        @Override
        public void onCapabilitiesChanged(Network network, NetworkCapabilities nc) {
            onNetworkEvent();
        }

        @Override
        public void onLost(Network network) {
            onNetworkEvent();
        }
    };

    private final ConnectivityManager.NetworkCallback ethCallback = new ConnectivityManager.NetworkCallback() {
        @Override
        public void onAvailable(Network network) {
            onNetworkEvent();
        }

        @Override
        public void onLost(Network network) {
            onNetworkEvent();
        }
    };

    private final ConnectivityManager.NetworkCallback defaultNetCallback = new ConnectivityManager.NetworkCallback() {
        @Override
        public void onAvailable(Network network) {
            onNetworkEvent();
        }

        @Override
        public void onLost(Network network) {
            onNetworkEvent();
        }
    };

    private final BroadcastReceiver apStateReceiver = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            onNetworkEvent();
        }
    };

    private AutoStartManager() {}

    public synchronized void ensureStarted(Context context) {
        if (context == null) {
            return;
        }
        if (appCtx == null) {
            appCtx = context.getApplicationContext();
        }
        if (config == null) {
            config = new AppConfig(appCtx);
        }
        registerNetworkObservers();
        if (watchThread == null || !watchThread.isAlive()) {
            watchThread = new Thread(this::runWatchLoop, "lxxna-auto-watch");
            watchThread.setDaemon(true);
            watchThread.start();
        }
        triggerBurstAndWake();
    }

    public void nudgeCheck(Context context) {
        if (context == null) {
            return;
        }
        long now = System.currentTimeMillis();
        if (now - lastNudgeMs < NUDGE_THROTTLE_MS) {
            return;
        }
        lastNudgeMs = now;
        synchronized (this) {
            if (appCtx == null || config == null || watchThread == null || !watchThread.isAlive()) {
                ensureStarted(context);
                return;
            }
        }
        triggerBurstAndWake();
    }

    public void onAutoStartEnabled(Context context) {
        suppressedNetSig = "";
        lastStartFailMs = 0L;
        if (context != null) {
            ensureStarted(context);
            nudgeCheck(context);
        }
        triggerBurstAndWake();
    }

    public void onAutoStartDisabled() {
        closeWatchSocket();
        releaseBurstMulticastLock();
        BridgeStateStore.get().setAutoStartDiag("꺼짐");
        wakeWatcher();
    }

    public void onManualStartRequested() {
        suppressedNetSig = "";
        lastStartFailMs = 0L;
        closeWatchSocket();
        releaseBurstMulticastLock();
        wakeWatcher();
    }

    public void onBridgeServiceStarting(boolean manual) {
        if (manual) {
            suppressedNetSig = "";
            lastStartFailMs = 0L;
        }
        closeWatchSocket();
        releaseBurstMulticastLock();
        BridgeStateStore.get().setAutoStartDiag(manual ? "수동 실행 중" : "자동 실행 중");
        wakeWatcher();
    }

    public void onBridgeServiceStopped(Context context, boolean manualStop) {
        if (manualStop && context != null) {
            List<AutoStartPolicy.Ipv4Prefix> prefixes = collectLocalLanPrefixes(context);
            suppressedNetSig = AutoStartPolicy.computeNetworkSignature(prefixes);
        }
        if (context != null) {
            ensureStarted(context);
        }
        triggerBurstAndWake();
    }

    public boolean isSuppressedOnCurrentNetwork(Context context) {
        String sup = suppressedNetSig;
        if (sup.isEmpty() || context == null) {
            return false;
        }
        String current = AutoStartPolicy.computeNetworkSignature(collectLocalLanPrefixes(context));
        return !current.isEmpty() && sup.equals(current);
    }

    private void onNetworkEvent() {
        long now = System.currentTimeMillis();
        multicastBurstUntilMs = Math.max(multicastBurstUntilMs, now + MULTICAST_BURST_MS);
        nextHealthProbeMs = 0L;
        wakeWatcher();
    }

    private void triggerBurstAndWake() {
        long now = System.currentTimeMillis();
        multicastBurstUntilMs = Math.max(multicastBurstUntilMs, now + MULTICAST_BURST_MS);
        nextHealthProbeMs = 0L;
        wakeWatcher();
    }

    private void wakeWatcher() {
        synchronized (watchLock) {
            wakePending = true;
            watchLock.notifyAll();
        }
    }

    private void registerNetworkObservers() {
        if (!callbacksRegistered) {
            try {
                ConnectivityManager cm = (ConnectivityManager) appCtx.getSystemService(Context.CONNECTIVITY_SERVICE);
                if (cm != null) {
                    NetworkRequest wifiReq = new NetworkRequest.Builder()
                            .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
                            .build();
                    cm.registerNetworkCallback(wifiReq, wifiCallback);

                    NetworkRequest ethReq = new NetworkRequest.Builder()
                            .addTransportType(NetworkCapabilities.TRANSPORT_ETHERNET)
                            .build();
                    cm.registerNetworkCallback(ethReq, ethCallback);

                    cm.registerDefaultNetworkCallback(defaultNetCallback);
                    callbacksRegistered = true;
                }
            } catch (Throwable t) {
                BridgeStateStore.get().addLog("네트워크 감시 등록 실패: " + t.getClass().getSimpleName());
            }
        }
        if (!receiverRegistered) {
            try {
                IntentFilter filter = new IntentFilter(ACTION_WIFI_AP_STATE_CHANGED);
                if (Build.VERSION.SDK_INT >= 33) {
                    appCtx.registerReceiver(apStateReceiver, filter, Context.RECEIVER_EXPORTED);
                } else {
                    appCtx.registerReceiver(apStateReceiver, filter);
                }
                receiverRegistered = true;
            } catch (Throwable ignored) {
                // Hotspot state broadcast may be restricted on some ROMs; interface polling still covers it.
            }
        }
    }

    static boolean hasWifiOrEthTransport(Context context) {
        if (context == null) {
            return false;
        }
        try {
            ConnectivityManager cm = (ConnectivityManager) context.getSystemService(Context.CONNECTIVITY_SERVICE);
            if (cm == null) {
                return false;
            }
            Network[] networks = cm.getAllNetworks();
            if (networks == null) {
                return false;
            }
            for (Network net : networks) {
                NetworkCapabilities nc = cm.getNetworkCapabilities(net);
                if (nc != null && (nc.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)
                        || nc.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET))) {
                    return true;
                }
            }
        } catch (Throwable ignored) {
        }
        return false;
    }

    static List<AutoStartPolicy.Ipv4Prefix> collectLocalLanPrefixes(Context context) {
        List<AutoStartPolicy.Ipv4Prefix> out = new ArrayList<>();
        boolean hasWifiOrEth = hasWifiOrEthTransport(context);
        try {
            Enumeration<NetworkInterface> ifaces = NetworkInterface.getNetworkInterfaces();
            if (ifaces == null) {
                return out;
            }
            while (ifaces.hasMoreElements()) {
                NetworkInterface nif = ifaces.nextElement();
                if (nif == null || !nif.isUp() || nif.isLoopback()) {
                    continue;
                }
                String name = nif.getName();
                boolean allowed = AutoStartPolicy.isLocalLanInterfaceName(name)
                        || (hasWifiOrEth && !AutoStartPolicy.isExcludedInterfaceName(name));
                if (!allowed) {
                    continue;
                }
                for (InterfaceAddress ia : nif.getInterfaceAddresses()) {
                    if (ia == null || !(ia.getAddress() instanceof Inet4Address)) {
                        continue;
                    }
                    Inet4Address addr = (Inet4Address) ia.getAddress();
                    String host = addr.getHostAddress();
                    if (!AutoStartPolicy.isPrivateLanIpv4(host)) {
                        continue;
                    }
                    AutoStartPolicy.Ipv4Prefix prefix = AutoStartPolicy.Ipv4Prefix.fromBytes(
                            addr.getAddress(), ia.getNetworkPrefixLength());
                    if (prefix != null) {
                        out.add(prefix);
                    }
                }
            }
        } catch (Throwable ignored) {
        }
        return out;
    }

    static boolean hasLocalLanNetwork(Context context) {
        return !collectLocalLanPrefixes(context).isEmpty() || hasWifiOrEthTransport(context);
    }

    private void runWatchLoop() {
        byte[] buf = new byte[4096];
        while (true) {
            try {
                if (appCtx == null || config == null) {
                    sleepQuietly(1000L);
                    continue;
                }
                boolean enabled = config.isAutoStartEnabled();
                boolean svcRunning = BridgeStateStore.get().isServiceRunning();
                if (!enabled || svcRunning) {
                    closeWatchSocket();
                    releaseBurstMulticastLock();
                    if (!enabled && !svcRunning) {
                        BridgeStateStore.get().setAutoStartDiag("꺼짐");
                    }
                    waitForWake(10_000L);
                    continue;
                }

                List<AutoStartPolicy.Ipv4Prefix> prefixes = collectLocalLanPrefixes(appCtx);
                boolean hasWifiOrEth = hasWifiOrEthTransport(appCtx);
                boolean hasLocalNet = !prefixes.isEmpty() || hasWifiOrEth;
                String netSig = AutoStartPolicy.computeNetworkSignature(prefixes);

                if (!suppressedNetSig.isEmpty() && !suppressedNetSig.equals(netSig)) {
                    suppressedNetSig = "";
                }

                if (!hasLocalNet) {
                    closeWatchSocket();
                    releaseBurstMulticastLock();
                    BridgeStateStore.get().setAutoStartDiag("로컬 네트워크 대기");
                    waitForWake(15_000L);
                    continue;
                }

                if (!suppressedNetSig.isEmpty() && suppressedNetSig.equals(netSig)) {
                    closeWatchSocket();
                    releaseBurstMulticastLock();
                    BridgeStateStore.get().setAutoStartDiag("수동 중지 유지 (" + netSig + ")");
                    waitForWake(10_000L);
                    continue;
                }

                long now = System.currentTimeMillis();
                if (lastStartFailMs > 0L && now < lastStartFailMs + START_FAIL_BACKOFF_MS) {
                    closeWatchSocket();
                    releaseBurstMulticastLock();
                    waitForWake(3_000L);
                    continue;
                }

                BridgeStateStore.get().setAutoStartDiag("감시 중 (" + (netSig.isEmpty() ? "Wi-Fi" : netSig) + ")");

                // Step A: Probe subnet-matched manualIp / lastKnownIp via HTTP /health.
                if (now >= nextHealthProbeMs) {
                    nextHealthProbeMs = now + HEALTH_PROBE_INTERVAL_MS;
                    String foundIp = probeSubnetCandidates(prefixes, hasWifiOrEth);
                    if (!foundIp.isEmpty()) {
                        triggerAutoStart(foundIp, "HTTP health", netSig);
                        continue;
                    }
                }

                // Step B: Passive UDP 7705 listen when auto-discover is enabled.
                if (!config.isAutoDiscover()) {
                    closeWatchSocket();
                    releaseBurstMulticastLock();
                    waitForWake(4_000L);
                    continue;
                }

                syncBurstMulticastLock(System.currentTimeMillis());

                DatagramSocket sock = ensureWatchSocket();
                if (sock == null) {
                    waitForWake(2_500L);
                    continue;
                }
                try {
                    DatagramPacket pkt = new DatagramPacket(buf, buf.length);
                    sock.receive(pkt);
                    String text = new String(pkt.getData(), pkt.getOffset(), pkt.getLength(), StandardCharsets.UTF_8);
                    String senderIp = pkt.getAddress() != null ? pkt.getAddress().getHostAddress() : "";
                    String ip = AutoStartPolicy.parseDiscoveryPacketIp(text, senderIp);
                    if (!ip.isEmpty()) {
                        closeWatchSocket();
                        releaseBurstMulticastLock();
                        triggerAutoStart(ip, "UDP 7705", netSig);
                    }
                } catch (SocketTimeoutException ignored) {
                    // Loop back to check health probe timer & burst lock expiration.
                } catch (Throwable t) {
                    closeWatchSocket();
                    waitForWake(2_000L);
                }
            } catch (Throwable t) {
                closeWatchSocket();
                releaseBurstMulticastLock();
                waitForWake(3_000L);
            }
        }
    }

    private String probeSubnetCandidates(List<AutoStartPolicy.Ipv4Prefix> prefixes, boolean hasWifiOrEth) {
        String manualIp = config.getManualIp();
        String lastIp = config.getLastKnownIp();
        List<String> candidates = new ArrayList<>();
        if (!manualIp.isEmpty()) {
            candidates.add(manualIp);
        }
        if (config.isAutoDiscover() && !lastIp.isEmpty() && !lastIp.equals(manualIp)) {
            candidates.add(lastIp);
        }
        for (String ip : candidates) {
            if (BridgeStateStore.get().isServiceRunning() || !config.isAutoStartEnabled()) {
                return "";
            }
            boolean match = AutoStartPolicy.isSameSubnet(ip, prefixes)
                    || (ip.equals(manualIp) && prefixes.isEmpty() && hasWifiOrEth);
            if (!match) {
                continue;
            }
            if (probeCommaHealth(ip)) {
                return ip;
            }
        }
        return "";
    }

    private static boolean probeCommaHealth(String ip) {
        if (httpHealthOk("http://" + ip + ":" + HTTP_NAVI_PORT + "/health")) {
            return true;
        }
        return httpHealthOk("http://" + ip + ":" + HTTP_MEDIA_PORT + "/health");
    }

    private static boolean httpHealthOk(String urlStr) {
        HttpURLConnection conn = null;
        try {
            conn = (HttpURLConnection) new URL(urlStr).openConnection();
            conn.setRequestMethod("GET");
            conn.setConnectTimeout(700);
            conn.setReadTimeout(800);
            int code = conn.getResponseCode();
            return code == 200;
        } catch (Throwable ignored) {
            return false;
        } finally {
            if (conn != null) {
                conn.disconnect();
            }
        }
    }

    private DatagramSocket ensureWatchSocket() {
        synchronized (socketLock) {
            if (watchSocket != null && !watchSocket.isClosed()) {
                return watchSocket;
            }
            if (BridgeStateStore.get().isServiceRunning() || !config.isAutoStartEnabled()) {
                return null;
            }
            try {
                DatagramSocket sock = new DatagramSocket(null);
                sock.setReuseAddress(true);
                sock.setBroadcast(true);
                sock.setSoTimeout(2500);
                sock.bind(new InetSocketAddress(DISCOVERY_PORT));
                watchSocket = sock;
                return sock;
            } catch (Throwable ignored) {
                return null;
            }
        }
    }

    private void closeWatchSocket() {
        synchronized (socketLock) {
            DatagramSocket sock = watchSocket;
            watchSocket = null;
            if (sock != null) {
                try {
                    sock.close();
                } catch (Throwable ignored) {
                }
            }
        }
    }

    private void syncBurstMulticastLock(long now) {
        if (now < multicastBurstUntilMs) {
            acquireBurstMulticastLock();
        } else {
            releaseBurstMulticastLock();
        }
    }

    private void acquireBurstMulticastLock() {
        synchronized (socketLock) {
            if (burstMulticastLock != null && burstMulticastLock.isHeld()) {
                return;
            }
            try {
                WifiManager wm = (WifiManager) appCtx.getSystemService(Context.WIFI_SERVICE);
                if (wm != null) {
                    WifiManager.MulticastLock lock = wm.createMulticastLock("lxxna_auto_watch_burst");
                    lock.setReferenceCounted(false);
                    lock.acquire();
                    burstMulticastLock = lock;
                }
            } catch (Throwable ignored) {
            }
        }
    }

    private void releaseBurstMulticastLock() {
        synchronized (socketLock) {
            WifiManager.MulticastLock lock = burstMulticastLock;
            burstMulticastLock = null;
            if (lock != null) {
                try {
                    if (lock.isHeld()) {
                        lock.release();
                    }
                } catch (Throwable ignored) {
                }
            }
        }
    }

    private void triggerAutoStart(String ip, String reason, String netSig) {
        closeWatchSocket();
        releaseBurstMulticastLock();
        String effectiveSig = !netSig.isEmpty() ? netSig : ("ip:" + ip);
        if (!AutoStartPolicy.shouldAutoStart(
                config.isAutoStartEnabled(),
                BridgeStateStore.get().isServiceRunning(),
                effectiveSig,
                suppressedNetSig)) {
            return;
        }
        long now = System.currentTimeMillis();
        config.setLastKnownIp(ip);
        BridgeStateStore.get().updateDiscoveredIp(ip, now);
        BridgeStateStore.get().addLog("동일 네트워크 comma 감지 (" + ip + ", " + reason + ") → 자동 전송 시작");
        try {
            Intent intent = new Intent(appCtx, CommaBridgeService.class);
            intent.setAction(CommaBridgeService.ACTION_AUTO_START);
            appCtx.startForegroundService(intent);
            BridgeStateStore.get().setAutoStartDiag("자동 시작 요청됨 (" + ip + ")");
            waitForWake(2_500L);
        } catch (Throwable t) {
            lastStartFailMs = System.currentTimeMillis();
            BridgeStateStore.get().setAutoStartDiag("자동 시작 제한 (" + t.getClass().getSimpleName() + ")");
            BridgeStateStore.get().addLog("자동 시작 실패(" + t.getClass().getSimpleName() + "): 배터리 최적화 제외 또는 앱 1회 실행 필요");
        }
    }

    private void waitForWake(long timeoutMs) {
        synchronized (watchLock) {
            if (!wakePending) {
                try {
                    watchLock.wait(timeoutMs);
                } catch (InterruptedException ignored) {
                }
            }
            wakePending = false;
        }
    }

    private static void sleepQuietly(long ms) {
        try {
            Thread.sleep(ms);
        } catch (InterruptedException ignored) {
        }
    }
}
