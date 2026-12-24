"""离线单测：遥测禁用、httpx trust_env=False、围栏剥离与 schema 校验。"""

from __future__ import annotations

import json
import os
from unittest.mock import MagicMock, patch

import httpx
from pydantic import BaseModel

import geval_lab  # noqa: F401
from geval_lab.llm_adapter import NewApiJudgeLLM, strip_json_fence


class _DemoSchema(BaseModel):
    score: int
    reason: str


def test_telemetry_opt_out_enforced() -> None:
    assert os.environ.get("DEEPEVAL_TELEMETRY_OPT_OUT") == "1"


def test_strip_json_fence_variants() -> None:
    clean, unwrapped = strip_json_fence('{"score": 2, "reason": "ok"}')
    assert json.loads(clean)["score"] == 2 and unwrapped is False

    clean2, unwrapped2 = strip_json_fence('说明：\n```json\n{"score": 1, "reason": "part"}\n```')
    assert json.loads(clean2)["score"] == 1 and unwrapped2 is True


def test_adapter_uses_trust_env_false_and_validates_schema() -> None:
    llm = NewApiJudgeLLM("fake-model", protocol="openai", base_url="https://example.invalid", api_key="dummy")
    assert llm.supports_log_probs() is False

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "choices": [{"message": {"content": '```json\n{"score": 2, "reason": "good"}\n```'}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }
    mock_client = MagicMock()
    mock_client.__enter__.return_value.post.return_value = mock_resp

    with patch.object(httpx, "Client", return_value=mock_client) as client_cls:
        out = llm.generate("prompt", schema=_DemoSchema)

    client_cls.assert_called_once()
    assert client_cls.call_args.kwargs.get("trust_env") is False
    assert isinstance(out, _DemoSchema) and out.score == 2
    assert llm.call_logs[0]["json_unwrapped"] is True
    assert llm.call_logs[0]["json_first_pass_ok"] is False
    assert llm.call_logs[0]["input_tokens"] == 10
