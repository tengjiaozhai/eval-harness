---
# ── 文档 ──
pdf_filename: "M109-CN5040-010 N280A前壳-灰色承认书.pdf"
pdf_saved_to: "承认书智能检测-资料/Regression Set/"
template_id: "FM-821"
accepted_at: "2026-12-10"
prod_batch_id: "batch_88e6f6c219f54074a2e9dec29b30d13e"

# ── 问题 ──
reported_by: "user"
reported_at: "2026-12-14"
user_words: "全文料号一致性 针对 关键物料清单&BOM清单 这一页 规则不生效"
rules:
  - rule_id: "DOCUMENT_PART_NUMBER_CONSISTENCY"
    expected: "PASS"
    actual: "FAIL"
    actual_reason_code: "DOCUMENT_PART_NUMBER_MISMATCH"
    actual_message: "文件名料号 M109-CN5040-010；以下料号不一致：第 1 页：N280A（OCR）；第 8 页：4401N280A014-2（原生/OCR）、4401N280A015-2（原生/OCR）、4401N280A023-2（原生/OCR）、M709-CN5001-008（原生/OCR）、M715-CN5001-100（原生/OCR）、M723-CN5001-000（原生/OCR）。"
    defects: []
    pages: [8]
    evidence_quote: "第 8 页「关键物料清单&BOM清单 Key BOM & BOM」原生表头：('序号', '料号', '供应商料号', '名称', '供应商名称', '适用项目', '备注')；第 3–5 行子物料料号与供应商料号：M715-CN5001-100 / 4401N280A014-2、M723-CN5001-000 / 4401N280A015-2、M709-CN5001-008 / 4401N280A023-2。"
    readability: "readable"

# ── 修复（修完再填）──
failure_layer: "RULE_COVERAGE"
root_cause: "DOCUMENT_PART_NUMBER_CONSISTENCY 原实现（probes._document_part_number_probe）无差别扫描全文所有页，将第 8 页「关键物料清单&BOM清单」内正常列出的子件料号与供应商料号一并提取并判定为与文件名整机料号 M109-CN5040-010 不一致。"
fix_commit: ""
regression_test: "tests/unit/v2/test_v2_document_part_number.py::test_bom_page_is_exempt_and_skipped_from_ocr_while_adjacent_scan_page_is_checked"
before_report: "field-reports/assets/2026-12-11-M109-CN5040-010-CTQ_SETTING_ACTUAL_MATCH-before.json"
after_report: "field-reports/assets/2026-12-14-M109-CN5040-010-DOCUMENT_PART_NUMBER_CONSISTENCY-after.json"
negative_control:
  - "M109-CNQ403-010 AE804A 光辉版前壳承认书(1).pdf"
  - "M715-CQZ000-012.pdf"
  - "M411-CN5027-010 N280A喇叭支架-承认书.pdf"
---

## 说明

### Holdout 退役与日期备注

- 本文档 `M109-CN5040-010` 属于原 Holdout 4 份文档之一（参见 `_TEMPLATE.md` 与 `eval-harness/spec.md` D66），已归入 `承认书智能检测-资料/Regression Set/`；转换黄金标注与 manifest 时请标记为 **「已退役」** 并转入 Regression 集。
- 封面第 1 页 `DATE` 为 `20261205`（`2026-12-05`），修复前生产报告 `before_report`（`batch_88e6f6c219f54074a2e9dec29b30d13e`）运行日期为 `2026-12-10`；本地修复与端到端实测日期为 `2026-12-14`。
- 注：2026-12-10 历史生产报告中第 1 页封面 OCR 曾将 `适用机种 APPLICATION: N280A` 误报为 `第 1 页：N280A（OCR）`；2026-12-14 基于当前 `MINERU_CLOUD_MODEL_VERSION=vlm` 复跑时，第 1 页未再抽出 `N280A`，仅第 8 页属于本次明确调整的 BOM 豁免范围（本轮未修改第 1 页封面字段吸附逻辑）。

### 现象、业务口径与修复摘要

- **业务口径演进（`EV-049`）**：确认 `DOCUMENT_PART_NUMBER_CONSISTENCY` 对全部模板明确的 BOM 章节页及显式/同构 BOM 续页不生效（豁免页同步从 `requested_ocr_pages` 剔除，提取结果仅留存 `DocumentPartNumberEvidence.bom_exempt_occurrences` 作内部追溯）。
- **代码改动（`letter-auto` 工作区本地已改未提交，基于基线 SHA `6a8af77`）**：
  - `src/letter_auto/documents/bom.py`：新增 `bom_exempt_page_numbers()`，与 `_bom_page_sequences` 向后吞页窗口隔离，精确识别 BOM 首页及显式/同构 BOM 续页，排除目录页、`包装作业指导书`、`QC工程图`（表内提及「BOM表」）及紧随 BOM 后的无标题爆炸图/附图（如第 9 页）。
  - `src/letter_auto/v2/evidence.py`、`src/letter_auto/v2/probes.py`、`src/letter_auto/v2/rules.py`：接入 `bom_exempt_page_numbers`，剔除 `requested_ocr_pages` / `missing_ocr_pages` 并在按需 OCR 后二次复算，新增 `exempt_pages` 与 `bom_exempt_occurrences` 内部追溯字段。
  - `tests/unit/v2/test_v2_bom_extract.py`、`tests/unit/v2/test_v2_document_part_number.py`：新增 6 项单测覆盖精确边界、续页、防吞页、二次 OCR 豁免及 `OCR_FAILED` fail-closed 行为。
- **验证证据**：
  - `ruff check src/letter_auto/documents/ src/letter_auto/v2/ tests/` 全部通过；`LETTER_AUTO_DISABLED_RULES="" .venv/bin/pytest tests/unit/ tests/integration/ -q` 共 `1612 passed, 4 skipped`。
  - 端到端真实 OCR 实测 `M109-CN5040-010` 单跑 `DOCUMENT_PART_NUMBER_CONSISTENCY`：`PASS / DOCUMENT_PART_NUMBERS_CONSISTENT`（`exempt_pages=[8]`、`requested_ocr_pages=20`、`missing_ocr_pages=[]`、`bom_exempt_occurrences=15`），结果保存至 `after_report`。
  - 3 份负对照端到端真实 OCR 复跑全部 `PASS / DOCUMENT_PART_NUMBERS_CONSISTENT`：`M109-CNQ403-010`（`exempt=[7]`，`req_ocr=20`）、`M715-CQZ000-012`（扫描 BOM 第 7 页经 bootstrap OCR 识别后 `exempt=[7]`，`req_ocr=17`）、`M411-CN5027-010`（`exempt=[7]`，`req_ocr=21`，`bom_occ=5`）。
