#!/usr/bin/env python3
"""
Builds data/loc_regions.json — where in the world each eBird location from the
uploaded sightings exports actually is. The export names a location ("Red
Pond") without saying it's in the British Virgin Islands; eBird's hotspot-info
API fills that in, plus coordinates for the atlas's Where map. Run after a new
sightings export is uploaded:

    python3 build_loc_regions.py

Personal (non-hotspot) locations aren't in the API; for those the location
string itself often embeds a "US-XX" region token and coordinates, which are
parsed out instead. Already-resolved locations are kept (delete a key to
re-fetch). Keyed by locId.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, "data")
OUT_PATH = os.path.join(DATA_DIR, "loc_regions.json")


def region_label(info):
    country = info.get("countryName") or ""
    state = info.get("subnational1Name") or ""
    if not state or state == country:
        return country
    if info.get("countryCode") == "US":
        return state          # "Colorado" — the country goes without saying
    return "%s, %s" % (state, country)


def fallback_from_string(loc):
    """A personal location's own string often carries what the API can't:
    'Boy Scout Rd, Lacombe US-LA 30.28404, -89.91687'."""
    out = {}
    m = re.search(r"\b([A-Z]{2})-([A-Z]{2,3})\b", loc or "")
    if m:
        out["region"] = ("%s, US" % m.group(2)) if m.group(1) == "US" \
            else "%s-%s" % (m.group(1), m.group(2))
    m = re.search(r"(-?\d{1,2}\.\d+),\s*(-?\d{1,3}\.\d+)", loc or "")
    if m:
        out["lat"], out["lng"] = float(m.group(1)), float(m.group(2))
    return out


def main():
    try:
        key = json.load(open(os.path.join(BASE, "config.json")))["ebird_api_key"]
    except (OSError, KeyError, ValueError):
        print("No eBird API key in config.json.")
        sys.exit(1)
    out = {}
    try:
        out = json.load(open(OUT_PATH))
    except (OSError, ValueError):
        pass

    locs = {}   # locId -> a location string, for the fallback parse
    for name in os.listdir(DATA_DIR):
        if not (name.startswith("sightings_") and name.endswith(".json")):
            continue
        for rows in json.load(open(os.path.join(DATA_DIR, name))).values():
            for r in rows:
                if r.get("locId"):
                    locs.setdefault(r["locId"], r.get("loc") or "")

    todo = [(i, s) for i, s in sorted(locs.items()) if i not in out]
    print("%d locations, %d already resolved, %d to go."
          % (len(locs), len(locs) - len(todo), len(todo)))
    fetched = 0
    for loc_id, loc_str in todo:
        entry = None
        req = urllib.request.Request(
            "https://api.ebird.org/v2/ref/hotspot/info/" + loc_id,
            headers={"X-eBirdApiToken": key})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                info = json.load(r)
            entry = {"region": region_label(info),
                     "lat": info.get("latitude"), "lng": info.get("longitude")}
        except Exception:
            entry = fallback_from_string(loc_str)
        if entry:
            out[loc_id] = entry
            fetched += 1
        time.sleep(0.15)
        if fetched % 40 == 0:
            with open(OUT_PATH, "w") as f:
                json.dump(out, f, ensure_ascii=False, indent=1)

    with open(OUT_PATH, "w") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("Done: %d locations resolved in %s"
          % (len(out), os.path.relpath(OUT_PATH, BASE)))


if __name__ == "__main__":
    main()
