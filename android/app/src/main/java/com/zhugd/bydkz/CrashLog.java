package com.zhugd.bydkz;

import android.content.Context;

import java.io.File;
import java.io.FileWriter;
import java.io.PrintWriter;
import java.io.StringWriter;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/** 把未捕获异常写到应用外部目录，便于无 adb 时排查崩溃。 */
public class CrashLog {
    /** 单个日志文件上限：超过后轮转为 .1（只保留 1 份备份），防止长期运行把存储写满。 */
    private static final long MAX_BYTES = 512 * 1024;

    private static void rotateIfNeeded(File f) {
        try {
            if (f.exists() && f.length() > MAX_BYTES) {
                File old = new File(f.getParentFile(), f.getName() + ".1");
                if (old.exists()) old.delete();
                f.renameTo(old);
            }
        } catch (Throwable ignored) { }
    }

    /** 写一条调试日志到外部目录（用于无 adb 时排查服务崩溃）。 */
    public static void log(Context ctx, String tag, String msg) {
        try {
            File dir = ctx.getApplicationContext().getExternalFilesDir("crash");
            if (dir == null) return;
            if (!dir.exists()) dir.mkdirs();
            File f = new File(dir, "proximity.log");
            rotateIfNeeded(f);
            String line = new SimpleDateFormat("MM-dd HH:mm:ss", Locale.US).format(new Date()) + " [" + tag + "] " + msg + "\n";
            try (FileWriter fw = new FileWriter(f, true)) { fw.write(line); }
        } catch (Throwable ignored) { }
    }

    /** 读取 proximity.log 最后 n 行（应用内诊断用）。 */
    public static String tail(Context ctx, int n) {
        try {
            File dir = ctx.getApplicationContext().getExternalFilesDir("crash");
            if (dir == null) return "(无日志目录)";
            File f = new File(dir, "proximity.log");
            if (!f.exists()) return "(暂无日志)";
            java.io.BufferedReader br = new java.io.BufferedReader(new java.io.FileReader(f));
            java.util.ArrayDeque<String> q = new java.util.ArrayDeque<>();
            String line;
            while ((line = br.readLine()) != null) {
                q.addLast(line);
                if (q.size() > n) q.removeFirst();
            }
            br.close();
            StringBuilder sb = new StringBuilder();
            for (String x : q) sb.append(x).append('\n');
            return sb.length() == 0 ? "(暂无日志)" : sb.toString();
        } catch (Throwable t) {
            return "(读取失败: " + t + ")";
        }
    }

    public static void install(Context ctx) {
        final Context app = ctx.getApplicationContext();
        final Thread.UncaughtExceptionHandler def = Thread.getDefaultUncaughtExceptionHandler();
        Thread.setDefaultUncaughtExceptionHandler((t, e) -> {
            try {
                File dir = app.getExternalFilesDir("crash");
                if (dir != null) {
                    if (!dir.exists()) dir.mkdirs();
                    File f = new File(dir, "crash.txt");
                    rotateIfNeeded(f);
                    StringWriter sw = new StringWriter();
                    PrintWriter pw = new PrintWriter(sw);
                    pw.println(new SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US).format(new Date()));
                    pw.println("thread=" + t.getName());
                    e.printStackTrace(pw);
                    pw.flush();
                    try (FileWriter fw = new FileWriter(f, true)) {
                        fw.write(sw + "\n\n");
                    }
                }
            } catch (Throwable ignored) { }
            if (def != null) def.uncaughtException(t, e);
        });
    }
}
