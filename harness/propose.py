"""生成标注页的输入（D11、D17、D36、D41）：

  annotation/items.json    所有待标注条目和用例信息（不含任何系统结论）
  annotation/prefill.json  只包含「预填」条目的系统结论；盲标条目的系统结论不会出现在这里
  annotation/img/<label>/<NNN>.jpg  每份 PDF 的全部页面（原始渲染，不做朝向归一化）

盲标规则（D17）：用户已确认的 DRAWING_CRITICAL_MARKS、REQUIRED_SEALS，加上挖掘记录里
该料号、该规则有历史故障的组合。

用法：.venv/bin/python -m harness.propose --run s3-slice-01 [--force-images]
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import datetime
from pathlib import Path

import letter_auto.v2.rules  # noqa: F401 — 触发 @rule 注册
import pymupdf
from letter_auto.v2.rule import all_rules

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "annotation"
PDF_BASE = ROOT.parent

SLICE_RULES = [
    "COVER_TEMPLATE_IDENTITY",
    "FILE_PART_NUMBER",
    "DOCUMENT_PART_NUMBER_CONSISTENCY",
    "ROHS_VALIDITY",
    "DRAWING_CRITICAL_MARKS",
    "REQUIRED_SEALS",
]
BLIND_ALWAYS = {"DRAWING_CRITICAL_MARKS", "REQUIRED_SEALS"}
PART_NO = re.compile(r"[A-Z]\d{3}-[A-Z0-9]+-\d{3}")
DPI = 110
JPG_QUALITY = 70
DEFAULT_PAGES = [1, 2]  # 封面、目录（两份切片文档都是第 2 页目录）
MAX_CHIPS = 8


def _ints(values) -> list[int]:
    return sorted({v for v in values if isinstance(v, int)})


def evidence_pages(rule_id: str, data: dict | None) -> list[int]:
    if not data:
        return []
    if rule_id == "COVER_TEMPLATE_IDENTITY":
        return _ints([data.get("cover_page")])
    if rule_id == "ROHS_VALIDITY":
        return _ints([data.get("page")] + [r.get("page") for r in data.get("rows", [])])
    if rule_id == "REQUIRED_SEALS":
        return _ints([p.get("page_no") for p in data.get("pages", [])])
    if rule_id == "DOCUMENT_PART_NUMBER_CONSISTENCY":
        return _ints([o.get("page_no") for o in data.get("occurrences", [])])
    if rule_id == "DRAWING_CRITICAL_MARKS":
        return _ints(
            list(data.get("cpk_report_pages", []))
            + [m.get("page_no") for m in data.get("matched_dimensions", [])]
        )
    return []


def history_counts(mining: Path) -> dict[tuple[str, str], int]:
    counts: dict[tuple[str, str], int] = {}
    for line in mining.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        hay = f"{row.get('pdf_filename') or ''} {row.get('document') or ''}"
        for part in set(PART_NO.findall(hay)):
            key = (part, row["rule_id"])
            counts[key] = counts.get(key, 0) + 1
    return counts


def pick_observation(record: dict, rule_id: str) -> tuple[dict | None, str | None]:
    """优先生产轨；生产轨上被 gate 拦下时改用关闭 gate 的诊断轨（D53）。"""
    for track in sorted(record["tracks"], key=lambda t: t["track"] != "production"):
        for obs in track["observations"]:
            if obs["rule_id"] == rule_id and obs["exit"] != "SKIPPED":
                return obs, track["track"]
    return None, None


def adopt_values(obs: dict) -> dict:
    """「采用系统结论」会填进表单的值；NOT_CHECKED 等没有结论的出口只填适用性。"""
    if obs["exit"] == "NOT_APPLICABLE":
        return {"applicable": False, "verdict": None}
    status = obs["result"]["status"] if obs["result"] else None
    verdict = status if status in ("PASS", "FAIL", "INCONCLUSIVE") else None
    return {"applicable": True, "verdict": verdict}


def render_pages(pdf: Path, label: str, force: bool) -> tuple[int, int]:
    out = OUT / "img" / label
    out.mkdir(parents=True, exist_ok=True)
    total = 0
    with pymupdf.open(pdf) as doc:
        for index, page in enumerate(doc, start=1):
            target = out / f"{index:03d}.jpg"
            if force or not target.exists():
                target.write_bytes(
                    page.get_pixmap(dpi=DPI).tobytes("jpg", jpg_quality=JPG_QUALITY)
                )
            total += target.stat().st_size
        return len(doc), total


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", required=True)
    parser.add_argument("--force-images", action="store_true")
    args = parser.parse_args()

    run_dir = ROOT / "records" / args.run
    run_meta = json.loads((run_dir / "_run.json").read_text(encoding="utf-8"))
    records = {}
    for path in run_dir.glob("case-*.json"):
        rec = json.loads(path.read_text(encoding="utf-8"))
        records[rec["case"]["label"]] = rec
    history = history_counts(ROOT / "mining" / "merged.jsonl")
    registry = all_rules()

    cases, items, prefill = [], [], {}
    for label in run_meta["cases"]:
        rec = records[label]
        case = rec["case"]
        pdf = PDF_BASE / case["pdf_path"]
        pages, size = render_pages(pdf, label, args.force_images)
        assert pages == case["pages"], (label, pages, case["pages"])
        part_no = (PART_NO.findall(case["pdf_filename"]) or [""])[0]
        cases.append(
            {
                "label": label,
                "case_id": case["case_id"],
                "pdf_filename": case["pdf_filename"],
                "pdf_path": case["pdf_path"],
                "pages": pages,
                "template_id": case["template_id"],
                "accepted_at": case["accepted_at"],
                "cover_category": case["cover_category"],
                "printed_form": case["hints"].get("printed_form"),
                "history_templates": case["hints"].get("history_templates"),
                "note": case["hints"].get("note"),
                "revision_role": case["revision_role"],
            }
        )
        print(f"{label:7} {pages:>2} pages  {size / 1e6:5.1f} MB images")

        for rule_id in SLICE_RULES:
            obs, track = pick_observation(rec, rule_id)
            if obs is None:
                continue  # 该规则在两条轨上都没有出口，没有可标的系统行为
            hist = history.get((part_no, rule_id), 0)
            blind_reason = (
                "盲标规则" if rule_id in BLIND_ALWAYS else "历史故障" if hist else None
            )
            ev = obs["evidence"]["data"] if obs["evidence"] else None
            suggested = evidence_pages(rule_id, ev)
            item_id = f"{case['case_id']}__{rule_id}"
            items.append(
                {
                    "item_id": item_id,
                    "case_label": label,
                    "rule_id": rule_id,
                    "rule_desc": registry[rule_id].describe,
                    "is_gate": bool(registry[rule_id].gate),
                    "track": track,
                    "mode": "blind" if blind_reason else "prefill",
                    "blind_reason": blind_reason,
                    "history_count": hist,
                    "evidence_pages": suggested,
                    "default_pages": DEFAULT_PAGES,
                }
            )
            if not blind_reason:
                result = obs["result"]
                prefill[item_id] = {
                    "exit": obs["exit"],
                    "status": result["status"] if result else None,
                    "reason_code": result["reason_code"] if result else obs["reason"],
                    "message": (result["message"] if result else obs["message"]) or "",
                    "adopt": adopt_values(obs),
                    "track": track,
                }

    OUT.mkdir(exist_ok=True)
    meta = {
        "run_id": run_meta["run_id"],
        "ruleset_version": run_meta["config"]["ruleset_version"],
        "letter_auto_sha": run_meta["config"]["letter_auto_sha"],
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "batch_limit": 40,
    }
    (OUT / "items.json").write_text(
        json.dumps({"meta": meta, "cases": cases, "items": items}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    (OUT / "prefill.json").write_text(
        json.dumps(prefill, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    blind = sum(1 for i in items if i["mode"] == "blind")
    print(f"items={len(items)} blind={blind} prefill={len(items) - blind}")


if __name__ == "__main__":
    main()
