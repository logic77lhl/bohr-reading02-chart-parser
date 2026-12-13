#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Research Reading 02: parse tables (all forms) + figures -> result.json

Usage:
    python scripts/parse_case.py <case_dir> [out_dir]
Default case_dir=/input, out_dir=/app/output.
"""
import json
import re
import sys
from pathlib import Path


def load_json(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def _norm_table(t, source_id):
    return {
        "source_id": source_id,
        "caption": t.get("caption", ""),
        "columns": list(t.get("columns", [])),
        "rows": [list(r) for r in t.get("rows", [])],
    }


def _parse_md_table(md):
    lines = [l.strip() for l in md.strip().splitlines() if l.strip()]
    rows = []
    for l in lines:
        if not l.startswith("|"):
            continue
        cells = [c.strip() for c in l.strip().strip("|").split("|")]
        rows.append(cells)
    if len(rows) < 2:
        return None
    sep = re.compile(r"^:?-{2,}:?$")
    body = [r for r in rows if not all(sep.match(c) or c in ("", "-") for c in r)]
    if len(body) < 2:
        return None
    return {"columns": body[0], "rows": body[1:]}


def _coerce(v):
    if isinstance(v, str):
        s = v.strip()
        try:
            if re.fullmatch(r"-?\d+", s):
                return int(s)
        except Exception:
            pass
        try:
            return float(s)
        except Exception:
            return v
    return v


def extract_tables(material):
    """Extract tables from every representation found in material.json."""
    out = []
    for t in material.get("tables", []) or []:
        if isinstance(t, dict):
            out.append(_norm_table(t, t.get("source_id")))
    for p in material.get("paragraphs", []) or []:
        pid = p.get("paragraph_id")
        for t in p.get("tables", []) or []:
            if isinstance(t, dict):
                out.append(_norm_table(t, pid))
        if isinstance(p.get("table"), dict):
            out.append(_norm_table(p["table"], pid))
        if isinstance(p.get("content"), str) and "|" in p["content"]:
            md = _parse_md_table(p["content"])
            if md:
                out.append(_norm_table(md, pid))
    # normalize numeric cells
    for t in out:
        t["rows"] = [[_coerce(c) for c in r] for r in t["rows"]]
    return out


def extract_figure_refs(material):
    refs = []
    for p in material.get("paragraphs", []) or []:
        if p.get("figure_id"):
            refs.append({"figure_id": p["figure_id"], "caption": p.get("caption", "")})
    return refs


def parse_case(case_dir):
    case_dir = Path(case_dir)
    case = load_json(case_dir / "case.json")
    mat_name = case.get("material") or "material.json"
    mat = load_json(case_dir / mat_name) if (case_dir / mat_name).exists() else {}
    tables = extract_tables(mat)
    fig_refs = extract_figure_refs(mat)
    scope = case.get("organizer_supplied_scope", {}) or {}
    req_tables = scope.get("required_literal_source_table_ids", []) or []
    req_images = [x.get("file") for x in (scope.get("required_actual_image_files", []) or []) if isinstance(x, dict)]

    claims = []
    uncertainties = []
    figures = []
    for tid in req_tables:
        t = next((x for x in tables if x["source_id"] == tid), None)
        if t:
            claims.append({"kind": "table", "source_id": tid,
                           "evidence": t.get("caption", ""),
                           "location": f"material:<{tid}>",
                           "columns": t["columns"], "n_rows": len(t["rows"])})
        else:
            uncertainties.append({"item": tid, "reason": "required table id not found in material.json",
                                  "status": "missing"})
    for img in req_images:
        ap = case_dir / img
        if ap.exists():
            figures.append({"file": img, "exists": True})
            claims.append({"kind": "figure", "source_id": img, "evidence": "image file provided",
                           "location": img})
        else:
            uncertainties.append({"item": img, "reason": "required image file not found",
                                  "status": "missing"})
    for fr in fig_refs:
        uncertainties.append({"item": fr["figure_id"],
                              "reason": "caption present in text but no image in organizer scope",
                              "status": "unprovided", "caption": fr.get("caption", "")})

    status = "answered" if not uncertainties else "partial"
    result = {"case_id": case.get("case_id"), "tables": tables, "figures": figures}
    return {"case_id": case.get("case_id"), "status": status, "result": result,
            "claims": claims, "uncertainties": uncertainties}


def main():
    case_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/input")
    out_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("/app/output")
    res = parse_case(case_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": True, "case_id": res["case_id"],
                      "n_tables": len(res["result"]["tables"]),
                      "n_claims": len(res["claims"]),
                      "n_uncertainties": len(res["uncertainties"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
