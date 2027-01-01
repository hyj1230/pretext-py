![](/screenshot_computer.jpg)
![](/demo_editorial_engine.png)  
![](/demo_dragon.jpg)
![](/demo_rich_note.png)

# Pretext-py

> A Python rewrite of [chenglou/pretext](https://github.com/chenglou/pretext) – fast, accurate, and concise text measurement and layout.

> Synced from upstream `main` at commit [`6ed1edd`](https://github.com/chenglou/pretext/commit/6ed1edd294698374ab2fb0d3eb36276527084879) (2026-11-19). 上游同步提交：`6ed1edd`（2026-11-19）。

---

## English

### Overview

**Pretext-py** brings the powerful text layout engine from the original JavaScript library to Python. It excels at precise line breaking, character segmentation, and advanced typographic control, making it ideal for applications that require complex text rendering (e.g., editorial design, dynamic typesetting, and creative coding).

### Installation

Until the package is published to PyPI, install from a clone of this repository:

```sh
pip install -e .              # library only; supply your own measurement backend
pip install -e ".[canvas]"    # library + the default pygame measurement backend
pip install -e ".[demo]"      # demo dependencies
pip install -e ".[test]"      # optional custom-segmenter tests
```

The core library has no required third-party dependencies. Requires Python 3.8 or newer. The optional `unicode-segment` test dependency used by the custom-segmenter tests requires Python 3.12 or newer; on older Pythons `tests/test.py` skips that part. The installed package contains the library only; the demos (in `examples/`), tests (in `tests/`) and their fonts stay in the repository.

### Compatibility

#### Segmentation, `Intl.Segmenter`, and engine data

Line-break opportunities, grapheme clusters and engine rules come from the upstream generated engine data for the Blink, WebKit and Gecko profiles. The port vendors my other library, [`intl-segmenter-py`](https://github.com/hyj1230/intl-segmenter-py), as the Python stand-in for the `Intl.Segmenter` **word** boundaries that upstream's scans read inside Thai, Lao, Khmer and Myanmar runs (and the Tai scripts that Blink and WebKit treat as dictionary runs). That implementation has UAX #29 word boundaries but not ICU's dictionary segmenters, so line breaks inside those scripts can differ from browsers; provide your own `Segmenter.custom_word` implementation if you need exact behavior (see [custom_segmenter.md](./custom_segmenter.md)). Custom locales are not supported.

#### `measureText`

The default implementation uses `pygame` (located in `pretext_py/py_canvas`) and is intentionally kept minimal. For production use, you should replace it with your own measurement function. Refer to [custom_canvas.md](./custom_canvas.md) for guidance.

Changing the canvas backend with `set_custom_canvas()` clears cached measurements; already prepared text keeps the widths recorded when it was prepared.

The engine rules use optional Canvas capabilities such as `letterSpacing`, `fontKerning`, `textRendering` and `actualBoundingBoxLeft`/`actualBoundingBoxRight` on `measureText` results whenever the context provides them. The port uses those capabilities when present and falls back gracefully otherwise; the default pygame context supplies width only, so those kerning, ligature and ink-bounds details are approximate on that backend.

The line-stream APIs take the width before the cursor: `layoutNextLine(prepared, maxWidth, start=None)` and `layoutNextLineRange(prepared, maxWidth, start=None)`. `prepareRichInline()` accepts `{ whiteSpace, wordBreak }`, and its materialized fragments carry source ranges. Graphemes come from the engine data; `Segmenter.custom_word` is the word-segmentation hook.

### Engine profiles

Upstream picks Blink, WebKit or Gecko from `navigator.userAgent`. Python has no navigator, so select the engine explicitly:

```python
from pretext_py import set_engine_profile

set_engine_profile('blink')                        # default: upstream's no-navigator fallback
set_engine_profile('webkit', platform='MacIntel')  # platform affects WebKit Cocoa generic-family names
set_engine_profile('gecko')
```

`set_engine_profile(None)` restores the default Blink profile. `platform=None` mirrors a stand-in navigator without `platform` (treated as Cocoa); an explicit empty string, or `Linux` / `Win32` / `Haiku`, disables WebKit's generic-family naming. Changing the engine drops measurement state and caches; already prepared handles keep their data.

### Tests

The self-contained suite uses a deterministic fake canvas and needs no optional dependencies. It covers prepare/layout/rich-inline invariants, engine-profile selection, line-text caching and custom-canvas behavior:

```sh
python tests/test_adapt.py
```

`python tests/test.py` additionally exercises the optional custom `Intl.Segmenter` **word**-segmentation hook and requires the `unicode-segment` package:

```sh
pip install -e ".[test]"
python tests/test.py
```

If `unicode-segment` is missing, `tests/test.py` skips only that part. Both scripts currently pass.

### Demos

Three examples have been ported so far:

1. **[dragon_fast.py](./examples/dragon_fast.py)** – Due to font constraints and Pygame limitations, some scripts (e.g., Arabic, emoji) may not render perfectly.
2. **[editorial_engine.py](./examples/editorial_engine.py)** – Renders beautifully with impressive visual quality, showcasing the full potential of the layout engine.
3. **[rich_note.py](./examples/rich_note.py)** – A port of the upstream [rich-note demo](https://github.com/chenglou/pretext/blob/main/pages/demos/rich-note.html): text runs, links, code spans, atomic chips, a custom emoji and an image in one rich-inline paragraph. Code spans use the bundled DejaVu Sans Mono font. Drag the width slider to reflow it, use the mouse wheel to scroll, and press Esc to quit. The page uses local fonts, so glyph rendering may differ from the browser.

### License

The port is licensed under AGPL-3.0. Upstream `chenglou/pretext` is MIT; its license and notices are reproduced in [NOTICE.md](./NOTICE.md). See [LICENSE](./LICENSE).

---

## 中文

### 概述

**Pretext-py** 是 [chenglou/pretext](https://github.com/chenglou/pretext) 的 Python 重写版本，专注于快速、精确且简洁的文本测量与排版。它适用于需要复杂文本布局的场景，如编辑设计、动态排版和创意编程。

### 安装

目前尚未发布到 PyPI，请从本仓库克隆后安装：

```sh
pip install -e .              # 仅库；需自行提供测量后端
pip install -e ".[canvas]"    # 库 + 默认的 pygame 测量后端
pip install -e ".[demo]"      # 演示依赖
pip install -e ".[test]"      # 可选的 custom segmenter 测试依赖
```

核心库没有强制的第三方依赖。需要 Python 3.8 或更高版本。自定义 segmenter 测试使用的可选依赖 `unicode-segment` 需要 Python 3.12 或更高版本；在更老的 Python 上，`tests/test.py` 会跳过这一部分。安装包只包含库代码，演示脚本（`examples/`）、测试（`tests/`）与字体保留在仓库中。

### 兼容性

#### 分词、`Intl.Segmenter` 与引擎数据

断行机会、字素簇和引擎规则来自上游生成的 Blink、WebKit、Gecko 引擎数据。本移植内嵌作者的另一个库 [`intl-segmenter-py`](https://github.com/hyj1230/intl-segmenter-py)，作为上游在泰语、老挝语、高棉语和缅甸语词串中（以及 Blink/WebKit 视为词典分词的 Tai 文字串）读取 `Intl.Segmenter` **词边界**时的 Python 替代实现。该实现包含 UAX #29 词边界，但不包含 ICU 的词典分词器，因此这些语言的断行可能与浏览器不同；如果需要精确行为，可以通过 `Segmenter.custom_word` 提供自定义实现（见 [custom_segmenter.md](./custom_segmenter.md)）。目前仍不支持自定义 locales。

#### `measureText`

默认实现位于 `pretext_py/py_canvas`，基于 `pygame` 提供了最简单的测量功能。在实际项目中，建议您替换为自己的测量函数，具体方法请参考 [custom_canvas.md](./custom_canvas.md)。

通过 `set_custom_canvas()` 更换 canvas 后端会清空已缓存的测量结果；已经 `prepare` 过的文本仍保留它准备时记录的宽度。

引擎规则会使用可选的 Canvas 能力，例如 `letterSpacing`、`fontKerning`、`textRendering` 以及 `measureText` 结果中的 `actualBoundingBoxLeft`/`actualBoundingBoxRight`。上下文提供这些能力时，本移植会使用它们；否则会优雅降级。默认的 pygame 上下文只提供宽度，因此这些 kerning、连字和墨迹边界细节在该后端上只是近似值。

行流 API 将宽度参数放在 cursor 之前：`layoutNextLine(prepared, maxWidth, start=None)` 和 `layoutNextLineRange(prepared, maxWidth, start=None)`。`prepareRichInline()` 接受 `{ whiteSpace, wordBreak }`，物化后的 fragment 带有源码区间。字素来自引擎数据；`Segmenter.custom_word` 是词切分的 customization hook。

### 引擎 profile

上游通过 `navigator.userAgent` 选择 Blink、WebKit 或 Gecko。Python 没有 navigator，因此请显式选择引擎：

```python
from pretext_py import set_engine_profile

set_engine_profile('blink')                        # 默认：上游无 navigator 时的 fallback
set_engine_profile('webkit', platform='MacIntel')  # platform 影响 WebKit 的 Cocoa 通用字体名解析
set_engine_profile('gecko')
```

`set_engine_profile(None)` 恢复默认 Blink profile。`platform=None` 等价于没有 `platform` 的替身 navigator（按 Cocoa 处理）；显式的空字符串、`Linux`、`Win32` 或 `Haiku` 会关闭 WebKit 的通用字体名解析。切换引擎会清空测量状态与缓存；已经准备好的 handle 仍保留其数据。

### 测试

自包含测试使用确定性的假 canvas，不需要额外依赖。覆盖 prepare/layout/rich-inline 不变量、engine profile 选择、line-text 缓存与 custom canvas 行为：

```sh
python tests/test_adapt.py
```

`python tests/test.py` 还会验证可选的自定义 `Intl.Segmenter` **词切分** hook，需要 `unicode-segment`：

```sh
pip install -e ".[test]"
python tests/test.py
```

缺少 `unicode-segment` 时，`tests/test.py` 只会跳过该部分。两个测试脚本目前都能通过。

### 示例

目前已移植三个示例：

1. **[dragon_fast.py](./examples/dragon_fast.py)** – 受字体和 Pygame 限制，部分字符（如阿拉伯文、emoji）可能渲染不完美。
2. **[editorial_engine.py](./examples/editorial_engine.py)** – 渲染效果出色，视觉效果极佳，充分展示了排版引擎的能力。
3. **[rich_note.py](./examples/rich_note.py)** – 移植自上游 [rich-note 示例](https://github.com/chenglou/pretext/blob/main/pages/demos/rich-note.html)：同一段 rich-inline 中包含文本 run、链接、代码 span、原子 chip、自定义 emoji 和图片。代码 span 使用仓库内的 DejaVu Sans Mono。拖动宽度滑块可重新排版，滚轮滚动页面，Esc 退出。页面使用本地字体，字形渲染可能与浏览器不同。

### 许可证

本移植使用 AGPL-3.0 许可证。上游 `chenglou/pretext` 使用 MIT 许可证；其许可证文本与声明见 [NOTICE.md](./NOTICE.md)，本项目许可证见 [LICENSE](./LICENSE)。
