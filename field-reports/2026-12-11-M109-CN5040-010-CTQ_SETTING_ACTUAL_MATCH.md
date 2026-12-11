---
# ── 文档 ──
pdf_filename: "M109-CN5040-010 N280A前壳-灰色承认书.pdf"
pdf_saved_to: "承认书智能检测-资料/Regression Set/"
template_id: "FM-821"
accepted_at: "2026-12-10"
prod_batch_id: "batch_88e6f6c219f54074a2e9dec29b30d13e"

# ── 问题 ──
reported_by: "user"
reported_at: "2026-12-11"
user_words: "看一下报错，欺压、温度 实际在设定值范围内，但是报错了"
rules:
  - rule_id: "CTQ_SETTING_ACTUAL_MATCH"
    expected: "PASS"
    actual: "FAIL"
    actual_reason_code: "CTQ_PARAMETER_MISMATCH"
    actual_message: "CTQ参数实际与设定不符：第 5 页「组装（网分、气密）·气压(KG/C㎡)」设定「0.5Mpa\n（±0.1Mpa）」，实际「0.5Mpa」；第 5 页「组装（热熔螺母）·气压(KG/C㎡)」设定「0.5Mpa\n（±0.1Mpa）」，实际「0.5Mpa」；第 5 页「组装（热熔螺母）·设定温度(℃)」设定「200℃（±20℃）」，实际「190℃」"
    defects: []
    pages: [5]
    evidence_quote: "第 5 页 CTQ参数点检表：组装（网分、气密）气压(KG/C㎡) 设定「0.5Mpa\\n（±0.1Mpa）」实际「0.5Mpa」；组装（热熔螺母）气压(KG/C㎡) 设定「0.5Mpa\\n（±0.1Mpa）」实际「0.5Mpa」；组装（热熔螺母）设定温度(℃) 设定「200℃（±20℃）」实际「190℃」"
    readability: "readable"

# ── 修复（修完再填）──
failure_layer: "JUDGE_LOGIC"
root_cause: "quantities.py 中 _SYM_TOL_RE / _ASYM_TOL_RE 不支持括注公差（(...) / （...）），导致 parse_constraint 返回 None 并退化为字面相等比较；同时 _SOFT_NEXT_START_RE 未识别 '(' 开头的公差延续行，repair_soft_wraps('0.5Mpa\\n（±0.1Mpa）') 仍保留 2 行，使 _match_segment 因行数不等继续判 FAIL。"
fix_commit: ""
regression_test: "tests/unit/v2/test_v2_quantities.py::TestSoftWrapAndCompositeCells::test_soft_wrap_and_composite"
before_report: "field-reports/assets/2026-12-11-M109-CN5040-010-CTQ_SETTING_ACTUAL_MATCH-before.json"
after_report: "field-reports/assets/2026-12-11-M109-CN5040-010-CTQ_SETTING_ACTUAL_MATCH-after.json"
negative_control:
  - "M411-CS7030-001.pdf"
  - "M110-CNQ400-000 AE804A 中框组件.pdf"
  - "M109-CNQ403-010 AE804A 光辉版前壳承认书(1).pdf"
---

## 说明

### Holdout 退役标注

- 本文档 `M109-CN5040-010` 属于原 Holdout 4 份文档之一（参见 `_TEMPLATE.md` 提示及 `eval-harness/spec.md` D66）。本次根据用户现场报错展开排查与修复后，文件已归入 `承认书智能检测-资料/Regression Set/`；转换为黄金标注与 manifest 时请标记为 **「已退役」** 并转入 Regression 集。

### 现象与根因

- **复现情况**：除截图对应记录 `batch_88e6f6c219f54074a2e9dec29b30d13e`（2026-12-10）外，历史库 `batch_a6bb2512f3ae4a129a33ade12f45d9ab`（2026-12-11）也存在同一误报。第 5 页 CTQ 原生表格共 13 行，其余 10 行全部通过，仅上述 3 行误判 `CTQ_PARAMETER_MISMATCH`。
- **双因叠加**：
  1. **括号公差未纳入词法**：`_normalize_basic()` 经 `NFKC` 后得到 `0.5Mpa (±0.1Mpa)`、`200°C(±20°C)`，但 `_SYM_TOL_RE` / `_ASYM_TOL_RE` 不允许公差被 `(...)` 包裹，`parse_constraint()` 返回 `None`。最小化对比显示，去掉括号（`0.5Mpa±0.1Mpa`、`200℃±20℃`）后即刻 `pass`。
  2. **软换行未拼接 `(` 开头延续行**：`_SOFT_NEXT_START_RE` 仅匹配 `±` / `+/-` / `~` / `/`，`repair_soft_wraps("0.5Mpa\n（±0.1Mpa）")` 仍输出 2 行 `'0.5Mpa\n(±0.1Mpa)'`，导致两行气压即使修好词法也会因 `len(s_lines) == 2 != len(a_lines) == 1` 继续失败。
- **已证伪假设**：`resolve_unit("Mpa")` 已通过 `_CI_UNIT_MAP` 正确映射至 `("pressure", Decimal("1E+6"))`；第 5 页 `_collect_ctq_rows` 列抽取未错位。

### 修复与验证摘要

- **代码改动（当前在 `letter-auto` 工作区本地已改未 commit，基于 `04f3ed5`；`fix_commit` 待提交后补填）**：
  - `src/letter_auto/v2/quantities.py`：抽取 `_build_sym_constraint` / `_build_asym_constraint` / `_parse_range_constraint`，在 `parse_constraint()` 支持对称/非对称括注公差、外置后置单位与整段括注范围（如 `0.5Mpa (±0.1Mpa)`、`200(±20)℃`、`(200±20)℃`、`10(+0.2/-0.1)mm`），同时拒绝未闭合括号和 `(仅供参考)` 类纯文字备注；扩展 `_should_join_soft_wrap` 支持括号公差起首行与括号内部跨行拼接。
  - `src/letter_auto/v2/dimension_report.py`：同步更新 `_SYM_PAREN_TOL_RE` / `_ASYM_PAREN_TOL_RE`，支持 `parse_allowed_range()` 识别括注公差（如 `10(±0.1)mm`、`parse_allowed_range("10", "(±0.1)", "mm")`）。
  - `tests/unit/v2/test_v2_quantities.py`、`tests/unit/v2/test_v2_full_dimension_report.py`：补充括号公差与软换行回归单测（`test_soft_wrap_and_composite`、`test_repair_soft_wraps_does_not_merge_distinct_lines`、`test_parenthesized_tolerances_and_column_split`）。
- **验证证据**：
  - `ruff check` 全过；专项单测 `224 passed`；V2 全量单测 `1379 passed, 4 skipped`（跳过为既有 `skipif` 样本缺失）。
  - 复跑 `M109-CN5040-010` 单规则 `CTQ_SETTING_ACTUAL_MATCH` → `PASS`（`CTQ参数第 5 页共 13 行，实际均符合设定。`），产物已保存至 `after_report`。
  - 3 份负对照（`M411-CS7030-001.pdf`、`M110-CNQ400-000 AE804A 中框组件.pdf`、`M109-CNQ403-010 AE804A 光辉版前壳承认书(1).pdf`）复跑均 `PASS`。
  - 注：`after_report` 与负对照通过直接调用 `bootstrap` + `_ctq_parameter_probe` + `ctq_setting_actual_match` 生成（规避了同阶段 `inspection.py` 上并发未完成的外部改动）。
