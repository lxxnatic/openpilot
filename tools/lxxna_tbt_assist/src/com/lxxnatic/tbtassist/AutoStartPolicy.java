package com.lxxnatic.tbtassist;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.TreeSet;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Pure Java network/lifecycle policy helpers for automatic same-network start/stop.
 * Zero Android dependencies so it runs identically in JVM unit tests and on-device.
 */
public final class AutoStartPolicy {
    private AutoStartPolicy() {}

    public static final long NET_LOST_STOP_MS = 15_000L;
    public static final long COMMA_UNREACHABLE_STOP_MS = 90_000L;

    private static final Pattern JSON_IP_PATTERN = Pattern.compile("\"ip\"\\s*:\\s*\"([0-9.]+)\"");

    private static final String[] EXCLUDED_IF_PREFIXES = {
            "lo", "rmnet", "v4-rmnet", "ccmni", "pdp", "wwan",
            "tun", "tap", "ppp", "dummy", "clat", "ip_vti", "ip6tnl", "sit"
    };

    private static final String[] LOCAL_LAN_IF_PREFIXES = {
            "wlan", "ap", "swlan", "softap", "wifi", "eth",
            "rndis", "usb", "ncm", "bridge", "br", "tether"
    };

    public static final class Ipv4Prefix {
        public final int address;
        public final int prefixLength;
        public final int mask;
        public final int network;

        private Ipv4Prefix(int address, int prefixLength) {
            this.address = address;
            this.prefixLength = prefixLength;
            this.mask = prefixLength == 0 ? 0 : (-1 << (32 - prefixLength));
            this.network = address & this.mask;
        }

        public static Ipv4Prefix fromBytes(byte[] addr, int prefixLength) {
            if (addr == null || addr.length != 4) {
                return null;
            }
            int ipv4 = ((addr[0] & 0xFF) << 24)
                    | ((addr[1] & 0xFF) << 16)
                    | ((addr[2] & 0xFF) << 8)
                    | (addr[3] & 0xFF);
            int clamped = (prefixLength < 8 || prefixLength > 30) ? 24 : prefixLength;
            return new Ipv4Prefix(ipv4, clamped);
        }

        public boolean contains(int ipv4) {
            return (ipv4 & mask) == network;
        }

        public String toCidrString() {
            return formatIpv4(network) + "/" + prefixLength;
        }
    }

    public static Integer parseIpv4(String ip) {
        if (ip == null || ip.isEmpty()) {
            return null;
        }
        String[] parts = ip.split("\\.", -1);
        if (parts.length != 4) {
            return null;
        }
        int result = 0;
        for (int i = 0; i < 4; i++) {
            String part = parts[i];
            if (part.isEmpty() || part.length() > 3) {
                return null;
            }
            int val = 0;
            for (int c = 0; c < part.length(); c++) {
                char ch = part.charAt(c);
                if (ch < '0' || ch > '9') {
                    return null;
                }
                val = val * 10 + (ch - '0');
            }
            if (val < 0 || val > 255) {
                return null;
            }
            result = (result << 8) | val;
        }
        return result;
    }

    private static String formatIpv4(int ipv4) {
        return ((ipv4 >>> 24) & 0xFF) + "."
                + ((ipv4 >>> 16) & 0xFF) + "."
                + ((ipv4 >>> 8) & 0xFF) + "."
                + (ipv4 & 0xFF);
    }

    public static boolean isPrivateLanIpv4(String ip) {
        Integer parsed = parseIpv4(ip);
        if (parsed == null) {
            return false;
        }
        int v = parsed;
        int b0 = (v >>> 24) & 0xFF;
        int b1 = (v >>> 16) & 0xFF;
        if (b0 == 10) {
            return true;
        }
        if (b0 == 172 && b1 >= 16 && b1 <= 31) {
            return true;
        }
        return b0 == 192 && b1 == 168;
    }

    public static boolean isExcludedInterfaceName(String ifName) {
        if (ifName == null || ifName.isEmpty()) {
            return true;
        }
        String low = ifName.toLowerCase(Locale.ROOT);
        for (String prefix : EXCLUDED_IF_PREFIXES) {
            if (low.startsWith(prefix)) {
                return true;
            }
        }
        return false;
    }

    public static boolean isLocalLanInterfaceName(String ifName) {
        if (isExcludedInterfaceName(ifName)) {
            return false;
        }
        String low = ifName.toLowerCase(Locale.ROOT);
        for (String prefix : LOCAL_LAN_IF_PREFIXES) {
            if (low.startsWith(prefix)) {
                return true;
            }
        }
        return false;
    }

    public static boolean isSameSubnet(String candidateIp, List<Ipv4Prefix> prefixes) {
        if (prefixes == null || prefixes.isEmpty()) {
            return false;
        }
        Integer parsed = parseIpv4(candidateIp);
        if (parsed == null) {
            return false;
        }
        int ipv4 = parsed;
        for (Ipv4Prefix prefix : prefixes) {
            if (prefix != null && prefix.contains(ipv4)) {
                return true;
            }
        }
        return false;
    }

    public static String computeNetworkSignature(List<Ipv4Prefix> prefixes) {
        if (prefixes == null || prefixes.isEmpty()) {
            return "";
        }
        Set<String> sorted = new TreeSet<>();
        for (Ipv4Prefix prefix : prefixes) {
            if (prefix != null) {
                sorted.add(prefix.toCidrString());
            }
        }
        if (sorted.isEmpty()) {
            return "";
        }
        List<String> list = new ArrayList<>(sorted);
        Collections.sort(list);
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < list.size(); i++) {
            if (i > 0) {
                sb.append(',');
            }
            sb.append(list.get(i));
        }
        return sb.toString();
    }

    public static String parseDiscoveryPacketIp(String payload, String senderIp) {
        if (payload == null) {
            return "";
        }
        if (!payload.contains("Carrot2") && !payload.contains("navi_http_port") && !payload.contains("\"ip\"")) {
            return "";
        }
        String ip = "";
        Matcher m = JSON_IP_PATTERN.matcher(payload);
        if (m.find()) {
            ip = m.group(1);
        }
        if (ip.isEmpty() || "0.0.0.0".equals(ip) || "127.0.0.1".equals(ip)) {
            ip = senderIp == null ? "" : senderIp.trim();
        }
        Integer parsed = parseIpv4(ip);
        if (parsed == null) {
            return "";
        }
        String clean = formatIpv4(parsed);
        if ("0.0.0.0".equals(clean) || "127.0.0.1".equals(clean)) {
            return "";
        }
        return clean;
    }

    public static boolean shouldAutoStart(boolean autoStartEnabled, boolean serviceRunning,
                                          String effectiveNetSig, String suppressedNetSig) {
        return autoStartEnabled
                && !serviceRunning
                && effectiveNetSig != null
                && !effectiveNetSig.isEmpty()
                && !effectiveNetSig.equals(suppressedNetSig);
    }

    public static boolean shouldAutoStop(boolean startedByAuto, boolean hasLocalNetwork,
                                         long nowMs, long lastCommaSeenMs, long netLostAtMs) {
        if (!startedByAuto) {
            return false;
        }
        if (!hasLocalNetwork && netLostAtMs > 0L && (nowMs - netLostAtMs) >= NET_LOST_STOP_MS) {
            return true;
        }
        return lastCommaSeenMs > 0L && (nowMs - lastCommaSeenMs) >= COMMA_UNREACHABLE_STOP_MS;
    }
}
