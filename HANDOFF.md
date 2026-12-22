# 墨滞 B 线交接

版本：`0.1.0`（B 线规则基线，输入字段按 A 线本次确认更新；输出合同版本 `1`）

## 已完成

- `mozhi.py` 提供标准库实现：停顿事件规则、`features.csv`、`stalls.json`、`weights.json`、提示生成、端侧可解释推理和统一校验入口。
- 四类 `kind` 固定为 `卡点`、`正常思考`、`走神或离开`、`翻找资料`。
- 提供脱敏合成数据自动测试，覆盖扁平点、无 meta、meta/end 行、别名、跨笔停顿、相对毫秒时间、缺页回退、擦除、正常续写、离开、翻找资料、跨页、跨题、空窗、长停顿、提示证据、权重推理和按人分组划分。
- 产品正式名称为「墨滞」。没有修改 Android/App 端代码；真实 JSONL 原文件未修改、复制、打印点位内容或加入本次提交，仅对其做程序化结构/时间汇总并生成临时输出。

## 尚未联调

未与 Android/App 端联调。已按 A 线确认的字段适配现有采集样本；PDF 页面加载与页坐标系、擦除、翻页、跳题、主动求助按钮等仍待 A 线实现并约定事件格式。现有数据缺少这些字段，因此不能据此验证完整的卡点/翻找资料分类。

## 已确认的输入字段与真实样本检查

- `meta` 使用 `canvasW/canvasH`（画布像素）、`densityDpi`、`device`、`startedAt`；算法将 meta 行视为会话元数据而不当作点或停顿。
- 点行是扁平对象，不要求 `type: "point"`：`s` 为会话内唯一笔画序号，`n` 为笔内点序号，`t` 为距首次落笔的毫秒数，`x/y` 为画布坐标，`p/tilt/tool` 为压感/倾角/笔工具字段。解析器按 `t` 计算时间差，不用 `startedAt` 改写相对时间。
- 笔画结束行 `{"s": ..., "end": ...}` 被明确排除在采样点之外；停顿仍按排序后相邻点的 `t` 差计算，且只生成非重叠相邻点间隔样本。
- 仓库内现有样本 `data/20261222_003430.jsonl` 经程序化汇总：1 个 meta、1,296 个扁平点、15 个 end 行、15 个不同 `s`；点行 `t` 从 0 至 8,079 ms，输入顺序单调；1,295 个相邻点间隔的最大值为 421 ms，跨 `s` 的间隔有 14 个，全部 15 个 end 时间都与相应笔画末点相符。该样本没有页字段（1,296 点均缺失），也没有可用的擦除、翻页、跳题、求助或触摸行为字段。
- 用该真实样本实际运行 `stalls`/`features` 生成和契约校验，输出仅存临时目录、未提交；由于最大间隔仅 421 ms（低于本基线 2,000 ms 候选阈值），生成 0 条停顿，`stalls.json` 是空数组，`features.csv` 只有固定表头。真实样本因此验证了扁平格式、相对毫秒时间、跨笔边界解析、`end` 排除与缺页 `-1` 处理，但**没有**验证真实停顿分类、停顿前后窗、跨页/跨题、长时间离开或行为事件规则。
- 样本只有约 8 秒的点时间跨度，无法由此评估报点率总体分布或任何分类模型效果；下述阈值和规则命中测试使用合成脱敏输入。未输出 meta 的设备、画布尺寸、坐标、压力或倾角具体值。

## 输入与输出契约

### 输入 `events.jsonl`

- UTF-8 JSONL，每行一个对象；点和行为事件使用 `t` 记录会话相对时间，单位为整数毫秒。处理时按 `t` 稳定排序。`meta` 行及 `end` 结束行不作为采样点或行为事件；`startedAt` 是 wall-clock 元数据，不覆盖会话相对 `t`。
- 笔迹点支持 A 线确认的扁平 `s/n/t/x/y/p/tilt/tool` 形态，不要求 `type: "point"`；仍兼容带 `type: "point"` 或 `type: "stroke_point"` 的记录。`page`、`page_index` 或 `pageNo` 表示页；`question`、`question_id` 或 `qid` 表示题目。
- 行为事件使用 `type` 或 `event` 与 `t`。基线事件名：`erase`、`back`、`page_back`、`jump_question`、`question_change`、`help`、`scroll`、`page`、`page_change`、`touch`。`erase` 的 `s`/`stroke_id` 用于去重擦除笔画；无笔画标识时每条擦除事件按一笔计。可识别 `eraser`、`undo`、`question_jump`、`request_help` 等别名。
- 暂不解释未知事件语义；有 `t` 的未知行按非笔迹行为事件保留，但不会触发分类条件。参与者身份字段不需要输入，也不会写入输出。

### 停顿事件与规则优先级

- 一个样本是一对相邻、按时间排序的笔迹点之间的静默间隔，不使用滑动/重叠固定窗；仅间隔 `>= 2,000 ms` 才生成样本（候选检测阈值仍是本版假设，待 A 线联调确认）。
- 每个样本的时间窗为停顿前 10 秒、停顿期、停顿结束后 30 秒。输出 `t` 是停顿开始时间，全部时间值为会话相对毫秒。
- 优先级：停顿期有滚动/切页，或前后点跨页/跨题且期间无笔迹，标为 `翻找资料`；否则停顿 `> 60,000 ms` 且无 `touch` 标为 `走神或离开`；否则停顿 `> 8,000 ms` 且停顿后 30 秒内擦除至少 3 笔、回翻、跳题或求助，标为 `卡点`；否则停顿后有同页同题续写、可计算速度中至少一半不超过 1,500 px/s，且没有上述卡点信号，标为 `正常思考`。未命中以上情况的候选停顿回退到 `走神或离开`，置信度 `0.4`；规则命中置信度是固定规则分，不是校准概率。
- `features.csv` 的列序固定为 `event_id,t,page,kind`，其后依次为：
  `pause_duration_ms,pre_point_count,post_point_count,pre_stroke_count,post_stroke_count,pre_speed_mean_px_s,post_speed_mean_px_s,pre_pressure_mean,post_pressure_mean,pre_tilt_mean,post_tilt_mean,post_erase_stroke_count,post_back_count,pause_page_change_count,pause_scroll_count,post_question_jump_count,post_help_count,pause_touch_count,post_continuation_ratio,cross_context_post_point_count`。
- `event_id` 是本文件内从 0 开始的事件序号。缺失或不可计算数值统一为 `-1`；可确认没有事件/点位的计数为 `0`。跨页/跨题的后窗点位单独计入 `cross_context_post_point_count`，不混入锚定上下文的普通后窗特征。
- `stalls.json` 是 JSON 数组，每项字段严格只有 `t`、`page`、`conf`、`kind`；`page` 缺失时为 `-1`，`conf` 范围 `0..1`，`kind` 只能是上述四类。
- `weights.json` 是 `explainable_softmax_linear` 版本 1 模型：包含固定 `feature_names`（20 个特征列序）、四个 `classes`（依 `KINDS` 顺序）、逐特征正比例 `scales`（长度 20）、`bias`（长度 4）和 `weights`（4 行 × 20 列；每行对应同位置类别）。`infer()` 返回 softmax 类别分数和按贡献排序的特征解释；缺失值 `-1` 不参与打分。当前权重是可导出、可计算、可解释的人工规则占位值，不是训练产物。

### `hint.json` 与隐私边界

- `hints` 只为每个 `卡点` 样本生成一项；每项有 `t/page`、恰好 `L0/L1/L2/L3` 四档非空提示文本，以及 `evidence` 数组。
- 命中讲义时，证据项格式为 `{"page": <正整数>, "line": <正整数>}`，行号按讲义原文物理行从 1 开始；支持 `[[page: N]]`、`--- page N ---`、`# Page N` 页码标记。没有匹配证据时写空数组 `[]`。
- 提示命令输入仅为 stalls 元数据、题目文本和讲义文本；不会读取或接收笔迹点、压力、倾角、笔画序列，也不调用外部服务。讲义只用于匹配页码/行号，不把讲义正文写入提示输出。
- 讲义匹配是标准库字符串启发式（英文词或至少一个/两个中文双字片段），需要用真实脱敏讲义验证召回和误报。

## 命令

要求 Python 3.10+，无第三方依赖；以下命令在仓库根目录运行：

```powershell
python mozhi.py --version
python mozhi.py features events.jsonl --out features.csv
python mozhi.py stalls events.jsonl --out stalls.json
python mozhi.py weights --out weights.json
python mozhi.py hints --stalls stalls.json --question-text question.txt --lecture-text lecture.txt --out hint.json
python mozhi.py validate --features features.csv --stalls stalls.json --hints hint.json
python mozhi.py infer --weights weights.json --features features.csv
python -m unittest discover -s tests -v
```

`validate` 检查 CSV 固定列序、数值与 `-1` 缺失值约定、毫秒时间单调性、stalls 字段/kind/conf、每个卡点对应的四档提示及 evidence 页码/行号格式。`infer` 对 CSV 每行输出一行 JSON 预测与解释。

## 版本、权重和模型指标

- 软件版本：`0.1.0`；权重/输出契约版本：`1`。
- 规则基线和占位权重用于端到端功能验证，尚未训练、校准或在标注数据集上评估。
- 模型准确率、召回率、F1、置信度校准、跨人泛化等指标均**未测量**；不应作为已验证的模型效果对外宣称。
- 有合规脱敏标注数据后，训练/评估必须按参与者分组随机切分，禁止同一参与者同时进入训练集和测试集。`grouped_split_indices()` 与合成数据测试用于验证分组隔离和随机种子可复现性。

## 已知限制与 A 线仍需补充

1. 已确认会话相对整数毫秒 `t`、meta 字段、扁平点字段及 `end` 行；请继续提供 PDF 页面加载/页号及页坐标映射字段，并统一 `page`/`question_id` 标识。真实样本缺页时输出 `page: -1`，不得从屏幕坐标猜测页号。
2. 请提供带时间戳、可区分笔画的擦除事件，并约定擦除 `s` 的含义，供“擦除至少 3 笔”规则使用。
3. 请定义翻页/回翻、滚动、跳题、主动求助按钮事件的名称和字段；确认 touch 事件语义，以及切页/滚动是否同时产生 touch。
4. 请与 B 线确认 `>=2,000 ms` 候选停顿阈值及边界、停顿前 10 秒/后 30 秒端点、跨页/跨题间隔归属和缺页规则。
5. 请提供只含题目文本与讲义文本/页号/行号结构的脱敏接口契约；提示路径不需要且不应发送笔迹点、压力、倾角或身份字段。
6. 联调后以脱敏标注样本复核分类阈值、提示证据召回/误报，再训练真实权重；模型准确率、召回率、F1、校准和跨人泛化等指标目前仍未测量。

## 本地验证记录

执行 `python -m unittest discover -s tests -v`：**13 项测试通过**。另以 `python -m py_compile mozhi.py tests\test_mozhi.py` 完成语法编译检查；六个 CLI 子命令以临时合成数据贯通通过。本次也对 `data/*.jsonl` 的真实格式做了程序化汇总，并在临时目录生成 `features.csv`/`stalls.json`/空 `hint.json` 后通过 `validate`；上述真实派生文件未保留在仓库。合成测试通过不代表模型指标已测量。
