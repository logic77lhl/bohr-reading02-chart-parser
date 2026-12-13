---
name: research-figure-parser
description: |
  科研图表解析（阅读 02）专用 Skill：把一个案例的 material.json 中**所有形式的表格**
  （顶层 tables、paragraphs[].tables、paragraphs[].table、paragraphs[].content 的 markdown 表）
  逐字解析成结构化结果；并指导 Agent 从**图片**提取坐标轴类型/刻度/单位/图例/数据点/趋势/不确定性，
  最终产出符合 output_contract 的 result.json（case_id / status / result / claims / uncertainties），
  每条结论都带 evidence、source_id、location。读不出的量、未报告项、图注有而图未给的缺口都如实标注，不编造。
---

# 科研图表解析（Research Reading 02）

把一个**只有图片和文字/表格材料**的科研案例，解析成**可复核的结构化结果**，并给出证据定位。

## 输入（评测时在 `/input`）

| 文件 | 说明 |
|---|---|
| `case.json` | `case_id`、`material`（指向 material.json）、`organizer_supplied_scope`（必做图片清单 `required_actual_image_files`、必做表格清单 `required_literal_source_table_ids`）|
| `material.json` | 文字段落 + **表格**（多种写法，见下）|
| `artifacts/*.png` | 图片（折线/柱状图，或照片/示意图）|

**表格在 material.json 里至少有四种写法，必须全部覆盖：**
1. 顶层 `tables: [ {source_id, caption, columns, rows}, ... ]`
2. 段落里 `paragraphs[i].tables: [ {...}, ... ]`（列表）
3. 段落里 `paragraphs[i].table: {...}`（单表）
4. 段落里 `paragraphs[i].content: "| a | b |\n|---|---|\n| 1 | 2 |"`（markdown 表）

`source_id` 就是段落 id（如 `C03-P041`）。**表头与数字逐字保留**，不得改列、改单位、四舍五入。

## 一键起点（先把表格解析出来）

```bash
python scripts/parse_case.py /input /app/output
```

产出 `result.json`（`status` 依据是否还有缺口；`result.tables` 含全部解析出的表；`claims` 已为每张必做表/每个必做图片建条目）。
脚本**只做确定性部分（表格）**；图片部分由你（Agent）用视觉补全，见下。

## 完整工作流（按顺序）

1. **跑脚本**：`python scripts/parse_case.py /input /app/output`。检查打印的 `n_tables / n_claims / n_uncertainties`，确认必做表格都被解析（`required_literal_source_table_ids` 每一条都应在 `result.tables` 里出现）。
2. **逐张必做图片，用视觉读**（你直接看图，不要依赖脚本猜）：
   - **轴类型**：线性 / 对数（注意 log 轴刻度是 10^x）/ 双 y 轴 / 只有高度比例；
   - **刻度与单位**：读至少两个刻度值及其像素位置；单位（mV/V、MPa、%、a.u. 等）写在 claim 里；
   - **图例与系列**：系列名、颜色、对应关系；
   - **数据点/趋势/峰位**：能读的按近似值记录，**标 `approximate: true` 与误差**；
   - **元素清单**：误差线、显著性标记、比例尺、子图编号、坐标框。
   - 若是**照片/示意图/剖视图**（无坐标轴、无定量对象）：明确写 `type: "schematic_or_photo"`、`quantitative_data: "not_applicable"`，只做定性描述，**不要编数值**。
3. **需要精确曲线数据时**（折线/柱状图）：把你读到的刻度传给数字化器（值:像素，≥2 点）：
   ```bash
   python scripts/digitize.py artifacts/fig1.png out/ --xticks "0:120,40:760" --yticks "0:560,100:60"
   ```
   `out/data.csv` 给出 `series,x,y`；把该数据并入 `result.figures`，并注明"像素估读，非原始测量记录"。
4. **合并结果**：把图片结论追加进 `result.json` 的 `result.figures` 与 `claims`（`kind:"figure"`, `source_id:<图片路径>`, `evidence:轴/刻度/图例/数值`, `location:<像素框或子图>`）。表格 claim 保留脚本已生成的。
5. **缺口与不确定性**：只给图注、未给图片的对象（如只有 `figure_id`/caption 而无 `artifacts` 文件）写入 `uncertainties`（`status:"unprovided"`）；材料未报告的量、无法判断的单位冲突、遮挡重叠，全部写清；**无法判断不得写成事实**。
6. **自检**：
   ```bash
   python scripts/validate.py /app/output
   ```
   必须 `"ok": true`：`result.json` 含 `case_id/status/result/claims/uncertainties`；`status ∈ {answered, partial, insufficient_evidence, input_error}`；每条 claim 有 `kind/evidence/source_id/location`。

## 输出契约

`result.json`：
```json
{
  "case_id": "原样保留",
  "status": "answered|partial|insufficient_evidence|input_error",
  "result": {"tables": [...], "figures": [...]},
  "claims": [{"kind":"table|figure|value", "evidence":"...", "source_id":"C03-P041 或 artifacts/x.png", "location":"material:<C03-P041> / 像素框 / 子图"}],
  "uncertainties": [{"item":"...","reason":"...","status":"unprovided|missing|conflict|unreadable"}]
}
```

## 关键规则

- **表格逐字**：表头/数值/单位不改；`source_id` 用段落 id。
- **像素读数标近似**：折线图数字化是像素估读，写 `approximate:true` 与误差；图中字形不等于实际数据形状。
- **不跨子图错配**：多子图按编号分别解析。
- **照片/示意图**：没有定量对象就写 `not_applicable`，不伪造坐标或数值。
- **不联网、不补造**：只依据包内材料；材料未报告就明确说明。

## 边界（明确不保证）

- 双 y 轴、3D、极坐标、热力图的自动解析（可用视觉人工判读后手填）；
- 无 OCR 依赖：刻度数字用你的视觉读取，脚本不读字；
- 极端低分辨率、严重透视或裁剪的图，需在 `uncertainties` 标注并给出可人工接管位置。
