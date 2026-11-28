import { useState, type FormEvent } from "react";
import { motion } from "framer-motion";
import {
  Clock,
  Plus,
  RefreshCw,
  RotateCcw,
  Send,
  Sparkles,
  X,
} from "lucide-react";
import { DEMO_CARD_ID, DEMO_USER_ID } from "../lib/api";
import { formatRateDisplay } from "../lib/format";
import type {
  BeloMCPStatusResponse,
  CardChargeEventInput,
  ReferencePricesResponse,
  ScenarioId,
} from "../types/api";

interface DemoSimulatorPanelProps {
  prices: ReferencePricesResponse | null;
  pricesLoading: boolean;
  mcpStatus: BeloMCPStatusResponse | null;
  activeScenario: ScenarioId | null;
  busy: boolean;
  onRefreshPrices: () => void;
  onResetDemo: () => void;
  onRunScenario: (scenarioId: ScenarioId) => void;
  onSubmitCustomCharge: (event: CardChargeEventInput) => Promise<void>;
  onForceExpire: () => void;
  onCloseMobile?: () => void;
}

const SCENARIOS: {
  id: ScenarioId;
  title: string;
  subtitle: string;
  dotClass: string;
}[] = [
  {
    id: "1_normal_recurring",
    title: "1. Cobro Normal (Auto)",
    subtitle: "Spotify S/ 20.90 → AUTO_APPROVED",
    dotClass: "bg-[#10B981]",
  },
  {
    id: "2_price_hike_verified",
    title: "2. Subida Precio (+39%)",
    subtitle: "Netflix S/ 49.90 NL → PENDING_REVIEW",
    dotClass: "bg-[#F59E0B]",
  },
  {
    id: "3_unknown_anomaly_freeze",
    title: "3. Anomalía Crítica (Freeze)",
    subtitle: "Desconocido US$ 850 → FROZEN_CARD",
    dotClass: "bg-[#EF4444]",
  },
  {
    id: "4_expiration_and_frozen_impact",
    title: "4. Expiración + Bloqueo",
    subtitle: "TTL 2s → EXPIRED + BLOCKED_CARD_FROZEN",
    dotClass: "bg-[#06B6D4]",
  },
];

const CURRENCIES = ["PEN", "USD", "ARS", "USDT", "PERt", "ARGt", "EUR"];

export function DemoSimulatorPanel({
  prices,
  pricesLoading,
  mcpStatus,
  activeScenario,
  busy,
  onRefreshPrices,
  onResetDemo,
  onRunScenario,
  onSubmitCustomCharge,
  onForceExpire,
  onCloseMobile,
}: DemoSimulatorPanelProps) {
  const [showCustom, setShowCustom] = useState(false);
  const [merchantRaw, setMerchantRaw] = useState("NETFLIX*RECURRING AMSTERDAM");
  const [amount, setAmount] = useState("49.90");
  const [currency, setCurrency] = useState("PEN");
  const [countryCode, setCountryCode] = useState("NL");
  const [ttlSeconds, setTtlSeconds] = useState("");
  const [isRecurring, setIsRecurring] = useState(true);

  const isLivePrice = prices?.source === "belo_public_price";
  const pertRate = prices?.rates_units_per_usd?.PERt?.rate ?? prices?.rates_units_per_usd?.PEN?.rate;
  const arsRate = prices?.rates_units_per_usd?.ARS?.rate;
  const argtRate = prices?.rates_units_per_usd?.ARGt?.rate;

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!merchantRaw.trim() || !amount.trim()) return;
    const uid = Math.random().toString(16).slice(2, 8);
    const parsedTtl = ttlSeconds.trim() ? Number.parseInt(ttlSeconds.trim(), 10) : undefined;
    await onSubmitCustomCharge({
      event_id: `evt_custom_${uid}`,
      user_id: DEMO_USER_ID,
      card_id: DEMO_CARD_ID,
      merchant_raw: merchantRaw.trim(),
      amount: amount.trim(),
      currency,
      country_code: countryCode.trim().toUpperCase() || "PE",
      is_recurring_flag: isRecurring,
      timestamp: new Date().toISOString(),
      ...(parsedTtl && Number.isFinite(parsedTtl) && parsedTtl >= 1
        ? { ttl_seconds: parsedTtl }
        : {}),
    });
    onCloseMobile?.();
  };

  return (
    <aside className="flex flex-col gap-4 rounded-[28px] bg-[#0C111D]/90 p-5 ring-1 ring-white/[0.08] backdrop-blur-xl">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Sparkles className="h-4 w-4 text-[#06B6D4]" />
          <span className="text-xs font-bold uppercase tracking-wider text-slate-200">
            Simulador Demo Day
          </span>
        </div>

        <div className="flex items-center gap-1.5">
          <button
            type="button"
            disabled={busy}
            onClick={onResetDemo}
            title="Reiniciar base sintética"
            className="inline-flex items-center gap-1 rounded-xl bg-white/[0.06] px-2.5 py-1.5 text-[11px] font-semibold text-slate-300 transition hover:bg-white/10 hover:text-white disabled:opacity-40"
          >
            <RotateCcw className="h-3 w-3" />
            Reset
          </button>
          {onCloseMobile && (
            <button
              type="button"
              onClick={onCloseMobile}
              aria-label="Cerrar simulador"
              className="rounded-xl bg-white/[0.06] p-1.5 text-slate-400 hover:text-white"
            >
              <X className="h-4 w-4" />
            </button>
          )}
        </div>
      </div>

      {/* 4 Core Deterministic End-to-End Scenarios */}
      <div className="space-y-2">
        {SCENARIOS.map((sc) => {
          const running = activeScenario === sc.id;
          return (
            <motion.button
              key={sc.id}
              type="button"
              whileTap={{ scale: 0.98 }}
              disabled={busy}
              onClick={() => {
                onRunScenario(sc.id);
                onCloseMobile?.();
              }}
              className="flex w-full items-center gap-3 rounded-2xl bg-white/[0.04] px-3.5 py-3 text-left ring-1 ring-white/[0.06] transition hover:bg-white/[0.08] disabled:opacity-45"
            >
              <span
                className={`h-2 w-2 shrink-0 rounded-full ${sc.dotClass} ${
                  running ? "animate-ping" : ""
                }`}
              />
              <div className="min-w-0">
                <div className="text-xs font-semibold text-white">
                  {running ? "Ejecutando..." : sc.title}
                </div>
                <div className="truncate font-mono text-[10px] text-slate-400">{sc.subtitle}</div>
              </div>
            </motion.button>
          );
        })}
      </div>

      {/* Custom Charge Toggle & Form */}
      <div>
        <div className="flex items-center justify-between gap-2">
          <button
            type="button"
            onClick={() => setShowCustom((v) => !v)}
            className="inline-flex items-center gap-1.5 text-xs font-semibold text-[#06B6D4] transition hover:text-cyan-300"
          >
            <Plus className="h-3.5 w-3.5" />
            {showCustom ? "Ocultar personalizado" : "Cobro personalizado"}
          </button>

          <button
            type="button"
            disabled={busy}
            onClick={onForceExpire}
            className="inline-flex items-center gap-1 text-[11px] font-medium text-slate-500 transition hover:text-slate-200 disabled:opacity-40"
          >
            <Clock className="h-3 w-3" />
            Expirar TTL
          </button>
        </div>

        {showCustom && (
          <form onSubmit={handleSubmit} className="mt-3 space-y-2.5">
            <input
              type="text"
              required
              value={merchantRaw}
              onChange={(e) => setMerchantRaw(e.target.value)}
              placeholder="NETFLIX*RECURRING AMSTERDAM"
              className="w-full rounded-xl bg-white/[0.05] px-3 py-2 font-mono text-xs text-white placeholder-slate-500 outline-none ring-1 ring-white/10 focus:ring-[#06B6D4]"
            />
            <div className="grid grid-cols-3 gap-2">
              <input
                type="text"
                inputMode="decimal"
                required
                value={amount}
                onChange={(e) => setAmount(e.target.value)}
                placeholder="49.90"
                className="tabular-nums rounded-xl bg-white/[0.05] px-3 py-2 font-mono text-xs text-white outline-none ring-1 ring-white/10 focus:ring-[#06B6D4]"
              />
              <select
                value={currency}
                onChange={(e) => setCurrency(e.target.value)}
                className="rounded-xl bg-[#0F172A] px-2 py-2 font-mono text-xs text-white outline-none ring-1 ring-white/10 focus:ring-[#06B6D4]"
              >
                {CURRENCIES.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
              <input
                type="text"
                maxLength={3}
                required
                value={countryCode}
                onChange={(e) => setCountryCode(e.target.value.toUpperCase())}
                placeholder="NL"
                className="rounded-xl bg-white/[0.05] px-3 py-2 text-center font-mono text-xs uppercase text-white outline-none ring-1 ring-white/10 focus:ring-[#06B6D4]"
              />
            </div>

            <div className="flex items-center justify-between gap-2">
              <input
                type="number"
                min={1}
                max={86400}
                value={ttlSeconds}
                onChange={(e) => setTtlSeconds(e.target.value)}
                placeholder="TTL seg (ej. 5)"
                className="w-28 tabular-nums rounded-xl bg-white/[0.05] px-3 py-1.5 font-mono text-[11px] text-white placeholder-slate-500 outline-none ring-1 ring-white/10 focus:ring-[#06B6D4]"
              />
              <label className="flex cursor-pointer items-center gap-1.5 text-[11px] text-slate-400">
                <input
                  type="checkbox"
                  checked={isRecurring}
                  onChange={(e) => setIsRecurring(e.target.checked)}
                  className="accent-[#06B6D4]"
                />
                Recurrente
              </label>
            </div>

            <motion.button
              type="submit"
              whileTap={{ scale: 0.97 }}
              disabled={busy}
              className="flex w-full items-center justify-center gap-1.5 rounded-xl bg-[#06B6D4] py-2.5 text-xs font-bold text-slate-950 transition hover:bg-cyan-400 disabled:opacity-45"
            >
              <Send className="h-3.5 w-3.5" />
              Disparar webhook
            </motion.button>
          </form>
        )}
      </div>

      {/* Compact Belo Reference Prices & MCP Status Footer */}
      <div className="space-y-2 border-t border-white/[0.07] pt-3.5 font-mono text-[11px]">
        <div className="flex items-center justify-between">
          <span className="inline-flex items-center gap-1.5 text-slate-400">
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                isLivePrice ? "bg-[#10B981]" : "bg-[#F59E0B]"
              }`}
            />
            {prices?.source ?? "belo"}
          </span>
          <button
            type="button"
            onClick={onRefreshPrices}
            disabled={pricesLoading}
            aria-label="Actualizar precios Belo"
            className="text-slate-500 transition hover:text-[#06B6D4]"
          >
            <RefreshCw className={`h-3 w-3 ${pricesLoading ? "animate-spin" : ""}`} />
          </button>
        </div>

        <div className="flex items-center justify-between text-slate-300 tabular-nums">
          <span>PERt {pertRate ? formatRateDisplay(pertRate, 2) : "—"}</span>
          <span>ARS {arsRate ? formatRateDisplay(arsRate, 0) : "—"}</span>
          <span>ARGt {argtRate ? formatRateDisplay(argtRate, 0) : "—"}</span>
        </div>

        {mcpStatus && (
          <div className="truncate text-[10px] text-slate-500">
            MCP: {mcpStatus.mcp_url.replace("https://", "")} ·{" "}
            <span
              className={
                mcpStatus.card_provider_active === "mcp" ? "text-[#06B6D4]" : "text-slate-400"
              }
            >
              {mcpStatus.card_provider_active}
            </span>
          </div>
        )}
      </div>
    </aside>
  );
}
