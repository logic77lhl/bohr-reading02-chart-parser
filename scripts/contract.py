# -*- coding: utf-8 -*-
"""contract.py — 读取 /input/case.json，发现真实材料，并把 output_contract
逐字段映射成 result.json 的顶层字段。

设计原则：
- 契约字段名一字不差地保留；不认识的字段也给"带证据的值"，绝不写 null。
- 材料路径按实际文件解析；相对路径相对 /input 解析。
- 如果契约没给，使用默认字段（见 default_contract）。
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".gif"}
PDF_EXTS = {".pdf"}
TABLE_EXTS = {".csv", ".tsv", ".xlsx", ".xls", ".xlsm", ".json"}
TEXT_EXTS = {".txt", ".md", ".json", ".yaml", ".yml"}


def load_case(path: str) -> Dict[str, Any]:
    # utf-8-sig tolerates a byte-order mark from Windows editors / shell
    # redirects, which would otherwise abort the whole run.
    with open(path, "r", encoding="utf-8-sig") as f:
        obj = json.load(f)
    if not isinstance(obj, dict):
        return {"case_id": os.path.splitext(os.path.basename(path))[0], "raw": obj}
    return obj


def _walk_strings(obj: Any) -> Iterable[str]:
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _walk_strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _walk_strings(v)


def discover_materials(case: Dict[str, Any], input_dir: str = "/input") -> Dict[str, List[str]]:
    """Find image/table/pdf/text files mentioned in case.json or present in input_dir.

    Returns absolute paths, deduplicated, preserving discovery order.
    """
    found: Dict[str, List[str]] = {"images": [], "tables": [], "pdfs": [], "texts": [], "other": []}
    seen = set()

    def add(p: str, explicit: bool = False) -> None:
        if not p:
            return
        p = p.strip().strip('"').strip("'")
        if not p:
            return
        if not os.path.isabs(p):
            p = os.path.join(input_dir, p)
        p = os.path.normpath(p)
        if p in seen:
            return
        seen.add(p)
        ext = os.path.splitext(p)[1].lower()
        base = os.path.basename(p).lower()
        if not explicit and _is_derived_asset(p):
            return
        if ext in IMAGE_EXTS:
            found["images"].append(p)
        elif ext in PDF_EXTS:
            found["pdfs"].append(p)
        elif ext in TABLE_EXTS:
            # JSON is often a config/case file, not a table. Only treat it as a
            # table when explicitly named like one or when it is the only data file.
            if ext == ".json" and (base in ("case.json", "task.json", "config.json", "result.json")
                                   or base.startswith("calib")):
                return
            found["tables"].append(p)
        elif ext in TEXT_EXTS:
            found["texts"].append(p)
        else:
            found["other"].append(p)

    # 1) explicit keys
    keys = ("material", "materials", "image", "images", "figure", "figures",
            "file", "files", "input", "inputs", "table", "tables", "data",
            "data_files", "attachments", "assets", "source_files")
    for k in keys:
        if k in case:
            for s in _walk_strings(case[k]):
                if _looks_like_path(s):
                    add(s, explicit=True)
    # 2) any string that looks like a path
    for s in _walk_strings(case):
        if _looks_like_path(s):
            add(s, explicit=True)
    # 3) scan input_dir (non-recursive first, then one level)
    if os.path.isdir(input_dir):
        for root, dirs, files in os.walk(input_dir):
            # skip hidden/system dirs
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("__pycache__", "node_modules")]
            depth = root[len(input_dir):].count(os.sep)
            if depth > 2:
                continue
            for fn in files:
                add(os.path.join(root, fn))
    # keep only existing files, but keep missing explicit paths for reporting
    for k in found:
        found[k] = _dedupe(found[k])
    return found


def _dedupe(vals: Sequence[str]) -> List[str]:
    out, seen = [], set()
    for v in vals:
        if v not in seen:
            seen.add(v)
            out.append(v)
    return out


def _is_derived_asset(p: str) -> bool:
    """Skip files produced by the pipeline itself (axis crops, overlays, pages)."""
    base = os.path.basename(p).lower()
    low = p.replace("\\", "/").lower()
    derived_names = {"x_labels.png", "y_labels.png", "y2_labels.png", "legend.png",
                     "scale_label.png", "report.md", "result.json"}
    if base in derived_names:
        return True
    if base.startswith("page-") and base.endswith(".png"):
        return True
    for part in ("/panel_", "/axis_crops/", "/figures/", "/data/", "/work/", "/output/"):
        if part in low:
            return True
    return False


def _looks_like_path(s: str) -> bool:
    if not isinstance(s, str) or len(s) > 500:
        return False
    if "\n" in s or "\r" in s:
        return False
    ext = os.path.splitext(s)[1].lower()
    return ext in IMAGE_EXTS | PDF_EXTS | TABLE_EXTS | TEXT_EXTS


def contract_fields(case: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Normalize output_contract into [{name, type, description}]."""
    raw = None
    for k in ("output_contract", "outputContract", "contract", "outputs", "required_fields"):
        if k in case:
            raw = case[k]
            break
    if raw is None:
        return [{"name": n, "type": "auto", "description": ""} for n in DEFAULT_FIELDS]
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            # comma/newline separated
            raw = [x.strip() for x in re.split(r"[,\n;]+", raw) if x.strip()]
    out: List[Dict[str, Any]] = []
    if isinstance(raw, dict):
        # could be {"fields":[...]} or {"field": {"type":...}}
        if "fields" in raw and isinstance(raw["fields"], (list, dict)):
            return contract_fields({"output_contract": raw["fields"]})
        for k, v in raw.items():
            if isinstance(v, dict):
                out.append({"name": str(k), "type": str(v.get("type", "auto")),
                            "description": str(v.get("description", v.get("desc", "")))})
            else:
                out.append({"name": str(k), "type": str(v) if isinstance(v, str) else "auto",
                            "description": ""})
        return out
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str):
                out.append({"name": item, "type": "auto", "description": ""})
            elif isinstance(item, dict):
                name = item.get("name") or item.get("field") or item.get("key") or item.get("id")
                if name:
                    out.append({"name": str(name), "type": str(item.get("type", "auto")),
                                "description": str(item.get("description", item.get("desc", "")))})
        return out
    return [{"name": n, "type": "auto", "description": ""} for n in DEFAULT_FIELDS]


DEFAULT_FIELDS = [
    "chart_reading", "axes", "series", "data_points", "peaks", "statistics",
    "scale_bar", "tables", "trend", "direct_readable", "inference",
    "cannot_determine", "evidence", "uncertainty", "status", "artifacts",
]


def fill_contract(case: Dict[str, Any], analysis: Dict[str, Any]) -> Dict[str, Any]:
    fields = contract_fields(case)
    result: Dict[str, Any] = {}
    for f in fields:
        name = f["name"]
        result[name] = map_field(name, analysis, f.get("description", ""))
    return result


def _norm(name: str) -> str:
    return re.sub(r"[\s_\-/()（）:：.]+", "", str(name).lower())


def _norm_col(name: str) -> str:
    """Normalize a table column: drop units in brackets and punctuation."""
    s = re.sub(r"[\(\[\{][^\)\]\}]*[\)\]\}]", "", str(name))
    return _norm(s)


# Contract fields whose meaning is fixed by the runtime contract. A table
# column must never hijack these (e.g. a "Status" column would otherwise
# replace the required answered|partial|... enum).
_RESERVED_FIELDS = {
    "caseid", "id", "status", "runstatus", "state", "result", "results",
    "claims", "claim", "uncertainties", "uncertainty", "evidence", "sources",
    "changes", "artifacts", "summary", "images", "scope", "tables", "task",
    "taskinstruction", "question", "prompt", "confidence", "chartreading",
}


def _table_column_match(name: str, description: str, analysis: Dict[str, Any]) -> Optional[Any]:
    """If the contract field names a table column, return that column with units/evidence."""
    tables = (analysis.get("chart_reading", {}) or {}).get("tables", []) or []
    if not tables:
        return None
    n = _norm_col(name)
    d = _norm_col(description)
    if n in _RESERVED_FIELDS:
        return None
    # Only very short descriptions are treated as column hints; long prose
    # descriptions would match almost any column by accident.
    if len(d) > 40:
        d = ""
    hits = []
    for t in tables:
        if not isinstance(t, dict):
            continue
        for col in t.get("columns", []) or []:
            nc = _norm_col(col)
            if not nc:
                continue
            if nc == n or (len(n) >= 4 and (n in nc or nc in n)):
                hits.append((t, col))
            elif d and len(nc) >= 4 and (nc in d or d in nc):
                hits.append((t, col))
    if not hits:
        return None
    out = []
    for t, col in hits[:5]:
        rows = t.get("rows", []) or []
        vals = [r.get(col) for r in rows if isinstance(r, dict)]
        out.append({
            "column": col,
            "unit": (t.get("units", {}) or {}).get(col, "unknown"),
            "values": vals,
            "n": len(vals),
            "table": t.get("path"),
            "evidence": f"table={t.get('path')} column={col}",
            "confidence": 0.9,
        })
    return out[0] if len(out) == 1 else out


def _contract_status(analysis: Dict[str, Any]) -> str:
    """Map the internal status to the case contract's status enum."""
    s = str(analysis.get("status", "partial")).lower()
    if s in ("ok", "success", "answered"):
        return "answered"
    if s in ("blocked", "unanswerable", "insufficient_evidence", "insufficient"):
        return "insufficient_evidence"
    if s in ("failed", "input_error", "error"):
        return "input_error"
    return "partial"


def _source_id_from_text(text: str, analysis: Dict[str, Any]) -> str:
    s = str(text or "")
    m = re.search(r"\b([A-Za-z]{1,4}\d{1,6}[-_]P\d{1,6})\b", s)
    if m:
        return m.group(1)
    m = re.search(r"([A-Za-z0-9_\-\.]+\.(?:png|jpg|jpeg|tif|tiff|csv|tsv|xlsx|json))", s)
    if m:
        return m.group(1)
    return str(analysis.get("case_id", "case"))


def _claims(analysis: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every key conclusion with kind/evidence/source_id/location."""
    cr = analysis.get("chart_reading", {}) or {}
    out: List[Dict[str, Any]] = []
    for d in cr.get("direct_readable", []) or []:
        ev = d.get("evidence", "")
        out.append({
            "kind": "direct_readable",
            "text": d.get("text", ""),
            "evidence": ev,
            "source_id": d.get("source_id") or _source_id_from_text(ev, analysis),
            "paragraph_id": d.get("paragraph_id") or "",
            "location": ev,
            "quote": d.get("quote") or str(d.get("text", ""))[:200],
            "confidence": d.get("confidence", 0.8),
        })
    for d in cr.get("inference", []) or []:
        ev = d.get("basis", "")
        out.append({
            "kind": "inference",
            "text": d.get("text", ""),
            "evidence": ev,
            "source_id": d.get("source_id") or _source_id_from_text(ev, analysis),
            "location": ev,
            "quote": str(d.get("basis", ""))[:200],
            "confidence": d.get("confidence", 0.6),
        })
    for d in cr.get("cannot_determine", []) or []:
        ev = d.get("why", "")
        out.append({
            "kind": "cannot_determine",
            "text": d.get("item", ""),
            "evidence": ev,
            "source_id": d.get("source_id") or _source_id_from_text(ev, analysis),
            "location": d.get("need", ""),
            "quote": str(d.get("why", ""))[:200],
            "confidence": 0.0,
        })
    _stat_claims = 0
    for t in cr.get("tables", []) or []:
        sid = t.get("source_id") or t.get("path", "")
        pid = t.get("paragraph_id") or sid
        ptext = str(t.get("paragraph_text") or "").strip()
        quote = ptext[:200] if ptext else str(t.get("caption", ""))[:200]
        out.append({
            "kind": "table",
            "text": f"{sid}: {t.get('n_rows', 0)} rows, columns {', '.join(t.get('columns', [])[:8])}",
            "evidence": f"table={t.get('path')} paragraph={pid}",
            "source_id": sid or _source_id_from_text(t.get("path", ""), analysis),
            "paragraph_id": pid,
            "location": f"paragraph {pid} / table {sid}, header+rows",
            "quote": quote,
            "confidence": 0.95,
        })
        # Descriptive per-group statistics computed only from reported cells.
        for g in (t.get("group_stats") or [])[:4]:
            for col, st in list((g.get("stats") or {}).items())[:2]:
                if _stat_claims >= 8:
                    break
                if int(st.get("n", 0)) > 1:
                    stat_txt = (f"mean={st.get('mean')}, sd={st.get('sd')}, "
                                f"range [{st.get('min')}, {st.get('max')}]")
                    stat_quote = f"n={st.get('n')}; mean={st.get('mean')}; sd={st.get('sd')}"
                else:
                    stat_txt = f"reported value={st.get('mean')}"
                    stat_quote = f"n=1; value={st.get('mean')}"
                out.append({
                    "kind": "table_statistic",
                    "text": (f"{sid}: {g.get('group_column')}="
                             f"{g.get('group')} (n={st.get('n')}), "
                             f"{col} {stat_txt}"),
                    "evidence": f"table={t.get('path')} group={g.get('group_column')}={g.get('group')} column={col}",
                    "source_id": sid or _source_id_from_text(t.get("path", ""), analysis),
                    "paragraph_id": pid,
                    "location": f"table {sid}, group {g.get('group_column')}={g.get('group')}, column {col}",
                    "quote": f"{g.get('group_column')}={g.get('group')}; {col}; {stat_quote}",
                    "confidence": 0.9,
                })
                _stat_claims += 1
    for na in (analysis.get("scope", {}) or {}).get("not_applicable", []) or []:
        if isinstance(na, dict):
            out.append({
                "kind": "not_applicable",
                "text": na.get("reason", "no quantitative objects"),
                "evidence": na.get("file", ""),
                "source_id": na.get("source_id") or _source_id_from_text(na.get("file", ""), analysis),
                "location": na.get("location", "image"),
                "quote": str(na.get("reason", ""))[:200],
                "confidence": 0.9,
            })
    if not out:
        out.append({
            "kind": "cannot_determine",
            "text": "no readable quantitative claims",
            "evidence": "pipeline produced no direct_readable/table claims",
            "source_id": str(analysis.get("case_id", "case")),
            "location": "result.json",
            "confidence": 0.0,
        })
    return out


def _build_result(analysis: Dict[str, Any]) -> Dict[str, Any]:
    """Structured main result: keeps chart_reading fields and adds scope/images/tables."""
    cr = dict(analysis.get("chart_reading", {}) or {})
    tbl_analysis = []
    for t in (analysis.get("tables") or [])[:50]:
        if not isinstance(t, dict):
            continue
        tbl_analysis.append({
            "source_id": t.get("source_id") or t.get("paragraph_id") or "",
            "paragraph_id": t.get("paragraph_id") or t.get("source_id") or "",
            "caption": t.get("caption", ""),
            "n_rows": t.get("n_rows", 0),
            "columns": t.get("columns", []),
            "units": t.get("units", {}),
            "column_stats": t.get("column_stats", {}),
            "group_stats": t.get("group_stats", []),
        })
    cr.update({
        "case_id": analysis.get("case_id"),
        "task_instruction": analysis.get("task_instruction") or analysis.get("task"),
        "source": analysis.get("source"),
        "scope": analysis.get("scope"),
        "images": analysis.get("images", []),
        "tables": analysis.get("tables", cr.get("tables", [])),
        "table_analysis": tbl_analysis,
        "summary": analysis.get("summary") or _result_summary(analysis),
    })
    return cr


def _result_summary(analysis: Dict[str, Any]) -> str:
    cr = analysis.get("chart_reading", {}) or {}
    parts = []
    if cr.get("figure_type"):
        parts.append(f"figure_type={cr.get('figure_type')}")
    if cr.get("series"):
        parts.append(f"series={len(cr['series'])}")
    if cr.get("tables"):
        parts.append(f"tables={len(cr['tables'])}")
    if analysis.get("scope"):
        sc = analysis["scope"]
        parts.append(f"images={len(sc.get('covered_images', []))}/{len(sc.get('required_images', []))}")
        parts.append(f"tables={len(sc.get('covered_tables', []))}/{len(sc.get('required_tables', []))}")
    return "; ".join(parts) or "no quantitative result"


def _uncertainties(analysis: Dict[str, Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for u in analysis.get("uncertainty", []) or []:
        if isinstance(u, dict):
            out.append({
                "item": u.get("what", "uncertainty"),
                "kind": "uncertainty",
                "why": u.get("why", ""),
                "need": u.get("how_checked", ""),
            })
    for na in (analysis.get("scope", {}) or {}).get("not_applicable", []) or []:
        if isinstance(na, dict):
            out.append({
                "item": na.get("file", ""),
                "kind": "not_applicable",
                "why": na.get("reason", ""),
                "need": "no quantitative object in the supplied image",
            })
    for tid in (analysis.get("scope", {}) or {}).get("missing_tables", []) or []:
        out.append({"item": tid, "kind": "missing_table",
                    "why": "required literal table not found in material.json",
                    "need": "provide the table or confirm it is not in scope"})
    for img in (analysis.get("scope", {}) or {}).get("missing_images", []) or []:
        out.append({"item": img, "kind": "missing_image",
                    "why": "required image file not found",
                    "need": "provide the image or confirm it is not in scope"})
    if not out:
        out.append({"item": "未报告/未说明项", "kind": "not_reported",
                    "why": "图注或原表未给出误差、样本量或统计定义时，不臆测",
                    "need": "图注/方法段/原表补充"})
    return out


def map_field(name: str, analysis: Dict[str, Any], description: str = "") -> Any:
    n = _norm(name)
    hint = _norm(name + " " + description)
    cr = analysis.get("chart_reading", {}) or {}
    # direct ids
    if n in ("caseid", "id", "figureid", "chartid", "sampleid"):
        return analysis.get("case_id", "not_reported")
    if n in ("status", "runstatus", "state"):
        return _contract_status(analysis)
    if n in ("charttype", "figuretype", "plottype", "graphtype", "type"):
        return cr.get("figure_type", "unknown")
    if n in ("panels", "subplots", "subfigures", "panelinfo"):
        return cr.get("panels", [])
    if n in ("axes", "axis", "coordinateaxes", "axisinfo"):
        return cr.get("axes", {})
    if n in ("xaxis", "x"):
        return cr.get("axes", {}).get("x", {})
    if n in ("yaxis", "y"):
        return cr.get("axes", {}).get("y", {})
    if n in ("y2axis", "secondaryaxis", "rightaxis"):
        return cr.get("axes", {}).get("y2", {})
    if n in ("series", "curves", "lines", "dataseries", "traces"):
        return cr.get("series", [])
    if n in ("datapoints", "points", "data", "values", "numbers", "extracteddata", "rawdata"):
        pts = []
        for s in cr.get("series", []):
            for p in s.get("points", []):
                pts.append({"series": s.get("name"), "x": p.get("x"), "y": p.get("y"),
                            "y_unc": p.get("y_unc"), "x_px": p.get("x_px"),
                            "y_px": p.get("y_px"), "panel": s.get("panel")})
        return pts
    if n in ("peaks", "peaklist", "spectralpeaks", "peakpositions"):
        return cr.get("peaks", [])
    if n in ("statistics", "stats", "summarystats", "groupstats", "comparisons"):
        return cr.get("statistics", [])
    if n in ("scalebar", "scalereference", "magnification"):
        return cr.get("scale_bar", {})
    if n in ("tables", "table", "originaltables", "tabledata", "source_tables"):
        return cr.get("tables", [])
    if n in ("legend", "legendlabels", "seriesnames"):
        return [s.get("name") for s in cr.get("series", [])]
    if n in ("xunit", "unitx", "xaxisunit"):
        return cr.get("axes", {}).get("x", {}).get("unit", "unknown")
    if n in ("yunit", "unity", "yaxisunit"):
        return cr.get("axes", {}).get("y", {}).get("unit", "unknown")
    if n in ("units", "unit"):
        return {"x": cr.get("axes", {}).get("x", {}).get("unit", "unknown"),
                "y": cr.get("axes", {}).get("y", {}).get("unit", "unknown")}
    if n in ("result", "results", "chartreading", "reading", "structuredresult"):
        return _build_result(analysis)
    if n in ("claims", "claim", "keyclaims", "assertions", "findingswithevidence"):
        return _claims(analysis)
    if n in ("answers", "qa", "questions", "questionanswers", "qa_pairs"):
        q = analysis.get("task") or "图中显示什么？"
        direct = [d.get("text") for d in cr.get("direct_readable", [])]
        infer = [d.get("text") for d in cr.get("inference", [])]
        return [{"question": q,
                 "answer": "；".join(direct + infer) if (direct or infer) else "not_reported",
                 "evidence": [d.get("evidence") for d in cr.get("direct_readable", [])][:5],
                 "confidence": analysis.get("confidence", 0.0)}]
    if n in ("chartdescription", "description", "figuredescription", "visualdescription"):
        parts = [f"图型：{cr.get('figure_type', 'unknown')}"]
        for s in cr.get("series", []):
            parts.append(f"{s.get('name')}（{s.get('method')}，n={s.get('n')}）")
        return "；".join(parts)
    if n in ("trend", "trends", "conclusion", "conclusions", "findings", "summary",
             "interpretation", "scientificinterpretation", "mainfinding", "answer"):
        direct = [d.get("text") for d in cr.get("direct_readable", [])]
        infer = [d.get("text") for d in cr.get("inference", [])]
        text = "；".join(direct + infer) if (direct or infer) else "not_reported"
        return text
    if n in ("directreadable", "observations", "directobservations", "readable"):
        return cr.get("direct_readable", [])
    if n in ("inference", "inferences", "interpretation", "reasonableinference"):
        return cr.get("inference", [])
    if n in ("cannotdetermine", "undetermined", "uncertainitems", "limitations",
             "unknowns", "notreported"):
        return cr.get("cannot_determine", [])
    if n in ("evidence", "sources", "provenance", "locations", "sourceevidence"):
        return analysis.get("sources", [])
    if n in ("uncertainty", "uncertainties", "errors", "errorbudget", "uncertaintynotes",
             "limitations", "caveats"):
        return _uncertainties(analysis)
    if n in ("sourcelocations", "locations", "evidencelocations", "provenance"):
        return analysis.get("sources", [])
    if n in ("changes", "changerecord", "changelog", "runlog"):
        return analysis.get("changes", [])
    if n in ("artifacts", "files", "outputfiles", "deliverables"):
        return analysis.get("artifacts", [])
    if n in ("csv", "datacsv", "csvfiles", "exportedcsv"):
        return [a for a in analysis.get("artifacts", []) if str(a).lower().endswith(".csv")]
    if n in ("overlay", "overlays", "qaimage", "checkimage"):
        return [a for a in analysis.get("artifacts", []) if "overlay" in str(a).lower()]
    if n in ("report", "markdown", "reportpath"):
        return analysis.get("report_path", "not_reported")
    if n in ("caption", "figurecaption", "title"):
        return analysis.get("caption", "not_reported")
    if n in ("question", "task", "prompt"):
        return analysis.get("task", "not_reported")
    if n in ("confidence", "overallconfidence"):
        return analysis.get("confidence", None)
    if n in ("methods", "method", "extractionmethod"):
        return sorted({s.get("method", "unknown") for s in cr.get("series", [])}) or ["unknown"]
    if n in ("panelsummary", "panelresults", "perpanel"):
        return cr.get("panels", [])
    if n in ("errorbars", "errorbar", "uncertaintybars"):
        return [s for s in cr.get("statistics", []) if s.get("error_type")]
    if n in ("significance", "significancemarkers", "statisticalsignificance"):
        return [s for s in cr.get("statistics", []) if s.get("significance")]
    if n in ("microscopy", "objects", "particles", "cells"):
        return cr.get("microscopy", [])
    if n in ("notes", "remarks", "comments"):
        return analysis.get("notes", [])
    # Chinese keyword fallbacks
    zh = str(name)
    if any(k in zh for k in ("轴", "坐标")):
        return cr.get("axes", {})
    if any(k in zh for k in ("曲线", "系列", "数据点", "数据")):
        return cr.get("series", [])
    if any(k in zh for k in ("峰", "光谱")):
        return cr.get("peaks", [])
    if any(k in zh for k in ("统计", "显著性", "误差")):
        return cr.get("statistics", [])
    if any(k in zh for k in ("比例尺", "显微")):
        return cr.get("scale_bar", {}) or cr.get("microscopy", [])
    if any(k in zh for k in ("趋势", "结论", "解释", "发现")):
        return map_field("trend", analysis)
    if any(k in zh for k in ("证据", "来源", "定位")):
        return analysis.get("sources", [])
    if any(k in zh for k in ("不确定", "无法判断", "限制")):
        return analysis.get("uncertainty", [])
    if any(k in zh for k in ("状态", "运行")):
        return analysis.get("status", "partial")
    # Unknown field: if it names an original table column, return that column
    # with units and per-row evidence instead of a null placeholder.
    col_match = _table_column_match(name, description, analysis)
    if col_match is not None:
        return col_match
    # unknown: give a structured, evidence-bearing summary instead of null
    return {
        "value": "not_reported",
        "note": f"字段 {name!r} 未在 Skill 的默认映射中；已保留原字段名，未编造数值。",
        "available": {
            "figure_type": cr.get("figure_type", "unknown"),
            "n_series": len(cr.get("series", [])),
            "n_peaks": len(cr.get("peaks", [])),
            "n_tables": len(cr.get("tables", [])),
        },
        "evidence": analysis.get("sources", [])[:3],
        "confidence": 0.0,
    }
