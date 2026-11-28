"""Deterministic Streamable HTTP client for Belo's official B2B MCP server (https://b2b.belo.app/mcp).

SECURITY & ARCHITECTURAL INVARIANT:
- This client is NEVER exposed to the LLM layer.
- Only deterministic code (`BeloAdapter`, invoked after `RulesEngine` + `StateMachine`) may call
  MCP card tools (`cards:read`, `cards:write`).
- Credentials come strictly from environment variables (`BELO_MCP_ACCESS_TOKEN`) and are never logged.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Optional

import httpx

logger = logging.getLogger(__name__)

BELO_MCP_DEFAULT_URL = "https://b2b.belo.app/mcp"
BELO_OAUTH_RESOURCE_METADATA_URL = "https://b2b.belo.app/.well-known/oauth-protected-resource"
BELO_OAUTH_DEFAULT_ISSUER = "https://bifrost.belo.app"
REQUIRED_GUARD_SCOPES = ("cards:read", "cards:write", "transactions:read")


@dataclass(frozen=True)
class MCPCallResult:
    """Result of a deterministic MCP tool invocation or fallback."""

    synced: bool
    provider: str  # "mcp" | "simulator_fallback"
    tool_name: Optional[str] = None
    detail: str = ""
    raw_response: dict[str, Any] = field(default_factory=dict)


class BeloMCPClient:
    """Streamable HTTP JSON-RPC 2.0 client for Belo's B2B MCP endpoint."""

    def __init__(
        self,
        *,
        mcp_url: str = BELO_MCP_DEFAULT_URL,
        access_token: Optional[str] = None,
        timeout_seconds: float = 10.0,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self.mcp_url = mcp_url.rstrip("/")
        self._access_token = access_token.strip() if access_token and access_token.strip() else None
        self.timeout_seconds = timeout_seconds
        self._transport = transport
        self._cached_tools: Optional[list[dict[str, Any]]] = None

    @property
    def has_token(self) -> bool:
        return self._access_token is not None

    def _headers(self, session_id: Optional[str] = None) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": "BeloSubscriptionGuard/1.0",
        }
        if self._access_token:
            headers["Authorization"] = f"Bearer {self._access_token}"
        if session_id:
            headers["mcp-session-id"] = session_id
        return headers

    @staticmethod
    def _parse_mcp_response(response: httpx.Response) -> dict[str, Any]:
        """Parse either standard JSON or SSE (`data: {...}`) MCP Streamable HTTP responses."""
        content_type = response.headers.get("content-type", "").lower()
        if "text/event-stream" in content_type:
            last_json: dict[str, Any] = {}
            for line in response.text.splitlines():
                stripped = line.strip()
                if stripped.startswith("data:"):
                    payload_str = stripped[len("data:") :].strip()
                    if not payload_str or payload_str == "[DONE]":
                        continue
                    try:
                        parsed = json.loads(payload_str)
                        if isinstance(parsed, dict):
                            last_json = parsed
                    except json.JSONDecodeError:
                        continue
            return last_json
        return response.json()

    async def _initialize_session(self, client: httpx.AsyncClient) -> Optional[str]:
        init_payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "belo-subscription-guard", "version": "1.0.0"},
            },
        }
        resp = await client.post(self.mcp_url, headers=self._headers(), json=init_payload)
        resp.raise_for_status()
        session_id = resp.headers.get("mcp-session-id")

        # Best-effort MCP initialized notification
        try:
            await client.post(
                self.mcp_url,
                headers=self._headers(session_id),
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            )
        except Exception:
            pass
        return session_id

    async def list_tools(self, force_refresh: bool = False) -> list[dict[str, Any]]:
        """Discover available tools on Belo's MCP server via `initialize` + `tools/list`."""
        if not self.has_token:
            return []
        if self._cached_tools is not None and not force_refresh:
            return list(self._cached_tools)

        async with httpx.AsyncClient(
            timeout=self.timeout_seconds,
            transport=self._transport,
        ) as client:
            session_id = await self._initialize_session(client)
            resp = await client.post(
                self.mcp_url,
                headers=self._headers(session_id),
                json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            )
            resp.raise_for_status()
            data = self._parse_mcp_response(resp)
            tools = data.get("result", {}).get("tools", [])
            if isinstance(tools, list):
                self._cached_tools = tools
                return list(tools)
            return []

    @staticmethod
    def _match_card_tool(tools: list[dict[str, Any]], action: str) -> Optional[str]:
        """Deterministically match a Belo MCP card tool by name for freeze/unfreeze actions."""
        if action == "freeze":
            preferred = ("freeze_card", "card_freeze", "cards_freeze", "card.freeze", "card.manage")
            keywords = ("freeze", "block", "lock", "manage")
        else:
            preferred = ("unfreeze_card", "card_unfreeze", "cards_unfreeze", "card.unfreeze", "card.manage")
            keywords = ("unfreeze", "activate", "unlock", "manage")

        names = [str(t.get("name", "")) for t in tools if isinstance(t, dict) and t.get("name")]
        lower_map = {n.lower(): n for n in names}

        for candidate in preferred:
            if candidate in lower_map:
                return lower_map[candidate]

        for name in names:
            lname = name.lower()
            if "card" in lname and any(kw in lname for kw in keywords):
                return name
        return None

    async def sync_card_action(
        self,
        *,
        card_id: str,
        action: str,  # "freeze" | "unfreeze"
        reason: str,
    ) -> MCPCallResult:
        """Invoke Belo MCP card freeze/unfreeze deterministically, falling back safely on error."""
        if not self.has_token:
            return MCPCallResult(
                synced=False,
                provider="simulator_fallback",
                detail="BELO_MCP_ACCESS_TOKEN not configured; executed in local simulator.",
            )

        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds,
                transport=self._transport,
            ) as client:
                session_id = await self._initialize_session(client)
                list_resp = await client.post(
                    self.mcp_url,
                    headers=self._headers(session_id),
                    json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                )
                list_resp.raise_for_status()
                tools = self._parse_mcp_response(list_resp).get("result", {}).get("tools", [])
                tool_name = self._match_card_tool(tools if isinstance(tools, list) else [], action)
                if not tool_name:
                    return MCPCallResult(
                        synced=False,
                        provider="simulator_fallback",
                        detail=f"No matching Belo MCP tool discovered for card action '{action}'.",
                    )

                call_payload = {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": tool_name,
                        "arguments": {
                            "card_id": card_id,
                            "action": action,
                            "status": "FROZEN" if action == "freeze" else "ACTIVE",
                            "reason": reason,
                        },
                    },
                }
                call_resp = await client.post(
                    self.mcp_url,
                    headers=self._headers(session_id),
                    json=call_payload,
                )
                call_resp.raise_for_status()
                parsed = self._parse_mcp_response(call_resp)
                if "error" in parsed:
                    return MCPCallResult(
                        synced=False,
                        provider="simulator_fallback",
                        tool_name=tool_name,
                        detail=f"Belo MCP returned error: {parsed['error']}",
                        raw_response=parsed,
                    )

                return MCPCallResult(
                    synced=True,
                    provider="mcp",
                    tool_name=tool_name,
                    detail=f"Belo MCP tool '{tool_name}' executed deterministically.",
                    raw_response=parsed.get("result", {}),
                )
        except Exception as exc:
            logger.warning("Belo MCP card sync failed (%s); keeping local simulator state: %s", action, exc)
            return MCPCallResult(
                synced=False,
                provider="simulator_fallback",
                detail=f"Belo MCP unavailable ({exc}); state persisted in local simulator.",
            )

    def get_status_summary(self, active_provider: str) -> dict[str, Any]:
        """Return safe status metadata (never exposes secrets or tokens)."""
        return {
            "mcp_url": self.mcp_url,
            "oauth_resource_metadata_url": BELO_OAUTH_RESOURCE_METADATA_URL,
            "oauth_authorization_server": BELO_OAUTH_DEFAULT_ISSUER,
            "required_scopes": list(REQUIRED_GUARD_SCOPES),
            "token_configured": self.has_token,
            "card_provider_active": active_provider,
            "execution_boundary": "DETERMINISTIC_CODE_ONLY",
        }
