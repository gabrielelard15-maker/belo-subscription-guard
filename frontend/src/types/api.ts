export type CardStatus = "ACTIVE" | "FROZEN";

export type RiskLevel = "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";

export type ChargeState =
  | "RECEIVED"
  | "AUTO_APPROVED"
  | "PENDING_REVIEW"
  | "APPROVED_BY_USER"
  | "REJECTED_BY_USER"
  | "FROZEN_CARD"
  | "EXPIRED"
  | "BLOCKED_CARD_FROZEN";

export type HumanAction =
  | "APPROVE_ONCE"
  | "APPROVE_AND_UPDATE_RULE"
  | "REJECT_CHARGE"
  | "FREEZE_CARD";

export type ScenarioId =
  | "1_normal_recurring"
  | "2_price_hike_verified"
  | "3_unknown_anomaly_freeze"
  | "4_expiration_and_frozen_impact";

export interface CardChargeEventInput {
  event_id: string;
  user_id: string;
  card_id: string;
  merchant_raw: string;
  amount: string;
  currency: string;
  country_code: string;
  is_recurring_flag: boolean;
  timestamp: string;
  ttl_seconds?: number;
}

export interface UserMerchantEntry {
  user_id: string;
  merchant_key: string;
  display_name: string;
  official_domains: string[];
  pricing_url: string | null;
  expected_currency: string;
  expected_country: string;
  typical_amount: string;
  tolerance_pct: string;
  expected_interval_days: number;
  last_charge_at: string | null;
  auto_approve_max_amount: string;
  approved_by_user: boolean;
  last_verified_at: string | null;
}

export interface MerchantCheckResult {
  source: string;
  validated_domain: string | null;
  domain_verified: boolean;
  pricing_summary: string;
}

export interface GuardDecisionPayload {
  event_id: string;
  user_id: string;
  card_id: string;
  card_status: CardStatus;
  merchant_raw: string;
  merchant_key: string;
  amount: string;
  currency: string;
  normalized_usd_amount: string;
  reference_price_source: string;
  deterministic_flags: string[];
  risk_level: RiskLevel;
  merchant_check: MerchantCheckResult;
  state: ChargeState;
  created_at: string;
  expires_at: string | null;
  human_explanation: string;
  allowed_actions: HumanAction[];
}

export interface CardSummary {
  card_id: string;
  user_id: string;
  status: CardStatus;
  frozen_reason: string | null;
  updated_at: string;
}

export interface AuditEntry {
  id: number;
  event_id: string | null;
  user_id: string;
  card_id: string | null;
  previous_state: string | null;
  new_state: string | null;
  action: string;
  actor: string;
  details: Record<string, unknown>;
  created_at: string;
}

export interface DashboardMetrics {
  total_events: number;
  auto_approved_count: number;
  pending_review_count: number;
  approved_by_user_count: number;
  rejected_by_user_count: number;
  frozen_card_triggers_count: number;
  expired_count: number;
  blocked_while_frozen_count: number;
  estimated_usd_protected: string;
}

export interface UserDashboardResponse {
  user_id: string;
  home_currency: string;
  home_country: string;
  cards: CardSummary[];
  merchant_book: UserMerchantEntry[];
  decisions: GuardDecisionPayload[];
  audit_log: AuditEntry[];
  metrics: DashboardMetrics;
}

export interface ReferenceRateItem {
  rate: string;
  pair: string;
}

export interface ReferencePricesResponse {
  source: string;
  rates_units_per_usd: Record<string, ReferenceRateItem>;
}

export interface DemoResetResponse {
  status: string;
  user_id: string;
  card_id: string;
  seeded_merchants: string[];
  message: string;
}

export interface DemoScenarioResponse {
  scenario_id: string;
  title: string;
  description: string;
  primary_decision: GuardDecisionPayload;
  additional_decisions: GuardDecisionPayload[];
  card_status_after: CardStatus;
  notes: string[];
}

export interface UnfreezeCardResponse {
  card_id: string;
  user_id: string;
  previous_status: CardStatus;
  card_status: CardStatus;
  updated_at: string;
  message: string;
}

export interface ExpirePendingResponse {
  evaluated_at: string;
  expired_count: number;
  expired_event_ids: string[];
}

export interface BeloMCPStatusResponse {
  mcp_url: string;
  oauth_resource_metadata_url: string;
  oauth_authorization_server: string;
  required_scopes: string[];
  token_configured: boolean;
  card_provider_active: "mcp" | "simulator";
  execution_boundary: string;
}
