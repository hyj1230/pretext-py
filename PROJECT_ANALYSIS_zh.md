# pretext-py 项目分析报告

> 第 1 批修复已完成，并已同步上游 `main` 提交 `6ed1edd`（2026-11-19）；本文前后文保留为分析与修复记录，见文末「8. 第 1 批修复记录」与「9. 上游 main 同步记录」。

> 分析时间：2027-01-01 · 本地路径：`/home/tiny/deepseek-harness/INS/pretext-py`
> 仓库：<https://github.com/hyj1230/pretext-py>（分支 `main`，最新 release `v0.0.10`）

## 1. 项目概览

| 项目 | 内容 |
| --- | --- |
| 定位 | [chenglou/pretext](https://github.com/chenglou/pretext)（TypeScript 文本排版库）的 Python 重写版 |
| 作者 | hyj1230 |
| 语言 | Python（纯 Python 实现，无编译扩展） |
| 许可证 | **AGPL-3.0**（上游 pretext 为 **MIT**，两者授权不一致） |
| 创建 / 最后提交 | 2026-06-19 / 2027-01-01 |
| 最新版本 | `v0.0.10`（2027-01-01），同步自上游 commit `6ed1edd` |
| 热度 | 4 stars、0 fork、无 issue/PR |
| 仓库体积 | 约 12 MB（其中 `CHSansSC.ttf` 就占 9.0 MB） |
| 上游活跃度 | chenglou/pretext 约 5.1 万 stars，最后推送 2026-11-25；本项目已同步到上游 `main@6ed1edd` |

核心能力：把“文本测量 + 多行折行排版”从浏览器 DOM 中剥离出来，做两阶段处理——`prepare()` 一次性完成规范化、分词、断行规则归并与宽度测量缓存；`layout()` 之后只做纯算术，适合在窗口缩放、虚拟列表、瀑布流等高频场景反复调用。

## 2. 代码结构

```
pretext-py/
├── pretext_py/
│   ├── layout.py          (738 行) 公共 API：prepare/layout/layoutWithLines/layoutNextLine...
│   ├── analysis.py        (1259 行) 空白规范化、分词、CJK 断行规则、URL/数字/无空格词合并
│   ├── line_break.py      (1033 行) 行长计算、光标推进、tab 位、letter-spacing、快速路径
│   ├── measurement.py     (201 行)  canvas 测量缓存、engine profile、emoji 修正
│   ├── line_text.py       (90 行)   按光标区间还原行文本（软连字符等）
│   ├── bidi.py            (167 行)   简化 UBA 双向文本 level 计算（近似实现）
│   ├── rich_inline.py     (390 行)   混排字体/原子的行内流式排版
│   ├── py_canvas.py       (180 行)   默认 pygame 测量后端、CSS font 解析、字体注册表
│   ├── intl_segmenter_py/ (1317 行)  内嵌的 intl-segmenter-py 实现
│   ├── layout_test.py     (1629 行)  不变量测试（281 个 assert，6 个测试函数）
│   └── test_intl_segmenter/ (2520 行) 内嵌的 Unicode 标准测试数据
├── dragon_fast.py         (1027 行) 交互式“龙”演示（pygame + numpy）
├── editorial_engine.py    (662 行)   杂志排版演示，绕图片/槽位流式排版（pygame + numpy + Pillow）
├── custom_canvas_pg_font.py (149 行) 基于 pygame.font 的备用测量上下文（含字体注册）
├── custom_canvas.md / custom_segmenter.md   插件式扩展文档
├── test_adapt.py / test.py  测试入口
└── CHSansSC.ttf / Inter.ttf / Domitian-*.otf  演示字体
```

规模：包内生产代码约 5,000 行（不含测试与内嵌 segmenter），测试/数据约 4,100 行，演示约 1,700 行。

## 3. 架构与算法

### 3.1 两阶段设计

1. **prepare 阶段**（每个文本块、每个字体只需一次）
   - 空白规范化（`white-space: normal` / `pre-wrap` 两种模式）；
   - 用内嵌的 `Intl.Segmenter` 复制品做词/字素切分；
   - 合并标点、"better." 之类尾部标点与单词；CJK 按字素拆分；
   - URL、数字串、无空格语言词链等按规则合并；
   - 通过测量上下文测出每个 segment 的宽度并缓存；
   - 预计算长词的逐字素宽度，用于 `overflow-wrap: break-word`；
   - 可选生成 bidi 的 segment 级别，供渲染方使用。
2. **layout 阶段**（仅做算术）
   - `layout()` 只返回 `{lineCount, height}`，是 resize 热路径；
   - `layoutWithLines()` 额外返回每行文本与起止光标；
   - `layoutNextLine()` / `layoutNextLineRange()` 支持“逐行、宽度动态变化”的绕排；
   - `walkLineRanges()` / `measureLineStats()` / `measureNaturalWidth()` 提供不生成字符串的几何统计。

### 3.2 公开 API

- 文本块高度：`prepare`、`layout`
- 行级排版/渲染：`prepareWithSegments`、`layoutWithLines`、`walkLineRanges`、`measureLineStats`、`measureNaturalWidth`、`layoutNextLine`、`layoutNextLineRange`、`materializeLineRange`
- 行内混排：`prepareRichInline`、`layoutNextRichInlineLineRange`、`walkRichInlineLineRanges`、`materializeRichInlineLineRange`、`measureRichInlineStats`
- 其他：`clearCache`、`setLocale`、`set_custom_canvas`

选项包括 `{whiteSpace: 'pre-wrap'}`、`{wordBreak: 'keep-all'}`、`{letterSpacing: n}`，覆盖了 CSS 中文断行、保留空白、字距等行为。

### 3.3 多语言与排版细节

- **CJK**：按字素断行，内置“禁则”处理（行首/行尾禁用标点 `kinsokuStart/kinsokuEnd`）、`keep-all` 合并、CJK 与拉丁/数字混排的边界规则。
- **其它脚本**：对阿拉伯语、缅甸语、泰语等有专门逻辑（如无空格词连接、缅甸语 medial glue、阿拉伯脚本判断）。
- **双向文本**：`bidi.py` 移植自 pdf.js 的简化 UBA，仅用于为富文本渲染提供 `segLevels` 元数据，**不参与断行**；注释也说明是近似实现。
- **空白/换行**：行尾悬挂空白（hanging whitespace）、`pre-wrap` 下保留 tab 与硬换行、每 8 个空格宽一个 tab stop、软连字符断行并计入宽度、零宽断行点。
- **字距**：`letterSpacing` 会在 segment/行末/行首参与不同贡献计算，且有专门缓存键。

### 3.4 测量后端

- 默认 `py_canvas.Context` 使用 `pygame.freetype.Font.get_rect(text, size)` 返回宽度；
- 通过 `set_custom_canvas(类)` 可注入自己的 `measureText(text) -> {'width': number}` 实现（测试里就用确定性的假 canvas）；
- 字体注册表支持 family → 常规/粗体/斜体文件映射，缺失变体时用 `STYLE_STRONG`/`STYLE_OBLIQUE` 合成；
- `measurement.py` 有按字体缓存 segment 宽度、emoji 修正（当前恒为 0）、engine profile 等。

## 4. 实测结果

环境：Python 3.13.5，Linux；使用测试自带的确定性假 canvas（本机未安装 pygame）。

- `python3 test_adapt.py`：**通过**，退出码 0，124 行输出（含 9 行内嵌测试模块导入时打印），约 1.66 秒。
- `python3 test.py`：**无法运行**，在 `from unicode_segment import ...` 处 `ModuleNotFoundError`。该测试用于验证可选的自定义 segmenter，但仓库没有 `requirements.txt` 声明这个依赖。
- `compileall` 编译检查全部通过。

基准（4,280 字符，320px 宽，折成 131 行）：

| 操作 | 实测 |
| --- | --- |
| `prepare`（假 canvas） | 约 57 ms |
| `layout` 热路径 | 约 0.70 ms/次（≈5.4 µs/行） |
| `layoutWithLines` | 约 2.1 ms/次 |
| `measureLineStats` | 约 0.73 ms/次 |

结论：`layout` 确实是“只做算术”的轻量路径，但成本与行数/segment 数成正比，不是常数时间；源码头部注释中（源自上游）的 `0.0002ms/文本块` 对应极短文本块，不宜外推。

## 5. 工程质量评估

### 优点

- **测试套件扎实**：`test_adapt.py` 一次运行输出 115 个用例标签（测试文件内共 281 个 `assert`，其中四组不变量实际执行约 278 个），覆盖 prepare 不变量、measurement 缓存、rich inline、流式 `layoutNextLine` 与批量 `layoutWithLines` 的一致性、pre-wrap/tab/软连字符、CJK 混合等。CI 通过 matrix 的 `repetition: [1,2,3,4]` 让每个 Python 版本把同一套测试跑 4 遍（该变量在步骤中未被引用，实际是 4 个重复 job），有助于发现哈希顺序等非确定性。
- **API 分层清晰**：热路径 `layout()` 与带行文本的 API 分离，注释明确解释了为什么不合并。
- **自包含**：`intl_segmenter_py` 直接内嵌，免安装依赖；测试也用假 canvas，无需图形环境即可运行 core。
- **对浏览器排版行为的还原较细**：标点合并、悬挂空白、CJK 禁则、keep-all、overflow-wrap、软连字符、URL/数字合并等。
- **代码注释质量不错**：关键规则解释了“为什么”，双语注释对中文读者友好。

### 问题与风险

1. **许可证差异**：上游 pretext 是 MIT，本移植版是 AGPL-3.0。若用于闭源/网络服务，AGPL 的网络使用条款会带来显著不同义务，选型前必须确认。
2. **相对上游已过时**：同步基线是上游 `ac49b09`（2026-08）。上游此后新增了 Blink/Gecko/WebKit 各自的断行 profile、Han 字距（`han-kerning.ts`）、更全的 engine 数据等；本项目的 `getEngineProfile()` 甚至把浏览器检测写死成 `navigator = None`，Safari/Chromium 分支是**不可达死代码**，因此“不同浏览器准确度自适应”的能力实际缺失。
3. **emoji 修正恒为 0**：`getEmojiCorrection()` 直接返回 0（注释“没有 DOM，无法修正”）。在 macOS 小字号下，canvas 测得的 emoji 宽度与 DOM 真实宽度存在已知偏差，本项目未校准，可能造成折行与浏览器不一致。
4. **文档与实际行为不符**：
   - README 称“仅有两个测试失败”，但 `test_adapt.py` 当前全部通过；真正会失败的是 `test.py`（缺可选依赖 `unicode-segment`）。
   - `custom_canvas.md` 说 `set_custom_canvas(None)` 可恢复内置 canvas，实测会抛 `TypeError: 'NoneType' object is not callable`（全局开关已置位而实现为 `None`）。已在本机复现。
5. **无法作为包安装**：没有 `pyproject.toml`/`setup.py`/`requirements.txt`，只能从仓库根目录 `import`；CI 里的 `if [ -f requirements.txt ]` 永远不生效。没有类型标注、无 `py.typed`。
6. **全局可变状态**：canvas、segmenter、各类缓存都是模块级全局，字体缓存还是无界字典。多线程、多字体/多租户场景需要额外隔离；长期运行时内存可能持续增长。
7. **默认测量后端依赖 pygame 且粗糙**：`py_canvas` 只取第一个 font family，不做 fallback；`pt` 当 `px` 处理；line-height 被忽略；`pygame.freetype.init()` 每次取字体都调用；字体注册与解析逻辑在 `custom_canvas_pg_font.py` 中重复了一份。
8. **bidi 是近似实现**：不处理显式嵌入/覆盖控制符，也未实现完整的 L1 等规则；不能把它当成完整的 UAX #9 实现。作者也标注了它不参与断行。
9. **体量与维护**：9 MB 字体直接入库；内嵌 `intl_segmenter_py` 与作者独立仓库容易版本漂移；CI 用的是 `setup-python@v3` 且矩阵未覆盖 Python 3.13（本机 3.13.5 实测通过）。
10. **性能定位需客观**：Python 实现受解释器开销限制，且测试用的假 canvas 测量成本远低于真实字体渲染；真实 `prepare` 往往更慢，适合“一次 prepare、多次 layout”的模式，而不适合每个文本块每次重排都重新 prepare。

## 6. 与上游功能对照（简）

| 上游特性 | 本移植版 |
| --- | --- |
| prepare/layout、行级 API、rich-inline | ✅ 已移植 |
| white-space normal/pre-wrap、keep-all、letter-spacing | ✅ |
| 软连字符、零宽断行、硬换行、tab | ✅ |
| 简化 bidi 元数据 | ✅（近似） |
| Blink/Gecko/WebKit 浏览器差异 profile | ❌（死代码占位） |
| Han 字距、更多上游生成数据 | ❌ |
| DOM/Canvas/SVG 渲染器与完整 demo 集 | ❌（仅 2 个 pygame demo） |
| npm 发布/打包 | ❌（无 Python 打包） |

## 7. 使用建议

- **想直接复用**：把 `pretext_py/` 作为源码目录加入项目，或自行补 `pyproject.toml`；务必先确认 AGPL-3.0 是否可接受。
- **用于自定义渲染/引擎**：通过 `set_custom_canvas` 注入自己的 `measureText`，用 `prepareWithSegments` + `layoutWithLines`/`layoutNextLine` 获取行文本与光标；`segLevels` 可用于 RTL 渲染但需自行做完整 UBA 校正。
- **追求高精度**：关注 upstream 的新 engine profile；本移植版目前在 Chromium 类行为上做了硬编码，且没有真实的浏览器自适应，跨浏览器一致性需要额外验证。
- **测试/二次开发**：优先跑 `python3 test_adapt.py`；要跑 `test.py` 先安装 `unicode-segment`；`pygame`、`numpy`、`Pillow` 只对两个 demo 必需，核心库与测试不依赖它们。
- **修复成本低的改进**：修 `set_custom_canvas(None)`、同步 README、补打包文件与依赖声明、把引擎 profile 的死代码变成可配置项、给缓存加清理/上限。

## 附：本地复现命令

```bash
cd /home/tiny/deepseek-harness/INS/pretext-py
python3 test_adapt.py          # 核心不变量测试，已通过
python3 test.py                # 需要 pip install unicode-segment
# 演示（需 pygame/numpy/Pillow）：
# python3 editorial_engine.py
# python3 dragon_fast.py
```

## 8. 第 1 批修复记录（2027-01-01）

已修复：

- **行文本缓存生命周期**：从全局 `id(prepared)` 字典改为挂在 `PreparedText`（`dict` 子类）上的私有缓存，并用代数（generation）使 `clearCache()` 能失效旧缓存；缓存随 `prepared` 对象释放。上游同步基线使用 `WeakMap`，修复后的生命周期语义与上游一致。新增回归测试；6000 轮窄宽度交替文本不再出现旧文本串入。
- **`set_custom_canvas`**：支持类、可调用工厂、实例以及 `None`（或省略参数）；补齐文档中的重置语义；每次切换会清空 measurement 上下文与字宽缓存。新增测试。
- **测试与 CI**：`test.py` 对缺失的可选 `unicode-segment` 优雅跳过；安装该包后完整测试通过。CI 增加 Python 3.13、升级 `setup-python`，并在安装 `.[test]` 后运行两个测试脚本。
- **打包**：新增 `pyproject.toml`（核心零依赖，提供 `canvas`/`demo`/`test` extras）。已通过 wheel/sdist 构建、全新 venv 安装 wheel 并运行最小排版用例验证。为避免 PEP 621 `license` 字段与 Python 3.8/setuptools 的兼容问题，未声明 license 元数据；`LICENSE` 随包分发，README 已注明 AGPL-3.0。
- **文档**：更新 README、`custom_canvas.md`、`custom_segmenter.md`。

验证：`test_adapt.py` 与 `test.py`（安装 `unicode-segment`）均通过；默认假 canvas 下，修复前后 133 组文本/宽度/选项的布局基线输出完全一致。

仍待后续批次：第三方许可声明、engine profile 可配置化、emoji 校准注入、缓存上限、字体解析去重、demo 环境验证、上游同步、线程安全、完整 UBA。

## 9. 上游 `main` 同步记录（2027-01-01）

已将引擎同步到 `chenglou/pretext` 最新 `main` 提交 `6ed1edd294698374ab2fb0d3eb36276527084879`（2026-11-19），README 中已标明该 ref。

- 移植了最新版 `analysis`、`line-breaks`、`gecko-line-breaks`、`graphemes`、`han-kerning`、`prepare`、`line-break`、`line-text`、`measurement`、`layout`、`rich-inline`，以及生成的 engine/WebKit 引擎数据和 Unicode 17 属性表。
- 新增 `set_engine_profile('blink' | 'webkit' | 'gecko', platform=...)` 作为 Python 无 `navigator` 时的显式引擎选择；默认与上游无 `navigator` fallback 一致（Blink）。
- 跟随上游移除了 `bidi.py`、`bidi_data.py` 与 `segLevels` 输出；原有 bidi 元数据测试已相应移除。
- 字素簇改由上游 engine grapheme 表实现；`custom_grapheme` 已删除，`intl_segmenter_py` 仅保留为 `Intl.Segmenter` 复杂脚本词边界的 Python 替代（`custom_word` 仍保留）。已知限制：内嵌 Segmenter 没有 ICU 词典，泰语、老挝语、高棉语、缅甸语的词边界/断行可能与浏览器不同。
- 保留了原有测试套件并适配到新 API，新增 engine profile、rich-inline 选项/source range 等回归检查。
- 验证：`test_adapt.py` 与 `test.py`（含/不含 `unicode-segment`）均通过；与上游 fake-canvas 参考实现做了公开 API 差分：33 个精选用例 × 3 引擎、80 个随机用例 × 3 引擎、15 个 rich-inline 用例 × 3 引擎均为 0 差异（仅排除已知的词典分词脚本）；各子模块也有上游差分验证。
- 许可证：新增 `NOTICE.md`，保留上游 MIT 许可证及其第三方声明；README 和 `custom_canvas.md` 补充了同步说明、engine profile 用法与 Canvas 可选能力降级说明。
- Python 后端缓存：上游 `measurement.py` 的 `MAX_CACHED_SEGMENTS` 上限保持不变；新增共享 `font_parsing.py`（预编译 font shorthand 正则、256 项 LRU），默认与示例 `FontRegistry` 增加 fallback/加载缓存和 64 项 LRU，`pygame_init` 只初始化一次，示例自定义 canvas 复用共享解析器。未修改上游继承的引擎文件。

仍待后续：emoji/DOM 宽度校准、演示程序实机验证、线程安全、完整 UBA 实现，以及上游 215 个 TS 测试/harness 的全量移植（本次保留并适配了原有测试，未整文件翻译上游测试）。
