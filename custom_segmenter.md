# 自定义 Intl.Segmenter

## 概述

`Segmenter.custom_word` 是类级别的可替换属性，允许您为 `Segmenter` 实例提供自定义的词（word）分段逻辑，替代默认的 UAX #29 词边界实现。

`Segmenter` 只暴露 `custom_word` 这一个可替换 hook；`prepare()`/`layout()` 的字素簇与断行规则来自 `pretext_py/graphemes.py` 和引擎数据，不经过 `Segmenter`。`Segmenter` 自身的默认 grapheme 分段仍可用于一般用途，但排版引擎不调用它。

> **与排版引擎的关系**：上游断行扫描在泰语、老挝语、高棉语和缅甸语词串中（以及 Blink/WebKit 视为词典分词的 Tai 文字串）读取 `Intl.Segmenter` 词边界，本移植用内嵌 `Segmenter` 替代。该内嵌实现只有 UAX #29 词边界，没有 ICU 词典，因此这些语言的断行可能与浏览器不同；可用 `custom_word` 提供自己的词切分。

---

## `Segmenter.custom_word`

### 作用
覆盖默认的单词分段算法。当设置该属性后，所有 `Segmenter` 实例（`granularity: 'word'`）将使用您提供的函数来分割字符串。

### 函数签名
```python
custom_word(input_str: str, locale: str, options: dict) -> Iterable[Union[str, Tuple[str, Optional[bool]]]]
```

#### 参数
| 参数       | 类型   | 说明                                                                 |
|-----------|--------|----------------------------------------------------------------------|
| `input_str` | `str`  | 需要分割的原始字符串。                                                |
| `locale`    | `str`  | 创建 `Segmenter` 时传入的语言环境。                                  |
| `options`   | `dict` | 创建 `Segmenter` 时传入的选项对象。                                   |

#### 返回值
一个 **可迭代对象**，每个元素可以是：
- **`str`** ：仅提供分段文本。`isWordLike` 属性将由内部函数 `is_word_like()` 自动判断。
- **`Tuple[str, Optional[bool]]`** ：形式为 `(segment, is_word_like)`，其中 `is_word_like` 为布尔值或 `None`。若为 `None`，则同样使用 `is_word_like(segment)` 计算。

`isWordLike` 表示该段是否应被视为“像单词”（例如用于区分单词、空格、标点）。

### 示例
```python
from pretext_py import Segmenter
from typing import Iterable, Tuple

def my_word_split(text: str, locale: str, options: dict) -> Iterable[Tuple[str, bool]]:
    # 按空格分割，并标记每个段为“像单词”（除了纯空格段）
    for part in text.split(' '):
        if part == '':
            yield (' ', False)   # 空格段，不是单词
        else:
            yield (part, True)

Segmenter.custom_word = my_word_split

segmenter = Segmenter('en', {'granularity': 'word'})
segments = segmenter.segment("Hello world!")
for s in segments:
    print(s['segment'], s['isWordLike'])
# 输出:
# Hello True
#   False
# world! True
```

---

## 重置自定义函数

将属性设为 `None` 即可恢复默认行为：
```python
Segmenter.custom_word = None
```

---

## 注意事项

1. **类级别作用域**：`custom_word` 属于 `Segmenter` 类本身，修改后会影响**所有**实例（包括已创建和将来创建的）。
2. **性能**：自定义函数每次调用 `segment()` 或 `containing()` 时都会被执行。对长字符串请确保高效实现。
3. **测试依赖**：`tests/test.py` 中的自定义 `custom_word` 示例依赖 `unicode-segment`（Python >= 3.12）；可通过 `pip install -e ".[test]"` 安装，未安装时该部分会被跳过。
4. **已准备的 handle**：修改 `custom_word` 不会重算已经 `prepare` 的文本；如需采用新的词边界，请重新 `prepare`。

---

# Custom Intl.Segmenter

## Overview

`Segmenter.custom_word` is a class-level replaceable attribute that lets you provide custom word segmentation logic for `Segmenter` instances, replacing the default UAX #29 word-boundary implementation.

`Segmenter` exposes only `custom_word` as a replaceable hook; `prepare()`/`layout()` take grapheme clusters and break rules from `pretext_py/graphemes.py` and the generated engine data, not from `Segmenter`. `Segmenter` still supports default grapheme segmentation as a general-purpose utility, but the layout engine does not call it.

> **Relation to the layout engine**: Upstream's scans read `Intl.Segmenter` word boundaries inside Thai, Lao, Khmer and Myanmar runs (and the Tai scripts Blink/WebKit treat as dictionary runs); this port substitutes the embedded `Segmenter`. That implementation implements UAX #29 word boundaries but not ICU's dictionaries, so breaks in those scripts may differ from browsers; supply your own word segmentation through `custom_word` if needed.

---

## `Segmenter.custom_word`

### Purpose
Overrides the default word segmentation algorithm. When set, all `Segmenter` instances (with `granularity: 'word'`) will use your provided function.

### Function Signature
```python
custom_word(input_str: str, locale: str, options: dict) -> Iterable[Union[str, Tuple[str, Optional[bool]]]]
```

#### Parameters
| Parameter | Type   | Description |
|-----------|--------|-------------|
| `input_str` | `str`  | The raw string to be segmented. |
| `locale`    | `str`  | The locale passed when creating the `Segmenter`. |
| `options`   | `dict` | The options object passed when creating the `Segmenter`. |

#### Return Value
An **iterable** where each element can be:
- **`str`** : Only the segmented text. The `isWordLike` property will be automatically determined by the internal `is_word_like()` function.
- **`Tuple[str, Optional[bool]]`** : Form `(segment, is_word_like)`, where `is_word_like` is a boolean or `None`. If `None`, `is_word_like(segment)` is used to compute the value.

`isWordLike` indicates whether the segment should be considered "word-like" (e.g., to distinguish words from spaces, punctuation).

### Example
```python
from pretext_py import Segmenter
from typing import Iterable, Tuple

def my_word_split(text: str, locale: str, options: dict) -> Iterable[Tuple[str, bool]]:
    # Split by spaces, marking non-space parts as word-like
    for part in text.split(' '):
        if part == '':
            yield (' ', False)   # space segment, not word-like
        else:
            yield (part, True)

Segmenter.custom_word = my_word_split

segmenter = Segmenter('en', {'granularity': 'word'})
segments = segmenter.segment("Hello world!")
for s in segments:
    print(s['segment'], s['isWordLike'])
# Output:
# Hello True
#   False
# world! True
```

---

## Resetting Custom Functions

Set the attribute to `None` to restore default behavior:
```python
Segmenter.custom_word = None
```

---

## Important Notes

1. **Class-level scope**: `custom_word` belongs to the `Segmenter` class itself. Modifying it affects **all** instances (both already created and future ones).
2. **Performance**: The custom function is executed every time `segment()` or `containing()` is called. Ensure efficient implementation for long strings.
3. **Test dependency**: The custom `custom_word` example in `tests/test.py` depends on `unicode-segment` (Python >= 3.12); install it with `pip install -e ".[test]"`. That part is skipped when the package is missing.
4. **Prepared handles**: Changing `custom_word` does not recompute already prepared text; prepare the text again to use the new word boundaries.
