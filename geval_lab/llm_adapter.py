"""DeepEvalBaseLLM 自定义网关适配器（newapi.tinno.com）。

要点：
- 导入 geval_lab 包即强制 DEEPEVAL_TELEMETRY_OPT_OUT=1；
- httpx 显式 trust_env=False，避开本机代理与 no_proxy glob 陷阱；
- 同时支持 OpenAI 兼容协议（/v1/chat/completions）与 Anthropic 协议（/v1/messages）；
- 兼容 DeepEval 4.3.7 generate / a_generate / generate_with_schema / supports_log_probs 契约；
- 每次调用记录结构化遥测到 self.call_logs（不含秘钥与原始 PDF）。
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Literal

import httpx
from deepeval.models.base_model import DeepEvalBaseLLM
from pydantic import BaseModel, ValidationError

import geval_lab  # noqa: F401  # 确保禁用遥测生效

Protocol = Literal["openai", "anthropic"]

DEFAULT_BASE_URL = "https://newapi.tinno.com"
LETTER_AUTO_DOTENV = Path(__file__).resolve().parent.parent.parent / "letter-auto" / ".env"

_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


def _parse_dotenv_file(path: Path) -> dict[str, str]:
    """轻量只读解析 .env 文件，不污染 os.environ。"""
    if not path.is_file():
        return {}
    result: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            result[key] = val
    return result


def _resolve_letter_auto_dotenv() -> dict[str, str]:
    """跟随 letter-auto/.env 的 LETTER_AUTO_ENV / LETTER_AUTO_ENV_FILE 指针（不导入 letter_auto）。"""
    base = _parse_dotenv_file(LETTER_AUTO_DOTENV)
    profile = (os.environ.get("LETTER_AUTO_ENV") or base.get("LETTER_AUTO_ENV") or "").strip().lower()
    explicit = (os.environ.get("LETTER_AUTO_ENV_FILE") or base.get("LETTER_AUTO_ENV_FILE") or "").strip()
    if explicit:
        target = Path(explicit)
        if not target.is_absolute():
            target = LETTER_AUTO_DOTENV.parent / target
        return _parse_dotenv_file(target)
    if profile:
        target = LETTER_AUTO_DOTENV.parent / f".env.{profile}"
        if target.is_file():
            return _parse_dotenv_file(target)
    return base


def load_gateway_config() -> tuple[str, str]:
    """返回 (base_url, api_key)。绝不打印或落盘 api_key。"""
    dotenv = _resolve_letter_auto_dotenv()

    def _pick(*keys: str) -> str:
        for k in keys:
            val = os.environ.get(k, "").strip()
            if val:
                return val
        for k in keys:
            val = dotenv.get(k, "").strip()
            if val:
                return val
        return ""

    base_url = _pick("GEVAL_BASE_URL", "ANTHROPIC_BASE_URL") or DEFAULT_BASE_URL
    base_url = base_url.rstrip("/")
    api_key = _pick("GEVAL_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError(
            "未找到网关 API Key：请设置 GEVAL_API_KEY / ANTHROPIC_AUTH_TOKEN / ANTHROPIC_API_KEY，"
            "或确保 ../letter-auto/.env 中存在对应键。"
        )
    return base_url, api_key


def strip_json_fence(text: str) -> tuple[str, bool]:
    """剥离可能的 Markdown 代码围栏与外层说明文本。返回 (json_text, unwrapped)。"""
    raw = text.strip()
    if raw.startswith("{") and raw.endswith("}"):
        return raw, False
    match = _FENCE_RE.search(raw)
    if match:
        candidate = match.group(1).strip()
        if candidate.startswith("{") and candidate.endswith("}"):
            return candidate, True
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        return raw[start : end + 1], True
    return raw, False


def _schema_instruction(schema: type[BaseModel]) -> str:
    json_schema = json.dumps(schema.model_json_schema(), ensure_ascii=False)
    return (
        "\n\n【严格输出格式】请只输出一个合法 JSON 对象，首字符必须是 `{`，末字符必须是 `}`，"
        "严禁输出 Markdown 代码围栏（```）或任何额外解释文字。"
        f"JSON 必须符合以下 Schema：\n{json_schema}"
    )


class NewApiJudgeLLM(DeepEvalBaseLLM):
    """接入 newapi.tinno.com 的 DeepEval 自定义 Judge。"""

    def __init__(
        self,
        model_name: str,
        *,
        protocol: Protocol = "openai",
        base_url: str | None = None,
        api_key: str | None = None,
        temperature: float = 0.0,
        max_tokens: int = 2048,
        timeout_s: float = 90.0,
        enable_logprobs: bool = False,
        extra_body: dict[str, Any] | None = None,
    ) -> None:
        if base_url is None or api_key is None:
            loaded_url, loaded_key = load_gateway_config()
            base_url = base_url or loaded_url
            api_key = api_key or loaded_key
        self.model_name = model_name
        self.protocol: Protocol = protocol
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout_s = timeout_s
        self.enable_logprobs = enable_logprobs
        self.extra_body = dict(extra_body or {})
        self.call_logs: list[dict[str, Any]] = []
        super().__init__(model=model_name)

    def load_model(self) -> str:
        return self.model_name

    def get_model_name(self) -> str:
        return f"{self.model_name} ({self.protocol})"

    def supports_log_probs(self) -> bool:
        return False

    def supports_structured_outputs(self) -> bool:
        return False

    def supports_json_mode(self) -> bool:
        return False

    def _build_request(self, prompt: str, *, with_logprobs: bool = False) -> tuple[str, dict[str, str], dict[str, Any]]:
        if self.protocol == "openai":
            url = f"{self.base_url}/v1/chat/completions"
            headers = {
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            }
            payload: dict[str, Any] = {
                "model": self.model_name,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": self.temperature,
                "max_tokens": self.max_tokens,
            }
            if with_logprobs:
                payload["logprobs"] = True
                payload["top_logprobs"] = 5
            payload.update(self.extra_body)
            return url, headers, payload

        url = f"{self.base_url}/v1/messages"
        headers = {
            "x-api-key": self._api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model_name,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
        payload.update(self.extra_body)
        return url, headers, payload

    def _extract_response(self, data: dict[str, Any]) -> tuple[str, int, int, bool]:
        usage = data.get("usage") or {}
        if self.protocol == "openai":
            choices = data.get("choices") or []
            msg = (choices[0].get("message") or {}) if choices else {}
            content = msg.get("content") or ""
            if isinstance(content, list):
                content = "".join(str(x.get("text") or "") for x in content if isinstance(x, dict))
            in_tok = int(usage.get("prompt_tokens") or 0)
            out_tok = int(usage.get("completion_tokens") or 0)
            has_lp = bool(choices and choices[0].get("logprobs"))
            return str(content), in_tok, out_tok, has_lp

        blocks = data.get("content") or []
        text_parts = []
        for blk in blocks:
            if isinstance(blk, dict) and blk.get("type") == "text":
                text_parts.append(str(blk.get("text") or ""))
        in_tok = int(usage.get("input_tokens") or 0)
        out_tok = int(usage.get("output_tokens") or 0)
        return "".join(text_parts), in_tok, out_tok, False

    def _parse_output(
        self,
        raw_text: str,
        schema: type[BaseModel] | None,
        log_entry: dict[str, Any],
    ) -> Any:
        if schema is None:
            log_entry["json_first_pass_ok"] = None
            return raw_text
        cleaned, unwrapped = strip_json_fence(raw_text)
        try:
            obj = schema.model_validate_json(cleaned)
            log_entry["json_first_pass_ok"] = not unwrapped
            log_entry["json_unwrapped"] = unwrapped
            return obj
        except (ValidationError, ValueError) as exc:
            log_entry["json_first_pass_ok"] = False
            log_entry["error"] = f"schema_error: {type(exc).__name__}: {str(exc)[:240]}"
            raise

    def _make_client(self) -> httpx.Client:
        # 必须显式 trust_env=False，规避本机代理与 no_proxy glob 陷阱。
        return httpx.Client(trust_env=False, timeout=self.timeout_s)

    def _make_async_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(trust_env=False, timeout=self.timeout_s)

    def generate(self, prompt: str, schema: type[BaseModel] | None = None, **_: Any) -> Any:
        full_prompt = prompt + _schema_instruction(schema) if schema is not None else prompt
        url, headers, payload = self._build_request(full_prompt, with_logprobs=self.enable_logprobs)
        t0 = time.perf_counter()
        log_entry: dict[str, Any] = {
            "model": self.model_name,
            "protocol": self.protocol,
            "latency_ms": 0.0,
            "input_tokens": 0,
            "output_tokens": 0,
            "has_logprobs": False,
            "json_first_pass_ok": None,
            "json_unwrapped": False,
            "status_code": None,
            "error": None,
        }
        try:
            with self._make_client() as client:
                resp = client.post(url, headers=headers, json=payload)
            log_entry["status_code"] = resp.status_code
            log_entry["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            if resp.status_code != 200:
                log_entry["error"] = f"http_{resp.status_code}: {resp.text[:240]}"
                raise RuntimeError(log_entry["error"])
            raw_text, in_tok, out_tok, has_lp = self._extract_response(resp.json())
            log_entry["input_tokens"] = in_tok
            log_entry["output_tokens"] = out_tok
            log_entry["has_logprobs"] = has_lp
            return self._parse_output(raw_text, schema, log_entry)
        except Exception as exc:
            if not log_entry["latency_ms"]:
                log_entry["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            if not log_entry["error"]:
                log_entry["error"] = f"{type(exc).__name__}: {str(exc)[:240]}"
            raise
        finally:
            self.call_logs.append(log_entry)

    async def a_generate(self, prompt: str, schema: type[BaseModel] | None = None, **_: Any) -> Any:
        full_prompt = prompt + _schema_instruction(schema) if schema is not None else prompt
        url, headers, payload = self._build_request(full_prompt, with_logprobs=self.enable_logprobs)
        t0 = time.perf_counter()
        log_entry: dict[str, Any] = {
            "model": self.model_name,
            "protocol": self.protocol,
            "latency_ms": 0.0,
            "input_tokens": 0,
            "output_tokens": 0,
            "has_logprobs": False,
            "json_first_pass_ok": None,
            "json_unwrapped": False,
            "status_code": None,
            "error": None,
        }
        try:
            async with self._make_async_client() as client:
                resp = await client.post(url, headers=headers, json=payload)
            log_entry["status_code"] = resp.status_code
            log_entry["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            if resp.status_code != 200:
                log_entry["error"] = f"http_{resp.status_code}: {resp.text[:240]}"
                raise RuntimeError(log_entry["error"])
            raw_text, in_tok, out_tok, has_lp = self._extract_response(resp.json())
            log_entry["input_tokens"] = in_tok
            log_entry["output_tokens"] = out_tok
            log_entry["has_logprobs"] = has_lp
            return self._parse_output(raw_text, schema, log_entry)
        except Exception as exc:
            if not log_entry["latency_ms"]:
                log_entry["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            if not log_entry["error"]:
                log_entry["error"] = f"{type(exc).__name__}: {str(exc)[:240]}"
            raise
        finally:
            self.call_logs.append(log_entry)

    def clear_logs(self) -> None:
        self.call_logs.clear()
