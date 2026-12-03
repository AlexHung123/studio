import asyncio

import httpx
import pytest

from studio.comfyui import ComfyClient, ComfyError
from studio.dochub import DochubClient, DochubError
from studio.llm import LlmClient, LlmError


class BoomTransport(httpx.AsyncBaseTransport):
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")


def test_llm_connect_error_is_llm_error():
    async def run():
        llm = LlmClient(transport=BoomTransport(), base_url="http://llm/v1")
        try:
            await llm.chat_completions([{"role": "user", "content": "hi"}])
        finally:
            await llm.aclose()

    with pytest.raises(LlmError):
        asyncio.run(run())


def test_dochub_connect_error_is_dochub_error():
    async def run():
        dochub = DochubClient(transport=BoomTransport(), base_url="http://dochub")
        try:
            await dochub.get_tree("1", library="private")
        finally:
            await dochub.aclose()

    with pytest.raises(DochubError):
        asyncio.run(run())


def test_comfy_connect_error_is_comfy_error():
    async def run():
        comfy = ComfyClient(transport=BoomTransport(), base_url="http://comfy")
        try:
            await comfy.submit({"9": {}})
        finally:
            await comfy.aclose()

    with pytest.raises(ComfyError):
        asyncio.run(run())


def test_loopback_clients_ignore_http_proxy_env():
    """httpx trust_env would send 127.0.0.1 through HTTP_PROXY and drop Dochub."""

    async def run():
        dochub = DochubClient(base_url="http://dochub")
        llm = LlmClient(base_url="http://llm/v1")
        comfy = ComfyClient(base_url="http://comfy")
        try:
            assert dochub._client.trust_env is False
            assert llm._client.trust_env is False
            assert comfy._client.trust_env is False
        finally:
            await dochub.aclose()
            await llm.aclose()
            await comfy.aclose()

    asyncio.run(run())
