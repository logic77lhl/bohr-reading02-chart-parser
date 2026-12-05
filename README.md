# scientific-chart-parser — 科研图表解析 Skill

把论文里的一张原图（折线/散点/柱/箱线/光谱/显微/多子图）连同配套原表，
读成**带单位、误差范围、像素证据和来源定位**的结构化数据。

- 脚本量像素：轴线、刻度、曲线、柱、误差线、峰、比例尺；
- Agent 读语义：刻度数字、线性/对数/双轴、图例文字、显著性；
- 每个数值都能指回 `x_px/y_px` 和叠加自查图。

## 为什么不是"让多模态模型直接读图"

多模态模型能说对趋势，但报出的数值经常没有依据。本 Skill 把两件事拆开：

| 谁 | 做什么 | 为什么 |
|---|---|---|
| 脚本 | 像素测量、标定换算、逐列扫描、叠加图 | 可复现、可回查 |
| Agent | 读刻度/图例/显著性、写解释 | 文字与语义识别 |

**脚本不猜数值，Agent 不编像素。**

## 快速开始

```bash
export SKILL_DIR=/skills/weekly-skill
PY=$(command -v python3 || command -v python)

# 一个案例：/input/case.json -> /app/output/result.json + CSV + overlay
$PY "$SKILL_DIR"/scripts/pipeline.py \
  --case /input/case.json --work /app/work --out /app/output

# 自检
$PY "$SKILL_DIR"/scripts/validate.py /app/output/result.json --case /input/case.json
```

单图调试：

```bash
$PY "$SKILL_DIR"/scripts/pipeline.py --image fig.png --out /tmp/chart-out --work /tmp/chart-work
```

## 输出

```
/app/output/
  result.json              # 契约字段 + chart_reading + sources + uncertainty + changes
  report.md                # 人读报告
  data/panel-a-*.csv       # 逐系列数据：x,y,y_unc,x_px,y_px
  data/panel-a-bars.csv    # 柱/误差线
  data/panel-a-peaks.csv   # 峰位/峰强/FWHM
  data/panel-a-objects.csv # 显微目标尺寸
  figures/panel-a-overlay.png
```

`result.json` 顶层包含 `output_contract` 的每个字段（字段名一字不差），
以及 `case_id`、`status`、`sources`、`uncertainty`、`changes`、`artifacts`。

## 精度与误差口径

- y 不确定度 = 半像素 + 同列像素散布，换算到数据单位，写入 `y_unc`。
- 对数轴在 log10 空间插值，不确定度报 `dex`。
- 柱高误差来自柱顶线宽；误差线单独报 `lower/upper`，不把端点当柱高。
- 峰位 = 峰顶像素 ± 半像素；FWHM 用半高。
- 比例尺 = 标注值 / 线段像素长，误差 ±1 px。

**不报超出图像分辨率的精度**：线宽 3 px 的曲线，不要报 0.001 的数据单位。

## 依赖

- 必需：Python 3.9+、Pillow。
- 推荐：numpy、scipy（峰检测）、pandas + openpyxl（Excel）、pytesseract + tesseract（刻度 OCR）。
- 全部可选依赖都有降级：无 numpy 用纯 Python；无 scipy 用局部极大；无 pandas 用 csv；无 OCR 让 Agent 读 `axis_crops`。
- 无网络、无外部 API、无作者个人路径。

## 已知限制

- 只处理栅格图/渲染页；不解析矢量 PDF 内嵌数据。
- 曲线重叠只取最上层；不硬拆。
- 图宽 < 300 px 时半像素误差会超过有效位，标 `partial`。
- 刻度 OCR 不可用时，需要 Agent 读 `axis_crops` 并写 `calib_override.json`。
- 不做物质组成/疾病诊断/因果推断；这些写 `cannot_determine` 或引用原文。
- 表格与图冲突时以原表数值优先，冲突写 `uncertainty`。

## 目录

```
SKILL.md                       Agent 调用说明（评分主文档）
README.md                      本文件
scripts/pipeline.py            入口：case.json -> 面板/标定/取数/契约/result.json
scripts/chart_core.py          图像 IO、轴线/刻度、面板切分、标定、叠加图
scripts/digitize.py            曲线/散点/柱/箱/误差线/峰/比例尺
scripts/tables.py              CSV/TSV/XLSX/JSON 表格
scripts/contract.py            output_contract 解析与字段映射
scripts/interpret.py           趋势/统计/峰/显微/三类陈述
scripts/validate.py            交付前自检
scripts/selftest.py            合成图已知真值回归
src/reproduce.py               一键入口（/input/case.json -> /app/output）
requirements.txt               运行依赖（Pillow 必需，其余可选）
references/                    轴标定、图型、统计、显微、契约、边界
examples/                      最小示例、自检报告、合成图基准、A/B 协议
```

## 评分维度落点

| 维度 | 本作品落点 |
|---|---|
| 实际效果 | 一张图 → `result.json` + 逐系列 CSV + 叠加图；轴/单位/图例/误差线/峰/比例尺/子图都有字段；每个数值带 `x_px/y_px` 或表列定位 |
| 使用增益 | 脚本负责像素测量与换算，Agent 只读刻度/图例/显著性；`examples/benchmark.md` 给出合成图已知真值误差；`examples/ab-protocol.md` 给出可复用 A/B 口径 |
| 创新增益 | 轴类型判别（线性/对数/双轴）、像素↔数据标定、颜色/灰度曲线数字化、柱体宽度剖面区分误差线、多子图独立标定、图-表交叉核对 |
| 可靠体验 | 一条命令跑完；`validate.py` 打印 `next_action`；无 OCR 时导出 `axis_crops` + `calibration_request.json`；缺文件/低分辨率/重叠/图例缺失逐项降级 |
| 生态贡献 | `SKILL.md` + `README.md` + `references/` + `examples/` + `scripts/`；纯 Python/Pillow 可跑，依赖与版本写清；GitHub 公开仓库可直接复用 |

## 实际案例契约（v2）

平台固定案例的 `output_contract` 通常是：

```json
{
  "case_id": "原样保留",
  "status": "answered|partial|insufficient_evidence|input_error",
  "result": "题目主结果",
  "claims": "每条关键结论附 kind、evidence、source_id、location",
  "uncertainties": "未报告、无法判断、冲突和人工复核项"
}
```

本 Skill 会：

- 从 `organizer_supplied_scope` 读取必做图片与必做原表 ID；
- 从 `material.json` 递归解析全部字面表（`columns/rows`、`header/data`、列式、markdown、HTML `<table>`），并把父级段落 ID 传给子表；
- 每个表输出 `source_id`、`paragraph_id`、全部行、列统计和分组统计 `group_stats`（只对已报告数字做算术）；
- 把照片/示意图中无可定量对象的部分标为 `not_applicable`，不硬拟合曲线；
- 把只有图注、没给像素的图列进 `scope.unprovided_figures`，明确是缺口而不是任务；
- 输出 `claims[]`（含 `source_id`/`paragraph_id`/`location`/`quote`）与 `uncertainties[]`；
- 用 `status` 的四个契约值，而不是内部的 `ok/failed`；契约字段不会被同名表列覆盖。

## 版本

Skill 1.1.0。`scripts/*.py` 内 `__version__` 与本文一致。
