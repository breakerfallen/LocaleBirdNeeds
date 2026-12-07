"""
Heard: the birds a BirdWeather PUC station hears.

Mirrors the station's detections from BirdWeather's public GraphQL API into a
local SQLite file (data/heard.db) and answers queries over them. Moved here
from the AvianVisitors PUC build (puc/server.py); the queries keep the JSON
shapes of AvianVisitors' birdnet-api.php so its Stats page can come over later.

server.py owns the HTTP side: it calls configure() with the "birdweather"
block of config.json, start() when the Heard source is on, then the functions
below per request. Stdlib only.
"""
import datetime
import json
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.request

try:
    from zoneinfo import ZoneInfo
except ImportError:  # Python < 3.9
    ZoneInfo = None

BIRDWEATHER_GRAPHQL = "https://app.birdweather.com/graphql"
USER_AGENT = "LocaleBirdNeeds-Heard/1.0"
PAGE_SIZE = 500
ALL_HOURS = 1000000  # the "ALL" window

DEFAULTS = {
    # The PUC's public station number: the digits in https://app.birdweather.com/stations/<id>
    "station_id": "",
    "backfill_days": "all",   # history to pull on first run: "all" (from the station's first detection) or a number of days
    "poll_seconds": 120,      # how often to ask BirdWeather for new detections
    "min_confidence": 0.0,    # drop detections below this (0..1)
    "timezone": "",           # blank: use the station's timezone from BirdWeather
}

CFG = dict(DEFAULTS)
DB_PATH = None


def configure(raw, data_dir):
    """Validate the "birdweather" block of config.json. Returns an error
    message when the Heard source can't run, else None."""
    global DB_PATH
    cfg = dict(DEFAULTS)
    if isinstance(raw, dict):
        for key in DEFAULTS:
            if key in raw:
                cfg[key] = raw[key]
    if os.environ.get("BIRDWEATHER_STATION_ID"):
        cfg["station_id"] = os.environ["BIRDWEATHER_STATION_ID"]
    sid = str(cfg["station_id"]).strip()
    if not re.fullmatch(r"[1-9][0-9]{0,9}", sid):
        return ('config.json needs "birdweather": {"station_id": ...}, the number in the '
                "PUC's BirdWeather page URL, https://app.birdweather.com/stations/<id>")
    try:
        cfg["station_id"] = sid
        if str(cfg["backfill_days"]).strip().lower() == "all":
            cfg["backfill_days"] = "all"
        else:
            cfg["backfill_days"] = max(1, min(3650, int(cfg["backfill_days"])))
        cfg["poll_seconds"] = max(30, int(cfg["poll_seconds"]))
        cfg["min_confidence"] = max(0.0, min(1.0, float(cfg["min_confidence"])))
        cfg["timezone"] = str(cfg["timezone"] or "")
    except (TypeError, ValueError) as e:
        return 'config.json "birdweather" has a bad value (%s)' % e
    CFG.clear()
    CFG.update(cfg)
    DB_PATH = os.path.join(data_dir, "heard.db")
    return None


# --------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS detections (
    detection_id INTEGER PRIMARY KEY,
    Date TEXT NOT NULL,
    Time TEXT NOT NULL,
    Sci_Name TEXT NOT NULL,
    Com_Name TEXT NOT NULL,
    Confidence REAL NOT NULL,
    Score REAL,
    Certainty TEXT,
    File_Name TEXT,
    Clip_Start REAL,
    Clip_End REAL,
    Timestamp TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS detections_date ON detections (Date, Time);
CREATE INDEX IF NOT EXISTS detections_sci ON detections (Sci_Name, Date, Time);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


def db_connect():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def db_init():
    conn = db_connect()
    with conn:
        conn.executescript(SCHEMA)
    conn.close()


def meta_get(conn, key, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def meta_set(conn, key, value):
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, str(value)))


# --------------------------------------------------------------------------
# BirdWeather sync
# --------------------------------------------------------------------------

class SyncState:
    lock = threading.Lock()
    station_name = ""
    timezone = ""
    last_sync = None
    last_error = ""
    backfilled = False


def graphql(query, variables=None, timeout=60):
    body = json.dumps({"query": query, "variables": variables or {}}).encode()
    req = urllib.request.Request(
        BIRDWEATHER_GRAPHQL, data=body,
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        payload = json.loads(r.read(20_000_000))
    if not isinstance(payload, dict) or payload.get("errors"):
        raise RuntimeError("BirdWeather error: %s" % json.dumps(payload.get("errors"))[:300])
    return payload["data"]


STATION_QUERY = """
query Station($id: ID!) {
  station(id: $id) { id name timezone earliestDetectionAt latestDetectionAt coords { lat lon } }
}
"""

DETECTIONS_QUERY = """
query Detections($ids: [ID!]!, $period: InputDuration!, $first: Int!, $after: String) {
  detections(stationIds: $ids, period: $period, first: $first, after: $after) {
    totalCount
    pageInfo { hasNextPage endCursor }
    nodes {
      id timestamp confidence score certainty
      species { scientificName commonName }
      soundscape { url startTime endTime }
    }
  }
}
"""


def local_clock(iso_timestamp):
    """BirdWeather stamps every detection with the station's own UTC offset,
    so the wall-clock part of the string is already station-local."""
    dt = datetime.datetime.fromisoformat(iso_timestamp)
    return dt.strftime("%Y-%m-%d"), dt.strftime("%H:%M:%S")


def store_nodes(conn, nodes):
    """Insert detections; return how many were new."""
    new = 0
    for node in nodes:
        try:
            det_id = int(node["id"])
            sp = node["species"] or {}
            sci = (sp.get("scientificName") or "").strip()
            if not sci:
                continue
            conf = float(node.get("confidence") or 0)
            if conf < CFG["min_confidence"]:
                continue
            date, tm = local_clock(node["timestamp"])
            sc = node.get("soundscape") or {}
            cur = conn.execute(
                "INSERT OR IGNORE INTO detections (detection_id, Date, Time, Sci_Name, Com_Name, Confidence, "
                "Score, Certainty, File_Name, Clip_Start, Clip_End, Timestamp) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (det_id, date, tm, sci, (sp.get("commonName") or sci).strip(), conf,
                 node.get("score"), node.get("certainty"), sc.get("url"),
                 sc.get("startTime"), sc.get("endTime"), node["timestamp"]),
            )
            new += cur.rowcount
        except (KeyError, TypeError, ValueError):
            continue
    return new


def fetch_station(conn):
    data = graphql(STATION_QUERY, {"id": CFG["station_id"]})
    station = data.get("station")
    if not station or str(station.get("id")) != CFG["station_id"]:
        raise RuntimeError("BirdWeather station %s was not found" % CFG["station_id"])
    with conn:
        meta_set(conn, "station_name", station.get("name") or "")
        meta_set(conn, "timezone", station.get("timezone") or "")
        coords = station.get("coords") or {}
        meta_set(conn, "lat", coords.get("lat") or "")
        meta_set(conn, "lon", coords.get("lon") or "")
        meta_set(conn, "earliest", station.get("earliestDetectionAt") or "")
    with SyncState.lock:
        SyncState.station_name = station.get("name") or ""
        SyncState.timezone = CFG["timezone"] or station.get("timezone") or ""
    return station


def sync_period(conn, days, stop_when_known=False, log=print):
    """Walk BirdWeather's detections (newest first) for the last `days` days.
    With stop_when_known, stop at the first page that adds nothing new."""
    after = None
    total_new = 0
    pages = 0
    while True:
        data = graphql(DETECTIONS_QUERY, {
            "ids": [CFG["station_id"]],
            "period": {"count": days, "unit": "day"},
            "first": PAGE_SIZE,
            "after": after,
        })
        block = data["detections"]
        nodes = block.get("nodes") or []
        with conn:
            new = store_nodes(conn, nodes)
        total_new += new
        pages += 1
        if pages == 1 and not stop_when_known:
            log("  %s detections in the last %d days on BirdWeather" % (block.get("totalCount"), days))
        info = block.get("pageInfo") or {}
        if not info.get("hasNextPage") or not nodes:
            break
        if stop_when_known and new == 0:
            break
        after = info.get("endCursor")
        if not stop_when_known and pages % 10 == 0:
            log("  ... %d pages, %d stored" % (pages, total_new))
    return total_new


def backfill_span(conn):
    """Days of history to pull: the configured number, or for "all" every day
    back to the station's first detection (the Stats page's ALL and First
    Detections need the whole history)."""
    if CFG["backfill_days"] != "all":
        return CFG["backfill_days"]
    try:
        first = datetime.datetime.fromisoformat(meta_get(conn, "earliest") or "")
        if first.tzinfo is None:
            first = first.replace(tzinfo=datetime.timezone.utc)
        span = (datetime.datetime.now(datetime.timezone.utc) - first).days + 2
        return max(1, min(3650, span))
    except ValueError:
        return 3650


def sync_loop():
    conn = db_connect()
    first = True
    while True:
        try:
            fetch_station(conn)
            if first:
                done = meta_get(conn, "backfill_days")
                if done != str(CFG["backfill_days"]):
                    days = backfill_span(conn)
                    print("  Heard: backfilling %d days from BirdWeather station %s ..." % (
                        days, CFG["station_id"]))
                    n = sync_period(conn, days)
                    with conn:
                        meta_set(conn, "backfill_days", CFG["backfill_days"])
                    print("  Heard: stored %d new detections" % n)
                first = False
            n = sync_period(conn, 1, stop_when_known=True)
            if n:
                print("  Heard %s  +%d detections" % (time.strftime("%H:%M:%S"), n))
            with SyncState.lock:
                SyncState.last_sync = time.time()
                SyncState.last_error = ""
                SyncState.backfilled = True
            with conn:
                meta_set(conn, "last_sync", datetime.datetime.now(datetime.timezone.utc).isoformat())
        except Exception as exc:  # keep polling through outages
            with SyncState.lock:
                SyncState.last_error = str(exc)
            print("  Heard sync failed: %s" % exc, file=sys.stderr)
        time.sleep(CFG["poll_seconds"])


def start():
    """Create the database and start mirroring the station in the background."""
    db_init()
    threading.Thread(target=sync_loop, name="birdweather-sync", daemon=True).start()


def status():
    with SyncState.lock:
        return {
            "station_id": CFG["station_id"], "station_name": SyncState.station_name,
            "timezone": SyncState.timezone, "backfilled": SyncState.backfilled,
            "last_sync": SyncState.last_sync, "last_error": SyncState.last_error,
        }


# --------------------------------------------------------------------------
# Station clock
# --------------------------------------------------------------------------

def station_tz():
    name = CFG["timezone"] or SyncState.timezone
    if name and ZoneInfo is not None:
        try:
            return ZoneInfo(name)
        except Exception:
            pass
    return None


def station_now():
    tz = station_tz()
    now = datetime.datetime.now(tz) if tz else datetime.datetime.now()
    return now.replace(microsecond=0)


def valid_iso_date(s):
    try:
        return datetime.date.fromisoformat(s).isoformat() == s
    except (TypeError, ValueError):
        return False


# --------------------------------------------------------------------------
# Queries (AvianVisitors' birdnet-api.php actions)
# --------------------------------------------------------------------------

class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def q_rows(conn, sql, bind=()):
    return [dict(r) for r in conn.execute(sql, bind).fetchall()]


def q_one(conn, sql, bind=()):
    r = conn.execute(sql, bind).fetchone()
    return dict(r) if r else None


def date_context(params):
    now = station_now()
    today = now.strftime("%Y-%m-%d")
    asked = params.get("date")
    if asked is not None and (not valid_iso_date(asked) or asked > today):
        raise ApiError(400, "bad date")
    date = asked or today
    is_today = date == today
    anchor = now.strftime("%Y-%m-%d %H:%M:%S") if is_today else date + " 23:59:59"
    return {"date": date, "today": today, "is_today": is_today, "anchor": anchor}


def window_clause(hours):
    through = "DATETIME(Date||' '||Time) <= DATETIME(:anchor)"
    if hours >= ALL_HOURS:
        return through
    return through + " AND DATETIME(Date||' '||Time) > DATETIME(:anchor,'-%d hours')" % hours


def as_of():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def int_param(params, key, default, low, high):
    try:
        return max(low, min(high, int(params.get(key, default))))
    except (TypeError, ValueError):
        return default


def api_stats(conn, params):
    ctx = date_context(params)
    bind = {"anchor": ctx["anchor"]}
    total = q_one(conn, "SELECT COUNT(*) AS n FROM detections WHERE DATETIME(Date||' '||Time) <= DATETIME(:anchor)", bind)["n"]
    species = q_one(conn, "SELECT COUNT(DISTINCT Sci_Name) AS n FROM detections WHERE DATETIME(Date||' '||Time) <= DATETIME(:anchor)", bind)["n"]
    day = q_one(conn, "SELECT COUNT(*) AS n FROM detections WHERE Date = ?", (ctx["date"],))["n"]
    day_spec = q_one(conn, "SELECT COUNT(DISTINCT Sci_Name) AS n FROM detections WHERE Date = ?", (ctx["date"],))["n"]
    last_hour = q_one(conn, "SELECT COUNT(*) AS n FROM detections WHERE " + window_clause(1), bind)["n"]
    week = q_one(conn, "SELECT COUNT(*) AS n FROM detections WHERE " + window_clause(168), bind)["n"]
    week_spec = q_one(conn, "SELECT COUNT(DISTINCT Sci_Name) AS n FROM detections WHERE " + window_clause(168), bind)["n"]
    first = q_one(conn, "SELECT MIN(Date) AS d FROM detections WHERE DATETIME(Date||' '||Time) <= DATETIME(:anchor)", bind)
    return {
        "totals": {"detections": total, "species": species},
        "today": {"detections": day, "species": day_spec},
        "last_hour": {"detections": last_hour},
        "week": {"detections": week, "species": week_spec},
        "started": first["d"] if first else None,
        "date": ctx["date"], "station_date": ctx["today"], "is_today": ctx["is_today"],
        "anchor": ctx["anchor"], "as_of": as_of(),
    }


def api_lifelist(conn, params):
    rs = q_rows(conn,
        "SELECT Sci_Name AS sci, Com_Name AS com, MIN(Date||' '||Time) AS first_seen, "
        "MAX(Date||' '||Time) AS last_seen, COUNT(*) AS n, MAX(Confidence) AS best_conf "
        "FROM detections GROUP BY Sci_Name ORDER BY first_seen ASC")
    return {"species": rs, "as_of": as_of()}


def api_recent(conn, params):
    hours = int_param(params, "hours", 24, 1, ALL_HOURS)
    ctx = date_context(params)
    bind = {"anchor": ctx["anchor"]}
    where = window_clause(hours)
    window_start = None
    if hours < ALL_HOURS:
        window_start = q_one(conn, "SELECT DATETIME(:anchor,'-%d hours') AS t" % hours, bind)["t"]
    rs = q_rows(conn,
        "SELECT Sci_Name AS sci, Com_Name AS com, COUNT(*) AS n, MAX(Confidence) AS best_conf, "
        "MAX(Date||' '||Time) AS last_seen FROM detections WHERE " + where +
        " GROUP BY Sci_Name ORDER BY last_seen DESC", bind)
    for r in rs:
        best = q_one(conn,
            "SELECT detection_id, File_Name AS file, Date AS d, Time AS t, Confidence AS conf "
            "FROM detections WHERE Sci_Name = :sn AND " + where + " ORDER BY Confidence DESC LIMIT 1",
            dict(bind, sn=r["sci"]))
        r["top_file"] = str(best["detection_id"]) if best else None
        r["detection_id"] = best["detection_id"] if best else None
        r["top_at"] = (best["d"] + " " + best["t"]) if best else None
    return {
        "hours": hours, "date": ctx["date"], "station_date": ctx["today"], "is_today": ctx["is_today"],
        "anchor": ctx["anchor"], "reset_at_midnight": False, "midnight_clamped": False,
        "window_start": window_start, "species": rs, "as_of": as_of(),
    }


def api_species(conn, params):
    sci = params.get("sci", "")
    if not sci:
        raise ApiError(400, "sci= required")
    limit = int_param(params, "limit", 500, 1, 1000)
    offset = int_param(params, "offset", 0, 0, 10**9)
    dets = q_rows(conn,
        "SELECT detection_id, Date AS d, Time AS t, CAST(detection_id AS TEXT) AS file, Confidence AS conf "
        "FROM detections WHERE Sci_Name = ? ORDER BY Date DESC, Time DESC LIMIT ? OFFSET ?",
        (sci, limit, offset))
    summary = q_one(conn,
        "SELECT Com_Name AS com, COUNT(*) AS total, MIN(Date||' '||Time) AS first_seen, "
        "MAX(Date||' '||Time) AS last_seen, MAX(Confidence) AS best_conf FROM detections WHERE Sci_Name = ?",
        (sci,))
    # One row per station day over the last 30 days (missing days have none),
    # for the species page's daily chart.
    anchor = station_now().strftime("%Y-%m-%d")
    daily = q_rows(conn,
        "SELECT Date AS date, COUNT(*) AS detections FROM detections "
        "WHERE Sci_Name = :s AND Date >= DATE(:a,'-29 day') AND Date <= :a GROUP BY Date ORDER BY Date",
        {"s": sci, "a": anchor})
    return {"sci": sci, "summary": summary, "detections": dets, "daily": daily, "today": anchor,
            "page": {"limit": limit, "offset": offset, "returned": len(dets)}}


def api_timeseries(conn, params):
    days = int_param(params, "days", 30, 1, 90)
    anchor = station_now().strftime("%Y-%m-%d")
    daily = q_rows(conn,
        "SELECT Date AS date, COUNT(*) AS detections, COUNT(DISTINCT Sci_Name) AS species FROM detections "
        "WHERE Date >= DATE(:a,'-%d day') AND Date <= :a GROUP BY Date ORDER BY Date" % (days - 1), {"a": anchor})
    by_hour = q_rows(conn,
        "SELECT CAST(strftime('%H', Time) AS INT) AS hour, COUNT(*) AS detections FROM detections "
        "WHERE Date >= DATE(:a,'-30 day') AND Date <= :a GROUP BY hour ORDER BY hour", {"a": anchor})
    return {"days": days, "daily": daily, "by_hour": by_hour, "as_of": as_of()}


def api_firstseen(conn, params):
    limit = int_param(params, "limit", 10, 1, 50)
    ctx = date_context(params)
    rs = q_rows(conn,
        "SELECT Sci_Name AS sci, Com_Name AS com, MIN(Date||' '||Time) AS first_seen, COUNT(*) AS total "
        "FROM detections WHERE DATETIME(Date||' '||Time) <= DATETIME(:anchor) "
        "GROUP BY Sci_Name ORDER BY first_seen DESC LIMIT :lim", {"anchor": ctx["anchor"], "lim": limit})
    return {"date": ctx["date"], "station_date": ctx["today"], "is_today": ctx["is_today"],
            "species": rs, "as_of": as_of()}


def api_calendar(conn, params):
    today = station_now().strftime("%Y-%m-%d")
    rs = q_rows(conn,
        "SELECT Date AS date, COUNT(*) AS detections, COUNT(DISTINCT Sci_Name) AS species FROM detections "
        "WHERE Date <= ? GROUP BY Date ORDER BY Date", (today,))
    return {"station_date": today, "first_date": rs[0]["date"] if rs else None,
            "last_date": rs[-1]["date"] if rs else None, "days": rs, "as_of": as_of()}


def api_rhythm(conn, params):
    days = int_param(params, "days", 7, 1, 30)
    hours = int_param(params, "hours", 24, 1, ALL_HOURS)
    ctx = date_context(params)
    slot = "(CAST(strftime('%H', Time) AS INT) * 60 + CAST(strftime('%M', Time) AS INT))"
    day = ctx["date"]
    mode = "week" if hours == 168 else ("all-day" if hours >= ALL_HOURS else "day")
    if mode == "week":
        today = q_rows(conn,
            "SELECT %s AS slot, ROUND(COUNT(*) * 1.0 / 7, 2) AS detections FROM detections "
            "WHERE DATETIME(Date||' '||Time) > DATETIME(:anchor,'-168 hours') "
            "AND DATETIME(Date||' '||Time) <= DATETIME(:anchor) GROUP BY slot ORDER BY slot" % slot,
            {"anchor": ctx["anchor"]})
        avg = q_rows(conn,
            "SELECT %s AS slot, ROUND(COUNT(*) * 1.0 / 7, 2) AS avg FROM detections "
            "WHERE DATETIME(Date||' '||Time) > DATETIME(:anchor,'-336 hours') "
            "AND DATETIME(Date||' '||Time) <= DATETIME(:anchor,'-168 hours') GROUP BY slot ORDER BY slot" % slot,
            {"anchor": ctx["anchor"]})
    else:
        today = q_rows(conn,
            "SELECT %s AS slot, COUNT(*) AS detections FROM detections WHERE Date = ? GROUP BY slot ORDER BY slot" % slot,
            (day,))
        avg = q_rows(conn,
            "SELECT %s AS slot, ROUND(COUNT(*) * 1.0 / %d, 2) AS avg FROM detections "
            "WHERE Date >= DATE(:d,'-%d day') AND Date < :d GROUP BY slot ORDER BY slot" % (slot, days, days),
            {"d": day})
    now = station_now()
    now_slot = (now.hour * 60 + now.minute) if (ctx["is_today"] and mode != "week") else 1439
    range_start = max(0, now_slot - 59) if hours <= 1 else (max(0, now_slot - 719) if hours <= 12 else 0)
    range_end = now_slot if hours <= 12 else 1439
    return {
        "days": days, "hours": hours, "mode": mode, "date": day, "station_date": ctx["today"],
        "is_today": ctx["is_today"], "slots": 1440, "today": today, "avg": avg,
        "now_slot": now_slot, "now_hour": now_slot // 60,
        "range_start_slot": range_start, "range_end_slot": range_end, "as_of": as_of(),
    }


def api_hourly(conn, params):
    ctx = date_context(params)
    limit = int_param(params, "limit", 15, 1, 30)
    rs = q_rows(conn,
        "WITH top AS (SELECT Sci_Name FROM detections WHERE Date = :d "
        "GROUP BY Sci_Name ORDER BY COUNT(*) DESC, Sci_Name ASC LIMIT :lim) "
        "SELECT d.Sci_Name AS sci, d.Com_Name AS com, CAST(strftime('%H', d.Time) AS INT) AS hour, COUNT(*) AS n "
        "FROM detections d JOIN top ON top.Sci_Name = d.Sci_Name WHERE d.Date = :d GROUP BY d.Sci_Name, hour",
        {"d": ctx["date"], "lim": limit})
    species = {}
    for r in rs:
        entry = species.setdefault(r["sci"], {"sci": r["sci"], "com": r["com"], "total": 0, "hours": []})
        entry["hours"].append({"hour": int(r["hour"]), "n": int(r["n"])})
        entry["total"] += int(r["n"])
    out = sorted(species.values(), key=lambda s: (-s["total"], s["sci"]))
    return {
        "date": ctx["date"], "station_date": ctx["today"], "is_today": ctx["is_today"],
        "anchor_hour": station_now().hour if ctx["is_today"] else 23,
        "species": out, "as_of": as_of(),
    }


ARRIVAL_GAP_DAYS = 14  # silent at least this long, then heard again = a fresh arrival


def _age_s(now, stamp):
    """Seconds from a station-local "YYYY-MM-DD HH:MM:SS" to now."""
    try:
        t = datetime.datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None
    return max(0, int((now.replace(tzinfo=None) - t).total_seconds()))


def collage(hours):
    """Every species heard in the last `hours` (ALL_HOURS = all time), with
    what the collage's pill and flight rule need:
      last_heard_s   seconds since it was last heard
      heard_today    detections today (station date)
      best_conf      best confidence within the window
      arrival_s      seconds since it last *arrived* (first heard, or heard
                     again after ARRIVAL_GAP_DAYS of silence); None when that
                     arrival falls in the mirror's first ARRIVAL_GAP_DAYS,
                     where a newcomer can't be told from a bird that was
                     always around."""
    now = station_now()
    anchor = now.strftime("%Y-%m-%d %H:%M:%S")
    today = now.strftime("%Y-%m-%d")
    conn = db_connect()
    try:
        rows = q_rows(conn,
            "SELECT Sci_Name AS sci, MAX(Com_Name) AS com, MAX(Date||' '||Time) AS last_heard, "
            "MAX(Confidence) AS best_conf FROM detections WHERE " + window_clause(hours) +
            " GROUP BY Sci_Name", {"anchor": anchor})
        if not rows:
            return []
        today_n = {r["sci"]: r["n"] for r in q_rows(conn,
            "SELECT Sci_Name AS sci, COUNT(*) AS n FROM detections WHERE Date = ? GROUP BY Sci_Name", (today,))}
        start = q_one(conn, "SELECT MIN(Date||' '||Time) AS t FROM detections")["t"]
        # The latest arrival per species: its first detection ever, or one that
        # follows a silence of ARRIVAL_GAP_DAYS or more.
        arrivals = {r["sci"]: r["t"] for r in q_rows(conn,
            "SELECT sci, MAX(t) AS t FROM ("
            "  SELECT Sci_Name AS sci, Date||' '||Time AS t,"
            "         LAG(Date||' '||Time) OVER (PARTITION BY Sci_Name ORDER BY Date, Time) AS prev"
            "  FROM detections)"
            " WHERE prev IS NULL OR JULIANDAY(t) - JULIANDAY(prev) >= :gap GROUP BY sci",
            {"gap": ARRIVAL_GAP_DAYS})}
    finally:
        conn.close()
    baseline_end = None
    if start:
        baseline_end = (datetime.datetime.strptime(start, "%Y-%m-%d %H:%M:%S")
                        + datetime.timedelta(days=ARRIVAL_GAP_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    out = []
    for r in rows:
        arrived = arrivals.get(r["sci"])
        counted = arrived and baseline_end and arrived >= baseline_end
        out.append({
            "sci": r["sci"], "com": r["com"],
            "last_heard_s": _age_s(now, r["last_heard"]),
            "heard_today": today_n.get(r["sci"], 0),
            "best_conf": r["best_conf"],
            "arrival_s": _age_s(now, arrived) if counted else None,
        })
    return out


ACTIONS = {
    "stats": api_stats, "lifelist": api_lifelist, "recent": api_recent, "species": api_species,
    "timeseries": api_timeseries, "firstseen": api_firstseen, "calendar": api_calendar,
    "rhythm": api_rhythm, "hourly": api_hourly,
}


def run_action(action, params):
    """(status, payload) for one query action."""
    fn = ACTIONS.get(action)
    if not fn:
        return 404, {"error": "unknown action"}
    conn = db_connect()
    try:
        return 200, fn(conn, params)
    except ApiError as e:
        return e.status, {"error": e.message}
    finally:
        conn.close()


def recording_url(params):
    """The BirdWeather soundscape URL for a detection id, or the best-scoring
    recording of a species; None when there isn't one."""
    conn = db_connect()
    try:
        row = None
        det = params.get("detection") or params.get("file")
        if det and det.isdigit():
            row = q_one(conn, "SELECT File_Name FROM detections WHERE detection_id = ?", (int(det),))
        elif params.get("sci"):
            row = q_one(conn, "SELECT File_Name FROM detections WHERE Sci_Name = ? AND File_Name IS NOT NULL "
                              "ORDER BY Confidence DESC LIMIT 1", (params["sci"],))
    finally:
        conn.close()
    url = row["File_Name"] if row else None
    if not url or not url.startswith("https://media.birdweather.com/"):
        return None
    return url


def fetch_recording(url):
    """(bytes, content type) of a soundscape, for the server to pass through
    same-origin so the browser's WebAudio can decode it."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read(50_000_000), (r.headers.get("Content-Type") or "audio/flac")
