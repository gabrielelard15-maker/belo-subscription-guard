import type {
  BeloMCPStatusResponse,
  CardChargeEventInput,
  DemoResetResponse,
  DemoScenarioResponse,
  ExpirePendingResponse,
  GuardDecisionPayload,
  HumanAction,
  ReferencePricesResponse,
  ScenarioId,
  UnfreezeCardResponse,
  UserDashboardResponse,
} from "../types/api";

export const DEMO_USER_ID = "usr_demo_01";
export const DEMO_CARD_ID = "card_demo_01";

function resolveApiBaseUrl(): string {
  const configured = import.meta.env.VITE_API_BASE_URL;
  if (typeof configured === "string" && configured.trim().length > 0) {
    return configured.trim().replace(/\/+$/, "");
  }
  // In Vite dev mode, target FastAPI default localhost:8000;
  // in unified production build served by FastAPI, use same-origin relative paths.
  return import.meta.env.DEV ? "http://localhost:8000" : "";
}

export const API_BASE_URL = resolveApiBaseUrl();

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const url = `${API_BASE_URL}${path}`;
  const response = await fetch(url, {
    ...init,
    headers: {
      Accept: "application/json",
      ...(init?.body ? { "Content-Type": "application/json" } : {}),
      ...(init?.headers ?? {}),
    },
  });

  if (!response.ok) {
    let detail = `Error HTTP ${response.status}`;
    try {
      const payload = (await response.json()) as { detail?: string };
      if (payload?.detail) {
        detail = typeof payload.detail === "string" ? payload.detail : JSON.stringify(payload.detail);
      }
    } catch {
      // keep fallback HTTP error message
    }
    throw new ApiError(response.status, detail);
  }

  return (await response.json()) as T;
}

export function fetchDashboard(userId: string = DEMO_USER_ID): Promise<UserDashboardResponse> {
  return requestJson<UserDashboardResponse>(`/api/v1/users/${encodeURIComponent(userId)}/dashboard`);
}

export function fetchReferencePrices(refresh = false): Promise<ReferencePricesResponse> {
  const query = refresh ? "?refresh=true" : "";
  return requestJson<ReferencePricesResponse>(`/api/v1/prices${query}`);
}

export function resetDemo(): Promise<DemoResetResponse> {
  return requestJson<DemoResetResponse>("/api/v1/demo/reset", { method: "POST" });
}

export function runDemoScenario(scenarioId: ScenarioId): Promise<DemoScenarioResponse> {
  return requestJson<DemoScenarioResponse>(`/api/v1/demo/run-scenario/${encodeURIComponent(scenarioId)}`, {
    method: "POST",
  });
}

export function sendCustomCharge(event: CardChargeEventInput): Promise<GuardDecisionPayload> {
  return requestJson<GuardDecisionPayload>("/api/v1/webhooks/charge", {
    method: "POST",
    body: JSON.stringify(event),
  });
}

export function actOnDecision(
  eventId: string,
  userId: string,
  action: HumanAction,
): Promise<GuardDecisionPayload> {
  return requestJson<GuardDecisionPayload>(`/api/v1/decisions/${encodeURIComponent(eventId)}/act`, {
    method: "POST",
    body: JSON.stringify({ user_id: userId, action }),
  });
}

export function unfreezeCard(
  cardId: string = DEMO_CARD_ID,
  userId: string = DEMO_USER_ID,
): Promise<UnfreezeCardResponse> {
  return requestJson<UnfreezeCardResponse>(`/api/v1/cards/${encodeURIComponent(cardId)}/unfreeze`, {
    method: "POST",
    body: JSON.stringify({
      user_id: userId,
      reason: "Reactivación explícita desde Belo Guard Dashboard",
    }),
  });
}

export function deleteMerchant(
  userId: string,
  merchantKey: string,
): Promise<{ deleted: boolean; user_id: string; merchant_key: string }> {
  return requestJson(`/api/v1/users/${encodeURIComponent(userId)}/merchants/${encodeURIComponent(merchantKey)}`, {
    method: "DELETE",
  });
}

export function forceExpirePending(): Promise<ExpirePendingResponse> {
  return requestJson<ExpirePendingResponse>("/api/v1/maintenance/expire-pending", {
    method: "POST",
  });
}

export function fetchBeloMcpStatus(): Promise<BeloMCPStatusResponse> {
  return requestJson<BeloMCPStatusResponse>("/api/v1/belo/mcp-status");
}
