# -*- coding: utf-8 -*-
"""chart_core.py — 科研图表的像素级基础设施（纯 Python + Pillow，numpy 可选）。

职责边界：只做像素测量（图像 IO、二值化、轴线/刻度定位、面板切分、颜色聚类、
标定换算、叠加图），不读刻度数值、不判断图例语义。刻度数字由 Agent 视觉读出，
或由可选 OCR 给出候选；标定函数只做数学换算。

所有坐标均为 (x, y)，原点在左上角，y 向下为正。输出 JSON 保留像素坐标，
便于叠加图与人工复核。
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

__version__ = "1.0.0"

# ---------------------------------------------------------------- optional deps
try:
    import numpy as np  # type: ignore
except Exception:  # pragma: no cover
    np = None

try:
    from PIL import Image, ImageDraw, ImageFont  # type: ignore
except Exception:  # pragma: no cover
    Image = None
    ImageDraw = None
    ImageFont = None


def have_numpy() -> bool:
    return np is not None


def have_pil() -> bool:
    return Image is not None


def ensure_pil() -> None:
    if Image is None:
        raise RuntimeError(
            "Pillow 未安装。请先 `pip install pillow`，或使用平台镜像自带的 scientific-python。"
        )


# ---------------------------------------------------------------- basic IO
def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_rgb(path: str) -> Tuple[Any, int, int]:
    """Return (rgb_array, width, height). Array is numpy uint8 HxWx3 if numpy exists,
    else a list of rows of (r,g,b) tuples."""
    ensure_pil()
    im = Image.open(path).convert("RGB")
    w, h = im.size
    if np is not None:
        return np.asarray(im, dtype=np.uint8), w, h
    # Row-major list of rows, each row a list of (r,g,b) tuples.
    flat = list(im.getdata())
    return [flat[y * w:(y + 1) * w] for y in range(h)], w, h


def save_json(path: str, obj: Any) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, default=_json_default)


def _json_default(o: Any) -> Any:
    if isinstance(o, (np.integer,)):  # type: ignore
        return int(o)
    if isinstance(o, (np.floating,)):  # type: ignore
        return float(o)
    if isinstance(o, (np.ndarray,)):  # type: ignore
        return o.tolist()
    if isinstance(o, (bytes, bytearray)):
        return o.decode("utf-8", "replace")
    return str(o)


def read_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------- image arrays
def to_gray(rgb: Any, w: int, h: int) -> Any:
    """Luminance 0..255. Works with numpy or list-of-pixels."""
    if np is not None:
        a = np.asarray(rgb, dtype=np.float32)
        if a.ndim == 2:
            return a
        return 0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]
    out = []
    for row in rgb:
        out.append([0.299 * p[0] + 0.587 * p[1] + 0.114 * p[2] for p in row])
    return out


def otsu_threshold(gray: Any) -> int:
    if np is not None:
        g = np.asarray(gray, dtype=np.uint8)
        hist = np.bincount(g.ravel(), minlength=256).astype(np.float64)
        total = g.size
        sum_all = float((np.arange(256) * hist).sum())
        sum_b = 0.0
        w_b = 0.0
        best_t, best_var = 127, -1.0
        for t in range(256):
            w_b += hist[t]
            if w_b == 0:
                continue
            w_f = total - w_b
            if w_f == 0:
                break
            sum_b += t * hist[t]
            m_b = sum_b / w_b
            m_f = (sum_all - sum_b) / w_f
            var = w_b * w_f * (m_b - m_f) ** 2
            if var > best_var:
                best_var, best_t = var, t
        return int(best_t)
    # pure python histogram (gray may be a flat list or a list of rows)
    hist = [0] * 256
    flat = gray
    if flat and isinstance(flat[0], (list, tuple)):
        flat = [v for row in flat for v in row]
    for v in flat:
        hist[int(v)] += 1
    total = len(flat)
    sum_all = sum(i * c for i, c in enumerate(hist))
    sum_b = 0.0
    w_b = 0.0
    best_t, best_var = 127, -1.0
    for t in range(256):
        w_b += hist[t]
        if w_b == 0:
            continue
        w_f = total - w_b
        if w_f == 0:
            break
        sum_b += t * hist[t]
        m_b = sum_b / w_b
        m_f = (sum_all - sum_b) / w_f
        var = w_b * w_f * (m_b - m_f) ** 2
        if var > best_var:
            best_var, best_t = var, t
    return int(best_t)


def binary_dark(gray: Any, thresh: Optional[int] = None) -> Any:
    """Boolean array: True where dark (ink). Otsu, capped to [80, 190]."""
    if thresh is None:
        thresh = otsu_threshold(gray)
        thresh = max(80, min(190, int(thresh)))
    if np is not None:
        return np.asarray(gray) < thresh
    if gray and isinstance(gray[0], (list, tuple)):
        return [[v < thresh for v in row] for row in gray]
    return [v < thresh for v in gray]


# ---------------------------------------------------------------- run-length / lines
def _runs_1d(mask: Sequence[bool], min_len: int = 3) -> List[Tuple[int, int]]:
    runs = []
    start = None
    for i, v in enumerate(mask):
        if v and start is None:
            start = i
        elif not v and start is not None:
            if i - start >= min_len:
                runs.append((start, i - 1))
            start = None
    if start is not None and len(mask) - start >= min_len:
        runs.append((start, len(mask) - 1))
    return runs


def line_candidates(binary: Any, min_frac: float = 0.18) -> Dict[str, List[Dict[str, Any]]]:
    """Find long horizontal/vertical dark runs.

    Returns {"h": [{"pos": y, "start": x0, "end": x1, "length": n}], "v": [...]}.
    Uses numpy row/column vectorization when available; otherwise scans rows/cols.
    """
    if np is not None:
        b = np.asarray(binary, dtype=bool)
        h, w = b.shape
        out = {"h": [], "v": []}
        # horizontal runs per row
        for y in range(h):
            row = b[y]
            if not row.any():
                continue
            # pad to find transitions
            padded = np.concatenate(([False], row, [False]))
            d = np.diff(padded.astype(np.int8))
            starts = np.where(d == 1)[0]
            ends = np.where(d == -1)[0] - 1
            for s, e in zip(starts, ends):
                if e - s + 1 >= max(3, int(min_frac * w)):
                    out["h"].append({"pos": y, "start": int(s), "end": int(e), "length": int(e - s + 1)})
        for x in range(w):
            col = b[:, x]
            if not col.any():
                continue
            padded = np.concatenate(([False], col, [False]))
            d = np.diff(padded.astype(np.int8))
            starts = np.where(d == 1)[0]
            ends = np.where(d == -1)[0] - 1
            for s, e in zip(starts, ends):
                if e - s + 1 >= max(3, int(min_frac * h)):
                    out["v"].append({"pos": x, "start": int(s), "end": int(e), "length": int(e - s + 1)})
        return out
    # fallback: scan rows and cols (slower)
    b = binary
    h = len(b)
    w = len(b[0]) if h else 0
    out = {"h": [], "v": []}
    for y in range(h):
        for s, e in _runs_1d(b[y], max(3, int(min_frac * w))):
            out["h"].append({"pos": y, "start": s, "end": e, "length": e - s + 1})
    for x in range(w):
        col = [b[y][x] for y in range(h)]
        for s, e in _runs_1d(col, max(3, int(min_frac * h))):
            out["v"].append({"pos": x, "start": s, "end": e, "length": e - s + 1})
    return out


def cluster_lines(cands: List[Dict[str, Any]], tol: int = 3) -> List[Dict[str, Any]]:
    """Merge adjacent line candidates (same pos within tol) into one, keeping max extent."""
    if not cands:
        return []
    cands = sorted(cands, key=lambda c: c["pos"])
    groups: List[List[Dict[str, Any]]] = []
    for c in cands:
        if groups and abs(c["pos"] - groups[-1][-1]["pos"]) <= tol:
            groups[-1].append(c)
        else:
            groups.append([c])
    merged = []
    for g in groups:
        pos = int(round(sum(c["pos"] for c in g) / len(g)))
        start = min(c["start"] for c in g)
        end = max(c["end"] for c in g)
        merged.append({"pos": pos, "start": int(start), "end": int(end),
                       "length": int(end - start + 1), "votes": len(g)})
    return merged


def find_plot_box(binary: Any, w: int, h: int) -> Optional[Dict[str, Any]]:
    """Locate the main plot rectangle from long dark lines.

    Strategy: pick the longest horizontal line as the bottom axis, the longest
    vertical as the left axis, then look for a top line and right line that span
    a similar extent. If no full frame, top/right are None.
    """
    cands = line_candidates(binary, min_frac=0.18)
    hs = cluster_lines(cands["h"])
    vs = cluster_lines(cands["v"])
    if not hs or not vs:
        return None
    hs.sort(key=lambda c: (c["length"], c["votes"]), reverse=True)
    vs.sort(key=lambda c: (c["length"], c["votes"]), reverse=True)
    bottom = hs[0]
    left = vs[0]
    # prefer a horizontal line whose extent covers most of the vertical axis span
    left_span = (left["start"], left["end"])
    bottom_span = (bottom["start"], bottom["end"])
    # bottom line should be the lowest long horizontal near the vertical span
    h_near = [c for c in hs if c["start"] <= left["pos"] + 20 and c["end"] >= left["pos"] - 20]
    if h_near:
        # choose the one with max y among lines with decent length
        bottom = max(h_near, key=lambda c: (c["pos"], c["length"]))
    v_near = [c for c in vs if c["start"] <= bottom["pos"] + 20 and c["end"] >= bottom["pos"] - 20]
    if v_near:
        left = min(v_near, key=lambda c: (c["pos"], -c["length"]))
    top = None
    right = None
    # top: a horizontal line above bottom, similar x extent
    for c in hs:
        if c["pos"] < bottom["pos"] - 10 and abs(c["start"] - bottom["start"]) < 0.15 * w and abs(c["end"] - bottom["end"]) < 0.15 * w:
            if top is None or c["pos"] < top["pos"]:
                top = c
    for c in vs:
        if c["pos"] > left["pos"] + 10 and abs(c["start"] - left["start"]) < 0.15 * h and abs(c["end"] - left["end"]) < 0.15 * h:
            if right is None or c["pos"] > right["pos"]:
                right = c
    box = {
        "left_x": int(left["pos"]),
        "bottom_y": int(bottom["pos"]),
        "top_y": int(top["pos"]) if top else None,
        "right_x": int(right["pos"]) if right else None,
        "left_span": [int(left["start"]), int(left["end"])],
        "bottom_span": [int(bottom["start"]), int(bottom["end"])],
        "image": [int(w), int(h)],
        "lines": {"h": hs[:8], "v": vs[:8]},
    }
    if box["top_y"] is None:
        # estimate from left axis span if it starts above bottom
        box["top_y"] = int(max(0, left["start"]))
    if box["right_x"] is None:
        box["right_x"] = int(min(w - 1, bottom["end"]))
    return box


# ---------------------------------------------------------------- ticks
def find_ticks(binary: Any, box: Dict[str, Any], w: int, h: int,
               tick_min: int = 3, tick_max: int = 18) -> Dict[str, List[int]]:
    """Tick marks = short dark runs extending outward from the axes."""
    left, bottom = box["left_x"], box["bottom_y"]
    x0, x1 = box.get("bottom_span", [left, box.get("right_x", w - 1)])
    y0, y1 = box.get("left_span", [box.get("top_y", 0), bottom])
    tx, ty = [], []
    if np is not None:
        b = np.asarray(binary, dtype=bool)
        for x in range(max(0, x0), min(w, x1 + 1)):
            run = 0
            y = bottom + 1
            while y < h and b[y, x]:
                run += 1
                y += 1
            if tick_min <= run <= tick_max:
                tx.append(x)
        for y in range(max(0, y0), min(h, y1 + 1)):
            run = 0
            x = left - 1
            while x >= 0 and b[y, x]:
                run += 1
                x -= 1
            if tick_min <= run <= tick_max:
                ty.append(y)
    else:
        for x in range(max(0, x0), min(w, x1 + 1)):
            run, y = 0, bottom + 1
            while y < h and binary[y][x]:
                run += 1
                y += 1
            if tick_min <= run <= tick_max:
                tx.append(x)
        for y in range(max(0, y0), min(h, y1 + 1)):
            run, x = 0, left - 1
            while x >= 0 and binary[y][x]:
                run += 1
                x -= 1
            if tick_min <= run <= tick_max:
                ty.append(y)
    return {"x_ticks_px": _merge_positions(tx), "y_ticks_px": _merge_positions(ty)}


def _merge_positions(vals: Iterable[int], tol: int = 4) -> List[int]:
    out: List[int] = []
    for v in sorted(vals):
        if out and v - out[-1] < tol:
            out[-1] = int(round((out[-1] + v) / 2))
        else:
            out.append(int(v))
    return out


# ---------------------------------------------------------------- OCR
def ocr_available() -> bool:
    if shutil.which("tesseract"):
        return True
    try:
        import pytesseract  # type: ignore
        _ = pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False


def ocr_image(path: str, lang: str = "eng", psm: int = 6) -> str:
    """Best-effort OCR. Returns '' if unavailable."""
    try:
        import pytesseract  # type: ignore
        from PIL import Image  # type: ignore
        im = Image.open(path)
        return pytesseract.image_to_string(im, lang=lang, config=f"--psm {psm}") or ""
    except Exception:
        pass
    exe = shutil.which("tesseract")
    if exe:
        try:
            out = subprocess.run([exe, path, "stdout", "-l", lang, "--psm", str(psm)],
                                 capture_output=True, text=True, timeout=30)
            return out.stdout or ""
        except Exception:
            return ""
    # platform-provided ocr-tool (interface varies); try common forms
    exe = shutil.which("ocr-tool")
    if exe:
        for args in ([exe, "--image", path], [exe, path], [exe, "-i", path],
                     [exe, "--input", path], [exe, "--image", path, "--format", "text"]):
            try:
                out = subprocess.run(args, capture_output=True, text=True, timeout=30)
                if out.returncode == 0 and (out.stdout or "").strip():
                    return out.stdout
            except Exception:
                continue
    return ""


_NUM_RE = re.compile(
    r"(?<![\w.])[-−–]?\s*(?:\d+(?:\.\d*)?|\.\d+)(?:\s*[eE]\s*[-+]?\d+)?(?:\s*[×xX]\s*10\s*\^?\s*[-−+]?\d+)?"
)


def parse_numbers(text: str) -> List[float]:
    """Parse numbers from OCR text, including unicode minus, 1e-3, 10^-3, ×10^3."""
    vals: List[float] = []
    if not text:
        return vals
    for m in _NUM_RE.finditer(text):
        s = m.group(0)
        s = s.replace("−", "-").replace("–", "-").replace(" ", "")
        s = s.replace("×", "x")
        try:
            if "x10" in s.lower():
                base, exp = re.split(r"[xX]10\^?", s, maxsplit=1)
                b = float(base) if base not in ("", "+", "-") else 1.0
                vals.append(b * (10 ** int(exp)))
            else:
                vals.append(float(s))
        except Exception:
            continue
    return vals


def parse_number_tokens(text: str) -> List[Dict[str, Any]]:
    """Like parse_numbers but keeps the raw token and position in text."""
    out = []
    for m in _NUM_RE.finditer(text or ""):
        raw = m.group(0).strip()
        s = raw.replace("−", "-").replace("–", "-").replace(" ", "").replace("×", "x")
        try:
            if "x10" in s.lower():
                base, exp = re.split(r"[xX]10\^?", s, maxsplit=1)
                b = float(base) if base not in ("", "+", "-") else 1.0
                val = b * (10 ** int(exp))
            else:
                val = float(s)
            out.append({"raw": raw, "value": val, "start": m.start(), "end": m.end()})
        except Exception:
            continue
    return out


# ---------------------------------------------------------------- calibration
def calibrate_axis(px: Sequence[float], vals: Sequence[float], log: bool = False) -> Dict[str, Any]:
    """Least-squares fit value = a*px + b (or log10(value) = a*px + b)."""
    px = [float(p) for p in px]
    vals = [float(v) for v in vals]
    if len(px) != len(vals) or len(px) < 2:
        return {"ok": False, "reason": "need >=2 paired ticks"}
    if log:
        if any(v <= 0 for v in vals):
            return {"ok": False, "reason": "log axis requires positive tick values"}
        ys = [math.log10(v) for v in vals]
    else:
        ys = vals
    n = len(px)
    sx = sum(px)
    sy = sum(ys)
    sxx = sum(p * p for p in px)
    sxy = sum(p * y for p, y in zip(px, ys))
    den = n * sxx - sx * sx
    if abs(den) < 1e-12:
        return {"ok": False, "reason": "degenerate tick positions"}
    a = (n * sxy - sx * sy) / den
    b = (sy - a * sx) / n
    pred = [a * p + b for p in px]
    ss_res = sum((y - q) ** 2 for y, q in zip(ys, pred))
    mean_y = sy / n
    ss_tot = sum((y - mean_y) ** 2 for y in ys)
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 1e-12 else 1.0
    # residual in pixel units (useful for confidence)
    if abs(a) > 1e-12:
        resid_px = [abs((y - q) / a) for y, q in zip(ys, pred)]
    else:
        resid_px = [0.0] * n
    return {
        "ok": True,
        "a": a,
        "b": b,
        "log": bool(log),
        "r2": r2,
        "max_resid_px": max(resid_px) if resid_px else 0.0,
        "rmse_px": math.sqrt(sum(r * r for r in resid_px) / n) if resid_px else 0.0,
        "n": n,
        "predict": lambda p: (10 ** (a * p + b)) if log else (a * p + b),
    }


def axis_type_from_ticks(px: Sequence[float], vals: Sequence[float]) -> Dict[str, Any]:
    """Compare linear vs log fit; return type + confidence + both fits."""
    if len(px) < 3 or len(px) != len(vals):
        return {"type": "unknown", "confidence": 0.0}
    lin = calibrate_axis(px, vals, log=False)
    log = calibrate_axis(px, vals, log=True)
    if not lin.get("ok") and not log.get("ok"):
        return {"type": "unknown", "confidence": 0.0}
    if not log.get("ok"):
        return {"type": "linear", "confidence": 0.5, "linear": _strip_fn(lin)}
    if not lin.get("ok"):
        return {"type": "log", "confidence": 0.5, "log": _strip_fn(log)}
    # compare normalized residual: linear residual in value units / value range
    lin_r = lin["rmse_px"]
    log_r = log["rmse_px"]
    # if values span > 20x and log residual is clearly smaller -> log
    span = (max(vals) / min(vals)) if min(vals) > 0 else 1.0
    if span > 8 and log_r < lin_r * 0.7:
        typ, conf = "log", min(0.99, 0.55 + 0.45 * (1 - log_r / max(lin_r, 1e-9)))
    elif lin_r < log_r * 0.7:
        typ, conf = "linear", min(0.99, 0.55 + 0.45 * (1 - lin_r / max(log_r, 1e-9)))
    else:
        typ, conf = "linear", 0.5
    return {"type": typ, "confidence": float(conf), "linear": _strip_fn(lin), "log": _strip_fn(log)}


def _strip_fn(d: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in d.items() if k != "predict"}


def predict(calib: Dict[str, Any], px: float) -> float:
    a, b = calib["a"], calib["b"]
    if calib.get("log"):
        return 10 ** (a * px + b)
    return a * px + b


def inverse_px(calib: Dict[str, Any], value: float) -> float:
    a, b = calib["a"], calib["b"]
    y = math.log10(value) if calib.get("log") else value
    return (y - b) / a if abs(a) > 1e-12 else float("nan")


# ---------------------------------------------------------------- panels
def panel_boxes(binary: Any, w: int, h: int, min_gap: int = 12,
                ink_frac: float = 0.001) -> List[Dict[str, int]]:
    """Split a multi-panel figure by blank row/column bands.

    Only wide blank bands count as panel separators. A 2 px axis line makes
    every column non-blank under a 0.1% threshold, so a single plot is not
    split at bar gaps; a real gap between panels is 0-ink and wide enough.
    """
    if np is not None:
        b = np.asarray(binary, dtype=bool)
        row_ink = b.sum(axis=1)
        col_ink = b.sum(axis=0)
    else:
        row_ink = [sum(1 for v in row if v) for row in binary]
        col_ink = [sum(1 for y in range(h) if binary[y][x]) for x in range(w)]
    row_thr = max(1, int(ink_frac * w))
    col_thr = max(1, int(ink_frac * h))
    row_min = max(min_gap, int(0.04 * h))
    col_min = max(min_gap, int(0.04 * w))

    def gaps(ink, thr, min_len):
        out = []
        start = None
        for i, v in enumerate(ink):
            if v <= thr and start is None:
                start = i
            elif v > thr and start is not None:
                if i - start >= min_len:
                    out.append((start, i - 1))
                start = None
        if start is not None and len(ink) - start >= min_len:
            out.append((start, len(ink) - 1))
        return out

    rg = gaps(row_ink, row_thr, row_min)
    cg = gaps(col_ink, col_thr, col_min)
    # cut points at middle of gaps, but avoid cutting inside the outer margins
    ycuts = [int((a + b) / 2) for a, b in rg if a > 0.05 * h and b < 0.95 * h]
    xcuts = [int((a + b) / 2) for a, b in cg if a > 0.05 * w and b < 0.95 * w]

    def split(lo, hi, cuts):
        if not cuts:
            return [(lo, hi)]
        pts = [lo] + [c for c in cuts if lo < c < hi] + [hi]
        return [(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]

    boxes = []
    for y0, y1 in split(0, h, ycuts):
        for x0, x1 in split(0, w, xcuts):
            # tighten to ink
            if np is not None:
                sub = b[y0:y1, x0:x1]
                if not sub.any():
                    continue
                ys, xs = np.where(sub)
                bx0, bx1 = x0 + int(xs.min()), x0 + int(xs.max())
                by0, by1 = y0 + int(ys.min()), y0 + int(ys.max())
            else:
                xs, ys = [], []
                for yy in range(y0, y1):
                    for xx in range(x0, x1):
                        if binary[yy][xx]:
                            xs.append(xx)
                            ys.append(yy)
                if not xs:
                    continue
                bx0, bx1, by0, by1 = min(xs), max(xs), min(ys), max(ys)
            if bx1 - bx0 < 30 or by1 - by0 < 30:
                continue
            boxes.append({"x0": int(bx0), "y0": int(by0), "x1": int(bx1), "y1": int(by1)})
    # sort reading order: top-to-bottom, left-to-right
    boxes.sort(key=lambda r: (r["y0"] // max(1, h // 8), r["x0"]))
    if not boxes:
        boxes = [{"x0": 0, "y0": 0, "x1": w - 1, "y1": h - 1}]
    return boxes


def crop(arr: Any, box: Dict[str, int]) -> Any:
    x0, y0, x1, y1 = box["x0"], box["y0"], box["x1"], box["y1"]
    if np is not None:
        return arr[y0:y1 + 1, x0:x1 + 1]
    # list-of-pixels -> rows
    return [arr[y][x0:x1 + 1] for y in range(y0, y1 + 1)]


def save_crop(path: str, arr: Any, box: Dict[str, int]) -> None:
    ensure_pil()
    sub = crop(arr, box)
    if np is not None:
        Image.fromarray(np.asarray(sub, dtype=np.uint8)).save(path)
    else:
        w = box["x1"] - box["x0"] + 1
        h = box["y1"] - box["y0"] + 1
        im = Image.new("RGB", (w, h))
        im.putdata(sub)
        im.save(path)


# ---------------------------------------------------------------- colors
def is_grayish(c: Sequence[int], tol: int = 18) -> bool:
    r, g, b = int(c[0]), int(c[1]), int(c[2])
    return max(r, g, b) - min(r, g, b) < tol


def is_light(c: Sequence[int], thresh: int = 235) -> bool:
    return min(int(c[0]), int(c[1]), int(c[2])) > thresh


def is_dark(c: Sequence[int], thresh: int = 60) -> bool:
    return max(int(c[0]), int(c[1]), int(c[2])) < thresh


def color_clusters(rgb: Any, box: Dict[str, int], max_colors: int = 8,
                   min_count: int = 40) -> List[Dict[str, Any]]:
    """Cluster saturated non-gray colors in the plot area.

    Returns [{"rgb": [r,g,b], "count": n, "bbox": [x0,y0,x1,y1]}]. Quantizes to
    24-level bins, merges nearby bins, and filters white/black/gray/grid colors.
    """
    x0, y0, x1, y1 = box["x0"], box["y0"], box["x1"], box["y1"]
    buckets: Dict[Tuple[int, int, int], List[int]] = {}
    if np is not None:
        sub = np.asarray(rgb, dtype=np.int16)[y0:y1 + 1, x0:x1 + 1]
        h, w = sub.shape[:2]
        # sample for speed if huge
        step = max(1, int(math.sqrt((w * h) / 250000)))
        for yy in range(0, h, step):
            for xx in range(0, w, step):
                r, g, b = int(sub[yy, xx, 0]), int(sub[yy, xx, 1]), int(sub[yy, xx, 2])
                if is_light((r, g, b)) or is_dark((r, g, b)) or is_grayish((r, g, b), 22):
                    continue
                key = (r // 24, g // 24, b // 24)
                rec = buckets.setdefault(key, [0, 0, 0, 0, 10 ** 9, 10 ** 9, -1, -1])
                rec[0] += 1
                rec[1] += r
                rec[2] += g
                rec[3] += b
                rec[4] = min(rec[4], xx)
                rec[5] = min(rec[5], yy)
                rec[6] = max(rec[6], xx)
                rec[7] = max(rec[7], yy)
    else:
        # Pure-Python fallback: rgb is a row-major list of rows.
        for yy in range(y0, y1 + 1):
            for xx in range(x0, x1 + 1):
                c = rgb[yy][xx]
                r, g, b = int(c[0]), int(c[1]), int(c[2])
                if is_light((r, g, b)) or is_dark((r, g, b)) or is_grayish((r, g, b), 22):
                    continue
                key = (r // 24, g // 24, b // 24)
                rec = buckets.setdefault(key, [0, 0, 0, 0, 10 ** 9, 10 ** 9, -1, -1])
                rec[0] += 1
                rec[1] += r
                rec[2] += g
                rec[3] += b
                rec[4] = min(rec[4], xx - x0)
                rec[5] = min(rec[5], yy - y0)
                rec[6] = max(rec[6], xx - x0)
                rec[7] = max(rec[7], yy - y0)
    items = []
    for key, rec in buckets.items():
        count = rec[0]
        if count < min_count:
            continue
        items.append({
            "rgb": [int(rec[1] / count), int(rec[2] / count), int(rec[3] / count)],
            "count": int(count),
            "bbox": [rec[4] + x0, rec[5] + y0, rec[6] + x0, rec[7] + y0],
        })
    items.sort(key=lambda d: d["count"], reverse=True)
    # merge similar colors
    merged: List[Dict[str, Any]] = []
    for it in items:
        for m in merged:
            if max(abs(it["rgb"][i] - m["rgb"][i]) for i in range(3)) <= 24:
                m["count"] += it["count"]
                m["bbox"] = [min(m["bbox"][0], it["bbox"][0]), min(m["bbox"][1], it["bbox"][1]),
                             max(m["bbox"][2], it["bbox"][2]), max(m["bbox"][3], it["bbox"][3])]
                break
        else:
            merged.append(dict(it))
    merged.sort(key=lambda d: d["count"], reverse=True)
    return merged[:max_colors]


def color_dist(c: Sequence[int], target: Sequence[int]) -> int:
    return max(abs(int(c[0]) - int(target[0])), abs(int(c[1]) - int(target[1])), abs(int(c[2]) - int(target[2])))


# ---------------------------------------------------------------- overlay
def draw_overlay(rgb: Any, box: Dict[str, int], points: Sequence[Dict[str, Any]],
                 out_path: str, extra_lines: Optional[List[Tuple[int, int, int, int]]] = None,
                 title: str = "") -> None:
    """Draw extracted points back onto the original image for visual QA."""
    ensure_pil()
    if np is not None:
        im = Image.fromarray(np.asarray(rgb, dtype=np.uint8)).convert("RGB")
    else:
        h = len(rgb)
        w = len(rgb[0]) if h else 1
        im = Image.new("RGB", (w, h))
        im.putdata([tuple(p) for row in rgb for p in row])
    dr = ImageDraw.Draw(im)
    # plot box
    dr.rectangle([box["x0"], box["y0"], box["x1"], box["y1"]], outline=(255, 0, 255), width=2)
    if extra_lines:
        for (x0, y0, x1, y1) in extra_lines:
            dr.line([x0, y0, x1, y1], fill=(255, 140, 0), width=2)
    # points
    for p in points:
        x, y = int(round(p.get("x_px", 0))), int(round(p.get("y_px", 0)))
        r = 2
        color = tuple(p.get("draw_rgb", [255, 0, 0]))
        dr.ellipse([x - r, y - r, x + r, y + r], fill=color, outline=(255, 255, 255))
    if title:
        dr.text((max(2, box["x0"]), max(2, box["y0"] - 14)), title, fill=(255, 0, 255))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
    im.save(out_path)


# ---------------------------------------------------------------- geometry helpers
def median(vals: Sequence[float]) -> float:
    if not vals:
        return float("nan")
    s = sorted(vals)
    n = len(s)
    return s[n // 2] if n % 2 else 0.5 * (s[n // 2 - 1] + s[n // 2])


def mean(vals: Sequence[float]) -> float:
    return sum(vals) / len(vals) if vals else float("nan")


def stdev(vals: Sequence[float]) -> float:
    if len(vals) < 2:
        return 0.0
    m = mean(vals)
    return math.sqrt(sum((v - m) ** 2 for v in vals) / (len(vals) - 1))


def linear_fit(x: Sequence[float], y: Sequence[float]) -> Dict[str, float]:
    n = min(len(x), len(y))
    if n < 2:
        return {"slope": float("nan"), "intercept": float("nan"), "r2": float("nan")}
    x = [float(v) for v in x[:n]]
    y = [float(v) for v in y[:n]]
    sx, sy = sum(x), sum(y)
    sxx = sum(v * v for v in x)
    sxy = sum(a * b for a, b in zip(x, y))
    den = n * sxx - sx * sx
    if abs(den) < 1e-12:
        return {"slope": float("nan"), "intercept": float("nan"), "r2": float("nan")}
    slope = (n * sxy - sx * sy) / den
    intercept = (sy - slope * sx) / n
    pred = [slope * v + intercept for v in x]
    ss_res = sum((a - b) ** 2 for a, b in zip(y, pred))
    m = sy / n
    ss_tot = sum((a - m) ** 2 for a in y)
    r2 = 1 - ss_res / ss_tot if ss_tot > 1e-12 else 1.0
    return {"slope": slope, "intercept": intercept, "r2": r2}


def fmt_num(v: float, sig: int = 4) -> str:
    if v is None or (isinstance(v, float) and (math.isnan(v) or math.isinf(v))):
        return "not_reported"
    if v == 0:
        return "0"
    av = abs(v)
    if av >= 1e5 or av < 1e-3:
        return f"{v:.{sig - 1}e}"
    # decimals based on magnitude
    dec = max(0, sig - 1 - int(math.floor(math.log10(av))))
    return f"{v:.{dec}f}".rstrip("0").rstrip(".")


def safe_float(v: Any, default: float = float("nan")) -> float:
    try:
        f = float(v)
        return f if math.isfinite(f) else default
    except Exception:
        return default
