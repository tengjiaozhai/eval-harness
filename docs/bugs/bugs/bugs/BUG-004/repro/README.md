# BUG-004 复现说明

## 复现步骤
以 FM-821 模板重新提交 M109-CNQ403-010 AE804A 光辉版前壳承认书(1).pdf（A 批 batch_c7f0f1e88e324b2d8793502b69d668ca），读取 MATERIAL_DECLARATION_BOM 结果。

## 关联批次
见 `regression/reg_A~D.json` 及 `regression/reg.log`。

## 复现脚本
本轮批次已由 `regression/run_reg.py` + `manifest_reg.py` 驱动；复跑请指定同模板与同批文件。
