# BUG-001 证据摘录

- 回归批次：reg_A.json（M709-CL7001-018、M725）、reg_B.json（M501-CQ6020-000）；基线：generalization/batch_b0~b3.json。

## 实际结果
3 份语料由基线 PASS 翻转为 FAIL：M501-CQ6020-000美晨V1.0.pdf（PASS[DOCUMENT_QUALITY_ACCEPTABLE]→FAIL[DOCUMENT_QUALITY_DEFECT]：第 7 页图纸不合格，公差表字号极小/像素化）；M709-CL7001-018.pdf（PASS→FAIL：第 5 页图纸不合格，公差表前三行 '~' 缺失或不可辨识）；M725-CNM000-002华熠V1.0.pdf（PASS→FAIL：第 5 页图纸不合格，小字号像素化）。同期另有 5 份 FAIL→PASS（M109-CS9040、M206、M302、M715、P123），呈双向翻转。

## 说明
- 完整差异见 `regression/regression-comparison.json` 与 `regression/_diff_detail.txt`。
