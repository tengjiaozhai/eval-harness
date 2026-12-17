---
# ── 文档 ──
pdf_filename: "M109-CN5040-010 N280A前壳-灰色承认书.pdf"
pdf_saved_to: "承认书智能检测-资料/Regression Set/"
template_id: "FM-821"
accepted_at: "2026-12-16"
prod_batch_id: "batch_7d759e51a99f418f9e9215c3846cf955"

# ── 问题 ──
reported_by: "user"
reported_at: "2026-12-17"
user_words: "看一下图片N280A把这个识别成了 料号，其实 是型号，左边有字段 物料型号， /diagnosing-bugs 排查一下为什么会出现错看，从泛化角度看 一次性根治问题"
rules:
  - rule_id: "DOCUMENT_PART_NUMBER_CONSISTENCY"
    expected: "PASS"
    actual: "FAIL"
    actual_reason_code: "DOCUMENT_PART_NUMBER_MISMATCH"
    actual_message: "文件名料号 M109-CN5040-010；以下料号不一致：第 1 页：N280A（OCR）。"
    defects: []
    pages: [1]
    evidence_quote: "第 1 页封面：物料描述「N280A 前壳组件/灰色/免喷注塑/丝印冷灰色/广正」、物料型号「N280A 前壳组件/灰色」、物料编码「M109-CN5040-010」、适用机种（覆有红色受控文件章）「N280A」。"
    readability: "readable"

# ── 修复（修完再填）──
failure_layer: "FIELD_EXTRACTION"
root_cause: "在 local/advanced/ocr 下，第 1 页封面表单红章英文「Grezen Moulding Co., Ltd」(y0=545.0) 与「适用机种」(y0=546.0) 碰巧同行，documents/tables.py::_table_from_region 仅校验 max(len(row)) >= 2 即把 21 行单列+1 行双格的垂直表单伪造成 TableFact（同时 providers/mineru.py::_page_fact 因此跳过显式 APPROVED BY VENDOR table 块）；随后 v2/part_number.py::_table_values 因「物料编码」「PART NO:」右侧无值将其误判为永久「料号列」（columns=[0]），遇到后续「品牌(制造商)」「适用机种」未重置并向下读取第 14 行「N280A」。同源缺陷还在原生/OCR 混排表单中导致 P237 第 1 页（适用机种 P329D-MOT）与 M721 第 11–15 页（温测子表头 T1）误报。"
fix_commit: "372cebcadcd110d086b737d640a7ee8187abc9d1"
regression_test: "tests/unit/v2/test_v2_document_part_number.py::test_cover_page_ocr_with_red_stamp_and_model_does_not_fail_part_number_consistency"
before_report: "field-reports/assets/2026-12-17-M109-CN5040-010-DOCUMENT_PART_NUMBER_CONSISTENCY-cover_model-before.json"
after_report: "field-reports/assets/2026-12-17-M109-CN5040-010-DOCUMENT_PART_NUMBER_CONSISTENCY-cover_model-after.json"
negative_control:
  - "M411-CN5027-010 N280A喇叭支架-承认书.pdf"
  - "M109-CNQ403-010 AE804A 光辉版前壳承认书(1).pdf"
  - "M715-CQZ000-012.pdf"
---

## 说明

### Holdout 退役与日期备注

- 本文档 `M109-CN5040-010` 属于原 Holdout 4 份文档之一（参见 `_TEMPLATE.md` 与 `eval-harness/spec.md` D66），此前已归入 `承认书智能检测-资料/Regression Set/`；转换黄金标注与 manifest 时标记为 **「已退役」** 并归入 Regression 集。
- 与 [2026-12-14-M109-CN5040-010-DOCUMENT_PART_NUMBER_CONSISTENCY.md](2026-12-14-M109-CN5040-010-DOCUMENT_PART_NUMBER_CONSISTENCY.md)（第 8 页 BOM 豁免，当时在 `cloud/vlm` 下第 1 页未触发 `N280A`）不同，本记录追踪并根治第 1 页封面型号 `N280A` 在 `local/advanced/ocr` 下的误报；生产复现批为 `batch_7d759e51a99f418f9e9215c3846cf955`（Langfuse trace `3f00571b2da564b9c93dc1f490d1c4a9`，`accepted_at: 2026-12-16`）。

### 修复与泛化验证摘要

- **代码改动（`letter-auto` 已提交 `372cebc` 并推送 `origin/v2-foundation`，基于基线 SHA `5324516`）**：
  - `src/letter_auto/documents/tables.py`：`_table_from_region` 收紧散块建表门槛，要求至少 2 行各含不少于 2 个非空单元格，排除垂直表单单行碰撞伪造表。
  - `src/letter_auto/providers/mineru.py`：`_page_fact` 优先解码显式 `table` 块，避免散块重建结果遮蔽结构化表格。
  - `src/letter_auto/v2/part_number.py`：`_table_values` 严格区分键值表单行与二维多列表头（单格行仅限紧邻下一行、右值为占位符/版本/数据时不激活 `料号列`），遇到非料号表单标签或子表头（如 `适用机种`、`品牌(制造商)`、`TC | T1 | T2`）立即终止 `columns`；同步加固 `_adjacent_value`（左侧已有字段标签时不跨行吸附、同行放宽宽幅表单）与 `_text_values`（占位符/非料号标签行截断）及 `_field_values`（坏文本层词内截断守卫如 `N402-CRP创)0-020`）。
  - `tests/unit/v2/test_v2_table_extraction.py`、`test_v2_mineru_provider.py`、`test_v2_part_number.py`、`test_v2_document_part_number.py`：补充散块防误建、显式表防遮蔽、M109/P237/M721/N402 回归、多列表正对照及端到端封面回放单测。
- **验证证据**：
  - `ruff check` 全过；`LETTER_AUTO_DISABLED_RULES="" .venv/bin/pytest tests/unit/ tests/integration/ -q` 全量单测与集成测试通过。
  - 真实 OCR（`MINERU_ENGINE=local`, `MINERU_TIER=advanced`, `MINERU_OCR_MODE=ocr`）端到端单跑 `DOCUMENT_PART_NUMBER_CONSISTENCY`：`M109-CN5040-010` 转为 `PASS`（保存至 `after_report`），`P237-CQM010-000.pdf` 转为 `PASS`，`M721-CQ5000-003.pdf` 第 11–15 页 `T1` 误报全部消除（仅余第 9 页 OCR 字符误读 `M721-065000-003`）。
  - 3 份负对照端到端真实 OCR 复跑均 `PASS / DOCUMENT_PART_NUMBERS_CONSISTENT`：`M411-CN5027-010`、`M109-CNQ403-010`、`M715-CQZ000-012`。
