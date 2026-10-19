#!/usr/bin/env python3
"""
Local Stable Diffusion worker for build_images.py — no key, no network once
the model is cached. Runs SDXL on the Mac's GPU (Apple Silicon via MPS).

Run under the venv that has torch + diffusers (build_images.py does this for
you when image_provider is "local"):

    .venv-sd/bin/python sd_local.py --download          # fetch SDXL (~7 GB), once
    .venv-sd/bin/python sd_local.py --prompt "..." --out bird.png   # one image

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


def generate(pipe, device, prompt, out, seed=None, steps=30, guidance=7.0):
    import torch
    gen = torch.Generator(device="cpu")
    if seed is not None:
        gen = gen.manual_seed(int(seed))
    img = pipe(prompt=prompt, negative_prompt=NEGATIVE, num_inference_steps=steps,
               guidance_scale=guidance, width=1024, height=1024, generator=gen).images[0]
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    img.save(out, "PNG")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--download", action="store_true")
    ap.add_argument("--prompt")
    ap.add_argument("--out")
    ap.add_argument("--seed", type=int)
    ap.add_argument("--steps", type=int, default=30)
    ap.add_argument("--worker", action="store_true")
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
                             job.get("steps", a.steps))
                print("ok " + p, flush=True)
            except Exception as e:  # keep serving the next job
                print("error " + str(e).replace("\n", " "), flush=True)
        return
    if not (a.prompt and a.out):
        ap.error("--prompt and --out are required (or --worker / --download)")
    print(generate(pipe, device, a.prompt, a.out, a.seed, a.steps))


if __name__ == "__main__":
    main()
