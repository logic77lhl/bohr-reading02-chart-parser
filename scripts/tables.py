# -*- coding: utf-8 -*-
"""tables.py — 读取配套原表（CSV/TSV/XLSX/XLS/JSON），保留列名、单位与行级证据。

表格是"原表"事实来源：图中读出的数值与表冲突时，以原表为数值优先，
但冲突必须写进 uncertainty；图仍用于趋势/可视化证据。
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

TABLE_EXTS = {".csv", ".tsv", ".txt", ".xlsx", ".xls", ".xlsm", ".json"}


def is_table(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in TABLE_EXTS


def read_table(path: str, max_rows: int = 5000) -> Dict[str, Any]:
    """Return {"path", "columns", "rows", "units", "format", "notes"}.

    rows is a list of dicts; values are strings/numbers as read.
    """
    ext = os.path.splitext(path)[1].lower()
    notes: List[str] = []
    if ext in (".xlsx", ".xls", ".xlsm"):
        return _read_excel(path, max_rows, notes)
    if ext == ".json":
        return _read_json_table(path, max_rows, notes)
    # delimited text
    raw = _read_text(path)
    if raw is None:
        return {"path": path, "columns": [], "rows": [], "units": {}, "format": ext,
                "notes": ["unreadable"]}
    # detect delimiter
    sample = raw[:4096]
    delim = ","
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
        delim = dialect.delimiter
    except Exception:
        if sample.count("\t") > sample.count(","):
            delim = "\t"
        elif sample.count(";") > sample.count(","):
            delim = ";"
    reader = csv.reader(io.StringIO(raw), delimiter=delim)
    rows_raw = list(reader)
    if not rows_raw:
        return {"path": path, "columns": [], "rows": [], "units": {}, "format": ext,
                "notes": ["empty"]}
    header = [h.strip() for h in rows_raw[0]]
    data = []
    for r in rows_raw[1:max_rows + 1]:
        if not any(str(c).strip() for c in r):
            continue
        row = {}
        for i, h in enumerate(header):
            row[h or f"col{i+1}"] = _coerce(r[i].strip() if i < len(r) else "")
        data.append(row)
    units = extract_units(header)
    return {"path": path, "columns": header, "rows": data, "units": units,
            "format": ext.lstrip("."), "delimiter": delim, "notes": notes}


def _read_text(path: str) -> Optional[str]:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except Exception:
            continue
    return None


def _coerce(s: Any) -> Any:
    if isinstance(s, (int, float)) and not isinstance(s, bool):
        return s
    if s is None:
        return ""
    s = str(s)
    if s == "":
        return ""
    s2 = s.replace(",", "") if re.match(r"^[-−+]?\d{1,3}(,\d{3})+(\.\d+)?$", s) else s
    s2 = s2.replace("−", "-")
    try:
        if re.match(r"^[-+]?\d+$", s2):
            return int(s2)
        if re.match(r"^[-+]?(\d+\.\d*|\.\d+)([eE][-+]?\d+)?$", s2):
            return float(s2)
    except Exception:
        pass
    return s


def _read_excel(path: str, max_rows: int, notes: List[str]) -> Dict[str, Any]:
    try:
        import pandas as pd  # type: ignore
        df = pd.read_excel(path, nrows=max_rows)
        columns = [str(c).strip() for c in df.columns]
        rows = []
        for _, r in df.iterrows():
            rows.append({columns[i]: _coerce(str(r.iloc[i])) for i in range(len(columns))})
        return {"path": path, "columns": columns, "rows": rows,
                "units": extract_units(columns), "format": "xlsx", "notes": notes}
    except Exception as e:
        notes.append(f"excel_read_failed:{type(e).__name__}")
        return {"path": path, "columns": [], "rows": [], "units": {},
                "format": "xlsx", "notes": notes}


def _read_json_table(path: str, max_rows: int, notes: List[str]) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            obj = json.load(f)
        if isinstance(obj, list) and obj and isinstance(obj[0], dict):
            columns = list(obj[0].keys())
            rows = obj[:max_rows]
            return {"path": path, "columns": columns, "rows": rows,
                    "units": extract_units(columns), "format": "json", "notes": notes}
        if isinstance(obj, dict):
            # look for a list of dicts
            for k, v in obj.items():
                if isinstance(v, list) and v and isinstance(v[0], dict):
                    columns = list(v[0].keys())
                    return {"path": path, "columns": columns, "rows": v[:max_rows],
                            "units": extract_units(columns), "format": "json",
                            "notes": notes + [f"table_key:{k}"]}
    except Exception as e:
        notes.append(f"json_read_failed:{type(e).__name__}")
    return {"path": path, "columns": [], "rows": [], "units": {}, "format": "json",
            "notes": notes}


_UNIT_RE = re.compile(r"[\(\[\{]\s*([^\)\]\}]{1,24})\s*[\)\]\}]")


def extract_units(columns: Sequence[str]) -> Dict[str, str]:
    units = {}
    for c in columns:
        m = _UNIT_RE.search(str(c))
        if m:
            units[str(c)] = m.group(1).strip()
    return units


def numeric_columns(table: Dict[str, Any]) -> List[str]:
    cols = []
    for c in table.get("columns", []):
        vals = [r.get(c) for r in table.get("rows", [])[:200]]
        nums = [v for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if nums and len(nums) >= max(3, 0.5 * len([v for v in vals if v != ""])):
            cols.append(c)
    return cols


def summarize_table(table: Dict[str, Any], max_rows_in_result: int = 200) -> Dict[str, Any]:
    cols = table.get("columns", [])
    rows = table.get("rows", [])
    nums = numeric_columns(table)
    stats = {}
    for c in nums:
        vals = [float(r[c]) for r in rows if isinstance(r.get(c), (int, float))]
        if not vals:
            continue
        vals_sorted = sorted(vals)
        stats[c] = {
            "n": len(vals),
            "min": vals_sorted[0],
            "max": vals_sorted[-1],
            "mean": sum(vals) / len(vals),
            "median": vals_sorted[len(vals_sorted) // 2],
        }
    return {
        "path": table.get("path"),
        "format": table.get("format"),
        "columns": cols,
        "units": table.get("units", {}),
        "n_rows": len(rows),
        "numeric_columns": nums,
        "column_stats": stats,
        "rows": rows[:max_rows_in_result],
        "truncated": len(rows) > max_rows_in_result,
        "notes": table.get("notes", []),
    }


def crosscheck_series(series: Sequence[Dict[str, Any]], table: Dict[str, Any],
                      x_col: Optional[str] = None, y_col: Optional[str] = None,
                      tol_rel: float = 0.1) -> List[Dict[str, Any]]:
    """Compare an extracted series against a table if columns can be matched.

    This is deliberately conservative: it only reports overlaps and relative
    differences; it never replaces the figure data automatically.
    """
    if not series or not table.get("rows"):
        return []
    cols = table.get("columns", [])
    num = numeric_columns(table)
    if len(num) < 2:
        return []
    xc = x_col or num[0]
    yc = y_col or num[1]
    if xc not in cols or yc not in cols:
        return []
    pts = series[0].get("points", [])
    if not pts:
        return []
    tvals = [(float(r[xc]), float(r[yc])) for r in table["rows"]
             if isinstance(r.get(xc), (int, float)) and isinstance(r.get(yc), (int, float))]
    if not tvals:
        return []
    diffs = []
    for p in pts[::max(1, len(pts) // 20)]:
        nearest = min(tvals, key=lambda t: abs(t[0] - p["x"]))
        denom = max(abs(nearest[1]), 1e-12)
        rel = abs(nearest[1] - p["y"]) / denom
        diffs.append({"x": p["x"], "figure_y": p["y"], "table_x": nearest[0],
                      "table_y": nearest[1], "rel_diff": rel})
    bad = [d for d in diffs if d["rel_diff"] > tol_rel]
    return [{"table": table.get("path"), "x_col": xc, "y_col": yc,
             "n_checked": len(diffs), "n_over_tol": len(bad),
             "max_rel_diff": max((d["rel_diff"] for d in diffs), default=0.0),
             "examples": diffs[:5], "over_tol_examples": bad[:5]}]

# ---------------------------------------------------------------- material.json
_TABLE_ID_RE = re.compile(r"\b([A-Za-z]{1,4}\d{1,6}[-_]P\d{1,6})\b")


def _split_md_row(line: str) -> list:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def parse_markdown_table(text: str) -> Optional[Dict[str, Any]]:
    """Parse the first markdown table in text; return columns/rows or None."""
    lines = [ln.rstrip() for ln in str(text).splitlines()]
    for i in range(len(lines) - 1):
        if "|" not in lines[i] or "|" not in lines[i + 1]:
            continue
        sep = lines[i + 1].strip()
        if not re.match(r"^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?$", sep):
            continue
        header = _split_md_row(lines[i])
        rows = []
        for ln in lines[i + 2:]:
            if "|" not in ln:
                break
            cells = _split_md_row(ln)
            if len(cells) < len(header):
                cells += [""] * (len(header) - len(cells))
            rows.append({header[j]: _coerce(cells[j]) for j in range(len(header))})
        return {"columns": header, "rows": rows}
    return None


def _table_from_dict(d: Dict[str, Any], path: str) -> Optional[Dict[str, Any]]:
    cols = d.get("columns") or d.get("header") or d.get("headers")
    rows = d.get("rows") or d.get("data") or d.get("cells") or d.get("body")
    caption = d.get("caption") or d.get("title") or d.get("description") or ""
    sid = d.get("source_id") or d.get("table_id") or d.get("id") or d.get("label")
    if not sid:
        m = _TABLE_ID_RE.search(str(caption))
        if m:
            sid = m.group(1)
    if isinstance(cols, str) and isinstance(rows, list):
        cols = [c.strip() for c in re.split(r"[,;\t]", cols) if c.strip()]
    if isinstance(rows, list) and rows and isinstance(rows[0], dict) and not cols:
        cols = list(rows[0].keys())
    if isinstance(cols, list) and isinstance(rows, list):
        norm_rows = []
        for r in rows:
            if isinstance(r, dict):
                norm_rows.append({str(k): v for k, v in r.items()})
            elif isinstance(r, list):
                norm_rows.append({str(cols[j]) if j < len(cols) else f"col{j+1}": _coerce(v)
                                  for j, v in enumerate(r)})
        if norm_rows:
            return {"path": path, "source_id": str(sid) if sid else "",
                    "caption": str(caption), "columns": [str(c) for c in cols],
                    "rows": norm_rows, "units": extract_units([str(c) for c in cols]),
                    "format": "json", "notes": []}
    # markdown table inside a text field
    for key in ("content", "text", "markdown", "raw", "table"):
        if isinstance(d.get(key), str):
            md = parse_markdown_table(d[key])
            if md:
                return {"path": path, "source_id": str(sid) if sid else "",
                        "caption": str(caption), "columns": md["columns"],
                        "rows": md["rows"], "units": extract_units(md["columns"]),
                        "format": "markdown", "notes": []}
    return None


def extract_tables_from_obj(obj: Any, path: str = "material.json",
                            max_tables: int = 100) -> List[Dict[str, Any]]:
    """Recursively find literal tables in material.json / case.json.

    Accepts rows+columns dicts, lists of row dicts, and markdown tables inside
    text fields. Returns tables compatible with summarize_table().
    """
    out: List[Dict[str, Any]] = []
    seen = set()

    def add(t: Optional[Dict[str, Any]]):
        if not t or len(out) >= max_tables:
            return
        key = (t.get("source_id"), t.get("caption"), tuple(t.get("columns", [])))
        if key in seen:
            return
        seen.add(key)
        out.append(t)

    def walk(node: Any, depth: int = 0):
        if depth > 8 or len(out) >= max_tables:
            return
        if isinstance(node, dict):
            t = _table_from_dict(node, path)
            if t:
                add(t)
            for v in node.values():
                walk(v, depth + 1)
        elif isinstance(node, list):
            # a list of dicts with the same keys can be a table, but a list of
            # table descriptors (source_id/columns/rows) must be recursed into.
            if node and all(isinstance(x, dict) for x in node[:20]):
                keys = set(node[0].keys())
                descriptor_keys = {"rows", "columns", "header", "headers", "data",
                                   "cells", "body", "source_id", "caption", "table_id"}
                if keys & descriptor_keys:
                    for v in node:
                        walk(v, depth + 1)
                    return
                if len(keys) >= 2 and all(set(x.keys()) == keys for x in node[:20]):
                    add({"path": path, "source_id": "", "caption": "",
                         "columns": list(node[0].keys()), "rows": node,
                         "units": extract_units(list(node[0].keys())),
                         "format": "json-list", "notes": []})
                    return
            for v in node:
                walk(v, depth + 1)
        elif isinstance(node, str):
            md = parse_markdown_table(node)
            if md:
                add({"path": path, "source_id": "", "caption": "",
                     "columns": md["columns"], "rows": md["rows"],
                     "units": extract_units(md["columns"]),
                     "format": "markdown", "notes": []})

    walk(obj)
    return out
