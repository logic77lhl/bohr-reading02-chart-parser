#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ARM entrypoint wrapper.

The challenge's fixed runtime call is:

    digitize.py <image> <meta.json> <outdir>

This wrapper keeps the generic ARM entrypoint (src/reproduce.py) valid and
forwards argv to the same implementation. With no argv it falls back to
/input/case.json when present; otherwise it prints usage and exits 2.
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


def _from_case_json():
    for path in ("/input/case.json", os.path.join(SKILL_ROOT, "case.json")):
        if not os.path.exists(path):
            continue
        try:
            case = json.load(open(path, "r", encoding="utf-8"))
        except Exception:
            continue
        image = case.get("image") or case.get("image_path")
        meta = case.get("meta") or case.get("meta_path") or case.get("meta_json")
        out = case.get("out") or case.get("output") or "/app/output"
        if image and meta:
            return [str(image), str(meta), str(out)]
    return None


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        args = _from_case_json()
    if not args:
        print("usage: src/reproduce.py <image> <meta.json> <outdir>", file=sys.stderr)
        sys.exit(2)
    sys.exit(main(args))
