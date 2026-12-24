# BUG-005 复现说明

## 复现步骤
以 FM-818 模板重新提交 M601-CQ3100-003.pdf（B 批），读取 FULL_DIMENSION_REPORT 结果。

## 关联批次
见 `regression/reg_A~D.json` 及 `regression/reg.log`。

## 复现脚本
本轮批次已由 `regression/run_reg.py` + `manifest_reg.py` 驱动；复跑请指定同模板与同批文件。
