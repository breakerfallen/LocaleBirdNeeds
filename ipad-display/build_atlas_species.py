#!/usr/bin/env python3
"""
Builds data/atlas_species.json — the species the Atlas gives a page to, seen or
not — from an AviList spreadsheet (the extended version, https://avilist.org),
the same world list the household's photo classifier uses:

    python3 build_atlas_species.py ~/Downloads/AviList-v2026-extended.xlsx

Only rows of rank "species" are kept. Each is matched to eBird's taxonomy by
the Cornell Lab species code AviList carries (or by scientific name when the
code is missing) so names, art and life lists all line up; a species eBird
doesn't know is reported and skipped. Re-run after a new AviList release.
No dependencies — the .xlsx is read with the standard library.
"""
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
import zipfile

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, "data")
OUT_PATH = os.path.join(DATA_DIR, "atlas_species.json")
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def read_sheet(path):
    """Rows of the first worksheet as {column index: value}."""
    z = zipfile.ZipFile(path)
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).iter(NS + "si"):
            shared.append("".join(t.text or "" for t in si.iter(NS + "t")))

    def value(c):
        v = c.find(NS + "v")
        if v is None:
            inline = c.find(NS + "is")
            return "".join(t.text or "" for t in inline.iter(NS + "t")) if inline is not None else None
        return shared[int(v.text)] if c.get("t") == "s" else v.text

    def col(ref):
        n = 0
        for ch in re.match(r"([A-Z]+)", ref).group(1):
            n = n * 26 + ord(ch) - 64
        return n - 1

    for row in ET.fromstring(z.read("xl/worksheets/sheet1.xml")).iter(NS + "row"):
        yield {col(c.get("r")): value(c) for c in row.findall(NS + "c")}


def main():
    if len(sys.argv) < 2 or not os.path.exists(sys.argv[1]):
        print(__doc__.strip())
        sys.exit(1)
    rows = read_sheet(sys.argv[1])
    header = {v: k for k, v in next(rows).items() if v}
    want = ["RANK", "ORDER", "FAMILY", "SCIENTIFIC NAME", "ENGLISH NAME: AVILIST",
            "SPECIES CODE CORNELL LAB", "RANGE", "EXTINCTION STATUS", "IUCN RED LIST CATEGORY"]
    missing = [w for w in want if w not in header]
    if missing:
        print("Not an AviList extended spreadsheet — missing columns:", ", ".join(missing))
        sys.exit(1)
    get = lambda d, name: (d.get(header[name]) or "").strip()

    tax = json.load(open(os.path.join(DATA_DIR, "taxonomy.json")))
    by_code = {t["speciesCode"]: t for t in tax if t.get("speciesCode")}
    by_sci = {t["sciName"].lower(): t for t in tax if t.get("category") == "species"}

    out, unmatched, by_name = [], [], 0
    for d in rows:
        if get(d, "RANK") != "species":
            continue
        sci, code = get(d, "SCIENTIFIC NAME"), get(d, "SPECIES CODE CORNELL LAB")
        t = by_code.get(code)
        if not t:
            t = by_sci.get(sci.lower())
            if t:
                by_name += 1
        if not t:
            unmatched.append("%s (%s)" % (sci, get(d, "ENGLISH NAME: AVILIST")))
            continue
        out.append({
            "speciesCode": t["speciesCode"],
            "sciName": sci,
            "aviName": get(d, "ENGLISH NAME: AVILIST"),
            "order": get(d, "ORDER"), "family": get(d, "FAMILY"),
            "range": get(d, "RANGE"),
            "extinct": get(d, "EXTINCTION STATUS"),
            "iucn": get(d, "IUCN RED LIST CATEGORY"),
        })
    with open(OUT_PATH, "w") as f:
        json.dump({"source": os.path.basename(sys.argv[1]), "species": out}, f)
    print("%d species -> %s (%d matched by scientific name)" % (len(out), OUT_PATH, by_name))
    if unmatched:
        print("Skipped %d not in eBird's taxonomy:" % len(unmatched))
        for u in unmatched:
            print("  ", u)


if __name__ == "__main__":
    main()
