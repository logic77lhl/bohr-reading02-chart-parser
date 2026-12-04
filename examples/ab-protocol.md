# A/B 对照协议（可复用模板）

> 用于在**同一图表、同一问题**下比较“基础 Agent”和“加载本 Skill 的 Agent”。
> 平台固定案例的 A/B 由组织方运行；本文件是可复用的本地对照口径。

## 1. 条件

| 项 | A（baseline） | B（skill） |
|---|---|---|
| 输入 | 同一张图 + 同一份表 + 同一 task.md | 同左 |
| Agent/模型 | 同一模型、同一温度/预算 | 同左 |
| 工具 | 只允许通用读图/对话 | 允许运行 `scripts/pipeline.py` |
| 重复 | 3 次 | 3 次 |
| 评分 | 同一评分表 | 同左 |

## 2. 指标

| 维度 | 指标 | 计算 |
|---|---|---|
| 读数准确率 | 数值绝对/相对误差 | 与金标准逐点对表；报 median / max |
| 轴与单位 | 轴类型、刻度、单位正确数 | 逐项 0/1 |
| 元素还原 | 曲线/柱/误差线/峰/图例/子图/比例尺 | 逐项 0/1，算覆盖率 |
| 证据可核验 | 每个数值能否指回像素/表/行 | 有 `x_px/y_px` 或表列定位的比例 |
| 解释可靠性 | 直接可读/推断/无法确定是否分开 | 人工或规则检查 |
| 效率 | 完成时间、手工返工次数 | 记录 wall time 与返工轮数 |

## 3. 评分表（CSV 模板）

```csv
case_id,condition,repeat,value_median_abs_err,value_max_abs_err,axis_correct,unit_correct,series_coverage,errorbar_coverage,peak_coverage,evidence_coverage,interpretation_ok,wall_time_s,rework_count,notes
demo-line,A,1,,,,,,,,,,,,
demo-line,B,1,,,,,,,,,,,,
```

## 4. 判定

- **质量增益**：B 的数值误差中位数更低、元素覆盖更全、证据覆盖更高；
- **效率增益**：B 的 wall time / 返工次数更低；
- **可验证性**：A/B 使用同一输入、同一评分脚本、同一重复次数；
- 任一维度 B 不明显优于 A，不要写成“显著提升”；把边界写进 `uncertainty`。

## 5. 最小复现

```bash
# B 条件
python scripts/pipeline.py --case /input/case.json --work /app/work --out /app/output
python scripts/validate.py /app/output/result.json --case /input/case.json

# A 条件：同一输入，不运行 pipeline，只让 Agent 直接读图并回答；
# 用同一评分表人工/脚本打分。
```
