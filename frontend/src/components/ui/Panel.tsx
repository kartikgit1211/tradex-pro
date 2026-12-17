import type { ReactNode } from "react";
import { AlertTriangle, Loader2 } from "lucide-react";

interface PanelProps {
  title: string;
  badge?: string;
  rightSlot?: ReactNode;
  isLoading?: boolean;
  error?: string | null;
  isEmpty?: boolean;
  emptyText?: string;
  className?: string;
  children: ReactNode;
}

export function Panel({
  title,
  badge,
  rightSlot,
  isLoading = false,
  error = null,
  isEmpty = false,
  emptyText = "No records available.",
  className = "",
  children,
}: PanelProps) {
  return (
    <section
      className={`flex flex-col rounded-md border border-slate-800 bg-slate-900/90 shadow-sm ${className}`}
    >
      <header className="flex items-center justify-between border-b border-slate-800 px-3 py-2">
        <div className="flex items-center gap-2">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-200">
            {title}
          </h2>
          {badge ? (
            <span className="rounded bg-cyan-950 px-1.5 py-0.5 text-[10px] font-semibold tracking-wide text-cyan-300 border border-cyan-800/60">
              {badge}
            </span>
          ) : null}
        </div>
        {rightSlot}
      </header>

      <div className="flex-1 overflow-auto p-2.5">
        {isLoading ? (
          <div className="flex h-full min-h-[96px] items-center justify-center gap-2 text-xs text-slate-400">
            <Loader2 className="h-4 w-4 animate-spin text-cyan-400" />
            <span>Loading...</span>
          </div>
        ) : error ? (
          <div className="flex items-start gap-2 rounded border border-red-900/70 bg-red-950/40 p-2.5 text-xs text-red-300">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-red-400" />
            <span>{error}</span>
          </div>
        ) : isEmpty ? (
          <div className="flex h-full min-h-[96px] items-center justify-center text-xs text-slate-500">
            {emptyText}
          </div>
        ) : (
          children
        )}
      </div>
    </section>
  );
}
