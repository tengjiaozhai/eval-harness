#!/usr/bin/env bash
# 按 letter-auto 的 uv.lock 重建 eval-harness 的虚拟环境（D8：评测与生产同一套依赖）。
# letter-auto 升级依赖或重新锁定后，重新运行本脚本。
set -euo pipefail
cd "$(dirname "$0")"

rm -rf .venv
uv venv --python 3.11 .venv
(cd ../letter-auto && uv export --frozen --no-hashes --no-emit-project --all-groups) > requirements.lock.txt
uv pip install --python .venv/bin/python -r requirements.lock.txt
# 只装 letter-auto 自身（可编辑），依赖已经按锁文件装好。
uv pip install --python .venv/bin/python --no-deps -e ../letter-auto
.venv/bin/python -c 'import letter_auto; print("letter_auto ->", letter_auto.__file__)'
