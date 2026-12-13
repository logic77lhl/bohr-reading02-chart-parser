# SUBMISSION — Research Reading 02: 科研图表解析 Skill

## 1. 解决了什么真实问题

科研阅读里，一张图/一张表往往只以**图片或非结构化材料**存在，Agent 直接读容易漏轴单位、漏表、把近似值当精确值。本 Skill 把「案例材料 → 结构化可复核结果」这一步标准化：
- 表格有四种藏法（顶层 / 嵌套列表 / 单表 / markdown），逐一解析、逐字保留；
- 图片给出坐标轴/刻度/单位/图例/数据/趋势的读取方法，并支持按显式刻度做像素数字化；
- 每条结论带 `source_id + location + evidence`，读不出/未报告的写进 `uncertainties`。

## 2. Skill 怎么用（关键流程）

1. `python scripts/parse_case.py /input /app/output` → 解析全部表格，生成 `result.json` 骨架。
2. Agent 用视觉逐张读必做图片：轴类型、刻度、单位、图例、数据点/趋势、误差线/比例尺；照片/示意图标 `not_applicable`。
3. 折线/柱状图可用 `digitize.py --xticks --yticks` 得到 `data.csv`，并入结果并标注"像素估读"。
4. 合并为 `result.json`；`validate.py` 自检契约。

## 3. 相对基础 Agent 的增益（对照口径）

- **覆盖**：基础 Agent 容易只读图、忽略 material.json 里嵌套的 3 种表格写法；本 Skill 结构化覆盖全部表格（本地在 C01/C02/C03 三个 mock 上：表格 4/1/3 张全部解析，含 `paragraphs[].table` 与 markdown 表）。
- **可核验**：每个表格值有 `source_id`（段落 id）+ `location`（`material:<id>`）；图片有像素框/子图定位。
- **边界诚实**：只有图注无图片（如 `Fig. 2`）的对象显式列为 `uncertainties(status=unprovided)`，不伪造。

## 4. 有效性的本地证据

在组织方 mock 案例（C01 机械性能 4 表；C02 折线图 + 1 表；C03 两图 + 三种嵌套表 + 一个仅有图注的 Fig.2）上：
- `parse_case.py` 表格解析全对（表头/行数/首行数值与材料一致）；
- `validate.py` 契约自检 `ok:true`（3/3）；
- `digitize.py` 在 C02 折线图上分出 2 条系列（control/treated），x≈0–40、y≈0–100，指数衰减形态一致。

> 本地 mock 仅用于回归，不代表隐藏案例分数。

## 5. 限制

- 双 y 轴 / 3D / 极坐标 / 热力图不做自动解析；
- 无 OCR 依赖，刻度数字由 Agent 视觉读取；
- 数字化为像素估读，标近似与误差。
