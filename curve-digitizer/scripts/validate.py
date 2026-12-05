#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""validate.py — 检查 digitize.py 的输出是否满足 S05 契约。

用法：python scripts/validate.py <输出目录>
退出码：0 通过；1 失败。
"""
from __future__ import annotations

import csv
import json
import math
import os
import re
import sys
from typing import Any, Dict, List


def _fail(problems: List[str], msg: str) -> None:
    problems.append(msg)


def main(argv: List[str]) -> int:
    if len(argv) < 1:
        print("usage: validate.py <outdir>")
        return 2
    out = argv[0]
    problems: List[str] = []
    info: Dict[str, Any] = {}

    csv_path = os.path.join(out, "data.csv")
    svg_path = os.path.join(out, "figure.svg")
    res_path = os.path.join(out, "result.json")

    # data.csv
    rows = 0
    names = set()
    if not os.path.exists(csv_path):
        _fail(problems, "data.csv missing")
    else:
        with open(csv_path, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            try:
                header = next(reader)
            except StopIteration:
                header = []
            if header != ["series", "x", "y"]:
                _fail(problems, f"data.csv header must be series,x,y; got {header}")
            for r in reader:
                if len(r) != 3:
                    _fail(problems, f"data.csv row has {len(r)} columns: {r[:4]}")
                    continue
                try:
                    x, y = float(r[1]), float(r[2])
                except ValueError:
                    _fail(problems, f"data.csv non-numeric row: {r[:4]}")
                    continue
                if not (math.isfinite(x) and math.isfinite(y)):
                    _fail(problems, f"data.csv non-finite row: {r[:4]}")
                    continue
                names.add(r[0])
                rows += 1
        info["rows"] = rows
        info["series"] = sorted(names)
        if rows == 0:
            _fail(problems, "data.csv has no data rows")

    # figure.svg
    if not os.path.exists(svg_path):
        _fail(problems, "figure.svg missing")
    else:
        svg = open(svg_path, "r", encoding="utf-8").read()
        info["svg_bytes"] = len(svg.encode("utf-8"))
        if "<svg" not in svg:
            _fail(problems, "figure.svg has no <svg> root")
        if "<image" in svg or "data:image" in svg:
            _fail(problems, "figure.svg embeds a raster image; task forbids it")
        if "<text" not in svg:
            _fail(problems, "figure.svg has no <text> element; labels would not be editable")
        if not re.search(r"<(polyline|path|rect|line)\b", svg):
            _fail(problems, "figure.svg has no vector data object")

    # result.json
    if not os.path.exists(res_path):
        _fail(problems, "result.json missing")
    else:
        try:
            res = json.load(open(res_path, "r", encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            _fail(problems, f"result.json does not parse: {exc}")
            res = None
        if isinstance(res, dict):
            status = res.get("status")
            if status not in ("answered", "partial", "insufficient_evidence", "input_error"):
                _fail(problems, f"result.json status invalid: {status!r}")
            if not isinstance(res.get("result"), dict):
                _fail(problems, "result.json missing result object")
            else:
                s = res["result"].get("series")
                if not isinstance(s, list) or not s:
                    _fail(problems, "result.json result.series is empty")
            if not isinstance(res.get("uncertainties"), list):
                _fail(problems, "result.json missing uncertainties list")
            info["status"] = status
        elif res is not None:
            _fail(problems, "result.json root must be an object")

    report = {"ok": not problems, "problems": problems, **info}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
