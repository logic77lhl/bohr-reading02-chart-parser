# -*- coding: utf-8 -*-
"""validate.py — 交付前自检：契约字段、CSV 行数、证据、状态与数值合法性。

退出码 0 表示通过；1 表示有阻断问题。输出 JSON 摘要与 next_action。
"""
from __future__ import annotations

import csv
import json
import math
import os
import sys
from typing import Any, Dict, List, Optional

from contract import contract_fields, load_case


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _has_nan(obj: Any, path: str = "$") -> List[str]:
    bad = []
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            bad.append(path)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            bad.extend(_has_nan(v, f"{path}.{k}"))
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            bad.extend(_has_nan(v, f"{path}[{i}]"))
    return bad


def validate(result_path: str, case_path: Optional[str] = None,
             output_dir: Optional[str] = None) -> Dict[str, Any]:
    with open(result_path, "r", encoding="utf-8") as f:
        result = json.load(f)
    case = load_case(case_path) if case_path and os.path.exists(case_path) else {}
    out_dir = output_dir or os.path.dirname(os.path.abspath(result_path))
    issues: List[Dict[str, str]] = []
    warnings: List[Dict[str, str]] = []

    # 1. case_id
    if not result.get("case_id"):
        issues.append({"code": "missing_case_id", "detail": "result.json 缺少 case_id"})
    if case.get("case_id") and result.get("case_id") and str(result["case_id"]) != str(case["case_id"]):
        issues.append({"code": "case_id_mismatch",
                       "detail": f"result={result['case_id']} case={case['case_id']}"})

    # 2. contract fields
    if case:
        fields = contract_fields(case)
        for f in fields:
            name = f["name"]
            if name not in result:
                issues.append({"code": "missing_contract_field", "detail": name})
            elif result[name] is None:
                # null is allowed only if the contract says nullable; default no
                warnings.append({"code": "null_contract_field", "detail": name})

    # 3. contract-specific structures (v2 cases)
    if "status" in result and result.get("status") not in (
            "answered", "partial", "insufficient_evidence", "input_error"):
        issues.append({"code": "bad_contract_status", "detail": str(result.get("status"))})
    if "claims" in result:
        claims = result.get("claims")
        if not isinstance(claims, list) or not claims:
            issues.append({"code": "empty_claims", "detail": "claims must be a non-empty list"})
        else:
            for i, c in enumerate(claims[:50]):
                if not isinstance(c, dict):
                    issues.append({"code": "bad_claim", "detail": f"claims[{i}] is not an object"})
                    continue
                for k in ("kind", "evidence", "source_id", "location"):
                    if not c.get(k):
                        warnings.append({"code": "claim_missing_field",
                                         "detail": f"claims[{i}] missing {k}"})
    if "result" in result and not isinstance(result.get("result"), dict):
        issues.append({"code": "bad_result_field", "detail": "result must be an object"})

    # 4. CSV existence and row count
    series = (result.get("chart_reading", {}) or {}).get("series", [])
    if not series and isinstance(result.get("series"), list):
        series = result["series"]
    for s in series:
        if not isinstance(s, dict):
            continue
        csv_path = s.get("csv")
        if not csv_path:
            continue
        p = csv_path if os.path.isabs(csv_path) else os.path.join(out_dir, csv_path)
        if not os.path.exists(p):
            issues.append({"code": "missing_csv", "detail": csv_path})
            continue
        try:
            with open(p, "r", encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
            n = s.get("n")
            if isinstance(n, int) and n > 0 and len(rows) != n:
                warnings.append({"code": "csv_row_mismatch",
                                 "detail": f"{csv_path}: n={n} rows={len(rows)}"})
        except Exception as e:
            issues.append({"code": "csv_unreadable", "detail": f"{csv_path}: {e}"})

    # 4. evidence
    sources = result.get("sources", [])
    direct = (result.get("chart_reading", {}) or {}).get("direct_readable", [])
    if direct and not sources:
        warnings.append({"code": "no_sources", "detail": "direct_readable 非空但 sources 为空"})

    # 5. status / uncertainty
    status = result.get("status")
    if status not in ("ok", "success", "partial", "blocked", "failed", "unanswerable",
                      "answered", "insufficient_evidence", "input_error"):
        issues.append({"code": "bad_status", "detail": str(status)})
    if status not in ("ok", "success", "answered"):
        unc = result.get("uncertainty", []) or result.get("uncertainties", [])
        if not unc:
            issues.append({"code": "status_without_uncertainty",
                           "detail": f"status={status} 但 uncertainty 为空"})

    # 6. NaN/Inf
    bad = _has_nan(result)
    if bad:
        issues.append({"code": "nan_or_inf", "detail": ", ".join(bad[:10])})

    # 7. units
    axes = (result.get("chart_reading", {}) or {}).get("axes", {})
    for ax in ("x", "y"):
        if isinstance(axes, dict) and ax in axes:
            u = axes[ax].get("unit")
            if not u:
                warnings.append({"code": "missing_unit", "detail": ax})

    # calibration confidence: low confidence means the Agent must read the
    # axis crops and write calib_override.json before trusting numbers.
    low_calib = False
    cr = result.get("chart_reading", {}) or {}
    for ax in ("x", "y", "y2"):
        a = (cr.get("axes") or {}).get(ax) if isinstance(cr.get("axes"), dict) else None
        if isinstance(a, dict) and a.get("source") == "fallback_normalized":
            low_calib = True
    for p in cr.get("panels", []) or []:
        if isinstance(p, dict):
            conf = p.get("calibration_confidence") or {}
            if isinstance(conf, dict) and any(float(v or 0) < 0.5 for v in conf.values()):
                low_calib = True

    # next action
    if any(i["code"] in ("missing_case_id", "case_id_mismatch", "missing_contract_field",
                         "nan_or_inf", "status_without_uncertainty") for i in issues):
        next_action = "fix_contract"
    elif any(i["code"] in ("missing_csv", "csv_unreadable") for i in issues):
        next_action = "fix_csv"
    elif low_calib:
        next_action = "calibrate"
    elif any(w["code"] in ("csv_row_mismatch", "null_contract_field", "missing_unit") for w in warnings):
        next_action = "verify"
    else:
        next_action = "done"

    return {
        "ok": not issues,
        "issues": issues,
        "warnings": warnings,
        "next_action": next_action,
        "n_series": len(series),
        "n_sources": len(sources),
        "n_uncertainty": len(result.get("uncertainty", [])),
    }


def main(argv: List[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("result")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    report = validate(a.result, a.case if os.path.exists(a.case) else None, a.out)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
