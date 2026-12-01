"""Environment-backed Studio settings (spec §5.4)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_BIND_HOST = "127.0.0.1"
DEFAULT_BIND_PORT = 8788
DEFAULT_DATA_DIR = Path.home() / "studio-data"
DEFAULT_DOCHUB_BASE_URL = "http://127.0.0.1:8787"
DEFAULT_DOCHUB_TIMEOUT_MS = 60_000
DEFAULT_DOCHUB_UPLOAD_TIMEOUT_MS = 120_000
DEFAULT_LLM_BASE_URL = "http://127.0.0.1:8003/v1"
DEFAULT_LLM_MODEL = "Qwen3.8-Flash-Next-oQ4e-mtp"
DEFAULT_LLM_TEMPERATURE = 0.3
DEFAULT_LLM_MAX_TOKENS = 8192
DEFAULT_HTML_POSTER_TIMEOUT_S = 180
DEFAULT_INFOGRAPHIC_TIMEOUT_S = 600
DEFAULT_COMFYUI_BASE_URL = "http://127.0.0.1:8188"
DEFAULT_COMFYUI_POLL_INTERVAL_S = 1.0


def _env(name: str, default: str) -> str:
    value = os.environ.get(name)
    if value is None or value == "":
        return default
    return value


def _env_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    if value is None or value == "":
        return default
    return int(value)


def _data_dir() -> Path:
    raw = os.environ.get("STUDIO_DATA")
    if raw is None or raw == "":
        return DEFAULT_DATA_DIR
    return Path(raw).expanduser()


@dataclass(frozen=True)
class Settings:
    bind_host: str
    bind_port: int
    data_dir: Path
    dochub_base_url: str
    dochub_timeout_ms: int
    dochub_upload_timeout_ms: int
    llm_base_url: str
    llm_model: str
    llm_api_key: str
    llm_temperature: float
    llm_max_tokens: int
    html_poster_timeout_s: int
    infographic_timeout_s: int
    comfyui_base_url: str
    comfyui_poll_interval_s: float

    @property
    def sqlite_path(self) -> Path:
        return self.data_dir / "studio.sqlite"

    @property
    def bind(self) -> str:
        return f"{self.bind_host}:{self.bind_port}"


def load_settings() -> Settings:
    return Settings(
        bind_host=_env("STUDIO_BIND", DEFAULT_BIND_HOST),
        bind_port=DEFAULT_BIND_PORT,
        data_dir=_data_dir(),
        dochub_base_url=_env("DOCHUB_BASE_URL", DEFAULT_DOCHUB_BASE_URL),
        dochub_timeout_ms=_env_int("DOCHUB_TIMEOUT_MS", DEFAULT_DOCHUB_TIMEOUT_MS),
        dochub_upload_timeout_ms=_env_int(
            "DOCHUB_UPLOAD_TIMEOUT_MS", DEFAULT_DOCHUB_UPLOAD_TIMEOUT_MS
        ),
        llm_base_url=_env("STUDIO_LLM_BASE_URL", DEFAULT_LLM_BASE_URL),
        llm_model=_env("STUDIO_LLM_MODEL", DEFAULT_LLM_MODEL),
        llm_api_key=_env("STUDIO_LLM_API_KEY", ""),
        llm_temperature=float(_env("STUDIO_LLM_TEMPERATURE", str(DEFAULT_LLM_TEMPERATURE))),
        llm_max_tokens=_env_int("STUDIO_LLM_MAX_TOKENS", DEFAULT_LLM_MAX_TOKENS),
        html_poster_timeout_s=_env_int(
            "STUDIO_HTML_POSTER_TIMEOUT_S", DEFAULT_HTML_POSTER_TIMEOUT_S
        ),
        infographic_timeout_s=_env_int(
            "STUDIO_INFOGRAPHIC_TIMEOUT_S", DEFAULT_INFOGRAPHIC_TIMEOUT_S
        ),
        comfyui_base_url=_env("COMFYUI_BASE_URL", DEFAULT_COMFYUI_BASE_URL),
        comfyui_poll_interval_s=float(
            _env("COMFYUI_POLL_INTERVAL_S", str(DEFAULT_COMFYUI_POLL_INTERVAL_S))
        ),
    )
