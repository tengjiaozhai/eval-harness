# BUG-002 复现说明

## 复现步骤
以 FM-821 模板重新提交 M323-CNQ030-000 AE804A光辉版电池盖解锁键 丝绸白.pdf（C 批 batch_959b4244d89c472c9c4a096e479c7321），读取 FAI_THROUGHPUT 结果。

## 关联批次
见 `regression/reg_A~D.json` 及 `regression/reg.log`。

## 复现脚本
本轮批次已由 `regression/run_reg.py` + `manifest_reg.py` 驱动；复跑请指定同模板与同批文件。
