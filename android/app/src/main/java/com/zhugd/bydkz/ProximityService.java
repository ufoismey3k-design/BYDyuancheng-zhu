package com.zhugd.bydkz;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.bluetooth.BluetoothAdapter;
import android.bluetooth.BluetoothDevice;
import android.bluetooth.le.BluetoothLeScanner;
import android.bluetooth.le.ScanCallback;
import android.bluetooth.le.ScanFilter;
import android.bluetooth.le.ScanResult;
import android.bluetooth.le.ScanSettings;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.util.Log;

import androidx.core.app.NotificationCompat;

import java.util.Collections;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * 蓝牙近场感应前台服务：
 * 持续扫描已绑定的车辆蓝牙，按 RSSI 判断“靠近解锁 / 远离锁车”。
 */
public class ProximityService extends Service {
    private static final String TAG = "BydkzProximity";
    private static final String CH = "bydkz_prox";
    private static final int NOTI_ID = 1001;

    private Prefs prefs;
    private BluetoothLeScanner scanner;
    private ScanCallback callback;
    private final ExecutorService exec = Executors.newSingleThreadExecutor();
    private PowerManager.WakeLock wakeLock;

    private volatile int lastRssi = -127;
    private volatile long lastSeenAt = 0L;
    private volatile long lastOpAt = 0L;
    private volatile int state = 0; // 0 未知 1 已靠近(解锁) 2 已远离(锁定)
    private final Handler ticker = new Handler(Looper.getMainLooper());
    private final Runnable tickRun = new Runnable() {
        @Override public void run() {
            refreshNotification();
            ticker.postDelayed(this, 2000);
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
                wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "bydkz:proximity");
                wakeLock.setReferenceCounted(false);
                wakeLock.acquire();
            }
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
        ticker.removeCallbacks(tickRun);
        ticker.post(tickRun);
        try {
            startScan();
        } catch (Throwable t) {
            CrashLog.log(this, "svc", "startScan fail: " + Log.getStackTraceString(t));
            updateNotification("启动扫描失败，详见日志");
        }
        return START_STICKY;
    }

    private void startScan() {
        stopScan();
        String mac = prefs.deviceMac();
        BluetoothAdapter adapter = BluetoothAdapter.getDefaultAdapter();
        if (adapter == null || !adapter.isEnabled()) {
            updateNotification("蓝牙未开启，等待重试…");
            return;
        }
        try {
            scanner = adapter.getBluetoothLeScanner();
        } catch (SecurityException e) {
            updateNotification("缺少蓝牙权限");
            return;
        }
        if (scanner == null) return;
        ScanSettings settings = new ScanSettings.Builder()
                .setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY)
                .build();
        List<ScanFilter> filters = Collections.emptyList();
        if (mac != null && !mac.isEmpty()) {
            filters = Collections.singletonList(new ScanFilter.Builder().setDeviceAddress(mac).build());
        }
        callback = new ScanCallback() {
            @Override
            public void onScanResult(int callbackType, ScanResult result) {
                handleResult(result);
            }
            @Override
            public void onScanFailed(int errorCode) {
                CrashLog.log(ProximityService.this, "svc", "onScanFailed " + errorCode);
                updateNotification("蓝牙扫描失败（错误码 " + errorCode + "），请重开开关");
            }
        };
        try {
            scanner.startScan(filters, settings, callback);
            Log.i(TAG, "BLE scan started filter=" + mac);
        } catch (SecurityException e) {
            updateNotification("缺少蓝牙扫描权限");
        }
    }

    private void stopScan() {
        if (scanner != null && callback != null) {
            try { scanner.stopScan(callback); } catch (Exception ignored) { }
        }
        scanner = null;
        callback = null;
    }

    private void handleResult(ScanResult r) {
        try {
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
        int rssi = r.getRssi();
        lastRssi = rssi;
        lastSeenAt = System.currentTimeMillis();
        long now = lastSeenAt;
        int unlockTh = prefs.unlockTh();
        int lockTh = prefs.lockTh();
        boolean cooldownOk = now - lastOpAt > prefs.cooldown() * 1000L;
        if (rssi >= unlockTh && state != 1 && cooldownOk) {
            state = 1;
            lastOpAt = now;
            String cmd = prefs.unlockWithPower() ? "jssd" : "jscm";
            sendCommand(cmd, "靠近解锁");
        } else if (rssi <= lockTh && state != 2 && cooldownOk) {
            state = 2;
            lastOpAt = now;
            sendCommand("sdcm", "远离锁车");
        }
        refreshNotification();
    }

    /** 通知栏文案：有信号时显示 dBm + 当前区域；超过 5 秒没扫到就显示“搜索中”。 */
    private void refreshNotification() {
        long now = System.currentTimeMillis();
        int unlockTh = prefs.unlockTh();
        int lockTh = prefs.lockTh();
        if (lastSeenAt == 0 || now - lastSeenAt > 5000) {
            String extra = lastRssi > -127 ? "（上次 " + lastRssi + " dBm）" : "";
            updateNotification("正在搜索车辆蓝牙…" + extra);
            return;
        }
        String zone = lastRssi >= unlockTh ? "已进入解锁范围" : (lastRssi <= lockTh ? "已离开锁定范围" : "缓冲区间");
        updateNotification(String.format("信号 %d dBm · %s · 解锁≥%d 锁定≤%d", lastRssi, zone, unlockTh, lockTh));
    }

    private void sendCommand(String id, String label) {
        exec.execute(() -> {
            try {
                Api.Resp r = Api.cmd(prefs, id);
                Log.i(TAG, label + " " + id + " -> " + r.httpCode + " " + r.msg());
                updateNotification(label + "：" + (r.ok() ? "成功" : "失败 " + r.msg()));
            } catch (Exception e) {
                Log.w(TAG, label + " failed", e);
                updateNotification(label + "：网络失败");
            }
        });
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
        return new NotificationCompat.Builder(this, CH)
                .setSmallIcon(R.drawable.ic_check)
                .setContentTitle("Bydkz 近场感应")
                .setContentText(text)
                .setContentIntent(pi)
                .setOngoing(true)
                .build();
    }

    private void updateNotification(String text) {
        NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm != null) nm.notify(NOTI_ID, buildNotification(text));
    }

    @Override
    public void onDestroy() {
        ticker.removeCallbacks(tickRun);
        stopScan();
        exec.shutdownNow();
        if (wakeLock != null && wakeLock.isHeld()) wakeLock.release();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) { return null; }
}
