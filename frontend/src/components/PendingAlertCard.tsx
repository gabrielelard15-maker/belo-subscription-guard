import { motion } from "framer-motion";
import { Clock, ShieldCheck } from "lucide-react";
import { computeCountdown, formatMerchantTitle } from "../lib/format";
import type { GuardDecisionPayload, HumanAction } from "../types/api";
import { BrandAvatar } from "./BrandAvatar";

interface PendingAlertCardProps {
  decision: GuardDecisionPayload;
  nowMs: number;
  acting: boolean;
  onAction: (eventId: string, action: HumanAction) => void;
  onInspect: (decision: GuardDecisionPayload) => void;
}

export function PendingAlertCard({
  decision,
  nowMs,
  acting,
  onAction,
  onInspect,
}: PendingAlertCardProps) {
  const countdown = computeCountdown(decision.created_at, decision.expires_at, nowMs);
  const canAct = decision.allowed_actions.length > 0 && !countdown.expired;

  return (
    <motion.div
      layout
      initial={{ opacity: 0, y: -12, scale: 0.96 }}
      animate={{ opacity: 1, y: 0, scale: 1 }}
      exit={{ opacity: 0, scale: 0.94, y: -8 }}
      transition={{ type: "spring", stiffness: 320, damping: 28 }}
      className="rounded-[24px] bg-gradient-to-b from-[#1A1612] to-[#111522] p-4 ring-1 ring-[#F59E0B]/40 shadow-xl"
    >
      {/* Top row: Avatar + Name + Countdown */}
      <div className="flex items-center justify-between gap-2">
        <button
          type="button"
          onClick={() => onInspect(decision)}
          className="flex min-w-0 items-center gap-3 text-left"
        >
          <BrandAvatar merchantKey={decision.merchant_key} size="sm" />
          <div className="min-w-0">
            <div className="truncate text-sm font-bold text-white">
              {formatMerchantTitle(decision.merchant_key)}
            </div>
            <div className="flex items-center gap-1.5 text-[11px] text-[#F59E0B]">
              <span>Requiere tu OK</span>
              {decision.merchant_check.domain_verified && decision.merchant_check.validated_domain && (
                <span className="inline-flex items-center gap-0.5 text-[#10B981]">
                  · <ShieldCheck className="h-3 w-3" />
                  {decision.merchant_check.validated_domain}
                </span>
              )}
            </div>
          </div>
        </button>

        <div className="shrink-0 text-right font-mono tabular-nums">
          <div className="text-sm font-bold text-white">
            {decision.currency} {decision.amount}
          </div>
          <div className="inline-flex items-center gap-1 text-[11px] font-semibold text-[#F59E0B]">
            <Clock className="h-3 w-3" />
            {countdown.expired ? "00:00" : countdown.label}
          </div>
        </div>
      </div>

      {/* Slim animated progress line */}
      <div className="mt-3 h-1 w-full overflow-hidden rounded-full bg-white/10">
        <div
          className="h-full rounded-full bg-[#F59E0B] transition-all duration-500"
          style={{ width: `${countdown.progressPct}%` }}
        />
      </div>

      {/* Natural-language explanation */}
      <p className="mt-3 text-xs leading-relaxed text-slate-300">
        {decision.human_explanation}
      </p>

      {/* Mobile-native tactile action pills */}
      <div className="mt-3.5 space-y-2">
        <motion.button
          type="button"
          whileTap={{ scale: 0.97 }}
          disabled={!canAct || acting}
          onClick={() => onAction(decision.event_id, "APPROVE_AND_UPDATE_RULE")}
          className="w-full rounded-2xl bg-[#06B6D4] py-2.5 text-xs font-bold text-slate-950 shadow-md shadow-cyan-500/20 transition hover:bg-cyan-400 disabled:opacity-40"
        >
          Aprobar y actualizar regla
        </motion.button>

        <div className="grid grid-cols-3 gap-1.5">
          <motion.button
            type="button"
            whileTap={{ scale: 0.96 }}
            disabled={!canAct || acting}
            onClick={() => onAction(decision.event_id, "APPROVE_ONCE")}
            className="rounded-xl bg-white/[0.06] py-2 text-[11px] font-semibold text-slate-200 transition hover:bg-white/10 disabled:opacity-40"
          >
            Solo 1 vez
          </motion.button>
          <motion.button
            type="button"
            whileTap={{ scale: 0.96 }}
            disabled={!canAct || acting}
            onClick={() => onAction(decision.event_id, "REJECT_CHARGE")}
            className="rounded-xl bg-white/[0.06] py-2 text-[11px] font-semibold text-slate-300 transition hover:bg-white/10 disabled:opacity-40"
          >
            Rechazar
          </motion.button>
          <motion.button
            type="button"
            whileTap={{ scale: 0.96 }}
            disabled={!canAct || acting}
            onClick={() => onAction(decision.event_id, "FREEZE_CARD")}
            className="rounded-xl bg-[#EF4444]/15 py-2 text-[11px] font-semibold text-[#FCA5A5] ring-1 ring-[#EF4444]/30 transition hover:bg-[#EF4444] hover:text-white disabled:opacity-40"
          >
            Congelar
          </motion.button>
        </div>
      </div>
    </motion.div>
  );
}
