# 最小调用示例（示例，不是正式案例结果）

> 下面的输入是合成的 demo，输出是**示意**，用于说明接口与字段；不是平台固定案例的答案。

## 1. 输入

`/input/case.json`：

```json
{
  "case_id": "demo-line-001",
  "task": "提取图中两条曲线的数据，并说明趋势。",
  "image": "demo.png",
  "output_contract": ["axes", "series", "trend", "evidence", "uncertainty"]
}
```

`/input/demo.png`：800×600，白底；x 轴 0–40 s，y 轴 0–100 A；
两条曲线：`control`（蓝，y=100·exp(-x/8)）与 `treated`（红，y=100·exp(-x/4)）；
图例在右上角。

## 2. 调用

```bash
export SKILL_DIR=/skills/weekly-skill
PY=$(command -v python3 || command -v python)
$PY "$SKILL_DIR"/scripts/pipeline.py \
  --case /input/case.json --work /app/work --out /app/output
```

## 3. 示意输出（节选）

`/app/output/result.json`：

```json
{
  "case_id": "demo-line-001",
  "status": "ok",
  "axes": {
    "x": {"axis_type": "linear", "unit": "s", "range": [0, 40], "r2": 0.9999},
    "y": {"axis_type": "linear", "unit": "A", "range": [0, 100], "r2": 0.9999}
  },
  "series": [
    {"name": "control", "panel": "a", "method": "color_trace", "n": 672,
     "csv": "data/panel-a-control.csv",
     "trend": {"monotonic": "decreasing", "linear_r2": 0.91}},
    {"name": "treated", "panel": "a", "method": "color_trace", "n": 672,
     "csv": "data/panel-a-treated.csv"}
  ],
  "trend": "control 随 x 单调下降；treated 下降更快。",
  "evidence": ["figures/panel-a-overlay.png", "data/panel-a-control.csv",
               "work/demo/panel_a/axes.json"],
  "uncertainty": [
    {"what": "尾部 y<1 的数值", "why": "线宽量化，绝对误差约 ±0.16 A",
     "how_checked": "overlay.png + 半像素口径"}
  ]
}
```

`/app/output/data/panel-a-control.csv`（前 3 行）：

```csv
x,y,y_unc,x_px,y_px,segment_len,n_segments
0.0,100.0,0.16,90,60,3,1
0.0595,99.26,0.16,91,60,3,1
0.119,98.53,0.16,92,60,3,1
```

`/app/output/figures/panel-a-overlay.png`：把提取点画回原图，用于目测贴合度。

## 4. 说明

- 示例中的数值是合成真值附近的示意，不是平台得分。
- 实际案例的 `output_contract` 字段可能不同；`scripts/contract.py` 会逐字段映射，
  未识别字段也会给带证据的结构化摘要，不会写 `null`。
- 若刻度 OCR 不可用，`axes.json` 的 `confidence` 会低于 0.5，`next_action=calibrate`；
  此时按 `SKILL.md` 第 4 节写 `calib_override.json` 后重跑。
