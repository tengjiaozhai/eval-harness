"""本地网页标注服务（127.0.0.1:8765）。

安全保证：
- 仅监听回环地址；
- GET /api/state 服务端强制过滤 prefill，仅返回 split == "dev" 的条目；
- POST /api/label 校验 sample_id 与分值合法性，Test 条目强制 revealed_prefill=False；
- 使用锁与临时文件 os.replace 原子写入 human_labels.json。
"""

from __future__ import annotations

import argparse
import json
import os
import threading
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import geval_lab  # noqa: F401

DEFAULT_DIMENSIONS = ("actionability", "faithfulness", "clarity")
VALID_SCORES = (0, 1, 2, "unknown")
UI_PATH = Path(__file__).resolve().parent / "annotate_ui.html"
DEFAULT_DATA_DIR = Path(__file__).resolve().parent / "data"


def _item_dimensions(items_doc: dict[str, Any]) -> tuple[str, ...]:
    meta_dims = (items_doc.get("meta") or {}).get("dimensions")
    if isinstance(meta_dims, list) and meta_dims:
        return tuple(str(d["key"]) for d in meta_dims if isinstance(d, dict) and d.get("key"))
    return DEFAULT_DIMENSIONS


def _is_valid_score(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    return value in VALID_SCORES


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


class AnnotationStore:
    """管理脱敏样本、Dev 预标（过滤 Test）与人工标注的线程安全存储。"""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir)
        self.items_path = self.data_dir / "items.json"
        self.prefill_path = self.data_dir / "prefill.json"
        self.labels_path = self.data_dir / "human_labels.json"
        self._lock = threading.Lock()

    def _load_items(self) -> dict[str, Any]:
        if not self.items_path.is_file():
            raise FileNotFoundError(f"未找到数据集文件: {self.items_path}")
        return json.loads(self.items_path.read_text(encoding="utf-8"))

    def _load_labels(self) -> dict[str, Any]:
        if not self.labels_path.is_file():
            return {
                "meta": {
                    "annotator": "owner",
                    "rubric_version": "v1",
                    "updated_at": None,
                },
                "labels": {},
            }
        return json.loads(self.labels_path.read_text(encoding="utf-8"))

    def get_state(self) -> dict[str, Any]:
        with self._lock:
            items_doc = self._load_items()
            dev_ids = {
                item["sample_id"]
                for item in items_doc.get("items", [])
                if item.get("split") == "dev"
            }
            raw_prefill: dict[str, Any] = {}
            if self.prefill_path.is_file():
                raw_prefill = json.loads(self.prefill_path.read_text(encoding="utf-8"))
            # 服务端双重拦截：即使 prefill.json 意外混入 test 条目也不下发给前端。
            dev_prefill = {sid: val for sid, val in raw_prefill.items() if sid in dev_ids}
            return {
                "items": items_doc,
                "prefill": dev_prefill,
                "human": self._load_labels(),
            }

    def save_label(self, body: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(body, dict):
            raise ValueError("请求体必须是 JSON 对象")
        sample_id = str(body.get("sample_id") or "").strip()
        if not sample_id:
            raise ValueError("缺少 sample_id")

        with self._lock:
            items_doc = self._load_items()
            item_map = {item["sample_id"]: item for item in items_doc.get("items", [])}
            if sample_id not in item_map:
                raise ValueError(f"未知 sample_id: {sample_id}")
            item = item_map[sample_id]

            record: dict[str, Any] = {}
            for dim in _item_dimensions(items_doc):
                dim_data = body.get(dim)
                if not isinstance(dim_data, dict):
                    raise ValueError(f"维度 {dim} 必须是对象")
                score = dim_data.get("score")
                if not _is_valid_score(score):
                    raise ValueError(f"维度 {dim} 分值非法: {score!r}，允许值为 0/1/2/'unknown'")
                note = str(dim_data.get("note") or "")[:1000]
                record[dim] = {"score": score, "note": note}

            split = item.get("split")
            if split == "test":
                record["source"] = "test_blind"
                record["revealed_prefill"] = False
            else:
                record["source"] = "dev_reviewed"
                record["revealed_prefill"] = bool(body.get("revealed_prefill", False))

            now = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
            record["confirmed_at"] = now

            labels_doc = self._load_labels()
            labels_doc.setdefault("meta", {})
            labels_doc["meta"]["updated_at"] = now
            labels_doc["meta"].setdefault("annotator", "owner")
            labels_doc["meta"].setdefault("rubric_version", "v1")
            labels_doc.setdefault("labels", {})[sample_id] = record
            _atomic_write_json(self.labels_path, labels_doc)
            return {"ok": True, "sample_id": sample_id, "record": record, "meta": labels_doc["meta"]}

    def export_bytes(self) -> bytes:
        with self._lock:
            data = self._load_labels()
        return json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")


def make_handler(store: AnnotationStore, ui_html_path: Path = UI_PATH) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # 保持日志简洁，避免刷屏。
            return

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            if path in ("/", "/index.html"):
                if not ui_html_path.is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "未找到 annotate_ui.html"})
                    return
                html = ui_html_path.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(html)
                return
            if path == "/health":
                self._send_json(HTTPStatus.OK, {"ok": True})
                return
            if path == "/api/state":
                try:
                    self._send_json(HTTPStatus.OK, store.get_state())
                except FileNotFoundError as exc:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
                return
            if path == "/api/export":
                raw = store.export_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="human_labels.json"')
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            path = urlparse(self.path).path
            if path != "/api/label":
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
                return
            length = int(self.headers.get("Content-Length") or "0")
            if length <= 0 or length > 65536:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid content length"})
                return
            try:
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                result = store.save_label(body)
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"invalid json: {exc}"})
                return
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self._send_json(HTTPStatus.OK, result)

    return Handler


def create_server(host: str = "127.0.0.1", port: int = 8765, data_dir: Path = DEFAULT_DATA_DIR) -> ThreadingHTTPServer:
    store = AnnotationStore(data_dir)
    return ThreadingHTTPServer((host, port), make_handler(store))


def main() -> None:
    parser = argparse.ArgumentParser(description="启动 P2 审核解释人工标注网页服务")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    args = parser.parse_args()

    server = create_server(args.host, args.port, args.data_dir)
    print(f"Annotation UI running at http://{args.host}:{args.port} (data={args.data_dir})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
