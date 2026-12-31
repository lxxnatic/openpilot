package com.lxxnatic.tbtassist;

import android.app.Notification;
import android.content.ComponentName;
import android.content.Context;
import android.content.pm.PackageManager;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.Rect;
import android.graphics.drawable.BitmapDrawable;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.Icon;
import android.media.MediaMetadata;
import android.media.session.MediaController;
import android.media.session.MediaSessionManager;
import android.media.session.PlaybackState;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.service.notification.NotificationListenerService;
import android.service.notification.StatusBarNotification;
import android.util.Base64;
import android.view.View;
import android.view.ViewGroup;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.RemoteViews;
import android.widget.TextView;

import com.lxxnatic.tbtassist.Models.MediaSnapshot;
import com.lxxnatic.tbtassist.Models.NavApp;
import com.lxxnatic.tbtassist.Models.TbtSnapshot;
import com.lxxnatic.tbtassist.Models.ViewNodeHint;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.Calendar;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class LxxnaNotificationListener extends NotificationListenerService {
    private static final int ART_MAX_DIM = 320;
    private static final int ART_JPEG_QUALITY = 82;
    private static final int ART_CACHE_MAX = 12;
    private static final long[] ART_RETRY_DELAYS_MS = {450L, 1400L, 3000L};

    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final ExecutorService mediaExecutor = Executors.newSingleThreadExecutor();
    private final Map<String, MediaController> trackedControllers = new ConcurrentHashMap<>();
    private final Map<String, MediaController.Callback> trackedCallbacks = new ConcurrentHashMap<>();
    private final Map<String, ArtResult> artCache = new LinkedHashMap<String, ArtResult>(16, 0.75f, true) {
        @Override
        protected boolean removeEldestEntry(Map.Entry<String, ArtResult> eldest) {
            return size() > ART_CACHE_MAX;
        }
    };

    private MediaSessionManager sessionManager;
    private volatile List<MediaController> activeControllers = new ArrayList<>();
    private volatile String lastSelectedMediaPkg = "";
    private volatile String pendingRetryTrackKey = "";
    private volatile String lastArtError = "";
    private long lastUnknownNavDiagMs = 0L;

    private final MediaSessionManager.OnActiveSessionsChangedListener sessionsListener =
            controllers -> {
                activeControllers = controllers == null ? new ArrayList<>() : new ArrayList<>(controllers);
                syncControllerCallbacks();
                mediaExecutor.execute(this::refreshActiveMedia);
            };

    @Override
    public void onListenerConnected() {
        super.onListenerConnected();
        BridgeStateStore.get().addLog("알림 접근 서비스 연결됨");
        attachMediaSessions();
        scanActiveNotifications();
    }

    @Override
    public void onListenerDisconnected() {
        pendingRetryTrackKey = "";
        detachMediaSessions();
        super.onListenerDisconnected();
    }

    @Override
    public void onDestroy() {
        pendingRetryTrackKey = "";
        detachMediaSessions();
        mediaExecutor.shutdownNow();
        super.onDestroy();
    }

    @Override
    public void onNotificationPosted(StatusBarNotification sbn) {
        if (sbn == null) {
            return;
        }
        String pkg = sbn.getPackageName();
        NavApp app = NavApp.fromPackage(pkg);
        if (app != null) {
            parseNavNotification(app, sbn);
            return;
        }
        if (pkg != null) {
            String pkgLow = pkg.toLowerCase(Locale.ROOT);
            if (pkgLow.contains("tmap") || pkgLow.contains("nmap") || pkgLow.contains("naver")) {
                long now = System.currentTimeMillis();
                if (now - lastUnknownNavDiagMs >= 3000L) {
                    lastUnknownNavDiagMs = now;
                    BridgeStateStore.get().setNotifDiag("미등록 내비 유사 패키지 감지: " + pkg);
                }
            }
        }
        Notification n = sbn.getNotification();
        if (n != null && (isMediaNotification(n) || (pkg != null && pkg.equals(lastSelectedMediaPkg)))) {
            mediaExecutor.execute(this::refreshActiveMedia);
        }
    }

    @Override
    public void onNotificationRemoved(StatusBarNotification sbn) {
        if (sbn == null) {
            return;
        }
        NavApp app = NavApp.fromPackage(sbn.getPackageName());
        if (app != null && sbn.isOngoing()) {
            BridgeStateStore.get().clearTbtSlot(app, NavPriorityArbitrator.SLOT_NOTIFICATION);
        }
    }

    private void scanActiveNotifications() {
        try {
            StatusBarNotification[] active = getActiveNotifications();
            if (active == null) {
                return;
            }
            for (StatusBarNotification sbn : active) {
                NavApp app = NavApp.fromPackage(sbn.getPackageName());
                if (app != null) {
                    parseNavNotification(app, sbn);
                }
            }
        } catch (Throwable ignored) {
            // Permission may have been revoked mid-call.
        }
    }

    private void parseNavNotification(NavApp app, StatusBarNotification sbn) {
        Notification notification = sbn.getNotification();
        if (notification == null) {
            return;
        }
        List<String> rawTexts = new ArrayList<>();
        List<ViewNodeHint> hints = new ArrayList<>();

        Bundle extras = notification.extras;
        if (extras != null) {
            addCharSeq(rawTexts, extras.getCharSequence(Notification.EXTRA_TITLE));
            addCharSeq(rawTexts, extras.getCharSequence(Notification.EXTRA_TITLE_BIG));
            addCharSeq(rawTexts, extras.getCharSequence(Notification.EXTRA_TEXT));
            addCharSeq(rawTexts, extras.getCharSequence(Notification.EXTRA_BIG_TEXT));
            addCharSeq(rawTexts, extras.getCharSequence(Notification.EXTRA_SUB_TEXT));
            addCharSeq(rawTexts, extras.getCharSequence(Notification.EXTRA_INFO_TEXT));
            addCharSeq(rawTexts, extras.getCharSequence(Notification.EXTRA_SUMMARY_TEXT));
            CharSequence[] textLines = extras.getCharSequenceArray(Notification.EXTRA_TEXT_LINES);
            if (textLines != null) {
                for (CharSequence line : textLines) {
                    addCharSeq(rawTexts, line);
                }
            }
        }
        addCharSeq(rawTexts, notification.tickerText);

        extractRemoteViews(sbn.getPackageName(), notification.contentView, hints);
        extractRemoteViews(sbn.getPackageName(), notification.bigContentView, hints);
        extractRemoteViews(sbn.getPackageName(), notification.headsUpContentView, hints);
        if (notification.contentView == null && hints.isEmpty()) {
            recoverRemoteViews(sbn.getPackageName(), notification, hints);
        }

        NavTextParser.ParseResult res = NavTextParser.parseNotificationWithDiag(
                app, rawTexts, hints, System.currentTimeMillis(), Calendar.getInstance());
        TbtSnapshot parsed = res.snapshot;
        boolean hasSignal = parsed != null && parsed.hasGuidanceSignal();

        StringBuilder diag = new StringBuilder();
        diag.append(app.displayName).append(" (").append(sbn.getPackageName()).append(")")
                .append(" ongoing=").append(sbn.isOngoing())
                .append(" cat=").append(notification.category == null ? "-" : notification.category)
                .append(" -> ").append(hasSignal ? parsed.rawSummary : "미인식(" + res.reason + ")");
        if (!rawTexts.isEmpty()) {
            diag.append("\nextras: ");
            int limit = Math.min(rawTexts.size(), 6);
            for (int i = 0; i < limit; i++) {
                if (i > 0) {
                    diag.append(" | ");
                }
                diag.append('"').append(truncateDiag(rawTexts.get(i), 36)).append('"');
            }
        }
        if (!hints.isEmpty()) {
            diag.append("\nrviews(").append(hints.size()).append("): ");
            int shown = 0;
            for (ViewNodeHint h : hints) {
                if (shown >= 6) {
                    break;
                }
                if (h.text.isEmpty() && h.contentDescription.isEmpty()) {
                    continue;
                }
                if (shown > 0) {
                    diag.append(" | ");
                }
                if (!h.viewId.isEmpty()) {
                    diag.append('[').append(h.viewId).append(']');
                }
                diag.append('"').append(truncateDiag(!h.text.isEmpty() ? h.text : h.contentDescription, 28)).append('"');
                shown++;
            }
        }
        if (rawTexts.isEmpty() && hints.isEmpty()) {
            diag.append("\n(추출 가능한 텍스트 없음 — 내비 자체 화면/접근성 필요)");
        }
        BridgeStateStore.get().setNotifDiag(diag.toString());

        if (hasSignal) {
            BridgeStateStore.get().updateTbt(parsed);
        }
    }

    @SuppressWarnings("deprecation")
    private void extractRemoteViews(String pkg, RemoteViews rv, List<ViewNodeHint> out) {
        if (rv == null || pkg == null) {
            return;
        }
        try {
            Context pkgCtx = createPackageContext(pkg, Context.CONTEXT_IGNORE_SECURITY);
            FrameLayout container = new FrameLayout(pkgCtx);
            View root = rv.apply(pkgCtx, container);
            walkView(root, out);
        } catch (Throwable ignored) {
            // OEM ROMs or custom RemoteViews may restrict cross-package inflation.
        }
    }

    @SuppressWarnings("deprecation")
    private void recoverRemoteViews(String pkg, Notification notification, List<ViewNodeHint> out) {
        if (pkg == null || notification == null || Build.VERSION.SDK_INT < 24) {
            return;
        }
        try {
            Context pkgCtx = createPackageContext(pkg, Context.CONTEXT_IGNORE_SECURITY);
            Notification.Builder builder = Notification.Builder.recoverBuilder(pkgCtx, notification);
            extractRemoteViews(pkg, builder.createContentView(), out);
            extractRemoteViews(pkg, builder.createBigContentView(), out);
        } catch (Throwable ignored) {
            // Best-effort only; many OEMs block cross-package notification recovery.
        }
    }

    private void walkView(View view, List<ViewNodeHint> out) {
        if (view == null) {
            return;
        }
        String resName = "";
        int id = view.getId();
        if (id != View.NO_ID && id != 0) {
            try {
                resName = view.getResources().getResourceEntryName(id);
            } catch (Throwable ignored) {
                resName = "";
            }
        }
        String desc = view.getContentDescription() != null ? view.getContentDescription().toString().trim() : "";
        if (view instanceof TextView) {
            CharSequence t = ((TextView) view).getText();
            String text = t != null ? t.toString().trim() : "";
            if (!text.isEmpty() || !desc.isEmpty()) {
                out.add(new ViewNodeHint(resName, text, desc, false, 0, 0));
            }
        } else if (view instanceof ImageView) {
            if (!resName.isEmpty() || !desc.isEmpty()) {
                out.add(new ViewNodeHint(resName, "", desc, true, 0, 0));
            }
        }
        if (view instanceof ViewGroup) {
            ViewGroup vg = (ViewGroup) view;
            for (int i = 0; i < vg.getChildCount(); i++) {
                walkView(vg.getChildAt(i), out);
            }
        }
    }

    private static void addCharSeq(List<String> out, CharSequence cs) {
        if (cs == null) {
            return;
        }
        String s = cs.toString().trim();
        if (!s.isEmpty()) {
            out.add(s);
        }
    }

    private static boolean isMediaNotification(Notification n) {
        if (Notification.CATEGORY_TRANSPORT.equals(n.category)) {
            return true;
        }
        return n.extras != null && n.extras.containsKey(Notification.EXTRA_MEDIA_SESSION);
    }

    // --- MediaSession tracking -------------------------------------------------------------------------------------

    private void attachMediaSessions() {
        try {
            sessionManager = (MediaSessionManager) getSystemService(Context.MEDIA_SESSION_SERVICE);
            if (sessionManager == null) {
                return;
            }
            ComponentName cn = new ComponentName(this, LxxnaNotificationListener.class);
            sessionManager.addOnActiveSessionsChangedListener(sessionsListener, cn, mainHandler);
            List<MediaController> initial = sessionManager.getActiveSessions(cn);
            activeControllers = initial == null ? new ArrayList<>() : new ArrayList<>(initial);
            syncControllerCallbacks();
            mediaExecutor.execute(this::refreshActiveMedia);
        } catch (SecurityException se) {
            BridgeStateStore.get().addLog("미디어 세션 권한 필요: " + se.getMessage());
        } catch (Throwable t) {
            BridgeStateStore.get().addLog("미디어 세션 초기화 오류: " + t.getMessage());
        }
    }

    private void detachMediaSessions() {
        if (sessionManager != null) {
            try {
                sessionManager.removeOnActiveSessionsChangedListener(sessionsListener);
            } catch (Throwable ignored) {
            }
        }
        for (Map.Entry<String, MediaController> e : trackedControllers.entrySet()) {
            MediaController.Callback cb = trackedCallbacks.get(e.getKey());
            if (cb != null) {
                try {
                    e.getValue().unregisterCallback(cb);
                } catch (Throwable ignored) {
                }
            }
        }
        trackedControllers.clear();
        trackedCallbacks.clear();
        activeControllers = new ArrayList<>();
    }

    private void syncControllerCallbacks() {
        List<MediaController> snapshot = activeControllers;
        Map<String, MediaController> current = new ConcurrentHashMap<>();
        for (MediaController c : snapshot) {
            String key = c.getPackageName() + ":" + c.getSessionToken().hashCode();
            current.put(key, c);
            if (!trackedControllers.containsKey(key)) {
                MediaController.Callback cb = new MediaController.Callback() {
                    @Override
                    public void onMetadataChanged(MediaMetadata metadata) {
                        mediaExecutor.execute(() -> refreshActiveMedia());
                    }

                    @Override
                    public void onPlaybackStateChanged(PlaybackState state) {
                        mediaExecutor.execute(() -> refreshActiveMedia());
                    }

                    @Override
                    public void onSessionDestroyed() {
                        mediaExecutor.execute(() -> refreshActiveMedia());
                    }
                };
                try {
                    c.registerCallback(cb, mainHandler);
                    trackedControllers.put(key, c);
                    trackedCallbacks.put(key, cb);
                } catch (Throwable ignored) {
                }
            }
        }
        for (String oldKey : new ArrayList<>(trackedControllers.keySet())) {
            if (!current.containsKey(oldKey)) {
                MediaController c = trackedControllers.remove(oldKey);
                MediaController.Callback cb = trackedCallbacks.remove(oldKey);
                if (c != null && cb != null) {
                    try {
                        c.unregisterCallback(cb);
                    } catch (Throwable ignored) {
                    }
                }
            }
        }
    }

    private void refreshActiveMedia() {
        try {
            if (sessionManager != null) {
                ComponentName cn = new ComponentName(this, LxxnaNotificationListener.class);
                List<MediaController> fresh = sessionManager.getActiveSessions(cn);
                if (fresh != null) {
                    activeControllers = new ArrayList<>(fresh);
                    mainHandler.post(this::syncControllerCallbacks);
                }
            }
        } catch (Throwable ignored) {
            // Keep existing activeControllers snapshot.
        }

        MediaController selected = pickBestController(activeControllers);
        if (selected == null) {
            return;
        }
        MediaMetadata meta = selected.getMetadata();
        if (meta == null) {
            return;
        }
        String pkg = selected.getPackageName() == null ? "" : selected.getPackageName();
        if (NavApp.fromPackage(pkg) == null) {
            lastSelectedMediaPkg = pkg;
        }
        String title = firstNonEmpty(
                meta.getString(MediaMetadata.METADATA_KEY_TITLE),
                meta.getString(MediaMetadata.METADATA_KEY_DISPLAY_TITLE)
        );
        String artist = firstNonEmpty(
                meta.getString(MediaMetadata.METADATA_KEY_ARTIST),
                meta.getString(MediaMetadata.METADATA_KEY_ALBUM_ARTIST),
                meta.getString(MediaMetadata.METADATA_KEY_DISPLAY_SUBTITLE),
                meta.getString(MediaMetadata.METADATA_KEY_ALBUM)
        );
        if (title.isEmpty() && artist.isEmpty()) {
            return;
        }
        PlaybackState state = selected.getPlaybackState();
        boolean isPlaying = state != null && state.getState() == PlaybackState.STATE_PLAYING;
        long durationMs = Math.max(0L, meta.getLong(MediaMetadata.METADATA_KEY_DURATION));
        long positionMs = state != null ? Math.max(0L, state.getPosition()) : 0L;

        String fullTrackKey = pkg + "|" + title + "|" + artist;
        String titleTrackKey = title.isEmpty() ? "" : (pkg + "|" + title);
        String artBase64 = "";
        String artMime = "";
        String artHash = "";
        String artSource = "";
        Bitmap preview = null;

        lastArtError = "";
        ArtResult art = extractAlbumArt(meta, pkg);
        if (art != null) {
            synchronized (artCache) {
                artCache.put(fullTrackKey, art);
                if (!titleTrackKey.isEmpty()) {
                    artCache.put(titleTrackKey, art);
                }
            }
            pendingRetryTrackKey = "";
        } else {
            ArtResult cached;
            synchronized (artCache) {
                cached = artCache.get(fullTrackKey);
                if (cached == null && !titleTrackKey.isEmpty()) {
                    cached = artCache.get(titleTrackKey);
                }
            }
            if (cached != null) {
                art = new ArtResult(cached.base64, cached.hash, "cached(" + cached.source + ")",
                        cached.jpegBytes, cached.preview);
            }
        }

        if (art != null) {
            artBase64 = art.base64;
            artMime = "image/jpeg";
            artHash = art.hash;
            artSource = art.source;
            preview = art.preview;
            BridgeStateStore.get().setMediaDiag(
                    pkg + " | " + truncateDiag(title, 28)
                            + " | 추출 OK src=" + artSource
                            + " jpeg=" + art.jpegBytes + "B b64=" + artBase64.length()
            );
        } else {
            if (!title.isEmpty()) {
                scheduleArtRetries(fullTrackKey);
            }
            BridgeStateStore.get().setMediaDiag(
                    pkg + " | " + truncateDiag(title, 28)
                            + " | 커버 없음 (" + (lastArtError.isEmpty() ? "no_source" : lastArtError) + ")"
            );
        }

        MediaSnapshot snap = new MediaSnapshot(
                title, artist, pkg, isPlaying, durationMs, positionMs,
                artBase64, artMime, artHash, artSource, System.currentTimeMillis()
        );
        BridgeStateStore.get().updateMedia(snap, preview);
    }

    private void scheduleArtRetries(final String trackKey) {
        if (trackKey.equals(pendingRetryTrackKey)) {
            return;
        }
        pendingRetryTrackKey = trackKey;
        for (long delayMs : ART_RETRY_DELAYS_MS) {
            mainHandler.postDelayed(() -> {
                if (!trackKey.equals(pendingRetryTrackKey)) {
                    return;
                }
                mediaExecutor.execute(() -> {
                    if (trackKey.equals(pendingRetryTrackKey)) {
                        refreshActiveMedia();
                    }
                });
            }, delayMs);
        }
    }

    private static boolean isActivePlayback(PlaybackState st) {
        if (st == null) {
            return false;
        }
        int s = st.getState();
        return s == PlaybackState.STATE_PLAYING
                || s == PlaybackState.STATE_BUFFERING
                || s == PlaybackState.STATE_FAST_FORWARDING
                || s == PlaybackState.STATE_REWINDING
                || s == PlaybackState.STATE_CONNECTING;
    }

    private MediaController pickBestController(List<MediaController> controllers) {
        if (controllers == null || controllers.isEmpty()) {
            return null;
        }
        String stickyPkg = lastSelectedMediaPkg;
        MediaController playingPreferred = null;
        MediaController playingOther = null;
        MediaController pausedPreferred = null;
        MediaController pausedOther = null;
        MediaController fallbackPlaying = null;

        for (MediaController c : controllers) {
            if (c == null) {
                continue;
            }
            MediaMetadata m = c.getMetadata();
            String title = m != null ? firstNonEmpty(
                    m.getString(MediaMetadata.METADATA_KEY_TITLE),
                    m.getString(MediaMetadata.METADATA_KEY_DISPLAY_TITLE)) : "";
            if (title.isEmpty()) {
                continue;
            }
            PlaybackState st = c.getPlaybackState();
            boolean active = isActivePlayback(st);
            String pkg = c.getPackageName() == null ? "" : c.getPackageName();
            boolean isNavVoice = NavApp.fromPackage(pkg) != null;
            if (!isNavVoice) {
                boolean isPreferred = !stickyPkg.isEmpty() && stickyPkg.equals(pkg);
                if (active) {
                    if (isPreferred && playingPreferred == null) {
                        playingPreferred = c;
                    } else if (playingOther == null) {
                        playingOther = c;
                    }
                } else {
                    if (isPreferred && pausedPreferred == null) {
                        pausedPreferred = c;
                    } else if (pausedOther == null) {
                        pausedOther = c;
                    }
                }
            } else if (active && fallbackPlaying == null) {
                fallbackPlaying = c;
            }
        }
        if (playingPreferred != null) {
            return playingPreferred;
        }
        if (playingOther != null) {
            return playingOther;
        }
        if (pausedPreferred != null) {
            return pausedPreferred;
        }
        if (pausedOther != null) {
            return pausedOther;
        }
        return fallbackPlaying;
    }

    private static final class ArtResult {
        final String base64;
        final String hash;
        final String source;
        final int jpegBytes;
        final Bitmap preview;

        ArtResult(String base64, String hash, String source, int jpegBytes, Bitmap preview) {
            this.base64 = base64;
            this.hash = hash;
            this.source = source;
            this.jpegBytes = jpegBytes;
            this.preview = preview;
        }
    }

    private ArtResult extractAlbumArt(MediaMetadata meta, String pkg) {
        Bitmap raw = safeGetBitmap(meta, MediaMetadata.METADATA_KEY_ALBUM_ART);
        String src = "metadata.album_art";
        if (raw == null) {
            raw = safeGetBitmap(meta, MediaMetadata.METADATA_KEY_ART);
            src = "metadata.art";
        }
        if (raw == null) {
            raw = safeGetBitmap(meta, MediaMetadata.METADATA_KEY_DISPLAY_ICON);
            src = "metadata.display_icon";
        }
        if (raw == null) {
            String[] uriKeys = {
                    MediaMetadata.METADATA_KEY_ALBUM_ART_URI,
                    MediaMetadata.METADATA_KEY_ART_URI,
                    MediaMetadata.METADATA_KEY_DISPLAY_ICON_URI
            };
            Set<String> tried = new HashSet<>();
            for (String key : uriKeys) {
                String uriStr = meta.getString(key);
                if (uriStr == null) {
                    continue;
                }
                uriStr = uriStr.trim();
                if (uriStr.isEmpty() || !tried.add(uriStr)) {
                    continue;
                }
                raw = loadBitmapFromUri(uriStr);
                if (isUsableBitmap(raw)) {
                    src = "metadata.uri";
                    break;
                }
                raw = null;
            }
        }
        if (raw == null) {
            raw = loadBitmapFromNotification(pkg);
            src = "notification.art";
        }
        if (!isUsableBitmap(raw)) {
            if (lastArtError.isEmpty()) {
                lastArtError = "bitmap_missing";
            }
            return null;
        }
        try {
            Bitmap square = prepareSquareSoftwareBitmap(raw, ART_MAX_DIM);
            if (square == null) {
                lastArtError = "prepare_square_null";
                return null;
            }
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            boolean compressed = square.compress(Bitmap.CompressFormat.JPEG, ART_JPEG_QUALITY, bos);
            byte[] jpegBytes = bos.toByteArray();
            if (!compressed || jpegBytes.length <= 10
                    || (jpegBytes[0] & 0xFF) != 0xFF
                    || (jpegBytes[1] & 0xFF) != 0xD8
                    || (jpegBytes[2] & 0xFF) != 0xFF) {
                lastArtError = "jpeg_compress_invalid(len=" + jpegBytes.length + ")";
                return null;
            }
            String b64 = Base64.encodeToString(jpegBytes, Base64.NO_WRAP);
            String hash = sha256Hex(jpegBytes);
            return new ArtResult(b64, hash, src, jpegBytes.length, square);
        } catch (Throwable t) {
            lastArtError = "encode_err:" + t.getClass().getSimpleName();
            return null;
        }
    }

    private static Bitmap safeGetBitmap(MediaMetadata meta, String key) {
        try {
            Bitmap bmp = meta.getBitmap(key);
            return isUsableBitmap(bmp) ? bmp : null;
        } catch (Throwable ignored) {
            return null;
        }
    }

    private static boolean isUsableBitmap(Bitmap bmp) {
        return bmp != null && !bmp.isRecycled() && bmp.getWidth() > 0 && bmp.getHeight() > 0;
    }

    private Bitmap loadBitmapFromUri(String uriStr) {
        InputStream in = null;
        HttpURLConnection conn = null;
        try {
            BitmapFactory.Options opts = new BitmapFactory.Options();
            opts.inPreferredConfig = Bitmap.Config.ARGB_8888;
            opts.inMutable = false;

            if (uriStr.startsWith("http://") || uriStr.startsWith("https://")) {
                String currentUrl = uriStr;
                for (int hop = 0; hop <= 3; hop++) {
                    if (conn != null) {
                        conn.disconnect();
                    }
                    conn = (HttpURLConnection) new URL(currentUrl).openConnection();
                    conn.setInstanceFollowRedirects(false);
                    conn.setConnectTimeout(4000);
                    conn.setReadTimeout(5000);
                    conn.setRequestProperty("User-Agent", "Mozilla/5.0 (Linux; Android)");
                    int code = conn.getResponseCode();
                    if (code >= 300 && code < 400) {
                        String loc = conn.getHeaderField("Location");
                        if (loc == null || loc.trim().isEmpty()) {
                            lastArtError = "uri_redirect_no_loc:" + code;
                            return null;
                        }
                        currentUrl = new URL(new URL(currentUrl), loc.trim()).toString();
                        continue;
                    }
                    if (code < 200 || code >= 300) {
                        lastArtError = "uri_http_" + code;
                        return null;
                    }
                    in = conn.getInputStream();
                    break;
                }
            } else {
                in = getContentResolver().openInputStream(Uri.parse(uriStr));
            }
            if (in == null) {
                lastArtError = "uri_stream_null";
                return null;
            }
            Bitmap decoded = BitmapFactory.decodeStream(in, null, opts);
            if (!isUsableBitmap(decoded)) {
                lastArtError = "uri_decode_null";
                return null;
            }
            return decoded;
        } catch (Throwable t) {
            lastArtError = "uri_err:" + t.getClass().getSimpleName();
            return null;
        } finally {
            if (in != null) {
                try {
                    in.close();
                } catch (Throwable ignored) {
                }
            }
            if (conn != null) {
                conn.disconnect();
            }
        }
    }

    private Bitmap loadBitmapFromNotification(String pkg) {
        if (pkg == null || pkg.isEmpty()) {
            return null;
        }
        try {
            StatusBarNotification[] active = getActiveNotifications();
            if (active == null) {
                return null;
            }
            // Pass 1: media notifications from pkg; Pass 2: ongoing notifications from pkg.
            for (int pass = 0; pass < 2; pass++) {
                for (StatusBarNotification sbn : active) {
                    if (!pkg.equals(sbn.getPackageName()) || sbn.getNotification() == null) {
                        continue;
                    }
                    Notification n = sbn.getNotification();
                    boolean isMedia = isMediaNotification(n);
                    if (pass == 0 && !isMedia) {
                        continue;
                    }
                    if (pass == 1 && (isMedia || !sbn.isOngoing())) {
                        continue;
                    }
                    Bitmap bmp = extractBitmapFromSingleNotification(pkg, n);
                    if (isUsableBitmap(bmp)) {
                        return bmp;
                    }
                }
            }
        } catch (Throwable t) {
            lastArtError = "notif_err:" + t.getClass().getSimpleName();
        }
        return null;
    }

    @SuppressWarnings("deprecation")
    private Bitmap extractBitmapFromSingleNotification(String pkg, Notification n) {
        Bundle extras = n.extras;
        if (extras != null) {
            String[] keys = {
                    Notification.EXTRA_LARGE_ICON_BIG,
                    Notification.EXTRA_LARGE_ICON,
                    Notification.EXTRA_PICTURE
            };
            for (String key : keys) {
                Object val = extras.get(key);
                Bitmap bmp = unwrapBitmapOrIcon(pkg, val);
                if (isUsableBitmap(bmp)) {
                    return bmp;
                }
            }
        }
        Icon large = n.getLargeIcon();
        if (large != null) {
            Bitmap bmp = loadIconSafely(pkg, large);
            if (isUsableBitmap(bmp)) {
                return bmp;
            }
        }
        return null;
    }

    private Bitmap unwrapBitmapOrIcon(String pkg, Object val) {
        if (val instanceof Bitmap) {
            Bitmap bmp = (Bitmap) val;
            return isUsableBitmap(bmp) ? bmp : null;
        }
        if (val instanceof Icon) {
            return loadIconSafely(pkg, (Icon) val);
        }
        return null;
    }

    private Bitmap loadIconSafely(String pkg, Icon icon) {
        if (icon == null) {
            return null;
        }
        try {
            Drawable d = icon.loadDrawable(this);
            Bitmap bmp = drawableToBitmap(d);
            if (isUsableBitmap(bmp)) {
                return bmp;
            }
        } catch (Throwable ignored) {
        }
        try {
            Context pkgCtx = createPackageContext(pkg, Context.CONTEXT_IGNORE_SECURITY);
            Drawable d = icon.loadDrawable(pkgCtx);
            Bitmap bmp = drawableToBitmap(d);
            if (isUsableBitmap(bmp)) {
                return bmp;
            }
        } catch (Throwable ignored) {
        }
        return null;
    }

    private static Bitmap drawableToBitmap(Drawable d) {
        if (d == null) {
            return null;
        }
        if (d instanceof BitmapDrawable) {
            Bitmap bmp = ((BitmapDrawable) d).getBitmap();
            if (isUsableBitmap(bmp)) {
                return bmp;
            }
        }
        int w = d.getIntrinsicWidth() > 0 ? d.getIntrinsicWidth() : ART_MAX_DIM;
        int h = d.getIntrinsicHeight() > 0 ? d.getIntrinsicHeight() : ART_MAX_DIM;
        Bitmap bmp = Bitmap.createBitmap(Math.min(w, ART_MAX_DIM), Math.min(h, ART_MAX_DIM), Bitmap.Config.ARGB_8888);
        Canvas canvas = new Canvas(bmp);
        d.setBounds(0, 0, canvas.getWidth(), canvas.getHeight());
        d.draw(canvas);
        return bmp;
    }

    private static Bitmap prepareSquareSoftwareBitmap(Bitmap raw, int maxDim) {
        if (!isUsableBitmap(raw)) {
            return null;
        }
        Bitmap soft = raw;
        boolean needsCopy = (Build.VERSION.SDK_INT >= 26 && raw.getConfig() == Bitmap.Config.HARDWARE)
                || raw.getConfig() == null;
        if (needsCopy) {
            soft = raw.copy(Bitmap.Config.ARGB_8888, false);
            if (!isUsableBitmap(soft)) {
                return null;
            }
        }
        try {
            int w = soft.getWidth();
            int h = soft.getHeight();
            int side = Math.min(w, h);
            int cropX = (w - side) / 2;
            int cropY = (h - side) / 2;
            int outDim = Math.max(1, Math.min(side, maxDim));
            Bitmap out = Bitmap.createBitmap(outDim, outDim, Bitmap.Config.ARGB_8888);
            Canvas canvas = new Canvas(out);
            canvas.drawColor(Color.parseColor("#0B111C"));
            Paint paint = new Paint(Paint.FILTER_BITMAP_FLAG | Paint.ANTI_ALIAS_FLAG);
            canvas.drawBitmap(soft,
                    new Rect(cropX, cropY, cropX + side, cropY + side),
                    new Rect(0, 0, outDim, outDim),
                    paint);
            return out;
        } finally {
            if (soft != raw && !soft.isRecycled()) {
                soft.recycle();
            }
        }
    }

    private static String sha256Hex(byte[] data) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] digest = md.digest(data);
            StringBuilder sb = new StringBuilder(digest.length * 2);
            for (int i = 0; i < 16 && i < digest.length; i++) {
                sb.append(String.format(Locale.US, "%02x", digest[i]));
            }
            return sb.toString();
        } catch (Throwable ignored) {
            return String.valueOf(data.length);
        }
    }

    private static String truncateDiag(String s, int max) {
        if (s == null) {
            return "";
        }
        String flat = s.replace('\n', ' ').replace('\r', ' ').trim();
        return flat.length() <= max ? flat : flat.substring(0, max) + "…";
    }

    private static String firstNonEmpty(String... values) {
        for (String v : values) {
            if (v != null && !v.trim().isEmpty()) {
                return v.trim();
            }
        }
        return "";
    }
}
