"""P2 DeepEval + G-Eval 审核解释评测与人工校准实验室。

导入本包时强制关闭 DeepEval 匿名遥测（D1、D2）。
"""

from __future__ import annotations

import os

os.environ["DEEPEVAL_TELEMETRY_OPT_OUT"] = "1"
