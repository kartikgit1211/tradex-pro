import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, Globe, Trash2 } from "lucide-react";
import { apiClient, ApiClientError } from "../lib/apiClient";
import type { CombinedValuationResponse, Instrument } from "../types/api";
import { Panel } from "./ui/Panel";

export function AlertsAndMarketsPanel({
  instruments,
  selectedSymbol,
}: {
  instruments: Instrument[];
  selectedSymbol: string;
}) {
  const queryClient = useQueryClient();

  const profilesQ = useQuery({
    queryKey: ["market-profiles"],
    queryFn: apiClient.getMarketProfiles,
    refetchInterval: 30000,
  });

  const priceAlertsQ = useQuery({
    queryKey: ["price-alerts"],
    queryFn: apiClient.getPriceAlerts,
    refetchInterval: 5000,
  });

  const [alertSym, setAlertSym] = useState(selectedSymbol);
  const [cond, setCond] = useState<"ABOVE" | "BELOW">("ABOVE");
  const [targetPx, setTargetPx] = useState("225.00");

  // Explicit FX Conversion Form (never implicit!)
  const [targetCurr, setTargetCurr] = useState("INR");
  const [usdInrRate, setUsdInrRate] = useState("85.50");
  const [fxTs, setFxTs] = useState(() => new Date().toISOString());
  const [fxResult, setFxResult] = useState<CombinedValuationResponse | null>(null);
  const [errMsg, setErrMsg] = useState<string | null>(null);

  const createAlertMut = useMutation({
    mutationFn: apiClient.createPriceAlert,
    onSuccess: () => {
      setErrMsg(null);
      void queryClient.invalidateQueries({ queryKey: ["price-alerts"] });
    },
    onError: (e) => setErrMsg(e instanceof ApiClientError ? e.message : (e as Error).message),
  });

  const evalAlertsMut = useMutation({
    mutationFn: apiClient.evaluatePriceAlerts,
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["price-alerts"] }),
  });

  const delAlertMut = useMutation({
    mutationFn: apiClient.deletePriceAlert,
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["price-alerts"] }),
  });

  const fxMut = useMutation({
    mutationFn: apiClient.computeCombinedValuation,
    onSuccess: (res) => {
      setErrMsg(null);
      setFxResult(res);
    },
    onError: (e) => setErrMsg(e instanceof ApiClientError ? e.message : (e as Error).message),
  });

  return (
    <div className="space-y-3">
      {errMsg ? (
        <div className="rounded border border-red-900 bg-red-950/60 px-3 py-1.5 text-xs text-red-300">
          {errMsg}
        </div>
      ) : null}

      <div className="grid gap-3 lg:grid-cols-2">
        {/* Market Profiles */}
        <Panel
          title="Multi-Market Profiles (India & US Sessions / Calendars)"
          badge="CONFIGURABLE"
          rightSlot={<Globe className="h-4 w-4 text-cyan-400" />}
          isLoading={profilesQ.isLoading}
          error={profilesQ.error ? (profilesQ.error as Error).message : null}
          isEmpty={!profilesQ.data || profilesQ.data.length === 0}
        >
          <div className="space-y-2.5 text-xs">
            {(profilesQ.data ?? []).map((p) => (
              <div
                key={p.market_code}
                className="rounded border border-slate-800 bg-slate-950 p-2.5 font-mono-num"
              >
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-cyan-300">
                    {p.market_code} · {p.name} ({p.currency})
                  </span>
                  <span
                    className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                      p.is_open
                        ? "bg-emerald-950 text-emerald-300 border border-emerald-700"
                        : "bg-slate-800 text-slate-300"
                    }`}
                  >
                    {p.session_status}
                  </span>
                </div>
                <div className="mt-1 text-[11px] text-slate-300">
                  Exchanges: {p.exchanges.join(", ")} | TZ: {p.timezone}
                </div>
                <div className="text-[11px] text-slate-400">
                  Pre-Open: {p.pre_open} | Regular: {p.regular_hours}
                </div>
                <div className="text-[10px] text-slate-500">
                  Configured Holidays: {p.holidays.join(", ") || "None"}
                </div>
              </div>
            ))}
          </div>
        </Panel>

        {/* Explicit FX Combined Portfolio Converter */}
        <Panel
          title="Explicit FX-Stamped Portfolio Valuation"
          badge="INR / USD SEGREGATED"
          isEmpty={false}
        >
          <div className="space-y-2.5 text-xs">
            <p className="text-[11px] text-slate-400">
              INR and USD ledgers remain strictly isolated. Combining balances requires an explicit
              FX rate and UTC timestamp below.
            </p>
            <div className="grid grid-cols-3 gap-2 font-mono-num">
              <div>
                <label className="mb-1 block text-[10px] text-slate-400">Target Currency</label>
                <select
                  aria-label="Target Currency"
                  value={targetCurr}
                  onChange={(e) => setTargetCurr(e.target.value)}
                  className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-100"
                >
                  <option value="INR">INR</option>
                  <option value="USD">USD</option>
                </select>
              </div>
              <div>
                <label className="mb-1 block text-[10px] text-slate-400">USD/INR Rate</label>
                <input
                  aria-label="FX Rate USD INR"
                  value={usdInrRate}
                  onChange={(e) => setUsdInrRate(e.target.value)}
                  className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-100"
                />
              </div>
              <div>
                <label className="mb-1 block text-[10px] text-slate-400">FX Timestamp</label>
                <input
                  aria-label="FX Timestamp"
                  value={fxTs}
                  onChange={(e) => setFxTs(e.target.value)}
                  className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-[10px] text-slate-200"
                />
              </div>
            </div>
            <button
              type="button"
              disabled={fxMut.isPending}
              onClick={() =>
                fxMut.mutate({
                  target_currency: targetCurr,
                  fx_base: "USD",
                  fx_quote: "INR",
                  fx_rate: usdInrRate,
                  fx_timestamp: fxTs,
                })
              }
              className="rounded bg-cyan-600 px-3 py-1 text-xs font-semibold text-white hover:bg-cyan-500"
            >
              Compute FX-Stamped Valuation
            </button>
            {fxResult ? (
              <div className="rounded border border-slate-800 bg-slate-950 p-2 font-mono-num text-[11px]">
                <div className="font-bold text-emerald-300">
                  Combined ({fxResult.target_currency}): {fxResult.combined_total}
                </div>
                <div className="text-slate-400">
                  Native: {JSON.stringify(fxResult.native_balances)}
                </div>
              </div>
            ) : null}
          </div>
        </Panel>
      </div>

      {/* Price Alerts & Notifications */}
      <Panel
        title="Price Alerts & Notifications"
        badge="SIMULATED MARKS"
        rightSlot={
          <div className="flex items-center gap-2">
            <Bell className="h-4 w-4 text-amber-400" />
            <button
              type="button"
              onClick={() => evalAlertsMut.mutate()}
              className="rounded border border-slate-700 bg-slate-800 px-2 py-0.5 text-[11px] text-slate-200 hover:bg-slate-700"
            >
              Check Marks Now
            </button>
          </div>
        }
        error={priceAlertsQ.error ? (priceAlertsQ.error as Error).message : null}
        isEmpty={false}
      >
        <div className="space-y-3 text-xs">
          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="Alert Symbol"
              value={alertSym}
              onChange={(e) => setAlertSym(e.target.value)}
              className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-100"
            >
              {instruments.map((i) => (
                <option key={i.symbol} value={i.symbol}>
                  {i.symbol}
                </option>
              ))}
            </select>
            <select
              aria-label="Alert Condition"
              value={cond}
              onChange={(e) => setCond(e.target.value as "ABOVE" | "BELOW")}
              className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-100"
            >
              <option value="ABOVE">ABOVE (&gt;=)</option>
              <option value="BELOW">BELOW (&lt;=)</option>
            </select>
            <input
              aria-label="Target Price"
              value={targetPx}
              onChange={(e) => setTargetPx(e.target.value)}
              className="font-mono-num w-28 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-100"
            />
            <button
              type="button"
              disabled={createAlertMut.isPending}
              onClick={() =>
                createAlertMut.mutate({ symbol: alertSym, condition: cond, target_price: targetPx })
              }
              className="rounded bg-cyan-600 px-3 py-1 font-semibold text-white hover:bg-cyan-500"
            >
              Create Price Alert
            </button>
          </div>

          <div className="space-y-1">
            {(priceAlertsQ.data ?? []).map((pa) => (
              <div
                key={pa.id}
                className="flex items-center justify-between rounded border border-slate-800 bg-slate-950 px-2.5 py-1.5 font-mono-num text-[11px]"
              >
                <div>
                  <span className="font-semibold text-slate-100">{pa.symbol}</span>{" "}
                  <span className="text-slate-400">
                    {pa.condition} {pa.target_price}
                  </span>
                  {pa.status === "TRIGGERED" ? (
                    <span className="ml-2 rounded bg-amber-950 px-1.5 py-0.5 text-[10px] text-amber-300 border border-amber-700">
                      TRIGGERED @ {pa.triggered_price}
                    </span>
                  ) : (
                    <span className="ml-2 rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                      ACTIVE
                    </span>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => delAlertMut.mutate(pa.id)}
                  className="text-slate-500 hover:text-red-400"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            ))}
          </div>
        </div>
      </Panel>
    </div>
  );
}
