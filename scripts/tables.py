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
        nonempty = len([v for v in vals if v != "" and v is not None])
        # Two numeric cells are enough for a small condition table; require the
        # column to be mostly numeric so a stray number in a text column is not
        # promoted to a measurement column.
        if nums and len(nums) >= 2 and len(nums) >= 0.5 * max(1, nonempty):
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
        "source_id": table.get("source_id") or "",
        "paragraph_id": table.get("paragraph_id") or table.get("source_id") or "",
        "paragraph_text": table.get("paragraph_text") or "",
        "caption": table.get("caption") or "",
        "columns": cols,
        "units": table.get("units", {}),
        "n_rows": len(rows),
        "numeric_columns": nums,
        "column_stats": stats,
        "group_stats": group_summary(table),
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


def _looks_like_table_id(key: str) -> bool:
    """True for ids such as ``C01-P003`` / ``table_3`` / ``P041`` / ``T2``.

    Used to lift an id that appears only as a dict key in mapping-shaped
    material.json, so the table still gets its required source_id.
    """
    k = str(key or "").strip()
    if not (1 <= len(k) <= 40):
        return False
    if _TABLE_ID_RE.search(k):
        return True
    return bool(re.match(r"^(?:[A-Za-z]{1,6}[-_]?)?P?\d{1,8}$", k)) or \
        bool(re.match(r"^(?:table|tab|tbl|fig|figure|para|p)[-_]?\d{1,6}$", k, re.I))


def _split_md_row(line: str) -> list:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def parse_html_table(text: str) -> Optional[Dict[str, Any]]:
    """Parse the first HTML <table> in text (PDF extractors often emit HTML)."""
    from html.parser import HTMLParser

    class _T(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.rows: List[List[str]] = []
            self.cur: Optional[List[str]] = None
            self.cell: Optional[List[str]] = None
            self.done = False
            self.depth = 0

        def handle_starttag(self, tag, attrs):
            tag = tag.lower()
            if tag == "table":
                self.depth += 1
            elif self.depth and tag == "tr":
                self.cur = []
            elif self.depth and tag in ("td", "th"):
                self.cell = []
            elif self.depth and tag == "br" and self.cell is not None:
                self.cell.append(" ")

        def handle_endtag(self, tag):
            tag = tag.lower()
            if tag in ("td", "th") and self.cell is not None:
                if self.cur is not None:
                    self.cur.append(re.sub(r"\s+", " ", "".join(self.cell)).strip())
                self.cell = None
            elif tag == "tr" and self.cur is not None:
                if any(c for c in self.cur):
                    self.rows.append(self.cur)
                self.cur = None
            elif tag == "table":
                self.depth -= 1
                if self.depth <= 0:
                    self.done = True

        def handle_data(self, data):
            if self.cell is not None:
                self.cell.append(data)

    if "<table" not in str(text).lower():
        return None
    p = _T()
    try:
        p.feed(str(text))
    except Exception:
        return None
    rows = [r for r in p.rows if any(str(c).strip() for c in r)]
    if len(rows) < 2:
        return None
    header = [str(c).strip() or f"col{j+1}" for j, c in enumerate(rows[0])]
    body = []
    for r in rows[1:]:
        cells = list(r) + [""] * (len(header) - len(r))
        body.append({header[j]: _coerce(cells[j]) for j in range(len(header))})
    return {"columns": header, "rows": body}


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


def _table_from_dict(d: Dict[str, Any], path: str,
                     ctx: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    ctx = ctx or {}
    cols = (d.get("columns") or d.get("header") or d.get("headers")
            or d.get("column_names") or d.get("fields"))
    rows = (d.get("rows") or d.get("data") or d.get("cells") or d.get("body")
            or d.get("values") or d.get("records"))
    caption = (d.get("caption") or d.get("table_caption") or d.get("title")
               or d.get("description") or d.get("name") or "")
    sid = (d.get("source_id") or d.get("table_id") or d.get("paragraph_id")
           or d.get("id") or d.get("label"))
    if not sid:
        sid = ctx.get("id") or ""
    if not sid:
        m = _TABLE_ID_RE.search(str(caption))
        if m:
            sid = m.group(1)
    # columns may be described as [{"name": ...}, ...]
    if isinstance(cols, list) and cols and all(isinstance(c, dict) for c in cols):
        cols = [str(c.get("name") or c.get("label") or c.get("title")
                    or c.get("header") or c.get("text") or i)
                for i, c in enumerate(cols)]
    if isinstance(cols, str) and isinstance(rows, list):
        cols = [c.strip() for c in re.split(r"[,;\t]", cols) if c.strip()]
    # column-oriented data: {"rows": {"x": [1,2], "y": [3,4]}}
    if isinstance(rows, dict):
        keys = [str(k) for k in rows.keys()]
        vals = list(rows.values())
        if vals and all(isinstance(v, (list, tuple)) for v in vals):
            n = max(len(v) for v in vals)
            rows = [{keys[j]: (vals[j][i] if i < len(vals[j]) else "")
                     for j in range(len(keys))} for i in range(n)]
            if not cols:
                cols = keys
    if isinstance(rows, list) and rows and isinstance(rows[0], dict) and not cols:
        cols = list(rows[0].keys())
    # row-major data without a header: use the first row as the header when
    # every cell is a non-numeric label.
    if isinstance(cols, list) and isinstance(rows, list) and rows and isinstance(rows[0], list):
        if not any(str(c).strip() for c in cols) and all(
                isinstance(v, str) and not re.match(r"^[-+]?\d", v.strip())
                for v in rows[0]):
            cols = [str(v).strip() for v in rows[0]]
            rows = rows[1:]
    if isinstance(cols, list) and isinstance(rows, list):
        norm_rows = []
        for r in rows:
            if isinstance(r, dict):
                norm_rows.append({str(k): v for k, v in r.items()})
            elif isinstance(r, (list, tuple)):
                norm_rows.append({str(cols[j]) if j < len(cols) else f"col{j+1}": _coerce(v)
                                  for j, v in enumerate(r)})
            elif isinstance(r, str):
                cells = [c.strip() for c in re.split(r"[,;\t|]", r)]
                norm_rows.append({str(cols[j]) if j < len(cols) else f"col{j+1}": _coerce(v)
                                  for j, v in enumerate(cells)})
        if norm_rows:
            ptext = str(ctx.get("text") or d.get("text") or d.get("content") or "")
            return {"path": path, "source_id": str(sid) if sid else "",
                    "paragraph_id": str(sid) if sid else "",
                    "paragraph_text": ptext[:2000],
                    "caption": str(caption), "columns": [str(c) for c in cols],
                    "rows": norm_rows, "units": extract_units([str(c) for c in cols]),
                    "format": "json", "notes": []}
    # markdown or HTML table inside a text field
    for key in ("content", "text", "markdown", "raw", "table", "html"):
        if isinstance(d.get(key), str):
            md = parse_markdown_table(d[key]) or parse_html_table(d[key])
            if md:
                return {"path": path, "source_id": str(sid) if sid else "",
                        "paragraph_id": str(sid) if sid else "",
                        "paragraph_text": str(ctx.get("text") or d.get(key) or "")[:2000],
                        "caption": str(caption), "columns": md["columns"],
                        "rows": md["rows"], "units": extract_units(md["columns"]),
                        "format": "markdown" if "|" in d[key][:200] else "html",
                        "notes": []}
    return None


def extract_tables_from_obj(obj: Any, path: str = "material.json",
                            max_tables: int = 100) -> List[Dict[str, Any]]:
    """Recursively find literal tables in material.json / case.json.

    Accepts rows+columns dicts, lists of row dicts, column-oriented data and
    markdown tables inside text fields. The nearest ancestor id
    (``paragraph_id``/``id``) is propagated so a table nested in a paragraph
    record still gets the required ``source_id`` (e.g. ``C01-P003``).
    Returns tables compatible with summarize_table().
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

    def walk(node: Any, depth: int = 0, ctx: Optional[Dict[str, Any]] = None):
        if depth > 8 or len(out) >= max_tables:
            return
        ctx = dict(ctx or {})
        if isinstance(node, dict):
            cid = (node.get("paragraph_id") or node.get("source_id")
                   or node.get("table_id") or node.get("id"))
            if isinstance(cid, (str, int)) and re.match(r"^[A-Za-z0-9_\-\.]{1,40}$", str(cid)):
                ctx["id"] = str(cid)
            txt = node.get("text") or node.get("content") or node.get("paragraph")
            if isinstance(txt, str) and txt.strip():
                ctx["text"] = txt
            t = _table_from_dict(node, path, ctx)
            if t:
                add(t)
            # Mapping-shaped material, e.g. {"C01-P003": {"columns":..., "rows":
            # ...}}: the paragraph id is the dict KEY, not a field, so pass it
            # down as the id for any table found below.
            for k, v in node.items():
                child = ctx
                if isinstance(k, str) and isinstance(v, (dict, list)) \
                        and _looks_like_table_id(k):
                    child = dict(ctx)
                    child["id"] = k
                walk(v, depth + 1, child)
        elif isinstance(node, list):
            # a list of dicts with the same keys can be a table, but a list of
            # table descriptors (source_id/columns/rows) must be recursed into.
            if node and all(isinstance(x, dict) for x in node[:20]):
                keys = set(node[0].keys())
                descriptor_keys = {"rows", "columns", "header", "headers", "data",
                                   "cells", "body", "source_id", "caption", "table_id",
                                   "paragraph_id", "values", "records", "html",
                                   "markdown", "table"}
                if keys & descriptor_keys:
                    for v in node:
                        walk(v, depth + 1, ctx)
                    return
                # paragraph-like records: id + a long text/HTML body, or no
                # numeric fields at all. A real data table with an "id" column
                # and short string cells is still treated as a table.
                para_keys = {"id", "paragraph_id", "element_id"}
                body_keys = {"text", "content", "html", "markdown", "paragraph"}
                if (keys & para_keys) and (keys & body_keys):
                    has_num = any(isinstance(v, (int, float)) and not isinstance(v, bool)
                                  for x in node[:5] for v in x.values())
                    long_text = any(isinstance(x.get(k), str) and len(x.get(k) or "") > 40
                                    for x in node[:5] for k in body_keys)
                    if long_text or not has_num:
                        for v in node:
                            walk(v, depth + 1, ctx)
                        return
                if len(keys) >= 2 and all(set(x.keys()) == keys for x in node[:20]):
                    add({"path": path, "source_id": ctx.get("id", ""),
                         "paragraph_id": ctx.get("id", ""),
                         "paragraph_text": str(ctx.get("text", ""))[:2000],
                         "caption": "", "columns": list(node[0].keys()), "rows": node,
                         "units": extract_units(list(node[0].keys())),
                         "format": "json-list", "notes": []})
                    return
            for v in node:
                walk(v, depth + 1, ctx)
        elif isinstance(node, str):
            md = parse_markdown_table(node) or parse_html_table(node)
            if md:
                add({"path": path, "source_id": ctx.get("id", ""),
                     "paragraph_id": ctx.get("id", ""),
                     "paragraph_text": str(ctx.get("text") or node)[:2000],
                     "caption": "", "columns": md["columns"], "rows": md["rows"],
                     "units": extract_units(md["columns"]),
                     "format": "markdown" if "|" in node[:200] else "html", "notes": []})

    walk(obj)
    return out


def group_summary(table: Dict[str, Any], max_groups: int = 12,
                  max_numeric: int = 6) -> List[Dict[str, Any]]:
    """Per-group descriptive statistics from literal table cells.

    Purely arithmetic on reported values: no imputation, no significance
    claims. Groups are the categorical column with the fewest distinct values
    (2..max_groups); numeric columns are summarised with n/mean/sd/min/max.
    """
    cols = [str(c) for c in table.get("columns", []) or []]
    rows = [r for r in (table.get("rows", []) or []) if isinstance(r, dict)]
    if len(rows) < 2:
        return []
    num = numeric_columns(table)
    if not num:
        return []
    group_hint = ("group", "condition", "sample", "treat", "category",
                  "material", "temperature", "temp", "time", "dose",
                  "concentration", "level", "specimen", "batch", "type", "class")
    not_group = ("status", "id", "index", "idx", "no", "note", "comment",
                 "remark", "unit", "symbol", "label")
    cand = []
    for idx, c in enumerate(cols):
        if c in num:
            continue
        seen = []
        for r in rows:
            v = r.get(c)
            if v is None or str(v).strip() == "":
                continue
            sv = str(v).strip()
            if sv not in seen:
                seen.append(sv)
        if 2 <= len(seen) <= max_groups:
            lc = c.lower()
            is_hint = any(h in lc for h in group_hint)
            is_bad = any(h in lc for h in not_group)
            # rank: semantic group column first, then fewest distinct, then
            # original order. Never pick an obvious status/id column unless it
            # is the only candidate.
            rank = (0 if is_hint else 1, 1 if is_bad else 0, len(seen), idx)
            cand.append((rank, c, seen))
    if not cand:
        return []
    cand.sort(key=lambda x: x[0])
    _, gcol, groups = cand[0]
    out = []
    for g in groups:
        sub = [r for r in rows if str(r.get(gcol, "")).strip() == g]
        stats = {}
        for c in num[:max_numeric]:
            vals = [float(r[c]) for r in sub
                    if isinstance(r.get(c), (int, float)) and not isinstance(r.get(c), bool)]
            if not vals:
                continue
            mean = sum(vals) / len(vals)
            st = {"n": len(vals), "mean": round(mean, 6),
                  "min": min(vals), "max": max(vals)}
            if len(vals) > 1:
                sd = (sum((v - mean) ** 2 for v in vals) / (len(vals) - 1)) ** 0.5
                st["sd"] = round(sd, 6)
            stats[c] = st
        out.append({"group_column": gcol, "group": g,
                    "n_rows": len(sub), "stats": stats})
    return out


_FIG_CAPTION_KEYS = ("caption", "figure_caption", "fig_caption")
_FILE_KEYS = ("file", "path", "image", "src", "url", "filename")


def find_unprovided_figures(obj: Any, max_items: int = 40) -> List[Dict[str, Any]]:
    """Caption-only figures: named in the paper but with no pixels supplied.

    These are explicitly listed as gaps (organizer v2 scope), never
    fabricated. Objects that look like tables are excluded.
    """
    out: List[Dict[str, Any]] = []
    seen = set()

    def walk(node: Any, depth: int = 0):
        if depth > 8 or len(out) >= max_items:
            return
        if isinstance(node, dict):
            cap = next((node.get(k) for k in _FIG_CAPTION_KEYS
                        if isinstance(node.get(k), str) and len(str(node.get(k))) > 10), None)
            if cap:
                has_file = any(isinstance(node.get(k), str)
                               and re.search(r"\.(png|jpe?g|tiff?|webp|pdf)$",
                                             str(node.get(k)), re.I)
                               for k in _FILE_KEYS)
                has_pixels = any(isinstance(node.get(k), str)
                                 for k in ("image_base64", "pixels", "base64"))
                is_table = bool(node.get("columns") or node.get("rows")
                                or node.get("header") or node.get("data"))
                if not has_file and not has_pixels and not is_table:
                    fid = node.get("figure_id") or node.get("id") or node.get("label") or ""
                    key = str(fid or cap)[:80]
                    if key not in seen:
                        seen.add(key)
                        out.append({"figure_id": str(fid), "caption": str(cap)[:300],
                                    "reason": "caption only; no pixels supplied in scope"})
            for v in node.values():
                walk(v, depth + 1)
        elif isinstance(node, list):
            for v in node:
                walk(v, depth + 1)

    walk(obj)
    return out[:max_items]
