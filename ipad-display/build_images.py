#!/usr/bin/env python3
"""
OPTIONAL, one-time. Generates kacho-e (Edo-period Japanese woodblock) bird
illustrations into an image library (images/<library>/) so the collage shows
art instead of sumi-ink silhouettes. By default they go into the library the
⚙ Illustrations setting currently draws from; pass --library=<id> to aim at
another (e.g. --library=woodblock). Two poses per bird — perched (shown on the board) and in flight
(shown via the toggle on the detail page).

The running app NEVER calls this. It only ever reads the PNGs left behind, so
once generated the app still makes zero non-eBird calls. Skip it entirely and
everything works with silhouettes.

    python3 build_images.py                # art for the birds showing nearby now
    python3 build_images.py --perched-only # skip the in-flight pose (half the cost)
    python3 build_images.py <code> ...     # specific eBird species codes
    python3 build_images.py --library=woodblock   # into a particular library

Three providers (set "image_provider" in config.json, or let it auto-pick):
  - pollinations  — FREE, no key, no signup. Flux model. Default when no key is
    set. Anonymous use is rate-limited (~1 image / 15s) so this throttles itself;
    a full nearby set takes a few minutes. Baked cream background (Flux can't do
    transparency), so birds sit on paper-matched tiles rather than floating.
  - openai        — "openai_api_key"; gpt-image-1 with a real transparent
    background (cleanest float on the paper). A few cents per image.
  - gemini        — "gemini_api_key"; Imagen 3. A few cents per image.
  - local         — Stable Diffusion XL on this Mac's GPU, no key, no network
    after a one-time ~7 GB model download. Needs the venv in .venv-sd
    (see sd_local.py); set "image_provider": "local". About a minute per
    image on Apple Silicon. Cream background like pollinations.
Existing files are skipped so the set stays small.
"""
import base64
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
IMAGES_DIR = os.path.join(ROOT, "images", "woodblock")  # reset in main() to the chosen library

POSE_WORD = {"perched": "perched", "flight": "flying"}
POSES = POSE_WORD  # names of the poses to iterate


def load_cfg():
    c = {}
    p = os.path.join(ROOT, "config.json")
    if os.path.exists(p):
        with open(p) as f:
            c = json.load(f)
    provider = c.get("image_provider", "").lower()
    openai_key = os.environ.get("OPENAI_API_KEY", c.get("openai_api_key", ""))
    gemini_key = os.environ.get("GEMINI_API_KEY", c.get("gemini_api_key", ""))
    if not provider:
        # Prefer a real transparent background if a paid key exists; else free.
        provider = "openai" if openai_key else ("gemini" if gemini_key else "pollinations")
    return provider, openai_key, gemini_key, c.get("port", 8080), c


# Short, correct field-mark notes fed into the prompt to keep Flux honest about
# plumage (it renders the kacho-e style well but invents species detail without
# this). Same idea as AvianVisitors' per-species prompt addenda. Keyed by
# scientific binomial (lowercase). Extend as you generate more species.
FIELD_MARKS = {
    "dolichonyx oryzivorus": "Breeding male: mostly BLACK face and underparts, a large STRAW-YELLOW/buff patch across the back of the head and nape, white scapulars and white rump. Sparrow-sized, short conical finch bill.",
    "chlidonias niger": "Breeding: jet-black head and underparts, slate-gray back and wings, white undertail. Slender pointed black bill, short slightly forked tail. A small marsh tern.",
    "psiloscops flammeolus": "A very small gray screech-owl with DARK brown eyes, delicate rufous-and-gray bark-like facial pattern, tiny ear tufts.",
    "calidris fuscicollis": "A small sandpiper (peep), long wings reaching past the tail, finely streaked brownish breast, rusty edges on crown and back, a WHITE rump band, thin straight black bill.",
    "spiza americana": "Male: gray head with a yellow eyebrow and yellow breast, a BLACK V-bib on the throat, chestnut shoulder patch, stout pale bill — like a tiny meadowlark.",
    "empidonax minimus": "A tiny olive-gray flycatcher with a bold white eyering, two white wingbars, pale throat, short bill; upright posture.",
    # The 16 Front Range species neither bundled set covers.
    "tyrannus couchii": "A large flycatcher: pale gray head, white throat, bright yellow belly, olive back, dark notched tail, heavy black bill.",
    "larus fuscus": "A large gull with a slate-gray (dark charcoal) back and wings, white head and underparts, yellow legs, yellow bill with a red spot.",
    "haemorhous cassinii": "A streaky brown finch; male with a bright rosy-red peaked crown, pink-washed face and breast, white belly, stout conical bill.",
    "calcarius ornatus": "Breeding male: black belly and breast, chestnut nape, pale buff face and throat, short tail with white sides; a sparrow-sized ground bird.",
    "rhynchophanes mccownii": "A pale gray-brown sparrow-like bird with a black crown and black chest crescent, chestnut shoulder patch, thick pale bill, mostly white tail.",
    "lanius borealis": "A robin-sized gray bird with a narrow black mask, black wings with a white patch, black tail with white edges, pale barred breast, hooked bill.",
    "gymnorhinus cyanocephalus": "A uniformly dusty blue jay with a smooth round crestless head, short tail, long straight black bill, paler streaked throat.",
    "sphyrapicus nuchalis": "A woodpecker with red crown, red throat and a red nape patch, black-and-white striped face, long white wing stripe, pale yellow belly.",
    "anthus spragueii": "A pale buffy pipit, finely streaked back, plain buff face with a large dark eye, thin bill, pale pink legs, white outer tail feathers.",
    "anas diazi": "A mallard-shaped duck, both sexes mottled dark brown like a female mallard, plain olive-yellow bill, blue speculum bordered white.",
    "vireo plumbeus": "A plain gray vireo with bold white spectacles, white throat, two white wingbars, no yellow; small hooked bill.",
    "leiothlypis virginiae": "A small plain gray warbler with a white eyering, yellow breast patch, yellow undertail and rump, hidden rufous crown spot.",
    "psittacula krameri": "A slender bright green parakeet with a very long pointed tail, red hooked bill; male with a thin black-and-rose neck ring.",
    "ammospiza nelsoni": "A small sparrow with a bright orange-buff face and breast framing a gray cheek, gray nape, blurry streaks, short spiky tail.",
    "micrathene whitneyi": "A tiny round gray-brown owl with a smooth round head, yellow eyes, white eyebrows, very short tail; sparrow-sized.",
    "dryobates scalaris": "A small woodpecker with black-and-white barred (ladder) back, buffy-white underparts with spots, striped face; male with a red crown.",
}


def prompt_for(common, sci, pose):
    pose_clause = ("Perched: one wing folded, the other tucked."
                   if pose == "perched" else "Flight: both wings fully extended.")
    marks = FIELD_MARKS.get(" ".join((sci or "").lower().split()[:2]), "")
    marks_line = (" Field marks to get right: " + marks) if marks else ""
    return (
        f"Generate a {POSE_WORD[pose]} {common} ({sci}) in the style of an "
        "Edo-period Japanese kacho-e woodblock print. Render with VERY FEW "
        "MARKS: the body is 2-4 flat color zones with sharp boundaries, not "
        "feather-by-feather texture. Confident sumi-e ink linework, soft "
        "watercolor washes. Earthy palette: burnt umber, ochre, indigo, "
        "vermillion, muted greens. Eye, beak, and feet in crisp ink. "
        "The bird sits on a CONSISTENT WARM CREAM ground (aged mulberry paper), "
        "filling the frame, identical across every print. This is the only "
        "background: NO branch, NO twig, NO perch, NO scenery, NO border, NO "
        "frame, NO margin, NO seal stamp, NO signature; the cream ground runs "
        "edge to edge. The perch is implied by toe posture, never drawn. "
        "Exactly two wings, two legs, one head, one beak, one tail. Posture, "
        f"color, and markings match {common} field references.{marks_line} "
        f"{pose_clause}"
    )


# Names Stable Diffusion gets wrong: "Pinyon Jay" draws a crested Blue Jay no
# matter what the field marks say, so describe the bird instead of naming it.
SD_NAME = {
    "gymnorhinus cyanocephalus": "dusty-blue crestless corvid songbird",
    "anas diazi": "mottled brown dabbling duck in female-mallard plumage",
    "micrathene whitneyi": "tiny round-headed tuftless owlet",
}


def prompt_for_sd(common, sci, pose):
    """Short form of prompt_for() for Stable Diffusion, whose CLIP encoder keeps
    only the first ~77 tokens (~55 words); the exclusions live in sd_local.py's
    negative prompt, and the branch SDXL loves to add is cut away afterwards by
    its background-removal step. Style, bird, background, then field marks, so
    the marks are what gets truncated if anything is."""
    key = " ".join((sci or "").lower().split()[:2])
    marks = FIELD_MARKS.get(key, "")
    common = SD_NAME.get(key, common)
    if pose == "perched":
        head = f"Japanese kacho-e woodblock print of one {common} standing with wings folded. "
    else:
        head = (f"Japanese kacho-e woodblock print of one {common} soaring in open air, "
                "spread-winged, both wings stretched wide open, full wingspan. ")
    return (head + marks + " Flat color zones, bold sumi ink outlines, plain empty cream paper background.")


def _slug(sci):
    return re.sub(r"[^a-z ]", "", (sci or "").lower()).strip().replace(" ", "-")


def already_have(code, sci, pose):
    """True if art for this species+pose already exists under the eBird code or
    the scientific-name slug (so bundled illustrations aren't overwritten)."""
    bslug = _slug(" ".join((sci or "").split()[:2]))
    for base in (code, bslug):
        if not base:
            continue
        for ext in (".png", ".jpg", ".webp"):
            if os.path.exists(os.path.join(IMAGES_DIR, f"{base}_{pose}{ext}")):
                return True
            if os.path.exists(os.path.join(IMAGES_DIR, f"{base}{ext}")):
                return True
    return False


def gen_openai(prompt, key):
    body = json.dumps({
        "model": "gpt-image-1", "prompt": prompt, "size": "1024x1024",
        "background": "transparent", "n": 1,
    }).encode()
    req = urllib.request.Request(
        "https://api.openai.com/v1/images/generations", data=body,
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        data = json.loads(r.read().decode())
    return base64.b64decode(data["data"][0]["b64_json"])


def gen_gemini(prompt, key):
    url = ("https://generativelanguage.googleapis.com/v1beta/models/"
           "imagen-3.0-generate-002:predict?key=" + key)
    body = json.dumps({
        "instances": [{"prompt": prompt}],
        "parameters": {"sampleCount": 1, "aspectRatio": "1:1"},
    }).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        data = json.loads(r.read().decode())
    return base64.b64decode(data["predictions"][0]["bytesBase64Encoded"])


class LocalSD:
    """Stable Diffusion XL in sd_local.py, run under the .venv-sd interpreter as
    a worker so the model is loaded once for the whole run. Call like the other
    generators: gen(prompt, key) -> PNG bytes."""

    def __init__(self, python=None):
        import subprocess
        self.python = python or os.path.join(ROOT, ".venv-sd", "bin", "python")
        if not os.path.exists(self.python):
            raise RuntimeError(f"no interpreter at {self.python}; create it with\n"
                               "  python3 -m venv .venv-sd && .venv-sd/bin/pip install torch diffusers transformers accelerate safetensors Pillow")
        print("  loading Stable Diffusion XL (first image takes a while)…", flush=True)
        self.proc = subprocess.Popen(
            [self.python, os.path.join(ROOT, "sd_local.py"), "--worker"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=sys.stderr, text=True)
        line = self.proc.stdout.readline().strip()
        if line != "ready":
            raise RuntimeError(f"worker did not start: {line!r}")

    def __call__(self, prompt, _key, init=None):
        import tempfile
        out = os.path.join(tempfile.gettempdir(), f"sd_{os.getpid()}.png")
        job = {"prompt": prompt, "out": out}
        if init:  # a reference photo: the bird is cut out and restyled
            job.update(init=init, strength=0.8)
        self.proc.stdin.write(json.dumps(job) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline().strip()
        if not line.startswith("ok "):
            raise RuntimeError(line or "worker exited")
        with open(out, "rb") as f:
            data = f.read()
        os.remove(out)
        return data

    def close(self):
        try:
            self.proc.stdin.close(); self.proc.wait(timeout=30)
        except Exception:
            self.proc.kill()


def gen_pollinations(prompt, _key):
    # Free, no key. GET returns the image bytes directly.
    url = ("https://image.pollinations.ai/prompt/" + urllib.parse.quote(prompt) +
           "?width=1024&height=1024&model=flux&nologo=true")
    req = urllib.request.Request(url, headers={"User-Agent": "NeedsNearby/1.0"})
    with urllib.request.urlopen(req, timeout=180) as r:
        return r.read()


def nearby(port):
    try:
        with urllib.request.urlopen(f"http://localhost:{port}/api/nearby", timeout=30) as r:
            data = json.loads(r.read().decode())
        # The endpoint used to return a bare list; it now wraps it as {"obs": [...]}.
        return data.get("obs", []) if isinstance(data, dict) else data
    except Exception as e:
        print(f"Couldn't reach the running server ({e}). Start server.py first, "
              f"or pass explicit eBird codes.")
        return []


def targets(argv, port):
    codes = [a for a in argv if not a.startswith("-")]
    nb = {o["speciesCode"]: (o["comName"], o["sciName"]) for o in nearby(port)}
    if codes:
        # Explicit codes may not be nearby right now: fall back to the atlas
        # registry of everything ever recorded here for the names.
        try:
            with open(os.path.join(ROOT, "data", "atlas.json")) as f:
                for c, o in json.load(f).items():
                    nb.setdefault(c, (o.get("comName", c), o.get("sciName", "")))
        except Exception:
            pass
        return [(c, *nb.get(c, (c, ""))) for c in codes]
    return [(c, cn, sn) for c, (cn, sn) in nb.items()]


def pick_library(argv):
    """--library=<id>, else the library the board currently draws from."""
    lib = next((a.split("=", 1)[1] for a in argv if a.startswith("--library=")), "")
    if not lib:
        try:
            lib = json.load(open(os.path.join(ROOT, "data", "settings.json"))).get("library") or ""
        except (OSError, ValueError):
            lib = ""
    lib = lib or "woodblock"
    if not os.path.isfile(os.path.join(ROOT, "images", lib, "library.json")):
        sys.exit(f"No image library called {lib!r} (expected images/{lib}/library.json).")
    return lib


def main():
    global IMAGES_DIR
    argv = sys.argv[1:]
    perched_only = "--perched-only" in argv
    library = pick_library(argv)
    IMAGES_DIR = os.path.join(ROOT, "images", library)
    provider, openai_key, gemini_key, port, cfg = load_cfg()

    GENERATORS = {"openai": gen_openai, "gemini": gen_gemini, "pollinations": gen_pollinations,
                  "local": None}  # local is constructed below (it loads a model)
    if provider == "openai" and not openai_key:
        print("image_provider is openai but no openai_api_key set."); return
    if provider == "gemini" and not gemini_key:
        print("image_provider is gemini but no gemini_api_key set."); return
    if provider not in GENERATORS:
        print(f"Unknown image_provider '{provider}'. Use pollinations, openai, gemini, or local."); return

    key = {"openai": openai_key, "gemini": gemini_key}.get(provider, "")
    gen = GENERATORS[provider]
    if provider == "local":
        try:
            gen = LocalSD(cfg.get("sd_python"))
        except Exception as e:
            print(f"Couldn't start the local Stable Diffusion worker: {e}"); return
    throttle = 15 if provider == "pollinations" else 0  # anon rate limit
    poses = ["perched"] if perched_only else list(POSES)

    os.makedirs(IMAGES_DIR, exist_ok=True)
    todo = targets(argv, port)
    if not todo:
        print("Nothing to generate.")
        return

    made = skipped = failed = 0
    print(f"Provider: {provider}. Library: {library}. {len(todo)} species, poses: {', '.join(poses)}."
          + (f" (~{throttle}s between images)" if throttle else "") + "\n")
    for code, common, sci in todo:
        for pose in poses:
            if already_have(code, sci, pose):
                skipped += 1
                continue
            out = os.path.join(IMAGES_DIR, f"{code}_{pose}.png")
            try:
                print(f"  {common} — {pose}…")
                if provider == "local":
                    # data/refs/<code>.jpg is a reference photo of the perched
                    # bird, data/refs/<code>_flight.jpg one in flight; with one,
                    # the model restyles the photo instead of inventing the bird
                    # from its name. The flight pose is only attempted from a
                    # photo: text alone never opens the wings in this style.
                    base = code + ("_flight" if pose == "flight" else "")
                    ref = next((r for r in (os.path.join(ROOT, "data", "refs", base + e)
                                            for e in (".jpg", ".jpeg", ".png")) if os.path.exists(r)), None)
                    if pose == "flight" and not ref:
                        print(f"    skipped: no data/refs/{code}_flight.jpg reference photo")
                        skipped += 1
                        continue
                    data = gen(prompt_for_sd(common, sci, pose), key, init=ref)
                else:
                    data = gen(prompt_for(common, sci, pose), key)
                with open(out, "wb") as f:
                    f.write(data)
                made += 1
                if throttle:
                    time.sleep(throttle)
            except Exception as e:
                print(f"    failed: {e}")
                failed += 1
    if hasattr(gen, "close"):
        gen.close()
    print(f"\nDone. {made} generated, {skipped} already existed, {failed} failed.")


if __name__ == "__main__":
    main()
