#!/usr/bin/env python3
"""
Builds data/descriptions.json — a short prose description for every species in
the atlas registry, shown on the atlas species page's About tab. Run whenever
the atlas has picked up new species:

    python3 build_descriptions.py

Descriptions come from Wikipedia's REST summary API (the lead extract for the
article on the species' scientific name), which is CC BY-SA and safe to store
and display with attribution — the app links each one back to its article.
All About Birds is deliberately NOT scraped: that text is © Cornell Lab and
not licensed for reuse; the species page keeps a link pill to it instead.

Already-fetched species are kept (delete a key from the JSON to re-fetch it).
Keyed by lowercase scientific binomial.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, "data")
ATLAS_PATH = os.path.join(DATA_DIR, "atlas.json")
OUT_PATH = os.path.join(DATA_DIR, "descriptions.json")
UA = "NeedsNearby/1.0 (personal birding display; local use)"


def binomial(sci):
    return " ".join((sci or "").split()[:2])


def fetch_summary(title):
    url = ("https://en.wikipedia.org/api/rest_v1/page/summary/"
           + urllib.parse.quote(title.replace(" ", "_")))
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                j = json.load(r)
            break
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 2:   # throttled — back off and retry
                time.sleep(3 * (attempt + 1))
                continue
            raise
    if j.get("type") == "disambiguation":
        return None
    extract = (j.get("extract") or "").strip()
    if not extract:
        return None
    page_url = (j.get("content_urls", {}).get("desktop", {}) or {}).get("page", "")
    return {"text": extract, "source": "Wikipedia", "url": page_url}


def main():
    atlas = {}
    try:
        with open(ATLAS_PATH) as f:
            atlas = json.load(f)
    except (OSError, ValueError):
        print("No readable data/atlas.json — run the app first so the registry exists.")
        sys.exit(1)
    out = {}
    try:
        with open(OUT_PATH) as f:
            out = json.load(f)
    except (OSError, ValueError):
        pass

    species = {(e.get("sciName") or "", e.get("comName") or "")
               for e in atlas.values() if e.get("sciName")}
    # The notebook also holds every bird from the uploaded eBird exports
    # (sightings_*.json), not just what the poller has seen near home.
    for name in os.listdir(DATA_DIR):
        if not (name.startswith("sightings_") and name.endswith(".json")):
            continue
        try:
            with open(os.path.join(DATA_DIR, name)) as f:
                for sci, rows in json.load(f).items():
                    if rows:
                        species.add((binomial(sci).capitalize(),
                                     rows[0].get("common") or ""))
        except (OSError, ValueError):
            pass
    # The atlas also has a page for every species on the AviList checklist.
    try:
        with open(os.path.join(DATA_DIR, "atlas_species.json")) as f:
            for e in json.load(f).get("species", []):
                if e.get("sciName"):
                    species.add((e["sciName"], e.get("aviName") or ""))
    except (OSError, ValueError):
        pass
    species = sorted(species)
    todo = [(s, c) for s, c in species if binomial(s).lower() not in out]
    print("%d species in the atlas, %d already fetched, %d to go."
          % (len(species), len(species) - len(todo), len(todo)))

    from concurrent.futures import ThreadPoolExecutor, as_completed
    todo = [(s, c) for s, c in todo if not re.search(r"\bx\b|/", s)]

    def work(item):
        sci, com = item
        entry = None
        for title in (binomial(sci), com):
            if not title:
                continue
            try:
                entry = fetch_summary(title)
            except Exception:
                entry = None
            if entry:
                break
            time.sleep(0.2)
        time.sleep(0.4)
        return sci, com, entry

    fetched = failed = 0
    with ThreadPoolExecutor(max_workers=4) as ex:
        for fut in as_completed([ex.submit(work, t) for t in todo]):
            sci, com, entry = fut.result()
            if entry:
                out[binomial(sci).lower()] = entry
                fetched += 1
            else:
                failed += 1
            if (fetched + failed) % 100 == 0:
                print("  ... %d/%d (%d fetched)" % (fetched + failed, len(todo), fetched), flush=True)
                with open(OUT_PATH, "w") as f:
                    json.dump(out, f, ensure_ascii=False, indent=1)

    with open(OUT_PATH, "w") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("Done: %d fetched, %d missing, %d total in %s"
          % (fetched, failed, len(out), os.path.relpath(OUT_PATH, BASE)))


if __name__ == "__main__":
    main()
