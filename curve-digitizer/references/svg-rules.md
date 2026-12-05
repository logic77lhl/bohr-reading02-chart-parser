# figure.svg 可编辑性检查表

题目对 SVG 的要求只有两条，但都必须做到：

1. **文字可编辑**：标题、轴名、刻度数字、图例文字都是 `<text>`，不是被转成的路径或图片。
2. **数据对象是真实矢量**：曲线是 `<polyline>`/`<path>`，竖棒是 `<rect>`；
   **不能**把原 PNG/JPG 用 `<image>` 或 `data:image` 整体嵌进去。

## 本 Skill 生成的 SVG

| 元素 | 用途 |
|---|---|
| `<svg xmlns=... width height viewBox>` | 根元素，固定 1000×720 |
| `<rect fill="#ffffff">` | 白色背景（矢量矩形，不是图片） |
| `<line>` | 坐标轴、刻度线 |
| `<text>` | 标题、轴名、刻度值、图例 |
| `<polyline>` | 折线（`fill="none"`，带 `stroke`） |
| `<rect>` | 竖棒 |

字体统一写
`font-family="DejaVu Sans, Arial, sans-serif"`，
打开时即使本机没有 DejaVu 也会回退到 Arial，不会变成方框。

## 自检命令

```bash
python scripts/validate.py <输出目录>
```

必须满足：

- `figure.svg` 含 `<text`；
- 不含 `<image` 或 `data:image`；
- 至少有一个 `<polyline>`、`<path>`、`<rect>` 或 `<line>`；
- `data.csv` 表头严格是 `series,x,y`，且至少一行；
- `result.json` 能解析，`status` 在枚举内。

## 手工复核建议

- 用浏览器打开 `figure.svg`，放大后文字仍清晰、可选中；
- 用 Inkscape / Illustrator 打开，图例和刻度文字应能直接改字；
- 如果评审要求“曲线可编辑”，`<polyline>` 的每个点都能拖动；
  若需要更细的编辑粒度，可把 `points` 拆成多个 `<path>` 段（本 Skill 默认不拆）。

## 常见不合格写法（不要用）

```xml
<!-- 错：位图冒充矢量 -->
<image href="data:image/png;base64,..." />

<!-- 错：文字转成了路径，无法改字 -->
<path d="M10 20 L..."/>

<!-- 错：只有一张截图，没有数据对象 -->
<image href="figure.png" />
```

本 Skill 不会生成以上任何一种。
