# Demo artifacts (synthetic, not a hidden test case)

This directory shows one **end-to-end run** of the Skill:

| 文件 | 说明 |
|---|---|
| `meta.json` | 一个合成的 meta：x 0–10，y 0–100，两条系列 A/B |
| `data.csv` | 由 `digitize.py` 恢复出的数据（表头 `series,x,y`） |
| `figure.svg` | 重绘的矢量图（文字是 `<text>`，曲线是 `<polyline>`，无位图） |
| `result.json` | 平台统一契约（含 `status/result/claims/uncertainties`） |
| `diagnostics.json` | 检测证据（绘图区、轴、每系列 fit/容差） |

## 输入图

原图是 900×650 的合成双系列折线图，坐标框 (120,60)–(760,560)，
两条线分别是 `y = 10 + 8x` 和 `y = 90 − 6x`。**PNG 不放进包里**（提交只收文本），
可以用包内的 `scripts/selftest.py` 重新生成同款图：

```bash
python scripts/selftest.py          # 会生成临时图并跑完整回归
```

## 复现

```bash
python digitize.py <任意符合 meta 的图> meta.json out/
python scripts/validate.py examples/demo
python scripts/score_proxy.py examples/demo
```

`validate.py` 应输出 `"ok": true`；`score_proxy.py` 这里实测 **98.5**
（contract 20 / extraction 45 / coverage 15 / calibration 8.5 / sanity 10）。

## 说明

这是**本地可控样例**，不是隐藏测试集，也不代表平台分数。
它只用来证明：给定输入和 meta，Skill 能稳定产出题面要求的三件套。
