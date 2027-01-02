"""服务端 Web 面板：/panel（登录后可用）。

安全设计：
  - 只监听在服务端同端口（默认 127.0.0.1:8889，经反代或 SSH 隧道访问）；
  - 管理员密码以 PBKDF2-HMAC-SHA256 哈希存在 bydkz.ini（`python3 -m bydkz.cli admin <密码>` 设置）；
  - 登录后下发 HMAC 签名的 HttpOnly Cookie（含过期时间 + CSRF token），所有写操作校验 CSRF；
  - 不展示完整令牌/高德 key（脱敏）。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import secrets
import time
import urllib.parse

from . import store

COOKIE_NAME = "bydkz_panel"
SESSION_TTL = 12 * 3600


# ---------------------------------------------------------------- 密码 / 会话

def hash_password(pwd: str, iters: int = 120000) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", pwd.encode("utf-8"), bytes.fromhex(salt), iters)
    return f"pbkdf2${iters}${salt}${dk.hex()}"


def verify_password(pwd: str, stored: str) -> bool:
    try:
        algo, iters, salt, want = stored.split("$", 3)
        if algo != "pbkdf2":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", pwd.encode("utf-8"), bytes.fromhex(salt), int(iters))
        return hmac.compare_digest(dk.hex(), want)
    except Exception:  # noqa: BLE001
        return False


def make_cookie(secret: str) -> tuple[str, str]:
    """返回 (cookie 值, csrf)。"""
    exp = int(time.time()) + SESSION_TTL
    csrf = secrets.token_hex(12)
    payload = f"admin|{exp}|{csrf}"
    b = base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")
    sig = hmac.new(secret.encode(), b.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{b}.{sig}", csrf


def parse_cookie(secret: str, raw: str) -> str | None:
    """校验 cookie，返回 csrf；无效返回 None。"""
    if not raw or "." not in raw or not secret:
        return None
    b, sig = raw.rsplit(".", 1)
    want = hmac.new(secret.encode(), b.encode(), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(want, sig):
        return None
    try:
        pad = "=" * (-len(b) % 4)
        payload = base64.urlsafe_b64decode(b + pad).decode()
        parts = payload.split("|")
        if len(parts) != 3 or parts[0] != "admin":
            return None
        if int(parts[1]) < int(time.time()):
            return None
        return parts[2]
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------- 工具

def _e(v) -> str:
    return html.escape(str(v if v is not None else ""))


def _mask(s: str, keep: int = 4) -> str:
    s = str(s or "")
    if len(s) <= keep * 2:
        return "••••" if s else ""
    return s[:keep] + "…" + s[-keep:]


def _ts(t, fmt="%m-%d %H:%M") -> str:
    try:
        t = int(t)
        if t <= 0:
            return "--"
        return time.strftime(fmt, time.gmtime(t + 8 * 3600))
    except Exception:  # noqa: BLE001
        return "--"


_CSS = """
*{box-sizing:border-box}
body{margin:0;background:#f4f1fb;color:#1f1b2e;font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;font-size:14px}
a{color:#5b3df5;text-decoration:none}
.top{background:#fff;border-bottom:1px solid #e9e4f7;position:sticky;top:0;z-index:10}
.top-in{max-width:1080px;margin:0 auto;padding:10px 16px;display:flex;align-items:center;gap:14px;flex-wrap:wrap}
.brand{font-weight:800;font-size:17px;color:#1f1b2e;display:flex;align-items:center;gap:8px}
.brand i{width:26px;height:26px;border-radius:8px;background:#0a0a0a;color:#fff;display:grid;place-items:center;font-style:normal;font-size:13px}
.nav{display:flex;gap:6px;flex-wrap:wrap;flex:1}
.nav a{padding:6px 12px;border-radius:10px;color:#6e6985;font-weight:600}
.nav a.on{background:#efeaff;color:#5b3df5}
.nav a:hover{color:#5b3df5}
.wrap{max-width:1080px;margin:0 auto;padding:16px}
.hero{background:linear-gradient(135deg,#6a4df0,#8f7bff);color:#fff;border-radius:18px;padding:16px 18px;margin-bottom:14px;box-shadow:0 8px 20px rgba(106,77,240,.22)}
.hero h1{margin:0;font-size:20px}
.hero p{margin:4px 0 0;font-size:12px;opacity:.92}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.card{background:#fff;border-radius:16px;padding:14px;box-shadow:0 2px 8px rgba(31,27,46,.05)}
.card h3{margin:0 0 8px;font-size:14px;color:#5b3df5}
.big{font-size:22px;font-weight:800;color:#5b3df5}
.muted{color:#8b86a3;font-size:12px}
.row{display:flex;justify-content:space-between;gap:10px;padding:8px 0;border-bottom:1px solid #f0edf8}
.row:last-child{border-bottom:none}
.row span{color:#6e6985}.row b{text-align:right;word-break:break-all}
.btns{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}
button,.btn{appearance:none;border:0;border-radius:12px;padding:10px 12px;font-size:14px;font-weight:600;cursor:pointer;background:#fff;color:#5b3df5;box-shadow:0 2px 8px rgba(31,27,46,.06);text-decoration:none;display:inline-block;text-align:center}
button.primary,.btn.primary{background:linear-gradient(135deg,#6a4df0,#8f7bff);color:#fff}
button:active{transform:scale(.98)}
input[type=password],input[type=text]{width:100%;padding:12px 14px;border-radius:12px;border:1px solid #ddd6f3;font-size:15px;outline:none}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:8px 6px;border-bottom:1px solid #f0edf8;text-align:left}
th{color:#8b86a3;font-weight:600}
.map{display:block;border-radius:16px;overflow:hidden;background:#e8e6f0;box-shadow:0 2px 8px rgba(31,27,46,.06)}
.map img{display:block;width:100%;height:auto}
.tilemap{position:relative;display:block;width:100%;aspect-ratio:1/1;border-radius:16px;overflow:hidden;background:#e8e6f0}
.tilegrid{position:absolute;inset:0;display:grid;width:100%;height:100%}
.tilegrid img{width:100%;height:100%;object-fit:cover;display:block}
.tracksvg{position:absolute;inset:0;width:100%;height:100%;pointer-events:none}
.pin{position:absolute;width:16px;height:16px;margin:-8px 0 0 -8px;border-radius:50%;background:#6A4DF0;border:3px solid #fff;box-shadow:0 0 0 6px rgba(106,77,240,.25)}
.msg{padding:10px 14px;border-radius:12px;margin-bottom:12px;background:#e8f7ef;color:#1f7a52;font-weight:600}
.err{padding:10px 14px;border-radius:12px;margin-bottom:12px;background:#fdeaea;color:#c0392b;font-weight:600}
.login{max-width:360px;margin:12vh auto;padding:24px;background:#fff;border-radius:18px;box-shadow:0 12px 30px rgba(31,27,46,.1)}
.login h1{font-size:20px;margin:0 0 4px}
.tag{display:inline-block;padding:2px 8px;border-radius:999px;font-size:11px;background:#efeaff;color:#5b3df5;font-weight:600}
.tag.off{background:#f1f0f5;color:#8b86a3}
@media(max-width:820px){.grid{grid-template-columns:1fr 1fr}.grid2{grid-template-columns:1fr}.btns{grid-template-columns:1fr 1fr}}
"""


def _layout(title: str, active: str, body: str, csrf: str = "") -> str:
    nav = [("home", "概览"), ("control", "控车"), ("track", "位置/轨迹"), ("devices", "设备管理"), ("system", "系统")]
    links = "".join(
        f'<a class="{"on" if k == active else ""}" href="/panel/{k}">{v}</a>' for k, v in nav
    )
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_e(title)} · BYD远程</title><style>{_CSS}</style></head><body>
<div class="top"><div class="top-in">
  <a class="brand" href="/panel/home"><i>宋</i>BYD远程 面板</a>
  <div class="nav">{links}</div>
  <a class="muted" href="/panel/logout">退出</a>
</div></div>
<div class="wrap">{body}</div>
</body></html>"""


def login_page(msg: str = "") -> str:
    err = f'<div class="err">{_e(msg)}</div>' if msg else ""
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>登录 · BYD远程</title><style>{_CSS}</style></head><body>
<div class="login">
  <h1>BYD远程 面板</h1>
  <p class="muted">请输入管理密码（在服务器执行 <code>python3 -m bydkz.cli admin &lt;密码&gt;</code> 设置）</p>
  {err}
  <form method="post" action="/panel/login">
    <input type="password" name="password" placeholder="管理密码" autofocus>
    <button class="primary" style="width:100%;margin-top:12px">登录</button>
  </form>
</div></body></html>"""


def no_admin_page() -> str:
    body = """<div class="login">
    <h1>面板尚未初始化</h1>
    <p class="muted">请在服务器上执行（仅本机 root 可操作）：</p>
    <p><code>cd /opt/bydkz &amp;&amp; python3 -m bydkz.cli admin &lt;你的管理密码&gt;</code></p>
    <p class="muted">然后重启服务 <code>systemctl restart bydkz</code> 并刷新本页。</p>
    </div>"""
    return f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>面板未初始化</title><style>{_CSS}</style></head><body>{body}</body></html>'


# ---------------------------------------------------------------- 各页面

def _safe(fn, default=None):
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001
        return default if default is not None else {"__err": str(exc)}


def _status_dict(gw) -> dict:
    try:
        return gw.cmd_status()
    except Exception:  # noqa: BLE001
        return {}


def page_home(ctx: dict, csrf: str, msg: str = "", err: str = "") -> str:
    gw = ctx["gw"]
    base_dir = ctx["base_dir"]
    st = _status_dict(gw)
    meta = _safe(gw.vehicle_meta, {}) or {}
    pos = store.list_positions(base_dir, 1)
    stats = store.stats(base_dir)
    battery = st.get("elecPercent", "--")
    ev_end = st.get("evEndurance") or st.get("enduranceMileage") or "--"
    charging = str(st.get("smallUiSmartChargeTips") or "").strip() or ("充电中" if str(st.get("chargeState")) == "1" else "未充电")
    online = "在线" if str(st.get("onlineStatus")) == "1" else "离线"
    lock = {1: "已解锁", 2: "已上锁"}.get(int(st.get("leftFrontDoorLock", 0) or 0), "未知")
    last_pos = f"{pos[0]['lat']:.5f}, {pos[0]['lon']:.5f}" if pos else "--"
    last_pos_ts = _ts(pos[0]["ts"]) if pos else "--"
    body = f"""
<div class="hero"><h1>{_e(meta.get('model') or 'BYD远程')}</h1>
<p>{_e(meta.get('plate') or '')} · VIN {_e(meta.get('vin') or ctx['opts'].get('vin') or '')} · {online} · {_e(charging)}</p></div>
{f'<div class="msg">{_e(msg)}</div>' if msg else ''}{f'<div class="err">{_e(err)}</div>' if err else ''}
<div class="grid">
  <div class="card"><div class="muted">剩余电量</div><div class="big">{_e(battery)}%</div><div class="muted">纯电续航 {_e(ev_end)} km · 车门 {_e(lock)}</div></div>
  <div class="card"><div class="muted">最近位置</div><div class="big" style="font-size:16px">{_e(last_pos)}</div><div class="muted">{_e(last_pos_ts)} · <a href="/panel/track">查看地图</a></div></div>
  <div class="card"><div class="muted">轨迹库</div><div class="big">{stats.get('positions', 0)}</div><div class="muted">个定位点 · {stats.get('trips', 0)} 条行程 · {round(stats.get('db_bytes', 0)/1024, 1)} KB</div></div>
</div>
<div style="height:12px"></div>
<div class="grid2">
  <div class="card"><h3>车辆信息</h3>
    {_row('车型', meta.get('model') or '--')}{_row('车系', meta.get('series') or '--')}{_row('配置', meta.get('trim') or '--')}{_row('颜色', meta.get('color') or '--')}{_row('车牌', meta.get('plate') or '--')}{_row('VIN', meta.get('vin') or '--')}
  </div>
  <div class="card"><h3>快捷操作</h3>
    <div class="btns" style="grid-template-columns:1fr 1fr">
      <form method="post" action="/panel/action"><input type="hidden" name="csrf" value="{_e(csrf)}"><input type="hidden" name="cmd" value="jscm"><button style="width:100%">🔓 解锁</button></form>
      <form method="post" action="/panel/action"><input type="hidden" name="csrf" value="{_e(csrf)}"><input type="hidden" name="cmd" value="sdcm"><button style="width:100%">🔒 锁车</button></form>
      <form method="post" action="/panel/action"><input type="hidden" name="csrf" value="{_e(csrf)}"><input type="hidden" name="cmd" value="clsd"><button style="width:100%">✨ 仅双闪</button></form>
      <form method="post" action="/panel/action"><input type="hidden" name="csrf" value="{_e(csrf)}"><input type="hidden" name="cmd" value="gps"><button style="width:100%">📍 刷新定位</button></form>
    </div>
    <p class="muted" style="margin:10px 0 0">更多功能见顶部「控车 / 位置·轨迹 / 设备管理」。</p>
  </div>
</div>"""
    return _layout("概览", "home", body, csrf)


def _row(k, v) -> str:
    return f'<div class="row"><span>{_e(k)}</span><b>{_e(v)}</b></div>'


def page_control(ctx: dict, csrf: str, msg: str = "", err: str = "") -> str:
    groups = [
        ("基础车控", [("jscm", "🔓 车辆解锁"), ("jssd", "🔋 解锁上电"), ("sdcm", "🔒 车辆锁车"), ("sdmd", "📣 闪灯鸣笛"),
                    ("clsd", "✨ 仅双闪"), ("cctq", "🪟 车窗透气"), ("gbcc", "🧹 一键关窗"), ("hbxk", "📦 打开后备箱"), ("hbxg", "📦 关闭后备箱")]),
        ("空调与座椅", [("ktdk9", "❄ 开空调(25℃)"), ("ktgb", "⏻ 熄火/关空调"), ("ztfk", "🌀 主驾通风"), ("ztfg", "⭕ 关主驾通风"),
                     ("zjrk", "🔥 主驾加热"), ("zjrg", "❄ 关主驾加热"), ("ftfk", "🌀 副驾通风"), ("ftfg", "⭕ 关副驾通风"),
                     ("fjrk", "🔥 副驾加热"), ("fjrg", "❄ 关副驾加热")]),
    ]
    html_parts = []
    for title, items in groups:
        btns = "".join(
            f'<form method="post" action="/panel/action"><input type="hidden" name="csrf" value="{_e(csrf)}">'
            f'<input type="hidden" name="cmd" value="{_e(c)}"><button style="width:100%">{_e(label)}</button></form>'
            for c, label in items
        )
        html_parts.append(f'<div class="card" style="margin-bottom:12px"><h3>{_e(title)}</h3><div class="btns">{btns}</div></div>')
    body = f"""{f'<div class="msg">{_e(msg)}</div>' if msg else ''}{f'<div class="err">{_e(err)}</div>' if err else ''}
<p class="muted">点按立即下发（面板为本机管理通道，不再重复 arm 二次确认）；控车结果会显示在顶部。</p>
{''.join(html_parts)}"""
    return _layout("控车", "control", body, csrf)


def page_track(ctx: dict, csrf: str, msg: str = "", err: str = "") -> str:
    gw = ctx["gw"]
    base_dir = ctx["base_dir"]
    from . import geo

    positions = store.list_positions(base_dir, 30)
    trips = store.list_trips(base_dir, 50)

    gps = None
    fresh = positions and (int(time.time()) - int(positions[0]["ts"]) < 600)
    if ctx["query"].get("refresh") or not fresh:
        gps = _safe(gw.cmd_gps, {}) or {}
        lat, lon = gps.get("latitude"), gps.get("longitude")
        if lat is not None and lon is not None and not gps.get("__err"):
            store.record_position(base_dir, ctx["opts"].get("vin") or "", lat, lon, gps.get("gpsTimeStamp"), "panel")
            positions = store.list_positions(base_dir, 30)
    if gps is None and positions:
        lat, lon = positions[0]["lat"], positions[0]["lon"]
        gps = {"latitude": lat, "longitude": lon, "gpsTimeStamp": positions[0].get("gps_ts")}
    gps = gps or {}

    lat, lon = gps.get("latitude"), gps.get("longitude")
    key = getattr(gw, "amap_key", "") or ""
    address, png, osm = "", b"", None
    if lat is not None and lon is not None:
        try:
            lat_f, lon_f = float(lat), float(lon)
            has_fix = lat_f != 0 or lon_f != 0
        except (TypeError, ValueError):
            has_fix = False
            lat_f = lon_f = 0.0
        if has_fix:
            osm = _safe(lambda: geo.osm_fallback_tiles(lat_f, lon_f), None)
            if key:
                rg = _safe(lambda: geo.amap_regeo(lat_f, lon_f, key), {}) or {}
                address = rg.get("address", "") if isinstance(rg, dict) else ""
                png = _safe(lambda: geo.amap_static_png(lat_f, lon_f, key), b"") or b""
        uri = geo.amap_uri(lat, lon, "我的车") if has_fix else ""
    else:
        has_fix, uri = False, ""

    left = ""
    if osm and osm.get("ok"):
        span = int(osm.get("span") or 3)
        cells = "".join(
            f'<img src="data:image/png;base64,{t["b64"]}" style="grid-column:{int(t.get("dx", 0)) + 2};grid-row:{int(t.get("dy", 0)) + 2}" alt="">'
            for t in osm["tiles"] if t.get("b64")
        )
        left = (f'<a class="tilemap" href="{_e(uri)}" target="_blank"><div class="tilegrid" style="grid-template-columns:repeat({span},1fr);grid-template-rows:repeat({span},1fr)">{cells}</div>'
                f'<div class="pin" style="left:{osm.get("left_pct", 50)}%;top:{osm.get("top_pct", 50)}%"></div></a>'
                '<div class="muted" style="margin-top:6px">免 key 简易地图 © OpenStreetMap · © CARTO</div>')
    else:
        left = '<div class="muted">暂无免 key 地图（未定位或瓦片服务不可用）</div>'

    if png:
        import base64 as _b64
        right = (f'<a class="map" href="{_e(uri)}" target="_blank"><img src="data:image/png;base64,{_b64.b64encode(png).decode()}" alt="高德地图"></a>'
                 f'<div class="muted" style="margin-top:6px">高德地图 · {_e(address or "未解析到地址")}</div>')
    elif key:
        right = f'<div class="muted">高德地图加载失败；地址：{_e(address or "--")}</div>'
    else:
        right = '<div class="muted">未配置高德 key：服务器执行 <code>python3 -m bydkz.cli amap &lt;key&gt;</code> 后显示高德地图与中文地址。</div>'

    pos_rows = "".join(
        f'<tr><td>{_ts(p["ts"])}</td><td>{p["lat"]:.6f}</td><td>{p["lon"]:.6f}</td><td>{_ts(p.get("gps_ts") or 0, "%m-%d %H:%M:%S")}</td><td>{_e(p.get("source") or "")}</td></tr>'
        for p in positions
    ) or '<tr><td colspan="5" class="muted">暂无定位记录</td></tr>'

    trip_rows = "".join(
        f'<tr><td>{_e(t.get("day") or "--")}</td><td>{_e(t.get("start_time") or "--")}</td><td>{_e(t.get("end_time") or "--")}</td>'
        f'<td>{_e(t.get("distance_km") if t.get("distance_km") is not None else "--")}</td><td>{_e(t.get("duration_min") if t.get("duration_min") is not None else "--")}</td></tr>'
        for t in trips
    ) or '<tr><td colspan="5" class="muted">暂无行程记录（行程接口可能为空或账号无行程权限）</td></tr>'

    # ---- 本地自动记录的轨迹（tracker）----
    from . import tracker as _tracker
    from .status_html import _osm_track_html
    tv = _safe(lambda: _tracker.build_track_view(gw, gps), {}) or {}
    tst = _safe(lambda: gw.tracker.status(), {}) if getattr(gw, "tracker", None) else {}
    state_txt = {"moving": "行驶中", "parked": "停车观察", "sleep": "休眠（等外部请求唤醒）",
                 "capped": "已达今日上限", "idle": "空闲"}.get(tst.get("state"), tst.get("state") or "未启用")
    sm = tv.get("summary") or {}
    auto_rows = "".join(
        f'<tr><td>{_ts(t.get("start_ts"))}</td><td>{_ts(t.get("end_ts"), "%H:%M")}</td>'
        f'<td>{float(t.get("distance_km") or 0):.1f}</td><td>{int(t.get("duration_min") or 0)}</td><td>{int(t.get("point_count") or 0)}</td></tr>'
        for t in (tv.get("trips") or [])[:15]
    ) or '<tr><td colspan="5" class="muted">暂无本地行程（行驶时自动记录，停稳 30 分钟后休眠）</td></tr>'
    tmap_left, tmap_right = "", ""
    if tv.get("map_ok"):
        if tv.get("osm") and tv["osm"].get("ok"):
            tmap_left = _osm_track_html(tv["osm"], uri, "最近行程轨迹（绿点起点 / 红点终点）")
        else:
            tmap_left = '<div class="muted">免 key 地图不可用</div>'
        if tv.get("amap_png_b64"):
            tmap_right = (f'<a class="map" href="{_e(uri)}" target="_blank"><img src="data:image/png;base64,{tv["amap_png_b64"]}" alt="轨迹地图"></a>'
                          '<div class="muted" style="margin-top:6px">高德地图 · 最近行程轨迹（绿点起点 / 红点终点）</div>')
        else:
            tmap_right = '<div class="muted">未配置高德 key 或高德轨迹图加载失败</div>'
    track_section = ""
    if tv.get("map_ok"):
        track_section = f"""
<div style="height:12px"></div>
<div class="grid2">
  <div class="card"><h3>最近行程轨迹 · 免 key 地图</h3>{tmap_left}</div>
  <div class="card"><h3>最近行程轨迹 · 高德地图</h3>{tmap_right}</div>
</div>"""
    tracker_card = f"""
<div style="height:12px"></div>
<div class="card"><h3>本地轨迹（自动记录）</h3>
  <div class="muted">记录器：{_e(state_txt)} · 今日 {int(sm.get('today_count') or 0)} 次 / {float(sm.get('today_km') or 0):.1f} km / {int(sm.get('today_min') or 0)} 分钟 · 今日定位请求 {int(tst.get('polls_today') or 0)}/{int(tst.get('daily_max') or 0)} 次</div>
  {track_section}
  <div style="height:10px"></div>
  <table><tr><th>开始</th><th>结束</th><th>里程 km</th><th>时长 min</th><th>点数</th></tr>{auto_rows}</table>
  <div class="muted" style="margin-top:6px">行驶中每 {int(tst.get('moving_interval') or 30)}s 记录一次；停车后降到每 {int(tst.get('parked_interval') or 300)}s；停稳 {int(tst.get('park_after') or 1800)}s 后休眠不再请求，打开轨迹页/车况/控车会唤醒。</div>
</div>"""

    exp = _safe(lambda: store.expire_stats(base_dir, int(ctx["opts"].get("track_keep_days") or 365)), {}) or {}
    exp_card = ""
    if int(exp.get("positions") or 0) or int(exp.get("trips") or 0):
        exp_card = f"""
<div class="card" style="margin-bottom:12px;border:1px solid #f3d38a;background:#fffaf0">
  <h3>⏳ 超过 {int(exp.get('keep_days') or 365)} 天的轨迹数据待处理</h3>
  <div class="muted">{int(exp.get('positions') or 0)} 个定位点、{int(exp.get('trips') or 0)} 条行程（最早 {_ts(exp.get('positions_first_ts') or 0, '%Y-%m-%d')}）。超过保留期的数据不会自动删除，请选择：</div>
  <div style="display:flex;gap:10px;margin-top:10px;flex-wrap:wrap">
    <form method="post" action="/panel/action"><input type="hidden" name="csrf" value="{_e(csrf)}"><input type="hidden" name="cmd" value="retain_keep"><button class="primary">保留一年</button></form>
    <a class="btn" href="/panel/export?fmt=gpx">导出 GPX</a>
    <a class="btn" href="/panel/export?fmt=json">导出 JSON</a>
    <a class="btn" href="/panel/export?fmt=csv">导出 CSV</a>
    <form method="post" action="/panel/action"><input type="hidden" name="csrf" value="{_e(csrf)}"><input type="hidden" name="cmd" value="retain_drop"><button>丢弃</button></form>
  </div>
</div>"""

    body = f"""{f'<div class="msg">{_e(msg)}</div>' if msg else ''}{f'<div class="err">{_e(err)}</div>' if err else ''}{exp_card}
<div class="hero"><h1>车辆位置</h1><p>{_e(address or ('已定位' if has_fix else '暂无定位'))} · 更新 {_ts(gps.get('gpsTimeStamp') or 0, '%m-%d %H:%M:%S')}</p></div>
<div class="grid2">
  <div class="card"><h3>免 key 简易地图</h3>{left}</div>
  <div class="card"><h3>高德地图</h3>{right}</div>
</div>
<div style="height:12px"></div>
<div class="card">
  <div class="row"><span>坐标</span><b>{f'{lat_f:.6f}, {lon_f:.6f}' if has_fix else '--'}</b></div>
  <div class="row"><span>GPS 时间</span><b>{_ts(gps.get('gpsTimeStamp') or 0, '%m-%d %H:%M:%S')}</b></div>
  <div style="display:flex;gap:10px;margin-top:10px;flex-wrap:wrap">
    <a class="btn primary" href="/panel/track?refresh=1">📍 刷新定位</a>
    {f'<a class="btn" href="{_e(uri)}" target="_blank">在高德地图打开</a>' if uri else ''}
    <form method="post" action="/panel/action"><input type="hidden" name="csrf" value="{_e(csrf)}"><input type="hidden" name="cmd" value="trips"><button>🚗 拉取行程报表</button></form>
  </div>
</div>{tracker_card}
<div style="height:12px"></div>
<div class="card"><h3>定位历史（最近 30 条，仅本机保存）</h3>
<table><tr><th>记录时间</th><th>纬度</th><th>经度</th><th>车端 GPS 时间</th><th>来源</th></tr>{pos_rows}</table></div>
<div style="height:12px"></div>
<div class="card"><h3>行程记录（比亚迪云端报表）</h3>
<table><tr><th>日期</th><th>开始</th><th>结束</th><th>里程 km</th><th>时长 min</th></tr>{trip_rows}</table></div>"""
    return _layout("位置/轨迹", "track", body, csrf)


def page_devices(ctx: dict, csrf: str, msg: str = "", err: str = "") -> str:
    gw = ctx["gw"]
    cfg = ctx["cfg"]
    opts = ctx["opts"]
    tokens = []
    for t in gw.tokens:
        tokens.append({
            "name": t.get("name", "?"),
            "device": t.get("device") or t.get("note") or "",
            "enabled": t.get("enabled", True),
            "created": t.get("created", ""),
            "token": _mask(t.get("token", "")),
        })
    if not tokens and gw.sign_key:
        tokens.append({"name": "default(sign_key)", "device": "", "enabled": True, "created": "", "token": _mask(gw.sign_key)})
    tok_rows = "".join(
        f'<tr><td>{_e(t["name"])}</td><td>{_e(t["device"] or "--")}</td>'
        f'<td><span class="tag{"" if t["enabled"] else " off"}">{"启用" if t["enabled"] else "已吊销"}</span></td>'
        f'<td>{_e(t["created"] or "--")}</td><td><code>{_e(t["token"])}</code></td></tr>'
        for t in tokens
    ) or '<tr><td colspan="5" class="muted">暂无令牌</td></tr>'

    body = f"""<div class="card" style="margin-bottom:12px"><h3>已授权令牌（{len(tokens)} 个）</h3>
<table><tr><th>名称</th><th>设备说明</th><th>状态</th><th>创建时间</th><th>令牌(脱敏)</th></tr>{tok_rows}</table>
<p class="muted" style="margin-top:10px">在服务器本机管理：<code>python3 -m bydkz.cli token add &lt;名称&gt; [设备说明]</code> ·
<code>token reset/revoke/enable/rm &lt;名称&gt;</code> · <code>token list</code>。令牌明文只存在服务器 tokens.json，面板仅显示脱敏值。</p></div>

<div class="grid2">
  <div class="card"><h3>本服务器虚拟设备（登录比亚迪云时的手机指纹）</h3>
    {_row('设备名 devicename', cfg.device_name or '--')}
    {_row('品牌 mobileBrand', cfg.mobile_brand)}
    {_row('型号 mobileModel', cfg.mobile_model)}
    {_row('IMEI MD5', _mask(cfg.imei_md5, 6))}
    {_row('Android 版本', cfg.os_version)}
    {_row('网络', f'{cfg.network_operator} / {cfg.network_type}')}
    {_row('tboxVersion', cfg.tbox_version)}
    {_row('app 内部版本', cfg.cn_app_inner_version)}
    {_row('车系 autoType', cfg.auto_type)}
  </div>
  <div class="card"><h3>账号与车辆</h3>
    {_row('账号类型', '车主本人' if cfg.is_owner else '授权账号（非车主）')}
    {_row('目标品牌', {'1': '王朝', '2': '海洋', '3': '腾势', '4': '仰望', '5': '方程豹'}.get(str(cfg.target_brand), str(cfg.target_brand)))}
    {_row('VIN', opts.get('vin') or '--')}
    {_row('签名模式', opts.get('sign_mode', '--'))}
    {_row('面板登录', '已登录（管理员）')}
    <p class="muted" style="margin-top:10px">修改虚拟设备指纹：编辑服务器 <code>bydkz.ini</code> 的 <code>[byd] devicename / mobile_brand / mobile_model / imei_md5</code> 后重启服务。</p>
  </div>
</div>"""
    return _layout("设备管理", "devices", body, csrf)


def page_system(ctx: dict, csrf: str, msg: str = "", err: str = "") -> str:
    opts = ctx["opts"]
    base_dir = ctx["base_dir"]
    stats = store.stats(base_dir)
    log_path = os.path.join(base_dir, "bydkz_access.log")
    tail = []
    try:
        if os.path.isfile(log_path):
            with open(log_path, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - 4000))
                data = f.read().decode("utf-8", "replace").replace("\x00", "")
                tail = [ln for ln in data.splitlines() if ln.strip()][-15:]
    except Exception:  # noqa: BLE001
        tail = []
    log_html = "<br>".join(_e(x[:160]) for x in tail) or "（暂无日志）"
    amap = getattr(ctx["gw"], "amap_key", "") or ""
    body = f"""<div class="grid2">
  <div class="card"><h3>服务配置</h3>
    {_row('监听', f"{opts.get('host')}:{opts.get('port')}")}
    {_row('sign_mode', opts.get('sign_mode'))}
    {_row('arm_seconds', opts.get('arm_seconds'))}
    {_row('allowed_ips', opts.get('allowed_ips') or '（不限）')}
    {_row('高德 key', _mask(amap) if amap else '未配置（使用免 key 简易地图）')}
    {_row('令牌数量', len(ctx['gw'].tokens))}
  </div>
  <div class="card"><h3>本地轨迹库</h3>
    {_row('定位点', stats.get('positions', 0))}
    {_row('行程', stats.get('trips', 0))}
    {_row('数据库大小', f"{round(stats.get('db_bytes', 0)/1024, 1)} KB")}
    {_row('最早定位', _ts(stats.get('first_ts') or 0))}
    {_row('最近定位', _ts(stats.get('last_ts') or 0))}
    <p class="muted" style="margin-top:10px">track.db 位于服务器 bydkz 目录，权限 0600，仅 root 可读；位置默认保留 365 天、行程 730 天。</p>
  </div>
</div>
<div style="height:12px"></div>
<div class="card"><h3>访问日志（最近 15 行）</h3><div class="muted" style="font-family:monospace;line-height:1.8;word-break:break-all">{log_html}</div></div>"""
    return _layout("系统", "system", body, csrf)
