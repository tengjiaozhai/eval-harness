# BUG-001 复现说明

## 复现步骤
使用模板 FM-821 重新提交上述 3 份 PDF（经网页端 MCP：create_batch_upload_urls → PUT → start_inspection_batch → get_inspection_batch），读取 DOCUMENT_QUALITY 结果并与 2026-12-10 基线 regression/generalization 数据对照。

## 关联批次
见 `regression/reg_A~D.json` 及 `regression/reg.log`。

## 复现脚本
本轮批次已由 `regression/run_reg.py` + `manifest_reg.py` 驱动；复跑请指定同模板与同批文件。
