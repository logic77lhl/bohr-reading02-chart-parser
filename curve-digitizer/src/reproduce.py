#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ARM entrypoint wrapper.

The challenge's fixed runtime call is:

    digitize.py <image> <meta.json> <outdir>

This wrapper keeps the generic ARM entrypoint (src/reproduce.py) valid and
forwards argv to the same implementation. With no argv it tries to read the
case manifest at /input/case.json (several organizer schemas), then falls back
to scanning /input for an image + meta.json. If no meta exists it passes an
empty path so the CLI auto-detects axes/colors and still writes all outputs.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(SKILL_ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from digitize import main  # noqa: E402

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp")


def _pick_paths(case):
    image = case.get("image") or case.get("image_path") or case.get("figure")
    meta = case.get("meta") or case.get("meta_path") or case.get("meta_json")
    out = (case.get("out") or case.get("output") or case.get("output_root")
           or case.get("output_dir") or "/app/output")

    files = case.get("input_files")
    if isinstance(files, list):
        for item in files:
            p = item.get("path") if isinstance(item, dict) else str(item)
            if not isinstance(p, str):
                continue
            low = p.lower()
            if image is None and low.endswith(IMAGE_EXT):
                image = p
            if meta is None and ("meta" in low and low.endswith(".json")):
                meta = p
    return image, meta, out


def _from_case_json():
    candidates = ["/input/case.json",
                  os.path.join(SKILL_ROOT, "case.json"),
                  "/input/task.json"]
    for path in candidates:
        if not os.path.exists(path):
            continue
        try:
            case = json.load(open(path, "r", encoding="utf-8-sig"))
        except Exception:
            continue
        if not isinstance(case, dict):
            continue
        image, meta, out = _pick_paths(case)
        if image:
            return [str(image), str(meta) if meta else "", str(out)]
    return None


def _scan_input():
    root = "/input"
    if not os.path.isdir(root):
        return None
    image = meta = None
    for name in sorted(os.listdir(root)):
        p = os.path.join(root, name)
        low = name.lower()
        if os.path.isfile(p) and low.endswith(IMAGE_EXT) and image is None:
            image = p
        if os.path.isfile(p) and "meta" in low and low.endswith(".json") and meta is None:
            meta = p
    if image:
        return [image, meta or "", "/app/output"]
    return None


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        args = _from_case_json() or _scan_input()
    if not args:
        print("usage: src/reproduce.py <image> <meta.json> <outdir>", file=sys.stderr)
        sys.exit(2)
    sys.exit(main(args))
