"""本地轨迹/位置存储（SQLite，标准库 sqlite3）。

隐私设计：
  - 数据库文件与 bydkz.ini 同目录（默认 0600，仅 root 可读），不向任何第三方上传；
  - 位置只在“查询定位”时顺带记录（不做后台轮询，避免唤醒车辆耗电）；
  - 自动清理过期数据（位置默认保留 365 天，行程 730 天）。
"""

from __future__ import annotations

import json
import math
import os
import sqlite3
import threading
import time

_LOCK = threading.Lock()


def _db_path(base_dir: str) -> str:
    return os.path.join(base_dir, "track.db")


def _conn(base_dir: str) -> sqlite3.Connection:
    path = _db_path(base_dir)
    con = sqlite3.connect(path, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return con


def init(base_dir: str) -> None:
    with _LOCK:
        con = _conn(base_dir)
        try:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS positions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    vin TEXT NOT NULL,
                    ts INTEGER NOT NULL,
                    lat REAL,
                    lon REAL,
                    gps_ts INTEGER,
                    source TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_pos_ts ON positions(ts);
                CREATE TABLE IF NOT EXISTS trips (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    vin TEXT NOT NULL,
                    day TEXT,
                    start_time TEXT,
                    end_time TEXT,
                    distance_km REAL,
                    duration_min REAL,
                    start_lat REAL,
                    start_lon REAL,
                    end_lat REAL,
                    end_lon REAL,
                    raw_json TEXT,
                    fetched_at INTEGER
                );
                CREATE INDEX IF NOT EXISTS idx_trip_day ON trips(day);
                CREATE TABLE IF NOT EXISTS kv (
                    k TEXT PRIMARY KEY,
                    v TEXT
                );
                """
            )
            con.commit()
        finally:
            con.close()


def record_position(base_dir: str, vin: str, lat, lon, gps_ts=None, source: str = "gps") -> bool:
    """记录一次定位；与上一条坐标几乎相同（<1e-4 度）且 1 小时内则不重复写。返回是否写入。"""
    try:
        lat_f, lon_f = float(lat), float(lon)
    except (TypeError, ValueError):
        return False
    if lat_f == 0 and lon_f == 0:
        return False
    try:
        gts = int(gps_ts) if gps_ts is not None else 0
    except (TypeError, ValueError):
        gts = 0
    now = int(time.time())
    with _LOCK:
        con = _conn(base_dir)
        try:
            row = con.execute("SELECT lat, lon, ts FROM positions WHERE vin=? ORDER BY id DESC LIMIT 1", (vin,)).fetchone()
            if row and now - int(row["ts"]) < 3600 and abs(float(row["lat"]) - lat_f) < 1e-4 and abs(float(row["lon"]) - lon_f) < 1e-4:
                return False
            con.execute("INSERT INTO positions(vin, ts, lat, lon, gps_ts, source) VALUES(?,?,?,?,?,?)",
                        (vin, now, lat_f, lon_f, gts, source))
            con.execute("DELETE FROM positions WHERE ts < ?", (now - 365 * 86400,))
            con.commit()
            return True
        finally:
            con.close()


def list_positions(base_dir: str, limit: int = 100) -> list[dict]:
    with _LOCK:
        con = _conn(base_dir)
        try:
            rows = con.execute(
                "SELECT id, vin, ts, lat, lon, gps_ts, source FROM positions ORDER BY id DESC LIMIT ?", (int(limit),)
            ).fetchall()
            return [dict(r) for r in rows]
        except sqlite3.Error:
            return []
        finally:
            con.close()


def save_trips(base_dir: str, vin: str, trips: list[dict]) -> int:
    """把行程报表（列表项）按天去重写入；返回新增条数。"""
    if not trips:
        return 0
    now = int(time.time())
    added = 0
    with _LOCK:
        con = _conn(base_dir)
        try:
            for t in trips:
                if not isinstance(t, dict):
                    continue
                day = str(t.get("day") or t.get("date") or "")
                st = str(t.get("startTime") or t.get("beginTime") or "")
                et = str(t.get("endTime") or t.get("finishTime") or "")
                sig = f"{vin}|{day}|{st}|{et}"
                if con.execute("SELECT 1 FROM trips WHERE vin=? AND day=? AND start_time=? AND end_time=?", (vin, day, st, et)).fetchone():
                    continue
                con.execute(
                    "INSERT INTO trips(vin, day, start_time, end_time, distance_km, duration_min, start_lat, start_lon, end_lat, end_lon, raw_json, fetched_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        vin, day, st, et,
                        _num(t.get("distance") or t.get("mileage") or t.get("km")),
                        _num(t.get("duration") or t.get("minutes") or t.get("time")),
                        _num(t.get("startLat") or t.get("beginLat")),
                        _num(t.get("startLon") or t.get("beginLon") or t.get("startLng")),
                        _num(t.get("endLat") or t.get("finishLat")),
                        _num(t.get("endLon") or t.get("finishLon") or t.get("endLng")),
                        json.dumps(t, ensure_ascii=False)[:4000],
                        now,
                    ),
                )
                added += 1
            con.execute("DELETE FROM trips WHERE fetched_at < ?", (now - 730 * 86400,))
            con.commit()
        finally:
            con.close()
    return added


def list_trips(base_dir: str, limit: int = 100) -> list[dict]:
    with _LOCK:
        con = _conn(base_dir)
        try:
            rows = con.execute(
                "SELECT id, vin, day, start_time, end_time, distance_km, duration_min, start_lat, start_lon, end_lat, end_lon, fetched_at"
                " FROM trips ORDER BY day DESC, id DESC LIMIT ?", (int(limit),)
            ).fetchall()
            return [dict(r) for r in rows]
        except sqlite3.Error:
            return []
        finally:
            con.close()


def stats(base_dir: str) -> dict:
    with _LOCK:
        con = _conn(base_dir)
        try:
            p = con.execute("SELECT COUNT(*) AS c, MIN(ts) AS first, MAX(ts) AS last FROM positions").fetchone()
            t = con.execute("SELECT COUNT(*) AS c FROM trips").fetchone()
            size = os.path.getsize(_db_path(base_dir)) if os.path.exists(_db_path(base_dir)) else 0
            return {
                "positions": int(p["c"] or 0),
                "first_ts": int(p["first"] or 0),
                "last_ts": int(p["last"] or 0),
                "trips": int(t["c"] or 0),
                "db_bytes": size,
            }
        except sqlite3.Error:
            return {"positions": 0, "trips": 0, "db_bytes": 0}
        finally:
            con.close()


def positions_since(base_dir: str, since_ts: int, limit: int = 20000) -> list[dict]:
    """按时间升序取某时刻之后的定位点（用于行程切分）。"""
    with _LOCK:
        con = _conn(base_dir)
        try:
            rows = con.execute(
                "SELECT id, vin, ts, lat, lon, gps_ts, source FROM positions WHERE ts >= ? ORDER BY ts ASC, id ASC LIMIT ?",
                (int(since_ts), int(limit)),
            ).fetchall()
            return [dict(r) for r in rows]
        except sqlite3.Error:
            return []
        finally:
            con.close()


def kv_get(base_dir: str, key: str, default: str = "") -> str:
    with _LOCK:
        con = _conn(base_dir)
        try:
            row = con.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
            return str(row["v"]) if row and row["v"] is not None else default
        except sqlite3.Error:
            return default
        finally:
            con.close()


def kv_set(base_dir: str, key: str, value) -> None:
    with _LOCK:
        con = _conn(base_dir)
        try:
            con.execute("INSERT INTO kv(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (key, str(value)))
            con.commit()
        except sqlite3.Error:
            pass
        finally:
            con.close()


def haversine_m(lat1, lon1, lat2, lon2) -> float:
    """两点球面距离（米）。"""
    try:
        p1, p2 = math.radians(float(lat1)), math.radians(float(lat2))
        dphi = p2 - p1
        dl = math.radians(float(lon2) - float(lon1))
        a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
        return 2 * 6371000.0 * math.asin(min(1.0, math.sqrt(a)))
    except (TypeError, ValueError):
        return 0.0


def derive_trips(points: list[dict], gap_sec: int = 1800, min_km: float = 0.2) -> list[dict]:
    """把按时间升序的定位点切分成行程：相邻点间隔 > gap_sec 视为停车并断开；累计里程 >= min_km 才算一次行程。"""
    trips: list[dict] = []
    cur: list[dict] = []
    prev = None

    def flush():
        nonlocal cur
        if len(cur) >= 2:
            dist = 0.0
            for a, b in zip(cur, cur[1:]):
                dist += haversine_m(a["lat"], a["lon"], b["lat"], b["lon"])
            km = dist / 1000.0
            if km >= min_km:
                first, last = cur[0], cur[-1]
                trips.append({
                    "start_ts": int(first["ts"]),
                    "end_ts": int(last["ts"]),
                    "distance_km": round(km, 2),
                    "duration_min": max(1, int(round((int(last["ts"]) - int(first["ts"])) / 60.0))),
                    "point_count": len(cur),
                    "start_lat": float(first["lat"]),
                    "start_lon": float(first["lon"]),
                    "end_lat": float(last["lat"]),
                    "end_lon": float(last["lon"]),
                    "points": [(float(p["lat"]), float(p["lon"]), int(p["ts"])) for p in cur],
                })
        cur = []

    for p in points or []:
        try:
            lat_f, lon_f = float(p.get("lat")), float(p.get("lon"))
        except (TypeError, ValueError):
            continue
        if lat_f == 0 and lon_f == 0:
            continue
        item = {"ts": int(p.get("ts") or 0), "lat": lat_f, "lon": lon_f}
        if prev is not None and item["ts"] - prev["ts"] > gap_sec:
            flush()
        cur.append(item)
        prev = item
    flush()
    return trips


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None
