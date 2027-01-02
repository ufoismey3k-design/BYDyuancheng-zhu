"""本地 HTTP API：给 Bydkz 手机端（或任意浏览器/脚本）调用的控车接口。

形态与「比亚迪APP控制」exe 一致：
    GET http://<本机IP>:8889/byd?id=<命令>&sign=<签名>

命令表（32 个，取自 exe 内置文案）：
    ssck 获取车辆实时数据      ssck1 可视化车辆信息
    sdcm 锁定车辆              jscm  解锁车辆
    znpd 智能判断锁/解锁        znpds 智能判断锁/解锁上电
    jssd 解锁后自动上电        ktgb  熄火
    ktdk9 开空调(默认25度)      hbxk  打开后备箱 / hbxg 关闭后备箱
    sdmd 双闪+鸣笛             clsd  双闪
    cctq 降窗透气              gbcc  关闭全车车窗
    ztfk/ztfg 主驾通风 开/关    zjrk/zjrg 主驾加热 开/关
    ftfk/ftfg 副驾通风 开/关    fjrk/fjrg 副驾加热 开/关
    yycd/yygb 预约充电 开/关    cxwz/cxwz1 车辆位置
    gps 48小时轨迹  jszk 最近一周  jsyk 上月  jlxc/jsxc 行程记录
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import client as api
from .client import BydClient, BydConfig, BydError
from .status_html import render_status_html, render_gps_html
from . import geo, store, panel, tracker

# 座椅控制参数模板（字段取自 exe 内的 controlParamsMap 字面量）
_SEAT_TEMPLATE = {
    "rrThreeRowSeatVentilationState": 0,
    "rrThreeRowSeatHeatState": 0,
    "lrThreeRowSeatHeatState": 0,
    "remoteMode": 1,
    "mainVentilation": 3,
    "rrSeatVentilationState": 0,
    "lrSeatVentilationState": 0,
    "mainHeat": 3,
    "copilotVentilation": 3,
    "lrSeatHeatState": 0,
    "copilotHeat": 3,
    "rrSeatHeatState": 0,
    "lrThreeRowSeatVentilationState": 0,
}


def seat_params(**overrides) -> dict:
    p = dict(_SEAT_TEMPLATE)
    p.update(overrides)
    return p


def hvac_params(temp_scale: int = 9, time_span: int = 1) -> dict:
    """空调参数：temp_scale 为 1-17（9 ≈ 25℃），time_span 1=10分钟 … 5=30分钟。"""
    return {
        "mainSettingTemp": temp_scale,
        "copilotSettingTemp": temp_scale,
        "cycleMode": 2,
        "remoteMode": 4,
        "timeSpan": time_span,
        "airAccuracy": 1,
        "airConditioningMode": 1,
    }


def windows_params(yh: int = 5, zh: int = 5, zq: int = 5, yq: int = 5) -> dict:
    """降窗透气参数：四门降窗档位（取值同 exe 配置 cctqYh/cctqZh/cctqZq/cctqYq，默认 5）。"""
    return {"downWindowsYh": yh, "downWindowsZh": zh, "downWindowsZq": zq, "downWindowsYq": yq}


class Gateway:
    """封装 BydClient：登录态维护 + 命令执行。"""

    # 危险指令：必须先在 arm_seconds 窗口内调用过 id=arm（二次确认）才允许执行
    DANGER_IDS = {
        "jscm", "jssd", "znpd", "znpds", "sdcm", "ktdk9", "ktgb", "hbxk", "hbxg",
        "sdmd", "clsd", "cctq", "gbcc", "ztfk", "ztfg", "zjrk", "zjrg",
        "ftfk", "ftfg", "fjrk", "fjrg", "yycd", "yygb",
    }

    def __init__(self, cfg: BydConfig, vin: str = "", sign_mode: str = "hmac", sign_key: str = "",
                 allowed_ips: str = "", allow_raw: bool = False, arm_seconds: int = 120,
                 tokens: list | None = None, amap_key: str = "", base_dir: str = "",
                 opts: dict | None = None, admin_hash: str = "", panel_secret: str = "",
                 panel_enabled: bool = False, panel_allow_http: bool = False):
        self.cfg = cfg
        self.client = BydClient(cfg)
        self.vin = vin
        self.sign_mode = sign_mode
        self.tokens = tokens or []          # [{name, token, enabled}]
        self.amap_key = (amap_key or "").strip()  # 高德 Web 服务 key（可选，用于 gps1 定位页）
        self.base_dir = base_dir or "."
        self.opts = opts or {}
        self.admin_hash = admin_hash or ""
        self.panel_secret = panel_secret or ""
        self.panel_enabled = bool(panel_enabled)
        self.panel_allow_http = bool(panel_allow_http)
        try:
            store.init(self.base_dir)
        except Exception:  # noqa: BLE001
            pass
        self.sign_key = sign_key or cfg.pin
        self.allowed_ips = {ip.strip() for ip in allowed_ips.split(",") if ip.strip()}
        self.allow_raw = allow_raw
        self.arm_seconds = max(10, int(arm_seconds))
        self.arm_until = 0.0
        self._nonces: dict = {}
        self._auth_lock = threading.Lock()
        self.lock = threading.Lock()
        self.api_lock = threading.RLock()   # 串行化 BYD 接口调用（轨迹后台线程与请求线程共用登录态）
        self.tracker = None                 # TrackRecorder，由 serve() 创建
        self._last_ctrl = 0.0
        self._meta = None

    def ensure_login(self):
        if not self.client.session:
            self.client.login()

    def vehicle_meta(self) -> dict:
        """车型信息（缓存）：车型名、车系、配置、颜色、车牌、VIN、购买时间等。"""
        if self._meta is not None:
            return self._meta
        self.ensure_login()
        cars = self.client.get_vehicles()
        vin = self.vin or (cars[0].get("vin") if cars else "")
        v = next((c for c in cars if c.get("vin") == vin), cars[0] if cars else {})
        self._meta = {
            "vin": v.get("vin") or vin,
            "model": v.get("modelName") or v.get("autoAlias") or "",
            "series": v.get("carSeries") or "",
            "trim": v.get("cCarType") or "",
            "style": v.get("autoStyleName") or "",
            "color": v.get("autoOutColor") or "",
            "plate": v.get("autoPlate") or "",
            "bought": v.get("autoBoughtTime") or "",
            "energy": v.get("energyType") or "",
            "tbox_version": v.get("tboxVersion") or "",
        }
        return self._meta

    def ensure_vin(self) -> str:
        if self.vin:
            return self.vin
        self.ensure_login()
        cars = self.client.get_vehicles()
        if not cars:
            raise BydError("账号下没有可用车辆")
        self.vin = cars[0]["vin"]
        return self.vin

    def _with_relogin(self, fn):
        try:
            return fn()
        except BydError as exc:
            # 掉线类错误：重新登录后重试一次
            if exc.code in ("20", "22", "401", "4001", "4002", "4003"):
                self.client.session = {}
                self.client.login()
                return fn()
            raise

    # ---- 具体命令 ----
    def cmd_status(self) -> dict:
        vin = self.ensure_vin()
        self.ensure_login()
        return self._with_relogin(lambda: self.client.poll_realtime(vin))

    # 车控回执轮询：参考华为钱包车钥匙文档的超时口径——解闭锁/寻车 4 秒，车窗/后备箱/空调/座椅 15 秒
    _FAST_CMDS = {api.CMD_LOCK, api.CMD_UNLOCK, api.CMD_FIND_CAR, api.CMD_FLASH}

    def wake_track(self) -> None:
        """任意外部请求（页面/车况/控车/近场蓝牙）唤醒轨迹记录器。"""
        tr = self.tracker
        if tr is not None:
            try:
                tr.wake()
            except Exception:  # noqa: BLE001
                pass

    def cmd_gps(self, source: str = "gps") -> dict:
        if source != "track":
            self.wake_track()
        with self.api_lock:
            vin = self.ensure_vin()
            self.ensure_login()
            data = self._with_relogin(lambda: self.client.gps_info(vin))
        try:
            if isinstance(data, dict):
                lat, lon = data.get("latitude"), data.get("longitude")
                store.record_position(self.base_dir, vin, lat, lon, data.get("gpsTimeStamp"), source)
                if self.tracker is not None:
                    self.tracker.note_fix(lat, lon)
        except Exception:  # noqa: BLE001
            pass
        return data

    def track_poll(self) -> dict:
        """轨迹记录器专用：查一次定位并入库（不触发外部唤醒）。"""
        return self.cmd_gps(source="track")

    # 防误锁闸门：车辆刚检测到移动时拒绝锁车（2027-01-02 行驶中近场误锁车事件）
    # mode：M=手动指令（用户明确操作，放行）；A=自动指令（APK 近场服务）；空=旧版 APK（按 25 秒兼容）
    LOCK_GUARD_SEC = 25        # 旧版/未标记锁车请求：最近 25 秒内还有位移 → 拒绝
    AUTO_LOCK_GUARD_SEC = 60   # 自动锁车（m=A）：最近 60 秒内还有位移 → 拒绝

    def lock_guard(self, mode: str = "") -> None:
        m = str(mode or "").strip().upper()
        if m == "M":
            return
        tr = self.tracker
        if tr is None or not getattr(tr, "enabled", False):
            return
        try:
            last_move = float(getattr(tr, "last_move_ts", 0) or 0)
        except Exception:  # noqa: BLE001
            return
        if last_move <= 0:
            return
        age = time.time() - last_move
        limit = self.AUTO_LOCK_GUARD_SEC if m == "A" else self.LOCK_GUARD_SEC
        if age < limit:
            raise BydError(
                f"车辆刚还在移动（{int(age)} 秒前检测到位移），已拒绝锁车以防误锁；"
                f"停稳约 {int(limit)} 秒后可再锁",
                "VEHICLE_MOVING")

    def cmd_inuse(self) -> dict:
        """车辆是否仍在使用（APK 自动锁车前确认）：先看本地轨迹是否在移动，否则查一次车况看是否已上电/有速度。"""
        tr = self.tracker
        now = time.time()
        age = None
        if tr is not None and getattr(tr, "enabled", False):
            try:
                lm = float(getattr(tr, "last_move_ts", 0) or 0)
                if lm > 0:
                    age = now - lm
            except Exception:  # noqa: BLE001
                age = None
            if age is not None and age < 90:
                return {"in_use": True, "reason": "moving", "age": int(age)}
        with self.api_lock:
            vin = self.ensure_vin()
            self.ensure_login()
            st = self._with_relogin(lambda: self.client.poll_realtime(vin, attempts=4, interval=1.0))
        vs = st.get("vehicleState") if isinstance(st, dict) else None
        pg = st.get("powerGear") if isinstance(st, dict) else None
        sp = st.get("speed") if isinstance(st, dict) else None
        try:
            vs_i = int(vs) if vs is not None else None
        except (TypeError, ValueError):
            vs_i = None
        try:
            pg_i = int(pg) if pg is not None else None
        except (TypeError, ValueError):
            pg_i = None
        try:
            sp_f = float(sp) if sp is not None else None
        except (TypeError, ValueError):
            sp_f = None
        # powerGear：1=已熄火 2=启动中 3=已上电；优先用它判断是否上电（vehicleState 在部分场景会误报）
        if pg_i is not None:
            powered = pg_i in (2, 3)
        else:
            powered = (vs_i == 2)
        speeding = (sp_f is not None and sp_f >= 5)
        return {
            "in_use": bool(powered or speeding),
            "reason": "powered" if powered else ("speed" if speeding else "off"),
            "vehicleState": vs_i,
            "powerGear": pg_i,
            "speed": sp_f,
            "age": int(age) if age is not None else None,
        }

    def cmd_trips(self, day: str = "") -> dict:
        vin = self.ensure_vin()
        self.ensure_login()
        trips = self._with_relogin(lambda: self.client.trip_list(vin, day=day))
        added = 0
        try:
            added = store.save_trips(self.base_dir, vin, trips)
        except Exception:  # noqa: BLE001
            pass
        return {"fetched": len(trips), "added": added, "trips": trips[:20]}

    def cmd_control(self, command: str, params: dict | None = None) -> dict:
        vin = self.ensure_vin()
        self.ensure_login()
        fast = command in self._FAST_CMDS
        attempts, interval = (5, 0.8) if fast else (12, 1.0)
        return self._with_relogin(lambda: self.client.remote_control(
            vin, command, params, attempts=attempts, interval=interval))

    def run(self, cmd: str, mode: str = "") -> dict:
        cmd = cmd.lower()
        self.wake_track()
        if cmd == "car":
            return self.vehicle_meta()
        if cmd in ("ssck", "ssck1"):
            return self.cmd_status()
        if cmd == "inuse":
            return self.cmd_inuse()
        if cmd == "sdcm":
            self.lock_guard(mode)
            return self.cmd_control(api.CMD_LOCK)
        if cmd == "jscm":
            return self.cmd_control(api.CMD_UNLOCK)
        if cmd == "znpd":
            st = self.cmd_status()
            locked = _is_locked(st)
            if locked:
                self.lock_guard(mode)
            return self.cmd_control(api.CMD_UNLOCK if locked else api.CMD_LOCK)
        if cmd == "znpds":
            st = self.cmd_status()
            locked = _is_locked(st)
            if locked:
                self.lock_guard(mode)
            return self.cmd_control(api.CMD_UNLOCK if locked else api.CMD_LOCK)
        if cmd == "jssd":
            return self.cmd_control(api.CMD_UNLOCK)
        if cmd == "ktgb":
            return self.cmd_control(api.CMD_STOP_CLIMATE)
        if cmd == "ktdk9":
            return self.cmd_control(api.CMD_START_CLIMATE, hvac_params())
        if cmd == "hbxk":
            return self.cmd_control(api.CMD_OPEN_TRUNK)
        if cmd == "hbxg":
            return self.cmd_control(api.CMD_CLOSE_TRUNK)
        if cmd == "sdmd":
            return self.cmd_control(api.CMD_FIND_CAR)
        if cmd == "clsd":
            return self.cmd_control(api.CMD_FLASH)
        if cmd == "gbcc":
            return self.cmd_control(api.CMD_CLOSE_WINDOWS)
        if cmd == "cctq":
            return self.cmd_control("DOWNWINDOW", windows_params())
        if cmd == "ztfk":
            return self.cmd_control(api.CMD_SEAT, seat_params(mainVentilation=1))
        if cmd == "ztfg":
            return self.cmd_control(api.CMD_SEAT, seat_params(mainVentilation=3))
        if cmd == "zjrk":
            return self.cmd_control(api.CMD_SEAT, seat_params(mainHeat=1))
        if cmd == "zjrg":
            return self.cmd_control(api.CMD_SEAT, seat_params(mainHeat=3))
        if cmd == "ftfk":
            return self.cmd_control(api.CMD_SEAT, seat_params(copilotVentilation=1))
        if cmd == "ftfg":
            return self.cmd_control(api.CMD_SEAT, seat_params(copilotVentilation=3))
        if cmd == "fjrk":
            return self.cmd_control(api.CMD_SEAT, seat_params(copilotHeat=1))
        if cmd == "fjrg":
            return self.cmd_control(api.CMD_SEAT, seat_params(copilotHeat=3))
        if cmd in ("gps", "cxwz", "cxwz1"):
            return self.cmd_gps()
        if cmd == "trips":
            return self.cmd_trips()
        if cmd in ("yycd", "yygb", "jszk", "jsyk", "jlxc", "jsxc"):
            raise BydError(f"命令 {cmd} 尚未实现（需要抓包校准接口）", "NOT_IMPL")
        raise BydError(f"未知命令: {cmd}", "UNKNOWN_CMD")

    # ---- HMAC 请求签名（防窃听重放）----
    HMAC_WINDOW = 120  # 秒

    def verify_hmac(self, cmd: str, ts: str, nonce: str, sign: str) -> tuple[bool, str, str]:
        """sign = HMAC_SHA256(token, f"{id}|{ts}|{n}") 的小写 hex；ts 为 Unix 秒，n 为随机串，120 秒内且不重复。
        支持多令牌（tokens.json，每部手机一个），返回 (ok, reason, token_name)。"""
        keys = [(t.get("name", "?"), t.get("token", "")) for t in self.tokens if t.get("enabled", True) and t.get("token")]
        if not keys and self.sign_key:
            keys = [("default", self.sign_key)]
        if not keys:
            return False, "服务端未配置令牌", ""
        try:
            t = int(ts)
        except (TypeError, ValueError):
            return False, "ts 参数无效", ""
        now = time.time()
        if abs(now - t) > self.HMAC_WINDOW:
            return False, "请求时间戳过期", ""
        if not nonce or len(nonce) < 8 or len(nonce) > 64:
            return False, "n 参数无效", ""
        msg = f"{cmd}|{ts}|{nonce}".encode("utf-8")
        matched = ""
        for name, key in keys:
            want = hmac.new(key.encode("utf-8"), msg, hashlib.sha256).hexdigest()
            if hmac.compare_digest(want, (sign or "").lower()):
                matched = name
                break
        if not matched:
            return False, "签名校验失败", ""
        with self._auth_lock:
            self._nonces = {k: v for k, v in self._nonces.items() if now - v <= self.HMAC_WINDOW}
            if nonce in self._nonces:
                return False, "请求已使用过（重放）", ""
            self._nonces[nonce] = now
        return True, "", matched

    def arm(self) -> int:
        self.arm_until = time.time() + self.arm_seconds
        return self.arm_seconds

    def is_armed(self) -> bool:
        return time.time() < self.arm_until

    # ---- 签名校验 ----
    def check_sign(self, cmd: str, sign: str) -> bool:
        mode = self.sign_mode
        if mode == "off":
            return True
        key = self.sign_key
        if not key:
            return False
        if mode == "md5":
            cand = {hashlib.md5(key.encode()).hexdigest()}
        elif mode == "md5_id_key":
            cand = {hashlib.md5((cmd + key).encode()).hexdigest()}
        elif mode == "md5_key_id":
            cand = {hashlib.md5((key + cmd).encode()).hexdigest()}
        elif mode == "md5_id_amp_key":
            cand = {hashlib.md5(f"{cmd}&{key}".encode()).hexdigest()}
        elif mode == "md5_key_amp_id":
            cand = {hashlib.md5(f"{key}&{cmd}".encode()).hexdigest()}
        elif mode == "md5_key_upper":
            cand = {hashlib.md5(key.upper().encode()).hexdigest()}
        elif mode == "raw":
            cand = {key}
        else:  # any：兼容多种推导（仅用于过渡）
            cand = {
                hashlib.md5(key.encode()).hexdigest(),
                hashlib.md5((cmd + key).encode()).hexdigest(),
                hashlib.md5((key + cmd).encode()).hexdigest(),
                hashlib.md5(f"{cmd}&{key}".encode()).hexdigest(),
                hashlib.md5(f"{key}&{cmd}".encode()).hexdigest(),
                hashlib.md5(key.upper().encode()).hexdigest(),
                key,
            }
        return sign.lower() in {c.lower() for c in cand}


def _is_locked(status: dict) -> bool:
    """从车况数据里猜一个「是否已锁」的标志；猜不到默认当作已锁。"""
    def walk(obj):
        if isinstance(obj, dict):
            for k, v in obj.items():
                lk = k.lower()
                if "lock" in lk and not isinstance(v, (dict, list)):
                    if v in (1, "1", True, "true", "LOCKED", "locked"):
                        return True
                    if v in (0, "0", False, "false", "UNLOCKED", "unlocked"):
                        return False
                r = walk(v)
                if r is not None:
                    return r
        elif isinstance(obj, list):
            for it in obj:
                r = walk(it)
                if r is not None:
                    return r
        return None

    r = walk(status)
    return True if r is None else r


class Handler(BaseHTTPRequestHandler):
    gateway: Gateway = None  # type: ignore

    def log_message(self, fmt, *args):  # 简化日志
        line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {self.address_string()} {fmt % args}"
        print(line, flush=True)
        try:
            with open("bydkz_access.log", "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass

    def _send_json(self, obj, status: int = 200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _signed_path(self, cmd: str) -> str:
        """用第一个可用令牌生成一个新的签名 URL（供页面内“刷新”链接使用）。"""
        gw = self.gateway
        tok = ""
        for t in gw.tokens:
            if t.get("enabled", True) and t.get("token"):
                tok = t["token"]
                break
        if not tok:
            tok = gw.sign_key
        if not tok:
            return ""
        ts = str(int(time.time()))
        n = secrets.token_hex(8)
        sign = hmac.new(tok.encode("utf-8"), f"{cmd}|{ts}|{n}".encode("utf-8"), hashlib.sha256).hexdigest()
        return f"/byd?id={cmd}&ts={ts}&n={n}&sign={sign}"

    # 简易防爆破：按 IP 记失败次数，超阈值锁定一段时间
    _fail_lock = threading.Lock()
    _fails: dict = {}   # ip -> [first_fail_ts, count, locked_until]

    FAIL_LIMIT = 5
    FAIL_WINDOW = 600     # 单个 IP 10 分钟内最多错 5 次
    LOCK_SECONDS = 1800   # 锁 30 分钟
    GLOBAL_FAIL_LIMIT = 300   # 全局：1 小时内所有 IP 累计错 300 次 → 全局暂停
    GLOBAL_FAIL_WINDOW = 3600
    GLOBAL_LOCK_SECONDS = 3600
    _global_fails: list = []   # [ts, ...]
    _global_lock_until = 0.0

    def _client_ip(self) -> str:
        # 经 nginx/caddy 反代时取 X-Real-IP / X-Forwarded-For
        for h in ("X-Real-IP", "X-Forwarded-For"):
            v = self.headers.get(h)
            if v:
                return v.split(",")[0].strip()
        return self.client_address[0]

    def _is_locked(self, ip: str) -> bool:
        now = time.time()
        with self._fail_lock:
            if Handler._global_lock_until > now:
                return True
            rec = self._fails.get(ip)
            return bool(rec and rec[2] > now)

    def _record_fail(self, ip: str):
        now = time.time()
        with self._fail_lock:
            rec = self._fails.get(ip)
            if not rec or now - rec[0] > self.FAIL_WINDOW:
                rec = [now, 0, 0]
            rec[1] += 1
            if rec[1] >= self.FAIL_LIMIT:
                rec[2] = now + self.LOCK_SECONDS
                rec[1] = 0
                rec[0] = now
            self._fails[ip] = rec
            # 全局统计（防分布式爆破）
            g = [t for t in Handler._global_fails if now - t <= self.GLOBAL_FAIL_WINDOW]
            g.append(now)
            Handler._global_fails = g
            if len(g) >= self.GLOBAL_FAIL_LIMIT:
                Handler._global_lock_until = now + self.GLOBAL_LOCK_SECONDS
                Handler._global_fails = []

    def _clear_fail(self, ip: str):
        with self._fail_lock:
            self._fails.pop(ip, None)

    # ---------------- Web 面板（/panel） ----------------

    def _send_html(self, html: str, status: int = 200, extra_headers: list | None = None):
        data = html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in (extra_headers or []):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _redirect(self, location: str, extra_headers: list | None = None):
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        for k, v in (extra_headers or []):
            self.send_header(k, v)
        self.end_headers()

    def _panel_cookie(self) -> str:
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            if "=" in part:
                k, v = part.strip().split("=", 1)
                if k == panel.COOKIE_NAME:
                    return v
        return ""

    def _panel_gate(self) -> tuple[bool, int, str]:
        """面板访问闸门：默认关闭；开启后仅允许本机（SSH 隧道）或 HTTPS 反代访问。"""
        gw = self.gateway
        if not gw.panel_enabled:
            return False, 404, "not found"
        local = (self.client_address[0] in ("127.0.0.1", "::1"))
        proto = (self.headers.get("X-Forwarded-Proto") or "").lower()
        ssl_on = (self.headers.get("X-Forwarded-Ssl") or "").lower() == "on"
        if local or gw.panel_allow_http or proto == "https" or ssl_on:
            return True, 200, ""
        return False, 403, ("<h3>403 · 面板仅允许 HTTPS 或本机访问</h3>"
                            "<p>请通过 HTTPS 反向代理访问，或使用 SSH 隧道：<br>"
                            "<code>ssh -L 8889:127.0.0.1:8889 root@主机</code> 然后打开 <code>http://127.0.0.1:8889/panel</code></p>")

    def _panel_ctx(self, qs: dict) -> dict:
        gw = self.gateway
        return {"gw": gw, "cfg": gw.cfg, "opts": gw.opts, "base_dir": gw.base_dir, "query": qs}

    _panel_fail: dict = {}
    _panel_fail_lock = threading.Lock()

    def _panel_get(self, parsed, qs):
        gw = self.gateway
        ok, code, why = self._panel_gate()
        if not ok:
            if code == 404:
                self._send_json({"code": 404, "msg": "not found"}, 404)
            else:
                self._send_html(f"<!doctype html><meta charset='utf-8'><body style='font-family:sans-serif;padding:24px'>{why}</body>", 403)
            return
        if not gw.admin_hash or not gw.panel_secret:
            self._send_html(panel.no_admin_page())
            return
        csrf = panel.parse_cookie(gw.panel_secret, self._panel_cookie())
        path = parsed.path.rstrip("/") or "/panel"
        if path in ("/panel", "/panel/home") and csrf is None:
            self._send_html(panel.login_page())
            return
        if path == "/panel/logout":
            self._redirect("/panel", [("Set-Cookie", f"{panel.COOKIE_NAME}=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict")])
            return
        if csrf is None:
            self._send_html(panel.login_page())
            return
        if path == "/panel/export":
            fmt = (qs.get("fmt") or ["json"])[0].strip().lower()
            if fmt not in ("json", "gpx", "csv"):
                fmt = "json"
            data, name, ctype = store.export_bytes(gw.base_dir, fmt)
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Disposition", f'attachment; filename="{name}"')
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return
        page = path.split("/")[-1] if path != "/panel" else "home"
        msg = (qs.get("msg") or [""])[0]
        err = (qs.get("err") or [""])[0]
        ctx = self._panel_ctx(qs)
        renderers = {
            "home": panel.page_home,
            "control": panel.page_control,
            "track": panel.page_track,
            "devices": panel.page_devices,
            "system": panel.page_system,
        }
        fn = renderers.get(page)
        if fn is None:
            self._redirect("/panel/home")
            return
        try:
            html = fn(ctx, csrf, msg=msg, err=err)
        except Exception as exc:  # noqa: BLE001
            html = panel.page_home(ctx, csrf, err=f"页面渲染失败: {exc}")
        self._send_html(html)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if not parsed.path.startswith("/panel"):
            self._send_json({"code": 404, "msg": "not found"}, 404)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        body = self.rfile.read(min(length, 64 * 1024)).decode("utf-8", "replace")
        form = urllib.parse.parse_qs(body)
        gw = self.gateway
        ok, code, why = self._panel_gate()
        if not ok:
            if code == 404:
                self._send_json({"code": 404, "msg": "not found"}, 404)
            else:
                self._send_html(f"<!doctype html><meta charset='utf-8'><body style='font-family:sans-serif;padding:24px'>{why}</body>", 403)
            return
        if not gw.admin_hash or not gw.panel_secret:
            self._send_html(panel.no_admin_page())
            return
        if parsed.path == "/panel/login":
            pwd = (form.get("password") or [""])[0]
            ip = self._client_ip()
            now = time.time()
            with self._panel_fail_lock:
                rec = self._panel_fail.get(ip)
                if rec and rec[2] > now:
                    self._send_html(panel.login_page("尝试次数过多，请稍后再试"))
                    return
            if panel.verify_password(pwd, gw.admin_hash):
                with self._panel_fail_lock:
                    self._panel_fail.pop(ip, None)
                cookie, _ = panel.make_cookie(gw.panel_secret)
                self._redirect("/panel/home", [(
                    "Set-Cookie",
                    f"{panel.COOKIE_NAME}={cookie}; Path=/; Max-Age={panel.SESSION_TTL}; HttpOnly; SameSite=Strict",
                )])
                return
            with self._panel_fail_lock:
                rec = self._panel_fail.get(ip) or [now, 0, 0.0]
                if now - rec[0] > 600:
                    rec = [now, 0, 0.0]
                rec[1] += 1
                if rec[1] >= 5:
                    rec[2] = now + 600
                    rec[1] = 0
                self._panel_fail[ip] = rec
            self._send_html(panel.login_page("密码错误"))
            return
        if parsed.path == "/panel/action":
            csrf = panel.parse_cookie(gw.panel_secret, self._panel_cookie())
            if csrf is None:
                self._send_html(panel.login_page("请先登录"))
                return
            if not hmac.compare_digest(csrf, (form.get("csrf") or [""])[0]):
                self._send_html(panel.login_page("CSRF 校验失败，请重新登录"))
                return
            cmd = (form.get("cmd") or [""])[0].strip()
            allowed = {
                "jscm", "jssd", "sdcm", "sdmd", "clsd", "cctq", "gbcc", "hbxk", "hbxg",
                "ktdk9", "ktgb", "ztfk", "ztfg", "zjrk", "zjrg", "ftfk", "ftfg", "fjrk", "fjrg",
                "gps", "trips", "retain_keep", "retain_drop",
            }
            back = "/panel/home"
            ref = self.headers.get("Referer") or ""
            if ref:
                try:
                    rp = urllib.parse.urlparse(ref).path
                    if rp.startswith("/panel/"):
                        back = rp
                except Exception:  # noqa: BLE001
                    pass
            if cmd not in allowed:
                self._redirect(back + "?err=" + urllib.parse.quote(f"不支持的指令: {cmd}"))
                return
            try:
                if cmd == "gps":
                    gw.cmd_gps()
                    msg = "定位已刷新"
                elif cmd == "trips":
                    r = gw.cmd_trips()
                    msg = f"行程拉取完成：接口返回 {r.get('fetched', 0)} 条，新增入库 {r.get('added', 0)} 条"
                elif cmd == "retain_keep":
                    r = store.keep_expired(gw.base_dir, keep_days=int(gw.opts.get("track_keep_days") or 365))
                    msg = f"已保留 {r['kept_positions']} 个定位点、{r['kept_trips']} 条行程，延长一年"
                elif cmd == "retain_drop":
                    r = store.drop_expired(gw.base_dir, keep_days=int(gw.opts.get("track_keep_days") or 365))
                    msg = f"已丢弃 {r['dropped_positions']} 个定位点、{r['dropped_trips']} 条行程"
                else:
                    gw.run(cmd)
                    msg = f"指令 {cmd} 已执行"
                self._redirect(back + "?msg=" + urllib.parse.quote(msg))
            except Exception as exc:  # noqa: BLE001
                self._redirect(back + "?err=" + urllib.parse.quote(str(exc)[:200]))
            return
        self._send_json({"code": 404, "msg": "not found"}, 404)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        if parsed.path == "/panel" or parsed.path.startswith("/panel/"):
            try:
                self._panel_get(parsed, qs)
            except Exception as exc:  # noqa: BLE001
                self._send_json({"code": 500, "msg": f"panel error: {exc}"}, 500)
            return
        ip = self._client_ip()
        if parsed.path == "/ping":
            self._send_json({"code": 200, "msg": "pong"})
            return
        if not parsed.path.startswith("/byd"):
            self._send_json({"code": 404, "msg": "not found"}, 404)
            return
        gw = self.gateway
        if gw.allowed_ips and ip not in gw.allowed_ips:
            self._send_json({"code": 403, "msg": "forbidden"}, 403)
            return
        if self._is_locked(ip):
            self._send_json({"code": 429, "msg": "尝试次数过多，请稍后再试"}, 429)
            return
        cmd = (qs.get("id") or [""])[0].strip()
        sign = (qs.get("sign") or [""])[0].strip()
        if not cmd:
            self._send_json({"code": 400, "msg": "缺少 id 参数"}, 400)
            return
        # 鉴权：hmac（默认，推荐）或旧版 raw/md5（allow_raw 打开时兼容）
        auth_ok = False
        token_name = ""
        if gw.sign_mode == "hmac" or (gw.sign_mode not in ("raw", "any", "md5", "off") and True):
            ts = (qs.get("ts") or [""])[0].strip()
            nonce = (qs.get("n") or [""])[0].strip()
            ok, why, token_name = gw.verify_hmac(cmd, ts, nonce, sign)
            if ok:
                auth_ok = True
            elif gw.allow_raw and gw.sign_key and sign == gw.sign_key:
                auth_ok = True
            elif gw.sign_mode == "hmac":
                self._record_fail(ip)
                self._send_json({"code": 403, "msg": f"鉴权失败：{why}"}, 403)
                return
        if not auth_ok and gw.sign_mode != "hmac":
            if gw.check_sign(cmd, sign):
                auth_ok = True
        if not auth_ok:
            self._record_fail(ip)
            self._send_json({"code": 403, "msg": "你的sign码错误,请确定是否与配置文件中控车密码一致！"}, 403)
            return
        self._clear_fail(ip)
        # 令牌自检：APK 设置页“测试连接”用，不触碰车辆
        if cmd.lower() == "check":
            self._send_json({"code": 200, "msg": "ok", "token": token_name, "id": "check"})
            return
        # 二次确认（arm）：危险指令必须在窗口内先调用 id=arm
        if cmd.lower() == "arm":
            ttl = gw.arm()
            self._send_json({"code": 200, "msg": "armed", "ttl": ttl})
            return
        if cmd.lower() in Gateway.DANGER_IDS and not gw.is_armed():
            self._send_json({"code": 403, "msg": "危险操作需二次确认：请先调用 arm", "need_arm": True, "id": cmd}, 403)
            return
        try:
            if cmd.lower() in ("gps1", "wz1"):
                data = self.gateway.cmd_gps()
                meta = None
                try:
                    meta = self.gateway.vehicle_meta()
                except Exception:  # noqa: BLE001
                    meta = None
                lat, lon = data.get("latitude"), data.get("longitude")
                address = ""
                png = b""
                key = getattr(self.gateway, "amap_key", "") or ""
                if key and lat is not None and lon is not None:
                    rg = geo.amap_regeo(lat, lon, key)
                    address = rg.get("address", "") if isinstance(rg, dict) else ""
                    png = geo.amap_static_png(lat, lon, key)
                uri = geo.amap_uri(lat, lon, "我的车") if (lat is not None and lon is not None) else ""
                osm = None
                if not png and lat is not None and lon is not None:
                    try:
                        osm = geo.osm_fallback_tiles(lat, lon)
                    except Exception:  # noqa: BLE001
                        osm = None
                tv = None
                try:
                    tv = tracker.build_track_view(self.gateway, data)
                except Exception:  # noqa: BLE001
                    tv = None
                page = render_gps_html(
                    data, meta, address=address,
                    map_png_b64=base64.b64encode(png).decode("ascii") if png else "",
                    refresh_url=self._signed_path("gps1"),
                    amap_uri=uri, has_key=bool(key), osm=osm, track=tv,
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(page)))
                self.end_headers()
                self.wfile.write(page)
                return
            if cmd.lower() == "ssck1":
                data = self.gateway.run("ssck")
                meta = None
                try:
                    meta = self.gateway.vehicle_meta()
                except Exception:  # noqa: BLE001
                    meta = None
                page = render_status_html(data, meta).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(page)))
                self.end_headers()
                self.wfile.write(page)
                return
            mode = (qs.get("m") or [""])[0].strip().upper()
            if not mode and (qs.get("auto") or [""])[0].strip() == "1":
                mode = "A"
            data = self.gateway.run(cmd, mode=mode)
            self._send_json({"code": 200, "msg": "ok", "id": cmd, "data": data})
        except BydError as exc:
            self._send_json({"code": 500, "msg": str(exc), "id": cmd, "err_code": exc.code})
        except Exception as exc:  # noqa: BLE001
            self._send_json({"code": 500, "msg": f"{type(exc).__name__}: {exc}", "id": cmd})


def serve(gateway: Gateway, host: str = "0.0.0.0", port: int = 8889):
    handler = type("BoundHandler", (Handler,), {"gateway": gateway})
    httpd = ThreadingHTTPServer((host, port), handler)
    print(f"本地控车 API 已启动: http://{host}:{port}/byd?id=ssck&sign=<sign>")
    try:
        tr = tracker.TrackRecorder(gateway)
        gateway.tracker = tr
        if tr.enabled:
            tr.start()
            print(f"轨迹记录器已启动: 行驶中每 {tr.moving_interval}s / 停车每 {tr.parked_interval}s / "
                  f"停稳 {tr.park_after}s 后休眠 / 每日上限 {tr.daily_max} 次", flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"轨迹记录器启动失败: {exc}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("bye")
    finally:
        httpd.server_close()
