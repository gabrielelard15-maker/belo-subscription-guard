"""Deterministic orchestration pipeline tying Belo, Rules Engine, Web Verifier, LLM, and FSM."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from app.config import Settings
from app.core.rules_engine import RulesEngine
from app.core.state_machine import (
    DecisionExpiredError,
    StateMachine,
)
from app.models.schemas import (
    CardChargeEvent,
    CardStatus,
    ChargeState,
    DashboardMetrics,
    ExpirePendingResponse,
    GuardDecisionPayload,
    HumanAction,
    MerchantCheckResult,
    QUANTIZE_2,
    UserDashboardResponse,
    WebVerificationArtifact,
)
from app.services.belo_adapter import BeloAdapter
from app.services.belo_mcp_client import BeloMCPClient
from app.services.llm_analyst import LLMAnalystService
from app.services.merchant_book import MerchantBookService
from app.services.web_verifier import WebVerifierService, normalize_merchant_key
from app.storage.database import Database


class DuplicateEventError(Exception):
    """Raised when an event_id has already been processed."""


class DecisionNotFoundError(Exception):
    """Raised when an event_id is not found."""


class CardFrozenActionError(Exception):
    """Raised when a user tries to approve a pending charge while the card is frozen."""


class GuardPipeline:
    """Executes the end-to-end deterministic charge guard pipeline.

    Pipeline sequence for incoming card charges:
      Belo price normalization -> Private Merchant Book -> Deterministic Rules Engine
      -> State Machine validation -> Bounded Official Web Verifier -> LLM Explainer
      -> Deterministic Card / Dictionary Side Effects -> Atomic Persistence & Audit Log
    """

    def __init__(self, settings: Settings, db: Optional[Database] = None) -> None:
        self.settings = settings
        self.db = db or Database(settings.database_path)
        self.state_machine = StateMachine(default_ttl_seconds=settings.default_ttl_seconds)
        self.rules_engine = RulesEngine(
            critical_unknown_amount_usd=settings.critical_unknown_amount_usd,
            critical_amount_jump_pct=settings.critical_amount_jump_pct,
            verification_freshness_days=settings.merchant_verification_freshness_days,
        )
        self.merchant_book = MerchantBookService(
            db=self.db,
            rule_update_headroom_multiplier=settings.rule_update_headroom_multiplier,
        )
        self.belo_adapter = BeloAdapter(
            db=self.db,
            price_api_url=settings.belo_price_api_url,
            price_mode=settings.belo_price_mode,
            cache_ttl_seconds=settings.belo_price_cache_ttl_seconds,
            http_timeout_seconds=settings.belo_http_timeout_seconds,
            card_provider=settings.belo_card_provider,
            mcp_client=BeloMCPClient(
                mcp_url=settings.belo_mcp_url,
                access_token=settings.belo_mcp_access_token,
                timeout_seconds=settings.belo_mcp_timeout_seconds,
            ),
        )
        self.web_verifier = WebVerifierService(
            mode=settings.web_verifier_mode,
            tavily_api_key=settings.tavily_api_key,
            http_timeout_seconds=settings.web_http_timeout_seconds,
            max_snippet_chars=settings.max_web_snippet_chars,
            verification_freshness_days=settings.merchant_verification_freshness_days,
        )
        self.llm_analyst = LLMAnalystService(
            provider=settings.llm_provider,
            gemini_api_key=settings.gemini_api_key,
            gemini_model=settings.gemini_model,
            openai_api_key=settings.openai_api_key,
            openai_model=settings.openai_model,
            openai_base_url=settings.openai_base_url,
            anthropic_api_key=settings.anthropic_api_key,
            anthropic_model=settings.anthropic_model,
            ollama_base_url=settings.ollama_base_url,
            ollama_model=settings.ollama_model,
            timeout_seconds=settings.llm_timeout_seconds,
            max_tool_steps=settings.agent_max_tool_steps,
        )

    async def process_charge_event(
        self,
        event: CardChargeEvent,
        *,
        now: Optional[datetime] = None,
    ) -> GuardDecisionPayload:
        """Process a card charge webhook through the full deterministic + bounded-AI pipeline."""
        created_at = self.state_machine.utc_now(now)

        if self.db.get_decision(event.event_id) is not None:
            raise DuplicateEventError(f"Event {event.event_id} has already been processed")

        # Ensure card exists and strictly enforce user ownership
        card = self.belo_adapter.ensure_card(card_id=event.card_id, user_id=event.user_id)
        if card.user_id != event.user_id:
            raise PermissionError(
                f"Card {event.card_id} belongs to another user, not {event.user_id}"
            )

        user_profile = self.db.get_user(event.user_id)
        merchant_key = normalize_merchant_key(event.merchant_raw)

        # Audit initial RECEIVED state
        self.db.append_audit(
            user_id=event.user_id,
            event_id=event.event_id,
            card_id=event.card_id,
            previous_state=None,
            new_state=ChargeState.RECEIVED.value,
            action="CHARGE_WEBHOOK_RECEIVED",
            actor="SYSTEM_RULES",
            details={
                "merchant_raw": event.merchant_raw,
                "merchant_key": merchant_key,
                "amount": str(event.amount),
                "currency": event.currency,
                "country_code": event.country_code,
            },
            created_at=created_at,
        )

        # 1. Belo reference price normalization (exact Decimal, Twin stablecoin aware)
        price_norm = await self.belo_adapter.normalize_to_usd(event.amount, event.currency)

        # 2. Per-user private merchant book lookup (strictly scoped by user_id)
        merchant_entry = self.merchant_book.get_for_user(event.user_id, merchant_key)
        amount_in_expected_currency: Optional[Decimal] = None
        if (
            merchant_entry is not None
            and event.currency.upper() != merchant_entry.expected_currency.upper()
        ):
            amount_in_expected_currency, _ = await self.belo_adapter.convert_currency(
                event.amount,
                event.currency,
                merchant_entry.expected_currency,
            )

        # 3. 100% Deterministic Rules Engine evaluation
        rules_result = self.rules_engine.evaluate(
            event=event,
            card_status=card.status,
            merchant_entry=merchant_entry,
            normalized_usd_amount=price_norm.normalized_usd_amount,
            amount_in_expected_currency=amount_in_expected_currency,
            user_home_currency=user_profile["home_currency"],
            user_home_country=user_profile["home_country"],
            now=created_at,
        )

        # 4. Validate deterministic transition from RECEIVED
        final_state = self.state_machine.transition(
            ChargeState.RECEIVED,
            rules_result.target_state,
        )

        # 5. Private dictionary / bounded official web verification (skipped if card frozen)
        if final_state == ChargeState.BLOCKED_CARD_FROZEN:
            web_artifact = WebVerificationArtifact(
                source="card_frozen_short_circuit",
                candidate_domains=[],
                validated_domain=None,
                validated_url=None,
                domain_verified=False,
                used_external_web=False,
                sanitized_wrapped_text="",
                raw_pricing_hint="Tarjeta congelada: cobro rechazado antes de verificar comercio.",
                security_notes=["SHORT_CIRCUIT_CARD_FROZEN"],
            )
        else:
            web_artifact = await self.web_verifier.verify_merchant(
                merchant_key=merchant_key,
                merchant_entry=merchant_entry,
                force_web_refresh=rules_result.needs_web_verification,
                now=created_at,
            )

        # 6. Layer 2 Read-Only Investigator Agent (ONLY invoked on ambiguous PENDING_REVIEW; 0 tokens on Layer 1)
        if final_state == ChargeState.PENDING_REVIEW:
            async def _read_only_tool_executor(tool_name: str, args: dict[str, object]) -> dict[str, object]:
                if tool_name == "buscar_en_diccionario":
                    mk = str(args.get("merchant_key") or merchant_key).strip().lower()
                    found_entry = self.merchant_book.get_for_user(event.user_id, mk)
                    if found_entry is None:
                        return {"found": False, "user_id": event.user_id, "merchant_key": mk}
                    return {
                        "found": True,
                        "merchant_key": found_entry.merchant_key,
                        "display_name": found_entry.display_name,
                        "expected_currency": found_entry.expected_currency,
                        "expected_country": found_entry.expected_country,
                        "typical_amount": f"{found_entry.typical_amount:.2f}",
                        "tolerance_pct": f"{found_entry.tolerance_pct:.1f}",
                        "auto_approve_max_amount": f"{found_entry.auto_approve_max_amount:.2f}",
                        "expected_interval_days": found_entry.expected_interval_days,
                    }

                if tool_name == "consultar_precio_belo_fx":
                    amt_str = str(args.get("amount") or event.amount)
                    from_cur = str(args.get("from_currency") or event.currency)
                    to_cur = str(args.get("to_currency") or "USD")
                    converted, src = await self.belo_adapter.convert_currency(
                        Decimal(amt_str), from_cur, to_cur
                    )
                    return {
                        "original_amount": amt_str,
                        "from_currency": from_cur,
                        "to_currency": to_cur,
                        "converted_amount": f"{converted:.2f}",
                        "source": src,
                    }

                if tool_name == "verificar_web_oficial":
                    mk = str(args.get("merchant_key") or merchant_key).strip().lower()
                    if mk == merchant_key:
                        art = web_artifact
                    else:
                        art = await self.web_verifier.verify_merchant(
                            merchant_key=mk,
                            merchant_entry=self.merchant_book.get_for_user(event.user_id, mk),
                            force_web_refresh=True,
                            now=created_at,
                        )
                    return {
                        "source": art.source,
                        "domain_verified": art.domain_verified,
                        "validated_domain": art.validated_domain,
                        "pricing_hint": art.raw_pricing_hint,
                        "sanitized_web_data": art.sanitized_wrapped_text,
                    }

                if tool_name == "leer_ultimos_movimientos":
                    lim = min(10, max(1, int(args.get("limit") or 5)))
                    recent = self.db.list_decisions_by_user(event.user_id)[:lim]
                    return {
                        "count": len(recent),
                        "recent_charges": [
                            {
                                "event_id": r.event_id,
                                "merchant_key": r.merchant_key,
                                "amount": f"{r.amount:.2f}",
                                "currency": r.currency,
                                "state": r.state.value,
                                "created_at": r.created_at.isoformat(),
                            }
                            for r in recent
                        ],
                    }

                return {"error": f"Unknown read-only tool: {tool_name}"}

            investigation = await self.llm_analyst.investigate_pending_charge(
                event=event,
                merchant_key=merchant_key,
                merchant_entry=merchant_entry,
                rules_result=rules_result,
                web_artifact=web_artifact,
                normalized_usd_amount=price_norm.normalized_usd_amount,
                tool_executor=_read_only_tool_executor,
            )
        else:
            investigation = self.llm_analyst.explain_layer1_deterministic(
                event=event,
                merchant_key=merchant_key,
                merchant_entry=merchant_entry,
                rules_result=rules_result,
                web_artifact=web_artifact,
                normalized_usd_amount=price_norm.normalized_usd_amount,
            )
        llm_output = investigation.output

        # 7. Deterministic execution side effects (card freeze, authorization, TTL window)
        card_status_after = card.status
        expires_at: Optional[datetime] = None

        if final_state == ChargeState.FROZEN_CARD:
            freeze_reason = (
                f"Automatic critical anomaly freeze on event {event.event_id} "
                f"({', '.join(rules_result.deterministic_flags)})"
            )
            frozen_card = self.belo_adapter.freeze_card(
                card_id=event.card_id,
                user_id=event.user_id,
                reason=freeze_reason,
                event_id=event.event_id,
                actor="SYSTEM_RULES",
            )
            await self.belo_adapter.sync_card_status_with_mcp(
                card_id=event.card_id,
                user_id=event.user_id,
                action="freeze",
                reason=freeze_reason,
                event_id=event.event_id,
            )
            card_status_after = frozen_card.status
            self.belo_adapter.record_card_authorization(
                user_id=event.user_id,
                card_id=event.card_id,
                event_id=event.event_id,
                approved=False,
                reason="RISK_CRITICAL_AUTO_FREEZE",
            )
        elif final_state == ChargeState.BLOCKED_CARD_FROZEN:
            card_status_after = CardStatus.FROZEN
            self.belo_adapter.record_card_authorization(
                user_id=event.user_id,
                card_id=event.card_id,
                event_id=event.event_id,
                approved=False,
                reason="CARD_CURRENTLY_FROZEN",
            )
        elif final_state == ChargeState.AUTO_APPROVED:
            self.belo_adapter.record_card_authorization(
                user_id=event.user_id,
                card_id=event.card_id,
                event_id=event.event_id,
                approved=True,
                reason="DETERMINISTIC_RULES_PASSED",
            )
            self.merchant_book.record_approved_charge(
                user_id=event.user_id,
                merchant_key=merchant_key,
                charged_at=event.timestamp,
            )
        elif final_state == ChargeState.PENDING_REVIEW:
            expires_at = self.state_machine.compute_expires_at(
                created_at,
                ttl_seconds=event.ttl_seconds,
            )

        decision = GuardDecisionPayload(
            event_id=event.event_id,
            user_id=event.user_id,
            card_id=event.card_id,
            card_status=card_status_after,
            merchant_raw=event.merchant_raw,
            merchant_key=merchant_key,
            amount=event.amount,
            currency=event.currency,
            normalized_usd_amount=price_norm.normalized_usd_amount,
            reference_price_source=price_norm.reference_price_source,
            deterministic_flags=rules_result.deterministic_flags,
            risk_level=rules_result.risk_level,
            merchant_check=MerchantCheckResult(
                source=web_artifact.source,
                validated_domain=web_artifact.validated_domain,
                domain_verified=web_artifact.domain_verified,
                pricing_summary=llm_output.pricing_summary,
            ),
            state=final_state,
            created_at=created_at,
            expires_at=expires_at,
            human_explanation=llm_output.human_explanation,
            allowed_actions=self.state_machine.allowed_actions_for(final_state),
        )

        self.db.save_decision(decision, event=event)
        self.db.append_audit(
            user_id=event.user_id,
            event_id=event.event_id,
            card_id=event.card_id,
            previous_state=ChargeState.RECEIVED.value,
            new_state=final_state.value,
            action="DETERMINISTIC_DECISION_FINALIZED",
            actor="SYSTEM_RULES",
            details={
                "risk_level": rules_result.risk_level.value,
                "flags": rules_result.deterministic_flags,
                "normalized_usd_amount": str(price_norm.normalized_usd_amount),
                "belo_pair_used": price_norm.belo_pair_used,
                "twin_atomic_units": str(price_norm.twin_atomic_units),
                "llm_classification": llm_output.contextual_classification,
                "web_security_notes": web_artifact.security_notes,
                "investigation_trace": investigation.to_audit_dict(),
            },
            created_at=created_at,
        )
        return decision

    def apply_human_action(
        self,
        *,
        event_id: str,
        user_id: str,
        action: HumanAction,
        now: Optional[datetime] = None,
    ) -> GuardDecisionPayload:
        """Apply an explicit user action to a PENDING_REVIEW decision with strict guards."""
        eval_now = self.state_machine.utc_now(now)
        found = self.db.get_decision_with_event_meta(event_id)
        if found is None:
            raise DecisionNotFoundError(f"Decision not found: {event_id}")

        decision, meta = found
        if decision.user_id != user_id:
            raise PermissionError(
                f"User {user_id!r} cannot act on decision {event_id!r} belonging to another user"
            )

        # If already past TTL, transition to EXPIRED immediately before rejecting the action
        if decision.state == ChargeState.PENDING_REVIEW and self.state_machine.is_expired(
            decision.state, decision.expires_at, now=eval_now
        ):
            self._expire_single_decision(decision, eval_now=eval_now, actor="SYSTEM_EXPIRATION_GUARD")
            raise DecisionExpiredError(event_id, decision.expires_at)

        new_state = self.state_machine.apply_human_action(
            event_id=event_id,
            current_state=decision.state,
            action=action,
            expires_at=decision.expires_at,
            now=eval_now,
        )

        card = self.belo_adapter.ensure_card(card_id=decision.card_id, user_id=decision.user_id)
        if action in (HumanAction.APPROVE_ONCE, HumanAction.APPROVE_AND_UPDATE_RULE):
            if card.status == CardStatus.FROZEN:
                raise CardFrozenActionError(
                    f"Card {decision.card_id} is currently FROZEN. "
                    f"Unfreeze it via POST /api/v1/cards/{decision.card_id}/unfreeze before approving charges."
                )

        updated_card_status = card.status
        updated_explanation = decision.human_explanation
        audit_details: dict[str, object] = {"human_action": action.value}

        if action == HumanAction.APPROVE_ONCE:
            self.belo_adapter.record_card_authorization(
                user_id=decision.user_id,
                card_id=decision.card_id,
                event_id=decision.event_id,
                approved=True,
                reason="USER_APPROVE_ONCE",
            )
            self.merchant_book.record_approved_charge(
                user_id=decision.user_id,
                merchant_key=decision.merchant_key,
                charged_at=meta["event_timestamp"],
            )
            updated_explanation = (
                f"Cobro de {decision.merchant_raw} por {decision.currency} {decision.amount:.2f} "
                f"aprobado una sola vez por el usuario. Tus reglas previas no fueron modificadas."
            )

        elif action == HumanAction.APPROVE_AND_UPDATE_RULE:
            self.belo_adapter.record_card_authorization(
                user_id=decision.user_id,
                card_id=decision.card_id,
                event_id=decision.event_id,
                approved=True,
                reason="USER_APPROVE_AND_UPDATE_RULE",
            )
            existing_entry = self.merchant_book.get_for_user(
                decision.user_id, decision.merchant_key
            )
            display_name = (
                existing_entry.display_name
                if existing_entry
                else decision.merchant_key.replace("_", " ").title()
            )
            updated_rule = self.merchant_book.approve_and_update_rule(
                user_id=decision.user_id,
                merchant_key=decision.merchant_key,
                display_name=display_name,
                new_amount=decision.amount,
                currency=decision.currency,
                country_code=meta["country_code"],
                charged_at=meta["event_timestamp"],
                validated_domain=decision.merchant_check.validated_domain,
                verified_at=eval_now,
            )
            audit_details["updated_typical_amount"] = str(updated_rule.typical_amount)
            audit_details["updated_auto_approve_max_amount"] = str(
                updated_rule.auto_approve_max_amount
            )
            updated_explanation = (
                f"Cobro aprobado y regla privada actualizada para {updated_rule.display_name}: "
                f"nuevo monto típico {updated_rule.expected_currency} {updated_rule.typical_amount:.2f} "
                f"y tope automático {updated_rule.expected_currency} {updated_rule.auto_approve_max_amount:.2f}."
            )

        elif action == HumanAction.REJECT_CHARGE:
            self.belo_adapter.record_card_authorization(
                user_id=decision.user_id,
                card_id=decision.card_id,
                event_id=decision.event_id,
                approved=False,
                reason="USER_REJECTED_CHARGE",
            )
            updated_explanation = (
                f"Cobro de {decision.merchant_raw} por {decision.currency} {decision.amount:.2f} "
                f"rechazado manualmente por el usuario. Tu tarjeta {decision.card_id} permanece ACTIVE."
            )

        elif action == HumanAction.FREEZE_CARD:
            self.belo_adapter.record_card_authorization(
                user_id=decision.user_id,
                card_id=decision.card_id,
                event_id=decision.event_id,
                approved=False,
                reason="USER_FROZE_CARD",
            )
            frozen_card = self.belo_adapter.freeze_card(
                card_id=decision.card_id,
                user_id=decision.user_id,
                reason=f"Manual card freeze triggered by user on event {decision.event_id}",
                event_id=decision.event_id,
                actor="USER",
            )
            updated_card_status = frozen_card.status
            updated_explanation = (
                f"Cobro rechazado y tarjeta {decision.card_id} congelada manualmente. "
                f"Todos los nuevos cobros quedarán bloqueados hasta que la reactives."
            )

        updated_decision = decision.model_copy(
            update={
                "state": new_state,
                "card_status": updated_card_status,
                "allowed_actions": self.state_machine.allowed_actions_for(new_state),
                "human_explanation": updated_explanation,
            }
        )
        self.db.save_decision(updated_decision)
        self.db.append_audit(
            user_id=decision.user_id,
            event_id=decision.event_id,
            card_id=decision.card_id,
            previous_state=decision.state.value,
            new_state=new_state.value,
            action=f"HUMAN_ACTION_{action.value}",
            actor="USER",
            details=audit_details,
            created_at=eval_now,
        )
        return updated_decision

    def _expire_single_decision(
        self,
        decision: GuardDecisionPayload,
        *,
        eval_now: datetime,
        actor: str,
    ) -> GuardDecisionPayload:
        new_state = self.state_machine.transition(decision.state, ChargeState.EXPIRED)
        self.belo_adapter.record_card_authorization(
            user_id=decision.user_id,
            card_id=decision.card_id,
            event_id=decision.event_id,
            approved=False,
            reason="APPROVAL_AND_QUOTE_WINDOW_EXPIRED",
        )
        updated = decision.model_copy(
            update={
                "state": new_state,
                "allowed_actions": [],
                "human_explanation": (
                    f"La ventana de aprobación y cotización para {decision.merchant_raw} "
                    f"({decision.currency} {decision.amount:.2f}) expiró sin respuesta. "
                    f"El cobro pasó automáticamente a EXPIRED (nunca se aprueba por silencio)."
                ),
            }
        )
        self.db.save_decision(updated)
        self.db.append_audit(
            user_id=decision.user_id,
            event_id=decision.event_id,
            card_id=decision.card_id,
            previous_state=ChargeState.PENDING_REVIEW.value,
            new_state=ChargeState.EXPIRED.value,
            action="DECISION_WINDOW_EXPIRED",
            actor=actor,
            details={
                "reason": "approval_and_quote_window_expired",
                "expires_at": decision.expires_at.isoformat() if decision.expires_at else None,
                "expired_at": eval_now.isoformat(),
            },
            created_at=eval_now,
        )
        return updated

    def expire_pending_decisions(
        self,
        *,
        as_of: Optional[datetime] = None,
        actor: str = "SYSTEM_EXPIRATION_WORKER",
    ) -> ExpirePendingResponse:
        """Deterministically transition all overdue PENDING_REVIEW decisions to EXPIRED."""
        eval_now = self.state_machine.utc_now(as_of)
        pending = self.db.list_pending_decisions()
        expired_ids: list[str] = []

        for decision in pending:
            if self.state_machine.is_expired(decision.state, decision.expires_at, now=eval_now):
                self._expire_single_decision(decision, eval_now=eval_now, actor=actor)
                expired_ids.append(decision.event_id)

        return ExpirePendingResponse(
            evaluated_at=eval_now,
            expired_count=len(expired_ids),
            expired_event_ids=expired_ids,
        )

    def get_user_dashboard(self, user_id: str) -> UserDashboardResponse:
        """Return isolated dashboard state, history, private merchant book, and savings metrics."""
        # Always settle overdue pending items before rendering dashboard state
        self.expire_pending_decisions(actor="SYSTEM_DASHBOARD_SYNC")

        user_profile = self.db.get_user(user_id)
        cards = self.db.list_user_cards(user_id)
        merchant_book = self.merchant_book.list_for_user(user_id)
        decisions = self.db.list_decisions_by_user(user_id)
        audit_entries = self.db.list_audit_by_user(user_id, limit=100)

        counts = {state: 0 for state in ChargeState}
        protected_usd = Decimal("0.00")
        protected_states = {
            ChargeState.REJECTED_BY_USER,
            ChargeState.FROZEN_CARD,
            ChargeState.EXPIRED,
            ChargeState.BLOCKED_CARD_FROZEN,
        }
        for d in decisions:
            counts[d.state] += 1
            if d.state in protected_states:
                protected_usd += d.normalized_usd_amount

        metrics = DashboardMetrics(
            total_events=len(decisions),
            auto_approved_count=counts[ChargeState.AUTO_APPROVED],
            pending_review_count=counts[ChargeState.PENDING_REVIEW],
            approved_by_user_count=counts[ChargeState.APPROVED_BY_USER],
            rejected_by_user_count=counts[ChargeState.REJECTED_BY_USER],
            frozen_card_triggers_count=counts[ChargeState.FROZEN_CARD],
            expired_count=counts[ChargeState.EXPIRED],
            blocked_while_frozen_count=counts[ChargeState.BLOCKED_CARD_FROZEN],
            estimated_usd_protected=protected_usd.quantize(QUANTIZE_2),
        )

        return UserDashboardResponse(
            user_id=user_id,
            home_currency=user_profile["home_currency"],
            home_country=user_profile["home_country"],
            cards=cards,
            merchant_book=merchant_book,
            decisions=decisions,
            audit_log=audit_entries,
            metrics=metrics,
        )
