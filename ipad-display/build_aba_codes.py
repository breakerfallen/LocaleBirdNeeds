#!/usr/bin/env python3
"""
Builds data/aba_codes.json — each species' ABA rarity code (1 regular … 5
accidental, 6 extinct/extirpated) — from the ABA Checklist CSV, downloaded
from https://www.aba.org/aba-checklist/ (unzip it first):

    python3 build_aba_codes.py ~/Downloads/ABA_Checklist-8.19.csv

Rows are matched to eBird's taxonomy by scientific name, falling back to the
English name (the checklist gives the AOS name in parentheses where it differs
from eBird's). Output is {eBird speciesCode: code}, plus the checklist's
version line. The ABA Checklist is copyrighted by the American Birding
Association; this keeps only the codes, for this household's own use, and the
output file is not committed.
"""
import csv
import io
import json
import os
import re
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, "data")
OUT_PATH = os.path.join(DATA_DIR, "aba_codes.json")


def main():
    if len(sys.argv) < 2 or not os.path.exists(sys.argv[1]):
        print(__doc__.strip())
        sys.exit(1)
    text = open(sys.argv[1], encoding="utf-8-sig").read()
    rows = list(csv.reader(io.StringIO(text)))
    version = ""
    m = re.search(r"Version [\d.]+ - [\d/]+", text)
    if m:
        version = m.group(0)

    tax = json.load(open(os.path.join(DATA_DIR, "taxonomy.json")))
    species = [t for t in tax if t.get("category") == "species"]
    by_sci = {t["sciName"].lower(): t["speciesCode"] for t in species}
    by_name = {t["comName"].lower(): t["speciesCode"] for t in species}

    out, unmatched = {}, []
    for r in rows:
        # ,English,French,Scientific,Alpha,Code — family headings and the
        # notice have no code in the last column.
        if len(r) < 6 or not re.fullmatch(r"[1-6]", (r[5] or "").strip()):
            continue
        english, sci, code = r[1].strip(), r[3].strip(), int(r[5])
        names = [n.strip().lower() for n in re.split(r"[()]", english) if n.strip()]
        found = by_sci.get(sci.lower())
        if not found:
            for n in names:
                found = by_name.get(n)
                if found:
                    break
        if not found:
            unmatched.append("%s (%s)" % (english, sci))
            continue
        out[found] = code
    with open(OUT_PATH, "w") as f:
        json.dump({"version": version, "codes": out}, f, indent=0, sort_keys=True)
    print("%d species coded (%s) -> %s" % (len(out), version, OUT_PATH))
    if unmatched:
        print("Not matched to eBird (%d):" % len(unmatched))
        for u in unmatched:
            print("  ", u)


if __name__ == "__main__":
    main()
