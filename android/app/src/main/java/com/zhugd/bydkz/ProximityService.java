package com.zhugd.bydkz;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.BluetoothGatt;
import android.bluetooth.BluetoothGattCallback;
import android.bluetooth.BluetoothManager;
import android.bluetooth.BluetoothProfile;
import android.bluetooth.le.BluetoothLeScanner;
import android.bluetooth.le.ScanCallback;
import android.bluetooth.le.ScanFilter;
import android.bluetooth.le.ScanResult;
import android.bluetooth.le.ScanSettings;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.util.Log;

import androidx.core.app.NotificationCompat;

import org.json.JSONObject;

import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

/**
 * 蓝牙近场感应前台服务：持续扫描已绑定的车辆蓝牙，按 RSSI 判断“靠近解锁 / 远离锁车”。
 *
 * 省电策略（自适应占空比，参照 AOSP ScanManager 默认窗口）：
 *   - 远处/未知：SCAN_MODE_LOW_POWER（约 10% 占空比，熄屏约 5%），只在收到车辆广播时回调
 *   - 刚看到车辆（12 秒内）：SCAN_MODE_BALANCED（约 25%），更快更新 RSSI
 *   - 接近解锁阈值（unlockTh-8 以内）：短时 SCAN_MODE_LOW_LATENCY，过阈值后立刻降回 LOW_POWER
 *   - 解锁后（驻留）：LOW_POWER 守候离开；GATT 已断开且连续低于锁定阈值 4 秒，或 60 秒没扫到 → 尝试锁车
 *
 * 去抖：解锁需 3 秒内 ≥2 次采样达到阈值；锁车需持续弱信号或长时间无信号，避免边界反复解闭锁。
 * 防误锁（2027-01-02 车内误锁车修复）：
 *   - 自动锁车（m=A）前先检查：手机仍连着车机蓝牙音频（车在运行）→ 跳过；
 *     否则向服务端查询 inuse（车辆已上电/有速度/刚移动）→ 仍在使用则跳过，停稳熄火后才锁；
 *   - GATT 仍连着时不做自动锁车；手动指令（m=M，界面/通知栏按钮）不受这些限制。
 * 可靠性：蓝牙开关广播、扫描失败退避重试、每 10 分钟重启扫描（防个别系统静默停扫）、指令失败重试。
 */
public class ProximityService extends Service {
    private static final String TAG = "BydkzProximity";
    private static final String CH = "bydkz_prox";
    private static final int NOTI_ID = 1001;
    private static final String ACT_UNLOCK = "com.zhugd.bydkz.ACTION_UNLOCK";
    private static final String ACT_LOCK = "com.zhugd.bydkz.ACTION_LOCK";

    /** 解锁去抖窗口：窗口内至少 2 次采样 >= 解锁阈值（熄屏时 ColorOS 会节流扫描，窗口放宽到 12 秒）。 */
    private static final long UNLOCK_CONFIRM_WINDOW_MS = 12000;
    /** 锁车确认：RSSI 连续 <= 锁定阈值 的持续时间。 */
    private static final long LOCK_CONFIRM_MS = 4000;
    /** 解锁后多久完全扫不到车辆就判定离开（GATT 仍连着时不判离开；2027-01-02 车内误锁车后由 20s 放宽到 60s）。 */
    private static final long LEAVE_TIMEOUT_MS = 60000;
    /** 自动锁车前被“车辆仍在使用”拦下后的重试间隔。 */
    private static final long SKIP_RETRY_MS = 15000;
    /** 看到车辆信号后保持较高扫描频率的时长。 */
    private static final long APPROACH_HOLD_MS = 12000;
    /** 接近阈值时提前进入高频扫描的余量（dBm）。 */
    private static final int NEAR_BOOST_MARGIN = 8;
    /** 每 10 分钟重启一次扫描，防止个别 ROM 在后台静默停扫。 */
    private static final long KEEPALIVE_RESTART_MS = 10 * 60 * 1000L;
    /** 控车指令失败后的重试间隔。 */
    private static final long RETRY_DELAY_MS = 12000;

    private Prefs prefs;
    private BluetoothLeScanner scanner;
    private ScanCallback callback;
    private boolean scanning = false;
    private int currentMode = -1;
    private long scanStartedAt = 0L;
    private long lastStartAttemptAt = 0L;
    private final ExecutorService exec = Executors.newSingleThreadExecutor();
    private PowerManager.WakeLock wakeLock;

    private volatile int lastRssi = -127;
    private volatile long lastSeenAt = 0L;
    private volatile long lastOpAt = 0L;
    private volatile int state = 0; // 0 未知 1 已靠近(解锁) 2 已远离(锁定)
    private volatile boolean unlockInFlight = false;
    private volatile boolean lockInFlight = false;
    private volatile long nextUnlockTryAt = 0L;
    private volatile long nextLockTryAt = 0L;
    private volatile long weakSince = 0L;
    private volatile long lastTraceAt = 0L;
    private volatile long scanTotal = 0L;
    private volatile long scanMatched = 0L;
    private volatile long lastCountLogAt = 0L;
    private volatile long lastLoggedTotal = -1L;
    private volatile long lastLoggedMatched = -1L;
    // 实验特性：GATT autoConnect 作为“到达唤醒”（硬件白名单连接，不受熄屏扫描节流影响）
    private volatile BluetoothGatt gatt;
    private volatile long gattConnectedAt = 0L;
    private final ArrayDeque<long[]> samples = new ArrayDeque<>(); // [ts, rssi]

    private final Handler handler = new Handler(Looper.getMainLooper());
    private BroadcastReceiver btReceiver;

    private final Runnable tickRun = new Runnable() {
        @Override public void run() {
            try {
                tick();
            } catch (Throwable t) {
                CrashLog.log(ProximityService.this, "svc", "tick fail: " + Log.getStackTraceString(t));
            }
            handler.postDelayed(this, 2000);
        }
    };

    @Override
    public void onCreate() {
        super.onCreate();
        CrashLog.log(this, "svc", "onCreate");
        try {
            prefs = new Prefs(this);
            createChannel();
            startForeground(NOTI_ID, buildNotification("正在监听车辆蓝牙…"));
            CrashLog.log(this, "svc", "startForeground ok");
            PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
            if (pm != null) {
                try {
                    wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "bydkz:proximity");
                    wakeLock.setReferenceCounted(false);
                    wakeLock.acquire();
                } catch (Throwable wt) {
                    // 唤醒锁拿不到也不影响前台服务运行（之前这里抛异常会把整个服务带崩）
                    CrashLog.log(this, "svc", "wakelock fail: " + Log.getStackTraceString(wt));
                }
            }
            registerBtReceiver();
        } catch (Throwable t) {
            CrashLog.log(this, "svc", "onCreate fail: " + Log.getStackTraceString(t));
            Log.w(TAG, "onCreate failed", t);
            stopSelf();
        }
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        CrashLog.log(this, "svc", "onStartCommand prefs=" + (prefs != null));
        if (prefs == null) { stopSelf(); return START_NOT_STICKY; }
        handler.removeCallbacks(tickRun);
        handler.post(tickRun);
        // 通知栏快捷按钮：等不及熄屏节流时可以点“立即解锁/立即锁车”
        if (intent != null && intent.getAction() != null) {
            String act = intent.getAction();
            if (ACT_UNLOCK.equals(act) && !unlockInFlight) {
                startUnlock("快捷解锁", false);
            } else if (ACT_LOCK.equals(act) && !lockInFlight) {
                startLock("快捷锁车", false);
            }
        }
        try {
            startScan(true);
        } catch (Throwable t) {
            CrashLog.log(this, "svc", "startScan fail: " + Log.getStackTraceString(t));
            updateNotification("启动扫描失败，详见日志");
        }
        try {
            armGatt();
        } catch (Throwable t) {
            CrashLog.log(this, "gatt", "arm fail: " + Log.getStackTraceString(t));
        }
        return START_STICKY;
    }

    private void registerBtReceiver() {
        btReceiver = new BroadcastReceiver() {
            @Override public void onReceive(Context context, Intent intent) {
                int st = intent.getIntExtra(BluetoothAdapter.EXTRA_STATE, -1);
                if (st == BluetoothAdapter.STATE_ON) {
                    CrashLog.log(ProximityService.this, "svc", "bt on -> rescan");
                    handler.post(() -> { startScan(true); armGatt(); });
                } else if (st == BluetoothAdapter.STATE_OFF) {
                    closeGatt();
                    updateNotification("蓝牙已关闭，等待开启…");
                }
            }
        };
        IntentFilter f = new IntentFilter(BluetoothAdapter.ACTION_STATE_CHANGED);
        if (Build.VERSION.SDK_INT >= 33) registerReceiver(btReceiver, f, Context.RECEIVER_NOT_EXPORTED);
        else registerReceiver(btReceiver, f);
    }

    /** 根据当前距离/状态选择扫描模式：远处低功耗，临门短时高频。 */
    private int desiredScanMode(long now) {
        int unlockTh = prefs.unlockTh();
        boolean recent = lastSeenAt > 0 && now - lastSeenAt <= APPROACH_HOLD_MS;
        if (state == 1) return ScanSettings.SCAN_MODE_LOW_POWER; // 已解锁：低频守候离开
        if (recent && lastRssi >= unlockTh - NEAR_BOOST_MARGIN) return ScanSettings.SCAN_MODE_LOW_LATENCY;
        if (recent) return ScanSettings.SCAN_MODE_BALANCED;
        return ScanSettings.SCAN_MODE_LOW_POWER;
    }

    private static String modeName(int mode) {
        switch (mode) {
            case ScanSettings.SCAN_MODE_LOW_LATENCY: return "高频";
            case ScanSettings.SCAN_MODE_BALANCED: return "中频";
            default: return "节能";
        }
    }

    private void startScan(boolean force) {
        if (prefs == null) return;
        String mac = prefs.deviceMac();
        if (mac == null || mac.isEmpty()) {
            stopScan();
            updateNotification("请先在设备页绑定车辆蓝牙");
            return;
        }
        BluetoothAdapter adapter = BluetoothAdapter.getDefaultAdapter();
        if (adapter == null || !adapter.isEnabled()) {
            stopScan();
            updateNotification("蓝牙未开启，等待重试…");
            return;
        }
        long now = System.currentTimeMillis();
        int mode = desiredScanMode(now);
        if (!force && scanning && mode == currentMode) return;
        lastStartAttemptAt = now;
        stopScan();
        try {
            scanner = adapter.getBluetoothLeScanner();
        } catch (SecurityException e) {
            updateNotification("缺少蓝牙权限");
            return;
        }
        if (scanner == null) return;
        ScanSettings settings = new ScanSettings.Builder()
                .setScanMode(mode)
                .setCallbackType(ScanSettings.CALLBACK_TYPE_ALL_MATCHES)
                .setReportDelay(0)
                .build();
        // 注意：部分 ROM（如 ColorOS）对 DeviceAddress 硬件过滤会一直不回调（实测 0 结果），
        // 这里改为空过滤扫描 + 回调里按 MAC 软件过滤；省电仍靠自适应占空比。
        List<ScanFilter> filters = Collections.emptyList();
        callback = new ScanCallback() {
            @Override
            public void onScanResult(int callbackType, ScanResult result) {
                handleResult(result);
            }
            @Override
            public void onScanFailed(int errorCode) {
                CrashLog.log(ProximityService.this, "svc", "onScanFailed " + errorCode);
                scanning = false;
                updateNotification("蓝牙扫描失败（错误码 " + errorCode + "），5 秒后重试");
                handler.postDelayed(() -> startScan(true), 5000);
            }
        };
        try {
            scanner.startScan(filters, settings, callback);
            scanning = true;
            currentMode = mode;
            scanStartedAt = now;
            scanTotal = 0;
            scanMatched = 0;
            Log.i(TAG, "BLE scan started mode=" + modeName(mode) + " filter=" + mac);
            CrashLog.log(this, "svc", "scan start mode=" + modeName(mode));
        } catch (SecurityException e) {
            scanning = false;
            updateNotification("缺少蓝牙扫描权限");
        } catch (Throwable t) {
            scanning = false;
            CrashLog.log(this, "svc", "startScan fail: " + Log.getStackTraceString(t));
            handler.postDelayed(() -> startScan(true), 5000);
        }
    }

    private void stopScan() {
        if (scanner != null && callback != null) {
            try { scanner.stopScan(callback); } catch (Exception ignored) { }
        }
        scanner = null;
        callback = null;
        scanning = false;
        currentMode = -1;
    }

    private void handleResult(ScanResult r) {
        try {
            scanTotal++;
            handleResultInner(r);
        } catch (Throwable t) {
            CrashLog.log(this, "svc", "handleResult fail: " + Log.getStackTraceString(t));
        }
    }

    private void handleResultInner(ScanResult r) {
        BluetoothDevice dev = r.getDevice();
        String mac = dev.getAddress();
        String bound = prefs.deviceMac();
        if (bound == null || bound.isEmpty() || !bound.equalsIgnoreCase(mac)) return;
        scanMatched++;
        processRssi(r.getRssi(), System.currentTimeMillis(), "scan");
    }

    /** 统一的 RSSI 处理：扫描回调与 GATT readRemoteRssi 共用。 */
    private void processRssi(int rssi, long now, String source) {
        lastRssi = rssi;
        lastSeenAt = now;

        synchronized (samples) {
            samples.addLast(new long[]{now, rssi});
            while (!samples.isEmpty() && now - samples.peekFirst()[0] > 10000) samples.pollFirst();
        }

        int unlockTh = prefs.unlockTh();
        int lockTh = prefs.lockTh();
        boolean cooldownOk = now - lastOpAt > prefs.cooldown() * 1000L;

        // 连续弱信号计时
        if (rssi <= lockTh) {
            if (weakSince == 0L) weakSince = now;
        } else {
            weakSince = 0L;
        }

        // 靠近解锁：窗口内至少 2 次采样达到阈值
        if (rssi >= unlockTh && state != 1 && cooldownOk
                && !unlockInFlight && now >= nextUnlockTryAt) {
            int hits = 0;
            synchronized (samples) {
                for (long[] s : samples) {
                    if (s[0] >= now - UNLOCK_CONFIRM_WINDOW_MS && s[1] >= unlockTh) hits++;
                }
            }
            if (hits >= 2) startUnlock(source.equals("gatt") ? "靠近解锁(gatt)" : "靠近解锁");
        }

        // 远离锁车：RSSI 持续低于锁定阈值（GATT 仍连着说明手机还在车旁，不自动锁）
        if (state == 1 && !lockInFlight && cooldownOk && now >= nextLockTryAt
                && gattConnectedAt == 0L
                && weakSince > 0 && now - weakSince >= LOCK_CONFIRM_MS) {
            startLock("远离锁车");
        }

        // 诊断轨迹：最多每 10 秒记一条
        if (now - lastTraceAt > 10000L) {
            lastTraceAt = now;
            CrashLog.log(this, "rssi", "src=" + source + " rssi=" + rssi + " state=" + state
                    + " weakMs=" + (weakSince > 0 ? now - weakSince : 0) + " mode=" + modeName(currentMode));
        }

        maybeAdjustScanMode(now);
        refreshNotification();
    }

    // ---------------- GATT autoConnect（实验） ----------------

    private final Runnable rssiPollRun = new Runnable() {
        @Override public void run() {
            try {
                BluetoothGatt g = gatt;
                if (g != null && gattConnectedAt > 0L) {
                    boolean ok = g.readRemoteRssi();
                    if (!ok) CrashLog.log(ProximityService.this, "gatt", "readRemoteRssi returned false");
                }
            } catch (Throwable t) {
                CrashLog.log(ProximityService.this, "gatt", "poll fail: " + t);
            }
            handler.postDelayed(this, 2000);
        }
    };

    private final BluetoothGattCallback gattCallback = new BluetoothGattCallback() {
        @Override public void onConnectionStateChange(BluetoothGatt g, int status, int newState) {
            CrashLog.log(ProximityService.this, "gatt", "state=" + newState + " status=" + status);
            if (newState == BluetoothProfile.STATE_CONNECTED) {
                gattConnectedAt = System.currentTimeMillis();
                handler.removeCallbacks(rssiPollRun);
                handler.post(rssiPollRun);
            } else if (newState == BluetoothProfile.STATE_DISCONNECTED) {
                handler.removeCallbacks(rssiPollRun);
                gattConnectedAt = 0L;
                try { g.close(); } catch (Throwable ignored) { }
                if (gatt == g) gatt = null;
                if (prefs != null && prefs.proximityOn()) {
                    handler.postDelayed(() -> { if (prefs != null && prefs.proximityOn()) armGatt(); }, 2000);
                }
            }
        }

        @Override public void onReadRemoteRssi(BluetoothGatt g, int rssi, int status) {
            if (status == BluetoothGatt.GATT_SUCCESS) {
                processRssi(rssi, System.currentTimeMillis(), "gatt");
            } else {
                CrashLog.log(ProximityService.this, "gatt", "readRssi status=" + status);
            }
        }
    };

    /** 用 autoConnect 挂起一个 GATT 连接请求：车端广播出现时由控制器自动连接（不受扫描节流）。 */
    private void armGatt() {
        if (prefs == null) return;
        String mac = prefs.deviceMac();
        if (mac == null || mac.isEmpty()) return;
        BluetoothAdapter adapter = BluetoothAdapter.getDefaultAdapter();
        if (adapter == null || !adapter.isEnabled()) return;
        if (gatt != null) return;
        try {
            BluetoothDevice dev = adapter.getRemoteDevice(mac);
            gatt = dev.connectGatt(this, true, gattCallback, BluetoothDevice.TRANSPORT_LE);
            CrashLog.log(this, "gatt", "autoConnect armed " + mac);
        } catch (Throwable t) {
            CrashLog.log(this, "gatt", "arm fail: " + Log.getStackTraceString(t));
            gatt = null;
        }
    }

    private void closeGatt() {
        handler.removeCallbacks(rssiPollRun);
        gattConnectedAt = 0L;
        BluetoothGatt g = gatt;
        gatt = null;
        if (g != null) {
            try { g.disconnect(); } catch (Throwable ignored) { }
            try { g.close(); } catch (Throwable ignored) { }
        }
    }

    private void startUnlock(String label) { startUnlock(label, true); }

    private void startUnlock(String label, boolean auto) {
        unlockInFlight = true;
        String cmd = prefs.unlockWithPower() ? "jssd" : "jscm";
        sendCommand(cmd, label, true, auto);
    }

    private void startLock(String label) { startLock(label, true); }

    private void startLock(String label, boolean auto) {
        lockInFlight = true;
        sendCommand("sdcm", label, false, auto);
    }

    private void sendCommand(String id, String label, boolean unlockAction, boolean auto) {
        exec.execute(() -> {
            boolean ok = false;
            boolean skipped = false;
            String msg = "";
            try {
                // 自动锁车前确认车辆确实已停用：车机蓝牙仍连接（车在运行）或服务端显示仍在使用 → 跳过
                if (auto && !unlockAction) {
                    String why = autoLockBlockedReason();
                    if (why != null) {
                        skipped = true;
                        msg = why;
                    }
                }
                if (!skipped) {
                    Api.Resp r = auto ? Api.cmdAuto(prefs, id) : Api.cmd(prefs, id);
                    ok = r.ok();
                    msg = r.msg();
                }
            } catch (Exception e) {
                msg = e.getMessage() == null ? "网络失败" : e.getMessage();
            }
            final boolean fok = ok;
            final boolean fskip = skipped;
            final String fmsg = msg;
            handler.post(() -> onCommandDone(id, label, unlockAction, fok, fmsg, fskip));
        });
    }

    private void onCommandDone(String id, String label, boolean unlockAction, boolean ok, String msg, boolean skipped) {
        long now = System.currentTimeMillis();
        if (skipped) {
            CrashLog.log(this, "svc", "跳过自动锁车(" + label + "): " + msg);
            if (unlockAction) {
                unlockInFlight = false;
                nextUnlockTryAt = now + RETRY_DELAY_MS;
            } else {
                lockInFlight = false;
                long delay = (msg != null && msg.startsWith("车机蓝牙")) ? SKIP_RETRY_MS : 30000L;
                nextLockTryAt = now + delay;
                updateNotification("已跳过自动锁车：" + msg);
            }
            return;
        }
        CrashLog.log(this, "svc", label + " " + id + " -> " + (ok ? "ok" : ("fail " + msg)));
        if (ok) lastOpAt = now; // 冷却只按“成功执行”计时，失败按 12 秒节奏重试
        if (unlockAction) {
            unlockInFlight = false;
            if (ok) {
                state = 1;
                weakSince = 0L;
                nextLockTryAt = 0L;
                nextUnlockTryAt = 0L;
            } else {
                nextUnlockTryAt = now + RETRY_DELAY_MS;
            }
        } else {
            lockInFlight = false;
            if (ok) {
                state = 2;
                weakSince = 0L;
                nextUnlockTryAt = 0L;
                nextLockTryAt = 0L;
            } else {
                // 服务端防误锁闸门拒绝（车辆刚还在移动）→ 拉长退避
                nextLockTryAt = now + (msg != null && msg.contains("防误锁") ? 30000L : RETRY_DELAY_MS);
            }
        }
        updateNotification(label + "：" + (ok ? "成功" : "失败 " + msg));
        maybeAdjustScanMode(now);
    }

    /** 自动锁车前的拦截检查：返回拦截原因；null 表示可以锁。 */
    private String autoLockBlockedReason() {
        List<String> btNames = connectedBtNames();
        boolean carBt = false;
        for (String n : btNames) {
            if (isCarName(n)) { carBt = true; break; }
        }
        CrashLog.log(this, "svc", "自动锁车检查 bt=" + btNames);
        if (carBt) {
            return "车机蓝牙仍连接（车仍在运行）";
        }
        try {
            Api.Resp r = Api.cmdAuto(prefs, "inuse");
            JSONObject j = r.json();
            if (r.ok() && j != null) {
                JSONObject d = j.optJSONObject("data");
                if (d != null && d.optBoolean("in_use", false)) {
                    return "车辆仍在使用(" + d.optString("reason", "") + ")";
                }
                return null;
            }
            return "车辆状态确认失败(" + r.msg() + ")";
        } catch (Exception e) {
            return "车辆状态确认失败(" + (e.getMessage() == null ? "网络失败" : e.getMessage()) + ")";
        }
    }

    /** 当前已连接的车载/音频蓝牙设备名（A2DP + 通话 HFP）。 */
    private List<String> connectedBtNames() {
        List<String> out = new ArrayList<>();
        BluetoothAdapter ad = null;
        try {
            BluetoothManager bm = (BluetoothManager) getSystemService(Context.BLUETOOTH_SERVICE);
            ad = bm != null ? bm.getAdapter() : null;
        } catch (Throwable t) {
            CrashLog.log(this, "svc", "bt adapter fail: " + t);
        }
        if (ad == null || !ad.isEnabled()) return out;
        for (int prof : new int[]{BluetoothProfile.A2DP, BluetoothProfile.HEADSET}) {
            for (String n : profileConnectedNames(ad, prof)) {
                if (!out.contains(n)) out.add(n);
            }
        }
        return out;
    }

    /**
     * 取某个经典蓝牙协议（A2DP/HEADSET）当前已连接设备名。
     * 注意：BluetoothManager.getConnectedDevices 只支持 GATT 类协议，对 A2DP/HEADSET 会抛
     * "Profile not supported"，必须走 BluetoothAdapter.getProfileProxy 异步拿 BluetoothProfile。
     */
    private List<String> profileConnectedNames(final BluetoothAdapter adapter, final int profile) {
        List<String> out = new ArrayList<>();
        final CountDownLatch latch = new CountDownLatch(1);
        final List<BluetoothDevice> holder = new ArrayList<>();
        BluetoothProfile.ServiceListener listener = new BluetoothProfile.ServiceListener() {
            @Override public void onServiceConnected(int p, BluetoothProfile proxy) {
                try {
                    if (p == profile) {
                        List<BluetoothDevice> devs = proxy.getConnectedDevices();
                        if (devs != null) holder.addAll(devs);
                    }
                } catch (Throwable ignored) { }
                try { adapter.closeProfileProxy(p, proxy); } catch (Throwable ignored) { }
                latch.countDown();
            }
            @Override public void onServiceDisconnected(int p) { latch.countDown(); }
        };
        try {
            if (!adapter.getProfileProxy(this, listener, profile)) return out;
            latch.await(1500, TimeUnit.MILLISECONDS);
        } catch (Throwable t) {
            CrashLog.log(this, "svc", "profile proxy fail " + profile + ": " + t);
            return out;
        }
        for (BluetoothDevice d : holder) {
            try {
                String n = d.getName();
                if (n != null && !n.isEmpty() && !out.contains(n)) out.add(n);
            } catch (Throwable ignored) { }
        }
        return out;
    }

    private static boolean isCarName(String name) {
        if (name == null || name.isEmpty()) return false;
        String u = name.toUpperCase(Locale.ROOT);
        for (String k : new String[]{"BYD", "比亚迪", "DILINK", "宋", "唐", "汉", "秦", "海豹", "海豚", "海鸥",
                "护卫舰", "驱逐舰", "腾势", "方程豹", "仰望"}) {
            if (u.contains(k)) return true;
        }
        return false;
    }

    private void maybeAdjustScanMode(long now) {
        if (!scanning || prefs == null) return;
        int want = desiredScanMode(now);
        if (want != currentMode) startScan(true);
    }

    /** 每 2 秒执行一次：通知刷新、离开判定、看门狗。 */
    private void tick() {
        long now = System.currentTimeMillis();
        if (prefs == null) return;

        // 解锁后长时间扫不到且 GATT 已断开 → 判定离开并锁车
        if (state == 1 && !lockInFlight && lastSeenAt > 0 && gattConnectedAt == 0L
                && now - lastSeenAt > LEAVE_TIMEOUT_MS
                && now - lastOpAt > prefs.cooldown() * 1000L && now >= nextLockTryAt) {
            startLock("离开锁车");
        }

        // 扫描结果计数：有变化时最多每 10 秒记一条，无变化时每 5 分钟记一条心跳（控制日志体积）
        boolean countChanged = scanTotal != lastLoggedTotal || scanMatched != lastLoggedMatched;
        if ((countChanged && now - lastCountLogAt > 10000L) || now - lastCountLogAt > 300000L) {
            lastCountLogAt = now;
            lastLoggedTotal = scanTotal;
            lastLoggedMatched = scanMatched;
            CrashLog.log(this, "scan", "total=" + scanTotal + " matched=" + scanMatched
                    + " mode=" + modeName(currentMode) + " scanning=" + scanning);
        }

        // 看门狗：扫描掉了就重来；每 10 分钟主动重启一次
        if (prefs.deviceMac() != null && !prefs.deviceMac().isEmpty()) {
            if (!scanning) {
                if (now - lastStartAttemptAt > 5000) startScan(true);
            } else if (now - scanStartedAt > KEEPALIVE_RESTART_MS) {
                startScan(true);
            } else {
                maybeAdjustScanMode(now);
            }
        }
        refreshNotification();
    }

    /** 通知栏文案：有信号时显示 dBm + 区域 + 扫描档位；超过 5 秒没扫到就显示“搜索中”。 */
    private void refreshNotification() {
        long now = System.currentTimeMillis();
        int unlockTh = prefs.unlockTh();
        int lockTh = prefs.lockTh();
        String mode = scanning ? modeName(currentMode) : "未扫描";
        if (lastSeenAt == 0 || now - lastSeenAt > 5000) {
            String extra = lastRssi > -127 ? "（上次 " + lastRssi + " dBm）" : "";
            updateNotification("正在搜索车辆蓝牙…" + extra + " · " + mode);
            return;
        }
        String zone = lastRssi >= unlockTh ? "已进入解锁范围" : (lastRssi <= lockTh ? "已离开锁定范围" : "缓冲区间");
        updateNotification(String.format("信号 %d dBm · %s · %s扫描 · 解锁≥%d 锁定≤%d",
                lastRssi, zone, mode, unlockTh, lockTh));
    }

    private void createChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationChannel ch = new NotificationChannel(CH, "近场感应", NotificationManager.IMPORTANCE_LOW);
            ch.setDescription("蓝牙近场解锁常驻通知");
            NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm != null) nm.createNotificationChannel(ch);
        }
    }

    private Notification buildNotification(String text) {
        Intent i = new Intent(this, MainActivity.class);
        PendingIntent pi = PendingIntent.getActivity(this, 0, i,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        PendingIntent unlockPi = PendingIntent.getService(this, 1002,
                new Intent(this, ProximityService.class).setAction(ACT_UNLOCK),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        PendingIntent lockPi = PendingIntent.getService(this, 1003,
                new Intent(this, ProximityService.class).setAction(ACT_LOCK),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        return new NotificationCompat.Builder(this, CH)
                .setSmallIcon(R.drawable.ic_check)
                .setContentTitle("BYD远程 · 近场感应")
                .setContentText(text)
                .setContentIntent(pi)
                .addAction(0, "立即解锁", unlockPi)
                .addAction(0, "立即锁车", lockPi)
                .setOngoing(true)
                .build();
    }

    private void updateNotification(String text) {
        NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm != null) nm.notify(NOTI_ID, buildNotification(text));
    }

    @Override
    public void onTaskRemoved(Intent rootIntent) {
        CrashLog.log(this, "svc", "onTaskRemoved -> schedule restart");
        try {
            Intent restart = new Intent(getApplicationContext(), ProximityService.class);
            PendingIntent pi = PendingIntent.getService(this, 1001, restart,
                    PendingIntent.FLAG_ONE_SHOT | PendingIntent.FLAG_IMMUTABLE);
            android.app.AlarmManager am = (android.app.AlarmManager) getSystemService(Context.ALARM_SERVICE);
            if (am != null) am.set(android.app.AlarmManager.ELAPSED_REALTIME_WAKEUP,
                    android.os.SystemClock.elapsedRealtime() + 1500, pi);
        } catch (Throwable t) {
            CrashLog.log(this, "svc", "restart schedule fail: " + Log.getStackTraceString(t));
        }
        super.onTaskRemoved(rootIntent);
    }

    @Override
    public void onDestroy() {
        handler.removeCallbacksAndMessages(null);
        if (btReceiver != null) {
            try { unregisterReceiver(btReceiver); } catch (Exception ignored) { }
            btReceiver = null;
        }
        stopScan();
        closeGatt();
        exec.shutdownNow();
        if (wakeLock != null && wakeLock.isHeld()) wakeLock.release();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) { return null; }
}
