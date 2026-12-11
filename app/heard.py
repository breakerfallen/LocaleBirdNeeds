"""
Heard: the birds a BirdWeather PUC station hears.

Mirrors the station's detections from BirdWeather's public GraphQL API into a
local SQLite file (data/heard.db) and answers queries over them. Moved here
from the AvianVisitors PUC build (puc/server.py); the queries keep the JSON
shapes of AvianVisitors' birdnet-api.php so its Stats page can come over later.

server.py owns the HTTP side: it calls configure() with the "birdweather"
block of config.json and start() once, apply() whenever the ⚙ settings change
(Heard on/off, the saved stations and which are ticked, the minimum
confidence), then the functions below per request. Up to five stations are
mirrored; queries see only the ticked ones. Stdlib only.
"""
import datetime
import json
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.error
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
    # How the mirror syncs (the "birdweather" block of config.json). Which
    # stations, which of them are shown, and the confidence floor are ⚙
    # settings, handed in through apply(); config.json's station_id and
    # min_confidence only seed them on a new install.
    "backfill_days": "all",   # history to pull for a newly added station: "all" (from its first detection) or a number of days
    "poll_seconds": 120,      # how often to ask BirdWeather for new detections
    "timezone": "",           # blank: use the (first shown) station's timezone from BirdWeather
}
MAX_STATIONS = 5
STATION_ID_RE = re.compile(r"[1-9][0-9]{0,9}")

CFG = dict(DEFAULTS)
DB_PATH = None


def configure(raw, data_dir):
    """Validate the "birdweather" block of config.json. Returns an error
    message when it has a bad value, else None."""
    global DB_PATH
    cfg = dict(DEFAULTS)
    if isinstance(raw, dict):
        for key in DEFAULTS:
            if key in raw:
                cfg[key] = raw[key]
    try:
        if str(cfg["backfill_days"]).strip().lower() == "all":
            cfg["backfill_days"] = "all"
        else:
            cfg["backfill_days"] = max(1, min(3650, int(cfg["backfill_days"])))
        cfg["poll_seconds"] = max(30, int(cfg["poll_seconds"]))
        cfg["timezone"] = str(cfg["timezone"] or "")
    except (TypeError, ValueError) as e:
        return 'config.json "birdweather" has a bad value (%s)' % e
    CFG.clear()
    CFG.update(cfg)
    DB_PATH = os.path.join(data_dir, "heard.db")
    return None


# The household's own station: a new install starts with it, and it comes back
# whenever no station is left (MERGE_DECISIONS, "Defaults").
DEFAULT_STATION = "18183"
DEFAULT_NAMES = {DEFAULT_STATION: "Treasure Cove"}


def seed_from_config(raw):
    """(station ids, min confidence) that config.json's "birdweather" block
    asks for, for a new install's first settings (the default station when
    it names none)."""
    raw = raw if isinstance(raw, dict) else {}
    sid = str(os.environ.get("BIRDWEATHER_STATION_ID") or raw.get("station_id") or "").strip()
    try:
        conf = max(0.0, min(0.95, float(raw.get("min_confidence", 0.0))))
    except (TypeError, ValueError):
        conf = 0.0
    return ([sid] if STATION_ID_RE.fullmatch(sid) else [DEFAULT_STATION]), conf


# --------------------------------------------------------------------------
# What the ⚙ page chose (set by server.py through apply())
# --------------------------------------------------------------------------

class Choice:
    lock = threading.Lock()
    enabled = False        # the Heard source is on
    stations = []          # every saved station id, synced whether shown or not
    shown = []             # the ticked ones: what every query sees
    min_conf = 0.0         # detections below this are hidden (all are kept)
    names = {}             # station id -> the household's own name for it


_wake = threading.Event()


def apply(enabled, stations, shown, min_conf, names=None):
    """Take the ⚙ settings; the sync loop picks up a change at once."""
    with Choice.lock:
        Choice.names = dict(names or {})
        Choice.enabled = bool(enabled)
        Choice.stations = [s for s in stations if STATION_ID_RE.fullmatch(s)][:MAX_STATIONS]
        Choice.shown = [s for s in shown if s in Choice.stations]
        Choice.min_conf = float(min_conf)
    _wake.set()


def choice():
    with Choice.lock:
        return Choice.enabled, list(Choice.stations), list(Choice.shown), Choice.min_conf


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
    Timestamp TEXT NOT NULL,
    Station TEXT
);
CREATE INDEX IF NOT EXISTS detections_date ON detections (Date, Time);
CREATE INDEX IF NOT EXISTS detections_sci ON detections (Sci_Name, Date, Time);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""
# Per-station facts live in meta under "st:<id>:<key>" (name, timezone, lat,
# lon, earliest, backfill_days, last_sync).
STATION_META = ("name", "timezone", "lat", "lon", "earliest", "backfill_days", "last_sync")


def db_connect():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def db_init(first_station=None):
    """Create or update the database. A mirror from before stations were
    recorded held one station's detections; they are marked as first_station
    (the station config.json named), and its meta moves to the st:<id> keys."""
    conn = db_connect()
    with conn:
        conn.executescript(SCHEMA)
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(detections)")]
        if "Station" not in cols:
            conn.execute("ALTER TABLE detections ADD COLUMN Station TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS detections_station ON detections (Station, Date, Time)")
        if first_station and conn.execute("SELECT 1 FROM detections WHERE Station IS NULL LIMIT 1").fetchone():
            conn.execute("UPDATE detections SET Station = ? WHERE Station IS NULL", (first_station,))
            old = {"station_name": "name", "timezone": "timezone", "lat": "lat", "lon": "lon",
                   "earliest": "earliest", "backfill_days": "backfill_days", "last_sync": "last_sync"}
            for key, new in old.items():
                v = meta_get(conn, key)
                if v is not None:
                    meta_set(conn, "st:%s:%s" % (first_station, new), v)
                    conn.execute("DELETE FROM meta WHERE key = ?", (key,))
    conn.close()


def meta_get(conn, key, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def meta_set(conn, key, value):
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, str(value)))


def smeta(conn, sid, key, default=None):
    return meta_get(conn, "st:%s:%s" % (sid, key), default)


def shown_connect(only=None):
    """A connection whose "detections" is what the ⚙ settings show: the
    ticked stations, at or above the minimum confidence. A temporary view of
    that name hides the table for this connection only, so every query below
    reads the same filtered rows; the sync writes through its own connection.
    only= a list of saved stations to read instead of the ticked ones (a bird
    page's station bar)."""
    _, _, shown, conf = choice()
    if only is not None:
        shown = only
    conn = db_connect()
    ids = ",".join("'%s'" % s for s in shown if STATION_ID_RE.fullmatch(s)) or "NULL"
    conn.execute("CREATE TEMP VIEW detections AS SELECT * FROM main.detections "
                 "WHERE Station IN (%s) AND Confidence >= %.4f" % (ids, conf))
    return conn


def bw_names(conn, stations):
    """{id: the name BirdWeather gives the station}."""
    return {s: smeta(conn, s, "name") or "" for s in stations}


def station_names(conn=None):
    """{id: shown name} for every saved station: the household's own name
    from the ⚙ page, else BirdWeather's."""
    _, stations, _, _ = choice()
    with Choice.lock:
        own_names = dict(Choice.names)
    own = conn is None
    conn = conn or db_connect()
    try:
        bw = bw_names(conn, stations)
        return {s: own_names.get(s) or bw[s] or ("Station %s" % s) for s in stations}
    finally:
        if own:
            conn.close()


# --------------------------------------------------------------------------
# BirdWeather sync
# --------------------------------------------------------------------------

class SyncState:
    lock = threading.Lock()
    errors = {}            # station id -> last error ("" when fine)
    last_sync = {}         # station id -> time.time() of the last good sync
    backfilling = set()    # station ids still pulling their history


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


def store_nodes(conn, nodes, sid):
    """Insert one station's detections; return how many were new. Every
    detection is kept: the minimum confidence only hides (shown_connect)."""
    new = 0
    for node in nodes:
        try:
            det_id = int(node["id"])
            sp = node["species"] or {}
            sci = (sp.get("scientificName") or "").strip()
            if not sci:
                continue
            conf = float(node.get("confidence") or 0)
            date, tm = local_clock(node["timestamp"])
            sc = node.get("soundscape") or {}
            cur = conn.execute(
                "INSERT INTO detections (detection_id, Date, Time, Sci_Name, Com_Name, Confidence, "
                "Score, Certainty, File_Name, Clip_Start, Clip_End, Timestamp, Station) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) "
                # A row stored before stations were recorded gets its station.
                "ON CONFLICT(detection_id) DO UPDATE SET Station = excluded.Station "
                "WHERE detections.Station IS NULL",
                (det_id, date, tm, sci, (sp.get("commonName") or sci).strip(), conf,
                 node.get("score"), node.get("certainty"), sc.get("url"),
                 sc.get("startTime"), sc.get("endTime"), node["timestamp"], sid),
            )
            new += cur.rowcount
        except (KeyError, TypeError, ValueError):
            continue
    return new


def lookup_station(sid):
    """BirdWeather's record of a station, or None when there's no such
    station. Raises on a network or API failure."""
    if not STATION_ID_RE.fullmatch(str(sid)):
        return None
    try:
        station = graphql(STATION_QUERY, {"id": str(sid)}, timeout=20).get("station")
    except urllib.error.HTTPError as e:
        if e.code == 404:          # BirdWeather answers an unknown station with a 404
            return None
        raise
    if not station or str(station.get("id")) != str(sid):
        return None
    return station


def fetch_station(conn, sid):
    station = lookup_station(sid)
    if not station:
        raise RuntimeError("BirdWeather station %s was not found" % sid)
    remember_station(conn, sid, station)
    return station


def remember_station(conn, sid, station):
    coords = station.get("coords") or {}
    with conn:
        meta_set(conn, "st:%s:name" % sid, station.get("name") or "")
        meta_set(conn, "st:%s:timezone" % sid, station.get("timezone") or "")
        meta_set(conn, "st:%s:lat" % sid, coords.get("lat") or "")
        meta_set(conn, "st:%s:lon" % sid, coords.get("lon") or "")
        meta_set(conn, "st:%s:earliest" % sid, station.get("earliestDetectionAt") or "")


def sync_period(conn, sid, days, stop_when_known=False, log=print):
    """Walk one station's detections (newest first) for the last `days` days.
    With stop_when_known, stop at the first page that adds nothing new."""
    after = None
    total_new = 0
    pages = 0
    while True:
        data = graphql(DETECTIONS_QUERY, {
            "ids": [sid],
            "period": {"count": days, "unit": "day"},
            "first": PAGE_SIZE,
            "after": after,
        })
        block = data["detections"]
        nodes = block.get("nodes") or []
        with conn:
            new = store_nodes(conn, nodes, sid)
        total_new += new
        pages += 1
        if pages == 1 and not stop_when_known:
            log("  Heard %s: %s detections in the last %d days on BirdWeather" % (sid, block.get("totalCount"), days))
        info = block.get("pageInfo") or {}
        if not info.get("hasNextPage") or not nodes:
            break
        if stop_when_known and new == 0:
            break
        after = info.get("endCursor")
        if not stop_when_known and pages % 20 == 0:
            log("  Heard %s: ... %d pages, %d stored" % (sid, pages, total_new))
    return total_new


def backfill_span(conn, sid):
    """Days of history to pull: the configured number, or for "all" every day
    back to the station's first detection (the Stats page's ALL and First
    Detections need the whole history)."""
    if CFG["backfill_days"] != "all":
        return CFG["backfill_days"]
    try:
        first = datetime.datetime.fromisoformat(smeta(conn, sid, "earliest") or "")
        if first.tzinfo is None:
            first = first.replace(tzinfo=datetime.timezone.utc)
        span = (datetime.datetime.now(datetime.timezone.utc) - first).days + 2
        return max(1, min(3650, span))
    except ValueError:
        return 3650


def sync_station(conn, sid):
    fetch_station(conn, sid)
    if smeta(conn, sid, "backfill_days") != str(CFG["backfill_days"]):
        with SyncState.lock:
            SyncState.backfilling.add(sid)
        days = backfill_span(conn, sid)
        print("  Heard: backfilling %d days from BirdWeather station %s ..." % (days, sid))
        n = sync_period(conn, sid, days)
        with conn:
            meta_set(conn, "st:%s:backfill_days" % sid, CFG["backfill_days"])
        print("  Heard: stored %d detections from station %s" % (n, sid))
        with SyncState.lock:
            SyncState.backfilling.discard(sid)
    n = sync_period(conn, sid, 1, stop_when_known=True)
    if n:
        print("  Heard %s  station %s  +%d detections" % (time.strftime("%H:%M:%S"), sid, n))
    with conn:
        meta_set(conn, "st:%s:last_sync" % sid, datetime.datetime.now(datetime.timezone.utc).isoformat())


def sync_loop():
    conn = db_connect()
    while True:
        _wake.clear()
        enabled, stations, _, _ = choice()
        if enabled:
            for sid in stations:
                if sid not in choice()[1]:
                    continue          # removed while this round ran
                try:
                    sync_station(conn, sid)
                    if sid not in choice()[1]:
                        remove_station(sid)   # removed mid-sync: drop what it wrote
                        continue
                    with SyncState.lock:
                        SyncState.last_sync[sid] = time.time()
                        SyncState.errors[sid] = ""
                except Exception as exc:  # keep polling through outages
                    with SyncState.lock:
                        SyncState.errors[sid] = str(exc)
                        SyncState.backfilling.discard(sid)
                    print("  Heard sync failed for station %s: %s" % (sid, exc), file=sys.stderr)
        _wake.wait(CFG["poll_seconds"])


def start():
    """Start the background sync. It runs for the life of the server and
    idles while the Heard source is off or has no stations."""
    db_init()
    threading.Thread(target=sync_loop, name="birdweather-sync", daemon=True).start()


def remove_station(sid):
    """Delete a station's detections and facts from the mirror (BirdWeather
    keeps them; adding the station again pulls them again)."""
    conn = db_connect()
    try:
        with conn:
            conn.execute("DELETE FROM detections WHERE Station = ?", (sid,))
            conn.execute("DELETE FROM meta WHERE key LIKE ?", ("st:%s:%%" % sid,))
    finally:
        conn.close()
    with SyncState.lock:
        SyncState.errors.pop(sid, None)
        SyncState.last_sync.pop(sid, None)


def status():
    """Sync state of every saved station, and the names of the shown ones."""
    enabled, stations, shown, conf = choice()
    conn = db_connect()
    try:
        names = station_names(conn)
        bw = bw_names(conn, stations)
        counts = {r["Station"]: r["n"] for r in conn.execute(
            "SELECT Station, COUNT(*) AS n FROM detections GROUP BY Station")}
    finally:
        conn.close()
    with SyncState.lock:
        rows = [{"id": s, "name": names.get(s), "bw_name": bw.get(s, ""), "default": s == DEFAULT_STATION, "shown": s in shown,
                 "detections": counts.get(s, 0),
                 "last_sync": SyncState.last_sync.get(s),
                 "last_error": SyncState.errors.get(s, ""),
                 "backfilling": s in SyncState.backfilling} for s in stations]
    shown_rows = [r for r in rows if r["shown"]]
    return {
        "stations": rows,
        "station_name": " + ".join(r["name"] for r in shown_rows),
        "timezone": (station_tz_name() or ""),
        "min_confidence": conf,
        "backfilled": all(not r["backfilling"] for r in shown_rows),
        "last_sync": max([r["last_sync"] or 0 for r in shown_rows] or [0]) or None,
        "last_error": "; ".join(r["last_error"] for r in shown_rows if r["last_error"]),
    }


# --------------------------------------------------------------------------
# Station clock
# --------------------------------------------------------------------------

def station_tz_name():
    """config.json's timezone, else the first shown station's own. (Shown
    stations in different timezones share the first one's clock for "today".)"""
    if CFG["timezone"]:
        return CFG["timezone"]
    _, _, shown, _ = choice()
    if not shown or DB_PATH is None:
        return ""
    conn = db_connect()
    try:
        return smeta(conn, shown[0], "timezone") or ""
    finally:
        conn.close()


def station_tz():
    name = station_tz_name()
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
        "SELECT detection_id, Date AS d, Time AS t, CAST(detection_id AS TEXT) AS file, Confidence AS conf, "
        "Station AS station FROM detections WHERE Sci_Name = ? ORDER BY Date DESC, Time DESC LIMIT ? OFFSET ?",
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
    _, saved, shown, conf = choice()
    shown = params.get("_only") or shown
    # Every saved station's count for this bird, for the bird page's station bar.
    by_station = {r["station"]: r["n"] for r in q_rows(conn,
        "SELECT Station AS station, COUNT(*) AS n FROM main.detections "
        "WHERE Sci_Name = ? AND Confidence >= ? GROUP BY Station", (sci, conf))}
    names = station_names()
    return {"sci": sci, "summary": summary, "detections": dets, "daily": daily, "today": anchor,
            "stations": {s: n for s, n in names.items() if s in shown},
            "saved": [{"id": s, "name": names.get(s, s), "count": by_station.get(s, 0)} for s in saved],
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
    conn = shown_connect()
    try:
        rows = q_rows(conn,
            "SELECT Sci_Name AS sci, MAX(Com_Name) AS com, MAX(Date||' '||Time) AS last_heard, "
            "MAX(Confidence) AS best_conf FROM detections WHERE " + window_clause(hours) +
            " GROUP BY Sci_Name", {"anchor": anchor})
        # With two or more stations shown, which one heard each bird last
        # (SQLite takes the bare column from the row holding the MAX).
        _, _, shown, _ = choice()
        last_at = {}
        if len(shown) > 1:
            names = station_names(conn)
            last_at = {r["sci"]: names.get(r["st"], "") for r in q_rows(conn,
                "SELECT Sci_Name AS sci, Station AS st, MAX(Date||' '||Time) AS t FROM detections "
                "WHERE " + window_clause(hours) + " GROUP BY Sci_Name", {"anchor": anchor})}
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
            "last_station": last_at.get(r["sci"]),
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
    # station= one saved station, or "all" for every saved one; without it,
    # the ticked stations.
    only = None
    st = params.get("station")
    if st:
        _, saved, _, _ = choice()
        only = list(saved) if st == "all" else [st] if st in saved else None
        params["_only"] = only
    conn = shown_connect(only)
    try:
        return 200, fn(conn, params)
    except ApiError as e:
        return e.status, {"error": e.message}
    finally:
        conn.close()


def recording_url(params):
    """The BirdWeather soundscape URL for a detection id, or the best-scoring
    recording of a species; None when there isn't one."""
    conn = shown_connect()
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
