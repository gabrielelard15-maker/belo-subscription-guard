"""Synthetic seed data and 4 end-to-end demo scenario runners for Hackathon 30x (Belo).

Zero real PII, zero real card numbers, zero hardcoded credentials.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from app.core.pipeline import GuardPipeline
from app.models.schemas import (
    CardChargeEvent,
    CardStatus,
    DemoResetResponse,
    DemoScenarioResponse,
    UserMerchantEntry,
)

DEMO_USER_ID = "usr_demo_01"
DEMO_CARD_ID = "card_demo_01"

VALID_SCENARIO_IDS = (
    "1_normal_recurring",
    "2_price_hike_verified",
    "3_unknown_anomaly_freeze",
    "4_expiration_and_frozen_impact",
)


def _short_uid() -> str:
    return uuid.uuid4().hex[:6]


def seed_demo_data(pipeline: GuardPipeline, *, reset: bool = True) -> DemoResetResponse:
    """Reset the synthetic database and seed usr_demo_01 with 3 baseline subscriptions."""
    if reset:
        pipeline.db.reset_all()

    now = datetime.now(timezone.utc)
    pipeline.db.upsert_user(
        user_id=DEMO_USER_ID,
        display_name="Alex Demo (Perú)",
        home_currency="PEN",
        home_country="PE",
    )
    pipeline.db.set_card_status(
        card_id=DEMO_CARD_ID,
        status=CardStatus.ACTIVE,
        frozen_reason=None,
        user_id=DEMO_USER_ID,
    )

    baseline_entries = [
        UserMerchantEntry(
            user_id=DEMO_USER_ID,
            merchant_key="spotify",
            display_name="Spotify",
            official_domains=["spotify.com", "support.spotify.com"],
            pricing_url="https://support.spotify.com/pe/article/premium-plans/",
            expected_currency="PEN",
            expected_country="PE",
            typical_amount=Decimal("20.90"),
            tolerance_pct=Decimal("15.0"),
            expected_interval_days=30,
            last_charge_at=now - timedelta(days=30),
            auto_approve_max_amount=Decimal("25.00"),
            approved_by_user=True,
            last_verified_at=now - timedelta(days=5),  # Fresh (< 30d): uses private book only
        ),
        UserMerchantEntry(
            user_id=DEMO_USER_ID,
            merchant_key="netflix",
            display_name="Netflix",
            official_domains=["netflix.com", "help.netflix.com"],
            pricing_url="https://help.netflix.com/es/node/24926",
            expected_currency="PEN",
            expected_country="PE",
            typical_amount=Decimal("35.90"),
            tolerance_pct=Decimal("15.0"),
            expected_interval_days=30,
            last_charge_at=now - timedelta(days=30),
            auto_approve_max_amount=Decimal("45.00"),
            approved_by_user=True,
            last_verified_at=now - timedelta(days=35),  # Stale (> 30d): triggers official web check
        ),
        UserMerchantEntry(
            user_id=DEMO_USER_ID,
            merchant_key="icloud",
            display_name="iCloud+",
            official_domains=["icloud.com", "apple.com", "support.apple.com"],
            pricing_url="https://support.apple.com/es-lamr/108047",
            expected_currency="PEN",
            expected_country="PE",
            typical_amount=Decimal("12.90"),
            tolerance_pct=Decimal("15.0"),
            expected_interval_days=30,
            last_charge_at=now - timedelta(days=30),
            auto_approve_max_amount=Decimal("16.00"),
            approved_by_user=True,
            last_verified_at=now - timedelta(days=10),
        ),
    ]

    for entry in baseline_entries:
        pipeline.merchant_book.upsert_for_user(DEMO_USER_ID, entry)

    pipeline.db.append_audit(
        user_id=DEMO_USER_ID,
        card_id=DEMO_CARD_ID,
        action="DEMO_ENVIRONMENT_SEEDED",
        actor="SYSTEM_RULES",
        details={"seeded_merchants": [e.merchant_key for e in baseline_entries]},
        created_at=now,
    )

    return DemoResetResponse(
        status="ok",
        user_id=DEMO_USER_ID,
        card_id=DEMO_CARD_ID,
        seeded_merchants=[e.merchant_key for e in baseline_entries],
        message=(
            "Base de datos sintética reiniciada con usr_demo_01, tarjeta ACTIVE card_demo_01 "
            "y suscripciones base (Spotify S/ 20.90, Netflix S/ 35.90, iCloud+ S/ 12.90)."
        ),
    )


def _ensure_demo_seeded(pipeline: GuardPipeline) -> None:
    if not pipeline.merchant_book.list_for_user(DEMO_USER_ID):
        seed_demo_data(pipeline, reset=False)


async def run_demo_scenario(
    pipeline: GuardPipeline,
    scenario_id: str,
) -> DemoScenarioResponse:
    """Execute one of the 4 end-to-end demo scenarios against the live pipeline."""
    if scenario_id not in VALID_SCENARIO_IDS:
        raise KeyError(
            f"Unknown scenario_id {scenario_id!r}. Valid options: {', '.join(VALID_SCENARIO_IDS)}"
        )

    _ensure_demo_seeded(pipeline)
    now = datetime.now(timezone.utc)

    # Scenario 1: Normal recurring Spotify charge -> AUTO_APPROVED
    if scenario_id == "1_normal_recurring":
        event = CardChargeEvent(
            event_id=f"evt_sc1_{_short_uid()}",
            user_id=DEMO_USER_ID,
            card_id=DEMO_CARD_ID,
            merchant_raw="SPOTIFY*RECURRING PE",
            amount=Decimal("20.90"),
            currency="PEN",
            country_code="PE",
            is_recurring_flag=True,
            timestamp=now,
        )
        decision = await pipeline.process_charge_event(event)
        card = pipeline.belo_adapter.ensure_card(DEMO_CARD_ID, DEMO_USER_ID)
        return DemoScenarioResponse(
            scenario_id=scenario_id,
            title="Cobro recurrente normal (Spotify S/ 20.90)",
            description=(
                "Cobro mensual de Spotify dentro del monto típico, tolerancia, intervalo y país "
                "esperados en el diccionario privado del usuario -> AUTO_APPROVED sin salir a internet."
            ),
            primary_decision=decision,
            card_status_after=card.status,
            notes=[
                f"Fuente de verificación: {decision.merchant_check.source}",
                f"Estado final: {decision.state.value}",
            ],
        )

    # Scenario 2: Netflix price hike +39% & region NL -> PENDING_REVIEW + help.netflix.com verified
    if scenario_id == "2_price_hike_verified":
        event = CardChargeEvent(
            event_id=f"evt_sc2_{_short_uid()}",
            user_id=DEMO_USER_ID,
            card_id=DEMO_CARD_ID,
            merchant_raw="NETFLIX*RECURRING AMSTERDAM",
            amount=Decimal("49.90"),
            currency="PEN",
            country_code="NL",
            is_recurring_flag=True,
            timestamp=now,
        )
        decision = await pipeline.process_charge_event(event)
        card = pipeline.belo_adapter.ensure_card(DEMO_CARD_ID, DEMO_USER_ID)
        return DemoScenarioResponse(
            scenario_id=scenario_id,
            title="Subida de precio verificada en sitio oficial (Netflix S/ 49.90, +39%)",
            description=(
                "Netflix sube de S/ 35.90 a S/ 49.90 (+39%) y llega con descriptor NL. "
                "Se frena en PENDING_REVIEW, verifica help.netflix.com y espera decisión humana."
            ),
            primary_decision=decision,
            card_status_after=card.status,
            notes=[
                f"Dominio validado: {decision.merchant_check.validated_domain}",
                f"Acción sugerida para probar: POST /api/v1/decisions/{decision.event_id}/act",
            ],
        )

    # Scenario 3: Unknown critical charge in foreign currency -> FROZEN_CARD
    if scenario_id == "3_unknown_anomaly_freeze":
        event = CardChargeEvent(
            event_id=f"evt_sc3_{_short_uid()}",
            user_id=DEMO_USER_ID,
            card_id=DEMO_CARD_ID,
            merchant_raw="CRYPTO*FAST-DRAIN LUX",
            amount=Decimal("850.00"),
            currency="USD",
            country_code="LU",
            is_recurring_flag=False,
            timestamp=now,
        )
        decision = await pipeline.process_charge_event(event)
        card = pipeline.belo_adapter.ensure_card(DEMO_CARD_ID, DEMO_USER_ID)
        return DemoScenarioResponse(
            scenario_id=scenario_id,
            title="Anomalía crítica en comercio desconocido (Congelamiento automático)",
            description=(
                "Cobro desconocido 'CRYPTO*FAST-DRAIN LUX' por US$ 850.00 (moneda extranjera, "
                "país LU, sin dominio oficial verificable) -> RISK_CRITICAL -> FROZEN_CARD."
            ),
            primary_decision=decision,
            card_status_after=card.status,
            notes=[
                "La tarjeta card_demo_01 quedó en estado FROZEN de forma 100% determinista.",
                "Para reactivarla explícitamente: POST /api/v1/cards/card_demo_01/unfreeze",
            ],
        )

    # Scenario 4: TTL expiration (2s -> EXPIRED) + Frozen card impact (BLOCKED_CARD_FROZEN)
    notes: list[str] = []
    card = pipeline.belo_adapter.ensure_card(DEMO_CARD_ID, DEMO_USER_ID)
    if card.status == CardStatus.FROZEN:
        pipeline.belo_adapter.unfreeze_card(
            card_id=DEMO_CARD_ID,
            reason="Demo scenario 4 phase A setup: reactivating card to demonstrate TTL expiration",
            expected_user_id=DEMO_USER_ID,
        )
        notes.append("Fase A: tarjeta reactivada brevemente para simular cobro ambiguo con TTL=2s.")

    # Phase A: Ambiguous charge with ttl_seconds=2 -> PENDING_REVIEW -> sleep 2.15s -> EXPIRED
    ambiguous_event = CardChargeEvent(
        event_id=f"evt_sc4_exp_{_short_uid()}",
        user_id=DEMO_USER_ID,
        card_id=DEMO_CARD_ID,
        merchant_raw="ICLOUD*STORAGE DUBLIN",
        amount=Decimal("24.90"),
        currency="PEN",
        country_code="IE",
        is_recurring_flag=True,
        timestamp=now,
        ttl_seconds=2,
    )
    pending_decision = await pipeline.process_charge_event(ambiguous_event)
    notes.append(
        f"Fase A1: cobro ambiguo {pending_decision.event_id} entró en {pending_decision.state.value} con ttl_seconds=2."
    )

    await asyncio.sleep(2.15)
    expire_result = pipeline.expire_pending_decisions(actor="SYSTEM_EXPIRATION_WORKER")
    expired_decision = pipeline.db.get_decision(pending_decision.event_id)
    assert expired_decision is not None
    notes.append(
        f"Fase A2: tras 2s sin respuesta, pasó automáticamente a {expired_decision.state.value} "
        f"(expirados en barrido: {expire_result.expired_count})."
    )

    # Phase B: Freeze card and attempt legitimate Spotify recurring charge -> BLOCKED_CARD_FROZEN
    pipeline.belo_adapter.freeze_card(
        card_id=DEMO_CARD_ID,
        user_id=DEMO_USER_ID,
        reason="Demo scenario 4 phase B: demonstrating real frozen-card impact on recurring charges",
        actor="BELO_CARD_SIM",
    )
    legitimate_event = CardChargeEvent(
        event_id=f"evt_sc4_blk_{_short_uid()}",
        user_id=DEMO_USER_ID,
        card_id=DEMO_CARD_ID,
        merchant_raw="SPOTIFY*RECURRING PE",
        amount=Decimal("20.90"),
        currency="PEN",
        country_code="PE",
        is_recurring_flag=True,
        timestamp=datetime.now(timezone.utc),
    )
    blocked_decision = await pipeline.process_charge_event(legitimate_event)
    card_after = pipeline.belo_adapter.ensure_card(DEMO_CARD_ID, DEMO_USER_ID)
    notes.append(
        f"Fase B: con la tarjeta FROZEN, incluso la suscripción legítima de Spotify ({blocked_decision.event_id}) "
        f"fue detenida con estado {blocked_decision.state.value} y flag CARD_CURRENTLY_FROZEN."
    )
    notes.append("Para volver a aceptar suscripciones: POST /api/v1/cards/card_demo_01/unfreeze")

    return DemoScenarioResponse(
        scenario_id=scenario_id,
        title="Expiración automática (EXPIRED) e impacto real de tarjeta congelada (BLOCKED_CARD_FROZEN)",
        description=(
            "Demuestra (1) que un cobro ambiguo sin respuesta en 2 segundos expira automáticamente "
            "a EXPIRED (nunca se aprueba por silencio) y (2) que mientras la tarjeta sigue FROZEN, "
            "incluso una suscripción legítima es bloqueada como BLOCKED_CARD_FROZEN."
        ),
        primary_decision=blocked_decision,
        additional_decisions=[expired_decision],
        card_status_after=card_after.status,
        notes=notes,
    )
