# meta.json 映射表与容错规则

题面只规定 `meta.json` 提供“坐标刻度、轴类型、轴名称、各系列名称/颜色/图表类型”，
**没有规定字段名**。`digitize.py` 会按下面的顺序尝试识别；识别不到时用 CLI 参数覆盖。

## 1. 轴对象放在哪里

以下写法都能识别（`x` 同理换成 `y`）：

```json
{"x": {...}, "y": {...}}
{"x_axis": {...}, "y_axis": {...}}
{"axes": {"x": {...}, "y": {...}}}
{"coordinate": {"x": {...}, "y": {...}}}
{"x_min": 0, "x_max": 10, "x_label": "Time", "x_unit": "s"}
{"横轴": {...}, "纵轴": {...}}
```

## 2. 轴内的字段名

| 语义 | 可识别键 |
|---|---|
| 最小值 | `min` `minimum` `start` `from` `lower` `vmin` `value_min` `lo` `最小值` `下限` `起点` |
| 最大值 | `max` `maximum` `end` `to` `upper` `vmax` `value_max` `hi` `最大值` `上限` `终点` |
| 轴类型 | `scale` `type` `axis_type` `kind` `mode` `轴类型` `刻度类型` `比例` |
| 轴名称 | `label` `name` `title` `axis_label` `caption` `轴名称` `名称` `标签` |
| 单位 | `unit` `units` `u` `单位` |
| 刻度值 | `ticks` `tick_values` `values` `ticklabels` `labels` `刻度` `刻度值` |
| 刻度像素位置 | `tick_px` `pixels` `positions` `px` `位置` |

`range` / `span` / `limits` / `bounds` 写成 `[min, max]` 也能识别。

## 3. 刻度与像素的四种组合

**(a) 只有数值范围（最常见）**

```json
{"x": {"min": 0, "max": 10, "label": "Time", "unit": "s"},
 "y": {"min": 0, "max": 100, "scale": "linear"}}
```

映射：绘图区左/下边界 → min，右/上边界 → max。

**(b) 刻度值 + 像素位置（最精确）**

```json
{"x": {"ticks": [0, 2, 4, 6, 8, 10], "px": [120, 248, 376, 504, 632, 760]},
 "y": {"ticks": [0, 20, 40, 60, 80, 100], "px": [560, 460, 360, 260, 160, 60]}}
```

用最小二乘拟合像素→数值；对数轴先取 log10 再拟合。

**(c) 只有刻度值**

把刻度值的最小/最大当作轴范围，铺满绘图区。

**(d) 什么都不给**

输出 0..1 的归一化值，并在 `result.json.uncertainties` 里标
`axis_calibration / high`。这是“相对形状”，不是物理量。

## 4. 轴类型

| 写法 | 含义 |
|---|---|
| `linear` / `线性` | 线性 |
| `log` / `log10` / `logarithmic` / `对数` / `对数轴` | 对数 |
| `height_ratio` / `relative` / `proportional` / `normalized` / `高度比例` / `相对` | 纵轴按坐标框高度比例 |

对数轴如果给了 ≤0 的边界，会裁到 `1e-12` 并在 `uncertainties` 里标 `log_axis`。

## 5. 系列

以下位置都能识别：

```json
{"series": [{"name": "A", "color": "#1f77b4", "type": "line"}, ...]}
{"lines": [{"label": "A", "colour": "rgb(31,119,180)"}, ...]}
{"datasets": [{"title": "A", "stroke": [31,119,180]}, ...]}
{"legend": [{"name": "A", "color": "blue"}], ...}
{"系列": [{"名称": "A", "颜色": "#1f77b4", "类型": "折线"}]}
```

| 语义 | 可识别键 |
|---|---|
| 名称 | `name` `label` `legend` `title` `id` `key` `名称` `图例` `标签` |
| 颜色 | `color` `colour` `stroke` `line_color` `fill` `rgb` `hex` `颜色` `色彩` |
| 类型 | `type` `kind` `chart_type` `style` `shape` `类型` `图表类型` |

颜色支持 `#1f77b4`、`#abc`、`rgb(31,119,180)`、`[31,119,180]`、
`red/blue/green/...` 等常见颜色名。

类型识别：`bar/column/histogram` → 竖棒；`scatter/points/marker` → 散点；
其它（含缺省）→ 折线。

如果某个系列没有颜色，`digitize.py` **不会猜**：它会跳过该系列并写入
`uncertainties.series_skipped`。此时用 `--color 名称=#hex` 补上。

## 6. 识别不到时怎么办

1. 先跑 `--diagnose`，看 `plot_box` 与轴范围；
2. 用 CLI 覆盖：`--x-min`、`--x-max`、`--y-min`、`--y-max`、`--x-scale`、`--y-scale`；
3. 颜色不对：`--color A=#1f77b4`（可重复）；
4. 绘图区不对：`--plot-box x0,y0,x1,y1`；
5. 仍读不出：保留 `uncertainties`，不要编造数据。

## 7. 一个最小可运行示例

```json
{
  "case_id": "demo",
  "x": {"min": 0, "max": 10, "label": "Time", "unit": "s"},
  "y": {"min": 0, "max": 100, "label": "Signal", "unit": "mV"},
  "series": [
    {"name": "A", "color": "#1f77b4", "type": "line"},
    {"name": "B", "color": "#d62728", "type": "line"}
  ]
}
```

```bash
python scripts/digitize.py figure.png demo.json out/
python scripts/validate.py out/
```

## 8. 多模态标定（CLI，meta 没给像素位置时用）

如果 meta 只有刻度值、没有像素位置，而你能看到图，可以直接把“值:像素”传进去：

```bash
python scripts/digitize.py figure.png demo.json out/ \
  --xticks "0:120,10:760" \
  --yticks "0:560,100:60"
```

两个点就能确定一条轴；轴范围仍取 meta 的 `min/max`，所以用图内部的刻度也可以。
这对应 WebPlotDigitizer 的标定点思路，对扫描图、轻微旋转、坐标框不完整的图更稳。

## 9. 更多已支持的写法

- 刻度写成映射：`{"ticks": {"0": 120, "10": 760}}`
- 刻度写成对：`{"ticks": [[0, 120], [10, 760]]}`
- 轴范围带单位：`{"min": "0 s", "max": "10 s"}`
- 系列直接给数据：`{"series": [{"name": "A", "data": {"x": [0, 1], "y": [2, 3]}}]}`
- 键名大小写不敏感（`XAxis` / `Color` / `Min`），也支持中文键（`横轴` / `颜色` / `最小值`）
- 颜色支持 `#1f77b4`、`1f77b4`、`[0.12, 0.47, 0.71]`（0–1 浮点）、`C0`、`tab:blue`、`rgb(...)`、颜色名
- 暗色背景会自动反色提取；`--deskew auto` 默认开启，处理 ±5° 轻微旋转
