#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""selftest.py — 用可控的合成图验证 digitize.py 的恢复精度与 SVG 可编辑性。

这不是“评分”，只是本地回归：每张图都有已知真值，报告实际 RMSE。
运行：python scripts/selftest.py [--keep]
"""
from __future__ import annotations

import argparse
import contextlib
import csv
import io
import json
import math
import os
import shutil
import sys
import tempfile
from typing import Any, Callable, Dict, List, Tuple

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import digitize  # noqa: E402

BOX = (120, 60, 760, 560)
W, H = 900, 650


def _fmt(v: float) -> str:
    if v == 0:
        return "0"
    if abs(v) >= 1000 or abs(v) < 0.01:
        return f"{v:.3g}"
    return f"{v:g}"


def _px(box: Tuple[int, int, int, int], x: float, xmin: float, xmax: float,
        y: float, ymin: float, ymax: float, logy: bool = False) -> Tuple[float, float]:
    x0, y0, x1, y1 = box
    px = x0 + (x - xmin) / (xmax - xmin) * (x1 - x0)
    if logy:
        t = (math.log10(y) - math.log10(ymin)) / (math.log10(ymax) - math.log10(ymin))
    else:
        t = (y - ymin) / (ymax - ymin)
    py = y1 - t * (y1 - y0)
    return px, py


def _text(d: ImageDraw.ImageDraw, xy: Tuple[float, float], s: str, anchor: str = "l") -> None:
    tw = d.textlength(s)
    x, y = xy
    if anchor == "center":
        x -= tw / 2
    elif anchor == "right":
        x -= tw
    d.text((x, y), s, fill=(0, 0, 0))


def _axes(d: ImageDraw.ImageDraw, box: Tuple[int, int, int, int],
          xticks: List[float], yticks: List[float],
          xmin: float, xmax: float, ymin: float, ymax: float,
          frame: str = "full", logy: bool = False,
          xlabel: str = "", ylabel: str = "") -> None:
    x0, y0, x1, y1 = box
    for t in xticks:
        px, _ = _px(box, t, xmin, xmax, ymin, ymin, ymax, logy)
        d.line([(px, y0), (px, y1)], fill=(232, 232, 232), width=1)
    for t in yticks:
        _, py = _px(box, xmin, xmin, xmax, t, ymin, ymax, logy)
        d.line([(x0, py), (x1, py)], fill=(232, 232, 232), width=1)

    if frame == "full":
        d.rectangle([x0, y0, x1, y1], outline=(0, 0, 0), width=2)
    else:
        d.line([(x0, y0), (x0, y1)], fill=(0, 0, 0), width=2)
        d.line([(x0, y1), (x1, y1)], fill=(0, 0, 0), width=2)

    for t in xticks:
        px, _ = _px(box, t, xmin, xmax, ymin, ymin, ymax, logy)
        d.line([(px, y1), (px, y1 + 8)], fill=(0, 0, 0), width=2)
        _text(d, (px, y1 + 12), _fmt(t), "center")
    for t in yticks:
        _, py = _px(box, xmin, xmin, xmax, t, ymin, ymax, logy)
        d.line([(x0 - 8, py), (x0, py)], fill=(0, 0, 0), width=2)
        _text(d, (x0 - 12, py - 4), _fmt(t), "right")
    if xlabel:
        _text(d, ((x0 + x1) / 2, y1 + 34), xlabel, "center")
    if ylabel:
        _text(d, (18, (y0 + y1) / 2), ylabel)


def _draw_line(d: ImageDraw.ImageDraw, box: Tuple[int, int, int, int],
               xs: List[float], ys: List[float], color: Tuple[int, int, int],
               xmin: float, xmax: float, ymin: float, ymax: float,
               logy: bool = False, width: int = 3) -> None:
    pts = [_px(box, x, xmin, xmax, y, ymin, ymax, logy) for x, y in zip(xs, ys)]
    d.line(pts, fill=color, width=width, joint="curve")


def _case_line(path: str, frame: str = "full", logy: bool = False) -> Dict[str, Any]:
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    if logy:
        xmin, xmax, ymin, ymax = 0.0, 10.0, 1.0, 1000.0
        xticks = [0, 2, 4, 6, 8, 10]
        yticks = [1, 10, 100, 1000]
        xs = [i / 20 * 10 for i in range(21)]
        ys = [10 ** (1 + 2 * x / 10) for x in xs]
        series = [(xs, ys, (31, 119, 180), "A")]
        meta_y = {"min": 1, "max": 1000, "scale": "log", "label": "Rate", "unit": "1/s",
                  "ticks": yticks}
    else:
        xmin, xmax, ymin, ymax = 0.0, 10.0, 0.0, 100.0
        xticks = [0, 2, 4, 6, 8, 10]
        yticks = [0, 20, 40, 60, 80, 100]
        xs = [i / 20 * 10 for i in range(21)]
        series = [
            (xs, [10 + 8 * x for x in xs], (31, 119, 180), "A"),
            (xs, [90 - 6 * x for x in xs], (214, 39, 40), "B"),
        ]
        meta_y = {"min": 0, "max": 100, "label": "Signal", "unit": "mV", "ticks": yticks}

    _axes(d, BOX, xticks, yticks, xmin, xmax, ymin, ymax, frame=frame, logy=logy,
          xlabel="Time (s)", ylabel="Signal")
    for xs_, ys_, color, _ in series:
        _draw_line(d, BOX, xs_, ys_, color, xmin, xmax, ymin, ymax, logy=logy)
    img.save(path)

    meta = {
        "case_id": "syn-log" if logy else "syn-linear",
        "x": {"min": 0, "max": 10, "label": "Time", "unit": "s", "ticks": xticks},
        "y": meta_y,
        "series": [{"name": name, "color": "#%02x%02x%02x" % color, "type": "line"}
                   for _, _, color, name in series],
    }
    return {"meta": meta, "series": [(name, xs_, ys_) for xs_, ys_, _, name in series],
            "logy": logy, "frame": frame, "xmin": xmin, "xmax": xmax,
            "ymin": ymin, "ymax": ymax}


def _case_bar(path: str) -> Dict[str, Any]:
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    xmin, xmax, ymin, ymax = 0.5, 4.5, 0.0, 10.0
    xticks = [1, 2, 3, 4]
    yticks = [0, 2, 4, 6, 8, 10]
    _axes(d, BOX, xticks, yticks, xmin, xmax, ymin, ymax, frame="full",
          xlabel="Sample", ylabel="Value")

    data = {
        "A": ([3, 6, 4, 8], (31, 119, 180)),
        "B": ([2, 5, 7, 3], (255, 127, 14)),
    }
    for name, (heights, color) in data.items():
        offset = -0.2 if name == "A" else 0.2
        for cat, h in zip([1, 2, 3, 4], heights):
            x_left, _ = _px(BOX, cat + offset - 0.16, xmin, xmax, 0, ymin, ymax)
            x_right, _ = _px(BOX, cat + offset + 0.16, xmin, xmax, 0, ymin, ymax)
            _, y_top = _px(BOX, cat, xmin, xmax, h, ymin, ymax)
            _, y_base = _px(BOX, cat, xmin, xmax, 0, ymin, ymax)
            d.rectangle([x_left, y_top, x_right, y_base], fill=color)
    img.save(path)

    meta = {
        "case_id": "syn-bars",
        "x": {"min": 0.5, "max": 4.5, "label": "Sample", "ticks": xticks},
        "y": {"min": 0, "max": 10, "label": "Value", "ticks": yticks},
        "series": [{"name": "A", "color": "#1f77b4", "type": "bar"},
                   {"name": "B", "color": "#ff7f0e", "type": "bar"}],
    }
    return {"meta": meta,
            "bars": {"A": (None, data["A"][0]), "B": (None, data["B"][0])},
            "categories": [1, 2, 3, 4]}


def _read_csv(path: str) -> Dict[str, List[Tuple[float, float]]]:
    out: Dict[str, List[Tuple[float, float]]] = {}
    with open(path, "r", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                out.setdefault(row["series"], []).append((float(row["x"]), float(row["y"])))
            except (KeyError, TypeError, ValueError):
                continue
    for k in out:
        out[k].sort()
    return out


def _rmse_line(got: List[Tuple[float, float]], xs_true: List[float],
               ys_true: List[float], logy: bool) -> float:
    if len(got) < 5:
        return float("inf")
    gx = [p[0] for p in got]
    gy = [p[1] for p in got]
    errs = []
    for x, y in zip(xs_true, ys_true):
        if x < min(gx) or x > max(gx):
            continue
        pred = float(interp(x, gx, gy))
        if logy:
            if pred <= 0 or y <= 0:
                continue
            errs.append((math.log10(pred) - math.log10(y)) ** 2)
        else:
            errs.append((pred - y) ** 2)
    if not errs:
        return float("inf")
    return math.sqrt(sum(errs) / len(errs))


def interp(x: float, xs: List[float], ys: List[float]) -> float:
    """简单线性插值（不引入 numpy 依赖给测试报告）。"""
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    lo, hi = 0, len(xs) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if xs[mid] <= x:
            lo = mid
        else:
            hi = mid
    t = (x - xs[lo]) / (xs[hi] - xs[lo])
    return ys[lo] + t * (ys[hi] - ys[lo])


def _run_case(name: str, img_path: str, meta: Dict[str, Any], outdir: str,
              keep: bool) -> Dict[str, Any]:
    meta_path = os.path.join(outdir, "meta.json")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    out = os.path.join(outdir, "out")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = digitize.main([img_path, meta_path, out])
    csv_path = os.path.join(out, "data.csv")
    svg_path = os.path.join(out, "figure.svg")
    res_path = os.path.join(out, "result.json")
    svg = open(svg_path, encoding="utf-8").read() if os.path.exists(svg_path) else ""
    result = json.load(open(res_path, encoding="utf-8")) if os.path.exists(res_path) else {}
    return {"name": name, "code": code, "csv": _read_csv(csv_path) if os.path.exists(csv_path) else {},
            "svg": svg, "result": result, "stdout": buf.getvalue()}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()

    root = tempfile.mkdtemp(prefix="curve-selftest-")
    reports = []
    try:
        cases = [
            ("linear_full", _case_line, {"frame": "full", "logy": False}),
            ("log_full", _case_line, {"frame": "full", "logy": True}),
            ("bars_full", _case_bar, {}),
            ("linear_lb", _case_line, {"frame": "lb", "logy": False}),
        ]
        for name, builder, kwargs in cases:
            case_dir = os.path.join(root, name)
            os.makedirs(case_dir, exist_ok=True)
            img_path = os.path.join(case_dir, "figure.png")
            spec = builder(img_path, **kwargs)
            run = _run_case(name, img_path, spec["meta"], case_dir, args.keep)

            row: Dict[str, Any] = {"case": name, "exit": run["code"]}
            if name in ("linear_full", "log_full", "linear_lb"):
                rmses = []
                for sname, xs, ys in spec["series"]:
                    got = run["csv"].get(sname, [])
                    rmses.append(_rmse_line(got, xs, ys, spec["logy"]))
                row["rmse"] = [round(r, 4) for r in rmses]
                row["pass"] = all(r < (0.05 if spec["logy"] else 2.0) for r in rmses)
                row["unit"] = "log10" if spec["logy"] else "data"
            else:
                errs = []
                cats = spec["categories"]
                for sname, (_, heights) in spec["bars"].items():
                    got = run["csv"].get(sname, [])
                    for cat, h in zip(cats, heights):
                        if not got:
                            errs.append(99.0)
                            continue
                        nearest = min(got, key=lambda p: abs(p[0] - cat))
                        errs.append(abs(nearest[1] - h))
                row["rmse"] = [round(math.sqrt(sum(e * e for e in errs) / max(1, len(errs))), 4)]
                row["pass"] = row["rmse"][0] < 0.5
                row["unit"] = "bar value"

            svg_ok = ("<text" in run["svg"] and "<image" not in run["svg"]
                      and ("<polyline" in run["svg"] or "<rect" in run["svg"]))
            row["svg_editable"] = svg_ok
            row["result_status"] = (run["result"].get("status") if run["result"] else None)
            row["pass"] = bool(row["pass"] and svg_ok and run["code"] in (0, 3))
            reports.append(row)

        print(f"{'case':14s} {'rmse':22s} {'unit':10s} {'svg':5s} {'exit':4s} pass")
        for r in reports:
            print(f"{r['case']:14s} {str(r['rmse']):22s} {r['unit']:10s} "
                  f"{str(r['svg_editable']):5s} {r['exit']:<4} {r['pass']}")
        ok = all(r["pass"] for r in reports)
        print("\nSELFTEST", "PASS" if ok else "FAIL")
        print(json.dumps([{k: r[k] for k in ("case", "rmse", "unit", "svg_editable", "pass")}
                          for r in reports], ensure_ascii=False))
        return 0 if ok else 1
    finally:
        if args.keep:
            print("kept:", root)
        else:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
