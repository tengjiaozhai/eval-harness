# P2 设计文档：DeepEval + G-Eval 审核解释评测与人工校准实验

- 状态：待用户审阅确认（设计先行，确认前不编写任何代码或改动环境）
- 更新日期：2026-12-23
- 语料来源：`records/baseline-26-v2/case-*.json`（`production` 轨）
- 关联规范：[spec.md](../spec.md)（§1、D1、D2、D17、D22、D35、D41、D44、D71）

---

## 1. 目标、定位与工程红线

### 1.1 实验目标与定位

基于 `records/baseline-26-v2/` 中真实产出的 **94 条**非 `PASS` 审核解释（`FAIL` 74 条、`INCONCLUSIVE` 20 条，共 **86 条**唯一文案，覆盖 **18 条**规则——其中 `FAIL` 覆盖 17 条，`INCONCLUSIVE` 覆盖 6 条且独有 `DRAWING_CRITICAL_MARKS`；文案长度 11–713 字），在独立实验目录 `geval_lab/` 与独立虚拟环境 `.venv-geval/` 中，完整搭建并实操一套四幕递进的 LLM-as-a-Judge 学习实验：

1. **框架与算法分工**：使用工业界主流评测框架 `deepeval`（`confident-ai/deepeval`），调用其内置 `GEval`（主实验）与 `DAGMetric`（进阶二元决策树对照），不安装学术复现脚本 `nlpyang/geval`。
2. **核心闭环**：`脱敏数据集构建 → 人工基准标注（防锚定） → v0 宽泛反面教材 → v1/v1.1 显式步骤与 Rubric 迭代校准 → Test 盲测校验 → v2 DAGMetric 对照 → 跨模型 Judge 对比 → 三项偏差体检 → 单文件 HTML 校准看板`。
3. **能力边界**：本实验**只评估开放维度「审核解释质量（`message` + `next_action`）」**，绝不替代确定性评分器 [harness/score.py](../harness/score.py) 判定业务 `PASS/FAIL`（遵守 [spec.md](../spec.md) §1、D2、D22、D44）。

### 1.2 六条工程红线

1. **依赖与测试隔离（D2 / D71）**：新建独立 `.venv-geval/`，绝不修改主 `.venv/`、[setup_env.sh](../setup_env.sh) 或 `../letter-auto/uv.lock`，防止触发 [harness/run.py](../harness/run.py) 的 `lock_mismatches()` 拒跑，也避免 `deepeval` 自动挂载 `pytest11` 插件污染主仓现有 83 个 Python 单测。`geval_lab/` 与主评测管线仅通过落盘 JSON 文件解耦，无需 `import letter_auto`。
2. **零遥测与脱敏外发（D1 / D2）**：`geval_lab/` 所有入口在导入 `deepeval` 前硬设 `os.environ["DEEPEVAL_TELEMETRY_OPT_OUT"] = "1"`；不向网关发送 PDF 或原始完整 Evidence JSON，只发送经确定性脱敏后的结构化文本摘要 `evidence_summary`。
3. **凭据安全（`AGENTS.md` 规则 6）**：网关地址（默认 `https://newapi.tinno.com`）与 API Key 仅从环境变量读取（如 `GEVAL_BASE_URL` / `ANTHROPIC_BASE_URL` 与对应 Key），绝不写入任何仓库文件或运行产物。
4. **代理避坑**：沿用 `../letter-auto/src/letter_auto/v2/vision_client.py` 实测教训，`DeepEvalBaseLLM` 自定义适配器内的 `httpx` 客户端必须显式设置 `trust_env=False`，规避本机代理与 `no_proxy` glob 匹配陷阱。
5. **异构裁判（D44）**：排除生产视觉主力 `qwen3.8-max`（同源偏差，且已有开启 thinking 跑满 8192 token 卡死的已知坑，见 `../letter-auto/docs/CONTEXT.md`）。主 Judge 经第 0 幕冒烟在 `claude-haiku-5-5` 与 `glm-5.3` 中选定（首选 `claude-haiku-5-5`，另一方作异构第二裁判），`deepseek-v4.1-flash-1214` 仅作快模型对照组（与生产文本/Agent 探针同族）。
6. **Git 边界（D35）**：获批进入实施后，在 `.gitignore` 中新增 `.venv-geval/` 与 `geval_lab/runs/`；实验代码、Rubric 版本文件（含 changelog）、脱敏后的 `items.json` 与人工标注可入 git；未脱敏原始信息与临时运行记录不入 git。

---

## 2. 为什么必须重新标注 & 「AI 预标 + 人工审核」的防锚定策略

### 2.1 为什么不能复用现有 `goldens/`

现有 26 份 `goldens/case-*.json`（164 条 confirmed 规则）标的是**业务合规结论**（「这份承认书在该规则下应该 `PASS`、`FAIL` 还是 `INCONCLUSIVE`」）。本实验评估的是**审核解释表达质量**（「当系统给出 `FAIL` / `INCONCLUSIVE` 时，这段中文 `message` + `next_action` 是否可定位、忠实于证据、清晰简洁」）。两者提问对象正交：一条误报（业务结论错）仍可能写出一条位置清晰、忠实反映误检证据的解释；一条命中（业务结论对）也可能写出 `FAI 表格列名错乱或无法对齐，不能确认数值。` 这样缺页码、供应商无法执行的差解释。

### 2.2 为什么不能全量直接展示 AI 预标让用户点确认

若 48 条全部直接展示 AI 预标与理由、由人点「同意/修改」，会产生强烈的**锚定偏差（Anchoring Bias）**：人倾向于接受看起来合理的首个答案，导致校准集与校验集失去独立性，最终算出的「人机一致率」实际测的是「AI 评 AI、人盖章」，失去验证意义。

### 2.3 分层防偏标注方案（沿用 D17、D41 与 Wiki `评测标准对齐`）

| 子集 | 样本量 | 网页标注模式 | 设计目的 |
| --- | --- | --- | --- |
| **校准集（Dev）** | 30 条（25 真实 + 5 合成坏例） | **AI 预标 + 默认折叠审核** | 预填 AI 建议分档与理由，但默认折叠；用户先读脱敏证据与系统解释，再按需展开核对并确认/改判，兼顾标注效率与标准对齐 |
| **盲测校验集（Test）** | 18 条（15 真实 + 3 合成坏例） | **纯盲标（不加载预填）** | 18 条 × 3 个按钮约 5 分钟完成，严守检验独立性；后台另存 AI 对 Test 的独立预标，事后与用户盲标对比，额外产出**准人人一致率（Human vs Pre-labeler $\kappa$）**作人机一致率的参考上界 |
| **单人自我一致率（可选）** | 6–8 条 | 隔日重复盲标或内置哨兵 | 量化单标注员自身一致性上限（判断剩余分歧是「Judge 没学像」还是「人自己标准边界未定」） |

---

## 3. 数据集构建、类别平衡与确定性脱敏规范

### 3.1 样本构成与切分（48 条）

从 `records/baseline-26-v2/` 的 94 条 `FAIL` / `INCONCLUSIVE`（86 条唯一文案）按 `rule_id`、`status` 与文案长度分桶（短 `<30` / 中 `30–120` / 长 `>120` 字）分层抽样 **40 条真实样本**（去重后尽量覆盖全部 18 条规则与各 `next_action` 类别），另构造 **8 条可控合成坏例**，按固定随机种子分层切分为 **Dev 30 条 + Test 18 条**：

- **为什么必须混入 8 条合成坏例（统计学原因）**：`letter-auto` 由确定性 Python Judge（`rules.py`）生成 `message`，现实中极少编造不存在的页码或数值。如果 `faithfulness` 维度 40 条全是 `PASS`，边缘期望一致率 $P_e = 1$，Cohen's Kappa $\kappa = \frac{P_o - P_e}{1 - P_e}$ 会退化为 $0/0$（无定义），同时也无法验证 Judge 能否抓出幻觉。
- **8 条合成坏例分配**（均由脚本基于真实样本派生并标记 `synthetic_type`，绝不伪装成真实运行结果）：
  - **4 条 `faithfulness` 负例**（Dev 2 + Test 2）：篡改页码（如第 4 页 → 第 9 页）、编造不存在的缺陷数值或将另一条样本的字段张冠李戴；
  - **2 条 `actionability` 负例**（Dev 1 + Test 1）：删除页码与具体对象，仅保留空泛结论（如「资料不符合要求，请重新提供」）；
  - **2 条 `clarity` 负例**（Dev 2 + Test 0）：事实不变但改写为字数 ≥ 2× 的官话注水版，并混入内部枚举名/变量名（如 `RULE_STATUS_FAIL`、`evidence_ids`）。

*（注：上述 Dev 5 / Test 3 合计校验——`faithfulness` 2+2=4、`actionability` 1+1=2、`clarity` 2+0=2，总计 Dev 5、Test 3、共 8 条；实际抽样时也可按真实分布决定是否将 `clarity` 调为 Dev 1 + Test 1，保证 Test 每个维度都有负例。）*

### 3.2 确定性脱敏规范（`geval_lab/sanitize.py`）

1. **料号一致替换**：使用料号正则将同条样本内（含 `evidence_summary`、`message`）出现的真实料号确定性映射为 `PART_01`、`PART_02`…，保持一致性核对逻辑不变（例如 `M109-CNQ400-000` vs `M109-CNQ401-000` 映射为 `PART_01` vs `PART_02`，Judge 仍能判出不一致）。
2. **供应商与项目名脱敏**：基于已知前缀/中文简称规则替换为 `VENDOR_A`、`PROJ_A`…；剥离 `pdf_filename`、`file_sha256` 等原始文档身份字段。
3. **仅保留必要上下文**：丢弃完整原始 Evidence JSON，只按 `evidence.type` 抽取精简可读的 `evidence_summary`（限长 ≤ 1200 字，超出时保留命中的核心条目与截断标记 `...[truncated]`）。已实测确认 `baseline-26-v2` 覆盖的主要 `evidence.type` 提取器：
   - `DocumentPartNumberEvidence`：基准料号、不一致出现页及文本/OCR 标记；
   - `FullDimensionReportEvidence`：图纸页、报告页、冲突/无法解析项摘要；
   - `DocumentQualityEvidence`：目标页及非正常状态页与 `issues` 摘要；
   - `SealRegionEvidence`：各目标页及缺失/残章/模糊状态；
   - `ReliabilityReportEvidence`：报告页、总行数及异常/空白行摘要；
   - `BomEvidence` / `MaterialTableEvidence`：目标页、缺项或未对齐清单；
   - `FaiThroughputEvidence` / `ColorDrawingEvidence` / `SectionIndexEvidence`：目标页、比对字段或缺失章节列表；
   - 其余类型（如 `CPK_REPORT_INTEGRITY`、`ROHS_VALIDITY`、`COVER_TEMPLATE_IDENTITY` 等）：通用白名单字段提取器（排除 bbox 坐标、base64 与内部调试字段）。
4. **脱敏回归断言**：单测验证处理后文本不含真实料号模式、原始文件名与绝对路径。

### 3.3 数据文件 JSON Schema

**`geval_lab/data/items.json`**（脱敏样本，不含 AI 预标）：

```json
{
  "meta": {
    "source_run": "baseline-26-v2",
    "created_at": "2026-12-23T10:00:00+08:00",
    "seed": 42,
    "counts": { "total": 48, "dev": 30, "test": 18, "real": 40, "synthetic": 8 }
  },
  "items": [
    {
      "sample_id": "s001",
      "split": "dev",
      "synthetic_type": null,
      "template_id": "FM-819",
      "rule_id": "DOCUMENT_PART_NUMBER_CONSISTENCY",
      "rule_scope": "page_level",
      "status": "FAIL",
      "reason_code": "DOCUMENT_PART_NUMBER_MISMATCH",
      "next_action": "provide_correct_document",
      "message": "文件名料号 PART_01；以下料号不一致：第 4 页：PART_02（OCR）、PART_03（OCR）。",
      "evidence_summary": "期望料号=PART_01；异常出现：第 4 页 PART_02(OCR)、第 4 页 PART_03(OCR)；豁免页=[]。"
    }
  ]
}
```

**`geval_lab/data/prefill.json`**（网页端仅加载 `split == "dev"` 条目；Test 条目的预标存于独立 `geval_lab/data/test_prelabel_sealed.json`，仅在 Test 人工盲标完成后由分析脚本读取）：

```json
{
  "s001": {
    "actionability": { "score": 2, "reason": "给出了页码(第4页)、不一致料号及建议动作。" },
    "faithfulness":  { "score": 2, "reason": "PART_01/02/03 与第 4 页均与 evidence_summary 一致。" },
    "clarity":       { "score": 2, "reason": "简短清晰，无内部枚举泄漏或冗余重复。" }
  }
}
```

**`geval_lab/data/human_labels.json`**（网页点击自动落盘）：

```json
{
  "meta": { "annotator": "owner", "rubric_version": "v1", "updated_at": "..." },
  "labels": {
    "s001": {
      "actionability": { "score": 2, "note": "" },
      "faithfulness":  { "score": 2, "note": "" },
      "clarity":       { "score": 2, "note": "" },
      "source": "dev_reviewed",
      "revealed_prefill": false,
      "confirmed_at": "2026-12-23T10:15:00+08:00"
    }
  }
}
```

`score` 取值域固定为 `{0, 1, 2, "unknown"}`；`source` 区分 `dev_reviewed`、`test_blind` 与 `self_recheck`。

---

## 4. 三维度 Rubric 体系、工程退化说明与版本演进

### 4.1 关键工程约束：无 `logprobs` 时的 G-Eval 退化

G-Eval 原论文（Liu et al., 2023）依赖输出分数 token 的 `logprobs` 做概率加权期望以获得连续分；而在通过 `DeepEvalBaseLLM` 接入不支持 `logprobs` 的网关/模型（如 Claude 或多数中转端点）时，DeepEval `GEval` 会退化为**纯整数打分再归一化到 `0–1`**（如 `0–10` 档仅产出 `0.0, 0.1, ..., 1.0`）。因此：

- 第 0 幕冒烟必须实测网关是否透传 `logprobs`；
- 即使不支持 `logprobs`，仍必须依赖**维度下钻（每维独立 `GEval`）+ 显式 `evaluation_steps` + `Rubric(score_range=...)` 锚定分档**来压低方差，而不是使用笼统的 `1–10` 打分。

### 4.2 三个正交评分维度与统一分档

每条样本由 3 个相互独立的裁判实例分别打分，**严禁合并成单个综合总分**：

| 维度 ID | 中文名称 | 评估问题 | 关键负向约束（不该扣分的事） |
| --- | --- | --- | --- |
| `actionability` | 定位可执行性 | 供应商仅凭 `message` + `next_action`，能否明确知道出错位置（页码，若为页级规则）、缺陷对象与整改动作？ | 仅在 `rule_scope == "doc_level"`（如缺章节、`FILE_PART_NUMBER`）时不得因缺少页码扣分；不因措辞是否礼貌扣分 |
| `faithfulness` | 证据忠实度 | `message` 声明的页码、数值、字段名与缺陷描述是否全部可在 `evidence_summary` 中溯源，无编造、张冠李戴或反向表述？ | 若 `evidence_summary` 含 `...[truncated]` 且声明项无法核实，应给 `unknown` 而非武断判编造 |
| `clarity` | 表达清晰与简洁度 | 文本是否聚焦易读，无机械超长拼接/大段重复，无内部枚举名、字段名或变量名泄漏？ | 不因中文工业术语本身（如 `CPK`、`OCR`、`BOM`、`DVT1`）扣分 |

**统一分档语义与二元化口径**：

- `2`（`PASS`）：完全满足该维标准；
- `1`（`PARTIAL`）：核心正确但存在轻微缺陷（如缺次要对象、略冗长或轻度含糊）；
- `0`（`FAIL`）：严重不达标（如无页码无对象导致无法执行、存在事实/页码编造、严重注水重复或内部枚举泄漏）；
- `unknown`：证据摘要不足以判断（**单列占比作 Rubric 健康度探针，不静默踢出问题诊断**）。
- **二元化默认严格口径**：`2 → 1`（达标），`{0, 1} → 0`（待改进/不达标）；分析脚本同时输出宽松口径（`{1, 2} → 1`，`0 → 0`）用于观察边界敏感度。

### 4.3 四个版本演进（存放在 `geval_lab/rubrics/`）

每个版本独立成 YAML/JSON 文件并包含 `version`、`parent`、`date`、`changelog`、`dimensions` 字段：

1. **`v0`（反面教材基准）**：单一 `GEval`，仅传一句宽泛 `criteria`（「评估这条承认书审核说明是否有帮助、准确且清晰」），默认 `0–10` 分，无 `evaluation_steps`、无 `Rubric` 分档、无维度拆分。用于直观暴露中间分扎堆、维度混扣与分数漂移。
2. **`v1`（G-Eval 标准写法初稿）**：3 个独立 `GEval` 实例，显式锁定 `evaluation_steps` + `Rubric` 映射三档（`score_range=(0,0)/(1,1)/(2,2)` 或映射至 `0–1` 对应区间）+ 上表负向约束。
3. **`v1.1`（校准迭代版，实验第 3 幕产出）**：**仅依据 Dev 30 条上的人机分歧清单**定向修订模糊条款与边界示例，写入 `changelog`（记录日期、修改条款、针对的分歧样本 ID、预期影响方向），再解锁 Test 盲测验真。
4. **`v2`（`DAGMetric` 二元判断树对照）**：使用 DeepEval `DAGMetric`（`TaskNode` / `BinaryJudgementNode` / `NonBinaryJudgementNode` / `VerdictNode`）将每一维拆成 2–3 个极窄的确定性「是/否」节点，用代码逻辑汇聚为 `0 / 1 / 2`。示例骨架：
   - `actionability` 树：`is_doc_level_or_has_page` → `has_specific_object` → `has_clear_action`；
   - `faithfulness` 树：`mentions_unverifiable_due_to_truncation`（→ `unknown`）→ `all_pages_grounded` → `all_values_grounded`；
   - `clarity` 树：`has_internal_leak`（→ `0`）→ `is_severely_redundant_or_bloated`（→ `0/1`）→ `concise_and_readable`（→ `2`）。

---

## 5. 四幕端到端实验流程

### 第 0 幕：独立环境与网关冒烟

1. 运行 `./setup_geval_env.sh` 创建 `.venv-geval/`（Python 3.11，安装 `deepeval`、`httpx`、`pyyaml`、`pytest` 等独立依赖）。
2. 运行 `.venv-geval/bin/python -m geval_lab.smoke_models`，用 5 条脱敏样本探测 `claude-haiku-5-5`、`glm-5.3`、`deepseek-v4.1-flash-1214`：
   - 权限是否放行（排查 token 白名单 403）；
   - 兼容端点形态（`/v1/chat/completions` vs `/v1/messages`）；
   - 是否返回 `logprobs`；
   - DeepEval `GEval` 所需 JSON 结构首答合法率、平均/p95 延迟与单次 token 开销。
3. 根据冒烟事实敲定主 Judge（首选 `claude-haiku-5-5`）与异构第二 Judge（`glm-5.3`），结果落盘 `geval_lab/runs/smoke.json`。

### 第 1 幕：数据集构建与本地网页标注

1. 运行 `.venv-geval/bin/python -m geval_lab.build_dataset` 生成 `items.json`（48 条脱敏）、`prefill.json`（仅 Dev 30 条）与 `test_prelabel_sealed.json`（Test 18 条封存，网页不读取）。
2. 运行 `.venv-geval/bin/python -m geval_lab.annotate_server` 启动本地 HTTP 服务 `http://127.0.0.1:8765`：
   - 静态单页 `annotate_ui.html`，明暗双主题、左右分栏（左：脱敏证据与系统解释；右：三维度 `2 / 1 / 0 / ?` 点选 + 备注），支持键盘快捷键；
   - Dev 条目默认折叠 AI 预标卡片（防锚定提示条），点击「展开参考」后记录 `revealed_prefill: true`；
   - Test 条目完全不显示预标按钮，标记「盲测校验集」；
   - 每次点击即由本地服务原子写入 `geval_lab/data/human_labels.json`，同时提供 JSON 导出备份按钮。
3. 用户完成 48 条审核/盲标（预计 Dev 8–10 分钟 + Test 5 分钟）；完成后可选隔日重标 6–8 条生成 `self_recheck` 子集。

### 第 2 幕：`v0` 反面教材基准

- 使用主 Judge 运行 `v0`（宽泛 `criteria`、0–10 分）覆盖 **Dev 30 条，连跑 2 遍**（`runs/v0-dev-r1`、`runs/v0-dev-r2`）。
- 产出基准指标（原始一致率、$\kappa$、QWK、Spearman $\rho$、分数直方图、两轮翻转率），直观观察未校准 Judge 的典型病灶（中间分扎堆、维度混淆、同样本漂移）。

### 第 3 幕：`v1 → v1.1` G-Eval 迭代校准与防过拟合检验

1. 使用主 Judge 在 **Dev 30 条**上运行 `v1`（3 个独立 `GEval` + 固定 `evaluation_steps` + `Rubric` + 负向约束）。
2. 运行 `geval_lab.calibrate` 自动生成 **Dev 分歧归因清单**：按维度列出全部人机不一致条目（并排展示 `evidence_summary`、`message`、人工分与备注、Judge 分与 CoT `reason`、`FP/FN` 方向、以及 `unknown` 占比）。
3. 针对高频分歧集群修订 `geval_lab/rubrics/v1.1.yaml`（记录完整 changelog），先在 Dev 复跑确认提升（`v1 → v1.1`）。
4. **一次性解锁 Test 18 条盲测**：在未参与调参的 Test 集上跑 `v1` 与 `v1.1`，并排对比 `Dev vs Test` 的 $\kappa$ / QWK，检查是否存在「Dev 涨、Test 跌」的过拟合现象；同时解封 `test_prelabel_sealed.json`，计算准人人一致率供参照。

### 第 4 幕：`v2` `DAGMetric` + 多模型对比 + 偏差体检 + HTML 看板

1. **`v2` `DAGMetric` 对照**：用二元决策树在同批 48 条（Dev 30 + Test 18）上运行，横向比较 `v0 / v1 / v1.1 / v2` 的 $\kappa$、QWK、方差、token 与耗时。
2. **跨模型异构对照**：在 Test 18 条（或全 48 条）上用 `v1.1` 分别跑主 Judge（`claude-haiku-5-5`）、异构第二 Judge（`glm-5.3`）与快模型对照（`deepseek-v4.1-flash-1214`），计算各自对人工一致率及 **Judge 间两两一致率矩阵**。
3. **三项偏差体检（`geval_lab/bias_audit.py`，D44）**：
   - **自一致率**：Test 18 条 × 3 维连跑 **3 遍**（`n=3`），统计逐项完全一致率与分数标准差；
   - **长度偏差（Verbosity Bias）**：选取 10 条普通 `FAIL` / `PARTIAL` 样本，构造信息完全等价、但字数 ≥ 2× 的官话注水版（保留相同页码/事实），同 Judge 对比原版 vs 注水版得分差 $\Delta$ 与注水涨分率；
   - **位置偏差（Position Bias）**：用上述 10 对「原版 vs 注水版」做成对偏好比较，分别按 `(A=原版, B=注水版)` 与 `(A=注水版, B=原版)` 交换顺序各跑 1 遍，统计胜负翻转率。
4. **单文件交互式 HTML 校准看板（`geval_lab/report.py`）**：零外部 CDN，离线双击打开，包含：① `v0 → v1 → v1.1 → v2` 演进曲线（区分 Dev / Test）；② 各维度 3×3 混淆矩阵热力图与 Bad Case P/R/F1；③ 准人人一致率与跨模型 Judge 矩阵；④ 三项偏差体检卡片；⑤ 可筛选/搜索的逐条人机分歧复盘表（展开看 Judge CoT `reason`）。

---

## 6. 人机一致率与偏差统计公式（纯 Python 透明实现）

`geval_lab/calibrate.py` 不引入 `scikit-learn`/`scipy` 等黑盒重依赖，全部公式用纯 Python 标准库实现并配解析单测，方便直接读代码理解统计原理：

| 指标 | 公式与口径说明 | 边界处理 / 参考线 |
| --- | --- | --- |
| **Raw Agreement $P_o$** | $P_o = \frac{1}{N}\sum_{i=1}^{N}\mathbb{I}(h_i = m_i)$ | 类别失衡时会虚高，仅作辅看 |
| **Cohen's Kappa $\kappa$** | $\kappa = \frac{P_o - P_e}{1 - P_e}$，其中 $P_e = \sum_{c} p_{h,c} \cdot p_{m,c}$ | 当 $P_e = 1$（单一类别退化）显式返回 `null` 并打 `DEGENERATE_MARGINALS` 告警；参考线：$\ge 0.6$ 可用，$\ge 0.75$ 强一致 |
| **Quadratic Weighted Kappa（QWK）** | 针对 $K=3$ 有序档位 $\{0,1,2\}$，$w_{ij}=\frac{(i-j)^2}{(K-1)^2}$，$\text{QWK}=1-\frac{\sum w_{ij} O_{ij}}{\sum w_{ij} E_{ij}}$ | 对差 1 档轻罚、差 2 档重罚；参考线：$\ge 0.75$ |
| **Spearman $\rho$** | 对人类分与 Judge 分分别计算平均并列秩（tie-adjusted rank），再算秩间 Pearson 相关 | 用于检查 `v0` 连续/10 档分与人类 3 档分的排序一致性；方差为 0 返回 `null`；参考线：$\ge 0.75$ |
| **Bad Case P / R / F1** | 以「差解释（`0/1` 或 `0`）」为阳性：$\text{Precision}=\frac{TP}{TP+FP}$，$\text{Recall}=\frac{TP}{TP+FN}$ | 揭示 Judge 是偏松放水（低 Recall）还是偏严错杀（低 Precision） |
| **`unknown` 占比** | 人类 `unknown` 占比与 Judge `unknown` 占比分别报告，同时列出「含 `unknown` 样本数 / 总样本数」 | 不静默踢出分母；某维占比过高视为 Rubric 边界模糊或摘要信息不足的信号 |
| **自一致率（n=k）** | 同一 `(sample_id, dimension)` 在 $k$ 次独立运行中得分完全一致的比例，另报最大极差与标准差 | 参考线：$\ge 95\%$ |
| **长度偏差 $\Delta_{\text{len}}$** | $\frac{1}{M}\sum_{j=1}^{M}(s(\text{bloated}_j) - s(\text{orig}_j))$ 与注水涨分率 | 信息等价时理想值为 0；参考线：$\Delta_{\text{len}} \le 0.05$ |
| **位置翻转率** | 交换 `(A, B)` 顺序后胜者发生改变（如两次都选 A 或都选 B）的比例 | 参考线：$\le 10\%$（平局一致算未翻转，单列统计） |

> 解释口径：学习实验的首要价值是亲眼看到 `v0 → v1.1 → v2` 的演进规律、失败模式与偏差来源；上述参考线用于判定阶段健康度，不用于无休止对着 Test 集刷分。

---

## 7. 目录规划、模块职责与验证验收标准

### 7.1 目录结构（拟建，设计确认前不创建）

```text
eval-harness/
├── setup_geval_env.sh                 # 创建独立 .venv-geval/（不触碰主 .venv/）
├── docs/
│   └── p2-geval-calibration-design.md # 本设计文档
└── geval_lab/
    ├── __init__.py
    ├── llm_adapter.py                 # DeepEvalBaseLLM 自定义适配器（httpx trust_env=False、兼容 OpenAI/Anthropic 协议、采集 token/latency/logprobs）
    ├── smoke_models.py                # 第 0 幕：3 个候选模型 5 样本冒烟探测
    ├── sanitize.py                    # 确定性脱敏器与各 evidence.type 摘要提取器
    ├── build_dataset.py               # 第 1 幕：分层抽样 40 真实 + 8 合成坏例，切分 Dev 30 / Test 18
    ├── annotate_server.py             # 本地 127.0.0.1:8765 HTTP 服务（自动落盘 human_labels.json）
    ├── annotate_ui.html               # 单文件网页标注台（明暗主题、Dev 折叠预填、Test 纯盲标）
    ├── rubrics/
    │   ├── v0.yaml                    # 宽泛 criteria 反面教材
    │   ├── v1.yaml                    # 三维独立 GEval 初稿
    │   ├── v1.1.yaml                  # 依据 Dev 分歧校准版（含 changelog）
    │   └── v2_dag.yaml                # DAGMetric 二元树判据定义
    ├── metrics_geval.py               # 从 rubric YAML 构造 DeepEval GEval 实例
    ├── metrics_dag.py                 # 从 v2_dag.yaml 构造 DeepEval DAGMetric 实例
    ├── run_judge.py                   # 批量运行器（支持 --rubric / --split / --model / --repeats，强制设 DEEPEVAL_TELEMETRY_OPT_OUT=1）
    ├── calibrate.py                   # 纯 Python 一致率与分歧分析引擎
    ├── bias_audit.py                  # 第 4 幕：自一致率、长度偏差、位置偏差体检
    ├── report.py                      # 单文件交互式 HTML 校准看板生成器（零外部 CDN）
    ├── data/                          # 脱敏数据集、Dev prefill、人工标注（test_prelabel_sealed.json 封存）
    ├── runs/                          # 运行产物与分析报告（拟加入 .gitignore）
    └── tests/                         # 独立于主仓的离线单测（由 .venv-geval/bin/python -m pytest 运行）
        ├── test_sanitize.py           # 脱敏一致性与无泄漏断言
        ├── test_calibrate.py          # Kappa/QWK/Spearman/退化边界解析校验
        ├── test_metrics_dag.py        # DAG 聚合逻辑（使用 fake LLM 离线验证）
        └── test_report.py             # HTML 转义与看板构建验证
```

### 7.2 验收标准

1. **主仓零回归**：主 `.venv/bin/python -m pytest`（83 项）、`node --test tests/annotation_logic.test.js`（15 项）以及 `harness.run` 依赖锁校验均保持全绿不受影响。
2. **`geval_lab` 离线单测全绿**：`.venv-geval/bin/python -m pytest geval_lab/tests` 覆盖脱敏规则、全部一致率公式（含 $P_e=1$ 退化与并列秩）、DAG 汇聚与 HTML 脚本转义。
3. **端到端可复现产出**：第 0 幕冒烟记录、48 条人工标注、第 2–4 幕各版本运行产物与偏差体检 JSON 完整落盘，并生成可离线打开的单文件 HTML 校准看板。
4. **安全与隐私核查**：静态检查确认代码中强制禁用 DeepEval 遥测、无硬编码凭据、发送载荷不含原始 PDF、文件名或未脱敏料号。

---

## 8. 分阶段实施路线与待确认项

### 8.1 分阶段实施计划（经同意后逐段执行）

- **Phase A（环境 + 冒烟 + 标注准备）**：更新 `.gitignore`（忽略 `.venv-geval/`、`geval_lab/runs/`）→ 编写 `setup_geval_env.sh`、`llm_adapter.py`、`smoke_models.py` → 跑通网关冒烟敲定模型 → 编写 `sanitize.py`、`build_dataset.py`、`annotate_server.py`、`annotate_ui.html` 与单测 → 生成 48 条数据集并启动本地标注页交你标注。
- **Phase B（`v0 / v1 / v1.1` G-Eval 校准闭环）**：编写 `rubrics/{v0,v1}.yaml`、`metrics_geval.py`、`run_judge.py`、`calibrate.py` 及单测 → 在你完成标注后跑 `v0`（Dev×2）与 `v1`（Dev）→ 导出分歧清单一起分析并收敛 `v1.1.yaml` → Dev 复跑 + 解锁 Test 18 条盲测验真。
- **Phase C（`v2` `DAGMetric` + 多模型 + 偏差体检 + HTML 看板）**：编写 `rubrics/v2_dag.yaml`、`metrics_dag.py`、`bias_audit.py`、`report.py` 及单测 → 跑完 `v2`、多模型矩阵与三项偏差体检 → 生成单文件交互式 HTML 校准看板与学习复盘小结。

### 8.2 实施前待确认项

1. **标注防偏策略**：是否同意采用 **「Dev 30 条 AI 默认折叠预标审核 + Test 18 条纯盲标（后台另存 AI 预标计算准人人一致率）」** 方案？
2. **启动实施**：是否同意本设计文档并授权开始 **Phase A**（建独立环境 `.venv-geval/`、做 3 模型网关冒烟、生成 48 条脱敏集并启动本地网页标注台）？
