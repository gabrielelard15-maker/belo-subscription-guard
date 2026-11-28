"""SQLite atomic persistence layer with strict per-user isolation and Decimal string storage."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Iterator, Optional

from app.config import ensure_parent_dir
from app.models.schemas import (
    AuditEntry,
    CardChargeEvent,
    CardStatus,
    CardSummary,
    ChargeState,
    GuardDecisionPayload,
    HumanAction,
    MerchantCheckResult,
    RiskLevel,
    UserMerchantEntry,
    format_decimal_amount,
    format_decimal_pct,
    format_utc_datetime,
)


def _utc_now_str() -> str:
    return format_utc_datetime(datetime.now(timezone.utc))


class Database:
    """Thread-safe SQLite repository with atomic transactions and schema-enforced isolation."""

    def __init__(self, db_path: str = "data/belo_guard.db") -> None:
        self.db_path = db_path
        ensure_parent_dir(db_path)
        self._lock = threading.RLock()
        self._persistent_conn: Optional[sqlite3.Connection] = None
        if db_path == ":memory:":
            self._persistent_conn = sqlite3.connect(":memory:", check_same_thread=False)
            self._persistent_conn.row_factory = sqlite3.Row
        self.initialize()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Yield a thread-safe SQLite connection wrapped in an atomic transaction."""
        with self._lock:
            if self._persistent_conn is not None:
                conn = self._persistent_conn
                try:
                    yield conn
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
            else:
                conn = sqlite3.connect(self.db_path, timeout=15.0, check_same_thread=False)
                conn.row_factory = sqlite3.Row
                try:
                    conn.execute("PRAGMA journal_mode=WAL;")
                    conn.execute("PRAGMA foreign_keys=ON;")
                    yield conn
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
                finally:
                    conn.close()

    def initialize(self) -> None:
        """Create tables and indexes if they do not exist."""
        with self.transaction() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    home_currency TEXT NOT NULL DEFAULT 'PEN',
                    home_country TEXT NOT NULL DEFAULT 'PE',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS cards (
                    card_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('ACTIVE', 'FROZEN')),
                    frozen_reason TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_cards_user ON cards(user_id);

                CREATE TABLE IF NOT EXISTS user_merchant_book (
                    user_id TEXT NOT NULL,
                    merchant_key TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    official_domains_json TEXT NOT NULL,
                    pricing_url TEXT,
                    expected_currency TEXT NOT NULL,
                    expected_country TEXT NOT NULL,
                    typical_amount TEXT NOT NULL,
                    tolerance_pct TEXT NOT NULL,
                    expected_interval_days INTEGER NOT NULL,
                    last_charge_at TEXT,
                    auto_approve_max_amount TEXT NOT NULL,
                    approved_by_user INTEGER NOT NULL,
                    last_verified_at TEXT,
                    PRIMARY KEY (user_id, merchant_key)
                );

                CREATE TABLE IF NOT EXISTS charge_decisions (
                    event_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    card_id TEXT NOT NULL,
                    card_status TEXT NOT NULL,
                    merchant_raw TEXT NOT NULL,
                    merchant_key TEXT NOT NULL,
                    amount TEXT NOT NULL,
                    currency TEXT NOT NULL,
                    country_code TEXT NOT NULL,
                    is_recurring_flag INTEGER NOT NULL,
                    event_timestamp TEXT NOT NULL,
                    normalized_usd_amount TEXT NOT NULL,
                    reference_price_source TEXT NOT NULL,
                    deterministic_flags_json TEXT NOT NULL,
                    risk_level TEXT NOT NULL,
                    merchant_check_json TEXT NOT NULL,
                    state TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT,
                    human_explanation TEXT NOT NULL,
                    allowed_actions_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_decisions_user ON charge_decisions(user_id);
                CREATE INDEX IF NOT EXISTS idx_decisions_state ON charge_decisions(state);

                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT,
                    user_id TEXT NOT NULL,
                    card_id TEXT,
                    previous_state TEXT,
                    new_state TEXT,
                    action TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_audit_user ON audit_log(user_id);
                """
            )

    def reset_all(self) -> None:
        """Atomically wipe all tables for clean demo resets or tests."""
        with self.transaction() as conn:
            conn.executescript(
                """
                DELETE FROM audit_log;
                DELETE FROM charge_decisions;
                DELETE FROM user_merchant_book;
                DELETE FROM cards;
                DELETE FROM users;
                """
            )

    # ---- Users ----

    def upsert_user(
        self,
        user_id: str,
        display_name: str = "Demo User",
        home_currency: str = "PEN",
        home_country: str = "PE",
    ) -> None:
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO users (user_id, display_name, home_currency, home_country, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    display_name = excluded.display_name,
                    home_currency = excluded.home_currency,
                    home_country = excluded.home_country
                """,
                (user_id, display_name, home_currency, home_country, _utc_now_str()),
            )

    def get_user(self, user_id: str) -> dict[str, str]:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT user_id, display_name, home_currency, home_country FROM users WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            if row is None:
                return {
                    "user_id": user_id,
                    "display_name": user_id,
                    "home_currency": "PEN",
                    "home_country": "PE",
                }
            return dict(row)

    # ---- Cards ----

    def ensure_card(self, card_id: str, user_id: str) -> CardSummary:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT card_id, user_id, status, frozen_reason, updated_at FROM cards WHERE card_id = ?",
                (card_id,),
            ).fetchone()
            if row is not None:
                return self._row_to_card(row)
            now = _utc_now_str()
            conn.execute(
                """
                INSERT INTO cards (card_id, user_id, status, frozen_reason, updated_at)
                VALUES (?, ?, ?, NULL, ?)
                """,
                (card_id, user_id, CardStatus.ACTIVE.value, now),
            )
            return CardSummary(
                card_id=card_id,
                user_id=user_id,
                status=CardStatus.ACTIVE,
                frozen_reason=None,
                updated_at=datetime.fromisoformat(now.replace("Z", "+00:00")),
            )

    def get_card(self, card_id: str) -> Optional[CardSummary]:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT card_id, user_id, status, frozen_reason, updated_at FROM cards WHERE card_id = ?",
                (card_id,),
            ).fetchone()
            return self._row_to_card(row) if row else None

    def list_user_cards(self, user_id: str) -> list[CardSummary]:
        with self.transaction() as conn:
            rows = conn.execute(
                """
                SELECT card_id, user_id, status, frozen_reason, updated_at
                FROM cards WHERE user_id = ? ORDER BY card_id ASC
                """,
                (user_id,),
            ).fetchall()
            return [self._row_to_card(r) for r in rows]

    def set_card_status(
        self,
        card_id: str,
        status: CardStatus,
        frozen_reason: Optional[str] = None,
        user_id: Optional[str] = None,
    ) -> CardSummary:
        now = _utc_now_str()
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT card_id, user_id, status FROM cards WHERE card_id = ?",
                (card_id,),
            ).fetchone()
            if row is None:
                if user_id is None:
                    raise KeyError(f"Card not found: {card_id}")
                conn.execute(
                    """
                    INSERT INTO cards (card_id, user_id, status, frozen_reason, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (card_id, user_id, status.value, frozen_reason, now),
                )
                owner_id = user_id
            else:
                owner_id = row["user_id"]
                conn.execute(
                    """
                    UPDATE cards SET status = ?, frozen_reason = ?, updated_at = ?
                    WHERE card_id = ?
                    """,
                    (status.value, frozen_reason, now, card_id),
                )
            return CardSummary(
                card_id=card_id,
                user_id=owner_id,
                status=status,
                frozen_reason=frozen_reason,
                updated_at=datetime.fromisoformat(now.replace("Z", "+00:00")),
            )

    @staticmethod
    def _row_to_card(row: sqlite3.Row) -> CardSummary:
        return CardSummary(
            card_id=row["card_id"],
            user_id=row["user_id"],
            status=CardStatus(row["status"]),
            frozen_reason=row["frozen_reason"],
            updated_at=datetime.fromisoformat(row["updated_at"].replace("Z", "+00:00")),
        )

    # ---- Private User Merchant Book (STRICT user_id scoping) ----

    def upsert_merchant_entry(self, entry: UserMerchantEntry) -> UserMerchantEntry:
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO user_merchant_book (
                    user_id, merchant_key, display_name, official_domains_json,
                    pricing_url, expected_currency, expected_country,
                    typical_amount, tolerance_pct, expected_interval_days,
                    last_charge_at, auto_approve_max_amount, approved_by_user,
                    last_verified_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, merchant_key) DO UPDATE SET
                    display_name = excluded.display_name,
                    official_domains_json = excluded.official_domains_json,
                    pricing_url = excluded.pricing_url,
                    expected_currency = excluded.expected_currency,
                    expected_country = excluded.expected_country,
                    typical_amount = excluded.typical_amount,
                    tolerance_pct = excluded.tolerance_pct,
                    expected_interval_days = excluded.expected_interval_days,
                    last_charge_at = excluded.last_charge_at,
                    auto_approve_max_amount = excluded.auto_approve_max_amount,
                    approved_by_user = excluded.approved_by_user,
                    last_verified_at = excluded.last_verified_at
                """,
                (
                    entry.user_id,
                    entry.merchant_key,
                    entry.display_name,
                    json.dumps(entry.official_domains),
                    entry.pricing_url,
                    entry.expected_currency,
                    entry.expected_country,
                    format_decimal_amount(entry.typical_amount),
                    format_decimal_pct(entry.tolerance_pct),
                    entry.expected_interval_days,
                    format_utc_datetime(entry.last_charge_at) if entry.last_charge_at else None,
                    format_decimal_amount(entry.auto_approve_max_amount),
                    1 if entry.approved_by_user else 0,
                    format_utc_datetime(entry.last_verified_at) if entry.last_verified_at else None,
                ),
            )
        return entry

    def get_merchant_entry(self, user_id: str, merchant_key: str) -> Optional[UserMerchantEntry]:
        with self.transaction() as conn:
            row = conn.execute(
                """
                SELECT * FROM user_merchant_book
                WHERE user_id = ? AND merchant_key = ?
                """,
                (user_id, merchant_key.strip().lower()),
            ).fetchone()
            return self._row_to_merchant(row) if row else None

    def list_merchant_entries(self, user_id: str) -> list[UserMerchantEntry]:
        with self.transaction() as conn:
            rows = conn.execute(
                """
                SELECT * FROM user_merchant_book
                WHERE user_id = ?
                ORDER BY merchant_key ASC
                """,
                (user_id,),
            ).fetchall()
            return [self._row_to_merchant(r) for r in rows]

    def delete_merchant_entry(self, user_id: str, merchant_key: str) -> bool:
        with self.transaction() as conn:
            cur = conn.execute(
                """
                DELETE FROM user_merchant_book
                WHERE user_id = ? AND merchant_key = ?
                """,
                (user_id, merchant_key.strip().lower()),
            )
            return cur.rowcount > 0

    @staticmethod
    def _row_to_merchant(row: sqlite3.Row) -> UserMerchantEntry:
        return UserMerchantEntry(
            user_id=row["user_id"],
            merchant_key=row["merchant_key"],
            display_name=row["display_name"],
            official_domains=json.loads(row["official_domains_json"]),
            pricing_url=row["pricing_url"],
            expected_currency=row["expected_currency"],
            expected_country=row["expected_country"],
            typical_amount=Decimal(row["typical_amount"]),
            tolerance_pct=Decimal(row["tolerance_pct"]),
            expected_interval_days=row["expected_interval_days"],
            last_charge_at=row["last_charge_at"],
            auto_approve_max_amount=Decimal(row["auto_approve_max_amount"]),
            approved_by_user=bool(row["approved_by_user"]),
            last_verified_at=row["last_verified_at"],
        )

    # ---- Decisions ----

    def save_decision(
        self,
        decision: GuardDecisionPayload,
        event: Optional[CardChargeEvent] = None,
    ) -> GuardDecisionPayload:
        now = _utc_now_str()
        country_code = event.country_code if event else "XX"
        is_recurring = 1 if (event and event.is_recurring_flag) else 0
        event_ts = (
            format_utc_datetime(event.timestamp)
            if event
            else format_utc_datetime(decision.created_at)
        )
        with self.transaction() as conn:
            existing = conn.execute(
                "SELECT country_code, is_recurring_flag, event_timestamp FROM charge_decisions WHERE event_id = ?",
                (decision.event_id,),
            ).fetchone()
            if existing is not None and event is None:
                country_code = existing["country_code"]
                is_recurring = existing["is_recurring_flag"]
                event_ts = existing["event_timestamp"]

            conn.execute(
                """
                INSERT INTO charge_decisions (
                    event_id, user_id, card_id, card_status, merchant_raw, merchant_key,
                    amount, currency, country_code, is_recurring_flag, event_timestamp,
                    normalized_usd_amount, reference_price_source, deterministic_flags_json,
                    risk_level, merchant_check_json, state, created_at, expires_at,
                    human_explanation, allowed_actions_json, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(event_id) DO UPDATE SET
                    card_status = excluded.card_status,
                    deterministic_flags_json = excluded.deterministic_flags_json,
                    risk_level = excluded.risk_level,
                    merchant_check_json = excluded.merchant_check_json,
                    state = excluded.state,
                    expires_at = excluded.expires_at,
                    human_explanation = excluded.human_explanation,
                    allowed_actions_json = excluded.allowed_actions_json,
                    updated_at = excluded.updated_at
                """,
                (
                    decision.event_id,
                    decision.user_id,
                    decision.card_id,
                    decision.card_status.value,
                    decision.merchant_raw,
                    decision.merchant_key,
                    format_decimal_amount(decision.amount),
                    decision.currency,
                    country_code,
                    is_recurring,
                    event_ts,
                    format_decimal_amount(decision.normalized_usd_amount),
                    decision.reference_price_source,
                    json.dumps(decision.deterministic_flags),
                    decision.risk_level.value,
                    decision.merchant_check.model_dump_json(),
                    decision.state.value,
                    format_utc_datetime(decision.created_at),
                    format_utc_datetime(decision.expires_at) if decision.expires_at else None,
                    decision.human_explanation,
                    json.dumps([a.value for a in decision.allowed_actions]),
                    now,
                ),
            )
        return decision

    def get_decision_with_event_meta(
        self, event_id: str
    ) -> Optional[tuple[GuardDecisionPayload, dict[str, Any]]]:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM charge_decisions WHERE event_id = ?",
                (event_id,),
            ).fetchone()
            if row is None:
                return None
            return self._row_to_decision(row), {
                "country_code": row["country_code"],
                "is_recurring_flag": bool(row["is_recurring_flag"]),
                "event_timestamp": datetime.fromisoformat(
                    row["event_timestamp"].replace("Z", "+00:00")
                ),
            }

    def get_decision(self, event_id: str) -> Optional[GuardDecisionPayload]:
        res = self.get_decision_with_event_meta(event_id)
        return res[0] if res else None

    def list_decisions_by_user(self, user_id: str) -> list[GuardDecisionPayload]:
        with self.transaction() as conn:
            rows = conn.execute(
                """
                SELECT * FROM charge_decisions
                WHERE user_id = ?
                ORDER BY created_at DESC, rowid DESC
                """,
                (user_id,),
            ).fetchall()
            return [self._row_to_decision(r) for r in rows]

    def list_pending_decisions(self) -> list[GuardDecisionPayload]:
        with self.transaction() as conn:
            rows = conn.execute(
                """
                SELECT * FROM charge_decisions
                WHERE state = ?
                ORDER BY expires_at ASC
                """,
                (ChargeState.PENDING_REVIEW.value,),
            ).fetchall()
            return [self._row_to_decision(r) for r in rows]

    @staticmethod
    def _row_to_decision(row: sqlite3.Row) -> GuardDecisionPayload:
        return GuardDecisionPayload(
            event_id=row["event_id"],
            user_id=row["user_id"],
            card_id=row["card_id"],
            card_status=CardStatus(row["card_status"]),
            merchant_raw=row["merchant_raw"],
            merchant_key=row["merchant_key"],
            amount=Decimal(row["amount"]),
            currency=row["currency"],
            normalized_usd_amount=Decimal(row["normalized_usd_amount"]),
            reference_price_source=row["reference_price_source"],
            deterministic_flags=json.loads(row["deterministic_flags_json"]),
            risk_level=RiskLevel(row["risk_level"]),
            merchant_check=MerchantCheckResult.model_validate_json(row["merchant_check_json"]),
            state=ChargeState(row["state"]),
            created_at=row["created_at"],
            expires_at=row["expires_at"],
            human_explanation=row["human_explanation"],
            allowed_actions=[HumanAction(a) for a in json.loads(row["allowed_actions_json"])],
        )

    # ---- Audit Log ----

    def append_audit(
        self,
        *,
        user_id: str,
        action: str,
        actor: str,
        event_id: Optional[str] = None,
        card_id: Optional[str] = None,
        previous_state: Optional[str] = None,
        new_state: Optional[str] = None,
        details: Optional[dict[str, Any]] = None,
        created_at: Optional[datetime] = None,
    ) -> int:
        ts = format_utc_datetime(created_at or datetime.now(timezone.utc))
        with self.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO audit_log (
                    event_id, user_id, card_id, previous_state, new_state,
                    action, actor, details_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    user_id,
                    card_id,
                    previous_state,
                    new_state,
                    action,
                    actor,
                    json.dumps(details or {}),
                    ts,
                ),
            )
            return int(cur.lastrowid)

    def list_audit_by_user(self, user_id: str, limit: int = 100) -> list[AuditEntry]:
        with self.transaction() as conn:
            rows = conn.execute(
                """
                SELECT * FROM audit_log
                WHERE user_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
            return [
                AuditEntry(
                    id=r["id"],
                    event_id=r["event_id"],
                    user_id=r["user_id"],
                    card_id=r["card_id"],
                    previous_state=r["previous_state"],
                    new_state=r["new_state"],
                    action=r["action"],
                    actor=r["actor"],
                    details=json.loads(r["details_json"]),
                    created_at=datetime.fromisoformat(r["created_at"].replace("Z", "+00:00")),
                )
                for r in rows
            ]
