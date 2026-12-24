---
# ── 文档 ──
pdf_filename: "M109-CNQ403-010 AE804A 光辉版前壳承认书(1).pdf"
pdf_saved_to: "承认书智能检测-资料/Regression Set/"
template_id: "FM-821"
accepted_at: "2026-10-24"
prod_batch_id: "batch_c7f0f1e88e324b2d8793502b69d668ca"

# ── 问题 ──
reported_by: "tester"
reported_at: "2026-12-23"
user_words: "CRSZNJC-57 / BUG-004：M109-CNQ403-010(1) 的 MATERIAL_DECLARATION_BOM 由 PASS 翻转为 FAIL（后壳/电池盖未一致申报）。"
rules:
  - rule_id: "MATERIAL_DECLARATION_BOM"
    expected: "PASS"
    actual: "FAIL"
    actual_reason_code: "MATERIAL_BOM_MISMATCH"
    actual_message: "BOM 清单「后壳」未在产品材料宣告表中一致申报；BOM 清单「电池盖」未在产品材料宣告表中一致申报。"
    defects: []
    pages: [7, 8, 20]
    evidence_quote: "第 7 页 BOM 与第 20 页产品材料宣告表均仅含 1 行物料「AE804A-前壳铝挤原材 / 创泰 / AL6063-T5」；第 8 页为「零部件爆炸图」，附表「NO | 零件名称 | 涉及工艺」列有后壳/前壳/电池盖。"
    readability: "readable"

# ── 修复（修完再填）──
failure_layer: "TABLE_ALIGNMENT"
root_cause: "bom.py 的 _bom_page_sequences() 仍使用向后吞页窗口，未与 EV-049 新建的 bom_exempt_page_numbers() 收敛；叠加新增别名「零件名称」后，第 8 页爆炸图经 OCR 还原出附表被误吸为 BOM 续页（73 份语料中 14 份存在类似 BOM 后邻接爆炸图/贴图页风险）。"
fix_commit: "a5be2c0"
regression_test: "tests/unit/v2/test_v2_bom_extract.py::TestBomExemptPageNumbers::test_bom_page_numbers_excludes_exploded_view_even_with_ocr_part_name_table"
before_report: "field-reports/assets/2026-12-23-M109-CNQ403-010-MATERIAL_DECLARATION_BOM-before.json"
after_report: "field-reports/assets/2026-12-23-M109-CNQ403-010-MATERIAL_DECLARATION_BOM-after.json"
negative_control:
  - "M109-CN5040-010 N280A前壳-灰色承认书.pdf"
  - "M411-CN5027-010 N280A喇叭支架-承认书.pdf"
  - "M721-CQ5000-003.pdf"
---

## 说明

- 关联 Jira：[CRSZNJC-57](https://jira.tinno.com/browse/CRSZNJC-57)（状态：已解决 / 完成，工时 1h）；原始缺陷单见 `docs/bugs/bugs/bugs/BUG-004/缺陷单.md`（确认批 `batch_651c59d45b9e4491b6b89d6bb2383154`）。
- **修复与部署**（`letter-auto` `v2-foundation@a5be2c0`，已部署至 `172.22.22.123`）：
  - `bom.py` 提取共享 `_bom_page_facts_and_excluded()`，收敛 `bom_page_numbers()` 与 `bom_exempt_page_numbers()` 共用防吞页续页判据，并预置非 BOM 章节排除集合避免不连续页码 `KeyError`。
  - `_NON_BOM_CONTINUATION_MARKERS` 增补「涉及工艺」。
  - `_has_bom_continuation_columns()` 对泛化别名「零件名称 / part name」要求同表具备厂商/型号/料号/规格/用量等 BOM 强共现表头。
  - `probes.py` 中 `bom_page_numbers()` 透传 `ocr_facts`。
- **验证边界**：
  - `before_report` 取自本仓 `records/baseline-26-v2/case-0e10981571ff.json`；`after_report` 为 `a5be2c0` 离线确定性提取结果（`bom_pages=(7,)`、`bom_exempt_pages=(7,)`，仅抽出 `AE804A-前壳铝挤原材`）。
  - 11 个唯一高风险 `FM-821` 样本离线实测 `11/11` `bom_pages == exempt_pages`。
  - 待关注：未对全部 73 份 PDF 逐一确认是否存在「第 2 页无原生文本且需先 OCR 才能识别的真实多页扫描 BOM 续表」；按要求暂未跑在线材料宣告表端到端 eval，待部署后复测确认。
