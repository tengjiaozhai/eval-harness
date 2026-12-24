---
# ── 文档 ──
pdf_filename: "M110-CQ3102-010+V557A中框组件青金石蓝黑素喷涂哑光金属漆三涂CD纹无NFC+誉鑫+V1.0.pdf"
pdf_saved_to: "承认书智能检测-资料/Regression Set/"
template_id: "FM-819"
accepted_at: "2026-03-12"
prod_batch_id: "batch_959b4244d89c472c9c4a096e479c7321"

# ── 问题 ──
reported_by: "tester"
reported_at: "2026-12-23"
user_words: "CRSZNJC-56 / BUG-003：M110-CQ3102-010 的 TEMPLATE_SHEET_PAGE_PARITY 由 PASS 翻转为 FAIL（缺少样品检测报告）。"
rules:
  - rule_id: "TEMPLATE_SHEET_PAGE_PARITY"
    expected: "PASS"
    actual: "FAIL"
    actual_reason_code: "PARITY_MISSING_SECTIONS"
    actual_message: "缺少必备章节：样品检测报告。"
    defects: []
    pages: [8]
    evidence_quote: "第 8 页视觉顶部（y=49pt）醒目印有「样品检测报告」，但在未排序 PDF 文本流中落至第 140 非空行。"
    readability: "readable"

# ── 修复（修完再填）──
failure_layer: "SECTION"
root_cause: "parsing.py 使用未排序 page.get_text()，M110-CQ3102-010 第 8 页 PDF 底层绘制流先写表格体、最后写页眉标题，导致「样品检测报告」排在第 140 非空行，被 acb21d1 引入的 _TITLE_MAX_NONEMPTY_LINES=15 截断漏检（全语料扫描 73 份 PDF 共 16 份 / 41 处正文页存在同类倒序隐藏风险）。"
fix_commit: "a5be2c0"
regression_test: "tests/unit/v2/test_v2_section_title_line.py::test_visual_top_title_hits_even_when_unsorted_stream_buries_it"
before_report: "field-reports/assets/2026-12-23-M110-CQ3102-010-TEMPLATE_SHEET_PAGE_PARITY-before.json"
after_report: "field-reports/assets/2026-12-23-M110-CQ3102-010-TEMPLATE_SHEET_PAGE_PARITY-after.json"
negative_control:
  - "M109-CS9040-000.pdf"
---

## 说明

- 关联 Jira：[CRSZNJC-56](https://jira.tinno.com/browse/CRSZNJC-56)（状态：已解决 / 完成，工时 1h）；原始缺陷单见 `docs/bugs/bugs/bugs/BUG-003/缺陷单.md`（确认批 `batch_651c59d45b9e4491b6b89d6bb2383154`）。
- 注：缺陷单标注版本 `e22a872`，但该截断在 `acb21d1` 才引入，实际部署线上版本为 `b6faede`。
- **修复与部署**（`letter-auto` `v2-foundation@a5be2c0`，已部署至 `172.22.22.123`）：
  - `sections.py` 新增 `_visual_top_lines()`，优先按 `page.blocks` 视觉坐标 `(round(y0/4.0), x0)` 排序取前 15 条非空行；无坐标块回退 `page.text`。
  - 提交前全量 `tests/unit/v2/` 捕获到 `test_v2_bootstrap_ocr.py` 1 处 OCR overlay 页 `page.text` 与 `blocks` 分行差异，已同步在 `PageContentSource.OCR` 分支补查 `page.text` 前 15 行并复跑 5 个相关测试文件 `69/69 passed`。
- **验证边界**：
  - `before_report` 取自本仓 `records/baseline-26-v2/case-92dc48570b0a.json`（与测试方报错完全一致）；`after_report` 为 `a5be2c0` 离线确定性章节索引实测结果（恢复命中 `[('封面', 1), ('变更履历', 2), ('样品检测报告', 8), ('包规', 9)]`），负对照 `M109-CS9040-000` p95 仍不误命中 `2D图纸`。
  - 未跑在线 FM-819 图纸页分类与端到端 eval，待部署后复测确认。
