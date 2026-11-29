import { AnimatePresence, motion } from "framer-motion";
import { BookLock, Cpu, Globe, ShieldAlert, ShieldCheck, ShieldOff, Sparkles, X } from "lucide-react";
import { formatMerchantTitle, formatTimeShort, STATE_STYLES } from "../lib/format";
import type { AuditEntry, GuardDecisionPayload, HumanAction } from "../types/api";
import { BrandAvatar } from "./BrandAvatar";

interface ToolTraceStep {
  step: number;
  tool: string;
  summary: string;
}

interface InvestigationTrace {
  agent_invoked: boolean;
  provider_used: string;
  steps_used: number;
  read_only_enforced: boolean;
  tools_called: ToolTraceStep[];
}

interface DecisionDetailSheetProps {
  decision: GuardDecisionPayload | null;
  auditEntries: AuditEntry[];
  acting: boolean;
  onClose: () => void;
  onAction: (eventId: string, action: HumanAction) => void;
}

interface SourcePresentation {
  title: string;
  subtitle: string;
  toneClass: string;
  icon: "book" | "web" | "frozen" | "fallback";
}

function describeVerificationSource(decision: GuardDecisionPayload): SourcePresentation {
  const { source, domain_verified, validated_domain } = decision.merchant_check;

  if (source === "user_private_book") {
    return {
      title: "Diccionario privado vigente (user_private_book)",
      subtitle: "Verificado en tu diccionario aislado (< 30 días), sin consulta web externa.",
      toneClass: "text-[#6EE7B7]",
      icon: "book",
    };
  }

  if (source === "card_frozen_short_circuit") {
    return {
      title: "Corte inmediato por tarjeta congelada",
      subtitle: "Bloqueado deterministamente antes de consultar comercio o red externa.",
      toneClass: "text-[#FCA5A5]",
      icon: "frozen",
    };
  }

  if (
    (source === "user_private_book_and_official_web" || source === "official_web_verification") &&
    domain_verified
  ) {
    return {
      title: `Verificación web acotada (${validated_domain ?? "dominio oficial"})`,
      subtitle:
        "Resuelto por web_verifier con validación estricta de dominio (anti-SSRF) y HTML sanitizado.",
      toneClass: "text-[#67E8F9]",
      icon: "web",
    };
  }

  return {
    title: "Sin dominio oficial verificado / fallback offline",
    subtitle:
      "No se confirmó un sitio oficial confiable; la evaluación se apoyó solo en reglas deterministas.",
    toneClass: "text-[#FCD34D]",
    icon: "fallback",
  };
}

export function DecisionDetailSheet({
  decision,
  auditEntries,
  acting,
  onClose,
  onAction,
}: DecisionDetailSheetProps) {
  const sourceInfo = decision ? describeVerificationSource(decision) : null;
  const auditMatch = decision
    ? auditEntries.find(
        (a) => a.event_id === decision.event_id && a.action === "DETERMINISTIC_DECISION_FINALIZED",
      )
    : undefined;
  const trace = (auditMatch?.details?.investigation_trace as InvestigationTrace | undefined) ?? null;

  return (
    <AnimatePresence>
      {decision && sourceInfo && (
        <div className="absolute inset-0 z-40 flex items-end justify-center">
          {/* Backdrop */}
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={onClose}
            className="absolute inset-0 bg-black/75 backdrop-blur-sm"
          />

          {/* Bottom Sheet */}
          <motion.div
            initial={{ y: "100%" }}
            animate={{ y: 0 }}
            exit={{ y: "100%" }}
            transition={{ type: "spring", stiffness: 360, damping: 34 }}
            className="relative z-10 max-h-[86%] w-full overflow-y-auto rounded-t-[30px] bg-[#0F172A] px-5 pb-7 pt-3 ring-1 ring-slate-700 no-scrollbar"
          >
            {/* Drag Handle */}
            <div className="mx-auto mb-4 h-1 w-10 rounded-full bg-slate-600" />

            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-3">
                <BrandAvatar merchantKey={decision.merchant_key} />
                <div>
                  <h3 className="text-base font-bold text-[#F8FAFC]">
                    {formatMerchantTitle(decision.merchant_key)}
                  </h3>
                  <div className="font-mono text-[11px] text-slate-300">
                    {decision.merchant_raw}
                  </div>
                </div>
              </div>

              <button
                type="button"
                onClick={onClose}
                aria-label="Cerrar detalle"
                className="rounded-full bg-slate-800 p-1.5 text-slate-300 transition hover:bg-slate-700 hover:text-white"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {/* Amount + Exact Backend State & Card Status */}
            <div className="mt-4 flex items-baseline justify-between gap-2 border-b border-slate-800 pb-4 font-mono tabular-nums">
              <div>
                <div className="text-2xl font-extrabold text-[#F8FAFC]">
                  {decision.currency} {decision.amount}
                </div>
                <div className="text-xs text-slate-300">
                  ≈ US$ {decision.normalized_usd_amount} · {decision.reference_price_source}
                </div>
              </div>
              <div className="text-right">
                <span
                  className={`inline-block rounded-full bg-slate-800 px-2.5 py-1 text-[11px] font-semibold ${
                    STATE_STYLES[decision.state].textClass
                  }`}
                >
                  {decision.state}
                </span>
                <div className="mt-1 text-[10px] text-slate-400">
                  Tarjeta: <strong className="text-slate-200">{decision.card_status}</strong> · Riesgo{" "}
                  <strong className="text-slate-200">{decision.risk_level}</strong>
                </div>
              </div>
            </div>

            {/* Agentic Layer Explanation (llm_analyst) + Read-Only Tool-Calling Trace */}
            <div className="mt-4 rounded-2xl bg-[#090D16] p-3.5 ring-1 ring-slate-800">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-[#67E8F9]">
                  <Sparkles className="h-3.5 w-3.5" />
                  Explicación (capa agéntica · llm_analyst)
                </div>
                {trace && (
                  <span className="rounded-md bg-slate-800 px-1.5 py-0.5 font-mono text-[9px] text-slate-300">
                    {trace.agent_invoked
                      ? `Capa 2 · ${trace.steps_used} tools (solo lectura)`
                      : "Capa 1 · 0 tokens LLM"}
                  </span>
                )}
              </div>
              <p className="mt-1.5 text-xs leading-relaxed text-[#F8FAFC]">
                {decision.human_explanation}
              </p>

              {trace && trace.agent_invoked && trace.tools_called.length > 0 && (
                <div className="mt-3 space-y-1.5 border-t border-slate-800 pt-2.5">
                  <div className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                    <Cpu className="h-3 w-3 text-[#06B6D4]" />
                    Herramientas de solo lectura consultadas ({trace.provider_used})
                  </div>
                  {trace.tools_called.map((item) => (
                    <div
                      key={`${item.step}-${item.tool}`}
                      className="rounded-lg bg-slate-900/90 px-2.5 py-1.5 font-mono text-[10px] text-slate-200"
                    >
                      <span className="font-semibold text-[#67E8F9]">
                        {item.step}. {item.tool}
                      </span>
                      <div className="mt-0.5 font-sans text-[11px] text-slate-300">
                        {item.summary}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Merchant Verification Source (private book vs bounded web_verifier vs offline fallback) */}
            <div className="mt-3 rounded-2xl bg-[#090D16] p-3.5 ring-1 ring-slate-800">
              <div className={`flex items-center gap-2 text-xs font-semibold ${sourceInfo.toneClass}`}>
                {sourceInfo.icon === "book" && <BookLock className="h-4 w-4 shrink-0" />}
                {sourceInfo.icon === "web" && <Globe className="h-4 w-4 shrink-0" />}
                {sourceInfo.icon === "frozen" && <ShieldAlert className="h-4 w-4 shrink-0" />}
                {sourceInfo.icon === "fallback" && <ShieldOff className="h-4 w-4 shrink-0" />}
                <span>{sourceInfo.title}</span>
              </div>
              <p className="mt-1 text-[11px] leading-relaxed text-slate-300">
                {sourceInfo.subtitle}
              </p>
              <div className="mt-2 flex items-center gap-1.5 font-mono text-[11px] text-slate-200">
                {decision.merchant_check.domain_verified && decision.merchant_check.validated_domain ? (
                  <>
                    <ShieldCheck className="h-3.5 w-3.5 text-[#10B981]" />
                    <span>{decision.merchant_check.validated_domain}</span>
                  </>
                ) : (
                  <span className="text-slate-400">Dominio validado: ninguno</span>
                )}
              </div>
              <p className="mt-1.5 border-t border-slate-800 pt-2 text-[11px] leading-relaxed text-slate-300">
                {decision.merchant_check.pricing_summary}
              </p>
            </div>

            {/* Deterministic Flags & Provenance */}
            <div className="mt-3 rounded-2xl bg-[#090D16] p-3.5 ring-1 ring-slate-800">
              <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-300">
                Flags deterministas (rules_engine)
              </div>
              <div className="mt-2 flex flex-wrap gap-1.5 font-mono text-[10px]">
                {decision.deterministic_flags.length === 0 ? (
                  <span className="rounded-lg bg-[#10B981]/20 px-2 py-1 font-semibold text-[#6EE7B7]">
                    ALL_RULES_PASSED
                  </span>
                ) : (
                  decision.deterministic_flags.map((flag) => (
                    <span
                      key={flag}
                      className="rounded-lg bg-slate-800 px-2 py-1 font-semibold text-slate-100 ring-1 ring-slate-700"
                    >
                      {flag}
                    </span>
                  ))
                )}
              </div>
              <div className="mt-3 grid grid-cols-2 gap-1.5 border-t border-slate-800 pt-2.5 font-mono text-[10px] text-slate-300 tabular-nums">
                <span>ID: {decision.event_id}</span>
                <span>Hora: {formatTimeShort(decision.created_at)}</span>
                <span className="col-span-2 break-all">
                  source: {decision.merchant_check.source}
                </span>
                {decision.expires_at && (
                  <span className="col-span-2">
                    expires_at: {formatTimeShort(decision.expires_at)}
                  </span>
                )}
              </div>
            </div>

            {/* Actions if still PENDING_REVIEW */}
            {decision.state === "PENDING_REVIEW" && decision.allowed_actions.length > 0 && (
              <div className="mt-4 grid grid-cols-2 gap-2">
                <button
                  type="button"
                  disabled={acting}
                  onClick={() => {
                    onAction(decision.event_id, "APPROVE_AND_UPDATE_RULE");
                    onClose();
                  }}
                  className="col-span-2 rounded-2xl bg-[#06B6D4] py-2.5 text-xs font-bold text-slate-950 transition hover:bg-cyan-400 disabled:opacity-45"
                >
                  Aprobar y actualizar regla
                </button>
                <button
                  type="button"
                  disabled={acting}
                  onClick={() => {
                    onAction(decision.event_id, "APPROVE_ONCE");
                    onClose();
                  }}
                  className="rounded-xl bg-slate-800 py-2 text-xs font-semibold text-white transition hover:bg-slate-700 disabled:opacity-45"
                >
                  Solo 1 vez
                </button>
                <button
                  type="button"
                  disabled={acting}
                  onClick={() => {
                    onAction(decision.event_id, "FREEZE_CARD");
                    onClose();
                  }}
                  className="rounded-xl bg-[#EF4444]/25 py-2 text-xs font-semibold text-[#FECACA] ring-1 ring-[#EF4444]/40 transition hover:bg-[#EF4444] hover:text-white disabled:opacity-45"
                >
                  Congelar tarjeta
                </button>
              </div>
            )}
          </motion.div>
        </div>
      )}
    </AnimatePresence>
  );
}
