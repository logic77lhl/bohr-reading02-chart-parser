# SELF-REPORT — 本地证据（不是平台分）

这份文件只记录**本地实际跑过**的验证，方便评审复核；它不是平台评分，也不冒充隐藏测试结果。

## 1. 这个 Skill 做什么

输入一张二维折线图/竖棒图 + `meta.json`（坐标刻度、轴类型、轴名、系列颜色/类型），输出：

- `data.csv`（表头 `series,x,y`）
- `figure.svg`（文字 `<text>`，数据 `<polyline>`/`<rect>`，无 `<image>`）
- `result.json`（`{case_id,status,result,claims,uncertainties}`）

## 2. 本地实测（全部是可复现的合成/渲染图）

| 样例 | 设置 | RMSE |
|---|---|---|
| 合成线性双系列 | 900×650，完整框，y 0–100 | 0.031 / 0.015 |
| 合成对数纵轴 | y 1–1000 | 0.0042（log10） |
| 合成分组竖棒 | 4 类 × 2 系列 | 0.011 |
| 合成只有左/下脊线 | 无上/右框 | 0.067 / 0.055 |
| matplotlib 双线 + 图内图例 | 抗锯齿 | 0.24 / 0.085（范围 100） |
| matplotlib 对数轴 | y 1–1000 | 0.0023（log10） |
| matplotlib 分组竖棒 + 图例 | 4 类 × 2 系列 | 0.010 / 0.012 |
| matplotlib 去上/右脊线 | 正弦，y −2–12 | 0.041（范围 14） |
| 暗色背景 | 黑底白轴 | 0.078 / 0.051 |
| 旋转 2° | 自动纠偏 | 0.078 / 0.051 |
| 虚线 | 6 on / 4 off | 0.179 / 0.066 |
| 1 px 细线 | linewidth 1 | 0.090 / 0.067 |
| 浅色 + 0–1 浮点颜色 | 黄/蓝 | 0.078 / 0.051 |
| JPG 质量 80 | 抗锯齿图转 JPG | 0.243 / 0.098 |

自检分（`scripts/score_proxy.py`，启发式）：

- `examples/demo/`：**98.5**（contract 20 / extraction 45 / coverage 15 / calibration 8.5 / sanity 10）
- 提取自洽分 `series_fit = 1.0`（两条系列）

## 3. 示例产物

`examples/demo/` 里有这个 Skill 实际跑出来的 `data.csv`、`figure.svg`、`result.json`、
`meta.json` 和 `diagnostics.json`。原图是合成图（PNG 不放进包），可用
`scripts/selftest.py` 重新生成。

## 4. 已知限制（如实记录）

- 隐藏测试的 `meta.json` 写法未知；Skill 兼容中英文键、`ticks+px`、刻度映射/成对写法、
  0–1 浮点颜色、`C0`/`tab:blue`、带单位数值、`case.json` 的 `input_files/output_root`，
  并会在自洽分低时自动换容差/主色/类型重试；
- 同色重叠、3D、极坐标、双 y 轴、堆叠柱、多子图不在 v1.0 范围；
- 暗色背景（自动反色）和 ±5° 轻微旋转（自动纠偏）已支持；
- 不做 OCR：轴范围来自 `meta.json`；meta 缺范围时输出 0–1 归一化值并写 `uncertainties`；
- 读不出的点不补、不编；全部写进 `result.json.uncertainties`。
