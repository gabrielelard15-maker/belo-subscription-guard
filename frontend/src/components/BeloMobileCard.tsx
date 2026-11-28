import { motion } from "framer-motion";
import { Lock, ShieldCheck, Unlock, Wifi } from "lucide-react";
import { DEMO_CARD_ID } from "../lib/api";
import type { BeloMCPStatusResponse, CardSummary, DashboardMetrics } from "../types/api";

interface BeloMobileCardProps {
  card: CardSummary | null;
  metrics: DashboardMetrics | null;
  mcpStatus: BeloMCPStatusResponse | null;
  merchantCount: number;
  busy: boolean;
  onUnfreeze: (cardId: string) => void;
}

export function BeloMobileCard({
  card,
  metrics,
  mcpStatus,
  merchantCount,
  busy,
  onUnfreeze,
}: BeloMobileCardProps) {
  const isFrozen = card?.status === "FROZEN";
  const cardId = card?.card_id ?? DEMO_CARD_ID;
  const protectedUsd = metrics?.estimated_usd_protected ?? "0.00";

  return (
    <div className="space-y-3">
      {/* Tactile Belo Virtual Card */}
      <motion.div
        layout
        transition={{ type: "spring", stiffness: 280, damping: 26 }}
        className={`relative overflow-hidden rounded-[26px] p-5 shadow-2xl ${
          isFrozen
            ? "bg-gradient-to-br from-[#2B1019] via-[#170C14] to-[#0E0D17] ring-1 ring-[#EF4444]/45"
            : "bg-gradient-to-br from-[#13243B] via-[#0F172A] to-[#111528] ring-1 ring-white/10"
        }`}
      >
        {/* Subtle luminous orb */}
        <motion.div
          animate={{
            background: isFrozen
              ? "radial-gradient(circle, rgba(239,68,68,0.32) 0%, transparent 70%)"
              : "radial-gradient(circle, rgba(6,182,212,0.28) 0%, transparent 70%)",
          }}
          transition={{ duration: 0.45 }}
          className="pointer-events-none absolute -right-12 -top-12 h-44 w-44 rounded-full blur-2xl"
        />

        {/* Card Header */}
        <div className="relative flex items-center justify-between">
          <div className="flex items-center gap-2">
            <span className="text-base font-extrabold tracking-tight text-white">belo</span>
            <span className="rounded-full bg-white/10 px-2 py-0.5 font-mono text-[10px] font-medium text-slate-300">
              {mcpStatus?.card_provider_active === "mcp" ? "MCP" : "Guard"}
            </span>
          </div>

          <motion.span
            key={card?.status ?? "ACTIVE"}
            initial={{ scale: 0.9, opacity: 0 }}
            animate={{ scale: 1, opacity: 1 }}
            className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 font-mono text-[11px] font-semibold backdrop-blur-md ${
              isFrozen
                ? "bg-[#EF4444]/25 text-[#FECACA] ring-1 ring-[#EF4444]/55"
                : "bg-[#10B981]/20 text-[#6EE7B7] ring-1 ring-[#10B981]/40"
            }`}
          >
            {isFrozen ? (
              <Lock className="h-3 w-3" />
            ) : (
              <ShieldCheck className="h-3 w-3" />
            )}
            {isFrozen ? "FROZEN · Congelada" : "ACTIVE · Protegida"}
          </motion.span>
        </div>

        {/* Hero Protected Amount (backed directly by SQLite metrics.estimated_usd_protected) */}
        <div className="relative mt-6">
          <div className="text-[11px] font-medium text-slate-400">Monto protegido (USD)</div>
          <div className="mt-0.5 flex items-baseline gap-1.5 font-mono text-2xl font-bold tracking-tight text-white tabular-nums">
            <span className="text-sm font-medium text-slate-400">US$</span>
            <span>{protectedUsd}</span>
          </div>
        </div>

        {/* Card Footer */}
        <div className="relative mt-6 flex items-center justify-between">
          <span className="font-mono text-xs text-slate-300 tabular-nums">{cardId}</span>
          <Wifi className="h-4 w-4 rotate-90 text-slate-400/70" />
        </div>
      </motion.div>

      {/* Primary Unfreeze Pill (when frozen) */}
      {isFrozen && (
        <motion.button
          type="button"
          whileTap={{ scale: 0.97 }}
          disabled={busy}
          onClick={() => onUnfreeze(cardId)}
          className="flex w-full items-center justify-center gap-2 rounded-2xl bg-[#06B6D4] py-3 text-xs font-bold text-slate-950 shadow-lg shadow-cyan-500/20 transition hover:bg-cyan-400 disabled:opacity-45"
        >
          <Unlock className="h-4 w-4" />
          Reactivar tarjeta ahora
        </motion.button>
      )}

      {/* Slim Glass Pill Stats */}
      <div className="grid grid-cols-3 gap-2">
        <div className="rounded-2xl bg-white/[0.04] px-3 py-2.5 text-center ring-1 ring-white/[0.06]">
          <div className="font-mono text-sm font-bold text-white tabular-nums">
            {metrics?.total_events ?? 0}
          </div>
          <div className="text-[10px] font-medium text-slate-400">Cobros</div>
        </div>
        <div className="rounded-2xl bg-white/[0.04] px-3 py-2.5 text-center ring-1 ring-white/[0.06]">
          <div className="font-mono text-sm font-bold text-[#F59E0B] tabular-nums">
            {metrics
              ? metrics.pending_review_count +
                metrics.rejected_by_user_count +
                metrics.frozen_card_triggers_count +
                metrics.expired_count +
                metrics.blocked_while_frozen_count
              : 0}
          </div>
          <div className="text-[10px] font-medium text-slate-400">Frenados</div>
        </div>
        <div className="rounded-2xl bg-white/[0.04] px-3 py-2.5 text-center ring-1 ring-white/[0.06]">
          <div className="font-mono text-sm font-bold text-[#06B6D4] tabular-nums">
            {merchantCount}
          </div>
          <div className="text-[10px] font-medium text-slate-400">Reglas</div>
        </div>
      </div>
    </div>
  );
}
