"""车辆轨迹记录器：后台自适应轮询定位并入库（尽量少打扰车辆与云端）。

采样策略（默认值可在 bydkz.ini [server] 调整）：
  - 行驶中（最近 3 分钟内有位移）：每 track_moving 秒查一次定位（默认 30s）；
  - 停车后：降频到 track_parked 秒（默认 300s）继续观察，距最后一次移动超过
    track_park_after（默认 1800s）仍无位移则进入休眠，不再发任何请求；
  - 休眠期间由任意外部请求唤醒（打开轨迹页/刷新定位/车况/控车/近场蓝牙）：
    唤醒后 track_wake_window（默认 600s）内按停车频率探测，发现位移立即恢复行驶采样；
  - 每日请求上限 track_daily_max（默认 800），异常情况下也不会无限请求；
  - 外部（页面/面板）拿到的定位结果会喂给状态机，不会重复请求同一时刻的定位。

行程切分：store.derive_trips() 把相邻间隔 > 30 分钟的定位点断成不同行程，
累计里程 >= 0.2 km 才计为一次行程。
"""

from __future__ import annotations

import base64
import threading
import time

from . import geo, store


def _int(v, default: int) -> int:
    try:
        return int(float(str(v).strip()))
    except (TypeError, ValueError):
        return default


def _flag(v, default: bool = False) -> bool:
    if v is None:
        return default
    s = str(v).strip().lower()
    if s == "":
        return default
    return s in ("1", "true", "yes", "on")


def _trip_brief(t: dict | None) -> dict | None:
    if not t:
        return None
    return {k: v for k, v in t.items() if k != "points"}


class TrackRecorder(threading.Thread):
    def __init__(self, gateway):
        super().__init__(name="bydkz-tracker", daemon=True)
        self.gw = gateway
        o = getattr(gateway, "opts", None) or {}
        self.enabled = _flag(o.get("track_enabled", "1"), True)
        self.moving_interval = max(10, _int(o.get("track_moving"), 30))
        self.parked_interval = max(60, _int(o.get("track_parked"), 300))
        self.park_after = max(300, _int(o.get("track_park_after"), 1800))
        self.wake_window = max(120, _int(o.get("track_wake_window"), 600))
        self.daily_max = max(20, _int(o.get("track_daily_max"), 800))
        self.move_m = max(20.0, float(_int(o.get("track_move_m"), 60)))
        self._wake = threading.Event()
        self._stop = threading.Event()
        self.state = "idle"            # idle / moving / parked / sleep / capped
        self.last_fix = None           # (lat, lon, ts)
        self.last_move_ts = 0.0        # 最后一次检测到位移的时刻
        self.last_poll_ts = 0.0        # 最后一次拿到定位（含外部请求）的时刻
        self.awake_until = 0.0         # 唤醒窗口截止时刻
        self.last_error = ""
        self._fail_streak = 0
        self.polls_today = 0
        self._day = time.strftime("%Y-%m-%d")
        try:
            if store.kv_get(gateway.base_dir, "track_day") == self._day:
                self.polls_today = _int(store.kv_get(gateway.base_dir, "track_count", "0"), 0)
        except Exception:  # noqa: BLE001
            pass
        try:
            # 以库里最近一个定位点作为初始参照：重启后第一次轮询即可判断是否在移动
            last = store.list_positions(gateway.base_dir, 1)
            if last and last[0].get("lat") is not None and last[0].get("lon") is not None:
                self.last_fix = (float(last[0]["lat"]), float(last[0]["lon"]), float(last[0]["ts"]))
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ 对外
    def wake(self, reason: str = "") -> None:
        """外部请求（打开页面/车况/控车/近场蓝牙）唤醒记录器。"""
        if not self.enabled or self.state == "moving":
            return
        now = time.time()
        self.awake_until = max(self.awake_until, now + self.wake_window)
        self._wake.set()

    def note_fix(self, lat, lon) -> None:
        """任何渠道拿到的定位结果都喂给状态机（含手动刷新），避免重复请求。"""
        try:
            lat_f, lon_f = float(lat), float(lon)
        except (TypeError, ValueError):
            return
        if lat_f == 0 and lon_f == 0:
            return
        now = time.time()
        self.last_poll_ts = now
        if self.last_fix is not None:
            d = store.haversine_m(self.last_fix[0], self.last_fix[1], lat_f, lon_f)
            if d >= self.move_m:
                self.last_move_ts = now
        self.last_fix = (lat_f, lon_f, now)

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def status(self) -> dict:
        return {
            "enabled": self.enabled,
            "state": self.state,
            "moving_interval": self.moving_interval,
            "parked_interval": self.parked_interval,
            "park_after": self.park_after,
            "polls_today": self.polls_today,
            "daily_max": self.daily_max,
            "last_poll_ts": int(self.last_poll_ts or 0),
            "last_move_ts": int(self.last_move_ts or 0),
            "last_error": self.last_error,
        }

    # ------------------------------------------------------------------ 线程
    def run(self) -> None:
        if not self.enabled:
            return
        self.wake("start")
        while not self._stop.is_set():
            try:
                interval = self._tick()
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"{type(exc).__name__}: {exc}"
                interval = self.parked_interval
            self._wake.wait(interval)
            self._wake.clear()

    def _roll_day(self, now: float) -> None:
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        if day != self._day:
            self._day = day
            self.polls_today = 0
            try:
                store.kv_set(self.gw.base_dir, "track_day", day)
                store.kv_set(self.gw.base_dir, "track_count", "0")
            except Exception:  # noqa: BLE001
                pass

    def _tick(self) -> float:
        now = time.time()
        self._roll_day(now)
        if self.polls_today >= self.daily_max:
            self.state = "capped"
            return 1800
        if self.state == "sleep" and now >= self.awake_until:
            return 60
        polled = False
        ok = True
        if now - self.last_poll_ts >= 5:
            ok = self._poll_once(now)
            polled = True
        iv = self._next_interval(time.time())
        if polled and not ok and self.state != "sleep":
            # 轮询失败（如比亚迪返回 224 网络繁忙）：缩短重试间隔，避免行驶中丢一大段轨迹
            iv = min(iv, 30.0 if self._fail_streak <= 5 else 120.0)
        if polled:
            try:
                fx = f"{self.last_fix[0]:.5f},{self.last_fix[1]:.5f}" if self.last_fix else "--"
                age = int(time.time() - self.last_move_ts) if self.last_move_ts else -1
                err = f" err={self.last_error}" if self.last_error else ""
                print(f"[track] {time.strftime('%H:%M:%S')} {self.state} next={int(iv)}s fix={fx} "
                      f"moveAge={age}s polls={self.polls_today}{err}", flush=True)
            except Exception:  # noqa: BLE001
                pass
        return iv

    def _poll_once(self, now: float) -> bool:
        ok = False
        try:
            data = self.gw.track_poll()   # 内部走 cmd_gps(source="track") → note_fix
            ok = bool(data)
            if ok:
                self.polls_today += 1
                self.last_error = ""
                self._fail_streak = 0
                try:
                    store.kv_set(self.gw.base_dir, "track_day", self._day)
                    store.kv_set(self.gw.base_dir, "track_count", str(self.polls_today))
                except Exception:  # noqa: BLE001
                    pass
            else:
                self._fail_streak += 1
        except Exception as exc:  # noqa: BLE001
            self._fail_streak += 1
            self.last_error = f"{type(exc).__name__}: {exc}"
        self.last_poll_ts = time.time()
        return ok

    def _next_interval(self, now: float) -> float:
        grace = max(self.moving_interval * 6, 180)
        if self.last_move_ts and now - self.last_move_ts <= grace:
            self.state = "moving"
            self.awake_until = 0.0
            return float(self.moving_interval)
        if now < self.awake_until:
            self.state = "parked"
            return float(self.parked_interval)
        if self.last_move_ts and now - self.last_move_ts < self.park_after:
            self.state = "parked"
            return float(self.parked_interval)
        self.state = "sleep"
        return 60.0


def build_track_view(gw, data: dict | None = None, days: int = 7, now: float | None = None) -> dict:
    """汇总本地轨迹：今日统计、最近行程、最新行程地图（高德静态图 / 免 key 瓦片+SVG 坐标）。"""
    base_dir = gw.base_dir
    now = time.time() if now is None else float(now)
    pts = store.positions_since(base_dir, int(now - days * 86400))
    trips = store.derive_trips(pts)
    lt = time.localtime(now)
    midnight = int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1)))
    today = [t for t in trips if t["end_ts"] >= midnight]
    latest = trips[-1] if trips else None

    summary = {
        "today_count": len(today),
        "today_km": round(sum(t["distance_km"] for t in today), 2),
        "today_min": int(sum(t["duration_min"] for t in today)),
        "today_points": int(sum(t["point_count"] for t in today)),
    }

    points: list[tuple] = []
    if latest:
        points = [(p[0], p[1], p[2]) for p in latest["points"]]
    elif data and data.get("latitude") is not None and data.get("longitude") is not None:
        try:
            lat, lon = float(data["latitude"]), float(data["longitude"])
            if lat != 0 or lon != 0:
                points = [(lat, lon)]
        except (TypeError, ValueError):
            pass

    view = {
        "summary": summary,
        "latest": _trip_brief(latest),
        "trips": [_trip_brief(t) for t in trips[-20:]][::-1],   # 新 → 旧
        "points": points,
        "osm": None,
        "amap_png_b64": "",
        "map_ok": False,
    }
    if len(points) >= 2:
        try:
            view["osm"] = geo.osm_track_tiles(points)
        except Exception:  # noqa: BLE001
            view["osm"] = None
        key = getattr(gw, "amap_key", "") or ""
        if key:
            try:
                png = geo.amap_static_track_png(points, key)
                if png:
                    view["amap_png_b64"] = base64.b64encode(png).decode("ascii")
            except Exception:  # noqa: BLE001
                pass
        view["map_ok"] = bool(view["amap_png_b64"] or (view["osm"] and view["osm"].get("ok")))
    return view
