import type { ChargeState } from "../types/api";

export interface StateBadgeStyle {
  label: string;
  shortLabel: string;
  textClass: string;
  dotClass: string;
  barClass: string;
}

export const STATE_STYLES: Record<ChargeState, StateBadgeStyle> = {
  RECEIVED: {
    label: "RECEIVED",
    shortLabel: "Recibido",
    textClass: "text-slate-400",
    dotClass: "bg-slate-400",
    barClass: "bg-slate-500",
  },
  AUTO_APPROVED: {
    label: "AUTO_APPROVED",
    shortLabel: "Auto-aprobado",
    textClass: "text-[#10B981]",
    dotClass: "bg-[#10B981]",
    barClass: "bg-[#10B981]",
  },
  APPROVED_BY_USER: {
    label: "APPROVED_BY_USER",
    shortLabel: "Aprobado",
    textClass: "text-[#10B981]",
    dotClass: "bg-[#10B981]",
    barClass: "bg-[#10B981]",
  },
  PENDING_REVIEW: {
    label: "PENDING_REVIEW",
    shortLabel: "Pendiente",
    textClass: "text-[#F59E0B]",
    dotClass: "bg-[#F59E0B]",
    barClass: "bg-[#F59E0B]",
  },
  REJECTED_BY_USER: {
    label: "REJECTED_BY_USER",
    shortLabel: "Rechazado",
    textClass: "text-[#EF4444]",
    dotClass: "bg-[#EF4444]",
    barClass: "bg-[#EF4444]",
  },
  FROZEN_CARD: {
    label: "FROZEN_CARD",
    shortLabel: "Tarjeta congelada",
    textClass: "text-[#EF4444]",
    dotClass: "bg-[#EF4444]",
    barClass: "bg-[#EF4444]",
  },
  EXPIRED: {
    label: "EXPIRED",
    shortLabel: "Expirado",
    textClass: "text-[#EF4444]",
    dotClass: "bg-[#EF4444]",
    barClass: "bg-[#EF4444]",
  },
  BLOCKED_CARD_FROZEN: {
    label: "BLOCKED_CARD_FROZEN",
    shortLabel: "Bloqueado",
    textClass: "text-[#EF4444]",
    dotClass: "bg-[#EF4444]",
    barClass: "bg-[#EF4444]",
  },
};

export function formatRateDisplay(rawRate: string, maxDecimals = 2): string {
  const numeric = Number(rawRate);
  if (!Number.isFinite(numeric)) {
    return rawRate;
  }
  if (numeric >= 100) {
    return numeric.toLocaleString("en-US", {
      minimumFractionDigits: 0,
      maximumFractionDigits: 0,
    });
  }
  return numeric.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: maxDecimals,
  });
}

export function formatMerchantTitle(merchantKey: string): string {
  const known: Record<string, string> = {
    netflix: "Netflix",
    spotify: "Spotify",
    icloud: "iCloud+",
  };
  if (known[merchantKey]) {
    return known[merchantKey];
  }
  return merchantKey
    .split(/[_\-\s]+/)
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

export function formatTimeShort(iso: string | null): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleTimeString("es-PE", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

export function formatDateOnly(iso: string | null): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleDateString("es-PE", {
    month: "short",
    day: "2-digit",
  });
}

export interface CountdownInfo {
  expired: boolean;
  secondsLeft: number;
  label: string;
  progressPct: number;
}

export function computeCountdown(
  createdAtIso: string,
  expiresAtIso: string | null,
  nowMs: number,
): CountdownInfo {
  if (!expiresAtIso) {
    return { expired: false, secondsLeft: 0, label: "—", progressPct: 0 };
  }
  const createdMs = new Date(createdAtIso).getTime();
  const expiresMs = new Date(expiresAtIso).getTime();
  const totalMs = Math.max(1000, expiresMs - createdMs);
  const remainingMs = Math.max(0, expiresMs - nowMs);
  const secondsLeft = Math.ceil(remainingMs / 1000);
  const progressPct = Math.min(100, Math.max(0, (remainingMs / totalMs) * 100));

  if (remainingMs <= 0) {
    return { expired: true, secondsLeft: 0, label: "00:00", progressPct: 0 };
  }

  const mins = Math.floor(secondsLeft / 60);
  const secs = secondsLeft % 60;
  const label = `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;

  return { expired: false, secondsLeft, label, progressPct };
}
