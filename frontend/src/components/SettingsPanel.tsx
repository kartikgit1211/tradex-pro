import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Save } from "lucide-react";
import { apiClient, ApiClientError } from "../lib/apiClient";
import { useAuthStore } from "../store/useAuthStore";
import type { AccountRiskSummary, Instrument } from "../types/api";
import { Panel } from "./ui/Panel";

interface SettingsPanelProps {
  instruments: Instrument[];
  wsConnected: boolean;
}

export function SettingsPanel({ instruments, wsConnected }: SettingsPanelProps) {
  const queryClient = useQueryClient();
  const user = useAuthStore((s) => s.user);
  const riskQ = useQuery({
    queryKey: ["risk-summary"],
    queryFn: apiClient.getRiskSummary,
  });

  const accts = riskQ.data?.accounts ?? [];
  const [selectedAcctId, setSelectedAcctId] = useState("");
  const activeAcct: AccountRiskSummary | undefined =
    accts.find((a) => a.account_id === selectedAcctId) ?? accts[0];

  const [maxOrderQty, setMaxOrderQty] = useState("");
  const [maxOrderNotional, setMaxOrderNotional] = useState("");
  const [maxPositionQty, setMaxPositionQty] = useState("");
  const [maxGrossExposure, setMaxGrossExposure] = useState("");
  const [priceBandPct, setPriceBandPct] = useState("");
  const [maxOrdersPerWin, setMaxOrdersPerWin] = useState("60");
  const [savedMsg, setSavedMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!activeAcct) return;
    setSelectedAcctId(activeAcct.account_id);
    setMaxOrderQty(activeAcct.limits.max_order_qty);
    setMaxOrderNotional(activeAcct.limits.max_order_notional);
    setMaxPositionQty(activeAcct.limits.max_position_qty);
    setMaxGrossExposure(activeAcct.limits.max_gross_exposure);
    setPriceBandPct(activeAcct.limits.price_band_pct);
    setMaxOrdersPerWin(String(activeAcct.limits.max_orders_per_window));
  }, [activeAcct]);

  const updateMut = useMutation({
    mutationFn: apiClient.updateRiskLimits,
    onSuccess: () => {
      setSavedMsg("Risk limits updated & audited on backend.");
      void queryClient.invalidateQueries({ queryKey: ["risk-summary"] });
    },
    onError: () => setSavedMsg(null),
  });

  const mutErr =
    updateMut.error instanceof ApiClientError
      ? `${updateMut.error.code}: ${updateMut.error.message}`
      : updateMut.error
        ? (updateMut.error as Error).message
        : null;

  return (
    <div className="grid gap-3 lg:grid-cols-2">
      <Panel
        title="Configurable Pre-Trade Risk Limits"
        badge="BACKEND ENFORCED"
        isLoading={riskQ.isLoading}
        error={riskQ.error ? (riskQ.error as Error).message : mutErr}
        isEmpty={accts.length === 0}
        emptyText="No trading accounts loaded."
      >
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (!activeAcct) return;
            updateMut.mutate({
              account_id: activeAcct.account_id,
              max_order_qty: maxOrderQty,
              max_order_notional: maxOrderNotional,
              max_position_qty: maxPositionQty,
              max_gross_exposure: maxGrossExposure,
              price_band_pct: priceBandPct,
              max_orders_per_window: Number(maxOrdersPerWin) || 60,
            });
          }}
          className="space-y-3 text-xs"
        >
          <div>
            <label className="mb-1 block text-[11px] text-slate-400">Account</label>
            <select
              value={selectedAcctId}
              onChange={(e) => setSelectedAcctId(e.target.value)}
              className="w-full rounded border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-slate-100"
            >
              {accts.map((a) => (
                <option key={a.account_id} value={a.account_id}>
                  {a.account_id} ({a.currency})
                </option>
              ))}
            </select>
          </div>

          <div className="grid grid-cols-2 gap-2 font-mono-num">
            <div>
              <label className="mb-1 block text-[11px] text-slate-400">Max Order Qty</label>
              <input
                aria-label="Max Order Qty"
                value={maxOrderQty}
                onChange={(e) => setMaxOrderQty(e.target.value)}
                className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-100"
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] text-slate-400">Max Order Notional</label>
              <input
                aria-label="Max Order Notional"
                value={maxOrderNotional}
                onChange={(e) => setMaxOrderNotional(e.target.value)}
                className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-100"
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] text-slate-400">Max Position Qty</label>
              <input
                aria-label="Max Position Qty"
                value={maxPositionQty}
                onChange={(e) => setMaxPositionQty(e.target.value)}
                className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-100"
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] text-slate-400">Max Gross Exposure</label>
              <input
                aria-label="Max Gross Exposure"
                value={maxGrossExposure}
                onChange={(e) => setMaxGrossExposure(e.target.value)}
                className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-100"
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] text-slate-400">Price Band Pct</label>
              <input
                aria-label="Price Band Pct"
                value={priceBandPct}
                onChange={(e) => setPriceBandPct(e.target.value)}
                className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-100"
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] text-slate-400">Orders / Window</label>
              <input
                aria-label="Orders Per Window"
                type="number"
                value={maxOrdersPerWin}
                onChange={(e) => setMaxOrdersPerWin(e.target.value)}
                className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-100"
              />
            </div>
          </div>

          {savedMsg ? (
            <div className="rounded border border-emerald-800/70 bg-emerald-950/40 px-2.5 py-1.5 text-[11px] text-emerald-300">
              {savedMsg}
            </div>
          ) : null}

          <button
            type="submit"
            disabled={updateMut.isPending}
            className="inline-flex items-center gap-1.5 rounded bg-cyan-600 px-3 py-1.5 font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
          >
            <Save className="h-3.5 w-3.5" />
            Save Risk Limits
          </button>
        </form>
      </Panel>

      <Panel
        title="Terminal Session & Exchange Rules"
        badge="SIMULATED"
        isEmpty={instruments.length === 0}
        emptyText="No instruments configured."
      >
        <div className="space-y-3 text-xs">
          <div className="rounded border border-slate-800 bg-slate-950 p-2.5 font-mono-num text-[11px] text-slate-300">
            <div>
              User: <span className="text-slate-100">{user?.username}</span> · Role:{" "}
              <span className="text-cyan-300">{user?.role}</span>
            </div>
            <div>
              WebSocket Feed:{" "}
              <span className={wsConnected ? "text-emerald-400" : "text-amber-400"}>
                {wsConnected ? "CONNECTED (WS Live)" : "POLLING FALLBACK"}
              </span>
            </div>
            <div className="text-slate-400">
              Virtual money only · Separate INR &amp; USD ledger accounting.
            </div>
          </div>

          <div className="max-h-60 overflow-y-auto">
            <table className="w-full text-left text-[11px] font-mono-num">
              <thead>
                <tr className="border-b border-slate-800 text-[10px] uppercase text-slate-400">
                  <th className="py-1 pr-2">Symbol</th>
                  <th className="py-1 pr-2">Exchange</th>
                  <th className="py-1 pr-2 text-right">Tick</th>
                  <th className="py-1 pr-2 text-right">Lot</th>
                  <th className="py-1 text-right">Source</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {instruments.map((inst) => (
                  <tr key={inst.id}>
                    <td className="py-1 pr-2 font-semibold text-slate-100">{inst.symbol}</td>
                    <td className="py-1 pr-2 text-slate-400">
                      {inst.exchange_code} ({inst.currency})
                    </td>
                    <td className="py-1 pr-2 text-right text-slate-300">{inst.tick_size}</td>
                    <td className="py-1 pr-2 text-right text-slate-300">{inst.lot_size}</td>
                    <td className="py-1 text-right text-cyan-300">{inst.data_source_label}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </Panel>
    </div>
  );
}
