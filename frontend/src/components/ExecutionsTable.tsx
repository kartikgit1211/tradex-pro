import type { TradeItem } from "../types/api";
import { Panel } from "./ui/Panel";

interface ExecutionsTableProps {
  executions: TradeItem[];
  isLoading: boolean;
  error: string | null;
}

export function ExecutionsTable({ executions, isLoading, error }: ExecutionsTableProps) {
  return (
    <Panel
      title="User Executions"
      badge="SIMULATED"
      isLoading={isLoading}
      error={error}
      isEmpty={executions.length === 0}
      emptyText="No executions for your participant yet."
    >
      <div className="max-h-72 overflow-x-auto overflow-y-auto">
        <table className="w-full text-left text-xs font-mono-num">
          <thead>
            <tr className="border-b border-slate-800 text-[10px] uppercase text-slate-400">
              <th className="py-1 pr-2">Seq</th>
              <th className="py-1 pr-2">Symbol</th>
              <th className="py-1 pr-2">Side</th>
              <th className="py-1 pr-2 text-right">Qty</th>
              <th className="py-1 pr-2 text-right">Price</th>
              <th className="py-1 pr-2">Maker Order</th>
              <th className="py-1 pr-2">Taker Order</th>
              <th className="py-1 text-right">Time</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/60">
            {executions.map((t) => (
              <tr key={t.id} className="hover:bg-slate-800/40">
                <td className="py-1 pr-2 text-slate-400">#{t.sequence_number}</td>
                <td className="py-1 pr-2 font-semibold text-slate-100">{t.symbol}</td>
                <td
                  className={`py-1 pr-2 font-semibold ${
                    t.side === "BUY" ? "text-emerald-400" : "text-red-400"
                  }`}
                >
                  {t.side ?? "—"}
                </td>
                <td className="py-1 pr-2 text-right text-slate-200">{t.qty}</td>
                <td className="py-1 pr-2 text-right text-slate-200">{t.price}</td>
                <td className="py-1 pr-2 text-slate-400">{t.maker_order_id.slice(0, 12)}</td>
                <td className="py-1 pr-2 text-slate-400">{t.taker_order_id.slice(0, 12)}</td>
                <td className="py-1 text-right text-slate-400">
                  {new Date(t.executed_at).toLocaleTimeString()}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}
