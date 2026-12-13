#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Validate result.json against the Research Reading 02 output contract."""
import json
import sys
from pathlib import Path

VALID_STATUS = {"answered", "partial", "insufficient_evidence", "input_error"}
CLAIM_KEYS = ("kind", "evidence", "source_id", "location")


def main():
    base = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/app/output")
    p = base / "result.json"
    errs = []
    if not p.exists():
        print(json.dumps({"ok": False, "errors": ["result.json not found"]}))
        sys.exit(0)
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        print(json.dumps({"ok": False, "errors": [f"bad json: {e}"]}))
        sys.exit(0)
    for k in ("case_id", "status", "result", "claims", "uncertainties"):
        if k not in d:
            errs.append(f"missing field: {k}")
    if d.get("status") not in VALID_STATUS:
        errs.append(f"bad status: {d.get('status')}")
    if not isinstance(d.get("result"), (dict, list)):
        errs.append("result must be dict or list")
    claims = d.get("claims")
    if not isinstance(claims, list) or not claims:
        errs.append("claims must be a non-empty list")
    else:
        for i, c in enumerate(claims):
            if not isinstance(c, dict):
                errs.append(f"claim[{i}] not dict")
                continue
            for k in CLAIM_KEYS:
                if k not in c:
                    errs.append(f"claim[{i}] missing {k}")
    if not isinstance(d.get("uncertainties"), list):
        errs.append("uncertainties must be a list")
    print(json.dumps({"ok": len(errs) == 0, "errors": errs}, ensure_ascii=False))


if __name__ == "__main__":
    main()
