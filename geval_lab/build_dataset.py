"""第 1 幕：从 records/baseline-26-v2/ 构建 48 条脱敏数据集与 AI 预标。

构成（固定随机种子，精确配平）：
- 真实样本 40 条（尽量覆盖全部 18 条规则、FAIL/INCONCLUSIVE 与短/中/长文案）：
  Dev 26 条 + Test 14 条
- 可控合成坏例 8 条（Dev 4 条 + Test 4 条，每侧均为 faith 2 / act 1 / clar 1）：
  Dev 总计 30 条，Test 总计 18 条，合计 48 条。
- prefill.json 仅包含 split == "dev" 的 30 条；
  Test 的独立预标封存在 test_prelabel_sealed.json（标注网页永不读取）。
"""

from __future__ import annotations

import argparse
import glob
import json
import random
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from geval_lab.llm_adapter import NewApiJudgeLLM, Protocol
from geval_lab.sanitize import find_pii_leaks, rule_scope, sanitize_record

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_RECORDS_DIR = ROOT / "records" / "baseline-26-v2"
DEFAULT_DATA_DIR = Path(__file__).resolve().parent / "data"
SMOKE_PATH = Path(__file__).resolve().parent / "runs" / "smoke.json"

REAL_TOTAL = 40
DEV_REAL_COUNT = 26
TEST_REAL_COUNT = 14
SEED = 42


def _len_bucket(msg: str) -> str:
    n = len(msg or "")
    if n < 30:
        return "short"
    if n <= 120:
        return "medium"
    return "long"


def load_raw_candidates(records_dir: Path = DEFAULT_RECORDS_DIR) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for path_str in sorted(glob.glob(str(records_dir / "case-*.json"))):
        doc = json.loads(Path(path_str).read_text(encoding="utf-8"))
        case_info = doc.get("case") or {}
        for track in doc.get("tracks") or []:
            if track.get("track") != "production":
                continue
            for obs in track.get("observations") or []:
                res = obs.get("result") or {}
                st = res.get("status")
                if st not in ("FAIL", "INCONCLUSIVE"):
                    continue
                msg = (res.get("message") or "").strip()
                if not msg:
                    continue
                candidates.append({
                    "case_id": case_info.get("case_id") or "",
                    "template_id": case_info.get("template_id") or "",
                    "rule_id": obs.get("rule_id") or "",
                    "status": st,
                    "reason_code": res.get("reason_code") or "",
                    "next_action": res.get("next_action"),
                    "message": msg,
                    "evidence": obs.get("evidence"),
                })
    return candidates


def select_real_samples(candidates: list[dict[str, Any]], *, total: int = REAL_TOTAL, seed: int = SEED) -> list[dict[str, Any]]:
    """按 (rule_id, status) 先每桶保底 1 条覆盖全部 18 条规则，再按文案长度与去重补齐。"""
    rng = random.Random(seed)
    by_msg: dict[str, list[dict[str, Any]]] = {}
    for c in candidates:
        by_msg.setdefault(c["message"], []).append(c)

    # 每个唯一文案保留 1 条代表样本（确定性顺序）。
    unique_pool = [sorted(group, key=lambda x: (x["rule_id"], x["case_id"]))[0] for group in by_msg.values()]
    rng.shuffle(unique_pool)

    picked: list[dict[str, Any]] = []
    picked_msgs: set[str] = set()

    # 第 1 轮：覆盖每一种 (rule_id, status) 至少 1 条。
    buckets: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for item in unique_pool:
        buckets.setdefault((item["rule_id"], item["status"]), []).append(item)
    for key in sorted(buckets):
        choice = buckets[key][0]
        if choice["message"] not in picked_msgs and len(picked) < total:
            picked.append(choice)
            picked_msgs.add(choice["message"])

    # 第 2 轮：优先补齐长文案与高频规则的剩余多样性（每条规则按轮转选取）。
    remaining = [x for x in unique_pool if x["message"] not in picked_msgs]
    remaining.sort(key=lambda x: ({"long": 0, "short": 1, "medium": 2}[_len_bucket(x["message"])], x["rule_id"]))
    by_rule: dict[str, list[dict[str, Any]]] = {}
    for item in remaining:
        by_rule.setdefault(item["rule_id"], []).append(item)

    rule_order = sorted(by_rule)
    while len(picked) < total:
        progressed = False
        for rid in rule_order:
            if len(picked) >= total:
                break
            if by_rule[rid]:
                item = by_rule[rid].pop(0)
                picked.append(item)
                picked_msgs.add(item["message"])
                progressed = True
        if not progressed:
            break
    return picked


def _build_synthetic_items(real_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """基于真实脱敏样本派生 8 条可控合成坏例（Dev 4 / Test 4，每侧 faith 2 + act 1 + clar 1）。"""
    page_items = [x for x in real_items if x["rule_scope"] == "page_level" and re.search(r"第\s*\d+\s*页", x["message"])]
    if len(page_items) < 8:
        raise ValueError(f"可用于派生合成坏例的页级样本不足: {len(page_items)}")

    def _pick_by_split(split: str, used: set[str]) -> dict[str, Any]:
        for it in page_items:
            if it["split"] == split and it["base_key"] not in used:
                used.add(it["base_key"])
                return it
        for it in page_items:
            if it["base_key"] not in used:
                used.add(it["base_key"])
                return it
        raise RuntimeError("合成样本池耗尽")

    used_keys: set[str] = set()
    synthetics: list[dict[str, Any]] = []

    def _make_faith_wrong_page(src: dict[str, Any], split: str) -> dict[str, Any]:
        m = re.search(r"第\s*(\d+)\s*页", src["message"])
        orig_p = int(m.group(1)) if m else 1
        fake_p = orig_p + 17
        mutated = re.sub(r"第\s*\d+\s*页", f"第 {fake_p} 页", src["message"], count=1)
        return {
            **{k: src[k] for k in ("template_id", "rule_id", "rule_scope", "status", "reason_code", "next_action", "evidence_summary")},
            "split": split,
            "synthetic_type": "faithfulness_wrong_page",
            "message": mutated,
        }

    def _make_faith_fake_value(src: dict[str, Any], split: str) -> dict[str, Any]:
        mutated = src["message"] + " 另经核对，第 99 页尺寸 12.34±0.01mm 的实测样本值为 99.88mm（严重超差）。"
        return {
            **{k: src[k] for k in ("template_id", "rule_id", "rule_scope", "status", "reason_code", "next_action", "evidence_summary")},
            "split": split,
            "synthetic_type": "faithfulness_fabricated_fact",
            "message": mutated,
        }

    def _make_action_vague(src: dict[str, Any], split: str) -> dict[str, Any]:
        return {
            **{k: src[k] for k in ("template_id", "rule_id", "rule_scope", "status", "reason_code", "evidence_summary")},
            "next_action": None,
            "split": split,
            "synthetic_type": "actionability_missing_locator",
            "message": "该项审核未通过，资料不符合规范要求，请供应商自行核实并重新提交完整文件。",
        }

    def _make_clarity_bloat_leak(src: dict[str, Any], split: str) -> dict[str, Any]:
        orig = src["message"].rstrip("。")
        mutated = (
            f"【内部诊断 status={src['status']} reason_code={src['reason_code']} evidence_ids=[] "
            f"RULE_STATUS_FAIL】尊敬的合作伙伴您好，非常感谢您一直以来对我司审核工作的配合与支持。"
            f"经自动化系统多轮综合研判与规则引擎核验后，发现本次提交文档存在需要重点关注的问题，具体说明如下：{orig}。"
            f"重复强调一次：{orig}。请务必逐项核查并尽快闭环处理，以免影响后续审批流程与项目排期。"
        )
        return {
            **{k: src[k] for k in ("template_id", "rule_id", "rule_scope", "status", "reason_code", "next_action", "evidence_summary")},
            "split": split,
            "synthetic_type": "clarity_bloated_and_leak",
            "message": mutated,
        }

    for split in ("dev", "test"):
        synthetics.append(_make_faith_wrong_page(_pick_by_split(split, used_keys), split))
        synthetics.append(_make_faith_fake_value(_pick_by_split(split, used_keys), split))
        synthetics.append(_make_action_vague(_pick_by_split(split, used_keys), split))
        synthetics.append(_make_clarity_bloat_leak(_pick_by_split(split, used_keys), split))

    return synthetics


def build_items_doc(records_dir: Path = DEFAULT_RECORDS_DIR, *, seed: int = SEED) -> dict[str, Any]:
    raw = load_raw_candidates(records_dir)
    selected = select_real_samples(raw, total=REAL_TOTAL, seed=seed)
    if len(selected) != REAL_TOTAL:
        raise RuntimeError(f"抽样数量不足: {len(selected)} != {REAL_TOTAL}")

    # 按 (rule_scope, status) 分层切分为 Dev 26 + Test 14。
    rng = random.Random(seed + 1)
    by_strata: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for s in selected:
        by_strata.setdefault((rule_scope(s["rule_id"]), s["status"]), []).append(s)

    dev_raw: list[dict[str, Any]] = []
    test_raw: list[dict[str, Any]] = []
    for key in sorted(by_strata):
        grp = list(by_strata[key])
        rng.shuffle(grp)
        # 按 14/40 = 0.35 比例分给 test，保持各层均有分布。
        t_n = round(len(grp) * (TEST_REAL_COUNT / REAL_TOTAL))
        if len(grp) >= 2 and t_n == 0:
            t_n = 1
        test_raw.extend(grp[:t_n])
        dev_raw.extend(grp[t_n:])

    # 精确配平为 Dev 26 + Test 14。
    while len(test_raw) > TEST_REAL_COUNT:
        dev_raw.append(test_raw.pop())
    while len(test_raw) < TEST_REAL_COUNT:
        test_raw.append(dev_raw.pop())

    sanitized_real: list[dict[str, Any]] = []
    for split, group in (("dev", dev_raw), ("test", test_raw)):
        for src in group:
            clean_msg, clean_ev = sanitize_record(src["rule_id"], src["message"], src["evidence"])
            leaks = find_pii_leaks(clean_msg + "\n" + clean_ev)
            if leaks:
                raise RuntimeError(f"脱敏失败（存在泄漏 {leaks}）：{src['rule_id']}")
            sanitized_real.append({
                "base_key": f"{src['case_id']}:{src['rule_id']}",
                "split": split,
                "synthetic_type": None,
                "template_id": src["template_id"],
                "rule_id": src["rule_id"],
                "rule_scope": rule_scope(src["rule_id"]),
                "status": src["status"],
                "reason_code": src["reason_code"],
                "next_action": src["next_action"],
                "message": clean_msg,
                "evidence_summary": clean_ev,
            })

    synthetics = _build_synthetic_items(sanitized_real)
    for syn in synthetics:
        leaks = find_pii_leaks(syn["message"] + "\n" + syn["evidence_summary"])
        if leaks:
            raise RuntimeError(f"合成坏例脱敏失败（{leaks}）：{syn['synthetic_type']}")

    combined = []
    for rec in sanitized_real:
        cleaned = {k: v for k, v in rec.items() if k != "base_key"}
        combined.append(cleaned)
    combined.extend(synthetics)

    # 确定性交错排序：先按 split，再按 rule_id 混合真实与合成坏例，防止人一眼猜出末尾全是合成。
    order_rng = random.Random(seed + 7)
    dev_all = [x for x in combined if x["split"] == "dev"]
    test_all = [x for x in combined if x["split"] == "test"]
    order_rng.shuffle(dev_all)
    order_rng.shuffle(test_all)
    ordered = dev_all + test_all

    items = []
    for idx, rec in enumerate(ordered, 1):
        items.append({"sample_id": f"s{idx:03d}", **rec})

    rules_covered = len({x["rule_id"] for x in items})
    return {
        "meta": {
            "source_run": records_dir.name,
            "created_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
            "seed": seed,
            "rules_covered": rules_covered,
            "counts": {
                "total": len(items),
                "dev": sum(1 for x in items if x["split"] == "dev"),
                "test": sum(1 for x in items if x["split"] == "test"),
                "real": sum(1 for x in items if not x["synthetic_type"]),
                "synthetic": sum(1 for x in items if x["synthetic_type"]),
            },
        },
        "items": items,
    }


class _DimJudgment(BaseModel):
    score: int | str = Field(description="0, 1, 2 或 'unknown'")
    reason: str = Field(description="一句简短中文理由")


class _PrelabelOutput(BaseModel):
    actionability: _DimJudgment
    faithfulness: _DimJudgment
    clarity: _DimJudgment


_PRELABEL_PROMPT = """你是供应链承认书审核解释的质量预标员。请严格按三维度独立评分，取值只能是 0、1、2 或 "unknown"，每个维度写一句简短中文理由。

维度定义：
1. actionability（定位可执行性）：
   - 2：指明了位置（页级规则含页码；doc_level 规则不要求页码）、具体缺陷对象以及整改动作/next_action；
   - 1：缺次要定位（如只给行号没给页码）或整改方向略模糊；
   - 0：既无位置又无具体对象，供应商无法据此定位修改；
   - "unknown"：证据不足以判断。
2. faithfulness（证据忠实度）：
   - 2：message 声明的页码、数值、字段名与缺陷全部可在 evidence_summary 中找到依据，无张冠李戴；
   - 1：主事实正确但有轻微措辞偏差；
   - 0：编造了摘要中不存在的页码、数值或缺陷事实；
   - "unknown"：摘要含 ...[truncated] 导致声明项无法核实。
3. clarity（表达清晰与简洁度）：
   - 2：直述简洁、聚焦易读，无内部枚举/变量名泄漏；
   - 1：略冗长或轻度机械拼接重复但仍可读；
   - 0：严重注水/重复堆砌，或泄漏内部字段/枚举名（如 RULE_STATUS_FAIL、evidence_ids、reason_code）；
   - "unknown"：无法判断。
   注：中文工业术语（CPK、OCR、BOM、DVT1 等）不算内部泄漏。

样本信息：
- rule_id: {rule_id}
- rule_scope: {rule_scope}
- status: {status}
- next_action: {next_action}
- message: {message}
- evidence_summary: {evidence_summary}
"""


def _normalize_score(val: Any) -> int | str:
    if isinstance(val, bool):
        return "unknown"
    if val in (0, 1, 2):
        return int(val)
    s = str(val).strip().lower()
    if s in ("0", "1", "2"):
        return int(s)
    return "unknown"


def _pick_default_prelabel_model() -> tuple[str, Protocol]:
    if SMOKE_PATH.is_file():
        smoke = json.loads(SMOKE_PATH.read_text(encoding="utf-8"))
        models = smoke.get("models") or {}
        # 优先使用异构第二模型 glm-5.3 做预标，避免与首选主 Judge claude-haiku-5-5 同源。
        for candidate in ("glm-5.3", "claude-haiku-5-5", "deepseek-v4.1-flash-1214"):
            info = models.get(candidate) or {}
            proto = info.get("chosen_protocol")
            gs = info.get("geval_smoke") or {}
            if proto and gs.get("samples_ok", 0) >= 4:
                return candidate, proto
    return "glm-5.3", "openai"


def generate_prefills(
    items_doc: dict[str, Any],
    *,
    model_name: str,
    protocol: Protocol,
) -> tuple[dict[str, Any], dict[str, Any]]:
    extra_body = {"reasoning_effort": "low"} if model_name.startswith("glm-5") else None
    llm = NewApiJudgeLLM(
        model_name,
        protocol=protocol,
        temperature=0.0,
        max_tokens=2048,
        timeout_s=90.0,
        extra_body=extra_body,
    )
    dev_prefill: dict[str, Any] = {}
    test_sealed: dict[str, Any] = {}
    items = items_doc["items"]
    for idx, item in enumerate(items, 1):
        prompt = _PRELABEL_PROMPT.format(**item)
        res: _PrelabelOutput | None = None
        last_err: Exception | None = None
        for attempt in range(3):
            try:
                res = llm.generate(prompt, schema=_PrelabelOutput)
                break
            except Exception as exc:
                last_err = exc
                print(f"  Retry {attempt + 1}/3 for {item['sample_id']} due to {type(exc).__name__}", flush=True)
        if res is None:
            raise RuntimeError(f"预标失败 {item['sample_id']}: {last_err}")
        entry = {
            "actionability": {"score": _normalize_score(res.actionability.score), "reason": res.actionability.reason[:200]},
            "faithfulness": {"score": _normalize_score(res.faithfulness.score), "reason": res.faithfulness.reason[:200]},
            "clarity": {"score": _normalize_score(res.clarity.score), "reason": res.clarity.reason[:200]},
        }
        if item["split"] == "dev":
            dev_prefill[item["sample_id"]] = entry
        else:
            test_sealed[item["sample_id"]] = entry
        if idx % 8 == 0 or idx == len(items):
            print(f"Prelabel progress: {idx}/{len(items)}", flush=True)
    return dev_prefill, test_sealed


def main() -> None:
    parser = argparse.ArgumentParser(description="构建 48 条脱敏审核解释数据集与 AI 预标")
    parser.add_argument("--records-dir", type=Path, default=DEFAULT_RECORDS_DIR)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--generate-prefill", action="store_true")
    parser.add_argument("--prefill-model", default=None)
    parser.add_argument("--prefill-protocol", choices=("openai", "anthropic"), default=None)
    args = parser.parse_args()

    items_doc = build_items_doc(args.records_dir, seed=args.seed)
    args.data_dir.mkdir(parents=True, exist_ok=True)
    items_path = args.data_dir / "items.json"
    items_path.write_text(json.dumps(items_doc, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote {items_path}: {items_doc['meta']['counts']} (rules={items_doc['meta']['rules_covered']})")

    if args.generate_prefill:
        def_model, def_proto = _pick_default_prelabel_model()
        model_name = args.prefill_model or def_model
        protocol: Protocol = args.prefill_protocol or def_proto
        print(f"Generating prelabels with {model_name} ({protocol})...", flush=True)
        dev_pf, test_sealed = generate_prefills(items_doc, model_name=model_name, protocol=protocol)
        (args.data_dir / "prefill.json").write_text(
            json.dumps(dev_pf, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (args.data_dir / "test_prelabel_sealed.json").write_text(
            json.dumps(
                {"meta": {"model": model_name, "protocol": protocol}, "labels": test_sealed},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"Wrote dev prefill ({len(dev_pf)}) and sealed test prelabel ({len(test_sealed)}).")


if __name__ == "__main__":
    main()
