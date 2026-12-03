"""OpenAI-compatible Chat Completions client. Tests inject an ASGI transport."""

from __future__ import annotations

from typing import Any

import httpx

from studio.config import Settings, load_settings


class LlmError(Exception):
    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        overflow: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.overflow = overflow


class LlmOverflowError(LlmError):
    def __init__(self, message: str = "context overflow", *, status_code: int | None = None) -> None:
        super().__init__(message, status_code=status_code, overflow=True)


def _is_overflow(status_code: int, body: Any) -> bool:
    if not isinstance(body, dict):
        text = str(body).lower()
    else:
        err = body.get("error") if isinstance(body.get("error"), dict) else {}
        code = str(err.get("code") or err.get("type") or body.get("code") or "")
        message = str(err.get("message") or body.get("message") or "")
        text = f"{code} {message}".lower()
    if "context_length" in text or "context overflow" in text:
        return True
    if "maximum context" in text or "context window" in text:
        return True
    if status_code == 400 and "too many tokens" in text:
        return True
    return False


class LlmClient:
    def __init__(
        self,
        settings: Settings | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        base_url: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        settings = settings or load_settings()
        self._model = settings.llm_model
        self._temperature = settings.llm_temperature
        self._max_tokens = settings.llm_max_tokens
        self._api_key = settings.llm_api_key
        self._owns_client = client is None
        timeout = float(settings.infographic_timeout_s)
        if client is not None:
            self._client = client
        else:
            self._client = httpx.AsyncClient(
                base_url=base_url or settings.llm_base_url,
                transport=transport,
                timeout=timeout,
                trust_env=False,
            )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def chat_completions(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        headers: dict[str, str] = {}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        try:
            response = await self._client.post(
                "/chat/completions",
                json={
                    "model": self._model,
                    "temperature": self._temperature,
                    "max_tokens": self._max_tokens,
                    "messages": messages,
                },
                headers=headers or None,
            )
        except httpx.RequestError as exc:
            raise LlmError(f"LLM request failed ({exc})") from exc
        body: Any
        try:
            body = response.json()
        except Exception:
            body = response.text
        if _is_overflow(response.status_code, body):
            raise LlmOverflowError(status_code=response.status_code)
        if response.status_code != 200:
            raise LlmError(
                f"LLM request failed ({response.status_code})",
                status_code=response.status_code,
            )
        if not isinstance(body, dict):
            raise LlmError("LLM returned an invalid body")
        choices = body.get("choices") or []
        choice = choices[0] if choices else {}
        if not isinstance(choice, dict):
            choice = {}
        message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
        content = message.get("content")
        return {
            "content": content if isinstance(content, str) else "",
            "finish_reason": choice.get("finish_reason"),
        }
