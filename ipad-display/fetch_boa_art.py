#!/usr/bin/env python3
"""
Builds the Birds of America illustration library — images/birds-of-america/ —
from the official AvianVisitors bundle of John James Audubon's plates (439
North American species, cut out from the University of Pittsburgh's Darlington
Collection scans). Pick it as the board's illustrations, or as the library that
fills the gaps in the woodblock set, under ⚙ → Illustrations.

    python3 fetch_boa_art.py              # every species recorded here (data/atlas.json)
    python3 fetch_boa_art.py --all        # the whole bundle (439 species, ~400 MB)
    python3 fetch_boa_art.py --list       # show coverage of the recorded species, fetch nothing
    python3 fetch_boa_art.py "Pica hudsonia" "Xema sabini"   # just these
    python3 fetch_boa_art.py --recheck    # re-judge files already here with the current rules

Standard library only; nothing else talks to the network — the running app
only reads the files this writes. Every download is checked against the
manifest's byte count and SHA-256 before it is kept. Files already present are
never re-downloaded or overwritten, so re-running after the atlas picks up new
species only fetches the additions.

Which plate? Audubon often drew several birds on one plate, and the bundle
offers up to a handful of cutouts per species: usually the whole group first,
then single birds. On a board that draws every bird to scale a group reads as
one giant bird, so this prefers the cutout showing ONE bird, judged by counting
the separate opaque regions in the image (needs Pillow — `pip install Pillow`;
without it the highest-numbered cutout is taken, which is usually a single
bird). A species whose only cutouts are group plates is skipped and stays on
its silhouette (or the other library). Where a species offers both, a cutout
without painted ground or water is preferred over a whole scene, but a scene
is still taken when it is all there is — _sources.json marks those "scenery?"
so you can look them over. To override, edit
images/birds-of-america/choices.json — a map of scientific-name slug to
"variant-N", or null to skip — and re-run; _sources.json records what was
chosen and why.

Rights: the artwork is "No Copyright — United States"
(http://rightsstatements.org/vocab/NoC-US/1.0/) — the source library has not
determined its status elsewhere. Keep the attribution in library.json.
"""
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(ROOT, "data")
LIB_ID = "birds-of-america"
LIB_DIR = os.path.join(ROOT, "images", LIB_ID)
CATALOG_URL = ("https://raw.githubusercontent.com/Twarner491/AvianVisitors/"
               "avian-visitors/avian/bundles/catalog-v1.json")
PACK_ID = "official-birds-of-america"
UA = "LocaleBirdNeeds/1.0 fetch_boa_art.py (github.com/breakerfallen/LocaleBirdNeeds)"
MAX_GROUP_BIRDS = 2  # a cutout with more separate birds than this is a group plate

LIBRARY_JSON = {
    "name": "Birds of America",
    "author": "John James Audubon",
    "license": "No Copyright — United States",
    "licenseUrl": "http://rightsstatements.org/vocab/NoC-US/1.0/",
    "source": "Birds of America (1827–38), engraved by Robert Havell and William Home "
              "Lizars; cutouts from the University of Pittsburgh Darlington Collection scans, "
              "via the AvianVisitors bundle (avianvisitors.com/bundles/birds-of-america)",
    "note": "Plates keep their original flowers, branches and water. Rights statement "
            "NoC-US applies in the United States; the source library has not determined "
            "copyright status elsewhere. _sources.json records which cutout each file is.",
}


def slug(sci):
    """Same rule as server.py's _img_slug: lowercase binomial, hyphenated."""
    return re.sub(r"[^a-z ]", "", (sci or "").lower()).strip().replace(" ", "-")


def fetch(url, expect_sha=None, expect_bytes=None):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=180) as r:
        data = r.read()
    if expect_bytes is not None and len(data) != expect_bytes:
        raise ValueError("%s: got %d bytes, expected %d" % (url, len(data), expect_bytes))
    if expect_sha and hashlib.sha256(data).hexdigest() != expect_sha:
        raise ValueError("%s: SHA-256 mismatch" % url)
    return data


def load_manifest():
    catalog = json.loads(fetch(CATALOG_URL))
    pack = next((p for p in catalog.get("packs", []) if p.get("id") == PACK_ID), None)
    if not pack:
        sys.exit("The catalog no longer lists %r." % PACK_ID)
    m = pack["manifest"]
    manifest = json.loads(fetch(m["url"], m["sha256"], m["bytes"]))
    return manifest, catalog.get("object_base_url", "https://avianvisitors.com/api/bundles/objects/")


# ---- choosing a cutout ------------------------------------------------------

def have_pillow():
    try:
        import PIL  # noqa: F401
        return True
    except ImportError:
        return False


def count_birds(png_bytes):
    """How many separate large opaque regions the image has, and the fraction of
    the canvas the largest covers. None if Pillow isn't installed."""
    if not have_pillow():
        return None
    import io
    from PIL import Image
    try:
        im = Image.open(io.BytesIO(png_bytes))
    except Exception:
        return (1, 1.0, False)
    if im.mode != "RGBA":
        return (1, 1.0, True)
    w, h = im.size
    scale = 160 / max(w, h)
    a = im.getchannel("A").resize((max(1, int(w * scale)), max(1, int(h * scale))))
    sw, sh = a.size
    px = a.load()
    seen = bytearray(sw * sh)
    sizes = []
    bbox_fill = 0.0
    for y0 in range(sh):
        for x0 in range(sw):
            if seen[y0 * sw + x0] or px[x0, y0] < 128:
                continue
            stack = [(x0, y0)]
            seen[y0 * sw + x0] = 1
            n = 0
            x_min = x_max = x0
            y_min = y_max = y0
            while stack:
                x, y = stack.pop()
                n += 1
                x_min, x_max = min(x_min, x), max(x_max, x)
                y_min, y_max = min(y_min, y), max(y_max, y)
                for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                    if 0 <= nx < sw and 0 <= ny < sh and not seen[ny * sw + nx] and px[nx, ny] >= 128:
                        seen[ny * sw + nx] = 1
                        stack.append((nx, ny))
            if not sizes or n > max(sizes):
                bbox_fill = n / float((x_max - x_min + 1) * (y_max - y_min + 1))
            sizes.append(n)
    if not sizes:
        return (0, 0.0, False)
    big = max(sizes)
    # a region a tenth the size of the biggest is a leaf or a foot, not a bird
    birds = sum(1 for s in sizes if s >= big * 0.12)
    # A bird fills roughly half of its own bounding box; a painted scene — a
    # rectangle of ground, water or sky — fills nearly all of it. Only a hint:
    # a plump owl can score high too, so this never skips a plate on its own.
    scenery = bbox_fill > 0.7
    return (birds, big / float(sw * sh), scenery)


def choose(poses, base_url, forced=None):
    """Return (pose, reason) for the cutout to keep, or (None, reason)."""
    if forced is not None:
        if forced is False:
            return None, "skipped in choices.json"
        p = next((p for p in poses if p["id"] == forced), None)
        return (p, "chosen in choices.json") if p else (None, "choices.json names %r, not in bundle" % forced)
    if len(poses) == 1 and not have_pillow():
        return poses[0], "only cutout"
    best = None
    for p in poses:
        try:
            data = fetch(base_url + p["sha256"] + ".png", p["sha256"], p["bytes"])
        except (urllib.error.URLError, ValueError) as e:
            print("    !", p["id"], e)
            continue
        stats = count_birds(data)
        if stats is None:  # no Pillow: take the last (usually a single bird)
            best = (p, data, "highest-numbered cutout (no Pillow to count birds)")
            continue
        birds, fill, scenery = stats
        key = (1 if scenery else 0, birds if birds else 99, -fill)
        desc = "%d bird%s, fills %.0f%%%s" % (birds, "" if birds == 1 else "s", fill * 100,
                                              ", scenery?" if scenery else "")
        if best is None or key < best[3]:
            best = (p, data, desc, key)
    if best is None:
        return None, "no cutout could be fetched"
    p, data, reason = best[0], best[1], best[2]
    if len(best) > 3 and best[3][1] > MAX_GROUP_BIRDS:
        return None, "only group plates (%s)" % reason
    p["_data"] = data
    return p, reason


# ---- main --------------------------------------------------------------------

def wanted_species(argv, manifest):
    names = [a for a in argv if not a.startswith("-")]
    if names:
        return names
    if "--all" in argv:
        return [s["scientific_name"] for s in manifest["species"]]
    atlas = json.load(open(os.path.join(DATA_DIR, "atlas.json"))) if os.path.exists(
        os.path.join(DATA_DIR, "atlas.json")) else {}
    return sorted({" ".join(e.get("sciName", "").split()[:2]) for e in atlas.values()} - {""})


def main():
    argv = sys.argv[1:]
    recheck = "--recheck" in argv
    manifest, base_url = load_manifest()
    by_sci = {s["scientific_name"].lower(): s for s in manifest["species"]}
    wanted = wanted_species(argv, manifest)
    covered = [w for w in wanted if w.lower() in by_sci]
    print("Birds of America bundle: %d species; %d of the %d wanted are in it."
          % (len(by_sci), len(covered), len(wanted)))
    if "--list" in argv:
        for w in sorted(wanted):
            print(("  BOA  " if w.lower() in by_sci else "  ---  ") + w)
        return 0

    os.makedirs(LIB_DIR, exist_ok=True)
    lib_json = os.path.join(LIB_DIR, "library.json")
    if not os.path.exists(lib_json):
        with open(lib_json, "w") as fh:
            json.dump(LIBRARY_JSON, fh, indent=1, ensure_ascii=False)
    choices_path = os.path.join(LIB_DIR, "choices.json")
    choices = json.load(open(choices_path)) if os.path.exists(choices_path) else {}
    sources_path = os.path.join(LIB_DIR, "_sources.json")
    sources = json.load(open(sources_path)) if os.path.exists(sources_path) else {}

    added = kept = skipped = 0
    for sci in covered:
        sp = by_sci[sci.lower()]
        sl = slug(sci)
        out = os.path.join(LIB_DIR, sl + "_perched.png")
        forced = choices.get(sl, None) if sl in choices else None
        if forced is None and sl in choices:
            forced = False  # explicit null = skip
        prior = sources.get(sl, {})
        settled = prior.get("variant") == forced if forced is not None else prior.get("checked") == 2
        if os.path.exists(out) and (settled or (not recheck and forced is None)):
            kept += 1
            continue
        if not os.path.exists(out) and prior.get("variant", "x") is None and not recheck and forced is None:
            skipped += 1  # judged and skipped before; --recheck re-judges
            continue
        print("  %s (%s): %d cutout%s" % (sp["common_name"], sci, len(sp["poses"]),
                                          "" if len(sp["poses"]) == 1 else "s"))
        pose, reason = choose(sp["poses"], base_url, forced)
        if not pose:
            print("    skipped — " + reason)
            sources[sl] = {"variant": None, "reason": reason, "checked": 2,
                           "common": sp["common_name"]}
            if os.path.exists(out):
                os.remove(out)
            skipped += 1
            continue
        data = pose.get("_data") or fetch(base_url + pose["sha256"] + ".png", pose["sha256"], pose["bytes"])
        if os.path.exists(out):
            os.remove(out)
        with open(out, "wb") as fh:
            fh.write(data)
        sources[sl] = {"variant": pose["id"], "sha256": pose["sha256"],
                       "bundle_file": pose["file"], "reason": reason,
                       "common": sp["common_name"], "checked": 2}
        print("    kept %s — %s" % (pose["id"], reason))
        added += 1
    with open(sources_path, "w") as fh:
        json.dump(sources, fh, indent=1, sort_keys=True, ensure_ascii=False)
    print("Done. %d added, %d already present, %d skipped. Library: images/%s/"
          % (added, kept, skipped, LIB_ID))
    print("Now audit sizes for any new species:  python3 build_species_data.py --audit")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
