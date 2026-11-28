"""Deterministic Finite State Machine (FSM) for charge guard decisions.

All state transitions, TTL windows, and expirations live strictly in deterministic Python code.
The LLM layer has zero ability to mutate state or bypass transition guards.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from app.models.schemas import ChargeState, HumanAction


class StateMachineError(Exception):
    """Base error for finite state machine violations."""


class InvalidStateTransitionError(StateMachineError):
    """Raised when an illegal transition between ChargeStates is attempted."""

    def __init__(self, current: ChargeState, target: ChargeState, reason: str = "") -> None:
        detail = f" ({reason})" if reason else ""
        super().__init__(f"Illegal transition from {current.value} to {target.value}{detail}")
        self.current = current
        self.target = target


class DecisionExpiredError(StateMachineError):
    """Raised when a human action is attempted on an expired PENDING_REVIEW decision."""

    def __init__(self, event_id: str, expires_at: Optional[datetime] = None) -> None:
        suffix = f" (expired at {expires_at.isoformat()})" if expires_at else ""
        super().__init__(f"Decision {event_id} has expired and can no longer be acted upon{suffix}")
        self.event_id = event_id
        self.expires_at = expires_at


class InvalidHumanActionError(StateMachineError):
    """Raised when a human action is not permitted in the current state."""

    def __init__(self, current: ChargeState, action: HumanAction) -> None:
        super().__init__(
            f"Action {action.value} is not allowed when decision state is {current.value}"
        )
        self.current = current
        self.action = action


class StateMachine:
    """Explicit transition table and expiration evaluator for ChargeState."""

    ALLOWED_TRANSITIONS: dict[ChargeState, frozenset[ChargeState]] = {
        ChargeState.RECEIVED: frozenset(
            {
                ChargeState.AUTO_APPROVED,
                ChargeState.PENDING_REVIEW,
                ChargeState.FROZEN_CARD,
                ChargeState.BLOCKED_CARD_FROZEN,
            }
        ),
        ChargeState.PENDING_REVIEW: frozenset(
            {
                ChargeState.APPROVED_BY_USER,
                ChargeState.REJECTED_BY_USER,
                ChargeState.FROZEN_CARD,
                ChargeState.EXPIRED,
            }
        ),
        ChargeState.AUTO_APPROVED: frozenset(),
        ChargeState.APPROVED_BY_USER: frozenset(),
        ChargeState.REJECTED_BY_USER: frozenset(),
        ChargeState.FROZEN_CARD: frozenset(),
        ChargeState.EXPIRED: frozenset(),
        ChargeState.BLOCKED_CARD_FROZEN: frozenset(),
    }

    TERMINAL_STATES: frozenset[ChargeState] = frozenset(
        {
            ChargeState.AUTO_APPROVED,
            ChargeState.APPROVED_BY_USER,
            ChargeState.REJECTED_BY_USER,
            ChargeState.FROZEN_CARD,
            ChargeState.EXPIRED,
            ChargeState.BLOCKED_CARD_FROZEN,
        }
    )

    HUMAN_ACTION_TO_STATE: dict[HumanAction, ChargeState] = {
        HumanAction.APPROVE_ONCE: ChargeState.APPROVED_BY_USER,
        HumanAction.APPROVE_AND_UPDATE_RULE: ChargeState.APPROVED_BY_USER,
        HumanAction.REJECT_CHARGE: ChargeState.REJECTED_BY_USER,
        HumanAction.FREEZE_CARD: ChargeState.FROZEN_CARD,
    }

    PENDING_REVIEW_ACTIONS: tuple[HumanAction, ...] = (
        HumanAction.APPROVE_ONCE,
        HumanAction.APPROVE_AND_UPDATE_RULE,
        HumanAction.REJECT_CHARGE,
        HumanAction.FREEZE_CARD,
    )

    def __init__(self, default_ttl_seconds: int = 900) -> None:
        if default_ttl_seconds < 1:
            raise ValueError("default_ttl_seconds must be >= 1")
        self.default_ttl_seconds = default_ttl_seconds

    @staticmethod
    def utc_now(now: Optional[datetime] = None) -> datetime:
        if now is None:
            return datetime.now(timezone.utc)
        if now.tzinfo is None:
            return now.replace(tzinfo=timezone.utc)
        return now.astimezone(timezone.utc)

    def can_transition(self, current: ChargeState, target: ChargeState) -> bool:
        return target in self.ALLOWED_TRANSITIONS.get(current, frozenset())

    def transition(self, current: ChargeState, target: ChargeState) -> ChargeState:
        """Validate and return the next state, raising on any illegal transition."""
        if not self.can_transition(current, target):
            raise InvalidStateTransitionError(current, target)
        return target

    def is_terminal(self, state: ChargeState) -> bool:
        return state in self.TERMINAL_STATES

    def allowed_actions_for(self, state: ChargeState) -> list[HumanAction]:
        if state == ChargeState.PENDING_REVIEW:
            return list(self.PENDING_REVIEW_ACTIONS)
        return []

    def compute_expires_at(
        self,
        created_at: datetime,
        ttl_seconds: Optional[int] = None,
    ) -> datetime:
        """Compute deterministic expiration timestamp for PENDING_REVIEW charges."""
        effective_ttl = self.default_ttl_seconds if ttl_seconds is None else ttl_seconds
        if effective_ttl < 1:
            raise ValueError("ttl_seconds must be >= 1")
        return self.utc_now(created_at) + timedelta(seconds=effective_ttl)

    def is_expired(
        self,
        state: ChargeState,
        expires_at: Optional[datetime],
        now: Optional[datetime] = None,
    ) -> bool:
        """Return True iff the charge is in PENDING_REVIEW and now > expires_at."""
        if state != ChargeState.PENDING_REVIEW or expires_at is None:
            return False
        current_time = self.utc_now(now)
        return current_time > self.utc_now(expires_at)

    def evaluate_expiration(
        self,
        state: ChargeState,
        expires_at: Optional[datetime],
        now: Optional[datetime] = None,
    ) -> ChargeState:
        """Transition PENDING_REVIEW -> EXPIRED if now > expires_at; otherwise keep state."""
        if self.is_expired(state, expires_at, now=now):
            return self.transition(state, ChargeState.EXPIRED)
        return state

    def apply_human_action(
        self,
        event_id: str,
        current_state: ChargeState,
        action: HumanAction,
        expires_at: Optional[datetime],
        now: Optional[datetime] = None,
    ) -> ChargeState:
        """Validate expiration and action legality, returning the next deterministic state."""
        if current_state == ChargeState.EXPIRED:
            raise DecisionExpiredError(event_id, expires_at)

        if self.is_expired(current_state, expires_at, now=now):
            raise DecisionExpiredError(event_id, expires_at)

        if action not in self.allowed_actions_for(current_state):
            raise InvalidHumanActionError(current_state, action)

        target_state = self.HUMAN_ACTION_TO_STATE[action]
        return self.transition(current_state, target_state)
