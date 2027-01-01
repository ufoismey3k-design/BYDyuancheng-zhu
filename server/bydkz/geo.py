"""高德（AMap）Web 服务 API 封装：逆地理编码 + 静态地图，仅标准库。

需要的 key：高德开放平台「Web服务」类型的 key（个人认证开发者免费配额：
逆地理编码 5000 次/日、静态地图同量级，以控制台为准）。
key 只在服务端使用：静态地图图片由服务端拉取后以 base64 内嵌到页面，不会出现在手机端 HTML 里。
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request

_UA = "bydkz/1.0 (+self-hosted)"
_REGEO = "https://restapi.amap.com/v3/geocode/regeo"
_STATIC = "https://restapi.amap.com/v3/staticmap"


def _fetch(url: str, timeout: float = 6.0) -> tuple[bytes, str]:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _UA})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(), (r.headers.get("Content-Type") or "")
    except Exception:  # noqa: BLE001
        return b"", ""


def amap_regeo(lat, lon, key: str) -> dict:
    """逆地理编码：返回 {address, province, city, district, adcode}；失败返回 {}。"""
    if not key:
        return {}
    try:
        loc = f"{float(lon):.6f},{float(lat):.6f}"
    except (TypeError, ValueError):
        return {}
    q = urllib.parse.urlencode({"key": key, "location": loc, "extensions": "base", "output": "JSON"})
    raw, _ = _fetch(f"{_REGEO}?{q}")
    if not raw:
        return {}
    try:
        j = json.loads(raw.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(j, dict) or str(j.get("status")) != "1":
        return {}
    rg = j.get("regeocode") or {}
    addr = rg.get("formatted_address")
    if isinstance(addr, list):
        addr = ""
    comp = rg.get("addressComponent") or {}
    return {
        "address": addr or "",
        "province": comp.get("province") if isinstance(comp.get("province"), str) else "",
        "city": comp.get("city") if isinstance(comp.get("city"), str) else "",
        "district": comp.get("district") if isinstance(comp.get("district"), str) else "",
        "adcode": comp.get("adcode") if isinstance(comp.get("adcode"), str) else "",
    }


def amap_static_png(lat, lon, key: str, size: str = "750*420", zoom: int = 16, timeout: float = 8.0) -> bytes:
    """高德静态地图：成功返回 PNG 字节，失败返回 b""。"""
    if not key:
        return b""
    try:
        loc = f"{float(lon):.6f},{float(lat):.6f}"
    except (TypeError, ValueError):
        return b""
    q = urllib.parse.urlencode({
        "location": loc,
        "zoom": zoom,
        "size": size,
        "scale": 1,
        "markers": f"mid,0x6A4DF0,A:{loc}",
        "key": key,
    })
    raw, ct = _fetch(f"{_STATIC}?{q}", timeout=timeout)
    if raw and "image" in ct.lower():
        return raw
    return b""


def amap_uri(lat, lon, name: str = "我的车") -> str:
    """高德地图 App / 网页打开位置的链接。"""
    try:
        loc = f"{float(lon):.6f},{float(lat):.6f}"
    except (TypeError, ValueError):
        return ""
    return ("https://uri.amap.com/marker?position=" + loc
            + "&name=" + urllib.parse.quote(name)
            + "&src=bydkz&coordinate=gaode&callnative=0")


# ---------------------------------------------------------------- 免 key 兜底地图（CARTO / OSM 瓦片）

import base64
import math
import threading

_TILE_URL = "https://basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}.png"
_tile_cache: dict = {}      # (z,x,y) -> (expire_ts, b64 or "")
_tile_lock = threading.Lock()
_TILE_TTL = 6 * 3600        # 瓦片缓存 6 小时


def _lonlat_to_tile(lat: float, lon: float, z: int) -> tuple[float, float]:
    n = 2 ** z
    x = (lon + 180.0) / 360.0 * n
    lat_r = math.radians(lat)
    y = (1.0 - math.log(math.tan(lat_r) + 1.0 / math.cos(lat_r)) / math.pi) / 2.0 * n
    return x, y


def _tile_b64(z: int, x: int, y: int, timeout: float = 6.0) -> str:
    """取单张瓦片并 base64（带内存缓存）；失败返回 ""。"""
    import time as _t
    key = (z, x, y)
    now = _t.time()
    with _tile_lock:
        hit = _tile_cache.get(key)
        if hit and hit[0] > now:
            return hit[1]
    raw, ct = _fetch(_TILE_URL.format(z=z, x=x, y=y), timeout=timeout)
    b64 = base64.b64encode(raw).decode("ascii") if raw and "image" in ct.lower() else ""
    with _tile_lock:
        if len(_tile_cache) > 600:
            _tile_cache.clear()
        _tile_cache[key] = (now + _TILE_TTL, b64)
    return b64


def osm_fallback_tiles(lat, lon, zoom: int = 16, radius: int = 1) -> dict:
    """免 key 兜底地图：取 (2*radius+1)^2 张 CARTO/OSM 瓦片，返回可直接嵌入 HTML 的布局数据。

    返回 {"ok": bool, "zoom": z, "tiles": [{"dx","dy","b64"}], "left_pct","top_pct",
          "span": 2*radius+1}
    """
    try:
        lat_f, lon_f = float(lat), float(lon)
    except (TypeError, ValueError):
        return {"ok": False}
    if lat_f == 0 and lon_f == 0:
        return {"ok": False}
    z = max(10, min(18, int(zoom)))
    xf, yf = _lonlat_to_tile(lat_f, lon_f, z)
    cx, cy = int(xf), int(yf)
    n = 2 ** z
    coords = []
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            tx = (cx + dx) % n
            ty = cy + dy
            if ty < 0 or ty >= n:
                continue
            coords.append((dx, dy, tx, ty))
    # 并发拉瓦片（最多 9 张），降低首屏等待
    tiles = []
    ok_any = False
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=min(9, max(1, len(coords)))) as pool:
        b64_list = list(pool.map(lambda c: _tile_b64(z, c[2], c[3]), coords))
    for (dx, dy, tx, ty), b64 in zip(coords, b64_list):
        if b64:
            ok_any = True
        tiles.append({"dx": dx, "dy": dy, "b64": b64})
    if not ok_any:
        return {"ok": False}
    span = 2 * radius + 1
    px = (xf - (cx - radius)) * 256.0
    py = (yf - (cy - radius)) * 256.0
    total = span * 256.0
    return {
        "ok": True,
        "zoom": z,
        "span": span,
        "tiles": tiles,
        "left_pct": round(px / total * 100.0, 2),
        "top_pct": round(py / total * 100.0, 2),
    }


def _downsample(pts: list, max_n: int = 120) -> list:
    """等距抽稀，保留首尾点。"""
    if len(pts) <= max_n:
        return list(pts)
    step = (len(pts) - 1) / float(max_n - 1)
    idx = sorted({int(round(i * step)) for i in range(max_n)})
    return [pts[i] for i in idx]


def osm_track_tiles(points, span: int = 3, max_zoom: int = 17) -> dict:
    """把轨迹点铺到 span×span 张免 key 瓦片上（自动选缩放级别），并给出各点在画布中的百分比坐标。

    返回 {"ok","zoom","span","tiles":[{"dx","dy"(0 起),"b64"}],"points_pct":[(x%,y%),...]}；
    points_pct 可直接按 0-100 的 viewBox 叠加 SVG 折线。
    """
    pts = []
    for p in points or []:
        try:
            lat_f, lon_f = float(p[0]), float(p[1])
        except (TypeError, ValueError, IndexError):
            continue
        if lat_f == 0 and lon_f == 0:
            continue
        pts.append((max(-85.0, min(85.0, lat_f)), lon_f))
    if not pts:
        return {"ok": False}
    span = max(2, min(6, int(span)))
    if len(pts) == 1:
        base = osm_fallback_tiles(pts[0][0], pts[0][1], zoom=16, radius=(span - 1) // 2)
        if base.get("ok"):
            base["points_pct"] = [(base.get("left_pct", 50.0), base.get("top_pct", 50.0))]
        return base
    lats = [p[0] for p in pts]
    lons = [p[1] for p in pts]
    min_lat, max_lat, min_lon, max_lon = min(lats), max(lats), min(lons), max(lons)
    z = int(max_zoom)
    while z > 9:
        x0, y0 = _lonlat_to_tile(max_lat, min_lon, z)
        x1, y1 = _lonlat_to_tile(min_lat, max_lon, z)
        if (x1 - x0) <= span - 0.9 and (y1 - y0) <= span - 0.9:
            break
        z -= 1
    x0, y0 = _lonlat_to_tile(max_lat, min_lon, z)
    x1, y1 = _lonlat_to_tile(min_lat, max_lon, z)
    tx0 = int(math.floor((x0 + x1) / 2.0 - span / 2.0))
    ty0 = int(math.floor((y0 + y1) / 2.0 - span / 2.0))
    n = 2 ** z
    coords = []
    for dy in range(span):
        for dx in range(span):
            ty = ty0 + dy
            if ty < 0 or ty >= n:
                continue
            coords.append((dx, dy, (tx0 + dx) % n, ty))
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=min(9, max(1, len(coords)))) as pool:
        b64_list = list(pool.map(lambda c: _tile_b64(z, c[2], c[3]), coords))
    tiles = []
    ok_any = False
    for (dx, dy, tx, ty), b64 in zip(coords, b64_list):
        if b64:
            ok_any = True
        tiles.append({"dx": dx, "dy": dy, "b64": b64})
    if not ok_any:
        return {"ok": False}
    pct = []
    for lat_f, lon_f in pts:
        xf, yf = _lonlat_to_tile(lat_f, lon_f, z)
        pct.append((round((xf - tx0) / span * 100.0, 2), round((yf - ty0) / span * 100.0, 2)))
    return {"ok": True, "zoom": z, "span": span, "tiles": tiles, "points_pct": pct}


def amap_static_track_png(points, key: str, size: str = "750*420", timeout: float = 8.0) -> bytes:
    """高德静态地图轨迹：paths 折线 + 起终点标记；省略 location/zoom 由高德按轨迹范围自动适配。

    paths 样式为位置参数：weight,color,transparency,fillcolor,fillTransparency（见高德静态地图文档）。
    """
    if not key:
        return b""
    pts = []
    for p in points or []:
        try:
            lat_f, lon_f = float(p[0]), float(p[1])
        except (TypeError, ValueError, IndexError):
            continue
        if lat_f == 0 and lon_f == 0:
            continue
        pts.append((lat_f, lon_f))
    if len(pts) < 2:
        return b""
    pts = _downsample(pts, 100)
    path = "5,0x6A4DF0,1,,:" + ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in pts)
    markers = (f"mid,0x2BB673,A:{pts[0][1]:.6f},{pts[0][0]:.6f}|"
               f"mid,0xE14D4D,B:{pts[-1][1]:.6f},{pts[-1][0]:.6f}")
    q = urllib.parse.urlencode({"size": size, "scale": 1, "paths": path, "markers": markers, "key": key})
    raw, ct = _fetch(f"{_STATIC}?{q}", timeout=timeout)
    if raw and "image" in ct.lower():
        return raw
    return b""
