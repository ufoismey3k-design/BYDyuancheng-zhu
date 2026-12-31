package com.zhugd.bydkz;

import android.content.Context;
import android.content.SharedPreferences;

/** 本地配置（API 地址 / 签名 / 蓝牙阈值等）。 */
public class Prefs {
    private final SharedPreferences sp;

    public Prefs(Context c) {
        sp = c.getApplicationContext().getSharedPreferences("bydkz", Context.MODE_PRIVATE);
    }

    public String scheme() { return sp.getString("scheme", "http"); }
    public String host() { return sp.getString("host", ""); }
    public String token() { return sp.getString("token", ""); }
    public void setToken(String t) { sp.edit().putString("token", t == null ? "" : t.trim()).apply(); }

    /** 请求签名用的令牌：优先用设置页填写的 API 令牌，没有则回退到构建期内置（默认空）。 */
    public String sign() {
        String s = token();
        return (s == null || s.isEmpty()) ? com.zhugd.bydkz.BuildConfig.API_TOKEN : s;
    }
    public int unlockTh() { return sp.getInt("unlock_th", -60); }
    public int lockTh() { return sp.getInt("lock_th", -80); }
    public int cooldown() { return sp.getInt("cooldown", 30); }
    public boolean proximityOn() { return sp.getBoolean("proximity_on", false); }
    public boolean unlockWithPower() { return sp.getBoolean("unlock_power", false); }
    public String theme() { return sp.getString("theme", "system"); }
    public String deviceMac() { return sp.getString("device_mac", ""); }
    public String deviceName() { return sp.getString("device_name", ""); }

    public void setApi(String scheme, String host, String sign) {
        sp.edit().putString("scheme", scheme).putString("host", host.trim()).putString("sign", sign.trim()).apply();
    }
    public void setScheme(String scheme) { sp.edit().putString("scheme", scheme).apply(); }
    public void setUnlockTh(int v) { sp.edit().putInt("unlock_th", v).apply(); }
    public void setLockTh(int v) { sp.edit().putInt("lock_th", v).apply(); }
    public void setCooldown(int v) { sp.edit().putInt("cooldown", v).apply(); }
    public void setProximityOn(boolean v) { sp.edit().putBoolean("proximity_on", v).apply(); }
    public void setUnlockWithPower(boolean v) { sp.edit().putBoolean("unlock_power", v).apply(); }
    public void setTheme(String t) { sp.edit().putString("theme", t).apply(); }
    public void setDevice(String mac, String name) {
        sp.edit().putString("device_mac", mac).putString("device_name", name == null ? "" : name).apply();
    }

    public String baseUrl() {
        return scheme() + "://" + host();
    }

    public String cmdUrl(String id) {
        return baseUrl() + "/byd?id=" + id + "&sign=" + android.net.Uri.encode(sign());
    }
}
