"""Strict Pydantic v2 schemas for all inter-layer data contracts.

All monetary values use `Decimal` (never `float`) and serialize as fixed-point strings
to preserve exact precision up to 18 decimals (for Twin stablecoins like PERt/ARGt).
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
from typing import Annotated, Any, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    field_validator,
)

QUANTIZE_2 = Decimal("0.01")
QUANTIZE_1 = Decimal("0.1")
QUANTIZE_18 = Decimal("0.000000000000000001")


def format_decimal_amount(value: Decimal) -> str:
    """Serialize monetary Decimal as string: min 2 decimals, preserving up to 18 decimals."""
    normalized = value.quantize(QUANTIZE_18, rounding=ROUND_HALF_UP)
    s = format(normalized, "f")
    integer_part, frac_part = s.split(".")
    trimmed_frac = frac_part.rstrip("0")
    if len(trimmed_frac) < 2:
        trimmed_frac = trimmed_frac.ljust(2, "0")
    return f"{integer_part}.{trimmed_frac}"


def format_decimal_pct(value: Decimal) -> str:
    """Serialize percentage Decimal cleanly with at least 1 decimal place (e.g. '15.0')."""
    s = format(value.normalize(), "f")
    if "." not in s:
        return f"{s}.0"
    return s


def format_utc_datetime(value: datetime) -> str:
    """Serialize datetime strictly in ISO-8601 UTC format ending with 'Z'."""
    if value.tzinfo is None:
        dt_utc = value.replace(tzinfo=timezone.utc)
    else:
        dt_utc = value.astimezone(timezone.utc)
    if dt_utc.microsecond == 0:
        return dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    return dt_utc.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def format_optional_utc_datetime(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    return format_utc_datetime(value)


MoneyDecimal = Annotated[
    Decimal,
    PlainSerializer(format_decimal_amount, return_type=str, when_used="json"),
]
PctDecimal = Annotated[
    Decimal,
    PlainSerializer(format_decimal_pct, return_type=str, when_used="json"),
]
UtcDatetime = Annotated[
    datetime,
    PlainSerializer(format_utc_datetime, return_type=str, when_used="json"),
]
OptionalUtcDatetime = Annotated[
    Optional[datetime],
    PlainSerializer(format_optional_utc_datetime, return_type=Optional[str], when_used="json"),
]


def _parse_decimal(raw: Any, field_name: str) -> Decimal:
    if isinstance(raw, Decimal):
        return raw
    if isinstance(raw, bool):
        raise ValueError(f"{field_name} cannot be a boolean")
    if isinstance(raw, float):
        # Convert float via str to avoid binary representation artifacts
        raw = str(raw)
    try:
        dec = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Invalid decimal value for {field_name}: {raw!r}") from exc
    if not dec.is_finite():
        raise ValueError(f"{field_name} must be a finite decimal")
    return dec


def _ensure_utc(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, str):
        s = value.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
    elif isinstance(value, datetime):
        dt = value
    else:
        raise ValueError(f"Invalid datetime value: {value!r}")
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class CardStatus(str, Enum):
    ACTIVE = "ACTIVE"
    FROZEN = "FROZEN"


class RiskLevel(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class ChargeState(str, Enum):
    RECEIVED = "RECEIVED"
    AUTO_APPROVED = "AUTO_APPROVED"
    PENDING_REVIEW = "PENDING_REVIEW"
    APPROVED_BY_USER = "APPROVED_BY_USER"
    REJECTED_BY_USER = "REJECTED_BY_USER"
    FROZEN_CARD = "FROZEN_CARD"
    EXPIRED = "EXPIRED"
    BLOCKED_CARD_FROZEN = "BLOCKED_CARD_FROZEN"


class HumanAction(str, Enum):
    APPROVE_ONCE = "APPROVE_ONCE"
    APPROVE_AND_UPDATE_RULE = "APPROVE_AND_UPDATE_RULE"
    REJECT_CHARGE = "REJECT_CHARGE"
    FREEZE_CARD = "FREEZE_CARD"


class CardChargeEvent(BaseModel):
    """Exact incoming webhook contract for card charge events."""

    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(..., min_length=3, max_length=128)
    user_id: str = Field(..., min_length=3, max_length=128)
    card_id: str = Field(..., min_length=3, max_length=128)
    merchant_raw: str = Field(..., min_length=2, max_length=256)
    amount: MoneyDecimal
    currency: str = Field(..., min_length=3, max_length=10)
    country_code: str = Field(..., min_length=2, max_length=3)
    is_recurring_flag: bool = Field(default=False)
    timestamp: UtcDatetime
    ttl_seconds: Optional[int] = Field(
        default=None,
        ge=1,
        le=86400,
        description="Optional override for PENDING_REVIEW TTL (e.g. 2-3s in simulation).",
    )

    @field_validator("amount", mode="before")
    @classmethod
    def validate_amount(cls, v: Any) -> Decimal:
        dec = _parse_decimal(v, "amount")
        if dec <= Decimal("0"):
            raise ValueError("amount must be greater than zero")
        return dec

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, v: str) -> str:
        cleaned = v.strip()
        # Preserve canonical casing for Twin tokens (PERt, ARGt, etc.) while uppercasing ISO fiat
        twin_map = {
            "pert": "PERt",
            "argt": "ARGt",
            "brat": "BRAt",
            "colt": "COLt",
            "chlt": "CHLt",
            "mext": "MEXt",
            "bolt": "BOLt",
        }
        return twin_map.get(cleaned.lower(), cleaned.upper())

    @field_validator("country_code")
    @classmethod
    def normalize_country(cls, v: str) -> str:
        return v.strip().upper()

    @field_validator("timestamp", mode="before")
    @classmethod
    def validate_timestamp(cls, v: Any) -> datetime:
        dt = _ensure_utc(v)
        assert dt is not None
        return dt


class UserMerchantEntry(BaseModel):
    """Exact private per-user merchant dictionary contract (strictly isolated by user_id)."""

    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(..., min_length=3, max_length=128)
    merchant_key: str = Field(..., min_length=2, max_length=128)
    display_name: str = Field(..., min_length=1, max_length=128)
    official_domains: list[str] = Field(default_factory=list)
    pricing_url: Optional[str] = Field(default=None, max_length=512)
    expected_currency: str = Field(..., min_length=3, max_length=10)
    expected_country: str = Field(..., min_length=2, max_length=3)
    typical_amount: MoneyDecimal
    tolerance_pct: PctDecimal = Field(default=Decimal("15.0"))
    expected_interval_days: int = Field(default=30, ge=1, le=366)
    last_charge_at: OptionalUtcDatetime = None
    auto_approve_max_amount: MoneyDecimal
    approved_by_user: bool = Field(default=True)
    last_verified_at: OptionalUtcDatetime = None

    @field_validator("merchant_key")
    @classmethod
    def normalize_key(cls, v: str) -> str:
        return v.strip().lower()

    @field_validator("official_domains")
    @classmethod
    def normalize_domains(cls, v: list[str]) -> list[str]:
        return [d.strip().lower() for d in v if d and d.strip()]

    @field_validator("expected_currency")
    @classmethod
    def normalize_currency(cls, v: str) -> str:
        twin_map = {"pert": "PERt", "argt": "ARGt"}
        return twin_map.get(v.strip().lower(), v.strip().upper())

    @field_validator("expected_country")
    @classmethod
    def normalize_country(cls, v: str) -> str:
        return v.strip().upper()

    @field_validator("typical_amount", "auto_approve_max_amount", mode="before")
    @classmethod
    def validate_positive_amounts(cls, v: Any, info: Any) -> Decimal:
        dec = _parse_decimal(v, info.field_name)
        if dec <= Decimal("0"):
            raise ValueError(f"{info.field_name} must be > 0")
        return dec

    @field_validator("tolerance_pct", mode="before")
    @classmethod
    def validate_tolerance(cls, v: Any) -> Decimal:
        dec = _parse_decimal(v, "tolerance_pct")
        if dec < Decimal("0") or dec > Decimal("500"):
            raise ValueError("tolerance_pct must be between 0 and 500")
        return dec

    @field_validator("last_charge_at", "last_verified_at", mode="before")
    @classmethod
    def validate_optional_dts(cls, v: Any) -> Optional[datetime]:
        return _ensure_utc(v)


class MerchantCheckResult(BaseModel):
    """Verification metadata embedded in GuardDecisionPayload."""

    model_config = ConfigDict(extra="forbid")

    source: str
    validated_domain: Optional[str] = None
    domain_verified: bool = False
    pricing_summary: str


class WebVerificationArtifact(BaseModel):
    """Internal artifact returned by web_verifier.py before LLM summarization."""

    model_config = ConfigDict(extra="forbid")

    source: str
    candidate_domains: list[str] = Field(default_factory=list)
    validated_domain: Optional[str] = None
    validated_url: Optional[str] = None
    domain_verified: bool = False
    used_external_web: bool = False
    sanitized_wrapped_text: str = ""
    raw_pricing_hint: str = ""
    security_notes: list[str] = Field(default_factory=list)


class LLMAnalystOutput(BaseModel):
    """Strict structured JSON schema returned by the LLM layer.

    Notice: NO decision/state/card_status fields exist here by design.
    The LLM cannot alter financial execution or state transitions.
    """

    model_config = ConfigDict(extra="forbid")

    contextual_classification: str = Field(..., min_length=2, max_length=80)
    pricing_summary: str = Field(..., min_length=5, max_length=400)
    human_explanation: str = Field(..., min_length=10, max_length=600)


class GuardDecisionPayload(BaseModel):
    """Exact unified decision payload contract returned to clients and persisted."""

    model_config = ConfigDict(extra="forbid")

    event_id: str
    user_id: str
    card_id: str
    card_status: CardStatus
    merchant_raw: str
    merchant_key: str
    amount: MoneyDecimal
    currency: str
    normalized_usd_amount: MoneyDecimal
    reference_price_source: str
    deterministic_flags: list[str]
    risk_level: RiskLevel
    merchant_check: MerchantCheckResult
    state: ChargeState
    created_at: UtcDatetime
    expires_at: OptionalUtcDatetime = None
    human_explanation: str
    allowed_actions: list[HumanAction]

    @field_validator("amount", "normalized_usd_amount", mode="before")
    @classmethod
    def validate_money(cls, v: Any, info: Any) -> Decimal:
        return _parse_decimal(v, info.field_name)

    @field_validator("created_at", mode="before")
    @classmethod
    def validate_created_at(cls, v: Any) -> datetime:
        dt = _ensure_utc(v)
        assert dt is not None
        return dt

    @field_validator("expires_at", mode="before")
    @classmethod
    def validate_expires_at(cls, v: Any) -> Optional[datetime]:
        return _ensure_utc(v)


class HumanActionRequest(BaseModel):
    """Request body for POST /api/v1/decisions/{event_id}/act."""

    model_config = ConfigDict(extra="forbid")

    user_id: str = Field(..., min_length=3, max_length=128)
    action: HumanAction


class UnfreezeCardRequest(BaseModel):
    """Optional request body for POST /api/v1/cards/{card_id}/unfreeze."""

    model_config = ConfigDict(extra="forbid")

    user_id: Optional[str] = Field(default=None, min_length=3, max_length=128)
    reason: str = Field(default="User explicitly requested card reactivation", max_length=256)


class UnfreezeCardResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    card_id: str
    user_id: str
    previous_status: CardStatus
    card_status: CardStatus
    updated_at: UtcDatetime
    message: str


class ExpirePendingRequest(BaseModel):
    """Optional request body for POST /api/v1/maintenance/expire-pending."""

    model_config = ConfigDict(extra="forbid")

    as_of: OptionalUtcDatetime = None

    @field_validator("as_of", mode="before")
    @classmethod
    def validate_as_of(cls, v: Any) -> Optional[datetime]:
        return _ensure_utc(v)


class ExpirePendingResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evaluated_at: UtcDatetime
    expired_count: int
    expired_event_ids: list[str]


class CardSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    card_id: str
    user_id: str
    status: CardStatus
    frozen_reason: Optional[str] = None
    updated_at: UtcDatetime


class AuditEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    event_id: Optional[str] = None
    user_id: str
    card_id: Optional[str] = None
    previous_state: Optional[str] = None
    new_state: Optional[str] = None
    action: str
    actor: str
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: UtcDatetime


class DashboardMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total_events: int
    auto_approved_count: int
    pending_review_count: int
    approved_by_user_count: int
    rejected_by_user_count: int
    frozen_card_triggers_count: int
    expired_count: int
    blocked_while_frozen_count: int
    estimated_usd_protected: MoneyDecimal


class UserDashboardResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str
    home_currency: str
    home_country: str
    cards: list[CardSummary]
    merchant_book: list[UserMerchantEntry]
    decisions: list[GuardDecisionPayload]
    audit_log: list[AuditEntry]
    metrics: DashboardMetrics


class DemoResetResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str
    user_id: str
    card_id: str
    seeded_merchants: list[str]
    message: str


class DemoScenarioResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scenario_id: str
    title: str
    description: str
    primary_decision: GuardDecisionPayload
    additional_decisions: list[GuardDecisionPayload] = Field(default_factory=list)
    card_status_after: CardStatus
    notes: list[str] = Field(default_factory=list)
