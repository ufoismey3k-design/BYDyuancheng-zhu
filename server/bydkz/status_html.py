"""ssck1：把实时车况 JSON 渲染成适合手机 WebView 的 HTML 页面。"""

from __future__ import annotations

# 取值含义对齐 exe 内置逻辑与 pybyd 模型：
# 门锁: 1=已解锁, 2=已上锁, 0=未知；车窗/天窗: 1=关闭, 2=打开；车门: 0=关, 1=开
_LOCK_TXT = {0: "未知", 1: "已解锁", 2: "已上锁"}
_WIN_TXT = {0: "未知", 1: "关闭", 2: "打开"}
_DOOR_TXT = {0: "关闭", 1: "打开"}

_CSS = """
*{box-sizing:border-box}
body{margin:0;background:#f4f1fb;font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;color:#1f1b2e}
.wrap{padding:16px 14px 28px}
.hero{background:linear-gradient(135deg,#6a4df0,#8f7bff);color:#fff;border-radius:18px;padding:16px 18px;margin-bottom:14px;box-shadow:0 8px 20px rgba(106,77,240,.25)}
.hero-t{font-size:20px;font-weight:700}
.hero-s{font-size:12px;opacity:.9;margin-top:4px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.card{background:#fff;border-radius:16px;padding:14px;text-align:center;box-shadow:0 2px 8px rgba(31,27,46,.05)}
.card .v{font-size:24px;font-weight:700;color:#5b3df5}
.card .u{font-size:12px;font-weight:500;margin-left:2px;color:#8b86a3}
.card .l{font-size:12px;color:#8b86a3;margin-top:4px}
.sec{font-size:13px;color:#6a4df0;font-weight:600;margin:16px 4px 8px}
.rows{background:#fff;border-radius:16px;padding:4px 14px;box-shadow:0 2px 8px rgba(31,27,46,.05)}
.row{display:flex;justify-content:space-between;padding:10px 0;border-bottom:1px solid #f0edf8;font-size:14px}
.row:last-child{border-bottom:none}
.row span{color:#6e6985}
.row b{font-weight:600}
.foot{text-align:center;color:#a7a2bd;font-size:11px;margin-top:16px}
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


def _card(label: str, value, unit: str = "") -> str:
    return f'<div class="card"><div class="v">{value}<span class="u">{unit}</span></div><div class="l">{label}</div></div>'


def _row(label: str, value) -> str:
    return f'<div class="row"><span>{label}</span><b>{value}</b></div>'


def render_status_html(d: dict) -> str:
    if not isinstance(d, dict):
        d = {}
    elec = _g(d, "elecPercent")
    ev_end = _g(d, "evEndurance", "enduranceMileage")
    oil_end = _int(_g(d, "oilEndurance"), -1)
    oil_txt = f"{oil_end} km" if oil_end >= 0 else "--"
    total_mileage = _g(d, "totalMileage")
    consumption = _g(d, "totalConsumption", "energyConsumption", "totalConsumptionEn")
    # chargeState 才是权威字段：0 未充电 / 1 充电中 / 9 等待预约 / 15 已连接但未充电(空闲)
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
        charging = tip  # 官方文案，如“正在充电”“已预约充电”
    gun = "已连接" if _int(_g(d, "chargeGunConnectStatus"), 0) == 1 else "未连接"
    rem_min = _int(_g(d, "remainingHours"), 0) * 60 + _int(_g(d, "remainingMinutes"), 0)
    rem_txt = f"{rem_min} 分钟" if rem_min > 0 else "--"
    online = "在线" if str(_g(d, "onlineStatus")) == "1" else "离线"
    lock = _LOCK_TXT.get(_int(_g(d, "leftFrontDoorLock")), "未知")
    trunk = "关闭" if str(_g(d, "trunkLid", default="0")) == "0" else "打开"
    skylight = _WIN_TXT.get(_int(_g(d, "skylight")), "未知")
    win = _WIN_TXT.get(_int(_g(d, "leftFrontWindow")), "未知")
    door_open = any(str(_g(d, k, default="0")) == "1" for k in ("leftFrontDoor", "rightFrontDoor", "leftRearDoor", "rightRearDoor"))

    known = {"elecPercent", "evEndurance", "enduranceMileage", "oilEndurance", "chargingState", "chargeState", "onlineStatus",
             "leftFrontDoorLock", "trunkLid", "skylight", "leftFrontWindow",
             "leftFrontTirepressure", "rightFrontTirepressure", "leftRearTirepressure", "rightRearTirepressure",
             "totalMileage", "totalConsumptionEn", "totalConsumption", "energyConsumption",
             "smallUiSmartChargeTips", "chargeGunConnectStatus", "remainingMinutes", "remainingHours",
             "leftFrontDoor", "rightFrontDoor", "leftRearDoor", "rightRearDoor"}
    extra = "".join(_row(k, v) for k, v in d.items() if k not in known and not isinstance(v, (dict, list)))

    body = f"""
<div class="wrap">
  <div class="hero">
    <div class="hero-t">实时车况</div>
    <div class="hero-s">{online} · {charging}</div>
  </div>
  <div class="grid">
    {_card("剩余电量", elec, "%")}
    {_card("纯电续航", ev_end, "km")}
    {_card("燃油续航", oil_txt)}
    {_card("车门", lock)}
    {_card("后备箱", trunk)}
    {_card("天窗", skylight)}
    {_card("左前车窗", win)}
    {_card("车门开闭", "打开" if door_open else "关闭")}
    {_card("充电枪", gun)}
    {_card("预计充满", rem_txt)}
    {_card("总里程", total_mileage, "km")}
    {_card("平均能耗", consumption)}
  </div>
  <div class="sec">胎压 (kPa)</div>
  <div class="rows">
    {_row("左前", _g(d, "leftFrontTirepressure"))}
    {_row("右前", _g(d, "rightFrontTirepressure"))}
    {_row("左后", _g(d, "leftRearTirepressure"))}
    {_row("右后", _g(d, "rightRearTirepressure"))}
  </div>
  <div class="sec">更多数据</div>
  <div class="rows">{extra}</div>
  <div class="foot">数据来自车辆实时接口 · 下拉可刷新</div>
</div>"""
    return ('<!doctype html><html><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>实时车况</title><style>{_CSS}</style></head><body>{body}</body></html>')
