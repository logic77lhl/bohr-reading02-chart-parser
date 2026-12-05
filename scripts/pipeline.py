# -*- coding: utf-8 -*-
"""pipeline.py — 科研图表解析入口。

用法：
  python3 pipeline.py --case /input/case.json --work /app/work --out /app/output
  python3 pipeline.py --image fig.png --out /app/output          # 单图调试
  python3 pipeline.py --case ... --reuse                         # 复用已有中间结果

设计：先写 result.json 骨架，再逐面板分析；任何一步失败都保留已完成结果，
并把缺失/不确定写进 uncertainty，不编造。
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import shutil
import sys
import time
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# make sibling imports work no matter the cwd
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import chart_core as cc
import digitize as dg
import interpret as it
import tables as tb
from contract import contract_fields, discover_materials, fill_contract, load_case

__version__ = "1.1.0"


# ---------------------------------------------------------------- helpers
def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ensure_dir(p: str) -> None:
    os.makedirs(p, exist_ok=True)


def rel_to(path: str, base: str) -> str:
    try:
        return os.path.relpath(path, base).replace("\\", "/")
    except Exception:
        return path


def write_csv(path: str, rows: Sequence[Dict[str, Any]], columns: Sequence[str]) -> None:
    ensure_dir(os.path.dirname(os.path.abspath(path)) or ".")
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(columns), extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in columns})


def _read_override(work_dir: str) -> Optional[Dict[str, Any]]:
    # Look in the per-image dir, its parent (work root), and the image dir.
    candidates = []
    for base in (work_dir, os.path.dirname(work_dir), os.path.dirname(os.path.dirname(work_dir))):
        for name in ("calib_override.json", "calib.json"):
            candidates.append(os.path.join(base, name))
    for p in candidates:
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                continue
    return None


def _axis_labels_from_ocr(text: str) -> List[float]:
    return cc.parse_numbers(text)


def _pair_labels_to_ticks(ticks: Sequence[int], labels: Sequence[float]) -> Tuple[List[int], List[float]]:
    """Pair OCR numbers to tick positions in order.

    When OCR returns more numbers than ticks (axis titles, exponents), keep one
    evenly spaced label per tick instead of duplicating labels across ticks.
    When it returns fewer, keep only the evenly spaced tick positions that have
    a label, so every pair is real.
    """
    ticks = list(ticks)
    labels = list(labels)
    if not ticks or not labels:
        return [], []
    if len(labels) == len(ticks):
        return ticks, labels
    if len(labels) > len(ticks):
        t_n, l_n = len(ticks), len(labels)
        if t_n == 1:
            return [ticks[0]], [labels[0]]
        idx = [round(j * (l_n - 1) / max(1, t_n - 1)) for j in range(t_n)]
        pairs = list(zip(ticks, [labels[i] for i in idx]))
    else:
        l_n, t_n = len(labels), len(ticks)
        if l_n == 1:
            return [ticks[0]], [labels[0]]
        idx = [round(j * (t_n - 1) / max(1, l_n - 1)) for j in range(l_n)]
        pairs = list(zip([ticks[i] for i in idx], labels))
    # drop repeated values so the fit is not degenerate
    px_out, val_out = [], []
    for px, val in pairs:
        if val_out and val == val_out[-1]:
            continue
        px_out.append(px)
        val_out.append(val)
    return px_out, val_out


def _ocr_best(path: str, psms: Sequence[int] = (6, 11)) -> str:
    """Try a couple of page-segmentation modes; keep the richest numeric read."""
    best, best_n = "", -1
    for psm in psms:
        txt = cc.ocr_image(path, psm=psm) or ""
        n = len(cc.parse_numbers(txt))
        if n > best_n:
            best_n, best = n, txt
    return best


def _axis_crop_regions(box: Dict[str, Any], w: int, h: int) -> Dict[str, Dict[str, int]]:
    # Accept both the local find_plot_box style (left_x/right_x/...) and the
    # full-image style (x0/x1/...).
    left = int(box.get("left_x", box.get("x0", 0)) or 0)
    right = int(box.get("right_x", box.get("x1", w - 1)) or (w - 1))
    top = int(box.get("top_y", box.get("y0", 0)) or 0)
    bottom = int(box.get("bottom_y", box.get("y1", h - 1)) or (h - 1))
    return {
        "x_labels": {"x0": max(0, left - 20), "y0": min(h - 1, bottom + 2),
                     "x1": min(w - 1, right + 20), "y1": min(h - 1, bottom + 70)},
        "y_labels": {"x0": max(0, left - 90), "y0": max(0, top - 10),
                     "x1": max(0, left - 2), "y1": min(h - 1, bottom + 10)},
        "y2_labels": {"x0": min(w - 1, right + 2), "y0": max(0, top - 10),
                      "x1": min(w - 1, right + 90), "y1": min(h - 1, bottom + 10)},
        "legend": {"x0": max(0, int(0.55 * w)), "y0": max(0, top),
                   "x1": w - 1, "y1": min(h - 1, int(0.45 * h))},
    }


def _calib_from_override(override: Dict[str, Any], axis: str = "x") -> Optional[Dict[str, Any]]:
    if not override or axis not in override:
        return None
    spec = override[axis]
    try:
        px = [float(v) for v in spec["px"]]
        val = [float(v) for v in spec["val"]]
        log = bool(spec.get("log", False))
        cal = cc.calibrate_axis(px, val, log=log)
        if cal.get("ok"):
            cal["unit"] = spec.get("unit", "unknown")
            cal["source"] = "override"
            cal["ticks_px"] = px
            cal["ticks_val"] = val
            return cal
    except Exception:
        return None
    return None


def _monotonic(vals: Sequence[float]) -> bool:
    if len(vals) < 2:
        return True
    inc = all(b >= a for a, b in zip(vals, vals[1:]))
    dec = all(b <= a for a, b in zip(vals, vals[1:]))
    return inc or dec


def _auto_calib(ticks_px: Sequence[int], labels: Sequence[float], unit: str = "unknown") -> Dict[str, Any]:
    px, val = _pair_labels_to_ticks(ticks_px, labels)
    if len(px) >= 2 and not _monotonic(val) and _monotonic(list(reversed(val))):
        # axis labels read bottom-up (common for y axes)
        val = list(reversed(val))
    if len(px) >= 2 and _monotonic(val):
        typ = cc.axis_type_from_ticks(px, val)
        log = typ.get("type") == "log"
        cal = cc.calibrate_axis(px, val, log=log)
        if cal.get("ok"):
            cal["unit"] = unit
            cal["source"] = "ocr"
            cal["ticks_px"] = list(px)
            cal["ticks_val"] = list(val)
            cal["axis_type"] = typ.get("type", "linear")
            cal["type_confidence"] = typ.get("confidence", 0.5)
            return cal
    # fallback: normalized 0..1 over the visible axis; explicitly low confidence
    if ticks_px:
        p0, p1 = float(ticks_px[0]), float(ticks_px[-1])
    else:
        p0, p1 = 0.0, 1.0
    cal = cc.calibrate_axis([p0, p1], [0.0, 1.0], log=False)
    cal["unit"] = "unknown"
    cal["source"] = "fallback_normalized"
    cal["ticks_px"] = [p0, p1]
    cal["ticks_val"] = [0.0, 1.0]
    cal["axis_type"] = "unknown"
    cal["type_confidence"] = 0.0
    return cal


def _guess_units_from_text(text: str) -> Dict[str, str]:
    units = {"x": "unknown", "y": "unknown"}
    if not text:
        return units
    for line in text.splitlines():
        m = re.search(r"([\(\[])\s*([^\)\]]{1,20})\s*[\)\]]", line)
        if not m:
            continue
        u = m.group(2).strip()
        low = line.lower()
        if any(k in low for k in ("time", "wavelength", "energy", "temperature", "angle", "wave", "x")):
            units["x"] = u
        if any(k in low for k in ("current", "intensity", "absorb", "signal", "voltage", "y")):
            units["y"] = u
    return units


# ---------------------------------------------------------------- image analysis
def analyze_panel(rgb: Any, w: int, h: int, panel: Dict[str, int],
                  panel_id: str, work_dir: str, out_dir: str,
                  override: Optional[Dict[str, Any]] = None,
                  ocr_text: str = "") -> Dict[str, Any]:
    """Analyze one panel: axes, calibration, series, bars, peaks, overlay."""
    pdir = os.path.join(work_dir, f"panel_{panel_id}")
    ensure_dir(pdir)
    sub = cc.crop(rgb, panel)
    sw = panel["x1"] - panel["x0"] + 1
    sh = panel["y1"] - panel["y0"] + 1
    gray = cc.to_gray(sub, sw, sh)
    binary = cc.binary_dark(gray)
    box_local = cc.find_plot_box(binary, sw, sh)
    if box_local:
        box = {
            "x0": panel["x0"] + box_local["left_x"],
            "y0": panel["y0"] + box_local["top_y"],
            "x1": panel["x0"] + box_local["right_x"],
            "y1": panel["y0"] + box_local["bottom_y"],
        }
        ticks = cc.find_ticks(binary, box_local, sw, sh)
        ticks = {"x_ticks_px": [panel["x0"] + v for v in ticks["x_ticks_px"]],
                 "y_ticks_px": [panel["y0"] + v for v in ticks["y_ticks_px"]]}
    else:
        box = {"x0": panel["x0"], "y0": panel["y0"], "x1": panel["x1"], "y1": panel["y1"]}
        ticks = {"x_ticks_px": [], "y_ticks_px": []}

    crops = _axis_crop_regions(box, w, h)
    crop_paths = {}
    for name, cb in crops.items():
        if cb["x1"] <= cb["x0"] or cb["y1"] <= cb["y0"]:
            continue
        p = os.path.join(pdir, f"{name}.png")
        cc.save_crop(p, rgb, cb)
        crop_paths[name] = p
    x_ocr = _ocr_best(crop_paths["x_labels"]) if "x_labels" in crop_paths else ""
    y_ocr = _ocr_best(crop_paths["y_labels"]) if "y_labels" in crop_paths else ""
    legend_ocr = cc.ocr_image(crop_paths["legend"], psm=6) if "legend" in crop_paths else ""
    x_labels = _axis_labels_from_ocr(x_ocr)
    y_labels = _axis_labels_from_ocr(y_ocr)
    units = _guess_units_from_text(x_ocr + "\n" + y_ocr + "\n" + ocr_text)

    if override:
        cal_x = _calib_from_override(override, "x") or _auto_calib(ticks["x_ticks_px"], x_labels, units["x"])
        cal_y = _calib_from_override(override, "y") or _auto_calib(ticks["y_ticks_px"], y_labels, units["y"])
        cal_y2 = _calib_from_override(override, "y2")
    else:
        cal_x = _auto_calib(ticks["x_ticks_px"], x_labels, units["x"])
        cal_y = _auto_calib(ticks["y_ticks_px"], y_labels, units["y"])
        cal_y2 = None
    if override:
        if override.get("x", {}).get("unit"):
            cal_x["unit"] = override["x"]["unit"]
        if override.get("y", {}).get("unit"):
            cal_y["unit"] = override["y"]["unit"]

    has_axes = bool(box_local and (ticks["x_ticks_px"] or ticks["y_ticks_px"]))
    chart_type = _guess_chart_type(rgb, box, cal_x, cal_y, legend_ocr, x_ocr, y_ocr,
                                   has_axes=has_axes)
    series_specs = None
    if override and isinstance(override.get("series"), dict):
        series_specs = override["series"]
    result = dg.extract_panel(rgb, box, cal_x, cal_y, series_specs=series_specs,
                              chart_type=chart_type,
                              x_range_px=override.get("x_range_px") if override else None)
    series_out = []
    for i, s in enumerate(result.get("series", [])):
        s["panel"] = panel_id
        s["unit_x"] = cal_x.get("unit", "unknown")
        s["unit_y"] = cal_y.get("unit", "unknown")
        s["calibration_source"] = {"x": cal_x.get("source"), "y": cal_y.get("source")}
        s["calibration"] = {"x": _calib_public(cal_x), "y": _calib_public(cal_y)}
        pts = s.get("points", [])
        s["trend"] = it.trend_for_series({"points": pts})
        s["draw_rgb"] = s.get("rgb") or ([255, 0, 0] if s.get("method") == "dark_trace" else [255, 80, 0])
        pts = s.pop("points", [])
        csv_name = f"panel-{panel_id}-{_slug(s.get('name', f'series{i+1}'))}.csv"
        csv_path = os.path.join(out_dir, "data", csv_name)
        write_csv(csv_path, pts, ["x", "y", "y_unc", "x_px", "y_px", "segment_len", "n_segments"])
        s["csv"] = rel_to(csv_path, out_dir)
        s["n"] = len(pts)
        s["points_preview"] = pts[:5]
        series_out.append(s)
    bars = result.get("bars", [])
    bar_stats = it.bar_statistics(bars, cal_y, unit=cal_y.get("unit", "unknown"))
    if bars:
        bpath = os.path.join(out_dir, "data", f"panel-{panel_id}-bar-values.csv")
        write_csv(bpath, bars, ["series", "x_px", "top_px", "bottom_px", "width_px",
                                "height_px", "has_error_bar", "error_top_px", "error_bottom_px"])
        spath = os.path.join(out_dir, "data", f"panel-{panel_id}-bar-stats.csv")
        write_csv(spath, bar_stats, ["group", "n", "mean", "error", "error_type", "unit",
                                     "x_px", "top_px", "bottom_px", "lower", "upper", "significance"])
        for st in bar_stats:
            st["csv"] = rel_to(spath, out_dir)
    peaks = result.get("peaks", [])
    for p in peaks:
        p["panel"] = panel_id
        p["x_unit"] = cal_x.get("unit", "unknown")
        p["y_unit"] = cal_y.get("unit", "unknown")
        p["x_px"] = None
    if peaks:
        ppath = os.path.join(out_dir, "data", f"panel-{panel_id}-peaks.csv")
        write_csv(ppath, peaks, ["index", "x", "y", "prominence", "fwhm", "left_base", "right_base"])
        for p in peaks:
            p["csv"] = rel_to(ppath, out_dir)
    all_points = []
    for s in series_out:
        for p in s.get("points_preview", []):
            q = dict(p)
            q["draw_rgb"] = s.get("draw_rgb", [255, 0, 0])
            all_points.append(q)
    overlay_path = os.path.join(out_dir, "figures", f"panel-{panel_id}-overlay.png")
    try:
        cc.draw_overlay(rgb, box, all_points, overlay_path,
                        title=f"panel {panel_id}  ({chart_type})")
    except Exception:
        overlay_path = None
    axes_json = {
        "panel": panel_id,
        "panel_box": panel,
        "plot_box": box,
        "x_ticks_px": ticks["x_ticks_px"],
        "y_ticks_px": ticks["y_ticks_px"],
        "x_tick_labels_ocr": x_labels,
        "y_tick_labels_ocr": y_labels,
        "ocr_text": {"x": x_ocr, "y": y_ocr, "legend": legend_ocr},
        "axis_type_guess": {"x": cal_x.get("axis_type", "unknown"),
                            "y": cal_y.get("axis_type", "unknown")},
        "calibration": {"x": _calib_public(cal_x), "y": _calib_public(cal_y),
                        "y2": _calib_public(cal_y2) if cal_y2 else None},
        "confidence": {"x": _calib_confidence(cal_x), "y": _calib_confidence(cal_y)},
        "units": {"x": cal_x.get("unit", "unknown"), "y": cal_y.get("unit", "unknown")},
        "chart_type": chart_type,
        "axis_crops": {k: rel_to(v, out_dir) for k, v in crop_paths.items()},
        "notes": [
            "x_ticks_px/y_ticks_px 是刻度线像素位置；数值由 OCR 或 Agent 按同序号对应。",
            "confidence < 0.5 时请打开 axis_crops 目测，写 calib_override.json 后重跑。",
        ],
    }
    cc.save_json(os.path.join(pdir, "axes.json"), axes_json)

    # A ready-to-fill calibration request: the Agent only needs to read the
    # tick crops and replace the "?" values, then save as calib_override.json.
    series_template = {}
    for s in series_out:
        name = s.get("name", "series")
        rgb = s.get("rgb")
        series_template[name] = {
            "mode": "color" if rgb else "dark",
            **({"rgb": rgb, "tol": 45} if rgb else {}),
            "label": name,
        }
    calib_request = {
        "image": "",
        "panel": panel_id,
        "x_ticks_px": ticks["x_ticks_px"],
        "y_ticks_px": ticks["y_ticks_px"],
        "x_axis_crop": crop_paths.get("x_labels"),
        "y_axis_crop": crop_paths.get("y_labels"),
        "template": {
            "x": {"px": ticks["x_ticks_px"] or [box["x0"], box["x1"]],
                  "val": ["?"] * max(2, len(ticks["x_ticks_px"])),
                  "log": False, "unit": cal_x.get("unit", "unknown")},
            "y": {"px": ticks["y_ticks_px"] or [box["y1"], box["y0"]],
                  "val": ["?"] * max(2, len(ticks["y_ticks_px"])),
                  "log": False, "unit": cal_y.get("unit", "unknown")},
            "series": series_template,
        },
        "template_first_last": {
            "x": {"px": [ticks["x_ticks_px"][0], ticks["x_ticks_px"][-1]] if ticks["x_ticks_px"] else [box["x0"], box["x1"]],
                  "val": ["?", "?"], "log": False, "unit": cal_x.get("unit", "unknown")},
            "y": {"px": [ticks["y_ticks_px"][0], ticks["y_ticks_px"][-1]] if ticks["y_ticks_px"] else [box["y1"], box["y0"]],
                  "val": ["?", "?"], "log": False, "unit": cal_y.get("unit", "unknown")},
        },
        "instructions": [
            "打开 x_axis_crop / y_axis_crop，按刻度顺序读出数值。",
            "把 template.x.val / template.y.val 的 '?' 按顺序替换成真实数值；px 保持为刻度线像素位置。",
            "如果刻度太多，可只用 template_first_last 的首尾两个点（px 与 val 各两个）。",
            "对数轴把 log 改为 true，val 填真实值（如 0.001, 1, 1000）。",
            "双 y 轴再加一个 y2 块，并在 series 里用 axis='y2' 指定。",
            "保存为 work/<图名>/calib_override.json，然后重跑 pipeline。",
        ],
    }
    cc.save_json(os.path.join(pdir, "calibration_request.json"), calib_request)

    return {
        "panel": panel_id,
        "panel_box": panel,
        "plot_box": box,
        "chart_type": chart_type,
        "axes": {
            "x": _calib_public(cal_x),
            "y": _calib_public(cal_y),
            **({"y2": _calib_public(cal_y2)} if cal_y2 else {}),
        },
        "series": series_out,
        "bars": bars,
        "bar_statistics": bar_stats,
        "peaks": peaks,
        "overlay": rel_to(overlay_path, out_dir) if overlay_path else None,
        "axes_json": rel_to(os.path.join(pdir, "axes.json"), out_dir),
        "x_ticks_px": ticks["x_ticks_px"],
        "y_ticks_px": ticks["y_ticks_px"],
        "calibration_request": rel_to(os.path.join(pdir, "calibration_request.json"), out_dir),
        "axis_crops": {k: rel_to(v, out_dir) for k, v in crop_paths.items()},
        "calibration_confidence": {"x": _calib_confidence(cal_x), "y": _calib_confidence(cal_y)},
        "ocr_text": {"x": x_ocr, "y": y_ocr, "legend": legend_ocr},
        "units": {"x": cal_x.get("unit", "unknown"), "y": cal_y.get("unit", "unknown")},
    }


def _calib_public(cal: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not cal:
        return {}
    return {k: v for k, v in cal.items() if k != "predict"}


def _calib_confidence(cal: Dict[str, Any]) -> float:
    if not cal:
        return 0.0
    if cal.get("source") == "override":
        return 0.95
    if cal.get("source") == "ocr":
        r2 = cal.get("r2", 0.0)
        n = cal.get("n", 0)
        type_conf = cal.get("type_confidence", 0.5)
        return float(min(0.99, 0.4 + 0.3 * min(1.0, n / 5.0) + 0.2 * max(0.0, r2) + 0.1 * type_conf))
    return 0.0


def _slug(s: str) -> str:
    s = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", str(s))
    return s.strip("_")[:60] or "series"


def _guess_chart_type(rgb: Any, box: Dict[str, int], cal_x: Dict[str, Any],
                      cal_y: Dict[str, Any], legend_text: str,
                      x_ocr: str, y_ocr: str, has_axes: bool = True) -> str:
    if not has_axes and cal_x.get("source") == "fallback_normalized" and cal_y.get("source") == "fallback_normalized":
        try:
            sb = dg.detect_scale_bar(rgb, box["x1"] + 1, box["y1"] + 1)
            if sb:
                return "microscopy"
        except Exception:
            pass
    txt = (x_ocr + " " + y_ocr + " " + legend_text).lower()
    if any(k in txt for k in ("wavenumber", "cm-1", "cm^-1", "raman", "absorbance", "transmittance",
                              "wavelength", "nm", "ev", "xrd", "ftir", "spectrum", "intensity")):
        return "spectrum"
    try:
        # color bars are separated by color; the "any non-white" mask would
        # merge bars with the x-axis into one component, so try color clusters.
        colors = cc.color_clusters(rgb, box, max_colors=4, min_count=30)
        for c in colors:
            bars = dg.detect_bars(rgb, box, c["rgb"], 55)
            if len(bars) >= 2:
                return "bar"
        bars = dg.detect_bars(rgb, box, dark=True)
        if len(bars) >= 2:
            return "bar"
    except Exception:
        pass
    try:
        markers = dg.detect_markers(rgb, box, dark=True, min_area=4, max_area=120)
        if len(markers) > 12:
            return "scatter"
    except Exception:
        pass
    return "line"


# ---------------------------------------------------------------- PDF
def render_pdf(path: str, out_dir: str, dpi: int = 200) -> List[str]:
    ensure_dir(out_dir)
    try:
        import fitz  # type: ignore
        doc = fitz.open(path)
        outs = []
        for i, page in enumerate(doc):
            pix = page.get_pixmap(dpi=dpi)
            p = os.path.join(out_dir, f"page-{i+1:03d}.png")
            pix.save(p)
            outs.append(p)
        return outs
    except Exception:
        pass
    exe = shutil.which("pdftoppm")
    if exe:
        prefix = os.path.join(out_dir, "page")
        try:
            import subprocess
            subprocess.run([exe, "-png", "-r", str(dpi), path, prefix], check=True,
                           capture_output=True, timeout=120)
            return sorted([os.path.join(out_dir, f) for f in os.listdir(out_dir)
                           if f.startswith("page") and f.endswith(".png")])
        except Exception:
            return []
    return []


# ---------------------------------------------------------------- microscopy
def analyze_microscopy(rgb: Any, w: int, h: int, panel: Dict[str, int],
                       work_dir: str, out_dir: str, panel_id: str) -> Dict[str, Any]:
    sb = dg.detect_scale_bar(rgb, w, h)
    label = ""
    if sb:
        strip = {"x0": max(0, sb["x0_px"] - 120), "y0": max(0, sb["y_px"] - 40),
                 "x1": min(w - 1, sb["x1_px"] + 120), "y1": min(h - 1, sb["y_px"] + 40)}
        p = os.path.join(work_dir, f"panel_{panel_id}", "scale_label.png")
        ensure_dir(os.path.dirname(p))
        try:
            cc.save_crop(p, rgb, strip)
            label = cc.ocr_image(p, psm=7)
        except Exception:
            label = ""
    um_per_px = None
    m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*(nm|um|μm|µm|mm)", label or "", re.I)
    if m and sb and sb.get("length_px"):
        val = float(m.group(1))
        unit = m.group(2).lower().replace("μ", "u").replace("µ", "u")
        factor = {"nm": 0.001, "um": 1.0, "mm": 1000.0}.get(unit, 1.0)
        um_per_px = val * factor / float(sb["length_px"])
    mask = dg._mask_any(rgb, panel, thresh=230)
    comps = dg._label_components(mask, min_area=20, max_area=20000)
    objects = []
    for c in comps:
        if c["w"] > 0.5 * w and c["h"] < 8:
            continue
        objects.append({"area_px": c["area"], "cx": panel["x0"] + c["cx"],
                        "cy": panel["y0"] + c["cy"], "bbox": [panel["x0"] + c["bbox"][0],
                        panel["y0"] + c["bbox"][1], panel["x0"] + c["bbox"][2],
                        panel["y0"] + c["bbox"][3]]})
    stats = it.microscopy_stats(objects, um_per_px or 0.0)
    if objects:
        write_csv(os.path.join(out_dir, "data", f"panel-{panel_id}-objects.csv"), stats,
                  ["id", "area_px", "diameter_px", "diameter_um", "cx_px", "cy_px"])
    return {
        "panel": panel_id,
        "scale_bar": {
            "label": label.strip() or "not_reported",
            "px_length": sb.get("length_px") if sb else None,
            "um_per_px": um_per_px,
            "evidence": f"scale bar at y_px={sb.get('y_px') if sb else None}",
        },
        "objects": objects,
        "statistics": stats,
        "n_objects": len(objects),
    }


# ---------------------------------------------------------------- main
def run(case_path: Optional[str], image_path: Optional[str], work_dir: str, out_dir: str,
        reuse: bool = False, max_images: int = 12) -> Dict[str, Any]:
    ensure_dir(work_dir)
    ensure_dir(out_dir)
    ensure_dir(os.path.join(out_dir, "data"))
    ensure_dir(os.path.join(out_dir, "figures"))

    case: Dict[str, Any] = {}
    input_dir = "/input"
    if case_path and os.path.exists(case_path):
        case = load_case(case_path)
        input_dir = os.path.dirname(os.path.abspath(case_path))
    elif image_path:
        case = {"case_id": os.path.splitext(os.path.basename(image_path))[0],
                "task": "extract chart data", "image": image_path}
        input_dir = os.path.dirname(os.path.abspath(image_path))
    case_id = str(case.get("case_id") or case.get("id") or "case")
    task = str(case.get("task") or case.get("question") or case.get("prompt") or "")

    skeleton = {
        "case_id": case_id,
        "status": "partial",
        "chart_reading": {
            "figure_type": "unknown", "panels": [], "axes": {}, "series": [],
            "peaks": [], "statistics": [], "tables": [], "direct_readable": [],
            "inference": [], "cannot_determine": [], "microscopy": [],
        },
        "sources": [],
        "uncertainty": [{"what": "pipeline started", "why": "analysis not finished",
                         "how_checked": "none"}],
        "changes": [{"at": now_iso(), "what": "skeleton written", "status": "partial"}],
        "artifacts": [],
        "task": task,
    }
    try:
        skeleton.update(fill_contract(case, skeleton) if case else {})
    except Exception:
        pass
    cc.save_json(os.path.join(out_dir, "result.json"), skeleton)

    materials = discover_materials(case, input_dir) if case else {"images": [], "tables": [], "pdfs": [], "texts": [], "other": []}
    if image_path:
        materials["images"] = [image_path] + [p for p in materials["images"] if p != image_path]
    missing = []
    for group in materials.values():
        for p in group:
            if not os.path.exists(p):
                missing.append(p)
    if missing:
        skeleton["uncertainty"].append({"what": "missing files", "why": ", ".join(missing[:10]),
                                        "how_checked": "os.path.exists"})
    images = [p for p in materials["images"] if os.path.exists(p)][:max_images]
    pdfs = [p for p in materials["pdfs"] if os.path.exists(p)]
    tables = [p for p in materials["tables"] if os.path.exists(p)
              and os.path.basename(p).lower() != "material.json"]

    for pdf in pdfs:
        rendered = render_pdf(pdf, os.path.join(work_dir, "pdf", _slug(os.path.basename(pdf))))
        if rendered:
            images.extend(rendered[:max_images])
        else:
            skeleton["uncertainty"].append({"what": f"PDF render failed: {pdf}",
                                            "why": "no PyMuPDF/pdftoppm", "how_checked": "render_pdf"})

    panels_out: List[Dict[str, Any]] = []
    all_sources: List[Dict[str, Any]] = []
    all_uncertainty: List[Dict[str, Any]] = []
    all_artifacts: List[str] = []
    figure_types: List[str] = []
    axes_first: Dict[str, Any] = {}
    all_series: List[Dict[str, Any]] = []
    all_peaks: List[Dict[str, Any]] = []
    all_stats: List[Dict[str, Any]] = []
    all_tables: List[Dict[str, Any]] = []
    all_micro: List[Dict[str, Any]] = []
    scale_bar: Dict[str, Any] = {}
    image_stats: Dict[str, Dict[str, Any]] = {}
    photo_images: Dict[str, str] = {}

    # ---------------------------------------------------------- organizer scope
    scope_in = case.get("organizer_supplied_scope", {}) or {}
    required_images: List[str] = []
    for item in scope_in.get("required_actual_image_files", []) or []:
        f = item.get("file") if isinstance(item, dict) else item
        if f:
            p = f if os.path.isabs(str(f)) else os.path.join(input_dir, str(f))
            required_images.append(os.path.normpath(p))
    for p in required_images:
        if os.path.exists(p) and p not in images:
            images.append(p)
    required_tables = [str(x) for x in (scope_in.get("required_literal_source_table_ids") or [])]

    # material.json: literal tables (C01-P003 etc.) live here, not in a CSV
    material_files = [p for p in (materials.get("tables", []) + materials.get("texts", [])
                                  + materials.get("other", []))
                      if os.path.basename(p).lower() == "material.json"]
    if not material_files:
        mf = os.path.join(input_dir, "material.json")
        if os.path.exists(mf):
            material_files = [mf]
    material_tables: List[Dict[str, Any]] = []
    unprovided_figures: List[Dict[str, Any]] = []
    for mf in material_files:
        try:
            with open(mf, "r", encoding="utf-8-sig") as f:
                mobj = json.load(f)
            try:
                unprovided_figures.extend(tb.find_unprovided_figures(mobj))
            except Exception:
                pass
            for t in tb.extract_tables_from_obj(mobj, mf):
                summ = tb.summarize_table(t, max_rows_in_result=10000)
                summ["path"] = rel_to(mf, input_dir) if os.path.isabs(mf) else mf
                summ["source_id"] = (t.get("source_id") or t.get("paragraph_id")
                                     or summ.get("source_id") or "")
                summ["caption"] = t.get("caption") or summ.get("caption") or ""
                material_tables.append(summ)
        except Exception as e:
            all_uncertainty.append({"what": f"material.json parse failed: {mf}",
                                    "why": str(e), "how_checked": "tables.extract_tables_from_obj"})
    for t in material_tables:
        all_tables.append(t)
        all_artifacts.append(t.get("path", ""))

    for img_i, img in enumerate(images):
        stem = _slug(os.path.splitext(os.path.basename(img))[0]) or f"image{img_i+1}"
        iwork = os.path.join(work_dir, stem)
        ensure_dir(iwork)
        try:
            rgb, w, h = cc.load_rgb(img)
        except Exception as e:
            all_uncertainty.append({"what": f"image unreadable: {img}", "why": str(e),
                                    "how_checked": "PIL open"})
            continue
        try:
            if cc.np is not None:
                _arr = cc.np.asarray(rgb)
                _white = float((_arr.min(axis=2) > 235).mean())
                _q = (_arr // 16).astype(cc.np.int32)
                _packed = _q[..., 0] * 256 + _q[..., 1] * 16 + _q[..., 2]
                _uniq = int(len(cc.np.unique(_packed[::4, ::4])))
            else:
                _white = 1.0
                _uniq = 0
        except Exception:
            _white = 1.0
            _uniq = 0
        image_stats[img] = {"white_frac": _white, "unique_colors": _uniq, "w": w, "h": h}
        # quick photo/schematic check: no real tick marks and not a clean white chart
        try:
            _gray = cc.to_gray(rgb, w, h)
            _bin = cc.binary_dark(_gray)
            _box = cc.find_plot_box(_bin, w, h)
            if _box:
                _area_frac = ((_box.get("right_x", 0) - _box.get("left_x", 0))
                              * (_box.get("bottom_y", 0) - _box.get("top_y", 0))
                              / max(1.0, float(w * h)))
            else:
                _area_frac = 0.0
            _ticks = cc.find_ticks(_bin, _box, w, h) if _box else {"x_ticks_px": [], "y_ticks_px": []}
            def _regular(ts):
                ts = sorted(ts)
                if len(ts) < 3:
                    return False
                ds = [b - a for a, b in zip(ts, ts[1:]) if b > a]
                if not ds:
                    return False
                m = sum(ds) / len(ds)
                if m <= 0:
                    return False
                sd = (sum((d - m) ** 2 for d in ds) / len(ds)) ** 0.5
                return sd / m < 0.35
            _has_ticks = (_regular(_ticks.get("x_ticks_px", []))
                          or _regular(_ticks.get("y_ticks_px", [])))
        except Exception:
            _has_ticks = True
        try:
            _sb = dg.detect_scale_bar(rgb, w, h)
        except Exception:
            _sb = None
        if not _has_ticks and not _sb and (
                _white < 0.60 or _uniq > 1200
                or (_area_frac < 0.10 and _white < 0.75 and _uniq < 600)):
            photo_images[img] = ("no regular tick marks and no large plot box; "
                                 "photo or schematic has no quantitative object in this image")
            continue
        gray = cc.to_gray(rgb, w, h)
        binary = cc.binary_dark(gray)
        pboxes = cc.panel_boxes(binary, w, h)
        override = _read_override(iwork)
        for pi, pbox in enumerate(pboxes):
            pid = chr(ord("a") + pi) if pi < 26 else str(pi + 1)
            # Try to read a panel label like (a) / (b) from the top-left corner.
            try:
                lab_box = {"x0": pbox["x0"], "y0": pbox["y0"],
                           "x1": min(w - 1, pbox["x0"] + 140), "y1": min(h - 1, pbox["y0"] + 60)}
                lab_path = os.path.join(iwork, f"panel_label_{pi+1}.png")
                cc.save_crop(lab_path, rgb, lab_box)
                lab_text = cc.ocr_image(lab_path, psm=7)
                m = re.search(r"\(?\s*([a-zA-Z])\s*\)", lab_text or "")
                if m:
                    pid = m.group(1).lower()
            except Exception:
                pass
            try:
                pan = analyze_panel(rgb, w, h, pbox, pid, iwork, out_dir,
                                    override=override, ocr_text="")
            except Exception as e:
                all_uncertainty.append({"what": f"panel {pid} failed: {img}", "why": str(e),
                                        "how_checked": "analyze_panel"})
                continue
            pan["image"] = rel_to(img, input_dir) if os.path.isabs(img) else img
            pan["image_path"] = img
            pan["image_size"] = [w, h]
            if pan["chart_type"] == "microscopy":
                try:
                    mic = analyze_microscopy(rgb, w, h, pbox, iwork, out_dir, pid)
                    mic["image"] = pan["image"]
                    all_micro.append(mic)
                    if mic.get("scale_bar"):
                        scale_bar = mic["scale_bar"]
                except Exception as e:
                    all_uncertainty.append({"what": f"microscopy {pid} failed", "why": str(e),
                                            "how_checked": "analyze_microscopy"})
            panels_out.append(pan)
            figure_types.append(pan["chart_type"])
            if not axes_first and pan.get("axes"):
                axes_first = pan["axes"]
            for s in pan.get("series", []):
                s["image"] = pan["image"]
                all_series.append(s)
            for p in pan.get("peaks", []):
                p["image"] = pan["image"]
                all_peaks.append(p)
            all_stats.extend(pan.get("bar_statistics", []))
            if pan.get("overlay"):
                all_artifacts.append(pan["overlay"])
            all_artifacts.extend([s.get("csv") for s in pan.get("series", []) if s.get("csv")])
            all_sources.append({
                "file": pan["image"], "panel": pid, "bbox_px": [pbox["x0"], pbox["y0"], pbox["x1"], pbox["y1"]],
                "plot_box_px": [pan["plot_box"]["x0"], pan["plot_box"]["y0"], pan["plot_box"]["x1"], pan["plot_box"]["y1"]],
                "what": f"{pan['chart_type']} axes+series", "sha256": cc.sha256_file(img),
                "axes_json": pan.get("axes_json"),
            })
            if pan["calibration_confidence"]["x"] < 0.5 or pan["calibration_confidence"]["y"] < 0.5:
                all_uncertainty.append({
                    "what": f"panel {pid} calibration low confidence",
                    "why": f"x={pan['calibration_confidence']['x']:.2f}, y={pan['calibration_confidence']['y']:.2f}; OCR labels may be missing",
                    "how_checked": "axes.json + axis_crops; write calib_override.json and rerun",
                })

    for tpath in tables:
        try:
            t = tb.read_table(tpath)
            summ = tb.summarize_table(t)
            summ["path"] = rel_to(tpath, input_dir) if os.path.isabs(tpath) else tpath
            summ["source_id"] = os.path.splitext(os.path.basename(tpath))[0]
            all_tables.append(summ)
            all_artifacts.append(summ["path"])
        except Exception as e:
            all_uncertainty.append({"what": f"table read failed: {tpath}", "why": str(e),
                                    "how_checked": "tables.read_table"})
    for t in all_tables:
        all_sources.append({
            "file": t.get("path"), "source_id": t.get("source_id"),
            "what": "literal table", "rows": t.get("n_rows"),
            "columns": t.get("columns", []), "units": t.get("units", {}),
        })
    cross = []
    if all_series and all_tables:
        try:
            t0 = tb.read_table(tables[0])
            cross = tb.crosscheck_series(all_series, t0)
        except Exception:
            cross = []

    # ---------------------------------------------------------- image/scope summary
    images_summary: List[Dict[str, Any]] = []
    not_applicable: List[Dict[str, Any]] = []
    for img in images:
        pans = [p for p in panels_out if p.get("image_path") == img]
        rel = rel_to(img, input_dir) if os.path.isabs(img) else img
        sid = os.path.basename(img)
        if img in photo_images:
            reason = photo_images[img]
            not_applicable.append({"file": rel, "source_id": sid,
                                   "reason": reason, "location": "whole image"})
            images_summary.append({
                "file": rel, "source_id": sid, "type": "photo_or_schematic",
                "quantitative": False, "panels": [],
                "not_applicable_reason": reason,
            })
            continue
        if not pans:
            images_summary.append({
                "file": rel, "source_id": sid, "type": "unreadable",
                "quantitative": False, "panels": [],
                "not_applicable_reason": "image could not be analyzed",
            })
            continue
        has_data = any(p.get("series") or p.get("bars") or p.get("peaks") for p in pans)
        has_micro = any(m.get("n_objects", 0) > 0 for m in all_micro
                        if any(m.get("panel") == p["panel"] for p in pans))
        quant = bool(has_data or has_micro)
        reason = None
        if not quant:
            reason = ("no axes/ticks/scale bar/data objects; "
                      "photo or schematic has no quantitative object in this image")
            not_applicable.append({"file": rel, "source_id": sid,
                                   "reason": reason, "location": "whole image"})
        first_axes = next((p.get("axes") for p in pans if p.get("axes")), {})
        images_summary.append({
            "file": rel, "source_id": sid,
            "type": "chart" if has_data else ("microscopy" if has_micro else "photo_or_schematic"),
            "quantitative": quant,
            "panels": [p.get("panel") for p in pans],
            "axes": first_axes,
            "series": [s.get("name") for p in pans for s in p.get("series", [])],
            "not_applicable_reason": reason,
        })

    for na in not_applicable:
        all_sources.append({
            "file": na.get("file"), "source_id": na.get("source_id"),
            "what": "photo/schematic; not applicable",
            "reason": na.get("reason"),
        })

    covered_image_paths = [p for p in required_images if os.path.exists(p)] if required_images else images
    covered_images = [rel_to(p, input_dir) if os.path.isabs(p) else p for p in covered_image_paths]
    missing_images = [rel_to(p, input_dir) if os.path.isabs(p) else p
                      for p in required_images if not os.path.exists(p)]
    covered_tables = [t.get("source_id") for t in all_tables if t.get("source_id")]
    _norm_id = lambda x: str(x or "").strip().upper()
    _covered = {_norm_id(x) for x in covered_tables}
    missing_tables = [tid for tid in required_tables if _norm_id(tid) not in _covered]
    # caption-only figures named in the paper but without supplied pixels
    _seen_fig = set()
    unprovided: List[Dict[str, Any]] = []
    for f in unprovided_figures:
        key = f.get("figure_id") or f.get("caption")
        if key in _seen_fig:
            continue
        _seen_fig.add(key)
        unprovided.append(f)
    scope = {
        "required_images": [rel_to(p, input_dir) if os.path.isabs(p) else p for p in required_images],
        "required_tables": required_tables,
        "covered_images": covered_images,
        "covered_tables": covered_tables,
        "missing_images": missing_images,
        "missing_tables": missing_tables,
        "not_applicable": not_applicable,
        "unprovided_figures": unprovided,
        "gaps": scope_in.get("unprovided_objects", ""),
        "task": scope_in.get("task", ""),
        "source_fidelity": scope_in.get("source_fidelity", ""),
    }
    if missing_images:
        all_uncertainty.append({"what": "required images missing",
                                "why": ", ".join(missing_images[:10]),
                                "how_checked": "organizer_supplied_scope.required_actual_image_files"})
    if missing_tables:
        all_uncertainty.append({"what": "required literal tables missing",
                                "why": ", ".join(missing_tables[:10]),
                                "how_checked": "organizer_supplied_scope.required_literal_source_table_ids"})
    if unprovided:
        all_uncertainty.append({
            "what": "caption-only figures without supplied pixels",
            "why": "; ".join(f"{f.get('figure_id') or 'figure'}: {f.get('caption', '')[:80]}"
                             for f in unprovided[:8]),
            "how_checked": "material.json figure captions with no image file; listed as gaps, not reconstructed",
        })

    if len(panels_out) > 1:
        fig_type = "multi_panel"
    elif figure_types:
        fig_type = figure_types[0]
    elif not_applicable and all_tables:
        fig_type = "photo_or_schematic+table"
    elif not_applicable:
        fig_type = "photo_or_schematic"
    elif all_tables:
        fig_type = "table"
    else:
        fig_type = "unknown"

    analysis = {
        "case_id": case_id,
        "status": "partial",
        "task": task,
        "task_instruction": case.get("task_instruction", task),
        "source": case.get("source", {}),
        "caption": case.get("caption", ""),
        "scope": scope,
        "images": images_summary,
        "tables": all_tables,
        "chart_reading": {
            "figure_type": fig_type,
            "panels": [{"id": p["panel"], "bbox_px": [p["panel_box"]["x0"], p["panel_box"]["y0"],
                                                     p["panel_box"]["x1"], p["panel_box"]["y1"]],
                        "chart_type": p["chart_type"], "overlay": p.get("overlay"),
                        "calibration_confidence": p.get("calibration_confidence", {}),
                        "axes_json": p.get("axes_json"),
                        "calibration_request": p.get("calibration_request")}
                       for p in panels_out],
            "axes": axes_first,
            "series": all_series,
            "peaks": all_peaks,
            "statistics": all_stats,
            "scale_bar": scale_bar,
            "tables": all_tables,
            "microscopy": all_micro,
            "direct_readable": [],
            "inference": [],
            "cannot_determine": [],
            "crosscheck": cross,
        },
        "sources": all_sources,
        "uncertainty": all_uncertainty,
        "artifacts": sorted(set([a for a in all_artifacts if a])),
        "changes": [{"at": now_iso(), "what": "full pass", "status": "partial"}],
        "confidence": 0.0,
    }
    try:
        it.make_reading(analysis)
    except Exception as e:
        analysis["uncertainty"].append({"what": "interpretation failed", "why": str(e),
                                        "how_checked": "interpret.make_reading"})
    confs = []
    for p in panels_out:
        confs.extend([p["calibration_confidence"]["x"], p["calibration_confidence"]["y"]])
    analysis["confidence"] = float(sum(confs) / len(confs)) if confs else 0.0
    if all_series:
        analysis["uncertainty"].append({
            "what": "逐点数值不确定度",
            "why": "y_unc = 半像素 + 同列像素散布，已换算到数据单位；线宽越大，不确定度越大。",
            "how_checked": "见各 series CSV 的 y_unc 列与 overlay.png；对数轴在 log10 空间。",
        })
    if any((p.get("axes", {}).get("x", {}) or {}).get("source") == "override"
           or (p.get("axes", {}).get("y", {}) or {}).get("source") == "override" for p in panels_out):
        analysis["uncertainty"].append({
            "what": "刻度数值来源",
            "why": "标定使用 Agent 从 axis_crops 读出的刻度值（calib_override.json），不是脚本 OCR。",
            "how_checked": "回到原图核对 2-3 个刻度；见 axes.json 的 ticks_px/ticks_val。",
        })

    if not images and not tables and not material_tables:
        analysis["status"] = "input_error"
        analysis["uncertainty"].append({"what": "no materials", "why": "no image/table/material.json found",
                                        "how_checked": "discover_materials"})
    elif missing_images or missing_tables:
        analysis["status"] = "partial"
    elif not all_series and not all_tables and not all_micro:
        analysis["status"] = "insufficient_evidence"
        analysis["uncertainty"].append({"what": "no quantitative data extracted",
                                        "why": "no axes/ticks/data objects and no tables",
                                        "how_checked": "pipeline"})
    elif all_uncertainty and any("low confidence" in str(u.get("what", "")) for u in all_uncertainty):
        analysis["status"] = "partial"
    else:
        analysis["status"] = "ok"
    if analysis["status"] != "ok" and not analysis["uncertainty"]:
        analysis["uncertainty"].append({"what": "status not ok", "why": "see status",
                                        "how_checked": "pipeline"})

    result: Dict[str, Any] = {
        "case_id": case_id,
        "status": analysis["status"],
        "chart_reading": analysis["chart_reading"],
        "sources": analysis["sources"],
        "uncertainty": analysis["uncertainty"],
        "changes": analysis["changes"],
        "artifacts": analysis["artifacts"],
        "task": task,
        "confidence": analysis["confidence"],
    }
    mapped: Dict[str, Any] = {}
    if case:
        try:
            mapped = fill_contract(case, analysis)
            result.update(mapped)
        except Exception as e:
            result["contract_error"] = str(e)
    result["case_id"] = case_id
    # keep the contract status enum when the case provides one
    if "status" not in mapped:
        result["status"] = analysis["status"]
    cc.save_json(os.path.join(out_dir, "result.json"), result)

    write_report(os.path.join(out_dir, "report.md"), analysis, result)
    result["artifacts"] = sorted(set(result.get("artifacts", []) + ["report.md", "result.json"]))
    cc.save_json(os.path.join(out_dir, "result.json"), result)

    try:
        import validate as vd
        v = vd.validate(os.path.join(out_dir, "result.json"), case_path, out_dir)
    except Exception as e:
        v = {"ok": False, "issues": [{"code": "validate_error", "detail": str(e)}],
             "warnings": [], "next_action": "fix_contract"}
    return {"result": result, "validation": v, "work_dir": work_dir, "out_dir": out_dir,
            "materials": {k: len(v) for k, v in materials.items()}}


def write_report(path: str, analysis: Dict[str, Any], result: Dict[str, Any]) -> None:
    cr = analysis.get("chart_reading", {})
    lines = []
    lines.append(f"# 图表解析报告 — {analysis.get('case_id')}\n")
    lines.append(f"- 状态：`{analysis.get('status')}`")
    lines.append(f"- 图型：`{cr.get('figure_type')}`")
    lines.append(f"- 面板数：{len(cr.get('panels', []))}")
    lines.append(f"- 系列数：{len(cr.get('series', []))}")
    lines.append(f"- 表格数：{len(cr.get('tables', []))}")
    lines.append(f"- 总体标定置信度：{analysis.get('confidence', 0):.2f}\n")
    lines.append("## 轴与标定\n")
    for ax in ("x", "y", "y2"):
        a = cr.get("axes", {}).get(ax)
        if a:
            lines.append(f"- {ax}: type={a.get('axis_type', 'unknown')}, unit={a.get('unit', 'unknown')}, "
                         f"r2={a.get('r2', 'n/a')}, source={a.get('source', 'n/a')}")
    lines.append("\n## 系列\n")
    for s in cr.get("series", []):
        lines.append(f"- `{s.get('name')}` (panel {s.get('panel')}): n={s.get('n')}, "
                     f"method={s.get('method')}, csv=`{s.get('csv')}`")
        t = s.get("trend", {})
        if t:
            lines.append(f"  - trend={t.get('monotonic')}, slope={cc.fmt_num(t.get('linear_slope'))}, "
                         f"R2={cc.fmt_num(t.get('linear_r2'), 3)}")
    lines.append("\n## 峰\n")
    for p in cr.get("peaks", [])[:20]:
        lines.append(f"- panel {p.get('panel')}: x={cc.fmt_num(p.get('x'))} {p.get('x_unit', '')}, "
                     f"prominence={cc.fmt_num(p.get('prominence'))}, FWHM={cc.fmt_num(p.get('fwhm'))}")
    lines.append("\n## 统计\n")
    for st in cr.get("statistics", [])[:30]:
        lines.append(f"- {st.get('group')}: mean={cc.fmt_num(st.get('mean'))} {st.get('unit', '')}, "
                     f"error={cc.fmt_num(st.get('error'))}, type={st.get('error_type')}")
    lines.append("\n## 直接可读\n")
    for d in cr.get("direct_readable", [])[:40]:
        lines.append(f"- {d.get('text')}  \n  证据：{d.get('evidence')}")
    lines.append("\n## 合理推断\n")
    for d in cr.get("inference", [])[:20]:
        lines.append(f"- {d.get('text')}  \n  依据：{d.get('basis')}")
    lines.append("\n## 无法判断\n")
    for d in cr.get("cannot_determine", [])[:20]:
        lines.append(f"- {d.get('item')}：{d.get('why')}（需要：{d.get('need')}）")
    lines.append("\n## 不确定度\n")
    for u in analysis.get("uncertainty", [])[:30]:
        lines.append(f"- {u.get('what')}：{u.get('why')}（检查：{u.get('how_checked')}）")
    lines.append("\n## 证据文件\n")
    for a in analysis.get("artifacts", [])[:60]:
        lines.append(f"- `{a}`")
    lines.append("\n## 变更记录\n")
    for c in analysis.get("changes", []):
        lines.append(f"- {c.get('at')} — {c.get('what')} ({c.get('status')})")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser(description="科研图表解析 pipeline")
    ap.add_argument("--case", default=None, help="/input/case.json")
    ap.add_argument("--image", default=None, help="单图调试")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--reuse", action="store_true", help="复用已有中间结果（当前实现仍会重算，保留参数兼容）")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    a = ap.parse_args(argv)
    if not a.case and not a.image:
        if os.path.exists("/input/case.json"):
            a.case = "/input/case.json"
        else:
            print("ERROR: need --case or --image", file=sys.stderr)
            return 2
    t0 = time.time()
    try:
        out = run(a.case, a.image, a.work, a.out, reuse=a.reuse)
    except Exception as e:
        ensure_dir(a.out)
        # Emit a contract-valid object even when analysis crashes. The status
        # enum is fixed by the runtime contract (answered|partial|
        # insufficient_evidence|input_error) — never emit "failed".
        cid = os.path.splitext(os.path.basename(a.case or a.image or "case"))[0]
        try:
            if a.case and os.path.exists(a.case):
                with open(a.case, "r", encoding="utf-8-sig") as f:
                    _c = json.load(f)
                if isinstance(_c, dict) and _c.get("case_id"):
                    cid = str(_c.get("case_id"))
        except Exception:
            pass
        _why = f"{type(e).__name__}: {e}"
        fail = {
            "case_id": cid,
            "status": "input_error",
            "result": {
                "case_id": cid,
                "task_instruction": "",
                "source": {},
                "summary": "pipeline crashed before producing a reading; see uncertainties",
                "error": _why,
            },
            "claims": [{
                "kind": "input_error",
                "text": "输入材料无法解析，未产生任何读数。",
                "evidence": _why,
                "source_id": cid,
                "location": "case input",
                "quote": _why[:200],
                "confidence": 0.0,
            }],
            "uncertainties": [{
                "what": "pipeline crashed",
                "why": _why,
                "how_checked": "python traceback; no measurements were produced",
                "action": "treat as input_error and re-run after fixing the report",
            }],
        }
        cc.save_json(os.path.join(a.out, "result.json"), fail)
        print(json.dumps(fail, ensure_ascii=False, indent=2))
        return 1
    elapsed = time.time() - t0
    summary = {
        "status": out["result"].get("status"),
        "case_id": out["result"].get("case_id"),
        "elapsed_s": round(elapsed, 2),
        "materials": out.get("materials"),
        "validation": out.get("validation"),
        "out_dir": out.get("out_dir"),
        "next_action": out.get("validation", {}).get("next_action", "verify"),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if out.get("validation", {}).get("ok") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
