---
pdf_filename: "M411-CN5027-010 N280A喇叭支架-承认书.pdf"
pdf_saved_to: "承认书智能检测-资料/Regression Set/"
template_id: "FM-821"
accepted_at: "2026-12-14"
prod_batch_id: ""

reported_by: "user"
reported_at: "2026-12-14"
user_words: "从全局的角度考虑，一次性修复问题， bom 在第7页 材料表21页， 为什么bom清单出现 名称列无法可靠恢复"
rules:
  - rule_id: "MATERIAL_DECLARATION_BOM"
    expected: "FAIL"
    actual: "INCONCLUSIVE"
    actual_reason_code: "BOM_NAMES_UNREADABLE"
    actual_message: "BOM 清单材料名称列无法可靠恢复，无法比较。"
    defects:
      - reason_code: "MATERIAL_BOM_MISMATCH"
        object: "第21页 NO.1「PC+ABS（ZS）」"
        detail: "厂商不一致：第 7 页 BOM 清单「供应商名称」为「广正」，第 21 页产品材料宣告表「供应商」为「中塑」"
      - reason_code: "MATERIAL_BOM_MISMATCH"
        object: "第21页 NO.2「N280A 喇叭支架 后摄固定背胶（卷料）（康烨）」"
        detail: "厂商不一致：第 7 页 BOM 清单「供应商名称」为「广正」，第 21 页产品材料宣告表「供应商」为「康烨」"
    pages: [7, 21]
    evidence_quote: "第 7 页「关键物料清单&BOM清单 Key BOM & BOM」原生表头：('序号', '料号', '供应商料号', '名称', '供应商名称', '适用项目', '备注')；NO.1「PC+ABS（ZS）」供应商名称「广正」，NO.2「N280A 喇叭支架 后摄固定背胶（卷料）（康烨）」供应商名称「广正」。第 21 页「产品材料宣告表」：NO.1「PC+ABS（ZS）」供应商「中塑」；NO.2「N280A 喇叭支架 后摄 _ 固定背胶（卷料）（康 烨）」供应商「康烨」。"
    readability: "readable"

failure_layer: "FIELD_EXTRACTION"
root_cause: "双重主因叠加边界污染：1) documents/bom.py 的 MATERIAL_NAME_ALIASES 缺失精确列头「名称」（且 _is_header_cell 采用子串匹配，直接加入「名称」会与同行的「供应商名称」碰撞触发多列歧义拒绝），MATERIAL_MANUFACTURER_ALIASES 缺失「供应商名称」，导致第 7 页原生 BOM 表提取为空；2) probes._bom_extractor_probe 用整份文档的 ctx.ocr_pages（第 8 页爆炸图扫描页）判断 BOM 的 ocr_succeeded=True，且 sections.py 缺失「样品FAI尺寸检测报告」别名使第 9 页被吞入 bom_pages=(7,8,9)，bom.py:162 因 not names and not items and ocr_succeeded 误置 unreadable=True，把原生表列头未映射错报为「请提供清晰扫描件」（同步补全了 N402/P104 多版式、包装表排除、按需 OCR 与 tables.py 散块表头对齐）。"
fix_commit: ""
regression_test: "tests/unit/v2/test_v2_bom_extract.py::TestGlobalBomVariantsAndScoping::test_exact_name_column_avoids_supplier_name_collision_m411_style"
before_report: "field-reports/assets/2026-12-14-M411-CN5027-010-MATERIAL_DECLARATION_BOM-before.json"
after_report: "field-reports/assets/2026-12-14-M411-CN5027-010-MATERIAL_DECLARATION_BOM-after.json"
negative_control:
  - "M725-CNM000-002华熠V1.0.pdf"
  - "P237-CQM010-000.pdf"
  - "M709-CL7001-018.pdf"
---

## 说明

### 文档日期与数据集备注

- 文档 `M411-CN5027-010 N280A喇叭支架-承认书.pdf`（FM-821 V2.3）已存放在 `承认书智能检测-资料/Regression Set/`。
- 封面第 1 页 `日期 DATE:` 为表单图片字段 **`20261206`（`2026-12-06`）**（原生文本提取为空）；本地复现与修复验证运行日期为 `2026-12-14`（转换为 `manifest.jsonl` 时按 D54 / `docs/CONTEXT.md` 口径取封面日期 `2026-12-06`）。

### 现象、业务口径确认与跨样本普查

- **修复前复现结果**：`run_inspection(template_id="FM-821", rule_ids=["MATERIAL_DECLARATION_BOM"])` 稳定返回 `INCONCLUSIVE / BOM_NAMES_UNREADABLE`（`BOM 清单材料名称列无法可靠恢复，无法比较。`，`next_action="provide_clear_scan"`），`Evidence` 中 `pages=[7, 8, 9]`、`ocr_pages=(8,)`、`native_names=[]`、`ocr_succeeded=True`、`unreadable=True`。
- **业务口径确认（`expected: FAIL`）**：核对同厂（东莞市广正模具塑胶有限公司）其他两份样本 `M109-CN5040-010`（p8）与 `M111-CN5030-010`（p8），该模板的 BOM「供应商名称」列确指各子物料原厂（如 `中塑`、`康烨`、`晨力`），而本文件第 7 页供应商误将自身公司名 `广正` 填入「供应商名称」列，与第 21 页材料宣告表（`中塑`、`康烨`）矛盾（且第 7 页物料名称中也注明了 `(ZS)` 与 `(康烨)`）。经与用户确认，正确恢复列名后本规则应判 `FAIL / MATERIAL_BOM_MISMATCH`。
- **40 份 Regression Set 样本普查发现的同源缺陷**：
  1. `M109-CN5040-010`（p8）、`M111-CN5030-010`（p8）与 `M411` 为同款表头（`名称` / `供应商名称`），且均在第 9/10 页存在未被 `SectionIndex` 识别的 `样品FAI尺寸检测报告 / Product Dimension Inspection Report`，导致 BOM 页窗口吞入 FAI 报告，末页 `包装作业指导书` 表内还含 `BOM清单` 字样。
  2. `N402-CRP000-020`（FM-823，p24 标题 `TL69PTS00H5GQ项目- BOM LI ST`、列名 `零件名称\nPart Name` / `物料描述` / `制造商名称`、目录行内页码 `--------------24`）与 `P104-CQZ000-000`（FM-920，p29 `5、List of main materials of battery 电池主要物料清单` 在 4 行版权页眉之后、列名 `供应商`/`品牌`）此前均漏检 `found=False`。

### 修复与验证摘要

- **代码改动（当前在 `letter-auto` 工作区本地已改未 commit，基于 `aea3691`；详见 `letter-auto/evolution/EV-048-bom-header-disambiguation-and-page-ocr-scope.md`）**：
  - `src/letter_auto/documents/bom.py`：`MATERIAL_NAME_ALIASES` 补充 `"零件名称"` / `"part name"`，新增 `EXACT_MATERIAL_NAME_ALIASES = ("名称", "name")` 仅作整格/双语分段精确匹配；扩展 `MATERIAL_MANUFACTURER_ALIASES` 与排除词（排除 `"料号/编号/part/code/油墨/油漆"` 后兜底 `"厂商/供应商/制造商"` 与 `"品牌/brand"`），未显式匹配型号列时以 `"物料描述"` 补充；新增 `BOM_TITLE_MARKERS` 中的 `"bomlist"`、前 8 行短标题扫描与 `"包装作业指导书"` 排除；新增 `bom_pages_needing_ocr`，区分纯文本可读多行原生表无名称（`BOM_NAMES_EMPTY`）与 OCR 不可恢复（`BOM_NAMES_UNREADABLE`）。
  - `src/letter_auto/v2/probes.py`：`_bom_extractor_probe` 仅统计 BOM 目标页自身 OCR 状态；新增异步 `_run_bom_extractor` 挂载至 `BOM_EXTRACTOR.runner`，对非文本/无多行原生表含图 BOM 页通过 `document_ocr_session` 按需补扫。
  - `src/letter_auto/documents/sections.py`、`src/letter_auto/documents/tables.py`：`SECTION_ALIASES` 补充 `全尺寸测量报告`（含 `"样品FAI尺寸检测报告"`、`"Product Dimension Inspection Report"`）、`电池主要物料清单` 与 `保护板参数规格`，`_parse_toc_pages` 支持行内引导符页码；`tables.py` 的 `_KNOWN_TABLE_HEADERS` 对齐散块重建表头白名单。
  - `tests/unit/v2/test_v2_bom_extract.py`、`test_v2_section_title_line.py`、`test_v2_table_extraction.py`：新增 9 项回归测试。
- **验证证据**：
  - `M411-CN5027-010` 端到端重跑 `run_inspection(..., template_id="FM-821", rule_ids=["MATERIAL_DECLARATION_BOM"])` → `FAIL / MATERIAL_BOM_MISMATCH`（`pages=[7, 8]`，`unreadable=False`），报告保存至 `after_report`。
  - `ruff check`（7 个改动 Python 文件）全过；`LETTER_AUTO_DISABLED_RULES="" .venv/bin/pytest tests/unit/ tests/integration/ -q` 共 `1503 passed, 4 skipped`。
  - 负对照 `M725-CNM000-002华熠V1.0.pdf`、`P237-CQM010-000.pdf`、`M709-CL7001-018.pdf`（及 `M716-CL7050-001.pdf`）单跑 `MATERIAL_DECLARATION_BOM` 均 `PASS / MATERIAL_BOM_MATCH`。
  - 注：排查中 `P101-CRY020-000`（第 12 页扫描件）与 `辅料标准承认书`（第 7 页）调用云端 MinerU 接口返回 HTTP 403，未获得这两份扫描件的线上 OCR 表格实测结果（按需补扫与散块重建路径由离线 `FakeOcrProvider` 单测验证）。
