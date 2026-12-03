"""Dochub HTTP client (loopback). Tests inject an ASGI transport; no live calls required."""

from __future__ import annotations

from typing import Any

import httpx

from studio.config import Settings, load_settings


class DochubError(Exception):
    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class DochubClient:
    def __init__(
        self,
        settings: Settings | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        base_url: str | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        settings = settings or load_settings()
        self._timeout = settings.dochub_timeout_ms / 1000
        self._upload_timeout = settings.dochub_upload_timeout_ms / 1000
        self._owns_client = client is None
        if client is not None:
            self._client = client
        else:
            self._client = httpx.AsyncClient(
                base_url=base_url or settings.dochub_base_url,
                transport=transport,
                timeout=self._timeout,
                # HTTP_PROXY must not intercept 127.0.0.1 (UAT pack saw ZERO_SOURCES).
                trust_env=False,
            )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def upload_file(
        self,
        user_id: str,
        *,
        file_bytes: bytes,
        filename: str,
        markdown: str,
        relative_path: str,
        library: str = "private",
        content_type: str = "text/html",
    ) -> dict[str, Any]:
        stem = filename.rsplit(".", 1)[0] if "." in filename else filename
        files = {
            "file": (filename, file_bytes, content_type),
            "markdown": (f"{stem}.md", markdown.encode("utf-8"), "text/markdown"),
        }
        data = {"relative_path": relative_path, "library": library}
        try:
            response = await self._client.post(
                "/v1/files",
                files=files,
                data=data,
                headers={"X-User-Id": user_id},
                timeout=self._upload_timeout,
            )
        except httpx.RequestError as exc:
            raise DochubError(f"Dochub request failed ({exc})") from exc
        if response.status_code != 202:
            raise DochubError(
                f"Dochub upload failed ({response.status_code})",
                status_code=response.status_code,
            )
        try:
            body = response.json()
        except Exception as exc:
            raise DochubError("Dochub upload returned an invalid body") from exc
        if not isinstance(body, dict) or not isinstance(body.get("file"), dict):
            raise DochubError("Dochub upload returned an invalid body")
        return body

    async def get_file_content(
        self, user_id: str, file_id: str, *, tree: str = "inbox"
    ) -> bytes:
        try:
            response = await self._client.get(
                f"/v1/files/{file_id}/content",
                params={"tree": tree},
                headers={"X-User-Id": user_id},
            )
        except httpx.RequestError as exc:
            raise DochubError(f"Dochub request failed ({exc})") from exc
        if response.status_code != 200:
            raise DochubError(
                f"Dochub content failed ({response.status_code})",
                status_code=response.status_code,
            )
        return response.content


    async def delete_folder(
        self, user_id: str, *, path: str, library: str = "private"
    ) -> None:
        try:
            response = await self._client.post(
                "/v1/folders/delete",
                json={"path": path, "library": library},
                headers={"X-User-Id": user_id},
            )
        except httpx.RequestError as exc:
            raise DochubError(f"Dochub request failed ({exc})") from exc
        if response.status_code >= 400:
            raise DochubError(
                f"Dochub folder delete failed ({response.status_code})",
                status_code=response.status_code,
            )


    async def get_tree(
        self, user_id: str, *, library: str, path: str = ""
    ) -> dict[str, Any]:
        params: dict[str, str] = {"library": library}
        if path:
            params["path"] = path
        try:
            response = await self._client.get(
                "/v1/tree",
                params=params,
                headers={"X-User-Id": user_id},
            )
        except httpx.RequestError as exc:
            raise DochubError(f"Dochub request failed ({exc})") from exc
        if response.status_code != 200:
            raise DochubError(
                f"Dochub tree failed ({response.status_code})",
                status_code=response.status_code,
            )
        try:
            body = response.json()
        except Exception as exc:
            raise DochubError("Dochub tree returned an invalid body") from exc
        if not isinstance(body, dict):
            raise DochubError("Dochub tree returned an invalid body")
        return body

    async def get_document(
        self,
        user_id: str,
        *,
        path: str,
        library: str,
        max_bytes: int = 8192,
        line_numbers: bool = False,
    ) -> dict[str, Any]:
        params = {
            "path": path,
            "library": library,
            "max_bytes": str(max_bytes),
            "line_numbers": "1" if line_numbers else "0",
        }
        try:
            response = await self._client.get(
                "/v1/documents",
                params=params,
                headers={"X-User-Id": user_id},
            )
        except httpx.RequestError as exc:
            raise DochubError(f"Dochub request failed ({exc})") from exc
        if response.status_code != 200:
            raise DochubError(
                f"Dochub document failed ({response.status_code})",
                status_code=response.status_code,
            )
        try:
            body = response.json()
        except Exception as exc:
            raise DochubError("Dochub document returned an invalid body") from exc
        if not isinstance(body, dict):
            raise DochubError("Dochub document returned an invalid body")
        return body
