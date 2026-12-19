"""生成标注页的输入（D11、D17、D36、D41）：

  annotation/items.json    所有待标注条目和用例信息（不含任何系统结论）
  annotation/prefill.json  只包含「预填」条目的系统结论；盲标条目的系统结论不会出现在这里
  annotation/img/<label>/<NNN>.jpg  每份 PDF 的全部页面（原始渲染，不做朝向归一化）

盲标规则（D17）：用户已确认的 DRAWING_CRITICAL_MARKS、REQUIRED_SEALS，加上挖掘记录里
该料号、该规则有历史故障的组合。

用法：
  .venv/bin/python -m harness.propose --run s3-slice-01 [--force-images]
  .venv/bin/python -m harness.propose --run expand-t1-7 --profile scheme-a --skip-goldens --out-dir annotation/t1-b1 --batch 1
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
SCHEME_A_BASE_RULES = [
    *SLICE_RULES,
    "DOCUMENT_QUALITY",
    "FULL_DIMENSION_REPORT",
    "DRAWING_COLOR_DESCRIPTION",
]
DISABLED_RULES = {"PAGE_SEQUENCE", "ALL_CAVITIES_COVERED"}
BLIND_ALWAYS = {
    "DRAWING_CRITICAL_MARKS",
    "REQUIRED_SEALS",
    "DOCUMENT_QUALITY",
    "FULL_DIMENSION_REPORT",
}
PART_NO = re.compile(r"[A-Z]\d{3}-[A-Z0-9]+-\d{3}")
DPI = 110
JPG_QUALITY = 70
DEFAULT_PAGES = [1, 2]  # 封面、目录（两份切片文档都是第 2 页目录）
MAX_CHIPS = 8


def _ints(values) -> list[int]:
    return sorted({v for v in values if isinstance(v, int) and v > 0})


def evidence_pages(rule_id: str, data: dict | None) -> list[int]:
    if not data:
        return []
    if rule_id in ("COVER_TEMPLATE_IDENTITY", "COVER_SIGNATURES"):
        return _ints([data.get("cover_page")])
    if rule_id in ("ROHS_VALIDITY", "MATERIAL_DECLARATION_REQUIRED_FIELDS"):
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
    if rule_id == "DOCUMENT_QUALITY":
        return _ints(
            list(data.get("target_pages", []))
            + [p.get("page_no") for p in data.get("pages", [])]
            + list(data.get("unresolved_pages", []))
        )
    if rule_id == "FULL_DIMENSION_REPORT":
        return _ints(
            [data.get("report_page")]
            + list(data.get("drawing_pages", []))
            + [r.get("page_no") for r in data.get("report_rows", [])]
            + [d.get("drawing_page") for d in data.get("dimensions", [])]
        )
    if rule_id == "DRAWING_COLOR_DESCRIPTION":
        return _ints([data.get("page_no")])
    if rule_id == "MATERIAL_DECLARATION_BOM":
        return _ints(
            list(data.get("pages", []))
            + [item.get("page") for item in data.get("items", [])]
            + [n.get("page") for n in data.get("names", [])]
        )
    if rule_id == "CTQ_SETTING_ACTUAL_MATCH":
        return _ints([data.get("section_page")] + [r.get("page_number") for r in data.get("rows", [])])
    if rule_id == "FAI_THROUGHPUT":
        return _ints([data.get("section_page")] + list(data.get("unresolved_pages", [])))
    if rule_id == "RELIABILITY_REPORT":
        return _ints(
            list(data.get("report_pages", []))
            + [r.get("page_no") for r in data.get("result_rows", [])]
        )
    if rule_id == "REVISION_HISTORY_VERSION_SEQUENCE":
        return _ints([data.get("section_page")])
    if rule_id == "SKD_BATTERY_PACKAGE":
        return _ints([data.get("cover_page")] + list(data.get("packaging_pages", [])))
    if rule_id in (
        "PROCESS_SECTION_PRESENT",
        "CTQ_SECTION_PRESENT",
        "MATERIAL_CERTIFICATE_PRESENT",
        "REVISION_HISTORY_PRESENT",
        "TEMPLATE_SHEET_PAGE_PARITY",
    ):
        return _ints(
            [data.get("found_page"), data.get("toc_page")]
            + list(data.get("unresolved_pages", []))
        )
    return []


def history_counts(mining: Path) -> dict[tuple[str, str], int]:
    counts: dict[tuple[str, str], int] = {}
    if not mining.is_file():
        return counts
    for line in mining.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        rule_id = row.get("rule_id")
        if not rule_id:
            continue
        hay = f"{row.get('pdf_filename') or ''} {row.get('document') or ''}"
        for part in set(PART_NO.findall(hay.upper())):
            key = (part, rule_id)
            counts[key] = counts.get(key, 0) + 1
    return counts


def select_rules_for_case(
    profile: str,
    explicit_rules: list[str] | None,
    part_no: str,
    history: dict[tuple[str, str], int],
    registry: dict,
) -> list[str]:
    if explicit_rules:
        ordered = explicit_rules
    elif profile == "scheme-a":
        hit_rules = sorted(
            rule_id
            for (pn, rule_id), count in history.items()
            if pn == part_no and count > 0 and rule_id in registry and rule_id not in DISABLED_RULES
        )
        ordered = [*SCHEME_A_BASE_RULES, *(r for r in hit_rules if r not in SCHEME_A_BASE_RULES)]
    else:
        ordered = SLICE_RULES
    return [r for r in ordered if r in registry and r not in DISABLED_RULES]


def existing_golden_keys(goldens_dir: Path) -> set[tuple[str, str]]:
    if not goldens_dir.is_dir():
        return set()
    keys: set[tuple[str, str]] = set()
    for path in goldens_dir.glob("case-*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        cid = data["case_id"]
        for rule_id in (data.get("rules") or {}):
            keys.add((cid, rule_id))
    return keys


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


def render_pages(pdf: Path, label: str, force: bool, img_root: Path | None = None) -> tuple[int, int]:
    out = (img_root or (OUT / "img")) / label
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
    parser.add_argument("--profile", choices=("slice", "scheme-a"), default="slice")
    parser.add_argument("--rules", nargs="*", help="显式规则子集（覆盖 --profile）")
    parser.add_argument("--skip-goldens", action="store_true", help="跳过 goldens/ 已有规则")
    parser.add_argument("--batch", type=int, help="1-based 批号（配合 --batch-size）")
    parser.add_argument("--batch-size", type=int, default=40)
    parser.add_argument("--out-dir", type=Path, default=OUT)
    parser.add_argument("--img-dir", type=Path, default=OUT / "img")
    parser.add_argument("--force-images", action="store_true")
    parser.add_argument("--no-images", action="store_true", help="跳过页面渲染")
    args = parser.parse_args()

    if args.batch is not None and args.batch < 1:
        parser.error("--batch 必须 >= 1")
    if args.batch_size < 1:
        parser.error("--batch-size 必须 >= 1")

    run_dir = ROOT / "records" / args.run
    run_meta = json.loads((run_dir / "_run.json").read_text(encoding="utf-8"))
    records = {}
    for path in run_dir.glob("case-*.json"):
        rec = json.loads(path.read_text(encoding="utf-8"))
        records[rec["case"]["label"]] = rec
    history = history_counts(ROOT / "mining" / "merged.jsonl")
    done_keys = existing_golden_keys(ROOT / "goldens") if args.skip_goldens else set()
    registry = all_rules()

    case_groups: list[list[dict]] = []
    cases_by_label: dict[str, dict] = {}
    all_items: list[dict] = []
    all_prefill: dict[str, dict] = {}
    for label in run_meta["cases"]:
        rec = records[label]
        case = rec["case"]
        part_no = (PART_NO.findall(case["pdf_filename"].upper()) or [""])[0]
        target_rules = select_rules_for_case(args.profile, args.rules, part_no, history, registry)
        case_items: list[dict] = []
        for rule_id in target_rules:
            if (case["case_id"], rule_id) in done_keys:
                continue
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
            case_items.append(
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
                all_prefill[item_id] = {
                    "exit": obs["exit"],
                    "status": result["status"] if result else None,
                    "reason_code": result["reason_code"] if result else obs["reason"],
                    "message": (result["message"] if result else obs["message"]) or "",
                    "adopt": adopt_values(obs),
                    "track": track,
                }
        if not case_items:
            continue
        cases_by_label[label] = {
            "label": label,
            "case_id": case["case_id"],
            "pdf_filename": case["pdf_filename"],
            "pdf_path": case["pdf_path"],
            "pages": case["pages"],
            "template_id": case["template_id"],
            "accepted_at": case["accepted_at"],
            "cover_category": case["cover_category"],
            "printed_form": case["hints"].get("printed_form"),
            "history_templates": case["hints"].get("history_templates"),
            "note": case["hints"].get("note"),
            "revision_role": case["revision_role"],
        }
        case_groups.append(case_items)
        all_items.extend(case_items)

    # 按用例整组切批，避免同一份用例拆跨两批触发 export_goldens 的防覆盖保护。
    batches: list[list[dict]] = []
    for group in case_groups:
        if batches and len(batches[-1]) + len(group) <= args.batch_size:
            batches[-1].extend(group)
        else:
            batches.append(list(group))
    total_batches = max(1, len(batches))
    if args.batch is not None:
        if args.batch > total_batches:
            parser.error(f"--batch {args.batch} 超出总批数 {total_batches}")
        items = batches[args.batch - 1]
    else:
        items = all_items

    used_labels = {item["case_label"] for item in items}
    cases = [c for label, c in cases_by_label.items() if label in used_labels]
    prefill = {item["item_id"]: all_prefill[item["item_id"]] for item in items if item["item_id"] in all_prefill}

    if not args.no_images:
        for case in cases:
            pdf = PDF_BASE / case["pdf_path"]
            pages, size = render_pages(pdf, case["label"], args.force_images, args.img_dir)
            assert pages == case["pages"], (case["label"], pages, case["pages"])
            print(f"{case['label']:18} {pages:>3} pages  {size / 1e6:5.1f} MB images")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    meta = {
        "run_id": run_meta["run_id"],
        "ruleset_version": run_meta["config"]["ruleset_version"],
        "letter_auto_sha": run_meta["config"]["letter_auto_sha"],
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "profile": args.profile,
        "batch_limit": args.batch_size,
        "batch_index": args.batch,
        "batch_total": total_batches,
        "total_items_all_batches": len(all_items),
    }
    (args.out_dir / "items.json").write_text(
        json.dumps({"meta": meta, "cases": cases, "items": items}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    (args.out_dir / "prefill.json").write_text(
        json.dumps(prefill, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    blind = sum(1 for i in items if i["mode"] == "blind")
    print(
        f"items={len(items)} (all={len(all_items)}, batch={args.batch or 'all'}/{total_batches}) "
        f"blind={blind} prefill={len(items) - blind} -> {args.out_dir}"
    )


if __name__ == "__main__":
    main()
