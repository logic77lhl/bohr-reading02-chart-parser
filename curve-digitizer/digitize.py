#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""根目录入口：允许 `python digitize.py <图片> <meta.json> <输出目录>`。

真正的实现在 scripts/digitize.py；这里只做转发，保证两种调用方式都可用。
"""
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(HERE, "scripts", "digitize.py")


def _load():
    spec = importlib.util.spec_from_file_location("curve_digitize_main", TARGET)
    if spec is None or spec.loader is None:
        raise SystemExit(f"cannot load {TARGET}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


if __name__ == "__main__":
    sys.exit(_load().main())
