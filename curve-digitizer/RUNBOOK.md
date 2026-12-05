# RUNBOOK — 给执行任务的 AI 的最短路径

## 0. 先看输入

```bash
ls -la /input
```

## 1. 一键运行（自动找图片和 meta.json）

```bash
python digitize.py
```

脚本会依次尝试：

1. `/input/case.json`（读 `input_files` / `output_root`，兼容 organizer-local-v1 写法）；
2. 扫描 `/input` 下的第一张图片和第一个 `*meta*.json`；
3. 都找不到才报错。

输出写到 `/app/output`（或 `case.json` 的 `output_root`）。

## 2. 自动找不到时，显式指定

```bash
python digitize.py /input/xxx.png /input/meta.json /app/output
```

## 3. 校验（必须通过）

```bash
python scripts/validate.py /app/output
```

看到 `"ok": true` 才算完成。它检查：

- `data.csv` 表头严格是 `series,x,y`，且至少一行；
- `figure.svg` 含 `<text>`，不含 `<image>` / `data:image`；
- `result.json` 能解析，`status` 在枚举内。

可选：看本地自检分（不是平台分）：

```bash
python scripts/score_proxy.py /app/output
```

它会给出 `contract / extraction / coverage / calibration / sanity` 五项明细；
如果 `extraction` 很低，优先查颜色/容差/绘图区；如果 `contract` 低，查文件与 SVG。

## 4. 某系列为空 / 置信度低时

看 `/app/output/diagnostics.json` 里的 `series`、`confidence`、`uncertainties`，然后：

| 症状 | 处理 |
|---|---|
| 颜色不对 | `--color 名称=#hex`（可重复） |
| 绘图区偏了 | `--plot-box x0,y0,x1,y1` |
| 刻度位置不准 | `--xticks "值:像素,..." --yticks "值:像素,..."` |
| 抗锯齿/压缩 | `--tol 90` |
| 颜色太浅 | `--tol 40` |
| 图像轻微旋转/扫描 | `--deskew auto`（默认已开） |
| 暗色背景 | 自动处理，无需参数 |

## 5. 硬性要求（不要违反）

- `data.csv` 表头必须是 `series,x,y`；
- `figure.svg` 的文字必须是 `<text>`，数据对象必须是 `<polyline>` / `<rect>`，**不能** `<image>`；
- `result.json` 必须是 `{case_id, status, result, claims, uncertainties}`；
- 读不出的点写进 `uncertainties`，**不要补点、不要编数据**。
