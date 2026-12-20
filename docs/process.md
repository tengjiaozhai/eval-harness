# process

| 批次 | 准确率 | 适用性 | 判定覆盖 | 完成率 | 漏报 | 误报 | 不合理弃判 | Recall | Precision | 文档失败 |
| --- | --- | --- | --- | --- | ---: | ---: | ---: | --- | --- | ---: |
| `expand-t1-7`（6 个新模板） | 38/52 (73.1%) | 52/52 | 41/52 | 52/52 | 2 | 4 | 1 | 4/6 | 4/8 | 0 |
| `expand-t2-7`（`FM-821` 历史故障） | 44/61 (72.1%) | 61/61 | 52/61 | 60/61 | 6 | 6 | 0 | 5/11 | 5/11 | 0 |
| 14 份合计 | 82/113 (72.6%) | 113/113 | 93/113 | 112/113 | 8 | 10 | 1 | 9/17 | 9/19 | 0 |
| `baseline-26-v1`（干净 `9fb57aa`，`cloud`/`vlm`，**统一基线**） | 125/159 (78.6%) | 159/159 | 135/159 | 156/159 | 8 | 12 | 2 | 17/25 | 17/29 | 0 |

*(注：`baseline-26-v1` 另含 `gate_off` 3 份，原判 5/7、误报 1、漏报 1；2026-12-20 更新 `DRAWING_CRITICAL_MARKS` 为 ≥ 1.33 并去掉第 2–4 步后，离线回放 `gate_off` 升为 6/7、误报归 0。`baseline-26-v1` 的 F16 首答脱盲后 `production` `unknown` 由旧三批 138 条骤降至 2 条。以下按 `/explain-bug-fix` 的 **SCQA × STAR** 结构先写 **S（正常机制）+ T/C（任务目标与异常影响）+ Q（核心疑问与证据缺口）**，**A（修复方案与新旧代码对照）** 与 **R（验证结果）** 留待逐条澄清并实施后回填。)*

---

## 全局基线背景（`baseline-26-v1` · 2026-12-20）

- **S（Situation / 正常机制）**：`letter-auto` 对供应链承认书 PDF 按模板运行 20 条规则（当前停用 `PAGE_SEQUENCE`、`ALL_CAVITIES_COVERED`），沿 `Probe → Evidence → Judge(rules.py) → Verdict` 产出结论；`eval-harness` 在固定配置（`letter-auto` `9fb57aa`、`MINERU_ENGINE=cloud`/`vlm`、`qwen3.8-max`、逐份 `accepted_at`）下对 26 份全 8 模板已确认样本做端到端计分（E1 单次），并同步采集 F16 首答契约指标（E2 单次，`sdk_extract` / `sdk_agent` / `direct_http` 三通道）。
- **T/C（Task & Complication / 异常总览）**：全 8 模板 0 文档执行失败、适用性 100%，但准确率停在 **78.6%（125/159）**、Precision 仅 **58.6%**（误报 12）、Recall **68.0%**（漏报 8）、判定覆盖 **84.9%**；F16 上 `sdk_extract` 首次合法率 **68.6%（83/121）**、`sdk_agent` **82.4%（28/34）**、`direct_http` **0.0%（0/149）**。误差高度集中在下面 6 个问题簇，而不是均匀分布。
- **证据边界**：本节全部数据来自单次运行 `records/baseline-26-v1/`（无 `n≥2` 翻转率）；`defect_objects_unavailable=29`，规则结论之外暂无法自动核验缺陷对象定位；部分底层触发原因（如模型具体哪一字段失败、页码为何选到 p95）**尚未回查 Probe 源码与 Trace**，已逐项标为「证据缺口」。

---

## Top 1：`DOCUMENT_QUALITY` — 误报王 + `sdk_extract` 最大契约故障点

- **S（正常机制）**：规则定位正式 2D 图纸页，经 `sdk_extract` 通道调用 `drawing_page_quality`（`output_format` 强制 JSON Schema）观察分辨率、清晰度、裁切与影响阅读的非印章遮挡；按既有 `drawing_overview.md:14` 约定，印章不算遮挡缺陷，只有影响使用的非印章遮挡才报 `obstructed`。
- **T/C（异常与影响）**：
  - **业务层**：18 份样本仅 **10/18** 命中，**8 误报 / 0 漏报**（占全局 12 次误报的 **2/3**，是 Precision 仅 58.6% 的头号元凶）：
    - `p101-cry020-000` (FM-872, p16/17)、`m715` (FM-821, p6)、`m411-cs7030-001` (FM-821, p6)、`m411-cph021-001` (FM-821, p6)、`m110-cnq400-000` (FM-821, p6)、`n706` (FM-820, p9/10)、`n402-crp000-020` (FM-823, p23)、`m109-cs9040-000` (FM-821, p95)。
    - 缺陷文案聚类：**7/8** 报“小字/公差表像素化模糊”；**4/8** 报“红/蓝印章覆盖文字或尺寸”（`p101`、`m715`、`m411-cs7030`、`n706`）；**2/8** 选页范围明显越界（`n706` 黄金仅标 p7–8 但系统判 p9/10；`m109-cs9040-000` 系统竟去判 p95 工序/管理表及底部裁切）。
  - **F16 契约层**：`drawing_page_quality` 共 43 次调用，仅 `25 D`，却产生 **11 次 `I`（11 次重试，占 `sdk_extract` 全部 14 次 `I` 的 79%）、4 次 `W(envelope)`、3 次 `L(fold_repair)`**，直接拖慢整批耗时。
- **Q（核心疑问与证据缺口）**：
  1. 7/8 “小字模糊”是整页送图分辨率不足（如纯矢量 CAD 图 `n402` 被压糊），还是视觉模型对“清晰度阈值”过度保守？*(证据缺口：未对照实际送图 DPI 与原图裁剪，需查 `drawing_page_quality` 的 `input_resolver`。)*
  2. 4/8 印章遮挡为何违背 `drawing_overview.md:14` 约定仍被写进 `issues`？是 Prompt 表述模糊，还是 Judge 未过滤印章类 issue？*(证据缺口：待读 Prompt 与 `rules.py` 对应 Judge。)*
  3. `m109-cs9040-000` 为何选到 p95、`n706` 为何含 p9/10？*(证据缺口：待查目标页定位逻辑。)*
  4. 11 次 `I` 重试的具体 Pydantic/Shape 错误字段是什么？（`probe_calls` 按隐私红线不存错误原文，需回查本地运行日志/Langfuse。）
- **A / R**：*待澄清优化方向后实施并回填。*

---

## Top 2：`FULL_DIMENSION_REPORT` + `drawing_dimensions` — 弃判黑洞 + 超时重灾区

- **S（正常机制）**：`drawing_dimensions` 走 `direct_http`（`/v1/messages`，`qwen3.8-max`，`thinking: disabled`，`max_tokens=8192`）分别提取图纸尺寸（`drawing`）和报告测量行（`report`），再由确定性代码完成公差解析、尺寸匹配与实测值越界判断。
- **T/C（异常与影响）**：
  - **业务层**：16 份仅 **6/16** 命中，**14/16 弃判（5 合理 / 9 不合理，诊断项单列）、4 漏报、1 未完成**：
    - `m109-1`（漏报，DIM 57/58 公差不符被吞成 `INCONCLUSIVE`）、`m721-cq5000-003`（漏报，p7 有 5 行空样本被吞成 `INCONCLUSIVE`）、`m110-cnq400-000`（漏报，DIM 16/23 超差 3.032/2.332 且首行公称值不符被吞成 `INCONCLUSIVE`）、`m601-cq3100-003`（漏报，`NOT_CHECKED / timeout`）。
    - 系统报错集中于三类：① 公差解析失败（如 `150.00+0.075`、`31.370/-0.06`）；② 可测尺寸误判为“倒角/孔标注不可测”（`2.6`、`7.2`、`0.3`、`8-∅3.8`、`C0.2 max`）；③ 序号重排/主子多图导致整表“找不到对应”。
  - **F16 契约层**：`direct_http` 全部 **5 次 `transport`**（`m111-cn5030` p7/p10、`m411-cs7030-001` p6、`m601-cq3100-003` p3、`m411-cn5027` p9）和 **2 次 `I`**（`m109-cn5040` p7/p10，日志已证实 `output_tokens=8192` 截断无 JSON）全部落在这里；另外 `51/51` 次成功 `W` 全是 **`fence`（Markdown 代码围栏）**。
- **Q（核心疑问与证据缺口）**：
  1. 哪些失败应先修确定性匹配/公差解析（成本低、零模型风险），哪些需要拆分输出或调高 `max_tokens`/超时以消除 `8192` 截断？
  2. 为何部分图纸有明确“报告行缺样本/实测值超差”却因个别辅助尺寸无法匹配而整规则弃判？是否应改为“明确硬缺陷（超差/空样本）优先于未匹配 `INCONCLUSIVE`”？
  3. *(证据缺口：`m601`、`m111`、`m411` 的 `transport` 具体是网关超时还是 8192 慢响应，需对照 HTTP 耗时与 `output_tokens` 日志。)*
- **A / R**：*待澄清优化方向后实施并回填。*

---

## Top 3：`DRAWING_CRITICAL_MARKS` — 弃判与 Agent 不稳定（口径已更新，取证层待修）

- **S（正常机制）**：`cpk_validation` 走 `sdk_agent` 多轮 MCP PDF 工具循环（`max_turns=15`）查找重点尺寸标记与 CPK 表。2026-12-20 已按新口径修改 `rules.py`（去掉第 2–4 步，仅校验：无标记 → `INCONCLUSIVE`；有可读 CPK 值时 `< 1.33` 才 `FAIL`，`= 1.33` 与无可读数值均 `PASS`）。
- **T/C（异常与影响）**：
  - `baseline-26-v1`（旧规则 `9fb57aa`）16 份中 **10/16** 命中、**5/16 弃判**（`p104`、`p237`、`n402`、`m109-cs9040`、`m601`，全报 `DRAWING_MARKS_UNVERIFIED`）、**2 未完成**（`p101-cry020-000` `SDK_ERROR` 实为 `max_turns=15`；`m725-cnm000-002` `VALIDATION` 结构校验失败）。
  - **已证实的口径收益**：离线回放 `baseline-26-v1` 落盘 Evidence 后，`gate_off m109-2`（`Cpk=1.33`）、`m111-cn5030`（`1.33`）、`m411-cn5027`（`1.33`）全部 `FAIL → PASS`。
- **Q（核心疑问与证据缺口）**：
  1. 既然新口径不再强求与 CPK 表对应，是否应同步精简 `cpk_validation.md` / `max_turns` 工具预算，避免 Agent 把 15 轮耗光在查表匹配上（如 `p101`）？
  2. `p104`、`p237`、`n402`、`m109-cs9040` 图纸明明有 `*` / 球标重点尺寸，为什么 Agent 仍返回 `marks_found=false`？*(证据缺口：待查 `cpk_validation` 的导航页与读图分辨率。)*
- **A / R**：*Judge 口径调整（选项 A）已落地并经离线回放验证；Agent 取证层优化待澄清后实施。*

---

## Top 4：`REQUIRED_SEALS` + `seal_region` — 边界页与骑缝章判断

- **S（正常机制）**：`seal_region` 走 `direct_http`（Coarse-to-Fine 快慢路径，EV-047）检查封面、2D 图纸与材料宣告表是否具备清晰有效彩章。
- **T/C（异常与影响）**：
  - **业务层**：20 份中 **16/20** 命中，**2 误报、2 漏报**：
    - 误报 2 例：`p104-cqz000-000` (FM-920) 多查了 p34–38/40/41 非正式 2D 子页；`n102-cq6a00-000` (FM-821) 多查了 p13–19 GBR 层图。
    - 漏报 2 例：`m109-cs9040-000` (FM-821) 漏查 p8–14 共 7 页无章子件 2D 图；`m601-cq3100-003` (FM-818) 把 p4/p5 边缘骑缝章残片判成有效完整章。
  - **F16 契约层**：`96/96` 次全落 `W(fence)`（0 `I`、0 `transport`），靠解包 100% 兜住。
- **Q（核心疑问与证据缺口）**：
  1. 跨样本的“正式 2D 图纸 vs 子页/GBR/子件图”页范围规则怎么统一表达（对照 `p104` 不查子页 vs `m109-cs9040` 必查子件图）？*(证据缺口：待查 `seal_region` 目标页选择器与模板配置。)*
  2. 骑缝章残片如何在 Prompt 或像素规则里与完整章区分？
  3. 是否收紧 `seal_region.md` 禁 Markdown 围栏（同时覆盖 `drawing_dimensions` 的 `vision_dimension_extract.md`）以清理 `147/149` `fence`？
- **A / R**：*待澄清优化方向后实施并回填。*

---

## Top 5：`DOCUMENT_PART_NUMBER_CONSISTENCY` — OCR 误识与漏识并存

- **S（正常机制）**：对比封面/内页（原生文本 + OCR）提取的料号与文件名料号。
- **T/C（异常与影响）**：20 份中 **16/20** 命中，**2 误报、2 漏报**：
  - 误报 2 例（均为 OCR 误识）：`m721-cq5000-003`（p9 `B721-008000-003`、p19 `M721-C05000-003`，原件为 `M721-CQ5000-003`）；`n402-crp000-020`（p32 `N402-CRP000-024`，原件末位 `0` 紧贴竖框线被 OCR 误识为 `4`）。
  - 漏报 2 例：`m109-cnq400-000`（p4 标题栏并列 `CNQ400/401/402`，新口径判 FAIL）；`m110-cnq400-000`（p6 扫描图纸实印 `M110-CNQ040-001`，系统未识出）。
  - *(注：2026-12-20 改判 `FAIL` 的 4 条里，`p101`/`n102`/`m411-cs7030` 已恰好被系统命中 `FAIL`，仅 `m109-cnq400-000` 漏报。)*
- **Q（核心疑问与证据缺口）**：
  1. 对 `m721`、`n402` 这类仅差 1–2 字符且处于 OCR 噪声源的疑似不一致，是否引入“原生文本层交叉核验或局部高清视觉复核”消假阳性？
  2. `m110-cnq400-000` p6 漏识是因为扫描页未走 OCR、还是正则未命中标题栏料号框？*(证据缺口：待查 `m110-cnq400-000` p6 提取文本。)*
- **A / R**：*待澄清优化方向后实施并回填。*

---

## Top 6：F16 契约与长尾规则（高 ROI 小手术）

- **S / T / C**：
  - `signature_region`（`sdk_extract`）：23 次调用中 **`16 W(envelope) / 6 D / 1 I(so_rejected)`** — **70%** 被 `CoverSignaturesObservation` json-string 套壳。
  - `reliability_report`（`sdk_agent`）：20 次调用中 **`3 I(so_rejected) + 1 unknown(max_turns=15)`**（`p104-cqz000-000` 未取到结果）。
  - `COVER_TEMPLATE_IDENTITY`：`m715` 1 次不合理弃判（`FORM_FIELDS_UNREADABLE`，另一份 `n205-csa000` 不计分也弃判）。
  - `DRAWING_COLOR_DESCRIPTION`：`m110-cq3102-010` 1 次不合理弃判（`DRAWING_COLOR_UNVERIFIABLE`，漏读标题/颜色栏「青金石蓝」）。
- **Q（核心疑问与证据缺口）**：
  1. `signature_region` 的 `CoverSignaturesObservation` 套壳能否用 `output_format` schema 调整或 Prompt 收紧直接消除（对比 `cover_identity` 13/13 全 `D`）？
  2. `reliability_report` 的 3 次 `so_rejected` 具体是 `json_parse` 还是 `schema_mismatch`？*(证据缺口：待查 Langfuse `extract.sdk_json_parse_failures` / `schema_mismatch_failures`。)*
- **A / R**：*待澄清优化方向后实施并回填。*
