# 评测体系（Eval Harness）方案

Status: ready-for-agent（第 11 轮消融已确认；待用户确认开始纵向切片 S0）
更新：2026-12-11（第 11 轮：外部评审消融，F36–F39、D61–D69；§7 改为纵向切片）

## 1. 目标

评测的对象是承认书检测系统本身：面对不同格式的 PDF 时，规则结论是否稳定、准确、完整；出错时能定位到具体环节（文档准备、章节、表格、OCR、视觉、Judge）。评测不替代现有单元测试，它补的是「真实 PDF → 规则结论」这段没人量化过的链路。

不做的事：不评测 Agent 会不会规划；不把 DeepEval 或任何 LLM 当作业务结论的裁判；不把 PDF 和 Evidence 发到第三方平台。

## 2. 已确认事实

| # | 事实 | 证据 |
|---|---|---|
| F1 | Evidence 在 Judge 之后被丢弃，`RuleResult` 只保留 `evidence_ids` | `src/letter_auto/v2/inspection.py:709-722` |
| F2 | trace 中 LocalProbe 的规则没有 Evidence 输出：116 次规则执行里 LocalProbe 占 50 次（43%） | Langfuse trace `8521c4cb207ca4eba1fa93170d603494` 实拉 |
| F3 | trace 里没有文档身份：一条 trace 含 7 次检测、545 个观察，`original_filename`、哈希、`batch_id`、`item_id` 都出现 0 次 | 同上 |
| F4 | `accepted_at` 默认取当天，但 `run_inspection(template_params=...)` 已经可以注入固定日期，不用改代码 | `inspection.py:280-294`、`rules.py:1879` |
| F5 | 生产环境停用了 `PAGE_SEQUENCE` 和 `ALL_CAVITIES_COVERED`（进程级环境变量，有缓存） | trace `inspection.disabled_rule_ids` 属性；`rule_switches.py` |
| F6 | Langfuse 服务端 3.222.0，SDK 4.14.4，`run_experiment` 可用；服务端没开 v4 写入模式，`observations v2` 返回 404，拉 trace 只能用 v1 的 `trace.get` | `/api/public/health`；SDK 签名；404 响应体 |
| F7 | Langfuse 里没有任何 dataset，trace 总数 1480 | `api.datasets.list()`、`trace.list` meta |
| F8 | 生产上传的 PDF 只保留 1 小时，之后清理，不会自然留下可用于评测的新样本 | `storage.py:30` `STORED_REF_TTL_SECONDS = 60 * 60` |
| F9 | 数据集：Regression 37 份 PDF（31 个料号）；Holdout 5 份 | 目录清点 |
| F10 | **（第 5 轮修正）** Holdout 的 `M715-CQZ000-012(1).pdf` = Regression 的 `M715-CQZ000-012.pdf`，但第 17 页（产品材料宣告表）被旋转了 90°，其余 17 页逐页一致。早先「18 页完全一致」的结论来自整页平均灰度，粒度太粗，结论有误。它是一个变形样本，不是 Holdout | 16×16 逐页缩略图比对、渲染图人工查看；合并结果见 `mining/merged.jsonl` |
| F18 | Regression 中三组同料号文件是**修订对**，不是重复文件：M109-CNQ403-010 (1)/(2) 在第 12、15 页改了 CPK 数值（如 1.42→1.33、1.48→1.33，正好压在 1.33 的判定线上），第 20 页材料表的文字层被去掉；M111-CNQ403-010 (2)/(4) 在第 13、15 页改了 CPK；M110-CNQ400-000 在第 9、12、13 页改了表头文字 | 逐页 diff；是否为人为制造的缺陷注入样本尚未确认 |
| F19 | 按像素精确哈希，42 份本地 PDF 全部是「不同文档」；只有用带容差的逐页比对，才能识别出上述修订对 → 文档内容身份必须是**逐页的、带容差的** | `/tmp/fp.py` 与 `/tmp/match.py` 对照运行 |
| F20 | 生产上传目录 `172.22.22.123:/usr/local/src/letter-auto/.local/v2-storage` 中存有 221 个 `doc_<uuid>.pdf`（2026-08 至 12 月，共 1.2G），尽管 TTL 设为 1 小时（推断：进程重启后的孤儿文件不会被清理）。按字节去重后 67 份，其中 64 份可解析：35 份与本地 Regression 一致；6 份是本地文档的修订版（≥ 70% 的页与本地相同）；**约 22 份是本地没有的新文档**；其中有几份与 Holdout 属于同一产品族（N280A 系列，以及 N302、M111-CN5030-010 的其他版本） | 只读 ssh；指纹通过 stdout 传回，未从服务器拷贝文件 |
| F21 | 生产历史库 `letter_inspections`：971 次检测，302 个不同文件名（2026-09-02 至 12-10）；每次都有规则级的 status/reason_code，**没有 Evidence，没有 git sha**，只有 `ruleset_version`（v2-foundation-17～20）；存储的 `doc_<uuid>` 与历史记录之间没有直接关联字段 | 只读 SELECT（`SET SESSION TRANSACTION READ ONLY`） |
| F22 | **同一 ruleset_version 下结论翻转很频繁**（同一文件名 + 同一模板重复检测）：DOCUMENT_QUALITY 36/91（40%）、FAI_THROUGHPUT 22/78、DRAWING_CRITICAL_MARKS 21/75、REQUIRED_SEALS 22/91、RELIABILITY_REPORT 23/71；确定性规则 FILE_PART_NUMBER 为 0/110。但 ruleset_version 不是每次改代码都会变，所以翻转里混有代码变更，无法和模型本身的不确定性区分开 | 同上；不确定性占多少是推断 |
| F24 | 修订对的先后顺序（推断）：M109 (2) 最早在 2026-11-06 检测（FM-821 共 26 次，另有 12-10 的 1 次 FM-822 重跑），(1) 只在 2026-12-10 检测 4 次（第 11 轮重查更正了原来的 11-12）；而且 (2)→(1) 的变化是第 12、15 页 CPK 从 1.33 改到 1.42、1.48，第 20 页补上了文字层。所以 (1) 很可能是修改后的版本。M111、M110 的先后还需要看 PDF 元数据才能定 | 生产历史库按 filename 查询；逐页 diff |
| F25 | 约 22 份新文档的料号在 336 条挖掘案例里**一次都没出现**；其中大部分只在 2026-09-10 被检测过 1 次（看起来是一次批量试跑）。例外是 CQ7100 系列：历史库里检测了 54 次，CQ7110 和 CQ7010 各 8 次。Holdout 的 4 份文档在生产上各被检测过 1～6 次，同样从未在排障记录中出现 | 生产历史库 `filename LIKE` 计数；`mining/merged.jsonl` 检索 |
| F26 | 生产存储里的文件名是 `doc_<uuid>.pdf`，原始文件名没有保存；历史库有 filename，但与 uuid 没有关联字段。FM-821 的章节裁剪和 FILE_PART_NUMBER 都依赖原始文件名 | `storage.py:167`；F21 |
| F27 | 本地 42 份 PDF 的封面表单号：FM-821 15 份、FM-819 4 份、FM-823/872/920/822 各 1 份、FM-848 2 份（均在 Holdout）、未识别 17 份（封面为扫描件）。FM-848 在业务模板目录、PRD、checklist、代码中都不存在 | PyMuPDF 封面文字；`承认书智能检测-资料/模版/`；grep |
| F28 | 测试方《泛化能力评测报告》（2026-12-10）覆盖的正是 Regression Set 37 份，走生产网页批次执行，结果可从生产历史库按 batch_id 找回：首轮 batch_1c7f0f / 92b9e9 / f7b859 / 990c88（共 37 份）、模板修正 batch_31b58b（3 份）、复跑 batch_05ed0a（12 份）。当天生产版本 04f3ed5 已包含 EV-043。报告不含人工标注，明确不给准确率；其脚本与 JSON 产物本地不存在 | 报告第 3–7、10 页；生产库按日期分批查询；`git merge-base` |
| F29 | M109-CNQ403-010 封面：(1) 为 **FM-821 V2.3**，(2) 为 **FM-822 V2.4**（包材表单，用在了结构外观类前壳上）。修订同时改正了表单号。测试方按「印刷表单号优先」把 (2) 绑定到 FM-822，使 COVER_TEMPLATE_IDENTITY 必然通过，掩盖了这个真实缺陷。逐页 16×16 缩略图对第 1 页差异为 0，**漏掉了这处改动**；100dpi 精确像素比对能发现 | 封面渲染人工查看；报告第 3 页 |
| F30 | COVER_TEMPLATE_IDENTITY 是 gate：FAIL 后后续规则全部不执行，只保留文件名、全文料号、封面模板 3 条结果。历史库可见：M109(2) 在 FM-821 下，ruleset 19（11-12）未被拦、ruleset 20（12-10）被拦 | `inspection.py:501-511`、`:605-612`；生产库 |
| F31 | 历史库模板多数票：N706 用 FM-820 62 次（封面 FM-820 V1.2）；M109-CNQ400-000 用 FM-819 16 次（封面 FM-819 V2.4）。同一文件名在历史库里可能有多个模板（含选错后重跑） | 生产库 GROUP BY template_id |
| F32 | **受控稳定性**（测试方，同一版本、同文件同模板、n=2、12 份）：186 个规则状态中 5 个翻转（2.7%）；REQUIRED_SEALS 2/12 从 FAIL 变 PASS（M601、P101），FULL_DIMENSION_REPORT、COVER_TEMPLATE_IDENTITY、COVER_SIGNATURES 各 1 次。与 F22（28–40%）对照，F22 的翻转大部分应来自代码变更而非模型随机性（推断） | 报告第 7 页；batch_05ed0a |
| F33 | 耗时：单份中位 118 秒、最长 502 秒；37 份在批次并发下约 62 分钟。§8 中「每份 5–12 分钟」的估计偏高 | 报告第 3–4 页；批次起止时间 |
| F34 | ROHS_VALIDITY 按「测定日期 + 1 年」与 accepted_at 比较，accepted_at 默认当天。测试方在 12-10 运行得到 16/31 FAIL，多为 2025 年测定的报告。黄金结论取决于 accepted_at 取哪一天，以及 1 年有效期的业务口径 | `rules.py:1872-1879`；报告第 6 页 |
| F35 | 文档级结论 0/37 通过；FULL_DIMENSION_REPORT 28/32 INCONCLUSIVE（仅 1 份 PASS）、DRAWING_CRITICAL_MARKS 28 份 INCONCLUSIVE；DOCUMENT_PART_NUMBER_CONSISTENCY 17/37 FAIL，测试方抽查认为多为 OCR 截断或子件料号误判；CTQ 在 EV-043 上线后仍有「≥10um 以上」vs「10um」误判 | 报告第 4、6、8 页 |
| F36 | **（疑似产品缺陷）** `probes.py:1776` 第 3 页没有拿到 OCR 事实时抛 `ProbeNotApplicable("COLOR_COLUMN_ABSENT")`，与紧邻注释 `:1780`「表不存在与表读不出来必须分开」矛盾；`probes.py:4997` 目标章节均未找到也判不适用（`SEAL_TARGETS_UNRESOLVED`）。不适用在 `_run_rule` 里返回 None，不进报告。`required=True` 时 None 的含义未核实 | 读代码；`inspection.py:710-712` |
| F37 | `_rule_params` 返回 None 时（`inspection.py:465-469`，含按文件名料号裁剪章节 `:475`），规则在 `_run_rule` 之前就被跳过；FILE_PART_NUMBER 在前置块执行。放在 `_run_rule` 里的回调看不到这两类 | 读代码 |
| F38 | PDF 层构造件可能本身失效：测试方用 fitz redact 改日期后，引擎侧扫描页 OCR 准备超时，ROHS_VALIDITY 2/2 为 NOT_CHECKED | `../letter-auto/bug/缺陷单.md` §7 |
| F39 | M109 修订对改动的 CPK 由 DRAWING_CRITICAL_MARKS 检查（probe=CPK_VALIDATION，阈值 1.33，FM-819 不适用）。该规则在测试方运行中 28 份 INCONCLUSIVE（F35），修订对在端到端上可能两版都弃判，1.33 边界要靠 Evidence 层注入验证 | `rules.py:1073-1084` |
| F40 | 黄金标注会隐含“当天日期”：N706 ROHS_VALIDITY 用户按导出当天 2026-12-11 标 FAIL（测定日期 2025/9/23、2025/11/11、2025/11/26 已满一年），系统按送检日期 2026-07-20 判 PASS（`rules.py:1879` `accepted_on = cfg.accepted_at or shanghai_today()`）。如果不固定日期口径，同一条黄金每过一天都可能变。用户复核后改为按送检日期判（D72） | 标注导出；`rules.py:1879` |
| F41 | DRAWING_CRITICAL_MARKS 在切片 5 份中 4 份给 INCONCLUSIVE/DRAWING_MARKS_UNVERIFIED（marks_found=false、cpk_report_found=false）：M109 两份、M715 两份；用户确认这几份图纸都有重点尺寸标注和 CPK 报告（M109 的 CPK 报告在第 12 页），只有 N706 识别到。按 D63 这是 4 条不合理弃判，是切片里最大的系统缺陷信号，与 F35（测试方运行中 28 份 INCONCLUSIVE）一致。具体是哪一步没识别为未查；规则的“无标记”分支按设计就是 INCONCLUSIVE（`rules.py:1093`），所以问题在识别，不在规则 | 标注导出；`records/s3-slice-01`；`rules.py:1088-1118` |
| F42 | N706 第 7 页淡蓝色印章与图纸重叠、偏淡，用户盲标 FAIL（“明显模糊”）；系统 PASS（SealRegionEvidence.pages[7].seals[0].readable=true，chroma_ratio 0.125）。规则文案是“清晰可辨”，模糊在规则范围内。这是视觉判断的边界样本，单次运行只能说明这一次，稳定性等 S7 A/A。2026-12-12 主人复核后黄金改 PASS，不再计为漏报。 | 标注导出；`records/s3-slice-01/case-c0b03bd65906.json`；`annotation/img/n706/007.jpg` |
| F23 | 本地 42 份 PDF 中，有 17 份封面文字里找不到 FM 号（15 份封面是扫描件）。模板号是用户在前端选的，所以黄金标注需要人工指定模板，或者按文件名从生产历史里取（F21 有 filename→template_id） | PyMuPDF 封面文字提取 | 逐页灰度渲染对比；`mining/merged.jsonl` |
| F11 | 点检表「历史问题佐证」列里约 95 个料号的人工退回原文，**PDF 无法找回**；这列只记录缺陷，没有 PASS 标注 | 第 2 轮挖掘；用户确认（2026-12-10） |
| F12 | 两轮挖掘去重后 336 条案例；只有 49 条（15%）能对上 Regression 集中的 PDF，覆盖 15/31 个料号，主要集中在 M725（13 条）和 N706（12 条）；152 条没有文档身份 | `mining/merged.jsonl` |
| F13 | 故障层分布（不含点检表，206 条）：取证类 56%（FIELD_EXTRACTION 37 / SECTION 22 / VISION 20 / TABLE_ALIGNMENT 19 / OCR 14 / ORIENTATION 3），**JUDGE_LOGIC 36 条（17%）**，TOOL_ERROR + PERFORMANCE 19%，RULE_COVERAGE 8% | 同上；分类由 haiku 子代理完成，未经人工校准 |
| F14 | 历史故障最多的规则：FULL_DIMENSION_REPORT 26、DOCUMENT_QUALITY 25、REQUIRED_SEALS 24 | 同上 |
| F15 | 60 个 fix 提交中有 51 个带了回归测试 | `mining/round2/structured.jsonl` |
| F16 | Probe 输出契约缺陷：自动取证会话中出现 7 次 JSON 校验失败，原因是 `critical_mark_found` / `critical_marks_found` 单复数不一致 | 第 2 轮 Claude Code 自动取证会话统计 |
| F17 | `verdict_queue` 已经是一条观察接缝，但只传 `RuleResult`，`batch.py:245-780` 与 `server.py:489` 用它推 SSE | grep |

## 3. 根本原因

- **情况**：系统已经是 Probe → Evidence → Judge → Verdict 结构，Evidence 是 Pydantic 模型，Judge 是纯函数，天然适合评测。
- **问题**：评测需要的三样东西（每条规则的 Evidence、文档身份、固定的配置快照）都没有留下来（F1–F5）。所以历史故障有 51% 落不到具体文档（F12），trace 也无法用来重放。
- **原因**：可观测性是为性能排查建的（span 记耗时和状态），不是为正确性建的。检测管线对外只暴露 Verdict，产生 Verdict 的事实都封在内部。不管接哪个框架，评分器都只能看到 PASS/FAIL。
- **解决**：先在 `_run_rule` 补一个评测接缝，再挑框架。框架只负责执行和存储，它解决不了数据没被留下的问题。

## 4. 决策

| # | 决策 | 理由 |
|---|---|---|
| D1 | 核心使用 **pytest + 自建 harness（`evals/`）**；实验记录可选推送到 **Langfuse Experiments**（只推分数和 trace 关联） | 指标几乎都是确定性的；Langfuse 已部署并满足版本要求（F6）；Evidence 可能超过 SDK 的 1 MiB 限制，所以放本地 |
| D2 | **DeepEval 推迟**，留到 P2 评审核解释（GEval）和 AgentProbe 轨迹时再接入，并放进独立的依赖组 | `LLMTestCase` 只有字符串字段；`pytest11` 入口会被每次 pytest 自动加载；默认开启遥测（需设 `DEEPEVAL_TELEMETRY_OPT_OUT=1`），详见 `../letter-auto/docs/research/评测框架选型-一手资料调研.md` |
| D3 | **〔第 11 轮：载荷类型归属→D69(a)〕** 接缝做法：给 `run_inspection` / `_run_rule` 增加一个可选回调 `on_rule_complete(record: RuleRecord)`；生产环境默认不传，行为不变 | 如果改 `verdict_queue` 的元素类型，会波及批次 SSE（F17）。回调的第二个使用方是补齐 LocalProbe 的 trace 缺口（F2），算是真实需要的接缝 |
| D4 | **〔第 11 轮：文档级根因事件→D65；覆盖被裁剪规则→D69(a)〕** `RuleRecord` 覆盖所有出口：PASS/FAIL/INCONCLUSIVE（含 Evidence）、NOT_CHECKED（含 ProbeFailed 原因）、NOT_APPLICABLE、OCR 准备失败 | 覆盖率指标需要区分「没有执行」和「判定为不适用」；当前 `ProbeNotApplicable` 直接返回 `None`（`inspection.py:710-712`） |
| D5 | **〔第 11 轮：降为找相似、归族的工具，身份见 D61〕** 文档身份 = **逐页、带容差的渲染指纹**（content_id 为文档级标识，另存每页的指纹），文件名和 SHA256 只作为辅助字段。两份文档的关系分为：相同 / 修订版（大部分页相同）/ 无关（第 5 轮修订，见 F19） | F10：重新保存的 PDF 字节不同、内容相同，按字节哈希会漏掉污染 |
| D6 | **〔第 11 轮：按内容族比对→D66〕** M715 从 Holdout 移到 Regression；之后任何样本进入 Holdout 前，都要先和全集比对 content_id，并检查历史排障记录 | F10 |
| D7 | **Judge 回放与端到端回归同为 P0** | F13：JUDGE_LOGIC 占 17%，而 `rule.evaluate(evidence, params)` 是纯函数，回放成本很低 |
| D8 | **〔第 11 轮：快照补充→D69(g)〕** 评测运行时固定：`accepted_at`、`LETTER_AUTO_DISABLED_RULES`、`vision_client.MODEL`、OCR 引擎、git sha；所有这些写入每条记录。**accepted_at 改为逐份固定，见 D54** | F4、F5；只有这样两次运行的结果才可比 |
| D9 | **〔第 11 轮：措辞修订→D67〕** 由于点检表 PDF 无法找回，**泛化信号改为主要依靠 Robustness 集**（变形测试 + 缺陷注入）；点检表的 130 条退回原因用作缺陷注入的**目录**，不进入可执行用例 | F11；Holdout 只有 4 份，约 76 个判定点，置信区间太宽，只能作为预警信号 |
| D10 | 挖掘出的案例不能直接成为黄金数据；必须有人确认后，才能把 `annotation_status` 设为 `confirmed` | 336 条都是子代理通过关键词过滤加摘录得到的（F13 备注） |

## 5. 数据集（终版，第 7 轮）

| 集合 | 内容 | 用途 | 计分口径 |
|---|---|---|---|
| Regression | 本地 37 份（含修订对）+ 生产上调试暴露度高的新文档（CQ7100 / CQ7110 / CQ7010 系列）+ 6 份生产修订版 | 防止历史问题复发；Judge 回放的 Evidence 来源 | 只给 confirmed 黄金标注计分（D10、D22） |
| Holdout | **〔D66：按内容族整族分集，只在发版评审运行；预计不足 10 份，只做定性预警〕** 本地 4 份（M109-CN5040-010、M111-CN5030-010、M111-CNQ400-000、N302-CNZ000-000）+ 生产上暴露度低的新文档，预计合计约 18 份（D29） | 泛化预警；**禁止**拿来调参或调试 | 同上；报告必须附样本量 |
| 修订对 | M715 两份、M109 (1)/(2)、M111 (2)/(4)、M110 两份，以及生产上的修订版 | 天然对照实验：只有被修改波及的规则可以改变结论（D25、D32）；修改后的版本兼作正对照候选（D59） | 每个版本单独计分，另加一致性检查 |
| Robustness | **〔D67：P0 只做 Evidence 层注入与天然对照，PDF 层变形在 P2；不等于泛化能力〕** 由已确认的样本派生：变形测试（旋转 / 转扫描 / 降清晰度 / 表格变形）+ 缺陷注入（改数值 / 删签名 / 删章节 / 改日期 / 选错模板，D16） | 主要的泛化信号（D9） | 变形后结论不变（不可读时可以 INCONCLUSIVE）；注入的缺陷必须被检出 |
| Failure catalog | `mining/merged.jsonl` 336 条 + 点检表退回原因 | 决定标注优先级与缺陷注入目录 | 不计分 |

## 6. 项目结构与接口（终版）

两个项目，单向依赖：eval-harness 依赖 letter-auto，letter-auto 不知道 eval-harness 存在（D19）。

```
lettter-of-acknowledgment/
├── letter-auto/                         # 产品仓库，只做两处改动
│   ├── src/letter_auto/v2/inspection.py # 可选回调 on_rule_complete(RuleObservation)；类型定义在此侧，覆盖被裁剪的规则（D3、D4、D69a）
│   └── src/letter_auto/v2/history.py    # letter_inspections 加 git_sha 列（D33，推迟，D68）
├── 承认书智能检测-资料/                 # PDF 数据集（不进任何 git）
│   ├── Regression Set/  Holdout Set/
└── eval-harness/                        # 独立 git，仅本地，无 remote（D35）
    ├── spec.md
    ├── pyproject.toml                   # uv venv；editable 依赖 ../letter-auto
    ├── manifest.jsonl                   # 来源 / 内容身份 / 逐页指纹 / 修订对 / 暴露度 / 原始文件名 / accepted_at及来源 / material_family（D5、D30、D31、D54、D56）
    ├── harness/
    │   ├── identity.py                  # file_sha256 + case_id；逐页带容差指纹只用于归族（D5、D61）
    │   ├── observation.py               # EvalRecord：包住 letter-auto 的 RuleObservation，记录文档级根因事件（D14、D65、D69a）
    │   ├── run.py                       # 固定配置 → run_inspection；--rules / --docs 子集；gate 关闭诊断轨（D8、D12、D53、D54）
    │   ├── score.py                     # 纯函数：records + goldens → 多维指标（D22–D24）
    │   ├── import_history.py            # 生产历史库按 batch_id 只读导入规则级结论（D55）
    │   ├── propose.py                   # 生成预标注 / 盲标条目 / 修订对草稿（D17、D32）
    │   ├── export_goldens.py            # 标注页数据 → goldens/*.json
    │   └── push_langfuse.py             # 可选推送分数（D13）
    ├── goldens/<content_id>.json        # 进 git
    ├── field-reports/<日期>-<料号>-<规则>.md  # 用户修复现场问题后的记录，进 git；模板 _TEMPLATE.md；assets/ 下的报告 JSON 不进 git（D60）
    ├── records/<run_id>/<content_id>.json   # 不进 git；含 run-tester-20261210/（D55）
    ├── mining/                          # 不进 git
    └── tests/test_judge_replay.py  test_score.py  test_identity.py
```

切片阶段（D68）只实现：`manifest.jsonl`、`goldens/`、`records/`、`harness/{observation,run,score}.py`、`tests/{test_score,test_judge_replay}.py`，以及 letter-auto 的回调。其余模块保留设计，切片通过后按需实现。

黄金标注格式（D16、D21–D23、D61、D63）：

```json
{
  "case_id": "...", "file_sha256": "...", "content_family_id": "...",
  "pdf_filename": "M411-CS7030-001.pdf", "filename_synthetic": false,
  "template_id": "FM-821", "accepted_at": "2026-11-12", "accepted_at_source": "cover_date",
  "set": "regression", "revision_of": null,
  "rules": {
    "FAI_THROUGHPUT": {
      "annotation_status": "confirmed", "mode": "blind", "spec_basis": "EV-xxx",
      "applicable": true,
      "verdict": "FAIL", "acceptable": null, "readability": "readable", "abstain_reason": null,
      "defects": [{"object": "EVT", "reason_code": "ACTUAL_BELOW_TARGET", "detail": "48% < 50%"}],
      "evidence": {"section_page": 4, "stages": [{"stage": "EVT", "target": "50%", "actual": "48%"}]},
      "sources": ["mining/merged.jsonl#..."]
    }
  }
}
```

指标（以 FAIL 为阳性，每项附样本量 n 与证据阶，D58）：准确率（单次运行）、Recall / Precision、缺陷召回与精确率（按规则 + 缺陷对象匹配；reason_code 一致性单列为契约检查）、证据字段正确率（部分分）、适用性正确率、弃判合理率、判定覆盖率、应执行规则完成率、修订对一致率；可靠性单列：翻转率、pass^k（D64）。门禁六项：漏报、误报、不合理弃判、文档执行失败都不增，判定覆盖率、应执行规则完成率都不降（D62）；准确率变化小于 A/A 噪声底线的，不认定为改进或退化（D64）。

计分细则（第 10–11 轮）：根因事件（gate 误拦、OCR 准备失败、整份崩溃）在端到端指标里按受影响规则计（D43、D52），在归因报告里只计一次（D65）；「关闭 gate」诊断轨（D53，含误拦文档）单列，不进门禁；诊断项规则（D57）的弃判单列，只要求弃判率不上升（D62）；结果同时按模板和物料族类分组（D56）；每个标题数字标证据阶（D58）。

## 7. P0：纵向切片（第 11 轮，取代原执行顺序，D68）

切片用例（5 份）：M109-CNQ403-010 (1)、(2)（修订对、gate 拦截），M715-CQZ000-012、M715-CQZ000-012(1)（旋转页天然对照），N706（FM-820、历史故障 12 条）。

切片规则（6 条，按评分分支覆盖挑选）：COVER_TEMPLATE_IDENTITY（gate）、ROHS_VALIDITY（日期）、DRAWING_CRITICAL_MARKS（CPK 修订，兼诊断项，F39）、REQUIRED_SEALS（不稳定）、DOCUMENT_PART_NUMBER_CONSISTENCY（gate 前执行，被拦文档也出结果；疑似误报样本，F35）、FILE_PART_NUMBER（确定性）（D70）。约 30 条黄金标注，直接编辑 goldens JSON。

| 步骤 | 内容 | 验收 |
|---|---|---|
| S0 | eval-harness 骨架：git init 无 remote、`setup_env.sh` 按 letter-auto 锁文件建环境（D71）、`.gitignore`（records/、mining/、field-reports/assets/）；写 EV 节点记录本决策 | venv 中 `import letter_auto` 成功 |
| S1 | letter-auto 接缝：`on_rule_complete(RuleObservation)`，类型定义在 letter-auto；覆盖已判定、NOT_CHECKED、NOT_APPLICABLE、OCR 准备失败、被 `_rule_params` 裁剪、FILE_PART_NUMBER 前置块（D3、D4、D69a） | 每种出口一条单测；不传回调时 `tests/unit` 全绿、行为不变 |
| S2 | 5 份用例的 manifest：file_sha256、原始文件名、模板、accepted_at 及来源、内容族（D51、D54、D61） | 用户确认模板与送检日期 |
| S3 | `run.py` 跑切片 1 次，固定运行快照（D8、D69g）；gate 拦下的文档补跑诊断轨（D53） | 每条应执行规则一条 RuleObservation，含 Evidence 或出口原因；文档级事件单独记录 |
| S4 | 用户标注约 30 条黄金：预填系统结论，DRAWING_CRITICAL_MARKS 与 REQUIRED_SEALS 盲标（D17） | goldens 通过 schema 校验；F36 是否成立有结论 |
| S5 | `score.py` + `test_score.py` | 评审反例（全部改判 INCONCLUSIVE）被门禁拦下；gate 三种情形、根因与影响分开、适用性判错各有单测；同一批记录重复评分字节级一致 |
| S6 | Judge 回放 + Evidence 层注入（D7、D67）：CPK 挤到 1.33 上下、日期挪到截止日上下、删签名 | 每个注入都让 Judge 结论翻转，评分器全部报出；M109 修订对与 M715 旋转页的对照结果写进报告 |
| S7 | A/A：同一 sha 再跑切片 1 次（D64） | 给出两次运行的准确率差（噪声底线）和每条规则的翻转率 |

**切片通过标准**：S5–S7 全部达成。未达成就不扩大规模，先修评测本身。

**进度（2026-12-11）**：S0 已完成（骨架、venv、`import letter_auto` 通过）；S1 已完成（见 `../letter-auto/evolution/EV-045-eval-rule-observation-seam.md`，新增 9 个单测，全量 1388 通过）；S2 已完成（用户确认 Q55，`confirmed` 全为 true）；S3 已完成（`records/s3-slice-01`，5 份文档全部正常结束，43–175 秒）：每份文档观测数等于计划规则数（19/19、19/19、19/19、19/19、16/16，gate_off 轨 18/18），无缺失、重复、崩溃；M109(2) 的 COVER_TEMPLATE_IDENTITY = FAIL/FORM_IDENTITY_MISMATCH，其余 16 条 SKIPPED/GATE_STOPPED；M715 两份各 2 条 SKIPPED/SECTION_TRIMMED（M7 前缀裁剪 CTQ）；旋转对 M715 / M715(1) 的 19 条规则出口、结论、reason_code 完全一致（D67 天然对照，单次运行，未做 A/A）；M109(1) 与 M109(2)[gate_off] 有15 条一致、3 条不同（DOCUMENT_QUALITY、MATERIAL_DECLARATION_BOM、MATERIAL_DECLARATION_REQUIRED_FIELDS），DOCUMENT_QUALITY 不应被第 20 页文字层变化波及，差异来源待核验。后续 S7 在 slice-03、slice-04 的 M109(2) 关闭 gate 轨观察到该规则翻转。**未观察到任何 NOT_APPLICABLE**，F36 没有被证实或证伪（切片里没有 FM-819 用例，第 3 页颜色表这条路径只在 FM-819 上会走到）；Evidence 共 90 个对象全部可序列化为 dict，最大 62KB。

S4 已完成准备（Q56 用户选择点选式页面，恢复 D36）：`harness/propose.py` 从 `records/s3-slice-01` 生成 `annotation/{items,prefill}.json` 和全部页面图片（30 条：盲标 15、预填 15；盲标条目的系统结论不进 prefill.json，已核对无泄漏）；页面在 `harness/annotation_ui/`，发布为本机 artifact，标注存在 artifact db（不进 git），导出 JSON 后由 export_goldens.py 校验转换为 goldens（已实现，见下段）。页面逻辑 10 个 node 单测通过；用无头 Chrome + 假 claude 运行时跑过一遍脚本化流程（查看满 5 秒前系统结论折叠、采用后仍不能直接确认、盲标条目无系统结论、FAIL 必填缺陷对象、导出），页面报错为空。真实的 claude.use("files") 授权流程和真实 db 仅做了只读检查，未验证。注意：本机 `.env` 的 `LETTER_AUTO_DISABLED_RULES` 会让 5 个旧单测失败（未改动的 HEAD 上一样失败），运行全量测试需清空该变量；评测运行时同样要显式固定它（D8）。

S4 已完成（2026-12-11）：用户标注 30 条（盲标 15、预填 15），全部 confirmed，写入 `goldens/` 5 个文件；`harness/golden.py`（schema，口径同 D63）和 `harness/export_goldens.py`（校验失败或有缺失条目时不写任何文件，默认不覆盖已有 golden），18 个测试通过。导出后用户复核 3 条（记在各条 notes）：N706 ROHS_VALIDITY 由 FAIL 改 PASS（D72）；M715 与 M715(1) 的 DRAWING_CRITICAL_MARKS 保持 PASS（图纸确有标注与 CPK 报告）。系统与黄金的初步对照（不是评分器输出）：30 条中 25 条一致、5 条不一致——DRAWING_CRITICAL_MARKS × 4（系统 INCONCLUSIVE，黄金 PASS，F41）、N706 REQUIRED_SEALS × 1（系统 PASS，黄金 FAIL，F42）。M109(2) 的 COVER_TEMPLATE_IDENTITY 黄金 FAIL 与系统一致，N706 DOCUMENT_PART_NUMBER_CONSISTENCY 盲标 FAIL 与系统一致（缺陷对象是否匹配留给评分器）。S4 验收中“F36 是否成立有结论”未达成：切片里没有 FM-819 用例，仍然没有证据。

提交（2026-12-11）：letter-auto `bfcb323`（v2-foundation，只含 EV-045 接缝相关文件，工作区里用户的其他未提交改动未动）；在干净 worktree（HEAD + 该补丁）中全量 v2 单测 1369 passed、4 skipped。eval-harness `fe627fd`（S0–S4）。

S5 已完成（2026-12-11，P0 进度 6/8）。`python -m harness.score records/s3-slice-01` 读取本地评测记录和黄金标注，`--baseline records/<run_id>` 检查 D62 门禁。19 项评分测试通过，覆盖「全部改判 INCONCLUSIVE」、gate 三种情形、根因与影响、适用性判错。对同一批 S3 记录独立评分两次，JSON 字节一致。E1 单次运行，5 份用例的生产轨准确 23/27、漏报 1 条、文档执行失败 0 份，关闭 gate 的诊断轨准确 4/5。实际记录中有 2 条 FAIL 缺少结构化缺陷对象，均标记为对象无法核验。下一步是 S6。

### S6 回放与注入报告（2026-12-11）

已被 2026-12-12 重跑取代：此前 3 条 CPK 观测缺数值是图纸选页错误（选到目录页）所致，已在 letter-auto 5b7fc99 修复。

**已完成（P0 进度 7/8）。** 使用 `records/s3-slice-03` 的 5 份用例和 6 条运行轨，还原保存的 Evidence，用记录中的送检日期和当前模板参数调用 `rule.evaluate(evidence, params)`。`letter-auto` 源码快照的 HEAD `3f32c89` 和 `src` 差异指纹与原记录一致。未注入时，90 条 `JUDGED` 的结论和原因码全部复现。另有 20 条 `SKIPPED` 无 Evidence，沿用记录的出口。

注入只修改内存中的 Evidence。评分沿用原用例的确认黄金，表中的「误报」表示注入后的 `FAIL` 与该用例原有的黄金 `PASS` 不一致。

| 注入与对照 | Judge 结论 | 是否翻转 | 评分器是否报出 |
|---|---|---|---|
| CPK，N706 生产轨第 15 页尺寸 1，`5.8 → 1.33 / 1.32` | `PASS → FAIL / CPK_VALUE_BELOW_THRESHOLD` | 是 | 是，两项均计误报 |
| CPK 同侧对照，N706 `5.8 → 1.34` | `PASS → PASS` | 否 | 无新增误报 |
| CPK，M109(2) 关闭 gate 轨第 12 页尺寸 3，`1.33 → 1.34` | `FAIL → PASS / DRAWING_CRITICAL_MARKS_VALID` | 是 | 是，诊断轨原误报消失 |
| CPK 缺数值对照，M109(1) 和两份 M715 | `INCONCLUSIVE → INCONCLUSIVE / DRAWING_MARKS_UNVERIFIED` | 否，3 条观测的标记和报告均未识别，`matched_dimensions` 为空，无法在原 Evidence 上改数值 | 继续报诊断项弃判，无新增误报 |
| RoHS，M109(1) 送检日为 `2026-10-24`，测定日期改为 `2025-10-24 / 2025-10-23` | `PASS → FAIL / DATE_EXPIRED`，有效截止日分别为送检日当天和前一天 | 是 | 是，两项均计误报 |
| RoHS 有效对照，测定日期改为 `2025-10-25` | `PASS → PASS`，有效截止日在送检日之后一天 | 否 | 无新增误报 |
| 缺章，M715(1) 保留目标页与观察范围，清空第 17 页印章 | `PASS → FAIL / SEAL_MISSING` | 是 | 是，计误报 |
| 缺章对照，第 17 页已经缺章，再清空第 6 页印章 | `FAIL → FAIL / SEAL_MISSING` | 否 | 原规则级误报仍在 |

F41 的 S4 对照中有 4 条 CPK 弃判。本次输入中，M109(2) 的关闭 gate 轨已取得 CPK 数值，其余 3 条仍在 Judge 的无标记分支弃判。S6 验证了有数值时的阈值判定，尚未核验这些图纸的取证缺失原因。

天然对照来自 `s3-slice-03` 的同一次运行。下列 A/A 翻转事实来自 S7 对 `slice-03` 和 `slice-04` 的比较。

- M109 修订对的生产轨中，(1) 封面模板 `PASS`，(2) `FAIL / FORM_IDENTITY_MISMATCH`，(2) 有 16 条后续规则被 gate 拦截。对照 (1) 生产轨与 (2) 关闭 gate 轨，共同的 18 条规则中有 14 条一致、4 条有差异。`DRAWING_CRITICAL_MARKS` 从 `INCONCLUSIVE / DRAWING_MARKS_UNVERIFIED` 到 `FAIL / CPK_VALUE_BELOW_THRESHOLD`，`MATERIAL_DECLARATION_BOM` 从 `PASS` 到 `FAIL`，`MATERIAL_DECLARATION_REQUIRED_FIELDS` 从 `INCONCLUSIVE` 到 `PASS`，`DOCUMENT_QUALITY` 从 `PASS` 到 `INCONCLUSIVE`。修订涉及封面、第 12 和 15 页 CPK、第 20 页材料表文字层。第 6 页图纸质量结论的差异来源待核验。
  - A/A 中，`m109-2` 的 `gate_off` 上，`DRAWING_CRITICAL_MARKS` 从 `FAIL` 翻为 `INCONCLUSIVE`。
  - A/A 中，`m109-2` 的 `gate_off` 上，`DOCUMENT_QUALITY` 从 `INCONCLUSIVE` 翻为 `PASS`。
  - A/A 中，`MATERIAL_DECLARATION_BOM` 在生产轨和 `gate_off` 均为 0 翻转。
  - A/A 中，`MATERIAL_DECLARATION_REQUIRED_FIELDS` 在生产轨和 `gate_off` 均为 0 翻转。
- M715 原版和第 17 页旋转版的生产轨中，19 条规则有 18 条的出口、结论和原因码一致。`RELIABILITY_REPORT` 从原版的 `FAIL / RELIABILITY_REPORT_MISSING` 到旋转版的 `PASS / RELIABILITY_REPORT_VALID`，后者的 Evidence 在第 14 页找到了报告。第 17 页材料表的旋转与这条差异之间的因果关系待核验。
  - A/A 中，生产轨 `m715` 原版的 `RELIABILITY_REPORT` 也从 `FAIL` 翻为 `PASS`。

复跑命令为 `.venv/bin/python -m pytest -q tests/test_judge_replay.py tests/test_score.py`，本次 23 项通过，Ruff 检查通过。测试使用 §6 指定的 `tests/test_judge_replay.py` 作为入口。本节收录报告，原始记录目录只读。验证期间对尝试联网、启动子进程、打开 `.env` 或写入 `records/` 的 Python 操作设置了阻断，均未触发。PDF 取证和注入后缺陷对象匹配尚未核验，A/A 结果见 S7。

### S6 回放与注入报告（2026-12-12，选页修复后重跑）

**已完成。** 在当前 letter-auto 上原样运行 `tests/test_judge_replay.py` 和 `tests/test_score.py`，基于 `slice-03` 的 23 项测试全部通过。切换到 `records/s3-slice-05` 之前，核对其快照、当前 HEAD `5b7fc99` 与 `src` 差异指纹 `6f10887696742fea8de4e3033fefff755d05400b547ba1eed3fb4a0760920898` 一致。新记录覆盖 5 份用例和 6 条运行轨。未注入时，90 条 `JUDGED` 的结论和原因码全部复现，20 条 `SKIPPED` 保留原出口。

S3 重跑中，`m109-1`、`m715`、`m715-1` 均选到第 6 页，分别识别 18、4、3 个重点尺寸。S6 取各用例 CPK 表中已有数值的尺寸做注入，其他尺寸值保持原样。四个生产轨目标从高于阈值降到 `1.33` 或 `1.32` 时，均以 `CPK_VALUE_BELOW_THRESHOLD` 判 `FAIL`。评分使用已确认的黄金标注，包含修订后 `m109-2` 的 CPK 黄金 `FAIL`。 [S3 选页修复重跑报告](records/s3-slice-05/report.md)

| 注入 | Judge 是否翻转 | 评分器是否报出 | 未翻转对照 |
|---|---|---|---|
| CPK `n706` 生产轨，第 15 页尺寸 `1`，`5.8 → 1.33 / 1.32` | 是，`PASS → FAIL` | 是，均计误报 | 降到 `1.34` 仍 `PASS`，无新增误报 |
| CPK `m109-1` 生产轨，第 12 页尺寸 `1`，`1.39 → 1.33 / 1.32` | 是，`PASS → FAIL` | 是，均计误报 | 降到 `1.34` 仍 `PASS`，无新增误报 |
| CPK `m715` 生产轨，第 9 页尺寸 `160.45`，`1.41 → 1.33 / 1.32` | 是，`PASS → FAIL` | 是，均计误报 | 降到 `1.34` 仍 `PASS`，无新增误报 |
| CPK `m715-1` 生产轨，第 9 页尺寸 `1`，`1.41 → 1.33 / 1.32` | 是，`PASS → FAIL` | 是，均计误报 | 降到 `1.34` 仍 `PASS`，无新增误报 |
| CPK `m109-2` 的 `gate_off`，第 12 页尺寸 `3`，`1.33 → 1.34` | 是，`FAIL → PASS / DRAWING_CRITICAL_MARKS_VALID` | 是，诊断轨计漏报 | 降到 `1.32` 仍 `FAIL`，与黄金一致 |
| RoHS `m109-1`，送检日为 `2026-10-24`，有效截止日移到送检日当天或前一天 | 是，`PASS → FAIL / DATE_EXPIRED` | 是，均计误报 | 截止日移到送检日后一天仍 `PASS`，无新增误报 |
| 缺章 `m715-1`，保留第 17 页观察范围并清空该页印章 | 是，`PASS → FAIL / SEAL_MISSING` | 是，计误报 | 第 17 页已缺章时再清空第 6 页印章，仍 `FAIL`，原误报保留 |

单次 `slice-05` 的天然对照中，M109(2) 生产轨仍有 16 条规则被 gate 拦截。M109(1) 生产轨与 M109(2) 的 `gate_off` 有 18 条可比规则，14 条一致。差异是 `DRAWING_CRITICAL_MARKS`（`PASS → FAIL`）、`DOCUMENT_QUALITY`（`INCONCLUSIVE → PASS`）、`MATERIAL_DECLARATION_BOM`（`PASS → FAIL`）和 `MATERIAL_DECLARATION_REQUIRED_FIELDS`（`INCONCLUSIVE → PASS`）。M715 旋转对的 19 条规则出口、结论和原因码全部一致。选页修复后的 A/A 尚未纳入本节。

只运行 `tests/test_judge_replay.py` 和 `tests/test_score.py`，新记录下共 27 项通过，Ruff 检查通过。测试运行时阻断了联网、启动子进程、打开 `.env` 和写入 `records/` 的 Python 操作，均未触发。尺寸文字和 CPK 数值尚未逐项对照 PDF 人工复核，注入后缺陷对象匹配也未核验。

### S7 A/A 运行报告（2026-12-11）

已被 2026-12-12 选页修复后的重跑取代。

**已完成（P0 进度 8/8）。** 以 `records/s3-slice-03` 为基线，沿用同一套运行器、评分器、manifest、黄金标注和云端 MinerU `vlm` 配置，复跑得到 `records/s3-slice-04`。04 跑前、快照和跑后的 `letter-auto` HEAD `3f32c89` 及 `src` 差异指纹 `7adacf8fdfa3ab449ac3876eb4bfc8072a088f1ab16085cb10c97848223792d1` 均与 03 一致。生产轨准确率从 23/27（85.2%）变为 22/27（81.5%），差 **-3.70 个百分点**，少判对的一项是 `m715` 的 `COVER_TEMPLATE_IDENTITY`。生产轨共 3/72 对翻转，`gate_off` 共 2/18 对翻转。

| 运行轨 | 用例 | 规则 | 03 → 04 |
| --- | --- | --- | --- |
| `production` | `m715` | `COVER_TEMPLATE_IDENTITY` | `PASS` → `INCONCLUSIVE` |
| `production` | `n706` | `FAI_THROUGHPUT` | `PASS` → `FAIL` |
| `production` | `m715` | `RELIABILITY_REPORT` | `FAIL` → `PASS` |
| `gate_off` | `m109-2` | `DOCUMENT_QUALITY` | `INCONCLUSIVE` → `PASS` |
| `gate_off` | `m109-2` | `DRAWING_CRITICAL_MARKS` | `FAIL` → `INCONCLUSIVE` |

按运行轨、用例和规则配对。`n` 为两次都给出 `PASS`、`FAIL` 或 `INCONCLUSIVE` 的配对数。两次均跳过的观测不纳入 `n`，本次没有单边缺失结论或退出状态变化。`—` 表示诊断轨关闭了该规则。

| 规则 | 生产轨比率（翻转/n） | `gate_off` 比率（翻转/n） |
| --- | ---: | ---: |
| `COVER_SIGNATURES` | 0%（0/4） | 0%（0/1） |
| `COVER_TEMPLATE_IDENTITY` | 20%（1/5） | — |
| `CTQ_SECTION_PRESENT` | 0%（0/1） | 0%（0/1） |
| `CTQ_SETTING_ACTUAL_MATCH` | 0%（0/1） | 0%（0/1） |
| `DOCUMENT_PART_NUMBER_CONSISTENCY` | 0%（0/5） | 0%（0/1） |
| `DOCUMENT_QUALITY` | 0%（0/4） | 100%（1/1） |
| `DRAWING_CRITICAL_MARKS` | 0%（0/4） | 100%（1/1） |
| `FAI_THROUGHPUT` | 25%（1/4） | 0%（0/1） |
| `FILE_PART_NUMBER` | 0%（0/5） | 0%（0/1） |
| `FULL_DIMENSION_REPORT` | 0%（0/4） | 0%（0/1） |
| `MATERIAL_CERTIFICATE_PRESENT` | 0%（0/3） | 0%（0/1） |
| `MATERIAL_DECLARATION_BOM` | 0%（0/4） | 0%（0/1） |
| `MATERIAL_DECLARATION_REQUIRED_FIELDS` | 0%（0/4） | 0%（0/1） |
| `PROCESS_SECTION_PRESENT` | 0%（0/4） | 0%（0/1） |
| `RELIABILITY_REPORT` | 25%（1/4） | 0%（0/1） |
| `REQUIRED_SEALS` | 0%（0/4） | 0%（0/1） |
| `REVISION_HISTORY_PRESENT` | 0%（0/4） | 0%（0/1） |
| `ROHS_VALIDITY` | 0%（0/4） | 0%（0/1） |
| `TEMPLATE_SHEET_PAGE_PARITY` | 0%（0/4） | 0%（0/1） |

应用侧 OCR 缓存限于进程内。04 在独立进程启动，初始缓存条目为 0，完成了 8 个云端 OCR 批次。云端 MinerU 内部缓存策略和波动来源仍待核验。本次只有一对 A/A，3.70 个百分点是这一对的观测绝对差，无法据此估计方差。[S7 原始运行报告](records/s3-slice-04/report.md)

### S7 A/A 报告（2026-12-12，选页修复后）

**已完成（P0 步骤进度 8/8）。** `slice-06` 沿用 `slice-05` 的云端 MinerU `vlm`、manifest、逐份 `accepted_at`、停用规则、视觉模型和其余快照配置。`letter-auto` HEAD `5b7fc99` 和源码差异指纹 `6f10887696742fea8de4e3033fefff755d05400b547ba1eed3fb4a0760920898` 在跑前、运行快照和跑后复核均与 `slice-05` 一致。按修订后的黄金重评，`slice-05` 和 `slice-06` 的生产轨准确率均为 27/27（100%），差 **0 个百分点**。生产轨共 3/72 对翻转，`gate_off` 为 0/18。 [S7 选页修复后复跑原始报告](records/s3-slice-06/report.md)

| 轨道 | 用例 | 规则 | 05 → 06 |
| --- | --- | --- | --- |
| `production` | `m109-1` | `DOCUMENT_QUALITY` | `INCONCLUSIVE` → `PASS` |
| `production` | `m715-1` | `DOCUMENT_QUALITY` | `PASS` → `FAIL` |
| `production` | `n706` | `FAI_THROUGHPUT` | `FAIL` → `PASS` |

图纸目标页和尺寸数取自 `DOCUMENT_QUALITY` 的 Evidence，尺寸数按 `critical_mark_dimensions` 的条目计算。

| 用例 | 轨道 | `target_pages` 05 → 06 | 尺寸数 05 → 06 | 05 `DRAWING_CRITICAL_MARKS` | 06 `DRAWING_CRITICAL_MARKS` |
| --- | --- | --- | ---: | --- | --- |
| `m109-1` | `production` | `[6]` → `[6]` | 18 → 13 | `PASS` / `DRAWING_CRITICAL_MARKS_VALID` | `PASS` / `DRAWING_CRITICAL_MARKS_VALID` |
| `m715` | `production` | `[6]` → `[6]` | 4 → 4 | `PASS` / `DRAWING_CRITICAL_MARKS_VALID` | `PASS` / `DRAWING_CRITICAL_MARKS_VALID` |
| `m715-1` | `production` | `[6]` → `[6]` | 3 → 4 | `PASS` / `DRAWING_CRITICAL_MARKS_VALID` | `PASS` / `DRAWING_CRITICAL_MARKS_VALID` |
| `m109-2` | `gate_off` | `[6]` → `[6]` | 14 → 10 | `FAIL` / `CPK_VALUE_BELOW_THRESHOLD` | `FAIL` / `CPK_VALUE_BELOW_THRESHOLD` |

按轨道、用例和规则配对，`n` 为两轮均给出 `PASS`、`FAIL` 或 `INCONCLUSIVE` 的配对数。两轮均跳过的观测不纳入 `n`，`—` 表示该轨未计划此规则。`DOCUMENT_QUALITY` 未纳入黄金评分，仍计入翻转率。

| 规则 | 生产轨翻转率（翻转/n） | `gate_off` 翻转率（翻转/n） |
| --- | ---: | ---: |
| `COVER_SIGNATURES` | 0%（0/4） | 0%（0/1） |
| `COVER_TEMPLATE_IDENTITY` | 0%（0/5） | — |
| `CTQ_SECTION_PRESENT` | 0%（0/1） | 0%（0/1） |
| `CTQ_SETTING_ACTUAL_MATCH` | 0%（0/1） | 0%（0/1） |
| `DOCUMENT_PART_NUMBER_CONSISTENCY` | 0%（0/5） | 0%（0/1） |
| `DOCUMENT_QUALITY` | 50%（2/4） | 0%（0/1） |
| `DRAWING_CRITICAL_MARKS` | 0%（0/4） | 0%（0/1） |
| `FAI_THROUGHPUT` | 25%（1/4） | 0%（0/1） |
| `FILE_PART_NUMBER` | 0%（0/5） | 0%（0/1） |
| `FULL_DIMENSION_REPORT` | 0%（0/4） | 0%（0/1） |
| `MATERIAL_CERTIFICATE_PRESENT` | 0%（0/3） | 0%（0/1） |
| `MATERIAL_DECLARATION_BOM` | 0%（0/4） | 0%（0/1） |
| `MATERIAL_DECLARATION_REQUIRED_FIELDS` | 0%（0/4） | 0%（0/1） |
| `PROCESS_SECTION_PRESENT` | 0%（0/4） | 0%（0/1） |
| `RELIABILITY_REPORT` | 0%（0/4） | 0%（0/1） |
| `REQUIRED_SEALS` | 0%（0/4） | 0%（0/1） |
| `REVISION_HISTORY_PRESENT` | 0%（0/4） | 0%（0/1） |
| `ROHS_VALIDITY` | 0%（0/4） | 0%（0/1） |
| `TEMPLATE_SHEET_PAGE_PARITY` | 0%（0/4） | 0%（0/1） |

本次只有一对 A/A，观测差不能用作方差估计。运行会话曾因 Codex 登录失效中断，终端末尾日志未恢复，结果基于落盘记录和正式评分。

`m109-2` 的 `gate_off` 轨上，`DRAWING_CRITICAL_MARKS` 在 `slice-03`、`slice-05`、`slice-06` 均判 `FAIL`，`slice-04` 判 `INCONCLUSIVE`。三次 `FAIL` 的 Evidence 中，第 12 页尺寸 `3` 的 Cpk 均为 `1.33`，等于阈值，规则要求 Cpk 大于 `1.33`。主人已于 2026-12-12 确认等于 `1.33` 不算达标，`m109-2` 黄金改为 `FAIL`。 [`rules.py` 的 `_CPK_THRESHOLD` 判断](../letter-auto/src/letter_auto/v2/rules.py#L1147) · [修订黄金](goldens/case-ee8821a06dc5.json)

离线重评 `slice-05` 和 `slice-06` 得到相同的分轨结果。修订 `m109-2` 的 CPK 黄金后，两轮 `gate_off` 均从 4/5（漏报 0、误报 1）变为 5/5（漏报 0、误报 0）。重标 `n706` 的印章后，两轮生产轨均从 26/27（漏报 1、误报 0）变为 27/27（漏报 0、误报 0）。以 `slice-05` 为 `--baseline` 检查 `slice-06`，原黄金、修订 CPK 后和重标印章后的评分器门禁均通过，回归列表为空。

### P0 切片判定（2026-12-12）

主人于 2026-12-12 判定 P0 切片通过。S5–S7 按验收条目达成。S5 的评分器通过门禁、计分和输出一致性验证。S6 在选页修复后重做，所有预期翻转的注入均翻转且被评分器报出。S7 的 A/A 生产轨准确率差为 0 个百分点。

1. 本次只有一对 A/A，观测差不能用作方差估计。
2. 生产轨 27/27 包含 `m109-2` 的 Cpk 口径修正和 `n706` 第 7 页印章重标。按原黄金，选页修复使生产轨从 23/27 提升到 26/27，另 1 条来自印章重标。Cpk 口径修正影响 `gate_off` 诊断轨。
3. `slice-05` 和 `slice-06` 对应 `letter-auto` HEAD `5b7fc99` 加运行时的未提交改动（`dirty=true`），无法用单个干净提交标识这批评测结果。
4. 按本地 Git 引用，`letter-auto` 的 `5b7fc99` 和 `3f32c89` 仍只在本地 `v2-foundation` 分支上。

**扩展阶段（切片通过后按需）**：生产 PDF 只读拷贝与按内容族分集（D26、D29–D31、D66）→ 全量 Regression 基线 → Langfuse 推分（D13）→ 生产库 git_sha 列（D33）→ 测试方运行导入为参考基线（D55）。

**P1：失败归因**：补齐 Top 3 规则的黄金证据字段；对每个失败用例对照「真实 Evidence → Judge」和「黄金 Evidence → Judge」两种结论，定位故障在取证层还是 Judge 层；Probe 首次输出合法率（F16）作为指标。已知不稳定规则（2026-12-12 主人决定记到 P1）：DOCUMENT_QUALITY（S7 生产轨翻转 2/4）、FAI_THROUGHPUT（n706 在 slice-03/04/05/06 依次 PASS/FAIL/FAIL/PASS）。

### P1 第 1 片结果（2026-12-12）

主人于 2026-12-12 将 Top 3 定为 F14 的 FULL_DIMENSION_REPORT、DOCUMENT_QUALITY、REQUIRED_SEALS。运行 `.venv/bin/python -B -m harness.p1_replay` 输出只读报告。

`slice-05` 和 `slice-06` 各 90 条 JUDGED 的结论和原因码全部复现，生产轨各 72/72、`gate_off` 各 18/18。生产轨的 3 对翻转（`m109-1`、`m715-1` 的 DOCUMENT_QUALITY 和 `n706` 的 FAI_THROUGHPUT）均伴随 Evidence 变化，按本片口径归入取证层。`gate_off` 无翻转。5 份文档的 Top 3 共缺 15 项黄金证据，其中前两条规则共缺 10 条规则标注，REQUIRED_SEALS 的 5 条标注均为 `evidence: null`。

### P1 第 2 片（标注工具）

5 份原件共盲标 25 项。全尺寸报告、图纸质量各标 5 条规则（适用性、结论、可读性、缺陷对象），这两条规则和必备印章各补 5 项证据。全尺寸报告仍标有无及首页页码，按原表跨页有效数据行取首、中、末行（偶数取靠前中位），每行只录规格原文和 5 格样本的可读性。M109 两份第 9–11 页取第 1、37、73 行，M715 两份第 8 页取第 1、16、32 行（1–25、26-1 至 26-3、27-1 至 27-4 共 32 条），N706 第 14 页取第 1、8、16 行。

行号按实际数据行计数。M109 的跨页第 37 行对应第 10 页第 9 条（编号 34--2），不是编号 37。M715 两版的全尺寸报告抽样位置相同，但第 6 页厚度标注分别为 `*0.15` 和 `*0.15±0.03`，与 F10 的“其余 17 页逐页一致”有出入，核对时分别看各自原图。

M109、M715 的图纸均看第 6 页。N706 的 DOCUMENT_QUALITY 仅看目录第六项第 7–8 页，系统检查第 7–10 页，本次有意排除第七项关键材料图纸。印章看封面、图纸及材料宣告表首页，M109 看第 1、6、20 页，M715 看第 1、6、17 页，N706 看第 1、7–10、24 页。

运行 `.venv/bin/python -B -m harness.p1_annotation` 从清单和原件固定页表生成 `annotation/p1/{items,prefill}.json`，不读取运行记录。页面加载本批的 `items.json`，沿用 `annotation/img`，独立保存到 `p1_annotations`。主人确认后运行 `.venv/bin/python -B -m harness.p1_annotation ~/Downloads/annotations-p1.json`，校验后只向 `annotation/p1/goldens/` 写入合并候选，不覆盖已有文件。尚待主人标注。

### 第 2 片结果（2026-12-14）

主人完成 25 项盲标，已合并进 `goldens/`。规则标注从 30 条增至 40 条，补齐 15 项证据。离线重评沿用同两轮记录。

| 轮次与轨道 | 旧黄金准确率 | 新黄金准确率 | 新黄金漏报 | 新黄金误报 |
| --- | --- | --- | --- | --- |
| slice-05 生产 | 27/27 | 32/35 | 1 | 1 |
| slice-06 生产 | 27/27 | 32/35 | 1 | 2 |
| 两轮 gate_off 各自 | 5/5 | 6/7 | 1 | 0 |

旧黄金两轨均无漏报、误报。新旧黄金的文档执行失败均为 0。

- FULL_DIMENSION_REPORT 两轮均为 `m109-1`（生产）和 `m109-2`（gate_off）漏报，系统 INCONCLUSIVE，黄金 FAIL。其余三份均为双方 INCONCLUSIVE，按 D63 计正确且弃判合理。
- DOCUMENT_QUALITY 黄金均为 PASS。`n706` 两轮都误报 FAIL，`m109-1` 从不合理弃判转为 PASS，`m715-1` 从 PASS 转为误报 FAIL。

以 slice-05 为基线检查 slice-06，旧黄金门禁通过（退出码 0，`passed=true`，回归 `[]`），新黄金门禁未通过（退出码 1，`passed=false`，回归仅 `["false_alarms"]`）。门禁结果随黄金覆盖范围而变。旧黄金未覆盖图纸质量，该规则不计分。新黄金将其纳入计分后，`m715-1` 的 PASS → FAIL 使生产轨误报从 1 增至 2。P0 判定中的「S7 门禁通过」只在旧黄金下成立。

### 第 3 片结果（2026-12-16）

运行 `.venv/bin/python -B -m harness.p1_evidence` 离线对照。05、06 记录的 letter-auto HEAD / src diff SHA-256 为 `5b7fc990b3b6a77e404a2fe7b5d32547413586a7` / `6f10887696742fea8de4e3033fefff755d05400b547ba1eed3fb4a0760920898`，本次为 `532451663300a69eb6ee270a356faede6d40552d` / `9d6dc1db27e4bb317ccb663d13cb5804f39e270237e03dcc3fe921067e036e5b`。源码有变化。两轮先用原始 Evidence 核验，Top 3 每轮生产轨 12/12、gate_off 3/3 的结论及原因码均复现，才在副本上替换人工已标字段、重新校验模型并回放 Judge。

| 轮次与轨道 | 全尺寸 | 图纸质量 | 印章 | 印章可读性（不计分） |
| --- | --- | --- | --- | --- |
| 05 生产 | 74/80 | 41/44 | 45/45 | 15/15 |
| 06 生产 | 74/80 | 37/44 | 45/45 | 15/15 |
| 05、06 gate_off 各自 | 20/20 | 9/9 | 9/9 | 3/3 |

分母只含已标字段，系统缺失单列且计入分母，本次均缺 0 项。全尺寸比有无、首页和每份抽 3 行的规格（NFKC 去空白，保留公差）及每行 5 格可读性，不比实测值。每轮规格命中 9/15，差异均在两份 M715，样本可读性 75/75。图纸比目标页覆盖及逐页 7 个状态和问题清单，n706 仅看 7–8 页，每轮范围外 2 页。印章逐页比范围、数量和保留重复的无序墨色。

按方案 B，原始 8 项分歧中取证层 4 项、Judge 层 0 项、证据残缺 4 项。按轮次计数，除 m109-2 在 gate_off 外均为生产轨。

| 规则与用例 | 轮次 | 原判 → 替换后 | 黄金 | 归因 |
| --- | --- | --- | --- | --- |
| DOCUMENT_QUALITY m109-1 | 05 | INCONCLUSIVE → PASS | PASS | 取证层 |
| DOCUMENT_QUALITY n706 | 05、06 | FAIL → PASS | PASS | 取证层 |
| DOCUMENT_QUALITY m715-1 | 06 | FAIL → PASS | PASS | 取证层 |
| FULL_DIMENSION_REPORT m109-1 | 05、06 | INCONCLUSIVE → INCONCLUSIVE | FAIL | 残缺，不能定责 |
| FULL_DIMENSION_REPORT m109-2 | 05、06 | INCONCLUSIVE → INCONCLUSIVE | FAIL | 残缺，不能定责 |

现行 `drawing_overview.md:14` 约定印章不算遮挡问题，只有影响使用的非印章遮挡才报 `obstructed`。人工标注分别记录物理遮挡和影响使用的问题。对照和回放副本都将没有遮挡问题的物理遮挡映射为 `none`，保留人工标注原件。m715 两轮和 m715-1 在 05 均维持 PASS，替换后偏离为 0。

两份 M109 全尺寸抽样字段全部命中，但 Judge 读取报告有无和派生的 `issues`。缺全量尺寸和样本值，无法重建映射及问题清单，保留原派生结果的回放不能区分取证与 Judge 责任。

### 第 4 片（F16，2026-12-17）

已用离线替身验证采集与统计。真实合法率待下一次常规 S3。新记录的每条轨道包含 `probe_calls`，文档和轨道由外层记录标识，每项记录触发规则、Probe、阶段、页码、首态、应用重试次数、SDK 是否明确拒收和最后一次尝试的校验终态。只记录实际发起的提取任务。多页、裁剪分次计，内部重试、工具轮不重复计，缓存复用、本地路径、未发起和方向预处理排除。

- D 为直接合法，W 为仅解包（含代码围栏），L 为局部修复后合法（含图纸字段修复和全尺寸空值归一）。同时解包与局修只记 L。确定性补入的业务元数据不作为修复。
- I 为 SDK 明确拒收或首次成功响应的正文、结构、类型校验失败。即使之后成功也保留 I。仅有额外轮次等信号且无法确定首答时记 `unknown`。首请求未获模型答复的网络、超时和非 200 故障记 `transport`。两类均单列并排除出分母。
- 分母为 D+W+L+I，首次合法率为 D/分母，免重开率为 (D+W+L)/分母，零分母显示 N/A。缺少 `probe_calls` 的旧轨道显示未采集，空列表表示已采集但无任务。

运行 `.venv/bin/python -B -m harness.p1_first_pass records/<run_id>`，按文档、轨、Probe、阶段、页和触发规则展示，并按轨汇总。E2 只描述当轮样本，不改变评分门禁。两仓需同时使用带 F16 接缝的代码。

- **〔2026-12-19 修订〕**：保持 `D` 定义严格不变（直连 HTTP 的 Markdown 围栏仍记 `W`）。针对 SDK `output_format` 经合成工具 `StructuredOutput` 导致正常成功会话 `num_turns >= 2` 全部误落 `unknown`、`W` 无法区分围栏与套壳、以及双通道混算的问题：
  - `ProbeCall` 新增 `channel`（`sdk_extract` / `sdk_agent` / `direct_http`）与闭集 `first_pass_reasons`（`fence`、`prose`、`envelope`、`drop_owned`、`fold_repair`、`null_norm`、`so_rejected`、`so_multi_call`、`ended_without_tool`、`sdk_errors`、`unobserved_multi_turn`）；
  - `letter-auto` 改为 `_SdkStructuredOutputTracker` 流式追踪 `StructuredOutput` 调用与拒收，不再以 `num_turns > 1` 一刀切打 `ambiguous`；
  - `eval-harness`（`p1_first_pass.py`、`report.py`、`report_template.html`、`push_langfuse.py`）增加分通道统计、细因分布与口径说明条，旧记录按 `stage` 确定性推导通道，缺失细因显示 `—`。本轮不改直连 HTTP Prompt 与请求体。

### 现场问题转换与扩展阶段首轮基线（2026-12-18）

已完成现场报告转换（`harness/field_reports.py`）、内容族指纹（`harness/identity.py`，默认容差 `tol=2.5`）、生产只读同步（`harness/sync_prod.py`）、全量清单生成（`harness/build_manifest.py`）、测试方基线导入（`harness/import_history.py`）、Langfuse 脱敏推分（`harness/push_langfuse.py`）与 `letter-auto` 历史表 `git_sha` 列补齐（`cb7c771`）：

- **黄金与清单扩展**：全部 9 份 `field-reports/20*.md` 合并转为 5 份 Regression 用例，加上 2 份同内容族已退役 FM-848 Holdout 样本，新增 7 份黄金标注（共 **12 份用例 / 51 条 confirmed 规则**）。从生产机只读同步 216 份存储 PDF，去重后净增 23 份（11 Regression / 12 Holdout）；全量 `manifest.jsonl` 共 **73 份**（12 份已确认；待确认 Regression 48 份、Holdout 13 份 / 10 族），跨集泄漏检查为 0。
- **测试方参考基线（D55）**：从生产历史库只读导入 2026-12-10 主批（37 份，含 `batch_31b58b` 模板覆盖）至 `records/run-tester-20261210/`，稳定性复跑（12 份）至 `records/run-tester-20261210-repeat/`，n=2 翻转 **5/173**。
- **12 份已确认基线实跑（`records/expand-f16-baseline`，42m34s，0 文档执行失败）**：
  - 评分结果（`E1`）：生产轨准确率 **43/46**（适用性 46/46、判定覆盖 41/46、完成率 46/46；漏报 1 为 `m109-1` `FULL_DIMENSION_REPORT`、误报 1 为 `n706` `DOCUMENT_QUALITY`、诊断项 `m715-1` `DRAWING_CRITICAL_MARKS` 弃判 1、不合理弃判 0）；`gate_off` 诊断轨（3 份被拦文档）准确率 **5/7**。5 份现场报告 Regression 用例与 2 份退役 Holdout 样本在生产轨全部命中黄金结论。
  - F16 首答实测（`harness.p1_first_pass`）：生产轨首次严格直接合法 **0/54 (0.0%)**、免重开率 **46/54 (85.2%)**（D/W/L/I `0/46/0/8`，未知 `63`，应用重试 `6`，SDK 拒收 `1`，终态 `invalid: 5, success: 112`）；`gate_off` 首次合法 **0/20 (0.0%)**、免重开率 **15/20 (75.0%)**（D/W/L/I `0/15/0/5`，未知 `16`，应用重试 `3`，SDK 拒收 `2`）。外层包装（`W`）是首次合法率为 0% 的主要原因，直连全尺寸曾出现 `output_tokens=8192` 截断导致无 JSON。
  - Langfuse 推分：已将 `s3-slice-06`（`e0ae4d79...`，23 项分数）与 `expand-f16-baseline`（`13a24042...`，12 项用例元数据 + 46 项分数）推送至 `eval-harness-cases`，零 PDF/Evidence 上传。

### 全 8 模板哨兵与历史故障 14 份扩标基线（2026-12-19）

主人选定第 1 档（补齐 6 个空白模板 7 份）+ 第 2 档（剩余 `FM-821` 历史故障料号 7 份）= **14 份**，并采纳方案 A（P0 6 条 + `DOCUMENT_QUALITY`、`FULL_DIMENSION_REPORT`、`DRAWING_COLOR_DESCRIPTION` + 料号命中历史故障的已启用规则）。逐份目视核验封面后纠正了 7 份误用首检日的封面日期，`p104-cqz000-000` 按主人确认取 `FM-920`、`2025-05-18`（同页页脚与 PDF creationDate 为 `2026-05-18`），覆盖固化在 `harness/build_manifest.py:CONFIRMED_OVERRIDES`。同步放开 `export_goldens.py` 仅校验涉及条目，升级 `propose.py` 支持 `--profile scheme-a`、`--skip-goldens` 与按用例整组切批。

- **黄金与清单规模**：`manifest.jsonl` 仍为 73 份（**26 已确认 / 47 待确认**：待确认 Regression 34 + Holdout 13 份 / 10 族）；主人完成 4 批共 **113 条** 规则标注（盲标 64 / 预填 49，`needs_review` 0），全部校验入库。`goldens/` 现共 **26 份用例 / 164 条 confirmed 规则**，**全 8 个业务模板（`FM-818/819/820/821/822/823/872/920`）100% 覆盖**。
- **第 1 档全模板哨兵（`records/expand-t1-7`，19m22s，0 文档执行失败，0 gate 拦截）**：
  - 评分结果（`E1`）：准确率 **38/52 (73.1%)**、适用性 52/52、判定覆盖 41/52、完成率 52/52；漏报 2、误报 4、不合理弃判 1（`m110-cq3102-010` `DRAWING_COLOR_DESCRIPTION`）；Recall 4/6、Precision 4/8、`defect_objects_unavailable=8`。诊断项 `DRAWING_CRITICAL_MARKS` 弃判 5/5、`FULL_DIMENSION_REPORT` 弃判 5/5。
  - F36 首次获 `FM-819` 真实样本：`m109-cnq400-000` 与 `m110-cq3102-010` 的 `DRAWING_COLOR_DESCRIPTION` 均进入 `JUDGED`（0 次 `NOT_APPLICABLE`）。
  - F16 首答：production 首次直接合法 **0/45 (0.0%)**、免重开 **43/45 (95.6%)**（D/W/L/I `0/43/0/2`，未知 33，传输故障 1，应用重试 3）。
- **第 2 档 `FM-821` 历史故障（`records/expand-t2-7`，31m25s，0 文档执行失败，0 gate 拦截）**：
  - 评分结果（`E1`）：准确率 **44/61 (72.1%)**、适用性 61/61、判定覆盖 52/61、完成率 60/61（`m110-cnq400-000` `DRAWING_CRITICAL_MARKS` 走 `NOT_CHECKED/VALIDATION`）；漏报 6、误报 6、不合理弃判 0；Recall 5/11、Precision 5/11、`defect_objects_unavailable=11`。诊断项 `DRAWING_CRITICAL_MARKS` 弃判 2/7（已判 3/4）、`FULL_DIMENSION_REPORT` 弃判 6/7（已判 1/1）。
  - F16 首答：production 首次直接合法 **0/66 (0.0%)**、免重开 **57/66 (86.4%)**（D/W/L/I `0/57/0/9`，未知 42，传输故障 1，应用重试 6，SDK 拒收 2）。
- **14 份合计（`E1`，113 点位）**：准确率 **82/113 (72.6%)**，漏报 8、误报 10、不合理弃判 1、文档执行失败 0；Recall 9/17、Precision 9/19。按模板：`FM-819` 12/13、`FM-920` 6/8、`FM-822` 6/8、`FM-821` 44/61、`FM-818` 5/7、`FM-872` 5/8、`FM-823` 4/8。主要集中于：`FULL_DIMENSION_REPORT`（11/12 弃判、3 漏报）、`DRAWING_CRITICAL_MARKS`（7/12 弃判、2 漏报）、`DOCUMENT_PART_NUMBER_CONSISTENCY`（5 误报、1 漏报）、`REQUIRED_SEALS`（2 误报、2 漏报）与 `DOCUMENT_QUALITY`（3 误报）。

**P2：泛化**：PDF 层变形与缺陷注入（Evidence 层注入已在 P0，D67）；DeepEval GEval 评审核解释（独立依赖组，关闭遥测）；跨版本对比与门禁。

## 8. 影响推演

1. 停用规则会让覆盖率漂移；PAGE_SEQUENCE 是历史故障第 4 多的规则，停用期间这部分的标注不计分（D8）。
2. FM-821 会按文件名料号的前两位裁剪章节（EV-025/033），所以 manifest 必须保留原始文件名，不能只存 content_id。
3. 视觉规则的结果不稳定（M411 出现过两次解析结果不一致），需要跑 N≥2 次统计一致性，成本会成倍增加。
4. （F33 修正）全量 Regression 单份中位约 2 分钟、批次并发下 37 份约 1 小时，还要付模型费用。已定为日常按子集运行、发版前跑一次全量（D12）。代价是：公共工具（章节索引、OCR、`quantities.py`）改动带来的跨模板影响，要到发版前的全量才会暴露。所以改动公共工具时，子集应该取「用到该工具的所有规则」。
5. 回调接缝要保证 `model_dump` 不被后续代码修改：Evidence 是 frozen 模型还是可变模型，需要在实施时确认。
6. 批次共享一条 trace 的问题只影响生产侧；`run_experiment` 会为每个 task 单独建 trace，评测侧不受影响。
7. （第 10 轮）accepted_at 逐份取送检日期后，评测结论和生产当天重跑的结论会在 ROHS_VALIDITY 上分叉：生产仍用当天日期。这是有意为之，对照基线 0（D55，跑在 12-10）时，RoHS 要单独标注「日期口径不同」，不算差异。
8. （第 10 轮）gate 误拦一次会让一份文档的 15～20 条下游规则全部计错（D52），所以 COVER_TEMPLATE_IDENTITY 的任何改动都会在门禁上被放大；定向修复这条规则时，D39 的负对照必须覆盖全部模板。
9. （第 11 轮）Holdout 整族分集后预计不足 10 份（D66、D48），月度补样积累之前，泛化信号主要来自 Robustness 与新到的生产文档，两者在报告里分开写（D67）。

## 9. 澄清结果（2026-12-10 第 3 轮，用户确认）

| # | 问题 | 用户选择 | 落到方案的影响 |
|---|---|---|---|
| Q1 | 黄金标注流程 | **系统预标注 + 用户本人逐条确认** | D11；新增 P0 步骤 6 |
| Q2 | Holdout 来源 | **不保留生产副本，靠变形测试** | 维持 D9；F8 不动；Robustness 是唯一可扩充的泛化信号，P2 的优先级提高 |
| Q3 | 运行频率 | **手动触发 + 按规则子集；发版前跑一次全量；Judge 回放进 pytest** | D12；runner 要支持 `--rules` / `--docs` |
| Q4 | 结果存储 | **本地存完整记录 + 分数推到内网 Langfuse** | D13；新增 P0 步骤 0（冒烟） |

第 4 轮（grilling，2026-12-10）：

| # | 决策 | 备注 |
|---|---|---|
| D14 | 术语改为「评测记录（EvalRecord）/ 规则观测（RuleObservation）」，写入 `docs/CONTEXT.md`；本文中的 InspectionRecord / RuleRecord 都按此理解 | 避免与 EV-015 的「检测记录」混淆 |
| D15 | 黄金标注按**当前生效的规则口径**判定，新旧口径冲突时以最新为准（例如封面签字按 EV-024 的「任意 3 栏」判）；对规则本身的业务异议记入故障目录，标 `RULE_SPEC`，不计分 | 用户选 (a) |
| D16 | **〔第 11 轮：主键改为 (case_id, rule_id)→D61〕** 黄金标注主键为 `(content_id, template_id, rule_id)`；P0 每份 PDF 只标正确模板；「故意选错模板」归入 Robustness 的缺陷注入 | |
| D17 | 预标注分层：Top 3 规则和所有有历史故障的 (文档, 规则) 采用**盲标**（不显示系统结论），其余规则预填系统结论供快速确认；审阅页标明每条用的是哪种方式 | 修正 D11 的锚定偏差 |
| D18 | 同料号的多个文件**各自独立计算**，不按料号合并统计（料号只是其中一条规则的对象，不能代表整份文档） | 取消 Q6 建议的 family 字段 |
| D19 | 评测作为**独立的兄弟项目** `lettter-of-acknowledgment/eval-harness/`（自己的 git 和 venv，用 editable 安装引用 `../letter-auto`）。runner、score、goldens、records、挖掘数据、Judge 回放都放在这里；letter-auto 只增加回调接缝及其单测；每条评测记录都写入 letter-auto 的 git sha | 取代 §6 中的 `evals/` 与 `tests/evals/` 布局；Judge 回放不再随 letter-auto 的 pytest 自动执行（修正 Q3 中「进 pytest 每次跑」的说法） |
| D20 | **〔第 11 轮：已删除→D61〕** 去重只看文档内容身份：逐页内容完全一致的文件只保留一个用例，其余文件名记为副本；内容不同的都算独立用例 | 与料号无关 |
| D22 | **〔第 11 轮：补适用性层与弃判口径→D63〕** 黄金标注采用**分层事实**，不由人打分。每个 (文档, 模板, 规则) 标四层：① 结论；② 缺陷清单（reason_code + 缺陷对象）；③ 关键证据字段（允许只标一部分，P1 先标 Top 3 规则）；④ 可读性（可读 / 部分可读 / 不可读）。程序据此算出：结论准确率、缺陷召回率和精确率、证据字段正确率（可给部分分）、弃判合理率（INCONCLUSIVE 且可读性为不可读才算合理）。只有「审核解释质量」这一项用评分标准打分（P2，GEval） | 标注描述的是文档本身，不是某次输出，换版本后仍可复用；人工打分会随版本失效，且同一人前后打分也不一致 |
| D23 | **〔第 11 轮：→D63〕** 允许「可接受集合」：只用于可读性为「部分可读」的情况，集合最多两个值且必须指定首选，报告中单独列出数量；可读性为「可读」时只能有一个答案 | |
| D24 | **〔第 11 轮：已扩为六项→D62〕** 门禁要求三项都不恶化：漏报数、误报数、不合理弃判数（不合理弃判按 D22 的可读性判定） | Q8 |
| D25 | **修订对属于黄金数据集**：同一份承认书，用户为了满足要求修改前后的两个版本。两版各自完整标注黄金结论，另加一条修订对记录：被修改的页，以及预期结论会变化的规则；其余规则两版结论必须一致。M715(1)、M109 (1)/(2)、M111 (2)/(4)、M110 两份都按修订对处理 | 第 5 轮 Q10；术语见 `docs/CONTEXT.md`「修订对」 |
| D26 | **〔第 11 轮：推迟→D68〕** 生产上传目录里本地没有的约 22 份新文档纳入评测；与本地内容相同的不纳入 | 第 5 轮 Q11 |
| D27 | **〔第 11 轮：噪声底线改为 A/A→D64〕** 稳定性列为 P0 指标：选 5 份文档、每份跑 3 次，得出每条规则的翻转率，作为准确率的噪声底线；同时给生产历史库补 git sha | 第 5 轮 Q12；F22 |
| D28 | 黄金标注的模板号按文件名从生产历史库补齐，由用户逐条确认；文件名对不上的由用户手动指定。**已由 D51 细化：历史库模板只作提示，黄金模板按物料类别定** | 第 5 轮 Q13；F23 |
| D29 | **〔第 11 轮：分集改按内容族→D66〕** 新文档按调试暴露度分集：生产检测 ≤ 3 次且从未出现在挖掘案例中 → Holdout 候选；否则（如 CQ7100 / CQ7110 / CQ7010）→ Regression。名单交用户复核 | Q14 |
| D30 | **〔第 11 轮：→D69(d)〕** 原始文件名恢复：用封面料号 + 检测日期去匹配历史库的 filename，唯一匹配时采用；否则命名为 `<料号>.pdf` 并标记「合成文件名」，这些文档的 FILE_PART_NUMBER 不计分 | Q15；F26 |
| D31 | **〔第 11 轮：推迟→D68〕** 生产 PDF 只读拷贝到 `承认书智能检测-资料/{Holdout,Regression} Set/`，文件名用恢复后的原名；`eval-harness/manifest.jsonl` 记录来源（local/prod）、文档内容身份、修订对关系和调试暴露度 | Q16；用户已同意纳入 |
| D32 | 修订对的「预期会变的规则」由逐页 diff 加规则–页对应自动生成草稿，用户确认 | Q17 |
| D33 | **〔第 11 轮：推迟→D68〕** 生产侧只给 `letter_inspections` 加一列 `git_sha`（沿用 `history.py` 的幂等补列），Report 和 SSE 不变 | Q18 |
| D34 | **〔第 11 轮：并入 A/A→D68〕** 稳定性基线用 5 份文档：M109 (1)、M109 (2)、N706、M725、一份 FM-819，每份跑 3 次 | Q19 |
| D35 | eval-harness 只在本地 git init，不配置 remote；PDF、records/、mining/ 不进 git；goldens/、manifest.jsonl、代码与 spec 进 git | Q20 |
| D36 | **〔第 11 轮：先推迟→D68；Q56 用户要求点选式页面，已在切片 S4 实现〕** 标注使用本地交互标注页（artifact，带存储）：左侧关键页截图，右侧逐条点选结论、可读性、缺陷；盲标条目隐藏系统结论；自动保存，由脚本导出 goldens | Q21 |
| D37 | 预注册实验卡 + 配对对照：用于合并决策的评测，开跑前写 `experiments/<日期>-<slug>.md` 冻结候选 sha / 基线 sha、文档与规则子集、运行配置（与生产一致，含 `doc_<uuid>` 形式的 document_ref）、排除规则、晋级阈值；两个 sha 在同一批文档、同一配置下各跑一遍再比较；跑完不改阈值 | Q22；Cursor eval playbook 第 1 步 |
| D38 | **〔第 11 轮：汇总通道已删除→D66〕** Holdout 黄金标注放在 eval-harness 内（`goldens/holdout/`），而不是资料目录。修复任务只拿到按规则汇总的结果；letter-auto 的 AGENTS.md 禁止读取；事后按会话记录审计。「谁来看逐份差异」已由 D47 确定 | Q24（用户把位置改为 eval-harness） |
| D39 | 定向修复规则 R 时，子集必须同时包含：(a) R 当前判错的文档；(b) R 黄金结论为 PASS 的文档（负对照）；(c) 固定哨兵集，每个模板 2 份。(a) 为空时视为遇到天花板，这次评测不能证明改进 | Q25 |
| D40 | 差分复核：没有 confirmed 黄金标注的 (文档, 规则)，如果候选版与基线版结论不同，就进入复核清单（不计分），推送到标注页由用户裁决，裁决结果沉淀为黄金标注 | Q26 |
| D41 | 防止机械确认：标注页每轮最多 40 条；混入约 5% 的哨兵题（已确认过的条目），答错则本轮全部重审；预填模式下系统结论默认折叠，先看截图才能展开 | Q27；小盖推文「SDD 对抗」 |
| D42 | **〔第 11 轮：改称溯源覆盖检查→D69(e)〕** P1 增加证据溯源核查：Extract / Agent 类 Probe 在 Evidence 里声明的页码，必须在 trace 中有对应的工具读取或渲染记录，否则计为「溯源违规」 | Q28；playbook 第 6 步 |
| D43 | ITT 口径：整份文档崩溃或超时时，它所有应执行规则都按判错计入分母；报告先给 ITT 结果，再给排除崩溃后的结果 | Q29 |
| D44 | P2 的 judge：用与读图模型（qwen）不同厂商的模型（Claude）；只看脱敏标签；做成对比较时交换 A/B 位置跑两轮，结论翻转的算平局；检查长度偏好 | Q30；补充 D2 |
| D45 | 每份评测报告以「晋级 / 裁剪 / 否决」建议结尾，并附 3～5 对脱敏的「基线 vs 候选」样本；每个标题数字标证据阶、作用范围和结论上限（D58） | Q31 |
| D46 | **〔第 11 轮：不再改写准确率→D64〕** 不稳定规则用 pass^k 计分：基线翻转率 ≥ 10% 的规则，在受影响文档上跑 3 次，3 次全对才算这对 (文档, 规则) 正确；确定性规则只跑 1 次。阈值先用 D55 的测试方 n=2 数据给初值（F32：REQUIRED_SEALS 2/12），再用 D27/D34 实测校准 | Q23 |
| D47 | **〔第 11 轮：汇总通道已删除→D66〕** Holdout 逐份差异写到 `reports/holdout/<run>.md`（不进 git），只供用户在发版评审时查看；修复任务只拿按规则汇总的计数。用户据某份文档的错误细节安排修复后，该文档在 manifest 标为「已退役」并转入 Regression；报告注明 Holdout 剩余份数 | Q32 |
| D48 | Holdout 补充：每月一次从服务器**只读**拷出当月新上传、内容与已有数据不重复的 PDF 作为 Holdout 候选（与 D26 同一动作，不改生产代码）；剩余少于 10 份时 Holdout 只做定性预警，不报百分比 | Q33 选 (b) |
| D49 | 「不能读 Holdout」约束的是**修改 letter-auto 检测逻辑的会话**；搭建或维护 eval-harness 的会话可以读写，但同一会话内不得再改检测逻辑。按会话记录审计 | Q34 |
| D50 | 封面标 FM-848 的两份文档（M109-CN5040-010、M111-CN5030-010，均在 Holdout）按 FM-821 处理，并建立已知的 FM-848 → FM-821 映射；「封面表单号与所选模板不一致」作为 `COVER_TEMPLATE_IDENTITY` 的明确 FAIL 理由。D39 的哨兵集改为：FM-821 2 份、FM-819 2 份、其余每个模板 1 份，共约 10 份 | Q35 选 (a)；本地 42 份的模板分布见 F27 |
| D21 | **〔第 11 轮：不再自动失效→D69(b)〕** 每条黄金标注记录确认时依据的口径版本（该规则当时最新的 EV 节点）；该规则有新 EV 落地后，它的标注自动标记为「待复核」、不计分，评分报告列出待复核数量 | |

第 10 轮（测试方报告，2026-12-11）：

| # | 决策 | 备注 |
|---|---|---|
| D51 | 黄金标注的模板按「这类物料应该用的模板」确定，由用户确认。封面印刷的表单号和历史库多数票只作提示；它们与应用模板不一致时，这件事本身记为一条信号写进标注条目。M109-CNQ403-010(2) 的黄金为：FM-821 下 COVER_TEMPLATE_IDENTITY = FAIL | Q36；F29、F31；细化 D28。按印刷号定模板是循环论证：用被检对象自己的说法定检查口径 |
| D52 | **〔第 11 轮：根因与影响分开→D65〕** gate 规则（当前只有 COVER_TEMPLATE_IDENTITY）的计分：黄金 FAIL、系统 FAIL → 下游规则不计分；黄金 PASS、系统 FAIL（误拦）→ 被拦下的应执行下游规则全部计为判错，与 D43 同口径；黄金 FAIL、系统 PASS（漏拦）→ gate 记一次漏报，下游结果不进主指标 | Q37；F30 |
| D53 | **〔第 11 轮：不再按黄金筛选→D65〕** 「关闭 gate」诊断轨：覆盖所有黄金 gate 为 FAIL 的文档。系统已拦下的，补跑一次不含 COVER_TEMPLATE_IDENTITY 的显式子集；系统没拦下的，直接用原运行的下游结果。单独列报，不进 gate 指标和门禁，不代表生产行为。实施时在步骤 4 对所有系统判 gate FAIL 的文档补跑，标注完成后再按黄金筛选。目前受影响 3 份：两份 FM-848 文档、M109(2) | Q38；显式子集不含 gate 时 `last_gate=-1`，规则全部并发执行，不用改代码（`inspection.py:143-173`、`:608-615`） |
| D54 | **〔第 11 轮：→D69(c)〕** `accepted_at` 改为逐份固定（取代 D8 的单一固定日期）：取封面 DATE；封面没有日期时，取该文档在生产上第一次检测的日期。值和来源（`cover_date` / `first_prod_inspection`）记在 manifest 里，只此一处；扫描封面由标注页展示封面截图，用户确认日期。records 中的 accepted_at 与 manifest 不一致时，这条记录不计分。「RoHS 有效期是否为 1 年」按 D15 记为 `RULE_SPEC`，交业务方确认 | Q39；F34。评测问的是「送检当天系统该判什么」 |
| D55 | **〔第 11 轮：降为参考基线、推迟→D68〕** 测试方 12-10 的运行导入为基线 0：`records/run-tester-20261210/`（版本 04f3ed5，批次见 F28，只有规则级结论，没有 Evidence），从生产库只读查询。用途：① 第一份对照基线；② 用 batch_05ed0a 的 12 份 n=2 数据给出 D46 pass^k 阈值的初值；③ 报告里疑似误报线索对应的（文档，规则）组合进入优先盲标队列。D34 的稳定性基线照常做 | Q40；F28、F32、F35 |
| D56 | 新增报告分组维度「物料族类」：manifest 增加 `material_family`；37 份沿用测试方报告附录的 19 类，新文档在标注时由用户指定。报告同时按模板和物料族类分组，只做分组展示，不合并计数（与 D18 一致） | Q41；术语见 `../letter-auto/docs/CONTEXT.md`「物料族类」 |
| D57 | **〔第 11 轮：弃判率不得上升→D62〕** 诊断项：FULL_DIMENSION_REPORT、DRAWING_CRITICAL_MARKS 在产品决定是否参与准出之前，单独列在报告的「诊断项」一节，看两个指标：弃判率（目标是逐步降低）、做出判定那部分的正确率。不计入 D24 门禁的「不合理弃判」；它们判错的 FAIL / PASS 仍计入漏报和误报 | Q42；F35：两条规则各有 28 份 INCONCLUSIVE，不单列会占满门禁的弃判项 |
| D58 | 报告里每个标题数字都标三项：证据阶（E1 有黄金确认 / E2 单次执行 / E2(n=k) 重复执行 / E3 执行日志）、作用范围、结论上限（如「n=4，不外推」）。补充 D45 | Q43；借鉴测试方报告第 9 页 |
| D59 | 正对照：37 份里没有一份全部通过，「系统该判通过」这条路径从未被验证过。修订对里修改后的版本（如 M109(1)）作为「应该全部 PASS」的候选，优先标注；黄金仍逐条确认，不预设结论。业务上最终签样通过的名单如果拿得到，作为更可靠的正对照补入 | Q44；用户未单独作答，按推荐处理（2026-12-11） |
| D60 | 现场问题记录：用户修复现场问题后，按 `field-reports/_TEMPLATE.md` 记录为 `field-reports/<日期>-<料号>-<规则>.md`（YAML 头 + 自由正文）。转换规则：文档归入 Regression 并写 manifest；`expected` / `defects` / `readability` 直接作为该（文档，模板，规则）的 confirmed 黄金标注（用户本人确认，符合 D10）；修复段进入故障目录，字段名与 `mining/merged.jsonl` 一致。与 mining 不同，field-reports 进 git；`assets/` 下的报告 JSON 不进 | 2026-12-11 用户要求；修复不等 P0，记录格式先行 |

第 11 轮（外部评审消融，2026-12-11）：

| # | 决策 | 备注 |
|---|---|---|
| D61 | 身份拆成三个概念：`file_sha256` 标识具体文件；`content_family_id` 把同内容、修订版、派生文档归为一族，只用于分集和防泄漏；`case_id` = (file_sha256, 原始文件名, 模板, accepted_at)。D20 删除：sha 不同即不同用例。逐页带容差指纹（D5）只用来找相似、归族。黄金主键（D16）改为 (case_id, rule_id) | Q45；F18：渲染相近的页可能一个有文字层、一个没有，执行路径不同 |
| D62 | 门禁扩为六项（取代 D24）：漏报、误报、不合理弃判、文档执行失败都不增；判定覆盖率（应执行规则中给出 PASS / FAIL 的比例）、应执行规则完成率（被裁剪或判不适用的应执行规则算未完成）都不降。D57 诊断项改为弃判率不得上升。`test_score.py` 固化评审反例：全部改判 INCONCLUSIVE 的候选版必须被门禁拦下 | Q46；防止靠「不判」刷指标 |
| D63 | 黄金标注加「规则适用性」层 `applicable`：黄金适用而系统判不适用或裁剪，计判错。合理弃判扩为：可读性不是「可读」，或标注写明 `evidence_conflict` 及理由；业务异议按 D15 记 `RULE_SPEC`。缺陷按（rule_id，缺陷对象）匹配，reason_code 一致性单列为契约检查，不计分。修订 D22、D23 | Q47；F36 |
| D64 | 准确率（单次运行）、翻转率、pass^k 分开报告；D46 不再用「3 次全对」改写准确率，pass^k 作独立可靠性指标。噪声底线改为 A/A：同一 sha、同一批用例跑两遍的准确率差（取代 D27 的翻转率口径）；F32 只作先验 | Q48 |
| D65 | 根因事件与受影响规则分开：gate 误拦、扫描页 OCR 准备失败、整份崩溃或超时统一建模。端到端指标按受影响规则计（沿用 D43、D52），归因报告只计 1 次根因并列受影响规则数；EvalRecord 记录文档级事件，规则观测引用它。D53 诊断轨不再按黄金筛选：系统判 gate FAIL 的文档全部保留，含误拦 | Q49；`inspection.py:706` |
| D66 | Holdout 按内容族整族分集：族内任一份被调试过（生产检测 > 3 次，或出现在挖掘案例、现场记录中），整族归 Regression。Holdout 只在发版评审时运行，不参与日常修复循环，修复会话不获得任何 Holdout 结果（删除 D38、D47 的按规则汇总通道）。AGENTS.md 的禁令是软约束，做自动化修复时改由独立评测进程读取 Holdout | Q50；F20：M111-CN5030-010、N302 在生产存储里有其他版本，预计退出 Holdout，D48「少于 10 份只做定性」立即生效 |
| D67 | P0 只做最小 Robustness：Evidence 层注入（改 CPK、日期挪到阈值上下、构造缺签名的 Evidence → Judge 必须翻转 → 评分器必须报出）+ 天然对照（M109 修订对、M715 旋转页）。PDF 层变形器留在 P2。D9 措辞改为：Robustness 证明对指定变形的鲁棒性，不等于泛化能力，报告分开写 | Q51；F38 |
| D68 | **〔规则清单见 D70〕** 纵向切片取代原 §7：5 份用例 × 6 条规则，约 30 条黄金标注，直接编辑 JSON。推迟：Langfuse（D13）、生产库 git_sha 列（D33）、标注页（D36）、生产拷贝与分集（D26、D29–D31）、基线 0 导入（D55，降为参考基线，不作晋级门禁基线）；D34 并入 A/A。切片通过标准：评分器报出全部注入错误、A/A 噪声底线已测出、Judge 回放可复现 | Q52；执行细节见 §7 |
| D69 | 零散修订：(a) 回调载荷类型 RuleObservation 定义在 letter-auto，harness 的 EvalRecord 包住它；回调覆盖被 `_rule_params` 裁剪的规则和 FILE_PART_NUMBER 前置块（F37）。(b) D21 改为只有业务口径变化才触发重标，由用户判定。(c) D54 无法确认送检日期的用例，只隔离日期类规则。(d) D30 合成文件名的用例 FILE_PART_NUMBER 不计分；封面料号存疑时，整份按受裁剪影响处理。(e) D42 改称「溯源覆盖检查」，不作真实性证明。(f) F36 记为疑似产品缺陷，切片跑出 Evidence 后确认，本轮不修。(g) D8 运行快照补：工作区是否干净、依赖锁哈希、实际模型配置 | Q53；(g) 来自消融表 L2 |
| D70 | 切片规则以 DOCUMENT_PART_NUMBER_CONSISTENCY 替换 FULL_DIMENSION_REPORT：CPK 由 DRAWING_CRITICAL_MARKS 检查，它已覆盖诊断项分支（F39）；替换进来的规则在 gate 前执行，覆盖「被拦文档上的计分」，且测试方 17/37 FAIL 多为疑似误报（F30、F35） | Q54（2026-12-11 用户接受） |
| D71 | **评测环境严格按 letter-auto/uv.lock 安装**（D8、D19 的实现细节）：`setup_env.sh` 用 `uv export --frozen` 导出锁定版本再装，编辑式引用 letter-auto 且 `--no-deps`；`pyproject.toml` 不声明依赖，禁用 `uv sync` / `uv add`。`run.py` 开跑前比对已安装版本与锁文件（按环境标记过滤），不一致即拒绝运行。原因：editable 引用只引用源码，不继承依赖锁；第一次 S3 运行时 `uv sync` 解析出 langfuse 5.3.0 / pymupdf 2.2（生产锁定 4.14.4 / 1.28.2），`LF.TRACE_INPUT` 直接报 AttributeError，而 PDF 解析库大版本不同即使不报错也会让结论与生产不可比 | S3 实测；阻性对照：注入 httpx 漂移后运行被拒绝（退出码 2，无记录写入） |
| D72 | **黄金标注一律按用例的 accepted_at 判**，包括日期敏感规则（ROHS_VALIDITY）；评测运行传同一 accepted_at（D54）。“运行当天”口径只出现在 Evidence 层注入（D67）。后续标注轮次，日期敏感规则的条目要在标注页显示送检日期（待做；本轮 30 条已用复核修正） | Q57（2026-12-11 用户选择送检日期口径）；F40 |

新增决策（第 3 轮）：

| # | 决策 | 理由 / 约束 |
|---|---|---|
| D11 | 标注流程：runner 先跑一遍，生成 `annotation_status: "proposed"` 的预标注（结论、reason_code、Evidence 摘要、关联的历史案例、关键页码）；用户逐条改为 `confirmed` 或填写修正值。先做有历史故障记录的 15 个料号。确认界面默认是一个只读的 HTML 审阅页 + 编辑 JSON，P0 实施时再确认是否需要可点选的页面 | 预标注会把系统当前的结论作为默认值，有锚定偏差。缓解办法：审阅页把历史故障案例和低置信 Evidence 排在前面，并附上关键页截图，让人对照原图确认 |
| D12 | 子集运行：`runner --rules X,Y --docs <content_id…>`，按模板拆分后再调用 `run_inspection(rule_ids=...)` | `assemble_plan` 对跨模板的显式子集会报错，所以必须先用 `template_rule_ids(template_id)` 过滤；子集运行时覆盖率只统计被选中的规则 |
| D13 | **〔第 11 轮：推迟→D68〕** Langfuse：本地 `records/` 是唯一权威来源；`score.py` 生成分数后，可选推送到 Langfuse（dataset item = content_id，run 名称 = git sha + 配置摘要）。推送失败不影响本地结果 | F6：服务端没开 v4 写入模式，先做冒烟；如果冒烟失败，就退到用 v1 API 直接写 score，或者只存本地，都不阻塞 P0 |

## 10. 产物索引

- 框架调研：`../letter-auto/docs/research/评测框架选型-一手资料调研.md`
- 现场问题记录模板：`field-reports/_TEMPLATE.md`（D60）
- 挖掘合并结果：`mining/merged.jsonl`（336 条）；分来源原始文件在 `mining/*.jsonl` 和 `round2/*.jsonl`

## Comments

- 2026-12-10 第 1 轮：选型与根本原因；会话挖掘 45 条。
- 2026-12-10 第 2 轮：挖掘扩充到 336 条，取证层占比由 71% 修正为 56%，JUDGE_LOGIC 提升到 P0；用户确认点检表 PDF 无法找回，改为 D9。
- 2026-12-10 第 3 轮：Q1 预标注 + 本人确认；Q2 不保留生产副本；Q3 手动触发并按规则子集运行；Q4 本地存储 + 分数推到 Langfuse。新增 D11–D13、P0 步骤 0 和 6。
- 2026-12-10 第 4–7 轮（grilling）：D14–D36；修正 F10（M715 是旋转一页的修订版）；新增生产样本事实 F20–F26；§5–§7 改写为终版。
- 2026-12-10 第 8–9 轮：借鉴 Cursor eval playbook 与小盖推文，新增 D37–D49（预注册、负对照、差分复核、防机械确认、ITT、Holdout 治理）；D50 FM-848 → FM-821。
- 2026-12-11 第 10 轮：测试方《泛化能力评测报告》→ F28–F35；D51–D59（黄金模板按物料类别定、gate 计分与诊断轨、逐份 accepted_at、基线 0、物料族类、诊断项、证据阶、正对照）；Q44 用户未单独作答，按推荐处理。
- 2026-12-11 第 11 轮：外部评审消融→ F36–F39；D61–D69（身份三分、门禁六项、适用性层、三指标分开与 A/A、根因事件、Holdout 整族分集、Evidence 层注入、纵向切片、零散修订）；已受影响的旧决策在行首标注「〔第 11 轮：…〕」。
