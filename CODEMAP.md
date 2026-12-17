# CODEMAP.md

本文件只说明文件职责，帮助定位下一份应该读取的内容。实际文件内容是当前行为的最终事实。

## 根目录

- [`AGENTS.md`](AGENTS.md) — 任务路由、工作规则、验证方式，以及评测的总体阶段和 P0 切片进度。
- [`spec.md`](spec.md) — 评测方案的权威设计记录：已确认事实（F）、决策（D）、数据集、项目结构、P0 纵向切片步骤与进度。
- [`manifest.jsonl`](manifest.jsonl) — 评测用例清单：文件 sha256、原始文件名、模板、送检日期、内容族，以及这三项是否已由用户确认。
- [`pyproject.toml`](pyproject.toml) — 只提供 pytest 配置，不声明依赖。
- [`setup_env.sh`](setup_env.sh) — 按 `../letter-auto/uv.lock` 重建 `.venv`，保证评测与生产依赖一致。
- [`.gitignore`](.gitignore) — 排除虚拟环境、运行记录、标注页图片、挖掘数据和由脚本生成的锁文件导出。

## harness

- [`harness/build_manifest.py`](harness/build_manifest.py) — 从 PDF 计算 sha256 与页数，结合人工确认的模板、送检日期、内容族生成 `manifest.jsonl`。
- [`harness/run.py`](harness/run.py) — 在固定配置下对 manifest 用例调用 `run_inspection`，把规则观测写入 `records/<run_id>/`；开跑前校验依赖与锁文件一致，gate 判 FAIL 时补跑关闭 gate 的诊断轨。
- [`harness/observation.py`](harness/observation.py) — 把 letter-auto 的 `RuleObservation`、Evidence 和 `ProbeCall` 序列化并组装成评测记录，不做评分。
- [`harness/propose.py`](harness/propose.py) — 从一次运行记录生成标注页的条目、预填的系统结论（盲标条目除外）和全部页面图片。
- [`harness/golden.py`](harness/golden.py) — 定义黄金标注的 schema 与读取校验，导出和评分共用。
- [`harness/export_goldens.py`](harness/export_goldens.py) — 校验标注页导出的 JSON 并转成 `goldens/<case_id>.json`，校验失败时不写文件，默认不覆盖已有 golden。
- [`harness/score.py`](harness/score.py) — 用本地运行记录和黄金标注计分，输出生产轨、关闭 gate 诊断轨、根因与受影响规则，并可与基线比较门禁。
- [`harness/p1_replay.py`](harness/p1_replay.py) — 复用 S6 的离线 Judge 回放，按轨道报告两轮一致性、翻转证据差异及 Top 3 盲标缺口。
- [`harness/p1_annotation.py`](harness/p1_annotation.py) — 按原件页码和行数生成 P1 盲标题目，校验主人确认的 25 项标注并导出独立候选。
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

- [`tests/test_export_goldens.py`](tests/test_export_goldens.py) — 验证黄金标注 schema 与 `export_goldens` 对有效和无效输入的行为。
- [`tests/test_judge_replay.py`](tests/test_judge_replay.py) — 从本地 S3 Evidence 离线回放 Judge，验证三类注入及其评分结果。
- [`tests/test_p1_replay.py`](tests/test_p1_replay.py) — 验证分轨回放一致性及 Evidence 不同和相同两种翻转归因。
- [`tests/test_p1_first_pass.py`](tests/test_p1_first_pass.py) — 离线验证 F16 分母、旧记录与跨仓并发轨道采集。
- [`tests/test_p1_evidence.py`](tests/test_p1_evidence.py) — 验证字段计分、页界、原判核验和替换回放的归因边界。
- [`tests/test_score.py`](tests/test_score.py) — 验证评分门禁、gate 三种情形、根因与适用性计分，以及输出稳定性。
- [`tests/annotation_logic.test.js`](tests/annotation_logic.test.js) — 用 node 验证标注页 `logic.js` 的校验、进度统计和导出格式。
