---
# ── 文档 ──
pdf_filename: "N205-CSA001-N280B BB屏蔽罩不锈钢绝缘漆长讯承认书.pdf"
pdf_saved_to: "承认书智能检测-资料/Regression Set/"
template_id: "FM-821"
accepted_at: "2026-12-14"
prod_batch_id: "batch_ed96c457315844b0966c83efe0065dba"

# ── 问题 ──
reported_by: "user"
reported_at: "2026-12-14"
user_words: "file:///Volumes/PortableSSD/tin/lettter-of-acknowledgment/%E6%89%BF%E8%AE%A4%E4%B9%A6%E6%99%BA%E8%83%BD%E6%A3%80%E6%B5%8B-%E8%B5%84%E6%96%99/Regression%20Set/N205-CSA000-N280B_BB%E5%B1%8F%E8%94%BD%E6%A1%86%E6%B4%8B%E7%99%BD%E9%93%9C%E7%BB%9D%E7%BC%98%E6%BC%86%E9%95%BF%E8%AE%AF%E6%89%BF%E8%AE%A4%E4%B9%A6.pdf  /diagnosing-bugs CTQ参数实际与设定不符：第 5 页「表面处理1. Brand Name:·底漆膜厚」设定「≥10um以上」，实际「10um」；第 5 页「表面处理1. Brand Name:·面漆膜厚」设定「≥10um以上」，实际「11um」；第 5 页「表面处理1. Brand Name:·刷漆总膜厚」设定「≥20um以上」，实际「22um」  同样的从泛化角度考虑，一次性根治问题  http://172.22.33.196:3001/project/cmt6kbwma04rmqf07dmvi16rf/traces/58abc51922c7e46d1b5fb89b5bf631ff?timestamp=2026-12-14T02:15:36.031Z  这是trace过程可以用sdk读取或 /ego-browser"
rules:
  - rule_id: "CTQ_SETTING_ACTUAL_MATCH"
    expected: "PASS"
    actual: "FAIL"
    actual_reason_code: "CTQ_PARAMETER_MISMATCH"
    actual_message: "CTQ参数实际与设定不符：第 5 页「表面处理1. Brand Name:·底漆膜厚」设定「≥10um以上」，实际「10um」；第 5 页「表面处理1. Brand Name:·面漆膜厚」设定「≥10um以上」，实际「11um」；第 5 页「表面处理1. Brand Name:·刷漆总膜厚」设定「≥20um以上」，实际「22um」"
    defects: []
    pages: [5]
    evidence_quote: "第 5 页 CTQ参数点检表（扫描页 OCR 抽取）：表面处理 底漆膜厚 设定「≥10um以上」实际「10um」；面漆膜厚 设定「≥10um以上」实际「11um」；刷漆总膜厚 设定「≥20um以上」实际「22um」；同表烘烤温度、时间「220±30/120S」vs「220°C/120s」、冲压气压「4KG-6KG」vs「4.5kg」。"
    readability: "readable"

# ── 修复（修完再填）──
failure_layer: "JUDGE_LOGIC"
root_cause: "quantities.py 中 _INEQ_RE 仅接受前缀比较符（>=/<=/≥/≤/>/<）后紧跟数值与可选单位直接结束，不支持「≥10um以上」这类符号与中文方位词冗余叠加写法，也不支持「10um以上」「不低于10um」「Max 20um」等自然语言单边不等式，导致 parse_constraint('≥10um以上') 返回 None 并退化为字面文本比对误报 FAIL。"
fix_commit: ""
regression_test: "tests/unit/v2/test_v2_quantities.py::TestGeneralizedNaturalInequalities::test_natural_inequalities_and_composite_sync"
before_report: "field-reports/assets/2026-12-14-N205-CSA001-CTQ_SETTING_ACTUAL_MATCH-before.json"
after_report: "field-reports/assets/2026-12-14-N205-CSA001-CTQ_SETTING_ACTUAL_MATCH-after.json"
negative_control:
  - "M411-CS7030-001.pdf"
  - "M411-CN5027-010 N280A喇叭支架-承认书.pdf"
  - "M109-CNQ403-010 AE804A 光辉版前壳承认书(1).pdf"
---

## 说明

### 批次与文件对应说明

- **同批双文件与 Trace 归属**：Langfuse trace `58abc51922c7e46d1b5fb89b5bf631ff` 对应生产批次 `batch_ed96c457315844b0966c83efe0065dba`（`2026-12-14T02:15:35Z`），同批并发检测了两份 `FM-821` 扫描件：
  1. `N205-CSA001-N280B BB屏蔽罩不锈钢绝缘漆长讯承认书.pdf`（DB `id=990`）：封面版本通过后完整执行规则，并在 `CTQ_SETTING_ACTUAL_MATCH` 报出 `user_words` 中的三条不符错误，故本报告主档按真实产出 `before_report` 的 **`N205-CSA001`** 建档。
  2. `N205-CSA000-N280B_BB屏蔽框洋白铜绝缘漆长讯承认书.pdf`（DB `id=989`，即用户链接文件）：因封面表单版本不符在 `COVER_TEMPLATE_IDENTITY` 提前中止（期望 `FM-821 V2.3`，实际 `FM-821 V3.1`），线上未跑至 CTQ 规则；但其第 5 页 CTQ 表格同样包含完全相同的「`≥10um以上` vs `10um` / `11um`」「`≥20um以上` vs `22um`」三行，本地复跑修复前后结果与 `N205-CSA001` 一致。
- **历史同源复现**：生产库中 `id=977`（2026-12-11 `N205-CSA001`）与 `id=961` / `id=945`（2026-12-10 `长讯 N205-CQJ000-001`）均出现同一误报，[泛化能力评测报告.pdf](../../承认书智能检测-资料/泛化能力评测报告.pdf) 第 6、8 页亦明确记录为 `CTQ 同义表述误判`。

### 现象与根因

- **已证实根因**：
  - 扫描页第 5 页经 MinerU OCR 准确提取 `setting_text='≥10um以上'` / `'≥20um以上'` 与 `actual_text='10um'` / `'11um'` / `'22um'`，`resolve_unit("um") == ("length", Decimal("1e-3"))` 亦正常；`_INEQ_RE` 不允许尾部修饰词 `以上`，致使 `parse_constraint("≥10um以上")` 返回 `None`，`_match_segment()` 只能比较归一化字面字符串而误判 `fail`。
  - 工程语义口径确认（已与用户对齐）：`≥10um以上`、`10um以上`、`不低于10um`、`Min 10um` 按含本数闭区间 `≥` 处理（故边界值 `10um` 通过）；`大于`/`高于`/`超过`/`小于`/`低于` 按严格开区间处理；前后缀方向矛盾或严格符号与含本数词混写（如 `≥10um以下`、`>10um以上`）直接拒绝解析；`15min` 等无括号后缀 `min` 保持时间单位语义，仅前缀 `Min <数字>` 与括号 `(min)` 识别为下界。

### 修复与验证摘要

- **代码改动（当前在 `letter-auto` 基于 `aea3691` 本地已改待提交，`fix_commit` 待 commit 后补填）**：
  - `src/letter_auto/v2/quantities.py`：引入表驱动 `_INEQ_PREFIX_SPECS` / `_INEQ_SUFFIX_SPECS` 与 `_parse_ineq_constraint()`，统一支持符号+中文方位词冗余写法、纯后缀中文界限、中英文前缀界限、`Min`/`Max` 与分钟单位 `min` 消歧、冲突/混写拒绝；通过 `_parse_range_or_ineq_constraint()` 同步接入外层括号；同步扩展 `_join_soft_wrap()`、`_split_leading_label()` 与 `_split_space_items()`。
  - `tests/unit/v2/test_v2_quantities.py`、`tests/unit/v2/test_v2_ctq_parameter.py`：先增补红灯回归用例（含 `TestGeneralizedNaturalInequalities` 与 `test_n205_redundant_inequality_modifiers_pass_and_below_bound_fails`），修复后全部转绿。
- **验证证据**：
  - `pytest -q tests/unit/v2/test_v2_quantities.py tests/unit/v2/test_v2_ctq_parameter.py` → **`242 passed`**；`ruff check` → **`All checks passed!`**；`LETTER_AUTO_DISABLED_RULES=" " .venv/bin/pytest -q tests/unit/v2/` → **`1486 passed, 4 skipped`**。
  - 真实第 5 页 OCR 端到端重跑 `N205-CSA001` 与 `N205-CSA000` 的 `CTQ_SETTING_ACTUAL_MATCH` 均输出 **`PASS`**（`CTQ参数第 5 页共 22 行，实际均符合设定。`），`after_report` 已保存自 `N205-CSA001` 实跑结果。
  - 全库 `letter_inspections` 全部 44 组不重复 `CTQ_PARAMETER_MISMATCH` 样本回放：**`pass=35, fail=9`**（仅余 9 条真不符/缺失记录）。
  - 3 份负对照文档重跑 `CTQ_SETTING_ACTUAL_MATCH` 均判 **`PASS`**：`M411-CS7030-001.pdf`（22 行）、`M411-CN5027-010 N280A喇叭支架-承认书.pdf`（5 行）、`M109-CNQ403-010 AE804A 光辉版前壳承认书(1).pdf`（24 行）。
