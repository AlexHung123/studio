import asyncio

import httpx
import pytest

from studio.comfyui import ComfyClient, ComfyError, prepare_workflow
from tests.conftest import FakeComfy


def _client(fake: FakeComfy) -> ComfyClient:
    return ComfyClient(
        transport=httpx.ASGITransport(app=fake.app),
        base_url="http://comfy",
    )


def test_generate_png_raises_on_history_error():
    fake = FakeComfy()
    fake.history_error = "CUDA out of memory"
    workflow = prepare_workflow(visual_prompt="x")

    async def run():
        comfy = _client(fake)
        try:
            await comfy.generate_png(workflow, timeout_s=5)
        finally:
            await comfy.aclose()

    with pytest.raises(ComfyError, match="CUDA out of memory"):
        asyncio.run(run())


def test_generate_png_interrupts_on_timeout(monkeypatch):
    monkeypatch.setenv("COMFYUI_POLL_INTERVAL_S", "0.01")
    fake = FakeComfy()
    fake.never_complete = True
    workflow = prepare_workflow(visual_prompt="x")

    async def run():
        comfy = _client(fake)
        try:
            await comfy.generate_png(workflow, timeout_s=0)
        finally:
            await comfy.aclose()

    with pytest.raises(ComfyError, match="timed out"):
        asyncio.run(run())
    assert fake.interrupts


def test_generate_png_interrupts_on_cancel():
    fake = FakeComfy()
    fake.never_complete = True
    workflow = prepare_workflow(visual_prompt="x")

    async def should_cancel():
        return True

    async def run():
        comfy = _client(fake)
        try:
            await comfy.generate_png(
                workflow, timeout_s=5, should_cancel=should_cancel
            )
        finally:
            await comfy.aclose()

    with pytest.raises(ComfyError) as caught:
        asyncio.run(run())
    assert caught.value.cancelled
    assert fake.interrupts
