"""Strictly user-isolated CRUD service for `user_merchant_book`.

No global shared merchant dictionaries are permitted: every query and mutation
is scoped to an explicit `user_id` to prevent cross-user data poisoning.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from app.models.schemas import QUANTIZE_2, UserMerchantEntry
from app.storage.database import Database


class MerchantBookService:
    """Manages each user's private, isolated dictionary of trusted recurring merchants."""

    def __init__(
        self,
        db: Database,
        rule_update_headroom_multiplier: Decimal = Decimal("1.15"),
    ) -> None:
        self.db = db
        self.rule_update_headroom_multiplier = rule_update_headroom_multiplier

    def get_for_user(self, user_id: str, merchant_key: str) -> Optional[UserMerchantEntry]:
        """Look up a merchant exclusively inside `user_id`'s private dictionary."""
        if not user_id or not merchant_key:
            return None
        return self.db.get_merchant_entry(user_id=user_id, merchant_key=merchant_key)

    def list_for_user(self, user_id: str) -> list[UserMerchantEntry]:
        """Return all private merchant rules belonging exclusively to `user_id`."""
        return self.db.list_merchant_entries(user_id=user_id)

    def upsert_for_user(self, user_id: str, entry: UserMerchantEntry) -> UserMerchantEntry:
        """Create or update a merchant rule, enforcing strict ownership by `user_id`."""
        if entry.user_id != user_id:
            raise PermissionError(
                f"Cross-user write blocked: entry.user_id={entry.user_id!r} != {user_id!r}"
            )
        return self.db.upsert_merchant_entry(entry)

    def delete_for_user(self, user_id: str, merchant_key: str) -> bool:
        """Delete a merchant rule exclusively from `user_id`'s private dictionary."""
        return self.db.delete_merchant_entry(user_id=user_id, merchant_key=merchant_key)

    def record_approved_charge(
        self,
        *,
        user_id: str,
        merchant_key: str,
        charged_at: datetime,
    ) -> Optional[UserMerchantEntry]:
        """Update `last_charge_at` on an existing private entry without altering limits."""
        existing = self.get_for_user(user_id, merchant_key)
        if existing is None:
            return None
        updated = existing.model_copy(update={"last_charge_at": charged_at})
        return self.upsert_for_user(user_id, updated)

    def approve_and_update_rule(
        self,
        *,
        user_id: str,
        merchant_key: str,
        display_name: str,
        new_amount: Decimal,
        currency: str,
        country_code: str,
        charged_at: datetime,
        validated_domain: Optional[str] = None,
        verified_at: Optional[datetime] = None,
    ) -> UserMerchantEntry:
        """Persist updated typical amount, +15% auto-approve ceiling, and verification timestamp.

        Called deterministically when a user executes `APPROVE_AND_UPDATE_RULE`.
        """
        now_utc = (verified_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
        new_auto_max = (new_amount * self.rule_update_headroom_multiplier).quantize(
            QUANTIZE_2, rounding=ROUND_HALF_UP
        )

        existing = self.get_for_user(user_id, merchant_key)
        if existing is not None:
            domains = list(existing.official_domains)
            if validated_domain and validated_domain.lower() not in domains:
                domains.append(validated_domain.lower())
            updated = existing.model_copy(
                update={
                    "typical_amount": new_amount,
                    "auto_approve_max_amount": new_auto_max,
                    "expected_currency": currency,
                    "expected_country": country_code,
                    "last_charge_at": charged_at,
                    "approved_by_user": True,
                    "last_verified_at": now_utc,
                    "official_domains": domains,
                }
            )
            return self.upsert_for_user(user_id, updated)

        # User explicitly approved & created a rule for a previously unseen merchant
        domains = [validated_domain.lower()] if validated_domain else []
        created = UserMerchantEntry(
            user_id=user_id,
            merchant_key=merchant_key,
            display_name=display_name,
            official_domains=domains,
            pricing_url=f"https://{validated_domain}" if validated_domain else None,
            expected_currency=currency,
            expected_country=country_code,
            typical_amount=new_amount,
            tolerance_pct=Decimal("15.0"),
            expected_interval_days=30,
            last_charge_at=charged_at,
            auto_approve_max_amount=new_auto_max,
            approved_by_user=True,
            last_verified_at=now_utc,
        )
        return self.upsert_for_user(user_id, created)
