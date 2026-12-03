#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""MeaGen -> ComfyUI image job runner (real values, no fabricated "done").

Pipeline:
  1. system.check equivalent: GET /system_stats + /queue (read-only).
  2. prompt_gen.generate(): pick one random field per 12-column field at random.
  3. POST /prompt with a z-image GGUF graph (falls back to CheckpointLoaderSimple
     if ComfyUI rejects the graph with a 400).
  4. Poll GET /history/<prompt_id> for up to --wait seconds (default 600 = 10 min).
  5. On completion fetch the image via /view and save it under --dir/.ai/images.
  6. Print JSON with REAL status: completed | timeout | failed. Never claims done
     without a history entry + output file.

Usage:
  python3 run_job.py --dir /path/to/project --wait 600 --seed 42
  python3 run_job.py --base-url http://10.0.0.10:17864 --wait 600
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from prompt_gen import generate  # noqa: E402

DEFAULT_BASE = "http://10.0.0.10:17864"
NEGATIVE = "blurry ugly bad"


def get(base: str, path: str, timeout: int = 20):
    with urllib.request.urlopen(base + path, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def post(base: str, path: str, payload: dict, timeout: int = 30):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(base + path, data=data,
                                 headers={"Content-Type": "application/json"},
                                 method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def zimage_graph(prompt: str, seed: int, width: int, height: int) -> dict:
    """z-image GGUF trio: UnetLoaderGGUF + CLIPLoader(lumina2) + VAELoader."""
    return {
        "1": {"class_type": "UnetLoaderGGUF",
              "inputs": {"unet_name": "z_image_nsfw_v2-Q8_0.gguf"}},
        "2": {"class_type": "CLIPLoader",
              "inputs": {"clip_name": "qwen_3_4b.safetensors", "type": "lumina2"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "ae.safetensors"}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["2", 0]}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"text": NEGATIVE, "clip": ["2", 0]}},
        "6": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": 3.0}},
        "7": {"class_type": "EmptySD3LatentImage",
              "inputs": {"width": width, "height": height, "batch_size": 1}},
        "8": {"class_type": "KSampler",
              "inputs": {"model": ["6", 0], "seed": seed, "steps": 9, "cfg": 1.0,
                         "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0,
                         "positive": ["4", 0], "negative": ["5", 0],
                         "latent_image": ["7", 0]}},
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["8", 0], "vae": ["3", 0]}},
        "10": {"class_type": "SaveImage",
               "inputs": {"filename_prefix": "meagen", "images": ["9", 0]}},
    }


def checkpoint_graph(prompt: str, seed: int, width: int, height: int,
                     ckpt: str) -> dict:
    """Fallback: standard SDXL checkpoint graph (from workflows/txt2img-base.json)."""
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": ckpt}},
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": NEGATIVE, "clip": ["1", 1]}},
        "4": {"class_type": "EmptyLatentImage",
              "inputs": {"width": width, "height": height, "batch_size": 1}},
        "5": {"class_type": "KSampler",
              "inputs": {"seed": seed, "steps": 20, "cfg": 7.0,
                         "sampler_name": "euler", "scheduler": "normal", "denoise": 1.0,
                         "model": ["1", 0], "positive": ["2", 0],
                         "negative": ["3", 0], "latent_image": ["4", 0]}},
        "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "7": {"class_type": "SaveImage",
              "inputs": {"filename_prefix": "meagen", "images": ["6", 0]}},
    }


def fetch_image(base: str, info: dict, out_dir: Path) -> list[dict]:
    saved = []
    for img in info.get("images", []):
        q = urllib.parse.urlencode({
            "filename": img.get("filename", ""),
            "subfolder": img.get("subfolder", ""),
            "type": img.get("type", "output"),
        })
        out_dir.mkdir(parents=True, exist_ok=True)
        dest = out_dir / Path(img.get("filename", "image.png")).name
        try:
            with urllib.request.urlopen(base + "/view?" + q, timeout=60) as r:
                dest.write_bytes(r.read())
            saved.append({"file": str(dest), "bytes": dest.stat().st_size})
        except Exception as exc:
            saved.append({"file": str(dest), "error": str(exc)})
    return saved


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default=DEFAULT_BASE)
    ap.add_argument("--dir", default=str(Path.cwd()), help="project/output directory")
    ap.add_argument("--wait", type=int, default=600, help="seconds to wait (default 600 = 10 min)")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--columns", type=int, default=12)
    ap.add_argument("--graph", choices=["zimage", "checkpoint", "auto"], default="auto")
    ap.add_argument("--width", type=int, default=768)
    ap.add_argument("--height", type=int, default=432)
    ap.add_argument("--poll", type=int, default=5, help="poll interval seconds")
    ap.add_argument("--resume", default=None,
                    help="poll an existing prompt_id instead of submitting a new job")
    args = ap.parse_args()

    base = args.base_url.rstrip("/")
    seed = args.seed if args.seed is not None else random.randint(1, 2**31 - 1)
    out_dir = Path(args.dir).resolve() / ".ai" / "images"
    report: dict = {"base_url": base, "seed": seed, "wait_seconds": args.wait,
                    "out_dir": str(out_dir), "events": []}
    prompt_id = args.resume  # set early: --resume skips job submission

    def log(msg: str) -> None:
        report["events"].append(msg)
        print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)

    # 1) read-only preflight
    try:
        stats = get(base, "/system_stats")
        dev = stats.get("devices", [{}])[0]
        report["comfyui"] = {
            "version": stats.get("system", {}).get("comfyui_version"),
            "os": stats.get("system", {}).get("os"),
            "ram_total": stats.get("system", {}).get("ram_total"),
            "ram_free": stats.get("system", {}).get("ram_free"),
            "argv": stats.get("system", {}).get("argv"),
            "device": dev.get("name"),
        }
        q = get(base, "/queue")
        log(f"preflight: ComfyUI {report['comfyui']['version']} cpu, "
            f"ram_free={report['comfyui']['ram_free']}, "
            f"queue_running={len(q.get('queue_running', []))}, "
            f"queue_pending={len(q.get('queue_pending', []))}")
    except Exception as exc:
        log(f"FATAL preflight failed: {exc}")
        report["status"] = "failed"
        print(json.dumps(report, indent=2))
        return 1

    # 2) random fields -> prompt (only for a new job)
    prompt = ""
    if not prompt_id:
        gen = generate(seed, args.columns)
        prompt = gen["prompt"]
        report["prompt"] = gen
        log(f"prompt ({gen['columns_used']} random fields): {prompt}")
    else:
        report["prompt"] = "not regenerated (resumed an existing job)"

    # 3) build + POST graph
    graphs = []
    if args.graph in ("zimage", "auto"):
        graphs.append(("zimage", zimage_graph(prompt, seed, args.width, args.height)))
    if args.graph in ("checkpoint", "auto"):
        try:
            ckpts = get(base, "/object_info/CheckpointLoaderSimple")[
                "CheckpointLoaderSimple"]["input"]["required"]["ckpt_name"][0]
            ckpt = ckpts[0] if ckpts else "model.safetensors"
        except Exception:
            ckpt = "model.safetensors"
        graphs.append(("checkpoint", checkpoint_graph(prompt, seed, args.width, args.height, ckpt)))

    used = None
    if prompt_id:
        report["graph"] = "resumed"
        log(f"resuming existing prompt_id={prompt_id} (no new job submitted)")
    for name, graph in ([] if prompt_id else graphs):
        try:
            resp = post(base, "/prompt", {"prompt": graph, "client_id": "meagen-run"})
            prompt_id = resp.get("prompt_id")
            used = name
            report["graph"] = name
            report["submit_response"] = resp
            log(f"submitted graph={name} prompt_id={prompt_id} resp={json.dumps(resp)[:400]}")
            break
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            log(f"graph={name} rejected HTTP {exc.code}: {body[:600]}")
            report.setdefault("submit_errors", []).append({"graph": name, "code": exc.code, "body": body[:800]})
        except Exception as exc:
            log(f"graph={name} submit failed: {exc}")
            report.setdefault("submit_errors", []).append({"graph": name, "error": str(exc)})
    if not prompt_id:
        report["status"] = "failed"
        report["reason"] = "no graph accepted by ComfyUI"
        print(json.dumps(report, indent=2))
        return 1

    # 4) poll /history for real completion
    start = time.time()
    history = None
    while time.time() - start < args.wait:
        try:
            h = get(base, "/history/" + prompt_id)
            if prompt_id in h:
                history = h[prompt_id]
                break
        except Exception as exc:
            log(f"poll error (ignored): {exc}")
        try:
            q = get(base, "/queue")
            log(f"waiting {int(time.time()-start)}s running={len(q.get('queue_running',[]))} "
                f"pending={len(q.get('queue_pending',[]))}")
        except Exception:
            log(f"waiting {int(time.time()-start)}s")
        time.sleep(max(1, args.poll))

    elapsed = round(time.time() - start, 1)
    report["elapsed_seconds"] = elapsed
    report["prompt_id"] = prompt_id
    if history is None:
        report["status"] = "timeout"
        report["reason"] = f"no /history entry after {elapsed}s (waited {args.wait}s)"
        try:
            report["queue_at_timeout"] = get(base, "/queue")
        except Exception as exc:
            report["queue_at_timeout"] = str(exc)
        log(f"TIMEOUT: {report['reason']}")
        print(json.dumps(report, indent=2))
        return 2

    # 5) verify outputs
    report["status"] = "completed" if history.get("outputs") else "failed"
    report["history_status"] = history.get("status", {})
    outputs = []
    for node_id, node_out in (history.get("outputs") or {}).items():
        saved = fetch_image(base, node_out, out_dir) if node_out.get("images") else []
        outputs.append({"node": node_id, "images": node_out.get("images", []), "saved": saved})
    report["outputs"] = outputs
    ok = any(any("bytes" in s for s in o["saved"]) for o in outputs)
    report["verified"] = bool(ok)
    report["status"] = "completed" if ok else "failed"
    log(f"VERIFY: status={report['status']} verified={ok} outputs={json.dumps(outputs)[:500]}")
    print(json.dumps(report, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
