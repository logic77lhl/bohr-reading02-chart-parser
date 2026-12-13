#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Minimal line/bar digitizer for Research Reading 02.

Usage:
    python scripts/digitize.py <image> <out_dir> --xticks "0:62,40:755" --yticks "0:555,100:55" [--tol 40] [--plot-box x0,y0,x1,y1]

Ticks are value:pixel pairs the Agent reads from the image (>=2 per axis).
Outputs data.csv (series,x,y) + a short summary on stdout.
"""
import argparse
import csv
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image


def _parse_ticks(s):
    out = []
    for part in s.split(","):
        v, p = part.split(":")
        out.append((float(v), float(p)))
    if len(out) < 2:
        raise ValueError("need >=2 ticks value:pixel")
    return out


def _fit(ticks):
    vs = np.array([t[0] for t in ticks], float)
    ps = np.array([t[1] for t in ticks], float)
    A = np.vstack([ps, np.ones_like(ps)]).T
    a, b = np.linalg.lstsq(A, vs, rcond=None)[0]
    return float(a), float(b)


def _dominant_colors(img, k=8, tol=40):
    flat = img.reshape(-1, 3)
    mx = flat.max(1); mn = flat.min(1)
    sat = mx - mn
    colored = flat[(sat > tol) & (mx > 60)]
    if len(colored) == 0:
        return []
    q = (colored // 16 * 16).astype(int)
    uniq, counts = np.unique(q, axis=0, return_counts=True)
    order = np.argsort(-counts)
    return [uniq[i].astype(float).tolist() for i in order[:k] if counts[i] > 200]


def digitize(image_path, xticks, yticks, tol=40, plot_box=None, max_series=4):
    img = np.asarray(Image.open(image_path).convert("RGB"), dtype=float)
    H, W, _ = img.shape
    ax, bx = _fit(xticks)
    ay, by = _fit(yticks)
    if plot_box:
        x0, y0, x1, y1 = [float(v) for v in plot_box.split(",")]
    else:
        x0, y0, x1, y1 = 0, 0, W - 1, H - 1
    cols = _dominant_colors(img, tol=tol)
    series = []
    for c in cols:
        cc = np.array(c, float)
        d = np.sqrt(((img - cc) ** 2).sum(2))
        mask = d < tol
        # keep only inside plot box
        mask[: int(y0), :] = False
        mask[int(y1) + 1:, :] = False
        mask[:, : int(x0)] = False
        mask[:, int(x1) + 1:] = False
        if mask.sum() < 30:
            continue
        pts = []
        for px in range(int(x0), int(x1) + 1):
            ys = np.where(mask[:, px])[0]
            if ys.size:
                py = float(np.median(ys))
                pts.append((round(ax * px + bx, 5), round(ay * py + by, 5)))
        if len(pts) >= 8:
            hexi = "#%02x%02x%02x" % tuple(int(round(v)) for v in cc)
            series.append({"color": hexi, "points": pts})
        if len(series) >= max_series:
            break
    return series


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("out_dir")
    ap.add_argument("--xticks", required=True)
    ap.add_argument("--yticks", required=True)
    ap.add_argument("--tol", type=float, default=40)
    ap.add_argument("--plot-box", default=None)
    args = ap.parse_args()

    series = digitize(args.image, _parse_ticks(args.xticks), _parse_ticks(args.yticks),
                      tol=args.tol, plot_box=args.plot_box)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "data.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["series", "x", "y"])
        for si, s in enumerate(series):
            for (x, y) in s["points"]:
                w.writerow([si, x, y])
    summary = {
        "image": str(args.image),
        "n_series": len(series),
        "series": [{"color": s["color"], "n": len(s["points"]),
                    "x": [s["points"][0][0], s["points"][-1][0]],
                    "y": [min(p[1] for p in s["points"]), max(p[1] for p in s["points"])]}
                   for s in series],
    }
    (out / "figure_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
