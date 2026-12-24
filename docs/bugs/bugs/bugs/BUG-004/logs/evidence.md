# BUG-004 证据摘录

- regression/reg_A.json、regression/regression-comparison.json；基线 generalization/batch_b0.json。

## 实际结果
本轮 status=FAIL，reason_code=MATERIAL_BOM_MISMATCH，message=「BOM 清单「后壳」未在产品材料宣告表中一致申报；BOM 清单「电池盖」未在产品材料宣告表中一致申报。」

## 说明
- 完整差异见 `regression/regression-comparison.json` 与 `regression/_diff_detail.txt`。
