#!/usr/bin/env bash
# 为 P2 DeepEval / G-Eval 实验室创建独立虚拟环境（不触碰主 .venv/，D2、D71）。
set -euo pipefail
cd "$(dirname "$0")"

rm -rf .venv-geval
uv venv --python 3.11 .venv-geval
uv pip install --python .venv-geval/bin/python deepeval httpx pyyaml pytest
DEEPEVAL_TELEMETRY_OPT_OUT=1 .venv-geval/bin/python -c 'import deepeval, httpx, yaml; print("deepeval ->", deepeval.__version__)'
