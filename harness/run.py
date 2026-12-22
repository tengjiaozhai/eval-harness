"""在固定配置下跑 manifest 中的用例，把每份文档的规则观测落盘到 records/<run_id>/。

用法：
  .venv/bin/python -m harness.run                       # 全部用例
  .venv/bin/python -m harness.run --cases m109-1 n706   # 按 label 子集
  .venv/bin/python -m harness.run --rules ROHS_VALIDITY # 规则子集（按模板过滤，D12）

运行配置（D8、D69g）在此显式固定并写入 _run.json：
  - LETTER_AUTO_DISABLED_RULES 绑定为生产的停用清单（F5），必须在导入 letter_auto 之前设置，
    因为停用集合是进程级缓存。
  - MINERU_ENGINE 固定为 local，不依赖本机 .env。
  - accepted_at 逐份取 manifest（D54）。
  - document_ref 用生产同款的 doc_<uuid>（D37）。
直接调用 run_inspection，不经过 batch/server，因此不写生产历史库，也不创建 Langfuse 客户端。
"""

from __future__ import annotations

import os

# 顺序敏感：必须在导入 letter_auto 之前固定停用规则与 OCR 引擎。
PROD_DISABLED_RULES = "PAGE_SEQUENCE,ALL_CAVITIES_COVERED"
os.environ["LETTER_AUTO_DISABLED_RULES"] = PROD_DISABLED_RULES
PROD_MINERU_ENGINE = "local"
os.environ["MINERU_ENGINE"] = PROD_MINERU_ENGINE

import argparse  # noqa: E402
import asyncio  # noqa: E402
import hashlib  # noqa: E402
import importlib.metadata  # noqa: E402
import json  # noqa: E402
import platform  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402
import traceback  # noqa: E402
import uuid  # noqa: E402
from datetime import date, datetime  # noqa: E402
from pathlib import Path  # noqa: E402

from packaging.markers import Marker  # noqa: E402

from letter_auto.providers.ocr import dotenv_value  # noqa: E402
from letter_auto.v2 import vision_client  # noqa: E402
from letter_auto.v2.git_revision import resolve_git_revision  # noqa: E402
from letter_auto.v2.inspection import (  # noqa: E402
    RULESET_VERSION,
    RuleObservation,
    assemble_plan,
    run_inspection,
    template_rule_ids,
)
from letter_auto.v2.rule import TemplateParams  # noqa: E402
from letter_auto.v2.template_loader import load_template  # noqa: E402
from letter_auto.v2.verdict import RuleStatus  # noqa: E402

from harness.observation import build_track  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
LETTER_AUTO = ROOT.parent / "letter-auto"
GATE_RULE = "COVER_TEMPLATE_IDENTITY"
CASE_TIMEOUT_S = 1200

# 运行配置里会影响结论、且不含密钥的环境变量。
SNAPSHOT_ENV_KEYS = (
    "LETTER_AUTO_DISABLED_RULES",
    "LETTER_AUTO_ORIENTATION_NORMALIZE",
    "MINERU_ENGINE",
    "MINERU_OCR_MODE",
    "MINERU_TIER",
    "MINERU_CLOUD_MODEL_VERSION",
)


def _git(*args: str) -> str:
    out = subprocess.run(
        ["git", *args], cwd=LETTER_AUTO, capture_output=True, text=True, timeout=10, check=False
    )
    return out.stdout


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def lock_mismatches() -> list[str]:
    """已安装的包与 letter-auto/uv.lock 不一致的条目（空列表表示一致）。

    评测环境必须和生产用同一套依赖（D8）：第一次 S3 运行就因为 `uv sync` 解析出了更新的
    langfuse / pymupdf 而失败。不一致时拒绝运行，让用户重跑 setup_env.sh。
    """
    exported = subprocess.run(
        ["uv", "export", "--frozen", "--no-hashes", "--no-emit-project", "--all-groups"],
        cwd=LETTER_AUTO,
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    ).stdout
    problems = []
    for line in exported.splitlines():
        if "==" not in line or line.startswith((" ", "#", "-")):
            continue
        spec, _, marker = line.partition(";")
        if marker.strip() and not Marker(marker.strip()).evaluate():
            continue  # 环境标记不适用于本机（如 Windows 专用包）
        name, version = spec.strip().split("==")
        try:
            installed = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            problems.append(f"{name}: 未安装（锁定 {version}）")
            continue
        if installed != version:
            problems.append(f"{name}: 已装 {installed}，锁定 {version}")
    return problems


def config_snapshot() -> dict:
    """D8、D69g：代码版本（含未提交改动的 diff 哈希）、依赖锁、模型与 OCR 配置。"""
    rev = resolve_git_revision(repo=LETTER_AUTO)
    diff = _git("diff", "HEAD", "--", "src")
    lock = LETTER_AUTO / "uv.lock"
    return {
        "letter_auto_sha": rev.sha,
        "letter_auto_dirty": rev.dirty,
        "letter_auto_src_diff_sha256": _sha256_text(diff) if diff else None,
        "uv_lock_sha256": hashlib.sha256(lock.read_bytes()).hexdigest() if lock.is_file() else None,
        "ruleset_version": RULESET_VERSION,
        "vision_model": vision_client.MODEL,
        # 用产品同一个读取函数，记录 .env 与进程环境合并后实际生效的值。
        "env": {k: dotenv_value(k) or None for k in SNAPSHOT_ENV_KEYS},
        "python": platform.python_version(),
    }


def load_manifest(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _template_params(row: dict) -> TemplateParams:
    config = load_template(row["template_id"])
    return TemplateParams(
        template_id=row["template_id"],
        form_id=config.form_id,
        form_version=config.form_version,
        accepted_at=date.fromisoformat(row["accepted_at"]),
    )


async def _run_track(
    row: dict, track: str, rule_ids: list[str] | None, pdf_bytes: bytes
) -> dict:
    observations: list[RuleObservation] = []
    probe_calls = []
    start = time.monotonic()
    report = None
    error = None
    try:
        report = await asyncio.wait_for(
            run_inspection(
                document_ref=f"doc_{uuid.uuid4().hex}",
                original_filename=row["pdf_filename"],
                template_id=row["template_id"],
                rule_ids=rule_ids,
                template_params=_template_params(row),
                pdf_bytes=pdf_bytes,
                on_rule_complete=observations.append,
                on_probe_complete=probe_calls.append,
            ),
            timeout=CASE_TIMEOUT_S,
        )
    except TimeoutError:
        error = {"type": "TIMEOUT", "message": f"超过 {CASE_TIMEOUT_S}s", "traceback": None}
    except Exception as exc:  # noqa: BLE001 — 崩溃作为文档级事件记录，不中断整批（D43）
        error = {
            "type": type(exc).__name__,
            "message": str(exc),
            "traceback": traceback.format_exc(),
        }
    expected = [r.id for r in assemble_plan(row["template_id"], rule_ids)]
    return build_track(
        track=track,
        expected_rule_ids=expected,
        observations=observations,
        probe_calls=probe_calls,
        report=report,
        error=error,
        elapsed_s=time.monotonic() - start,
    )


def _gate_failed(track: dict) -> bool:
    for obs in track["observations"]:
        result = obs["result"]
        if obs["rule_id"] == GATE_RULE and result and result["status"] == RuleStatus.FAIL.value:
            return True
    return False


async def run_case(row: dict, rules: list[str] | None) -> dict:
    pdf_bytes = (ROOT.parent / row["pdf_path"]).read_bytes()
    if hashlib.sha256(pdf_bytes).hexdigest() != row["file_sha256"]:
        raise RuntimeError(f"{row['label']}: PDF 已变化，与 manifest 的 file_sha256 不一致")

    selected = None
    if rules is not None:
        allowed = set(template_rule_ids(row["template_id"]))
        selected = [r for r in rules if r in allowed]
        if not selected:
            return {"case": row, "tracks": [], "skipped": "模板不包含所选规则"}

    tracks = [await _run_track(row, "production", selected, pdf_bytes)]
    if _gate_failed(tracks[0]):
        # D53、D65：系统判 gate FAIL 的文档一律补跑关闭 gate 的诊断轨，含误拦。
        base = selected if selected is not None else list(template_rule_ids(row["template_id"]))
        diagnostic = [r for r in base if r != GATE_RULE]
        tracks.append(await _run_track(row, "gate_off", diagnostic, pdf_bytes))
    return {"case": row, "tracks": tracks}


async def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, default=ROOT / "manifest.jsonl")
    parser.add_argument("--cases", nargs="*", help="按 label 选择用例，默认全部")
    parser.add_argument("--rules", nargs="*", help="规则子集，按模板过滤")
    parser.add_argument("--confirmed-only", action="store_true", help="仅运行已确认用例")
    parser.add_argument("--set", choices=("regression", "holdout"), dest="dataset_set", help="按数据集过滤")
    parser.add_argument("--run-id")
    args = parser.parse_args(argv)

    drift = lock_mismatches()
    if drift:
        print("拒绝运行：评测环境与 letter-auto/uv.lock 不一致，请重跑 ./setup_env.sh", file=sys.stderr)
        for line in drift:
            print(f"  {line}", file=sys.stderr)
        return 2

    rows = load_manifest(args.manifest)
    if args.cases:
        rows = [r for r in rows if r["label"] in set(args.cases)]
    if args.confirmed_only:
        rows = [r for r in rows if all(r["confirmed"].values())]
    if args.dataset_set:
        rows = [r for r in rows if r.get("set") == args.dataset_set]
    if not rows:
        print("拒绝运行：没有匹配的评测用例", file=sys.stderr)
        return 2
    unconfirmed = [r["label"] for r in rows if not all(r["confirmed"].values())]
    if unconfirmed:
        print(f"拒绝运行：以下用例的模板/日期/内容族未确认 {unconfirmed}", file=sys.stderr)
        return 2

    snapshot = config_snapshot()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    sha = snapshot["letter_auto_sha"][:7] + ("-dirty" if snapshot["letter_auto_dirty"] else "")
    run_id = args.run_id or f"{stamp}-{sha}"
    out = ROOT / "records" / run_id
    out.mkdir(parents=True, exist_ok=False)
    (out / "_run.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "started_at": datetime.now().isoformat(timespec="seconds"),
                "config": snapshot,
                "rules": args.rules,
                "cases": [r["label"] for r in rows],
                "manifest_sha256": hashlib.sha256(args.manifest.read_bytes()).hexdigest(),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"run {run_id}  cases={len(rows)}  config={json.dumps(snapshot['env'], ensure_ascii=False)}", flush=True)

    for row in rows:
        start = time.monotonic()
        try:
            record = await run_case(row, args.rules)
        except Exception as exc:  # noqa: BLE001 — 运行器自身的错误也要落盘，不中断整批
            record = {"case": row, "tracks": [], "runner_error": traceback.format_exc()}
            print(f"  {row['label']}: runner error {exc}", flush=True)
        (out / f"{row['case_id']}.json").write_text(
            json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        summary = [
            f"{t['track']}: {len(t['observations'])}/{len(t['expected_rule_ids'])} obs"
            + (f" ERROR={t['error']['type']}" if t["error"] else "")
            for t in record["tracks"]
        ]
        print(f"  {row['label']:7} {time.monotonic() - start:6.1f}s  {' | '.join(summary)}", flush=True)
    print(f"done -> {out}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
