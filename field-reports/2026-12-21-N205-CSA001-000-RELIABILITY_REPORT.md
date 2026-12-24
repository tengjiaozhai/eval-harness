---
# ── 文档 ──
pdf_filename: "长讯N205-CSA001-000-N280B BB屏蔽罩不锈钢绝缘漆长讯-承认书.pdf"
pdf_saved_to: "承认书智能检测-资料/Regression Set/"
template_id: "FM-821"
accepted_at: "2026-12-07"
prod_batch_id: ""

# ── 问题 ──
reported_by: "user"
reported_at: "2026-12-21"
user_words: "可靠性报告\n可靠性报告结果列第 1 行不可读或结果文本未知。   12页有可靠性报告 /diagnosing-bugs 分析 无法判断的原因"
rules:
  - rule_id: "RELIABILITY_REPORT"
    expected: "PASS"
    actual: "INCONCLUSIVE"
    actual_reason_code: "RELIABILITY_RESULT_UNREADABLE"
    actual_message: "可靠性报告结果列第 1 行不可读或结果文本未知。"
    defects: []
    pages: [12, 13, 14]
    evidence_quote: "第 12 页盐水喷雾试验报告（Reliability test report）「试验结果判定」单元格为「测试OK」；第 13 页纸带耐磨测试报告「判定 determine」列为「OK」；第 14 页厚度测试报告「判定 determine」列 5 个样品行均为「OK」。"
    readability: "readable"

# ── 修复（修完再填）──
failure_layer: "JUDGE_LOGIC"
root_cause: "src/letter_auto/v2/rules.py 中 _PASS_TERMS 仅包含 {\"ok\", \"pass\", \"合格\", \"通过\"}，_classify_result('测试OK') 归一化为 '测试ok' 后精确匹配失败返回 'unknown'，继而被 _reliability_row_buckets 归入 unknown_rows 并以 RELIABILITY_RESULT_UNREADABLE 报出笼统文案「可靠性报告结果列第 1 行不可读或结果文本未知。」（next_action 固定为 provide_clear_scan）。"
fix_commit: ""
regression_test: "tests/unit/v2/test_v2_reliability_report.py::test_judge_n205_csa001_test_ok_row_passes"
before_report: "field-reports/assets/2026-12-21-N205-CSA001-000-RELIABILITY_REPORT-before.json"
after_report: "field-reports/assets/2026-12-21-N205-CSA001-000-RELIABILITY_REPORT-after.json"
negative_control:
  - "M715-CQZ000-012.pdf"
  - "M109-CNQ403-010 AE804A 光辉版前壳承认书(1).pdf"
  - "N706-CRJ000-000 U502BF  V1.0 当代.pdf"
---

## 说明

### 文档与资产归属说明

- 本报告主档按用户提供的文件名 `长讯N205-CSA001-000-N280B BB屏蔽罩不锈钢绝缘漆长讯-承认书.pdf` 建档（`manifest.jsonl` 第 66 行 `case-67f53dfbde55`，`accepted_at: 2026-12-16` 取自 `first_prod_inspection`；本报告 `accepted_at` 填封面日期 `2026-12-07`，`RELIABILITY_REPORT` 不依赖日期）。
- `before_report` 取自 `eval-harness/records/expand-f16-baseline/case-61e485181e3a.json` 的 `tracks[0].report`：`case-61e485181e3a`（`N205-CSA001-N280B BB屏蔽罩不锈钢绝缘漆长讯承认书.pdf`）与本文件 SHA-256 完全一致（`7cd4ca4336d6402acb06b201c1ca0fde55079e97259d32d55e3a9681401afd29`），该记录中 `RELIABILITY_REPORT` 的 `evidence_id` 为 `reliability_report_p12-14`，`result_rows` 为第 12 页 `'测试OK'` + 第 13–14 页 6 行 `'OK'`。
- 同源文档 `N205-CSA000-N280B_BB屏蔽框洋白铜绝缘漆长讯承认书.pdf`（`case-4ffcf4334b98`，`baseline-26-v1`）也在第 12 页因 `'测试OK'` 触发同一报错，本次修复回放后一并转为 `PASS/RELIABILITY_REPORT_VALID`。

### 现象与根因

- 17 页 PDF 全部为无文本层扫描件。经目视核验渲染图与实测内网 MinerU OCR（`http://172.22.22.67:8000`，`mineru-v1:structured-content:4:advanced:ocr`，第 12–14 页耗时 9.94s）：
  - 第 12 页 `text` 含 `可靠性测试报告 Reliability test report`，`Table 0 R19` 准确读出 `试验结果判定 | 测试OK`。
  - 第 13 页 `Table 0 R0` 为 `纸带耐磨测试报告 Reliability test report`（图面判定列为 `OK`）。
  - 第 14 页 `Table 0 R0` 为 `厚度测试报告 Reliability test report`，`R8–R12` 共 5 行末尾均为 `OK`。
  - 第 15 页起为《产品质量证明书》，不属于可靠性报告。
- 根因在 `JUDGE_LOGIC` 层：`src/letter_auto/v2/rules.py:3060` 的 `_PASS_TERMS` 缺少 `"测试ok"`。归一化后精确匹配失败导致 `unknown`，且规则把 `unreadable`/`absent` 与 `unknown` 混为同一句报错文案、未输出原文，并将 `next_action` 固定设为 `provide_clear_scan`。

### 修复与验证摘要

- **基线 SHA**：`f4edf47ba5c82dc8e380851ff5b5b7abe3905e42`（当前工作树未提交，故 `fix_commit: ""`）。
- **改动**：
  - `src/letter_auto/v2/rules.py`：`_PASS_TERMS` 新增 `"测试ok"`（仍为归一化精确集合匹配，`"测试NG"` / `"测试不OK"` 保持 `unknown`）。
  - `tests/unit/v2/test_v2_reliability_report.py`：补充 `test_classify_result_pass`（`"测试OK"` / `"测试 OK"`）、`test_classify_result_unknown`（`"测试NG"` / `"测试不OK"`）与 `test_judge_n205_csa001_test_ok_row_passes`。
- **验证证据**：
  - 先跑新增单测确认红灯（`2 failed, 18 passed`），修复后 `.venv/bin/pytest -q tests/unit/v2/test_v2_reliability*.py` → **`50 passed, 2 skipped`**。
  - `.venv/bin/ruff check src/letter_auto/v2/rules.py tests/unit/v2/test_v2_reliability_report.py`：本次改动行零问题（`rules.py:1321` 有一处无关既有未提交改动的 `E501`，未触碰）。
  - 真实证据回放（`ReliabilityReportEvidence` → `reliability_report()`）：
    - `case-61e485181e3a`（`FM-821`，同 SHA-256）→ `INCONCLUSIVE/RELIABILITY_RESULT_UNREADABLE` 变为 **`PASS/RELIABILITY_REPORT_VALID`**（已写入 `after_report`）。
    - `case-4ffcf4334b98`（`FM-821`，`N205-CSA000`）→ `INCONCLUSIVE/RELIABILITY_RESULT_UNREADABLE` 变为 **`PASS/RELIABILITY_REPORT_VALID`**。
    - 3 份负对照文档（`regression` 集，跨 `FM-821` / `FM-820`）均保持 **`PASS/RELIABILITY_REPORT_VALID`**：`M715-CQZ000-012.pdf`（P14–16）、`M109-CNQ403-010 AE804A 光辉版前壳承认书(1).pdf`（P17–18）、`N706-CRJ000-000 U502BF  V1.0 当代.pdf`（P22–23）。
- **未覆盖 / 后续建议**：
  - 本次仅做最小修复（加入 `"测试ok"`），未重跑在线 `AgentProbe` 端到端链路；其余历史记录里出现的描述性结果词（如 `"试验后无异常"`）以及拆分 `unreadable` / `unknown` 报错文案与 `next_action` 留待业务口径确认后另行处理。
