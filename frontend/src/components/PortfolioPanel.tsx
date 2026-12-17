import type { AccountItem, PositionItem } from "../types/api";
import { Panel } from "./ui/Panel";

interface PortfolioPanelProps {
  accounts: AccountItem[];
  positions: PositionItem[];
  isLoading: boolean;
  error: string | null;
}

export function PortfolioPanel({
  accounts,
  positions,
  isLoading,
  error,
}: PortfolioPanelProps) {
  return (
    <Panel
      title="Accounts & Positions"
      badge="VIRTUAL"
      isLoading={isLoading}
      error={error}
      isEmpty={accounts.length === 0}
      emptyText="No trading accounts found."
    >
      <div className="space-y-3 text-xs">
        <div className="grid gap-2 sm:grid-cols-2">
          {accounts.map((a) => (
            <div
              key={a.id}
              className="rounded border border-slate-800 bg-slate-950/80 p-2.5 font-mono-num"
            >
              <div className="mb-1 flex items-center justify-between">
                <span className="font-semibold text-cyan-300">
                  {a.market_code} · {a.currency}
                </span>
                <span className="text-[11px] text-slate-400">Equity {a.equity}</span>
              </div>
              <div className="grid grid-cols-2 gap-y-1 text-[11px] text-slate-300">
                <span>Cash: {a.cash_balance}</span>
                <span className="text-right">Reserved: {a.reserved_cash}</span>
                <span>Buying Pwr: {a.buying_power}</span>
                <span
                  className={`text-right ${
                    Number(a.total_unrealized_pnl) >= 0 ? "text-emerald-400" : "text-red-400"
                  }`}
                >
                  uPnL: {a.total_unrealized_pnl}
                </span>
              </div>
            </div>
          ))}
        </div>

        {positions.length === 0 ? (
          <div className="rounded border border-dashed border-slate-800 py-4 text-center text-xs text-slate-500">
            No open positions yet. Place a crossing order to open a position.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs font-mono-num">
              <thead>
                <tr className="border-b border-slate-800 text-[10px] uppercase text-slate-400">
                  <th className="py-1 pr-2">Symbol</th>
                  <th className="py-1 pr-2 text-right">Qty</th>
                  <th className="py-1 pr-2 text-right">Avg Cost</th>
                  <th className="py-1 pr-2 text-right">Mark</th>
                  <th className="py-1 pr-2 text-right">Unrealized P&L</th>
                  <th className="py-1 text-right">Realized P&L</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {positions.map((p) => (
                  <tr key={`${p.currency}-${p.symbol}`}>
                    <td className="py-1 pr-2 font-semibold text-slate-100">
                      {p.symbol} <span className="text-[10px] text-slate-500">{p.currency}</span>
                    </td>
                    <td className="py-1 pr-2 text-right text-slate-200">{p.qty}</td>
                    <td className="py-1 pr-2 text-right text-slate-300">{p.avg_cost}</td>
                    <td className="py-1 pr-2 text-right text-slate-200">{p.mark_price}</td>
                    <td
                      className={`py-1 pr-2 text-right ${
                        Number(p.unrealized_pnl) >= 0 ? "text-emerald-400" : "text-red-400"
                      }`}
                    >
                      {p.unrealized_pnl}
                    </td>
                    <td
                      className={`py-1 text-right ${
                        Number(p.realized_pnl) >= 0 ? "text-emerald-400" : "text-red-400"
                      }`}
                    >
                      {p.realized_pnl}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </Panel>
  );
}
