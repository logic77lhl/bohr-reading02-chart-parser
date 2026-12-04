# 输出契约与字段定义

## 1. result.json 顶层

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `case_id` | string | 是 | 原样来自 `/input/case.json` |
| `status` | enum | 是 | `ok` / `success` / `partial` / `blocked` / `failed` / `unanswerable` |
| `chart_reading` | object | 是 | 富结构（见下） |
| `sources` | array | 是 | 文件/面板/像素/表格证据 |
| `uncertainty` | array | 是 | 不确定、缺失、冲突 |
| `changes` | array | 是 | 运行/修改记录 |
| `artifacts` | array | 是 | CSV/PNG/report 路径 |
| `output_contract` 字段 | any | 是 | 每个字段名原样出现 |

`status != ok` 时 `uncertainty` 必须非空。

## 2. chart_reading

```json
{
  "figure_type": "line|scatter|bar|box|spectrum|microscopy|multi_panel|mixed|unknown",
  "panels": [{"id":"a","bbox_px":[...],"chart_type":"line","overlay":"figures/panel-a-overlay.png"}],
  "axes": {
    "x": {"axis_type":"linear|log|category|unknown","unit":"...","r2":0.999,
          "source":"ocr|override|fallback_normalized","ticks_px":[...],"ticks_val":[...]},
    "y": {"...":"..."},
    "y2": {"...":"..."}
  },
  "series": [{"name":"...","panel":"a","axis":"y","method":"color_trace|dark_trace|marker_centroid|bar_top|box_stats",
              "n":120,"x_range":[...],"y_range":[...],"csv":"data/panel-a-control.csv",
              "trend":{"monotonic":"decreasing","linear_slope":-1.2,"linear_r2":0.98}}],
  "peaks": [{"panel":"a","x":532.1,"y":0.83,"prominence":0.41,"fwhm":12.3,"x_unit":"cm^-1"}],
  "statistics": [{"panel":"b","group":"control","n":6,"mean":3.2,"error":0.4,
                  "error_type":"SD|SEM|CI95|IQR|range|unknown","significance":"**"}],
  "scale_bar": {"panel":"c","label":"2 μm","px_length":84.0,"um_per_px":0.0238},
  "tables": [{"path":"table1.csv","n_rows":12,"columns":[...],"units":{...},"rows":[...]}],
  "microscopy": [{"id":1,"area_px":120,"diameter_px":11.0,"diameter_um":2.1}],
  "direct_readable": [{"text":"...","evidence":"panel a, x_px=230, y_px=318","confidence":0.95}],
  "inference": [{"text":"...","basis":"...","confidence":0.8}],
  "cannot_determine": [{"item":"...","why":"...","need":"..."}]
}
```

## 3. 契约映射

`contract.py` 把常见字段名映射到 `chart_reading`：

| 契约字段（示例） | 映射 |
|---|---|
| `axes`, `x_axis`, `y_axis` | `chart_reading.axes` |
| `series`, `curves`, `lines` | `chart_reading.series` |
| `data_points`, `data`, `values` | 所有 series 的点扁平化 |
| `peaks`, `spectrum_peaks` | `chart_reading.peaks` |
| `statistics`, `stats` | `chart_reading.statistics` |
| `scale_bar`, `microscopy` | `chart_reading.scale_bar` / `microscopy` |
| `tables`, `table_data` | `chart_reading.tables` |
| `trend`, `conclusion`, `summary` | direct_readable + inference 的文本 |
| `direct_readable`, `observations` | `chart_reading.direct_readable` |
| `inference`, `interpretation` | `chart_reading.inference` |
| `cannot_determine`, `limitations` | `chart_reading.cannot_determine` |
| `evidence`, `sources` | `sources` |
| `uncertainty` | `uncertainty` |
| `status` | `status` |
| `csv`, `data_csv` | artifacts 中的 CSV |
| 未知字段 | 结构化摘要（`value=not_reported` + 可用字段 + 证据），绝不 `null` |

## 4. 证据格式

- `sources[]`：`file`、`panel`、`bbox_px`、`plot_box_px`、`what`、`sha256`、`axes_json`。
- `direct_readable[].evidence`：面板 + 像素 + CSV/axes 路径；必须能在 `sources` 找到对应文件。
- `uncertainty[]`：`what` / `why` / `how_checked`；不要只写“可能不准”。
- `changes[]`：`at` / `what` / `status`；先落骨架，再增量更新。

## 5. 状态语义

| 状态 | 含义 |
|---|---|
| `ok` / `success` | 所有契约字段有值，关键数值有证据，标定置信度 ≥ 0.5 |
| `partial` | 部分面板/系列/字段完成，或标定低置信，限制已写明 |
| `blocked` | 材料缺失/加密/无法打开，无法开始 |
| `failed` | 运行失败，没有可用结果 |
| `unanswerable` | 材料存在但问题超出图表证据范围（如凭图确定物质组成） |
