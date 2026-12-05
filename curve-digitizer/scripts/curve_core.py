# -*- coding: utf-8 -*-
"""curve_core.py — 从曲线/竖棒图片恢复数据，并重绘为可编辑 SVG。

设计目标（对应赛题 S05）：
- 输入：PNG/JPG + meta.json（坐标刻度、轴类型、轴名、系列名/颜色/图表类型）
- 输出：data.csv(series,x,y) + figure.svg（文字可编辑、数据对象为真实矢量）+ result.json

本模块只做“可复现的估读”：所有数值都带像素证据，读不出的地方显式记录，
绝不凭空补点。
"""
from __future__ import annotations

import csv
import json
import math
import os
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image

# ------------------------------------------------------------------ colors

NAMED_COLORS: Dict[str, Tuple[int, int, int]] = {
    "black": (0, 0, 0), "white": (255, 255, 255), "red": (214, 39, 40),
    "blue": (31, 119, 180), "green": (44, 160, 44), "orange": (255, 127, 14),
    "purple": (148, 103, 189), "brown": (140, 86, 75), "pink": (227, 119, 194),
    "gray": (127, 127, 127), "grey": (127, 127, 127), "cyan": (23, 190, 207),
    "magenta": (188, 63, 140), "yellow": (188, 189, 34), "navy": (0, 0, 128),
    "teal": (0, 128, 128), "olive": (128, 128, 0), "maroon": (128, 0, 0),
}


TAB10: Dict[str, Tuple[int, int, int]] = {
    "tab:blue": (31, 119, 180), "tab:orange": (255, 127, 14),
    "tab:green": (44, 160, 44), "tab:red": (214, 39, 40),
    "tab:purple": (148, 103, 189), "tab:brown": (140, 86, 75),
    "tab:pink": (227, 119, 194), "tab:gray": (127, 127, 127),
    "tab:olive": (188, 189, 34), "tab:cyan": (23, 190, 207),
}

TAB10_LIST: List[Tuple[int, int, int]] = [
    TAB10["tab:blue"], TAB10["tab:orange"], TAB10["tab:green"], TAB10["tab:red"],
    TAB10["tab:purple"], TAB10["tab:brown"], TAB10["tab:pink"], TAB10["tab:gray"],
    TAB10["tab:olive"], TAB10["tab:cyan"],
]


def parse_color(value: Any) -> Optional[Tuple[int, int, int]]:
    """把 #RRGGBB / rgb(...) / [r,g,b] / 颜色名 统一成 (r,g,b)。"""
    if value is None:
        return None
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        try:
            vals = [float(v) for v in value[:3]]
        except (TypeError, ValueError):
            return None
        # matplotlib 常把颜色写成 0..1 的浮点；全 ≤1 且含小数时按 0..1 处理
        if all(0.0 <= v <= 1.0 for v in vals) and any(abs(v - round(v)) > 1e-9 for v in vals):
            return tuple(int(round(max(0.0, min(1.0, v)) * 255)) for v in vals)  # type: ignore[return-value]
        return tuple(int(max(0, min(255, v))) for v in vals)  # type: ignore[return-value]
    if isinstance(value, dict):
        for key in ("rgb", "color", "colour", "value"):
            if key in value:
                c = parse_color(value[key])
                if c is not None:
                    return c
        return None
    if not isinstance(value, str):
        return None
    text = value.strip().lower()
    if text in NAMED_COLORS:
        return NAMED_COLORS[text]
    if text in TAB10:
        return TAB10[text]
    m = re.fullmatch(r"c([0-9])", text)
    if m:
        idx = int(m.group(1))
        if 0 <= idx < len(TAB10_LIST):
            return TAB10_LIST[idx]
    if re.fullmatch(r"[0-9a-f]{6}", text):
        try:
            return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
        except ValueError:
            return None
    if re.fullmatch(r"[0-9a-f]{8}", text):
        try:
            return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
        except ValueError:
            return None
    if text.startswith("#"):
        h = text[1:]
        if len(h) == 3:
            h = "".join(ch * 2 for ch in h)
        if len(h) >= 6:
            try:
                return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
            except ValueError:
                return None
    m = re.match(r"rgba?\(([^)]+)\)", text)
    if m:
        parts = re.split(r"[,\s]+", m.group(1).strip())
        if len(parts) >= 3:
            try:
                return tuple(int(float(p)) for p in parts[:3])  # type: ignore[return-value]
            except ValueError:
                return None
    m = re.match(r"^(\d+),(\d+),(\d+)$", text)
    if m:
        return tuple(int(x) for x in m.groups())  # type: ignore[return-value]
    return None


def color_mask(sub: np.ndarray, color: Sequence[int], tol: int) -> np.ndarray:
    """sub 为 RGB 子图；返回与 color 每个通道差都不超过 tol 的布尔掩码。"""
    diff = np.abs(sub.astype(np.int16) - np.asarray(color, dtype=np.int16))
    return diff.max(axis=2) <= int(tol)


# ------------------------------------------------------------------ image

def rotate_rgb(rgb: np.ndarray, angle: float) -> np.ndarray:
    img = Image.fromarray(rgb)
    rot = img.rotate(float(angle), resample=Image.BICUBIC, expand=False,
                     fillcolor=(255, 255, 255))
    return np.asarray(rot.convert("RGB"), dtype=np.uint8)


def estimate_skew(rgb: np.ndarray, max_angle: float = 5.0, step: float = 0.5) -> float:
    """用坐标轴脊线的长度找最佳纠偏角（度）。0 表示不需要旋转。"""
    img = Image.fromarray(rgb)
    best_angle, best_score = 0.0, -1.0
    for a in np.arange(-max_angle, max_angle + 1e-9, step):
        rot = img.rotate(float(a), resample=Image.BILINEAR, expand=False,
                         fillcolor=(255, 255, 255))
        arr = np.asarray(rot.convert("RGB"))
        gray = arr.mean(axis=2)
        spread = arr.max(axis=2).astype(np.int16) - arr.min(axis=2).astype(np.int16)
        dark = (gray < 150.0) & (spread < 50)
        h, w = dark.shape
        row_best = max((_best_run(dark[y])[0] for y in range(0, h, 3)), default=0)
        col_best = max((_best_run(dark[:, x])[0] for x in range(0, w, 3)), default=0)
        score = row_best + col_best
        if score > best_score:
            best_score, best_angle = score, float(a)
    return best_angle


def is_dark_background(rgb: np.ndarray, border: int = 8) -> bool:
    """用图像边框像素判断是否为暗色背景。"""
    h, w = rgb.shape[:2]
    b = max(1, min(border, h // 4, w // 4))
    samples = np.concatenate([
        rgb[:b, :, :].reshape(-1, 3),
        rgb[-b:, :, :].reshape(-1, 3),
        rgb[:, :b, :].reshape(-1, 3),
        rgb[:, -b:, :].reshape(-1, 3),
    ]).astype(np.float32)
    lum = samples.mean(axis=1)
    return float(np.median(lum)) < 110.0


def load_rgb(path: str) -> np.ndarray:
    img = Image.open(path)
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")
    arr = np.asarray(img.convert("RGB"), dtype=np.uint8)
    if arr.ndim != 3 or arr.shape[2] != 3:
        raise ValueError(f"unexpected image shape: {arr.shape}")
    return arr


def _best_run(mask_1d: np.ndarray, max_gap: int = 8) -> Tuple[int, int, int]:
    """一维布尔数组里最长的连续段，允许中间被数据线切断不超过 max_gap 像素。"""
    best: Tuple[int, int, int] = (0, 0, -1)
    n = len(mask_1d)
    i = 0
    while i < n:
        if not mask_1d[i]:
            i += 1
            continue
        start = i
        end = i
        gap = 0
        j = i + 1
        while j < n:
            if mask_1d[j]:
                end = j
                gap = 0
            else:
                gap += 1
                if gap > max_gap:
                    break
            j += 1
        if end - start + 1 > best[0]:
            best = (end - start + 1, start, end)
        i = end + 1
    return best


def detect_plot_box(rgb: np.ndarray, meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """检测绘图区像素框。

    坐标轴脊线（spine）的整段长度就是坐标范围：即使只有左/下两条轴，
    也能从脊线端点得到完整绘图区。缺少的边再用刻度线或内容外接框补。
    """
    h, w = rgb.shape[:2]

    explicit = _find_box_in_meta(meta, w, h)
    if explicit is not None:
        return {"x0": explicit[0], "y0": explicit[1], "x1": explicit[2], "y1": explicit[3],
                "source": "meta", "confidence": 1.0}

    gray = rgb.mean(axis=2)
    spread_px = rgb.max(axis=2).astype(np.int16) - rgb.min(axis=2).astype(np.int16)
    # 坐标框和文字是近黑或中性灰；彩色曲线不算框，避免水平线段被误判
    dark = (gray < 150.0) & (spread_px < 50)

    row_best = [_best_run(dark[y]) for y in range(h)]
    col_best = [_best_run(dark[:, x]) for x in range(w)]

    h_rows = [y for y in range(h) if row_best[y][0] >= 0.45 * w]
    v_cols = [x for x in range(w) if col_best[x][0] >= 0.45 * h]
    h_centers = _group_centers(h_rows)
    v_centers = _group_centers(v_cols)

    x0: Optional[int] = None
    x1: Optional[int] = None
    y0: Optional[int] = None
    y1: Optional[int] = None
    src, conf = "none", 0.0

    # 竖脊线：位置给 x0；脊线两端给 y0/y1（整条轴的长度=数据范围）
    if v_centers:
        vx = max(v_centers, key=lambda c: col_best[c][0])
        _, s_, e_ = col_best[vx]
        y0, y1 = int(s_), int(e_)
        if len(v_centers) >= 2:
            x0, x1 = min(v_centers), max(v_centers)
        else:
            x0 = int(vx)
        src, conf = "spines", 0.9

    # 横脊线：位置给 y1；脊线两端给 x0/x1
    if h_centers:
        hy = max(h_centers, key=lambda c: row_best[c][0])
        _, s_, e_ = row_best[hy]
        if x0 is None or x1 is None:
            x0, x1 = int(s_), int(e_)
        else:
            x0, x1 = max(int(x0), int(s_)), min(int(x1), int(e_))
        if y0 is None or y1 is None:
            y0, y1 = int(hy), int(hy)
        if len(h_centers) >= 2:
            y0, y1 = min(h_centers), max(h_centers)
        src, conf = "spines", max(conf, 0.9)

    # 只有一条脊线时，把它对齐到更近的那一端，避免刻度线/数据线把端点拉长
    if len(v_centers) == 1 and x0 is not None and x1 is not None:
        vx = int(v_centers[0])
        if abs(vx - x0) <= abs(vx - x1):
            x0 = vx
        else:
            x1 = vx
    if len(h_centers) == 1 and y0 is not None and y1 is not None:
        hy = int(h_centers[0])
        if abs(hy - y0) <= abs(hy - y1):
            y0 = hy
        else:
            y1 = hy

    # 缺边：用刻度线端点补
    if x0 is None or x1 is None:
        line_y = max(h_centers) if h_centers else (y1 if y1 is not None else h - 1)
        ticks = _tick_positions(rgb, axis="x", line_y=int(line_y))
        if len(ticks) >= 2:
            x0, x1 = min(ticks), max(ticks)
            src, conf = "ticks-x", max(conf, 0.65)
    if y0 is None or y1 is None:
        line_x = min(v_centers) if v_centers else (x0 if x0 is not None else 0)
        ticks = _tick_positions(rgb, axis="y", line_x=int(line_x))
        if len(ticks) >= 2:
            y0, y1 = min(ticks), max(ticks)
            src, conf = "ticks-y", max(conf, 0.65)

    ink = _ink_bbox(rgb)
    if ink is None:
        ink = (0, 0, w - 1, h - 1)
    ix0, iy0, ix1, iy1 = ink
    if x0 is None or x1 is None:
        x0, x1 = ix0, ix1
        src, conf = "ink", min(conf or 0.4, 0.4)
    if y0 is None or y1 is None:
        y0, y1 = iy0, iy1
        src, conf = "ink", min(conf or 0.4, 0.4)

    x0, y0 = max(0, int(x0)), max(0, int(y0))
    x1, y1 = min(w - 1, int(x1)), min(h - 1, int(y1))
    if x1 - x0 < 20 or y1 - y0 < 20:
        x0, y0, x1, y1 = ix0, iy0, ix1, iy1
        src, conf = "ink", 0.3
    return {"x0": x0, "y0": y0, "x1": x1, "y1": y1, "source": src, "confidence": conf}


def _group_centers(values: Sequence[int], gap: int = 2) -> List[int]:
    if not values:
        return []
    out: List[List[int]] = [[values[0]]]
    for v in values[1:]:
        if v - out[-1][-1] <= gap:
            out[-1].append(v)
        else:
            out.append([v])
    return [int(round(sum(g) / len(g))) for g in out]


def _ink_bbox(rgb: np.ndarray) -> Optional[Tuple[int, int, int, int]]:
    """非白、非浅灰内容的外接框。"""
    gray = rgb.mean(axis=2)
    spread = rgb.max(axis=2).astype(np.int16) - rgb.min(axis=2).astype(np.int16)
    ink = (gray < 235) & ((spread > 12) | (gray < 160))
    ys, xs = np.where(ink)
    if len(xs) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


def _tick_positions(rgb: np.ndarray, axis: str, line_x: int = 0, line_y: int = 0,
                    reach: int = 10) -> List[int]:
    """在坐标轴一侧找短刻度线的位置（像素）。"""
    h, w = rgb.shape[:2]
    gray = rgb.mean(axis=2)
    dark = gray < 140.0
    positions: List[int] = []
    if axis == "y":
        x0 = max(0, line_x - reach)
        x1 = max(0, line_x - 3)
        if x1 <= x0:
            return []
        for y in range(h):
            if dark[y, x0:x1 + 1].sum() >= max(3, (x1 - x0 + 1) // 2):
                positions.append(y)
    else:
        y0 = min(h - 1, line_y + 3)
        y1 = min(h - 1, line_y + reach)
        if y1 <= y0:
            return []
        for x in range(w):
            if dark[y0:y1 + 1, x].sum() >= max(3, (y1 - y0 + 1) // 2):
                positions.append(x)
    return _group_centers(positions, gap=3)


def _find_box_in_meta(meta: Optional[Dict[str, Any]], w: int, h: int) -> Optional[Tuple[int, int, int, int]]:
    if not isinstance(meta, dict):
        return None
    candidates = [
        meta.get("plot_box"), meta.get("plot_area"), meta.get("axes_box"),
        meta.get("figure_box"), meta.get("box"),
        (meta.get("image") or {}).get("plot_box") if isinstance(meta.get("image"), dict) else None,
        (meta.get("plot") or {}).get("box") if isinstance(meta.get("plot"), dict) else None,
    ]
    for c in candidates:
        box = _as_box(c)
        if box is not None:
            x0, y0, x1, y1 = box
            if max(abs(x0), abs(y0), abs(x1), abs(y1)) <= 1.5:
                # 归一化坐标
                x0, x1 = int(round(x0 * (w - 1))), int(round(x1 * (w - 1)))
                y0, y1 = int(round(y0 * (h - 1))), int(round(y1 * (h - 1)))
            if 0 <= x0 < x1 < w and 0 <= y0 < y1 < h:
                return x0, y0, x1, y1
    return None


def _as_box(value: Any) -> Optional[Tuple[float, float, float, float]]:
    if isinstance(value, dict):
        keys = ("x0", "y0", "x1", "y1")
        if all(k in value for k in keys):
            return tuple(float(value[k]) for k in keys)  # type: ignore[return-value]
        if all(k in value for k in ("left", "top", "right", "bottom")):
            return (float(value["left"]), float(value["top"]),
                    float(value["right"]), float(value["bottom"]))
        return None
    if isinstance(value, (list, tuple)) and len(value) == 4:
        try:
            return tuple(float(v) for v in value)  # type: ignore[return-value]
        except (TypeError, ValueError):
            return None
    return None


# ------------------------------------------------------------------ meta

_X_KEYS = ("x", "x_axis", "xaxis", "axis_x", "horizontal", "abscissa", "xAxis", "横轴", "横坐标", "x轴")
_Y_KEYS = ("y", "y_axis", "yaxis", "axis_y", "vertical", "ordinate", "yAxis", "纵轴", "纵坐标", "y轴")

_MIN_KEYS = ("min", "minimum", "start", "from", "lower", "vmin", "value_min", "lo", "最小值", "下限", "起点")
_MAX_KEYS = ("max", "maximum", "end", "to", "upper", "vmax", "value_max", "hi", "最大值", "上限", "终点")
_SCALE_KEYS = ("scale", "type", "axis_type", "axisType", "kind", "mode", "轴类型", "刻度类型", "比例")
_LABEL_KEYS = ("label", "name", "title", "axis_label", "axisLabel", "caption", "轴名称", "名称", "标签")
_UNIT_KEYS = ("unit", "units", "u", "单位")
_TICKS_KEYS = ("ticks", "tick_values", "tickValues", "values", "ticklabels", "labels", "刻度", "刻度值", "刻度标签")


def _first(d: Dict[str, Any], keys: Iterable[str]) -> Any:
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    # 大小写不敏感回退（XAxis / Color / Min ...）
    low = {str(k).lower(): v for k, v in d.items() if isinstance(k, str)}
    for k in keys:
        v = low.get(k.lower())
        if v is not None:
            return v
    return None


def _find_axis(meta: Dict[str, Any], which: str) -> Optional[Dict[str, Any]]:
    keys = _X_KEYS if which == "x" else _Y_KEYS
    for k in keys:
        if isinstance(meta.get(k), dict):
            return meta[k]
    # 大小写不敏感回退（XAxis / Y_AXIS ...）
    low = {str(k).lower(): v for k, v in meta.items() if isinstance(k, str)}
    for k in keys:
        v = low.get(k.lower())
        if isinstance(v, dict):
            return v
    axes = meta.get("axes") or meta.get("axis") or meta.get("coords") or meta.get("coordinates")
    if isinstance(axes, dict):
        for k in keys:
            if isinstance(axes.get(k), dict):
                return axes[k]
        # 有些写法是 {"x": {...}} 直接就是
        if which in axes and isinstance(axes[which], dict):
            return axes[which]
    if isinstance(axes, list):
        for item in axes:
            if not isinstance(item, dict):
                continue
            nm = (item.get("axis") or item.get("which") or item.get("name")
                  or item.get("id") or item.get("type"))
            if isinstance(nm, str) and nm.strip().lower().startswith(which):
                return item
    # 顶层直接平铺 xmin/xmax / x_min / xMax
    flat = {}
    for k, v in meta.items():
        if not isinstance(k, str):
            continue
        low = k.lower()
        if low.startswith(which + "_") or low.startswith(which):
            key = low[len(which):].lstrip("_")
            if key:
                flat[key] = v
    return flat or None


def parse_axis(obj: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {"min": None, "max": None, "scale": "linear", "label": None,
                           "unit": None, "ticks": None, "tick_px": None,
                           "relative": False, "source": "none"}
    if not isinstance(obj, dict):
        return out

    mn = _first(obj, _MIN_KEYS)
    mx = _first(obj, _MAX_KEYS)
    rng = _first(obj, ("range", "span", "limits", "bounds", "extent"))
    if isinstance(rng, (list, tuple)) and len(rng) >= 2:
        mn = rng[0] if mn is None else mn
        mx = rng[1] if mx is None else mx

    def _num(v: Any) -> Optional[float]:
        if isinstance(v, dict):
            v = _first(v, ("value", "v", "val", "number", "amount"))
        if isinstance(v, str):
            s = v.strip().replace(",", "")
            m = re.search(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", s)
            if m:
                v = m.group(0)
        try:
            f = float(v)
            if math.isfinite(f):
                return f
        except (TypeError, ValueError):
            pass
        return None

    out["min"] = _num(mn)
    out["max"] = _num(mx)

    scale = _first(obj, _SCALE_KEYS)
    if isinstance(scale, str):
        s = scale.lower()
        if s in ("log", "log10", "logarithmic", "log_y", "logy", "对数", "对数轴",
                 "ln", "log2", "natural_log", "log_e"):
            out["scale"] = "log"
        elif s in ("height_ratio", "relative", "proportion", "proportional", "normalized",
                   "fraction", "高度比例", "相对", "归一化"):
            out["scale"] = "height_ratio"
        else:
            out["scale"] = "linear"
    for flag in ("log", "logarithmic", "is_log", "log_scale"):
        if obj.get(flag) is True:
            out["scale"] = "log"
    for flag in ("relative", "height_ratio", "proportional", "normalized"):
        if obj.get(flag) is True:
            out["scale"] = "height_ratio"

    out["label"] = _first(obj, _LABEL_KEYS)
    out["unit"] = _first(obj, _UNIT_KEYS)

    ticks = _first(obj, _TICKS_KEYS)
    if isinstance(ticks, dict):
        tick_px_inside = _first(ticks, ("px", "pixels", "positions", "tick_px", "位置"))
        mapped = _first(ticks, ("values", "labels", "tick", "值"))
        if mapped is None:
            # 可能是 {值: 像素} 的映射
            mv: List[float] = []
            mp: List[float] = []
            for k, v in ticks.items():
                vv = _num(k)
                pp = _num(v)
                if vv is not None and pp is not None:
                    mv.append(vv)
                    mp.append(pp)
            if len(mv) >= 2:
                out["ticks"] = mv
                out["tick_px"] = mp
            ticks = []
        else:
            ticks = mapped
            if isinstance(tick_px_inside, list):
                out["tick_px"] = tick_px_inside
    if isinstance(ticks, list) and ticks:
        vals: List[float] = []
        pxs: List[float] = []
        for t in ticks:
            if isinstance(t, dict):
                v = _num(_first(t, ("value", "v", "val", "tick", "label")))
                p = _num(_first(t, ("px", "pixel", "x", "y", "pos", "position")))
                if v is not None:
                    vals.append(v)
                if p is not None:
                    pxs.append(p)
            elif isinstance(t, (list, tuple)) and len(t) >= 2:
                v = _num(t[0])
                p = _num(t[1])
                if v is not None:
                    vals.append(v)
                if p is not None:
                    pxs.append(p)
            else:
                v = _num(t)
                if v is not None:
                    vals.append(v)
        if vals:
            out["ticks"] = vals
        if pxs and len(pxs) == len(vals):
            out["tick_px"] = pxs
        # 分开的 tick_px 字段
        separate = _first(obj, ("tick_px", "tickPx", "pixels", "positions", "tick_positions"))
        if isinstance(separate, list) and len(separate) == len(vals):
            out["tick_px"] = [_num(p) for p in separate]  # type: ignore[list-item]

    for key in ("pixel", "px", "pixel_range"):
        val = obj.get(key)
        if isinstance(val, (list, tuple)) and len(val) == 2:
            out["tick_px"] = [_num(val[0]), _num(val[1])]  # type: ignore[list-item]
            if out["ticks"] is None:
                out["ticks"] = [out["min"], out["max"]]
            break

    if out["min"] is not None or out["max"] is not None or out["ticks"]:
        out["source"] = "meta"
    return out


def _find_series(meta: Dict[str, Any]) -> List[Dict[str, Any]]:
    for key in ("series", "serieses", "data_series", "dataSeries", "lines",
                "curves", "datasets", "items", "bars", "legend",
                "系列", "数据系列", "曲线", "折线", "图例"):
        val = meta.get(key)
        if isinstance(val, list) and val:
            if all(isinstance(v, dict) for v in val):
                return list(val)
            if all(isinstance(v, str) for v in val):
                return [{"name": v} for v in val]
    low = {str(k).lower(): v for k, v in meta.items() if isinstance(k, str)}
    for key in ("series", "serieses", "data_series", "dataseries", "lines",
                "curves", "datasets", "items", "bars", "legend"):
        val = low.get(key)
        if isinstance(val, list) and val and all(isinstance(v, dict) for v in val):
            return list(val)
    plot = meta.get("plot")
    if isinstance(plot, dict):
        for key in ("series", "lines", "curves"):
            if isinstance(plot.get(key), list):
                return list(plot[key])
    return []


def parse_meta(meta: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(meta, dict):
        meta = {}
    series: List[Dict[str, Any]] = []
    for i, raw in enumerate(_find_series(meta)):
        if not isinstance(raw, dict):
            raw = {"name": str(raw)}
        name = _first(raw, ("name", "label", "legend", "title", "id", "key", "名称", "图例", "标签"))
        color = parse_color(_first(raw, ("color", "colour", "stroke", "line_color",
                                         "fill", "rgb", "hex", "颜色", "色彩")))
        stype = _first(raw, ("type", "kind", "chart_type", "chartType", "style", "shape", "类型", "图表类型"))
        stype = str(stype).lower() if stype is not None else ""
        if stype in ("bar", "bars", "column", "columns", "histogram", "hist",
                     "柱状图", "柱形图", "柱", "条形图", "竖棒", "竖棒图"):
            kind = "bar"
        elif stype in ("scatter", "points", "marker", "markers", "dot", "dots",
                       "散点", "散点图", "点图"):
            kind = "scatter"
        else:
            kind = "line"
        data = _first(raw, ("data", "points", "values", "xy", "coordinates"))
        series.append({
            "index": i,
            "name": str(name) if name is not None else f"series_{i + 1}",
            "color": color,
            "type": kind,
            "data": data if isinstance(data, (list, dict)) else None,
            "raw": raw,
        })
    return {
        "x": parse_axis(_find_axis(meta, "x")),
        "y": parse_axis(_find_axis(meta, "y")),
        "series": series,
        "title": _first(meta, ("title", "figure_title", "caption")),
        "case_id": _first(meta, ("case_id", "caseId", "id")),
        "raw": meta,
    }


# ------------------------------------------------------------------ calibration

def _nice_ticks(lo: float, hi: float, target: int = 6) -> List[float]:
    if not (math.isfinite(lo) and math.isfinite(hi)) or hi <= lo:
        return []
    span = hi - lo
    raw = span / max(1, target)
    mag = 10 ** math.floor(math.log10(raw))
    for mult in (1, 2, 2.5, 5, 10):
        step = mult * mag
        if span / step <= target + 1:
            break
    start = math.ceil(lo / step) * step
    ticks = []
    v = start
    while v <= hi + step * 1e-9 and len(ticks) < 50:
        ticks.append(round(v, 10))
        v += step
    return ticks


def build_axis_map(axis: Dict[str, Any], p_lo: float, p_hi: float,
                   invert: bool) -> Dict[str, Any]:
    """返回 {to_value(px), to_px(value), min, max, scale, confidence, note}。

    p_lo 是坐标轴低值端的像素，p_hi 是高值端；invert=True 表示像素越小值越大
    （y 轴）。
    """
    scale = axis.get("scale") or "linear"
    ticks = axis.get("ticks")
    tick_px = axis.get("tick_px")

    def linear_map(v0: float, v1: float) -> Dict[str, Any]:
        if p_hi == p_lo:
            return {"to_value": lambda p: v0, "to_px": lambda v: p_lo,
                    "min": v0, "max": v1, "scale": "linear", "confidence": 0.9, "note": ""}

        def to_value(p: float) -> float:
            t = (p - p_lo) / (p_hi - p_lo)
            if invert:
                t = 1.0 - t
            return v0 + t * (v1 - v0)

        def to_px(v: float) -> float:
            t = (v - v0) / (v1 - v0) if v1 != v0 else 0.0
            if invert:
                t = 1.0 - t
            return p_lo + t * (p_hi - p_lo)

        return {"to_value": to_value, "to_px": to_px, "min": v0, "max": v1,
                "scale": "linear", "confidence": 0.85, "note": ""}

    # 1) meta 给了刻度值和像素位置：最小二乘
    if ticks and tick_px and len(ticks) == len(tick_px) and len(ticks) >= 2:
        xs = np.asarray(tick_px, dtype=float)
        ys = np.asarray(ticks, dtype=float)
        if scale == "log":
            ys = np.log10(np.clip(ys, 1e-12, None))
        a, b = np.polyfit(xs, ys, 1)

        def to_value(p: float) -> float:
            v = a * p + b
            return float(10 ** v) if scale == "log" else float(v)

        def to_px(v: float) -> float:
            t = math.log10(max(v, 1e-12)) if scale == "log" else float(v)
            return float((t - b) / a) if a != 0 else p_lo

        lo_v = axis.get("min")
        hi_v = axis.get("max")
        if lo_v is None or hi_v is None:
            vals = np.asarray(ticks, dtype=float)
            tmin = float(np.min(vals))
            tmax = float(np.max(vals))
            if scale == "log":
                tmin, tmax = 10 ** tmin, 10 ** tmax
            lo_v = tmin if lo_v is None else lo_v
            hi_v = tmax if hi_v is None else hi_v
        return {"to_value": to_value, "to_px": to_px,
                "min": float(lo_v), "max": float(hi_v),
                "scale": scale, "confidence": 0.95, "note": "ticks+px fit"}

    v0 = axis.get("min")
    v1 = axis.get("max")

    # 2) 只有刻度值：假设刻度均匀铺满框
    if ticks and len(ticks) >= 2 and (v0 is None or v1 is None):
        v0, v1 = float(min(ticks)), float(max(ticks))

    # 3) height_ratio / relative：像素高度比例 0..1
    if scale == "height_ratio":
        lo = 0.0 if v0 is None else float(v0)
        hi = 1.0 if v1 is None else float(v1)
        m = linear_map(lo, hi)
        m["note"] = "height-ratio axis"
        m["confidence"] = 0.6
        return m

    # 4) 有 min/max：线性或对数映射
    if v0 is not None and v1 is not None and float(v1) != float(v0):
        if scale == "log":
            lo, hi = math.log10(max(float(v0), 1e-12)), math.log10(max(float(v1), 1e-12))

            def to_value(p: float) -> float:
                t = (p - p_lo) / (p_hi - p_lo) if p_hi != p_lo else 0.0
                if invert:
                    t = 1.0 - t
                return float(10 ** (lo + t * (hi - lo)))

            def to_px(v: float) -> float:
                t = (math.log10(max(v, 1e-12)) - lo) / (hi - lo) if hi != lo else 0.0
                if invert:
                    t = 1.0 - t
                return p_lo + t * (p_hi - p_lo)

            return {"to_value": to_value, "to_px": to_px,
                    "min": float(v0), "max": float(v1),
                    "scale": "log", "confidence": 0.85, "note": ""}
        return linear_map(float(v0), float(v1))

    # 5) 什么都没有：像素归一化 0..1，显式标记低置信
    m = linear_map(0.0, 1.0)
    m["confidence"] = 0.25
    m["note"] = "no numeric axis info; output normalized 0..1"
    return m


# ------------------------------------------------------------------ extraction

def _series_present(spec: Dict[str, Any]) -> bool:
    return spec.get("color") is not None or spec.get("data") is not None


def extract_points_from_data(spec: Dict[str, Any]) -> List[Dict[str, float]]:
    data = spec.get("data")
    if isinstance(data, dict):
        xs = data.get("x") or data.get("X")
        ys = data.get("y") or data.get("Y")
        if isinstance(xs, list) and isinstance(ys, list) and len(xs) == len(ys):
            pts = []
            for a, b in zip(xs, ys):
                try:
                    pts.append({"x": float(a), "y": float(b)})
                except (TypeError, ValueError):
                    continue
            return pts
        return []
    if not isinstance(data, list):
        return []
    pts: List[Dict[str, float]] = []
    for item in data:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            try:
                pts.append({"x": float(item[0]), "y": float(item[1])})
            except (TypeError, ValueError):
                continue
        elif isinstance(item, dict):
            try:
                pts.append({"x": float(item.get("x")), "y": float(item.get("y"))})
            except (TypeError, ValueError):
                continue
    return pts


def _runs(rows: np.ndarray) -> List[Tuple[int, int]]:
    if rows.size == 0:
        return []
    out: List[Tuple[int, int]] = []
    start = prev = int(rows[0])
    for r in rows[1:]:
        r = int(r)
        if r - prev <= 1:
            prev = r
        else:
            out.append((start, prev))
            start = prev = r
    out.append((start, prev))
    return out


def extract_line(rgb: np.ndarray, box: Dict[str, int], color: Sequence[int], tol: int,
                 max_gap: int = 12, min_valid: float = 0.12) -> Dict[str, Any]:
    x0, y0, x1, y1 = box["x0"], box["y0"], box["x1"], box["y1"]
    sub = rgb[y0:y1 + 1, x0:x1 + 1]
    mask = color_mask(sub, color, tol)
    h, w = mask.shape
    ys: List[Optional[float]] = []
    thick: List[int] = []
    prev: Optional[float] = None
    max_step = 0.22 * h
    for col in range(w):
        rows = np.where(mask[:, col])[0]
        if rows.size == 0:
            ys.append(None)
            thick.append(0)
            continue
        runs = _runs(rows)
        runs = [r for r in runs if (r[1] - r[0] + 1) <= 0.35 * h]
        if not runs:
            ys.append(None)
            thick.append(0)
            continue
        centers = [((r[0] + r[1]) / 2.0, r[1] - r[0] + 1) for r in runs]
        if prev is None:
            chosen = max(centers, key=lambda c: c[1])
        else:
            chosen = min(centers, key=lambda c: abs(c[0] - prev))
            if abs(chosen[0] - prev) > max_step:
                # 可能是图例色块或另一条同色线：优先选最长、但记录跳变
                chosen = max(centers, key=lambda c: c[1])
        ys.append(float(chosen[0]))
        thick.append(int(chosen[1]))
        prev = float(chosen[0])

    valid = sum(1 for v in ys if v is not None)
    frac = valid / max(1, w)
    if frac < min_valid:
        return {"points": [], "confidence": frac, "valid_columns": valid, "gap_filled": 0}

    # 中值滤波去尖刺
    arr = np.array([v if v is not None else np.nan for v in ys], dtype=float)
    filled = _median_filter(arr, 3)

    # 线性插值补小缺口，边缘缺口不外推
    idx = np.where(np.isfinite(filled))[0]
    gap_filled = 0
    if idx.size >= 2:
        first, last = int(idx[0]), int(idx[-1])
        xs = np.arange(first, last + 1)
        interp = np.interp(xs, idx, filled[idx])
        # 超过 max_gap 的连续缺口保持 nan
        good = np.isfinite(filled[first:last + 1])
        run = 0
        for i, g in enumerate(good):
            if g:
                run = 0
            else:
                run += 1
                if run > max_gap:
                    interp[i] = np.nan
        filled[first:last + 1] = interp
        gap_filled = int(np.sum(~good) - np.sum(~np.isfinite(interp)))

    pts = []
    for col in range(w):
        v = filled[col]
        if np.isfinite(v):
            pts.append({"x_px": x0 + col, "y_px": y0 + float(v)})
    conf = min(1.0, frac * 1.25)
    band = max(2, (int(np.median([t for t in thick if t])) if any(thick) else 2) + 2)
    total = int(mask.sum())
    covered = 0
    for col in range(w):
        v = filled[col]
        if not np.isfinite(v):
            continue
        lo = max(0, int(round(v)) - band)
        hi = min(h - 1, int(round(v)) + band)
        covered += int(mask[lo:hi + 1, col].sum())
    coverage = covered / total if total else 0.0
    precision = valid / max(1, valid + max(0, gap_filled))
    fit = 2 * coverage * precision / (coverage + precision) if (coverage + precision) > 0 else 0.0
    return {"points": pts, "confidence": conf, "valid_columns": valid,
            "gap_filled": max(0, gap_filled),
            "thickness_median": int(np.median([t for t in thick if t])) if any(thick) else 0,
            "fit": round(fit, 4), "coverage": round(coverage, 4),
            "precision": round(precision, 4)}


def _median_filter(arr: np.ndarray, window: int) -> np.ndarray:
    out = arr.copy()
    half = window // 2
    n = len(arr)
    for i in range(n):
        lo, hi = max(0, i - half), min(n, i + half + 1)
        seg = arr[lo:hi]
        seg = seg[np.isfinite(seg)]
        if seg.size:
            out[i] = float(np.median(seg))
    return out


def extract_bars(rgb: np.ndarray, box: Dict[str, int], color: Sequence[int], tol: int,
                 min_width: int = 3, baseline_tol: float = 0.08) -> Dict[str, Any]:
    x0, y0, x1, y1 = box["x0"], box["y0"], box["x1"], box["y1"]
    sub = rgb[y0:y1 + 1, x0:x1 + 1]
    mask = color_mask(sub, color, tol)
    h, w = mask.shape

    cols: List[Tuple[int, int, int]] = []  # (col, top, bottom)
    for col in range(w):
        rows = np.where(mask[:, col])[0]
        if rows.size < 3:
            continue
        top, bottom = int(rows.min()), int(rows.max())
        if bottom - top < 3:
            continue
        cols.append((col, top, bottom))
    if not cols:
        return {"bars": [], "confidence": 0.0}

    groups: List[List[Tuple[int, int, int]]] = [[cols[0]]]
    for item in cols[1:]:
        prev = groups[-1][-1]
        if item[0] - prev[0] <= 2 and abs(item[1] - prev[1]) <= max(4, 0.03 * h):
            groups[-1].append(item)
        else:
            groups.append([item])

    bars = []
    covered = 0
    for g in groups:
        if len(g) < min_width:
            continue
        c = sum(i[0] for i in g) / len(g)
        top = min(i[1] for i in g)
        bottom = max(i[2] for i in g)
        # 图例色块通常悬空；真实竖棒从基线起
        if baseline_tol < 1.0 and bottom < (h - 1) - baseline_tol * h:
            continue
        for col, t_, b_ in g:
            covered += int(mask[t_:b_ + 1, col].sum())
        bars.append({"col": c, "x_px": x0 + c, "top_px": y0 + top,
                     "base_px": y0 + bottom, "width_px": len(g)})
    conf = min(1.0, len(bars) / 3.0) if bars else 0.0
    total = int(mask.sum())
    coverage = covered / total if total else 0.0
    return {"bars": bars, "confidence": conf, "fit": round(coverage, 4),
            "coverage": round(coverage, 4)}


# ------------------------------------------------------------------ svg

def _esc(text: Any) -> str:
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _fmt(v: float) -> str:
    if v is None or not math.isfinite(v):
        return ""
    if v == 0:
        return "0"
    av = abs(v)
    if av >= 1e5 or av < 1e-3:
        return f"{v:.4g}"
    return f"{v:.6g}"


def _decimate(points: List[Tuple[float, float]], limit: int = 600) -> List[Tuple[float, float]]:
    if len(points) <= limit:
        return points
    step = len(points) / float(limit)
    return [points[min(len(points) - 1, int(i * step))] for i in range(limit)]


def _axis_ticks(axis: Dict[str, Any], lo: float, hi: float, scale: str) -> List[float]:
    """优先使用 meta 给出的刻度；没有时才生成 nice ticks。"""
    ticks = axis.get("ticks")
    if isinstance(ticks, list) and len(ticks) >= 2:
        vals: List[float] = []
        for t in ticks:
            try:
                v = float(t)
            except (TypeError, ValueError):
                continue
            if scale == "log" and v <= 0:
                continue
            if lo - 1e-9 <= v <= hi + 1e-9:
                vals.append(v)
        if len(vals) >= 2:
            return vals
    return _log_ticks(lo, hi) if scale == "log" else _nice_ticks(lo, hi)


def write_svg(path: str, spec: Dict[str, Any], series_out: List[Dict[str, Any]],
              xmap: Dict[str, Any], ymap: Dict[str, Any],
              plot_info: Dict[str, Any]) -> None:
    W, H = 1000, 720
    left, right, top, bottom = 100, 240, 60, 80
    px0, py0, px1, py1 = left, top, W - right, H - bottom

    xmin, xmax = xmap.get("min"), xmap.get("max")
    ymin, ymax = ymap.get("min"), ymap.get("max")
    if xmin is None or xmax is None or xmax == xmin:
        xs = [p[0] for s in series_out for p in s["points"]]
        xmin, xmax = (min(xs), max(xs)) if xs else (0.0, 1.0)
    if ymin is None or ymax is None or ymax == ymin:
        ys = [p[1] for s in series_out for p in s["points"]]
        ymin, ymax = (min(ys), max(ys)) if ys else (0.0, 1.0)

    x_scale = spec["x"].get("scale") or "linear"
    y_scale = spec["y"].get("scale") or "linear"

    def sx(v: float) -> float:
        if x_scale == "log" and xmin > 0 and xmax > 0 and v > 0:
            t = (math.log10(v) - math.log10(xmin)) / (math.log10(xmax) - math.log10(xmin))
            return px0 + t * (px1 - px0)
        return px0 + (v - xmin) / (xmax - xmin) * (px1 - px0)

    def sy(v: float) -> float:
        if y_scale == "log" and ymin > 0 and ymax > 0 and v > 0:
            t = (math.log10(v) - math.log10(ymin)) / (math.log10(ymax) - math.log10(ymin))
            return py1 - t * (py1 - py0)
        return py1 - (v - ymin) / (ymax - ymin) * (py1 - py0)

    xticks = _axis_ticks(spec["x"], float(xmin), float(xmax), x_scale)
    yticks = _axis_ticks(spec["y"], float(ymin), float(ymax), y_scale)

    xlabel = _axis_label(spec["x"])
    ylabel = _axis_label(spec["y"])
    title = spec.get("title") or ""

    parts: List[str] = []
    parts.append(f'<?xml version="1.0" encoding="UTF-8"?>')
    parts.append(f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
                 f'viewBox="0 0 {W} {H}" role="img">')
    parts.append(f'<rect x="0" y="0" width="{W}" height="{H}" fill="#ffffff"/>')
    if title:
        parts.append(f'<text x="{(px0 + px1) / 2:.1f}" y="{top - 28}" text-anchor="middle" '
                     f'font-family="DejaVu Sans, Arial, sans-serif" font-size="18" fill="#111111">{_esc(title)}</text>')

    # axes
    parts.append(f'<line x1="{px0}" y1="{py1}" x2="{px1}" y2="{py1}" stroke="#111111" stroke-width="1.6"/>')
    parts.append(f'<line x1="{px0}" y1="{py0}" x2="{px0}" y2="{py1}" stroke="#111111" stroke-width="1.6"/>')

    for t in xticks:
        if t < xmin - 1e-12 or t > xmax + 1e-12:
            continue
        x = sx(t)
        parts.append(f'<line x1="{x:.1f}" y1="{py1}" x2="{x:.1f}" y2="{py1 + 6}" stroke="#111111" stroke-width="1"/>')
        parts.append(f'<text x="{x:.1f}" y="{py1 + 22}" text-anchor="middle" '
                     f'font-family="DejaVu Sans, Arial, sans-serif" font-size="13" fill="#111111">{_esc(_fmt(t))}</text>')
    for t in yticks:
        if t < ymin - 1e-12 or t > ymax + 1e-12:
            continue
        y = sy(t)
        parts.append(f'<line x1="{px0 - 6}" y1="{y:.1f}" x2="{px0}" y2="{y:.1f}" stroke="#111111" stroke-width="1"/>')
        parts.append(f'<text x="{px0 - 10}" y="{y + 4:.1f}" text-anchor="end" '
                     f'font-family="DejaVu Sans, Arial, sans-serif" font-size="13" fill="#111111">{_esc(_fmt(t))}</text>')

    if xlabel:
        parts.append(f'<text x="{(px0 + px1) / 2:.1f}" y="{H - 26}" text-anchor="middle" '
                     f'font-family="DejaVu Sans, Arial, sans-serif" font-size="15" fill="#111111">{_esc(xlabel)}</text>')
    if ylabel:
        cy = (py0 + py1) / 2
        parts.append(f'<text x="26" y="{cy:.1f}" text-anchor="middle" transform="rotate(-90 26 {cy:.1f})" '
                     f'font-family="DejaVu Sans, Arial, sans-serif" font-size="15" fill="#111111">{_esc(ylabel)}</text>')

    # series
    for s in series_out:
        color = s.get("color") or "#1f77b4"
        pts = s.get("points") or []
        if not pts:
            continue
        if s.get("type") == "bar":
            if pts:
                width = max(4.0, (px1 - px0) / max(1, len(pts)) * 0.6)
                for xv, yv in pts:
                    x = sx(xv)
                    y = sy(yv)
                    parts.append(f'<rect x="{x - width / 2:.2f}" y="{y:.2f}" width="{width:.2f}" '
                                 f'height="{max(0.0, py1 - y):.2f}" fill="{color}"/>')
        else:
            seq = _decimate([(sx(xv), sy(yv)) for xv, yv in pts])
            d = " ".join(f"{x:.2f},{y:.2f}" for x, y in seq)
            parts.append(f'<polyline points="{d}" fill="none" stroke="{color}" stroke-width="2" '
                         f'stroke-linejoin="round" stroke-linecap="round"/>')

    # legend
    lx = px1 + 24
    ly = py0 + 10
    for i, s in enumerate(series_out):
        color = s.get("color") or "#1f77b4"
        y = ly + i * 26
        if s.get("type") == "bar":
            parts.append(f'<rect x="{lx}" y="{y - 9}" width="18" height="12" fill="{color}"/>')
        else:
            parts.append(f'<line x1="{lx}" y1="{y - 3}" x2="{lx + 18}" y2="{y - 3}" stroke="{color}" stroke-width="2.4"/>')
        parts.append(f'<text x="{lx + 26}" y="{y + 2}" font-family="DejaVu Sans, Arial, sans-serif" '
                     f'font-size="13" fill="#111111">{_esc(s.get("name", ""))}</text>')

    parts.append("</svg>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts))


def _axis_label(axis: Dict[str, Any]) -> str:
    label = axis.get("label")
    unit = axis.get("unit")
    if label and unit:
        return f"{label} ({unit})"
    if label:
        return str(label)
    if unit:
        return f"({unit})"
    return ""


def _log_ticks(lo: float, hi: float) -> List[float]:
    if lo <= 0 or hi <= 0 or hi <= lo:
        return []
    a, b = math.floor(math.log10(lo)), math.ceil(math.log10(hi))
    ticks = [10 ** e for e in range(a, b + 1)]
    return [t for t in ticks if lo * 0.999 <= t <= hi * 1.001]


# ------------------------------------------------------------------ outputs

def write_csv(path: str, series_out: List[Dict[str, Any]]) -> int:
    n = 0
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["series", "x", "y"])
        for s in series_out:
            for x, y in s.get("points", []):
                w.writerow([s["name"], _fmt(x), _fmt(y)])
                n += 1
    return n


def build_result(spec: Dict[str, Any], series_out: List[Dict[str, Any]],
                 xmap: Dict[str, Any], ymap: Dict[str, Any],
                 box: Dict[str, Any], image_path: str, uncertainties: List[Dict[str, Any]],
                 n_rows: int) -> Dict[str, Any]:
    h = 0
    w = 0
    try:
        with Image.open(image_path) as im:
            w, h = im.size
    except Exception:
        pass

    out_series = []
    for s in series_out:
        pts = s.get("points", [])
        if not pts:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        out_series.append({
            "name": s["name"],
            "type": s.get("type", "line"),
            "color": s.get("color"),
            "n": len(pts),
            "x_range": [min(xs), max(xs)],
            "y_range": [min(ys), max(ys)],
            "points": [[x, y] for x, y in pts],
            "confidence": round(float(s.get("confidence", 0.0)), 3),
        })

    status = "answered" if out_series and n_rows > 0 else "partial"
    if not out_series:
        status = "partial"

    payload = {
        "case_id": spec.get("case_id") or os.path.splitext(os.path.basename(image_path))[0],
        "status": status,
        "result": {
            "task": "curve_digitization_and_vector_redraw",
            "image": {
                "file": os.path.basename(image_path),
                "size_px": [w, h],
                "plot_box_px": {"x0": box["x0"], "y0": box["y0"],
                                "x1": box["x1"], "y1": box["y1"]},
                "plot_box_source": box.get("source"),
                "plot_box_confidence": box.get("confidence"),
            },
            "axes": {
                "x": {"min": xmap.get("min"), "max": xmap.get("max"),
                      "scale": xmap.get("scale"), "label": spec["x"].get("label"),
                      "unit": spec["x"].get("unit")},
                "y": {"min": ymap.get("min"), "max": ymap.get("max"),
                      "scale": ymap.get("scale"), "label": spec["y"].get("label"),
                      "unit": spec["y"].get("unit")},
            },
            "series": out_series,
            "outputs": {"data_csv": "data.csv", "figure_svg": "figure.svg"},
            "rows": n_rows,
        },
        "claims": [
            {"kind": "observed",
             "text": f"Recovered {len(out_series)} series and {n_rows} data rows from the supplied image.",
             "evidence": "pixel-color trace inside the detected plot box; each point keeps sub-pixel provenance in the run log",
             "source_id": os.path.basename(image_path),
             "location": "data.csv"},
            {"kind": "derived",
             "text": f"Redrew the recovered series as editable vector primitives in figure.svg (text elements plus polyline/rect).",
             "evidence": "SVG contains <text> labels and vector data objects; no raster <image> element is used.",
             "source_id": "figure.svg",
             "location": "figure.svg"},
        ],
        "uncertainties": uncertainties,
    }
    # 兼容两种 judge：嵌套在 result 里，或直接读顶层
    payload["series"] = payload["result"]["series"]
    payload["axes"] = payload["result"]["axes"]
    payload["outputs"] = payload["result"]["outputs"]
    return payload
