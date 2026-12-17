import type { TradeItem } from "../types/api";
import { Panel } from "./ui/Panel";

interface TimeAndSalesProps {
  symbol: string;
  trades: TradeItem[];
  isLoading: boolean;
  error: string | null;
}

export function TimeAndSales({ symbol, trades, isLoading, error }: TimeAndSalesProps) {
  return (
    <Panel
      title={`Time & Sales · ${symbol}`}
      badge={trades[0]?.data_source ?? "SIMULATED"}
      isLoading={isLoading}
      error={error}
      isEmpty={trades.length === 0}
      emptyText="No executions yet for this symbol."
      className="h-full"
    >
      <div className="space-y-0.5 text-xs font-mono-num">
        <div className="grid grid-cols-3 border-b border-slate-800 pb-1 text-[10px] uppercase text-slate-400">
          <span>Price</span>
          <span className="text-right">Size</span>
          <span className="text-right">Time</span>
        </div>
        {trades.map((t) => (
          <div
            key={t.id}
            className="grid grid-cols-3 items-center py-0.5 text-[11px] hover:bg-slate-800/40"
          >
            <span className="font-semibold text-cyan-300">{t.price}</span>
            <span className="text-right text-slate-200">{t.qty}</span>
            <span className="text-right text-slate-500">
              {new Date(t.executed_at).toLocaleTimeString()}
            </span>
          </div>
        ))}
      </div>
    </Panel>
  );
}
