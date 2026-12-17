import { useQuery } from "@tanstack/react-query";
import { ShieldAlert } from "lucide-react";
import { apiClient } from "../lib/apiClient";
import { Panel } from "./ui/Panel";

export function RiskAnalyticsPanel() {
  const riskQ = useQuery({
    queryKey: ["risk-summary"],
    queryFn: apiClient.getRiskSummary,
    refetchInterval: 5000,
  });

  const data = riskQ.data;

  return (
    <div className="space-y-3">
      <Panel
        title="Portfolio Risk Analytics & Exposure Limits"
        badge="VIRTUAL"
        isLoading={riskQ.isLoading}
        error={riskQ.error ? (riskQ.error as Error).message : null}
        isEmpty={!data || data.accounts.length === 0}
        emptyText="No risk accounts found."
      >
        <div className="grid gap-3 md:grid-cols-2">
          {(data?.accounts ?? []).map((acct) => {
            const maxGross = Math.max(1, Number(acct.limits.max_gross_exposure));
            const gross = Number(acct.gross_exposure);
            const utilPct = Math.min(100, (gross / maxGross) * 100);
            return (
              <div
                key={acct.account_id}
                className="space-y-2 rounded border border-slate-800 bg-slate-950 p-3 text-xs font-mono-num"
              >
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-cyan-300">
                    {acct.account_id} ({acct.currency})
                  </span>
                  <span className="text-slate-400">Equity {acct.equity}</span>
                </div>

                <div className="grid grid-cols-2 gap-2 text-[11px]">
                  <div>Gross Exposure: {acct.gross_exposure}</div>
                  <div className="text-right">Net Exposure: {acct.net_exposure}</div>
                  <div>Leverage: {acct.leverage}x</div>
                  <div className="text-right">Concentration HHI: {acct.concentration_hhi}</div>
                  <div>Max Weight: {acct.max_single_symbol_weight}</div>
                  <div className="text-right">Price Band: {acct.limits.price_band_pct}</div>
                </div>

                <div>
                  <div className="mb-1 flex justify-between text-[10px] text-slate-400">
                    <span>Exposure Limit Utilization ({utilPct.toFixed(1)}%)</span>
                    <span>Cap: {acct.limits.max_gross_exposure}</span>
                  </div>
                  <div className="h-2 overflow-hidden rounded bg-slate-800">
                    <div
                      className={`h-full ${
                        utilPct > 80
                          ? "bg-red-500"
                          : utilPct > 50
                            ? "bg-amber-400"
                            : "bg-emerald-500"
                      }`}
                      style={{ width: `${utilPct}%` }}
                    />
                  </div>
                </div>

                <div className="grid grid-cols-3 gap-1 border-t border-slate-800 pt-2 text-[10px] text-slate-400">
                  <span>Max Ord Qty: {acct.limits.max_order_qty}</span>
                  <span>Max Pos Qty: {acct.limits.max_position_qty}</span>
                  <span className="text-right">
                    Rate: {acct.limits.max_orders_per_window}/win
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      </Panel>

      <Panel
        title="Recent Risk Limit Events & Alerts"
        badge="SIMULATED"
        rightSlot={<ShieldAlert className="h-4 w-4 text-amber-400" />}
        isLoading={riskQ.isLoading}
        error={riskQ.error ? (riskQ.error as Error).message : null}
        isEmpty={!data || data.recent_risk_events.length === 0}
        emptyText="No risk rule breaches recorded yet."
      >
        <div className="max-h-72 overflow-x-auto overflow-y-auto">
          <table className="w-full text-left text-xs font-mono-num">
            <thead>
              <tr className="border-b border-slate-800 text-[10px] uppercase text-slate-400">
                <th className="py-1 pr-2">Time</th>
                <th className="py-1 pr-2">Account</th>
                <th className="py-1 pr-2">Rule</th>
                <th className="py-1 pr-2">Severity</th>
                <th className="py-1 pr-2">Action</th>
                <th className="py-1">Details</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60">
              {(data?.recent_risk_events ?? []).map((ev) => (
                <tr key={ev.id} className="hover:bg-slate-800/40">
                  <td className="py-1 pr-2 text-slate-400">
                    {new Date(ev.created_at).toLocaleTimeString()}
                  </td>
                  <td className="py-1 pr-2 text-slate-300">{ev.account_id}</td>
                  <td className="py-1 pr-2 font-semibold text-amber-300">{ev.rule_name}</td>
                  <td className="py-1 pr-2 text-red-400">{ev.severity}</td>
                  <td className="py-1 pr-2 text-slate-200">{ev.action_taken}</td>
                  <td className="py-1 text-slate-400">{ev.details}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
    </div>
  );
}
