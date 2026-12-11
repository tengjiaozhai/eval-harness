---
# 现场问题记录模板。复制本文件，改名为 <日期>-<料号>-<规则>.md，例如 2026-12-11-M110-CNQ400-000-ROHS_VALIDITY.md
# 标 [必填] 的不能省；其他字段填不了就留空，转换时会标为待补。
# 尖括号 <...> 是占位符，填写时连同尖括号一起替换。

# ── 文档 ──
pdf_filename: "<原始文件名.pdf>"          # [必填] 原始文件名，一字不改（影响料号规则和 FM-821 章节裁剪）
pdf_saved_to: "承认书智能检测-资料/Regression Set/"  # [必填] PDF 原件另存的位置；生产上传只保留 1 小时
template_id: "<FM-xxx>"                   # [必填] 这类物料应该用的模板（不是封面印的表单号）
accepted_at: "<YYYY-MM-DD>"               # 修复前那次运行用的检查日期；规则涉及日期时必填
prod_batch_id: ""                         # 问题来自生产时填 batch_xxx，否则留空

# ── 问题 ──
reported_by: "<user | tester | self>"     # [必填]
reported_at: "<YYYY-MM-DD>"               # [必填]
user_words: "<用户原话，不要改写>"           # [必填]
rules:                                    # [必填] 一条规则一项；同一问题涉及多条规则就列多项
  - rule_id: "<RULE_ID>"                  # [必填]
    expected: "<PASS | FAIL | INCONCLUSIVE>"   # [必填] 按当前生效的规则口径应得的结论
    actual: "<PASS | FAIL | INCONCLUSIVE | NOT_CHECKED>"   # [必填] 修复前系统给出的结论
    actual_reason_code: ""                # 修复前的 reason_code
    actual_message: ""                    # 修复前的 message 原文；结论对但明细不全时一定要填
    defects:                              # [必填] 文档里真实存在的缺陷，一处一项；expected 为 PASS 时写 []
      - reason_code: "<REASON_CODE>"
        object: "<缺陷对象，如：第49页 NO.12>"
        detail: "<具体内容，如：测定 2025.10.16，已过期>"
    pages: []                             # 关键证据所在页码，如 [49]
    evidence_quote: ""                    # PDF 原文摘录，能定位就行
    readability: "<readable | partial | unreadable>"   # [必填] partial 时才允许两个可接受结论（写在正文）

# ── 修复（修完再填）──
failure_layer: ""      # FIELD_EXTRACTION / SECTION / TABLE_ALIGNMENT / OCR / VISION / ORIENTATION /
                       # JUDGE_LOGIC / TOOL_ERROR / PERFORMANCE / RULE_COVERAGE；规则口径分歧填 RULE_SPEC（不改代码）
root_cause: ""
fix_commit: ""         # letter-auto 的 commit sha
regression_test: ""    # 如 tests/unit/test_xxx.py::test_yyy
before_report: ""      # 修复前报告 JSON，放在 field-reports/assets/ 下（强烈建议保留，事后补不回来）
after_report: ""       # 修复后报告 JSON，同上
negative_control: []   # 修复后单跑这条规则、仍判 PASS 的 2～3 份文档文件名
---

## 说明

排查过程、截图、和用户沟通的结论，随意写。

<!--
填写提示：
- expected / defects / readability 描述的是文档本身，换代码版本仍然成立，会直接作为黄金标注计分；
  root_cause / fix_commit 只描述这一次修复。
- 结论对但明细不全（例如应列 6 条过期行只列了 1 条）：expected 和 actual 都写 FAIL，
  defects 列全部真实缺陷，actual_message 贴系统原文，缺陷召回会从这里算出来。
- 文档如果是 Holdout 里的 4 份之一（M109-CN5040-010、M111-CN5030-010、M111-CNQ400-000、N302-CNZ000-000），
  正文里注明，转换时标为「已退役」并转入 Regression。
-->
