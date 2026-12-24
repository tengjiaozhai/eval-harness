# CODEMAP.md

本文件只说明文件职责，帮助定位下一份应该读取的内容。实际文件内容是当前行为的最终事实。

## 根目录

- [`AGENTS.md`](AGENTS.md) — 任务路由、工作规则、验证方式，以及评测的总体阶段和 P0 切片进度。
- [`spec.md`](spec.md) — 评测方案的权威设计记录：已确认事实（F）、决策（D）、数据集、项目结构、P0 纵向切片步骤与进度。
- [`manifest.jsonl`](manifest.jsonl) — 评测用例清单：文件 sha256、原始文件名、模板、送检日期、内容族，以及这三项是否已由用户确认（当前 73 份：26 份已确认 + 47 份待确认）。
- [`pyproject.toml`](pyproject.toml) — 只提供 pytest 配置，不声明依赖。
- [`setup_env.sh`](setup_env.sh) — 按 `../letter-auto/uv.lock` 重建 `.venv`，保证评测与生产依赖一致。
- [`.gitignore`](.gitignore) — 排除虚拟环境、运行记录、标注页图片、挖掘数据和由脚本生成的锁文件导出。

## harness

- [`harness/build_manifest.py`](harness/build_manifest.py) — 保留已确认用例（含 `CONFIRMED_OVERRIDES` 固化的 14 份封面核验记录）并扫描全量资料目录，结合内容族聚类、37 份附录与历史库提示生成 `manifest.jsonl` 与盘点报告。
- [`harness/field_reports.py`](harness/field_reports.py) — 将 `field-reports/*.md` 与同族退役 Holdout 样本合并转换为已确认 `goldens/<case_id>.json` 和清单条目。
- [`harness/identity.py`](harness/identity.py) — 基于 16×16 四向旋转指纹与 100dpi 精确哈希识别修订对、聚出 `content_family_id` 并检查跨集泄漏。
- [`harness/sync_prod.py`](harness/sync_prod.py) — 只读 SSH 与生产库同步本地缺失 PDF，按指纹去重、恢复原文件名并按内容族暴露度分集。
- [`harness/import_history.py`](harness/import_history.py) — 只读导入生产库测试方 2026-12-10 批次作为参考基线并统计 n=2 翻转率。
- [`harness/push_langfuse.py`](harness/push_langfuse.py) — 推送脱敏用例元数据与确定性指标分数到自托管 Langfuse（严禁上传 PDF 或 Evidence）。
- [`harness/run.py`](harness/run.py) — 在固定配置下对 manifest 用例调用 `run_inspection`（支持 `--confirmed-only` / `--set`），把规则观测写入 `records/<run_id>/`；开跑前校验依赖与锁文件一致，gate 判 FAIL 时补跑关闭 gate 的诊断轨。
- [`harness/observation.py`](harness/observation.py) — 把 letter-auto 的 `RuleObservation`、Evidence 和 `ProbeCall` 序列化并组装成评测记录，不做评分。
- [`harness/propose.py`](harness/propose.py) — 从运行记录生成标注页条目（支持 `slice` / `scheme-a`、`--skip-goldens` 与按用例整组切批）、预填系统结论（盲标除外）与页面图片。
- [`harness/golden.py`](harness/golden.py) — 定义黄金标注的 schema 与读取校验，导出和评分共用。
- [`harness/export_goldens.py`](harness/export_goldens.py) — 校验标注页导出的 JSON 并转成 `goldens/<case_id>.json`，校验失败时不写文件，默认不覆盖已有 golden。
- [`harness/score.py`](harness/score.py) — 用本地运行记录和黄金标注计分，输出生产轨、关闭 gate 诊断轨、根因与受影响规则，并可与基线比较门禁。
- [`harness/report.py`](harness/report.py) — 生成单文件交互式 HTML 成绩单（汇总逐用例、逐规则、F16 首答合法率与可选基线对照，不含 Evidence/PDF）。
- [`harness/report_template.html`](harness/report_template.html) — 单文件成绩单 HTML/CSS/JS 模板，含明暗主题、筛选搜索与三标签视图。
- [`harness/p1_replay.py`](harness/p1_replay.py) — 复用 S6 的离线 Judge 回放，按轨道报告两轮一致性、翻转证据差异及 Top 3 盲标缺口。
- [`harness/p1_annotation.py`](harness/p1_annotation.py) — 按原件页码和行数生成 P1 盲标题目（仅限 P0 切片 5 份），校验主人确认的 25 项标注并导出独立候选。
- [`harness/p1_first_pass.py`](harness/p1_first_pass.py) — 分轨统计 Probe 首次输出合法率与免重开率，单列未采集、未知和传输故障。
- [`harness/p1_evidence.py`](harness/p1_evidence.py) — 先核验两轮原判和原因码，再对照 Top 3 黄金字段并回放替换后的 Judge。

## harness/annotation_ui

- [`harness/annotation_ui/index.html`](harness/annotation_ui/index.html) — 标注页的布局与样式，含明暗两套主题。
- [`harness/annotation_ui/app.js`](harness/annotation_ui/app.js) — 标注页交互：翻页看图、点选标注、保存到页面存储、导出 JSON。
- [`harness/annotation_ui/logic.js`](harness/annotation_ui/logic.js) — 标注页的纯逻辑（空白标注、确认校验、进度统计、导出格式），不依赖 DOM。

## goldens

- [`goldens/case-*.json`](goldens/case-0e10981571ff.json) — 每个评测用例的规则级黄金标注，由用户确认，随用例 `case_id` 命名。

## field-reports

- [`field-reports/_TEMPLATE.md`](field-reports/_TEMPLATE.md) — 记录用户修复现场问题的模板，YAML 头加自由正文。
- [`field-reports/<日期>-<料号>-<规则>.md`](field-reports/2026-12-11-M111-CN5030-010-REQUIRED_SEALS.md) — 用户修复现场问题后的记录，可转成黄金标注和故障目录条目。

## tests

- [`tests/test_build_manifest.py`](tests/test_build_manifest.py) — 验证 `build_manifest` 保留已确认用例、D66 整族转 Regression、防泄漏及 `run.py` 筛选门禁。
- [`tests/test_export_goldens.py`](tests/test_export_goldens.py) — 验证黄金标注 schema 与 `export_goldens` 对有效和无效输入的行为。
- [`tests/test_field_reports.py`](tests/test_field_reports.py) — 验证多份现场报告合并、结论冲突拒批、D50 退役样本与防覆盖保护。
- [`tests/test_identity.py`](tests/test_identity.py) — 验证逐页旋转/修订识别、内容族聚类、真实样本区分及 Holdout 泄漏检查。
- [`tests/test_import_history.py`](tests/test_import_history.py) — 验证测试方批合成、gate 截断补全、n=2 翻转统计与 `score` 兼容。
- [`tests/test_judge_replay.py`](tests/test_judge_replay.py) — 从本地 S3 Evidence 离线回放 Judge，验证三类注入及其评分结果。
- [`tests/test_p1_replay.py`](tests/test_p1_replay.py) — 验证分轨回放一致性及 Evidence 不同和相同两种翻转归因。
- [`tests/test_p1_first_pass.py`](tests/test_p1_first_pass.py) — 离线验证 F16 分母、旧记录与跨仓并发轨道采集。
- [`tests/test_p1_evidence.py`](tests/test_p1_evidence.py) — 验证字段计分、页界、原判核验和替换回放的归因边界。
- [`tests/test_propose.py`](tests/test_propose.py) — 验证方案 A 选规、停用规则过滤、新增取页、按用例切批与盲标不进 `prefill.json`。
- [`tests/test_push_langfuse.py`](tests/test_push_langfuse.py) — 验证 Langfuse 推送载荷、隐私拦截、dry-run 与失败降级。
- [`tests/test_report.py`](tests/test_report.py) — 验证交互式成绩单生成、隐私隔离、旧记录兼容、基线子集对照与 script 转义。
- [`tests/test_score.py`](tests/test_score.py) — 验证评分门禁、gate 三种情形、根因与适用性计分，以及输出稳定性。
- [`tests/test_sync_prod.py`](tests/test_sync_prod.py) — 验证生产同步去重、原文件名恢复优先级、内容族分集与防覆盖碰撞。
- [`tests/annotation_logic.test.js`](tests/annotation_logic.test.js) — 用 node 验证标注页 `logic.js` 的校验、进度统计和导出格式。

## geval_lab（P2 DeepEval + G-Eval 独立实验实验室）

- [`setup_geval_env.sh`](setup_geval_env.sh) — 创建独立虚拟环境 `.venv-geval/`（安装 `deepeval`、`httpx`、`pyyaml`、`pytest`，不触碰主 `.venv/`）。
- [`docs/p2-geval-calibration-design.md`](docs/p2-geval-calibration-design.md) — 四幕 G-Eval 校准、人机一致率、`DAGMetric` 与偏差体检的设计文档。
- [`geval_lab/__init__.py`](geval_lab/__init__.py) — 包入口，强制设置 `DEEPEVAL_TELEMETRY_OPT_OUT=1`。
- [`geval_lab/llm_adapter.py`](geval_lab/llm_adapter.py) — `DeepEvalBaseLLM` 网关适配器（兼容 OpenAI/Anthropic 协议、显式 `trust_env=False`、记录首答合法率/延迟/token）。
- [`geval_lab/smoke_models.py`](geval_lab/smoke_models.py) — 第 0 幕：探测 `newapi.tinno.com` 候选 Judge 模型的可用协议、`logprobs` 与 `GEval` 冒烟表现。
- [`geval_lab/sanitize.py`](geval_lab/sanitize.py) — 确定性脱敏器、16 种 `evidence.type` 精简摘要提取器与 `find_pii_leaks` 静态隐私检查。
- [`geval_lab/build_dataset.py`](geval_lab/build_dataset.py) — 第 1 幕：从 `baseline-26-v2` 分层抽取 40 条真实 + 8 条合成坏例（Dev 30 / Test 18），生成 Dev 预标与封存 Test 预标。
- [`geval_lab/annotate_server.py`](geval_lab/annotate_server.py) — 本地网页标注服务（`127.0.0.1:8765`，服务端强制过滤 Test 预标、校验输入并原子落盘）。
- [`geval_lab/annotate_ui.html`](geval_lab/annotate_ui.html) — 单文件零 CDN 标注台（明暗双主题、Dev 折叠预标防锚定、Test 纯盲标）。
- [`geval_lab/online/collect.py`](geval_lab/online/collect.py) — 路线 A 第 1 步：只读采集生产 `letter_inspections` 与自托管 Langfuse trace，执行子树拆分、保守对齐、四层清洗与脱敏。
- [`geval_lab/online/dashboard.py`](geval_lab/online/dashboard.py) — 路线 A 第 1 步：生成单文件零 CDN 确定性在线质量仪表盘（按日/版本趋势、准入率、证据缺口清单）。
- [`geval_lab/online/rubrics_online.yaml`](geval_lab/online/rubrics_online.yaml) — 路线 A 第 2 步在线评测 Rubric（`online-v1`，CTX 门控 4 维度）。
- [`geval_lab/online/score_online.py`](geval_lab/online/score_online.py) — 路线 A 第 2 步：对真实线上非 `PASS` 说明运行 DeepEval `GEval` 并抽取 15 条盲标复核包。
- [`geval_lab/online/report_geval.py`](geval_lab/online/report_geval.py) — 路线 A 第 2 步：生成单文件零 CDN 在线 `GEval` 评分与 CoT 理由交互式报告。
- [`geval_lab/calibrate.py`](geval_lab/calibrate.py) — 纯 Python 透明人机一致率引擎（$P_o$、Cohen's $\kappa$、QWK、Spearman $\rho$、差评 P/R/F1、3×3 混淆矩阵与分歧清单）。
- [`geval_lab/metrics_dag.py`](geval_lab/metrics_dag.py) — `online-v3` 对照：基于 DeepEval `DAGMetric` 的四维二元判断树裁判。
- [`geval_lab/bias_audit.py`](geval_lab/bias_audit.py) — LLM Judge 三项偏差体检（自一致率 n=3、长度偏差、A/B 位置翻转率，D44）。
- [`geval_lab/online/rubrics_online_v2.yaml`](geval_lab/online/rubrics_online_v2.yaml) — 修复数据层污染并补齐截断/口径边界的在线 Rubric v2。
- [`geval_lab/online/rubrics_online_v2.1.yaml`](geval_lab/online/rubrics_online_v2.1.yaml) — 基于 `online_blind_18` 分歧收紧边界的在线 Rubric v2.1（含 `optional_evidence` 透传）。
- [`geval_lab/online/rubrics_online_v2.2.yaml`](geval_lab/online/rubrics_online_v2.2.yaml) — 同步 CPK 口径演化边界进 `consistency` 并钉死汇总计数 `actionability=0` 的在线 Rubric v2.2。
- [`geval_lab/online/run_calibration_lab.py`](geval_lab/online/run_calibration_lab.py) — 路线 A 第 4 步编排：`v1 → v2 → v3(DAG)`、3 模型跨裁判矩阵与三项偏差体检。
- [`geval_lab/online/report_calibration.py`](geval_lab/online/report_calibration.py) — 生成单文件零 CDN 人机一致率校准总看板 HTML。
- [`geval_lab/tests/`](geval_lab/tests/test_sanitize.py) — 独立离线单测（由 `.venv-geval/bin/python -m pytest geval_lab/tests` 执行）。
