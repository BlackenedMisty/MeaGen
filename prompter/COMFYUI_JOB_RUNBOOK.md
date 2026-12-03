# MeaGen → NAS ComfyUI image job — RUNBOOK (verified run, 2026-12-03)

**Purpose:** a hand-off document for a local assistant/agent. It records the exact
commands, the **real values** observed, and the verification steps. Replace
`--dir <YOUR_DIR>` with your own project directory and re-run.

> Rule: **verify, never claim "done" without evidence.** Every step below prints
> real values. ComfyUI's `/history/<prompt_id>` + an on-disk output file are the
> proof of completion. A running queue is NOT completion.

---

## 0. Scope / authorization

- You explicitly authorized: **ssh to NAS, collect ComfyUI info, START ComfyUI,
  generate one image, wait ~10 min**.
- No model was **pulled/downloaded** (the "only pull/load models when told" rule).
  Starting ComfyUI was the explicit instruction. Weights were already on NAS.
- ComfyUI API has **no auth** and is launched `--listen 0.0.0.0 --port 17864`.
  Anyone on the LAN can ask the NAS to burn CPU. Scope it with a firewall/ufw
  rule if the LAN isn't fully trusted. Do not expose credentials anywhere.

## 1. Inventory of the prompt generators (`/opt/dev/MeaGen/prompter`)

Real files found (beyond the original 4 committed files):

| Path | What it is |
|---|---|
| `PromptGenerator12Columns/prompt_generator_12_columns_prefilled.py` | **Real prompt generator** (ComfyUI custom node, DemonNCoding). `PRESET_DATA`: **12 columns × ~100 fields = 1203 fields**, SFW. `FUNCTION=generate`, `RETURN_TYPES=('STRING',)`. |
| `PromptGenerator12Columns/prompt_generator_12_columns_prefilledNSFW.py` | NSFW variant (not used). |
| `PromptGenerator12Columns/prompt_generator_12_columns_empty.py` | blank 12-column variant. |
| `PromptGenerator12Columns/README.md` | the 12 column **titles**: Subject, Action, Setting, Style, Mood, Colors, Composition, Details, Camera Style, Time, Lighting, Quality. |
| `12-Columns-Random-Image-Prompt-Generator-HTML/12ColumnsPromptGeneratorNormal.html` | browser random picker (SFW, 115 `var/let/const` data arrays). |
| `12-Columns-Random-Image-Prompt-Generator-HTML/12ColumnsPromptGeneratorNSFW.html` | NSFW browser variant (not used). |
| `extractedIMHGEN/` | **read-only reference copy, explicitly "not runnable"** (cross-package imports, no `app.main`, no `.env`). Contains `apps2/workflows/txt2img-base.json` (placeholder graph) and `apps2/skills/resident/image-generation.md`. |
| `image.py` | FastAPI `/api/image/*` module (`/generators`, `/preflight`, `/batch`, `/prompts`, `/comfy/{action}`, `/jobs`); needs `app.core.*`, not standalone. |
| `image_generators.json`, `nas-comfy.profile.json` | config: backend `http://10.0.0.10:17864`, `no_auth:true`, `cpu_only:true`, `start_script:~/remote_zimage.sh start`, `output_dir: WORK_DIR/.ai/images`, `timeout_seconds: 3600`. |
| `config/nas-comfy.profile.json` | **0 bytes / empty** — left alone (not merged/deleted). |
| `prompter/prompter/` | duplicate nested copies of the 4 original files — left alone. |

**Verification:** `python3 -m py_compile` on the two prefilled/empty Python files →
`SYNTAX_OK`. `PRESET_DATA` imports standalone (only `import random`), 12 columns,
1203 fields total.

### Merged tool created: `prompt_gen.py`
Merged into one **headless, standalone** tool (no ComfyUI dependency):
`PRESET_DATA` (from the prefilled node) + 12 titles (README) + the Normal HTML
picker layout. The **SFW** variant is used. Originals untouched.

```sh
python3 prompt_gen.py --seed 42 --json
# -> columns_used: 12, total_fields_available: 1203, one random value per column
#    prompt: "Subject: magical girl capybara with sparkly wand, Action: ..."
```

## 2. SSH + preflight (read-only)

```sh
timeout 5 ssh -o BatchMode=yes -o ConnectTimeout=3 nas@nas 'echo SSH_OK; hostname'
# SSH_OK / nas-S1200RP

~/dev/playground/scripts/nas-comfyui-status.sh        # stopped
bash -c '</dev/tcp/10.0.0.10/17864'                  # Connection refused (CLOSED)
ssh nas@nas 'ls -l /mnt/data1/z_image'               # weights present
ssh nas@nas 'ps aux | grep -i comfy'                 # no process
ssh nas@nas '(ss -ltnp) | grep 17864'                # not listening
```

Real model files on NAS `/mnt/data1/z_image`:

| file | bytes | approx |
|---|---|---|
| `z_image_nsfw_v2-Q8_0.gguf` | 7,224,707,264 | 7.2 GB |
| `qwen_3_4b.safetensors` | 8,044,982,048 | 8.0 GB |
| `ae.safetensors` | 335,304,388 | 335 MB |
| `test_out/` | dir | — |

Total ≈ **15.6 GB** — matches the documented ~16–17 GB cold start.
(Note: the z-image GGUF filename is NSFW-tagged in your own config; the prompt
used below comes from the **SFW** prefilled generator.)

## 3. START ComfyUI (only because you told us to)

Port was free, so no double-start / no port overwrite.

```sh
timeout 240 ~/dev/playground/scripts/nas-comfyui-start.sh
# starting ComfyUI z-image backend (pid 2664) on :17864 ...
# ready: http://127.0.0.1:17864/system_stats   (exit 0)

~/dev/playground/scripts/nas-comfyui-status.sh
# running (pid 2664) on :17864 / API: ok
```

The launcher is `~/dev/playground/scripts/nas-comfyui-start.sh` →
`ssh nas@nas "~/remote_zimage.sh start"`. On NAS: `/home/nas/remote_zimage.sh`,
log `/tmp/remote_zimage.log`, pid `/tmp/remote_zimage.pid`.

## 4. Collect ComfyUI info about image-gen models (real values)

```sh
curl -s http://10.0.0.10:17864/system_stats
```

- ComfyUI **0.45.0**, `os: linux`, `python 3.12.3`, `pytorch 2.14.0+cpu`
- `argv: ["/home/nas/ComfyUI/main.py","--cpu","--listen","0.0.0.0","--port","17864"]`
- `ram_total 33,584,140,288` / `ram_free 31,930,765,312` (before generation)
- device: **cpu**
- `/object_info` = **1065 nodes**
- `CheckpointLoaderSimple.ckpt_name` = `hunyuan3d-dit-v2-mini.safetensors`,
  `hunyuan3d-dit-v2-mv-turbo.safetensors`, `sam3.1_multiplex_fp16.safetensors`,
  `unfiltredai.safetensors`
- `UnetLoaderGGUF.unet_name` = `z_image_nsfw_v2-Q8_0.gguf`
- `CLIPLoader.clip_name` = `qwen_3_4b.safetensors`, `type` includes `lumina2`
- `VAELoader.vae_name` includes `ae.safetensors`
- `KSampler` accepts `euler` / `simple` (confirmed from `/object_info/KSampler`)
- `/queue` = `{"queue_running":[],"queue_pending":[]}`, `/history` = `{}`

## 5. Job runner created: `run_job.py`

Builds a **z-image GGUF graph** (all nodes verified present) and falls back to a
`CheckpointLoaderSimple` graph if ComfyUI rejects the submit with HTTP 400.

Graph (API format, `POST /prompt`):
`UnetLoaderGGUF → ModelSamplingAuraFlow(shift 3.0) → KSampler(steps 9, cfg 1.0,
euler/simple, seed)`; `CLIPLoader(lumina2) → CLIPTextEncode (+/-)`;
`VAELoader(ae.safetensors) → VAEDecode → SaveImage`; `EmptySD3LatentImage 768×432`.
Negative = `blurry ugly bad`. These come from `image_generators.json` (`z-image`).

```sh
python3 run_job.py --dir <YOUR_DIR> --wait 600 --seed 42 --graph auto
# writes image to <YOUR_DIR>/.ai/images/
# prints JSON with status: completed | timeout | failed  (never a bare "done")
python3 run_job.py --resume <prompt_id> --dir <YOUR_DIR> --wait 480
# poll an already-running job without submitting a new one
```

## 6. THE RUN — real timeline and honest result

| time | event | real value |
|---|---|---|
| 17:01:28 | preflight | ComfyUI 0.45.0 cpu, `ram_free=31,929,217,024`, queue empty |
| 17:01:28 | random prompt | 12 fields, seed 42 (see below) |
| 17:01:28 | `POST /prompt` | `{"prompt_id":"8de96e5b-6e95-4688-998e-d990611d478a","number":0,"node_errors":{}}` |
| 17:01–17:11 | poll | `running=1 pending=0` for the whole 600 s |
| 17:11:28 | **10 min wait expired** | `status: timeout`, no `/history` entry, job **still running** |
| 17:12 | NAS log | cold start loaded `7672.25 MB` text encoder + `6974.33 MB` GGUF; sampling **~90 s/step × 9 = ~13.5 min**; at **5/9** after 7:49 |
| 17:12 | resources | `ram_free` 31.9 GB → **23.0 GB**, ComfyUI pid 2664 RSS **16.4 GB** |
| 17:13:08 | resume poll | `--resume 8de96e5b-... --wait 480`, no new job submitted |
| 17:17:18 | **VERIFIED COMPLETED** | `status=completed`, `verified=True`, `history_status.status_str=success`, `execution_success` |
| after | queue | `running=0 pending=0` |

**Total wall time ≈ 600 s + 250 s = ~14.2 min.** The 10-minute budget was
genuinely too short for CPU-only z-image at 768×432 (config says
`timeout_seconds: 3600`). Use `--wait 1200` (or more) for a single-shot run.

Random prompt actually used (seed 42, SFW prefilled, 12/12 columns):

```
Subject: magical girl capybara with sparkly wand, Action: crowd-surfing on floating pancakes,
Setting: floating lantern festival over ancient rice fields, Style: intricate paper cutout art,
Mood: rebellious punk energy, Colors: warm honey and chocolate brown, Composition:
environmental portrait with context, Details: swirling smoke tendrils, Camera Style:
40 mm voigtländer snapshot skopar, Time: cherry blossoms at full spring bloom, Lighting:
warm practical practical sunrise, Quality: final boss of images
```

### Verification of the image (not just an API claim)

```
/opt/dev/MeaGen/prompter/.ai/images/meagen_00001_.png
  size    : 542,819 bytes
  file    : PNG image data, 768 x 432, 8-bit/color RGB, non-interlaced
  PIL     : PNG valid, size (768, 432), mode RGB
  sha256  : d2899d61b0e0e95c845b20925eb2950808d8c4cb...
```

`/history/<id>` showed `status_str: success`, `completed: true`, node `10`
`SaveImage` → `meagen_00001_.png` (768×432). ComfyUI queue empty afterwards.

## 7. How your local assistant runs this on ITS directory

```sh
cd <ITS_DIR>
# 0) read-only preflight (ports + loaded models); do NOT start anything unless told
ssh -o BatchMode=yes -o ConnectTimeout=5 nas@nas '~/remote_zimage.sh status'
# 1) if stopped AND the owner told you to start:
timeout 240 ~/dev/playground/scripts/nas-comfyui-start.sh
# 2) verify: status=running, /system_stats, /object_info values above
# 3) generate:
python3 /opt/dev/MeaGen/prompter/run_job.py --dir <ITS_DIR> --wait 1200 --graph auto
# 4) if it times out, DO NOT say done: resume the SAME prompt_id
python3 /opt/dev/MeaGen/prompter/run_job.py --resume <prompt_id> --dir <ITS_DIR> --wait 600
# 5) require: status=completed AND verified=True AND a real PNG on disk
```

Exit codes: `0` = verified completed, `1` = failed, `2` = timeout (job may still
be running — resume it, don't claim success).

## 8. Known / unresolved (left as-is, honest)

- `extractedIMHGEN/` is a **read-only, non-runnable** reference copy; its
  `workflows/txt2img-base.json` is a placeholder (`ckpt_name: model.safetensors`
  which is not on the server) — that's why `run_job.py` builds its own graph.
- `image.py` is a FastAPI module needing `app.core.*`; not standalone.
- `config/nas-comfy.profile.json` is empty; `prompter/prompter/` is a duplicate
  tree. Neither merged/deleted (avoid touching unfamiliar user work).
- `sdxl-nsfw` / `hunyuan3d` / `z-image-nsfw-turbo` generators are config-only or
  NSFW-tagged; only `z-image` was used here, with an **SFW** prompt.
- ComfyUI API: **no auth**, `--listen 0.0.0.0`. Keep it off untrusted LANs.
- `remote_zimage.sh` comments: CPU-only, ~1–3 min/image + ~16–17 GB cold start.
  Measured here: ~90 s/step on CPU.
