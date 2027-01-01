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
