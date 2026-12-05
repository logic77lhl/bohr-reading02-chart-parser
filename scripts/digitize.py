# -*- coding: utf-8 -*-
"""digitize.py — 从图表像素中提取曲线、散点、柱、箱线、误差线、峰和比例尺。

输入是 chart_core 的 RGB 数组与绘图区 box；输出是带 x_px/y_px 证据的
数据点字典。所有数据坐标换算由调用方传入的 calib（calibrate_axis 结果）
完成；本模块不猜刻度数值。
"""
from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

try:
    import numpy as np  # type: ignore
except Exception:  # pragma: no cover
    np = None

from chart_core import (
    color_dist,
    fmt_num,
    is_dark,
    is_grayish,
    is_light,
    linear_fit,
    mean,
    median,
    predict,
    stdev,
)


# ---------------------------------------------------------------- masks
def _pix(rgb: Any, x: int, y: int) -> Tuple[int, int, int]:
    if np is not None:
        p = rgb[y, x]
        return int(p[0]), int(p[1]), int(p[2])
    p = rgb[y][x]
    return int(p[0]), int(p[1]), int(p[2])


def _mask_color(rgb: Any, box: Dict[str, int], target: Sequence[int], tol: int) -> Any:
    x0, y0, x1, y1 = box["x0"], box["y0"], box["x1"], box["y1"]
    if np is not None:
        sub = np.asarray(rgb, dtype=np.int16)[y0:y1 + 1, x0:x1 + 1]
        return (np.abs(sub - np.asarray(target, dtype=np.int16)).max(axis=2) <= tol)
    mask = []
    for y in range(y0, y1 + 1):
        row = []
        for x in range(x0, x1 + 1):
            row.append(color_dist(_pix(rgb, x, y), target) <= tol)
        mask.append(row)
    return mask


def _mask_dark(rgb: Any, box: Dict[str, int], thresh: int = 110,
               exclude_grid: bool = True) -> Any:
    x0, y0, x1, y1 = box["x0"], box["y0"], box["x1"], box["y1"]
    if np is not None:
        sub = np.asarray(rgb, dtype=np.int16)[y0:y1 + 1, x0:x1 + 1]
        dark = sub.max(axis=2) < thresh
        if exclude_grid:
            mx = sub.max(axis=2)
            mn = sub.min(axis=2)
            gray = (mx - mn) < 16
            light = mn > 150
            dark = dark & ~(gray & light)
        return dark
    mask = []
    for y in range(y0, y1 + 1):
        row = []
        for x in range(x0, x1 + 1):
            c = _pix(rgb, x, y)
            d = max(c) < thresh
            if exclude_grid and d and is_grayish(c, 16) and min(c) > 150:
                d = False
            row.append(d)
        mask.append(row)
    return mask


def _mask_any(rgb: Any, box: Dict[str, int], thresh: int = 235) -> Any:
    """Non-white mask (for microscopy / black-on-white structures)."""
    x0, y0, x1, y1 = box["x0"], box["y0"], box["x1"], box["y1"]
    if np is not None:
        sub = np.asarray(rgb, dtype=np.int16)[y0:y1 + 1, x0:x1 + 1]
        return sub.min(axis=2) < thresh
    return [[min(_pix(rgb, x, y)) < thresh for x in range(x0, x1 + 1)]
            for y in range(y0, y1 + 1)]


# ---------------------------------------------------------------- connected components
def _label_components(mask: Any, min_area: int = 8, max_area: int = 100000) -> List[Dict[str, Any]]:
    """Connected components (4/8-connectivity) of a boolean mask.

    Uses scipy.ndimage.label when available; otherwise a run-based union-find.
    Returns [{"area", "bbox":[x0,y0,x1,y1], "cx","cy", "w","h"}] in mask-local coords.
    """
    if np is not None:
        m = np.asarray(mask, dtype=bool)
        try:
            from scipy import ndimage  # type: ignore
            lab, n = ndimage.label(m, structure=np.ones((3, 3), dtype=int))
            out = []
            for i in range(1, n + 1):
                ys, xs = np.where(lab == i)
                area = len(xs)
                if area < min_area or area > max_area:
                    continue
                out.append({
                    "area": int(area),
                    "bbox": [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())],
                    "cx": float(xs.mean()), "cy": float(ys.mean()),
                    "w": int(xs.max() - xs.min() + 1), "h": int(ys.max() - ys.min() + 1),
                })
            return out
        except Exception:
            pass
        # run-based union-find
        h, w = m.shape
        parent: Dict[int, int] = {}

        def find(a):
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        runs_by_row: List[List[Tuple[int, int, int]]] = []
        run_id = 0
        for y in range(h):
            row = m[y]
            if not row.any():
                runs_by_row.append([])
                continue
            padded = np.concatenate(([False], row, [False]))
            d = np.diff(padded.astype(np.int8))
            starts = np.where(d == 1)[0]
            ends = np.where(d == -1)[0] - 1
            runs = []
            for s, e in zip(starts, ends):
                parent[run_id] = run_id
                runs.append((int(s), int(e), run_id))
                run_id += 1
            runs_by_row.append(runs)
        for y in range(1, h):
            prev = runs_by_row[y - 1]
            cur = runs_by_row[y]
            j = 0
            for s, e, rid in cur:
                while j < len(prev) and prev[j][1] < s - 1:
                    j += 1
                k = j
                while k < len(prev) and prev[k][0] <= e + 1:
                    union(rid, prev[k][2])
                    k += 1
        groups: Dict[int, List[Tuple[int, int, int]]] = {}
        for y, runs in enumerate(runs_by_row):
            for s, e, rid in runs:
                groups.setdefault(find(rid), []).append((y, s, e))
        out = []
        for rid, cells in groups.items():
            area = sum(e - s + 1 for _, s, e in cells)
            if area < min_area or area > max_area:
                continue
            ys = [c[0] for c in cells]
            xs0 = min(c[1] for c in cells)
            xs1 = max(c[2] for c in cells)
            out.append({
                "area": int(area),
                "bbox": [int(xs0), int(min(ys)), int(xs1), int(max(ys))],
                "cx": float(sum((c[1] + c[2]) / 2 for c in cells) / len(cells)),
                "cy": float(sum(c[0] for c in cells) / len(cells)),
                "w": int(xs1 - xs0 + 1), "h": int(max(ys) - min(ys) + 1),
            })
        return out
    # pure python BFS
    h = len(mask)
    w = len(mask[0]) if h else 0
    seen = [[False] * w for _ in range(h)]
    out = []
    for y in range(h):
        for x in range(w):
            if not mask[y][x] or seen[y][x]:
                continue
            stack = [(x, y)]
            seen[y][x] = True
            cells = []
            while stack:
                cx, cy = stack.pop()
                cells.append((cx, cy))
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        nx, ny = cx + dx, cy + dy
                        if 0 <= nx < w and 0 <= ny < h and mask[ny][nx] and not seen[ny][nx]:
                            seen[ny][nx] = True
                            stack.append((nx, ny))
            area = len(cells)
            if area < min_area or area > max_area:
                continue
            xs = [c[0] for c in cells]
            ys = [c[1] for c in cells]
            out.append({
                "area": int(area),
                "bbox": [min(xs), min(ys), max(xs), max(ys)],
                "cx": float(mean(xs)), "cy": float(mean(ys)),
                "w": max(xs) - min(xs) + 1, "h": max(ys) - min(ys) + 1,
            })
    return out


# ---------------------------------------------------------------- column tracing
def _column_segments(mask: Any, x: int) -> List[List[int]]:
    """Contiguous True runs in a column of a local mask (y local)."""
    if np is not None:
        col = np.asarray(mask)[:, x]
        if not col.any():
            return []
        padded = np.concatenate(([False], col, [False]))
        d = np.diff(padded.astype(np.int8))
        starts = np.where(d == 1)[0]
        ends = np.where(d == -1)[0] - 1
        return [list(range(int(s), int(e) + 1)) for s, e in zip(starts, ends)]
    segs, cur = [], []
    for y, v in enumerate(mask):
        if v:
            cur.append(y)
        elif cur:
            segs.append(cur)
            cur = []
    if cur:
        segs.append(cur)
    return segs


def trace_mask_columns(mask: Any, box: Dict[str, int], calib_x: Dict[str, Any],
                       calib_y: Dict[str, Any], x_range_px: Optional[Sequence[int]] = None,
                       continuity: bool = True) -> List[Dict[str, Any]]:
    """Trace a boolean mask column by column, returning data points with evidence."""
    x0, y0, x1, y1 = box["x0"], box["y0"], box["x1"], box["y1"]
    h = y1 - y0 + 1
    w = x1 - x0 + 1
    if x_range_px is None:
        x_range_px = [0, w - 1]
    xs = range(max(0, int(x_range_px[0])), min(w - 1, int(x_range_px[1])) + 1)
    pts: List[Dict[str, Any]] = []
    prev_y = None
    for xl in xs:
        segs = _column_segments(mask, xl)
        if not segs:
            continue
        # choose segment closest to previous y (continuity), else longest
        if continuity and prev_y is not None:
            seg = min(segs, key=lambda s: abs((s[0] + s[-1]) / 2 - prev_y))
        else:
            seg = max(segs, key=len)
        yc = (seg[0] + seg[-1]) / 2.0
        prev_y = yc
        x_px = x0 + xl
        y_px = y0 + yc
        xv = predict(calib_x, x_px)
        yv = predict(calib_y, y_px)
        # uncertainty: half pixel + segment spread, converted to data units
        spread = max(0.5, (seg[-1] - seg[0]) / 2.0)
        y_hi = predict(calib_y, y_px - spread)
        y_lo = predict(calib_y, y_px + spread)
        y_unc = abs(y_hi - y_lo) / 2.0
        pts.append({
            "x": float(xv), "y": float(yv), "y_unc": float(y_unc),
            "x_px": int(x_px), "y_px": round(float(y_px), 2),
            "segment_len": len(seg), "n_segments": len(segs),
        })
    return pts


# ---------------------------------------------------------------- series
def extract_color_series(rgb: Any, box: Dict[str, int], target: Sequence[int], tol: int,
                         calib_x: Dict[str, Any], calib_y: Dict[str, Any],
                         x_range_px: Optional[Sequence[int]] = None) -> List[Dict[str, Any]]:
    mask = _mask_color(rgb, box, target, tol)
    return trace_mask_columns(mask, box, calib_x, calib_y, x_range_px=x_range_px)


def extract_dark_series(rgb: Any, box: Dict[str, int], calib_x: Dict[str, Any],
                        calib_y: Dict[str, Any], thresh: int = 110,
                        x_range_px: Optional[Sequence[int]] = None) -> List[Dict[str, Any]]:
    mask = _mask_dark(rgb, box, thresh=thresh)
    return trace_mask_columns(mask, box, calib_x, calib_y, x_range_px=x_range_px)


def detect_markers(rgb: Any, box: Dict[str, int], target: Optional[Sequence[int]] = None,
                   tol: int = 45, dark: bool = False,
                   min_area: int = 6, max_area: int = 600) -> List[Dict[str, Any]]:
    """Detect scatter markers / small symbols as connected components."""
    if dark:
        mask = _mask_dark(rgb, box, thresh=110)
    elif target is not None:
        mask = _mask_color(rgb, box, target, tol)
    else:
        mask = _mask_any(rgb, box, thresh=235)
    comps = _label_components(mask, min_area=min_area, max_area=max_area)
    out = []
    for c in comps:
        # filter elongated shapes (lines, text)
        aspect = c["w"] / max(1, c["h"])
        fill = c["area"] / max(1, c["w"] * c["h"])
        if aspect < 0.25 or aspect > 4.0:
            continue
        if fill < 0.15:
            continue
        out.append({
            "x_px": box["x0"] + c["cx"],
            "y_px": box["y0"] + c["cy"],
            "area_px": c["area"], "w_px": c["w"], "h_px": c["h"],
            "bbox_px": [box["x0"] + c["bbox"][0], box["y0"] + c["bbox"][1],
                        box["x0"] + c["bbox"][2], box["y0"] + c["bbox"][3]],
        })
    return out


# ---------------------------------------------------------------- bars
def detect_bars(rgb: Any, box: Dict[str, int], target: Optional[Sequence[int]] = None,
                tol: int = 45, dark: bool = False,
                min_width: int = 6, min_height: int = 6) -> List[Dict[str, Any]]:
    """Detect filled bars and their error bars.

    Filters by rectangularity, fill ratio, and baseline proximity so text,
    axes, legend boxes and stray marks are not reported as bars. A bar may
    include a narrow error-bar extension above the body; the body top is the
    first row whose width is at least 60% of the max width.
    """
    if dark:
        mask = _mask_dark(rgb, box, thresh=110)
    elif target is not None:
        mask = _mask_color(rgb, box, target, tol)
    else:
        mask = _mask_any(rgb, box, thresh=235)
    if np is not None:
        m = np.asarray(mask, dtype=bool)
    else:
        m = mask
    comps = _label_components(mask, min_area=min_width * min_height, max_area=10 ** 7)
    plot_h = box["y1"] - box["y0"] + 1
    baseline_local = plot_h - 1
    bars = []
    for c in comps:
        x0, y0, x1, y1 = c["bbox"]
        w, h = c["w"], c["h"]
        if w < min_width or h < min_height:
            continue
        fill = c["area"] / max(1, w * h)
        if fill < 0.55:
            continue
        if w / max(1, h) < 0.10 or w / max(1, h) > 10:
            continue
        widths = []
        for yy in range(y0, y1 + 1):
            if np is not None:
                widths.append(int(m[yy, x0:x1 + 1].sum()))
            else:
                widths.append(sum(1 for v in m[yy][x0:x1 + 1] if v))
        maxw = max(widths) if widths else 0
        if maxw < min_width:
            continue
        body_rows = [i for i, v in enumerate(widths) if v >= 0.6 * maxw]
        if len(body_rows) < min_height:
            continue
        body_top = y0 + body_rows[0]
        body_bottom = y0 + body_rows[-1]
        body_h = body_bottom - body_top + 1
        if body_h < min_height:
            continue
        # bar must sit on/near the baseline (bottom of plot area)
        if abs(body_bottom - baseline_local) > max(6, int(0.08 * plot_h)):
            continue
        # body must be reasonably rectangular
        rect_frac = len(body_rows) / max(1, (body_bottom - body_top + 1))
        if rect_frac < 0.55:
            continue
        # error bar: dark vertical line above the body, not part of the color mask
        cx_full = int(round(box["x0"] + c["cx"]))
        err_top_local = body_top
        search = 0
        for yy in range(body_top - 1, max(-1, body_top - 80), -1):
            yfull = box["y0"] + yy
            if yfull < 0 or yfull >= (len(rgb) if np is None else rgb.shape[0]):
                break
            found = False
            for xx in range(max(0, cx_full - 4), min((len(rgb[0]) if np is None else rgb.shape[1]), cx_full + 5)):
                pix = _pix(rgb, xx, yfull)
                if max(pix) < 120:
                    found = True
                    break
            if found:
                err_top_local = yy
                search += 1
            elif search > 0:
                break
        has_error = err_top_local < body_top - 1
        bars.append({
            "x_px": box["x0"] + c["cx"],
            "bar_left_px": box["x0"] + x0, "bar_right_px": box["x0"] + x1,
            "top_px": box["y0"] + body_top, "bottom_px": box["y0"] + body_bottom,
            "width_px": int(maxw), "height_px": int(body_h),
            "error_top_px": box["y0"] + err_top_local if has_error else None,
            "error_bottom_px": box["y0"] + body_top if has_error else None,
            "has_error_bar": bool(has_error),
            "area_px": c["area"],
        })
    bars.sort(key=lambda b: b["x_px"])
    return bars


def group_bars(bars: Sequence[Dict[str, Any]], tol: int = 12) -> List[List[Dict[str, Any]]]:
    groups: List[List[Dict[str, Any]]] = []
    for b in bars:
        if groups and abs(b["x_px"] - groups[-1][-1]["x_px"]) <= tol:
            groups[-1].append(b)
        else:
            groups.append([b])
    return groups


# ---------------------------------------------------------------- box plots
def detect_boxplots(rgb: Any, box: Dict[str, int], dark: bool = True) -> List[Dict[str, Any]]:
    """Heuristic box-plot detection: vertical boxes with a median line.

    Returns one record per candidate box with pixel positions of Q1/Q3/median
    and whisker endpoints. Agent must confirm whisker definition from caption.
    """
    mask = _mask_dark(rgb, box, thresh=120) if dark else _mask_any(rgb, box, thresh=235)
    comps = _label_components(mask, min_area=20, max_area=10 ** 7)
    boxes = []
    for c in comps:
        x0, y0, x1, y1 = c["bbox"]
        w, h = c["w"], c["h"]
        if w < 6 or h < 6:
            continue
        # box-like: width/height between 0.2 and 5, fill ratio > 0.3
        fill = c["area"] / max(1, w * h)
        if fill < 0.25 or w / max(1, h) > 5 or h / max(1, w) > 5:
            continue
        # find horizontal dark rows inside bbox (median line)
        rows = []
        for yy in range(y0, y1 + 1):
            if np is not None:
                cnt = int(np.asarray(mask)[yy, x0:x1 + 1].sum())
            else:
                cnt = sum(1 for v in mask[yy][x0:x1 + 1] if v)
            if cnt >= 0.6 * w:
                rows.append(yy)
        median_y = None
        if rows:
            # choose the row nearest the middle
            mid = (y0 + y1) / 2
            median_y = min(rows, key=lambda r: abs(r - mid))
        boxes.append({
            "x_px": box["x0"] + c["cx"],
            "q1_px": box["y0"] + y1,   # bottom of box (data y increases upward)
            "q3_px": box["y0"] + y0,   # top of box
            "median_px": box["y0"] + median_y if median_y is not None else None,
            "box_left_px": box["x0"] + x0, "box_right_px": box["x0"] + x1,
            "w_px": w, "h_px": h, "area_px": c["area"],
        })
    return boxes


# ---------------------------------------------------------------- peaks
def detect_peaks(x: Sequence[float], y: Sequence[float], prominence_frac: float = 0.05,
                 min_distance_frac: float = 0.01) -> List[Dict[str, Any]]:
    """Find peaks; uses scipy.signal.find_peaks when available, else local maxima."""
    n = min(len(x), len(y))
    if n < 5:
        return []
    xs = [float(v) for v in x[:n]]
    ys = [float(v) for v in y[:n]]
    order = sorted(range(n), key=lambda i: xs[i])
    xs = [xs[i] for i in order]
    ys = [ys[i] for i in order]
    span = max(ys) - min(ys)
    if span <= 0:
        return []
    prom = max(1e-12, span * prominence_frac)
    dist = max(1, int(n * min_distance_frac))
    try:
        from scipy.signal import find_peaks  # type: ignore
        idx, props = find_peaks(ys, prominence=prom, distance=dist)
        out = []
        for k, i in enumerate(idx):
            out.append({
                "index": int(i), "x": xs[i], "y": ys[i],
                "prominence": float(props["prominences"][k]),
                "left_base": float(props["left_bases"][k]),
                "right_base": float(props["right_bases"][k]),
            })
        return _add_fwhm(xs, ys, out)
    except Exception:
        pass
    # local maxima with prominence
    cand = []
    for i in range(1, n - 1):
        if ys[i] >= ys[i - 1] and ys[i] >= ys[i + 1]:
            # prominence = min left/right descent
            left_min = min(ys[:i + 1])
            right_min = min(ys[i:])
            p = ys[i] - max(left_min, right_min)
            if p >= prom:
                cand.append({"index": i, "x": xs[i], "y": ys[i], "prominence": float(p)})
    # enforce distance
    cand.sort(key=lambda d: d["y"], reverse=True)
    chosen = []
    for c in cand:
        if all(abs(c["index"] - o["index"]) >= dist for o in chosen):
            chosen.append(c)
    chosen.sort(key=lambda d: d["index"])
    return _add_fwhm(xs, ys, chosen)


def _add_fwhm(xs: Sequence[float], ys: Sequence[float], peaks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    for p in peaks:
        i = p["index"]
        half = p["y"] - 0.5 * p["prominence"]
        left = i
        while left > 0 and ys[left] > half:
            left -= 1
        right = i
        while right < len(ys) - 1 and ys[right] > half:
            right += 1
        p["fwhm"] = float(abs(xs[right] - xs[left])) if right > left else None
    return peaks


# ---------------------------------------------------------------- scale bar
def detect_scale_bar(rgb: Any, w: int, h: int, dark: bool = False) -> Optional[Dict[str, Any]]:
    """Find a long horizontal scale bar near the bottom of a microscopy image.

    Returns pixel endpoints and row. The label (e.g. "2 μm") is read by OCR or
    the Agent; this function only measures the bar.
    """
    if np is not None:
        a = np.asarray(rgb, dtype=np.int16)
        # bright bar on dark background or dark bar on bright background
        if dark:
            mask = a.max(axis=2) < 80
        else:
            mask = a.min(axis=2) > 220
        best = None
        for y in range(int(h * 0.72), h):
            row = mask[y]
            if not row.any():
                continue
            padded = np.concatenate(([False], row, [False]))
            d = np.diff(padded.astype(np.int8))
            starts = np.where(d == 1)[0]
            ends = np.where(d == -1)[0] - 1
            for s, e in zip(starts, ends):
                length = int(e - s + 1)
                if max(12, int(w * 0.03)) <= length <= int(w * 0.30):
                    # a real scale bar is an isolated segment; a white
                    # background row would be mostly bar and must be rejected
                    try:
                        row_frac = float(mask[y].mean())
                    except Exception:
                        row_frac = 1.0
                    if row_frac > 0.5:
                        continue
                    if best is None or length > best["length_px"]:
                        best = {"x0_px": int(s), "x1_px": int(e), "y_px": int(y),
                                "length_px": length}
        return best
    return None


# ---------------------------------------------------------------- orchestration
def extract_panel(rgb: Any, panel_box: Dict[str, int], calib_x: Dict[str, Any],
                  calib_y: Dict[str, Any], series_specs: Optional[Dict[str, Any]] = None,
                  chart_type: str = "line", x_range_px: Optional[Sequence[int]] = None) -> Dict[str, Any]:
    """Extract all requested series from one panel.

    series_specs: {"name": {"mode":"color","rgb":[...],"tol":45,"axis":"y"}}
    If None, auto-detect color clusters and dark curves.
    """
    out: Dict[str, Any] = {"series": [], "bars": [], "markers": [], "peaks": [], "boxes": []}
    specs = dict(series_specs or {})
    if not specs:
        # auto: top color clusters. A grayscale/black chart has no saturated
        # clusters, so fall back to a single dark trace; otherwise a dark
        # trace would mostly re-read axes, ticks and text as a fake series.
        from chart_core import color_clusters
        colors = color_clusters(rgb, panel_box, max_colors=5, min_count=30)
        for i, c in enumerate(colors):
            specs[f"series_{i + 1}"] = {"mode": "color", "rgb": c["rgb"], "tol": 55,
                                        "auto_color_count": c["count"]}
        if not colors:
            specs["dark_1"] = {"mode": "dark"}

    # Bar charts: detect bars per series, and expose bar tops as a series.
    if chart_type in ("bar", "mixed"):
        for name, spec in specs.items():
            if spec.get("mode") == "color":
                bars = detect_bars(rgb, panel_box, spec["rgb"], int(spec.get("tol", 45)))
            elif spec.get("mode") == "dark":
                bars = detect_bars(rgb, panel_box, dark=True)
            else:
                continue
            if not bars:
                continue
            out["bars"].extend([dict(b, series=name) for b in bars])
            pts = []
            for b in bars:
                pts.append({
                    "x": predict(calib_x, b["x_px"]),
                    "y": predict(calib_y, b["top_px"]),
                    "y_unc": abs(predict(calib_y, b["top_px"] + 0.5) - predict(calib_y, b["top_px"] - 0.5)) / 2,
                    "x_px": b["x_px"], "y_px": b["top_px"],
                    "segment_len": b.get("height_px", 0), "n_segments": 1,
                    "bar_left_px": b["bar_left_px"], "bar_right_px": b["bar_right_px"],
                })
            if pts:
                out["series"].append({
                    "name": name, "method": "bar_top", "n": len(pts), "points": pts,
                    "x_range": [min(p["x"] for p in pts), max(p["x"] for p in pts)],
                    "y_range": [min(p["y"] for p in pts), max(p["y"] for p in pts)],
                    "color_evidence": f"rgb{tuple(spec['rgb'])}" if spec.get("rgb") else "dark",
                    "rgb": list(spec["rgb"]) if spec.get("rgb") else None,
                })
        return out

    for name, spec in specs.items():
        mode = spec.get("mode", "color")
        if mode == "color":
            pts = extract_color_series(rgb, panel_box, spec["rgb"], int(spec.get("tol", 45)),
                                       calib_x, calib_y, x_range_px=spec.get("x_range_px", x_range_px))
            method = "color_trace"
        elif mode == "dark":
            pts = extract_dark_series(rgb, panel_box, calib_x, calib_y,
                                      thresh=int(spec.get("thresh", 110)),
                                      x_range_px=spec.get("x_range_px", x_range_px))
            method = "dark_trace"
        elif mode == "marker":
            markers = detect_markers(rgb, panel_box, spec.get("rgb"), int(spec.get("tol", 45)),
                                     dark=(mode == "dark"))
            pts = [{"x": predict(calib_x, m["x_px"]), "y": predict(calib_y, m["y_px"]),
                    "x_px": m["x_px"], "y_px": m["y_px"], "y_unc": None} for m in markers]
            method = "marker_centroid"
        else:
            continue
        if pts:
            out["series"].append({
                "name": name, "method": method, "n": len(pts),
                "points": pts,
                "x_range": [min(p["x"] for p in pts), max(p["x"] for p in pts)],
                "y_range": [min(p["y"] for p in pts), max(p["y"] for p in pts)],
                "color_evidence": f"rgb{tuple(spec['rgb'])}" if spec.get("rgb") else "dark",
                "rgb": list(spec["rgb"]) if spec.get("rgb") else None,
            })
    if out["series"]:
        s = out["series"][0]
        out["peaks"] = detect_peaks([p["x"] for p in s["points"]], [p["y"] for p in s["points"]])
    return out
