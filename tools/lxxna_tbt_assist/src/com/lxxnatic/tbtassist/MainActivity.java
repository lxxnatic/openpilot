package com.lxxnatic.tbtassist;

import android.Manifest;
import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.provider.Settings;
import android.text.InputType;
import android.text.TextUtils;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;
import android.widget.Toast;

import com.lxxnatic.tbtassist.Models.BridgeStatus;
import com.lxxnatic.tbtassist.Models.MediaSnapshot;
import com.lxxnatic.tbtassist.Models.NavPriority;
import com.lxxnatic.tbtassist.Models.TbtSnapshot;

public class MainActivity extends Activity implements BridgeStateStore.Listener {
    private static final int REQ_POST_NOTIF = 1001;

    private static final int C_BG = Color.parseColor("#05080F");
    private static final int C_CARD = Color.parseColor("#0D1420");
    private static final int C_CARD_BORDER = Color.parseColor("#1E2B3E");
    private static final int C_ACCENT = Color.parseColor("#8ADAFF");
    private static final int C_ACCENT_BG = Color.parseColor("#132A3C");
    private static final int C_TEXT = Color.parseColor("#F8FAFC");
    private static final int C_MUTED = Color.parseColor("#94A3B8");
    private static final int C_GREEN = Color.parseColor("#34D399");
    private static final int C_GREEN_BG = Color.parseColor("#0F2D24");
    private static final int C_AMBER = Color.parseColor("#FBBF24");
    private static final int C_AMBER_BG = Color.parseColor("#2E230D");
    private static final int C_RED = Color.parseColor("#F87171");
    private static final int C_RED_BG = Color.parseColor("#2D1215");

    private final Handler uiHandler = new Handler(Looper.getMainLooper());
    private AppConfig config;
    private boolean logExpanded = false;

    private TextView connBadge;
    private Button startStopBtn;
    private TextView activeNavBadge;
    private TextView tbtPreviewText;
    private TextView tbtStatusText;
    private ImageView mediaArtView;
    private TextView mediaTitleText;
    private TextView mediaArtistText;
    private TextView mediaStatusText;
    private Switch tbtSwitch;
    private Switch mediaSwitch;
    private Button prioTmapBtn;
    private Button prioNaverBtn;
    private TextView detectTmapText;
    private TextView detectNaverText;
    private Switch autoStartSwitch;
    private Switch autoDiscoverSwitch;
    private EditText manualIpEdit;
    private TextView pingResultText;
    private TextView permNotifBadge;
    private TextView permPostNotifBadge;
    private TextView permA11yBadge;
    private View permAppInfoDivider;
    private LinearLayout permAppInfoRow;
    private TextView permBatteryBadge;
    private Button logToggleBtn;
    private TextView logText;

    private final Runnable refreshTicker = new Runnable() {
        @Override
        public void run() {
            renderState();
            uiHandler.postDelayed(this, 1000L);
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        config = new AppConfig(this);
        buildUi();
        BridgeStateStore.get().addListener(this);
        AutoStartManager.get().ensureStarted(this);
        renderState();
    }

    @Override
    protected void onResume() {
        super.onResume();
        AutoStartManager.get().ensureStarted(this);
        uiHandler.post(refreshTicker);
        renderState();
    }

    @Override
    protected void onPause() {
        uiHandler.removeCallbacks(refreshTicker);
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        BridgeStateStore.get().removeListener(this);
        super.onDestroy();
    }

    @Override
    public void onStateChanged() {
        uiHandler.post(this::renderState);
    }

    private void buildUi() {
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(C_BG);
        scroll.setFillViewport(true);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(16), dp(20), dp(16), dp(28));
        scroll.addView(root);

        // --- Header ---
        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.HORIZONTAL);
        header.setGravity(Gravity.CENTER_VERTICAL);
        header.setPadding(dp(4), dp(0), dp(4), dp(14));

        ImageView moon = new ImageView(this);
        moon.setImageResource(R.drawable.ic_launcher_fg);
        LinearLayout.LayoutParams moonLp = new LinearLayout.LayoutParams(dp(44), dp(44));
        moonLp.rightMargin = dp(12);
        header.addView(moon, moonLp);

        LinearLayout titleCol = new LinearLayout(this);
        titleCol.setOrientation(LinearLayout.VERTICAL);
        TextView title = label("LXXNA TBT Assist", 20, C_TEXT, true);
        TextView subtitle = label("티맵 · 네이버지도 TBT & 미디어 연동", 12, C_MUTED, false);
        titleCol.addView(title);
        titleCol.addView(subtitle);
        header.addView(titleCol, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        connBadge = pill("미연결", C_AMBER, C_AMBER_BG);
        header.addView(connBadge);
        root.addView(header);

        startStopBtn = actionButton("전송 시작", C_ACCENT, Color.parseColor("#05080F"));
        startStopBtn.setOnClickListener(v -> toggleService());
        LinearLayout.LayoutParams startLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(48));
        startLp.bottomMargin = dp(14);
        root.addView(startStopBtn, startLp);

        // --- 1. Live Status Card ---
        LinearLayout statusCard = card();
        LinearLayout statusHead = row();
        statusHead.addView(label("실시간 상태", 14, C_ACCENT, true),
                new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        activeNavBadge = pill("안내 대기", C_MUTED, Color.parseColor("#182233"));
        statusHead.addView(activeNavBadge);
        statusCard.addView(statusHead);

        tbtPreviewText = label("감지된 내비 안내가 없습니다", 15, C_TEXT, true);
        tbtPreviewText.setPadding(0, dp(10), 0, dp(2));
        statusCard.addView(tbtPreviewText);
        tbtStatusText = label("TBT 전송: 대기", 12, C_MUTED, false);
        statusCard.addView(tbtStatusText);

        statusCard.addView(divider(dp(12)));

        LinearLayout mediaRow = row();
        mediaArtView = new ImageView(this);
        mediaArtView.setScaleType(ImageView.ScaleType.CENTER_CROP);
        GradientDrawable artBg = new GradientDrawable();
        artBg.setColor(Color.parseColor("#162032"));
        artBg.setCornerRadius(dp(8));
        mediaArtView.setBackground(artBg);
        mediaArtView.setClipToOutline(true);
        LinearLayout.LayoutParams artLp = new LinearLayout.LayoutParams(dp(46), dp(46));
        artLp.rightMargin = dp(12);
        mediaRow.addView(mediaArtView, artLp);

        LinearLayout mediaCol = new LinearLayout(this);
        mediaCol.setOrientation(LinearLayout.VERTICAL);
        mediaTitleText = label("재생 중인 미디어 없음", 14, C_TEXT, true);
        mediaTitleText.setSingleLine(true);
        mediaTitleText.setEllipsize(TextUtils.TruncateAt.END);
        mediaArtistText = label("음악 앱 재생 시 자동 감지됩니다", 12, C_MUTED, false);
        mediaArtistText.setSingleLine(true);
        mediaArtistText.setEllipsize(TextUtils.TruncateAt.END);
        mediaStatusText = label("미디어 전송: 대기", 11, C_MUTED, false);
        mediaCol.addView(mediaTitleText);
        mediaCol.addView(mediaArtistText);
        mediaCol.addView(mediaStatusText);
        mediaRow.addView(mediaCol, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        statusCard.addView(mediaRow);
        root.addView(statusCard);

        // --- 2. Feature Toggles Card ---
        LinearLayout toggleCard = card();
        toggleCard.addView(sectionTitle("전송 기능 설정"));

        tbtSwitch = switchRow(toggleCard, "TBT 내비 안내 전송", "회전 안내·남은 거리·도착 시간을 comma로 전송",
                config.isTbtEnabled(), checked -> {
                    config.setTbtEnabled(checked);
                    BridgeStateStore.get().addLog("TBT 전송 " + (checked ? "ON" : "OFF"));
                    BridgeStateStore.get().notifySettingsChanged();
                });
        toggleCard.addView(divider(dp(8)));
        mediaSwitch = switchRow(toggleCard, "음악(미디어) 정보 전송", "제목·가수·앨범 커버를 클러스터에 전송",
                config.isMediaEnabled(), checked -> {
                    config.setMediaEnabled(checked);
                    BridgeStateStore.get().addLog("미디어 전송 " + (checked ? "ON" : "OFF"));
                    BridgeStateStore.get().notifySettingsChanged();
                });
        root.addView(toggleCard);

        // --- 3. Nav Priority Card ---
        LinearLayout prioCard = card();
        prioCard.addView(sectionTitle("내비 우선순위 설정"));
        TextView prioHelp = label("티맵과 네이버지도가 동시에 실행 중일 때 우선 전송할 앱을 선택합니다.", 12, C_MUTED, false);
        prioHelp.setPadding(0, 0, 0, dp(10));
        prioCard.addView(prioHelp);

        LinearLayout prioRow = row();
        prioTmapBtn = new Button(this);
        prioTmapBtn.setText("티맵 우선");
        prioTmapBtn.setAllCaps(false);
        prioTmapBtn.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        prioTmapBtn.setOnClickListener(v -> {
            config.setPriority(NavPriority.TMAP_FIRST);
            BridgeStateStore.get().addLog("우선순위 변경: 티맵 우선");
            BridgeStateStore.get().notifySettingsChanged();
            renderState();
        });
        LinearLayout.LayoutParams b1Lp = new LinearLayout.LayoutParams(0, dp(42), 1f);
        b1Lp.rightMargin = dp(8);
        prioRow.addView(prioTmapBtn, b1Lp);

        prioNaverBtn = new Button(this);
        prioNaverBtn.setText("네이버지도 우선");
        prioNaverBtn.setAllCaps(false);
        prioNaverBtn.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        prioNaverBtn.setOnClickListener(v -> {
            config.setPriority(NavPriority.NAVER_FIRST);
            BridgeStateStore.get().addLog("우선순위 변경: 네이버지도 우선");
            BridgeStateStore.get().notifySettingsChanged();
            renderState();
        });
        prioRow.addView(prioNaverBtn, new LinearLayout.LayoutParams(0, dp(42), 1f));
        prioCard.addView(prioRow);

        LinearLayout detectRow = row();
        detectRow.setPadding(0, dp(10), 0, 0);
        detectTmapText = label("티맵: 대기", 12, C_MUTED, false);
        detectNaverText = label("네이버지도: 대기", 12, C_MUTED, false);
        detectRow.addView(detectTmapText, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        detectRow.addView(detectNaverText, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        prioCard.addView(detectRow);
        root.addView(prioCard);

        // --- 4. Comma Connection Card ---
        LinearLayout connCard = card();
        connCard.addView(sectionTitle("콤마 연결 설정"));
        autoStartSwitch = switchRow(connCard, "자동 전송 시작", "동일 Wi-Fi·핫스팟에서 comma 감지 시 자동으로 전송 시작",
                config.isAutoStartEnabled(), checked -> {
                    config.setAutoStartEnabled(checked);
                    BridgeStateStore.get().addLog("자동 전송 시작 " + (checked ? "ON" : "OFF"));
                    if (checked) {
                        AutoStartManager.get().onAutoStartEnabled(this);
                    } else {
                        AutoStartManager.get().onAutoStartDisabled();
                    }
                    BridgeStateStore.get().notifySettingsChanged();
                    renderState();
                });
        connCard.addView(divider(dp(8)));
        autoDiscoverSwitch = switchRow(connCard, "자동 탐색 (UDP 7705)", "같은 Wi-Fi/핫스팟의 comma 자동 인식",
                config.isAutoDiscover(), checked -> {
                    config.setAutoDiscover(checked);
                    BridgeStateStore.get().notifySettingsChanged();
                });

        LinearLayout ipRow = row();
        ipRow.setPadding(0, dp(10), 0, dp(10));
        manualIpEdit = new EditText(this);
        manualIpEdit.setHint("수동 IP (예: 192.168.43.10)");
        manualIpEdit.setHintTextColor(Color.parseColor("#54657C"));
        manualIpEdit.setTextColor(C_TEXT);
        manualIpEdit.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        manualIpEdit.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        manualIpEdit.setSingleLine(true);
        manualIpEdit.setText(config.getManualIp());
        manualIpEdit.setPadding(dp(12), dp(8), dp(12), dp(8));
        GradientDrawable editBg = new GradientDrawable();
        editBg.setColor(Color.parseColor("#080D16"));
        editBg.setCornerRadius(dp(10));
        editBg.setStroke(dp(1), C_CARD_BORDER);
        manualIpEdit.setBackground(editBg);
        LinearLayout.LayoutParams ipLp = new LinearLayout.LayoutParams(0, dp(42), 1f);
        ipLp.rightMargin = dp(8);
        ipRow.addView(manualIpEdit, ipLp);

        Button saveIpBtn = actionButton("저장", Color.parseColor("#1B2A40"), C_TEXT);
        saveIpBtn.setOnClickListener(v -> {
            String ip = manualIpEdit.getText().toString().trim();
            config.setManualIp(ip);
            BridgeStateStore.get().addLog(ip.isEmpty() ? "수동 IP 삭제" : "수동 IP 저장: " + ip);
            BridgeStateStore.get().notifySettingsChanged();
            AutoStartManager.get().nudgeCheck(this);
            Toast.makeText(this, "IP가 저장되었습니다", Toast.LENGTH_SHORT).show();
            renderState();
        });
        ipRow.addView(saveIpBtn, new LinearLayout.LayoutParams(dp(72), dp(42)));
        connCard.addView(ipRow);

        LinearLayout testRow = row();
        Button pingBtn = actionButton("연결 테스트", Color.parseColor("#152436"), C_ACCENT);
        pingBtn.setOnClickListener(v -> sendServiceAction(CommaBridgeService.ACTION_TEST_CONNECTION));
        LinearLayout.LayoutParams pingLp = new LinearLayout.LayoutParams(0, dp(40), 1f);
        pingLp.rightMargin = dp(8);
        testRow.addView(pingBtn, pingLp);

        Button testTbtBtn = actionButton("TBT 테스트 (10초)", Color.parseColor("#152436"), C_TEXT);
        testTbtBtn.setOnClickListener(v -> sendServiceAction(CommaBridgeService.ACTION_TEST_TBT));
        testRow.addView(testTbtBtn, new LinearLayout.LayoutParams(0, dp(40), 1f));
        connCard.addView(testRow);

        pingResultText = label("", 12, C_MUTED, false);
        pingResultText.setPadding(0, dp(8), 0, 0);
        pingResultText.setVisibility(View.GONE);
        connCard.addView(pingResultText);
        root.addView(connCard);

        // --- 5. Permissions Card ---
        LinearLayout permCard = card();
        permCard.addView(sectionTitle("권한 설정"));
        permNotifBadge = permissionRow(permCard, "알림 접근 권한 (필수)", "TBT 알림 및 음악 메타데이터 읽기",
                () -> startActivity(new Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)));
        if (Build.VERSION.SDK_INT >= 33) {
            permCard.addView(divider(dp(8)));
            permPostNotifBadge = permissionRow(permCard, "알림 표시 권한", "Android 13+ 백그라운드 상태 알림",
                    this::requestPostNotificationPermission);
        }
        permCard.addView(divider(dp(8)));
        permA11yBadge = permissionRow(permCard, "접근성 서비스 (TBT 필수)", "티맵/네이버지도 화면의 TBT 수집에 필수입니다",
                () -> startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)));
        if (Build.VERSION.SDK_INT >= 33) {
            permAppInfoDivider = divider(dp(8));
            permCard.addView(permAppInfoDivider);
            permAppInfoRow = row();
            permAppInfoRow.setOnClickListener(v -> openAppDetailsSettings());
            permAppInfoRow.setPadding(0, dp(2), 0, dp(2));
            LinearLayout infoCol = new LinearLayout(this);
            infoCol.setOrientation(LinearLayout.VERTICAL);
            infoCol.addView(label("앱 정보 (제한된 설정 허용)", 13, C_AMBER, true));
            infoCol.addView(label("접근성이 회색으로 막혀 있으면: 앱 정보 → 우측 상단 ⋮ → 제한된 설정 허용", 11, C_MUTED, false));
            permAppInfoRow.addView(infoCol, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
            TextView openBadge = pill("열기", C_AMBER, C_AMBER_BG);
            openBadge.setOnClickListener(v -> openAppDetailsSettings());
            permAppInfoRow.addView(openBadge);
            permCard.addView(permAppInfoRow);
        }
        permCard.addView(divider(dp(8)));
        permBatteryBadge = permissionRow(permCard, "배터리 최적화 제외 (권장)", "주행 중 백그라운드 전송 유지",
                this::requestBatteryExemption);
        root.addView(permCard);

        // --- 6. Diagnostics & Raw Capture Log Card ---
        LinearLayout logCard = card();
        LinearLayout logBtnRow = row();
        logToggleBtn = actionButton("수집 원문 · 진단 로그 보기", Color.parseColor("#111B2B"), C_MUTED);
        logToggleBtn.setOnClickListener(v -> {
            logExpanded = !logExpanded;
            logText.setVisibility(logExpanded ? View.VISIBLE : View.GONE);
            logToggleBtn.setText(logExpanded ? "진단 로그 숨기기" : "수집 원문 · 진단 로그 보기");
        });
        LinearLayout.LayoutParams logToggleLp = new LinearLayout.LayoutParams(0, dp(38), 1f);
        logToggleLp.rightMargin = dp(8);
        logBtnRow.addView(logToggleBtn, logToggleLp);

        Button copyDiagBtn = actionButton("진단 복사", Color.parseColor("#152436"), C_ACCENT);
        copyDiagBtn.setOnClickListener(v -> copyDiagnosticsToClipboard());
        logBtnRow.addView(copyDiagBtn, new LinearLayout.LayoutParams(dp(92), dp(38)));
        logCard.addView(logBtnRow);

        logText = new TextView(this);
        logText.setTypeface(Typeface.MONOSPACE);
        logText.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
        logText.setTextColor(C_MUTED);
        logText.setPadding(dp(4), dp(10), dp(4), dp(2));
        logText.setTextIsSelectable(true);
        logText.setVisibility(View.GONE);
        logCard.addView(logText);
        root.addView(logCard);

        setContentView(scroll);
    }

    private void toggleService() {
        boolean running = BridgeStateStore.get().isServiceRunning();
        if (running) {
            sendServiceAction(CommaBridgeService.ACTION_STOP);
        } else {
            AutoStartManager.get().onManualStartRequested();
            if (!isNotificationListenerEnabled()) {
                Toast.makeText(this, "먼저 알림 접근 권한을 허용해 주세요", Toast.LENGTH_LONG).show();
            }
            sendServiceAction(CommaBridgeService.ACTION_START);
        }
    }

    private void sendServiceAction(String action) {
        Intent intent = new Intent(this, CommaBridgeService.class);
        intent.setAction(action);
        if (CommaBridgeService.ACTION_STOP.equals(action)) {
            startService(intent);
        } else {
            startForegroundService(intent);
        }
    }

    private void requestPostNotificationPermission() {
        if (Build.VERSION.SDK_INT >= 33) {
            if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, REQ_POST_NOTIF);
            } else {
                Toast.makeText(this, "이미 허용되어 있습니다", Toast.LENGTH_SHORT).show();
            }
        }
    }

    private void openAppDetailsSettings() {
        try {
            Intent intent = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS);
            intent.setData(Uri.parse("package:" + getPackageName()));
            startActivity(intent);
        } catch (Throwable ignored) {
            startActivity(new Intent(Settings.ACTION_SETTINGS));
        }
    }

    private void copyDiagnosticsToClipboard() {
        String report = BridgeStateStore.get().buildDiagnosticsReport(config, System.currentTimeMillis());
        ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
        if (cm != null) {
            cm.setPrimaryClip(ClipData.newPlainText("LXXNA Diagnostics", report));
            Toast.makeText(this, "진단 로그를 클립보드에 복사했습니다", Toast.LENGTH_SHORT).show();
        } else {
            Toast.makeText(this, "클립보드 서비스를 사용할 수 없습니다", Toast.LENGTH_SHORT).show();
        }
    }

    private void requestBatteryExemption() {
        try {
            Intent intent = new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS);
            intent.setData(Uri.parse("package:" + getPackageName()));
            startActivity(intent);
        } catch (Throwable ignored) {
            startActivity(new Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS));
        }
    }

    private void renderState() {
        long now = System.currentTimeMillis();
        BridgeStatus st = BridgeStateStore.get().snapshot(config, now);
        boolean a11yOk = isAccessibilityEnabled();

        if (st.serviceRunning && !st.targetIp.isEmpty()) {
            stylePill(connBadge, st.targetIp + " (" + st.ipSource + ")", C_GREEN, C_GREEN_BG);
        } else if (st.serviceRunning) {
            stylePill(connBadge, "comma 탐색 중", C_AMBER, C_AMBER_BG);
        } else if (config.isAutoStartEnabled() && AutoStartManager.get().isSuppressedOnCurrentNetwork(this)) {
            stylePill(connBadge, "수동 중지됨", C_MUTED, Color.parseColor("#182233"));
        } else if (config.isAutoStartEnabled()) {
            stylePill(connBadge, "자동 대기 중", C_ACCENT, C_ACCENT_BG);
        } else {
            stylePill(connBadge, "중지됨", C_MUTED, Color.parseColor("#182233"));
        }

        if (st.serviceRunning) {
            startStopBtn.setText("전송 중지");
            styleButton(startStopBtn, C_RED_BG, C_RED, C_RED);
        } else {
            startStopBtn.setText("전송 시작");
            styleButton(startStopBtn, C_ACCENT, Color.parseColor("#05080F"), C_ACCENT);
        }

        TbtSnapshot active = st.activeTbt;
        if (!config.isTbtEnabled()) {
            stylePill(activeNavBadge, "TBT 꺼짐", C_MUTED, Color.parseColor("#182233"));
            tbtPreviewText.setText("TBT 전송이 꺼져 있습니다");
        } else if (active != null) {
            stylePill(activeNavBadge, active.sourceApp.displayName + " 안내 중", C_GREEN, C_GREEN_BG);
            tbtPreviewText.setText(active.rawSummary);
        } else if (!a11yOk) {
            stylePill(activeNavBadge, "권한 필요", C_RED, C_RED_BG);
            tbtPreviewText.setText("접근성 서비스가 꺼져 있습니다 (아래 권한 설정에서 켜주세요)");
        } else {
            stylePill(activeNavBadge, "안내 대기", C_MUTED, Color.parseColor("#182233"));
            tbtPreviewText.setText("티맵 또는 네이버지도 길안내 대기 중");
        }
        tbtStatusText.setText("TBT 전송: " + st.lastTbtResult);

        MediaSnapshot m = st.media;
        Bitmap art = BridgeStateStore.get().getMediaPreviewBitmap();
        if (art != null) {
            mediaArtView.setImageBitmap(art);
        } else {
            mediaArtView.setImageResource(R.drawable.ic_notif_moon);
        }
        if (!config.isMediaEnabled()) {
            mediaTitleText.setText("미디어 전송 꺼짐");
            mediaArtistText.setText("스위치를 켜면 재생 정보를 전송합니다");
        } else if (m != null && m.hasContent()) {
            mediaTitleText.setText(m.title.isEmpty() ? "(제목 없음)" : m.title);
            mediaArtistText.setText((m.isPlaying ? "재생 중 · " : "일시정지 · ")
                    + (m.artist.isEmpty() ? m.packageName : m.artist));
        } else {
            mediaTitleText.setText("재생 중인 미디어 없음");
            mediaArtistText.setText("음악 앱 재생 시 자동 감지됩니다");
        }
        mediaStatusText.setText("미디어 전송: " + st.lastMediaResult);

        NavPriority prio = config.getPriority();
        styleButton(prioTmapBtn,
                prio == NavPriority.TMAP_FIRST ? C_ACCENT_BG : Color.parseColor("#080D16"),
                prio == NavPriority.TMAP_FIRST ? C_ACCENT : C_MUTED,
                prio == NavPriority.TMAP_FIRST ? C_ACCENT : C_CARD_BORDER);
        styleButton(prioNaverBtn,
                prio == NavPriority.NAVER_FIRST ? C_ACCENT_BG : Color.parseColor("#080D16"),
                prio == NavPriority.NAVER_FIRST ? C_ACCENT : C_MUTED,
                prio == NavPriority.NAVER_FIRST ? C_ACCENT : C_CARD_BORDER);

        detectTmapText.setText("티맵: " + (st.tmapActive ? "안내 중" : "대기"));
        detectTmapText.setTextColor(st.tmapActive ? C_GREEN : C_MUTED);
        detectNaverText.setText("네이버지도: " + (st.naverActive ? "안내 중" : "대기"));
        detectNaverText.setTextColor(st.naverActive ? C_GREEN : C_MUTED);

        if (!st.lastPingResult.isEmpty()) {
            pingResultText.setVisibility(View.VISIBLE);
            pingResultText.setText(st.lastPingResult);
        }

        updatePermBadge(permNotifBadge, isNotificationListenerEnabled(), "허용됨", "필수 설정");
        if (permPostNotifBadge != null && Build.VERSION.SDK_INT >= 33) {
            boolean postOk = checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                    == PackageManager.PERMISSION_GRANTED;
            updatePermBadge(permPostNotifBadge, postOk, "허용됨", "권한 요청");
        }
        if (a11yOk) {
            stylePill(permA11yBadge, "활성", C_GREEN, C_GREEN_BG);
        } else {
            stylePill(permA11yBadge, "필수 설정", C_RED, C_RED_BG);
        }
        if (permAppInfoRow != null && permAppInfoDivider != null) {
            int vis = a11yOk ? View.GONE : View.VISIBLE;
            permAppInfoRow.setVisibility(vis);
            permAppInfoDivider.setVisibility(vis);
        }
        updatePermBadge(permBatteryBadge, isIgnoringBatteryOptimizations(), "제외됨", "설정 권장");

        StringBuilder sb = new StringBuilder(1024);
        sb.append("[접근성 TBT 수집]\n").append(st.a11yDiag);
        sb.append("\n\n[알림 TBT 수집]\n").append(st.notifDiag);
        sb.append("\n\n[미디어 커버 진단]\n").append(st.mediaDiag);
        sb.append("\n\n[최근 로그]\n");
        if (st.logs.isEmpty()) {
            sb.append("로그가 없습니다.");
        } else {
            for (int i = 0; i < st.logs.size(); i++) {
                if (i > 0) {
                    sb.append('\n');
                }
                sb.append(st.logs.get(i));
            }
        }
        logText.setText(sb.toString());
    }

    private void updatePermBadge(TextView badge, boolean ok, String okText, String missingText) {
        if (ok) {
            stylePill(badge, okText, C_GREEN, C_GREEN_BG);
        } else {
            stylePill(badge, missingText, C_AMBER, C_AMBER_BG);
        }
    }

    private boolean isNotificationListenerEnabled() {
        String flat = Settings.Secure.getString(getContentResolver(), "enabled_notification_listeners");
        if (flat == null || flat.isEmpty()) {
            return false;
        }
        ComponentName cn = new ComponentName(this, LxxnaNotificationListener.class);
        return flat.contains(cn.flattenToString()) || flat.contains(cn.flattenToShortString());
    }

    private boolean isAccessibilityEnabled() {
        String flat = Settings.Secure.getString(getContentResolver(), Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES);
        if (flat == null || flat.isEmpty()) {
            return false;
        }
        ComponentName cn = new ComponentName(this, LxxnaNavAccessibilityService.class);
        return flat.contains(cn.flattenToString()) || flat.contains(cn.flattenToShortString());
    }

    private boolean isIgnoringBatteryOptimizations() {
        PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
        return pm != null && pm.isIgnoringBatteryOptimizations(getPackageName());
    }

    // --- UI helper builders ----------------------------------------------------------------------------------------

    private interface BoolCallback {
        void onChanged(boolean checked);
    }

    private LinearLayout card() {
        LinearLayout ll = new LinearLayout(this);
        ll.setOrientation(LinearLayout.VERTICAL);
        ll.setPadding(dp(16), dp(14), dp(16), dp(14));
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(C_CARD);
        bg.setCornerRadius(dp(16));
        bg.setStroke(dp(1), C_CARD_BORDER);
        ll.setBackground(bg);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = dp(12);
        ll.setLayoutParams(lp);
        return ll;
    }

    private LinearLayout row() {
        LinearLayout ll = new LinearLayout(this);
        ll.setOrientation(LinearLayout.HORIZONTAL);
        ll.setGravity(Gravity.CENTER_VERTICAL);
        return ll;
    }

    private TextView sectionTitle(String text) {
        TextView tv = label(text, 14, C_ACCENT, true);
        tv.setPadding(0, 0, 0, dp(10));
        return tv;
    }

    private TextView label(String text, float sp, int color, boolean bold) {
        TextView tv = new TextView(this);
        tv.setText(text);
        tv.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        tv.setTextColor(color);
        if (bold) {
            tv.setTypeface(Typeface.DEFAULT_BOLD);
        }
        return tv;
    }

    private TextView pill(String text, int fg, int bg) {
        TextView tv = label(text, 11, fg, true);
        tv.setPadding(dp(10), dp(4), dp(10), dp(4));
        stylePill(tv, text, fg, bg);
        return tv;
    }

    private void stylePill(TextView tv, String text, int fg, int bg) {
        tv.setText(text);
        tv.setTextColor(fg);
        GradientDrawable gd = new GradientDrawable();
        gd.setColor(bg);
        gd.setCornerRadius(dp(99));
        tv.setBackground(gd);
    }

    private Button actionButton(String text, int bg, int fg) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        styleButton(b, bg, fg, bg);
        return b;
    }

    private void styleButton(Button b, int bg, int fg, int stroke) {
        b.setTextColor(fg);
        GradientDrawable gd = new GradientDrawable();
        gd.setColor(bg);
        gd.setCornerRadius(dp(12));
        gd.setStroke(dp(1), stroke);
        b.setBackground(gd);
    }

    private Switch switchRow(LinearLayout parent, String title, String sub, boolean initial, BoolCallback cb) {
        LinearLayout r = row();
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.addView(label(title, 14, C_TEXT, true));
        col.addView(label(sub, 12, C_MUTED, false));
        r.addView(col, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));

        Switch sw = new Switch(this);
        sw.setChecked(initial);
        sw.setThumbTintList(ColorStateList.valueOf(initial ? C_ACCENT : Color.parseColor("#64748B")));
        sw.setTrackTintList(ColorStateList.valueOf(initial ? Color.parseColor("#1D4E6C") : Color.parseColor("#1F2937")));
        sw.setOnCheckedChangeListener((buttonView, isChecked) -> {
            sw.setThumbTintList(ColorStateList.valueOf(isChecked ? C_ACCENT : Color.parseColor("#64748B")));
            sw.setTrackTintList(ColorStateList.valueOf(isChecked ? Color.parseColor("#1D4E6C") : Color.parseColor("#1F2937")));
            cb.onChanged(isChecked);
        });
        r.addView(sw);
        parent.addView(r);
        return sw;
    }

    private TextView permissionRow(LinearLayout parent, String title, String sub, Runnable onClick) {
        LinearLayout r = row();
        r.setOnClickListener(v -> onClick.run());
        r.setPadding(0, dp(2), 0, dp(2));
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.addView(label(title, 13, C_TEXT, true));
        col.addView(label(sub, 11, C_MUTED, false));
        r.addView(col, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        TextView badge = pill("확인 중", C_MUTED, Color.parseColor("#182233"));
        badge.setOnClickListener(v -> onClick.run());
        r.addView(badge);
        parent.addView(r);
        return badge;
    }

    private View divider(int verticalMargin) {
        View v = new View(this);
        v.setBackgroundColor(Color.parseColor("#192334"));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(1));
        lp.topMargin = verticalMargin;
        lp.bottomMargin = verticalMargin;
        v.setLayoutParams(lp);
        return v;
    }

    private int dp(int value) {
        return Math.round(TypedValue.applyDimension(
                TypedValue.COMPLEX_UNIT_DIP, value, getResources().getDisplayMetrics()));
    }
}
