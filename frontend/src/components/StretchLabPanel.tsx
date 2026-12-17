import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Brain, Database, Newspaper } from "lucide-react";
import { apiClient, ApiClientError } from "../lib/apiClient";
import type { TimeAwareMLResponse } from "../types/api";
import { Panel } from "./ui/Panel";

export function StretchLabPanel({ selectedSymbol }: { selectedSymbol: string }) {
  const quotesQ = useQuery({
    queryKey: ["stretch-quotes"],
    queryFn: () => apiClient.getExternalQuotes("AAPL,MSFT,RELIANCE,TCS"),
    refetchInterval: 30000,
  });

  const newsQ = useQuery({
    queryKey: ["stretch-news"],
    queryFn: apiClient.getMarketNews,
  });

  const [modelName, setModelName] = useState<
    "logistic_regression" | "random_forest" | "gradient_boosting"
  >("logistic_regression");
  const [sourceKind, setSourceKind] = useState<"SAMPLE_CSV" | "SYNTHETIC">("SYNTHETIC");
  const [mlRes, setMlRes] = useState<TimeAwareMLResponse | null>(null);
  const [errMsg, setErrMsg] = useState<string | null>(null);

  const mlMut = useMutation({
    mutationFn: apiClient.evaluateTimeAwareML,
    onSuccess: (res) => {
      setErrMsg(null);
      setMlRes(res);
    },
    onError: (e) => setErrMsg(e instanceof ApiClientError ? e.message : (e as Error).message),
  });

  const qData = quotesQ.data;
  const nData = newsQ.data;

  return (
    <div className="space-y-3">
      {errMsg ? (
        <div className="rounded border border-red-900 bg-red-950/60 px-3 py-1.5 text-xs text-red-300">
          {errMsg}
        </div>
      ) : null}

      <div className="grid gap-3 lg:grid-cols-2">
        {/* External Data Provider Health & Info-Only Quotes */}
        <Panel
          title="Free-Tier Market Data Adapter & Health"
          badge={qData?.health.status ?? "LOADING"}
          rightSlot={<Database className="h-4 w-4 text-cyan-400" />}
          isLoading={quotesQ.isLoading}
          error={quotesQ.error ? (quotesQ.error as Error).message : null}
          isEmpty={!qData}
        >
          {qData ? (
            <div className="space-y-2.5 text-xs">
              <div className="rounded border border-cyan-900/60 bg-cyan-950/30 px-2.5 py-1.5 text-[11px] text-cyan-200">
                Information only: MatchingEngine performs all simulated execution. Fallback quotes
                are explicitly labeled <strong>SAMPLE</strong> and never presented as live prices.
              </div>
              <div className="grid grid-cols-3 gap-2 font-mono-num text-[11px]">
                <div className="rounded border border-slate-800 bg-slate-950 p-1.5">
                  <span className="text-slate-400">Provider:</span> {qData.health.provider_name}
                </div>
                <div className="rounded border border-slate-800 bg-slate-950 p-1.5">
                  <span className="text-slate-400">Cache Hits/Miss:</span>{" "}
                  {qData.health.cache_hits}/{qData.health.cache_misses}
                </div>
                <div className="rounded border border-slate-800 bg-slate-950 p-1.5">
                  <span className="text-slate-400">Retries / RL:</span> {qData.health.retry_count}/
                  {qData.health.rate_limit_blocks}
                </div>
              </div>
              <table className="w-full text-left text-[11px] font-mono-num">
                <thead>
                  <tr className="border-b border-slate-800 text-[10px] uppercase text-slate-400">
                    <th className="py-1">Symbol</th>
                    <th className="py-1 text-right">Price</th>
                    <th className="py-1">Source</th>
                    <th className="py-1 text-right">Stale</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60">
                  {qData.quotes.map((q) => (
                    <tr key={q.symbol}>
                      <td className="py-1 font-semibold text-slate-100">{q.symbol}</td>
                      <td className="py-1 text-right text-slate-200">{q.price}</td>
                      <td className="py-1 text-amber-300">{q.data_source}</td>
                      <td className="py-1 text-right text-slate-400">{q.is_stale ? "Yes" : "No"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </Panel>

        {/* Attributed News Module */}
        <Panel
          title="Market News Feed"
          badge={nData?.status ?? "UNAVAILABLE"}
          rightSlot={<Newspaper className="h-4 w-4 text-slate-400" />}
          isLoading={newsQ.isLoading}
          error={newsQ.error ? (newsQ.error as Error).message : null}
          isEmpty={false}
        >
          {nData && nData.status === "AVAILABLE" && nData.headlines.length > 0 ? (
            <ul className="space-y-2 text-xs">
              {nData.headlines.map((h) => (
                <li key={h.url} className="rounded border border-slate-800 bg-slate-950 p-2">
                  <a
                    href={h.url}
                    target="_blank"
                    rel="noreferrer"
                    className="font-semibold text-cyan-300 hover:underline"
                  >
                    {h.title}
                  </a>
                  <div className="mt-0.5 text-[10px] text-slate-400">
                    {h.source} · {h.published_at}
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <div className="rounded border border-dashed border-slate-800 bg-slate-950 p-4 text-xs text-slate-400">
              <div className="font-semibold text-amber-300">News Unavailable</div>
              <p className="mt-1">
                {nData?.reason ??
                  "Real attributed news feed is unavailable offline; synthetic headlines are never generated."}
              </p>
            </div>
          )}
        </Panel>
      </div>

      {/* Time-Aware ML Lab */}
      <Panel
        title={`Time-Aware ML Analytics (${selectedSymbol})`}
        badge="CHRONOLOGICAL SPLIT · ZERO SHUFFLE"
        rightSlot={<Brain className="h-4 w-4 text-purple-400" />}
        isEmpty={false}
      >
        <div className="space-y-3 text-xs">
          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="ML Model Select"
              value={modelName}
              onChange={(e) =>
                setModelName(
                  e.target.value as "logistic_regression" | "random_forest" | "gradient_boosting"
                )
              }
              className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-100"
            >
              <option value="logistic_regression">Logistic Regression</option>
              <option value="random_forest">Random Forest</option>
              <option value="gradient_boosting">Gradient Boosting</option>
            </select>
            <select
              aria-label="ML Data Source Select"
              value={sourceKind}
              onChange={(e) => setSourceKind(e.target.value as "SAMPLE_CSV" | "SYNTHETIC")}
              className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-slate-100"
            >
              <option value="SYNTHETIC">SYNTHETIC Bars (120)</option>
              <option value="SAMPLE_CSV">SAMPLE Offline CSV</option>
            </select>
            <button
              type="button"
              disabled={mlMut.isPending}
              onClick={() =>
                mlMut.mutate({
                  symbol: selectedSymbol,
                  model_name: modelName,
                  source: sourceKind,
                  n_bars: 120,
                  seed: 42,
                })
              }
              className="rounded bg-cyan-600 px-3 py-1 font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
            >
              {mlMut.isPending ? "Training..." : "Train & Evaluate (Time-Aware)"}
            </button>
          </div>

          {mlRes ? (
            <div className="space-y-2.5">
              <div className="rounded border border-amber-800/70 bg-amber-950/40 px-2.5 py-1.5 text-[11px] text-amber-200">
                {mlRes.disclaimer}
              </div>
              <div className="grid grid-cols-2 gap-2 font-mono-num sm:grid-cols-5">
                <div className="rounded border border-slate-800 bg-slate-950 p-2">
                  <div className="text-[10px] text-slate-400">OOS Accuracy / Maj Base</div>
                  <div className="font-semibold text-slate-100">
                    {(mlRes.accuracy * 100).toFixed(1)}% /{" "}
                    {(mlRes.baseline_majority_accuracy * 100).toFixed(1)}%
                  </div>
                </div>
                <div className="rounded border border-slate-800 bg-slate-950 p-2">
                  <div className="text-[10px] text-slate-400">Balanced Acc / F1</div>
                  <div className="font-semibold text-cyan-300">
                    {(mlRes.balanced_accuracy * 100).toFixed(1)}% / {mlRes.f1_score}
                  </div>
                </div>
                <div className="rounded border border-slate-800 bg-slate-950 p-2">
                  <div className="text-[10px] text-slate-400">ROC-AUC / Brier</div>
                  <div className="font-semibold text-slate-100">
                    {mlRes.roc_auc ?? "N/A"} / {mlRes.brier_score}
                  </div>
                </div>
                <div className="rounded border border-slate-800 bg-slate-950 p-2">
                  <div className="text-[10px] text-slate-400">TimeSeries CV</div>
                  <div className="font-semibold text-slate-200">
                    {(mlRes.cv_accuracy_mean * 100).toFixed(1)}% ±{" "}
                    {(mlRes.cv_accuracy_std * 100).toFixed(1)}%
                  </div>
                </div>
                <div className="rounded border border-slate-800 bg-slate-950 p-2">
                  <div className="text-[10px] text-slate-400">Latest Signal (Entropy)</div>
                  <div className="font-semibold text-emerald-300">
                    {mlRes.latest_prediction} ({mlRes.latest_prob_up}) · H=
                    {mlRes.latest_entropy_uncertainty}
                  </div>
                </div>
              </div>

              <div className="rounded border border-slate-800 bg-slate-950 p-2.5">
                <div className="mb-1.5 text-[10px] uppercase text-slate-400">
                  Feature Importance ({mlRes.split_method} · n_train={mlRes.n_train}, n_test=
                  {mlRes.n_test})
                </div>
                <div className="space-y-1 font-mono-num text-[11px]">
                  {Object.entries(mlRes.feature_importance).map(([feat, imp]) => (
                    <div key={feat} className="flex items-center gap-2">
                      <span className="w-28 text-slate-300">{feat}</span>
                      <div className="h-2 flex-1 rounded bg-slate-800">
                        <div
                          className="h-full rounded bg-purple-500"
                          style={{ width: `${Math.min(100, imp * 100)}%` }}
                        />
                      </div>
                      <span className="w-14 text-right text-slate-200">
                        {(imp * 100).toFixed(1)}%
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          ) : null}
        </div>
      </Panel>
    </div>
  );
}
