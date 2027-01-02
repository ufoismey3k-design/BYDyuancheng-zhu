package com.zhugd.bydkz;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/**
 * HTTP 客户端：访问自建 bydkz 服务。
 * 鉴权：每次请求用内置令牌做 HMAC-SHA256 签名（令牌本身不在网络上传输）：
 *   sign = HMAC_SHA256(token, id + "|" + ts + "|" + nonce)
 * 危险指令（控车）会先调用 id=arm 打开 120 秒确认窗口，再执行。
 */
public class Api {

    private static final SecureRandom RND = new SecureRandom();
    private static final String[] READ_ONLY = {"ssck", "ssck1", "gps", "inuse"};
    /** 指令来源标记：M=手动（用户在 App/通知栏主动操作），A=自动（近场感应服务自动发起）。 */
    public static final String MODE_MANUAL = "M";
    public static final String MODE_AUTO = "A";

    public static class Resp {
        public int httpCode;
        public String body;
        public Resp(int c, String b) { httpCode = c; body = b; }
        public JSONObject json() {
            try { return new JSONObject(body); } catch (Exception e) { return null; }
        }
        public boolean ok() {
            JSONObject j = json();
            return j != null && j.optInt("code", -1) == 200;
        }
        public String msg() {
            JSONObject j = json();
            if (j == null) return "HTTP " + httpCode;
            String m = j.optString("msg", "");
            return m.isEmpty() ? ("code=" + j.optInt("code", -1)) : m;
        }
    }

    public static String hmacHex(String key, String msg) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(key.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
            byte[] out = mac.doFinal(msg.getBytes(StandardCharsets.UTF_8));
            StringBuilder sb = new StringBuilder(out.length * 2);
            for (byte b : out) sb.append(String.format("%02x", b));
            return sb.toString();
        } catch (Exception e) {
            return "";
        }
    }

    private static String randomHex(int bytes) {
        byte[] buf = new byte[bytes];
        RND.nextBytes(buf);
        StringBuilder sb = new StringBuilder(buf.length * 2);
        for (byte b : buf) sb.append(String.format("%02x", b));
        return sb.toString();
    }

    /** 生成带 HMAC 签名的请求 URL（默认手动标记 M）。 */
    public static String signedUrl(Prefs p, String id) {
        return signedUrl(p, id, MODE_MANUAL);
    }

    /** 生成带 HMAC 签名 + 来源标记（m=M/A）的请求 URL。 */
    public static String signedUrl(Prefs p, String id, String mode) {
        String ts = String.valueOf(System.currentTimeMillis() / 1000);
        String n = randomHex(8);
        String sign = hmacHex(p.sign(), id + "|" + ts + "|" + n);
        String url = p.baseUrl() + "/byd?id=" + id + "&ts=" + ts + "&n=" + n + "&sign=" + sign;
        if (mode != null && !mode.isEmpty()) url += "&m=" + mode;
        return url;
    }

    public static Resp get(String url, int timeoutMs) throws Exception {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setConnectTimeout(timeoutMs);
        c.setReadTimeout(timeoutMs + 10000);
        c.setRequestMethod("GET");
        c.setRequestProperty("Accept", "application/json,text/html");
        int code = c.getResponseCode();
        InputStream in = code >= 400 ? c.getErrorStream() : c.getInputStream();
        StringBuilder sb = new StringBuilder();
        if (in != null) {
            try (BufferedReader br = new BufferedReader(new InputStreamReader(in, StandardCharsets.UTF_8))) {
                String line;
                while ((line = br.readLine()) != null) sb.append(line).append('\n');
            }
        }
        c.disconnect();
        return new Resp(code, sb.toString().trim());
    }

    public static Resp ping(Prefs p) throws Exception {
        return get(p.baseUrl() + "/ping", 8000);
    }

    /** 执行手动指令（用户在界面/通知栏主动操作，m=M）：危险指令先 arm 再执行。 */
    public static Resp cmd(Prefs p, String id) throws Exception {
        return cmd(p, id, false);
    }

    /** 执行自动指令（近场服务自动发起，m=A）。 */
    public static Resp cmdAuto(Prefs p, String id) throws Exception {
        return cmd(p, id, true);
    }

    public static Resp cmd(Prefs p, String id, boolean auto) throws Exception {
        String mode = auto ? MODE_AUTO : MODE_MANUAL;
        boolean readOnly = false;
        for (String r : READ_ONLY) if (r.equals(id)) { readOnly = true; break; }
        if (!readOnly) {
            Resp arm = get(signedUrl(p, "arm", mode), 8000);
            if (!arm.ok()) return arm;
        }
        return get(signedUrl(p, id, mode), 10000);
    }
}
