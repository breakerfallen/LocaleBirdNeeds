#!/usr/bin/env python3
"""
Local Stable Diffusion worker for build_images.py — no key, no network once
the model is cached. Runs SDXL on the Mac's GPU (Apple Silicon via MPS).

Run under the venv that has torch + diffusers (build_images.py does this for
you when image_provider is "local"):

    .venv-sd/bin/python sd_local.py --download          # fetch SDXL (~7 GB), once
    .venv-sd/bin/python sd_local.py --prompt "..." --out bird.png   # one image
    .venv-sd/bin/python sd_local.py --prompt "..." --init photo.jpg --strength 0.6 --out bird.png
                                                      # restyle a reference photo

Worker mode (what build_images.py uses so the model loads once): reads one
JSON object per line on stdin — {"prompt": ..., "out": ..., "seed": ...} —
generates it, and answers with one line, "ok <path>" or "error <message>".
"""
import argparse
import json
import os
import sys

MODEL = os.environ.get("SD_MODEL", "stabilityai/stable-diffusion-xl-base-1.0")
# SDXL's own VAE produces NaNs (black images) in fp16; this community VAE is the
# standard fix and is tiny next to the model.
VAE = os.environ.get("SD_VAE", "madebyollin/sdxl-vae-fp16-fix")

NEGATIVE = (
    "photograph, photorealistic, 3d render, detailed feathers, branch, twig, "
    "perch, tree, leaves, flowers, water, scenery, border, frame, margin, text, "
    "calligraphy, signature, seal stamp, watermark, blurry, two birds, "
    "multiple birds, extra wings, extra legs, deformed, cropped"
)


def download():
    from huggingface_hub import snapshot_download
    os.environ.setdefault("HF_HUB_ENABLE_HF_TRANSFER", "1")
    p = snapshot_download(MODEL, allow_patterns=["*.json", "*.txt", "*fp16*.safetensors",
                                                 "tokenizer*/*", "scheduler/*"])
    print("model:", p)
    print("vae:", snapshot_download(VAE))


def load_pipe():
    import torch
    from diffusers import AutoencoderKL, StableDiffusionXLPipeline
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    dtype = torch.float16 if device == "mps" else torch.float32
    vae = AutoencoderKL.from_pretrained(VAE, torch_dtype=dtype)
    pipe = StableDiffusionXLPipeline.from_pretrained(
        MODEL, vae=vae, torch_dtype=dtype, variant="fp16", use_safetensors=True)
    pipe.to(device)
    pipe.set_progress_bar_config(disable=True)
    return pipe, device


_IMG2IMG = None


def prep_reference(path):
    """A photo of the bird becomes the starting image: cut the bird out, drop
    it on plain cream paper, square at 1024. The model then restyles it while
    keeping pose and plumage, instead of inventing a bird from the name."""
    from PIL import Image
    ref = Image.open(path).convert("RGB")
    ref.thumbnail((1600, 1600))
    bird = cutout(ref)  # transparent, tightly cropped
    canvas = Image.new("RGBA", (1024, 1024), (236, 226, 200, 255))
    # Fit the bird to ~880px on its long side, enlarging a small photo too, so
    # the model always works at the same scale and the output crops large.
    k = 880 / max(bird.width, bird.height)
    bird = bird.resize((max(1, round(bird.width * k)), max(1, round(bird.height * k))), Image.LANCZOS)
    canvas.alpha_composite(bird, ((1024 - bird.width) // 2, (1024 - bird.height) // 2))
    return canvas.convert("RGB")


def generate(pipe, device, prompt, out, seed=None, steps=30, guidance=7.0,
             init=None, strength=0.6):
    import torch
    global _IMG2IMG
    # An unseeded torch.Generator is deterministic, so a re-run would repeat
    # the same picture: draw a fresh seed unless one was asked for.
    import random
    gen = torch.Generator(device="cpu").manual_seed(
        int(seed) if seed is not None else random.randrange(2**31))
    if init:
        from diffusers import StableDiffusionXLImg2ImgPipeline
        if _IMG2IMG is None:
            _IMG2IMG = StableDiffusionXLImg2ImgPipeline.from_pipe(pipe)
            _IMG2IMG.set_progress_bar_config(disable=True)
        img = _IMG2IMG(prompt=prompt, negative_prompt=NEGATIVE, image=prep_reference(init),
                       strength=float(strength), num_inference_steps=max(steps, int(30 / max(float(strength), 0.1))),
                       guidance_scale=guidance, generator=gen).images[0]
    else:
        img = pipe(prompt=prompt, negative_prompt=NEGATIVE, num_inference_steps=steps,
                   guidance_scale=guidance, width=1024, height=1024, generator=gen).images[0]
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    cutout(img).save(out, "PNG")
    return out


_REMBG = None


def cutout(img):
    """Lift the bird off the painted paper so the file is a transparent, tightly
    cropped PNG like the rest of the woodblock set. Falls back to the plain
    image if rembg isn't installed."""
    global _REMBG
    try:
        from rembg import new_session, remove
    except ImportError:
        return img
    if _REMBG is None:
        _REMBG = new_session("isnet-general-use")
    out = remove(img, session=_REMBG, alpha_matting=False,
                 post_process_mask=True).convert("RGBA")
    # Drop small stray regions (seal stamps, text) but keep anything at least a
    # third the size of the largest, so a branch never outranks the bird.
    try:
        import numpy as np
        from PIL import Image
        a = np.array(out.getchannel("A")) > 64
        lab, n = _label(a)
        if n > 1:
            sizes = np.bincount(lab.ravel()); sizes[0] = 0
            keep = np.isin(lab, np.flatnonzero(sizes >= sizes.max() / 3))
            alpha = np.array(out.getchannel("A")); alpha[~keep] = 0
            out.putalpha(Image.fromarray(alpha))
    except Exception:
        pass
    bbox = out.getchannel("A").getbbox()
    if bbox:
        pad = 8
        bbox = (max(0, bbox[0] - pad), max(0, bbox[1] - pad),
                min(out.width, bbox[2] + pad), min(out.height, bbox[3] + pad))
        out = out.crop(bbox)
    return out


def _label(mask):
    from scipy import ndimage  # installed alongside rembg
    return ndimage.label(mask)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--download", action="store_true")
    ap.add_argument("--prompt")
    ap.add_argument("--out")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--steps", type=int, default=30)
    ap.add_argument("--worker", action="store_true")
    ap.add_argument("--init", help="reference photo; the bird is cut out and restyled (img2img)")
    ap.add_argument("--strength", type=float, default=0.6, help="img2img: how far to depart from the photo, 0-1")
    a = ap.parse_args()
    if a.download:
        download(); return
    pipe, device = load_pipe()
    if a.worker:
        print("ready", flush=True)
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                job = json.loads(line)
                p = generate(pipe, device, job["prompt"], job["out"], job.get("seed"),
                             job.get("steps", a.steps), job.get("guidance", 7.0),
                             job.get("init"), job.get("strength", 0.6))
                print("ok " + p, flush=True)
            except Exception as e:  # keep serving the next job
                print("error " + str(e).replace("\n", " "), flush=True)
        return
    if not (a.prompt and a.out):
        ap.error("--prompt and --out are required (or --worker / --download)")
    print(generate(pipe, device, a.prompt, a.out, a.seed, a.steps, init=a.init, strength=a.strength))


if __name__ == "__main__":
    main()
