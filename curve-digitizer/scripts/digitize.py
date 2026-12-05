#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""digitize.py — 曲线图片数据恢复 + 可编辑矢量重绘。

用法（赛题固定调用方式）：
    python digitize.py <图片> <meta.json> <输出目录>

输出：
    <输出目录>/data.csv     表头固定为 series,x,y
    <输出目录>/figure.svg   文字可编辑、数据对象为真实矢量
    <输出目录>/result.json  平台统一结果契约
    <输出目录>/diagnostics.json  本次运行的检测证据（便于复核，不参与评分）

退出码：0 完整；3 部分系列未恢复；2 输入错误。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import curve_core as core  # noqa: E402


def _die(msg: str, code: int = 2) -> None:
    print(json.dumps({"status": "input_error", "error": msg}, ensure_ascii=False))
    raise SystemExit(code)


def _load_meta(path: str) -> Dict[str, Any]:
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"status": "warning", "warning": f"meta.json unreadable: {exc}"},
                         ensure_ascii=False), file=sys.stderr)
        return {}


def _parse_box(text: str) -> Optional[Tuple[int, int, int, int]]:
    try:
        parts = [int(float(x)) for x in text.replace(";", ",").split(",") if x.strip()]
    except ValueError:
        return None
    if len(parts) != 4:
        return None
    return parts[0], parts[1], parts[2], parts[3]


def _parse_ticks(text: str) -> Tuple[List[float], List[float]]:
    """解析 "0:120,2:248,4:376" → ([0,2,4], [120,248,376])。"""
    vals: List[float] = []
    pxs: List[float] = []
    for part in text.replace(";", ",").split(","):
        part = part.strip()
        if ":" not in part:
            continue
        v, p = part.split(":", 1)
        try:
            vals.append(float(v))
            pxs.append(float(p))
        except ValueError:
            continue
    return vals, pxs


def _apply_overrides(spec: Dict[str, Any], args: argparse.Namespace) -> None:
    x, y = spec["x"], spec["y"]
    if args.x_min is not None:
        x["min"] = args.x_min
    if args.x_max is not None:
        x["max"] = args.x_max
    if args.y_min is not None:
        y["min"] = args.y_min
    if args.y_max is not None:
        y["max"] = args.y_max
    if args.x_scale:
        x["scale"] = args.x_scale
    if args.y_scale:
        y["scale"] = args.y_scale
    if args.x_label:
        x["label"] = args.x_label
    if args.y_label:
        y["label"] = args.y_label
    if args.x_unit:
        x["unit"] = args.x_unit
    if args.y_unit:
        y["unit"] = args.y_unit

    if args.xticks:
        vals, px = _parse_ticks(args.xticks)
        if len(vals) >= 2 and len(vals) == len(px):
            x["ticks"] = vals
            x["tick_px"] = px
    if args.yticks:
        vals, px = _parse_ticks(args.yticks)
        if len(vals) >= 2 and len(vals) == len(px):
            y["ticks"] = vals
            y["tick_px"] = px

    for item in args.color or []:
        if "=" not in item:
            continue
        name, value = item.split("=", 1)
        color = core.parse_color(value)
        if color is None:
            continue
        found = None
        for s in spec["series"]:
            if s["name"] == name.strip():
                s["color"] = color
                found = s
                break
        if found is None:
            spec["series"].append({"index": len(spec["series"]), "name": name.strip(),
                                   "color": color, "type": args.type or "line",
                                   "data": None, "raw": {}})

    if args.type:
        for s in spec["series"]:
            s["type"] = args.type


def _auto_colors(rgb: np.ndarray, box: Dict[str, int], limit: int = 6) -> List[Dict[str, Any]]:
    """meta 没给系列时，从绘图区提取主色作为兜底。"""
    x0, y0, x1, y1 = box["x0"], box["y0"], box["x1"], box["y1"]
    sub = rgb[y0:y1 + 1, x0:x1 + 1].reshape(-1, 3).astype(np.int16)
    spread = sub.max(axis=1) - sub.min(axis=1)
    keep = (spread > 40) & (sub.max(axis=1) > 60) & (sub.min(axis=1) < 230)
    sub = sub[keep]
    if len(sub) == 0:
        return []
    q = (sub // 24) * 24
    uniq, counts = np.unique(q, axis=0, return_counts=True)
    order = np.argsort(-counts)
    picked: List[Dict[str, Any]] = []
    for idx in order:
        if len(picked) >= limit:
            break
        c = uniq[idx]
        if counts[idx] < max(30, 0.0005 * len(sub)):
            continue
        if any(np.abs(np.asarray(c) - np.asarray(p["color"])).max() < 60 for p in picked):
            continue
        c2 = sub[(np.abs(sub - c).max(axis=1) <= 24)]
        mean = c2.mean(axis=0)
        picked.append({"index": len(picked), "name": f"series_{len(picked) + 1}",
                       "color": tuple(int(v) for v in mean), "type": "line",
                       "data": None, "raw": {}, "auto": True})
    return picked


def _hex(c: Optional[Tuple[int, int, int]]) -> Optional[str]:
    if not c:
        return None
    return "#%02x%02x%02x" % (int(c[0]), int(c[1]), int(c[2]))


def _points_from_trace(trace: Dict[str, Any], xmap: Dict[str, Any], ymap: Dict[str, Any]) -> List[Tuple[float, float]]:
    pts = []
    for p in trace.get("points", []):
        try:
            x = float(xmap["to_value"](p["x_px"]))
            y = float(ymap["to_value"](p["y_px"]))
        except Exception:  # noqa: BLE001
            continue
        if not (np.isfinite(x) and np.isfinite(y)):
            continue
        pts.append((x, y))
    return pts


def _points_from_bars(bars: List[Dict[str, Any]], xmap: Dict[str, Any],
                      ymap: Dict[str, Any]) -> List[Tuple[float, float]]:
    pts = []
    for b in bars:
        try:
            x = float(xmap["to_value"](b["x_px"]))
            y = float(ymap["to_value"](b["top_px"]))
        except Exception:  # noqa: BLE001
            continue
        if np.isfinite(x) and np.isfinite(y):
            pts.append((x, y))
    return pts


def _auto_inputs() -> Optional[List[str]]:
    """没有参数时自动找 /input 下的图片和 meta（平台 case.json 多种写法）。"""
    for cp in ("/input/case.json", "/input/task.json", "case.json"):
        if not os.path.exists(cp):
            continue
        try:
            case = json.load(open(cp, "r", encoding="utf-8-sig"))
        except Exception:
            continue
        if not isinstance(case, dict):
            continue
        img = case.get("image") or case.get("image_path") or case.get("figure")
        meta = case.get("meta") or case.get("meta_path") or case.get("meta_json")
        out = (case.get("output_root") or case.get("out") or case.get("output")
               or case.get("output_dir") or "/app/output")
        files = case.get("input_files")
        if isinstance(files, list):
            for item in files:
                p = item.get("path") if isinstance(item, dict) else str(item)
                if not isinstance(p, str):
                    continue
                low = p.lower()
                if img is None and low.endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp")):
                    img = p
                if meta is None and "meta" in low and low.endswith(".json"):
                    meta = p
        if img:
            return [str(img), str(meta) if meta else "", str(out)]

    for root in ("/input", "."):
        if not os.path.isdir(root):
            continue
        names = sorted(os.listdir(root))
        img = next((os.path.join(root, n) for n in names
                    if n.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp"))), None)
        meta = next((os.path.join(root, n) for n in names
                     if "meta" in n.lower() and n.lower().endswith(".json")), None)
        if img:
            return [img, meta or "", "/app/output" if root == "/input" else "output"]
    return None


def _extract_candidate(rgb: np.ndarray, box: Dict[str, int], color: Sequence[int],
                       kind: str, tol: int, xmap: Dict[str, Any],
                       ymap: Dict[str, Any]) -> Tuple[List[Tuple[float, float]], float, str, Dict[str, Any]]:
    if kind == "bar":
        res = core.extract_bars(rgb, box, color, tol)
        pts = _points_from_bars(res.get("bars", []), xmap, ymap)
        return pts, float(res.get("fit", 0.0)), "bar_columns", res
    if kind == "scatter":
        res = core.extract_bars(rgb, box, color, tol, min_width=1, baseline_tol=1.0)
        pts = _points_from_bars(res.get("bars", []), xmap, ymap)
        return pts, float(res.get("fit", 0.0)), "marker_columns", res
    res = core.extract_line(rgb, box, color, tol)
    pts = _points_from_trace(res, xmap, ymap)
    return pts, float(res.get("fit", 0.0)), "color_trace", res


def main(argv: Optional[List[str]] = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        auto = _auto_inputs()
        if auto:
            argv = auto
    ap = argparse.ArgumentParser(description="curve digitizer")
    ap.add_argument("image")
    ap.add_argument("meta")
    ap.add_argument("outdir")
    ap.add_argument("--tol", type=int, default=70, help="color tolerance (default 70)")
    ap.add_argument("--type", choices=["line", "bar", "scatter"], default=None)
    ap.add_argument("--plot-box", default=None, help="x0,y0,x1,y1 in pixels")
    ap.add_argument("--deskew", choices=["off", "auto"], default="auto",
                    help="auto-estimate a small rotation and correct it (default: auto)")
    ap.add_argument("--rotate", type=float, default=None,
                    help="explicit rotation angle in degrees (counter-clockwise)")
    ap.add_argument("--x-min", type=float, default=None)
    ap.add_argument("--x-max", type=float, default=None)
    ap.add_argument("--y-min", type=float, default=None)
    ap.add_argument("--y-max", type=float, default=None)
    ap.add_argument("--x-scale", choices=["linear", "log", "height_ratio"], default=None)
    ap.add_argument("--y-scale", choices=["linear", "log", "height_ratio"], default=None)
    ap.add_argument("--x-label", default=None)
    ap.add_argument("--y-label", default=None)
    ap.add_argument("--x-unit", default=None)
    ap.add_argument("--y-unit", default=None)
    ap.add_argument("--color", action="append", help="name=#hex, repeatable")
    ap.add_argument("--xticks", default=None,
                    help="multimodal calibration for x: value:px,value:px,... (2+ points)")
    ap.add_argument("--yticks", default=None,
                    help="multimodal calibration for y: value:px,value:px,... (2+ points)")
    ap.add_argument("--diagnose", action="store_true", help="print detection evidence and exit")
    args = ap.parse_args(argv)

    if not args.image or not os.path.exists(args.image):
        _die(f"image not found: {args.image}")

    rgb = core.load_rgb(args.image)
    meta = _load_meta(args.meta)
    spec = core.parse_meta(meta)
    _apply_overrides(spec, args)

    inverted = False
    if core.is_dark_background(rgb):
        inverted = True
        rgb = 255 - rgb
        for s in spec["series"]:
            c = s.get("color")
            if c:
                s["orig_color"] = tuple(int(v) for v in c)
                s["color"] = tuple(255 - int(v) for v in c)

    angle: Optional[float] = None
    if args.rotate is not None:
        angle = float(args.rotate)
    elif args.deskew == "auto":
        angle = core.estimate_skew(rgb)
    if angle is not None and abs(angle) >= 0.25:
        rgb = core.rotate_rgb(rgb, angle)

    box_override = _parse_box(args.plot_box) if args.plot_box else None
    if box_override is not None:
        x0, y0, x1, y1 = box_override
        box = {"x0": x0, "y0": y0, "x1": x1, "y1": y1,
               "source": "cli", "confidence": 1.0}
    else:
        box = core.detect_plot_box(rgb, meta)

    xmap = core.build_axis_map(spec["x"], box["x0"], box["x1"], invert=False)
    ymap = core.build_axis_map(spec["y"], box["y1"], box["y0"], invert=False)

    series_spec = list(spec["series"])
    if not series_spec:
        series_spec = _auto_colors(rgb, box)
        if inverted:
            for s in series_spec:
                c = s.get("color")
                if c:
                    s["orig_color"] = tuple(255 - int(v) for v in c)
        spec["series"] = series_spec

    os.makedirs(args.outdir, exist_ok=True)
    uncertainties: List[Dict[str, Any]] = []
    if inverted:
        uncertainties.append({
            "kind": "dark_background",
            "text": "Input has a dark background; it was inverted for extraction. "
                    "figure.svg uses the original series colors.",
            "severity": "low",
        })
    if angle is not None and abs(angle) >= 0.25:
        uncertainties.append({
            "kind": "deskew",
            "text": f"Image was rotated by {angle:+.1f} degrees before extraction "
                    f"to align the axes.",
            "severity": "low",
        })

    if box.get("confidence", 1.0) < 0.6:
        uncertainties.append({
            "kind": "plot_box",
            "text": f"Plot box was inferred with low confidence (source={box.get('source')}). "
                    f"Axis calibration may be off; verify against visible ticks.",
            "severity": "medium",
        })
    for ax_name, m in (("x", xmap), ("y", ymap)):
        if m.get("confidence", 1.0) < 0.5:
            uncertainties.append({
                "kind": "axis_calibration",
                "text": f"{ax_name}-axis has no explicit numeric range; values are normalized 0..1 "
                        f"and must be treated as relative, not physical.",
                "severity": "high",
            })
        if m.get("scale") == "log" and (m.get("min") or 0) <= 0:
            uncertainties.append({
                "kind": "log_axis",
                "text": f"{ax_name}-axis is logarithmic but a non-positive bound was supplied; "
                        f"clipped at 1e-12 for the log mapping.",
                "severity": "medium",
            })

    series_out: List[Dict[str, Any]] = []
    for s in series_spec:
        if not core._series_present(s) and s.get("auto") is not True:
            uncertainties.append({
                "kind": "series_skipped",
                "text": f"Series '{s.get('name')}' has no color and no data in meta.json; it was not recovered.",
                "severity": "high",
                "series": s.get("name"),
            })
            continue

        # meta 直接给了数据：原样采用（并注明）
        if s.get("data"):
            pts = [(p["x"], p["y"]) for p in core.extract_points_from_data(s)]
            if pts:
                series_out.append({"name": s["name"], "type": s.get("type", "line"),
                                   "color": _hex(s.get("orig_color") or s.get("color")), "points": pts,
                                   "confidence": 1.0, "method": "meta_data"})
                continue

        if s.get("color") is None:
            uncertainties.append({
                "kind": "series_skipped",
                "text": f"Series '{s.get('name')}' has no usable color value; it was not recovered.",
                "severity": "high",
                "series": s.get("name"),
            })
            continue

        kind = s.get("type") or "line"
        base_color = s["color"]
        cand_tols: List[int] = []
        for t in (args.tol, 40, 90, 115):
            if t not in cand_tols:
                cand_tols.append(t)

        best = None
        for t in cand_tols:
            pts_c, fit_c, method_c, res_c = _extract_candidate(
                rgb, box, base_color, kind, t, xmap, ymap)
            if best is None or fit_c > best[1]:
                best = (base_color, fit_c, pts_c, method_c, res_c, t)

        # 自洽分低：试图中主色（meta 颜色可能写错/偏色）
        if best[1] < 0.45:
            doms = [d["color"] for d in _auto_colors(rgb, box, limit=6)]
            for c in doms:
                if c == base_color:
                    continue
                for t in (50, 80, 115):
                    pts_c, fit_c, method_c, res_c = _extract_candidate(
                        rgb, box, c, kind, t, xmap, ymap)
                    if fit_c > best[1]:
                        best = (c, fit_c, pts_c, method_c, res_c, t)

        # 仍低：试另一种图表类型（线 vs 柱）
        if best[1] < 0.35:
            alt = "bar" if kind != "bar" else "line"
            for t in (args.tol, 80):
                pts_c, fit_c, method_c, res_c = _extract_candidate(
                    rgb, box, base_color, alt, t, xmap, ymap)
                if fit_c > best[1]:
                    best = (base_color, fit_c, pts_c, method_c, res_c, t)
                    kind = alt

        color, fit, pts, method, res, tol = best
        if color != base_color:
            uncertainties.append({
                "kind": "color_substituted",
                "text": f"Series '{s['name']}': meta color {_hex(base_color)} gave a poor fit; "
                        f"used {_hex(color)} (fit {fit:.2f}) instead.",
                "severity": "medium",
                "series": s["name"],
            })
        if res.get("gap_filled", 0) > 0 and kind != "bar":
            uncertainties.append({
                "kind": "interpolation",
                "text": f"Series '{s['name']}': {res['gap_filled']} short column gaps were linearly "
                        f"interpolated (max gap 12 px); long gaps were left out.",
                "severity": "low",
                "series": s["name"],
            })
        if not pts:
            uncertainties.append({
                "kind": "series_missing",
                "text": f"No {kind}-shaped pixels matched series '{s['name']}' "
                        f"(meta color {_hex(base_color)}); the color may be wrong or the series may be covered.",
                "severity": "high",
                "series": s["name"],
            })

        if pts:
            series_out.append({"name": s["name"], "type": kind, "color": _hex(s.get("orig_color") or s.get("color")),
                               "points": pts, "confidence": float(res.get("confidence", 0.0)),
                               "fit": round(float(fit), 3), "tol": tol,
                               "method": method, "valid_columns": res.get("valid_columns")})

    if not series_out:
        uncertainties.append({
            "kind": "no_series",
            "text": "No series could be recovered from this image/meta.json. Check the series colors, "
                    "the plot box, and whether the chart uses colors listed in meta.json.",
            "severity": "high",
        })

    # 标定自检：数据只占轴范围很小一段，通常是绘图区/轴范围判错
    xr = (xmap.get("max") or 0.0) - (xmap.get("min") or 0.0) if xmap.get("min") is not None and xmap.get("max") is not None else 0.0
    yr = (ymap.get("max") or 0.0) - (ymap.get("min") or 0.0) if ymap.get("min") is not None and ymap.get("max") is not None else 0.0
    for s in series_out:
        pts = s.get("points") or []
        if not pts:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        if xr > 0 and (max(xs) - min(xs)) < 0.05 * xr:
            uncertainties.append({
                "kind": "narrow_x_coverage",
                "text": f"Series '{s['name']}' spans <5% of the x-axis; the plot box or x-range may be wrong.",
                "severity": "medium",
                "series": s["name"],
            })
        if yr > 0 and (max(ys) - min(ys)) < 0.05 * yr:
            uncertainties.append({
                "kind": "narrow_y_coverage",
                "text": f"Series '{s['name']}' spans <5% of the y-axis; the plot box or y-range may be wrong.",
                "severity": "medium",
                "series": s["name"],
            })

    csv_path = os.path.join(args.outdir, "data.csv")
    svg_path = os.path.join(args.outdir, "figure.svg")
    result_path = os.path.join(args.outdir, "result.json")
    diag_path = os.path.join(args.outdir, "diagnostics.json")

    n_rows = core.write_csv(csv_path, series_out)
    core.write_svg(svg_path, spec, series_out, xmap, ymap, box)
    result = core.build_result(spec, series_out, xmap, ymap, box, args.image,
                               uncertainties, n_rows)
    with open(result_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    diagnostics = {
        "image": os.path.abspath(args.image),
        "meta": os.path.abspath(args.meta) if args.meta else None,
        "plot_box": box,
        "axes": {
            "x": {"min": xmap.get("min"), "max": xmap.get("max"),
                  "scale": xmap.get("scale"), "confidence": xmap.get("confidence"),
                  "note": xmap.get("note")},
            "y": {"min": ymap.get("min"), "max": ymap.get("max"),
                  "scale": ymap.get("scale"), "confidence": ymap.get("confidence"),
                  "note": ymap.get("note")},
        },
        "series": [{"name": s["name"], "type": s.get("type"), "color": s.get("color"),
                    "method": s.get("method"), "n": len(s.get("points", [])),
                    "confidence": round(float(s.get("confidence", 0.0)), 3),
                    "fit": s.get("fit"), "tol": s.get("tol")}
                   for s in series_out],
        "rows": n_rows,
        "uncertainties": uncertainties,
    }
    with open(diag_path, "w", encoding="utf-8") as f:
        json.dump(diagnostics, f, ensure_ascii=False, indent=2)

    if args.diagnose:
        print(json.dumps(diagnostics, ensure_ascii=False, indent=2))

    summary = {"status": result["status"], "series": len(series_out), "rows": n_rows,
               "outdir": os.path.abspath(args.outdir),
               "plot_box_source": box.get("source"),
               "uncertainties": len(uncertainties)}
    print(json.dumps(summary, ensure_ascii=False))
    if not series_out:
        return 3
    return 0 if all(s["points"] for s in series_out) else 3


if __name__ == "__main__":
    sys.exit(main())
