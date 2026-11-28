"""FastAPI backend for 'Guardia de Suscripciones y Cobros Raros en Tarjeta' (Belo Hackathon 30x)."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import Body, FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import Settings, load_settings
from app.core.pipeline import (
    CardFrozenActionError,
    DecisionNotFoundError,
    DuplicateEventError,
    GuardPipeline,
)
from app.core.state_machine import (
    DecisionExpiredError,
    InvalidHumanActionError,
    InvalidStateTransitionError,
)
from app.models.schemas import (
    CardChargeEvent,
    DemoResetResponse,
    DemoScenarioResponse,
    ExpirePendingRequest,
    ExpirePendingResponse,
    GuardDecisionPayload,
    HumanActionRequest,
    UnfreezeCardRequest,
    UnfreezeCardResponse,
    UserDashboardResponse,
    UserMerchantEntry,
)
from app.seed.demo_scenarios import (
    DEMO_USER_ID,
    VALID_SCENARIO_IDS,
    run_demo_scenario,
    seed_demo_data,
)

logger = logging.getLogger(__name__)

FRONTEND_DIST_DIR = Path(__file__).resolve().parent.parent / "frontend" / "dist"


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    """Factory creating a fully wired FastAPI application with periodic expiration worker."""
    resolved_settings = settings or load_settings()
    pipeline = GuardPipeline(settings=resolved_settings)

    async def _expiration_worker(stop_event: asyncio.Event) -> None:
        interval = max(1, resolved_settings.expiration_poll_interval_seconds)
        while not stop_event.is_set():
            try:
                result = pipeline.expire_pending_decisions(actor="SYSTEM_EXPIRATION_WORKER")
                if result.expired_count > 0:
                    logger.info(
                        "Background worker expired %d pending charge(s): %s",
                        result.expired_count,
                        result.expired_event_ids,
                    )
            except Exception as exc:
                logger.exception("Error inside periodic expiration worker: %s", exc)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval)
            except asyncio.TimeoutError:
                continue

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Auto-seed synthetic demo user only if DB is completely fresh
        if not pipeline.merchant_book.list_for_user(DEMO_USER_ID) and not pipeline.db.list_decisions_by_user(
            DEMO_USER_ID
        ):
            seed_demo_data(pipeline, reset=False)

        stop_event = asyncio.Event()
        worker_task = asyncio.create_task(_expiration_worker(stop_event))
        app.state.pipeline = pipeline
        app.state.settings = resolved_settings
        try:
            yield
        finally:
            stop_event.set()
            worker_task.cancel()
            try:
                await worker_task
            except asyncio.CancelledError:
                pass

    app = FastAPI(
        title=resolved_settings.app_name,
        version=resolved_settings.app_version,
        description=(
            "Backend de Banca Agéntica para Belo (Hackathon 30x). "
            "Combina reglas financieras 100% deterministas, diccionario privado aislado por usuario, "
            "integración con precios públicos de Belo / Twin Stablecoins (Decimal 18d), "
            "verificación web segura anti-SSRF/anti-prompt-injection y capa de explicabilidad LLM."
        ),
        lifespan=lifespan,
    )
    app.state.pipeline = pipeline
    app.state.settings = resolved_settings

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def _get_pipeline(request: Request) -> GuardPipeline:
        return request.app.state.pipeline

    # ---- Health & Reference Prices ----

    @app.get("/health", tags=["System"])
    async def health(request: Request) -> dict[str, Any]:
        p = _get_pipeline(request)
        return {
            "status": "ok",
            "service": resolved_settings.app_name,
            "version": resolved_settings.app_version,
            "llm_provider_active": p.llm_analyst.resolve_active_provider(),
            "belo_price_mode": p.belo_adapter.price_mode,
            "belo_card_provider_active": p.belo_adapter.resolve_card_provider(),
            "belo_mcp_url": p.belo_adapter.mcp_client.mcp_url,
            "web_verifier_mode": p.web_verifier.mode,
            "expiration_poll_seconds": resolved_settings.expiration_poll_interval_seconds,
        }

    @app.get("/api/v1/belo/mcp-status", tags=["Belo MCP"])
    async def get_belo_mcp_status(request: Request) -> dict[str, Any]:
        """Inspect Belo B2B MCP connector status, OAuth 2.1 metadata, and deterministic boundary."""
        p = _get_pipeline(request)
        return p.belo_adapter.get_mcp_status()

    @app.get("/api/v1/prices", tags=["Belo Reference Prices"])
    async def get_reference_prices(request: Request, refresh: bool = False) -> dict[str, Any]:
        """Inspect live/cached Belo reference rates including Twin Stablecoins (PERt / ARGt)."""
        p = _get_pipeline(request)
        rates, source = await p.belo_adapter.get_reference_rates(force_refresh=refresh)
        return {
            "source": source,
            "rates_units_per_usd": {
                code: {"rate": str(rate), "pair": pair} for code, (rate, pair) in sorted(rates.items())
            },
        }

    # ---- Core Required Endpoints ----

    @app.post(
        "/api/v1/webhooks/charge",
        response_model=GuardDecisionPayload,
        status_code=status.HTTP_200_OK,
        tags=["Charge Guard"],
    )
    async def receive_charge_webhook(
        event: CardChargeEvent,
        request: Request,
    ) -> GuardDecisionPayload:
        """Process an incoming card charge event through the full guard pipeline."""
        p = _get_pipeline(request)
        try:
            return await p.process_charge_event(event)
        except DuplicateEventError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    @app.post(
        "/api/v1/decisions/{event_id}/act",
        response_model=GuardDecisionPayload,
        tags=["Charge Guard"],
    )
    async def act_on_decision(
        event_id: str,
        body: HumanActionRequest,
        request: Request,
    ) -> GuardDecisionPayload:
        """Apply a human decision (APPROVE_ONCE, APPROVE_AND_UPDATE_RULE, REJECT_CHARGE, FREEZE_CARD)."""
        p = _get_pipeline(request)
        try:
            decision = p.apply_human_action(
                event_id=event_id,
                user_id=body.user_id,
                action=body.action,
            )
            if body.action.value == "FREEZE_CARD":
                await p.belo_adapter.sync_card_status_with_mcp(
                    card_id=decision.card_id,
                    user_id=decision.user_id,
                    action="freeze",
                    reason=f"Manual card freeze by user on event {decision.event_id}",
                    event_id=decision.event_id,
                )
            return decision
        except DecisionNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
        except DecisionExpiredError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        except (InvalidHumanActionError, InvalidStateTransitionError, CardFrozenActionError) as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    @app.post(
        "/api/v1/maintenance/expire-pending",
        response_model=ExpirePendingResponse,
        tags=["Maintenance"],
    )
    async def force_expire_pending(
        request: Request,
        body: Optional[ExpirePendingRequest] = Body(default=None),
    ) -> ExpirePendingResponse:
        """Force immediate evaluation of all overdue PENDING_REVIEW charges."""
        p = _get_pipeline(request)
        as_of = body.as_of if body is not None else None
        return p.expire_pending_decisions(as_of=as_of, actor="MANUAL_MAINTENANCE_ENDPOINT")

    async def _handle_unfreeze_card(
        card_id: str,
        request: Request,
        body: Optional[UnfreezeCardRequest] = None,
    ) -> UnfreezeCardResponse:
        p = _get_pipeline(request)
        req = body or UnfreezeCardRequest()
        try:
            prev_status, card = p.belo_adapter.unfreeze_card(
                card_id=card_id,
                reason=req.reason,
                expected_user_id=req.user_id,
            )
            await p.belo_adapter.sync_card_status_with_mcp(
                card_id=card.card_id,
                user_id=card.user_id,
                action="unfreeze",
                reason=req.reason,
            )
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

        return UnfreezeCardResponse(
            card_id=card.card_id,
            user_id=card.user_id,
            previous_status=prev_status,
            card_status=card.status,
            updated_at=card.updated_at,
            message=(
                f"Tarjeta {card.card_id} reactivada ({prev_status.value} -> {card.status.value}). "
                f"Ya puede procesar suscripciones y cobros normales."
            ),
        )

    @app.post(
        "/api/v1/cards/{card_id}/unfreeze",
        response_model=UnfreezeCardResponse,
        tags=["Cards"],
    )
    async def unfreeze_card(
        card_id: str,
        request: Request,
        body: Optional[UnfreezeCardRequest] = Body(default=None),
    ) -> UnfreezeCardResponse:
        """Reactivate a frozen Belo card explicitly."""
        return await _handle_unfreeze_card(card_id, request, body)

    @app.post(
        "/cards/{card_id}/unfreeze",
        response_model=UnfreezeCardResponse,
        include_in_schema=False,
    )
    async def unfreeze_card_alias(
        card_id: str,
        request: Request,
        body: Optional[UnfreezeCardRequest] = Body(default=None),
    ) -> UnfreezeCardResponse:
        """Compatibility alias for shorthand /cards/{card_id}/unfreeze path."""
        return await _handle_unfreeze_card(card_id, request, body)

    @app.get(
        "/api/v1/users/{user_id}/dashboard",
        response_model=UserDashboardResponse,
        tags=["Dashboard"],
    )
    async def get_dashboard(user_id: str, request: Request) -> UserDashboardResponse:
        """Return card status, decision history, isolated merchant dictionary, and savings metrics."""
        p = _get_pipeline(request)
        return p.get_user_dashboard(user_id)

    # ---- Isolated Per-User Merchant Dictionary CRUD ----

    @app.get(
        "/api/v1/users/{user_id}/merchants",
        response_model=list[UserMerchantEntry],
        tags=["Private Merchant Book"],
    )
    async def list_user_merchants(user_id: str, request: Request) -> list[UserMerchantEntry]:
        p = _get_pipeline(request)
        return p.merchant_book.list_for_user(user_id)

    @app.put(
        "/api/v1/users/{user_id}/merchants/{merchant_key}",
        response_model=UserMerchantEntry,
        tags=["Private Merchant Book"],
    )
    async def upsert_user_merchant(
        user_id: str,
        merchant_key: str,
        entry: UserMerchantEntry,
        request: Request,
    ) -> UserMerchantEntry:
        if entry.merchant_key != merchant_key.strip().lower():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Path merchant_key must match body.merchant_key",
            )
        p = _get_pipeline(request)
        try:
            return p.merchant_book.upsert_for_user(user_id, entry)
        except PermissionError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    @app.delete(
        "/api/v1/users/{user_id}/merchants/{merchant_key}",
        tags=["Private Merchant Book"],
    )
    async def delete_user_merchant(
        user_id: str,
        merchant_key: str,
        request: Request,
    ) -> dict[str, Any]:
        p = _get_pipeline(request)
        deleted = p.merchant_book.delete_for_user(user_id, merchant_key)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Merchant {merchant_key!r} not found for user {user_id!r}",
            )
        return {"deleted": True, "user_id": user_id, "merchant_key": merchant_key}

    # ---- Demo Reset & 4 End-to-End Scenarios ----

    @app.post(
        "/api/v1/demo/reset",
        response_model=DemoResetResponse,
        tags=["Demo Scenarios"],
    )
    async def demo_reset(request: Request) -> DemoResetResponse:
        """Reset synthetic database and seed usr_demo_01 with Spotify, Netflix, and iCloud+."""
        p = _get_pipeline(request)
        return seed_demo_data(p, reset=True)

    @app.post(
        "/api/v1/demo/run-scenario/{scenario_id}",
        response_model=DemoScenarioResponse,
        tags=["Demo Scenarios"],
    )
    async def demo_run_scenario(
        scenario_id: str,
        request: Request,
    ) -> DemoScenarioResponse:
        """Execute one of the 4 end-to-end hackathon demo scenarios."""
        p = _get_pipeline(request)
        try:
            return await run_demo_scenario(p, scenario_id)
        except KeyError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"{exc}. Available scenarios: {list(VALID_SCENARIO_IDS)}",
            ) from exc

    # ---- Unified Static Frontend (serves frontend/dist when built, without breaking API/docs) ----

    dist_root = FRONTEND_DIST_DIR.resolve()
    index_file = dist_root / "index.html"
    if dist_root.is_dir() and index_file.is_file():
        assets_dir = dist_root / "assets"
        if assets_dir.is_dir():
            app.mount(
                "/assets",
                StaticFiles(directory=str(assets_dir)),
                name="frontend_assets",
            )

        @app.get("/", include_in_schema=False)
        async def serve_frontend_index() -> FileResponse:
            return FileResponse(index_file)

        @app.get("/{full_path:path}", include_in_schema=False)
        async def serve_frontend_spa(full_path: str) -> FileResponse:
            if full_path == "api" or full_path.startswith("api/"):
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="API endpoint not found",
                )
            candidate = (dist_root / full_path).resolve()
            if candidate.is_relative_to(dist_root) and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(index_file)

    return app


app = create_app()
