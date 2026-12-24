# BUG-005 证据摘录

- regression/reg_B.json、regression/regression-comparison.json；基线 generalization/batch_b2.json。

## 实际结果
本轮 status=FAIL，reason_code=FULL_DIMENSION_SAMPLE_INVALID，message=「报告第 1~5 行有效数字 Sample 少于 5 个或包含无效值（另有 1 项类似情况）。」

## 说明
- 完整差异见 `regression/regression-comparison.json` 与 `regression/_diff_detail.txt`。
