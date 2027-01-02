"""本地轨迹/位置存储（SQLite，标准库 sqlite3）。

隐私设计：
  - 数据库文件与 bydkz.ini 同目录（默认 0600，仅 root 可读），不向任何第三方上传；
  - 位置在行驶中由轨迹记录器自动写入（tracker.py），不向第三方上传；
  - 保留策略：超过保留期（位置默认 365 天）的数据不会自动删除，而是进入“待处理”状态，
    由用户自行选择：保留（延长一年）/ 导出（GPX/JSON/CSV）/ 丢弃（删除）。
"""

from __future__ import annotations

import csv
import io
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
            # 迁移：旧库补 keep_until 列（用户选择“保留”后延长的截止时间，0=未延长）
            for tbl in ("positions", "trips"):
                cols = {r[1] for r in con.execute(f"PRAGMA table_info({tbl})").fetchall()}
                if "keep_until" not in cols:
                    con.execute(f"ALTER TABLE {tbl} ADD COLUMN keep_until INTEGER DEFAULT 0")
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
            # 过期数据不自动删除：留给用户选择保留/导出/丢弃（见 expire_stats/keep_expired/drop_expired）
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
            # 过期行程同样不自动删除，交给用户选择（expire_stats/keep_expired/drop_expired）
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


def derive_trips(points: list[dict], gap_sec: int = 600, min_km: float = 0.2, max_kmh: float = 200.0) -> list[dict]:
    """把按时间升序的定位点切分成行程。

    断开条件（避免“直线穿越”的假轨迹/虚增里程）：
      - 相邻点时间间隔 > gap_sec（默认 10 分钟，停车或采集中断）；
      - 或按时间推算的隐含速度 > max_kmh（默认 200 km/h，说明中间丢了点，不连直线）。
    累计里程 >= min_km 才算一次行程。
    """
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
        if prev is not None:
            dt = item["ts"] - prev["ts"]
            if dt > gap_sec:
                flush()
            elif dt > 0:
                d_m = haversine_m(prev["lat"], prev["lon"], lat_f, lon_f)
                if d_m / dt * 3.6 > max_kmh:
                    flush()
        cur.append(item)
        prev = item
    flush()
    return trips


# ---------------------------------------------------------------- 保留策略（满一年后由用户选择：保留 / 导出 / 丢弃）

KEEP_DAYS_POS = 365
KEEP_DAYS_TRIPS = 730


def expire_stats(base_dir: str, keep_days: int = KEEP_DAYS_POS, trip_days: int = KEEP_DAYS_TRIPS) -> dict:
    """统计超过保留期、等待用户处理的数据（已选择保留且未到期的不计）。"""
    now = int(time.time())
    p_cut = now - int(keep_days) * 86400
    t_cut = now - int(trip_days) * 86400
    with _LOCK:
        con = _conn(base_dir)
        try:
            p = con.execute(
                "SELECT COUNT(*) AS c, MIN(ts) AS first, MAX(ts) AS last FROM positions WHERE ts < ? AND COALESCE(keep_until,0) < ?",
                (p_cut, now)).fetchone()
            t = con.execute(
                "SELECT COUNT(*) AS c, MIN(fetched_at) AS first, MAX(fetched_at) AS last FROM trips WHERE fetched_at < ? AND COALESCE(keep_until,0) < ?",
                (t_cut, now)).fetchone()
            total = con.execute("SELECT COUNT(*) AS c FROM positions").fetchone()
            return {
                "positions": int(p["c"] or 0),
                "positions_first_ts": int(p["first"] or 0),
                "positions_last_ts": int(p["last"] or 0),
                "trips": int(t["c"] or 0),
                "total_positions": int(total["c"] or 0),
                "keep_days": int(keep_days),
                "trip_days": int(trip_days),
                "now": now,
            }
        except sqlite3.Error:
            return {"positions": 0, "positions_first_ts": 0, "positions_last_ts": 0, "trips": 0,
                    "total_positions": 0, "keep_days": int(keep_days), "trip_days": int(trip_days), "now": now}
        finally:
            con.close()


def keep_expired(base_dir: str, extend_days: int = 365, keep_days: int = KEEP_DAYS_POS, trip_days: int = KEEP_DAYS_TRIPS) -> dict:
    """用户选择“保留”：把当前已过期的数据延长 extend_days 天（到期后会再次询问）。"""
    now = int(time.time())
    until = now + int(extend_days) * 86400
    p_cut = now - int(keep_days) * 86400
    t_cut = now - int(trip_days) * 86400
    with _LOCK:
        con = _conn(base_dir)
        try:
            c1 = con.execute("UPDATE positions SET keep_until=? WHERE ts < ? AND COALESCE(keep_until,0) < ?", (until, p_cut, now)).rowcount
            c2 = con.execute("UPDATE trips SET keep_until=? WHERE fetched_at < ? AND COALESCE(keep_until,0) < ?", (until, t_cut, now)).rowcount
            con.commit()
            return {"kept_positions": int(c1 or 0), "kept_trips": int(c2 or 0), "keep_until": until}
        except sqlite3.Error:
            return {"kept_positions": 0, "kept_trips": 0, "keep_until": until}
        finally:
            con.close()


def drop_expired(base_dir: str, keep_days: int = KEEP_DAYS_POS, trip_days: int = KEEP_DAYS_TRIPS) -> dict:
    """用户选择“丢弃”：删除当前已过期的数据（已选择保留且未到期的不删）。"""
    now = int(time.time())
    p_cut = now - int(keep_days) * 86400
    t_cut = now - int(trip_days) * 86400
    with _LOCK:
        con = _conn(base_dir)
        try:
            c1 = con.execute("DELETE FROM positions WHERE ts < ? AND COALESCE(keep_until,0) < ?", (p_cut, now)).rowcount
            c2 = con.execute("DELETE FROM trips WHERE fetched_at < ? AND COALESCE(keep_until,0) < ?", (t_cut, now)).rowcount
            con.commit()
            try:
                con.execute("VACUUM")
            except sqlite3.Error:
                pass
            return {"dropped_positions": int(c1 or 0), "dropped_trips": int(c2 or 0)}
        except sqlite3.Error:
            return {"dropped_positions": 0, "dropped_trips": 0}
        finally:
            con.close()


def export_rows(base_dir: str) -> tuple[list[dict], list[dict]]:
    with _LOCK:
        con = _conn(base_dir)
        try:
            pos = [dict(r) for r in con.execute(
                "SELECT ts, lat, lon, gps_ts, source FROM positions ORDER BY ts ASC, id ASC").fetchall()]
            tr = [dict(r) for r in con.execute(
                "SELECT day, start_time, end_time, distance_km, duration_min, start_lat, start_lon, end_lat, end_lon"
                " FROM trips ORDER BY day ASC, id ASC").fetchall()]
            return pos, tr
        except sqlite3.Error:
            return [], []
        finally:
            con.close()


def export_bytes(base_dir: str, fmt: str = "json") -> tuple[bytes, str, str]:
    """导出全部轨迹数据。返回 (数据, 建议文件名, content-type)。fmt: json / gpx / csv。"""
    pos, tr = export_rows(base_dir)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    fmt = (fmt or "json").lower()
    if fmt == "gpx":
        lines = ['<?xml version="1.0" encoding="UTF-8"?>',
                 '<gpx version="1.1" creator="BYD远程 (bydkz)" xmlns="http://www.topografix.com/GPX/1/1">',
                 '  <metadata><name>BYD远程 轨迹导出</name><time>'
                 + time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()) + '</time></metadata>']
        segs: list[list[dict]] = []
        cur: list[dict] = []
        prev_pt = None
        for p in pos:
            if p.get("lat") is None or p.get("lon") is None:
                continue
            ts = int(p.get("ts") or 0)
            if prev_pt is not None:
                dt = ts - int(prev_pt.get("ts") or 0)
                cut = dt > 600
                if not cut and dt > 0:
                    d_m = haversine_m(prev_pt["lat"], prev_pt["lon"], p["lat"], p["lon"])
                    cut = (d_m / dt * 3.6 > 200.0)
                if cut:
                    segs.append(cur)
                    cur = []
            cur.append(p)
            prev_pt = p
        if cur:
            segs.append(cur)
        for i, seg in enumerate(segs):
            lines.append('  <trk><name>行程 %d</name><trkseg>' % (i + 1))
            for p in seg:
                t = int(p.get("gps_ts") or p.get("ts") or 0)
                lines.append('    <trkpt lat="%.6f" lon="%.6f"><time>%s</time></trkpt>' % (
                    float(p["lat"]), float(p["lon"]), time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))))
            lines.append('  </trkseg></trk>')
        lines.append('</gpx>')
        return ("\n".join(lines) + "\n").encode("utf-8"), f"bydkz-track-{stamp}.gpx", "application/gpx+xml; charset=utf-8"
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["ts", "time_local", "lat", "lon", "gps_ts", "source"])
        for p in pos:
            t = int(p.get("ts") or 0)
            w.writerow([t, time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(t + 8 * 3600)),
                        p.get("lat"), p.get("lon"), p.get("gps_ts"), p.get("source")])
        return ("\ufeff" + buf.getvalue()).encode("utf-8"), f"bydkz-track-{stamp}.csv", "text/csv; charset=utf-8"
    data = {
        "exported_at": int(time.time()),
        "exported_at_local": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() + 8 * 3600)),
        "note": "BYD远程 本地轨迹库导出（时间为 Unix 秒；lat/lon 为车端 WGS84 坐标）",
        "positions": pos,
        "trips": tr,
    }
    return (json.dumps(data, ensure_ascii=False, indent=1) + "\n").encode("utf-8"), f"bydkz-track-{stamp}.json", "application/json; charset=utf-8"


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None
