"""命令行入口。

用法：
    python -m bydkz.cli init            生成 bydkz.ini 模板
    python -m bydkz.cli login           测试登录并列出车辆
    python -m bydkz.cli status          查询实时车况
    python -m bydkz.cli verify          验证控车密码
    python -m bydkz.cli gps             查询一次车辆定位
    python -m bydkz.cli track [天数]    查看本地自动记录的行程
    python -m bydkz.cli track expire|keep|drop|export   过期数据保留/导出/丢弃（满一年后由用户选择）
    python -m bydkz.cli web [gps1|panel] 打印远程 Web 访问链接（120 秒有效的签名 URL / 面板地址）
    python -m bydkz.cli ctrl <command> [params_json]
    python -m bydkz.cli serve           启动本地 HTTP API（默认 8889）
    python -m bydkz.cli raw <endpoint> <inner_json>   调试任意接口
    python -m bydkz.cli token list|add|reset|revoke|enable|rm [名称]   管理手机令牌（本机执行）
"""

from __future__ import annotations

import configparser
import hashlib
import hmac
import json
import os
import secrets
import sys
import time

from .client import BydClient, BydConfig, BydError
from .secrets_vault import decrypt_dict, read_master
from .server import Gateway, serve

INI_PATH = os.environ.get("BYDKZ_INI", os.path.join(os.getcwd(), "bydkz.ini"))

TEMPLATE = """[byd]
# 比亚迪 App 账号（注意：登录会踢掉手机端同账号会话）
username =
password =
# 6 位控车密码（App 里设置的控制密码）
pin =
# 留空则自动取账号下第一辆车
vin =
# 1 王朝 / 2 海洋 / 3 腾势 / 4 仰望 / 5 方程豹
target_brand = 2
# 账号是否车主本人：1=车主本人，0=授权账号（非车主，identifierType 用 1）
is_owner = 0
# 车系名（车控请求 autoType）
autotype = 宋PLUS EV
# 设备名（可留空）
devicename = 
# 设备指纹，首次运行可保留随机生成值
imei_md5 =
imei =
mac = 00:00:00:00:00:00
model = XIAOMI
mod = Xiaomi
mobile_brand = XIAOMI
mobile_model = POCO F1
sdk = 35
os_version = 35
network_operator = 无

[server]
host = 0.0.0.0
port = 8889
# any=接受多种 sign 推导；off=不校验
sign_mode = any
# 留空则用 pin 推导
sign_key =
# 可选：仅允许这些来源 IP 访问，逗号分隔；留空=不限
allowed_ips =
# 轨迹记录器：行驶中每 track_moving 秒查一次定位，停车后降频到 track_parked 秒，
# 停稳 track_park_after 秒后休眠（不再请求，等外部请求唤醒）；track_daily_max 为每日请求上限
track_enabled = 1
track_moving = 30
track_parked = 300
track_park_after = 1800
track_wake_window = 600
track_daily_max = 800
# 轨迹保留天数（默认 365）：超过后不自动删除，等用户选择 保留/导出/丢弃
track_keep_days = 365
# 对外访问地址（可选，cli web 打印远程链接用，如 http://你的IP:8889）
public_url =
"""


def load_config(path: str = INI_PATH) -> tuple[BydConfig, dict]:
    cp = configparser.ConfigParser()
    cp.read(path, encoding="utf-8")
    b = cp["byd"] if cp.has_section("byd") else {}
    s = cp["server"] if cp.has_section("server") else {}

    def g(key, default=""):
        val = (b.get(key) or "").strip() if hasattr(b, "get") else default
        return val or os.environ.get("BYD_" + key.upper(), default)

    # 部署期加密的密钥保险箱：secrets.enc（与 ini 同目录）优先于 ini 中的明文
    sec = {}
    base_dir = os.path.dirname(os.path.abspath(path)) or "."
    sec_file = os.environ.get("BYDKZ_SECRETS") or os.path.join(base_dir, "secrets.enc")
    if os.path.isfile(sec_file):
        master = read_master(base_dir)
        if master:
            try:
                with open(sec_file, encoding="utf-8") as f:
                    sec = decrypt_dict(f.read(), master)
            except Exception as exc:  # noqa: BLE001
                print(f"[bydkz] 警告: 无法解密 {sec_file}: {exc}", file=sys.stderr)
        else:
            print("[bydkz] 警告: 找到 secrets.enc 但缺少主密钥 (BYDKZ_MASTER_KEY 或 master.key)", file=sys.stderr)

    cfg = BydConfig(
        username=str(sec.get("phone") or g("username")),
        password=str(sec.get("password") or g("password")),
        pin=str(sec.get("pin") or g("pin")),
        imei_md5=g("imei_md5") or BydConfig().imei_md5,
        imei=g("imei") or BydConfig().imei,
        mac=g("mac", "00:00:00:00:00:00"),
        model=g("model", "XIAOMI"),
        mod=g("mod", "Xiaomi"),
        mobile_brand=g("mobile_brand", "XIAOMI"),
        mobile_model=g("mobile_model", "POCO F1"),
        sdk=g("sdk", "35"),
        os_version=g("os_version", "35"),
        network_operator=g("network_operator", "无"),
        target_brand=g("target_brand", "2"),
        vehicle_brand=g("target_brand", "2"),
        is_owner=g("is_owner", "1").strip() not in ("0", "false", "False"),
        auto_type=g("autotype", "宋PLUS EV"),
        device_name=g("devicename", ""),
        verify_ssl=g("verify_ssl", "true").lower() != "false",
    )
    server_opts = {
        "host": (s.get("host") or "0.0.0.0").strip(),
        "port": int((s.get("port") or "8889").strip()),
        "sign_mode": (s.get("sign_mode") or "hmac").strip(),
        "sign_key": (s.get("sign_key") or "").strip(),
        "allow_raw": (s.get("allow_raw") or "0").strip() in ("1", "true", "yes"),
        "arm_seconds": int((s.get("arm_seconds") or "120").strip() or 120),
        "vin": g("vin"),
        "tokens": _load_tokens(os.path.join(base_dir, "tokens.json")),
        "amap_key": (os.environ.get("BYDKZ_AMAP_KEY") or s.get("amap_key") or "").strip(),
        "admin_hash": (s.get("admin_hash") or "").strip(),
        "panel_secret": (s.get("panel_secret") or "").strip(),
        "panel_enabled": (s.get("panel_enabled") or "0").strip() in ("1", "true", "yes", "on"),
        "panel_allow_http": (s.get("panel_allow_http") or "0").strip() in ("1", "true", "yes", "on"),
        "track_enabled": (s.get("track_enabled") or "1").strip().lower() in ("1", "true", "yes", "on"),
        "track_moving": int((s.get("track_moving") or "30").strip() or 30),
        "track_parked": int((s.get("track_parked") or "300").strip() or 300),
        "track_park_after": int((s.get("track_park_after") or "1800").strip() or 1800),
        "track_wake_window": int((s.get("track_wake_window") or "600").strip() or 600),
        "track_daily_max": int((s.get("track_daily_max") or "800").strip() or 800),
        "track_move_m": int((s.get("track_move_m") or "60").strip() or 60),
        "track_keep_days": int((s.get("track_keep_days") or "365").strip() or 365),
        "public_url": (s.get("public_url") or "").strip(),
    }
    return cfg, server_opts


def _load_tokens(path: str) -> list:
    if not os.path.isfile(path):
        return []
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:  # noqa: BLE001
        return []


def _save_tokens(path: str, tokens: list) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(tokens, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def admin_cli(args: list[str]) -> int:
    """设置/重置 Web 面板管理密码（写入 bydkz.ini 的 admin_hash / panel_secret，仅服务器本机执行）。"""
    import re as _re
    from .panel import hash_password

    pwd = args[0] if args else ""
    if not pwd or pwd in ("-h", "--help", "help"):
        print("用法: python3 -m bydkz.cli admin <管理密码(至少6位)>   设置/重置 Web 面板登录密码")
        print("      python3 -m bydkz.cli admin off                   关闭面板登录（清空 admin_hash）")
        return 0 if pwd else 1
    path = os.path.abspath(INI_PATH)
    if not os.path.isfile(path):
        print(f"找不到配置文件: {path}")
        return 1
    text = open(path, encoding="utf-8").read()
    if pwd == "off":
        text = _re.sub(r"(?m)^admin_hash\s*=.*$", "admin_hash =", text)
    else:
        if len(pwd) < 6:
            print("密码至少 6 位")
            return 1
        h = hash_password(pwd)
        if _re.search(r"(?m)^admin_hash\s*=.*$", text):
            text = _re.sub(r"(?m)^admin_hash\s*=.*$", "admin_hash = " + h, text)
        elif "[server]" in text:
            text = text.replace("[server]", "[server]\nadmin_hash = " + h, 1)
        else:
            text += "\n[server]\nadmin_hash = " + h + "\n"
    if not _re.search(r"(?m)^panel_secret\s*=\s*\S+", text):
        sec = __import__("secrets").token_hex(24)
        if _re.search(r"(?m)^panel_secret\s*=.*$", text):
            text = _re.sub(r"(?m)^panel_secret\s*=.*$", "panel_secret = " + sec, text)
        elif "[server]" in text:
            text = text.replace("[server]", "[server]\npanel_secret = " + sec, 1)
        else:
            text += "\n[server]\npanel_secret = " + sec + "\n"
    open(path, "w", encoding="utf-8").write(text)
    print("已更新面板密码，请重启服务生效: systemctl restart bydkz")
    print("面板入口: http://127.0.0.1:8889/panel （建议经 SSH 隧道或反代访问）")
    return 0


def panel_cli(args: list[str]) -> int:
    """Web 面板开关（默认关闭；建议在 HTTPS 反代就绪后再开启）。"""
    import re as _re
    sub = (args[0] if args else "status").strip().lower()
    path = os.path.abspath(INI_PATH)
    if not os.path.isfile(path):
        print(f"找不到配置文件: {path}")
        return 1
    text = open(path, encoding="utf-8").read()
    if sub == "status":
        en = _re.search(r"(?m)^panel_enabled\s*=\s*(.*)$", text)
        http = _re.search(r"(?m)^panel_allow_http\s*=\s*(.*)$", text)
        adm = _re.search(r"(?m)^admin_hash\s*=\s*(.*)$", text)
        print("panel_enabled =", (en.group(1).strip() if en else "(未设置，默认关闭)"))
        print("panel_allow_http =", (http.group(1).strip() if http else "(未设置，默认仅本机/HTTPS)"))
        print("admin 密码 =", "已设置" if (adm and adm.group(1).strip()) else "未设置")
        return 0
    if sub not in ("on", "off", "http-on", "http-off"):
        print("用法: python3 -m bydkz.cli panel status|on|off|http-on|http-off")
        print("  on/off        开启/关闭 Web 面板（开启后仅允许本机或 HTTPS 反代访问）")
        print("  http-on/off   是否允许非 HTTPS 的远程访问（默认关闭，不建议开）")
        return 1
    def setkey(t: str, k: str, v: str) -> str:
        if _re.search(rf"(?m)^{k}\s*=.*$", t):
            return _re.sub(rf"(?m)^{k}\s*=.*$", f"{k} = {v}", t)
        if "[server]" in t:
            return t.replace("[server]", f"[server]\n{k} = {v}", 1)
        return t + f"\n[server]\n{k} = {v}\n"
    if sub in ("on", "off"):
        text = setkey(text, "panel_enabled", "1" if sub == "on" else "0")
        if sub == "on":
            adm = _re.search(r"(?m)^admin_hash\s*=\s*(\S+)", text)
            if not adm:
                print("提示: 还没有设置面板密码，请先执行 python3 -m bydkz.cli admin <至少6位密码>")
        print("已" + ("开启" if sub == "on" else "关闭") + " Web 面板，请重启服务: systemctl restart bydkz")
    else:
        text = setkey(text, "panel_allow_http", "1" if sub == "http-on" else "0")
        print("已" + ("允许" if sub == "http-on" else "禁止") + " 非 HTTPS 远程访问面板，请重启服务: systemctl restart bydkz")
    open(path, "w", encoding="utf-8").write(text)
    return 0


def amap_cli(args: list[str]) -> int:
    """设置/清除高德 Web 服务 key（写入 bydkz.ini 的 [server] amap_key，仅服务器本机执行）。"""
    import re as _re

    key = (args[0].strip() if args else "")
    if key in ("-h", "--help", "help"):
        print("用法: python3 -m bydkz.cli amap <高德Web服务key>   设置定位页高德 key")
        print("      python3 -m bydkz.cli amap clear              清除（回到免 key 简易地图）")
        print("      python3 -m bydkz.cli amap show               查看当前配置（脱敏）")
        return 0
    path = os.path.abspath(INI_PATH)
    if not os.path.isfile(path):
        print(f"找不到配置文件: {path}")
        return 1
    text = open(path, encoding="utf-8").read()
    if key == "show":
        m = _re.search(r"(?m)^amap_key\s*=\s*(.*)$", text)
        cur = (m.group(1).strip() if m else "")
        print("amap_key = " + (cur[:4] + "…" + cur[-4:] if len(cur) > 10 else ("(未设置)" if not cur else cur)))
        return 0
    if key == "clear":
        key = ""
    if key and not _re.fullmatch(r"[0-9a-fA-F]{32}", key):
        print("高德 key 应为 32 位十六进制字符串，请检查是否复制完整")
        return 1
    if _re.search(r"(?m)^amap_key\s*=.*$", text):
        text = _re.sub(r"(?m)^amap_key\s*=.*$", "amap_key = " + key, text)
    elif "[server]" in text:
        text = text.replace("[server]", "[server]\namap_key = " + key, 1)
    else:
        text += "\n[server]\namap_key = " + key + "\n"
    open(path, "w", encoding="utf-8").write(text)
    print("已" + ("设置 amap_key" if key else "清除 amap_key") + "，请重启服务生效: systemctl restart bydkz")
    return 0


def token_cli(sub: str, args: list[str]) -> int:
    """令牌管理（只能在服务器本机执行，拥有服务器主权即可重置/下发）。"""
    import secrets as _secrets
    from datetime import datetime

    path = os.path.join(os.path.dirname(os.path.abspath(INI_PATH)) or ".", "tokens.json")
    tokens = _load_tokens(path)
    name = args[0].strip() if args else ""
    if sub == "list":
        if not tokens:
            print("(tokens.json 为空，当前回退使用 bydkz.ini 的 sign_key)")
        for t in tokens:
            print(f"{t.get('name','?'):16s} {'启用' if t.get('enabled', True) else '已吊销'}  {t.get('device','') or '-':22s}  {t.get('token','')}  {t.get('created','')}")
        return 0
    if sub == "add":
        if not name:
            print("用法: token add <名称> [设备说明，如 小米15Ultra/车主的手机]")
            return 1
        if any(t.get("name") == name for t in tokens):
            print(f"已存在同名令牌 {name}，请用 token reset {name} 重置")
            return 1
        tok = _secrets.token_hex(16).upper()
        device = " ".join(args[1:]).strip() if len(args) > 1 else ""
        tokens.append({"name": name, "token": tok, "enabled": True, "device": device,
                       "created": datetime.now().strftime("%Y-%m-%d %H:%M")})
        _save_tokens(path, tokens)
        print(f"已为 {name} 生成令牌（请填到该手机的 APK「API 令牌」里，不要外传）:\n{tok}")
        return 0
    if sub == "device":
        if not name or len(args) < 2:
            print("用法: token device <名称> <设备说明>")
            return 1
        found = [t for t in tokens if t.get("name") == name]
        if not found:
            print(f"没有名为 {name} 的令牌")
            return 1
        found[0]["device"] = " ".join(args[1:]).strip()
        _save_tokens(path, tokens)
        print(f"已更新 {name} 的设备说明: {found[0]['device']}")
        return 0
    if sub in ("reset", "revoke", "enable", "rm"):
        if not name:
            print(f"用法: token {sub} <名称>")
            return 1
        found = [t for t in tokens if t.get("name") == name]
        if not found:
            print(f"没有名为 {name} 的令牌")
            return 1
        if sub == "reset":
            tok = _secrets.token_hex(16).upper()
            found[0]["token"] = tok
            found[0]["enabled"] = True
            _save_tokens(path, tokens)
            print(f"已重置 {name} 的令牌（旧令牌立即失效）:\n{tok}")
        elif sub == "revoke":
            found[0]["enabled"] = False
            _save_tokens(path, tokens)
            print(f"已吊销 {name} 的令牌（该手机立即无法访问，可随时 token enable 恢复或 rm 删除）")
        elif sub == "enable":
            found[0]["enabled"] = True
            _save_tokens(path, tokens)
            print(f"已恢复 {name} 的令牌")
        elif sub == "rm":
            tokens = [t for t in tokens if t.get("name") != name]
            _save_tokens(path, tokens)
            print(f"已删除 {name}")
        return 0
    print("用法: token {list|add|reset|revoke|enable|rm|device} [名称] [设备说明]")
    return 1


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]

    if cmd == "init":
        if os.path.exists(INI_PATH):
            print(f"已存在: {INI_PATH}")
            return 1
        with open(INI_PATH, "w", encoding="utf-8") as f:
            f.write(TEMPLATE)
        print(f"已生成配置模板: {INI_PATH}，请填写账号/密码/PIN 后重试")
        return 0

    if cmd == "token":
        return token_cli(rest[0] if rest else "list", rest[1:])

    if cmd == "amap":
        return amap_cli(rest)

    if cmd == "admin":
        return admin_cli(rest)

    if cmd == "panel":
        return panel_cli(rest)

    cfg, sopts = load_config()

    try:
        if cmd == "login":
            c = BydClient(cfg)
            sess = c.login()
            print("登录成功:", {k: (v[:8] + "…" if isinstance(v, str) and len(v) > 12 else v) for k, v in sess.items()})
            cars = c.get_vehicles()
            print(f"车辆数: {len(cars)}")
            for v in cars:
                print(" -", v.get("vin"), v.get("vehicleName") or v.get("modelName") or "", v.get("seriesName") or "")
            return 0

        if cmd == "status":
            c = BydClient(cfg)
            c.login()
            cars = c.get_vehicles()
            vin = sopts["vin"] or cars[0]["vin"]
            data = c.poll_realtime(vin)
            print(json.dumps(data, ensure_ascii=False, indent=2)[:4000])
            return 0

        if cmd == "gps":
            c = BydClient(cfg)
            c.login()
            cars = c.get_vehicles()
            vin = sopts["vin"] or cars[0]["vin"]
            data = c.gps_info(vin)
            print(json.dumps({k: v for k, v in data.items() if k != "raw"}, ensure_ascii=False, indent=2))
            return 0

        if cmd == "track":
            from . import store
            base = os.path.dirname(os.path.abspath(INI_PATH)) or "."
            store.init(base)
            keep_days = int(sopts.get("track_keep_days") or 365)
            sub = (rest[0].strip().lower() if rest else "")
            if sub == "expire":
                st = store.expire_stats(base, keep_days)
                print(f"保留期 {st['keep_days']} 天；超过保留期待处理：{st['positions']} 个定位点、{st['trips']} 条行程"
                      f"（总定位点 {st['total_positions']} 个）")
                if st["positions"]:
                    print("  最早", time.strftime("%Y-%m-%d %H:%M", time.localtime(st["positions_first_ts"])),
                          "最晚", time.strftime("%Y-%m-%d %H:%M", time.localtime(st["positions_last_ts"])))
                print("处理方式: track keep（保留一年） / track export <文件.gpx|.json|.csv>（导出） / track drop --yes（丢弃）")
                return 0
            if sub == "keep":
                days = int(rest[1]) if len(rest) > 1 and rest[1].isdigit() else 365
                r = store.keep_expired(base, extend_days=days, keep_days=keep_days)
                print(f"已保留 {r['kept_positions']} 个定位点、{r['kept_trips']} 条行程，延长 {days} 天"
                      f"（到 {time.strftime('%Y-%m-%d', time.localtime(r['keep_until']))}）")
                return 0
            if sub == "drop":
                if "--yes" not in rest and "-y" not in rest:
                    st = store.expire_stats(base, keep_days)
                    print(f"将删除超过 {keep_days} 天的 {st['positions']} 个定位点、{st['trips']} 条行程（不可恢复）。"
                          f"确认请加 --yes：python3 -m bydkz.cli track drop --yes")
                    return 1
                r = store.drop_expired(base, keep_days=keep_days)
                print(f"已丢弃 {r['dropped_positions']} 个定位点、{r['dropped_trips']} 条行程")
                return 0
            if sub == "export":
                if len(rest) > 1:
                    out = rest[1]
                    fmt = "gpx" if out.lower().endswith(".gpx") else ("csv" if out.lower().endswith(".csv") else "json")
                    data, _name, _ct = store.export_bytes(base, fmt)
                    with open(out, "wb") as f:
                        f.write(data)
                    print(f"已导出 {len(data)} 字节到 {out}")
                else:
                    data, _name, _ct = store.export_bytes(base, "json")
                    print("用法: python3 -m bydkz.cli track export <文件.json|.gpx|.csv>；下面直接输出 JSON（前 4000 字节）：")
                    print(data.decode("utf-8")[:4000])
                return 0
            days = int(rest[0]) if rest and rest[0].isdigit() else 7
            trips = store.derive_trips(store.positions_since(base, int(time.time()) - days * 86400))
            print(f"最近 {days} 天本地行程: {len(trips)} 次")
            for t in trips[-10:][::-1]:
                st = time.strftime("%m-%d %H:%M", time.localtime(t["start_ts"]))
                et = time.strftime("%H:%M", time.localtime(t["end_ts"]))
                print(f"  {st}–{et}  {t['distance_km']:.1f} km  {t['duration_min']} 分钟  {t['point_count']} 个点")
            return 0

        if cmd == "web":
            what = (rest[0].strip().lower() if rest else "gps1")
            base_url = (sopts.get("public_url") or "").strip()
            if not base_url:
                h = sopts.get("host") or "127.0.0.1"
                if h in ("0.0.0.0", "::"):
                    h = "127.0.0.1"
                base_url = f"http://{h}:{sopts.get('port') or 8889}"
            base_url = base_url.rstrip("/")
            if what in ("panel", "web"):
                print(f"面板地址: {base_url}/panel （需管理密码；仅本机/SSH 隧道或 HTTPS 反代可访问）")
                print("SSH 隧道: ssh -L 8889:127.0.0.1:8889 root@<主机> 后打开 http://127.0.0.1:8889/panel")
                return 0
            tok = ""
            for t in sopts.get("tokens") or []:
                if t.get("enabled", True) and t.get("token"):
                    tok = t["token"]
                    break
            tok = tok or sopts.get("sign_key", "")
            if not tok:
                print("服务端未配置令牌")
                return 1
            ts = str(int(time.time()))
            n = secrets.token_hex(8)
            sign = hmac.new(tok.encode("utf-8"), f"{what}|{ts}|{n}".encode("utf-8"), hashlib.sha256).hexdigest()
            print(f"{base_url}/byd?id={what}&ts={ts}&n={n}&sign={sign}")
            print("（链接 120 秒内有效且只能用一次；过期后重新执行本命令）")
            return 0

        if cmd == "verify":
            c = BydClient(cfg)
            c.login()
            cars = c.get_vehicles()
            vin = sopts["vin"] or cars[0]["vin"]
            print(c.verify_pin(vin))
            return 0

        if cmd == "ctrl":
            if not rest:
                print("用法: ctrl <commandType> [params_json]")
                return 1
            command = rest[0]
            params = json.loads(rest[1]) if len(rest) > 1 else None
            c = BydClient(cfg)
            c.login()
            cars = c.get_vehicles()
            vin = sopts["vin"] or cars[0]["vin"]
            print(json.dumps(c.remote_control(vin, command, params), ensure_ascii=False, indent=2))
            return 0

        if cmd == "raw":
            if len(rest) < 2:
                print("用法: raw <endpoint> <inner_json>")
                return 1
            c = BydClient(cfg)
            c.login()
            inner = json.loads(rest[1])
            outer, ck = c._token_envelope(inner, inner.get("vin"))
            print(json.dumps(c._post(rest[0], outer), ensure_ascii=False, indent=2))
            return 0

        if cmd == "serve":
            gw = Gateway(cfg, vin=sopts["vin"], sign_mode=sopts["sign_mode"], sign_key=sopts["sign_key"],
                         allowed_ips=sopts.get("allowed_ips", ""), allow_raw=sopts.get("allow_raw", False),
                         arm_seconds=sopts.get("arm_seconds", 120), tokens=sopts.get("tokens", []),
                         amap_key=sopts.get("amap_key", ""), opts=sopts,
                         base_dir=os.path.dirname(os.path.abspath(INI_PATH)) or ".",
                         admin_hash=sopts.get("admin_hash", ""), panel_secret=sopts.get("panel_secret", ""),
                         panel_enabled=sopts.get("panel_enabled", False),
                         panel_allow_http=sopts.get("panel_allow_http", False))
            serve(gw, host=sopts["host"], port=sopts["port"])
            return 0

        print(f"未知命令: {cmd}")
        return 1
    except BydError as exc:
        print("失败:", exc, f"(code={exc.code})")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
