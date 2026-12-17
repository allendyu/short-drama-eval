"""OpenAI 协议（/chat/completions）的最小可用客户端。

- 通过 OPENAI_BASE_URL / OPENAI_API_KEY / OPENAI_MODEL 连接任意兼容服务；
- 默认请求 response_format={"type":"json_object"}，对不支持的服务自动降级重试；
- 只负责拿到并解析 JSON，不做业务校验（校验在 builder）。
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from .config import Settings


class LLMError(RuntimeError):
    """LLM 调用失败。"""


class LLMConfigError(LLMError):
    """缺少 API Key / 模型 / Base URL。"""


class LLMHTTPError(LLMError):
    def __init__(self, status: int, body: str, url: str = ""):
        self.status = status
        self.body = body
        self.url = url
        super().__init__(f"LLM HTTP {status}: {body[:300]}")


class LLMJSONError(LLMError):
    def __init__(self, raw: str, message: str = ""):
        self.raw = raw
        super().__init__(message or f"LLM 输出不是合法 JSON：{raw[:200]}")


@dataclass
class ChatResult:
    content: str
    data: dict[str, Any]
    usage: dict[str, Any] = field(default_factory=dict)
    finish_reason: str | None = None
    model: str | None = None
    attempts: int = 1


def extract_json(text: str) -> dict[str, Any]:
    """从模型输出中提取 JSON 对象（兼容 markdown 代码围栏和前后缀）。"""
    if not isinstance(text, str) or not text.strip():
        raise LLMJSONError("", "LLM 返回空内容")
    t = text.strip().lstrip("\ufeff")
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", t, flags=re.S | re.I)
    if m:
        t = m.group(1).strip()
    try:
        obj = json.loads(t)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    # 尝试截取第一个 { 到最后一个 }
    start, end = t.find("{"), t.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(t[start:end + 1])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    raise LLMJSONError(text)


def _content_to_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") in ("text", "output_text"):
                parts.append(str(item.get("text", "")))
            elif isinstance(item, str):
                parts.append(item)
        return "".join(parts)
    if content is None:
        return ""
    return str(content)


class OpenAIChatClient:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._use_json_mode = settings.json_mode in ("auto", "json_object")

    def _endpoint(self) -> str:
        base = self.settings.base_url.strip().rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return base + "/chat/completions"

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.settings.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _payload(
        self,
        messages: list[dict[str, Any]],
        model: str | None,
        extra_body: dict[str, Any] | None = None,
        json_mode: bool = True,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model or self.settings.model,
            "messages": messages,
            "stream": False,
        }
        if self.settings.temperature is not None:
            payload["temperature"] = self.settings.temperature
        if self.settings.max_tokens is not None:
            payload["max_tokens"] = self.settings.max_tokens
        if self._use_json_mode and json_mode:
            payload["response_format"] = {"type": "json_object"}
        if extra_body:
            payload.update(extra_body)
        return payload

    def chat_json(
        self,
        messages: list[dict[str, Any]],
        model: str | None = None,
        extra_body: dict[str, Any] | None = None,
        json_mode: bool = True,
    ) -> ChatResult:
        if not self.settings.configured:
            raise LLMConfigError(
                "LLM 未配置：请设置 OPENAI_BASE_URL / OPENAI_API_KEY / OPENAI_MODEL（可写入 .env）"
            )
        url = self._endpoint()
        attempt = 0
        fallback_used = False
        while True:
            attempt += 1
            payload = self._payload(messages, model, extra_body=extra_body, json_mode=json_mode)
            try:
                with httpx.Client(timeout=self.settings.timeout) as client:
                    resp = client.post(url, headers=self._headers(), json=payload)
            except (httpx.TimeoutException, httpx.TransportError) as e:
                if attempt <= self.settings.max_retries:
                    time.sleep(min(2 ** (attempt - 1), 8))
                    continue
                raise LLMError(f"LLM 网络错误（已重试 {self.settings.max_retries} 次）：{e}") from e

            if resp.status_code >= 400:
                body = resp.text[:1000]
                # 许多兼容服务不支持 response_format；auto 模式下自动降级（不消耗重试次数）
                if (
                    resp.status_code in (400, 404, 415, 422)
                    and payload.get("response_format") is not None
                    and self.settings.json_mode == "auto"
                    and not fallback_used
                ):
                    fallback_used = True
                    self._use_json_mode = False
                    attempt -= 1
                    continue
                if resp.status_code in (408, 409, 425, 429, 500, 502, 503, 504) and attempt <= self.settings.max_retries:
                    time.sleep(min(2 ** (attempt - 1), 8))
                    continue
                raise LLMHTTPError(resp.status_code, body, url)

            try:
                data = resp.json()
            except Exception as e:  # noqa: BLE001
                raise LLMError(f"LLM 返回的 HTTP 响应不是 JSON：{resp.text[:200]}") from e

            choices = data.get("choices") or []
            if not choices:
                raise LLMError(f"LLM 响应缺少 choices：{str(data)[:300]}")
            choice = choices[0] or {}
            msg = choice.get("message") or {}
            content = _content_to_text(msg.get("content"))
            finish_reason = choice.get("finish_reason")
            if not content.strip():
                raise LLMError(f"LLM 返回空 content；finish_reason={finish_reason}")
            if finish_reason == "length":
                raise LLMError("LLM 输出被 max_tokens 截断；请增大 OPENAI_MAX_TOKENS 后重试")
            try:
                obj = extract_json(content)
            except LLMJSONError as e:
                raise LLMJSONError(content, f"LLM 输出无法解析为 JSON：{e}") from e
            return ChatResult(
                content=content,
                data=obj,
                usage=data.get("usage") or {},
                finish_reason=finish_reason,
                model=data.get("model") or payload.get("model"),
                attempts=attempt,
            )
