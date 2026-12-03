#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Merged 12-column random prompt generator (standalone, no ComfyUI needed).

Sources merged here:
  - PromptGenerator12Columns/prompt_generator_12_columns_prefilled.py
    (PRESET_DATA: 12 columns x ~100 fields each, DemonNCoding, SFW)
  - PromptGenerator12Columns/README.md (column titles)
  - 12-Columns-Random-Image-Prompt-Generator-HTML/12ColumnsPromptGeneratorNormal.html
    (browser random-picker layout; SFW variant chosen)

Usage:
  python3 prompt_gen.py --seed 42 --json
  python3 prompt_gen.py --columns 6 --always "masterpiece, 8k"

The original ComfyUI custom node (PromptGenerator12Columns_Prefilled) is
unchanged and still usable inside ComfyUI; this is the headless equivalent for
scripts/agents.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "PromptGenerator12Columns" / "prompt_generator_12_columns_prefilled.py"

TITLES = [
    "Subject", "Action", "Setting", "Style", "Mood", "Colors",
    "Composition", "Details", "Camera Style", "Time", "Lighting", "Quality",
]


def load_preset_data() -> dict[int, list[str]]:
    """Load PRESET_DATA from the original ComfyUI node file (no imports of ComfyUI)."""
    spec = importlib.util.spec_from_file_location("pg12_prefilled", SOURCE)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {SOURCE}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    raw = module.PromptGenerator12Columns_Prefilled.PRESET_DATA
    return {
        col: [line.strip() for line in text.splitlines() if line.strip()]
        for col, text in sorted(raw.items())
    }


def generate(seed: int | None = None, columns: int = 12,
             titles: bool = True, always: str = "") -> dict:
    rng = random.Random(seed)
    data = load_preset_data()
    picked: list[dict] = []
    for col in sorted(data)[:max(1, min(columns, 12))]:
        items = data[col]
        if not items:
            continue
        value = rng.choice(items)
        picked.append({
            "column": col,
            "title": TITLES[col - 1] if col <= len(TITLES) else f"Column_{col}",
            "field_count": len(items),
            "value": value,
        })
    parts = [f"{p['title']}: {p['value']}" if titles else p["value"] for p in picked]
    if always.strip():
        parts.append(always.strip())
    return {
        "source": str(SOURCE),
        "variant": "SFW (prefilled)",
        "seed": seed,
        "columns_used": len(picked),
        "total_fields_available": sum(len(v) for v in data.values()),
        "selected_fields": picked,
        "prompt": ", ".join(parts),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="12-column random prompt generator")
    ap.add_argument("--seed", type=int, default=None, help="reproducible seed")
    ap.add_argument("--columns", type=int, default=12, help="how many of the 12 columns to use")
    ap.add_argument("--no-titles", action="store_true", help="omit 'Title:' prefixes")
    ap.add_argument("--always", default="", help="always_add block appended to prompt")
    ap.add_argument("--json", action="store_true", help="emit JSON")
    args = ap.parse_args()

    result = generate(args.seed, args.columns, not args.no_titles, args.always)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(result["prompt"])
        print(f"[seed={result['seed']} columns={result['columns_used']} "
              f"fields_available={result['total_fields_available']}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
