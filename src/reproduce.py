#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""One-command reproduction entrypoint for the chart parsing Skill.

The evaluator normally installs the Skill and lets the agent call
scripts/pipeline.py. This wrapper is for harnesses that expect a
src/reproduce.py entrypoint: it runs the same pipeline on /input/case.json.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(SKILL_ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from pipeline import main  # noqa: E402


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        args = ["--case", "/input/case.json", "--work", "/app/work", "--out", "/app/output"]
    sys.exit(main(args))
