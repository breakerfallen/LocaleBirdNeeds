#!/usr/bin/env python3
"""
Needs Nearby — local server.

Runs on your Mac. Serves the app to a tablet or any second screen through
Tailscale (it listens on this Mac's loopback only; set "host" to "0.0.0.0" in
config.json to serve the home Wi-Fi again), and is the
ONLY thing that talks to the network: it proxies eBird (so the browser never
hits a cross-origin API and your key stays on this machine) and serves the
local images + body-length table the app reads. Nothing calls Wikipedia or any
image service at display time.

    python3 server.py

Then on the display device open it through Tailscale (port 8446 on your Mac's
Tailscale address, via tailscale serve; the startup text says how). Configuration lives in config.json.

Stdlib only — no pip install needed.
"""
import datetime
import gzip
import json
import os
import random
import re
import socket
import sys
import threading
import time
import urllib.parse
import urllib.request
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import heard

ROOT = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(ROOT, "web")
DATA_DIR = os.path.join(ROOT, "data")
IMAGES_DIR = os.path.join(ROOT, "images")
EBIRD_BASE = "https://api.ebird.org/v2"

# Fallbacks only — the real values live in config.json (copy
# config.example.json). lat/lng (and place_name) are the install's first eBird place; more are added on the ⚙ page.
DEFAULT_CONFIG = {
    "ebird_api_key": "",
    "lat": 39.3906,
    "lng": -104.7486,
    "dist_km": 48,
    "back_days": 30,
    "port": 8080,
    # Loopback only; reach it through Tailscale. Set "0.0.0.0" in config.json to
    # serve the home Wi-Fi again.
    "host": "127.0.0.1",
    "place_name": "",
    "owner_name": "Owner",  # author credited on images you upload
    # The household: id -> display name. Ids become file names
    # (data/life_<id>.json) and settings values; set them in config.json.
    "people": {"kathryn": "Kathryn", "melissa": "Melissa"},
    # The Atlas gives every species on the AviList world checklist a page
    # (data/atlas_species.json) and rolls up the way eBird does: the home
    # region's checklist, the ABA Area, or the world. atlas_region is an
    # eBird region code ("US-CO"; "" = no regional scope, the default); the
    # ABA scope is the ABA
    # Checklist when data/aba_codes.json has been built, else the eBird
    # checklists of aba_regions ([] = no ABA scope).
    "atlas_region": "",
    "atlas_region_label": "",
    "aba_regions": ["US", "CA", "PM"],
    # Where the birds come from; either or both. "needs": nearby eBird
    # sightings filtered by the household's life lists. "heard": detections
    # from a BirdWeather PUC station, set up in "birdweather" (see heard.py).
    "sources": {"needs": True, "heard": True},
    "birdweather": {},
    # A folder of household photographs: photos.json plus one sub-folder per
    # species (the PUC build's layout). Default: photos/ in the app folder, so
    # it moves with the app. This is separate from data/photos, where the
    # "+ photo" uploads go.
    "photos_dir": "photos",
    # Look-alikes: a bird with no art of its own in any library is drawn with
    # a close relative's art before falling back to a silhouette.
    # Scientific-name slug -> slug, merged over DEFAULT_ART_ALIASES.
    "art_aliases": {},
}

CC_BY_NC_SA = "CC BY-NC-SA 4.0"
CC_BY_NC_SA_URL = "https://creativecommons.org/licenses/by-nc-sa/4.0/"

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".ttf": "font/ttf",
    ".woff2": "font/woff2",
    ".txt": "text/plain; charset=utf-8",
}


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    path = os.path.join(ROOT, "config.json")
    if os.path.exists(path):
        try:
            with open(path) as f:
                cfg.update(json.load(f))
        except Exception as e:
            print(f"WARNING: couldn't read config.json ({e}); using defaults")
    else:
        print("WARNING: no config.json — copy config.example.json to config.json "
              "and set your eBird key, location (lat/lng/place_name), and people.")
    # env override so the key never has to be committed to a file
    cfg["ebird_api_key"] = os.environ.get("EBIRD_API_KEY", cfg.get("ebird_api_key", ""))
    return cfg


CONFIG = load_config()


# The sources, the Heard stations, the minimum confidence and the photos
# folder are ⚙ settings (load_settings); config.json's "sources",
# "birdweather" and "photos_dir" only seed them on a new install.
_problem = heard.configure(CONFIG.get("birdweather"), DATA_DIR)
if _problem:
    print("WARNING: %s; using the defaults." % _problem)
    heard.configure({}, DATA_DIR)
SEED_STATIONS, SEED_MIN_CONF = heard.seed_from_config(CONFIG.get("birdweather"))


def config_sources():
    raw = CONFIG.get("sources")
    raw = raw if isinstance(raw, dict) else {}
    return {"needs": bool(raw.get("needs", True)), "heard": bool(raw.get("heard", True))}


def sources_now():
    """Which sources are on, as the ⚙ page last set them."""
    return load_settings()["sources"]


def heard_apply(st=None):
    """Hand the Heard settings to the sync and the queries."""
    st = st or load_settings()
    heard.apply(st["sources"]["heard"], st["stations"], st["stations_on"], st["min_confidence"],
                st["station_names"])


# One Atlas build looks up the same settings, art picks and image dates for
# every one of ~11,000 birds. Inside batch(), each is read once per build;
# outside it (every other request), _memo just calls through.
_batch = threading.local()


def _memo(key, fn):
    d = getattr(_batch, "memo", None)
    if d is None:
        return fn()
    if key not in d:
        d[key] = fn()
    return d[key]


class batch:
    def __enter__(self):
        _batch.memo = {}

    def __exit__(self, *exc):
        _batch.memo = None


def read_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def write_json_atomic(path, obj):
    # Unique tmp name so concurrent writers (threaded server) can't collide.
    tmp = "%s.%d.%d.tmp" % (path, os.getpid(), threading.get_ident())
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def binomial(sci):
    return " ".join((sci or "").lower().split()[:2])


# ---- runtime settings (distance / days / whose) --------------------------
# User-adjustable from the cog on the board; persisted so a kiosk reload keeps
# them. Distance is stored in miles (eBird wants km, capped at its 50 km max).
SETTINGS_PATH = os.path.join(DATA_DIR, "settings.json")
MI_PER_KM = 0.621371
KM_PER_MI = 1.609344
MAX_DIST_MI = 31  # eBird's dist cap is 50 km ~= 31 mi


# ---- illustration libraries ----------------------------------------------
# Every subfolder of images/ that holds a library.json is a library: one named
# set of illustrations in one style — the bundled kachō-e woodblock art,
# Audubon's Birds of America, your own photographs. Files inside keep the usual
# naming: <sci-name-slug>_perched.png for a whole set, <ebird-code>_perched.png
# for individual uploads. The board draws each bird from the *preferred*
# library, fills what it lacks from the *fallback* library, and only then falls
# through to the typed silhouette. library.json carries the set's default
# credit; data/image_credits.json holds per-image exceptions, keyed
# "<library>/<base>".
LEGACY_LIBRARY = "woodblock"   # where the pre-library flat images/ folder went
_lib_cache = {"mtime": None, "libs": {}}


def list_libraries():
    """id -> {id, name, author, license, licenseUrl, source, note}, in
    folder order. Re-read when images/ changes (a library added or removed)."""
    try:
        mt = os.path.getmtime(IMAGES_DIR)
    except OSError:
        return {}
    if _lib_cache["mtime"] != mt:
        libs = {}
        for name in sorted(os.listdir(IMAGES_DIR)):
            meta_path = os.path.join(IMAGES_DIR, name, "library.json")
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name) or not os.path.isfile(meta_path):
                continue
            meta = read_json(meta_path, {})
            libs[name] = {"id": name, "name": str(meta.get("name") or name),
                          "author": str(meta.get("author") or ""),
                          "license": str(meta.get("license") or ""),
                          "licenseUrl": str(meta.get("licenseUrl") or ""),
                          "source": str(meta.get("source") or ""),
                          "note": str(meta.get("note") or "")}
        _lib_cache["libs"] = libs
        _lib_cache["mtime"] = mt
    return _lib_cache["libs"]


CENTRE_LIBRARY = "birds-of-america"   # the centrepiece's plate
CENTRE_AROUND = "woodblock"           # the birds around it


def mark_centrepiece(birds):
    """With the Centrepiece choice on, give every bird that has a Birds of
    America plate a "plate" URL. The collage picks the day's centre bird
    from the birds it actually draws (after its needs filter), so the pick
    happens there (index.html, pickCentre)."""
    if not load_settings()["centrepiece"]:
        return
    for o in birds:
        plate = next((a for a in o.get("art") or [] if a["library"] == CENTRE_LIBRARY), None)
        if plate:
            o["plate"] = plate["img"]


# Japanese Woodblock is one choice made of several packs in the same style:
# the main set (images/woodblock) and the community packs, each still in its
# own folder with its own credit (MERGE_DECISIONS, "Woodblock packs").
WOODBLOCK = "woodblock"
WOODBLOCK_NEAR = ("bundle-us-fl", "bundle-southern-ontario")   # North American packs first


def woodblock_packs():
    """The community packs in the woodblock style (Japanese Woodblock and
    Kachō-e), in the order a bird's picture is looked for after the main
    set: North American packs, then the rest, biggest first."""
    libs = list_libraries()
    if _wb_cache.get("libs") is libs:
        return list(_wb_cache["packs"])
    counts = library_counts()
    packs = [l for l, m in libs.items() if l != WOODBLOCK and
             ("woodblock" in m["name"].lower() or "kach" in m["name"].lower())]
    packs = sorted(packs, key=lambda l: (l not in WOODBLOCK_NEAR,
                                         WOODBLOCK_NEAR.index(l) if l in WOODBLOCK_NEAR else 0,
                                         -counts.get(l, 0), l))
    _wb_cache.update(libs=libs, packs=packs)
    return list(packs)


_wb_cache = {}


def woodblock_group():
    return [WOODBLOCK] + woodblock_packs() if WOODBLOCK in list_libraries() else []


def library_order():
    """Libraries to try for a bird's art, most preferred first; Japanese
    Woodblock stands for its whole group of packs. Centrepiece: the
    woodblock group only, never a plate (the day's centre bird gets its
    plate separately, in mark_centrepiece)."""
    st = load_settings()
    group = woodblock_group()
    if st["centrepiece"]:
        return group
    order = []
    for lib in (st["library"], st["fallback_library"]):
        for l in (group if lib == WOODBLOCK else [lib] if lib else []):
            if l not in order:
                order.append(l)
    return order


# The household's own pick of which woodblock pack draws a bird, made on
# the bird's Atlas page: {scientific-name slug: library}.
ART_PICKS_PATH = os.path.join(DATA_DIR, "art_picks.json")


def art_picks():
    """{slug: library} (a whole-bird pick from the bird's page) or
    {slug: {"perched": library, "flight": library}} (from Pick woodblocks)."""
    picks = _memo("art_picks", lambda: read_json(ART_PICKS_PATH, {}))
    return picks if isinstance(picks, dict) else {}


def art_pick(slug, pose="perched"):
    v = art_picks().get(slug)
    if isinstance(v, dict):
        return v.get(pose) or (v.get("perched") if pose == "flight" else None)
    return v


# ---- Pick woodblocks: keep one perched and one flight picture per bird ----
# The rest of a bird's woodblock pictures go to the Trash (recoverable until
# it's emptied) and are listed in the pack's _rejected.json, so
# install_bundles.py doesn't fetch them again. NN_TRASH_DIR (tests) moves
# them to that folder instead.

def woodblock_files(code, bslug, aslug):
    """{lib: {"perched": [file, …], "flight": [file, …]}}: every woodblock
    picture of one bird, by pose, each with any .orig backup."""
    out = {}
    bases = [b for b in (code, bslug, aslug) if b]
    for lib in woodblock_group():
        folder = os.path.join(IMAGES_DIR, lib)
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in names:
            stem, _, ext = name.rpartition(".")
            if ext.lower() not in _IMG_EXT_PRIORITY:
                continue
            stem = stem[:-5] if stem.endswith(".orig") else stem
            for b in bases:
                pose = ("perched" if stem in (b + "_perched", b) else
                        "flight" if stem == b + "_flight" else None)
                if pose:
                    out.setdefault(lib, {"perched": [], "flight": []})[pose].append(name)
                    break
    return out


def trash_file(path):
    """Move a file to the Trash: the macOS Trash through Finder (so Put Back
    works), else ~/.Trash, else the freedesktop Trash (a Pi)."""
    test_dir = os.environ.get("NN_TRASH_DIR")
    if test_dir:
        os.makedirs(test_dir, exist_ok=True)
        os.replace(path, os.path.join(test_dir, os.path.basename(os.path.dirname(path)) + "__" + os.path.basename(path)))
        return
    if sys.platform == "darwin":
        import subprocess
        try:
            subprocess.run(["osascript", "-e", 'tell application "Finder" to delete POSIX file "%s"'
                            % path.replace('"', '\\"')], check=True, capture_output=True, timeout=20)
            return
        except Exception:
            pass
        dest_dir = os.path.expanduser("~/.Trash")
    else:
        dest_dir = os.path.expanduser("~/.local/share/Trash/files")
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, os.path.basename(path))
    n = 1
    while os.path.exists(dest):
        stem, ext = os.path.splitext(os.path.basename(path))
        dest = os.path.join(dest_dir, "%s %d%s" % (stem, n, ext)); n += 1
    os.replace(path, dest)


def keep_woodblock(code, sci, perched_lib, flight_lib):
    """Keep one perched and one flight woodblock picture of a bird; Trash
    the others. Returns (kept, trashed names) or raises ValueError."""
    bslug = _img_slug(binomial((sci or "").lower()))
    aslug = _SLUG_ALIASES.get(bslug)
    files = woodblock_files(code, bslug, aslug)
    if not files.get(perched_lib, {}).get("perched"):
        raise ValueError("That pack has no perched picture of this bird.")
    has_flight = any(v["flight"] for v in files.values())
    if has_flight and not files.get(flight_lib, {}).get("flight"):
        raise ValueError("Pick an in-flight picture too.")
    trashed = []
    for lib, poses in files.items():
        for pose, names in poses.items():
            if lib == (perched_lib if pose == "perched" else flight_lib):
                continue
            for name in names:
                trash_file(os.path.join(IMAGES_DIR, lib, name))
                trashed.append("%s/%s" % (lib, name))
            if names:
                rej_path = os.path.join(IMAGES_DIR, lib, "_rejected.json")
                rej = read_json(rej_path, [])
                rej = sorted(set(rej if isinstance(rej, list) else []) | set(names))
                write_json_atomic(rej_path, rej)
    # A needs-work flag on a picture that's gone goes with it.
    flags = plate_flags()
    entry = flags.get(code) or {}
    keep = {"%s:perched" % perched_lib, "%s:flight" % flight_lib}
    gone = [k for k in entry if k.split(":")[0] in files and k not in keep]
    if gone:
        for k in gone:
            entry.pop(k)
        if entry:
            flags[code] = entry
        else:
            flags.pop(code, None)
        write_json_atomic(PLATE_FLAGS_PATH, flags)
    picks = art_picks()
    picks[bslug] = {"perched": perched_lib, "flight": flight_lib if has_flight else perched_lib}
    write_json_atomic(ART_PICKS_PATH, picks)
    return trashed


HEARD_HOURS = (1, 12, 24, 168, heard.ALL_HOURS)  # the Heard picker: 1H 12H 24H 7D ALL


MAX_PLACES = 5
PLACE_ID_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")


def _default_place():
    """The install's first eBird place: config.json's lat/lng."""
    return {"id": "home", "name": CONFIG.get("place_name") or "Home",
            "lat": float(CONFIG["lat"]), "lng": float(CONFIG["lng"])}


def _clean_places(raw):
    out, seen = [], set()
    for p in raw if isinstance(raw, list) else []:
        if not isinstance(p, dict):
            continue
        pid = str(p.get("id") or "")
        try:
            lat, lng = float(p.get("lat")), float(p.get("lng"))
        except (TypeError, ValueError):
            continue
        name = " ".join(str(p.get("name") or "").split())[:40]
        if (not PLACE_ID_RE.fullmatch(pid) or pid in seen or not name
                or not -90 <= lat <= 90 or not -180 <= lng <= 180):
            continue
        seen.add(pid)
        out.append({"id": pid, "name": name, "lat": round(lat, 5), "lng": round(lng, 5)})
    return out[:MAX_PLACES]


def cur_place(st=None):
    """The eBird place the collage shows now."""
    st = st or load_settings()
    return next((p for p in st["places"] if p["id"] == st["place"]), st["places"][0])


def load_settings():
    return _memo("settings", _load_settings)


def _load_settings():
    s = read_json(SETTINGS_PATH, {})
    default_mi = int(round(CONFIG.get("dist_km", 48) * MI_PER_KM))
    try:
        dist_mi = int(s.get("dist_miles", default_mi))
    except (TypeError, ValueError):
        dist_mi = default_mi
    dist_mi = max(1, min(MAX_DIST_MI, dist_mi))
    days = s.get("days", CONFIG.get("back_days", 30))
    if days not in (1, 3, 7, 30):
        days = 30
    # The Heard collage's window, in hours (ALL_HOURS = all time).
    heard_hours = s.get("heard_hours", 24)
    if heard_hours not in HEARD_HOURS:
        heard_hours = 24
    # Whose needs the eBird collage shows: a list of people (a bird any of
    # them needs), or [] for no filter (every bird seen). Older settings held
    # "both" (everyone) or one person's id.
    whose = s.get("whose", "both")
    if whose == "both":
        whose = list(PEOPLE)
    elif isinstance(whose, str):
        whose = [whose] if whose in PEOPLE else list(PEOPLE)
    elif isinstance(whose, list):
        whose = [p for p in PEOPLE if p in whose]
    else:
        whose = list(PEOPLE)
    theme = s.get("theme", "auto")
    if theme not in ("auto", "light", "dark"):
        theme = "auto"
    # Names on the birds: off, a caption below, or set along the bird's own
    # outline. Off by default — the collage is meant to read as a picture first,
    # and you can always hover for the pill. Older installs stored a bool.
    labels = s.get("labels", "off")
    if labels is True:
        labels = "below"
    elif labels is False:
        labels = "off"
    if labels not in ("off", "below", "nested"):
        labels = "off"
    # How long a fresh arrival keeps flying. 0 = never fly, everything perched.
    try:
        flight_days = int(s.get("flight_days", 1))
    except (TypeError, ValueError):
        flight_days = 1
    if flight_days not in (0, 1, 3, 7):
        flight_days = 1
    # Mark ABA-Area rarities: 0 = off, otherwise the lowest ABA code (3 =
    # annual in low numbers, 4 = casual, 5 = accidental) that gets marked.
    try:
        aba_highlight = int(s.get("aba_highlight", 3))
    except (TypeError, ValueError):
        aba_highlight = 3
    if aba_highlight not in (0, 2, 3, 4, 5):
        aba_highlight = 3
    # Which illustration library draws the board, and which fills its gaps.
    # Defaults: the woodblock set, backed by Birds of America once it's been
    # fetched. An empty fallback means silhouettes only.
    libs = list_libraries()
    library = s.get("library", LEGACY_LIBRARY)
    if library in woodblock_packs():
        library = WOODBLOCK          # a woodblock pack is part of Japanese Woodblock
    if library not in libs:
        library = LEGACY_LIBRARY if LEGACY_LIBRARY in libs else next(iter(libs), "")
    fallback = s.get("fallback_library", "birds-of-america")
    if fallback in woodblock_packs():
        fallback = WOODBLOCK
    if fallback not in libs or fallback == library:
        fallback = ""
    # Centrepiece: an Illustrations choice of its own. Woodblock draws the
    # birds, and one bird a day is drawn as its full Birds of America plate
    # in the middle of the collage (MERGE_DECISIONS, "Centrepiece").
    centrepiece = (bool(s.get("centrepiece")) and library == CENTRE_AROUND
                   and CENTRE_LIBRARY in libs)
    # Sources (at least one on) and the Heard stations: up to five saved
    # BirdWeather station ids, the ticked ones shown (at least one while any
    # is saved), and the confidence floor that hides low scores.
    src = s.get("sources")
    if isinstance(src, dict):
        sources = {"needs": bool(src.get("needs")), "heard": bool(src.get("heard"))}
    else:
        sources = config_sources()
    if not (sources["needs"] or sources["heard"]):
        sources = config_sources() if any(config_sources().values()) else {"needs": True, "heard": False}
    stations = s.get("stations", SEED_STATIONS)
    stations = [str(x) for x in stations if heard.STATION_ID_RE.fullmatch(str(x))] if isinstance(stations, list) else []
    stations = list(dict.fromkeys(stations))[:heard.MAX_STATIONS]
    on = s.get("stations_on", stations)
    on = [x for x in on if x in stations] if isinstance(on, list) else []
    if not stations:          # the household's station comes back when none is left
        stations = [heard.DEFAULT_STATION]
    if not on:
        on = stations[:1]
    # The household's own station names ("" = BirdWeather's); a default
    # station starts with its default name.
    names = s.get("station_names")
    names = {str(k): " ".join(str(v).split())[:40] for k, v in names.items()
             if str(k) in stations} if isinstance(names, dict) else {}
    for sid in stations:
        if sid in heard.DEFAULT_NAMES and sid not in names:
            names[sid] = heard.DEFAULT_NAMES[sid]
    try:
        min_conf = round(float(s.get("min_confidence", SEED_MIN_CONF)) * 20) / 20
    except (TypeError, ValueError):
        min_conf = 0.0
    min_conf = max(0.0, min(0.95, min_conf))
    photos_dir = s.get("photos_dir", CONFIG.get("photos_dir") or DEFAULT_PHOTOS_DIR)
    photos_dir = photos_dir.strip() if isinstance(photos_dir, str) else ""
    # eBird places: up to five named spots; the collage shows one at a time.
    places = _clean_places(s.get("places")) or [_default_place()]
    place = s.get("place") if s.get("place") in [p["id"] for p in places] else places[0]["id"]
    return {"places": places, "place": place,"dist_miles": dist_mi, "days": days, "heard_hours": heard_hours,
            "whose": whose, "theme": theme,
            "labels": labels, "flight_days": flight_days,
            "aba_highlight": aba_highlight,
            "library": library, "fallback_library": fallback, "centrepiece": centrepiece,
            "sources": sources, "stations": stations, "stations_on": on,
            "station_names": names,
            "min_confidence": min_conf, "photos_dir": photos_dir}


def effective_dist_km(settings):
    return round(min(50.0, settings["dist_miles"] * KM_PER_MI), 1)


# ---- life lists / needs matching -----------------------------------------
# One model for everyone: each person has a life list (data/life_<person>.json,
# a list of {sci, common}), updated by uploading their eBird life-list CSV or
# by one-off edits. A bird is a NEED for a person iff it's not on their list.
# Who "everyone" is comes from config.json's "people" (id -> display name);
# ids are slugged because they become file names and settings values.
def _load_people():
    ppl = CONFIG.get("people") or DEFAULT_CONFIG["people"]
    out = {}
    for pid, label in ppl.items():
        pid = re.sub(r"[^a-z0-9_]", "", str(pid).lower())
        if pid:
            out[pid] = str(label).strip() or pid.title()
    return out or dict(DEFAULT_CONFIG["people"])


PEOPLE_LABELS = _load_people()
PEOPLE = tuple(PEOPLE_LABELS)


def life_path(person):
    return os.path.join(DATA_DIR, "life_%s.json" % person)


# People who record their sightings in this app rather than on eBird
# (config.json "in_app"). Each sighting saved from a bird page goes in
# data/app_sightings.json ({person: {speciesCode: [{id, date, loc, sci}]}})
# and counts as that bird being on their life list.
APP_SIGHTINGS_PATH = os.path.join(DATA_DIR, "app_sightings.json")


def in_app_people():
    return [p for p in (CONFIG.get("in_app") or []) if p in PEOPLE]


def app_sightings():
    data = read_json(APP_SIGHTINGS_PATH, {})
    return data if isinstance(data, dict) else {}


def load_life_sets():
    sets = {}
    app = app_sightings()
    for person in PEOPLE:
        entries = list(read_json(life_path(person), []))
        for rows in (app.get(person) or {}).values():
            entries += [{"sci": r.get("sci")} for r in rows if r.get("sci")]
        s = set()
        for e in entries:
            sci = (e.get("sci") or "").lower()
            if sci:
                s.add(sci)
                bino = binomial(sci)
                s.add(bino)
                if bino in _SCI_SYNONYMS:
                    s.add(_SCI_SYNONYMS[bino])
        sets[person] = s
    return sets


def need_status(sci_name, life_sets):
    sci = (sci_name or "").lower()
    bino = binomial(sci)
    return {p: not (sci in s or bino in s) for p, s in life_sets.items()}


def sightings_path(person):
    return os.path.join(DATA_DIR, "sightings_%s.json" % person)


NOTES_PATH = os.path.join(DATA_DIR, "notes.json")


def parse_sightings_csv(text):
    """Parse an eBird 'Download My Data' export — one row per observation, not
    per species. Same tolerant header matching as the life-list parser: columns
    are found by name so order and extra columns don't matter, which is what
    keeps this working when eBird revises the export.

    Returns {sci_lower: [ {date, time, count, loc, locId, subId, details}, ... ]}
    newest first. `details` is the observer's own note on that bird, which is
    the whole reason this file is worth having over a life list."""
    import csv as csv_mod
    import io
    rows = list(csv_mod.reader(io.StringIO(text.lstrip("\ufeff"))))
    if not rows:
        return {}
    header_i, cols = None, {}
    for i, row in enumerate(rows[:5]):
        names = {c.strip().lower(): j for j, c in enumerate(row)}
        if "scientific name" in names and ("date" in names or "obs date" in names):
            header_i, cols = i, names
            break
    if header_i is None:
        return {}

    def col(row, *names):
        for n in names:
            j = cols.get(n)
            if j is not None and j < len(row):
                v = (row[j] or "").strip()
                if v:
                    return v
        return ""

    out = {}
    for row in rows[header_i + 1:]:
        sci = col(row, "scientific name")
        if len(sci.split()) < 2:
            continue
        out.setdefault(sci.lower(), []).append({
            "common": col(row, "common name"),
            "date": col(row, "date", "obs date"),
            "time": col(row, "time", "obs time"),
            "count": col(row, "count"),
            "loc": col(row, "location"),
            "state": col(row, "state/province", "state"),
            "county": col(row, "county"),
            "locId": col(row, "location id"),
            "subId": col(row, "submission id"),
            "details": col(row, "observation details", "species comments"),
        })
    for v in out.values():
        v.sort(key=lambda e: (e.get("date") or "", e.get("time") or ""), reverse=True)
    return out


def parse_lifelist_csv(text):
    """Parse an eBird life-list CSV export. Current exports have separate
    'Common Name' and 'Scientific Name' columns (plus 'Category'); older ones
    a single 'Species' column holding 'Common Name - Scientific Name'. Handles
    both, tolerant of column order and extra columns. Returns [{sci, common}]
    deduped."""
    import csv as csv_mod
    import io
    rows = list(csv_mod.reader(io.StringIO(text.lstrip("﻿"))))
    if not rows:
        return []

    # Locate a header row in the first few lines.
    header_i, cols = None, {}
    for i, row in enumerate(rows[:5]):
        names = {c.strip().lower(): j for j, c in enumerate(row)}
        if "scientific name" in names or "species" in names:
            header_i, cols = i, names
            break

    out, seen = [], set()

    def add(common, sci):
        common, sci = (common or "").strip(), (sci or "").strip()
        if len(sci.split()) < 2:  # not a binomial -> not a species row
            return
        key = sci.lower()
        if key in seen:
            return
        seen.add(key)
        out.append({"sci": sci, "common": common})

    if header_i is not None and "scientific name" in cols:
        sci_j = cols["scientific name"]
        com_j = cols.get("common name")
        cat_j = cols.get("category")
        for row in rows[header_i + 1:]:
            if len(row) <= sci_j:
                continue
            # keep species-level rows; skip spuhs/slashes/hybrids if flagged
            if cat_j is not None and len(row) > cat_j:
                cat = row[cat_j].strip().lower()
                if cat and cat not in ("species", "issf", "form", "domestic"):
                    continue
            add(row[com_j] if com_j is not None and len(row) > com_j else "", row[sci_j])
    else:
        # Older layout: one 'Species' column, 'Common Name - Scientific Name'.
        sp_j = cols.get("species", 1)
        start = header_i + 1 if header_i is not None else 0
        for row in rows[start:]:
            if len(row) <= sp_j or " - " not in row[sp_j]:
                continue
            common, sci = row[sp_j].strip().rsplit(" - ", 1)
            add(common, sci)

    out.sort(key=lambda e: (e["common"] or e["sci"]).lower())
    return out


# ---- species table (length + shape + local image) ------------------------
def load_species_table():
    return read_json(os.path.join(DATA_DIR, "species_data.json"), {})


# ---- image credit registry ----------------------------------------------
# data/image_credits.json maps an image base (eBird code for uploads, or a
# scientific-name slug for the bundled art) to its author + license. Bundled
# art is Teddy Warner's; uploads are credited to config.owner_name.
CREDITS_PATH = os.path.join(DATA_DIR, "image_credits.json")
_credits_cache = None


def load_credits():
    global _credits_cache
    if _credits_cache is None:
        credits = read_json(CREDITS_PATH, {})
        # Before libraries, images/ was flat and credits were keyed by bare
        # file base. Those files now live in images/woodblock/; rekey once.
        if any("/" not in k for k in credits):
            credits = {(k if "/" in k else "%s/%s" % (LEGACY_LIBRARY, k)): v
                       for k, v in credits.items()}
            write_json_atomic(CREDITS_PATH, credits)
        _credits_cache = credits
    return _credits_cache


def save_credits(credits):
    global _credits_cache
    write_json_atomic(CREDITS_PATH, credits)
    _credits_cache = credits


def _img_slug(s):
    return re.sub(r"[^a-z ]", "", (s or "").lower()).strip().replace(" ", "-")


# eBird splits a species faster than the illustrations get redrawn: a sighting
# comes back under the new binomial while the art still sits under the old one,
# so the bird falls through to a silhouette. These aliases point the new name at
# art that genuinely depicts the same bird.
#
# Curated deliberately, NOT derived from eBird's "slash" taxa — a slash means
# "couldn't tell these apart in the field" (Purple/Cassin's Finch,
# Cinnamon/Blue-winged Teal), which is not the same claim as "same bird, new
# name". Only add a pair when the existing illustration is actually right for
# the new taxon.
# Look-alikes (from the PUC build): a different but similar-looking species
# whose art stands in when a bird has none of its own anywhere. Tried only
# after every library's own art for the bird, so real art always wins.
DEFAULT_ART_ALIASES = {
    "poecile-carolinensis": "poecile-atricapillus",   # Carolina -> Black-capped Chickadee
    "sitta-pusilla": "sitta-pygmaea",                 # Brown-headed -> Pygmy Nuthatch
    "corvus-ossifragus": "corvus-brachyrhynchos",     # Fish -> American Crow
}


def art_aliases():
    out = dict(DEFAULT_ART_ALIASES)
    extra = CONFIG.get("art_aliases")
    if isinstance(extra, dict):
        for k, v in extra.items():
            if isinstance(k, str) and isinstance(v, str):
                out[k.strip()] = v.strip()
    return {k: v for k, v in out.items() if k and v and k != v}


_SLUG_ALIASES = {
    "setophaga-aestiva": "setophaga-petechia",  # Yellow Warbler split (Northern)
    "vireo-swainsoni": "vireo-gilvus",          # Warbling Vireo split (Western)
    # eBird 2026 taxonomy
    "tringa-inornata": "tringa-semipalmata",        # Willet split (Prairie)
    "cistothorus-paludicola": "cistothorus-palustris",  # Marsh Wren split (Western)
    "nannus-pacificus": "troglodytes-pacificus",    # Pacific Wren moved to Nannus
    "nannus-hiemalis": "troglodytes-hiemalis",      # Winter Wren moved to Nannus
    "nannus-troglodytes": "troglodytes-troglodytes",  # Eurasian Wren moved to Nannus
    # Renamed since the picture sets were made: the plate is filed under the
    # old name, the Atlas uses the new one.
    "leuconotopicus-villosus": "dryobates-villosus",     # Hairy Woodpecker
    "leuconotopicus-borealis": "dryobates-borealis",     # Red-cockaded Woodpecker
    "astur-cooperii": "accipiter-cooperii",              # Cooper's Hawk
    "astur-atricapillus": "accipiter-gentilis",          # American Goshawk
    "anas-crecca": "anas-carolinensis",                  # Green-winged Teal
    "cyanocorax-colliei": "calocitta-colliei",           # Black-throated Magpie-Jay
    "anarhynchus-montanus": "charadrius-montanus",       # Mountain Plover
    "anarhynchus-wilsonia": "charadrius-wilsonia",       # Wilson's Plover
    "hesperiphona-vespertina": "coccothraustes-vespertinus",  # Evening Grosbeak
    "icterus-bullockiorum": "icterus-bullockii",         # Bullock's Oriole
    "botaurus-exilis": "ixobrychus-exilis",              # Least Bittern
    "pica-nuttallii": "pica-nuttalli",                   # Yellow-billed Magpie
    "leiothlypis-luciae": "leiothlypis-lucidae",         # Lucy's Warbler
    "ardea-ibis": "bubulcus-ibis",                       # Western Cattle Egret
    "nannopterum-auritum": "phalacrocorax-auritus",      # Double-crested Cormorant
    "leiothlypis-ruficapilla": "oreothlypis-ruficapilla",  # Nashville Warbler
    "neochen-jubata": "oressochen-jubatus",              # Orinoco Goose
    "schoeniclus-aureolus": "emberiza-aureola",          # Yellow-breasted Bunting
    "schoeniclus-chrysophrys": "emberiza-chrysophrys",   # Yellow-browed Bunting
    "schoeniclus-pallasi": "emberiza-pallasi",           # Pallas's Reed Bunting
    "schoeniclus-pusillus": "emberiza-pusilla",          # Little Bunting
    "schoeniclus-rusticus": "emberiza-rustica",          # Rustic Bunting
    "schoeniclus-schoeniclus": "emberiza-schoeniclus",   # Common Reed Bunting
    "schoeniclus-spodocephalus": "emberiza-spodocephala",  # Black-faced Bunting
    "melophus-melanocephalus": "emberiza-melanocephala",  # Black-headed Bunting
    "melophus-bruniceps": "emberiza-bruniceps",          # Red-headed Bunting
    "fringillaria-sahari": "emberiza-sahari",            # House Bunting
}

# Same bird, renamed genus: a life list uploaded before the rename says
# "Troglodytes hiemalis", the sighting now arrives as "Nannus hiemalis", and
# without this the bird would show as needed. Only pure renames belong here —
# a split (Willet, Marsh Wren) is a new claim about which bird was seen, and
# the right fix there is re-uploading the export after eBird re-sorts it.
_SCI_SYNONYMS = {
    "nannus pacificus": "troglodytes pacificus",
    "nannus hiemalis": "troglodytes hiemalis",
    "nannus troglodytes": "troglodytes troglodytes",
}
_SCI_SYNONYMS.update({v: k for k, v in list(_SCI_SYNONYMS.items())})


def _credit_for(url):
    """Attribution for a resolved /images/<library>/... URL, or None for
    silhouettes: the per-image entry if there is one, else the library's own
    default credit from its library.json."""
    if not url or "/images/" not in url:
        return None
    rel = url.split("/images/", 1)[1].split("?", 1)[0]
    if "/" not in rel:
        return None
    lib, fname = rel.split("/", 1)
    base = fname.rsplit(".", 1)[0].rsplit("_", 1)[0]  # strip ext + _perched/_flight
    own = load_credits().get("%s/%s" % (lib, base))
    if own:
        return own
    meta = list_libraries().get(lib)
    if not meta or not (meta["author"] or meta["license"]):
        return None
    return {"author": meta["author"], "license": meta["license"],
            "licenseUrl": meta["licenseUrl"], "source": meta["source"]}


# Existence lookups go through a per-library index of images/<lib>/ rebuilt
# only when that folder's mtime changes (adds/removes/renames touch it).
# Probing the filesystem per species per request added up to thousands of
# stat calls on every /api/nearby and /api/atlas hit.
_img_index = {}  # lib -> {"mtime", "names"}
_IMG_EXT_PRIORITY = {"png": 0, "jpg": 1, "jpeg": 2, "webp": 3}


def _mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return None


def _images_index(lib):
    return _memo(("idx", lib), lambda: _images_index_now(lib))


def _images_index_now(lib):
    folder = os.path.join(IMAGES_DIR, lib)
    mt = _mtime(folder)
    if mt is None:
        return {}
    idx = _img_index.setdefault(lib, {"mtime": None, "names": {}})
    if idx["mtime"] != mt:
        names = {}
        for name in os.listdir(folder):
            base, _, ext = name.rpartition(".")
            pri = _IMG_EXT_PRIORITY.get(ext.lower())
            if not base or pri is None:
                continue
            cur = names.get(base)
            if cur is None or pri < cur[1]:
                names[base] = (name, pri)
        idx["names"] = {b: n for b, (n, _) in names.items()}
        idx["mtime"] = mt
    return idx["names"]


def library_counts():
    """Number of species with a perched image, per library."""
    out = {}
    for lib in list_libraries():
        out[lib] = sum(1 for b in _images_index(lib) if b.endswith("_perched"))
    return out


def _find_image(lib, base, suffix=""):
    """Local illustration for a species/pose in one library, or None. Never a
    URL off this machine. `base` may be an eBird speciesCode (uploads /
    build_images output) or a scientific-name slug (a whole bundled set). A
    modification-time query busts the browser cache when a file is replaced."""
    if not base or not lib:
        return None
    name = _images_index(lib).get(base + suffix)
    if not name:
        return None
    mt = _memo(("img", lib, name), lambda: _mtime(os.path.join(IMAGES_DIR, lib, name)))
    if mt is None:
        return None
    return "/images/%s/%s?m=%d" % (lib, name, int(mt))


# ABA rarity codes (data/aba_codes.json, built by build_aba_codes.py from the
# ABA Checklist): {speciesCode: 1..6}. Absent file = no codes shown.
ABA_CODES_PATH = os.path.join(DATA_DIR, "aba_codes.json")
_aba_cache = {"mtime": None, "data": {}}


def aba_codes():
    try:
        mt = os.path.getmtime(ABA_CODES_PATH)
    except OSError:
        mt = None
    if _aba_cache["mtime"] != mt:
        _aba_cache["data"] = (read_json(ABA_CODES_PATH, {}) if mt is not None else {}) or {}
        _aba_cache["mtime"] = mt
    return _aba_cache["data"]


def enrich(obs, table):
    sci = (obs.get("sciName") or "").lower()
    row = table.get(sci) or table.get(binomial(sci)) or {}
    length_in = row.get("lengthIn", 8)
    shape = row.get("shape", "songbird")
    guessed = "lengthIn" not in row
    code = obs.get("speciesCode") or ""
    bslug = _img_slug(binomial(sci))
    aslug = _SLUG_ALIASES.get(bslug)
    # Real art wins if on disk — the preferred library first, then the fallback
    # library, then the typed sumi-ink silhouette. Never a URL. Within a
    # library, art is keyed by eBird code or by scientific-name slug, perched
    # pose preferred; your own code-named art outranks a set's slug art, and a
    # pre-split alias is the last resort, so new art under the current name
    # always takes over. Both poses come from the same library, so a bird never
    # changes style mid-flight.
    def own(lib):
        """This bird's own (perched, flight) art in one library."""
        p = (_find_image(lib, code, "_perched") or _find_image(lib, bslug, "_perched")
             or _find_image(lib, aslug, "_perched")
             or _find_image(lib, code) or _find_image(lib, bslug) or _find_image(lib, aslug))
        if not p:
            return None, None
        return p, (_find_image(lib, code, "_flight") or _find_image(lib, bslug, "_flight")
                   or _find_image(lib, aslug, "_flight"))

    # A look-alike's art is the last step before a silhouette: used only when
    # neither the chosen library nor the fill-gaps library has the bird's own
    # art. No label marks it.
    look = art_aliases().get(bslug)

    def looked(lib):
        if not look:
            return None, None
        p = _find_image(lib, look, "_perched") or _find_image(lib, look)
        return (p, _find_image(lib, look, "_flight")) if p else (None, None)

    order = library_order()
    # The household's pick of woodblock pack for this bird goes first within
    # the woodblock group (when that pack has it).
    pick = art_pick(bslug, "perched")
    group = set(woodblock_group())
    if pick in order and pick in woodblock_packs() + [WOODBLOCK]:
        first = min(order.index(l) for l in order if l in woodblock_group())
        order = order[:first] + [pick] + [l for l in order[first:] if l != pick]
    every_lib = order + [l for l in list_libraries() if l not in set(order)]
    owns = {lib: own(lib) for lib in every_lib}
    use_look = bool(look) and not any(owns[lib][0] for lib in order)
    perched = flight = lib_used = None
    for lib in order:
        perched, flight = looked(lib) if use_look else owns[lib]
        if perched:
            lib_used = lib
            break
    # A woodblock bird's flight can come from another woodblock pack (Pick
    # woodblocks keeps one perched and one flight picture, from any packs).
    if lib_used in group and not use_look:
        fl_pick = art_pick(bslug, "flight")
        for l in ([fl_pick] if fl_pick in group else []) + [lib_used] + [l for l in order if l in group]:
            f = (_find_image(l, code, "_flight") or _find_image(l, bslug, "_flight")
                 or _find_image(l, aslug, "_flight"))
            if f:
                flight = f
                break
    img = perched or ("/vendor/silhouettes/%s.svg?v=3" % shape)
    # Every library's version of this bird, the one the board uses first, so
    # the Atlas can show them all rather than just the collage's pick.
    art = []
    for lib in every_lib:
        p, f = owns[lib]
        if not p and use_look and lib in order:
            p, f = looked(lib)
        if not p:
            continue
        if lib == lib_used:
            f = flight   # may be another woodblock pack's in-flight picture
        art.append({"library": lib, "libraryName": list_libraries()[lib]["name"],
                    "img": p, "imgFlight": f, "credit": _credit_for(p),
                    "woodblock": lib in group, "picked": lib == pick})
    return {
        "lengthIn": length_in, "shape": shape, "guessedSize": guessed,
        "img": img, "imgFlight": flight, "hasArt": bool(perched),
        "library": lib_used, "credit": _credit_for(perched), "art": art, "artKey": bslug,
        "abaCode": (aba_codes().get("codes") or {}).get(code),
    }


# ---- sightings cache + atlas registry -------------------------------------
# eBird is polled at most once an hour (per distance); every page load in
# between is served from disk. Each fresh fetch also folds into a cumulative
# registry (data/atlas.json) of every species that has ever shown up here —
# that's what the Atlas page browses.
NEARBY_CACHE_PATH = os.path.join(DATA_DIR, "cache_nearby.json")
ATLAS_PATH = os.path.join(DATA_DIR, "atlas.json")
NEARBY_TTL_S = 3600
_cache_lock = threading.Lock()


# A species flies on the collage while it's a fresh arrival: first recorded by
# our polling within the last 24 h, or returning after being gone a while.
NEW_WINDOW_S = 24 * 3600  # default fresh-arrival window; overridden by settings
ARRIVAL_GAP_DAYS = 14  # unseen at least this long, then seen again = a re-arrival


def _obs_date(s):
    if not s:
        return None
    try:
        return datetime.date.fromisoformat(s[:10])
    except (ValueError, TypeError):
        return None


def _gap_days(prev_obs, new_obs):
    # Signed: only a genuinely LATER sighting can count as a re-arrival. A
    # late-submitted old checklist (new obs date before lastSeen) must not
    # re-stamp the species as fresh.
    a, b = _obs_date(prev_obs), _obs_date(new_obs)
    return (b - a).days if (a and b) else 0


def _update_atlas(obs_list, fetched_at, prev_poll_at=0):
    atlas = read_json(ATLAS_PATH, {})
    # If the app itself was away longer than the re-arrival window, this pull
    # cannot tell "the bird came back" from "nobody was watching": every species
    # shows a gap since lastSeen and the entire board takes flight at once. Treat
    # the catch-up pull as a fresh baseline instead — record what is here, flag
    # nothing as new, and let flight reappear organically on the next poll.
    catching_up = bool(prev_poll_at) and (fetched_at - prev_poll_at) >= ARRIVAL_GAP_DAYS * 86400
    # ...but a species the registry has never held is new information however
    # long we were away: not seeing it before is a fact about the record, not a
    # guess about the bird. Only the re-arrival test is suppressed. An empty
    # registry is the exception — a first run would flag the entire flock, which
    # is the baseline the app is meant to ship with.
    seed_run = catching_up and not atlas
    for o in obs_list:
        code = o.get("speciesCode")
        if not code:
            continue
        cur = atlas.get(code) or {}
        new_dt = o.get("obsDt") or ""
        # Stamp the arrival time when the species is brand new, or when it comes
        # back after an absence; otherwise carry the existing stamp (0 = legacy /
        # continuing, so it won't suddenly fly).
        if not cur:
            arrived = not seed_run                      # never recorded here before
        else:
            arrived = (not catching_up) and _gap_days(cur.get("lastSeen"), new_dt) >= ARRIVAL_GAP_DAYS
        first_fetched = fetched_at if arrived else cur.get("firstFetchedAt", 0)
        entry = {
            "speciesCode": code,
            "comName": o.get("comName") or cur.get("comName") or "",
            "sciName": o.get("sciName") or cur.get("sciName") or "",
            "firstSeen": cur.get("firstSeen") or new_dt,
            "lastSeen": max(cur.get("lastSeen") or "", new_dt),
            "lastLoc": cur.get("lastLoc") or "",
            "firstFetchedAt": first_fetched,
        }
        # The location follows the most-recent sighting only — a late-submitted
        # older checklist keeps the newer location.
        if new_dt >= (cur.get("lastSeen") or ""):
            entry["lastLoc"] = o.get("locName") or entry["lastLoc"]
        atlas[code] = entry
    write_json_atomic(ATLAS_PATH, atlas)


def _real_species(obs_list):
    """Only full species. eBird's nearby feed also carries hybrids
    (Snow/Ross's x Cackling/Canada Goose), slashes, spuhs and subspecies
    forms; none of those is a bird you can need, so they never reach the
    board or the atlas. A code the taxonomy doesn't know is kept — better a
    stray than a silently missing bird."""
    tax = taxonomy_by_code()
    out = []
    for o in obs_list:
        t = tax.get(o.get("speciesCode") or "")
        if t and t.get("category") != "species":
            continue
        out.append(o)
    return out


def get_nearby_obs(place=None):
    """Raw eBird obs around one eBird place (default: the one the collage
    shows) for the current radius, from the disk cache when it's less than an
    hour old. Life-list filtering happens per-request afterwards, so list
    edits show up without waiting out the cache. Only the install's first
    place feeds the Atlas's "seen here" record, so switching the collage to
    another place doesn't make its birds look local."""
    import time as _time
    st = load_settings()
    place = place or cur_place(st)
    dist_km = effective_dist_km(st)
    with _cache_lock:
        whole = read_json(NEARBY_CACHE_PATH, {})
        allp = whole.get("places") if isinstance(whole.get("places"), dict) else {}
        cache = allp.get(place["id"]) or {}
        fresh = (cache.get("dist_km") == dist_km and
                 cache.get("lat") == place["lat"] and cache.get("lng") == place["lng"] and
                 _time.time() - cache.get("fetched_at", 0) < NEARBY_TTL_S)
        if fresh:
            return _real_species(cache.get("obs", [])), cache.get("fetched_at", 0)
        try:
            obs = ebird_get("/data/obs/geo/recent?" + q(
                lat=place["lat"], lng=place["lng"], dist=dist_km,
                back=CONFIG["back_days"], includeProvisional="true"))
        except Exception:
            if cache.get("obs"):  # eBird down -> serve stale rather than fail
                return _real_species(cache["obs"]), cache.get("fetched_at", 0)
            raise
        obs = _real_species(obs)
        fetched_at = _time.time()
        allp[place["id"]] = {"fetched_at": fetched_at, "dist_km": dist_km,
                             "lat": place["lat"], "lng": place["lng"], "obs": obs}
        allp = {k: v for k, v in allp.items() if k in {p["id"] for p in st["places"]}}
        write_json_atomic(NEARBY_CACHE_PATH, {"places": allp})
        if place["id"] == st["places"][0]["id"]:
            _update_atlas(obs, fetched_at, cache.get("fetched_at", 0))
        return obs, fetched_at


STATES_PATH = os.path.join(DATA_DIR, "ebird_states.json")
PLACE_REGIONS_PATH = os.path.join(DATA_DIR, "place_regions.json")


def place_region(place):
    """The state or province an eBird place is in ({code, country}), from the
    nearest eBird hotspot, looked up once per spot and kept on disk."""
    key = "%.4f,%.4f" % (place["lat"], place["lng"])
    known = read_json(PLACE_REGIONS_PATH, {})
    if key in known:
        return known[key]
    spots = ebird_get("/ref/hotspot/geo?" + q(lat=place["lat"], lng=place["lng"], dist=50, fmt="json")) or []
    best = min(spots, key=lambda h: (h.get("lat", 0) - place["lat"]) ** 2 + (h.get("lng", 0) - place["lng"]) ** 2,
               default=None)
    if not best or not best.get("subnational1Code"):
        return None
    out = {"code": best["subnational1Code"], "country": best.get("countryCode") or best["subnational1Code"][:2]}
    known[key] = out
    write_json_atomic(PLACE_REGIONS_PATH, known)
    return out


def ebird_areas(st=None):
    """The eBird tab's area pills: near each eBird place, each place's state,
    each place's country. The first is the place the collage shows."""
    st = st or load_settings()
    miles = st["dist_miles"]
    names = {r["code"]: r["name"] for r in (read_json(STATES_PATH, None) or [])}
    places = sorted(st["places"], key=lambda p: p["id"] != st["place"])
    near, states, countries = [], [], []
    for p in st["places"]:
        near.append({"key": "near:" + p["id"], "label": p["name"],
                     "sub": "Within %d mi of %s" % (miles, p["name"])})
    for p in places:
        try:
            reg = place_region(p)
        except Exception:
            reg = None
        if not reg:
            continue
        if reg["code"] not in [a["code"] for a in states]:
            states.append({"key": "region:" + reg["code"], "code": reg["code"],
                           "label": names.get(reg["code"], reg["code"]),
                           "sub": "Anywhere in " + names.get(reg["code"], reg["code"])})
        if reg["country"] not in [a["code"] for a in countries]:
            label = {"US": "US", "CA": "Canada"}.get(reg["country"], reg["country"])
            countries.append({"key": "region:" + reg["country"], "code": reg["country"], "label": label,
                              "sub": "Anywhere in " + ("the US" if label == "US" else label)})
    return {"areas": near + states + countries, "default": "near:" + st["place"],
            "local": "near:" + st["places"][0]["id"]}


def ebird_states():
    """US states and Canadian provinces, [{code, name}], from eBird once,
    then kept on disk."""
    data = read_json(STATES_PATH, None)
    if data:
        return data
    out = []
    for country, label in (("US", "US"), ("CA", "Canada")):
        for row in ebird_get("/ref/region/list/subnational1/%s" % country):
            out.append({"code": row.get("code"), "name": row.get("name"), "country": label})
    out = [r for r in out if r["code"] and r["name"]]
    write_json_atomic(STATES_PATH, out)
    return out


# ---- eBird proxy ---------------------------------------------------------
def ebird_get(path_and_query):
    if not CONFIG.get("ebird_api_key"):
        raise RuntimeError("No eBird API key set. Put it in config.json (ebird_api_key) "
                           "or the EBIRD_API_KEY environment variable.")
    req = urllib.request.Request(
        EBIRD_BASE + path_and_query,
        headers={"X-eBirdApiToken": CONFIG["ebird_api_key"]},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def q(**kw):
    return "&".join(f"{k}={urllib.parse.quote(str(v))}" for k, v in kw.items())


# ---- taxonomy (for the needs editor's species search) --------------------
_taxonomy_cache = None


def load_taxonomy():
    global _taxonomy_cache
    if _taxonomy_cache is not None:
        return _taxonomy_cache
    path = os.path.join(DATA_DIR, "taxonomy.json")
    tax = read_json(path, None)
    if not tax:
        tax = ebird_get("/ref/taxonomy/ebird?fmt=json&locale=en")
        write_json_atomic(path, tax)
    _taxonomy_cache = [
        {"comName": t.get("comName", ""), "sciName": t.get("sciName", ""),
         "speciesCode": t.get("speciesCode", "")}
        for t in tax if t.get("category") == "species"
    ]
    return _taxonomy_cache


# The atlas notebook groups species by real taxonomy. eBird's taxonomy file
# already carries order + family for every speciesCode, so this is a join at
# the source rather than new data entry. taxonOrder keeps the notebook's
# chapters and rows in taxonomic sequence.
_tax_by_code = None


def taxonomy_by_code():
    global _tax_by_code
    if _tax_by_code is None:
        path = os.path.join(DATA_DIR, "taxonomy.json")
        tax = read_json(path, None)
        if not tax:
            tax = ebird_get("/ref/taxonomy/ebird?fmt=json&locale=en")
            write_json_atomic(path, tax)
        _tax_by_code = {t["speciesCode"]: t for t in tax if t.get("speciesCode")}
    return _tax_by_code


_tax_by_sci = None


def my_sightings_rows(person, code):
    """All of one person's export rows for a species, newest first. One
    species can be filed under several names (a subspecies, a group, a
    domestic form), so gather every name that maps to this code."""
    out = []
    for sci, rows in read_json(sightings_path(person), {}).items():
        if taxonomy_code_for(sci) == code:
            out += rows
    out.sort(key=lambda e: (e.get("date") or "", e.get("time") or ""), reverse=True)
    return out


# BirdNET (the Heard stations) still uses some names eBird has since changed.
# Old name -> eBird's current one. A rename the common name already catches
# needs no entry; a lump, where the common name changed too, does.
_OLD_SCI_NAMES = {
    "dryobates villosus": "leuconotopicus villosus",          # Hairy Woodpecker
    "accipiter cooperii": "astur cooperii",                   # Cooper's Hawk
    "coccothraustes vespertinus": "hesperiphona vespertina",  # Evening Grosbeak
    "empidonax occidentalis": "empidonax difficilis",         # Cordilleran -> Western Flycatcher
}
_tax_by_com = None


def taxonomy_code_for(sci, com=None):
    """eBird species code for a scientific name; with com, a common name to
    fall back on when the scientific name is one eBird no longer uses."""
    global _tax_by_sci, _tax_by_com
    if _tax_by_sci is None:
        species = [t for t in taxonomy_by_code().values() if t.get("category") == "species"]
        _tax_by_sci = {(t.get("sciName") or "").lower(): t["speciesCode"] for t in species}
        _tax_by_com = {(t.get("comName") or "").lower(): t["speciesCode"] for t in species}
    bino = binomial((sci or "").lower())
    code = _tax_by_sci.get(bino) or _tax_by_sci.get(_OLD_SCI_NAMES.get(bino, ""))
    if not code and com:
        code = _tax_by_com.get(com.strip().lower())
    return code


_heard_names_cache = {"at": 0, "data": []}


def heard_sci_for(sci):
    """The name the Heard stations file a bird under, given eBird's name for
    it (the Atlas asks with eBird's). Unchanged when they agree."""
    code = taxonomy_code_for(sci)
    if not code:
        return sci
    if time.time() - _heard_names_cache["at"] > 300:
        status, ll = heard.run_action("lifelist", {})
        _heard_names_cache.update(at=time.time(),
                                  data=ll.get("species", []) if status == 200 else [])
    names = _heard_names_cache["data"]
    if any((r.get("sci") or "").lower() == sci.lower() for r in names):
        return sci
    for r in names:
        if taxonomy_code_for(r.get("sci"), r.get("com")) == code:
            return r["sci"]
    return sci


# The polling registry only holds species that have shown up near home since
# the app started running. Each person's uploaded eBird export carries their
# whole history, so the notebook merges those in at read time — every bird
# either person has ever recorded gets a page. The registry itself (which
# drives arrival/flight tracking) is never mutated; where both know a species,
# the registry's fresher local record wins.
_seed_cache = {"key": None, "data": {}}

# Where each export location actually is (built by build_loc_regions.py) —
# the export says "Red Pond" without saying which country that pond is in.
LOC_REGIONS_PATH = os.path.join(DATA_DIR, "loc_regions.json")
_loc_regions_cache = {"mtime": None, "data": {}}


def load_loc_regions():
    try:
        mt = os.path.getmtime(LOC_REGIONS_PATH)
    except OSError:
        mt = None
    if _loc_regions_cache["mtime"] != mt:
        _loc_regions_cache["data"] = read_json(LOC_REGIONS_PATH, {})
        _loc_regions_cache["mtime"] = mt
    return _loc_regions_cache["data"]


def _qualified_loc(row):
    """'Red Pond' -> 'Red Pond · Virgin Islands (British)'. Prefers the
    resolved region for the locId; falls back to the export's own
    State/Province column (newer uploads carry it)."""
    loc = row.get("loc") or ""
    info = load_loc_regions().get(row.get("locId") or "") or {}
    region = info.get("region") or ""
    if not region and row.get("state"):
        st = row["state"]
        region = st[3:] + ", US" if st.startswith("US-") else st
    if region and region.lower() not in loc.lower():
        loc = (loc + " · " + region) if loc else region
    return loc, info.get("lat"), info.get("lng")


_seen_where_cache = {"key": None, "data": ({}, {})}


def _seen_where_build():
    """Where each person has seen each bird, and how finely that is known.
    Returns (where, levels): where = {person: {speciesCode: set of eBird
    region codes ("US-CO", "GB-ENG"), or "ABA" when only the ABA Area is
    known}}; levels = {person: "places" | "aba"}. People not in levels
    can't be placed at all.

    An uploaded sightings export (its State/Province column) is the real
    answer. Until one is uploaded, config.json's "seen_where" can stand in
    for a person: "like:<other>" = seen wherever <other> saw the same bird;
    "aba" = their whole life list is in the ABA Area."""
    where, levels = {}, {}
    for p in PEOPLE:
        mine = {}
        for sci, rows in read_json(sightings_path(p), {}).items():
            code = taxonomy_code_for(sci)
            if not code:
                continue
            for r in rows:
                st = (r.get("state") or "").strip().upper()
                if st:
                    mine.setdefault(code, set()).add(st)
        if mine:
            where[p], levels[p] = mine, "places"
    for p, rule in (CONFIG.get("seen_where") or {}).items():
        if p not in PEOPLE or p in levels or not isinstance(rule, str):
            continue
        codes = {taxonomy_code_for(e.get("sci")) for e in read_json(life_path(p), [])} - {None}
        if not codes:
            continue
        if rule.startswith("like:") and levels.get(rule[5:]) == "places":
            other = where[rule[5:]]
            where[p] = {c: set(other[c]) for c in codes if c in other}
            levels[p] = "places"
        elif rule == "aba":
            where[p] = {c: {"ABA"} for c in codes}
            levels[p] = "aba"
    return where, levels


def seen_where():
    """(where, levels) — see _seen_where_build; cached on the exports."""
    key = []
    for p in PEOPLE:
        for path in (sightings_path(p), life_path(p)):
            try:
                key.append(os.path.getmtime(path))
            except OSError:
                key.append(0)
    key = tuple(key)
    if _seen_where_cache["key"] != key:
        _seen_where_cache.update(key=key, data=_seen_where_build())
    return _seen_where_cache["data"]


def seeded_atlas_entries():
    key = []
    paths = [LOC_REGIONS_PATH]
    for p in PEOPLE:
        paths += [sightings_path(p), life_path(p)]
    for path in paths:
        try:
            key.append(os.path.getmtime(path))
        except OSError:
            key.append(0)
    key = tuple(key)
    if _seed_cache["key"] == key:
        return _seed_cache["data"]
    out = {}
    for p in PEOPLE:
        for sci, rows in read_json(sightings_path(p), {}).items():
            code = taxonomy_code_for(sci)
            if not code or not rows:
                continue
            dated = [r for r in rows if r.get("date")]
            if not dated:
                continue
            newest, oldest = dated[0], dated[-1]  # rows are newest-first
            loc, lat, lng = _qualified_loc(newest)
            # Each person's own dates too, so a page can say whose sighting
            # a date is.
            mine = {"first": oldest["date"], "last": newest["date"], "loc": loc}
            cur = out.get(code)
            if cur is None:
                out[code] = {
                    "speciesCode": code,
                    "comName": newest.get("common") or "",
                    "sciName": binomial(sci).capitalize(),
                    "firstSeen": oldest["date"], "lastSeen": newest["date"],
                    "lastLoc": loc, "lastLat": lat, "lastLng": lng,
                    "firstFetchedAt": 0, "seeded": True,
                    "by": {p: mine},
                }
            else:
                # One species can come in under several names (a subspecies,
                # a domestic form): widen this person's dates, don't replace.
                had = cur.setdefault("by", {}).get(p)
                if had:
                    if mine["first"] < had["first"]:
                        had["first"] = mine["first"]
                    if mine["last"] > had["last"]:
                        had["last"], had["loc"] = mine["last"], mine["loc"]
                else:
                    cur["by"][p] = mine
                if not cur["firstSeen"] or oldest["date"] < cur["firstSeen"]:
                    cur["firstSeen"] = oldest["date"]
                if newest["date"] > (cur["lastSeen"] or ""):
                    cur["lastSeen"] = newest["date"]
                    cur["lastLoc"] = loc or cur["lastLoc"]
                    cur["lastLat"], cur["lastLng"] = lat, lng
        # The life list catches species the sightings export doesn't cover —
        # a life list carries no dates or places, so those pages seed blank.
        for e in read_json(life_path(p), []):
            code = taxonomy_code_for(e.get("sci"))
            if not code or code in out:
                continue
            out[code] = {
                "speciesCode": code,
                "comName": e.get("common") or "",
                "sciName": binomial((e.get("sci") or "").lower()).capitalize(),
                "firstSeen": "", "lastSeen": "", "lastLoc": "",
                "firstFetchedAt": 0, "seeded": True,
            }
    _seed_cache["key"] = key
    _seed_cache["data"] = out
    return out


# Every species gets a page, seen or not. The master list is AviList, the
# world checklist (data/atlas_species.json, built by build_atlas_species.py
# from the AviList spreadsheet) — the same list the household's photo
# classifier uses. Each entry is keyed by its eBird species code so names,
# art and life lists line up. The page's scopes (home region, ABA Area) are
# sets of species codes from eBird's regional checklists, cached on disk as
# data/region_species_<regions>.json.
ATLAS_SPECIES_PATH = os.path.join(DATA_DIR, "atlas_species.json")
_atlas_species_cache = {"mtime": None, "data": []}
_region_cache = {}   # regions key -> {"mtime", "data"}


def region_species_path(regions):
    return os.path.join(DATA_DIR, "region_species_%s.json" % "-".join(regions))


def load_atlas_species():
    try:
        mt = os.path.getmtime(ATLAS_SPECIES_PATH)
    except OSError:
        mt = None
    if _atlas_species_cache["mtime"] != mt:
        data = read_json(ATLAS_SPECIES_PATH, {}) if mt is not None else {}
        _atlas_species_cache["data"] = data.get("species") or []
        _atlas_species_cache["mtime"] = mt
    return _atlas_species_cache["data"]


def fetch_region_species(regions):
    tax = taxonomy_by_code()
    codes = set()
    for r in regions:
        codes.update(ebird_get("/product/spplist/%s" % urllib.parse.quote(r)))
    codes = sorted(c for c in codes if (tax.get(c) or {}).get("category") == "species")
    out = {"regions": list(regions),
           "fetched": datetime.date.today().isoformat(),
           "codes": codes}
    write_json_atomic(region_species_path(regions), out)
    return out


def load_region_species(regions):
    """Species codes on the eBird checklists of these regions, or None when
    no regions are given. Fetched once from /product/spplist and kept on
    disk (delete the file to refresh)."""
    regions = [r for r in (regions or []) if r]
    if not regions:
        return None
    key = "-".join(regions)
    path = region_species_path(regions)
    cache = _region_cache.setdefault(key, {"mtime": None, "data": None})
    try:
        mt = os.path.getmtime(path)
    except OSError:
        mt = None
    if mt is None or cache["mtime"] != mt:
        data = read_json(path, None)
        if not data:
            try:
                data = fetch_region_species(regions)
            except Exception as e:
                print("WARNING: couldn't fetch the species list for %s (%s)" % (key, e))
                data = {"codes": []}
        cache["data"] = set(data.get("codes") or [])
        try:
            cache["mtime"] = os.path.getmtime(path)
        except OSError:
            cache["mtime"] = None
    return cache["data"]


def atlas_scopes():
    """The Atlas's roll-up scopes as sets of species codes: ("region", set or
    None) for the home region and ("aba", set or None) for the ABA Area. The
    ABA Checklist is the authority when it has been built; eBird's regional
    lists also carry escapes and exotics (Common Ostrich, Emu) the ABA
    doesn't recognise, so they stand in only without it."""
    region = load_region_species([CONFIG.get("atlas_region") or ""])
    aba = set(aba_codes().get("codes") or {}) or None
    if aba is None:
        aba = load_region_species(CONFIG.get("aba_regions") or CONFIG.get("atlas_regions") or [])
    return region, aba


def regional_atlas_entries():
    """Blank pages for every species on the master list. eBird's common name
    is used so it matches the life lists; AviList's English name rides along
    as aviName."""
    tax = taxonomy_by_code()
    out = {}
    for sp in load_atlas_species():
        code = sp.get("speciesCode")
        t = tax.get(code)
        if not t:
            continue
        out[code] = {
            "speciesCode": code,
            "comName": t.get("comName") or sp.get("aviName") or "",
            "sciName": t.get("sciName") or sp.get("sciName") or "",
            "aviName": sp.get("aviName") or "",
            "extinct": sp.get("extinct") or "",
            "iucn": sp.get("iucn") or "",
            "firstSeen": "", "lastSeen": "", "lastLoc": "",
            "firstFetchedAt": 0, "regional": True,
        }
    return out


def taxonomy_fields(code):
    t = taxonomy_by_code().get(code) or {}
    return {
        "orderSciName": t.get("order", ""),
        "familyComName": t.get("familyComName", ""),
        "familySciName": t.get("familySciName", ""),
        "taxonOrder": t.get("taxonOrder", 0),
    }


# ---- atlas notebook notes + photos ----------------------------------------
# Field notes and ID notes are user-authored content, persisted per species so
# they survive reloads and sync between devices. The client queues writes in
# localStorage when offline and replays them here, passing the authored date.
BIRD_NOTES_PATH = os.path.join(DATA_DIR, "bird_notes.json")
PHOTOS_DIR = os.path.join(DATA_DIR, "photos")

# Household photographs (from the PUC build): photos_dir holds photos.json,
# {slug: {sci, common, dir, photos: [{file, title, date, place, gallery,
# camera, link, by}]}}, keyed by the slugified scientific name, and one
# sub-folder per species named by the entry's "dir" (else the slug).
_household_cache = {"path": None, "mtime": None, "data": {}}


DEFAULT_PHOTOS_DIR = "photos"     # app/photos: travels with the app


def photos_path(d):
    """Disk path of a photos_dir setting: "~/…" under the home folder, a
    relative one inside the app folder ("" = none)."""
    if not d:
        return ""
    d = os.path.expanduser(d)
    return os.path.abspath(d if os.path.isabs(d) else os.path.join(ROOT, d))


def photos_setting(full):
    """How a chosen folder is saved: relative inside the app folder (so it
    moves with the app), "~/…" under the home folder, else absolute."""
    full = os.path.abspath(full)
    home = os.path.expanduser("~")
    if full == ROOT or full.startswith(ROOT + os.sep):
        return os.path.relpath(full, ROOT)
    if full == home:
        return "~"
    if full.startswith(home + os.sep):
        return "~/" + os.path.relpath(full, home)
    return full


def household_dir():
    """The household photos folder the ⚙ page set ("" = none)."""
    return photos_path(load_settings()["photos_dir"])


# Folders the ⚙ page's picker may show: the home folder and the app folder.
_BROWSE_SKIP = (".photoslibrary", ".lrlibrary", ".app", ".lrdata", ".bundle", ".pkg")


def browse_roots():
    return [os.path.realpath(os.path.expanduser("~")), os.path.realpath(ROOT)]


def browse_folder(raw):
    """One level of the photos-folder picker: the folder, its parent (inside
    the allowed roots), and its sub-folders, each marked with how many birds
    its photos.json lists (0 = no photos.json)."""
    roots = browse_roots()
    full = os.path.realpath(photos_path(raw) or roots[0])
    if not any(full == r or full.startswith(r + os.sep) for r in roots) or not os.path.isdir(full):
        full = roots[0]

    def birds(d):
        try:
            with open(os.path.join(d, "photos.json"), encoding="utf-8") as f:
                j = json.load(f)
            return len(j) if isinstance(j, dict) else 0
        except (OSError, ValueError):
            return 0
    folders = []
    try:
        names = sorted(os.listdir(full), key=str.lower)
    except OSError:
        names = []
    for n in names:
        p = os.path.join(full, n)
        if n.startswith(".") or n.lower().endswith(_BROWSE_SKIP) or not os.path.isdir(p):
            continue
        folders.append({"name": n, "path": photos_setting(p), "birds": birds(p)})
        if len(folders) >= 400:
            break
    parent = os.path.dirname(full)
    up = parent if parent != full and any(parent == r or parent.startswith(r + os.sep) for r in roots) else None
    return {"path": photos_setting(full), "name": os.path.basename(full) or full,
            "birds": birds(full), "parent": photos_setting(up) if up else None,
            "folders": folders,
            "places": [{"name": "Home", "path": "~"}, {"name": "App folder", "path": "."}]}


def household_index():
    """photos.json in the household folder, re-read when it (or the folder
    setting) changes."""
    base = household_dir()
    if not base:
        return {}
    path = os.path.join(base, "photos.json")
    try:
        mt = os.path.getmtime(path)
    except OSError:
        return {}
    if _household_cache["mtime"] != mt or _household_cache["path"] != path:
        _household_cache["path"] = path
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            _household_cache["data"] = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            _household_cache["data"] = {}
        _household_cache["mtime"] = mt
    return _household_cache["data"]


def household_slug(sci):
    return re.sub(r"[^a-z0-9]+", "-", (sci or "").lower()).strip("-")


def household_folder(slug):
    """Disk folder of a species' household photos, or None."""
    entry = household_index().get(slug)
    if not isinstance(entry, dict):
        return None
    sub = str(entry.get("dir") or slug)
    if os.path.isabs(sub) or os.sep in sub or sub in ("", ".", ".."):
        return None
    return os.path.join(household_dir(), sub)


# Starred household photos: stars.json beside photos.json, {slug: [file, ...]}.
# A starred photo is the one that stands for the bird (its Atlas card); with
# several starred, one is picked at random each time. Kept apart from
# photos.json so a fresh copy of the folder's index doesn't lose the stars.
def household_stars_path():
    base = household_dir()
    return os.path.join(base, "stars.json") if base else ""


def household_stars():
    path = household_stars_path()
    data = read_json(path, {}) if path and os.path.exists(path) else {}
    return data if isinstance(data, dict) else {}


def household_photos(sci):
    """A species' household photos, newest first, each with its URL and
    whether it's starred."""
    slug = household_slug(sci)
    entry = household_index().get(slug)
    if not isinstance(entry, dict):
        return []
    stars = set(household_stars().get(slug) or [])
    out = [dict(p, url="/household-photos/%s/%s" % (slug, urllib.parse.quote(p["file"])),
                starred=p["file"] in stars)
           for p in entry.get("photos", []) if isinstance(p, dict) and p.get("file")]
    out.sort(key=lambda p: str(p.get("date") or ""), reverse=True)
    return out


def household_pick(photos):
    """The photo that stands for the bird: a random starred one, else the newest."""
    starred = [p for p in photos if p.get("starred")]
    return random.choice(starred) if starred else (photos[0] if photos else None)

# Species descriptions for the About tab, built by build_descriptions.py from
# Wikipedia lead extracts (CC BY-SA; each entry carries its article URL for
# attribution). Keyed by lowercase scientific binomial.
DESCRIPTIONS_PATH = os.path.join(DATA_DIR, "descriptions.json")
_desc_cache = {"mtime": None, "data": {}}


def load_descriptions():
    # mtime-checked so a build_descriptions.py run shows up without a restart.
    try:
        mt = os.path.getmtime(DESCRIPTIONS_PATH)
    except OSError:
        mt = None
    if _desc_cache["mtime"] != mt:
        _desc_cache["data"] = read_json(DESCRIPTIONS_PATH, {})
        _desc_cache["mtime"] = mt
    return _desc_cache["data"]


def description_fields(sci):
    d = load_descriptions().get(binomial((sci or "").lower()))
    if not d:
        return {}
    return {"description": d.get("text", ""),
            "descriptionSource": d.get("source", ""),
            "descriptionUrl": d.get("url", "")}


# Plates flagged as needing a re-render — a working list for the artist, kept
# server-side so it's the same list on every device. {speciesCode: true}
PLATE_FLAGS_PATH = os.path.join(DATA_DIR, "plate_flags.json")


def plate_flags():
    """{code: {"<library>:<pose>": true}}. Older files held {code: true},
    meaning the woodblock perched plate — the only one there was."""
    flags = read_json(PLATE_FLAGS_PATH, {})
    return {c: (v if isinstance(v, dict) else {"%s:perched" % LEGACY_LIBRARY: True})
            for c, v in flags.items() if v}


def atlas_rows():
    """Every Atlas bird, one row each, as /api/atlas sends them."""
    with batch():
        return _atlas_rows()


def _atlas_rows():
    life = seeded_atlas_entries()      # from the personal exports
    local = read_json(ATLAS_PATH, {})  # recorded near home by polling
    base = regional_atlas_entries()    # the master checklist
    atlas = dict(base)
    # A recorded bird keeps the checklist's extra fields (aviName,
    # extinct) under its own dated record.
    for src in (life, local):
        for code, e in src.items():
            atlas[code] = dict(base.get(code) or {}, **e)
            atlas[code].pop("regional", None)
    life_sets = load_life_sets()
    active = {p: s for p, s in life_sets.items() if s}
    table = load_species_table()
    region, aba = atlas_scopes()
    where, _ = seen_where()
    app_seen = app_sightings()
    out = []
    flags = plate_flags()
    for code, e in atlas.items():
        row = dict(e)
        # Two distinct records: seen HERE (the polling registry)
        # vs seen ANYWHERE (the life-list exports).
        lo, li = local.get(code), life.get(code)
        if lo:
            row["local"] = {"first": lo.get("firstSeen") or "",
                            "last": lo.get("lastSeen") or "",
                            "loc": lo.get("lastLoc") or ""}
        if li and li.get("lastSeen"):
            row["life"] = {"first": li.get("firstSeen") or "",
                           "last": li.get("lastSeen") or "",
                           "loc": li.get("lastLoc") or "",
                           "by": li.get("by") or {}}
        # Each person's own dated sightings (their eBird export and any
        # in-app sightings), so a device's person sees their own "last seen",
        # never the household's or other birders' nearby reports.
        seen_by = {p: dict(v) for p, v in ((li or {}).get("by") or {}).items()}
        for p, codes in app_seen.items():
            for r in (codes or {}).get(code) or []:
                d = r.get("date") or ""
                if not d:
                    continue
                cur = seen_by.setdefault(p, {"first": d, "last": d, "loc": r.get("loc") or ""})
                if d < (cur.get("first") or d):
                    cur["first"] = d
                if d >= (cur.get("last") or ""):
                    cur["last"], cur["loc"] = d, r.get("loc") or cur.get("loc") or ""
        row["seenBy"] = seen_by
        # Recorded by somebody (here or on a life list), as opposed
        # to a blank page from the regional checklist.
        row["recorded"] = bool(lo or li)
        # Membership in each roll-up scope, strictly: a bird on a
        # life list but off the ABA Checklist is not an ABA bird.
        row["inRegion"] = code in region if region is not None else None
        row["inAba"] = code in aba if aba is not None else None
        row["needs"] = need_status(e.get("sciName"), active)
        # Where each person with a located export saw it, so
        # "has seen" / "still needs" can follow the Area menu.
        row["seenIn"] = {p: sorted(m.get(code, ())) for p, m in where.items()}
        row.update(enrich(e, table))
        row.update(taxonomy_fields(e.get("speciesCode")))
        row.update(description_fields(e.get("sciName")))
        row["plateFlags"] = sorted(flags.get(e.get("speciesCode"), {}))
        row["plateNotes"] = {k: v for k, v in flags.get(e.get("speciesCode"), {}).items()
                             if isinstance(v, str)}
        row["plateFlag"] = bool(row["plateFlags"])
        out.append(row)
    out.sort(key=lambda x: x.get("lastSeen") or "", reverse=True)
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = "NeedsNearby/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("  %s - %s\n" % (self.address_string(), fmt % args))

    # -- helpers --
    def send_json(self, obj, status=200):
        body = json.dumps(obj).encode("utf-8")
        # Big replies (the Atlas's ~16 MB bird list) go compressed when the
        # browser takes it: about a tenth the size over Wi-Fi.
        zipped = len(body) > 65536 and "gzip" in (self.headers.get("Accept-Encoding") or "")
        if zipped:
            body = gzip.compress(body, 5)
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            if zipped:
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass  # client (iPad) went away mid-response; nothing to do

    def send_file(self, fs_path, cache=None):
        if not os.path.isfile(fs_path):
            self.send_error(404, "Not found")
            return
        ext = os.path.splitext(fs_path)[1].lower()
        ctype = CONTENT_TYPES.get(ext, "application/octet-stream")
        with open(fs_path, "rb") as f:
            data = f.read()
        try:
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            # Hard-cache only the generated raster art (it never changes once
            # written). Silhouettes/SVG and pages stay revalidated so restyles and
            # rebuilds show up immediately.
            if cache:
                self.send_header("Cache-Control", cache)
            elif ext in (".png", ".jpg", ".jpeg", ".webp") and os.path.normpath(IMAGES_DIR) in os.path.normpath(fs_path):
                self.send_header("Cache-Control", "public, max-age=31536000")
            else:
                self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def resolve_static(self, path):
        # Map a URL path to a file on disk, jailed to known roots.
        if path == "/" or path == "":
            return os.path.join(WEB_DIR, "index.html")
        if path.startswith("/images/"):
            base, rel = IMAGES_DIR, path[len("/images/"):]
        elif path.startswith("/data/"):
            base, rel = DATA_DIR, path[len("/data/"):]
        else:
            base, rel = WEB_DIR, path.lstrip("/")
        rel = urllib.parse.unquote(rel)
        full = os.path.normpath(os.path.join(base, rel))
        if not full.startswith(os.path.normpath(base) + os.sep) and full != os.path.normpath(base):
            return None  # path traversal attempt
        return full

    # -- GET --
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path.startswith("/api/"):
            return self.handle_api_get(path, urllib.parse.parse_qs(parsed.query))
        if path.startswith("/household-photos/"):
            return self.send_household_photo(path[len("/household-photos/"):])
        fs_path = self.resolve_static(path)
        if fs_path is None:
            return self.send_error(403, "Forbidden")
        self.send_file(fs_path)

    def send_household_photo(self, rest):
        """/household-photos/<slug>/<file>: only files photos.json lists."""
        slug, _, name = rest.partition("/")
        name = urllib.parse.unquote(name)
        folder = household_folder(slug)
        listed = {p.get("file") for p in household_index().get(slug, {}).get("photos", [])
                  if isinstance(p, dict)} if folder else set()
        if not folder or name not in listed or "/" in name or name in ("", ".", ".."):
            return self.send_error(404, "Not found")
        self.send_file(os.path.join(folder, name), "public, max-age=86400")

    @staticmethod
    def _libraries_payload():
        counts = library_counts()
        packs = set(woodblock_packs())
        out = []
        for lib, meta in list_libraries().items():
            row = dict(meta, count=counts.get(lib, 0), inGroup=lib in packs)
            if lib == WOODBLOCK:
                # One choice for the whole group: birds any of its packs draws.
                birds = set()
                for l in woodblock_group():
                    birds |= {b for b in _images_index(l) if b.endswith("_perched")}
                row.update(groupCount=len(birds), groupPacks=len(packs) + 1)
            out.append(row)
        return out

    @staticmethod
    def _heard_collage():
        """The Heard collage: every species heard in the picker's window, in
        the shape the collage draws (art, size, pose), largest first."""
        st = load_settings()
        fly_window_s = st["flight_days"] * 86400
        table = load_species_table()
        out = []
        for h in heard.collage(st["heard_hours"]):
            o = {"speciesCode": taxonomy_code_for(h["sci"], h["com"]) or "", "sciName": h["sci"],
                 "comName": h["com"], "lastHeardS": h["last_heard_s"],
                 "heardToday": h["heard_today"], "bestConf": h["best_conf"],
                 "lastStation": h["last_station"]}
            o.update(enrich(o, table))
            is_new = bool(fly_window_s) and h["arrival_s"] is not None and h["arrival_s"] < fly_window_s
            o["isNew"] = is_new
            if is_new and o.get("imgFlight"):
                o["img"] = o["imgFlight"]
                o["pose"] = "flight"
            else:
                o["pose"] = "perched"
            out.append(o)
        out.sort(key=lambda x: x["lengthIn"], reverse=True)
        mark_centrepiece(out)
        return {"obs": out, "hours": st["heard_hours"], "status": heard.status()}

    @staticmethod
    def _atlas_filters():
        """What the Atlas filter chips need. A list is null while its source
        is off; photographed maps sci -> the URL of a random starred folder
        photo, else the newest.
          nearby: species codes reported on eBird within the distance setting
                  and Days out (the eBird collage's window), needed or not.
          heard:  [code, sci] pairs heard within the Heard collage's window."""
        st = load_settings()
        out = {"nearby": None, "places": None, "heard": None, "photographed": {}}
        if sources_now()["needs"]:
            now = datetime.datetime.now()
            limit = st["days"] + 0.999
            out["places"] = []
            # Every eBird place: what's been seen near it (Atlas "Seen near …").
            for pl in st["places"]:
                try:
                    obs, _ = get_nearby_obs(pl)
                except Exception:
                    obs = []
                codes = set()
                for o in obs:
                    try:
                        seen = datetime.datetime.fromisoformat(str(o.get("obsDt", "")).replace(" ", "T"))
                    except ValueError:
                        continue
                    if (now - seen).total_seconds() / 86400 <= limit and o.get("speciesCode"):
                        codes.add(o["speciesCode"])
                out["places"].append({"id": pl["id"], "name": pl["name"], "codes": sorted(codes)})
                if pl["id"] == st["place"]:
                    out["nearby"] = sorted(codes)
        if sources_now()["heard"]:
            out["heard"] = [[taxonomy_code_for(h["sci"], h["com"]) or "", h["sci"]]
                            for h in heard.collage(st["heard_hours"])]
        for slug, entry in household_index().items():
            if not isinstance(entry, dict) or not entry.get("sci"):
                continue
            pick = household_pick(household_photos(entry["sci"]))
            if pick:
                out["photographed"][entry["sci"]] = pick["url"]
        return out

    def handle_heard_get(self, path, qs):
        """/api/heard/<action>: the Heard source's queries, its recordings and
        its sync status. All 404 while Heard is off."""
        if not sources_now()["heard"]:
            return self.send_json({"error": "Heard is off"}, 404)
        params = {k: v[0] for k, v in qs.items()}
        action = path[len("/api/heard/"):]
        if action == "status":
            return self.send_json(heard.status())
        if action == "collage":
            return self.send_json(self._heard_collage())
        if action == "recording":
            url = heard.recording_url(params)
            if not url:
                return self.send_json({"error": "no recording"}, 404)
            try:
                data, ctype = heard.fetch_recording(url)
            except Exception:
                return self.send_json({"error": "recording unavailable"}, 502)
            try:
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        if params.get("sci"):
            params["sci"] = heard_sci_for(params["sci"])
        status, payload = heard.run_action(action, params)
        return self.send_json(payload, status)

    def handle_api_get(self, path, qs):
        if path.startswith("/api/heard/"):
            return self.handle_heard_get(path, qs)
        try:
            if path == "/api/libraries":
                st = load_settings()
                return self.send_json({"libraries": self._libraries_payload(),
                                       "library": st["library"],
                                       "fallback_library": st["fallback_library"]})

            if path == "/api/folders":
                return self.send_json(browse_folder((qs.get("path") or [""])[0]))

            if path == "/api/config":
                counts = {p: len(read_json(life_path(p), [])) for p in PEOPLE}
                st = load_settings()
                here = cur_place(st)
                return self.send_json({
                    "lat": here["lat"], "lng": here["lng"],
                    "places": st["places"], "place": st["place"], "places_max": MAX_PLACES,
                    "dist_km": effective_dist_km(st), "dist_miles": st["dist_miles"],
                    "max_dist_miles": MAX_DIST_MI,
                    "days": st["days"], "heard_hours": st["heard_hours"],
                    "whose": st["whose"], "theme": st["theme"],
                    "labels": st["labels"], "flight_days": st["flight_days"],
                    "aba_highlight": st["aba_highlight"],
                    "aba_version": aba_codes().get("version", ""),
                    "library": st["library"], "fallback_library": st["fallback_library"],
                    "centrepiece": st["centrepiece"],
                    "libraries": self._libraries_payload(),
                    "back_days": CONFIG["back_days"],
                    "place_label": here["name"],
                    "has_key": bool(CONFIG.get("ebird_api_key")),
                    "atlas_region": CONFIG.get("atlas_region") or "",
                    "atlas_region_label": CONFIG.get("atlas_region_label") or "Region",
                    "has_aba": bool(aba_codes().get("codes") or CONFIG.get("aba_regions")
                                    or CONFIG.get("atlas_regions")),
                    "people": [{"id": p, "label": PEOPLE_LABELS[p]} for p in PEOPLE],
                    "in_app": in_app_people(),
                    # How finely each person's sightings can be placed
                    # ("places" / "aba"), and what the ABA Area is made of,
                    # for the Atlas's Area menu.
                    "located": seen_where()[1],
                    "aba_regions": CONFIG.get("aba_regions") or CONFIG.get("atlas_regions") or [],
                    "life_counts": counts,
                    "sources": st["sources"],
                    "stations": heard.status()["stations"],
                    "stations_max": heard.MAX_STATIONS,
                    "min_confidence": st["min_confidence"],
                    "photos_dir": st["photos_dir"],
                    "photos_default": DEFAULT_PHOTOS_DIR,
                    "photos_species": len(household_index()),
                })

            if path == "/api/nearby":
                if not sources_now()["needs"]:
                    return self.send_json({"error": "eBird needs are off"}, 404)
                import time as _t
                obs, fetched_at = get_nearby_obs()
                fly_window_s = load_settings()["flight_days"] * 86400
                life_sets = load_life_sets()
                # An empty life list means "not uploaded yet", not "needs every
                # bird on earth" — treat that person as needing nothing so the
                # board isn't flooded before their first CSV upload.
                active = {p: s for p, s in life_sets.items() if s}
                table = load_species_table()
                atlas = read_json(ATLAS_PATH, {})
                now_ts = _t.time()
                out = []
                # No one ticked under Whose needs = no filter: every bird seen.
                whose = load_settings()["whose"]
                for o in obs:
                    needs = need_status(o.get("sciName"), active)
                    if whose and not any(needs.get(p) for p in whose):
                        continue
                    o = dict(o)
                    o["needs"] = needs
                    o.update(enrich(o, table))
                    # Fresh arrival (first recorded < 24 h ago) flies, if it has a
                    # flight illustration; everything else is perched.
                    ff = (atlas.get(o.get("speciesCode")) or {}).get("firstFetchedAt", 0)
                    is_new = bool(fly_window_s) and bool(ff) and (now_ts - ff < fly_window_s)
                    o["isNew"] = is_new
                    if is_new and o.get("imgFlight"):
                        o["img"] = o["imgFlight"]
                        o["pose"] = "flight"
                    else:
                        o["pose"] = "perched"
                    out.append(o)
                out.sort(key=lambda x: x["lengthIn"], reverse=True)
                mark_centrepiece(out)
                return self.send_json({"obs": out, "fetched_at": fetched_at})

            if path == "/api/atlas":
                return self.send_json(atlas_rows())

            if path == "/api/species":
                code = qs.get("code", [""])[0]
                if not code:
                    return self.send_json({"error": "code required"}, 400)
                # Same radius the board is using (the cog setting), not the
                # static config default — otherwise the detail page shows
                # sightings from outside the chosen circle.
                # area= picks where: near:<place id> (that place's circle)
                # or region:<code> (a state, province or country).
                st = load_settings()
                dist_km = effective_dist_km(st)
                area = qs.get("area", [""])[0]
                here = next((p for p in st["places"] if "near:" + p["id"] == area), None) or cur_place(st)
                region = area[7:] if area.startswith("region:") else ""
                if region and not re.fullmatch(r"[A-Z]{2}(-[A-Z0-9]{1,3})?", region):
                    return self.send_json({"error": "bad region"}, 400)
                if not sources_now()["needs"]:
                    data = []
                elif region:
                    data = ebird_get("/data/obs/%s/recent/%s?" % (region, urllib.parse.quote(code)) + q(
                        back=CONFIG["back_days"], includeProvisional="true"))
                else:
                    data = ebird_get("/data/obs/geo/recent/%s?" % urllib.parse.quote(code) + q(
                        lat=here["lat"], lng=here["lng"], dist=dist_km,
                        back=CONFIG["back_days"], includeProvisional="true", maxResults=200))
                table = load_species_table()
                info = {}
                if data:
                    info = enrich(data[0], table)
                    life_sets = load_life_sets()
                    active = {p: s for p, s in life_sets.items() if s}
                    info["needs"] = need_status(data[0].get("sciName"), active)
                # Your own record of this bird, from the eBird export, plus
                # whatever you've written about it. Both are local-only.
                mine = {}
                for p in PEOPLE:
                    rows = my_sightings_rows(p, code)
                    if rows:
                        mine[p] = rows
                note = read_json(NOTES_PATH, {}).get(code, "")
                return self.send_json({"sightings": data, "info": info,
                                       "mine": mine, "note": note,
                                       "people": [{"id": p, "label": PEOPLE_LABELS[p]} for p in PEOPLE]})

            if path == "/api/ebird-areas":
                if not sources_now()["needs"]:
                    return self.send_json({"error": "eBird is off"}, 404)
                return self.send_json(ebird_areas())

            if path == "/api/species-art":
                code = qs.get("code", [""])[0]
                sci = qs.get("sci", [""])[0]
                info = enrich({"speciesCode": code, "sciName": sci}, load_species_table())
                return self.send_json({"img": info["img"], "imgFlight": info["imgFlight"],
                                       "hasArt": info["hasArt"]})

            if path == "/api/bird-notes":
                code = qs.get("code", [""])[0].strip().lower()
                if not re.fullmatch(r"[a-z0-9]+", code or ""):
                    return self.send_json({"error": "valid species code required"}, 400)
                entry = read_json(BIRD_NOTES_PATH, {}).get(code, {})
                return self.send_json({"field": entry.get("field", []),
                                       "id": entry.get("id", []),
                                       "topics": entry.get("topics", {}),
                                       "sightings": entry.get("sightings", []),
                                       "attach": entry.get("attach", {})})

            if path == "/api/cutout":
                # A bird's board art in the AvianVisitors form the stamps
                # ask for: ?sci=<name>&pose=1 (perched) or 2 (flight; falls
                # back to perched). Redirects to the image file.
                sci = qs.get("sci", [""])[0].strip()
                if not re.fullmatch(r"[A-Z][A-Za-z-]{1,39}(?: [a-z][A-Za-z-]{1,39}){1,3}", sci):
                    return self.send_json({"error": "valid scientific name required"}, 400)
                art = enrich({"sciName": sci, "speciesCode": taxonomy_code_for(sci) or ""}, load_species_table())
                url = (art.get("imgFlight") if qs.get("pose", ["1"])[0] == "2" else None) or art.get("img")
                if not art.get("hasArt"):
                    return self.send_json({"error": "no art"}, 404)
                self.send_response(302)
                self.send_header("Location", url)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            if path == "/api/regions":
                # States and provinces for the Atlas / Quiz area menu.
                try:
                    return self.send_json({"regions": ebird_states()})
                except Exception as e:
                    return self.send_json({"error": "Couldn't get the list of states from eBird (%s)." % e}, 502)

            if path == "/api/region-species":
                # One state's or province's eBird checklist: species codes.
                rc = (qs.get("region") or [""])[0]
                if not re.fullmatch(r"[A-Z]{2}-[A-Z0-9]{1,3}", rc):
                    return self.send_json({"error": "region like US-CO required"}, 400)
                codes = load_region_species([rc])
                if not codes:
                    return self.send_json({"error": "Couldn't get that checklist from eBird."}, 502)
                return self.send_json({"region": rc, "codes": sorted(codes)})

            if path == "/api/atlas-filters":
                return self.send_json(self._atlas_filters())

            if path == "/api/household-photos":
                sci = qs.get("sci", [""])[0].strip()
                if not re.fullmatch(r"[A-Z][A-Za-z-]{1,39}(?: [a-z][A-Za-z-]{1,39}){1,3}", sci):
                    return self.send_json({"error": "valid scientific name required"}, 400)
                return self.send_json({"sci": sci, "photos": household_photos(sci)})

            if path == "/api/bird-photos":
                code = qs.get("code", [""])[0].strip().lower()
                if not re.fullmatch(r"[a-z0-9]+", code or ""):
                    return self.send_json({"error": "valid species code required"}, 400)
                out = []
                if os.path.isdir(PHOTOS_DIR):
                    for name in sorted(os.listdir(PHOTOS_DIR), reverse=True):
                        if not name.startswith(code + "-"):
                            continue
                        # code-<ref>-<ts>.ext ties a photo to a timeline entry
                        # (an eBird subId or a manual-sighting id); legacy
                        # code-<ts>.ext photos have no ref.
                        rest = name[len(code) + 1:].rsplit(".", 1)[0]
                        parts = rest.split("-")
                        ref = parts[0] if len(parts) == 2 else ""
                        out.append({"url": "/data/photos/" + name, "ref": ref})
                return self.send_json(out)

            if path == "/api/plate-flags":
                return self.send_json(plate_flags())

            # One species' rows from the uploaded eBird exports — the dated
            # record behind the atlas's field notes, per person.
            if path == "/api/my-sightings":
                code = qs.get("code", [""])[0].strip().lower()
                if not re.fullmatch(r"[a-z0-9]+", code or ""):
                    return self.send_json({"error": "valid species code required"}, 400)
                out = {}
                for p in PEOPLE:
                    mine = []
                    for r in my_sightings_rows(p, code):
                        loc, _, _ = _qualified_loc(r)
                        mine.append({"date": r.get("date") or "",
                                     "loc": loc, "count": r.get("count") or "",
                                     "details": r.get("details") or "",
                                     "subId": r.get("subId") or ""})
                    if mine:
                        out[p] = mine
                app = {}
                for p, by in app_sightings().items():
                    if p in PEOPLE and by.get(code):
                        app[p] = by[code]
                return self.send_json({"people": [{"id": p, "label": PEOPLE_LABELS[p]} for p in PEOPLE],
                                       "sightings": out, "app": app, "in_app": in_app_people()})

            if path == "/api/species-search":
                term = (qs.get("q", [""])[0] or "").strip().lower()
                if len(term) < 2:
                    return self.send_json([])
                tax = load_taxonomy()
                hits = [t for t in tax
                        if term in t["comName"].lower() or term in t["sciName"].lower()]
                hits.sort(key=lambda t: (not t["comName"].lower().startswith(term), t["comName"]))
                return self.send_json(hits[:25])

            return self.send_json({"error": "unknown endpoint"}, 404)
        except urllib.error.HTTPError as e:
            return self.send_json({"error": "eBird error %s: %s" % (e.code, e.reason)}, 502)
        except Exception as e:
            return self.send_json({"error": str(e)}, 500)

    # -- image upload / delete (user-supplied art, keyed by eBird code) --
    @staticmethod
    def _sniff_image(raw):
        if raw.startswith(b"\x89PNG\r\n\x1a\n"):
            return "png"
        if raw.startswith(b"\xff\xd8\xff"):
            return "jpg"
        if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":  # RIFF alone is also WAV/AVI
            return "webp"
        return None

    def handle_image(self, path, payload):
        import base64 as _b64
        code = (payload.get("code") or "").strip().lower()
        pose = payload.get("pose")
        if not re.fullmatch(r"[a-z0-9]+", code or "") or pose not in ("perched", "flight"):
            return self.send_json({"error": "valid code and pose (perched/flight) required"}, 400)
        # Uploads go into a library — the one asked for, else the preferred one.
        lib = (payload.get("library") or load_settings()["library"] or "").strip()
        if lib not in list_libraries():
            return self.send_json({"error": "unknown image library %r" % lib}, 400)
        lib_dir = os.path.join(IMAGES_DIR, lib)
        base = "%s_%s" % (code, pose)
        credit_key = "%s/%s" % (lib, code)

        # Only ever touch user-uploaded, code-named files — never a set's art.
        existing = [f for f in os.listdir(lib_dir)
                    if f.rsplit(".", 1)[0] == base and "." in f]

        if path == "/api/delete-image":
            for f in existing:
                os.remove(os.path.join(lib_dir, f))
            # drop the credit only if no poses remain for this code
            if not any(fn.startswith(code + "_") for fn in os.listdir(lib_dir)):
                credits = load_credits()
                if credits.pop(credit_key, None) is not None:
                    save_credits(credits)
            return self.send_json({"ok": True, "removed": len(existing)})

        data_url = payload.get("dataUrl") or ""
        b64 = data_url.split(",", 1)[1] if "," in data_url else data_url
        try:
            raw = _b64.b64decode(b64)
        except Exception:
            return self.send_json({"error": "couldn't decode the image data"}, 400)
        if len(raw) > 12 * 1024 * 1024:
            return self.send_json({"error": "image too large (max 12 MB)"}, 400)
        ext = self._sniff_image(raw)
        if not ext:
            return self.send_json({"error": "not a PNG, JPEG, or WebP image"}, 400)

        for f in existing:  # replace any prior upload for this species+pose
            os.remove(os.path.join(lib_dir, f))
        with open(os.path.join(lib_dir, base + "." + ext), "wb") as fh:
            fh.write(raw)
        # attribute the upload to the app's owner
        credits = load_credits()
        credits[credit_key] = {"author": CONFIG.get("owner_name", "Owner"),
                               "license": CC_BY_NC_SA, "licenseUrl": CC_BY_NC_SA_URL,
                               "source": "Uploaded"}
        save_credits(credits)
        return self.send_json({"ok": True, "file": "%s/%s.%s" % (lib, base, ext)})

    # -- create a new, empty library to upload into (e.g. your own photographs) --
    def handle_new_library(self, payload):
        name = " ".join(str(payload.get("name") or "").split())[:60]
        if not name:
            return self.send_json({"error": "a library name is required"}, 400)
        lib_id = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40]
        if not lib_id:
            return self.send_json({"error": "the name needs some letters or digits"}, 400)
        if lib_id in list_libraries() or os.path.exists(os.path.join(IMAGES_DIR, lib_id)):
            return self.send_json({"error": "a library called %r already exists" % lib_id}, 400)
        meta = {"name": name, "author": CONFIG.get("owner_name", "Owner"),
                "license": CC_BY_NC_SA, "licenseUrl": CC_BY_NC_SA_URL,
                "source": "Uploaded", "note": ""}
        os.makedirs(os.path.join(IMAGES_DIR, lib_id))
        write_json_atomic(os.path.join(IMAGES_DIR, lib_id, "library.json"), meta)
        _lib_cache["mtime"] = None  # images/ changed; re-list on next call
        return self.send_json({"ok": True, "id": lib_id,
                               "libraries": self._libraries_payload()})

    # -- POST (settings + life lists + image uploads) --
    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path not in ("/api/lifelist", "/api/settings", "/api/note",
                               "/api/upload-image", "/api/delete-image",
                               "/api/bird-notes", "/api/bird-photos",
                               "/api/plate-flags", "/api/art-pick", "/api/woodblock-keep", "/api/places", "/api/libraries", "/api/stations",
                               "/api/photo-stars", "/api/app-sightings"):
            return self.send_json({"error": "unknown endpoint"}, 404)
        try:
            length = int(self.headers.get("Content-Length", 0))
            payload = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

            if parsed.path in ("/api/upload-image", "/api/delete-image"):
                return self.handle_image(parsed.path, payload)

            if parsed.path == "/api/libraries":
                return self.handle_new_library(payload)

            if parsed.path == "/api/photo-stars":
                # Star or unstar one household photo: {sci, file, starred}.
                sci = (payload.get("sci") or "").strip()
                fname = payload.get("file") or ""
                slug = household_slug(sci)
                entry = household_index().get(slug)
                listed = {p.get("file") for p in (entry or {}).get("photos", []) if isinstance(p, dict)}
                if not sci or not isinstance(entry, dict) or fname not in listed:
                    return self.send_json({"error": "no such photo"}, 400)
                stars = household_stars()
                files = [f for f in (stars.get(slug) or []) if f in listed and f != fname]
                if payload.get("starred"):
                    files.append(fname)
                if files:
                    stars[slug] = files
                else:
                    stars.pop(slug, None)
                write_json_atomic(household_stars_path(), stars)
                pick = household_pick(household_photos(sci))
                return self.send_json({"ok": True, "starred": files,
                                       "photo": pick["url"] if pick else None})

            if parsed.path == "/api/woodblock-keep":
                try:
                    trashed = keep_woodblock(str(payload.get("code") or ""), str(payload.get("sci") or ""),
                                             str(payload.get("perched") or ""), str(payload.get("flight") or ""))
                except ValueError as e:
                    return self.send_json({"error": str(e)}, 400)
                except OSError as e:
                    return self.send_json({"error": "Couldn't move a picture to the Trash: %s" % e}, 500)
                return self.send_json({"ok": True, "trashed": trashed})

            if parsed.path == "/api/art-pick":
                # Which woodblock pack draws this bird ("" = the default
                # order: main set, then North American packs, then the rest).
                key = str(payload.get("key") or "")
                lib = str(payload.get("library") or "")
                if not re.fullmatch(r"[a-z]+(-[a-z]+)*", key):
                    return self.send_json({"error": "valid bird key required"}, 400)
                if lib and lib not in woodblock_group():
                    return self.send_json({"error": "Only a woodblock pack can be picked."}, 400)
                picks = art_picks()
                if lib:
                    picks[key] = lib
                else:
                    picks.pop(key, None)
                write_json_atomic(ART_PICKS_PATH, picks)
                return self.send_json({"ok": True, "pick": lib})

            if parsed.path == "/api/plate-flags":
                # A flag names one version of a bird's art: "<library>:<pose>",
                # since a species may have a woodblock and an Audubon plate,
                # each perched and in flight. Stored {code: {"lib:pose": true}}.
                code = (payload.get("code") or "").strip().lower()
                if not re.fullmatch(r"[a-z0-9]+", code or ""):
                    return self.send_json({"error": "valid species code required"}, 400)
                lib = (payload.get("library") or LEGACY_LIBRARY).strip()
                pose = payload.get("pose") or "perched"
                if lib not in list_libraries() or pose not in ("perched", "flight"):
                    return self.send_json({"error": "valid library and pose required"}, 400)
                key = "%s:%s" % (lib, pose)
                flags = plate_flags()
                entry = flags.setdefault(code, {})
                if payload.get("flagged"):
                    # A flag may carry the reason ("needs work: …").
                    note = " ".join(str(payload.get("note") or "").split())[:300]
                    entry[key] = note or True
                else:
                    entry.pop(key, None)
                if not entry:
                    flags.pop(code, None)
                write_json_atomic(PLATE_FLAGS_PATH, flags)
                return self.send_json({"ok": True, "count": sum(len(v) for v in flags.values()),
                                       "flags": sorted(flags.get(code, {})),
                                       "notes": {k: v for k, v in flags.get(code, {}).items() if isinstance(v, str)}})

            if parsed.path == "/api/bird-notes":
                code = (payload.get("code") or "").strip().lower()
                scope = payload.get("scope")
                text = (payload.get("text") or "").strip()
                kind = payload.get("kind") or ("Field" if scope == "field" else "Marks")
                if not re.fullmatch(r"[a-z0-9]+", code or ""):
                    return self.send_json({"error": "valid species code required"}, 400)

                # Plain per-topic text boxes on the Notes tab. Setting empty
                # text clears the topic.
                if scope == "topic":
                    topic = payload.get("topic")
                    if topic not in ("eye", "ear", "behavior", "nesting",
                                     "habitat", "taxonomy", "other"):
                        return self.send_json({"error": "unknown topic"}, 400)
                    notes = read_json(BIRD_NOTES_PATH, {})
                    entry = notes.setdefault(code, {})
                    topics = entry.setdefault("topics", {})
                    if text:
                        topics[topic] = text[:8000]
                    else:
                        topics.pop(topic, None)
                    write_json_atomic(BIRD_NOTES_PATH, notes)
                    return self.send_json({"ok": True})

                # A manual (non-eBird) sighting: one entry on the unified
                # sightings timeline. id is server-stamped ("m" + epoch ms).
                if scope == "sighting":
                    date = payload.get("date") or ""
                    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
                        date = datetime.date.today().isoformat()
                    if not text and not (payload.get("loc") or "").strip():
                        return self.send_json({"error": "a note or a location is required"}, 400)
                    import time as _t
                    notes = read_json(BIRD_NOTES_PATH, {})
                    entry = notes.setdefault(code, {})
                    sg = {"id": "m%d" % int(_t.time() * 1000), "date": date,
                          "loc": (payload.get("loc") or "").strip()[:300],
                          "text": text[:4000]}
                    entry.setdefault("sightings", []).insert(0, sg)
                    write_json_atomic(BIRD_NOTES_PATH, notes)
                    return self.send_json({"ok": True, "sighting": sg})

                # A note attached to an existing timeline entry — an eBird
                # checklist row (subId) or a manual sighting (mNNN).
                if scope == "attach":
                    ref = (payload.get("ref") or "").strip()
                    if not re.fullmatch(r"[Sm][0-9]+", ref) or not text:
                        return self.send_json({"error": "ref and text required"}, 400)
                    notes = read_json(BIRD_NOTES_PATH, {})
                    entry = notes.setdefault(code, {})
                    if ref.startswith("m"):
                        for sg in entry.get("sightings", []):
                            if sg["id"] == ref:
                                sg["text"] = (sg.get("text", "") + "\n" + text).strip()[:4000]
                                break
                        else:
                            return self.send_json({"error": "unknown sighting"}, 400)
                    else:
                        att = entry.setdefault("attach", {}).setdefault(ref, {"text": ""})
                        att["text"] = (att.get("text", "") + "\n" + text).strip()[:4000]
                    write_json_atomic(BIRD_NOTES_PATH, notes)
                    return self.send_json({"ok": True})

                if scope not in ("field", "id") or not text:
                    return self.send_json({"error": "scope (field/id) and text required"}, 400)
                if kind not in ("Field", "Marks", "Sound", "Behavior",
                                "Nesting", "Habitat", "Taxonomy", "Other"):
                    return self.send_json({"error": "unknown note kind"}, 400)
                date = payload.get("date") or ""
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
                    date = datetime.date.today().isoformat()
                notes = read_json(BIRD_NOTES_PATH, {})
                entry = notes.setdefault(code, {})
                entry.setdefault(scope, []).insert(
                    0, {"kind": kind, "date": date, "text": text[:4000]})
                write_json_atomic(BIRD_NOTES_PATH, notes)
                return self.send_json({"ok": True, "field": entry.get("field", []),
                                       "id": entry.get("id", [])})

            # A sighting saved in the app by someone who doesn't use eBird
            # (config.json "in_app"), or {remove: id} to take one back.
            if parsed.path == "/api/app-sightings":
                person = payload.get("person") or ""
                code = (payload.get("code") or "").strip().lower()
                if person not in in_app_people():
                    return self.send_json({"error": "that person doesn't record sightings in the app"}, 400)
                if not re.fullmatch(r"[a-z0-9]+", code):
                    return self.send_json({"error": "valid species code required"}, 400)
                data = app_sightings()
                rows = data.setdefault(person, {}).setdefault(code, [])
                if payload.get("remove"):
                    rows[:] = [r for r in rows if r.get("id") != payload["remove"]]
                else:
                    sci = (payload.get("sci") or "").strip()
                    if taxonomy_code_for(sci) != code:
                        return self.send_json({"error": "scientific name doesn't match the species"}, 400)
                    date = payload.get("date") or ""
                    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
                        date = datetime.date.today().isoformat()
                    import time as _t
                    rows.append({"id": "a%d" % int(_t.time() * 1000), "date": date,
                                 "loc": (payload.get("loc") or "").strip()[:300], "sci": sci})
                    rows.sort(key=lambda r: r["date"], reverse=True)
                if not rows:
                    del data[person][code]
                write_json_atomic(APP_SIGHTINGS_PATH, data)
                return self.send_json({"ok": True, "rows": data.get(person, {}).get(code, [])})

            if parsed.path == "/api/bird-photos":
                import base64 as _b64, time as _t
                code = (payload.get("code") or "").strip().lower()
                if not re.fullmatch(r"[a-z0-9]+", code or ""):
                    return self.send_json({"error": "valid species code required"}, 400)
                try:
                    raw = _b64.b64decode(payload.get("imageB64") or "", validate=True)
                except Exception:
                    return self.send_json({"error": "unreadable image data"}, 400)
                if len(raw) > 12 * 1024 * 1024:
                    return self.send_json({"error": "image over 12 MB"}, 400)
                ext = self._sniff_image(raw)
                if not ext:
                    return self.send_json({"error": "expected a PNG, JPEG or WebP"}, 400)
                ref = (payload.get("ref") or "").strip()
                if ref and not re.fullmatch(r"[Sm][0-9]+", ref):
                    return self.send_json({"error": "bad entry ref"}, 400)
                os.makedirs(PHOTOS_DIR, exist_ok=True)
                stamp = "%s-%d" % (ref, int(_t.time() * 1000)) if ref else "%d" % int(_t.time() * 1000)
                name = "%s-%s.%s" % (code, stamp, ext)
                with open(os.path.join(PHOTOS_DIR, name), "wb") as f:
                    f.write(raw)
                return self.send_json({"ok": True, "url": "/data/photos/" + name, "ref": ref})

            if parsed.path == "/api/note":
                code = (payload.get("code") or "").strip().lower()
                if not re.fullmatch(r"[a-z0-9]+", code or ""):
                    return self.send_json({"error": "valid species code required"}, 400)
                notes = read_json(NOTES_PATH, {})
                text = (payload.get("text") or "").strip()
                if text:
                    notes[code] = text
                else:
                    notes.pop(code, None)      # clearing the box deletes the note
                write_json_atomic(NOTES_PATH, notes)
                return self.send_json({"ok": True, "saved": bool(text)})

            if parsed.path == "/api/settings":
                cur = load_settings()
                if "dist_miles" in payload:
                    try:
                        cur["dist_miles"] = max(1, min(MAX_DIST_MI, int(payload["dist_miles"])))
                    except (TypeError, ValueError):
                        pass
                if payload.get("days") in (1, 3, 7, 30):
                    cur["days"] = payload["days"]
                if payload.get("heard_hours") in HEARD_HOURS:
                    cur["heard_hours"] = payload["heard_hours"]
                if isinstance(payload.get("whose"), list):
                    cur["whose"] = [p for p in PEOPLE if p in payload["whose"]]
                if payload.get("theme") in ("auto", "light", "dark"):
                    cur["theme"] = payload["theme"]
                if payload.get("labels") in ("off", "below", "nested"):
                    cur["labels"] = payload["labels"]
                if payload.get("flight_days") in (0, 1, 3, 7):
                    cur["flight_days"] = payload["flight_days"]
                if payload.get("aba_highlight") in (0, 2, 3, 4, 5):
                    cur["aba_highlight"] = payload["aba_highlight"]
                libs = list_libraries()
                if "centrepiece" in payload:
                    cur["centrepiece"] = bool(payload["centrepiece"]) and CENTRE_LIBRARY in libs and CENTRE_AROUND in libs
                    if cur["centrepiece"]:
                        cur["library"] = CENTRE_AROUND
                        if cur["fallback_library"] == CENTRE_AROUND:
                            cur["fallback_library"] = ""
                if payload.get("library") in libs:
                    cur["library"] = payload["library"]
                    if cur["library"] != CENTRE_AROUND:
                        cur["centrepiece"] = False
                    if cur["fallback_library"] == cur["library"]:
                        cur["fallback_library"] = ""
                if "fallback_library" in payload:
                    fb = payload["fallback_library"] or ""
                    if fb == "" or (fb in libs and fb != cur["library"]):
                        cur["fallback_library"] = fb
                if isinstance(payload.get("sources"), dict):
                    src = dict(cur["sources"])
                    for k in ("needs", "heard"):
                        if isinstance(payload["sources"].get(k), bool):
                            src[k] = payload["sources"][k]
                    if not (src["needs"] or src["heard"]):
                        return self.send_json({"error": "Keep at least one source on."}, 400)
                    cur["sources"] = src
                if isinstance(payload.get("stations_on"), list):
                    on = [str(x) for x in payload["stations_on"] if str(x) in cur["stations"]]
                    if cur["stations"] and not on:
                        return self.send_json({"error": "Keep at least one station ticked."}, 400)
                    cur["stations_on"] = on
                if "min_confidence" in payload:
                    try:
                        cur["min_confidence"] = max(0.0, min(0.95, round(float(payload["min_confidence"]) * 20) / 20))
                    except (TypeError, ValueError):
                        pass
                if isinstance(payload.get("photos_dir"), str):
                    d = payload["photos_dir"].strip()
                    full = photos_path(d)
                    if full and d != DEFAULT_PHOTOS_DIR and not os.path.isfile(os.path.join(full, "photos.json")):
                        return self.send_json({"error": "No photos.json in that folder."}, 400)
                    cur["photos_dir"] = photos_setting(full) if full else ""
                write_json_atomic(SETTINGS_PATH, cur)
                heard_apply(cur)
                return self.send_json({"ok": True, "settings": cur,
                                       "dist_km": effective_dist_km(cur)})

            if parsed.path == "/api/places":
                # eBird places: add (name, lat, lng), rename, remove, or
                # select the one the collage shows. Up to five.
                cur = load_settings()
                ids = [p["id"] for p in cur["places"]]
                if "add" in payload:
                    a = payload.get("add") or {}
                    name = " ".join(str(a.get("name") or "").split())[:40]
                    try:
                        lat, lng = float(a.get("lat")), float(a.get("lng"))
                    except (TypeError, ValueError):
                        return self.send_json({"error": "Latitude and longitude must be numbers, like 39.39 and -104.75."}, 400)
                    if not name:
                        return self.send_json({"error": "Give the place a name."}, 400)
                    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
                        return self.send_json({"error": "Latitude runs -90 to 90 and longitude -180 to 180."}, 400)
                    if len(ids) >= MAX_PLACES:
                        return self.send_json({"error": "Up to %d places can be saved." % MAX_PLACES}, 400)
                    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:24] or "place"
                    pid, n = base, 2
                    while pid in ids:
                        pid, n = "%s-%d" % (base, n), n + 1
                    cur["places"].append({"id": pid, "name": name, "lat": lat, "lng": lng})
                elif "rename" in payload:
                    pid = str(payload.get("rename") or "")
                    name = " ".join(str(payload.get("name") or "").split())[:40]
                    if pid not in ids:
                        return self.send_json({"error": "No such place."}, 404)
                    if not name:
                        return self.send_json({"error": "Give the place a name."}, 400)
                    for p in cur["places"]:
                        if p["id"] == pid:
                            p["name"] = name
                elif "remove" in payload:
                    pid = str(payload.get("remove") or "")
                    if pid not in ids:
                        return self.send_json({"error": "No such place."}, 404)
                    if len(ids) == 1:
                        return self.send_json({"error": "Keep at least one place."}, 400)
                    cur["places"] = [p for p in cur["places"] if p["id"] != pid]
                    if cur["place"] == pid:
                        cur["place"] = cur["places"][0]["id"]
                elif "select" in payload:
                    pid = str(payload.get("select") or "")
                    if pid not in ids:
                        return self.send_json({"error": "No such place."}, 404)
                    cur["place"] = pid
                else:
                    return self.send_json({"error": "add, rename, remove or select required"}, 400)
                write_json_atomic(SETTINGS_PATH, cur)
                cur = load_settings()
                return self.send_json({"ok": True, "places": cur["places"], "place": cur["place"]})

            if parsed.path == "/api/stations":
                # Add a BirdWeather station (checked with BirdWeather first;
                # up to five) or remove one, deleting its detections.
                cur = load_settings()
                if "add" in payload:
                    sid = str(payload.get("add") or "").strip()
                    if not heard.STATION_ID_RE.fullmatch(sid):
                        return self.send_json({"error": "A station ID is the number at the end of its BirdWeather page address."}, 400)
                    if sid in cur["stations"]:
                        return self.send_json({"error": "That station is already saved."}, 400)
                    if len(cur["stations"]) >= heard.MAX_STATIONS:
                        return self.send_json({"error": "Up to %d stations can be saved." % heard.MAX_STATIONS}, 400)
                    try:
                        station = heard.lookup_station(sid)
                    except Exception:
                        return self.send_json({"error": "Couldn't reach BirdWeather to check that station. Try again."}, 502)
                    if not station:
                        return self.send_json({"error": "BirdWeather has no station %s." % sid}, 404)
                    conn = heard.db_connect()
                    try:
                        heard.remember_station(conn, sid, station)
                    finally:
                        conn.close()
                    cur["stations"].append(sid)
                    if not cur["stations_on"]:
                        cur["stations_on"] = [sid]
                    write_json_atomic(SETTINGS_PATH, cur)
                    heard_apply(cur)
                    return self.send_json({"ok": True, "station": {"id": sid, "name": station.get("name") or ""},
                                           "stations": heard.status()["stations"]})
                if "rename" in payload:
                    # The household's own name for a station; blank goes
                    # back to BirdWeather's.
                    sid = str(payload.get("rename") or "")
                    if sid not in cur["stations"]:
                        return self.send_json({"error": "No such saved station."}, 404)
                    name = " ".join(str(payload.get("name") or "").split())[:40]
                    cur["station_names"] = dict(cur["station_names"], **{sid: name})
                    write_json_atomic(SETTINGS_PATH, cur)
                    heard_apply(cur)
                    return self.send_json({"ok": True, "stations": heard.status()["stations"]})
                if "remove" in payload:
                    sid = str(payload.get("remove") or "")
                    if sid not in cur["stations"]:
                        return self.send_json({"error": "No such saved station."}, 404)
                    if cur["stations"] == [sid] and sid == heard.DEFAULT_STATION:
                        return self.send_json({"error": "%s comes back whenever no station is left, so it stays until another station is added." % (
                            cur["station_names"].get(sid) or "This station")}, 400)
                    cur["stations"] = [x for x in cur["stations"] if x != sid]
                    cur["stations_on"] = [x for x in cur["stations_on"] if x != sid] or cur["stations"][:1]
                    cur["station_names"].pop(sid, None)
                    write_json_atomic(SETTINGS_PATH, cur)
                    cur = load_settings()     # the default station comes back if none is left
                    heard_apply(cur)
                    heard.remove_station(sid)
                    return self.send_json({"ok": True, "stations": heard.status()["stations"]})
                return self.send_json({"error": "add, rename or remove required"}, 400)

            person = payload.get("person")
            action = payload.get("action")
            if person not in PEOPLE:
                return self.send_json({"error": "person must be one of %s" % (PEOPLE,)}, 400)
            path = life_path(person)

            if action == "upload":
                entries = parse_lifelist_csv(payload.get("csv") or "")
                if not entries:
                    return self.send_json({"error": "No species found in that file. "
                                           "Expected an eBird life-list CSV export — either "
                                           "separate Common Name / Scientific Name columns, or a "
                                           "Species column like 'Mallard - Anas platyrhynchos'."}, 400)
                write_json_atomic(path, entries)
                return self.send_json({"ok": True, "count": len(entries)})

            if action == "sightings":
                text = payload.get("csv") or ""
                if payload.get("zipB64"):
                    # eBird does not hand you the file: you request it, and some
                    # time later an email arrives with a ZIP. Rather than make
                    # you unpack it — which on an iPad is a small ordeal — take
                    # the archive as it came and read the CSV out of it here.
                    import base64 as _b64, io as _io, zipfile as _zip
                    try:
                        blob = _b64.b64decode(payload["zipB64"], validate=True)
                    except Exception:
                        return self.send_json({"error": "That upload was not readable."}, 400)
                    if len(blob) > 60 * 1024 * 1024:
                        return self.send_json({"error": "That archive is over 60 MB."}, 400)
                    try:
                        zf = _zip.ZipFile(_io.BytesIO(blob))
                        names = [n for n in zf.namelist()
                                 if n.lower().endswith(".csv") and not n.startswith("__MACOSX/")]
                        if not names:
                            return self.send_json({"error": "No CSV inside that zip. eBird's "
                                                   "export archive should contain MyEBirdData.csv."}, 400)
                        text = zf.read(names[0]).decode("utf-8", "replace")
                    except _zip.BadZipFile:
                        return self.send_json({"error": "That file isn't a readable zip."}, 400)
                by_sci = parse_sightings_csv(text)
                if not by_sci:
                    return self.send_json({"error": "No observations found in that file. "
                                           "Expected eBird's 'Download my data' export "
                                           "(ebird.org/ebird/downloadMyData) — one row per "
                                           "observation, with Scientific Name and Date columns. "
                                           "A life-list export won't work here; it has no dates."}, 400)
                # eBird's export is the whole history, so it can be large; keep
                # the reply small and let the page say what landed.
                write_json_atomic(sightings_path(person), by_sci)
                total = sum(len(v) for v in by_sci.values())
                return self.send_json({"ok": True, "species": len(by_sci), "observations": total})

            sci = (payload.get("sci") or "").strip()
            common = (payload.get("common") or "").strip()
            if action not in ("add", "remove") or not sci:
                return self.send_json({"error": "need action (upload/add/remove) and sci"}, 400)
            items = read_json(path, [])
            items = [e for e in items if (e.get("sci") or "").lower() != sci.lower()]
            if action == "add":
                items.append({"sci": sci, "common": common})
            items.sort(key=lambda e: (e.get("common") or e.get("sci") or "").lower())
            write_json_atomic(path, items)
            return self.send_json({"ok": True, "count": len(items)})
        except Exception as e:
            return self.send_json({"error": str(e)}, 500)


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def main():
    # PORT in the environment overrides config.json — handy for running a second
    # copy beside the kiosk's while trying something out.
    port = int(os.environ.get("PORT") or CONFIG.get("port", 8080))
    host = socket.gethostname()
    if host and not host.endswith(".local"):
        host_local = host.split(".")[0] + ".local"
    else:
        host_local = host
    bind_host = CONFIG.get("host", "127.0.0.1")
    heard.db_init(SEED_STATIONS[0] if SEED_STATIONS else None)
    st = load_settings()
    heard_apply(st)
    heard.start()
    sources = st["sources"]
    httpd = ThreadingHTTPServer((bind_host, port), Handler)
    print("\n  Needs Nearby is running.")
    print("  Sources: eBird needs %s, Heard %s." % (
        "on" if sources["needs"] else "off", "on" if sources["heard"] else "off"))
    if sources["heard"]:
        print("  Heard: BirdWeather station%s %s, checked every %d s." % (
            "s" if len(st["stations"]) != 1 else "", ", ".join(st["stations"]) or "(none yet: add one on the ⚙ page)",
            heard.CFG["poll_seconds"]))
    here = cur_place(st)
    print("  eBird place: %s (%.4f, %.4f) — places are set on the ⚙ page." % (
        here["name"], here["lat"], here["lng"]))
    if bind_host in ("127.0.0.1", "localhost", "::1"):
        print("  Listening on this Mac only (%s:%d)." % (bind_host, port))
        print("  Open it through Tailscale: the landing page, or port 8446 on")
        print("  your Mac's Tailscale address.")
    else:
        print("  On the display device (same Wi-Fi), open one of:")
        print(f"      http://{host_local}:{port}")
        print(f"      http://{lan_ip()}:{port}")
    if sources["needs"] and not CONFIG.get("ebird_api_key"):
        print("\n  ! No eBird API key yet — set ebird_api_key in config.json.")
        print("    Get a free key at https://ebird.org/api/keygen")
    print("\n  Ctrl-C to stop.\n")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n  Stopped.")


if __name__ == "__main__":
    main()
