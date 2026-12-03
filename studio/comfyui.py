"""ComfyUI HTTP client. Tests inject an ASGI transport; no live calls required."""

from __future__ import annotations

import asyncio
import copy
import json
import secrets
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import httpx

from studio.config import Settings, load_settings

WORKFLOW_PATH = (
    Path(__file__).resolve().parent / "workflows" / "minimax_h3_infographic.json"
)

# Only aspect strings verified in the checked-in workflow template.
# Do not invent Landscape/Portrait ratio strings until they are confirmed in ComfyUI.
VERIFIED_ASPECT_RATIOS = {
    "square": "1:1 (Square)",
}
DEFAULT_ASPECT_RATIO = VERIFIED_ASPECT_RATIOS["square"]

PROMPT_NODE = "23_24"
SAMPLER_NODE = "23_7"
RESOLUTION_NODE = "14"
SAVE_NODE = "9"


class ComfyError(Exception):
    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        cancelled: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.cancelled = cancelled


def load_workflow() -> dict[str, Any]:
    return json.loads(WORKFLOW_PATH.read_text(encoding="utf-8"))


def example_visual_prompt() -> str:
    workflow = load_workflow()
    node = workflow.get(PROMPT_NODE) or {}
    inputs = node.get("inputs") if isinstance(node, dict) else {}
    value = (inputs or {}).get("value")
    return value if isinstance(value, str) else ""


def comfy_aspect_ratio(orientation: str | None) -> str:
    key = (orientation or "square").strip().lower()
    return VERIFIED_ASPECT_RATIOS.get(key, DEFAULT_ASPECT_RATIO)


def prepare_workflow(
    *,
    visual_prompt: str,
    orientation: str | None = None,
    seed: int | None = None,
) -> dict[str, Any]:
    workflow = copy.deepcopy(load_workflow())
    workflow.setdefault(PROMPT_NODE, {}).setdefault("inputs", {})["value"] = visual_prompt
    workflow.setdefault(RESOLUTION_NODE, {}).setdefault("inputs", {})[
        "aspect_ratio"
    ] = comfy_aspect_ratio(orientation)
    workflow.setdefault(SAMPLER_NODE, {}).setdefault("inputs", {})["seed"] = (
        seed if seed is not None else secrets.randbelow(10**15)
    )
    return workflow


def _history_error(entry: dict[str, Any]) -> str | None:
    status = entry.get("status")
    if not isinstance(status, dict):
        return None
    status_str = str(status.get("status_str") or "").lower()
    detail = None
    messages = status.get("messages") or []
    if isinstance(messages, list):
        for item in messages:
            if not isinstance(item, (list, tuple)) or len(item) < 2:
                continue
            kind, payload = item[0], item[1]
            if str(kind) != "execution_error" or not isinstance(payload, dict):
                continue
            message = payload.get("exception_message") or payload.get("exception_type")
            if message:
                detail = str(message)
                break
    if status_str in {"error", "failed"} or detail:
        return detail or "ComfyUI prompt failed"
    return None


def _first_image(entry: dict[str, Any]) -> dict[str, Any] | None:
    outputs = entry.get("outputs") if isinstance(entry, dict) else None
    if not isinstance(outputs, dict):
        return None
    for node_id, payload in outputs.items():
        if not isinstance(payload, dict):
            continue
        images = payload.get("images") or []
        if images and isinstance(images[0], dict):
            image = dict(images[0])
            image.setdefault("node_id", node_id)
            return image
    return None


class ComfyClient:
    def __init__(
        self,
        settings: Settings | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        base_url: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        settings = settings or load_settings()
        self._poll = settings.comfyui_poll_interval_s
        self._owns_client = client is None
        timeout = float(settings.infographic_timeout_s)
        if client is not None:
            self._client = client
        else:
            self._client = httpx.AsyncClient(
                base_url=base_url or settings.comfyui_base_url,
                transport=transport,
                timeout=timeout,
                trust_env=False,
            )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def submit(self, workflow: dict[str, Any]) -> str:
        try:
            response = await self._client.post("/prompt", json={"prompt": workflow})
        except httpx.RequestError as exc:
            raise ComfyError(f"ComfyUI request failed ({exc})") from exc
        if response.status_code != 200:
            raise ComfyError(
                f"ComfyUI prompt failed ({response.status_code})",
                status_code=response.status_code,
            )
        try:
            body = response.json()
        except Exception as exc:
            raise ComfyError("ComfyUI prompt returned an invalid body") from exc
        prompt_id = body.get("prompt_id") if isinstance(body, dict) else None
        if not isinstance(prompt_id, str) or not prompt_id:
            raise ComfyError("ComfyUI prompt_id missing")
        return prompt_id

    async def fetch_history(self, prompt_id: str) -> dict[str, Any]:
        try:
            response = await self._client.get(f"/history/{prompt_id}")
        except httpx.RequestError as exc:
            raise ComfyError(f"ComfyUI request failed ({exc})") from exc
        if response.status_code != 200:
            raise ComfyError(
                f"ComfyUI history failed ({response.status_code})",
                status_code=response.status_code,
            )
        try:
            body = response.json()
        except Exception as exc:
            raise ComfyError("ComfyUI history returned an invalid body") from exc
        if not isinstance(body, dict):
            raise ComfyError("ComfyUI history returned an invalid body")
        return body

    async def view_image(self, image: dict[str, Any]) -> bytes:
        params = {
            "filename": image.get("filename") or "",
            "subfolder": image.get("subfolder") or "",
            "type": image.get("type") or "output",
        }
        try:
            response = await self._client.get("/view", params=params)
        except httpx.RequestError as exc:
            raise ComfyError(f"ComfyUI request failed ({exc})") from exc
        if response.status_code != 200 or not response.content:
            raise ComfyError(
                f"ComfyUI view failed ({response.status_code})",
                status_code=response.status_code,
            )
        return response.content

    async def interrupt(self) -> None:
        try:
            await self._client.post("/interrupt")
        except httpx.RequestError:
            return

    async def generate_png(
        self,
        workflow: dict[str, Any],
        *,
        timeout_s: int,
        should_cancel: Callable[[], Awaitable[bool]] | None = None,
    ) -> bytes:
        prompt_id = await self.submit(workflow)
        deadline = asyncio.get_running_loop().time() + timeout_s
        try:
            while True:
                if should_cancel is not None and await should_cancel():
                    raise ComfyError("cancelled", cancelled=True)
                history = await self.fetch_history(prompt_id)
                entry = history.get(prompt_id) or history
                if isinstance(entry, dict):
                    error = _history_error(entry)
                    if error:
                        raise ComfyError(error)
                    image = _first_image(entry)
                    if image is not None:
                        return await self.view_image(image)
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise ComfyError(f"timed out after {timeout_s}s")
                await asyncio.sleep(min(self._poll, remaining))
        except (Exception, asyncio.CancelledError):
            try:
                await self.interrupt()
            except Exception:
                pass
            raise
