"""离线单测：数据集切分比例、18 条规则覆盖与 Dev/Test 预标严格隔离。"""

from __future__ import annotations

import json
from pathlib import Path

from geval_lab.build_dataset import build_items_doc

ROOT = Path(__file__).resolve().parent.parent.parent


def test_build_items_split_and_balance() -> None:
    records_dir = ROOT / "records" / "baseline-26-v2"
    doc = build_items_doc(records_dir, seed=42)
    counts = doc["meta"]["counts"]
    assert counts == {"total": 48, "dev": 30, "test": 18, "real": 40, "synthetic": 8}
    assert doc["meta"]["rules_covered"] == 18

    dev_syn = [x["synthetic_type"] for x in doc["items"] if x["split"] == "dev" and x["synthetic_type"]]
    test_syn = [x["synthetic_type"] for x in doc["items"] if x["split"] == "test" and x["synthetic_type"]]
    assert len(dev_syn) == 4 and len(test_syn) == 4
    expected_types = {
        "faithfulness_wrong_page",
        "faithfulness_fabricated_fact",
        "actionability_missing_locator",
        "clarity_bloated_and_leak",
    }
    assert set(dev_syn) == expected_types
    assert set(test_syn) == expected_types


def test_prefill_and_sealed_test_strictly_disjoint() -> None:
    data_dir = Path(__file__).resolve().parent.parent / "data"
    items_path = data_dir / "items.json"
    prefill_path = data_dir / "prefill.json"
    sealed_path = data_dir / "test_prelabel_sealed.json"
    if not (items_path.is_file() and prefill_path.is_file() and sealed_path.is_file()):
        return

    items = json.loads(items_path.read_text(encoding="utf-8"))["items"]
    dev_ids = {x["sample_id"] for x in items if x["split"] == "dev"}
    test_ids = {x["sample_id"] for x in items if x["split"] == "test"}

    prefill = json.loads(prefill_path.read_text(encoding="utf-8"))
    sealed = json.loads(sealed_path.read_text(encoding="utf-8"))["labels"]

    assert set(prefill.keys()) == dev_ids
    assert set(sealed.keys()) == test_ids
    assert set(prefill.keys()).isdisjoint(test_ids)
