import { useCallback, useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "framer-motion";
import {
  Activity,
  BookLock,
  Home,
  Shield,
  SlidersHorizontal,
} from "lucide-react";
import { Toaster, toast } from "sonner";
import {
  actOnDecision,
  ApiError,
  deleteMerchant,
  DEMO_USER_ID,
  fetchBeloMcpStatus,
  fetchDashboard,
  fetchReferencePrices,
  forceExpirePending,
  resetDemo,
  runDemoScenario,
  sendCustomCharge,
  unfreezeCard,
} from "./lib/api";
import { formatRateDisplay } from "./lib/format";
import type {
  BeloMCPStatusResponse,
  CardChargeEventInput,
  GuardDecisionPayload,
  HumanAction,
  ReferencePricesResponse,
  ScenarioId,
  UserDashboardResponse,
} from "./types/api";
import { BeloMobileCard } from "./components/BeloMobileCard";
import { DecisionDetailSheet } from "./components/DecisionDetailSheet";
import { DemoSimulatorPanel } from "./components/DemoSimulatorPanel";
import { MobileActivityList } from "./components/MobileActivityList";
import { MobileRulesTab } from "./components/MobileRulesTab";
import { PendingAlertCard } from "./components/PendingAlertCard";

type AppTab = "home" | "activity" | "rules";

const TABS: { id: AppTab; label: string; icon: typeof Home }[] = [
  { id: "home", label: "Inicio", icon: Home },
  { id: "activity", label: "Actividad", icon: Activity },
  { id: "rules", label: "Reglas", icon: BookLock },
];

export function App() {
  const [dashboard, setDashboard] = useState<UserDashboardResponse | null>(null);
  const [prices, setPrices] = useState<ReferencePricesResponse | null>(null);
  const [mcpStatus, setMcpStatus] = useState<BeloMCPStatusResponse | null>(null);
  const [pricesLoading, setPricesLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [activeScenario, setActiveScenario] = useState<ScenarioId | null>(null);
  const [actingEventId, setActingEventId] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<AppTab>("home");
  const [selectedEventId, setSelectedEventId] = useState<string | null>(null);
  const [mobileSimOpen, setMobileSimOpen] = useState(false);
  const [nowMs, setNowMs] = useState<number>(() => Date.now());
  const requestSeqRef = useRef(0);
  const latestAppliedSeqRef = useRef(0);

  const loadDashboard = useCallback(async () => {
    const seq = ++requestSeqRef.current;
    try {
      const data = await fetchDashboard(DEMO_USER_ID);
      if (seq >= latestAppliedSeqRef.current) {
        latestAppliedSeqRef.current = seq;
        setDashboard(data);
      }
    } catch {
      // Handled when user triggers actions
    }
  }, []);

  const loadPrices = useCallback(async (forceRefresh = false) => {
    setPricesLoading(true);
    try {
      const data = await fetchReferencePrices(forceRefresh);
      setPrices(data);
    } catch {
      // Keep last cached rates
    } finally {
      setPricesLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadDashboard();
    void loadPrices(false);
    void fetchBeloMcpStatus().then(setMcpStatus).catch(() => undefined);

    const pollId = window.setInterval(() => {
      void loadDashboard();
    }, 2000);
    return () => window.clearInterval(pollId);
  }, [loadDashboard, loadPrices]);

  useEffect(() => {
    const clockId = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(clockId);
  }, []);

  const formatError = (err: unknown): string =>
    err instanceof ApiError || err instanceof Error ? err.message : "Error inesperado.";

  const handleResetDemo = async () => {
    setBusy(true);
    toast.dismiss();
    try {
      await resetDemo();
      await loadDashboard();
      setSelectedEventId(null);
      toast.success("Demo reiniciada", {
        description: "Tarjeta card_demo_01 en estado ACTIVE y 3 reglas base cargadas.",
      });
    } catch (err) {
      toast.error(formatError(err));
    } finally {
      setBusy(false);
    }
  };

  const handleRunScenario = async (scenarioId: ScenarioId) => {
    setBusy(true);
    setActiveScenario(scenarioId);
    setActiveTab("home");
    toast.dismiss();
    try {
      const res = await runDemoScenario(scenarioId);
      await loadDashboard();
      toast(res.title, {
        description: `Estado: ${res.primary_decision.state} · Tarjeta: ${res.card_status_after}`,
      });
    } catch (err) {
      toast.error(formatError(err));
    } finally {
      setActiveScenario(null);
      setBusy(false);
    }
  };

  const handleSubmitCustomCharge = async (event: CardChargeEventInput) => {
    setBusy(true);
    setActiveTab("home");
    toast.dismiss();
    try {
      const decision = await sendCustomCharge(event);
      await loadDashboard();
      toast(`Cobro → ${decision.state}`, {
        description: `Tarjeta: ${decision.card_status} · ${decision.human_explanation}`,
      });
    } catch (err) {
      toast.error(formatError(err));
    } finally {
      setBusy(false);
    }
  };

  const handleHumanAction = async (eventId: string, action: HumanAction) => {
    setActingEventId(eventId);
    toast.dismiss();
    try {
      const updated = await actOnDecision(eventId, DEMO_USER_ID, action);
      await loadDashboard();
      if (updated.state === "APPROVED_BY_USER") {
        toast.success(`Decisión: ${updated.state}`, { description: updated.human_explanation });
      } else if (updated.state === "FROZEN_CARD") {
        toast.error(`Tarjeta ${updated.card_status}`, { description: updated.human_explanation });
      } else {
        toast(`Decisión: ${updated.state}`, { description: updated.human_explanation });
      }
    } catch (err) {
      await loadDashboard();
      toast.error(formatError(err));
    } finally {
      setActingEventId(null);
    }
  };

  const handleUnfreezeCard = async (cardId: string) => {
    setBusy(true);
    toast.dismiss();
    try {
      const res = await unfreezeCard(cardId, DEMO_USER_ID);
      await loadDashboard();
      toast.success(`Tarjeta ${res.card_status}`, {
        description: `${res.card_id} reactivada (${res.previous_status} → ${res.card_status}).`,
      });
    } catch (err) {
      toast.error(formatError(err));
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteMerchant = async (merchantKey: string) => {
    setBusy(true);
    toast.dismiss();
    try {
      await deleteMerchant(DEMO_USER_ID, merchantKey);
      await loadDashboard();
      toast(`Regla '${merchantKey}' eliminada`);
    } catch (err) {
      toast.error(formatError(err));
    } finally {
      setBusy(false);
    }
  };

  const handleForceExpire = async () => {
    setBusy(true);
    toast.dismiss();
    try {
      const res = await forceExpirePending();
      await loadDashboard();
      toast(
        res.expired_count > 0
          ? `${res.expired_count} cobro(s) → EXPIRED`
          : "Sin cobros vencidos",
      );
    } catch (err) {
      toast.error(formatError(err));
    } finally {
      setBusy(false);
    }
  };

  const primaryCard = dashboard?.cards?.[0] ?? null;
  const decisions = dashboard?.decisions ?? [];
  const selectedDecision: GuardDecisionPayload | null =
    selectedEventId ? decisions.find((d) => d.event_id === selectedEventId) ?? null : null;
  const pendingDecisions = decisions.filter((d) => d.state === "PENDING_REVIEW");
  const recentDecisions = decisions.filter((d) => d.state !== "PENDING_REVIEW");
  const pertRate = prices?.rates_units_per_usd?.PERt?.rate ?? prices?.rates_units_per_usd?.PEN?.rate;

  return (
    <div className="ambient-bg flex min-h-screen w-full items-center justify-center sm:px-6 sm:py-6">
      <Toaster
        theme="dark"
        position="top-center"
        duration={3200}
        toastOptions={{
          style: {
            background: "#0F172A",
            border: "1px solid #334155",
            color: "#F8FAFC",
          },
          classNames: {
            toast: "!bg-[#0F172A] !text-[#F8FAFC] !border !border-slate-700 shadow-2xl",
            title: "!text-[#F8FAFC] !font-semibold !text-xs",
            description: "!text-slate-200 !text-[11px]",
          },
        }}
      />

      <div className="flex w-full max-w-[840px] flex-col items-center justify-center gap-6 lg:flex-row lg:items-start">
        {/* ========== MOBILE APP SHELL ========== */}
        <div className="relative flex h-[100dvh] w-full flex-col overflow-hidden bg-[#090D16] sm:h-[820px] sm:w-[410px] sm:rounded-[42px] sm:shadow-[0_30px_90px_-20px_rgba(0,0,0,0.85)] sm:ring-1 sm:ring-white/[0.12]">
          {/* App Top Bar */}
          <header className="flex shrink-0 items-center justify-between px-5 pb-3 pt-5">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-2xl bg-[#06B6D4]/15 text-[#06B6D4] ring-1 ring-[#06B6D4]/30">
                <Shield className="h-4 w-4" />
              </div>
              <div>
                <div className="text-sm font-bold leading-tight text-white">Belo Guard</div>
                <div className="font-mono text-[10px] text-slate-400 tabular-nums">
                  {DEMO_USER_ID} · 1 USD ≈ S/ {pertRate ? formatRateDisplay(pertRate, 2) : "—"}
                </div>
              </div>
            </div>

            <div className="flex items-center gap-1.5">
              <span className="inline-flex items-center gap-1.5 rounded-full bg-white/[0.05] px-2.5 py-1 text-[10px] font-medium text-slate-300 ring-1 ring-white/[0.07]">
                <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[#10B981]" />
                Live · 2s
              </span>

              <button
                type="button"
                onClick={() => setMobileSimOpen(true)}
                aria-label="Abrir simulador"
                className="inline-flex items-center justify-center rounded-full bg-white/[0.06] p-1.5 text-slate-300 ring-1 ring-white/[0.08] lg:hidden"
              >
                <SlidersHorizontal className="h-3.5 w-3.5" />
              </button>
            </div>
          </header>

          {/* Scrollable Mobile Content */}
          <main className="flex-1 overflow-y-auto px-5 pb-24 pt-1 no-scrollbar">
            <AnimatePresence mode="wait">
              {activeTab === "home" && (
                <motion.div
                  key="home"
                  initial={{ opacity: 0, y: 8 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -8 }}
                  transition={{ duration: 0.18 }}
                  className="space-y-5"
                >
                  <BeloMobileCard
                    card={primaryCard}
                    metrics={dashboard?.metrics ?? null}
                    mcpStatus={mcpStatus}
                    merchantCount={dashboard?.merchant_book.length ?? 0}
                    busy={busy}
                    onUnfreeze={(id) => void handleUnfreezeCard(id)}
                  />

                  <AnimatePresence>
                    {pendingDecisions.map((decision) => (
                      <PendingAlertCard
                        key={decision.event_id}
                        decision={decision}
                        nowMs={nowMs}
                        acting={actingEventId === decision.event_id}
                        onAction={(id, act) => void handleHumanAction(id, act)}
                        onInspect={(d) => setSelectedEventId(d.event_id)}
                      />
                    ))}
                  </AnimatePresence>

                  <div className="space-y-2.5">
                    <div className="flex items-center justify-between px-1">
                      <h2 className="text-xs font-bold uppercase tracking-wider text-slate-300">
                        Actividad reciente
                      </h2>
                      {decisions.length > 0 && (
                        <button
                          type="button"
                          onClick={() => setActiveTab("activity")}
                          className="text-[11px] font-semibold text-[#06B6D4]"
                        >
                          Ver todo ({decisions.length})
                        </button>
                      )}
                    </div>
                    <MobileActivityList
                      decisions={recentDecisions.slice(0, 6)}
                      onSelect={(d) => setSelectedEventId(d.event_id)}
                    />
                  </div>
                </motion.div>
              )}

              {activeTab === "activity" && (
                <motion.div
                  key="activity"
                  initial={{ opacity: 0, y: 8 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -8 }}
                  transition={{ duration: 0.18 }}
                  className="space-y-3"
                >
                  <div className="flex items-center justify-between px-1">
                    <h2 className="text-sm font-bold text-white">Historial completo</h2>
                    <span className="font-mono text-xs text-slate-300 tabular-nums">
                      {decisions.length}
                    </span>
                  </div>
                  <MobileActivityList
                    decisions={decisions}
                    onSelect={(d) => setSelectedEventId(d.event_id)}
                  />
                </motion.div>
              )}

              {activeTab === "rules" && (
                <motion.div
                  key="rules"
                  initial={{ opacity: 0, y: 8 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -8 }}
                  transition={{ duration: 0.18 }}
                >
                  <MobileRulesTab
                    userId={dashboard?.user_id ?? DEMO_USER_ID}
                    entries={dashboard?.merchant_book ?? []}
                    busy={busy}
                    onDelete={(key) => void handleDeleteMerchant(key)}
                  />
                </motion.div>
              )}
            </AnimatePresence>
          </main>

          {/* Bottom Navigation */}
          <nav className="absolute bottom-3 left-4 right-4 z-20 flex items-center justify-around rounded-[26px] bg-[#111827]/90 p-1.5 ring-1 ring-white/[0.1] backdrop-blur-xl">
            {TABS.map((tab) => {
              const Icon = tab.icon;
              const isActive = activeTab === tab.id;
              const badge =
                tab.id === "home" && pendingDecisions.length > 0
                  ? pendingDecisions.length
                  : tab.id === "rules" && (dashboard?.merchant_book.length ?? 0) > 0
                    ? dashboard?.merchant_book.length
                    : null;

              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setActiveTab(tab.id)}
                  className="relative flex flex-1 flex-col items-center gap-0.5 rounded-[20px] py-2 text-[10px] font-semibold transition"
                >
                  {isActive && (
                    <motion.div
                      layoutId="activeMobileTab"
                      transition={{ type: "spring", stiffness: 400, damping: 32 }}
                      className="absolute inset-0 rounded-[20px] bg-white/[0.09]"
                    />
                  )}
                  <span
                    className={`relative z-10 ${
                      isActive ? "text-[#06B6D4]" : "text-slate-400"
                    }`}
                  >
                    <Icon className="h-4 w-4" />
                    {badge && (
                      <span
                        className={`absolute -right-2.5 -top-1 flex h-3.5 min-w-[14px] items-center justify-center rounded-full px-1 font-mono text-[9px] font-bold text-slate-950 ${
                          tab.id === "home" ? "bg-[#F59E0B]" : "bg-[#06B6D4]"
                        }`}
                      >
                        {badge}
                      </span>
                    )}
                  </span>
                  <span
                    className={`relative z-10 ${
                      isActive ? "text-white" : "text-slate-400"
                    }`}
                  >
                    {tab.label}
                  </span>
                </button>
              );
            })}
          </nav>

          {/* Detail Sheet (live-synced via selectedEventId) */}
          <DecisionDetailSheet
            decision={selectedDecision}
            auditEntries={dashboard?.audit_log ?? []}
            acting={selectedDecision ? actingEventId === selectedDecision.event_id : false}
            onClose={() => setSelectedEventId(null)}
            onAction={(id, act) => void handleHumanAction(id, act)}
          />

          {/* Mobile Drawer for Demo Simulator */}
          <AnimatePresence>
            {mobileSimOpen && (
              <div className="absolute inset-0 z-50 flex items-end lg:hidden">
                <motion.div
                  initial={{ opacity: 0 }}
                  animate={{ opacity: 1 }}
                  exit={{ opacity: 0 }}
                  onClick={() => setMobileSimOpen(false)}
                  className="absolute inset-0 bg-black/70 backdrop-blur-sm"
                />
                <motion.div
                  initial={{ y: "100%" }}
                  animate={{ y: 0 }}
                  exit={{ y: "100%" }}
                  transition={{ type: "spring", stiffness: 360, damping: 34 }}
                  className="relative z-10 max-h-[88%] w-full overflow-y-auto p-3 no-scrollbar"
                >
                  <DemoSimulatorPanel
                    prices={prices}
                    pricesLoading={pricesLoading}
                    mcpStatus={mcpStatus}
                    activeScenario={activeScenario}
                    busy={busy}
                    onRefreshPrices={() => void loadPrices(true)}
                    onResetDemo={() => void handleResetDemo()}
                    onRunScenario={(id) => void handleRunScenario(id)}
                    onSubmitCustomCharge={handleSubmitCustomCharge}
                    onForceExpire={() => void handleForceExpire()}
                    onCloseMobile={() => setMobileSimOpen(false)}
                  />
                </motion.div>
              </div>
            )}
          </AnimatePresence>
        </div>

        {/* ========== DESKTOP DEMO SIMULATOR DOCK ========== */}
        <div className="hidden w-[340px] shrink-0 lg:block">
          <DemoSimulatorPanel
            prices={prices}
            pricesLoading={pricesLoading}
            mcpStatus={mcpStatus}
            activeScenario={activeScenario}
            busy={busy}
            onRefreshPrices={() => void loadPrices(true)}
            onResetDemo={() => void handleResetDemo()}
            onRunScenario={(id) => void handleRunScenario(id)}
            onSubmitCustomCharge={handleSubmitCustomCharge}
            onForceExpire={() => void handleForceExpire()}
          />
        </div>
      </div>
    </div>
  );
}

export default App;
