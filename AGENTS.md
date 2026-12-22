# AGENTS.md

## 权威来源

- 当前文件内容：实际状态。
- `spec.md`：评测方案的设计与决策记录，按 F、D 编号检索；§7 是 P0 纵向切片及其进度。
- `CODEMAP.md`：文件职责导航，不重复本文件的路由。
- `../letter-auto/docs/CONTEXT.md`：评测术语（评测用例、内容族、规则适用性、根因事件、送检日期、诊断项、黄金标注）。
- `../letter-auto/evolution/EV-045-eval-rule-observation-seam.md`：letter-auto 侧评测接缝 `on_rule_complete` 的决策。

## 任务路由

| 当前任务 | 先读 |
| --- | --- |
| 查找某项能力在哪个文件 | `CODEMAP.md` |
| 了解某个设计的依据或某个 F、D 编号 | `spec.md`（按编号检索） |
| 了解当前进度与下一步 | 本文件「评测进度」；细节见 `spec.md` §7 |
| 新增或修改评测用例 | `harness/build_manifest.py`，用例身份与确认规则见 `spec.md` D61 |
| 运行评测 | `harness/run.py`（文件头有用法与固定配置） |
| 重建环境 | `setup_env.sh` |
| 标注或修改黄金标注 | `harness/golden.py`、`harness/export_goldens.py`、`harness/annotation_ui/` |
| 实现或修改评分 | `spec.md` §6 的指标与计分细则、D62–D65，以及 `harness/score.py`、`harness/golden.py` |
| 记录用户修复的现场问题 | `field-reports/_TEMPLATE.md`，转换规则见 `spec.md` D60 |
| 修改 letter-auto 的评测接缝 | `../letter-auto/evolution/EV-045-eval-rule-observation-seam.md` 与 `src/letter_auto/v2/inspection.py` |

## 工作规则

1. 根据任务路由读取文件，不为了解整个仓库而加载全部文档。
2. `CODEMAP.md` 只负责导航；与文件内容冲突时，以实际文件为准。文件新增、删除、移动或核心职责变化时，同步检查 `CODEMAP.md`。
3. 环境只用 `./setup_env.sh` 建，严格按 `../letter-auto/uv.lock`；不要运行 `uv sync` 或 `uv add`（D71）。`run.py` 开跑前会比对已安装版本与锁文件，不一致即拒绝运行。
4. 评测运行固定 `LETTER_AUTO_DISABLED_RULES=PAGE_SEQUENCE,ALL_CAVITIES_COVERED` 与 `MINERU_ENGINE=local`，不依赖本机 `.env`（D8）。每份文档的 `accepted_at` 取 `manifest.jsonl`，不用运行当天日期（D54、D72）。
5. 黄金标注只来自用户本人确认，不得把系统输出当作黄金。盲标条目的系统结论不得写入 `annotation/prefill.json`。已有 golden 不被重新导出覆盖；复核后改结论，直接改 golden 并把原值和原因写进该条 `notes`。
6. 生产库只读：不写、不删、不重启、不做 DDL。凭据不写入本仓库任何文件。
7. PDF 和 Evidence 不上传任何第三方评测平台。
8. 不进 git：`.venv/`、`records/`、`annotation/`、`mining/`、PDF；进 git：`goldens/`、`manifest.jsonl`、`field-reports/`、代码和 `spec.md`（D35、D60）。
9. 修改 `spec.md` 里已有决策时，在旧决策行首标注「〔第 N 轮：…〕」，不删除。步骤状态变化时，同步更新 `spec.md` §7 和本文件「评测进度」。
10. 评测代码只放本仓库；letter-auto 只增加接缝及其单测（D19）。letter-auto 工作区里有他人未提交的改动时，只暂存自己的文件，不用 `git add -A`。
11. 保持最小改动，不修改当前任务无关的文件。

## 验证

- Python 测试：`.venv/bin/python -m pytest`，当前 83 个。
- 标注页逻辑：`node --test tests/annotation_logic.test.js`，当前 15 个。
- 评测运行：`.venv/bin/python -m harness.run --confirmed-only`（或 `--cases <label>`）。
- 评测评分：`.venv/bin/python -m harness.score records/<run_id>`，用 `--baseline records/<base_run_id>` 检查门禁。
- 成绩单预览：`.venv/bin/python -m harness.report records/<run_id>`（可选 `--baseline records/<base_run_id>`、`--open`）。
- 在 letter-auto 里跑全量 v2 单测前先清空 `LETTER_AUTO_DISABLED_RULES`：本机 `.env` 会让 5 个旧测试失败，未改动的 HEAD 上同样失败。

## 评测进度

截至 2026-12-19。步骤状态变化时更新本节，详细验收与结果见 `spec.md` §7。

### 总体阶段

| 阶段 | 内容 | 状态 |
| --- | --- | --- |
| 设计对齐 | 11 轮对齐，F1–F42、D1–D72，外部评审消融 | 已完成 |
| P0 纵向切片 | 5 份用例 × 6 条规则，先把整条链路在小样本上跑通，达标才扩大规模 | 步骤已完成，8/8，主人 2026-12-12 判定通过 |
| 扩展阶段（切片达标后按需） | 生产 PDF 只读拷贝与按内容族分集 → 全量 Regression 基线 → Langfuse 推分 → 生产库加 `git_sha` 列 → 导入测试方运行作参考基线 | 工具链与 26 份全 8 模板黄金基线已完成（164 条 confirmed 规则；清单 73 份：26 已确认 + 47 待确认）；其余 34 份 Regression 可按 D40 差分复核按需沉淀 |
| P1 失败归因 | 补 Top 3 规则的黄金证据字段；对比「真实 Evidence → Judge」与「黄金 Evidence → Judge」，定位故障在取证层还是 Judge 层 | 已完成（第 1–4 片均已合入主干，并已于 `expand-f16-baseline` 采集真实 F16 首答数据） |
| P2 泛化 | PDF 层变形与缺陷注入、DeepEval GEval 评审核解释、跨版本对比与门禁 | 未开始 |

### P1 第 1 片结果（2026-12-12）

主人于 2026-12-12 将 Top 3 定为 F14 的 FULL_DIMENSION_REPORT、DOCUMENT_QUALITY、REQUIRED_SEALS。运行 `.venv/bin/python -B -m harness.p1_replay` 可查看两轮各 90/90 的回放结果、3 对翻转的证据差异及 15 项盲标缺口。

### P1 第 2 片（标注工具）

5 份文档共 10 项规则、15 项证据，全部盲标。全尺寸标报告有无及首页，取首、中、末行的规格文字与样本可读性。N706 图纸质量仅标第 7–8 页，区别于系统检查的第 7–10 页。其余范围与命令见 `spec.md` 同名小节。发布时使用 `annotation/p1/` 的题集，勿混用 S4 文件。

### 第 2 片结果（2026-12-14）

主人完成 25 项盲标，已合并进 `goldens/`，规则标注从 30 条增至 40 条。两轮生产轨准确率各从 27/27 变为 32/35，gate_off 各从 5/5 变为 6/7。两份 M109 全尺寸报告均漏报。图纸质量中，`n706` 两轮误报，`m109-1` 仅 05 不合理弃判，`m715-1` 仅 06 误报。图纸质量纳入计分后，06 对 05 的门禁由通过变为未通过，唯一回归为 `false_alarms`。

### P1 第 4 片（F16）

两仓接缝均已合入主干，并已于 `records/expand-f16-baseline` 采集 12 份已确认用例真实数据（production 首次合法 0/54、免重开 46/54；gate_off 0/20、15/20）。运行 `.venv/bin/python -B -m harness.p1_first_pass records/<run_id>` 查看分轨指标。旧记录未采集，不能用最终 Evidence 补算首答。

### P0 切片的 8 步

切片通过标准是 S5–S7 全部达成；未达成就不扩大规模，先修评测本身。

| 步骤 | 内容 | 状态 |
| --- | --- | --- |
| S0 | 骨架、按 `uv.lock` 建环境 | 已完成 |
| S1 | letter-auto 接缝（EV-045） | 已完成 |
| S2 | 5 份用例的 manifest（用户已确认） | 已完成 |
| S3 | `harness/run.py` 跑切片，含 gate 关闭诊断轨 | 已完成 |
| S4 | 30 条黄金标注、标注页、导出校验 | 已完成 |
| S5 | `score.py` 与 `test_score.py`：门禁六项、gate 计分、根因与影响分开、适用性判错，必须拦下「全部改判 INCONCLUSIVE」的评审反例 | 已完成 |
| S6 | Judge 离线回放与 CPK、RoHS 日期、缺章注入，报告 M109 修订对和 M715 旋转页对照 | 2026-12-12 选页修复后重跑完成。`slice-05` 的 90 条回放一致，含此前缺数值的 3 份用例在内，5 个 CPK 目标均翻转并被评分器报出。日期、缺章注入及未翻转对照均通过 |
| S7 | A/A 同一版本复跑，记录准确率差和每条规则的翻转率 | 2026-12-12 选页修复后重跑完成。按修订黄金重评，`slice-05` 和 `slice-06` 生产轨准确率均为 27/27，差 0 个百分点，`gate_off` 准确率均为 5/5。生产轨 3/72 对翻转，`gate_off` 0/18 |
