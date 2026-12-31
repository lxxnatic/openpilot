package com.lxxnatic.tbtassist;

import android.app.Notification;
import android.content.ComponentName;
import android.content.Context;
import android.content.pm.PackageManager;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Canvas;
import android.graphics.drawable.BitmapDrawable;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.Icon;
import android.media.MediaMetadata;
import android.media.session.MediaController;
import android.media.session.MediaSessionManager;
import android.media.session.PlaybackState;
import android.net.Uri;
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
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class LxxnaNotificationListener extends NotificationListenerService {
    private static final int ART_MAX_DIM = 384;
    private static final int ART_JPEG_QUALITY = 84;

    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final ExecutorService mediaExecutor = Executors.newSingleThreadExecutor();
    private final Map<String, MediaController> trackedControllers = new ConcurrentHashMap<>();
    private final Map<String, MediaController.Callback> trackedCallbacks = new ConcurrentHashMap<>();

    private MediaSessionManager sessionManager;
    private List<MediaController> activeControllers = new ArrayList<>();
    private String lastArtHash = "";
    private String lastArtBase64 = "";
    private String lastArtTrackKey = "";
    private Bitmap lastArtPreview = null;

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
        detachMediaSessions();
        super.onListenerDisconnected();
    }

    @Override
    public void onDestroy() {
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
        if (sbn.getNotification() != null && isMediaNotification(sbn.getNotification())) {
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

        TbtSnapshot parsed = NavTextParser.parseNotification(
                app, rawTexts, hints, System.currentTimeMillis(), Calendar.getInstance());
        if (parsed != null && parsed.hasGuidanceSignal()) {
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
            activeControllers = sessionManager.getActiveSessions(cn);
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
        activeControllers.clear();
    }

    private void syncControllerCallbacks() {
        Map<String, MediaController> current = new ConcurrentHashMap<>();
        for (MediaController c : activeControllers) {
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
        MediaController selected = pickBestController(activeControllers);
        if (selected == null) {
            return;
        }
        MediaMetadata meta = selected.getMetadata();
        if (meta == null) {
            return;
        }
        String pkg = selected.getPackageName() == null ? "" : selected.getPackageName();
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

        String trackKey = pkg + "|" + title + "|" + artist;
        String artBase64 = "";
        String artMime = "";
        String artHash = "";
        String artSource = "";
        Bitmap preview = null;

        ArtResult art = extractAlbumArt(meta, pkg);
        if (art != null) {
            artBase64 = art.base64;
            artMime = "image/jpeg";
            artHash = art.hash;
            artSource = art.source;
            preview = art.preview;
            lastArtHash = artHash;
            lastArtBase64 = artBase64;
            lastArtTrackKey = trackKey;
            lastArtPreview = preview;
        } else if (trackKey.equals(lastArtTrackKey) && !lastArtBase64.isEmpty()) {
            artBase64 = lastArtBase64;
            artMime = "image/jpeg";
            artHash = lastArtHash;
            artSource = "cached";
            preview = lastArtPreview;
        }

        MediaSnapshot snap = new MediaSnapshot(
                title, artist, pkg, isPlaying, durationMs, positionMs,
                artBase64, artMime, artHash, artSource, System.currentTimeMillis()
        );
        BridgeStateStore.get().updateMedia(snap, preview);
    }

    private MediaController pickBestController(List<MediaController> controllers) {
        if (controllers == null || controllers.isEmpty()) {
            return null;
        }
        MediaController bestPlayingMusic = null;
        MediaController bestMusic = null;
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
            boolean playing = st != null && st.getState() == PlaybackState.STATE_PLAYING;
            boolean isNavVoice = NavApp.fromPackage(c.getPackageName()) != null;
            if (!isNavVoice) {
                if (playing && bestPlayingMusic == null) {
                    bestPlayingMusic = c;
                }
                if (bestMusic == null) {
                    bestMusic = c;
                }
            } else if (playing && fallbackPlaying == null) {
                fallbackPlaying = c;
            }
        }
        if (bestPlayingMusic != null) {
            return bestPlayingMusic;
        }
        if (bestMusic != null) {
            return bestMusic;
        }
        return fallbackPlaying;
    }

    private static final class ArtResult {
        final String base64;
        final String hash;
        final String source;
        final Bitmap preview;

        ArtResult(String base64, String hash, String source, Bitmap preview) {
            this.base64 = base64;
            this.hash = hash;
            this.source = source;
            this.preview = preview;
        }
    }

    private ArtResult extractAlbumArt(MediaMetadata meta, String pkg) {
        Bitmap raw = meta.getBitmap(MediaMetadata.METADATA_KEY_ALBUM_ART);
        String src = "metadata.album_art";
        if (raw == null) {
            raw = meta.getBitmap(MediaMetadata.METADATA_KEY_ART);
            src = "metadata.art";
        }
        if (raw == null) {
            raw = meta.getBitmap(MediaMetadata.METADATA_KEY_DISPLAY_ICON);
            src = "metadata.display_icon";
        }
        if (raw == null) {
            String uriStr = firstNonEmpty(
                    meta.getString(MediaMetadata.METADATA_KEY_ALBUM_ART_URI),
                    meta.getString(MediaMetadata.METADATA_KEY_ART_URI),
                    meta.getString(MediaMetadata.METADATA_KEY_DISPLAY_ICON_URI)
            );
            if (!uriStr.isEmpty()) {
                raw = loadBitmapFromUri(uriStr);
                src = "metadata.uri";
            }
        }
        if (raw == null) {
            raw = loadBitmapFromNotification(pkg);
            src = "notification.large_icon";
        }
        if (raw == null) {
            return null;
        }
        try {
            Bitmap scaled = scaleDown(raw, ART_MAX_DIM);
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            scaled.compress(Bitmap.CompressFormat.JPEG, ART_JPEG_QUALITY, bos);
            byte[] jpegBytes = bos.toByteArray();
            if (jpegBytes.length == 0) {
                return null;
            }
            String b64 = Base64.encodeToString(jpegBytes, Base64.NO_WRAP);
            String hash = sha256Hex(jpegBytes);
            return new ArtResult(b64, hash, src, scaled);
        } catch (Throwable ignored) {
            return null;
        }
    }

    private Bitmap loadBitmapFromUri(String uriStr) {
        InputStream in = null;
        HttpURLConnection conn = null;
        try {
            if (uriStr.startsWith("http://") || uriStr.startsWith("https://")) {
                conn = (HttpURLConnection) new URL(uriStr).openConnection();
                conn.setConnectTimeout(2500);
                conn.setReadTimeout(2500);
                in = conn.getInputStream();
            } else {
                in = getContentResolver().openInputStream(Uri.parse(uriStr));
            }
            if (in == null) {
                return null;
            }
            return BitmapFactory.decodeStream(in);
        } catch (Throwable ignored) {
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
            for (StatusBarNotification sbn : active) {
                if (!pkg.equals(sbn.getPackageName()) || sbn.getNotification() == null) {
                    continue;
                }
                if (!isMediaNotification(sbn.getNotification())) {
                    continue;
                }
                Icon large = sbn.getNotification().getLargeIcon();
                if (large != null) {
                    Drawable d = large.loadDrawable(this);
                    Bitmap bmp = drawableToBitmap(d);
                    if (bmp != null) {
                        return bmp;
                    }
                }
            }
        } catch (Throwable ignored) {
        }
        return null;
    }

    private static Bitmap drawableToBitmap(Drawable d) {
        if (d == null) {
            return null;
        }
        if (d instanceof BitmapDrawable && ((BitmapDrawable) d).getBitmap() != null) {
            return ((BitmapDrawable) d).getBitmap();
        }
        int w = d.getIntrinsicWidth() > 0 ? d.getIntrinsicWidth() : ART_MAX_DIM;
        int h = d.getIntrinsicHeight() > 0 ? d.getIntrinsicHeight() : ART_MAX_DIM;
        Bitmap bmp = Bitmap.createBitmap(Math.min(w, ART_MAX_DIM), Math.min(h, ART_MAX_DIM), Bitmap.Config.ARGB_8888);
        Canvas canvas = new Canvas(bmp);
        d.setBounds(0, 0, canvas.getWidth(), canvas.getHeight());
        d.draw(canvas);
        return bmp;
    }

    private static Bitmap scaleDown(Bitmap src, int maxDim) {
        int w = src.getWidth();
        int h = src.getHeight();
        if (w <= maxDim && h <= maxDim) {
            return src.copy(Bitmap.Config.ARGB_8888, false);
        }
        float scale = Math.min((float) maxDim / w, (float) maxDim / h);
        int nw = Math.max(1, Math.round(w * scale));
        int nh = Math.max(1, Math.round(h * scale));
        return Bitmap.createScaledBitmap(src, nw, nh, true);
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

    private static String firstNonEmpty(String... values) {
        for (String v : values) {
            if (v != null && !v.trim().isEmpty()) {
                return v.trim();
            }
        }
        return "";
    }
}
