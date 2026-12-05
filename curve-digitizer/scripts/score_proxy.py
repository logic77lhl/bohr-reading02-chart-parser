#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""score_proxy.py — 本地自检分（不是平台分）。

把输出拆成 5 个维度，给出 0–100 的代理分和明细：
  contract     20  文件/表头/SVG 可编辑性/result 契约
  extraction   45  每个系列的自洽分 fit（提取线是否落在颜色像素上）
  coverage     15  恢复出的系列数量
  calibration  10  轴标定置信度
  sanity       10  数据有限、x 单调、y 在轴范围内

用途：平台出分后，用这里的明细判断扣分方向。
"""
from __future__ import annotations

import csv
import json
import math
import os
import re
import sys
from typing import Any, Dict, List


def _read_csv(path: str):
    rows: List[tuple] = []
    series: Dict[str, List[tuple]] = {}
    header = None
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            header = next(reader, None)
            for r in reader:
                if len(r) != 3:
                    continue
                try:
                    x, y = float(r[1]), float(r[2])
                except ValueError:
                    continue
                rows.append((r[0], x, y))
                series.setdefault(r[0], []).append((x, y))
    except FileNotFoundError:
        pass
    return header, rows, series


def main(outdir: str) -> int:
    problems: List[str] = []
    detail: Dict[str, Any] = {}

    # ---------- contract ----------
    contract = 0.0
    header, rows, series = _read_csv(os.path.join(outdir, "data.csv"))
    if header == ["series", "x", "y"] and rows:
        contract += 6
    else:
        problems.append("data.csv header/rows")

    svg = ""
    p = os.path.join(outdir, "figure.svg")
    if os.path.exists(p):
        svg = open(p, "r", encoding="utf-8").read()
        if "<svg" in svg:
            contract += 2
        if "<text" in svg:
            contract += 3
        if "<image" not in svg and "data:image" not in svg:
            contract += 2
        if re.search(r"<(polyline|path|rect|line)\b", svg):
            contract += 1
        else:
            problems.append("figure.svg no vector object")
    else:
        problems.append("figure.svg missing")

    res = None
    p = os.path.join(outdir, "result.json")
    if os.path.exists(p):
        try:
            res = json.load(open(p, "r", encoding="utf-8"))
        except Exception:
            res = None
    if isinstance(res, dict):
        if res.get("status") in ("answered", "partial", "insufficient_evidence", "input_error"):
            contract += 2
        if isinstance(res.get("result"), dict):
            contract += 2
        if isinstance(res.get("uncertainties"), list):
            contract += 2
    else:
        problems.append("result.json missing/invalid")

    # ---------- diagnostics ----------
    diag: Dict[str, Any] = {}
    p = os.path.join(outdir, "diagnostics.json")
    if os.path.exists(p):
        try:
            diag = json.load(open(p, "r", encoding="utf-8"))
        except Exception:
            diag = {}

    fits = [float(s.get("fit") or 0.0) for s in diag.get("series", []) if s.get("fit") is not None]
    if not fits:
        fits = [float(s.get("confidence") or 0.0) for s in (res or {}).get("result", {}).get("series", [])]
    extraction = 45.0 * (sum(fits) / len(fits)) if fits else 0.0

    n_series = len(series)
    coverage = 15.0 if n_series > 0 else 0.0
    if n_series > 0:
        coverage *= min(1.0, n_series / max(1, len(diag.get("series", []))))

    ax = diag.get("axes", {})
    confs = [float(ax.get(k, {}).get("confidence") or 0.0) for k in ("x", "y") if ax.get(k)]
    calibration = 10.0 * (sum(confs) / len(confs)) if confs else 0.0

    # ---------- sanity ----------
    sanity = 0.0
    if rows:
        sanity += 3
    if rows and all(math.isfinite(x) and math.isfinite(y) for _, x, y in rows):
        sanity += 3
    mono = 0
    for name, pts in series.items():
        xs = [x for x, _ in pts]
        if len(xs) >= 3 and (all(b >= a - 1e-9 for a, b in zip(xs, xs[1:]))
                             or all(b <= a + 1e-9 for a, b in zip(xs, xs[1:]))):
            mono += 1
    if series and mono == len(series):
        sanity += 2
    ymin = ax.get("y", {}).get("min")
    ymax = ax.get("y", {}).get("max")
    if rows and ymin is not None and ymax is not None and ymax > ymin:
        pad = 0.05 * (ymax - ymin)
        if all(ymin - pad <= y <= ymax + pad for _, _, y in rows):
            sanity += 2

    total = round(contract + extraction + coverage + calibration + sanity, 1)
    report = {
        "score": total,
        "breakdown": {
            "contract": round(contract, 1),
            "extraction": round(extraction, 1),
            "coverage": round(coverage, 1),
            "calibration": round(calibration, 1),
            "sanity": round(sanity, 1),
        },
        "series_fit": [round(f, 3) for f in fits],
        "rows": len(rows),
        "problems": problems,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if total >= 60 else 1


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("usage: score_proxy.py <outdir>")
        sys.exit(2)
    sys.exit(main(sys.argv[1]))
