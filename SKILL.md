---
name: scientific-chart-parser
description: |
  科研图表解析（chart-to-data）。把论文里的一张原图（折线图、散点图、柱状图、箱线图、误差线、光谱图、显微图、多子图）连同配套原表，解析成带单位、误差范围、像素证据和来源定位的结构化数据；输出 result.json、逐系列 CSV、叠加自查图和不确定度。适用于"读图取数、读刻度、判轴类型、还原图例/误差线/显著性/比例尺、回答图表问题"的案例。不适用于纯文本 PDF 解析、仅需图像描述、或要求凭图确定物质组成/因果机制的任务。
---

# 科研图表解析 Skill（scientific-chart-parser）

## 0. 一句话

**脚本量像素，Agent 读语义；每个数字都带单位、误差和可回查的像素位置。**

不要让多模态模型"看着曲线报数"——它能说对趋势，但报出的数值常常没有依据。
本 Skill 把任务拆成两半：

| 谁 | 做什么 | 为什么 |
|---|---|---|
| **脚本**（`scripts/`） | 面板切分、轴线/刻度像素定位、颜色/灰度曲线扫描、柱/箱/误差线检测、峰检测、比例尺换算、像素↔数据标定、叠加自查图 | 像素测量必须可复现 |
| **Agent**（视觉） | 读刻度数字、判线性/对数/双轴、认图例文字与系列对应、读显著性标记、把图注与正文对上 | 文字与语义识别是模型强项 |

**硬规则：脚本不猜数值，Agent 不编像素。** 两者不一致时，以原图和叠加图为准，并把冲突写进 `uncertainty`。

---

## 1. 何时使用 / 何时不用

**使用**：
- 输入是科研图表图片（PNG/JPG/TIFF/WebP）或含图的 PDF 页；
- 任务要求提取曲线/数据点/柱高/峰位/误差/比例尺，或回答"图里显示什么、趋势如何、两组差异是否显著"；
- 需要把结果写成可复核的结构化数据（CSV/JSON），并指回原图位置。

**不用**：
- 只有文字、没有图表的 PDF（用文献解析类 Skill）；
- 只要一句图像描述、不需要数值；
- 要求仅凭图像确定物质组成、因果机制或临床结论（本 Skill 只报告图中证据，不做超出图像的断言）。

---

## 2. 运行时契约（先读，再动手）

平台把本 Skill 装在 `/skills/weekly-skill`，工作目录 `/app/work`，交付目录 `/app/output`。

```bash
export SKILL_DIR=/skills/weekly-skill
PY=$(command -v python3 || command -v python)
```

若 `/skills/weekly-skill` 不存在：

```bash
find / -maxdepth 6 -name SKILL.md 2>/dev/null | grep -i weekly
```

运行时唯一事实来源是 **`/input/case.json`** 与 **`/input/task.md`**。不要从文件名或领域标签猜内容。

| case.json 字段 | 处理 |
|---|---|
| `case_id` | 原样写入 `result.json` |
| `task` / `question` / `prompt` | 决定要回答的问题与输出形态 |
| `material` / `materials` / `image` / `images` / `figure` / `figures` / `files` / `table` / `tables` | 解析**真实文件**；相对路径相对 `/input` 解析 |
| `output_contract` | **逐字段原样覆盖**；字段名不改、不漏；不认识的字段也要给带证据的值，不能写 `null` |
| `constraints` / `notes` | 单位、精度、语言、证据范围等约束 |

`output_contract` 可能是数组、对象或 JSON 字符串；`scripts/contract.py` 会统一处理。
如果契约没给，使用本 Skill 的默认字段（见第 5 节），并在 `sources` 说明"契约由 Skill 默认值补足"。

---

## 3. 一键运行（第一条命令）

```bash
$PY "$SKILL_DIR"/scripts/pipeline.py \
  --case /input/case.json \
  --work /app/work \
  --out /app/output
```

它按顺序做九件事，每件都落盘，断了能接：

1. **读契约**：`case.json` → `case_id`、问题、材料路径、`output_contract`。
2. **先落骨架**：立即写 `/app/output/result.json`（`status=partial` + `case_id` + 契约字段占位），预算断了也不交空文件。
3. **盘点材料**：图片、PDF、表格、文本；计算 sha256；缺失文件写进 `uncertainty`，不猜内容。
4. **面板切分**：按空白投影 + 面板标签 `(a)(b)(c)` 切子图；每个面板独立分析。
5. **轴线/刻度**：检测绘图区边框、刻度线像素位置；OCR 可用时自动读刻度数字，不可用时导出刻度 crop 给 Agent 目测。
6. **标定**：线性/对数/双轴；像素↔数据换算；残差与不确定度。
7. **取数**：按颜色/灰度/形状提取曲线、散点、柱、箱线、误差线、峰、比例尺；输出逐系列 CSV。
8. **解释**：趋势、极值、峰位、组间比较、显著性；严格分成"图中直接可读 / 合理推断 / 无法确定"。
9. **交付与自检**：写 `result.json`、`report.md`、`data/*.csv`、`figures/*-overlay.png`；运行 `validate.py`，打印 `next_action`。

跑完先看 `next_action`。它只会是三类之一：
- `calibrate`：刻度没读准 → 打开 `work/<图名>/axis_crops/`，按第 4 节写 `calib_override.json` 后重跑；
- `verify`：叠加图不贴合/断档多 → 按第 7 节处理；
- `done`：契约字段齐全、证据可回查，可以交付。

**预算纪律**：64 次模型请求 / 900 秒。脚本步骤不花模型请求；把模型请求留给"读刻度、认图例、判断显著性、写解释"。

---

## 4. 标定：Agent 唯一必须手工做对的一步

脚本会输出 `work/<图名>/axes.json`，里面有：

```json
{
  "plot_box": {"left_x": 90, "right_x": 760, "top_y": 60, "bottom_y": 540},
  "x_ticks_px": [90, 160, 230, ...],
  "y_ticks_px": [540, 480, 420, ...],
  "x_tick_labels_ocr": ["0", "10", "20", ...],
  "y_tick_labels_ocr": ["0", "20", "40", ...],
  "axis_type_guess": {"x": "linear", "y": "log"},
  "confidence": {"x": 0.93, "y": 0.41}
}
```

**若 `confidence` ≥ 0.75 且 OCR 标签与刻度一一对应**：脚本已自动标定，直接看叠加图即可。
**否则**：打开 `axis_crops/x_labels.png`、`axis_crops/y_labels.png` 和原图，按顺序把刻度数字读出来，写：

```json
{
  "x": {"px": [90, 760], "val": [0, 100], "log": false, "unit": "time (s)"},
  "y": {"px": [540, 60], "val": [1e-3, 1], "log": true, "unit": "current (A)"},
  "series": {
    "control": {"mode": "color", "rgb": [31, 119, 180], "tol": 45, "label": "Control"},
    "treated": {"mode": "dark", "label": "Treated"}
  },
  "panels": {"a": {"x_range_px": [90, 760], "y_range_px": [60, 540]}}
}
```

规则：
- `px` 用**刻度线中心**的像素坐标；`val` 用该刻度上的**真实数值**；两个参考点即可。
- `log=true` 时 `val` 填真实值（如 `1e-3`、`1`），脚本在 log10 空间插值。
- 双 y 轴：给 `y` 和 `y2` 两套；`series` 里用 `axis: "y2"` 指定。
- 图例文字必须原样抄进 `label`；颜色用图例色块/线条的 RGB，容差 `tol` 默认 45，抗锯齿严重时调到 70。
- 刻度是 `10^0, 10^1, 10^2` 这种上标：OCR 可能读成 `100, 101, 102`，按位置和间距判断为对数轴，不要直接当线性。
- 刻度是 `0.0, 0.2, ...` 但像素间距均匀、数值也均匀 → 线性；`1, 10, 100` 像素间距均匀、数值按 10 倍变 → 对数。

标定文件写到 `work/<图名>/calib_override.json`，重跑：

```bash
$PY "$SKILL_DIR"/scripts/pipeline.py --case /input/case.json --work /app/work --out /app/output --reuse
```

---

## 5. 输出契约（result.json）

每个案例至少返回：

```json
{
  "case_id": "...",
  "status": "ok | partial | blocked | failed | unanswerable",
  "chart_reading": {
    "figure_type": "line | scatter | bar | box | spectrum | microscopy | multi_panel | mixed | unknown",
    "panels": [
      {"id": "a", "bbox_px": [x0, y0, x1, y1], "chart_type": "line", "caption": "..."}
    ],
    "axes": {
      "x": {"type": "linear|log|category|unknown", "unit": "...", "range": [a, b], "ticks": [...], "evidence": "axes.json"},
      "y": {"type": "...", "unit": "...", "range": [a, b], "ticks": [...], "evidence": "axes.json"},
      "y2": {"...": "..."}
    },
    "series": [
      {"name": "图例原文", "panel": "a", "axis": "y", "color_evidence": "rgb(...)",
       "n": 120, "x_range": [..], "y_range": [..], "csv": "data/fig1a-control.csv",
       "method": "color_trace|dark_trace|marker_centroid|bar_top|box_stats"}
    ],
    "peaks": [
      {"panel": "a", "series": "spectrum", "position": 532.1, "position_unit": "cm^-1",
       "height": 0.83, "prominence": 0.41, "width": 12.3, "evidence": "..."}
    ],
    "statistics": [
      {"panel": "b", "group": "control", "n": 6, "mean": 3.2, "sd": 0.4,
       "error_type": "SD|SEM|CI|IQR|unknown", "significance": "**", "evidence": "..."}
    ],
    "scale_bar": {"panel": "c", "label": "2 μm", "px_length": 84.0, "um_per_px": 0.0238, "evidence": "..."},
    "tables": [
      {"path": "table1.csv", "rows": 12, "columns": ["..."], "units": {"...": "..."},
       "data": [{"...": "..."}], "evidence": "..."}
    ],
    "direct_readable": [
      {"text": "在 x=20 s 处，对照组的 y 约为 42.0±0.8 A", "evidence": "fig1a, x_px=230, y_px=318, calib=axes.json", "confidence": 0.95}
    ],
    "inference": [
      {"text": "处理组下降更快，符合一级衰减", "basis": "拟合 k=0.12 s^-1, R^2=0.98", "confidence": 0.8}
    ],
    "cannot_determine": [
      {"item": "误差线是 SD 还是 SEM", "why": "图注未说明，图内无图例", "need": "图注或方法段"}
    ]
  },
  "sources": [
    {"file": "fig1.png", "panel": "a", "bbox_px": [90, 60, 760, 540], "what": "axes + series", "sha256": "..."}
  ],
  "uncertainty": [
    {"what": "y 轴尾部数值", "why": "线宽量化，绝对误差约 ±0.16 数据单位", "how_checked": "overlay.png + 半像素口径"}
  ],
  "changes": [
    {"at": "2026-12-04T...", "what": "first full pass", "status": "partial"}
  ],
  "artifacts": ["data/fig1a-control.csv", "figures/fig1a-overlay.png", "report.md"]
}
```

**契约字段优先**：`output_contract` 里的每个字段都必须出现在 `result.json` 顶层（或契约指定的位置），字段名一字不差。`chart_reading` 是默认的富结构，契约字段可以由它映射/裁剪而来。

**三类陈述必须分开**：
- `direct_readable`：图中直接可读，带像素/刻度证据；
- `inference`：合理推断，写依据与置信度；
- `cannot_determine`：无法判断，写缺什么信息。

把"无法判断"写成事实，视为错误。

---

## 6. 误差口径（固定，不得改口）

- 每个 y 值：`y_unc = 半像素 + 同列像素散布`，换算到数据单位，写入 CSV 的 `y_unc`。
- 报相对误差时必须同时给绝对误差；值小于 2 个不确定度时只报绝对误差。
- 对数轴：在 log10 空间插值，不确定度也报 log10 空间（如 `±0.03 dex`），不换回线性。
- 柱状图：柱高误差来自柱顶像素 + 线宽；误差线单独报，不把误差线端点当柱高。
- 峰位：峰顶像素 ± 半像素换算；峰强用基线到峰顶；峰宽用半高全宽（FWHM）。
- 比例尺：`um_per_px = 标注值 / 比例尺像素长`；像素长取线段两端拟合值，误差按 ±1 px 报。
- 所有数值保留**有效数字**：不要给 `3.1415926` 这种超出图像分辨率的精度；一般 3–4 位有效数字，或按刻度最小间隔。

---

## 7. 图表类型分支

### 7.1 折线/散点（line / scatter）
- 彩色：按图例色块 RGB 聚类，逐列取同色像素最长段；抗锯齿边缘用容差。
- 黑白：逐列取最暗的非网格像素，按连续性选段；重叠时只取最上层，其余记 `cannot_determine`。
- 散点：连通域质心；标记大小/形状写入 `method`。
- 误差线：同列出现"主线 + 上下短帽"时，脚本输出 `error_bars.csv`；Agent 读图注确认是 SD/SEM/CI。

### 7.2 柱状/箱线/显著性（bar / box）
- 柱：连通域矩形，顶边=均值/高度，底边=基线；分组按 x 聚类。
- 误差线：柱顶以上的竖线 + 端帽；输出 `lower/upper`。
- 显著性：`*`、`**`、`***`、`ns`、字母标记由 Agent 读，位置写进 `statistics[].significance_evidence`。
- 箱线：箱体上下边=Q3/Q1，箱内横线=中位数，须线端=whisker，孤立点=outlier；Agent 确认须线定义（1.5 IQR 或 min/max）。

### 7.3 光谱（spectrum）
- 先取曲线，再用 `scipy.signal.find_peaks`（无 scipy 时用局部极大 + prominence）找峰。
- 输出峰位、峰强、prominence、FWHM；峰位单位跟 x 轴单位。
- 不做"仅凭峰位确定物质"的断言；只报告峰位与相对强度，物质归属写 `cannot_determine` 或引用原文。

### 7.4 显微图（microscopy）
- 找比例尺：图内长白/黑线段 + 附近文字（`2 μm`、`500 nm`）；OCR 或 Agent 读标注。
- 目标结构：按染色/灰度阈值做连通域，输出数量、面积、等效直径、质心。
- 换算：`d_um = sqrt(area_px) * um_per_px`；分布统计写 `statistics`。
- 过曝/失焦/比例尺缺失：`status=partial`，写 `uncertainty`，不硬报尺寸。

### 7.5 多子图（multi_panel）
- 先切面板，再对每个面板独立跑轴线/标定/取数；文件名带面板号（`fig2a-...`）。
- 面板编号以图中 `(a)(b)(c)` 或图注为准；不要跨面板错配。
- 跨面板结论（"a 的峰对应 b 的拐点"）放 `inference`，写明两个面板的证据路径。

### 7.6 双轴（dual axis）
- 左/右轴分别标定；`series[].axis` 指定 `y` 或 `y2`。
- 颜色与轴标签颜色对应时，用颜色辅助判断系列属于哪一侧；不确定时写 `cannot_determine`。

---

## 8. 异常与降级（诚实 > 完整）

| 情况 | 处置 |
|---|---|
| 找不到图片/表格 | `status=blocked` 或 `partial`，写清缺哪个文件、期望路径；不猜内容 |
| 无坐标刻度/无框图 | 用轴线 + 已知范围估计；`uncertainty` 记"边界为目测"；必要时让 Agent 手写 `px` |
| 图被裁剪 | 只报可见范围；被裁掉的部分写 `cannot_determine` |
| 图例缺失 | 按颜色/线型给 `series_1/2` 临时名；`uncertainty` 记"图例缺失，名称非原文" |
| 单位不明 | 保留原刻度数字，`unit="unknown"`；不要擅自补单位 |
| 图像过曝/低分辨率（宽 < 300 px） | `status=partial` 或 `failed`；半像素误差会超过有效位，直接说明 |
| 曲线重叠 | 只取最上层；其余 `cannot_determine`，不硬拆 |
| 图例框与曲线同色 | 按"最长连续段"丢弃撞色段，`dropped_segments` 计数；叠加图复核 |
| 扫描件/PDF 无文字层 | 渲染页 + OCR；OCR 置信度低时写 `uncertainty`，不编数字 |
| 表格与图冲突 | 两者都保留，`uncertainty` 记冲突；以原表为数值优先，图用于趋势 |
| 预算/时间不够 | 先交 `partial` 骨架 + 已完成的面板；`next_action` 指明接续点 |

---

## 9. 自检与验收（交付前必做）

```bash
$PY "$SKILL_DIR"/scripts/validate.py /app/output/result.json --case /input/case.json
```

必须通过：
1. `case_id` 存在且与 `case.json` 一致；
2. `output_contract` 每个字段都存在（允许 `null` 仅当契约允许；默认用 `"not_reported"`）；
3. 每个 `series[].csv` 存在且行数 = `n`；
4. 每个 `direct_readable[].evidence` 能指到 `sources` 里的文件/面板/像素；
5. `status != ok` 时 `uncertainty` 非空；
6. 数值没有 `NaN/Inf`；单位字段非空（未知写 `"unknown"`）。

人工复核（30 秒）：
- 打开 `figures/<panel>-overlay.png`：提取点是否贴住原曲线/柱顶？
- 看 `report.md` 的"断档/撞色/低置信"清单；
- 抽查 3 个数值：回到原图，按 `x_px/y_px` 看是否落在刻度对应位置。

---

## 10. 文件清单

| 文件 | 作用 |
|---|---|
| `scripts/pipeline.py` | **入口**：case.json → 面板/标定/取数/契约/result.json/自检 |
| `scripts/chart_core.py` | 图像 IO、二值化、轴线/刻度、OCR 包装、面板切分、标定 |
| `scripts/digitize.py` | 曲线/散点/柱/箱/误差线/峰/比例尺提取 |
| `scripts/tables.py` | CSV/TSV/XLSX/JSON 表格；`material.json` 内的 columns/rows、列式、markdown、HTML 表与段落 ID 继承；分组统计 |
| `scripts/contract.py` | `output_contract` 解析与字段映射 |
| `scripts/interpret.py` | 趋势、统计、峰、显微分布、三类陈述生成 |
| `scripts/validate.py` | 契约/证据/CSV/数值自检 |
| `scripts/selftest.py` | 合成图已知真值回归测试（折线/对数/柱/多子图/光谱） |
| `src/reproduce.py` | 一键入口：`/input/case.json` → `/app/output`（供需要 `src/reproduce.py` 的 harness） |
| `requirements.txt` | 运行依赖：Pillow 必需，numpy/scipy/pandas/openpyxl/pytesseract 可选 |
| `references/axis-calibration.md` | 刻度、对数轴、双轴、比例尺的详细规则 |
| `references/chart-types.md` | 各图型的提取算法与边界 |
| `references/statistics-and-errors.md` | 误差线、显著性、箱线、统计口径 |
| `references/microscopy.md` | 显微图与比例尺 |
| `references/output-contract.md` | 字段定义与契约映射 |
| `references/edge-cases.md` | 异常处置清单 |
| `examples/minimal-example.md` | 最小调用示例（示例输出明确标注） |
| `examples/selftest-report.md` | 合成图回归结果（示例，不是平台得分） |
| `examples/benchmark.md` | 合成图已知真值基准：误差表、误差来源、与基础 Agent 的能力差异 |
| `examples/ab-protocol.md` | 可复用 A/B 对照协议与评分表模板 |
| `README.md` | 安装、依赖、快速开始、精度、限制 |

---

## 11. 依赖与版本

- Python 3.9+。
- 必需：`Pillow`（图像 IO）。
- 推荐：`numpy`（加速）、`scipy`（峰检测/拟合）、`pandas` + `openpyxl`（表格）、`pytesseract` + 系统 `tesseract`（刻度 OCR）。
- 全部可选依赖都有降级：没有 numpy 用纯 Python 列表；没有 scipy 用局部极大；没有 pandas 用 csv；没有 OCR 就让 Agent 读刻度 crop。
- 不依赖网络、不调用外部 API、不写作者个人路径。
- 版本：Skill 1.1.0；脚本内 `__version__` 与 README 一致。

---

## 12. 最小示例（示例，不是正式案例结果）

`/input/case.json`：
```json
{
  "case_id": "demo-line-001",
  "task": "提取图中两条曲线的数据，并说明趋势。",
  "image": "demo.png",
  "output_contract": ["axes", "series", "trend", "evidence", "uncertainty"]
}
```

调用：
```bash
$PY "$SKILL_DIR"/scripts/pipeline.py --case /input/case.json --work /app/work --out /app/output
```

示意输出（**示例**）：
```json
{
  "case_id": "demo-line-001",
  "status": "ok",
  "axes": {"x": {"type": "linear", "unit": "s", "range": [0, 40]},
           "y": {"type": "linear", "unit": "A", "range": [0, 100]}},
  "series": [{"name": "control", "n": 672, "csv": "data/demo-control.csv"}],
  "trend": "control 随 x 单调下降，拟合 y=100·exp(-x/8)，R^2=0.998",
  "evidence": ["figures/demo-overlay.png", "data/demo-control.csv", "work/demo/axes.json"],
  "uncertainty": [{"what": "尾部 y<1", "why": "线宽量化，绝对误差约 ±0.16 A"}]
}
```

完整调用与字段说明见 `examples/minimal-example.md`。

---

## 13. 实际案例契约（v2，优先遵守）

平台固定案例的 `output_contract` 通常是：

```json
{
  "case_id": "原样保留",
  "status": "answered|partial|insufficient_evidence|input_error",
  "result": "题目主结果，结构化字段按题目任务卡",
  "claims": "每条关键结论附 kind、evidence、source_id、location",
  "uncertainties": "未报告、无法判断、冲突和人工复核项"
}
```

对应写法：

| 字段 | 必须包含 | 本 Skill 的来源 |
|---|---|---|
| `case_id` | 原样 | `case.json` |
| `status` | `answered` / `partial` / `insufficient_evidence` / `input_error` | 由运行状态映射；**不要写 `ok`** |
| `result` | `case_id`、`task_instruction`、`source`、`scope`、`images`、`tables`、`chart_reading`、`summary` | `_build_result()` |
| `claims` | 每条含 `kind`、`text`、`evidence`、`source_id`、`location`、`quote`、`confidence` | `_claims()` |
| `uncertainties` | 每条含 `item`、`kind`、`why`、`need` | `_uncertainties()` |

### 13.1 `material.json` 与原表

- `organizer_supplied_scope.required_actual_image_files` 列出必做图片；
- `organizer_supplied_scope.required_literal_source_table_ids` 列出必做原表（如 `C01-P003`）；
- 原表通常在 `material.json`，不是 CSV；`tables.extract_tables_from_obj()` 会递归找：
  `columns/rows`、`header/data`、列式 `{col: [..]}`、markdown 表、HTML `<table>`；
- 表可以嵌在段落对象里（`{"paragraph_id": "C01-P003", "text": "...", "table": {...}}`）。
  脚本把最近的父级 `id`/`paragraph_id` 传给子表，**不会因为嵌套而丢掉原表 ID**；
- 每个表必须有 `source_id`（原表 ID）与 `paragraph_id`，`result.tables[]` 保留全部行（最多 10000 行）；
- `result.table_analysis[]` 给出每表的列统计与分组统计 `group_stats`（按类别列分组，n/mean/sd/min/max，只对表中已报告的数字做算术，无插值）；
- `scope.covered_tables` / `missing_tables` 明确列出覆盖与缺口（ID 大小写不敏感）。

### 13.2 照片/示意图

- 照片、剖视示意、流程图没有坐标轴/刻度/比例尺/数据对象时，`result.images[].quantitative=false`、`type="photo_or_schematic"`，并写入 `scope.not_applicable`；
- **不要**从照片里硬拟合曲线/峰/坐标轴；这属于编造数据；
- 只有存在规则刻度、比例尺、柱/线/峰等数据对象时，才走取数流程；
- 照片/示意图的结论只能写“图中可见的结构/相对位置”，不能写数值尺寸；
- 论文里有图注、但 `organizer_supplied_scope` 没给像素的图，写进 `result.scope.unprovided_figures`（图注 + `caption only; no pixels supplied`），并记入 `uncertainties`，**不构造**其曲线、误差线或原数据。

### 13.3 `claims` 的 `source_id` 与 `location`

- 图：`source_id` = 图片文件名（如 `C01-fig1.png`）；`location` = `panel a / x_px=… / y_px=…` 或 `whole image`；
- 表：`source_id` = 原表 ID（如 `C01-P003`），`paragraph_id` 同步填写；`location` = `paragraph C01-P003 / table C01-P003, header+rows`；`quote` 优先取该段原文短引文，没有段落文本时用表题；
- 表内统计：`kind="table_statistic"`，`text` 写明分组、n、mean、sd、范围，`location` 指到分组与列；n=1 时只报 `reported value`，不报 sd=0；
- 无法判断：`kind="cannot_determine"`，`source_id` 指向相关图/表，`location` 写缺什么；
- 不适用：`kind="not_applicable"`，`source_id` 指向照片/示意图；
- 刻度未识别、只得到 0–1 归一化坐标时，`text` 明确写“不是物理量”，并同时写入 `cannot_determine`，不把归一化值当读数。

### 13.5 契约字段优先级（不要被表列劫持）

`case_id` / `status` / `result` / `claims` / `uncertainties` / `evidence` / `sources` 等字段的语义由运行时契约固定。即使原表里有一列叫 `Status`、`Result`，也**不能用该列覆盖契约字段**；表列匹配只用于契约里没有固定语义的未知字段。`status` 始终是 `answered|partial|insufficient_evidence|input_error` 之一。

### 13.4 状态判定

| 情况 | `status` |
|---|---|
| 所有 required 图片/原表都覆盖，且至少有一个定量结果或全部不适用 | `answered` |
| 部分 required 图片/表缺失，或标定低置信、只完成一部分 | `partial` |
| 材料存在但读不出（无刻度、图损坏、表不可解析） | `insufficient_evidence` |
| `case.json`/材料缺失或格式错误，无法开始 | `input_error` |

`status != answered` 时，`uncertainties` 必须非空。

> 对齐官方 `completion` 口径：`partial` 只表示**已给对象尚未解析完**；只在论文文字里有图注、未给像素的图（`unprovided_figures`）只是缺口记录，**不**因此降级为 `partial`。所有 required 图片与原表都解析完成后即 `answered`，同时仍在 `uncertainties`/`cannot_determine` 里如实列出未报告的误差、单位与冲突。

