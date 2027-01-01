package com.zhugd.bydkz;

import android.Manifest;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.le.BluetoothLeScanner;
import android.bluetooth.le.ScanCallback;
import android.bluetooth.le.ScanResult;
import android.bluetooth.le.ScanSettings;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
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
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.SeekBar;
import android.widget.TextView;
import android.widget.Toast;

import androidx.annotation.NonNull;
import androidx.appcompat.app.AppCompatActivity;
import androidx.appcompat.app.AppCompatDelegate;
import androidx.appcompat.widget.SwitchCompat;
import androidx.core.app.ActivityCompat;
import androidx.core.content.ContextCompat;

import com.google.android.material.button.MaterialButton;

import org.json.JSONObject;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class MainActivity extends AppCompatActivity {

    private static final int REQ_PERM = 100;
    private static final int C_PRIMARY = 0xFF6A4DF0;
    private static final int C_BG = 0xFFF4F1FB;
    private static final int C_TEXT = 0xFF1F1B2E;
    private static final int C_MUTED = 0xFF8B86A3;

    private Prefs prefs;
    private final ExecutorService exec = Executors.newSingleThreadExecutor();
    private final Handler ui = new Handler(Looper.getMainLooper());

    private FrameLayout container;
    private final View[] panels = new View[5];
    private final TextView[] tabViews = new TextView[5];
    private int currentTab = 0;

    // 控制页状态
    private TextView ctrlSignal, ctrlElec, ctrlRange, ctrlLock, ctrlTrunk;
    // 车况页
    private WebView webView;
    private WebView trackWebView;
    private boolean pendingProx = false;
    // 设备页
    private TextView boundName, boundMac;
    private LinearLayout scanList;
    private final Map<String, DeviceItem> found = new LinkedHashMap<>();
    private BluetoothLeScanner bleScanner;
    private boolean scanning = false;
    // 设置页
    private String pendingScheme = "http";
    private MaterialButton btnHttp, btnHttps, btnThemeSystem, btnThemeLight, btnThemeDark;
    private EditText etHost, etToken;
    private TextView lblCooldown, lblUnlockTh, lblLockTh;

    static class DeviceItem {
        String mac, name; int rssi;
        DeviceItem(String mac, String name, int rssi) { this.mac = mac; this.name = name; this.rssi = rssi; }
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        CrashLog.install(this);
        prefs = new Prefs(this);
        applyTheme(prefs.theme());
        super.onCreate(savedInstanceState);
        setContentView(buildRoot());
        requestPermissionsIfNeeded();
        // 之前开过近场感应但服务被系统清掉时，打开 App 自动拉起来
        if (prefs.proximityOn() && hasProxPerms()) startProximity();
        select(0);
    }

    private void applyTheme(String mode) {
        if ("light".equals(mode)) AppCompatDelegate.setDefaultNightMode(AppCompatDelegate.MODE_NIGHT_NO);
        else if ("dark".equals(mode)) AppCompatDelegate.setDefaultNightMode(AppCompatDelegate.MODE_NIGHT_YES);
        else AppCompatDelegate.setDefaultNightMode(AppCompatDelegate.MODE_NIGHT_FOLLOW_SYSTEM);
    }

    private int dp(int v) { return (int) (getResources().getDisplayMetrics().density * v + 0.5f); }

    // ---------------------------------------------------------------- 根布局
    private View buildRoot() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(C_BG);

        container = new FrameLayout(this);
        root.addView(container, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setBackgroundColor(0xFFFFFFFF);
        bar.setPadding(0, dp(6), 0, dp(8));
        String[] icons = {"🚗", "📊", "🗺️", "📶", "⚙️"};
        String[] labels = {"控制", "车况", "轨迹", "设备", "设置"};
        for (int i = 0; i < 5; i++) {
            final int idx = i;
            TextView tv = new TextView(this);
            tv.setText(icons[i] + "\n" + labels[i]);
            tv.setGravity(Gravity.CENTER);
            tv.setTextSize(12);
            tv.setLineSpacing(dp(2), 1f);
            tv.setTextColor(C_MUTED);
            tv.setOnClickListener(v -> select(idx));
            bar.addView(tv, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
            tabViews[i] = tv;
        }
        root.addView(bar, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        return root;
    }

    private void select(int idx) {
        currentTab = idx;
        container.removeAllViews();
        if (panels[idx] == null) panels[idx] = buildPanel(idx);
        container.addView(panels[idx], new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        for (int i = 0; i < 5; i++) tabViews[i].setTextColor(i == idx ? C_PRIMARY : C_MUTED);
        if (idx == 0) refreshControl();
        if (idx == 1) refreshWeb();
        if (idx == 2) refreshTrackWeb();
        if (idx == 3) refreshBound();
    }

    private View buildPanel(int idx) {
        switch (idx) {
            case 0: return buildControl();
            case 1: return buildStatus();
            case 2: return buildTrack();
            case 3: return buildDevice();
            default: return buildSettings();
        }
    }

    // ---------------------------------------------------------------- 通用控件
    private TextView title(String text) {
        TextView tv = new TextView(this);
        tv.setText(text);
        tv.setTextSize(24);
        tv.setTypeface(Typeface.DEFAULT_BOLD);
        tv.setTextColor(C_TEXT);
        tv.setPadding(dp(4), dp(14), dp(4), dp(10));
        return tv;
    }

    private TextView section(String text) {
        TextView tv = new TextView(this);
        tv.setText(text);
        tv.setTextSize(13);
        tv.setTextColor(C_PRIMARY);
        tv.setTypeface(Typeface.DEFAULT_BOLD);
        tv.setPadding(dp(4), dp(14), dp(4), dp(6));
        return tv;
    }

    private TextView hint(String text) {
        TextView tv = new TextView(this);
        tv.setText(text);
        tv.setTextSize(12);
        tv.setTextColor(C_MUTED);
        tv.setPadding(dp(4), dp(4), dp(4), dp(4));
        return tv;
    }

    private LinearLayout card(int bg, int radius) {
        LinearLayout ll = new LinearLayout(this);
        ll.setOrientation(LinearLayout.VERTICAL);
        GradientDrawable g = new GradientDrawable();
        g.setColor(bg);
        g.setCornerRadius(dp(radius));
        ll.setBackground(g);
        ll.setPadding(dp(16), dp(14), dp(16), dp(14));
        return ll;
    }

    private MaterialButton button(String label, boolean primary, View.OnClickListener l) {
        MaterialButton b = new MaterialButton(this, null, com.google.android.material.R.attr.materialButtonOutlinedStyle);
        b.setText(label);
        b.setAllCaps(false);
        b.setTextSize(14);
        b.setCornerRadius(dp(14));
        b.setStrokeWidth(dp(1));
        b.setStrokeColor(ColorStateList.valueOf(0xFFE6E1F5));
        b.setBackgroundTintList(ColorStateList.valueOf(0xFFFFFFFF));
        b.setTextColor(C_TEXT);
        b.setInsetTop(0);
        b.setInsetBottom(0);
        if (primary) {
            b.setBackgroundTintList(ColorStateList.valueOf(C_PRIMARY));
            b.setTextColor(Color.WHITE);
            b.setStrokeWidth(0);
        }
        b.setPadding(dp(6), dp(10), dp(6), dp(10));
        b.setOnClickListener(l);
        b.setMinHeight(dp(48));
        return b;
    }

    private LinearLayout row2(View a, View b) {
        LinearLayout r = new LinearLayout(this);
        r.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        lp.setMargins(dp(3), dp(3), dp(3), dp(3));
        r.addView(a, lp);
        LinearLayout.LayoutParams lp2 = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        lp2.setMargins(dp(3), dp(3), dp(3), dp(3));
        r.addView(b, lp2);
        return r;
    }

    private LinearLayout row2(String l1, String id1, String l2, String id2) {
        return row2(button(l1, false, v -> runCmd(id1, l1)), button(l2, false, v -> runCmd(id2, l2)));
    }

    private ScrollView scroll(LinearLayout content) {
        ScrollView sv = new ScrollView(this);
        sv.setFillViewport(true);
        sv.addView(content);
        return sv;
    }

    // ---------------------------------------------------------------- 控制页
    private View buildControl() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(14), 0, dp(14), dp(24));
        root.addView(title("车控中心"));

        LinearLayout hero = card(C_PRIMARY, 18);
        ctrlSignal = new TextView(this);
        ctrlSignal.setText("尚未获取车况，点下方按钮或刷新");
        ctrlSignal.setTextColor(Color.WHITE);
        ctrlSignal.setTextSize(13);
        hero.addView(ctrlSignal);

        LinearLayout grid = new LinearLayout(this);
        grid.setOrientation(LinearLayout.HORIZONTAL);
        grid.setPadding(0, dp(8), 0, 0);
        ctrlElec = stat("--", "剩余电量 %");
        ctrlRange = stat("--", "续航 km");
        grid.addView(ctrlElec, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        grid.addView(ctrlRange, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        hero.addView(grid);

        LinearLayout sub = new LinearLayout(this);
        sub.setOrientation(LinearLayout.HORIZONTAL);
        ctrlLock = stat("--", "车门");
        ctrlTrunk = stat("--", "后备箱");
        sub.addView(ctrlLock, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        sub.addView(ctrlTrunk, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        hero.addView(sub);
        root.addView(hero);

        root.addView(row2(button("🔄 刷新车况", true, v -> refreshControl()), button("⚡ 一键关窗", false, v -> runCmd("gbcc", "一键关窗"))));

        root.addView(section("基础控制 - 长按任意功能可以创建桌面快捷（后续版本）"));
        root.addView(row2("🚗 车辆解锁", "jscm", "🔋 解锁上电", "jssd"));
        root.addView(row2("🧠 智能解锁", "znpd", "⚡ 智能上电", "znpds"));
        root.addView(row2("🔒 车辆锁车", "sdcm", "💡 闪灯提醒", "sdmd"));
        root.addView(row2("🪟 车窗透气", "cctq", "🧹 一键关窗", "gbcc"));
        root.addView(row2("📦 打开后备箱", "hbxk", "📦 关闭后备箱", "hbxg"));
        root.addView(row2("✨ 仅双闪", "clsd", "📣 闪灯鸣笛", "sdmd"));

        root.addView(section("温控调节 - 主驾（需要车辆支持）"));
        root.addView(row2("🌀 主驾通风", "ztfk", "⭕ 关闭通风", "ztfg"));
        root.addView(row2("🔥 主驾加热", "zjrk", "❄ 关闭加热", "zjrg"));

        root.addView(section("温控调节 - 副驾（需要车辆支持）"));
        root.addView(row2("🌀 副驾通风", "ftfk", "⭕ 关闭通风", "ftfg"));
        root.addView(row2("🔥 副驾加热", "fjrk", "❄ 关闭加热", "fjrg"));

        root.addView(section("空调 / 预约充电"));
        root.addView(row2("❄ 开空调(25℃)", "ktdk9", "🛑 熄火", "ktgb"));
        root.addView(row2("🔌 预约充电", "yycd", "🔌 取消预约", "yygb"));
        return scroll(root);
    }

    private TextView stat(String value, String label) {
        TextView tv = new TextView(this);
        tv.setText(value + "\n" + label);
        tv.setTextColor(Color.WHITE);
        tv.setTextSize(12);
        tv.setGravity(Gravity.CENTER);
        tv.setPadding(0, dp(6), 0, dp(2));
        return tv;
    }

    private void setStat(TextView tv, String value, String label) {
        tv.setText(value + "\n" + label);
    }

    private void refreshControl() {
        if (prefs.host().isEmpty()) {
            if (ctrlSignal != null) ctrlSignal.setText("请先在「设置」里填写 API 地址和控车密码");
            return;
        }
        exec.execute(() -> {
            try {
                Api.Resp r = Api.cmd(prefs, "ssck");
                JSONObject j = r.json();
                if (j == null || j.optInt("code", -1) != 200) {
                    String m = r.msg();
                    ui.post(() -> { if (ctrlSignal != null) ctrlSignal.setText("获取车况失败：" + m); });
                    return;
                }
                JSONObject d = j.optJSONObject("data");
                if (d == null) return;
                final String elec = d.optString("elecPercent", "--");
                final String range = d.optString("evEndurance", d.optString("enduranceMileage", "--"));
                final int lock = d.optInt("leftFrontDoorLock", -1);
                final String lockTxt = (lock == 0) ? "已解锁" : (lock == 1 || lock == 2) ? "已上锁" : "未知";
                final String trunkTxt = d.optInt("trunkLid", 0) == 0 ? "关闭" : "打开";
                final int rssi = getIntent().getIntExtra("rssi", 0);
                ui.post(() -> {
                    if (ctrlSignal != null) ctrlSignal.setText("车辆在线 · 解锁阈值 " + prefs.unlockTh() + " / 锁定阈值 " + prefs.lockTh());
                    if (ctrlElec != null) setStat(ctrlElec, elec, "剩余电量 %");
                    if (ctrlRange != null) setStat(ctrlRange, range, "续航 km");
                    if (ctrlLock != null) setStat(ctrlLock, lockTxt, "车门");
                    if (ctrlTrunk != null) setStat(ctrlTrunk, trunkTxt, "后备箱");
                });
            } catch (Exception e) {
                ui.post(() -> { if (ctrlSignal != null) ctrlSignal.setText("网络错误：" + e.getMessage()); });
            }
        });
    }

    private void runCmd(String id, String label) {
        if (prefs.host().isEmpty()) { toast("请先在「设置」里配置 API 地址和控车密码"); return; }
        toast("下发中：" + label);
        exec.execute(() -> {
            try {
                Api.Resp r = Api.cmd(prefs, id);
                ui.post(() -> toast(label + "：" + (r.ok() ? "成功" : "失败 " + r.msg())));
            } catch (Exception e) {
                ui.post(() -> toast(label + "：网络失败 " + e.getMessage()));
            }
        });
    }

    private void toast(String s) {
        Toast.makeText(this, s, Toast.LENGTH_SHORT).show();
    }

    // ---------------------------------------------------------------- 车况页
    private View buildStatus() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(14), 0, dp(14), 0);
        LinearLayout head = new LinearLayout(this);
        head.setOrientation(LinearLayout.HORIZONTAL);
        head.setGravity(Gravity.CENTER_VERTICAL);
        TextView t = title("车况");
        head.addView(t, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        head.addView(button("🔄 刷新", true, v -> refreshWeb()));
        root.addView(head);

        webView = new WebView(this);
        WebSettings ws = webView.getSettings();
        ws.setJavaScriptEnabled(false);
        ws.setDomStorageEnabled(false);
        ws.setCacheMode(WebSettings.LOAD_NO_CACHE);
        webView.setWebViewClient(new WebViewClient());
        webView.setBackgroundColor(C_BG);
        root.addView(webView, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        return root;
    }

    private void refreshWeb() {
        if (webView == null) return;
        if (prefs.host().isEmpty()) {
            webView.loadDataWithBaseURL(null, "<h3 style='padding:24px;font-family:sans-serif'>请先在「设置」里配置 API 地址和控车密码</h3>", "text/html", "utf-8", null);
            return;
        }
        try {
            webView.loadUrl(Api.signedUrl(prefs, "ssck1"));
        } catch (Exception e) {
            toast("生成签名失败：" + e.getMessage());
        }
    }

    // ---------------------------------------------------------------- 轨迹页
    private View buildTrack() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(14), 0, dp(14), 0);
        LinearLayout head = new LinearLayout(this);
        head.setOrientation(LinearLayout.HORIZONTAL);
        head.setGravity(Gravity.CENTER_VERTICAL);
        TextView t = title("位置");
        head.addView(t, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        head.addView(button("🔄 刷新定位", true, v -> refreshTrackWeb()));
        root.addView(head);

        trackWebView = new WebView(this);
        WebSettings ws = trackWebView.getSettings();
        ws.setJavaScriptEnabled(false);
        ws.setDomStorageEnabled(false);
        ws.setCacheMode(WebSettings.LOAD_NO_CACHE);
        trackWebView.setWebViewClient(new WebViewClient());
        trackWebView.setBackgroundColor(C_BG);
        root.addView(trackWebView, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        return root;
    }

    private void refreshTrackWeb() {
        if (trackWebView == null) return;
        if (prefs.host().isEmpty()) {
            trackWebView.loadDataWithBaseURL(null, "<h3 style='padding:24px;font-family:sans-serif'>请先在「设置」里配置 API 地址和令牌</h3>", "text/html", "utf-8", null);
            return;
        }
        try {
            trackWebView.loadUrl(Api.signedUrl(prefs, "gps1"));
        } catch (Exception e) {
            toast("生成签名失败：" + e.getMessage());
        }
    }

    // ---------------------------------------------------------------- 设备页
    private View buildDevice() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(14), 0, dp(14), dp(24));
        root.addView(title("连接管理"));
        root.addView(hint("当前绑定的自动控车车辆（比亚迪车蓝牙一般是 BYD BLE3）"));

        LinearLayout c = card(0xFFE9E4FF, 18);
        boundName = new TextView(this);
        boundName.setTextColor(C_TEXT);
        boundName.setTextSize(17);
        boundName.setTypeface(Typeface.DEFAULT_BOLD);
        boundMac = new TextView(this);
        boundMac.setTextColor(C_MUTED);
        boundMac.setTextSize(12);
        c.addView(boundName);
        c.addView(boundMac);
        root.addView(c);

        root.addView(section("扫描附近设备"));
        root.addView(button("📡 开始扫描（12 秒）", true, v -> startScan()));
        scanList = new LinearLayout(this);
        scanList.setOrientation(LinearLayout.VERTICAL);
        root.addView(scanList);
        root.addView(hint("点列表里的设备即可绑定为自动控车车辆；结果按信号从强到弱排序。若搜不到车辆，请确认车辆蓝牙已唤醒、手机已授予「附近设备」权限。"));

        root.addView(section("已配对的蓝牙设备"));
        LinearLayout bonded = new LinearLayout(this);
        bonded.setOrientation(LinearLayout.VERTICAL);
        try {
            BluetoothAdapter adapter = BluetoothAdapter.getDefaultAdapter();
            if (adapter != null && adapter.isEnabled()) {
                for (BluetoothDevice d : adapter.getBondedDevices()) {
                    String nm = d.getName() == null ? "未知设备" : d.getName();
                    bonded.addView(deviceRow(nm, d.getAddress(), null));
                }
            }
        } catch (SecurityException ignored) { }
        root.addView(bonded);
        refreshBound();
        return scroll(root);
    }

    private View deviceRow(String name, String mac, Integer rssi) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setPadding(dp(14), dp(12), dp(14), dp(12));
        GradientDrawable g = new GradientDrawable();
        g.setColor(0xFFFFFFFF);
        g.setCornerRadius(dp(14));
        row.setBackground(g);
        LinearLayout.LayoutParams rowLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        rowLp.setMargins(0, dp(4), 0, dp(4));
        row.setLayoutParams(rowLp);

        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        TextView t1 = new TextView(this);
        t1.setText(name);
        t1.setTextSize(15);
        t1.setTextColor(C_TEXT);
        TextView t2 = new TextView(this);
        t2.setText(mac);
        t2.setTextSize(12);
        t2.setTextColor(C_MUTED);
        col.addView(t1);
        col.addView(t2);
        row.addView(col, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        if (rssi != null) {
            TextView t3 = new TextView(this);
            t3.setText(rssi + "dB");
            t3.setTextSize(12);
            t3.setTextColor(C_MUTED);
            row.addView(t3);
        }
        row.setOnClickListener(v -> {
            prefs.setDevice(mac, name);
            refreshBound();
            toast("已绑定：" + name + " (" + mac + ")");
        });
        return row;
    }

    private void refreshBound() {
        if (boundName == null) return;
        String mac = prefs.deviceMac();
        if (mac.isEmpty()) {
            boundName.setText("尚未绑定车辆蓝牙");
            boundMac.setText("请在下方扫描并点选 BYD BLE3 设备");
        } else {
            String nm = prefs.deviceName();
            boundName.setText(nm == null || nm.isEmpty() ? "已绑定设备" : nm);
            boundMac.setText(mac);
        }
    }

    private void startScan() {
        if (!hasBlePerms()) { requestPermissionsIfNeeded(); return; }
        BluetoothAdapter adapter = BluetoothAdapter.getDefaultAdapter();
        if (adapter == null || !adapter.isEnabled()) { toast("请先打开手机蓝牙"); return; }
        if (scanning) return;
        try { bleScanner = adapter.getBluetoothLeScanner(); } catch (SecurityException e) { toast("缺少蓝牙权限"); return; }
        if (bleScanner == null) { toast("蓝牙扫描不可用"); return; }
        found.clear();
        scanList.removeAllViews();
        scanning = true;
        ScanSettings settings = new ScanSettings.Builder().setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY).build();
        ScanCallback cb = new ScanCallback() {
            @Override
            public void onScanResult(int callbackType, ScanResult result) {
                BluetoothDevice d = result.getDevice();
                String mac = d.getAddress();
                String nm;
                try { nm = d.getName(); } catch (SecurityException e) { nm = null; }
                if (nm == null || nm.isEmpty()) nm = "未知设备";
                found.put(mac, new DeviceItem(mac, nm, result.getRssi()));
            }
        };
        try {
            bleScanner.startScan(null, settings, cb);
        } catch (SecurityException e) { toast("缺少蓝牙扫描权限"); scanning = false; return; }
        toast("正在扫描…");
        ui.postDelayed(() -> {
            try { if (bleScanner != null) bleScanner.stopScan(cb); } catch (Exception ignored) { }
            scanning = false;
            renderScanList();
        }, 12000);
        ui.postDelayed(new Runnable() {
            @Override public void run() {
                if (!scanning) return;
                renderScanList();
                ui.postDelayed(this, 1000);
            }
        }, 800);
    }

    private void renderScanList() {
        if (scanList == null) return;
        scanList.removeAllViews();
        if (found.isEmpty()) {
            scanList.addView(hint("暂未发现设备…"));
            return;
        }
        // 按信号从强到弱排序：站到车旁时，最强的那台通常就是自己的车
        java.util.List<DeviceItem> list = new java.util.ArrayList<>(found.values());
        java.util.Collections.sort(list, (a, b) -> Integer.compare(b.rssi, a.rssi));
        String boundMac = prefs.deviceMac();
        for (int i = 0; i < list.size(); i++) {
            DeviceItem it = list.get(i);
            String nm = it.name;
            if (it.mac.equalsIgnoreCase(boundMac)) nm = "✓ " + nm;
            else if (i == 0 && it.rssi >= -65) nm = "⭐ " + nm;
            scanList.addView(deviceRow(nm, it.mac, it.rssi));
        }
        scanList.addView(hint("已按信号从强到弱排序。站在自己车旁，最强的 BYD BLE3（约 -50 ~ -60 dBm）通常就是你的车；点一下即可绑定。"));
    }

    private boolean hasProxPerms() {
        if (!hasBlePerms()) return false;
        if (Build.VERSION.SDK_INT >= 33
                && ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) return false;
        return true;
    }

    private boolean hasBlePerms() {
        if (Build.VERSION.SDK_INT >= 31) {
            return ContextCompat.checkSelfPermission(this, Manifest.permission.BLUETOOTH_SCAN) == PackageManager.PERMISSION_GRANTED
                    && ContextCompat.checkSelfPermission(this, Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED;
        }
        return ContextCompat.checkSelfPermission(this, Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED;
    }

    private void requestPermissionsIfNeeded() {
        java.util.List<String> need = new java.util.ArrayList<>();
        if (Build.VERSION.SDK_INT >= 31) {
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.BLUETOOTH_SCAN) != PackageManager.PERMISSION_GRANTED) need.add(Manifest.permission.BLUETOOTH_SCAN);
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.BLUETOOTH_CONNECT) != PackageManager.PERMISSION_GRANTED) need.add(Manifest.permission.BLUETOOTH_CONNECT);
        }
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED) need.add(Manifest.permission.ACCESS_FINE_LOCATION);
        if (Build.VERSION.SDK_INT >= 33 && ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) need.add(Manifest.permission.POST_NOTIFICATIONS);
        if (!need.isEmpty()) ActivityCompat.requestPermissions(this, need.toArray(new String[0]), REQ_PERM);
    }

    private void requestPermissionsWithFeedback() {
        if (hasProxPerms()) {
            toast("权限已全部授予（附近设备 / 定位 / 通知）");
            return;
        }
        requestPermissionsIfNeeded();
        toast("请在弹出的系统窗口里授予权限");
    }

    /** 申请电池优化白名单；已被系统限制后台时引导到应用详情页（自启动 / 耗电管理）。 */
    private void requestBackgroundRun() {
        try {
            PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
            boolean ignoring = pm != null && pm.isIgnoringBatteryOptimizations(getPackageName());
            if (ignoring) {
                toast("已在电池优化白名单；如仍被清理，请在应用信息里允许自启动/后台运行");
                openAppDetails();
                return;
            }
            try {
                Intent i = new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS);
                i.setData(Uri.parse("package:" + getPackageName()));
                startActivity(i);
                toast("请在系统弹窗中选择「允许」");
            } catch (Throwable t) {
                try {
                    startActivity(new Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS));
                    toast("请在列表中找到「BYD远程」并设为不限制");
                } catch (Throwable t2) {
                    openAppDetails();
                }
            }
        } catch (Throwable t) {
            CrashLog.log(this, "ui", "requestBackgroundRun fail: " + android.util.Log.getStackTraceString(t));
            toast("打开设置失败：" + t);
        }
    }

    private void openAppDetails() {
        try {
            Intent i = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS);
            i.setData(Uri.parse("package:" + getPackageName()));
            startActivity(i);
        } catch (Throwable t) {
            toast("无法打开应用信息：" + t);
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, @NonNull String[] permissions, @NonNull int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == REQ_PERM && pendingProx) {
            pendingProx = false;
            if (hasProxPerms()) {
                startProximity();
                toast("近场感应已开启");
            } else {
                prefs.setProximityOn(false);
                toast("缺少蓝牙/通知权限，近场感应未开启");
                panels[4] = null;
                if (currentTab == 4) select(4);
            }
        }
    }

    // ---------------------------------------------------------------- 设置页
    private View buildSettings() {
        pendingScheme = prefs.scheme();
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(14), 0, dp(14), dp(24));
        root.addView(title("个性化与自动化"));

        // 后台运行
        LinearLayout c0 = card(0xFFFFFFFF, 18);
        TextView t0 = new TextView(this);
        t0.setText("开启后台运行/自启动");
        t0.setTextSize(16);
        t0.setTypeface(Typeface.DEFAULT_BOLD);
        t0.setTextColor(C_TEXT);
        c0.addView(t0);
        c0.addView(hint("防止系统清理应用：授予「附近设备/定位/通知」权限，并把本应用加入电池优化白名单、允许自启动/后台高耗电。"));
        c0.addView(row2(
                button("⚙ 申请权限", true, v -> requestPermissionsWithFeedback()),
                button("🔋 后台运行设置", false, v -> requestBackgroundRun())));
        root.addView(c0);

        // 显示模式
        root.addView(section("显示模式"));
        btnThemeSystem = button("跟随系统", false, v -> pickTheme("system"));
        btnThemeLight = button("浅色模式", false, v -> pickTheme("light"));
        btnThemeDark = button("深色模式", false, v -> pickTheme("dark"));
        root.addView(row2(row2(btnThemeSystem, btnThemeLight), btnThemeDark));
        highlightTheme();

        // 近场感应
        root.addView(section("近场感应"));
        LinearLayout c1 = card(0xFFFFFFFF, 18);
        SwitchCompat swProx = new SwitchCompat(this);
        swProx.setText("近场感应开关");
        swProx.setTextSize(15);
        swProx.setTextColor(C_TEXT);
        swProx.setChecked(prefs.proximityOn());
        swProx.setOnCheckedChangeListener((btn, checked) -> {
            try {
                prefs.setProximityOn(checked);
                if (checked) {
                    if (!hasProxPerms()) {
                        pendingProx = true;
                        requestPermissionsIfNeeded();
                        toast("请先授予蓝牙/通知权限");
                    } else {
                        startProximity();
                        toast("近场感应已开启");
                    }
                } else {
                    stopService(new Intent(this, ProximityService.class));
                    toast("近场感应已关闭");
                }
            } catch (Throwable t) {
                CrashLog.log(this, "ui", "switch fail: " + android.util.Log.getStackTraceString(t));
                toast("开启失败：" + t);
            }
        });
        c1.addView(swProx);
        c1.addView(hint("后台常驻前台服务：远处节能扫描，靠近时自动提速、过阈值后降回省电；识别到蓝牙后自动执行指令（需先绑定车辆蓝牙）。"));
        root.addView(c1);

        // 近场诊断日志
        LinearLayout cDiag = card(0xFFFFFFFF, 18);
        cDiag.addView(hint("近场诊断：查看 proximity.log 最近 20 行（信号、扫描档位、解锁/锁车结果），排查不解锁/不锁车时用。"));
        TextView tvDiag = new TextView(this);
        tvDiag.setTextColor(C_TEXT);
        tvDiag.setTextSize(11);
        tvDiag.setTypeface(Typeface.MONOSPACE);
        tvDiag.setVisibility(View.GONE);
        cDiag.addView(button("📋 查看近场日志", false, v -> {
            if (tvDiag.getVisibility() == View.GONE) {
                tvDiag.setText(CrashLog.tail(this, 20));
                tvDiag.setVisibility(View.VISIBLE);
            } else {
                tvDiag.setVisibility(View.GONE);
            }
        }));
        cDiag.addView(tvDiag);
        root.addView(cDiag);

        root.addView(section("操作冷却间隔"));
        LinearLayout c2 = card(0xFFFFFFFF, 18);
        lblCooldown = new TextView(this);
        lblCooldown.setTextColor(C_TEXT);
        lblCooldown.setTextSize(14);
        SeekBar sbCool = new SeekBar(this);
        sbCool.setMax(115);
        sbCool.setProgress(Math.max(0, Math.min(115, prefs.cooldown() - 5)));
        lblCooldown.setText("操作冷却间隔：" + prefs.cooldown() + " 秒（相同操作在该时间内只执行一次）");
        sbCool.setOnSeekBarChangeListener(new SimpleSeek() {
            @Override public void onProgressChanged(SeekBar s, int p, boolean fromUser) {
                int v = p + 5;
                prefs.setCooldown(v);
                lblCooldown.setText("操作冷却间隔：" + v + " 秒（相同操作在该时间内只执行一次）");
            }
        });
        c2.addView(lblCooldown);
        c2.addView(sbCool);
        root.addView(c2);

        LinearLayout c3 = card(0xFFFFFFFF, 18);
        SwitchCompat swPower = new SwitchCompat(this);
        swPower.setText("自动解锁指令：解锁并上电");
        swPower.setTextSize(15);
        swPower.setTextColor(C_TEXT);
        swPower.setChecked(prefs.unlockWithPower());
        swPower.setOnCheckedChangeListener((b, c) -> prefs.setUnlockWithPower(c));
        c3.addView(swPower);
        c3.addView(hint("关闭时：仅解锁车门（jscm）；开启时：解锁上电（jssd）。"));
        root.addView(c3);

        root.addView(section("蓝牙信号阈值"));
        LinearLayout c4 = card(0xFFFFFFFF, 18);
        lblUnlockTh = new TextView(this);
        lblUnlockTh.setTextColor(C_TEXT);
        lblUnlockTh.setTextSize(14);
        SeekBar sbUnlock = new SeekBar(this);
        sbUnlock.setMax(55);
        sbUnlock.setProgress(Math.max(0, Math.min(55, -40 - prefs.unlockTh())));
        lblUnlockTh.setText("靠近解锁阈值：" + prefs.unlockTh() + " dBm（信号强于该值时执行解锁）");
        sbUnlock.setOnSeekBarChangeListener(new SimpleSeek() {
            @Override public void onProgressChanged(SeekBar s, int p, boolean fromUser) {
                int v = -(40 + p);
                prefs.setUnlockTh(v);
                lblUnlockTh.setText("靠近解锁阈值：" + v + " dBm（信号强于该值时执行解锁）");
            }
        });
        c4.addView(lblUnlockTh);
        c4.addView(sbUnlock);
        lblLockTh = new TextView(this);
        lblLockTh.setTextColor(C_TEXT);
        lblLockTh.setTextSize(14);
        lblLockTh.setPadding(0, dp(10), 0, 0);
        SeekBar sbLock = new SeekBar(this);
        sbLock.setMax(55);
        sbLock.setProgress(Math.max(0, Math.min(55, -40 - prefs.lockTh())));
        lblLockTh.setText("远离锁定阈值：" + prefs.lockTh() + " dBm（信号弱于该值时执行锁车）");
        sbLock.setOnSeekBarChangeListener(new SimpleSeek() {
            @Override public void onProgressChanged(SeekBar s, int p, boolean fromUser) {
                int v = -(40 + p);
                prefs.setLockTh(v);
                lblLockTh.setText("远离锁定阈值：" + v + " dBm（信号弱于该值时执行锁车）");
            }
        });
        c4.addView(lblLockTh);
        c4.addView(sbLock);
        root.addView(c4);

        // API 接口
        root.addView(section("API 接口（远控需公网或内网穿透，需配合服务端使用）"));
        btnHttp = button("✓ http://", false, v -> pickScheme("http"));
        btnHttps = button("https://", false, v -> pickScheme("https"));
        root.addView(row2(btnHttp, btnHttps));
        highlightScheme();

        etHost = new EditText(this);
        etHost.setHint("API 地址（Host:Port）");
        etHost.setText(prefs.host());
        etHost.setTextSize(15);
        etHost.setSingleLine(true);
        etHost.setBackgroundColor(0xFFFFFFFF);
        etHost.setPadding(dp(14), dp(12), dp(14), dp(12));
        etHost.setLayoutParams(new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        root.addView(etHost);

        etToken = new EditText(this);
        etToken.setHint("API 令牌（Token，部署时由服务器生成）");
        etToken.setText(prefs.token());
        etToken.setTextSize(15);
        etToken.setSingleLine(true);
        etToken.setBackgroundColor(0xFFFFFFFF);
        etToken.setPadding(dp(14), dp(12), dp(14), dp(12));
        etToken.setLayoutParams(new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        root.addView(etToken);
        root.addView(hint("令牌由服务器部署时生成（或 token add 添加），每部手机一个；请向车主/管理员索取后填入。"));

        root.addView(button("保存当前配置", true, v -> saveSettings()));
        root.addView(button("测试连接", false, v -> testConnection()));
        return scroll(root);
    }

    private void pickTheme(String mode) {
        prefs.setTheme(mode);
        highlightTheme();
        applyTheme(mode);
        recreate();
    }

    private void highlightTheme() {
        String m = prefs.theme();
        styleToggle(btnThemeSystem, "system".equals(m));
        styleToggle(btnThemeLight, "light".equals(m));
        styleToggle(btnThemeDark, "dark".equals(m));
    }

    private void pickScheme(String s) {
        pendingScheme = s;
        highlightScheme();
    }

    private void highlightScheme() {
        styleToggle(btnHttp, "http".equals(pendingScheme));
        styleToggle(btnHttps, "https".equals(pendingScheme));
    }

    private void styleToggle(MaterialButton b, boolean on) {
        if (b == null) return;
        b.setBackgroundTintList(ColorStateList.valueOf(on ? 0xFFE9E4FF : 0xFFFFFFFF));
        b.setTextColor(on ? C_PRIMARY : C_TEXT);
        b.setStrokeColor(ColorStateList.valueOf(on ? C_PRIMARY : 0xFFE6E1F5));
    }

    private void saveSettings() {
        prefs.setApi(pendingScheme, etHost.getText().toString().trim(), "");
        prefs.setToken(etToken == null ? "" : etToken.getText().toString());
        toast("配置已保存");
    }

    private void testConnection() {
        String host = etHost.getText().toString().trim();
        if (host.isEmpty()) { toast("请填写 API 地址"); return; }
        if (etToken.getText().toString().trim().isEmpty()) { toast("请填写 API 令牌"); return; }
        saveSettings();
        exec.execute(() -> {
            try {
                Api.Resp r = Api.get(Api.signedUrl(prefs, "check"), 8000);
                JSONObject j = r.json();
                if (r.ok() && j != null) {
                    ui.post(() -> toast("连接成功，令牌有效（" + j.optString("token", "?") + "）"));
                } else {
                    ui.post(() -> toast("连接失败：" + r.msg()));
                }
            } catch (Exception e) {
                ui.post(() -> toast("连接失败：" + e.getMessage()));
            }
        });
    }

    private void startProximity() {
        try {
            Intent i = new Intent(this, ProximityService.class);
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) startForegroundService(i);
            else startService(i);
        } catch (Exception e) {
            prefs.setProximityOn(false);
            toast("启动后台服务失败：" + e.getMessage());
        }
    }

    private abstract static class SimpleSeek implements SeekBar.OnSeekBarChangeListener {
        @Override public void onStartTrackingTouch(SeekBar seekBar) { }
        @Override public void onStopTrackingTouch(SeekBar seekBar) { }
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        exec.shutdownNow();
    }
}
