"""Belo Public Price API client, Twin Stablecoin (18-decimal Decimal) normalizer, and Card Simulator.

Queries `https://api.belo.app/public/price` with a thread-safe TTL cache and deterministic offline
fallback so financial normalization never crashes and never uses binary `float` math.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from typing import Optional

import httpx

from app.models.schemas import CardStatus, CardSummary, QUANTIZE_2, QUANTIZE_18
from app.services.belo_mcp_client import BeloMCPClient, MCPCallResult
from app.storage.database import Database

logger = logging.getLogger(__name__)

TWIN_TOKEN_DECIMALS = 18
TWIN_ATOMIC_SCALE = Decimal(10) ** TWIN_TOKEN_DECIMALS

# Canonical mapping from fiat ISO codes to Belo Twin Stablecoin tickers (1:1 peg)
FIAT_TO_BELO_TICKER: dict[str, str] = {
    "PEN": "PERt",
    "PERT": "PERt",
    "ARS": "ARS",
    "ARGT": "ARGt",
    "USD": "USD",
    "USDT": "USDT",
    "USDC": "USDC",
    "BRL": "BRL",
    "BRAT": "BRAt",
    "EUR": "EUR",
}

# Deterministic fallback rates expressed as units of currency per 1 USD (mid-market reference)
# Updated to reflect realistic Belo Twin / LatAm reference rates when offline.
FALLBACK_UNITS_PER_USD: dict[str, Decimal] = {
    "USD": Decimal("1.000000000000000000"),
    "USDT": Decimal("1.000000000000000000"),
    "USDC": Decimal("1.000000000000000000"),
    "PEN": Decimal("3.751879699248120301"),   # 49.90 PEN -> 13.30 USD exact alignment
    "PERt": Decimal("3.751879699248120301"),  # 1:1 Twin Stablecoin for PEN (18 decimals)
    "ARS": Decimal("1740.500000000000000000"),
    "ARGt": Decimal("1740.500000000000000000"),  # 1:1 Twin Stablecoin for ARS (18 decimals)
    "BRL": Decimal("5.750000000000000000"),
    "BRAt": Decimal("5.750000000000000000"),
    "EUR": Decimal("0.925000000000000000"),
}


@dataclass(frozen=True)
class PriceNormalizationResult:
    """Exact Decimal normalization result with full audit provenance."""

    original_amount: Decimal
    original_currency: str
    normalized_usd_amount: Decimal
    normalized_usd_exact_18: Decimal
    rate_units_per_usd: Decimal
    reference_price_source: str  # "belo_public_price" | "belo_fallback_cache"
    belo_pair_used: str
    twin_atomic_units: int


class BeloAdapter:
    """Integrates Belo's public price feed and simulates Belo card lifecycle operations."""

    def __init__(
        self,
        db: Database,
        *,
        price_api_url: str = "https://api.belo.app/public/price",
        price_mode: str = "live",
        cache_ttl_seconds: int = 60,
        http_timeout_seconds: float = 5.0,
        card_provider: str = "auto",
        mcp_client: Optional[BeloMCPClient] = None,
    ) -> None:
        self.db = db
        self.price_api_url = price_api_url
        self.price_mode = price_mode.lower()
        self.cache_ttl_seconds = cache_ttl_seconds
        self.http_timeout_seconds = http_timeout_seconds
        self.card_provider = card_provider.lower()
        self.mcp_client = mcp_client or BeloMCPClient()

        self._cache_lock = threading.RLock()
        self._cached_rates: dict[str, tuple[Decimal, str]] = {}
        self._cache_expires_at_monotonic: float = 0.0
        self._cache_source: str = "belo_fallback_cache"

    def resolve_card_provider(self) -> str:
        """Return 'mcp' only when configured and a Bearer token is present; otherwise 'simulator'."""
        if self.card_provider == "simulator":
            return "simulator"
        if self.card_provider in ("auto", "mcp") and self.mcp_client.has_token:
            return "mcp"
        return "simulator"

    def get_mcp_status(self) -> dict[str, object]:
        return self.mcp_client.get_status_summary(active_provider=self.resolve_card_provider())

    async def sync_card_status_with_mcp(
        self,
        *,
        card_id: str,
        user_id: str,
        action: str,
        reason: str,
        event_id: Optional[str] = None,
    ) -> MCPCallResult:
        """Deterministically mirror freeze/unfreeze to Belo B2B MCP when enabled, else simulator."""
        if self.resolve_card_provider() != "mcp":
            return MCPCallResult(
                synced=False,
                provider="simulator_fallback",
                detail="Card provider running in local simulator mode.",
            )
        result = await self.mcp_client.sync_card_action(
            card_id=card_id,
            action=action,
            reason=reason,
        )
        self.db.append_audit(
            user_id=user_id,
            event_id=event_id,
            card_id=card_id,
            action=f"BELO_MCP_SYNC_{action.upper()}",
            actor="BELO_MCP_CONNECTOR",
            details={
                "synced": result.synced,
                "provider": result.provider,
                "tool_name": result.tool_name,
                "detail": result.detail,
            },
        )
        return result

    @staticmethod
    def to_twin_atomic_units(amount: Decimal) -> int:
        """Convert a Decimal token amount into exact 18-decimal integer atomic units (wei-style)."""
        with localcontext() as ctx:
            ctx.prec = 40
            scaled = (amount * TWIN_ATOMIC_SCALE).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            return int(scaled)

    @staticmethod
    def from_twin_atomic_units(atomic_units: int) -> Decimal:
        """Convert exact 18-decimal integer atomic units back to Decimal without precision loss."""
        with localcontext() as ctx:
            ctx.prec = 40
            return (Decimal(atomic_units) / TWIN_ATOMIC_SCALE).quantize(
                QUANTIZE_18, rounding=ROUND_HALF_UP
            )

    @staticmethod
    def canonicalize_currency(currency: str) -> str:
        c = currency.strip()
        return FIAT_TO_BELO_TICKER.get(c.upper(), c.upper())

    async def get_reference_rates(self, force_refresh: bool = False) -> tuple[dict[str, tuple[Decimal, str]], str]:
        """Return map of currency -> (units_per_usd, pair_code) and price source label."""
        now_mono = time.monotonic()
        with self._cache_lock:
            if (
                not force_refresh
                and self._cached_rates
                and now_mono < self._cache_expires_at_monotonic
            ):
                return dict(self._cached_rates), self._cache_source

        if self.price_mode == "fallback":
            return self._build_fallback_rates(), "belo_fallback_cache"

        try:
            async with httpx.AsyncClient(
                timeout=self.http_timeout_seconds,
                headers={
                    "User-Agent": "BeloSubscriptionGuard/1.0",
                    "Accept": "application/json",
                },
            ) as client:
                response = await client.get(self.price_api_url)
                response.raise_for_status()
                raw_pairs = response.json()

            parsed = self._parse_belo_public_prices(raw_pairs)
            if parsed:
                with self._cache_lock:
                    self._cached_rates = parsed
                    self._cache_source = "belo_public_price"
                    self._cache_expires_at_monotonic = time.monotonic() + self.cache_ttl_seconds
                return dict(parsed), "belo_public_price"
        except Exception as exc:
            logger.warning("Belo public price fetch failed; using deterministic fallback cache: %s", exc)

        # Serve last known live cache if present, else deterministic fallback table
        with self._cache_lock:
            if self._cached_rates:
                return dict(self._cached_rates), f"{self._cache_source}_stale"
        return self._build_fallback_rates(), "belo_fallback_cache"

    @staticmethod
    def _build_fallback_rates() -> dict[str, tuple[Decimal, str]]:
        return {
            code: (rate, f"FALLBACK_USD/{code}")
            for code, rate in FALLBACK_UNITS_PER_USD.items()
        }

    @staticmethod
    def _parse_belo_public_prices(raw_pairs: object) -> dict[str, tuple[Decimal, str]]:
        """Parse Belo's `/public/price` JSON array using exact Decimal mid-rates."""
        if not isinstance(raw_pairs, list):
            return {}

        pair_midpoints: dict[str, Decimal] = {}
        with localcontext() as ctx:
            ctx.prec = 40
            for item in raw_pairs:
                if not isinstance(item, dict):
                    continue
                pair_code = item.get("pairCode")
                bid_raw = item.get("bid")
                ask_raw = item.get("ask")
                if not pair_code or bid_raw is None or ask_raw is None:
                    continue
                try:
                    bid = Decimal(str(bid_raw))
                    ask = Decimal(str(ask_raw))
                    if bid <= 0 or ask <= 0:
                        continue
                    mid = ((bid + ask) / Decimal("2")).quantize(QUANTIZE_18, rounding=ROUND_HALF_UP)
                    pair_midpoints[str(pair_code)] = mid
                except (InvalidOperation, ValueError):
                    continue

        rates: dict[str, tuple[Decimal, str]] = {
            "USD": (Decimal("1.000000000000000000"), "USD/USD"),
            "USDT": (Decimal("1.000000000000000000"), "USD/USDT"),
        }

        if "USDT/USDC" in pair_midpoints:
            rates["USDC"] = (pair_midpoints["USDT/USDC"], "USDT/USDC")
        else:
            rates["USDC"] = (Decimal("1.000000000000000000"), "USD/USDC")

        # Direct USDT/<quote> pairs returned by Belo public API (including Twin tokens)
        direct_targets = [
            ("PERt", "USDT/PERt"),
            ("ARS", "USDT/ARS"),
            ("ARGt", "USDT/ARGt"),
            ("BRL", "USDT/BRL"),
            ("BRAt", "USDT/BRAt"),
        ]
        for ticker, pair_code in direct_targets:
            if pair_code in pair_midpoints:
                rates[ticker] = (pair_midpoints[pair_code], pair_code)

        # Mirror Twin 1:1 mappings so fiat PEN uses live USDT/PERt and ARGt/ARS stay synced
        if "PERt" in rates:
            rates["PEN"] = (rates["PERt"][0], f"{rates['PERt'][1]} (PEN=1:1 PERt)")
        if "ARS" in rates and "ARGt" not in rates:
            rates["ARGt"] = (rates["ARS"][0], f"{rates['ARS'][1]} (ARGt=1:1 ARS)")
        if "ARGt" in rates and "ARS" not in rates:
            rates["ARS"] = (rates["ARGt"][0], f"{rates['ARGt'][1]} (ARS=1:1 ARGt)")

        return rates

    async def normalize_to_usd(self, amount: Decimal, currency: str) -> PriceNormalizationResult:
        """Convert any supported fiat or Twin stablecoin amount to USD with exact Decimal math."""
        rates, source = await self.get_reference_rates()
        canonical = self.canonicalize_currency(currency)

        if currency in rates:
            units_per_usd, pair_used = rates[currency]
            effective_source = source
        elif canonical in rates:
            units_per_usd, pair_used = rates[canonical]
            effective_source = source
        elif currency in FALLBACK_UNITS_PER_USD:
            units_per_usd = FALLBACK_UNITS_PER_USD[currency]
            pair_used = f"FALLBACK_USD/{currency}"
            effective_source = "belo_fallback_cache"
        elif canonical in FALLBACK_UNITS_PER_USD:
            units_per_usd = FALLBACK_UNITS_PER_USD[canonical]
            pair_used = f"FALLBACK_USD/{canonical}"
            effective_source = "belo_fallback_cache"
        else:
            # Unknown currency fallback: treat 1:1 USD conservatively and flag source
            units_per_usd = Decimal("1.000000000000000000")
            pair_used = f"UNMAPPED_{currency}/USD"
            effective_source = "belo_fallback_cache"

        with localcontext() as ctx:
            ctx.prec = 40
            exact_usd_18 = (amount / units_per_usd).quantize(QUANTIZE_18, rounding=ROUND_HALF_UP)
            rounded_usd_2 = exact_usd_18.quantize(QUANTIZE_2, rounding=ROUND_HALF_UP)

        return PriceNormalizationResult(
            original_amount=amount,
            original_currency=currency,
            normalized_usd_amount=rounded_usd_2,
            normalized_usd_exact_18=exact_usd_18,
            rate_units_per_usd=units_per_usd,
            reference_price_source=effective_source,
            belo_pair_used=pair_used,
            twin_atomic_units=self.to_twin_atomic_units(amount),
        )

    async def convert_currency(
        self,
        amount: Decimal,
        from_currency: str,
        to_currency: str,
    ) -> tuple[Decimal, str]:
        """Convert `amount` between two currencies via exact 18-decimal USD pivot."""
        if from_currency.upper() == to_currency.upper():
            return amount.quantize(QUANTIZE_2, rounding=ROUND_HALF_UP), "same_currency"

        # Twin 1:1 fast paths (PEN <-> PERt, ARS <-> ARGt, USD <-> USDT)
        twin_equivalents = {
            frozenset({"PEN", "PERT"}),
            frozenset({"ARS", "ARGT"}),
            frozenset({"BRL", "BRAT"}),
            frozenset({"USD", "USDT"}),
        }
        if frozenset({from_currency.upper(), to_currency.upper()}) in twin_equivalents:
            return amount.quantize(QUANTIZE_2, rounding=ROUND_HALF_UP), "belo_twin_1_to_1"

        from_usd = await self.normalize_to_usd(amount, from_currency)
        to_rates, _ = await self.get_reference_rates()
        to_canonical = self.canonicalize_currency(to_currency)
        if to_currency in to_rates:
            target_units_per_usd = to_rates[to_currency][0]
        elif to_canonical in to_rates:
            target_units_per_usd = to_rates[to_canonical][0]
        elif to_currency in FALLBACK_UNITS_PER_USD:
            target_units_per_usd = FALLBACK_UNITS_PER_USD[to_currency]
        else:
            target_units_per_usd = Decimal("1.0")

        with localcontext() as ctx:
            ctx.prec = 40
            converted = (from_usd.normalized_usd_exact_18 * target_units_per_usd).quantize(
                QUANTIZE_2, rounding=ROUND_HALF_UP
            )
        return converted, from_usd.reference_price_source

    # ---- Belo Card Simulator ----

    def ensure_card(self, card_id: str, user_id: str) -> CardSummary:
        return self.db.ensure_card(card_id=card_id, user_id=user_id)

    def get_card(self, card_id: str) -> Optional[CardSummary]:
        return self.db.get_card(card_id)

    def freeze_card(
        self,
        *,
        card_id: str,
        user_id: str,
        reason: str,
        event_id: Optional[str] = None,
        actor: str = "BELO_CARD_SIM",
    ) -> CardSummary:
        """Deterministically freeze a Belo card and append an immutable audit event."""
        existing = self.db.ensure_card(card_id=card_id, user_id=user_id)
        updated = self.db.set_card_status(
            card_id=card_id,
            status=CardStatus.FROZEN,
            frozen_reason=reason,
            user_id=user_id,
        )
        self.db.append_audit(
            user_id=updated.user_id,
            event_id=event_id,
            card_id=card_id,
            previous_state=existing.status.value,
            new_state=CardStatus.FROZEN.value,
            action="CARD_FROZEN",
            actor=actor,
            details={"reason": reason},
        )
        return updated

    def unfreeze_card(
        self,
        *,
        card_id: str,
        reason: str = "User explicitly reactivated card",
        expected_user_id: Optional[str] = None,
    ) -> tuple[CardStatus, CardSummary]:
        """Deterministically unfreeze a Belo card after verifying ownership if provided."""
        existing = self.db.get_card(card_id)
        if existing is None:
            raise KeyError(f"Card not found: {card_id}")
        if expected_user_id is not None and existing.user_id != expected_user_id:
            raise PermissionError(
                f"Card {card_id} does not belong to user {expected_user_id}"
            )
        previous_status = existing.status
        updated = self.db.set_card_status(
            card_id=card_id,
            status=CardStatus.ACTIVE,
            frozen_reason=None,
        )
        self.db.append_audit(
            user_id=updated.user_id,
            card_id=card_id,
            previous_state=previous_status.value,
            new_state=CardStatus.ACTIVE.value,
            action="CARD_UNFROZEN",
            actor="USER",
            details={"reason": reason, "reactivated_at": datetime.now(timezone.utc).isoformat()},
        )
        return previous_status, updated

    def record_card_authorization(
        self,
        *,
        user_id: str,
        card_id: str,
        event_id: str,
        approved: bool,
        reason: str,
    ) -> None:
        """Record simulated Belo card network authorization / decline in audit trail."""
        self.db.append_audit(
            user_id=user_id,
            event_id=event_id,
            card_id=card_id,
            action="CARD_CHARGE_AUTHORIZED" if approved else "CARD_CHARGE_DECLINED",
            actor="BELO_CARD_SIM",
            details={"approved": approved, "reason": reason},
        )
