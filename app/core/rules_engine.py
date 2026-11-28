"""100% deterministic financial rules engine for card charges and recurring subscriptions.

Uses `Decimal` exclusively for all financial math, percentage tolerances, and thresholds.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from app.models.schemas import (
    CardChargeEvent,
    CardStatus,
    ChargeState,
    RiskLevel,
    UserMerchantEntry,
)

SECONDS_PER_DAY = Decimal("86400")
ONE_HUNDRED = Decimal("100")
QUANTIZE_1 = Decimal("0.1")
QUANTIZE_2 = Decimal("0.01")


@dataclass(frozen=True)
class RulesEvaluationResult:
    """Deterministic output of the rules engine before LLM explanation drafting."""

    deterministic_flags: list[str] = field(default_factory=list)
    risk_level: RiskLevel = RiskLevel.LOW
    target_state: ChargeState = ChargeState.AUTO_APPROVED
    should_freeze_card: bool = False
    needs_web_verification: bool = False
    comparable_amount: Decimal = Decimal("0.00")
    amount_variation_pct: Optional[Decimal] = None
    days_since_last_charge: Optional[Decimal] = None


class RulesEngine:
    """Evaluates incoming card charge events using strict deterministic rules."""

    def __init__(
        self,
        critical_unknown_amount_usd: Decimal = Decimal("150.00"),
        critical_amount_jump_pct: Decimal = Decimal("200.0"),
        verification_freshness_days: int = 30,
    ) -> None:
        self.critical_unknown_amount_usd = critical_unknown_amount_usd
        self.critical_amount_jump_pct = critical_amount_jump_pct
        self.verification_freshness_days = verification_freshness_days

    def evaluate(
        self,
        *,
        event: CardChargeEvent,
        card_status: CardStatus,
        merchant_entry: Optional[UserMerchantEntry],
        normalized_usd_amount: Decimal,
        amount_in_expected_currency: Optional[Decimal] = None,
        user_home_currency: str = "PEN",
        user_home_country: str = "PE",
        now: Optional[datetime] = None,
    ) -> RulesEvaluationResult:
        """Evaluate every deterministic guardrail and return the exact target state."""
        eval_now = now.astimezone(timezone.utc) if now else datetime.now(timezone.utc)

        # 1. Hard gate: if card is currently FROZEN, immediately reject EVERY charge.
        if card_status == CardStatus.FROZEN:
            return RulesEvaluationResult(
                deterministic_flags=["CARD_CURRENTLY_FROZEN"],
                risk_level=RiskLevel.HIGH,
                target_state=ChargeState.BLOCKED_CARD_FROZEN,
                should_freeze_card=False,
                needs_web_verification=False,
                comparable_amount=event.amount,
                amount_variation_pct=None,
                days_since_last_charge=None,
            )

        flags: list[str] = []
        variation_pct: Optional[Decimal] = None
        days_since_last: Optional[Decimal] = None

        # 2. Known merchant in THIS user's private dictionary
        if merchant_entry is not None:
            if not merchant_entry.approved_by_user:
                flags.append("MERCHANT_NOT_USER_APPROVED")

            currency_matches = (
                event.currency.upper() == merchant_entry.expected_currency.upper()
            )
            if not currency_matches:
                flags.append("CURRENCY_MISMATCH")
                comparable_amount = (
                    amount_in_expected_currency
                    if amount_in_expected_currency is not None
                    else event.amount
                )
            else:
                comparable_amount = event.amount

            if event.country_code.upper() != merchant_entry.expected_country.upper():
                flags.append("NEW_REGION_DESCRIPTOR")

            # Amount tolerance & spike checks using exact Decimal arithmetic
            if merchant_entry.typical_amount > Decimal("0"):
                raw_variation = (
                    (comparable_amount - merchant_entry.typical_amount)
                    / merchant_entry.typical_amount
                ) * ONE_HUNDRED
                variation_pct = raw_variation.quantize(QUANTIZE_1, rounding=ROUND_HALF_UP)

                if raw_variation > merchant_entry.tolerance_pct:
                    flags.append("AMOUNT_ABOVE_TOLERANCE")

                if raw_variation > self.critical_amount_jump_pct:
                    flags.append("CRITICAL_AMOUNT_SPIKE_OVER_200_PCT")

            # Absolute auto-approval cap check
            if comparable_amount > merchant_entry.auto_approve_max_amount:
                flags.append("AMOUNT_ABOVE_AUTO_APPROVE_CAP")

            # Expected recurring interval check
            if merchant_entry.last_charge_at is not None and merchant_entry.expected_interval_days > 0:
                delta_seconds = Decimal(
                    str(int((event.timestamp - merchant_entry.last_charge_at).total_seconds()))
                )
                days_since_last = (delta_seconds / SECONDS_PER_DAY).quantize(
                    QUANTIZE_1, rounding=ROUND_HALF_UP
                )
                expected_days = Decimal(str(merchant_entry.expected_interval_days))
                min_days = max(Decimal("1"), (expected_days * Decimal("0.80")).quantize(QUANTIZE_1))
                max_days = (expected_days * Decimal("1.25") + Decimal("2")).quantize(QUANTIZE_1)
                if days_since_last < min_days or days_since_last > max_days:
                    flags.append("UNEXPECTED_CHARGE_FREQUENCY")

            # Determine if official web check is needed (private dictionary first if fresh < 30d)
            is_fresh = (
                merchant_entry.last_verified_at is not None
                and (eval_now - merchant_entry.last_verified_at)
                < timedelta(days=self.verification_freshness_days)
            )
            has_price_or_origin_anomaly = any(
                f in flags
                for f in (
                    "AMOUNT_ABOVE_TOLERANCE",
                    "AMOUNT_ABOVE_AUTO_APPROVE_CAP",
                    "NEW_REGION_DESCRIPTOR",
                    "CURRENCY_MISMATCH",
                )
            )
            needs_web = (not is_fresh) or has_price_or_origin_anomaly

            # Critical jump > 200% triggers deterministic card freeze
            if "CRITICAL_AMOUNT_SPIKE_OVER_200_PCT" in flags:
                flags.append("RISK_CRITICAL")
                return RulesEvaluationResult(
                    deterministic_flags=flags,
                    risk_level=RiskLevel.CRITICAL,
                    target_state=ChargeState.FROZEN_CARD,
                    should_freeze_card=True,
                    needs_web_verification=True,
                    comparable_amount=comparable_amount,
                    amount_variation_pct=variation_pct,
                    days_since_last_charge=days_since_last,
                )

            # All deterministic checks passed -> AUTO_APPROVED
            if not flags:
                return RulesEvaluationResult(
                    deterministic_flags=[],
                    risk_level=RiskLevel.LOW,
                    target_state=ChargeState.AUTO_APPROVED,
                    should_freeze_card=False,
                    needs_web_verification=False,
                    comparable_amount=comparable_amount,
                    amount_variation_pct=variation_pct,
                    days_since_last_charge=days_since_last,
                )

            # Non-critical anomaly on known merchant -> PENDING_REVIEW
            high_risk_flags = {
                "CURRENCY_MISMATCH",
                "UNEXPECTED_CHARGE_FREQUENCY",
                "MERCHANT_NOT_USER_APPROVED",
            }
            risk = (
                RiskLevel.HIGH
                if any(f in high_risk_flags for f in flags)
                else RiskLevel.MEDIUM
            )
            return RulesEvaluationResult(
                deterministic_flags=flags,
                risk_level=risk,
                target_state=ChargeState.PENDING_REVIEW,
                should_freeze_card=False,
                needs_web_verification=needs_web,
                comparable_amount=comparable_amount,
                amount_variation_pct=variation_pct,
                days_since_last_charge=days_since_last,
            )

        # 3. Unknown merchant (absent from this user's private merchant dictionary)
        flags.append("UNKNOWN_MERCHANT")

        if event.currency.upper() != user_home_currency.upper():
            flags.append("FOREIGN_CURRENCY")

        if event.country_code.upper() != user_home_country.upper():
            flags.append("FOREIGN_COUNTRY")

        if normalized_usd_amount >= self.critical_unknown_amount_usd:
            flags.append("CRITICAL_AMOUNT_THRESHOLD_EXCEEDED")

        # Unknown merchant + amount above critical USD threshold -> automatic FROZEN_CARD
        if "CRITICAL_AMOUNT_THRESHOLD_EXCEEDED" in flags:
            flags.append("RISK_CRITICAL")
            return RulesEvaluationResult(
                deterministic_flags=flags,
                risk_level=RiskLevel.CRITICAL,
                target_state=ChargeState.FROZEN_CARD,
                should_freeze_card=True,
                needs_web_verification=True,
                comparable_amount=event.amount,
                amount_variation_pct=None,
                days_since_last_charge=None,
            )

        # Unknown merchant below critical threshold -> hold for explicit user review
        return RulesEvaluationResult(
            deterministic_flags=flags,
            risk_level=RiskLevel.HIGH,
            target_state=ChargeState.PENDING_REVIEW,
            should_freeze_card=False,
            needs_web_verification=True,
            comparable_amount=event.amount,
            amount_variation_pct=None,
            days_since_last_charge=None,
        )
