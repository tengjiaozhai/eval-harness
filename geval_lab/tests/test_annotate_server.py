"""离线单测：本地标注服务过滤 Test 预标、校验输入并原子写盘。"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

from geval_lab.annotate_server import create_server


def _start_test_server(tmp_path: Path):
    items_doc = {
        "meta": {"counts": {"total": 2, "dev": 1, "test": 1}},
        "items": [
            {"sample_id": "s001", "split": "dev", "rule_id": "R1", "rule_scope": "page_level", "status": "FAIL", "message": "m1", "evidence_summary": "e1"},
            {"sample_id": "s002", "split": "test", "rule_id": "R2", "rule_scope": "doc_level", "status": "FAIL", "message": "m2", "evidence_summary": "e2"},
        ],
    }
    # 故意混入 s002（test），验证服务端强制剥离。
    prefill = {
        "s001": {"actionability": {"score": 2, "reason": "ok"}, "faithfulness": {"score": 2, "reason": "ok"}, "clarity": {"score": 2, "reason": "ok"}},
        "s002": {"actionability": {"score": 0, "reason": "leak"}, "faithfulness": {"score": 0, "reason": "leak"}, "clarity": {"score": 0, "reason": "leak"}},
    }
    (tmp_path / "items.json").write_text(json.dumps(items_doc), encoding="utf-8")
    (tmp_path / "prefill.json").write_text(json.dumps(prefill), encoding="utf-8")
    server = create_server("127.0.0.1", 0, tmp_path)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


def test_state_filters_out_test_prefill(tmp_path: Path) -> None:
    server, port = _start_test_server(tmp_path)
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state") as resp:
            assert resp.status == 200
            data = json.loads(resp.read().decode("utf-8"))
        assert set(data["prefill"].keys()) == {"s001"}
        assert "s002" not in data["prefill"]
    finally:
        server.shutdown()
        server.server_close()


def test_label_validation_and_persistence(tmp_path: Path) -> None:
    server, port = _start_test_server(tmp_path)
    try:
        # Test 条目即使传 revealed_prefill=True，服务端仍强制记录 False 与 test_blind。
        payload = {
            "sample_id": "s002",
            "revealed_prefill": True,
            "actionability": {"score": 2, "note": "清晰"},
            "faithfulness": {"score": "unknown", "note": ""},
            "clarity": {"score": 1, "note": "略长"},
        }
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/label",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            assert resp.status == 200
            res = json.loads(resp.read().decode("utf-8"))
        assert res["record"]["source"] == "test_blind"
        assert res["record"]["revealed_prefill"] is False

        saved = json.loads((tmp_path / "human_labels.json").read_text(encoding="utf-8"))
        assert saved["labels"]["s002"]["faithfulness"]["score"] == "unknown"

        # 拒绝 bool 当作分值（True == 1 在 Python 中易错）。
        bad = {**payload, "clarity": {"score": True, "note": ""}}
        bad_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/label",
            data=json.dumps(bad).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(bad_req)
            raise AssertionError("应当返回 HTTP 400")
        except urllib.error.HTTPError as exc:
            assert exc.code == 400
    finally:
        server.shutdown()
        server.server_close()
