package com.lxxnatic.tbtassist;

import android.content.Context;
import android.content.SharedPreferences;

import com.lxxnatic.tbtassist.Models.NavPriority;

public final class AppConfig {
    private static final String PREFS = "lxxna_tbt_assist_prefs";
    private static final String KEY_TBT_ENABLED = "tbt_enabled";
    private static final String KEY_MEDIA_ENABLED = "media_enabled";
    private static final String KEY_PRIORITY = "nav_priority";
    private static final String KEY_AUTO_DISCOVER = "auto_discover";
    private static final String KEY_MANUAL_IP = "manual_ip";
    private static final String KEY_SERVICE_WANTED = "service_wanted";
    private static final String KEY_AUTO_START = "auto_start_enabled";
    private static final String KEY_LAST_KNOWN_IP = "last_known_ip";

    private final SharedPreferences prefs;

    public AppConfig(Context context) {
        this.prefs = context.getApplicationContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    public boolean isTbtEnabled() {
        return prefs.getBoolean(KEY_TBT_ENABLED, true);
    }

    public void setTbtEnabled(boolean enabled) {
        prefs.edit().putBoolean(KEY_TBT_ENABLED, enabled).apply();
    }

    public boolean isMediaEnabled() {
        return prefs.getBoolean(KEY_MEDIA_ENABLED, true);
    }

    public void setMediaEnabled(boolean enabled) {
        prefs.edit().putBoolean(KEY_MEDIA_ENABLED, enabled).apply();
    }

    public NavPriority getPriority() {
        return NavPriority.fromName(prefs.getString(KEY_PRIORITY, NavPriority.TMAP_FIRST.name()));
    }

    public void setPriority(NavPriority priority) {
        prefs.edit().putString(KEY_PRIORITY, priority.name()).apply();
    }

    public boolean isAutoDiscover() {
        return prefs.getBoolean(KEY_AUTO_DISCOVER, true);
    }

    public void setAutoDiscover(boolean enabled) {
        prefs.edit().putBoolean(KEY_AUTO_DISCOVER, enabled).apply();
    }

    public String getManualIp() {
        return prefs.getString(KEY_MANUAL_IP, "").trim();
    }

    public void setManualIp(String ip) {
        prefs.edit().putString(KEY_MANUAL_IP, ip == null ? "" : ip.trim()).apply();
    }

    public boolean isServiceWanted() {
        return prefs.getBoolean(KEY_SERVICE_WANTED, false);
    }

    public void setServiceWanted(boolean wanted) {
        prefs.edit().putBoolean(KEY_SERVICE_WANTED, wanted).apply();
    }

    public boolean isAutoStartEnabled() {
        return prefs.getBoolean(KEY_AUTO_START, true);
    }

    public void setAutoStartEnabled(boolean enabled) {
        prefs.edit().putBoolean(KEY_AUTO_START, enabled).apply();
    }

    public String getLastKnownIp() {
        return prefs.getString(KEY_LAST_KNOWN_IP, "").trim();
    }

    public void setLastKnownIp(String ip) {
        prefs.edit().putString(KEY_LAST_KNOWN_IP, ip == null ? "" : ip.trim()).apply();
    }
}
