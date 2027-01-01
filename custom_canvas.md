# 自定义 Canvas 渲染上下文文档

## 概述

`set_custom_canvas` 是 `pretext_py` 库提供的一个全局配置函数，允许您替换默认的 Canvas 渲染上下文实现。通过传入一个类、可调用工厂，或提供 `measureText` 方法的对象，您可以自定义文本测量行为，从而适配不同的渲染后端或测试环境。

---

## 函数签名

```python
set_custom_canvas(canvas=None) -> None
```

### 参数

| 参数 | 类型 | 说明 |
|--------------|--------|----------------------------------------------------------------------|
| `canvas` | `type` / 可调用工厂 / 实现 `measureText` 的对象 / `None` | 无参构造的类或可调用工厂，或直接提供 `measureText` 的对象；传入 `None` 或省略参数表示恢复内置实现。 |

**解析规则**：
- 如果传入的是**带有 `measureText` 的对象实例**（不是类），直接使用该实例，不会再次调用。
- 如果传入的是**类或可调用工厂**，会被无参调用一次，返回值作为测量上下文。
- 如果传入 `None` 或省略参数，恢复内置的 `pygame` 后端。
- 对象至少需要实现 `measureText(text: str) -> dict`，返回包含 `'width'` 键的字典（或可索引对象）。
- 如果实现还包含 `font` 属性，可在 `measureText` 中使用以计算正确的宽度。

### 返回值

`None`（该函数仅为全局配置，无返回值）。

---

## 示例

### 基础示例：自定义文本测量

```python
from pretext_py import set_custom_canvas

# 假设有一个测量宽度的辅助函数
def measureWidth(text: str, font: str) -> float:
    # 自定义测量逻辑，例如基于字体和字符宽度表
    return len(text) * 8.0 # 简化示例

class TestCanvasRenderingContext2D:
    def __init__(self):
        self.font = '' # 可存储当前字体

    def measureText(self, text: str):
        # 必须返回包含 'width' 键的字典
        return {'width': measureWidth(text, self.font)}

# 传类：由库实例化一次
set_custom_canvas(TestCanvasRenderingContext2D)

# 也可以直接传实例
# set_custom_canvas(TestCanvasRenderingContext2D())
```

---

## 重置默认 Canvas

传入 `None`（或省略参数）即可恢复内置 Canvas 实现：

```python
set_custom_canvas(None)
# 或
set_custom_canvas()
```

---

## 运行中切换

- 每次调用 `set_custom_canvas()` 都会清空缓存的测量上下文和按字体缓存的文本宽度，之后新的 `prepare()` 会使用新后端。
- 已经 `prepare` 的对象不会被回溯重算，仍保留准备时记录的宽度。
- `clearCache()` 不会改变当前选择的后端；如需切换后端，请再次调用 `set_custom_canvas()`。

---

## 可选能力

较新的上游引擎规则会查询以下 Canvas 能力；如果您的上下文提供这些属性，移植版会使用它们，否则优雅降级：

- `letterSpacing`（字符串，如 `'2px'`）：字形间距、字形计数与连字处理。
- `fontKerning`（`'auto'` / `'none'`）：空格与假名 kerning 探测。
- `textRendering`：whole-run 上下文使用。
- `measureText` 结果中的 `actualBoundingBoxLeft` / `actualBoundingBoxRight`：用于 Han kerning。
- `lang`：页面语言。

默认的 pygame 上下文只提供 `font` 与 `measureText` 的宽度；因此 kerning、连字、字形计数等细节在该后端上只是近似值。核心断行、engine profile 规则和字素簇仍按上游规则执行。

测量上下文是进程级单例，可通过 `pretext_py.measurement.getMeasureContext()` 取得；在它上面注册的字体（演示脚本就是这样做的）会继续用于后续测量。

---

## 注意事项
1. **接口兼容性**：您的自定义类/对象**必须**实现 `measureText` 方法，否则在需要测量文本宽度时会抛出 `AttributeError`。
2. **返回值格式**：`measureText` 返回的字典必须包含 `'width'` 键，其值为数值类型（`int` 或 `float`）。缺少该键会导致运行时错误。
3. **默认后端**：内置实现基于 `pygame`；在无 pygame 的环境中请注入自定义 canvas，测试套件即使用确定性的假 canvas。
4. **线程安全**：配置是进程级全局状态，切换时应确保没有其他线程正在准备文本。
5. **测量单例**：上下文只创建一次并复用；`set_custom_canvas()` 会丢弃并重新创建它。

---

# Custom Canvas Rendering Context Documentation

## Overview

`set_custom_canvas` is a global configuration function provided by the `pretext_py` library, allowing you to replace the default Canvas rendering context implementation. Pass a class, a callable factory, or an object that provides a `measureText` method to customize text measurement and adapt to different rendering backends or test environments.

---

## Function Signature

```python
set_custom_canvas(canvas=None) -> None
```

### Parameters

| Parameter | Type | Description |
|----------------|--------|-------------|
| `canvas` | `type` / callable factory / object with `measureText` / `None` | A class or factory called once with no arguments, or an object that directly provides `measureText`; pass `None` (or omit the argument) to restore the built-in implementation. |

**Resolution rules**:
- An **object instance with `measureText`** (not a class) is used directly and is not called again.
- A **class or callable factory** is called once with no arguments, and its return value is used as the measurement context.
- `None` or an omitted argument restores the built-in `pygame` backend.
- The object must at least implement `measureText(text: str) -> dict`, returning a dictionary (or indexable object) containing a `'width'` key.
- If your implementation also includes a `font` attribute, you can use it inside `measureText` to compute accurate widths.

### Return Value

`None` (this function is a global configuration, no return value).

---

## Examples

### Basic Example: Custom Text Measurement

```python
from pretext_py import set_custom_canvas

# Assume a helper function for width measurement
def measureWidth(text: str, font: str) -> float:
    # Custom logic, e.g., based on font and character width table
    return len(text) * 8.0 # simplified example

class TestCanvasRenderingContext2D:
    def __init__(self):
        self.font = '' # can store current font

    def measureText(self, text: str):
        # Must return a dict with key 'width'
        return {'width': measureWidth(text, self.font)}

# Pass a class: the library instantiates it once
set_custom_canvas(TestCanvasRenderingContext2D)

# You can also pass an instance directly
# set_custom_canvas(TestCanvasRenderingContext2D())
```

---

## Restoring Default Canvas

Pass `None` (or omit the argument) to restore the built-in Canvas implementation:

```python
set_custom_canvas(None)
# or
set_custom_canvas()
```

---

## Switching at Runtime

- Each call to `set_custom_canvas()` clears the memoized measurement context and cached per-font text widths. New `prepare()` calls use the new backend.
- Text that was already prepared is not recomputed and keeps the widths recorded when it was prepared.
- `clearCache()` does not change the selected backend; call `set_custom_canvas()` again to switch backends.

---

## Optional Capabilities

The newer upstream engine rules ask for the following Canvas capabilities. When your context provides them, the port uses them; otherwise it falls back gracefully:

- `letterSpacing` (a string such as `'2px'`): glyph spacing, glyph counting and ligature handling.
- `fontKerning` (`'auto'` / `'none'`): space and kana kerning probes.
- `textRendering`: used by the whole-run context.
- `actualBoundingBoxLeft` / `actualBoundingBoxRight` on `measureText` results: used for Han kerning.
- `lang`: the page language.

The default pygame context provides only `font` and the width from `measureText`, so kerning, ligatures, glyph counts and ink-bounds details are approximate on that backend. Core line breaking, engine profile rules and grapheme clusters still follow upstream.

The measurement context is a process-wide singleton, accessible through `pretext_py.measurement.getMeasureContext()`; fonts registered on it (as the demos do) stay registered for later measurements.

---

## Important Notes

1. **Interface Compatibility**: Your custom class/object **must** implement `measureText`; otherwise, an `AttributeError` is raised when text width measurement is needed.
2. **Return Format**: The dictionary returned by `measureText` must contain a `'width'` key with a numeric value (`int` or `float`). Missing this key causes runtime errors.
3. **Default Backend**: The built-in implementation uses `pygame`. In environments without pygame, inject a custom canvas; the test suite uses a deterministic fake canvas.
4. **Thread Safety**: The configuration is process-wide global state. Ensure no other thread is preparing text while you switch it.
5. **Measurement Singleton**: The context is created once and reused; `set_custom_canvas()` discards and recreates it.
