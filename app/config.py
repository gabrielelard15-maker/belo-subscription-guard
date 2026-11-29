"""Centralized configuration loaded from environment variables (zero hardcoded secrets)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    """Application settings with safe defaults for offline/online hackathon demos."""

    app_name: str = "Guardia de Suscripciones y Cobros Raros en Tarjeta"
    app_version: str = "1.0.0"
    database_path: str = "data/belo_guard.db"

    # Timing & expiration
    default_ttl_seconds: int = 900  # 15 minutes
    expiration_poll_interval_seconds: int = 5
    merchant_verification_freshness_days: int = 30

    # Belo reference price API
    belo_price_api_url: str = "https://api.belo.app/public/price"
    belo_price_mode: str = "live"  # "live" | "fallback"
    belo_price_cache_ttl_seconds: int = 60
    belo_http_timeout_seconds: float = 5.0

    # Belo B2B MCP connector (deterministic card execution; falls back to simulator without token)
    belo_card_provider: str = "auto"  # "auto" | "simulator" | "mcp"
    belo_mcp_url: str = "https://b2b.belo.app/mcp"
    belo_mcp_access_token: str | None = None
    belo_mcp_timeout_seconds: float = 10.0

    # Belo B2B MCP connector (deterministic card execution; falls back to simulator without token)
    belo_card_provider: str = "auto"  # "auto" | "simulator" | "mcp"
    belo_mcp_url: str = "https://b2b.belo.app/mcp"
    belo_mcp_access_token: str | None = None
    belo_mcp_timeout_seconds: float = 10.0

    # Deterministic risk thresholds (USD normalized, Decimal only)
    critical_unknown_amount_usd: Decimal = Decimal("150.00")
    critical_amount_jump_pct: Decimal = Decimal("200.0")
    rule_update_headroom_multiplier: Decimal = Decimal("1.15")

    # Web verification
    web_verifier_mode: str = "hybrid"  # "hybrid" | "mock" | "live"
    tavily_api_key: str | None = None
    web_http_timeout_seconds: float = 5.0
    max_web_snippet_chars: int = 2500

    # LLM Investigator Agent (READ-ONLY tools only; NEVER executes financial writes)
    llm_provider: str = "auto"  # "auto" | "gemini" | "openai" | "anthropic" | "ollama" | "offline"
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-2.5-flash-lite"
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str = "https://api.openai.com/v1"
    anthropic_api_key: str | None = None
    anthropic_model: str = "claude-3-5-haiku-latest"
    ollama_base_url: str | None = None
    ollama_model: str = "llama3.2"
    llm_timeout_seconds: float = 12.0
    agent_max_tool_steps: int = 4


def load_settings() -> Settings:
    """Build immutable Settings instance from current environment variables."""
    return Settings(
        database_path=os.getenv("DATABASE_PATH", "data/belo_guard.db"),
        default_ttl_seconds=int(os.getenv("DEFAULT_TTL_SECONDS", "900")),
        expiration_poll_interval_seconds=int(os.getenv("EXPIRATION_POLL_INTERVAL_SECONDS", "5")),
        merchant_verification_freshness_days=int(
            os.getenv("MERCHANT_VERIFICATION_FRESHNESS_DAYS", "30")
        ),
        belo_price_api_url=os.getenv("BELO_PRICE_API_URL", "https://api.belo.app/public/price"),
        belo_price_mode=os.getenv("BELO_PRICE_MODE", "live").strip().lower(),
        belo_price_cache_ttl_seconds=int(os.getenv("BELO_PRICE_CACHE_TTL_SECONDS", "60")),
        belo_http_timeout_seconds=float(os.getenv("BELO_HTTP_TIMEOUT_SECONDS", "5.0")),
        belo_card_provider=os.getenv("BELO_CARD_PROVIDER", "auto").strip().lower(),
        belo_mcp_url=os.getenv("BELO_MCP_URL", "https://b2b.belo.app/mcp").strip(),
        belo_mcp_access_token=os.getenv("BELO_MCP_ACCESS_TOKEN") or None,
        belo_mcp_timeout_seconds=float(os.getenv("BELO_MCP_TIMEOUT_SECONDS", "10.0")),
        critical_unknown_amount_usd=Decimal(os.getenv("CRITICAL_UNKNOWN_AMOUNT_USD", "150.00")),
        critical_amount_jump_pct=Decimal(os.getenv("CRITICAL_AMOUNT_JUMP_PCT", "200.0")),
        rule_update_headroom_multiplier=Decimal(
            os.getenv("RULE_UPDATE_HEADROOM_MULTIPLIER", "1.15")
        ),
        web_verifier_mode=os.getenv("WEB_VERIFIER_MODE", "hybrid").strip().lower(),
        tavily_api_key=os.getenv("TAVILY_API_KEY") or None,
        web_http_timeout_seconds=float(os.getenv("WEB_HTTP_TIMEOUT_SECONDS", "5.0")),
        max_web_snippet_chars=int(os.getenv("MAX_WEB_SNIPPET_CHARS", "2500")),
        llm_provider=os.getenv("LLM_PROVIDER", "auto").strip().lower(),
        gemini_api_key=os.getenv("GEMINI_API_KEY") or None,
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash-lite"),
        openai_api_key=os.getenv("OPENAI_API_KEY") or None,
        openai_model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
        openai_base_url=os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY") or None,
        anthropic_model=os.getenv("ANTHROPIC_MODEL", "claude-3-5-haiku-latest"),
        ollama_base_url=os.getenv("OLLAMA_BASE_URL") or None,
        ollama_model=os.getenv("OLLAMA_MODEL", "llama3.2"),
        llm_timeout_seconds=float(os.getenv("LLM_TIMEOUT_SECONDS", "12.0")),
        agent_max_tool_steps=int(os.getenv("AGENT_MAX_TOOL_STEPS", "4")),
    )


def ensure_parent_dir(file_path: str) -> None:
    """Ensure the parent directory exists for a local database file."""
    if file_path == ":memory:":
        return
    Path(file_path).parent.mkdir(parents=True, exist_ok=True)
