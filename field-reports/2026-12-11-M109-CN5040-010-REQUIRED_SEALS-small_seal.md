---
# ── 文档 ──
pdf_filename: "M109-CN5040-010 N280A前壳-灰色承认书.pdf"
pdf_saved_to: "承认书智能检测-资料/Regression Set/"
template_id: "FM-821"
accepted_at: "2026-12-11"
prod_batch_id: ""

# ── 问题 ──
reported_by: "user"
reported_at: "2026-12-11"
user_words: "M109-CN5040-010 N280A前壳-灰色承认书.pdf 第 7 页有印章但不是可辨认的彩色章。帮我定位分析一下 这个印章主要比较小，所以出现不可辨认，对于这个 需要你多调研一下 有什么比较好的实践方式，可以彻底根治这一现象"
rules:
  - rule_id: "REQUIRED_SEALS"
    expected: "PASS"
    actual: "FAIL"
    actual_reason_code: "SEAL_NOT_COLORED"
    actual_message: "第 7 页有印章但不是可辨认的彩色章。"
    defects: []
    pages: [7, 6]
    evidence_quote: "第 7 页（A1 横向图纸 2383.94×1683.78 pt，2x 渲染 4768×3368 px）：中下位置存在清晰红色方形「受控文件」印章（真实归一化位置 [0.4606, 0.7003, 0.5020, 0.7276]，仅占整页 0.113% 面积）；第 6 页（A2 图纸 3370×2386 px）中右侧亦存在同款红色「受控文件」章（真实归一化位置 [0.637, 0.632, 0.680, 0.660]）。"
    readability: "readable"

# ── 修复（修完再填）──
failure_layer: "VISION"
root_cause: "16MP A1 整页大图经网关/视觉编码器动态压缩至约 2600–3072 视觉 tokens（约 1700×1200 px 上限）后，仅占 0.113% 面积的红章被缩成约 70×33 px。qwen3.7-plus 在 5/6 次实测中虽能识别出 colored/红色/readable=True，但整页回归归一化 bbox 时 Y 轴频繁漂移 5%–17%（如 [0.43, 0.77, 0.54, 0.82]、[0.46, 0.58, 0.51, 0.63]），错开真章导致 EV-039 局部裁剪算得 wb_d20=0.0 < 0.01 并误否决为 SEAL_NOT_COLORED（另有 1/6 次漏检 seals=[]）；第 6 页亦同因发生 X 轴漂移 [0.57, 0.61, 0.63, 0.66] 误否决。同时走 claude_agent_sdk CLI 子进程还放大单页耗时至 11–24s。"
fix_commit: ""
regression_test: "tests/unit/v2/test_v2_seal_region.py::test_seal_region_slow_path_recovers_drifted_bbox_via_local_recrop"
before_report: ""
after_report: "field-reports/assets/2026-12-11-M109-CN5040-010-REQUIRED_SEALS-after.json"
negative_control:
  - "M111-CN5030-010 N280A后壳-白色承认书.pdf"
  - "M716-CL7050-002.pdf"
  - "M110-CNQ400-000 AE804A 中框组件.pdf"
---

## 说明

### Holdout 退役标注

- 本文档 `M109-CN5040-010` 属于原 Holdout 4 份文档之一（参见 `_TEMPLATE.md` 与 `eval-harness/spec.md` D66）。已归入 `承认书智能检测-资料/Regression Set/`，转换时请标记为 **「已退役」** 并转入 Regression 集；本条与 [2026-12-11-M109-CN5040-010-REQUIRED_SEALS.md](2026-12-11-M109-CN5040-010-REQUIRED_SEALS.md) 同属该文档 `REQUIRED_SEALS` 规则，拆为独立现场记录以区分 Badcase 1（p20 `FIELD_EXTRACTION` / `SEAL_MISSING`）与 Badcase 2（p7/p6 `VISION` / `SEAL_NOT_COLORED`）。
- 文档封面 `DATE` 为 `20261205`（`2026-12-05`），本地复现与修复验证日期为 `2026-12-11`。

### 现象与根因量化数据

- **报错语义澄清**：前端显示「`第 7 页有印章但不是可辨认的彩色章。`」对应 `reason_code="SEAL_NOT_COLORED"`（而非 `SEAL_UNREADABLE`），由 `wb_d20 < 0.01` 像素否决触发。
- **修复前 3 次重复实测（`qwen3.7-plus` CLI，`M109` p7/p6 同图）**：
  - 第 7 页：1 次 PASS（`wb_d20=0.1358`）、1 次 `SEAL_NOT_COLORED`（`colored/红色/readable=True`，但 `bbox=[0.43, 0.77, 0.54, 0.82]` 漂移导致 `wb_d20=0.0`）、1 次 `SEAL_MISSING`（`seals=[]`）。
  - 第 6 页：2 次 PASS（`wb_d20=0.2113, 0.1323`）、1 次 `SEAL_NOT_COLORED`（`bbox=[0.57, 0.61, 0.63, 0.66]` 左偏错开真章 `[0.637, 0.632, 0.680, 0.660]`，`wb_d20=0.0`）。
- **已证伪假设**：绕开 CLI 走直连 HTTP 发给 `qwen3.7-plus` 仍仅 1/3 命中（`http_full_1..3` 两次 Y 轴漂移至 `0.58..0.63` 与 `0.63..0.68`），排除“仅 CLI 客户端缩图”假设；而截取 `881×641` 局部图给同一 `qwen3.7-plus` 则 3/3（100%）精准命中（`wb_d20=0.2899`，耗时 2.66–2.95s）。

### 修复与验证摘要

- **代码改动（当前在 `letter-auto` 工作区本地已改未 commit，基于 `04f3ed5`；详见 `evolution/EV-047-seal-direct-coarse-to-fine.md`）**：
  - `src/letter_auto/v2/vision_client.py`：抽出共用直连 HTTP 入口 `call_vision_json(...)`（`trust_env=False`、`thinking={"type":"disabled"}`、120s read timeout、每次 attempt 取 `model_slot()`、Langfuse OTel 追踪）。
  - `src/letter_auto/v2/probes.py`：`SEAL_REGION` 改走直连 HTTP 并切换 Fast Path 至 `qwen3.8-max`；新增 Coarse-to-Fine Slow Path：**S1** 对 `colored` 但 `wb_d20 < 0.01` 或 `readable=False` 的候选框外扩 `±0.15` 局部高分重裁复核（并豁免 `> 50%` 整页大框）；**S2** 对渲染长边 `>= 2500 px` 大图仍无有效彩章时，先用纯 `pymupdf` 白平衡 `wb_d20` 彩色连通域扫描（`1~4` 候选逐一局部高清核验早停，`> 4` 或 `0` 候选退回 `2×2` 15% 重叠瓦片并发早停与 IoU 去重）。
  - `tests/unit/v2/test_v2_seal_region.py`、`tests/unit/v2/test_v2_budget_wiring.py`：新增 S1 漂移救回、S2 像素候选、S2 `2×2` 瓦片兜底、旁侧蓝块灰章仍拒批、缺 `VISION` 守卫与 `TestSealLeaf` 预算接线测试。
- **验证证据**：
  - `ruff check` 全过；`LETTER_AUTO_DISABLED_RULES="" .venv/bin/pytest tests/unit/ tests/integration/ -q` 共 `1489 passed, 4 skipped`。
  - 真实模型复跑 `M109-CN5040-010`（缓存 OCR 上下文，全 4 页 p1/p6/p7/p20）连续 2 轮均为 `PASS / REQUIRED_SEALS_PRESENT`（11.11s / 11.06s，p6 `wb_d20=0.2317`、p7 `wb_d20=0.3154`、p20 `wb_d20=0.3741`）。
  - 其余验证：`M111-CN5030-010` 裸跑 `PASS`（14.87s）、`N706` p9 淡蓝章 `PASS`（4.15s, `wb_d20=0.1946`）、无章黑白网点反例 `长讯 N205` p8 `FAIL / SEAL_MISSING`（4.83s, `seals=[]`），以及对照 `M716-CL7050-002.pdf`、`M110-CNQ400-000 AE804A 中框组件.pdf` 均 `PASS`。
