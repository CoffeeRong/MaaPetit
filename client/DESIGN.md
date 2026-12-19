# MaaPetit 界面样式

## 组件怎么选

- 普通按钮用 `mp-btn`，主操作叠加 `mp-btn-primary`，次要操作叠加 `mp-btn-ghost`。图标按钮用 `mp-icon-btn`，保留可访问名称。
- 输入框用 `mp-input`，下拉框用 `SelectDropdown`。同一行的按钮和字段使用同一档高度。表单中的多行输入使用 `textarea.mp-input`。
- 图鉴短标签用 `mp-badge` 搭配 `mp-badge-neutral`、`mp-badge-accent` 或 `mp-chip-gold` 等品质色。状态胶囊用 `mp-pill` 搭配 `mp-pill-ok` 等状态。
- 页面负责排列、可用宽度和响应式布局。需要新控件尺寸时先在 `src/maapetit.css` 补齐公共变体。

| 高度 | 按钮 | 输入、下拉 |
| --- | --- | --- |
| 28 | mp-btn-xs | mp-control-xs |
| 32 | mp-btn-sm | mp-control-sm |
| 36 | 默认 | 默认 |
| 40 | mp-control-lg | mp-control-lg |

## 字号、圆角与颜色

`src/index.css` 中的 Tailwind 主题统一声明字号、行高和圆角。以下数值基于 16px 根字号。

| 场景 | 工具类 | 字号 / 行高 |
| --- | --- | --- |
| 紧凑数据标注 | text-micro | 10 / 14 |
| 标签和元数据 | text-caption | 12 / 16 |
| 列表与表格 | text-body | 13 / 18 |
| 常规文字 | text-reading | 14 / 20 |
| 分组标题 | text-heading | 16 / 22 |
| 页面标题 | text-title | 18 / 24 |
| 关键数字 | text-display | 24 / 30 |
| 时钟 | text-clock | 32 / 40 |

圆角从小到大依次为 `rounded-xs`、`rounded-sm`、`rounded-md`、`rounded-panel`、`rounded-lg` 和 `rounded-xl`。圆形图标与胶囊可用 `rounded-full`。

`src/themes/index.ts` 根据明暗模式和强调色派生文字颜色。主按钮和任务勾选框使用 CTA 色对，内置主题通过预设的 `cta` 和 `ctaHover` 保证白色前景的对比度。自定义主题沿用自动对比前景。开关轨道开启时用 `bg-cta-bg`，关闭时用 `bg-switch-off`。

链接用 `text-accent`，强调色实底用 `bg-accent text-on-accent`，悬停时同时切换 `hover:bg-accent-hover hover:text-on-accent-hover`。状态实底也要配对，例如 `bg-warning text-on-warning`。自定义强调色可能很亮，固定白字可能看不清。

## 检查

在 client 下执行 `pnpm test`，检查变量引用、重复定义、控件样式覆盖和主题对比度。
图表、地图和独立悬浮窗可以保留领域配色。修改布局时查看实际页面，尤其是长标签、窄屏工具栏和通过 Portal 打开的弹窗。
