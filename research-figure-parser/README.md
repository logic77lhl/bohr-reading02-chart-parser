# research-figure-parser

科研图表解析（Research Reading 02）Skill：**把案例材料解析成结构化、可复核的结果**。

## 它做什么

1. **表格**（确定性）：`material.json` 里的表格有四种写法，全部解析并逐字保留表头/数值/单位：
   - 顶层 `tables[]`；段落 `paragraphs[].tables[]`；段落 `paragraphs[].table{}`；段落 `paragraphs[].content` 的 markdown 表。
   - `source_id` 取段落 id；输出到 `result.json` 的 `result.tables`。
2. **图片**（Agent 视觉 + 可选数字化）：指导 Agent 从图中读坐标轴类型/刻度/单位/图例/数据点/趋势；折线/柱状图可用 `digitize.py` 按显式刻度做像素估读；照片/示意图只做定性描述（不编数值）。
3. **合规输出**：`result.json = {case_id, status, result, claims, uncertainties}`，每条 claim 带 `kind/evidence/source_id/location`；未给图片、无法判断、单位冲突写进 `uncertainties`。

## 安装

```bash
pip install -r requirements.txt   # numpy, pillow
```

## 用法

```bash
# 1) 解析表格，生成 result.json 骨架（确定性部分）
python scripts/parse_case.py /input /app/output

# 2)（可选）折线图数字化：把你从图上读到的刻度像素传进去
python scripts/digitize.py /input/artifacts/fig1.png /app/output \
  --xticks "0:62,40:755" --yticks "0:555,100:55"

# 3) 自检契约
python scripts/validate.py /app/output
```

`parse_case.py` 也支持直接传一个含 `case.json/material.json/artifacts/` 的目录，便于本地测试：

```bash
python scripts/parse_case.py case-data-mock3 out/
```

## 文件

| 文件 | 说明 |
|---|---|
| `SKILL.md` | Skill 本体：用途/输入/工作流/规则/边界 |
| `scripts/parse_case.py` | 表格解析 + result.json 骨架（覆盖四种表格写法） |
| `scripts/digitize.py` | 折线/柱状图数字化（多系列按颜色，显式刻度映射） |
| `scripts/validate.py` | result.json 契约自检 |

## 限制

- 双 y 轴、3D、极坐标、热力图不做自动解析（可视觉判读后手填）；
- 无 OCR：刻度数字靠 Agent 视觉读取，脚本不读字；
- 低分辨率/严重透视/裁剪需在 `uncertainties` 标注。

## 许可

MIT。
