---
name: curve-image-digitizer
description: |
  从二维折线图/竖棒图图片恢复可辨认的数据，并重绘成可编辑的 SVG。
  输入为 PNG/JPG 图片与配套 meta.json（坐标刻度、轴类型、轴名称、系列名称/颜色/图表类型）；
  输出 data.csv（表头 series,x,y）、figure.svg（文字可编辑、数据对象为真实矢量）和
  result.json（平台统一契约）。支持线性轴、对数轴、按坐标框高度比例的纵轴，支持多系列
  按颜色分离。读不出的点、重叠、遮挡和格式限制都会写进 uncertainties，不编造数值。
---

# 曲线图片的数据恢复与可编辑重绘

把一个只剩图片的曲线图，恢复成**可复核的数据表**和**可继续编辑的矢量图**。
恢复结果是像素估读，不等于找回原始测量记录；所有数值都应视为近似值。

## 输入

| 输入 | 说明 |
|---|---|
| 图片 | PNG 或 JPG，二维折线图或竖棒图 |
| `meta.json` | 坐标刻度、轴类型、轴名称、各系列名称/颜色/图表类型 |

**meta.json 的字段名不固定。** 先打开看，不要假设。支持英文与中文键，
也支持 `ticks + px`、`ticks + min/max`、只有 `min/max`、扁平 `x_min/x_max`
等多种写法；完整映射见 `references/meta-schema.md`。

## 一键运行

```bash
python scripts/digitize.py <图片> <meta.json> <输出目录>
```

没有任何参数时也会自动找 `/input` 下的图片和 `meta.json`：

```bash
python digitize.py
```

最短执行路径、校验命令和排错表见 `RUNBOOK.md`。

先看检测证据（不写文件，只打印）：

```bash
python scripts/digitize.py <图片> <meta.json> <输出目录> --diagnose
```

## 输出

| 文件 | 约定 |
|---|---|
| `data.csv` | 表头固定 `series,x,y`；每个恢复点一行 |
| `figure.svg` | 坐标轴、刻度、文字用 `<text>`；曲线用 `<polyline>`，竖棒用 `<rect>`；**禁止** `<image>` 或 `data:image` |
| `result.json` | `{case_id, status, result, claims, uncertainties}`；`status` 取 `answered / partial / insufficient_evidence / input_error` |
| `diagnostics.json` | 本次的像素框、轴范围、每系列方法与置信度（供复核，不参与评分） |

## 评分硬性检查（交付前逐条核对）

1. **`data.csv` 表头必须逐字是 `series,x,y`**，每个系列至少一行。
2. **`figure.svg` 里所有文字必须是 `<text>`**：标题、轴名、刻度数字、图例。
   曲线用 `<polyline>`，竖棒用 `<rect>`；**禁止** `<image>` 或 `data:image`。
3. **刻度必须复用 meta.json 给出的刻度值**，不要自己生成“漂亮刻度”；
   坐标轴范围用 meta 的 min/max。只有 meta 完全没给刻度时，才允许自动生成。
4. **系列颜色和图表类型必须用 meta 给的值**，不要自行改色或改类型。
5. **`result.json` 必须是 `{case_id, status, result, claims, uncertainties}`**，
   `status` 只能是 `answered / partial / insufficient_evidence / input_error`。
6. 读不出的点、重叠、遮挡、格式不支持，全部写进 `uncertainties`；**不要补点**。

## AI 工作流（按顺序执行）

1. **读 meta.json**：列出 `x` / `y` 的 `min`、`max`、`scale`、`label`、`unit`，以及
   `series` 里每条的 `name`、`color`、`type`。
2. **对不上字段名时**：按 `references/meta-schema.md` 的映射表，用 CLI 覆盖参数
   （`--x-min`、`--y-max`、`--y-scale log`、`--color 名称=#hex` 等），不要改原图。
3. **先 `--diagnose`**：确认 `plot_box` 落在绘图区、轴范围与 meta 一致。
4. **正式运行**，然后检查：`data.csv` 有数据行、`figure.svg` 含 `<text>` 且无 `<image>`。
5. **自检**：`python scripts/validate.py <输出目录>`，必须 `"ok": true`。
6. **置信度低的系列**：检查颜色是否写错、`--tol` 是否过小、绘图区是否被标题/图例干扰；
   调整后重跑。仍读不出就保留在 `uncertainties` 里，**不要补点**。
7. **不要伪造**：没有像素证据的点一律不写；对数轴上的非正值不要硬塞。

## 多模态标定（推荐，最稳）

如果你能直接看到图片，**先做这一步，再运行脚本**：

1. 读出横轴至少两个刻度值，以及它们在图片里的像素 x 坐标；
   纵轴至少两个刻度值，以及像素 y 坐标。
2. 用 `值:像素` 传给脚本（逗号分隔；2 个点就够，用图内部的刻度也可以）：

```bash
python scripts/digitize.py fig.png meta.json out/ \
  --xticks "0:120,10:760" \
  --yticks "0:560,100:60"
```

3. 轴范围仍以 meta 的 `min/max` 为准；meta 没给时，才用刻度值的最小/最大。
4. 如果刻度也看不清，用 `--plot-box x0,y0,x1,y1` 指定绘图区，
   再靠 meta 的 `min/max` 做映射。

这是 WebPlotDigitizer 的“标定点 → 像素到数值”思路：两个点确定一条轴的线性映射，
点越多越稳（脚本用最小二乘拟合）。对扫描图、轻微旋转、坐标框不完整的图，
这比自动检测更可靠。

## 关键判断规则

- **轴类型**：`linear` 直接线性映射；`log` 用 log10 映射（先裁掉 ≤0）；
  `height_ratio` 表示纵轴只按坐标框高度比例表示，输出 0..1 的相对值并在结果里注明。
- **颜色分离**：按 meta 给出的颜色做容差匹配（默认 70）。抗锯齿边缘可把 `--tol` 调到 90；
  颜色太浅时降到 40，避免把背景/网格算进来。
- **同一列多个色块**：优先跟随上一列的轨迹（连续性），避免把图例色块当成曲线。
- **竖棒**：只接受从基线附近起、连续宽度 ≥3 px 的色块；悬空的小色块视为图例，不计入。
- **暗色背景**：自动检测并反色提取，`figure.svg` 仍用原始系列颜色。
- **轻微旋转**：默认 `--deskew auto` 会在 ±5° 内找最佳纠偏角；角度过大或透视变形需先手动矫正。
- **重叠与遮挡**：不同颜色的线可分开；同色重叠无法分开，必须写入 `uncertainties`。
- **图例**：在绘图区内时，色块可能被误检；v1.0 用连续性 + 基线过滤规避，仍有残影时
  用 `--plot-box` 或裁剪后的图片重跑。

## 常用覆盖参数

```bash
--tol 70                     # 颜色容差
--type line|bar|scatter      # 覆盖 meta 里的图表类型
--plot-box x0,y0,x1,y1       # 手动指定绘图区像素框
--deskew auto                # 轻微旋转/扫描图自动纠偏（默认 auto）
--rotate -2                  # 手动指定纠偏角（逆时针，度）
--xticks 0:120,10:760        # 多模态标定：x 的 值:像素（2 个点起）
--yticks 0:560,100:60        # 多模态标定：y 的 值:像素（2 个点起）
--x-min/--x-max/--y-min/--y-max
--x-scale/--y-scale linear|log|height_ratio
--x-label/--y-label/--x-unit/--y-unit
--color 名称=#1f77b4         # 可重复；给缺失颜色的系列补色或改错色
```

## 自检与回归

```bash
python scripts/selftest.py          # 合成图 + 已知真值，报告实际 RMSE
python scripts/validate.py <目录>    # 输出契约检查
```

`selftest.py` 覆盖：线性双系列、对数纵轴、分组竖棒、只有左/下脊线的图。
这些都是**本地回归**，不代表隐藏测试集的分数。

## 明确不处理

- 3D、极坐标、堆叠柱、双 y 轴、误差线自动识别（v1.0 范围外）；
- 暗色背景（自动反色）与 ±5° 内的轻微旋转（自动纠偏）已支持。
- 自然照片、示意图、工程图纸的矢量化；
- 把原 PNG/JPG 位图整体嵌进 SVG 冒充矢量重绘（题目禁止，本 Skill 也不会这样做）。
