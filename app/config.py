"""Runtime configuration for Relay, read from the environment."""
from __future__ import annotations

import os
from dataclasses import dataclass


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    """Everything the runtime needs, resolved once at startup."""

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.1-flash-lite"
    llm_timeout: float = 30.0
    llm_max_retries: int = 3
    max_steps: int = 10
    meko_api_key: str = ""
    meko_datapack_id: str = ""
    meko_mcp_url: str = "https://mcp.mekodata.ai/mcp"
    max_fetches: int = 6
    http_timeout: float = 10.0
    max_bytes: int = 200_000
    allowed_domains: tuple[str, ...] = ()
    db_path: str = "relay.db"
    offline: bool = False
    pace_seconds: float = 1.5

    @property
    def llm_ready(self) -> bool:
        return bool(self.gemini_api_key) and not self.offline


def load_settings() -> Settings:
    """Build settings from the process environment."""
    domains = tuple(
        d.strip().lower()
        for d in os.getenv("RELAY_ALLOWED_DOMAINS", "").split(",")
        if d.strip()
    )
    return Settings(
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("RELAY_MODEL", "gemini-3.1-flash-lite").strip(),
        llm_timeout=_float("RELAY_LLM_TIMEOUT", 30.0),
        llm_max_retries=_int("RELAY_LLM_RETRIES", 3),
        max_steps=_int("RELAY_MAX_STEPS", 10),
        max_fetches=_int("RELAY_MAX_FETCHES", 6),
        http_timeout=_float("RELAY_HTTP_TIMEOUT", 10.0),
        max_bytes=_int("RELAY_MAX_BYTES", 200_000),
        allowed_domains=domains,
        db_path=os.getenv("RELAY_DB", "relay.db"),
        offline=os.getenv("RELAY_OFFLINE", "").lower() in {"1", "true", "yes"},
        pace_seconds=_float("RELAY_PACE", 1.5),
        meko_api_key=os.getenv("MEKO_API_KEY", "").strip(),
        meko_datapack_id=os.getenv("MEKO_DATAPACK_ID", "").strip(),
        meko_mcp_url=os.getenv("MEKO_MCP_URL", "https://mcp.mekodata.ai/mcp").strip(),
    )
