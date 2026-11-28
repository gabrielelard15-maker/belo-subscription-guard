import { AnimatePresence, motion } from "framer-motion";
import { ChevronRight } from "lucide-react";
import { formatMerchantTitle, formatTimeShort, STATE_STYLES } from "../lib/format";
import type { GuardDecisionPayload } from "../types/api";
import { BrandAvatar } from "./BrandAvatar";

interface MobileActivityListProps {
  decisions: GuardDecisionPayload[];
  emptyText?: string;
  onSelect: (decision: GuardDecisionPayload) => void;
}

export function MobileActivityList({
  decisions,
  emptyText = "Sin actividad aún. Dispara un escenario en el simulador.",
  onSelect,
}: MobileActivityListProps) {
  if (decisions.length === 0) {
    return (
      <div className="rounded-3xl bg-white/[0.03] px-5 py-10 text-center ring-1 ring-white/[0.06]">
        <p className="text-xs leading-relaxed text-slate-400">{emptyText}</p>
      </div>
    );
  }

  return (
    <div className="overflow-hidden rounded-[24px] bg-white/[0.035] ring-1 ring-white/[0.06]">
      <AnimatePresence initial={false}>
        {decisions.map((decision, idx) => {
          const style = STATE_STYLES[decision.state];
          const isDanger =
            decision.state === "FROZEN_CARD" ||
            decision.state === "BLOCKED_CARD_FROZEN" ||
            decision.state === "EXPIRED" ||
            decision.state === "REJECTED_BY_USER";

          return (
            <motion.button
              key={decision.event_id}
              layout
              initial={{ opacity: 0, y: -8 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0 }}
              whileTap={{ scale: 0.985 }}
              type="button"
              onClick={() => onSelect(decision)}
              className={`flex w-full items-center justify-between gap-3 px-4 py-3.5 text-left transition hover:bg-white/[0.04] ${
                idx > 0 ? "border-t border-white/[0.06]" : ""
              }`}
            >
              <div className="flex min-w-0 items-center gap-3">
                <BrandAvatar
                  merchantKey={decision.merchant_key}
                  size="sm"
                  isDanger={isDanger}
                />
                <div className="min-w-0">
                  <div className="truncate text-sm font-semibold text-white">
                    {formatMerchantTitle(decision.merchant_key)}
                  </div>
                  <div className="mt-0.5 flex items-center gap-1.5 text-[11px]">
                    <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${style.dotClass}`} />
                    <span className={`truncate font-medium ${style.textClass}`}>
                      {style.shortLabel}
                    </span>
                    <span className="text-slate-600">·</span>
                    <span className="font-mono text-[10px] text-slate-500 tabular-nums">
                      {formatTimeShort(decision.created_at)}
                    </span>
                  </div>
                </div>
              </div>

              <div className="flex shrink-0 items-center gap-1.5">
                <div className="text-right font-mono tabular-nums">
                  <div className="text-xs font-bold text-white">
                    {decision.currency} {decision.amount}
                  </div>
                  <div className="text-[10px] text-slate-500">
                    US$ {decision.normalized_usd_amount}
                  </div>
                </div>
                <ChevronRight className="h-3.5 w-3.5 text-slate-600" />
              </div>
            </motion.button>
          );
        })}
      </AnimatePresence>
    </div>
  );
}
