import { motion } from "framer-motion";
import { ShieldCheck, Trash2 } from "lucide-react";
import { formatDateOnly } from "../lib/format";
import type { UserMerchantEntry } from "../types/api";
import { BrandAvatar } from "./BrandAvatar";

interface MobileRulesTabProps {
  userId: string;
  entries: UserMerchantEntry[];
  busy: boolean;
  onDelete: (merchantKey: string) => void;
}

export function MobileRulesTab({ userId, entries, busy, onDelete }: MobileRulesTabProps) {
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between px-1">
        <div>
          <h2 className="text-sm font-bold text-white">Tus suscripciones</h2>
          <p className="text-[11px] text-slate-400">
            Diccionario privado de <span className="font-mono text-slate-300">{userId}</span>
          </p>
        </div>
        <span className="rounded-full bg-white/[0.06] px-2.5 py-0.5 font-mono text-[11px] text-slate-300">
          {entries.length}
        </span>
      </div>

      {entries.length === 0 ? (
        <div className="rounded-3xl bg-white/[0.03] px-5 py-10 text-center text-xs text-slate-400 ring-1 ring-white/[0.06]">
          Sin suscripciones guardadas. Usa Reset o aprueba un cobro actualizando regla.
        </div>
      ) : (
        <div className="overflow-hidden rounded-[24px] bg-white/[0.035] ring-1 ring-white/[0.06]">
          {entries.map((entry, idx) => {
            const domain =
              entry.official_domains.find((d) => d.startsWith("help.") || d.startsWith("support.")) ??
              entry.official_domains[0] ??
              entry.merchant_key;

            return (
              <motion.div
                key={entry.merchant_key}
                layout
                className={`flex items-center justify-between gap-3 px-4 py-3.5 ${
                  idx > 0 ? "border-t border-white/[0.06]" : ""
                }`}
              >
                <div className="flex min-w-0 items-center gap-3">
                  <BrandAvatar merchantKey={entry.merchant_key} size="sm" />
                  <div className="min-w-0">
                    <div className="truncate text-sm font-semibold text-white">
                      {entry.display_name}
                    </div>
                    <div className="mt-0.5 flex items-center gap-1 truncate font-mono text-[10px] text-[#34D399]">
                      <ShieldCheck className="h-3 w-3 shrink-0" />
                      <span className="truncate">{domain}</span>
                    </div>
                    <div className="mt-0.5 font-mono text-[10px] text-slate-500 tabular-nums">
                      ±{entry.tolerance_pct}% · {entry.expected_country} ·{" "}
                      {formatDateOnly(entry.last_verified_at)}
                    </div>
                  </div>
                </div>

                <div className="flex shrink-0 items-center gap-2">
                  <div className="text-right font-mono tabular-nums">
                    <div className="text-xs font-bold text-white">
                      {entry.expected_currency} {entry.typical_amount}
                    </div>
                    <div className="text-[10px] text-[#06B6D4]">
                      máx {entry.auto_approve_max_amount}
                    </div>
                  </div>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => onDelete(entry.merchant_key)}
                    aria-label={`Eliminar ${entry.display_name}`}
                    className="rounded-xl p-2 text-slate-500 transition hover:bg-[#EF4444]/15 hover:text-[#FCA5A5] disabled:opacity-30"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </motion.div>
            );
          })}
        </div>
      )}
    </div>
  );
}
