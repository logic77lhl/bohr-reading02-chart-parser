# -*- coding: utf-8 -*-
"""selftest.py — 合成图已知真值回归测试。

生成折线/对数/柱状/多子图/光谱五类图，写入精确标定，跑完整 pipeline，
再用 CSV 与真值对表，输出中位绝对误差、覆盖率、断档统计。

用法：
  python3 selftest.py --work /tmp/c2d-selftest --out /tmp/c2d-selftest-out
"""
from __future__ import annotations

import csv
import json
import math
import os
import shutil
import sys
from typing import Any, Dict, List, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

try:
    from PIL import Image, ImageDraw  # type: ignore
except Exception:
    Image = None
    ImageDraw = None

import chart_core as cc
import pipeline as pl


# ---------------------------------------------------------------- drawing helpers
def _canvas(w=800, h=600):
    im = Image.new("RGB", (w, h), "white")
    return im, ImageDraw.Draw(im)


def _axes(dr, w, h, left=90, right=760, top=60, bottom=540,
          xticks=None, yticks=None, xlabels=None, ylabels=None):
    dr.line([(left, bottom), (right, bottom)], fill="black", width=2)
    dr.line([(left, top), (left, bottom)], fill="black", width=2)
    # ticks
    for i, x in enumerate(xticks or []):
        dr.line([(x, bottom), (x, bottom + 8)], fill="black", width=2)
        if xlabels and i < len(xlabels):
            dr.text((x - 8, bottom + 12), str(xlabels[i]), fill="black")
    for i, y in enumerate(yticks or []):
        dr.line([(left - 8, y), (left, y)], fill="black", width=2)
        if ylabels and i < len(ylabels):
            dr.text((left - 40, y - 6), str(ylabels[i]), fill="black")


def _map(x, x0, x1, px0, px1):
    return px0 + (x - x0) / (x1 - x0) * (px1 - px0)


def _mapy(y, y0, y1, py0, py1):
    # py0 bottom, py1 top
    return py0 + (y - y0) / (y1 - y0) * (py1 - py0)


def make_line(path: str) -> Dict[str, Any]:
    w, h = 800, 600
    left, right, top, bottom = 90, 760, 60, 540
    x0, x1, y0, y1 = 0.0, 40.0, 0.0, 100.0
    im, dr = _canvas(w, h)
    xt = [_map(v, x0, x1, left, right) for v in [0, 10, 20, 30, 40]]
    yt = [_mapy(v, y0, y1, bottom, top) for v in [0, 20, 40, 60, 80, 100]]
    _axes(dr, w, h, left, right, top, bottom, xt, yt,
          ["0", "10", "20", "30", "40"], ["0", "20", "40", "60", "80", "100"])
    truth = {"control": [], "treated": []}
    for name, color, tau in [("control", (31, 119, 180), 8.0), ("treated", (214, 39, 40), 4.0)]:
        pts = []
        for i in range(401):
            x = x0 + (x1 - x0) * i / 400
            y = 100 * math.exp(-x / tau)
            px = _map(x, x0, x1, left, right)
            py = _mapy(y, y0, y1, bottom, top)
            pts.append((px, py))
            truth[name].append((x, y))
        dr.line(pts, fill=color, width=3)
    # legend
    dr.rectangle([600, 80, 750, 140], outline="black")
    dr.line([610, 100, 640, 100], fill=(31, 119, 180), width=4)
    dr.text((645, 92), "control", fill="black")
    dr.line([610, 122, 640, 122], fill=(214, 39, 40), width=4)
    dr.text((645, 114), "treated", fill="black")
    im.save(path)
    calib = {
        "x": {"px": [left, right], "val": [x0, x1], "log": False, "unit": "s"},
        "y": {"px": [bottom, top], "val": [y0, y1], "log": False, "unit": "A"},
        "series": {
            "control": {"mode": "color", "rgb": [31, 119, 180], "tol": 45, "label": "control"},
            "treated": {"mode": "color", "rgb": [214, 39, 40], "tol": 45, "label": "treated"},
        },
    }
    return {"image": path, "truth": truth, "calib": calib, "kind": "line",
            "x_range": [x0, x1], "y_range": [y0, y1]}


def make_log(path: str) -> Dict[str, Any]:
    w, h = 800, 600
    left, right, top, bottom = 100, 750, 60, 530
    x0, x1 = 1e-1, 1e3
    y0, y1 = 1e-2, 1e2
    im, dr = _canvas(w, h)
    xt = [_map(math.log10(v), math.log10(x0), math.log10(x1), left, right) for v in [1e-1, 1, 10, 100, 1000]]
    yt = [_mapy(math.log10(v), math.log10(y0), math.log10(y1), bottom, top) for v in [1e-2, 1e-1, 1, 10, 100]]
    _axes(dr, w, h, left, right, top, bottom, xt, yt,
          ["1e-1", "1", "10", "100", "1000"], ["1e-2", "1e-1", "1", "10", "100"])
    truth = {"power": []}
    pts = []
    for i in range(301):
        lx = math.log10(x0) + (math.log10(x1) - math.log10(x0)) * i / 300
        x = 10 ** lx
        y = 0.5 * x ** 0.75
        px = _map(lx, math.log10(x0), math.log10(x1), left, right)
        py = _mapy(math.log10(y), math.log10(y0), math.log10(y1), bottom, top)
        pts.append((px, py))
        truth["power"].append((x, y))
    dr.line(pts, fill=(0, 128, 0), width=3)
    im.save(path)
    calib = {
        "x": {"px": [left, right], "val": [x0, x1], "log": True, "unit": "x"},
        "y": {"px": [bottom, top], "val": [y0, y1], "log": True, "unit": "y"},
        "series": {"power": {"mode": "color", "rgb": [0, 128, 0], "tol": 45}},
    }
    return {"image": path, "truth": truth, "calib": calib, "kind": "log",
            "x_range": [x0, x1], "y_range": [y0, y1]}


def make_bar(path: str) -> Dict[str, Any]:
    w, h = 800, 600
    left, right, top, bottom = 100, 750, 70, 530
    y0, y1 = 0.0, 10.0
    im, dr = _canvas(w, h)
    yt = [_mapy(v, y0, y1, bottom, top) for v in [0, 2, 4, 6, 8, 10]]
    _axes(dr, w, h, left, right, top, bottom, [], yt, [], ["0", "2", "4", "6", "8", "10"])
    vals = [3.2, 5.1, 4.0, 7.3, 6.2]
    errs = [0.4, 0.6, 0.3, 0.5, 0.4]
    truth = {"bars": []}
    bw = 50
    for i, (v, e) in enumerate(zip(vals, errs)):
        cx = left + 70 + i * 120
        x0 = cx - bw // 2
        x1 = cx + bw // 2
        ytop = _mapy(v, y0, y1, bottom, top)
        dr.rectangle([x0, ytop, x1, bottom], fill=(100, 100, 200))
        # error bar
        ytop_e = _mapy(v + e, y0, y1, bottom, top)
        dr.line([(cx, ytop), (cx, ytop_e)], fill="black", width=2)
        dr.line([(cx - 12, ytop_e), (cx + 12, ytop_e)], fill="black", width=2)
        truth["bars"].append({"x": cx, "value": v, "error": e})
    im.save(path)
    calib = {
        "x": {"px": [left, right], "val": [0, 5], "log": False, "unit": "category"},
        "y": {"px": [bottom, top], "val": [y0, y1], "log": False, "unit": "response"},
        "series": {"bars": {"mode": "color", "rgb": [100, 100, 200], "tol": 45}},
    }
    return {"image": path, "truth": truth, "calib": calib, "kind": "bar",
            "x_range": [0, 5], "y_range": [y0, y1]}


def make_multi(path: str) -> Dict[str, Any]:
    w, h = 1000, 500
    im, dr = _canvas(w, h)
    # panel a: line
    la, ra, ta, ba = 80, 460, 50, 430
    _axes(dr, w, h, la, ra, ta, ba, [la, (la + ra) // 2, ra], [ba, (ba + ta) // 2, ta], ["0", "5", "10"], ["0", "5", "10"])
    pts = []
    for i in range(101):
        x = 10 * i / 100
        y = 5 + 3 * math.sin(x)
        pts.append((_map(x, 0, 10, la, ra), _mapy(y, 0, 10, ba, ta)))
    dr.line(pts, fill=(200, 50, 50), width=3)
    dr.text((la, 20), "(a)", fill="black")
    # panel b: bars
    lb, rb, tb, bb = 560, 940, 50, 430
    _axes(dr, w, h, lb, rb, tb, bb, [], [_mapy(v, 0, 10, bb, tb) for v in [0, 5, 10]], [], ["0", "5", "10"])
    for i, v in enumerate([3, 6, 4]):
        cx = lb + 60 + i * 100
        dr.rectangle([cx - 25, _mapy(v, 0, 10, bb, tb), cx + 25, bb], fill=(50, 150, 100))
    dr.text((lb, 20), "(b)", fill="black")
    im.save(path)
    calib = {
        "x": {"px": [la, ra], "val": [0, 10], "log": False, "unit": "x"},
        "y": {"px": [ba, ta], "val": [0, 10], "log": False, "unit": "y"},
        "series": {"line": {"mode": "color", "rgb": [200, 50, 50], "tol": 45}},
    }
    return {"image": path, "truth": {}, "calib": calib, "kind": "multi",
            "x_range": [0, 10], "y_range": [0, 10]}


def make_spectrum(path: str) -> Dict[str, Any]:
    w, h = 900, 500
    left, right, top, bottom = 90, 850, 60, 440
    x0, x1, y0, y1 = 400.0, 1800.0, 0.0, 1.0
    im, dr = _canvas(w, h)
    xt = [_map(v, x0, x1, left, right) for v in [400, 800, 1200, 1600]]
    yt = [_mapy(v, y0, y1, bottom, top) for v in [0, 0.25, 0.5, 0.75, 1.0]]
    _axes(dr, w, h, left, right, top, bottom, xt, yt,
          ["400", "800", "1200", "1600"], ["0", "0.25", "0.5", "0.75", "1"])
    peaks = [(532.0, 0.9, 18.0), (910.0, 0.6, 30.0), (1340.0, 0.75, 22.0)]
    pts = []
    truth = {"peaks": []}
    for i in range(901):
        x = x0 + (x1 - x0) * i / 900
        y = 0.03 + 0.02 * math.sin(x / 50)
        for pos, amp, width in peaks:
            y += amp * math.exp(-0.5 * ((x - pos) / width) ** 2)
        px = _map(x, x0, x1, left, right)
        py = _mapy(y, y0, y1, bottom, top)
        pts.append((px, py))
        if i % 5 == 0:
            truth["peaks"].append((x, y))
    dr.line(pts, fill=(120, 0, 160), width=3)
    im.save(path)
    calib = {
        "x": {"px": [left, right], "val": [x0, x1], "log": False, "unit": "cm^-1"},
        "y": {"px": [bottom, top], "val": [y0, y1], "log": False, "unit": "intensity"},
        "series": {"spectrum": {"mode": "color", "rgb": [120, 0, 160], "tol": 45}},
    }
    return {"image": path, "truth": truth, "calib": calib, "kind": "spectrum",
            "x_range": [x0, x1], "y_range": [y0, y1], "true_peaks": [p[0] for p in peaks]}


# ---------------------------------------------------------------- evaluation
def _read_csv(path: str) -> List[Dict[str, float]]:
    with open(path, "r", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def _median(vals: List[float]) -> float:
    if not vals:
        return float("nan")
    s = sorted(vals)
    return s[len(s) // 2]


def evaluate_line(case: Dict[str, Any], out_dir: str) -> Dict[str, Any]:
    truth = case["truth"]
    rows = {}
    for name in truth:
        p = os.path.join(out_dir, "data", f"panel-a-{name}.csv")
        rows[name] = _read_csv(p) if os.path.exists(p) else []
    metrics = {}
    for name, tr in truth.items():
        rr = rows.get(name, [])
        if not rr:
            metrics[name] = {"n": 0, "median_abs_err": None}
            continue
        # interpolate truth at extracted x
        tx = [t[0] for t in tr]
        ty = [t[1] for t in tr]
        errs = []
        for r in rr:
            x = float(r["x"])
            # linear interp
            j = 0
            while j < len(tx) - 2 and tx[j + 1] < x:
                j += 1
            if tx[j + 1] == tx[j]:
                yt = ty[j]
            else:
                f = (x - tx[j]) / (tx[j + 1] - tx[j])
                yt = ty[j] + f * (ty[j + 1] - ty[j])
            errs.append(abs(float(r["y"]) - yt))
        metrics[name] = {"n": len(rr), "median_abs_err": _median(errs),
                         "max_abs_err": max(errs) if errs else None}
    return metrics


def evaluate_log(case: Dict[str, Any], out_dir: str) -> Dict[str, Any]:
    p = os.path.join(out_dir, "data", "panel-a-power.csv")
    rr = _read_csv(p) if os.path.exists(p) else []
    if not rr:
        return {"n": 0}
    errs = []
    for r in rr:
        x = float(r["x"])
        yt = 0.5 * x ** 0.75
        errs.append(abs(float(r["y"]) - yt) / max(yt, 1e-12))
    return {"n": len(rr), "median_rel_err": _median(errs), "max_rel_err": max(errs) if errs else None}


def evaluate_bar(case: Dict[str, Any], out_dir: str) -> Dict[str, Any]:
    p = os.path.join(out_dir, "data", "panel-a-bar-stats.csv")
    rr = _read_csv(p) if os.path.exists(p) else []
    truth = case.get("truth", {}).get("bars", [])
    matched = []
    for t in truth:
        nearest = None
        for r in rr:
            try:
                x = float(r.get("x_px", 0))
            except Exception:
                continue
            if nearest is None or abs(x - t["x"]) < abs(float(nearest.get("x_px", 0)) - t["x"]):
                nearest = r
        if nearest is not None:
            try:
                matched.append({"truth": t["value"], "found": float(nearest.get("mean", 0)),
                                "abs_err": abs(float(nearest.get("mean", 0)) - t["value"])})
            except Exception:
                pass
    return {"n": len(rr), "matched": matched[:10]}


def evaluate_spectrum(case: Dict[str, Any], out_dir: str) -> Dict[str, Any]:
    p = os.path.join(out_dir, "data", "panel-a-peaks.csv")
    rr = _read_csv(p) if os.path.exists(p) else []
    found = [float(r["x"]) for r in rr]
    true = case.get("true_peaks", [])
    matched = []
    for t in true:
        if found:
            nearest = min(found, key=lambda v: abs(v - t))
            matched.append({"true": t, "found": nearest, "abs_err": abs(nearest - t)})
    return {"n_peaks": len(found), "matched": matched}


def run_one(case: Dict[str, Any], work_root: str, out_root: str) -> Dict[str, Any]:
    name = os.path.splitext(os.path.basename(case["image"]))[0]
    work = os.path.join(work_root, name)
    out = os.path.join(out_root, name)
    os.makedirs(work, exist_ok=True)
    os.makedirs(out, exist_ok=True)
    # write calib override where pipeline looks: work/<image stem>/calib_override.json
    with open(os.path.join(work, "calib_override.json"), "w", encoding="utf-8") as f:
        json.dump(case["calib"], f, ensure_ascii=False, indent=2)
    case_json = os.path.join(work, "case.json")
    with open(case_json, "w", encoding="utf-8") as f:
        json.dump({"case_id": name, "task": f"selftest {case['kind']}",
                   "image": case["image"],
                   "output_contract": ["axes", "series", "trend", "evidence", "uncertainty"]}, f)
    res = pl.run(case_json, None, work, out)
    return {"case": case, "out": out, "result": res}


def main(argv: List[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", default="/tmp/c2d-selftest-work")
    ap.add_argument("--out", default="/tmp/c2d-selftest-out")
    ap.add_argument("--report", default=None)
    a = ap.parse_args(argv)
    if Image is None:
        print("Pillow required for selftest", file=sys.stderr)
        return 2
    os.makedirs(a.work, exist_ok=True)
    os.makedirs(a.out, exist_ok=True)
    cases = []
    for fn, maker in [("demo-line.png", make_line), ("demo-log.png", make_log),
                      ("demo-bar.png", make_bar), ("demo-multi.png", make_multi),
                      ("demo-spectrum.png", make_spectrum)]:
        p = os.path.join(a.work, fn)
        cases.append(maker(p))
    reports = []
    for case in cases:
        try:
            r = run_one(case, a.work, a.out)
            kind = case["kind"]
            if kind == "line":
                m = evaluate_line(case, r["out"])
            elif kind == "log":
                m = evaluate_log(case, r["out"])
            elif kind == "bar":
                m = evaluate_bar(case, r["out"])
            elif kind == "spectrum":
                m = evaluate_spectrum(case, r["out"])
            else:
                m = {"status": r["result"]["result"].get("status")}
            reports.append({"kind": kind, "image": case["image"], "metrics": m,
                            "status": r["result"]["result"].get("status")})
        except Exception as e:
            reports.append({"kind": case["kind"], "image": case["image"],
                            "error": f"{type(e).__name__}: {e}"})
    print(json.dumps(reports, ensure_ascii=False, indent=2))
    if a.report:
        with open(a.report, "w", encoding="utf-8") as f:
            f.write("# 合成图回归报告（示例，不是平台得分）\n\n")
            f.write("| 图型 | 图像 | 状态 | 指标 |\n|---|---|---|---|\n")
            for r in reports:
                f.write(f"| {r.get('kind')} | {os.path.basename(r.get('image',''))} | "
                        f"{r.get('status','error')} | `{json.dumps(r.get('metrics', r.get('error')), ensure_ascii=False)}` |\n")
            f.write("\n> 这些是合成图的已知真值回归，用于说明脚本精度与边界；"
                    "不是平台固定案例的得分。\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
