# curve-image-digitizer

从二维折线图/竖棒图图片恢复数据，并重绘成可编辑的 SVG。面向「科研绘图｜S05｜
曲线图片的数据恢复与可编辑重绘」。

## 快速开始

```bash
pip install -r requirements.txt
python digitize.py figure.png meta.json out/
python scripts/validate.py out/
```

`meta.json` 至少给出轴范围与系列颜色：

```json
{
  "x": {"min": 0, "max": 10, "label": "Time", "unit": "s"},
  "y": {"min": 0, "max": 100, "label": "Signal", "unit": "mV"},
  "series": [
    {"name": "A", "color": "#1f77b4", "type": "line"},
    {"name": "B", "color": "#d62728", "type": "line"}
  ]
}
```

## 输出

- `data.csv`：表头固定 `series,x,y`
- `figure.svg`：文字用 `<text>`，曲线用 `<polyline>`，竖棒用 `<rect>`，不含位图
- `result.json`：平台统一契约 `{case_id, status, result, claims, uncertainties}`
- `diagnostics.json`：像素框、轴范围、每系列方法/置信度（复核用）

## 测试

```bash
python scripts/selftest.py        # 合成图 + 已知真值，打印 RMSE
python scripts/validate.py out/   # 输出契约检查
```

## 目录

```
SKILL.md                 入口（AI 读取）
SUBMISSION.md            好任务 / 好作品 / 好效果
SELF_REPORT.md           本地实测与限制（不是平台分）
RUNBOOK.md               给执行 AI 的最短路径
examples/demo/           一次实际运行的产物（CSV/SVG/JSON）
digitize.py              根目录入口（转发到 scripts/digitize.py）
scripts/curve_core.py    引擎
scripts/digitize.py      固定 CLI
scripts/validate.py      契约检查
scripts/selftest.py      合成图回归
references/              meta 映射、SVG 规则、失败模式
```

## 限制

v1.0 只支持白底、单绘图区的二维折线图/竖棒图；暗色背景、3D、极坐标、双 y 轴、
堆叠柱、多子图不在范围内。恢复结果是像素估读，不是原始测量记录。
