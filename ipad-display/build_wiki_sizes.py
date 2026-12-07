#!/usr/bin/env python3
"""
Builds data/wiki_sizes.json — body length (and its min–max range) for every
AviList species, parsed from the "length" sentence of the species' Wikipedia
article (CC BY-SA; source URL kept per entry). build_species_data.py merges it
under the hand-curated SPECIES table, which always wins.

    python3 build_wiki_sizes.py            # fetch what's missing, resumable
    python3 build_wiki_sizes.py --test "Pine Warbler" "Setophaga pinus"

Keyed by lowercase binomial. Entries: lengthIn (midpoint), minIn, maxIn, url,
text (the sentence parsed). Species with no parsable length are recorded as
{"none": true} so reruns skip them; delete the key to retry.
"""
import json, os, re, sys, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
OUT = os.path.join(DATA, "wiki_sizes.json")
UA = "NeedsNearby/1.0 (personal birding display; local use)"
UNIT = {"mm": 1 / 25.4, "millimetre": 1 / 25.4, "millimeter": 1 / 25.4,
        "cm": 1 / 2.54, "centimetre": 1 / 2.54, "centimeter": 1 / 2.54,
        "m": 39.3701, "metre": 39.3701, "meter": 39.3701,
        "in": 1, "inch": 1, "inches": 1, "ft": 12, "feet": 12}
NUM = r"(\d+(?:[.,]\d+)?)"
RX = re.compile(NUM + r"(?:\s*(?:–|—|-|to|and)\s*" + NUM + r")?\s*"
                r"(millimet(?:re|er)s?|centimet(?:re|er)s?|mm|cm|inches|inch|in|feet|ft|metres|meters|m)\b")
SKIP = re.compile(r"\begg|chick|nestling|clutch|opening|organ|\bwall|spacious|nest|stride|"
                  r"elevation|altitude|depth|\btoes?\b", re.I)
LOCAL = re.compile(r"wing|weigh|mass|gram|\bkg\b|tarsus|\bbill|\btail|\btall|height|\bhigh\b|above|"
                   r"\bneck|\blegs?\b|crest|plume|streamer|foot|feet|claw|talon|wattle|\bbeak", re.I)
KEEP = re.compile(r"\blong\b|length|measures?|\bsize\b", re.I)


def binomial(s):
    return " ".join((s or "").split()[:2])


def api_batch(titles):
    """Wikitext for up to 50 titles in one request -> {requested title: (wikitext, url)}."""
    url = ("https://en.wikipedia.org/w/api.php?action=query&prop=revisions&rvprop=content"
           "&rvslots=main&redirects=1&format=json&formatversion=2&titles="
           + urllib.parse.quote("|".join(titles)))
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    j = None
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                j = json.load(r)
            break
        except Exception:
            time.sleep(5 * (attempt + 1))
    if not j:
        return None
    q = j.get("query", {})
    alias = {}
    for k in ("normalized", "redirects"):
        for m in q.get(k, []):
            alias[m["from"]] = m["to"]
    pages = {p["title"]: p for p in q.get("pages", []) if "revisions" in p}
    res = {}
    for t in titles:
        c = t
        for _ in range(3):
            c = alias.get(c, c)
        p = pages.get(c)
        if p:
            res[t] = (p["revisions"][0]["slots"]["main"]["content"],
                      "https://en.wikipedia.org/wiki/" + urllib.parse.quote(p["title"].replace(" ", "_")))
    return res


RANGEW = {"-", "–", "—", "to", "and", "or", "to(-)"}


def _convert(m):
    parts = [x.strip() for x in m.group(1).split("|") if "=" not in x]
    if len(parts) >= 4 and parts[1].lower() in RANGEW:
        return "%s–%s %s" % (parts[0], parts[2], parts[3])
    if len(parts) >= 2:
        return "%s %s" % (parts[0], parts[1])
    return ""


def clean(w):
    w = re.sub(r"<!--.*?-->", "", w, flags=re.S)
    w = re.sub(r"<ref[^>/]*/>|<ref[^>]*>.*?</ref>", "", w, flags=re.S)
    w = re.sub(r"\{\{\s*(?:convert|cvt)\s*\|([^{}]*)\}\}", _convert, w, flags=re.I)
    for _ in range(4):
        w = re.sub(r"\{\{[^{}]*\}\}", "", w)
    w = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", w)
    w = w.replace("&nbsp;", " ").replace("&ndash;", "–").replace("&mdash;", "—")
    w = re.sub(r"'{2,}|<[^>]+>", "", w)
    return w


def parse(text):
    text = text.replace("\xa0", " ").replace(" ", " ")
    for sent in re.split(r"(?<=[.!?])\s+|\n+", text):
        if not KEEP.search(sent) or SKIP.search(sent):
            continue
        for m in RX.finditer(sent):
            if LOCAL.search(sent[m.end():m.end() + 12]) or LOCAL.search(sent[max(0, m.start() - 22):m.start()]):
                continue
            unit = m.group(3).lower().rstrip("s") if m.group(3).lower() not in ("in", "inches", "ft", "mm", "cm", "m") else m.group(3).lower()
            f = UNIT.get(m.group(3).lower()) or UNIT.get(unit)
            if not f:
                continue
            lo = float(m.group(1).replace(",", ".")) * f
            hi = float(m.group(2).replace(",", ".")) * f if m.group(2) else lo
            if hi < lo:
                lo, hi = hi, lo
            if 1.5 <= lo and hi <= 170 and hi <= lo * 2.6:
                return round((lo + hi) / 2, 1), round(lo, 1), round(hi, 1), sent.strip()[:300]
    return None


SECT = re.compile(r"descri|appearance|characteri|morpholog|identif|plumage|size|biometric|measure|anatomy|physical", re.I)


def relevant(w):
    """Lead + description-like sections only — not breeding, diet, taxonomy prose."""
    parts = re.split(r"^==+\s*(.*?)\s*==+\s*$", w, flags=re.M)
    keep = [parts[0]]
    for i in range(1, len(parts) - 1, 2):
        if SECT.search(parts[i]):
            keep.append(parts[i + 1])
    return "\n".join(keep)


def make(w, url):
    r = parse(clean(relevant(w)))
    if r:
        return {"lengthIn": r[0], "minIn": r[1], "maxIn": r[2], "url": url, "text": r[3]}
    return None


def lookup_many(items):
    """items: [(sci, com)] -> {binomial lower: entry}. Binomial title first, common name second."""
    res = {}
    for pick in (lambda sc: binomial(sc[0]), lambda sc: sc[1]):
        pend = [(sc, pick(sc)) for sc in items if binomial(sc[0]).lower() not in res and pick(sc)]
        for i in range(0, len(pend), 50):
            chunk = pend[i:i + 50]
            got = api_batch(sorted({t for _, t in chunk}))
            time.sleep(1.5)
            if got is None:
                continue
            for sc, t in chunk:
                if t in got:
                    e = make(*got[t])
                    if e:
                        res[binomial(sc[0]).lower()] = e
    for sc in items:
        res.setdefault(binomial(sc[0]).lower(), {"none": True})
    return res


def main():
    if "--test" in sys.argv:
        a = sys.argv[sys.argv.index("--test") + 1:]
        print(lookup_many([(a[1], a[0])]))
        return
    sp = json.load(open(os.path.join(DATA, "atlas_species.json")))["species"]
    out = json.load(open(OUT)) if os.path.exists(OUT) else {}
    todo = [(e["sciName"], e.get("aviName") or "") for e in sp
            if e.get("sciName") and not re.search(r"\bx\b|/| sp\.?$", e["sciName"])
            and binomial(e["sciName"]).lower() not in out]
    print("%d to fetch, %d done" % (len(todo), len(out)), flush=True)
    for i in range(0, len(todo), 200):
        out.update(lookup_many(todo[i:i + 200]))
        json.dump(out, open(OUT, "w"), ensure_ascii=False, indent=0)
        print("  ... %d/%d (%d with length)" % (min(i + 200, len(todo)), len(todo),
              sum(1 for v in out.values() if "none" not in v)), flush=True)
    print("Done: %d with length, %d without" % (sum(1 for v in out.values() if "none" not in v),
          sum(1 for v in out.values() if "none" in v)))


if __name__ == "__main__":
    main()
