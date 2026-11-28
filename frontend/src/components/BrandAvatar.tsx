import { Cloud, ShieldAlert } from "lucide-react";

interface BrandAvatarProps {
  merchantKey: string;
  size?: "sm" | "md";
  isDanger?: boolean;
}

export function BrandAvatar({ merchantKey, size = "md", isDanger = false }: BrandAvatarProps) {
  const key = merchantKey.toLowerCase();
  const dim = size === "sm" ? "h-9 w-9 rounded-xl text-xs" : "h-11 w-11 rounded-2xl text-sm";
  const iconDim = size === "sm" ? "h-4 w-4" : "h-5 w-5";

  if (key.includes("netflix")) {
    return (
      <div className={`${dim} flex shrink-0 items-center justify-center bg-gradient-to-br from-[#E50914] to-[#991B1B] font-extrabold text-white`}>
        N
      </div>
    );
  }
  if (key.includes("spotify")) {
    return (
      <div className={`${dim} flex shrink-0 items-center justify-center bg-gradient-to-br from-[#1DB954] to-[#15803D] font-extrabold text-slate-950`}>
        S
      </div>
    );
  }
  if (key.includes("icloud") || key.includes("apple")) {
    return (
      <div className={`${dim} flex shrink-0 items-center justify-center bg-gradient-to-br from-sky-400 to-blue-600 text-white`}>
        <Cloud className={iconDim} />
      </div>
    );
  }
  if (isDanger) {
    return (
      <div className={`${dim} flex shrink-0 items-center justify-center bg-gradient-to-br from-[#EF4444]/30 to-[#991B1B]/40 text-[#FCA5A5] ring-1 ring-[#EF4444]/40`}>
        <ShieldAlert className={iconDim} />
      </div>
    );
  }

  const initials = key
    .split(/[_\-\s]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0]?.toUpperCase() ?? "")
    .join("");

  return (
    <div className={`${dim} flex shrink-0 items-center justify-center bg-gradient-to-br from-slate-700 to-slate-800 font-bold text-slate-200 ring-1 ring-white/10`}>
      {initials || "?"}
    </div>
  );
}
