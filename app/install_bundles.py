#!/usr/bin/env python3
"""
Installs the AvianVisitors illustration bundles (avianvisitors.com/bundles) as
image libraries: one folder per bundle under images/bundle-<name>/, each with a
library.json, so it can be picked under ⚙ → Illustrations like any other.

    python3 install_bundles.py            # install / finish installing everything
    python3 install_bundles.py --list     # show the bundles and what's here, fetch nothing
    python3 install_bundles.py england    # only bundles whose id or name contains "england"

Which bundles: the official Evolutionary Impressionist pack and every community
pack in the live catalog, except the Holiday overprints (seasonal variants of
the same birds). The official Japanese Woodblock pack is already the woodblock
library; the official Birds of America pack fills in images/birds-of-america/
through fetch_boa_art.py --all, which keeps the hand-picked plates there (run
at the end; it needs Pillow to judge plates, so use a Python that has it).

Standard library only. Every file is checked against the manifest's byte count
and SHA-256 before it is kept, and files already here and recorded in the
library's _bundle.json are skipped, so an interrupted run picks up where it
stopped. The running app never talks to avianvisitors.com; it only reads the
files this writes. Images stay out of git (see .gitignore).

Names: bundles name birds by the scientific name they were drawn under. Where
that isn't the current eBird name (a genus move such as Accipiter cooperii ->
Astur cooperii), the file is saved under the current name, matched by the
bird's common name, so the app finds it.
"""
import concurrent.futures
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import unicodedata
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
IMAGES_DIR = os.path.join(ROOT, "images")
TAXONOMY_PATH = os.path.join(ROOT, "data", "taxonomy.json")
COMMUNITY_URL = "https://avianvisitors.com/api/bundles/catalog/community-v1.json"
OBJECT_BASE = "https://avianvisitors.com/api/bundles/objects/"
UA = "LocaleBirdNeeds/1.0 install_bundles.py (github.com/breakerfallen/LocaleBirdNeeds)"
WORKERS = 6

# The official packs live in the AvianVisitors repository's bundled catalog
# (avian/bundles/catalog-v1.json), not in the live feed. Only the one this
# installs is copied here.
OFFICIAL = [{
    "id": "official-western-us-impressionist",
    "name": "Evolutionary Impressionist",
    "creator": "Avian Visitors",
    "license": "CC-BY-NC-SA-4.0",
    "version": "1.0.0",
    "description": "333 birds of western North America in an energetic impressionist style.",
    "coverage": {"label": "Western North America"},
    "repository_url": "https://github.com/Twarner491/AvianVisitors",
    "manifest": {
        "bytes": 131310,
        "sha256": "e069f2ee62cef44d923e136d8eb2011b36ef45d1da46a4cc441ef1916fc3a402",
        "url": "https://avianvisitors.com/api/bundles/manifests/"
               "e069f2ee62cef44d923e136d8eb2011b36ef45d1da46a4cc441ef1916fc3a402.json",
    },
}]

LICENSES = {
    "CC-BY-NC-SA-4.0": ("CC BY-NC-SA 4.0", "https://creativecommons.org/licenses/by-nc-sa/4.0/"),
    "CC-BY-SA-4.0": ("CC BY-SA 4.0", "https://creativecommons.org/licenses/by-sa/4.0/"),
    "CC-BY-4.0": ("CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/"),
    "CC0-1.0": ("CC0 1.0", "https://creativecommons.org/publicdomain/zero/1.0/"),
}


def fetch(url, expect_sha=None, expect_bytes=None):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read()
    if expect_bytes is not None and len(data) != expect_bytes:
        raise ValueError("%s: %d bytes, expected %d" % (url, len(data), expect_bytes))
    if expect_sha and hashlib.sha256(data).hexdigest() != expect_sha:
        raise ValueError("%s: SHA-256 mismatch" % url)
    return data


def slug(sci):
    """Same rule as server.py's _img_slug: lowercase binomial, hyphenated."""
    return re.sub(r"[^a-z ]", "", " ".join((sci or "").lower().split()[:2])).strip().replace(" ", "-")


def library_id(pack):
    """images/bundle-<name>: readable, stable, and never one of NN's own."""
    if pack["id"] == "official-western-us-impressionist":
        return "bundle-impressionist"
    plain = unicodedata.normalize("NFKD", pack["name"]).encode("ascii", "ignore").decode()
    name = re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")
    name = re.sub(r"^(japanese-woodblock-|florida-specific-japanese-woodblock-)", "", name)
    if len(name) > 30:
        name = name[:30].rsplit("-", 1)[0]
    return "bundle-" + name


def taxonomy_maps():
    try:
        tax = json.load(open(TAXONOMY_PATH))
    except (OSError, ValueError):
        print("No data/taxonomy.json (the app writes it on first run); keeping bundle names as they are.")
        return set(), {}
    species = [t for t in tax if t.get("category") == "species"]
    return ({slug(t["sciName"]) for t in species},
            {t["comName"].lower(): slug(t["sciName"]) for t in species})


def installed_slug(entry, current, by_common):
    """The slug the app looks this bird up by."""
    s = slug(entry.get("scientific_name"))
    if not current or s in current:
        return s
    return by_common.get((entry.get("common_name") or "").lower(), s)


def pose_files(entry):
    """(pose suffix, object) pairs: perched and flight when the bundle has
    them, else its first picture as the perched one."""
    poses = entry.get("poses") or []
    by_id = {p.get("id"): p for p in poses}
    out = []
    if "perched" in by_id:
        out.append(("_perched", by_id["perched"]))
        if "flight" in by_id:
            out.append(("_flight", by_id["flight"]))
    elif poses:
        out.append(("_perched", poses[0]))
    return out


def library_json(pack):
    lic, lic_url = LICENSES.get(pack.get("license", ""), (pack.get("license", ""), ""))
    region = (pack.get("coverage") or {}).get("label") or ""
    # Catalog names can run long (and come cut off at 90 characters): keep
    # the first sentence, e.g. "Japanese Woodblock - Iberian Peninsula (partial)".
    return {
        "name": pack["name"].split(". ")[0].strip(),
        "author": pack.get("creator") or "",
        "license": lic,
        "licenseUrl": lic_url,
        "source": "AvianVisitors bundle %s v%s (avianvisitors.com/bundles)%s" % (
            pack["id"], pack.get("version", ""),
            "; " + pack["repository_url"] if pack.get("repository_url") else ""),
        "note": " ".join(x for x in [pack.get("description") or "", ("Region: " + region + ".") if region else ""] if x),
    }


def install(pack, current, by_common, listing=False):
    lib = library_id(pack)
    folder = os.path.join(IMAGES_DIR, lib)
    record_path = os.path.join(folder, "_bundle.json")
    record = {}
    if os.path.exists(record_path):
        try:
            record = json.load(open(record_path)).get("files", {})
        except (OSError, ValueError):
            record = {}
    m = pack["manifest"]
    manifest = json.loads(fetch(m["url"], m.get("sha256"), m.get("bytes")))
    # A bundle can list one bird twice, under its old and new scientific
    # names; both land on the same file, and the first listing wins.
    wanted = {}
    for entry in manifest.get("species", []):
        base = installed_slug(entry, current, by_common)
        for suffix, obj in pose_files(entry):
            wanted.setdefault(base + suffix + ".png", (obj, entry))
    # Pictures turned down in the app's Pick woodblocks stay out.
    rejected = set()
    try:
        rejected = set(json.load(open(os.path.join(folder, "_rejected.json"))))
    except (OSError, ValueError, TypeError):
        pass
    wanted = {n: v for n, v in wanted.items() if n not in rejected}
    jobs = [(name, obj, entry) for name, (obj, entry) in wanted.items()
            if not (record.get(name, {}).get("sha256") == obj["sha256"]
                    and os.path.exists(os.path.join(folder, name)))]
    total = len(wanted)
    print("%-28s %-48s %4d birds  %4d/%d files here" % (
        lib, pack["name"][:48], len(manifest.get("species", [])), total - len(jobs), total))
    if listing:
        return 0
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "library.json"), "w") as f:
        json.dump(library_json(pack), f, indent=1)
    if not jobs:
        return 0
    lock = threading.Lock()
    done = [0]
    failed = []

    def one(job):
        name, obj, entry = job
        data = fetch(OBJECT_BASE + obj["sha256"] + ".png", obj["sha256"], obj.get("bytes"))
        tmp = os.path.join(folder, "." + name + ".part")
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, os.path.join(folder, name))
        with lock:
            record[name] = {"sha256": obj["sha256"], "scientific_name": entry.get("scientific_name"),
                            "common_name": entry.get("common_name"), "file": obj.get("file")}
            done[0] += 1
            if done[0] % 50 == 0 or done[0] == len(jobs):
                print("    %d/%d" % (done[0], len(jobs)), flush=True)
                write_record(record_path, pack, record)

    with concurrent.futures.ThreadPoolExecutor(WORKERS) as ex:
        for job, fut in [(j, ex.submit(one, j)) for j in jobs]:
            try:
                fut.result()
            except (OSError, ValueError, urllib.error.URLError) as e:
                failed.append("%s: %s" % (job[0], e))
    write_record(record_path, pack, record)
    for f in failed[:10]:
        print("    failed", f)
    if failed:
        print("    %d failed; run again to retry them." % len(failed))
    return len(failed)


def write_record(path, pack, files):
    tmp = path + ".part"
    with open(tmp, "w") as f:
        json.dump({"bundle": pack["id"], "version": pack.get("version"), "files": files}, f, indent=1, sort_keys=True)
    os.replace(tmp, path)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    listing = "--list" in sys.argv
    community = json.loads(fetch(COMMUNITY_URL))
    packs = OFFICIAL + [p for p in community.get("packs", [])
                        if not p["id"].startswith("holiday") and p.get("availability") == "installable"]
    if community.get("object_base_url") and community["object_base_url"] != OBJECT_BASE:
        print("The catalog's object store moved to %s; update OBJECT_BASE." % community["object_base_url"])
        return 1
    if args:
        packs = [p for p in packs if any(a.lower() in (p["id"] + " " + p["name"]).lower() for a in args)]
    current, by_common = taxonomy_maps()
    failures = 0
    for pack in packs:
        try:
            failures += install(pack, current, by_common, listing)
        except (OSError, ValueError, urllib.error.URLError) as e:
            print("%s: %s" % (pack["id"], e))
            failures += 1
    if not args and not listing:
        print("\nBirds of America: filling in around the hand-picked plates (fetch_boa_art.py --all)")
        failures += subprocess.call([sys.executable, os.path.join(ROOT, "fetch_boa_art.py"), "--all"])
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
