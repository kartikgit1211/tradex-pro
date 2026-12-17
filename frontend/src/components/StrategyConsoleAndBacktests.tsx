import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ExternalLink, Play, Plus, SkipForward, Square } from "lucide-react";
import { apiClient, ApiClientError } from "../lib/apiClient";
import type { BacktestDetailResponse, BacktestRunResponse } from "../types/api";
import { Panel } from "./ui/Panel";

const DEFAULT_USER_STRATEGY = `import math

class CustomMomentum(Strategy):
    def on_tick(self, ctx, tick):
        px = float(tick.close)
        pos = float(ctx.positions.get(tick.symbol, "0"))
        if pos <= 0:
            ctx.submit_order(symbol=tick.symbol, side="BUY", qty=10, order_type="MARKET")
        ctx.log(f"Tick {tick.symbol} @ {px}")
`;

export function StrategyConsoleAndBacktests({ selectedSymbol }: { selectedSymbol: string }) {
  const queryClient = useQueryClient();

  const stratsQ = useQuery({
    queryKey: ["strategies"],
    queryFn: apiClient.getStrategies,
    refetchInterval: 4000,
  });

  const backtestsQ = useQuery({
    queryKey: ["backtests"],
    queryFn: apiClient.getBacktests,
    refetchInterval: 6000,
  });

  // Create Strategy Form
  const [name, setName] = useState("My EMA Strategy");
  const [stratType, setStratType] = useState<"BUILTIN" | "SANDBOXED_USER">("SANDBOXED_USER");
  const [builtinChoice, setBuiltinChoice] = useState("ema_crossover");
  const [code, setCode] = useState(DEFAULT_USER_STRATEGY);
  const [paramsJson, setParamsJson] = useState("{}");

  // Run Backtest Form
  const [btBuiltin, setBtBuiltin] = useState("sma_crossover");
  const [btStrategyId, setBtStrategyId] = useState("");
  const [btBars, setBtBars] = useState("120");
  const [btSeed, setBtSeed] = useState("42");
  const [btCapital, setBtCapital] = useState("100000");

  const [lastRun, setLastRun] = useState<BacktestRunResponse | null>(null);
  const [selectedBtId, setSelectedBtId] = useState<string | null>(null);
  const [actionErr, setActionErr] = useState<string | null>(null);

  const btDetailQ = useQuery<BacktestDetailResponse>({
    queryKey: ["backtest-detail", selectedBtId],
    enabled: Boolean(selectedBtId),
    queryFn: () => apiClient.getBacktestDetail(selectedBtId!),
  });

  const onErr = (err: unknown) => {
    if (err instanceof ApiClientError) setActionErr(`${err.code}: ${err.message}`);
    else setActionErr((err as Error).message);
  };

  const createMut = useMutation({
    mutationFn: apiClient.createStrategy,
    onSuccess: () => {
      setActionErr(null);
      void queryClient.invalidateQueries({ queryKey: ["strategies"] });
    },
    onError: onErr,
  });

  const startMut = useMutation({
    mutationFn: (id: string) => apiClient.startStrategy(id, selectedSymbol),
    onSuccess: () => {
      setActionErr(null);
      void queryClient.invalidateQueries({ queryKey: ["strategies"] });
    },
    onError: onErr,
  });

  const stepMut = useMutation({
    mutationFn: (id: string) => apiClient.stepStrategy(id, selectedSymbol),
    onSuccess: () => {
      setActionErr(null);
      void queryClient.invalidateQueries({ queryKey: ["strategies"] });
    },
    onError: onErr,
  });

  const stopMut = useMutation({
    mutationFn: apiClient.stopStrategy,
    onSuccess: () => {
      setActionErr(null);
      void queryClient.invalidateQueries({ queryKey: ["strategies"] });
    },
    onError: onErr,
  });

  const runBtMut = useMutation({
    mutationFn: apiClient.runBacktest,
    onSuccess: (res) => {
      setActionErr(null);
      setLastRun(res);
      setSelectedBtId(res.id);
      void queryClient.invalidateQueries({ queryKey: ["backtests"] });
    },
    onError: onErr,
  });

  async function openReport(backtestId: string) {
    try {
      const html = await apiClient.fetchBacktestReportHtml(backtestId);
      const blob = new Blob([html], { type: "text/html" });
      const url = URL.createObjectURL(blob);
      window.open(url, "_blank", "noopener");
    } catch (err) {
      onErr(err);
    }
  }

  const builtins = stratsQ.data?.builtins ?? ["sma_crossover", "ema_crossover", "buy_and_hold"];
  const userStrategies = stratsQ.data?.user_strategies ?? [];

  // Build mini SVG equity curve when a recent run exists
  const eqSvgPoints = (() => {
    const pts = lastRun?.equity_curve ?? [];
    if (pts.length < 2) return "";
    const vals = pts.map((p) => Number(p.equity));
    const minV = Math.min(...vals);
    const maxV = Math.max(...vals);
    const span = Math.max(1e-6, maxV - minV);
    return pts
      .map((p, idx) => {
        const x = (idx / (pts.length - 1)) * 290 + 5;
        const y = 75 - ((Number(p.equity) - minV) / span) * 65;
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");
  })();

  const activeMetrics = btDetailQ.data?.metrics ?? lastRun?.metrics;

  return (
    <div className="space-y-3">
      {actionErr ? (
        <div className="rounded border border-red-900 bg-red-950/60 px-3 py-2 text-xs text-red-300">
          {actionErr}
        </div>
      ) : null}

      <div className="grid gap-3 lg:grid-cols-12">
        {/* Strategy Console */}
        <div className="space-y-3 lg:col-span-6">
          <Panel
            title="Strategy Console (AST + Rule 9 Subprocess Sandbox)"
            badge="SIMULATED"
            isLoading={stratsQ.isLoading}
            error={stratsQ.error ? (stratsQ.error as Error).message : null}
            isEmpty={false}
          >
            <div className="space-y-3 text-xs">
              <div className="grid grid-cols-2 gap-2">
                <input
                  aria-label="Strategy Name"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Strategy name"
                  className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-100"
                />
                <select
                  aria-label="Strategy Mode"
                  value={stratType}
                  onChange={(e) => setStratType(e.target.value as "BUILTIN" | "SANDBOXED_USER")}
                  className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-100"
                >
                  <option value="SANDBOXED_USER">SANDBOXED_USER (Python)</option>
                  <option value="BUILTIN">BUILTIN Strategy</option>
                </select>
              </div>

              {stratType === "BUILTIN" ? (
                <select
                  aria-label="Built-in Strategy Key"
                  value={builtinChoice}
                  onChange={(e) => setBuiltinChoice(e.target.value)}
                  className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-100"
                >
                  {builtins.map((b) => (
                    <option key={b} value={b}>
                      {b}
                    </option>
                  ))}
                </select>
              ) : (
                <textarea
                  aria-label="User Strategy Code"
                  rows={5}
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                  className="font-mono-num w-full rounded border border-slate-700 bg-slate-950 p-2 text-[11px] text-slate-100"
                />
              )}

              <div className="flex items-center gap-2">
                <input
                  aria-label="Strategy Params JSON"
                  value={paramsJson}
                  onChange={(e) => setParamsJson(e.target.value)}
                  className="font-mono-num flex-1 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-[11px] text-slate-200"
                  placeholder='{"fast": 5}'
                />
                <button
                  type="button"
                  disabled={createMut.isPending}
                  onClick={() => {
                    let parsed: Record<string, unknown> = {};
                    try {
                      parsed = JSON.parse(paramsJson || "{}");
                    } catch {
                      setActionErr("Invalid JSON parameters");
                      return;
                    }
                    createMut.mutate({
                      name,
                      strategy_type: stratType,
                      code_or_module: stratType === "BUILTIN" ? builtinChoice : code,
                      params: parsed,
                    });
                  }}
                  className="inline-flex items-center gap-1 rounded bg-cyan-600 px-3 py-1 font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
                >
                  <Plus className="h-3.5 w-3.5" />
                  Save Strategy
                </button>
              </div>

              <div className="space-y-2 border-t border-slate-800 pt-2">
                {userStrategies.length === 0 ? (
                  <div className="text-center text-slate-500">No saved strategies yet.</div>
                ) : (
                  userStrategies.map((st) => (
                    <div
                      key={st.id}
                      className="space-y-1.5 rounded border border-slate-800 bg-slate-950 p-2.5"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div>
                          <span className="font-semibold text-slate-100">{st.name}</span>{" "}
                          <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-cyan-300">
                            {st.strategy_type}
                          </span>
                        </div>
                        <div className="flex items-center gap-1">
                          {!st.running ? (
                            <button
                              type="button"
                              onClick={() => startMut.mutate(st.id)}
                              className="inline-flex items-center gap-1 rounded bg-emerald-600 px-2 py-0.5 text-[11px] font-semibold text-white hover:bg-emerald-500"
                            >
                              <Play className="h-3 w-3" />
                              Start
                            </button>
                          ) : (
                            <>
                              <button
                                type="button"
                                onClick={() => stepMut.mutate(st.id)}
                                className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2 py-0.5 text-[11px] text-slate-200 hover:bg-slate-700"
                              >
                                <SkipForward className="h-3 w-3" />
                                Step
                              </button>
                              <button
                                type="button"
                                onClick={() => stopMut.mutate(st.id)}
                                className="inline-flex items-center gap-1 rounded bg-red-600 px-2 py-0.5 text-[11px] font-semibold text-white hover:bg-red-500"
                              >
                                <Square className="h-3 w-3" />
                                Stop
                              </button>
                            </>
                          )}
                        </div>
                      </div>

                      <div className="flex flex-wrap gap-3 font-mono-num text-[11px] text-slate-300">
                        <span>Status: {st.running ? "RUNNING" : "STOPPED"}</span>
                        <span
                          className={
                            Number(st.live_pnl) >= 0 ? "text-emerald-400" : "text-red-400"
                          }
                        >
                          Live P&amp;L: {st.live_pnl}
                        </span>
                        <span>Equity: {st.equity}</span>
                        <span>Pos: {st.position_qty}</span>
                        <span>Trades: {st.trades_count}</span>
                      </div>

                      {st.logs.length > 0 ? (
                        <pre className="max-h-24 overflow-y-auto rounded bg-slate-900 p-1.5 font-mono-num text-[10px] text-slate-400">
                          {st.logs.slice(-6).join("\n")}
                        </pre>
                      ) : null}
                    </div>
                  ))
                )}
              </div>
            </div>
          </Panel>
        </div>

        {/* Backtesting Lab & Results */}
        <div className="space-y-3 lg:col-span-6">
          <Panel
            title="Backtesting Lab & Causal Results"
            badge="SYNTHETIC"
            isLoading={backtestsQ.isLoading}
            error={backtestsQ.error ? (backtestsQ.error as Error).message : null}
            isEmpty={false}
          >
            <div className="space-y-3 text-xs">
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                <div>
                  <label className="mb-1 block text-[10px] text-slate-400">Built-in</label>
                  <select
                    aria-label="Backtest Builtin"
                    value={btBuiltin}
                    onChange={(e) => {
                      setBtBuiltin(e.target.value);
                      setBtStrategyId("");
                    }}
                    className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-100"
                  >
                    {builtins.map((b) => (
                      <option key={b} value={b}>
                        {b}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="mb-1 block text-[10px] text-slate-400">Or Saved Strat</label>
                  <select
                    aria-label="Backtest Saved Strategy"
                    value={btStrategyId}
                    onChange={(e) => setBtStrategyId(e.target.value)}
                    className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-100"
                  >
                    <option value="">(Use Built-in)</option>
                    {userStrategies.map((u) => (
                      <option key={u.id} value={u.id}>
                        {u.name}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="mb-1 block text-[10px] text-slate-400">Bars / Seed</label>
                  <div className="flex gap-1">
                    <input
                      aria-label="Backtest Bars"
                      type="number"
                      min={30}
                      max={1000}
                      value={btBars}
                      onChange={(e) => setBtBars(e.target.value)}
                      className="w-16 rounded border border-slate-700 bg-slate-950 px-1.5 py-1 text-slate-100"
                    />
                    <input
                      aria-label="Backtest Seed"
                      type="number"
                      min={1}
                      value={btSeed}
                      onChange={(e) => setBtSeed(e.target.value)}
                      className="w-14 rounded border border-slate-700 bg-slate-950 px-1.5 py-1 text-slate-100"
                    />
                  </div>
                </div>
                <div className="flex items-end">
                  <button
                    type="button"
                    disabled={runBtMut.isPending}
                    onClick={() =>
                      runBtMut.mutate({
                        strategy_id: btStrategyId || undefined,
                        builtin_name: btStrategyId ? undefined : btBuiltin,
                        symbols: [selectedSymbol],
                        n_bars: Math.max(30, Number(btBars) || 120),
                        seed: Math.max(1, Number(btSeed) || 42),
                        initial_capital: btCapital,
                        params: {},
                      })
                    }
                    className="w-full rounded bg-cyan-600 px-3 py-1 font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
                  >
                    {runBtMut.isPending ? "Running..." : "Run Backtest"}
                  </button>
                </div>
              </div>

              <div>
                <label className="mb-1 block text-[10px] text-slate-400">
                  Initial Capital (Decimal Virtual Currency)
                </label>
                <input
                  aria-label="Initial Capital"
                  value={btCapital}
                  onChange={(e) => setBtCapital(e.target.value)}
                  className="font-mono-num w-36 rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-slate-100"
                />
              </div>

              {eqSvgPoints ? (
                <div className="rounded border border-slate-800 bg-slate-950 p-2">
                  <div className="mb-1 flex justify-between text-[10px] text-slate-400">
                    <span>Equity Curve ({lastRun?.strategy_name})</span>
                    <span>{lastRun?.data_source}</span>
                  </div>
                  <svg viewBox="0 0 300 80" className="w-full">
                    <polyline
                      fill="none"
                      stroke="#06b6d4"
                      strokeWidth="1.8"
                      points={eqSvgPoints}
                    />
                  </svg>
                </div>
              ) : null}

              {activeMetrics ? (
                <div className="grid grid-cols-3 gap-1.5 font-mono-num text-[11px]">
                  {Object.entries(activeMetrics).map(([k, v]) => (
                    <div key={k} className="rounded border border-slate-800 bg-slate-950 px-2 py-1">
                      <div className="truncate text-[9px] uppercase text-slate-500">{k}</div>
                      <div className="font-semibold text-slate-100">{String(v)}</div>
                    </div>
                  ))}
                </div>
              ) : null}

              <div className="max-h-48 overflow-y-auto border-t border-slate-800 pt-2">
                <table className="w-full text-left text-[11px] font-mono-num">
                  <thead>
                    <tr className="border-b border-slate-800 text-[10px] uppercase text-slate-400">
                      <th className="py-1 pr-2">Run</th>
                      <th className="py-1 pr-2">Source</th>
                      <th className="py-1 pr-2 text-right">Return %</th>
                      <th className="py-1 pr-2 text-right">Sharpe</th>
                      <th className="py-1 text-right">Report</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60">
                    {(backtestsQ.data ?? []).map((b) => (
                      <tr
                        key={b.id}
                        onClick={() => setSelectedBtId(b.id)}
                        className={`cursor-pointer hover:bg-slate-800/50 ${
                          selectedBtId === b.id ? "bg-slate-800/70" : ""
                        }`}
                      >
                        <td className="py-1 pr-2 text-slate-200">{b.id}</td>
                        <td className="py-1 pr-2 text-cyan-300">{b.data_source}</td>
                        <td className="py-1 pr-2 text-right text-slate-200">
                          {String(b.metrics.total_return_pct ?? "0")}%
                        </td>
                        <td className="py-1 pr-2 text-right text-slate-200">
                          {String(b.metrics.sharpe_ratio ?? "0")}
                        </td>
                        <td className="py-1 text-right">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              void openReport(b.id);
                            }}
                            className="inline-flex items-center gap-1 rounded border border-slate-700 px-1.5 py-0.5 text-[10px] text-cyan-300 hover:bg-slate-800"
                          >
                            HTML <ExternalLink className="h-2.5 w-2.5" />
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </Panel>
        </div>
      </div>
    </div>
  );
}
