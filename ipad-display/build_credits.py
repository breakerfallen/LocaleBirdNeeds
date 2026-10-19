#!/usr/bin/env python3
"""
Seeds data/image_credits.json — per-image attribution exceptions, keyed
"<library>/<base>". Each library's library.json already carries its default
credit (the app falls back to that), so only two kinds of file need a row here:
the woodblock library's scientific-name-slug illustrations from Teddy Warner's
AvianVisitors repo (CC BY-NC-SA 4.0), kept explicit because that library also
holds other people's art, and code-named uploads in any library, credited to
the app owner. Re-running preserves existing entries and only fills gaps, so
per-upload credits recorded by the server aren't clobbered.

    python3 build_credits.py
"""
import json
import os
import re

ROOT = os.path.dirname(os.path.abspath(__file__))
IMAGES_DIR = os.path.join(ROOT, "images")
DATA_DIR = os.path.join(ROOT, "data")
CC = "CC BY-NC-SA 4.0"
CC_URL = "https://creativecommons.org/licenses/by-nc-sa/4.0/"


def main():
    cfg = {}
    p = os.path.join(ROOT, "config.json")
    if os.path.exists(p):
        cfg = json.load(open(p))
    owner = cfg.get("owner_name", "Owner")

    credits_path = os.path.join(DATA_DIR, "image_credits.json")
    credits = json.load(open(credits_path)) if os.path.exists(credits_path) else {}

    teddy = {"author": "Teddy Warner", "license": CC, "licenseUrl": CC_URL,
             "source": "AvianVisitors (github.com/Twarner491/AvianVisitors)"}
    owner_cr = {"author": owner, "license": CC, "licenseUrl": CC_URL, "source": "Uploaded"}

    # Pre-library installs keyed credits by bare file base; those files now
    # live in images/woodblock/.
    credits = {(k if "/" in k else "woodblock/" + k): v for k, v in credits.items()}

    added_b = added_u = 0
    for lib in sorted(os.listdir(IMAGES_DIR)):
        lib_dir = os.path.join(IMAGES_DIR, lib)
        if not os.path.isfile(os.path.join(lib_dir, "library.json")):
            continue
        for f in os.listdir(lib_dir):
            m = re.match(r"^(.+)_(perched|flight)\.(png|jpg|jpeg|webp)$", f)
            if not m:
                continue
            base = m.group(1)
            key = "%s/%s" % (lib, base)
            if key in credits:
                continue
            if re.fullmatch(r"[a-z0-9]+", base):      # code-named: an upload
                credits[key] = dict(owner_cr)
                added_u += 1
            elif lib == "woodblock":                 # slug-named woodblock art
                credits[key] = dict(teddy)
                added_b += 1
            # slug-named art in any other library: library.json's credit applies

    os.makedirs(DATA_DIR, exist_ok=True)
    with open(credits_path, "w") as fh:
        json.dump(credits, fh, indent=0, sort_keys=True)
    print(f"image_credits.json: {len(credits)} total "
          f"(+{added_b} woodblock → Teddy Warner, +{added_u} uploads → {owner})")


if __name__ == "__main__":
    main()
