---
# ── 文档 ──
pdf_filename: "长讯N205-CSA001-000-N280B BB屏蔽罩不锈钢绝缘漆长讯-承认书.pdf"
pdf_saved_to: "承认书智能检测-资料/Regression Set/"
template_id: "FM-821"
accepted_at: "2026-12-07"
prod_batch_id: ""

# ── 问题 ──
reported_by: "user"
reported_at: "2026-12-18"
user_words: "2026-12-18 主人逐条确认新增规则 REVISION_HISTORY_VERSION_SEQUENCE（变更履历版本序列）；3 份首行 V0.1 的扫描件为主人指定的 badcase"
rules:
  - rule_id: "REVISION_HISTORY_VERSION_SEQUENCE"
    expected: "FAIL"
    actual: "NOT_CHECKED"
    actual_reason_code: "RULE_NOT_IMPLEMENTED"
    actual_message: "基线 cb7c771 未注册 REVISION_HISTORY_VERSION_SEQUENCE，本规则无结果；原有 REVISION_HISTORY_PRESENT 仅判章节存在（SECTION_PRESENT）"
    defects:
      - reason_code: "FIRST_VERSION_NOT_V1_0"
        object: "第 3 页变更履历表第 1 行版本"
        detail: "版本 V0.1，应为 V1.0"
    pages: [3]
    evidence_quote: "第 3 页变更履历表版本列首行 V0.1（OCR 读取与目视核对原件一致，均为 V0.1，不是 V1.0）。"
    readability: "readable"

# ── 修复（修完再填）──
failure_layer: "RULE_COVERAGE"
root_cause: "基线只有 REVISION_HISTORY_PRESENT 检查章节存在，未校验履历表版本序列；首行 V0.1 未拦截。"
fix_commit: "eca9708fafd3a1e115b9fcf66b976d80803af928"
regression_test: "tests/unit/v2/test_v2_revision_history_version_sequence.py"
before_report: "field-reports/assets/2026-12-18-N205-CSA001-000-REVISION_HISTORY_VERSION_SEQUENCE-before.json"
after_report: "field-reports/assets/2026-12-18-N205-CSA001-000-REVISION_HISTORY_VERSION_SEQUENCE-after.json"
negative_control:
  - "M109-CN5040-010 N280A前壳-灰色承认书.pdf"
  - "M715-CQZ000-012.pdf"
  - "P104-CQZ000-000.pdf"
---

## 说明

### 现场与 badcase

- 2026-12-18 主人确认新增规则 `REVISION_HISTORY_VERSION_SEQUENCE`：首行版本必须 V1.0，后续每行主版本号 = 上一行 + 1；版本只认 `V<整数>.<一位整数>`（大小写不限，V 后允许一个空格），无法解析判 INCONCLUSIVE。
- 3 份首行 V0.1 的扫描件为主人指定的 badcase，均已目视核对原件：
  - `N205-CSA000-N280B_BB屏蔽框洋白铜绝缘漆长讯承认书.pdf`
  - `N205-CSA001-N280B BB屏蔽罩不锈钢绝缘漆长讯承认书.pdf`
  - `长讯N205-CSA001-000-N280B BB屏蔽罩不锈钢绝缘漆长讯-承认书.pdf`（本报告）
- 本件封面：FM-821，日期 2026/12/07。第 3 页经现有 MinerU OCR 读到变更履历表版本列首行 `V0.1`。

### 修复与验证

- `letter-auto` 本地提交 `eca9708fafd3a1e115b9fcf66b976d80803af928`（v2-foundation，不推送）：
  - `v2/evidence.py`、`v2/probes.py`：新增 `revision_history_version` 取证，按表头单元格定位版本列，只读章节首页履历表；OCR 页经 `documents/tables.py:extract_tables` 取表；空行跳过（预印序号行不算内容），章节索引未命中时按文档顺序取首张可识别履历表所在页。
  - `v2/rules.py`、`v2/inspection.py`：新增 `REVISION_HISTORY_VERSION_SEQUENCE` 规则（模板为除 FM-818 外全部 7 个模板），加入 `_RULE_ORDER`、`REASON_ACTION`、`FAIL_ACTION`。
  - 单测 `tests/unit/v2/test_v2_revision_history_version_sequence.py` 17 项（judge 层 + 端到端 + OCR 路径 + FM-920 表头布局），`tests/unit/v2` 5 failed / 1539 passed / 4 skipped（5 个失败为基线既有 PAGE_SEQUENCE 相关问题）。
- 回归集 56 份实测：46 份有文本层全部 PASS（含 FM-920 的 `P104-CQZ000-000.pdf`）；10 份扫描件中 4 份 V1.0 PASS、3 份 V0.1 FAIL（`FIRST_VERSION_NOT_V1_0`）、1 份 OCR 读成 `VI.0` 判 INCONCLUSIVE、2 份无履历表判 NOT_CHECKED。
- before 报告为基线口径下最接近的 `REVISION_HISTORY_PRESENT` 结果（基线尚无本规则）；after 报告为新增规则后的 `REVISION_HISTORY_VERSION_SEQUENCE` FAIL 结果。
- 负对照单跑本规则均 PASS：`M109-CN5040-010 N280A前壳-灰色承认书.pdf`、`M715-CQZ000-012.pdf`、`P104-CQZ000-000.pdf`。
