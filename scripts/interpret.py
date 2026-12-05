# -*- coding: utf-8 -*-
"""interpret.py — 把提取到的像素/数据变成"图中直接可读 / 合理推断 / 无法确定"
三类陈述，并生成趋势、统计、峰和显微分布摘要。

所有陈述都必须能指回 chart_reading 里的 series/peaks/statistics 或 sources；
没有证据的结论不写，写进 cannot_determine。
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

from chart_core import fmt_num, linear_fit, mean, median, stdev


def trend_for_series(series: Dict[str, Any]) -> Dict[str, Any]:
    pts = series.get("points", [])
    if len(pts) < 3:
        return {"n": len(pts), "trend": "insufficient_points"}
    xs = [p["x"] for p in pts]
    ys = [p["y"] for p in pts]
    # sort by x
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    xs = [xs[i] for i in order]
    ys = [ys[i] for i in order]
    fit = linear_fit(xs, ys)
    # monotonicity on a smoothed sample
    step = max(1, len(xs) // 30)
    sx = xs[::step]
    sy = ys[::step]
    diffs = [sy[i + 1] - sy[i] for i in range(len(sy) - 1)]
    inc = sum(1 for d in diffs if d > 0)
    dec = sum(1 for d in diffs if d < 0)
    if inc >= 0.9 * len(diffs):
        mono = "increasing"
    elif dec >= 0.9 * len(diffs):
        mono = "decreasing"
    elif inc > 0.7 * len(diffs):
        mono = "mostly_increasing"
    elif dec > 0.7 * len(diffs):
        mono = "mostly_decreasing"
    else:
        mono = "non_monotonic"
    imax = max(range(len(ys)), key=lambda i: ys[i])
    imin = min(range(len(ys)), key=lambda i: ys[i])
    return {
        "n": len(pts),
        "x_range": [xs[0], xs[-1]],
        "y_range": [min(ys), max(ys)],
        "monotonic": mono,
        "linear_slope": fit["slope"],
        "linear_r2": fit["r2"],
        "max": {"x": xs[imax], "y": ys[imax]},
        "min": {"x": xs[imin], "y": ys[imin]},
        "first": {"x": xs[0], "y": ys[0]},
        "last": {"x": xs[-1], "y": ys[-1]},
    }


def make_reading(analysis: Dict[str, Any]) -> Dict[str, Any]:
    """Build the chart_reading object from raw extraction results."""
    cr = analysis.setdefault("chart_reading", {})
    cr.setdefault("panels", [])
    cr.setdefault("axes", {})
    cr.setdefault("series", [])
    cr.setdefault("peaks", [])
    cr.setdefault("statistics", [])
    cr.setdefault("tables", [])
    cr.setdefault("direct_readable", [])
    cr.setdefault("inference", [])
    cr.setdefault("cannot_determine", [])
    cr.setdefault("microscopy", [])
    cr.setdefault("figure_type", "unknown")
    cr.setdefault("scale_bar", {})

    # trend per series
    _norm_reported = set()
    for s in cr["series"]:
        t = s.get("trend") or {}
        if not t or t.get("n", 0) == 0:
            t = trend_for_series(s)
            s["trend"] = t
        if t.get("n", 0) >= 3 and s.get("method") != "bar_top":
            unit_x = s.get("unit_x") or cr.get("axes", {}).get("x", {}).get("unit", "unknown")
            unit_y = s.get("unit_y") or cr.get("axes", {}).get("y", {}).get("unit", "unknown")
            csrc = s.get("calibration_source") or {}
            normalized = ("fallback_normalized" in (csrc.get("x"), csrc.get("y")))
            _img_key = s.get("image") or s.get("panel") or s.get("name")
            if normalized:
                # Axis ticks were not read: report normalized plot coordinates,
                # explicitly not physical values, instead of inventing numbers.
                cr["direct_readable"].append({
                    "text": (f"{s.get('name')}：刻度未识别，只能给出绘图区归一化坐标 "
                             f"x {fmt_num(t['first']['x'])}→{fmt_num(t['last']['x'])}，"
                             f"y {fmt_num(t['first']['y'])}→{fmt_num(t['last']['y'])}；"
                             f"这些不是物理量，需读刻度后重跑。"),
                    "evidence": f"series={s.get('name')}, csv={s.get('csv')}, calibration=fallback_normalized",
                    "source_id": s.get("image") or s.get("csv"),
                    "confidence": 0.3,
                    "normalized_only": True,
                })
                if _img_key not in _norm_reported:
                    cr["cannot_determine"].append({
                        "item": f"{_img_key} 的绝对数值与单位",
                        "why": "轴刻度标签未识别，像素只能映射到 0–1 归一化坐标。",
                        "need": "读 axis_crops 的刻度数字后写 calib_override.json 重跑",
                    })
                    _norm_reported.add(_img_key)
                continue
            cr["direct_readable"].append({
                "text": (f"{s.get('name')}：{fmt_num(t['first']['y'])} → {fmt_num(t['last']['y'])} "
                         f"{unit_y}（x 从 {fmt_num(t['first']['x'])} 到 {fmt_num(t['last']['x'])} {unit_x}）；"
                         f"范围 {fmt_num(t['y_range'][0])}–{fmt_num(t['y_range'][1])} {unit_y}，"
                         f"整体{_zh_mono(t['monotonic'])}。"),
                "evidence": f"series={s.get('name')}, csv={s.get('csv')}, "
                            f"n={t.get('n')}, x_range={t.get('x_range')}",
                "source_id": s.get("image") or s.get("csv"),
                "confidence": 0.9 if t.get("linear_r2", 0) > 0.9 else 0.75,
            })
            if t.get("linear_r2", 0) > 0.95 and abs(t.get("linear_slope", 0)) > 0:
                cr["inference"].append({
                    "text": (f"{s.get('name')} 与 x 近似线性：斜率 {fmt_num(t['linear_slope'])} "
                             f"{unit_y}/{unit_x}，R²={fmt_num(t['linear_r2'], 3)}。"),
                    "basis": "对提取点做最小二乘线性拟合；不是原文结论。",
                    "confidence": 0.8,
                })
    # peaks
    for p in cr["peaks"][:20]:
        cr["direct_readable"].append({
            "text": (f"峰位 {fmt_num(p.get('x'))} {p.get('x_unit', cr.get('axes', {}).get('x', {}).get('unit', 'unknown'))}，"
                     f"峰强 {fmt_num(p.get('y'))}，prominence {fmt_num(p.get('prominence'))}，"
                     f"FWHM {fmt_num(p.get('fwhm')) if p.get('fwhm') is not None else 'not_reported'}。"),
            "evidence": f"peak index={p.get('index')}, panel={p.get('panel')}, x_px={p.get('x_px')}",
            "source_id": p.get("image") or p.get("panel"),
            "confidence": 0.85,
        })
    # bars / statistics (only records with a group/mean; microscopy has its own list)
    for st in cr["statistics"]:
        if not isinstance(st, dict) or st.get("mean") is None:
            continue
        sig = st.get("significance")
        txt = (f"{st.get('group', 'group')}：n={st.get('n', 'not_reported')}，"
               f"mean={fmt_num(st.get('mean'))} {st.get('unit', '')}，"
               f"{st.get('error_type', 'error')}={fmt_num(st.get('error'))} {st.get('unit', '')}")
        if sig:
            txt += f"，显著性标记 {sig}"
        cr["direct_readable"].append({
            "text": txt.strip(),
            "evidence": st.get("evidence", "statistics"),
            "source_id": st.get("source_id") or st.get("csv") or st.get("evidence"),
            "confidence": 0.85,
        })
    # scale bar
    sb = cr.get("scale_bar") or {}
    if sb.get("um_per_px"):
        cr["direct_readable"].append({
            "text": (f"比例尺 {sb.get('label', 'not_reported')} 对应 {fmt_num(sb.get('px_length'))} px，"
                     f"换算 {fmt_num(sb.get('um_per_px'))} μm/px。"),
            "evidence": sb.get("evidence", "scale_bar"),
            "source_id": sb.get("image") or sb.get("evidence"),
            "confidence": 0.9,
        })
    # microscopy
    if cr.get("microscopy"):
        vals = [m.get("diameter_um") for m in cr["microscopy"] if m.get("diameter_um") is not None]
        if vals:
            cr["direct_readable"].append({
                "text": (f"检出 {len(vals)} 个目标；等效直径 mean={fmt_num(mean(vals))} μm，"
                         f"median={fmt_num(median(vals))} μm，SD={fmt_num(stdev(vals))} μm。"),
                "evidence": "microscopy objects table",
                "source_id": (cr.get("microscopy") or [{}])[0].get("image"),
                "confidence": 0.7,
            })
    # tables
    for t in cr.get("tables", []):
        sid = t.get("source_id") or t.get("path")
        cr["direct_readable"].append({
            "text": (f"原表 {sid}：{t.get('n_rows')} 行，列 {', '.join(t.get('columns', [])[:8])}"
                     + (" ..." if len(t.get("columns", [])) > 8 else "")),
            "evidence": f"table={sid} path={t.get('path')} paragraph={t.get('paragraph_id')}",
            "source_id": sid,
            "paragraph_id": t.get("paragraph_id") or sid,
            "confidence": 0.95,
        })
        for col, st in list((t.get("column_stats") or {}).items())[:10]:
            unit = (t.get("units") or {}).get(col, "")
            cr["direct_readable"].append({
                "text": (f"{sid} 的 {col}：n={st.get('n')}，"
                         f"min={fmt_num(st.get('min'))}，max={fmt_num(st.get('max'))}，"
                         f"mean={fmt_num(st.get('mean'))} {unit}".strip()),
                "evidence": f"table={sid} column={col} paragraph={t.get('paragraph_id')}",
                "source_id": sid,
                "paragraph_id": t.get("paragraph_id") or sid,
                "confidence": 0.95,
            })
    # Default chart uncertainty: only meaningful when a quantitative chart
    # (series/peaks) was actually read. A photo/schematic or a table-only
    # case has no marks/error bars, so this claim would be false there.
    if not cr["cannot_determine"] and (cr.get("series") or cr.get("peaks")):
        cr["cannot_determine"].append({
            "item": "误差线/显著性的统计定义",
            "why": "图中只能看到标记或误差线，图注/方法段未提供 SD/SEM/CI 或检验方法。",
            "need": "图注或方法段的统计说明",
        })
    return cr


def _zh_mono(m: str) -> str:
    return {
        "increasing": "上升",
        "decreasing": "下降",
        "mostly_increasing": "总体上升",
        "mostly_decreasing": "总体下降",
        "non_monotonic": "非单调",
        "insufficient_points": "点数不足",
    }.get(m, m)


def bar_statistics(bars: Sequence[Dict[str, Any]], calib_y: Dict[str, Any],
                   unit: str = "unknown") -> List[Dict[str, Any]]:
    """Convert detected bar pixel positions into group statistics.

    Bars are grouped by x center; for each group, the mean is the bar top value,
    and the error bar (if any) gives lower/upper. We do not know whether the
    error is SD/SEM/CI, so error_type is "unknown" unless the caller overrides.
    """
    from chart_core import predict
    if not bars:
        return []
    groups: List[List[Dict[str, Any]]] = []
    for b in sorted(bars, key=lambda d: d["x_px"]):
        if groups and abs(b["x_px"] - groups[-1][-1]["x_px"]) <= max(8, b.get("width_px", 8) * 0.6):
            groups[-1].append(b)
        else:
            groups.append([b])
    out = []
    for i, g in enumerate(groups):
        # if multiple bars at same x (stacked/grouped), treat each as its own group
        for j, b in enumerate(g):
            top = predict(calib_y, b["top_px"])
            bottom = predict(calib_y, b["bottom_px"])
            # If the baseline is ~0, the bar value is the height; otherwise the
            # bar top is the value (e.g. bars truncated at y=2).
            if abs(bottom) <= 0.05 * max(abs(top), 1e-12):
                val = abs(top - bottom)
            else:
                val = top
            rec = {
                "group": f"bar_{i + 1}" + (f"_{j + 1}" if len(g) > 1 else ""),
                "n": "not_reported",
                "mean": float(val),
                "error": None,
                "error_type": "unknown",
                "unit": unit,
                "x_px": b["x_px"],
                "top_px": b["top_px"],
                "bottom_px": b["bottom_px"],
                "significance": None,
                "evidence": f"bar x_px={b['x_px']}, top_px={b['top_px']}, bottom_px={b['bottom_px']}",
            }
            if b.get("has_error_bar") and b.get("error_top_px") is not None:
                hi = predict(calib_y, b["error_top_px"])
                lo = predict(calib_y, b["top_px"])
                rec["error"] = float(abs(hi - lo))
                rec["lower"] = float(min(hi, lo))
                rec["upper"] = float(max(hi, lo))
            out.append(rec)
    return out


def microscopy_stats(objects: Sequence[Dict[str, Any]], um_per_px: float) -> List[Dict[str, Any]]:
    out = []
    for i, o in enumerate(objects):
        area = o.get("area_px", 0)
        d_px = math.sqrt(max(0.0, area))
        out.append({
            "id": i + 1,
            "area_px": area,
            "diameter_px": d_px,
            "diameter_um": d_px * um_per_px if um_per_px else None,
            "cx_px": o.get("cx"), "cy_px": o.get("cy"),
            "bbox_px": o.get("bbox"),
        })
    return out
