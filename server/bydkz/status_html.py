"""ssck1：把实时车况 JSON 渲染成适合手机 WebView 的 HTML 页面。

字段含义对齐 exe 内置逻辑、pybyd 模型（models/realtime.py）与官方车况字段：
  - 门锁 leftFrontDoorLock 等: 1=已解锁, 2=已上锁, 0=未知
  - 车门 leftFrontDoor 等: 0=关闭, 1=打开
  - 车窗/天窗: 1=关闭, 2=打开；开度 ccyhgcl 等: 0=全关
  - 告警类: 0=正常, >0=告警, -1=未知/不可用
"""

from __future__ import annotations

import html as _html
import re
import time

_LOCK_TXT = {0: "未知", 1: "已解锁", 2: "已上锁"}
_WIN_TXT = {0: "未知", 1: "关闭", 2: "打开"}
_DOOR_TXT = {0: "关闭", 1: "打开"}
_GEAR_TXT = {1: "已熄火", 2: "启动中", 3: "已上电"}
_GEAR2_TXT = {0: "已熄火", 2: "已上电"}

_CSS = """
*{box-sizing:border-box}
body{margin:0;background:#f4f1fb;font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;color:#1f1b2e}
.wrap{padding:16px 14px 28px}
.hero{background:linear-gradient(135deg,#6a4df0,#8f7bff);color:#fff;border-radius:18px;padding:16px 18px;margin-bottom:14px;box-shadow:0 8px 20px rgba(106,77,240,.25)}
.hero-t{font-size:20px;font-weight:700}
.hero-s{font-size:12px;opacity:.92;margin-top:4px}
.hero-m{font-size:12px;opacity:.85;margin-top:8px;line-height:1.6;word-break:break-all}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.card{background:#fff;border-radius:16px;padding:14px;text-align:center;box-shadow:0 2px 8px rgba(31,27,46,.05)}
.card .v{font-size:24px;font-weight:700;color:#5b3df5}
.card .u{font-size:12px;font-weight:500;margin-left:2px;color:#8b86a3}
.card .l{font-size:12px;color:#8b86a3;margin-top:4px}
.sec{font-size:13px;color:#6a4df0;font-weight:600;margin:16px 4px 8px}
.rows{background:#fff;border-radius:16px;padding:4px 14px;box-shadow:0 2px 8px rgba(31,27,46,.05)}
.row{display:flex;justify-content:space-between;gap:10px;padding:10px 0;border-bottom:1px solid #f0edf8;font-size:14px}
.row:last-child{border-bottom:none}
.row span{color:#6e6985;flex:none}
.row b{font-weight:600;text-align:right;word-break:break-all}
.warn{color:#e5484d}
.ok{color:#1f9d63}
.muted{color:#a7a2bd}
.foot{text-align:center;color:#a7a2bd;font-size:11px;margin-top:16px}
details{margin-top:16px}
summary{font-size:12px;color:#8b86a3;margin:0 4px 8px;cursor:pointer}
"""


def _g(d, *names, default="--"):
    for n in names:
        if isinstance(d, dict) and n in d and d[n] is not None:
            return d[n]
    return default


def _int(v, default=-1):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return default


def _esc(v) -> str:
    return _html.escape(str(v))


def _card(label: str, value, unit: str = "") -> str:
    return f'<div class="card"><div class="v">{value}<span class="u">{unit}</span></div><div class="l">{label}</div></div>'


def _row(label: str, value, cls: str = "") -> str:
    b = f'<b class="{cls}">{value}</b>' if cls else f'<b>{value}</b>'
    return f'<div class="row"><span>{label}</span>{b}</div>'


def _door(v) -> str:
    return _DOOR_TXT.get(_int(v), "未知")


def _lock(v) -> str:
    return _LOCK_TXT.get(_int(v), "未知")


def _win(v) -> str:
    return _WIN_TXT.get(_int(v), "未知")


def _warn(v) -> tuple[str, str]:
    """告警类：0=正常, >0=告警, -1=未知。返回 (文本, css类)。"""
    i = _int(v, -999)
    if i == 0:
        return "正常", "ok"
    if i > 0:
        return f"告警({i})", "warn"
    return "未知", "muted"


def _fluid(v) -> str:
    i = _int(v, -1)
    if i == 0:
        return "正常"
    if i < 0:
        return "未知"
    return f"需检查({i})"


def _fmt_time(ts) -> str:
    try:
        t = int(ts)
        if t <= 0:
            return "--"
        return time.strftime("%m-%d %H:%M", time.gmtime(t + 8 * 3600))
    except Exception:  # noqa: BLE001
        return "--"


def _split_consumption(v) -> tuple[str, str]:
    s = str(v or "").strip()
    if not s or s == "--":
        return "--", ""
    m = re.match(r"^([\d.]+)\s*(.*)$", s)
    if m:
        return m.group(1), m.group(2)
    return s, ""


def render_status_html(d: dict, meta: dict | None = None) -> str:
    if not isinstance(d, dict):
        d = {}
    meta = meta or {}

    # ---------- 顶部摘要 ----------
    online = "在线" if str(_g(d, "onlineStatus")) == "1" else "离线"
    cs = _int(_g(d, "chargeState"))
    if cs == 1:
        charging = "充电中"
    elif cs == 9:
        charging = "等待预约充电"
    elif cs == 15:
        charging = "已连接·未充电"
    elif cs == 0:
        charging = "未充电"
    else:
        charging = "充电中" if _int(_g(d, "chargingState"), 0) == 1 else "未充电"
    tip = str(_g(d, "smallUiSmartChargeTips", default="") or "").strip()
    if tip and tip not in ("0", "-1"):
        charging = tip

    model = str(meta.get("model") or "").strip()
    plate = str(meta.get("plate") or "").strip()
    vin = str(meta.get("vin") or "").strip()
    trim = str(meta.get("trim") or "").strip()
    series = str(meta.get("series") or "").strip()
    color = str(meta.get("color") or "").strip()
    meta_parts = []
    if model:
        meta_parts.append(model)
    if series and series != model:
        meta_parts.append(series)
    if trim:
        meta_parts.append(trim)
    if color:
        meta_parts.append(color)
    if plate:
        meta_parts.append(plate)
    meta_line = " · ".join(meta_parts)
    vin_line = f"VIN {vin}" if vin else ""

    # ---------- 摘要卡 ----------
    elec = _g(d, "elecPercent")
    ev_end = _g(d, "evEndurance", "enduranceMileage")
    total_mileage = _g(d, "totalMileage")
    avg_v, avg_u = _split_consumption(_g(d, "totalConsumption", "totalConsumptionEn", default="--"))
    rec_v, rec_u = _split_consumption(_g(d, "energyConsumption", default="--"))
    if not rec_u:
        rec_u = "kWh/100km"

    gear = _GEAR_TXT.get(_int(_g(d, "powerGear")), _GEAR2_TXT.get(_int(_g(d, "vehicleState")), "未知"))
    locks = [_int(_g(d, k)) for k in ("leftFrontDoorLock", "rightFrontDoorLock", "leftRearDoorLock", "rightRearDoorLock")]
    locks_known = [x for x in locks if x in (1, 2)]
    if locks_known and all(x == 2 for x in locks_known):
        lock_txt = "已上锁"
    elif locks_known and all(x == 1 for x in locks_known):
        lock_txt = "已解锁"
    elif locks_known:
        lock_txt = "部分解锁"
    else:
        lock_txt = "未知"
    trunk = "关闭" if _int(_g(d, "trunkLid", default=0), 0) == 0 else "打开"
    skylight = _win(_g(d, "skylight"))
    wins = [_int(_g(d, k)) for k in ("leftFrontWindow", "rightFrontWindow", "leftRearWindow", "rightRearWindow")]
    wins_known = [x for x in wins if x in (1, 2)]
    win_txt = "全部关闭" if wins_known and all(x == 1 for x in wins_known) else ("有窗打开" if wins_known else "未知")
    gun = "已连接" if _int(_g(d, "chargeGunConnectStatus"), 0) == 1 else "未连接"
    rem_h = _int(_g(d, "remainingHours"), -1)
    rem_m = _int(_g(d, "remainingMinutes"), -1)
    rem_txt = f"{rem_h * 60 + rem_m} 分钟" if rem_h >= 0 and rem_m >= 0 and (rem_h * 60 + rem_m) > 0 else "--"
    speed = _g(d, "speed", default="--")

    # ---------- 车门 / 车窗 ----------
    door_rows = [
        _row("左前门", f"{_door(_g(d, 'leftFrontDoor'))} · {_lock(_g(d, 'leftFrontDoorLock'))}"),
        _row("右前门", f"{_door(_g(d, 'rightFrontDoor'))} · {_lock(_g(d, 'rightFrontDoorLock'))}"),
        _row("左后门", f"{_door(_g(d, 'leftRearDoor'))} · {_lock(_g(d, 'leftRearDoorLock'))}"),
        _row("右后门", f"{_door(_g(d, 'rightRearDoor'))} · {_lock(_g(d, 'rightRearDoorLock'))}"),
        _row("后备箱", trunk),
        _row("前备箱", _door(_g(d, "forehold", default=0))),
        _row("天窗", skylight),
    ]

    def _win_pct(pct_key: str) -> str:
        p = _int(_g(d, pct_key), -1)
        return f"（开度 {p}%）" if p >= 0 else ""

    win_rows = [
        _row("左前车窗", _win(_g(d, "leftFrontWindow")) + _win_pct("cczqgcl")),
        _row("右前车窗", _win(_g(d, "rightFrontWindow")) + _win_pct("ccyqgcl")),
        _row("左后车窗", _win(_g(d, "leftRearWindow")) + _win_pct("cczhgcl")),
        _row("右后车窗", _win(_g(d, "rightRearWindow")) + _win_pct("ccyhgcl")),
    ]

    # ---------- 胎压 ----------
    def tire(label: str, p_key: str, s_key: str) -> str:
        p = _g(d, p_key)
        s = _int(_g(d, s_key), 0)
        st = "正常" if s == 0 else ("异常" if s > 0 else "未知")
        return _row(label, f"{p} kPa · {st}", "" if s == 0 else ("warn" if s > 0 else "muted"))

    tire_rows = [
        tire("左前轮", "leftFrontTirepressure", "leftFrontTireStatus"),
        tire("右前轮", "rightFrontTirepressure", "rightFrontTireStatus"),
        tire("左后轮", "leftRearTirepressure", "leftRearTireStatus"),
        tire("右后轮", "rightRearTirepressure", "rightRearTireStatus"),
    ]
    tp_sys_txt, tp_sys_cls = _warn(_g(d, "tirepressureSystem"))
    leak = _int(_g(d, "rapidTireLeak"), -1)
    leak_txt = "无" if leak == 0 else ("漏气" if leak > 0 else "未知")
    tire_rows.append(_row("胎压监测系统", tp_sys_txt, tp_sys_cls))
    tire_rows.append(_row("快速漏气", leak_txt, "warn" if leak > 0 else ""))
    spare = _g(d, "spareTirePressure", default=None)
    if spare is not None and _int(spare, 0) > 0:
        tire_rows.append(_row("备胎", f"{spare} kPa"))

    # ---------- 充电与电池 ----------
    b_state = _int(_g(d, "bookingChargeState"), 0)
    b_h = _int(_g(d, "bookingChargingHour"), -1)
    b_m = _int(_g(d, "bookingChargingMinute"), -1)
    booking_txt = f"{b_h:02d}:{b_m:02d}" if b_state != 0 and b_h >= 0 and b_m >= 0 else ("未开启" if b_state == 0 else "--")
    rate = _int(_g(d, "rate"), -999)
    rate_txt = "--" if rate <= -999 else f"{rate} kW"
    fault = _int(_g(d, "chargeFaultStatus"), 0)
    chg_sys_txt, chg_sys_cls = _warn(_g(d, "chargingSystem"))
    cover_l = _door(_g(d, "chargingCoverLeft", default=0))
    cover_r = _door(_g(d, "chargingCoverRight", default=0))
    chg_rows = [
        _row("充电状态", _esc(charging)),
        _row("充电枪", gun),
        _row("充电口盖（左/右）", f"{cover_l} / {cover_r}"),
        _row("预约充电", booking_txt),
        _row("预计充满", rem_txt),
        _row("充电功率", rate_txt),
        _row("充电故障", "无" if fault == 0 else f"故障({fault})", "" if fault == 0 else "warn"),
        _row("充电系统", chg_sys_txt, chg_sys_cls),
    ]

    # ---------- 车辆状态 ----------
    epb = _int(_g(d, "epb"), -1)
    epb_txt = "已释放" if epb == 0 else ("已拉起" if epb == 1 else "未知")
    haz = _int(_g(d, "hazardLightStatus"), 0)
    sig = _int(_g(d, "signalStrength"), -2)
    sig_txt = f"{sig}" if sig > -2 else "未知"
    conn = _int(_g(d, "connectState"), 0)
    conn_txt = "已连接" if conn == 1 else ("未连接" if conn == 0 else "未知")
    oil_end = _int(_g(d, "oilEndurance"), -1)
    oil_pct = _int(_g(d, "oilPercent"), -1)
    car_rows = [
        _row("电源状态", gear),
        _row("车速", f"{speed} km/h"),
        _row("电子手刹", epb_txt),
        _row("双闪", "开启" if haz == 1 else "关闭"),
        _row("T-Box 连接", conn_txt),
        _row("车机信号", sig_txt),
        _row("燃油续航", f"{oil_end} km" if oil_end >= 0 else "不适用"),
        _row("油量", f"{oil_pct}%" if oil_pct >= 0 else "不适用"),
    ]

    # ---------- 系统告警 ----------
    warn_rows = []
    for label, key in (("动力系统", "powerSystem"), ("ABS", "abs"), ("ESP", "esp"), ("EPS", "eps"),
                       ("SVS 故障灯", "svs"), ("SRS 气囊", "srs"), ("ECT 冷却液", "ect")):
        txt, cls = _warn(_g(d, key))
        warn_rows.append(_row(label, txt, cls))
    ect_v = _int(_g(d, "ectValue"), -1)
    warn_rows.append(_row("冷却液温度", f"{ect_v} ℃" if ect_v >= -40 else "未知"))

    # ---------- 油液 ----------
    fluid_rows = [
        _row("制动液", _fluid(_g(d, "brakeFluid"))),
        _row("机油", _fluid(_g(d, "engineOil"))),
        _row("变速箱油", _fluid(_g(d, "transmission"))),
        _row("长效冷却液", _fluid(_g(d, "longLifeCoolant"))),
        _row("电机冷却液", _fluid(_g(d, "motorCoolantPercent"))),
        _row("刀片电池冷却液", _fluid(_g(d, "bladeBatteryCoolant"))),
        _row("前差速器油", _fluid(_g(d, "diffOilPercent"))),
        _row("减震油", _fluid(_g(d, "shockOilPercent"))),
    ]

    # ---------- 能耗 ----------
    energy_rows = [
        _row("平均能耗", _esc(_g(d, "totalConsumption", "totalConsumptionEn"))),
        _row("近期能耗", f"{rec_v} kWh/100km" if rec_v != "--" else "--"),
        _row("总里程", f"{total_mileage} km"),
        _row("混动里程", f"{_g(d, 'hevMileage')} km" if _int(_g(d, "hevMileage"), -1) >= 0 else "不适用"),
    ]

    # ---------- 未归类字段（兜底，保证不丢数据） ----------
    mapped = {
        "onlineStatus", "chargeState", "chargingState", "smallUiSmartChargeTips", "elecPercent",
        "evEndurance", "enduranceMileage", "totalMileage", "totalConsumption", "totalConsumptionEn",
        "energyConsumption", "powerGear", "vehicleState", "leftFrontDoorLock", "rightFrontDoorLock",
        "leftRearDoorLock", "rightRearDoorLock", "trunkLid", "skylight", "leftFrontWindow",
        "rightFrontWindow", "leftRearWindow", "rightRearWindow", "chargeGunConnectStatus", "remainingHours",
        "remainingMinutes", "speed", "leftFrontDoor", "rightFrontDoor", "leftRearDoor", "rightRearDoor",
        "forehold", "cczqgcl", "ccyqgcl", "cczhgcl", "ccyhgcl", "leftFrontTirepressure",
        "rightFrontTirepressure", "leftRearTirepressure", "rightRearTirepressure", "leftFrontTireStatus",
        "rightFrontTireStatus", "leftRearTireStatus", "rightRearTireStatus", "tirepressureSystem",
        "rapidTireLeak", "spareTirePressure", "bookingChargeState", "bookingChargingHour",
        "bookingChargingMinute", "rate", "chargeFaultStatus", "chargingSystem", "chargingCoverLeft",
        "chargingCoverRight", "epb", "hazardLightStatus", "connectState", "signalStrength", "oilEndurance",
        "oilPercent", "powerSystem", "abs", "esp", "eps", "svs", "srs", "ect", "ectValue", "brakeFluid",
        "engineOil", "transmission", "longLifeCoolant", "motorCoolantPercent", "bladeBatteryCoolant",
        "diffOilPercent", "shockOilPercent", "hevMileage", "time", "trunkLidLower",
    }
    extra_items = [(k, v) for k, v in d.items() if k not in mapped and not isinstance(v, (dict, list))]
    extra = "".join(_row(_esc(k), _esc(v)) for k, v in extra_items)
    extra_block = ""
    if extra:
        extra_block = (f'<details><summary>其他原始字段（{len(extra_items)} 项）</summary>'
                       f'<div class="rows">{extra}</div></details>')

    snap = _fmt_time(_g(d, "time", default=0))

    meta_html = ""
    if meta_line or vin_line:
        meta_html = f'<div class="hero-m">{_esc(meta_line)}' + (f'<br>{_esc(vin_line)}' if vin_line else "") + '</div>'

    body = f"""
<div class="wrap">
  <div class="hero">
    <div class="hero-t">实时车况</div>
    <div class="hero-s">{online} · {_esc(charging)} · 更新 {snap}</div>
    {meta_html}
  </div>
  <div class="grid">
    {_card("剩余电量", elec, "%")}
    {_card("纯电续航", ev_end, "km")}
    {_card("总里程", total_mileage, "km")}
    {_card("平均能耗", avg_v, avg_u)}
    {_card("车门", lock_txt)}
    {_card("后备箱", trunk)}
    {_card("天窗", skylight)}
    {_card("车窗", win_txt)}
    {_card("充电枪", gun)}
    {_card("预计充满", rem_txt)}
    {_card("电源状态", gear)}
    {_card("充电状态", _esc(charging))}
  </div>
  <div class="sec">车门与车窗</div>
  <div class="rows">{''.join(door_rows)}{''.join(win_rows)}</div>
  <div class="sec">胎压</div>
  <div class="rows">{''.join(tire_rows)}</div>
  <div class="sec">充电与电池</div>
  <div class="rows">{''.join(chg_rows)}</div>
  <div class="sec">车辆状态</div>
  <div class="rows">{''.join(car_rows)}</div>
  <div class="sec">系统告警</div>
  <div class="rows">{''.join(warn_rows)}</div>
  <div class="sec">油液</div>
  <div class="rows">{''.join(fluid_rows)}</div>
  <div class="sec">能耗</div>
  <div class="rows">{''.join(energy_rows)}</div>
  {extra_block}
  <div class="foot">数据来自车辆实时接口 · 下拉可刷新</div>
</div>"""
    return ('<!doctype html><html><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>实时车况</title><style>{_CSS}</style></head><body>{body}</body></html>')


# ---------------------------------------------------------------- 定位页 gps1

def _hm(ts) -> str:
    try:
        t = int(ts)
    except (TypeError, ValueError):
        return "--"
    if t <= 0:
        return "--"
    return time.strftime("%H:%M", time.gmtime(t + 8 * 3600))


def _osm_track_html(osm: dict, link: str, tip: str) -> str:
    """免 key 瓦片 + SVG 折线叠加（起绿终红）。"""
    span = int(osm.get("span") or 3)
    cells = []
    for t in osm.get("tiles") or []:
        if not t.get("b64"):
            continue
        cells.append(f'<img src="data:image/png;base64,{t["b64"]}" '
                     f'style="grid-column:{int(t.get("dx", 0)) + 1};grid-row:{int(t.get("dy", 0)) + 1}" alt="" />')
    pct = osm.get("points_pct") or []
    segs = osm.get("segments_pct") or ([pct] if pct else [])
    svg = ""
    if pct:
        parts = []
        for seg in segs:
            if not seg or len(seg) < 2:
                continue
            pts = " ".join(f"{x:.2f},{y:.2f}" for x, y in seg)
            parts.append(f'<polyline points="{pts}" fill="none" stroke="#6A4DF0" stroke-width="2.6" stroke-linejoin="round" '
                         'stroke-linecap="round" vector-effect="non-scaling-stroke" />')
        sx, sy = pct[0]
        ex, ey = pct[-1]
        parts.append(f'<circle cx="{sx:.2f}" cy="{sy:.2f}" r="2.6" fill="#2BB673" stroke="#fff" stroke-width="0.8" />')
        parts.append(f'<circle cx="{ex:.2f}" cy="{ey:.2f}" r="2.6" fill="#E14D4D" stroke="#fff" stroke-width="0.8" />')
        svg = ('<svg class="tracksvg" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">'
               + "".join(parts) + '</svg>')
    grid = (f'<div class="tilegrid" style="grid-template-columns:repeat({span},1fr);grid-template-rows:repeat({span},1fr)">'
            + "".join(cells) + '</div>')
    if link:
        open_tag, close_tag = f'<a href="{_esc(link)}" target="_blank" rel="noopener" class="tilemap">', '</a>'
    else:
        open_tag, close_tag = '<div class="tilemap">', '</div>'
    return (open_tag + grid + svg + close_tag
            + f'<div class="map-tip">{_esc(tip)} · 简易地图 © OpenStreetMap contributors · © CARTO</div>')


def render_gps_html(gps: dict, meta: dict | None = None, address: str = "", map_png_b64: str = "",
                    refresh_url: str = "", amap_uri: str = "", has_key: bool = False,
                    osm: dict | None = None, track: dict | None = None) -> str:
    """gps1：把车辆定位渲染成手机友好的 HTML 页面。

    有高德 key：高德静态地图 + 逆地理中文地址；
    无 key：免 key 兜底（CARTO/OSM 瓦片拼的简易地图）+ 经纬度 + 高德打开链接。
    track：本地轨迹汇总（有 >=2 个轨迹点时优先画轨迹地图 + 今日统计 + 最近行程）。
    """
    if not isinstance(gps, dict):
        gps = {}
    meta = meta or {}
    lat = gps.get("latitude")
    lon = gps.get("longitude")
    ts = gps.get("gpsTimeStamp")
    try:
        lat_s = f"{float(lat):.6f}"
        lon_s = f"{float(lon):.6f}"
        has_fix = float(lat) != 0 or float(lon) != 0
    except (TypeError, ValueError):
        lat_s = lon_s = "--"
        has_fix = False
    addr = str(address or "").strip()
    if not addr:
        addr = "已定位" if has_fix else "暂无定位（车辆未上报 GPS 或处于休眠）"
    try:
        t = int(ts)
        when = time.strftime("%m-%d %H:%M:%S", time.gmtime(t + 8 * 3600)) if t > 0 else "--"
    except (TypeError, ValueError):
        when = "--"

    model = str(meta.get("model") or "").strip()
    plate = str(meta.get("plate") or "").strip()
    vin = str(meta.get("vin") or "").strip()
    meta_line = " · ".join([x for x in (model, plate) if x])
    vin_line = f"VIN {vin}" if vin else ""

    map_html = ""
    track_map = ""
    if track and track.get("map_ok") and len(track.get("points") or []) >= 2:
        if track.get("amap_png_b64"):
            track_map = (f'<a href="{_esc(amap_uri)}" target="_blank" rel="noopener" class="map">'
                         f'<img src="data:image/png;base64,{track["amap_png_b64"]}" alt="最近行程轨迹" /></a>'
                         '<div class="map-tip">高德地图 · 最近行程轨迹（绿点起点 / 红点终点）</div>')
        elif track.get("osm") and track["osm"].get("ok"):
            track_map = _osm_track_html(track["osm"], amap_uri, "最近行程轨迹（绿点起点 / 红点终点）")
    if track_map:
        map_html = track_map
    elif map_png_b64:
        map_html = (f'<a href="{_esc(amap_uri)}" target="_blank" rel="noopener" class="map">'
                    f'<img src="data:image/png;base64,{map_png_b64}" alt="车辆位置地图" /></a>'
                    f'<div class="map-tip">高德地图 · 点击可在高德地图中打开</div>')
    elif osm and osm.get("ok") and osm.get("tiles"):
        span = int(osm.get("span") or 3)
        cells = []
        for t in osm["tiles"]:
            if not t.get("b64"):
                continue
            col = int(t.get("dx", 0)) + 1 + 1
            row = int(t.get("dy", 0)) + 1 + 1
            cells.append(f'<img src="data:image/png;base64,{t["b64"]}" style="grid-column:{col};grid-row:{row}" alt="" />')
        grid = (f'<div class="tilegrid" style="grid-template-columns:repeat({span},1fr);grid-template-rows:repeat({span},1fr)">'
                + "".join(cells) + '</div>')
        pin = (f'<div class="pin" style="left:{osm.get("left_pct", 50)}%;top:{osm.get("top_pct", 50)}%"></div>')
        map_html = (f'<a href="{_esc(amap_uri)}" target="_blank" rel="noopener" class="tilemap">'
                    + grid + pin + '</a>'
                    + '<div class="map-tip">简易地图 © OpenStreetMap contributors · © CARTO（未配置高德 key）<br>'
                    + '管理员可在服务器执行 <b>python3 -m bydkz.cli amap 你的key</b> 启用高德地图与中文地址</div>')
    else:
        if has_key:
            map_html = '<div class="nomap">地图暂时加载失败（高德接口不可用或配额用尽），可点击下方按钮在高德地图中查看。</div>'
        else:
            map_html = ('<div class="nomap">未配置高德地图 key：仍可查看下方经纬度并点「在高德地图打开」。<br>'
                        '如需显示地图与中文地址，请服务器管理员在高德开放平台申请「Web服务」key，'
                        '并在主机上执行：<b>python3 -m bydkz.cli amap 你的key</b>（仅服务器本机可执行，不经过公网）。</div>')

    refresh_html = f'<a class="btn" href="{_esc(refresh_url)}">🔄 刷新定位</a>' if refresh_url else ""
    open_html = f'<a class="btn primary" href="{_esc(amap_uri)}" target="_blank" rel="noopener">📍 在高德地图打开</a>' if amap_uri else ""

    track_html = ""
    if track:
        sm = track.get("summary") or {}
        t_rows = "".join([
            _row("今日行程", f"{int(sm.get('today_count') or 0)} 次"),
            _row("今日里程", f"{float(sm.get('today_km') or 0):.1f} km"),
            _row("今日时长", f"{int(sm.get('today_min') or 0)} 分钟"),
            _row("今日轨迹点", f"{int(sm.get('today_points') or 0)} 个"),
        ])
        trips = track.get("trips") or []
        t_list = "".join(
            f'<div class="trow"><span class="tt">{_hm(t.get("start_ts"))}–{_hm(t.get("end_ts"))}</span>'
            f'<b>{float(t.get("distance_km") or 0):.1f} km</b>'
            f'<span class="tm">{int(t.get("duration_min") or 0)} 分钟</span></div>'
            for t in trips[:6]
        ) or '<div class="trow muted">暂无行程（行驶时自动记录，停稳 30 分钟后休眠）</div>'
        track_html = f"""
  <div class="sec">今日轨迹</div>
  <div class="rows">{t_rows}</div>
  <div class="sec">最近行程</div>
  <div class="tlist">{t_list}</div>"""

    body = f"""
<div class="wrap">
  <div class="hero">
    <div class="hero-t">车辆位置</div>
    <div class="hero-s">{_esc(addr)}</div>
    <div class="hero-m">{_esc(meta_line)}{('<br>' + _esc(vin_line)) if vin_line else ''}</div>
  </div>
  {map_html}
  <div class="actions">{refresh_html}{open_html}</div>{track_html}
  <div class="sec">定位信息</div>
  <div class="rows">
    {_row("纬度", lat_s)}
    {_row("经度", lon_s)}
    {_row("GPS 时间", when)}
    {_row("定位状态", "有定位" if has_fix else "无定位")}
  </div>
  <div class="foot">定位来自车辆实时接口 · 仅本页可见</div>
</div>"""
    css = _CSS + """
.map{display:block;border-radius:16px;overflow:hidden;box-shadow:0 2px 8px rgba(31,27,46,.08);background:#fff}
.map img{display:block;width:100%;height:auto}
.tilemap{position:relative;display:block;width:100%;aspect-ratio:1/1;border-radius:16px;overflow:hidden;background:#e8e6f0;box-shadow:0 2px 8px rgba(31,27,46,.08)}
.tilegrid{position:absolute;inset:0;display:grid;width:100%;height:100%}
.tilegrid img{width:100%;height:100%;display:block;object-fit:cover}
.tracksvg{position:absolute;inset:0;width:100%;height:100%;pointer-events:none}
.pin{position:absolute;width:16px;height:16px;margin:-8px 0 0 -8px;border-radius:50%;background:#6A4DF0;border:3px solid #fff;box-shadow:0 0 0 6px rgba(106,77,240,.25),0 2px 8px rgba(0,0,0,.35)}
.map-tip{font-size:11px;color:#a7a2bd;text-align:center;margin-top:6px;line-height:1.6}
.nomap{background:#fff;border-radius:16px;padding:18px 14px;color:#6e6985;font-size:13px;line-height:1.8;box-shadow:0 2px 8px rgba(31,27,46,.05)}
.actions{display:flex;gap:10px;margin-top:12px}
.actions .btn{flex:1;display:block;text-align:center;padding:11px 10px;border-radius:14px;font-size:14px;font-weight:600;background:#fff;color:#5b3df5;box-shadow:0 2px 8px rgba(31,27,46,.06);text-decoration:none}
.actions .btn.primary{background:linear-gradient(135deg,#6a4df0,#8f7bff);color:#fff}
.tlist{background:#fff;border-radius:16px;padding:4px 14px;box-shadow:0 2px 8px rgba(31,27,46,.05)}
.trow{display:flex;align-items:center;gap:10px;padding:10px 0;border-bottom:1px solid #f0edf8;font-size:13px}
.trow:last-child{border-bottom:none}
.trow .tt{color:#6e6985;flex:1}
.trow b{font-weight:700;color:#1f1b2e}
.trow .tm{color:#8b86a3;flex:none}
"""
    return ('<!doctype html><html><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>车辆位置</title><style>{css}</style></head><body>{body}</body></html>')
