"""Unified LLM client interface."""

import json
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, TypedDict, cast

import httpx

from app.core.llm.http_security import provider_client, require_internal_provider
from app.core.redaction import redact_model_text

from .capacity import bounded_call, bounded_stream
from .config import LLMConfigData, get_config
from .exceptions import (
    LLMConfigError,
    LLMOutputError,
    LLMProviderError,
    LLMRateLimitError,
)
from .production import resolve_production_config

JsonObject = dict[str, Any]
Message = Mapping[str, Any]


async def _ignore_model_selection(_name: str) -> None:
    pass


@dataclass(frozen=True)
class ModelSelection:
    """Optional model on the configured platform provider and a selection hook."""

    model_name: str | None
    on_selected: Callable[[str], Awaitable[None]] = _ignore_model_selection
    internal_only: bool = False
    redact_messages: bool = False
    production_insights: bool = False

    @property
    def should_redact(self) -> bool:
        return self.redact_messages or self.internal_only


async def _resolve_config(
    config_type: str, model_selection: ModelSelection | None
) -> LLMConfigData:
    if model_selection and model_selection.production_insights:
        if (
            not model_selection.internal_only
            or model_selection.model_name is not None
            or config_type != "text"
        ):
            raise LLMConfigError("生产智能分析只允许绑定的内部模型")
        config = await resolve_production_config()
    else:
        config = await get_config(config_type)
    if model_selection is not None:
        if model_selection.internal_only:
            require_internal_provider(config.api_base_url)
        if model_selection.model_name is not None:
            config = replace(config, model_name=model_selection.model_name)
        await model_selection.on_selected(config.model_name)
    return config


class _ProviderPolicy(TypedDict, total=False):
    internal_only: bool


def _provider_policy(selection: ModelSelection | None) -> _ProviderPolicy:
    return {"internal_only": True} if selection and selection.internal_only else {}


def _model_messages(
    messages: Sequence[Message], selection: ModelSelection | None,
) -> list[Message]:
    if selection is None or not selection.should_redact:
        return list(messages)
    return [
        {**message, "content": redact_model_text(message["content"])}
        if isinstance(message.get("content"), str) else message
        for message in messages
    ]


def _response_content(response: httpx.Response) -> str:
    try:
        content = response.json()["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LLMOutputError("LLM 回复结构无效") from exc
    if not isinstance(content, str) or not content.strip():
        raise LLMOutputError("LLM 未返回可读回复")
    return content


def _model_name_suggests_kimi(model_name: str) -> bool:
    lower = model_name.strip().lower()
    return "kimi" in lower or "moonshot" in lower


def _model_name_uses_completion_tokens(model_name: str) -> bool:
    normalized = model_name.strip().lower().rsplit("/", 1)[-1]
    return normalized.startswith("gpt-5")


def _set_max_tokens(body: JsonObject, max_tokens: int, model_name: str) -> None:
    field = (
        "max_completion_tokens"
        if _model_name_uses_completion_tokens(model_name)
        else "max_tokens"
    )
    body[field] = max_tokens


def _apply_temperature(
    body: JsonObject,
    temperature: float | None,
    model_name: str = "",
) -> None:
    """Add temperature only when the value should override provider defaults."""
    if (
        temperature is not None
        and temperature > 0
        and not _model_name_suggests_kimi(model_name)
        and not _model_name_uses_completion_tokens(model_name)
    ):
        body["temperature"] = temperature


def _model_uses_qwen_thinking(model_name: str) -> bool:
    normalized = model_name.strip().lower()
    return "qwen3" in normalized or "qwen-3" in normalized


def _apply_thinking(
    body: JsonObject,
    enabled: bool,
    model_name: str,
    budget: int | None = None,
) -> None:
    """Qwen3 思考用 enable_thinking，并用 thinking_budget 限制长度。"""
    if _model_uses_qwen_thinking(model_name):
        if enabled:
            body["enable_thinking"] = True
            if budget is not None:
                body["thinking_budget"] = budget
        return
    if enabled:
        body["thinking"] = {"type": "enabled"}


class LLMClient:
    """Unified LLM client for all modules.

    Usage:
        from app.core.llm import llm_client

        result = await llm_client.chat([{"role": "user", "content": "Hello"}])
    """

    async def _get_client_and_config(
        self, config_type: str = "text", model_selection: ModelSelection | None = None
    ) -> tuple[httpx.AsyncClient, LLMConfigData]:
        """Get HTTP client and config."""
        config = await _resolve_config(config_type, model_selection)

        client = provider_client(
            base_url=config.api_base_url.rstrip("/"),
            headers={
                "Authorization": f"Bearer {config.api_key}",
                "Content-Type": "application/json",
            },
            timeout=config.timeout_seconds,
            **_provider_policy(model_selection),
        )
        return client, config

    @bounded_call
    async def chat(
        self,
        messages: Sequence[Message],
        response_format: str | None = "json_object",
        temperature: float | None = None,
        max_tokens: int = 16384,
        config_type: str = "text",
        enable_thinking: bool | None = None,
        custom_context: str | None = None,
        timeout: int | None = None,
        *,
        thinking_budget: int | None = None,
        model_selection: ModelSelection | None = None,
    ) -> str:
        """Send a chat completion request and return the response text.

        Args:
            messages: List of message dicts with 'role' and 'content'
            response_format: "json_object" or None
            temperature: Override config temperature
            max_tokens: Max tokens in response
            config_type: "text" or "vision"

        Returns:
            Response text from LLM

        Raises:
            LLMProviderError: If provider returns error
            LLMRateLimitError: If rate limit exceeded
        """
        client, config = await self._get_client_and_config(config_type, model_selection)
        if timeout is not None:
            await client.aclose()
            client = provider_client(
                base_url=config.api_base_url.rstrip("/"),
                headers={
                    "Authorization": f"Bearer {config.api_key}",
                    "Content-Type": "application/json",
                },
                timeout=timeout,
                **_provider_policy(model_selection),
            )

        try:
            # Use config temperature if not overridden
            temp = temperature if temperature is not None else config.temperature
            thinking = (
                getattr(config, "enable_thinking", False)
                if enable_thinking is None
                else enable_thinking
            )
            ctx = (
                getattr(config, "custom_context", None)
                if custom_context is None
                else custom_context
            )

            # For json_object format, ensure "json" appears in the prompt
            msgs = [dict(m) for m in messages]
            if ctx and not (model_selection and model_selection.production_insights):
                msgs = [{"role": "system", "content": ctx}] + msgs
            if response_format == "json_object":
                last = msgs[-1]
                if (
                    isinstance(last.get("content"), str)
                    and "json" not in last["content"].lower()
                ):
                    last["content"] = last["content"] + "\n\n请以 JSON 格式返回结果。"

            body: JsonObject = {
                "model": config.model_name,
                "messages": _model_messages(msgs, model_selection),
            }
            _set_max_tokens(body, max_tokens, config.model_name)
            _apply_temperature(body, temp, config.model_name)
            if response_format:
                body["response_format"] = {"type": response_format}
            _apply_thinking(body, thinking, config.model_name, thinking_budget)

            try:
                resp = await client.post("/chat/completions", json=body)
            except httpx.TimeoutException as exc:
                raise LLMProviderError("LLM 服务响应超时", status_code=504) from exc
            except httpx.RequestError as exc:
                raise LLMProviderError("LLM 服务暂不可用", status_code=502) from exc

            if resp.status_code == 429:
                raise LLMRateLimitError("Rate limit exceeded", status_code=429)

            if resp.is_error:
                raise LLMProviderError(
                    "LLM 服务返回错误",
                    status_code=resp.status_code,
                )

            return _response_content(resp)

        finally:
            await client.aclose()

    @bounded_call
    async def chat_with_tools(
        self,
        messages: Sequence[Message],
        *,
        tools: Sequence[Mapping[str, Any]],
        temperature: float | None = None,
        max_tokens: int = 16384,
        config_type: str = "text",
        enable_thinking: bool | None = None,
        custom_context: str | None = None,
    ) -> JsonObject:
        """Send an OpenAI-compatible tool-calling request.

        Tool orchestration remains inside the owning backend service; this
        method only adapts the unified provider client and returns the
        assistant message envelope (never provider credentials or raw error
        bodies).
        """
        client, config = await self._get_client_and_config(config_type)
        try:
            thinking = (
                getattr(config, "enable_thinking", False)
                if enable_thinking is None
                else enable_thinking
            )
            ctx = (
                getattr(config, "custom_context", None)
                if custom_context is None
                else custom_context
            )
            msgs = [dict(message) for message in messages]
            if ctx:
                msgs = [{"role": "system", "content": ctx}] + msgs
            body: JsonObject = {
                "model": config.model_name,
                "messages": msgs,
                "tools": [dict(tool) for tool in tools],
            }
            _set_max_tokens(body, max_tokens, config.model_name)
            _apply_temperature(body, temperature, config.model_name)
            _apply_thinking(body, thinking, config.model_name)
            try:
                response = await client.post("/chat/completions", json=body)
            except httpx.TimeoutException as exc:
                raise LLMProviderError("LLM 服务响应超时", status_code=504) from exc
            except httpx.RequestError as exc:
                raise LLMProviderError("LLM 服务暂不可用", status_code=502) from exc

            if response.status_code == 429:
                raise LLMRateLimitError("Rate limit exceeded", status_code=429)
            if response.is_error:
                raise LLMProviderError(
                    "LLM 服务返回错误", status_code=response.status_code
                )

            payload: Any = response.json()
            choices = payload.get("choices") if isinstance(payload, dict) else None
            if not isinstance(choices, list) or not choices:
                raise LLMProviderError("LLM 服务返回内容为空", status_code=502)
            message = (
                choices[0].get("message") if isinstance(choices[0], dict) else None
            )
            if not isinstance(message, dict):
                raise LLMProviderError("LLM 服务返回消息格式错误", status_code=502)
            return cast(JsonObject, message)
        finally:
            await client.aclose()

    async def chat_json(
        self,
        messages: Sequence[Message],
        expected_keys: list[str] | None = None,
        temperature: float | None = None,
        config_type: str = "text",
        enable_thinking: bool | None = None,
        timeout: int | None = None,
        max_tokens: int = 16384,
        *,
        thinking_budget: int | None = None,
        model_selection: ModelSelection | None = None,
    ) -> JsonObject:
        """Chat + parse JSON response.

        Args:
            messages: List of message dicts
            expected_keys: Optional list of keys to validate
            temperature: Override config temperature
            config_type: "text" or "vision"

        Returns:
            Parsed JSON dict

        Raises:
            LLMOutputError: If response is not valid JSON or missing keys
        """
        raw = await self.chat(
            messages,
            response_format="json_object",
            temperature=temperature,
            max_tokens=max_tokens,
            config_type=config_type,
            enable_thinking=enable_thinking,
            timeout=timeout,
            thinking_budget=thinking_budget,
            model_selection=model_selection,
        )

        # Strip markdown code fences if present
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            lines = cleaned.split("\n")
            for i, line in enumerate(lines):
                if not line.strip().startswith("```"):
                    cleaned = "\n".join(lines[i:])
                    break
            if cleaned.endswith("```"):
                cleaned = cleaned[:-3].strip()

        try:
            parsed: Any = json.loads(cleaned)
        except json.JSONDecodeError as e:
            raise LLMOutputError("LLM response is not valid JSON", raw) from e

        # Handle array responses - merge into single dict
        if isinstance(parsed, list):
            if len(parsed) == 0:
                raise LLMOutputError("LLM returned empty list", raw)
            if isinstance(parsed[0], dict):
                merged: JsonObject = {}
                for item in parsed:
                    if not isinstance(item, dict):
                        raise LLMOutputError("LLM JSON list contains a non-object", raw)
                    for k, v in item.items():
                        if isinstance(merged.get(k), str) and isinstance(v, str):
                            merged[k] = merged[k] + "；" + v
                        else:
                            merged[k] = v
                parsed = merged
            else:
                parsed = {"_raw": raw}

        if not isinstance(parsed, dict):
            raise LLMOutputError("LLM response is not a JSON object", raw)

        # Coerce boolean strings
        for k, v in parsed.items():
            if isinstance(v, str) and v.lower() in ("true", "false"):
                parsed[k] = v.lower() == "true"

        # Validate expected keys
        if expected_keys:
            missing = [k for k in expected_keys if k not in parsed]
            if missing:
                raise LLMOutputError(f"LLM response missing keys: {missing}", raw)

        return cast(JsonObject, parsed)

    @bounded_call
    async def chat_vision(
        self,
        text_prompt: str,
        image_urls: list[str],
        temperature: float | None = None,
        max_tokens: int = 16384,
        timeout: int | None = None,
        enable_thinking: bool | None = None,
        *,
        thinking_budget: int | None = None,
        model_selection: ModelSelection | None = None,
    ) -> str:
        """Send a multimodal chat request with images.

        Args:
            text_prompt: Text prompt
            image_urls: List of image URLs (can be data: URIs or http URLs)
            temperature: Override config temperature
            max_tokens: Max tokens in response

        Returns:
            Response text from LLM
        """
        client, config = await self._get_client_and_config("vision", model_selection)
        if timeout is not None:
            await client.aclose()
            client = provider_client(
                base_url=config.api_base_url.rstrip("/"),
                headers={
                    "Authorization": f"Bearer {config.api_key}",
                    "Content-Type": "application/json",
                },
                timeout=timeout,
            )

        try:
            temp = temperature if temperature is not None else config.temperature
            thinking = (
                getattr(config, "enable_thinking", False)
                if enable_thinking is None
                else enable_thinking
            )

            image_parts: list[JsonObject] = []
            for url in image_urls:
                image_parts.append({"type": "image_url", "image_url": {"url": url}})
            text_part = {"type": "text", "text": (
                redact_model_text(text_prompt)
                if model_selection and model_selection.should_redact else text_prompt
            )}
            # Kimi's multimodal adapter expects image parts before text.
            content_parts = (
                image_parts + [text_part]
                if _model_name_suggests_kimi(config.model_name)
                else [text_part] + image_parts
            )

            body: JsonObject = {
                "model": config.model_name,
                "messages": [{"role": "user", "content": content_parts}],
            }
            _set_max_tokens(body, max_tokens, config.model_name)
            _apply_temperature(body, temp, config.model_name)
            _apply_thinking(body, thinking, config.model_name, thinking_budget)

            try:
                resp = await client.post("/chat/completions", json=body)
            except httpx.TimeoutException as exc:
                raise LLMProviderError("LLM 服务响应超时", status_code=504) from exc
            except httpx.RequestError as exc:
                raise LLMProviderError("LLM 服务暂不可用", status_code=502) from exc

            if resp.status_code == 429:
                raise LLMRateLimitError("Rate limit exceeded", status_code=429)

            if resp.is_error:
                raise LLMProviderError(
                    "视觉模型服务返回错误",
                    status_code=resp.status_code,
                )

            return _response_content(resp)

        finally:
            await client.aclose()

    async def chat_vision_json(
        self,
        text_prompt: str,
        image_urls: list[str],
        expected_keys: list[str] | None = None,
        temperature: float | None = None,
        max_tokens: int = 16384,
        timeout: int | None = None,
        enable_thinking: bool | None = None,
        thinking_budget: int | None = None,
    ) -> JsonObject:
        """Vision chat + parse JSON response.

        Args:
            text_prompt: Text prompt
            image_urls: List of image URLs
            expected_keys: Optional list of keys to validate
            temperature: Override config temperature

        Returns:
            Parsed JSON dict
        """
        raw = await self.chat_vision(
            text_prompt,
            image_urls,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=timeout,
            enable_thinking=enable_thinking,
            thinking_budget=thinking_budget,
        )

        # Strip markdown code fences
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            lines = cleaned.split("\n")
            for i, line in enumerate(lines):
                if not line.strip().startswith("```"):
                    cleaned = "\n".join(lines[i:])
                    break
            if cleaned.endswith("```"):
                cleaned = cleaned[:-3].strip()

        try:
            parsed: Any = json.loads(cleaned)
        except json.JSONDecodeError as e:
            raise LLMOutputError("Vision LLM response is not valid JSON", raw) from e

        if not isinstance(parsed, dict):
            raise LLMOutputError("Vision LLM response is not a JSON object", raw)

        # Coerce boolean strings
        for k, v in parsed.items():
            if isinstance(v, str) and v.lower() in ("true", "false"):
                parsed[k] = v.lower() == "true"

        if expected_keys:
            missing = [k for k in expected_keys if k not in parsed]
            if missing:
                raise LLMOutputError(
                    f"Vision LLM response missing keys: {missing}", raw
                )

        return cast(JsonObject, parsed)

    async def health_check(self) -> JsonObject:
        """Check LLM connectivity.

        Returns:
            Dict with 'status' and optional 'detail'
        """
        try:
            config = await get_config("text")
            client = provider_client(
                base_url=config.api_base_url.rstrip("/"),
                headers={"Authorization": f"Bearer {config.api_key}"},
                timeout=5.0,
            )
            try:
                resp = await client.get("/models")
                return {
                    "status": "ok" if resp.is_success else "error",
                    "detail": f"HTTP {resp.status_code}",
                }
            finally:
                await client.aclose()
        except Exception:
            return {
                "status": "error",
                "detail": "LLM 服务暂不可用，请检查配置或稍后重试",
            }

    async def active_model_name(self, config_type: str = "text") -> str:
        """返回当前激活配置的模型名（不暴露密钥）。

        Raises:
            LLMConfigError: If no active config is available
        """
        _, config = await self._get_client_and_config(config_type)
        return config.model_name

    @bounded_stream
    async def stream_chat(
        self,
        messages: Sequence[Message],
        temperature: float | None = None,
        max_tokens: int = 4096,
        enable_thinking: bool | None = None,
        custom_context: str | None = None,
        *,
        require_complete: bool = False,
        model_selection: ModelSelection | None = None,
    ) -> AsyncGenerator[dict[str, str], None]:
        """Stream chat completion tokens.

        Yields dicts with keys:
            - type: "reasoning" | "content"
            - text: the token text

        Set require_complete when the caller will persist the concatenated output.
        """
        import json as json_module

        config = await _resolve_config("text", model_selection)
        temp = temperature if temperature is not None else config.temperature
        thinking = (
            getattr(config, "enable_thinking", False)
            if enable_thinking is None
            else enable_thinking
        )
        ctx = (
            getattr(config, "custom_context", None)
            if custom_context is None
            else custom_context
        )

        msgs = list(messages)
        if ctx:
            msgs = [{"role": "system", "content": ctx}] + msgs

        body: JsonObject = {
            "model": config.model_name,
            "messages": _model_messages(msgs, model_selection),
            "stream": True,
        }
        _set_max_tokens(body, max_tokens, config.model_name)
        _apply_temperature(body, temp, config.model_name)
        _apply_thinking(body, thinking, config.model_name)

        try:
            async with provider_client(
                base_url=config.api_base_url.rstrip("/"),
                headers={
                    "Authorization": f"Bearer {config.api_key}",
                    "Content-Type": "application/json",
                },
                timeout=config.timeout_seconds,
                **_provider_policy(model_selection),
            ) as client:
                async with client.stream(
                    "POST", "/chat/completions", json=body
                ) as resp:
                    if resp.status_code == 429:
                        raise LLMRateLimitError("Rate limit exceeded", status_code=429)

                    if resp.is_error:
                        raise LLMProviderError(
                            "LLM 流式服务返回错误",
                            status_code=resp.status_code,
                        )

                    done = False
                    finish_reason = None
                    async for line in resp.aiter_lines():
                        if not line or not line.startswith("data: "):
                            continue

                        data = line[6:]  # Remove "data: " prefix
                        if data == "[DONE]":
                            done = True
                            break

                        try:
                            chunk = json_module.loads(data)
                            if (
                                isinstance(chunk, dict)
                                and chunk.get("error") is not None
                            ):
                                raise LLMProviderError(
                                    "LLM 流式服务返回错误", status_code=502
                                )
                            if not isinstance(chunk, dict):
                                if require_complete:
                                    raise LLMOutputError("LLM 流式回复结构无效")
                                continue
                            choices = chunk.get("choices")
                            if not choices:
                                continue

                            if not isinstance(choices, list) or not isinstance(
                                choices[0], dict
                            ):
                                if require_complete:
                                    raise LLMOutputError("LLM 流式回复结构无效")
                                continue
                            choice = choices[0]
                            finish_reason = choice.get("finish_reason") or finish_reason
                            delta = choice.get("delta") or {}
                            if not isinstance(delta, dict):
                                if require_complete:
                                    raise LLMOutputError("LLM 流式回复结构无效")
                                continue
                            reasoning = delta.get("reasoning_content")
                            content = delta.get("content")

                            if reasoning:
                                yield {"type": "reasoning", "text": reasoning}
                            if content:
                                yield {"type": "content", "text": content}
                        except json_module.JSONDecodeError:
                            continue
                    if require_complete and (
                        finish_reason not in (None, "stop")
                        or (not done and finish_reason != "stop")
                    ):
                        raise LLMOutputError("LLM 流式回复未正常结束")
        except httpx.TimeoutException as exc:
            raise LLMProviderError("LLM 服务响应超时", status_code=504) from exc
        except httpx.RequestError as exc:
            raise LLMProviderError("LLM 服务暂不可用", status_code=502) from exc


# Global singleton instance
llm_client = LLMClient()
